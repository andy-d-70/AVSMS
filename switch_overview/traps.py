"""SNMP traps: switches report a change at once, instead of at the next poll.

A trap only says that something happened. It is logged, it makes the switch be polled again, and
for link and PoE changes it can alert somebody. Restarts, fans and power supplies are read by that
poll, so no vendor trap codes are needed.

Who is told depends on the port: an uplink or trunk -> administrators (and those chosen for the
site or switch), a port marked important -> administrators and the users it is assigned to, any
other port -> its users, if they want switch events. "Assigned" means port restrictions.

Security: only SNMPv3 with authentication AND encryption, only from the addresses of configured
switches (and, if set, only inside the allowed networks), rate limited before anything is decoded. pysnmp itself accepts unauthenticated traps for
a user that has keys, so the security level is checked here. Nothing is sent to a switch.

SSD: events are buffered and written together; repeats are merged into one row.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import time
from collections import deque
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config as snmpconfig
from pysnmp.entity import engine as snmpengine
from pysnmp.entity.rfc3413 import ntfrcv
from pysnmp.proto.api import v2c

from . import access, auth as authmod, config, neighbors, netaccess, settings, snmp, winport

log = logging.getLogger("switch_overview.traps")

KEY = "traps"
AUTH = ("SHA", "SHA224", "SHA256", "SHA384", "SHA512", "MD5")
PRIV = ("AES", "AES192", "AES256", "AES192C", "AES256C", "DES")
DEFAULTS = {"enabled": False, "port": 162, "user": "", "auth": "SHA512", "priv": "AES",
            "down_seconds": 30, "flap_count": 3, "flap_minutes": 10, "allowed": [], "sealed": ""}

LINK_DOWN, LINK_UP = "1.3.6.1.6.3.1.1.5.3", "1.3.6.1.6.3.1.1.5.4"
POE_CHANGE = "1.3.6.1.2.1.105.0.1"                  # pethPsePortOnOffNotification
TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
IF_INDEX, IF_ADMIN = "1.3.6.1.2.1.2.2.1.1.", "1.3.6.1.2.1.2.2.1.7."
POE_STATUS = "1.3.6.1.2.1.105.1.1.1.6."             # pethPsePortDetectionStatus.group.port
POE_KINDS = {1: "poe_off", 2: "poe_off", 3: "poe_on", 4: "poe_fault", 6: "poe_fault"}

WINDOW_S, PER_WINDOW = 10, 100      # packets of one switch address before the rest is dropped
MERGE_S = 600                       # the same event of a port again: one row with a count
FLUSH_S, TICK_S, SYNC_S = 5, 2, 60
REPOLL_S = 10                       # a switch is not polled more often because of traps
ENGINE_RETRY_S = 300
MAX_BUFFER = 2000


def load(values: dict[str, str]) -> dict[str, Any]:
    try:
        stored = json.loads(values.get(KEY) or "{}")
    except ValueError:
        stored = {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def keys_of(database: str, values: dict[str, Any]) -> tuple[str, str]:
    """-> (authentication key, privacy key); empty if none are stored or they cannot be read."""
    if not values["sealed"]:
        return "", ""
    try:
        found = settings.unseal(database, values["sealed"])
    except Exception:               # another otp.key: they have to be typed again
        log.warning("the trap passwords cannot be read (otp.key changed): enter them again")
        return "", ""
    return found.get("auth_key", ""), found.get("priv_key", "")


def is_target(rows: list[dict[str, Any]], cfg: config.AppCfg, sw: config.SwitchCfg, user: dict[str, Any]) -> bool:
    """Was this user chosen for the uplink alerts of this switch, or of a site it is in?"""
    sites = {sw.site_id, *sw.also}
    sites |= {s.parent for s in cfg.sites if s.id in sites and s.parent}
    source, name = user["source"], authmod.name_key(user["source"], user["username"])
    teams = user.get("teams") or ()
    for row in rows:
        if row["ident"] not in (sites if row["scope"] == "site" else (sw.id,)):
            continue
        if (row["kind"] == "all" or (row["kind"] == "team" and row["name"] in teams)
                or (row["kind"] == "user" and (row["source"], row["name"]) == (source, name))):
            return True
    return False


def may_get(message: dict[str, Any], cfg: config.AppCfg, sw: config.SwitchCfg, user: dict[str, Any],
            targets: list[dict[str, Any]], wants_events: bool) -> bool:
    """Is a port message for this user, who is not an administrator and can see the switch?"""
    meta = message["meta"]
    port, cls = meta.get("port"), meta.get("cls")
    if cls == "uplink":
        return is_target(targets, cfg, sw, user)
    assigned = port in (user.get("ports") or {}).get(sw.id, {})
    return assigned and (cls == "important" or wants_events)


SEEN = 50            # lines of "the last traps" on the card


class _Port:
    __slots__ = ("up", "down_since", "drops", "unstable", "alerted", "trap_at", "checking")

    def __init__(self):
        self.up: bool | None = None
        self.down_since: float | None = None
        self.drops: deque[float] = deque(maxlen=50)
        self.unstable = self.alerted = self.checking = False
        self.trap_at = 0.0


class Monitor:
    """What the traps and polls say about each port, and what follows from it."""

    def __init__(self, state: dict[str, Any], cfg: config.AppCfg, clock: Callable[[], float] = time.time):
        self.state, self.cfg, self.clock = state, cfg, clock
        self.values = dict(DEFAULTS)
        self.ports: dict[tuple[str, int], _Port] = {}
        self.poe: dict[tuple[str, int], int] = {}
        self.ifindex: dict[str, dict[int, int]] = {}             # switch -> {ifIndex: port}
        self.uplinks: dict[str, dict[int, bool]] = {}            # switch -> {port: a link to a known switch}
        self.names: dict[str, tuple[str, list[str]]] = {}        # switch -> (system name, router addresses)
        self.buffer: dict[tuple[str, int, str, str], list] = {}  # event -> [first, last, count]
        self.repolls: dict[str, asyncio.Task] = {}
        self.confirms: dict[str, asyncio.Task] = {}
        self.polled_at: dict[str, float] = {}
        self.jobs: set[asyncio.Task] = set()
        # receiver
        self.engine: snmpengine.SnmpEngine | None = None
        self.hosts: dict[str, str] = {}                          # source address -> switch id
        self.engines: dict[str, str] = {}                        # switch -> engine id in use (hex)
        self.tried: dict[str, float] = {}
        self.rate: dict[str, list[float]] = {}                   # address -> [window start, packets]
        self.counters = {"received": 0, "weak": 0, "rejected": 0, "unknown_source": 0, "outside": 0, "limited": 0}
        self.networks: list[netaccess.Network] = []             # empty: every configured switch
        self.unknown = self.error = ""
        self.last_trap = 0.0
        self.seen: dict[tuple, dict[str, Any]] = {}              # the last traps and why one was refused; in memory only
        self.sender = ""                                         # address of the packet being decoded
        self.task: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        self.syncing: snmpengine.SnmpEngine | None = None
        self.poe_alerted: dict[tuple[str, int], float] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.values["enabled"])

    # --- what was learnt ------------------------------------------------------------
    async def prepare(self) -> None:
        """What the stored polls already tell; before the first trap."""
        store = self.state["store"]
        self.values = load(await asyncio.to_thread(store.settings_get))
        self.uplinks = await asyncio.to_thread(store.uplink_ports_all)
        for sid, row in (await asyncio.to_thread(store.snapshots_all)).items():
            self._learn(sid, row.get("snapshot") or {})

    def _learn(self, sid: str, snap: dict[str, Any]) -> None:
        self.names[sid] = ((snap.get("sys") or {}).get("name") or "", neighbors.router_addresses(snap))
        self.ifindex[sid] = {p["ifindex"]: p["port"] for p in snap.get("ports") or []
                             if isinstance(p.get("ifindex"), int)}

    def forget(self, sid: str) -> None:
        for table in (self.ifindex, self.uplinks, self.names, self.engines, self.tried, self.polled_at):
            table.pop(sid, None)
        for table in (self.ports, self.poe, self.poe_alerted):
            for key in [k for k in table if k[0] == sid]:
                del table[key]

    async def on_poll(self, sid: str, snap: dict[str, Any], started: float) -> None:
        """After every successful poll: which ports are uplinks, and whether a trap was lost."""
        self._learn(sid, snap)
        names = neighbors.names((s, name, addresses) for s, (name, addresses) in self.names.items())
        known = self.uplinks.get(sid, {})
        found = dict(known)                          # a port that is down keeps what it was
        for p in snap.get("ports") or []:
            if p.get("oper") != "up":
                continue
            link = any(neighbors.known_switch(self.cfg, sid, n, names) for n in neighbors.of(p))
            if link or len(p.get("tagged") or []) > 1:
                found[p["port"]] = link
            else:
                found.pop(p["port"], None)
        if found != known:                           # written only when it changes
            self.uplinks[sid] = found
            await asyncio.to_thread(self.state["store"].uplink_ports_set, sid, found)
        if not self.enabled:
            return
        marked = None
        for p in snap.get("ports") or []:
            number, up = p.get("port"), p.get("oper") == "up"
            st = self.ports.get((sid, number))
            if st is None:
                st = self.ports[(sid, number)] = _Port()
                st.up = up
                continue
            if st.trap_at >= started or st.up is up:           # a trap is newer than this poll
                continue
            if number not in found and not st.alerted and st.down_since is None:
                if marked is None:
                    marked = (await asyncio.to_thread(self.state["store"].port_marks_all)).get(sid, set())
                if number not in marked:
                    st.up = up                        # a user port: only its traps are news
                    continue
            await self.link(sid, number, up, self.clock(), trap=False, disabled=p.get("admin") == "down")

    # --- events ----------------------------------------------------------------------
    def log_event(self, sid: str, port: int, kind: str, at: float, detail: str = "") -> None:
        row = self.buffer.get((sid, port, kind, detail))
        if row:
            row[1], row[2] = at, row[2] + 1
        elif len(self.buffer) < MAX_BUFFER:
            self.buffer[(sid, port, kind, detail)] = [at, at, 1]

    async def flush(self) -> None:
        if not self.buffer:
            return
        rows, self.buffer = [(*key, *value) for key, value in self.buffer.items()], {}
        await asyncio.to_thread(self.state["store"].events_add, rows, MERGE_S)

    async def link(self, sid: str, port: int, up: bool, at: float, trap: bool = True, disabled: bool = False) -> None:
        st = self.ports.setdefault((sid, port), _Port())
        if trap:
            st.trap_at = at
        if st.up is up:
            return
        st.up = up
        self.log_event(sid, port, "up" if up else "down", at, "disabled" if disabled else "")
        if up:
            st.down_since = None
            if st.alerted and not st.unstable:
                st.alerted = False
                await self.alert(sid, port, "up")
            return
        if disabled:                     # switched off by an administrator: not a fault
            st.down_since = None
            return
        st.down_since = at
        window = self.values["flap_minutes"] * 60
        st.drops.append(at)
        while st.drops and at - st.drops[0] > window:
            st.drops.popleft()
        if len(st.drops) >= self.values["flap_count"] and not st.unstable:
            st.unstable = True
            self.log_event(sid, port, "unstable", at)
            await self.alert(sid, port, "unstable")

    async def power(self, sid: str, port: int, status: int, at: float) -> None:
        kind = POE_KINDS.get(status)
        if not kind or self.poe.get((sid, port)) == status:
            return
        self.poe[(sid, port)] = status
        self.log_event(sid, port, kind, at)
        # a port that keeps failing: one alert per flap window
        if kind == "poe_fault" and at - self.poe_alerted.get((sid, port), 0) >= self.values["flap_minutes"] * 60:
            self.poe_alerted[(sid, port)] = at
            await self.alert(sid, port, "poe_fault")

    async def tick(self) -> None:
        """Ports that have been down long enough, and unstable ones that have calmed down."""
        now, window = self.clock(), self.values["flap_minutes"] * 60
        for (sid, port), st in list(self.ports.items()):
            if st.unstable:
                if st.drops and now - st.drops[-1] < window:
                    continue
                st.unstable, st.alerted = False, False
                st.drops.clear()
                if st.up:
                    await self.alert(sid, port, "stable")
            elif (not st.up and st.down_since is not None and not st.alerted and not st.checking
                  and now - st.down_since >= self.values["down_seconds"]):
                st.checking = True
                self._spawn(self._confirm_down(sid, port, st))

    async def _fresh(self, sid: str) -> dict[str, Any] | None:
        """A poll made now; ports of one switch that are due together share it. None: it did not answer."""
        task = self.confirms.get(sid)
        if task is None or task.done():
            async def ask() -> dict[str, Any] | None:
                poller, sw = self.state.get("poller"), self.cfg.switch(sid)
                if not (poller and sw and await poller.poll(sw)):
                    return None
                return ((await self.state["store"].aget(sid)) or {}).get("snapshot")
            task = self.confirms[sid] = self._spawn(ask())
        return await asyncio.shield(task)

    async def _confirm_down(self, sid: str, port: int, st: _Port) -> None:
        """Asks the switch once more: the trap that said "up again" may have been lost. A switch that
        does not answer (the failed link may be the way to it) leaves the trap's word standing."""
        try:
            since = st.down_since
            snap = await self._fresh(sid)
            if st.down_since != since or st.up or st.unstable:
                return
            if snap and any(p.get("port") == port and p.get("oper") == "up" for p in snap.get("ports") or []):
                await self.link(sid, port, True, self.clock(), trap=False)
                return
            st.alerted = True
            await self.alert(sid, port, "down")
        finally:
            st.checking = False

    async def alert(self, sid: str, port: int, what: str) -> None:
        values = self.values
        await asyncio.to_thread(self._alert, sid, port, what, values)

    def _alert(self, sid: str, port: int, what: str, values: dict[str, Any]) -> None:
        store = self.state["store"]
        row = store.get(sid)
        found = next((p for p in ((row or {}).get("snapshot") or {}).get("ports") or [] if p.get("port") == port), {})
        if port in self.uplinks.get(sid, {}) or len(found.get("tagged") or []) > 1:
            cls = "uplink"
        elif port in store.port_marks_all().get(sid, ()):
            cls = "important"
        else:
            cls = "user"
            if not any(r["switch_id"] == sid and port in (config.parse_ports(r["ports"]) or ())
                       for r in store.port_limits_all()):
                return                      # nobody's port: the log has it
        label = f"port {port}" + (f" ({found['alias'][:64]})" if found.get("alias") else "")
        text = {"down": f"{label} is down", "up": f"{label} is up again", "stable": f"{label} is stable again",
                "unstable": f"{label} is unstable: {values['flap_count']} drops in {values['flap_minutes']} minutes",
                "poe_fault": f"{label}: PoE fault"}[what]
        store.message_add({"kind": "system", "topic": "port", "switch_id": sid, "text": text,
                           "meta": json.dumps({"port": port, "cls": cls, "alias": (found.get("alias") or "")[:64]})})

    # --- one trap --------------------------------------------------------------------
    async def handle(self, sid: str, binds: list[tuple[str, Any]]) -> None:
        now = self.clock()
        self.last_trap = now
        self.counters["received"] += 1
        values = dict(binds)
        kind = str(values.get(TRAP_OID, ""))

        def number(prefix: str) -> tuple[list[int], int] | None:
            for oid, value in binds:
                if oid.startswith(prefix):
                    try:
                        return [int(x) for x in oid[len(prefix):].split(".")], int(value)
                    except ValueError:
                        return None
            return None

        what, port = "other", None
        if kind in (LINK_DOWN, LINK_UP) and (index := number(IF_INDEX)):
            what = "link up" if kind == LINK_UP else "link down"
            port = self.ifindex.get(sid, {}).get(index[1])
            if port is not None:                 # link aggregations and VLAN interfaces have no port
                admin = number(IF_ADMIN)
                await self.link(sid, port, kind == LINK_UP, now, disabled=bool(admin and admin[1] == 2))
        elif kind == POE_CHANGE and (status := number(POE_STATUS)):
            what, port = "PoE", status[0][-1]
            await self.power(sid, status[0][-1], status[1], now)
        self.note(sid, "accepted", what, port)
        self.request_poll(sid)

    def request_poll(self, sid: str) -> None:
        """Polls the switch soon; many traps of one switch make one poll."""
        if sid in self.repolls or not self.state.get("poller"):
            return

        async def later() -> None:
            try:
                await asyncio.sleep(max(1.0, REPOLL_S - (self.clock() - self.polled_at.get(sid, 0))))
                self.repolls.pop(sid, None)          # a trap from here on asks for the next one
                self.polled_at[sid] = self.clock()
                sw = self.cfg.switch(sid)
                if sw and sid not in self.cfg.disabled:
                    await self.state["poller"].poll(sw)
            finally:
                if self.repolls.get(sid) is asyncio.current_task():
                    del self.repolls[sid]

        self.repolls[sid] = self._spawn(later())

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.jobs.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self.jobs.discard(task)
        if not task.cancelled() and task.exception():
            log.error("trap handling failed", exc_info=task.exception())

    # --- receiver -------------------------------------------------------------------
    def note(self, who: str, result: str, kind: str = "", port: int | None = None) -> None:
        """For the card: one line per sender, kind, port and result, the newest last."""
        key = (who, result, kind, port)
        count = self.seen.pop(key, {}).get("count", 0) + 1
        self.seen[key] = {"at": self.clock(), "from": who, "result": result, "kind": kind, "port": port, "count": count}
        while len(self.seen) > SEEN:
            del self.seen[next(iter(self.seen))]

    def allow(self, address: str) -> bool:
        """Before a packet is decoded: from a switch, inside the allowed networks, and not too many."""
        if address not in self.hosts:
            self.counters["unknown_source"] += 1
            self.unknown = address
            self.note(address, "unknown sender")
            return False
        if not self.permitted(address):
            self.counters["outside"] += 1
            self.note(self.hosts[address], "outside the allowed addresses")
            return False
        now = self.clock()
        window = self.rate.get(address)
        if not window or now - window[0] >= WINDOW_S:
            window = self.rate[address] = [now, 0]
        window[1] += 1
        if window[1] > PER_WINDOW:
            self.counters["limited"] += 1
            self.note(self.hosts[address], "too many")
            return False
        return True

    def permitted(self, address: str) -> bool:
        return not self.networks or netaccess.allowed(ipaddress.ip_address(address), self.networks)

    def shut_out(self) -> list[str]:
        """Switches whose address is not inside the allowed networks."""
        found = {sid for address, sid in self.hosts.items() if not self.permitted(address)}
        return [s.id for s in self.cfg.all_switches() if s.id in found]

    def _open(self) -> None:
        values = self.values
        auth_key, priv_key = keys_of(self.cfg.database, values)
        if not (values["user"] and auth_key and priv_key):
            self.error = "no user and passwords yet"
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("0.0.0.0", values["port"]))
        except OSError as exc:
            sock.close()
            self.error = f"cannot listen on UDP {values['port']}: {exc.strerror or exc}"
            log.warning("traps: %s", self.error)
            return
        sock.setblocking(False)
        monitor = self

        class Transport(udp.UdpTransport):
            def datagram_received(self, datagram, address):
                monitor.sender = address[0]
                if monitor.allow(address[0]):
                    super().datagram_received(datagram, address)

        def received(snmp_engine, _ref, _context_engine, _context_name, var_binds, _ctx):
            info = snmp_engine.observer.get_execution_context("rfc3412.receiveMessage:request")
            sid = self.hosts.get(info["transportAddress"][0])
            if int(info["securityLevel"]) != 3:          # pysnmp lets unauthenticated ones through
                self.counters["weak"] += 1
                self.note(sid or info["transportAddress"][0], "not encrypted")
                return
            if sid:
                self._spawn(self.handle(sid, [(str(name), value.prettyPrint()) for name, value in var_binds[:32]]))

        def rejected(_engine, _point, _variables, _ctx):
            self.counters["rejected"] += 1
            self.note(self.hosts.get(self.sender, self.sender), "wrong user or passwords")

        self.engine = snmpengine.SnmpEngine()
        snmpconfig.add_transport(self.engine, udp.DOMAIN_NAME, Transport().open_server_mode(sock=sock))
        ntfrcv.NotificationReceiver(self.engine, received)
        self.engine.observer.register_observer(rejected, "rfc3412.prepareDataElements:sm-failure")
        self.engines, self.tried = {}, {}
        self.error = ""
        log.info("listening for SNMPv3 traps on UDP %d", values["port"])

    def _close(self) -> None:
        if self.engine:
            self.engine.close_dispatcher()
            self.engine = None
        self.engines = {}
        self.error = ""

    async def sync(self) -> None:
        """Which addresses are switches, and each switch's engine id (needed for its keys). Asking
        switches can take long, so no lock is held: if the receiver is restarted meanwhile, this stops."""
        receiver = self.engine
        if not receiver or self.syncing is receiver:
            return
        self.syncing = receiver
        try:
            await self._sync(receiver)
        finally:
            if self.syncing is receiver:
                self.syncing = None

    async def _sync(self, receiver: snmpengine.SnmpEngine) -> None:
        switches = [s for s in self.cfg.all_switches() if s.kind == "switch" and s.id not in self.cfg.disabled]
        loop = asyncio.get_running_loop()
        hosts: dict[str, str] = {}
        for sw in switches:
            try:
                found = await loop.getaddrinfo(sw.host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM)
            except OSError:
                continue
            hosts.update({item[4][0]: sw.id for item in found})
        if self.engine is not receiver:
            return
        self.hosts = hosts
        self.rate = {a: w for a, w in self.rate.items() if a in hosts}
        store = self.state["store"]
        cached = await asyncio.to_thread(store.trap_engines_all)
        auth_key, priv_key = keys_of(self.cfg.database, self.values)
        gate = asyncio.Semaphore(4)

        def use(sid: str, eid: str) -> None:
            if self.engine is not receiver or self.engines.get(sid) == eid:
                return
            if eid not in self.engines.values():
                snmpconfig.add_v3_user(receiver, self.values["user"], snmp._AUTH[self.values["auth"]], auth_key,
                                       snmp._PRIV[self.values["priv"]], priv_key,
                                       securityEngineId=v2c.OctetString(bytes.fromhex(eid)))
            self.engines[sid] = eid

        async def one(sw) -> None:
            host, known = cached.get(sw.id, ("", ""))
            if host == sw.host and known:          # at once, also while the switch cannot be asked
                use(sw.id, known)
            # asked once after the receiver starts (a replaced switch), then daily; sooner while unknown
            now, last = self.clock(), self.tried.get(sw.id)
            if last is not None and now - last < (86400 if sw.id in self.engines else ENGINE_RETRY_S):
                return
            self.tried[sw.id] = now
            try:
                async with gate:
                    eid = (await asyncio.wait_for(self.state["engine_id"](sw), 30)).hex()
            except Exception as exc:             # unreachable: asked again later
                log.debug("%s: engine id not read: %s", sw.id, exc)
                return
            if not 5 <= len(eid) // 2 <= 32:
                return
            if cached.get(sw.id) != (sw.host, eid):
                await asyncio.to_thread(store.trap_engine_set, sw.id, sw.host, eid)
            use(sw.id, eid)

        await asyncio.gather(*map(one, switches))

    def missing(self) -> list[str]:
        return [s.id for s in self.cfg.all_switches()
                if s.kind == "switch" and s.id not in self.cfg.disabled and s.id not in self.engines]

    async def apply(self) -> None:
        """Settings changed: listen anew (or not at all)."""
        async with self.lock:
            self.values = load(await asyncio.to_thread(self.state["store"].settings_get))
            self.networks = netaccess.parse_networks(self.values["allowed"], "allowed")
            self._close()
            if not self.enabled:
                self.ports.clear()
                return
            await asyncio.sleep(0)               # lets the old socket go
            if winport.portable:                 # the portable app listens to nobody
                return
            if self.cfg.demo:
                self.error = "demo mode: there are no switches to hear"
            else:
                self._open()

    async def _loop(self) -> None:
        synced = flushed = 0.0
        while True:
            try:
                now = time.monotonic()
                if self.engine and now - synced >= SYNC_S:
                    synced = now
                    self._spawn(self.sync())
                if self.enabled:
                    await self.tick()
                if now - flushed >= FLUSH_S:
                    flushed = now
                    await self.flush()
            except Exception:           # a failed round must not end the others
                log.exception("trap round failed")
            await asyncio.sleep(TICK_S)

    async def start(self) -> None:
        await self.prepare()
        await self.apply()
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        tasks = [t for t in (self.task, *self.jobs) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.flush()
        self._close()


# --- API -----------------------------------------------------------------------------------
class TrapSettings(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: bool
    port: int = Field(162, ge=1, le=65535)
    user: str = Field("", max_length=32)
    auth: str = "SHA512"
    priv: str = "AES"
    auth_key: str = Field("", max_length=128)        # "" = keep the stored one
    priv_key: str = Field("", max_length=128)
    down_seconds: int = Field(30, ge=0, le=3600)
    flap_count: int = Field(3, ge=2, le=50)
    flap_minutes: int = Field(10, ge=1, le=1440)
    allowed: list[str] = Field(default_factory=list, max_length=100)     # [] = every configured switch
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


class Team(BaseModel):
    model_config = {"extra": "forbid"}
    id: int | None = None
    name: str = Field(min_length=1, max_length=64)
    members: list[str] = Field(default_factory=list, max_length=500)      # "source:user"


class Target(BaseModel):
    model_config = {"extra": "forbid"}
    kind: str = Field(pattern="^(all|team|user)$")
    source: str = Field("", max_length=16)
    name: str = Field("", max_length=600)


class Uplinks(BaseModel):
    model_config = {"extra": "forbid"}
    scope: str = Field(pattern="^(site|switch)$")
    ident: str = Field(min_length=1, max_length=255)
    targets: list[Target] = Field(default_factory=list, max_length=200)


class Marks(BaseModel):
    model_config = {"extra": "forbid"}
    switch_id: str = Field(min_length=1, max_length=255)
    ports: str = Field("", max_length=200)          # "" = none


def events_for(store, cfg: config.AppCfg, user: dict[str, Any], uplinks: dict[str, dict[int, bool]],
               switch_id: str, limit: int) -> list[dict[str, Any]]:
    """Administrators: everything. A user with assigned ports on a switch: those and its uplinks."""
    seen = access.view(cfg, user)
    switches = {sw.id: sw for sw in seen.all_switches() if not switch_id or sw.id == switch_id}
    allowed: dict[str, set[int] | None] = {}
    for sid in switches:
        if user["admin"]:
            allowed[sid] = None
        elif mine := (user.get("ports") or {}).get(sid):
            allowed[sid] = set(mine) | {p for p, link in uplinks.get(sid, {}).items() if link}
    found, snaps = [], {}
    for row in store.events_list(allowed, limit):
        sid = row["switch_id"]
        if sid not in snaps:
            snaps[sid] = {p.get("port"): p.get("alias") or "" for p in
                          (((store.get(sid) or {}).get("snapshot")) or {}).get("ports") or []}
        found.append({**row, "switch_name": switches[sid].name, "alias": snaps[sid].get(row["port"], "")})
    return found


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, require_user, admin, confirm,
             same_origin, everyone) -> None:
    run = asyncio.to_thread

    def monitor() -> Monitor:
        return state["traps"]

    async def shown() -> dict[str, Any]:
        m = monitor()
        values = load(await run(state["store"].settings_get))
        names = {s.id: s.name for s in cfg.all_switches()}
        return {**{k: values[k] for k in DEFAULTS if k != "sealed"}, "has_keys": bool(values["sealed"]),
                "choices": {"auth": AUTH, "priv": [p for p in PRIV if p == "AES" or p == values["priv"]]},     # AES (AES128) only; one stored earlier stays listed
                "status": {"listening": bool(m.engine), "error": m.error, "counters": dict(m.counters),
                           "unknown": m.unknown, "last_trap": m.last_trap, "switches": len(m.engines),
                           "seen": [{**e, "from": names.get(e["from"], e["from"])} for e in reversed(list(m.seen.values()))],
                           "missing": [names[i] for i in m.missing()] if m.engine else [],
                           "shut_out": [names[i] for i in m.shut_out()] if m.engine else []}}

    @app.get("/api/traps")
    async def traps_shown(user=Depends(admin)):
        return await shown()

    @app.post("/api/traps", dependencies=[Depends(same_origin)])
    async def traps_save(body: TrapSettings, request: Request, user=Depends(admin)):
        await confirm(user, body.own_password)          # it opens a port
        store = state["store"]
        old = load(await run(store.settings_get))
        if body.auth not in AUTH or body.priv not in PRIV:
            raise HTTPException(422, "unknown protocol")
        if body.priv != "AES" and body.priv != old["priv"]:
            raise HTTPException(422, "encryption: AES (AES128)")
        try:
            networks = netaccess.parse_networks([a for a in body.allowed if a.strip()], "allowed addresses")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if any(n.version != 4 or n.prefixlen == 0 for n in networks):
            raise HTTPException(422, "allowed addresses are IPv4 addresses or networks, not everything")
        name = body.user.strip()
        if not name.isprintable():
            raise HTTPException(422, "the user name has characters a switch cannot take")
        auth_key, priv_key = keys_of(cfg.database, old)
        auth_key, priv_key = body.auth_key or auth_key, body.priv_key or priv_key
        for key in (body.auth_key, body.priv_key):
            if key and len(key) < 8:
                raise HTTPException(422, "passwords have at least 8 characters")
        if body.enabled and not (name and auth_key and priv_key):
            raise HTTPException(422, "a user name and both passwords are needed")
        sealed = settings.seal(cfg.database, {"auth_key": auth_key, "priv_key": priv_key}) if auth_key or priv_key else ""
        values = {**{k: getattr(body, k) for k in DEFAULTS if k != "sealed"}, "user": name, "sealed": sealed,
                  "allowed": [str(n) for n in networks]}
        await run(store.settings_set, {KEY: json.dumps(values)})
        await monitor().apply()
        task = monitor()._spawn(monitor().sync())       # many silent switches: do not keep the page waiting
        await asyncio.wait({task}, timeout=5)
        request.state.journal_detail = f"{'on' if body.enabled else 'off'}, UDP {body.port}"
        log.warning("user %s changed the trap settings (%s)", user["username"], "on" if body.enabled else "off")
        return await shown()

    async def accounts() -> set[str]:
        return {f"{u['source']}:{u['username']}" for u in await everyone()}

    async def teams_shown() -> dict[str, Any]:
        return {"teams": await run(state["store"].teams_all)}

    @app.get("/api/teams")
    async def teams(user=Depends(admin)):
        return await teams_shown()

    @app.post("/api/teams", dependencies=[Depends(same_origin)])
    async def team_save(body: Team, request: Request, user=Depends(admin)):
        name = " ".join(body.name.split())
        if not name or not name.isprintable():
            raise HTTPException(422, "the team needs a name")
        found = await run(state["store"].teams_all)
        if any(t["name"].casefold() == name.casefold() and t["id"] != body.id for t in found):
            raise HTTPException(409, "there is a team of this name already")
        if body.id is not None and body.id not in [t["id"] for t in found]:
            raise HTTPException(404, "this team is gone")
        known = await accounts()
        members = []
        for entry in dict.fromkeys(body.members):
            source, _, who = entry.partition(":")
            if entry not in known:
                raise HTTPException(422, "unknown user")
            members.append((source, authmod.name_key(source, who)))
        await run(state["store"].team_save, body.id, name, members)
        request.state.journal_detail = f"{name}: {len(members)} member(s)"
        return await teams_shown()

    @app.post("/api/teams/{team_id}/delete", dependencies=[Depends(same_origin)])
    async def team_delete(team_id: int, request: Request, user=Depends(admin)):
        await run(state["store"].team_delete, team_id)
        request.state.journal_detail = f"team {team_id}"
        return await teams_shown()

    async def uplinks_shown() -> dict[str, Any]:
        return {"targets": await run(state["store"].uplink_alerts_all)}

    @app.get("/api/uplink-alerts")
    async def uplink_alerts(user=Depends(admin)):
        return await uplinks_shown()

    @app.post("/api/uplink-alerts", dependencies=[Depends(same_origin)])
    async def uplink_alerts_save(body: Uplinks, request: Request, user=Depends(admin)):
        if not (cfg.site(body.ident) if body.scope == "site" else cfg.switch(body.ident)):
            raise HTTPException(404, f"unknown {body.scope}")
        known, teams_ = await accounts(), {str(t["id"]) for t in await run(state["store"].teams_all)}
        rows = []
        for t in body.targets:
            if t.kind == "all":
                rows.append(("all", "", ""))
            elif t.kind == "team" and t.name in teams_:
                rows.append(("team", "", t.name))
            elif t.kind == "user" and f"{t.source}:{t.name}" in known:
                rows.append(("user", t.source, authmod.name_key(t.source, t.name)))
            else:
                raise HTTPException(422, "unknown user or team")
        await run(state["store"].uplink_alerts_set, body.scope, body.ident, sorted(set(rows)))
        request.state.journal_detail = f"{body.scope} {body.ident}: {len(rows)} recipient(s)"
        return await uplinks_shown()

    async def marks_shown(switch_id: str) -> dict[str, Any]:
        found = (await run(state["store"].port_marks_all)).get(switch_id, set())
        return {"ports": sorted(found)}

    @app.get("/api/port-marks/{switch_id}")
    async def marks(switch_id: str, user=Depends(admin)):
        return await marks_shown(switch_id)

    @app.post("/api/port-marks", dependencies=[Depends(same_origin)])
    async def marks_save(body: Marks, request: Request, user=Depends(admin)):
        if not cfg.switch(body.switch_id):
            raise HTTPException(404, "unknown switch")
        try:
            numbers = config.parse_ports(body.ports.strip()) or ()
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if not all(1 <= n <= 1024 for n in numbers):
            raise HTTPException(422, "ports are numbers from 1, e.g. 1-12, 14")
        await run(state["store"].port_marks_set, body.switch_id, set(numbers))
        request.state.journal_detail = f"{body.switch_id}: {body.ports.strip() or 'none'}"
        return await marks_shown(body.switch_id)

    @app.get("/api/events")
    async def events(switch_id: str = "", limit: int = 200, user=Depends(require_user)):
        m = monitor()
        await m.flush()
        return {"events": await run(events_for, state["store"], cfg, user, m.uplinks, switch_id,
                                    min(max(limit, 1), 500))}
