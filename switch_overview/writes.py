"""Writes to a switch: PoE off and on again at one port (to restart what hangs on it), and the LEDs
(blink them to find the switch; dark mode), where the firmware has them.

Security: off until an administrator enters a write user and switches it on for single switches
(both ask for the own password). Administrators only. SNMPv3 with authentication AND encryption,
with a user of its own. This module sets only pethPsePortAdminEnable and the three LED modes; patching.py, baseline.py,
portadmin.py and portops.py write through the same session and name what they set.
A switch is bound to the address it had when writes were switched on. PoE is refused on links to known
switches and on link aggregations.

The baseline page (baseline.py) writes through the same user and the same per-switch switch: the settings an
administrator ticks to be corrected, and "save configuration".

Nothing must stay off by accident: before power goes off or LEDs start to blink, that is noted as
pending, "on" (for LEDs: what was set before) is retried and read back, and what is still pending
after a crash or restart is put back.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

from . import auth as authmod, config, journal, neighbors, settings, snmp

log = logging.getLogger("switch_overview.writes")

KEY, PENDING = "writes", "poe_pending"
AUTH = ("SHA", "SHA224", "SHA256", "SHA384", "SHA512")
PRIV = ("AES", "AES192", "AES256", "AES192C", "AES256C")
DEFAULTS: dict[str, Any] = {"user": "", "auth": "SHA512", "priv": "AES", "sealed": "", "switches": {}, "off_s": 0}

ADMIN_OID = "1.3.6.1.2.1.105.1.1.1.3.1."     # pethPsePortAdminEnable.1.<port>: 1 = on, 2 = off
STATUS_OID = "1.3.6.1.2.1.105.1.1.1.6.1."    # pethPsePortDetectionStatus.1.<port>: 3 = delivering power
ON, OFF, DELIVERING = 1, 2, 3
MODELS = ("M4250",)     # where port N is known to be PoE index 1.N; other series number differently

OFF_S = 5
ON_TRIES, ON_WAIT_S = 5, 2
WATCH_S, WATCH_EVERY_S = 40, 2
RECOVER_EVERY_S, RECOVER_FOR_S = 30, 600
LOCATE_S, BLINK_S = 10, 2.0     # blinking: how long, and how long one state (timed from the start of its write)
IDLE_S, MAX_LINKS, WARM_EVERY_S = 120, 16, 60       # a session is kept this long without use; at most this many; warm-up spacing
MAX_TRACE = 60
LEDS = "leds"           # what a job or a pending entry is about, instead of a port number


def load(values: dict[str, str]) -> dict[str, Any]:
    try:
        stored = json.loads(values.get(KEY) or "{}")
    except ValueError:
        stored = {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def credentials(database: str, values: dict[str, Any]) -> dict[str, str] | None:
    if not (values["user"] and values["sealed"]) or values["auth"] not in AUTH or values["priv"] not in PRIV:
        return None
    try:
        found = settings.unseal(database, values["sealed"])
    except Exception:               # another otp.key: they have to be typed again
        log.warning("the passwords of the write user cannot be read (otp.key changed): enter them again")
        return None
    if not (found.get("auth_key") and found.get("priv_key")):
        return None
    return {"user": values["user"], "auth": values["auth"], "priv": values["priv"], **found}


def own_credentials(sw: config.SwitchCfg) -> dict[str, str] | None:
    """The switch's own SNMPv3 access (the one it is read with), if it can be used to write: authentication AND
    encryption. One user for reading and writing; a switch still on v2c has none."""
    c = sw.snmp
    if c.version != "3" or not c.user or c.auth_protocol == "none" or c.priv_protocol == "none" or not (c.auth_key and c.priv_key):
        return None
    return {"user": c.user, "auth": c.auth_protocol, "priv": c.priv_protocol, "auth_key": c.auth_key, "priv_key": c.priv_key}


def credentials_for(database: str, values: dict[str, Any], sw: config.SwitchCfg) -> dict[str, str] | None:
    """What a write to this switch uses: its own v3 access; else the system-wide write user (until the switch is on v3)."""
    return own_credentials(sw) or credentials(database, values)


def _finger(sw: config.SwitchCfg, creds: dict[str, str]) -> tuple:
    """What a session was made for: another address or other credentials need a new one."""
    keys = hashlib.sha256(f"{creds['auth_key']}\0{creds['priv_key']}".encode()).hexdigest()
    return (sw.host, sw.snmp.port, creds["user"], creds["auth"], creds["priv"], keys)


class _Link:
    """One SNMPv3 session to one switch, kept for a little while: engine discovery, time sync and key
    derivation are paid once, not for every set. Used only from the SNMP worker's event loop."""

    def __init__(self, sw: config.SwitchCfg, creds: dict[str, str]):
        self.finger = _finger(sw, creds)
        self.host, self.port = sw.host, sw.snmp.port
        self.user = hl.UsmUserData(creds["user"], creds["auth_key"], creds["priv_key"],
                                   authProtocol=snmp._AUTH[creds["auth"]], privProtocol=snmp._PRIV[creds["priv"]])
        self.engine = hl.SnmpEngine()        # its own: never shares keys or caches with the polling user
        self.target = None
        self.lock = asyncio.Lock()           # one request at a time on a session
        self.requests = 0                    # made on it so far: a session that was used can have gone stale
        self.used = time.monotonic()

    async def open(self) -> None:
        self.target = await hl.UdpTransportTarget.create((self.host, self.port), timeout=3, retries=1)

    async def ask(self, command, *binds):
        err, status, _, out = await command(self.engine, self.user, self.target, hl.ContextData(), *binds)
        if err or status:
            raise ConnectionError(snmp.explain(Exception(str(err or status.prettyPrint()))))
        return out

    def close(self) -> None:
        try:
            self.engine.close_dispatcher()
        except Exception:
            log.debug("closing a session", exc_info=True)


_links: dict[str, _Link] = {}
_reaper: asyncio.TimerHandle | None = None


def _drop(sid: str) -> None:
    link = _links.pop(sid, None)
    if link:
        link.close()


def _reap() -> None:
    global _reaper
    _reaper = None
    now = time.monotonic()
    for sid, link in list(_links.items()):
        if now - link.used > IDLE_S and not link.lock.locked():
            _drop(sid)
    if _links:
        _reaper = asyncio.get_running_loop().call_later(IDLE_S / 2, _reap)


async def _link(sw: config.SwitchCfg, creds: dict[str, str]) -> _Link:
    global _reaper
    link = _links.get(sw.id)
    if link and link.finger != _finger(sw, creds):
        _drop(sw.id)                          # another address or other credentials: a new session
        link = None
    if link is None:
        while len(_links) >= MAX_LINKS:
            _drop(min(_links, key=lambda k: _links[k].used))
        link = _Link(sw, creds)
        await link.open()
        _links[sw.id] = link
    link.used = time.monotonic()
    if _reaper is None:
        _reaper = asyncio.get_running_loop().call_later(IDLE_S / 2, _reap)
    return link


async def _exchange(sw: config.SwitchCfg, creds: dict[str, str], oids: list[str], values: list[int] | None,
                    verify: bool = True) -> list[Any]:
    """Sets the objects if values are given, then reads them (verify False: the answer to the set is enough).
    A kept session can have gone stale (the switch restarted, the time window passed): then one new session is tried.
    Setting the same value twice changes nothing, so trying again is safe."""
    for attempt in (0, 1):
        link = await _link(sw, creds)
        reused = getattr(link, "requests", 0) > 0
        try:
            async with link.lock:
                link.requests = getattr(link, "requests", 0) + 1
                if values is not None:
                    await link.ask(hl.set_cmd, *[hl.ObjectType(hl.ObjectIdentity(o), v2c.Integer(v)) for o, v in zip(oids, values)])
                    if not verify:
                        return list(values)
                out = await link.ask(hl.get_cmd, *[hl.ObjectType(hl.ObjectIdentity(o)) for o in oids])
                return [snmp._val(v) for _, v in out]
        except ConnectionError:
            _drop(sw.id)                      # the next request starts a clean session
            if not (reused and attempt == 0):
                raise
            log.info("%s: the kept session failed, trying a new one", sw.id)
        except BaseException:
            _drop(sw.id)
            raise
    raise ConnectionError("no answer")        # not reached


async def poe_port(sw: config.SwitchCfg, creds: dict[str, str], port: int, value: int | None) -> tuple[int, int]:
    """Sets PoE of one port on or off (value None: only reads). -> (admin state, detection status)"""
    if value not in (None, ON, OFF) or not 1 <= port <= 1024:
        raise ValueError("not a PoE request")
    oids = [f"{ADMIN_OID}{port}", f"{STATUS_OID}{port}"]
    found = await _exchange(sw, creds, oids, None if value is None else [value])
    if len(found) != 2 or not all(isinstance(v, int) for v in found):
        raise ConnectionError("the switch has no PoE values for this port")
    return found[0], found[1]


async def led_modes(sw: config.SwitchCfg, creds: dict[str, str], values: list[int] | None) -> list[int]:
    """Sets system, port and PoE LEDs on (1) or off (0); values None: only reads. -> the three modes"""
    if values is not None and (len(values) != 3 or any(v not in (0, 1) for v in values)):
        raise ValueError("not an LED request")
    found = await _exchange(sw, creds, list(snmp.LED_OIDS), values)
    if len(found) != 3 or not all(v in (0, 1) for v in found):
        raise ConnectionError("this switch has no LED control: it needs a newer firmware")
    return found


async def led_flip(sw: config.SwitchCfg, creds: dict[str, str], values: list[int]) -> list[int]:
    """Sets the three LEDs and does not read them back: for blinking, where the answer to the set is the proof."""
    if len(values) != 3 or any(v not in (0, 1) for v in values):
        raise ValueError("not an LED request")
    await _exchange(sw, creds, list(snmp.LED_OIDS), values, verify=False)
    return list(values)


async def warm(sw: config.SwitchCfg, creds: dict[str, str]) -> None:
    """Opens the session with one harmless read, so the next write does not wait for the handshake."""
    await _exchange(sw, creds, [snmp.SYS_UPTIME], None)


class Refused(Exception):
    def __init__(self, code: int, text: str):
        self.code, self.text = code, text


class Cycler:
    """Runs the writes, one per switch at a time, and looks after what has to be put back."""

    def __init__(self, state: dict[str, Any], cfg: config.AppCfg, io, led_io=None, flip_io=None, warm_io=None):
        self.state, self.cfg, self.io, self.led_io = state, cfg, io, led_io
        self.flip_io = flip_io or led_io             # blinking sets without reading back; a stand-in does both
        self.warm_io = warm_io                       # opens the session when an administrator opens the switch
        self.warmed: dict[str, float] = {}
        self.jobs: dict[tuple[str, int | str], dict[str, Any]] = {}      # what the page is told
        self.busy: set[str] = set()                                # switch ids
        self.leds_now: dict[str, list[int]] = {}                   # just set by us, until the switch has been read again
        self.tasks: set[asyncio.Task] = set()
        self.pending: dict[str, dict[str, Any]] = {}               # "switch|port" -> {host, at}
        self.lock = asyncio.Lock()                                 # writes of the pending list

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def start(self) -> None:
        values = await asyncio.to_thread(self.state["store"].settings_get)
        try:
            self.pending = dict(json.loads(values.get(PENDING) or "{}"))
        except ValueError:
            self.pending = {}
        for key, entry in list(self.pending.items()):
            sid, _, what = key.rpartition("|")
            restore = entry.get("restore") if isinstance(entry, dict) else None
            fits = (isinstance(restore, list) and len(restore) == 3 and all(v in (0, 1) for v in restore)) if what == LEDS \
                else what.isdigit() and isinstance(entry, dict)
            if not fits:
                log.error("unreadable note about an unfinished write dropped: %s", key[:100])
                await self._note(key, None)
                continue
            self.busy.add(sid)
            self._spawn(self._recover(sid, what if what == LEDS else int(what)))

    async def stop(self) -> None:
        tasks = list(self.tasks)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _note(self, key: str, entry: dict[str, Any] | None) -> None:
        async with self.lock:
            if entry:
                self.pending[key] = entry
            elif self.pending.pop(key, None) is None:
                return
            await asyncio.to_thread(self.state["store"].settings_set,
                                    {PENDING: json.dumps(self.pending) if self.pending else ""})

    async def ready(self, sid: str) -> tuple[config.SwitchCfg, dict[str, str]]:
        """Everything that has to hold before anything is written to this switch; raises Refused."""
        store = self.state["store"]
        sw = self.cfg.switch(sid)
        if not sw or sw.kind != "switch":
            raise Refused(404, "unknown switch")
        if self.cfg.demo:
            raise Refused(409, "demo mode: there are no switches to write to")
        if sid in self.cfg.disabled:
            raise Refused(409, "this switch is disabled")
        values = load(await asyncio.to_thread(store.settings_get))
        if values["switches"].get(sid) != sw.host:
            raise Refused(403, "writing is not switched on for this switch")
        creds = await asyncio.to_thread(credentials_for, self.cfg.database, values, sw)
        if not creds:
            raise Refused(409, "no SNMPv3 access with encryption for this switch, and no write user: set the switch to v3 or enter a write user in the settings")
        return sw, creds

    async def check(self, sid: str, port: int) -> tuple[config.SwitchCfg, dict[str, str]]:
        """Everything that has to hold before power is touched; raises Refused."""
        sw, creds = await self.ready(sid)
        store = self.state["store"]
        from . import live                      # here: live.py builds on this module
        # asked now: what is plugged in may have changed since the last poll
        snap, by_number = await live.ports(self.state, sw, [port])
        if not str(snap.get("model") or "").upper().startswith(MODELS):
            raise Refused(409, "restarting PoE has not been tried on this switch model yet")
        found = by_number.get(port)
        if not found or not found.get("poe"):
            raise Refused(404, "this port has no PoE")
        if found.get("admin") == "down":
            raise Refused(409, "this port is disabled")
        if found.get("poe") != "delivering":
            raise Refused(409, "this port is not delivering power")
        if found.get("lag"):
            raise Refused(409, "this port is part of a link aggregation")
        names = neighbors.names_of(await asyncio.to_thread(store.snapshots_all))
        remembered = (await asyncio.to_thread(store.uplink_ports_all)).get(sid, {}).get(port)
        if remembered or any(neighbors.known_switch(self.cfg, sid, n, names) for n in neighbors.of(found)):
            raise Refused(409, "this port is a link to another switch")
        return sw, creds

    async def plan_many(self, sid: str, ports: list[int]) -> tuple[config.SwitchCfg, dict[str, str], list[dict[str, Any]]]:
        """Several ports at once: one row per port; "skip" says why a port is left out."""
        from . import live                      # here: live.py builds on this module
        sw, creds = await self.ready(sid)
        store = self.state["store"]
        snap, by_number = await live.ports(self.state, sw, ports)
        if not str(snap.get("model") or "").upper().startswith(MODELS):
            raise Refused(409, "restarting PoE has not been tried on this switch model yet")
        names = neighbors.names_of(await asyncio.to_thread(store.snapshots_all))
        remembered = (await asyncio.to_thread(store.uplink_ports_all)).get(sid, {})
        rows = []
        for port in ports:
            found = by_number.get(port) or {}
            skip = ("this port has no PoE" if not found.get("poe") else
                    "the port is disabled" if found.get("admin") == "down" else
                    "part of a link aggregation" if found.get("lag") else
                    "a link to another switch" if remembered.get(port) or any(
                        neighbors.known_switch(self.cfg, sid, n, names) for n in neighbors.of(found)) else
                    "PoE is switched off: it is left that way" if found.get("poe") == "disabled" else
                    "not delivering power" if found.get("poe") != "delivering" else "")
            rows.append({"port": port, "name": found.get("name") or str(port), "skip": skip})
        return sw, creds, rows

    async def begin_many(self, sid: str, ports: list[int], user: dict[str, Any], origin: str) -> list[dict[str, Any]]:
        """One port after the other, each as a single restart (power is put back also after an error or a crash)."""
        if sid in self.busy:
            raise Refused(409, "a PoE restart is running on this switch: wait for it")
        self.busy.add(sid)
        try:
            sw, creds, rows = await self.plan_many(sid, ports)
            todo = [r["port"] for r in rows if not r["skip"]]
            if not todo:
                raise Refused(409, "none of these ports can be restarted")
            off_s = load(await asyncio.to_thread(self.state["store"].settings_get))["off_s"] or OFF_S
        except BaseException:
            self.busy.discard(sid)
            raise
        for key in [k for k in self.jobs if k[0] == sid and isinstance(k[1], int)]:
            del self.jobs[key]
        for port in todo:
            self.jobs[sid, port] = {"state": "waiting", "text": "Waiting …"}
        self._spawn(self._many(sw, creds, todo, off_s, user, origin))
        return rows

    async def _many(self, sw: config.SwitchCfg, creds: dict[str, str], ports: list[int], off_s: int,
                    user: dict[str, Any], origin: str) -> None:
        stuck = False
        try:
            for port in ports:
                self.busy.add(sw.id)                      # each single restart frees the switch when it ends
                try:
                    admin, _ = await self.io(sw, creds, port, None)
                    if admin != ON:
                        self.jobs[sw.id, port] = {"state": "failed", "text": "PoE is switched off on this port: left that way"}
                        continue
                except ConnectionError as exc:
                    self.jobs[sw.id, port] = {"state": "failed", "text": f"Not restarted: {exc}"}
                    continue
                await self._note(f"{sw.id}|{port}", {"host": sw.host, "at": time.time()})
                self.jobs[sw.id, port] = {"state": "running", "text": "PoE is off …"}
                await self._cycle(sw, creds, port, user, origin, off_s)
                if (stuck := self.jobs[sw.id, port]["state"] == "stuck"):       # busy until its power is back
                    return
        finally:
            for port in ports:
                if self.jobs[sw.id, port]["state"] == "waiting":
                    self.jobs[sw.id, port] = {"state": "failed", "text": "Not restarted"}
            if not stuck:
                self.busy.discard(sw.id)

    async def begin(self, sid: str, port: int, user: dict[str, Any], origin: str) -> None:
        if sid in self.busy:
            raise Refused(409, "a PoE restart is running on this switch: wait for it")
        self.busy.add(sid)
        try:
            sw, creds = await self.check(sid, port)
            try:
                admin, _ = await self.io(sw, creds, port, None)
            except ConnectionError as exc:
                raise Refused(502, f"the write user could not read the port: {exc}")
            if admin != ON:
                raise Refused(409, "PoE is switched off on this port: it is left that way")
            await self._note(f"{sid}|{port}", {"host": sw.host, "at": time.time()})
        except BaseException:
            self.busy.discard(sid)
            raise
        self.jobs[sid, port] = {"state": "running", "text": "PoE is off …"}
        off_s = load(await asyncio.to_thread(self.state["store"].settings_get))["off_s"] or OFF_S
        self._spawn(self._cycle(sw, creds, port, user, origin, off_s))

    def warm(self, sid: str) -> None:
        """An administrator opened a switch that has actions: open the session now, in the background."""
        if not self.warm_io or sid in self.busy or time.monotonic() - self.warmed.get(sid, -WARM_EVERY_S) < WARM_EVERY_S:
            return
        self.warmed[sid] = time.monotonic()
        self._spawn(self._warm(sid))

    async def _warm(self, sid: str) -> None:
        try:
            sw, creds = await self.ready(sid)
            await self.warm_io(sw, creds)
        except (Refused, ConnectionError) as exc:
            log.debug("%s: session not opened: %s", sid, exc)
        except Exception:
            log.debug("%s: session not opened", sid, exc_info=True)

    async def locate(self, sid: str, user: dict[str, Any], origin: str) -> None:
        if sid in self.busy:
            raise Refused(409, "something else is running on this switch: wait for it")
        self.busy.add(sid)
        try:
            sw, creds = await self.ready(sid)
            try:
                before = await self.led_io(sw, creds, None)
            except ConnectionError as exc:
                raise Refused(502, f"the write user could not read the LEDs: {exc}")
            await self._note(f"{sid}|{LEDS}", {"host": sw.host, "at": time.time(), "restore": before})
        except BaseException:
            self.busy.discard(sid)
            raise
        self.jobs[sid, LEDS] = {"state": "running", "text": "Blinking …"}
        self._spawn(self._blink(sw, creds, before, user, origin))

    async def _restore(self, sw: config.SwitchCfg, creds: dict[str, str], values: list[int]) -> bool:
        for attempt in range(ON_TRIES):
            if attempt:
                await asyncio.sleep(ON_WAIT_S)
            try:
                if await self.led_io(sw, creds, values) == values:
                    return True
            except ConnectionError as exc:
                log.warning("%s: LEDs back, attempt %d: %s", sw.id, attempt + 1, exc)
        return False

    async def _blink(self, sw: config.SwitchCfg, creds: dict[str, str], before: list[int],
                     user: dict[str, Any], origin: str) -> None:
        problem, back, n = "", False, 0
        try:
            trace = self.jobs[sw.id, LEDS].setdefault("trace", [])
            try:
                begun = time.monotonic()
                deadline, value, n = begun + LOCATE_S, 0 if any(before) else 1, 0
                while time.monotonic() < deadline:
                    t0 = time.monotonic()
                    await self.flip_io(sw, creds, [value] * 3)
                    took = time.monotonic() - t0
                    n += 1
                    if len(trace) < MAX_TRACE:
                        trace.append(f"{t0 - begun:5.1f} s  LEDs {'on' if value else 'off'}: the switch answered in {took:.2f} s")
                    value = 1 - value
                    await asyncio.sleep(max(0.0, BLINK_S - took))        # one state lasts BLINK_S, whatever the write took
                trace.append(f"{time.monotonic() - begun:5.1f} s  {n} changes in {LOCATE_S} s")
            except ConnectionError as exc:
                problem = str(exc)
                trace.append(f"       ERROR: {problem}")
            t0 = time.monotonic()
            back = await self._restore(sw, creds, before)
            trace.append(f"       LEDs set back: {'ok' if back else 'FAILED'} in {time.monotonic() - t0:.2f} s")
        except asyncio.CancelledError:          # the app is stopping
            if await asyncio.shield(self._restore(sw, creds, before)):
                await self._note(f"{sw.id}|{LEDS}", None)
            raise
        except Exception:
            log.exception("%s: locate failed", sw.id)
            problem = "internal error, see the server log"
            back = await self._restore(sw, creds, before)

        job = self.jobs[sw.id, LEDS]
        if not back:
            job.update(state="stuck", text="The LEDs could not be set back. The app keeps trying for 10 minutes.")
            await self._record(user, origin, sw, "locate", "", "the LEDs could NOT be set back")
            self._spawn(self._recover(sw.id, LEDS))
            return
        try:
            await self._note(f"{sw.id}|{LEDS}", None)
            self._leds_are(sw, list(before))             # a poll during the blinking has stored the wrong LEDs
            job.update(state="failed" if problem else "done",
                       text=f"Stopped, the LEDs are as before: {problem}" if problem else f"Done: the LEDs changed {n} times in {LOCATE_S} seconds and are as before.")
            await self._record(user, origin, sw, "locate", "", f"failed: {problem}" if problem else "blinked")
        finally:
            self.busy.discard(sw.id)

    async def _reread(self, sw: config.SwitchCfg, values: list[int]) -> None:
        """After LEDs were set: what is stored catches up, without anybody waiting for a full read of the switch."""
        try:
            if poller := self.state.get("poller"):
                await poller.poll(sw)
        except Exception:
            log.exception("%s: poll after setting the LEDs", sw.id)
        finally:
            if self.leds_now.get(sw.id) is values:
                del self.leds_now[sw.id]

    def _leds_are(self, sw: config.SwitchCfg, values: list[int]) -> None:
        self.leds_now[sw.id] = values
        self._spawn(self._reread(sw, values))

    async def dark(self, sid: str, on: bool, user: dict[str, Any], origin: str) -> None:
        if sid in self.busy:
            raise Refused(409, "something else is running on this switch: wait for it")
        self.busy.add(sid)
        try:
            sw, creds = await self.ready(sid)
            want = [0, 0, 0] if on else [1, 1, 1]
            try:
                if await self.led_io(sw, creds, want) != want:
                    raise ConnectionError("the switch did not take the change")
            except ConnectionError as exc:
                await self._record(user, origin, sw, "dark_mode", "", f"{'on' if on else 'off'} failed: {exc}")
                raise Refused(502, str(exc))
            self.jobs.pop((sid, LEDS), None)
            self._leds_are(sw, want)
            await self._record(user, origin, sw, "dark_mode", "", "on" if on else "off")
        finally:
            self.busy.discard(sid)

    async def _switch_on(self, sw: config.SwitchCfg, creds: dict[str, str], port: int) -> bool:
        for attempt in range(ON_TRIES):
            if attempt:
                await asyncio.sleep(ON_WAIT_S)
            try:
                if (await self.io(sw, creds, port, ON))[0] == ON:
                    return True
            except ConnectionError as exc:
                log.warning("%s port %d: PoE on, attempt %d: %s", sw.id, port, attempt + 1, exc)
        return False

    async def _cycle(self, sw: config.SwitchCfg, creds: dict[str, str], port: int,
                     user: dict[str, Any], origin: str, off_s: int | None = None) -> None:
        key, job = (sw.id, port), self.jobs[sw.id, port]
        problem, on = "", False
        try:
            try:
                if (await self.io(sw, creds, port, OFF))[0] != OFF:
                    problem = "the switch did not take the change"
                else:
                    await asyncio.sleep(OFF_S if off_s is None else off_s)
            except ConnectionError as exc:
                problem = str(exc)
            # also after an error: an "off" without an answer may have arrived
            on = await self._switch_on(sw, creds, port)
        except asyncio.CancelledError:          # the app is stopping: power first
            if await asyncio.shield(self._switch_on(sw, creds, port)):
                await self._note(f"{sw.id}|{port}", None)
            raise
        except Exception:
            log.exception("%s port %d: PoE restart failed", sw.id, port)
            problem = "internal error, see the server log"
            on = await self._switch_on(sw, creds, port)

        if not on:
            job.update(state="stuck", text="PoE could not be switched on again. Check the port now, in the switch's web UI. "
                                           "The app keeps trying for 10 minutes.")
            log.error("%s port %d: PoE could not be switched on again", sw.id, port)
            await self._record(user, origin, sw, "poe_restart", f" {port}", "could NOT be switched on again")
            self._spawn(self._recover(sw.id, port))        # keeps the switch busy until it is done
            return
        try:
            await self._note(f"{sw.id}|{port}", None)
            if problem:
                job.update(state="failed", text=f"Not restarted, PoE is on: {problem}")
                await self._record(user, origin, sw, "poe_restart", f" {port}", f"failed, PoE is on: {problem}")
                return
            await self._record(user, origin, sw, "poe_restart", f" {port}", "restarted")
            job["text"] = "PoE is on, waiting for the device to draw power …"
            deadline = time.monotonic() + WATCH_S
            while True:
                try:
                    if (await self.io(sw, creds, port, None))[1] == DELIVERING:
                        job.update(state="done", text="Restarted: the port delivers power again.")
                        break
                except ConnectionError:
                    pass
                if time.monotonic() >= deadline:
                    job.update(state="quiet", text="PoE is on again, but no device draws power yet.")
                    break
                await asyncio.sleep(WATCH_EVERY_S)
        finally:
            self.busy.discard(sw.id)

    async def _record(self, user: dict[str, Any], origin: str, sw: config.SwitchCfg, action: str, where: str,
                      what: str) -> None:
        log.warning("user %s: %s on %s%s: %s", user["username"], action, sw.id, where, what)
        await asyncio.to_thread(journal.record, self.state["store"], user, action, f"{sw.id}{where}",
                                f"from {origin}: {what}")

    async def _recover(self, sid: str, what: int | str) -> None:
        """A port that may still be off, or LEDs that may still be changed: put back as soon as the switch takes it."""
        key = f"{sid}|{what}"
        deadline = time.monotonic() + RECOVER_FOR_S
        try:
            while key in self.pending:
                sw = self.cfg.switch(sid)
                values = load(await asyncio.to_thread(self.state["store"].settings_get))
                creds = await asyncio.to_thread(credentials_for, self.cfg.database, values, sw) if sw else None
                if sw and creds and sw.host == self.pending[key].get("host"):
                    try:
                        if what == LEDS:
                            values_before = self.pending[key]["restore"]
                            back = await self.led_io(sw, creds, values_before) == values_before
                        else:
                            back = (await self.io(sw, creds, what, ON))[0] == ON
                        if back:
                            log.warning("%s %s: put back", sid, what)
                            await self._note(key, None)
                            if what == LEDS and (poller := self.state.get("poller")):
                                await poller.poll(sw)
                            self.jobs[sid, what] = {"state": "quiet", "text": "The LEDs are as before." if what == LEDS else "PoE is on again."}
                            return
                    except ConnectionError as exc:
                        log.warning("%s %s: still not put back: %s", sid, what, exc)
                if time.monotonic() >= deadline:
                    # given up: much later, "on" could undo what somebody decided by hand
                    log.error("%s %s: not put back within %d minutes, giving up", sid, what, RECOVER_FOR_S // 60)
                    await self._note(key, None)
                    return
                await asyncio.sleep(RECOVER_EVERY_S)
        finally:
            if not self.unsettled(sid):          # another port of the switch may still be recovering
                self.busy.discard(sid)

    def unsettled(self, sid: str) -> bool:
        return any(k.startswith(f"{sid}|") for k in self.pending)


# --- API -----------------------------------------------------------------------------------
class WriteSettings(BaseModel):
    model_config = {"extra": "forbid"}
    user: str = Field("", max_length=32)
    auth: str = "SHA512"
    priv: str = "AES"
    auth_key: str = Field("", max_length=128)        # "" = keep the stored one
    priv_key: str = Field("", max_length=128)
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


class OffTime(BaseModel):
    model_config = {"extra": "forbid"}
    seconds: int = Field(ge=2, le=60)


class DarkMode(BaseModel):
    model_config = {"extra": "forbid"}
    on: bool


class SwitchWrites(BaseModel):
    model_config = {"extra": "forbid"}
    switch_id: str = Field(min_length=1, max_length=255)
    enabled: bool
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, confirm, same_origin) -> None:
    run = asyncio.to_thread
    saving = asyncio.Lock()

    async def current() -> dict[str, Any]:
        return load(await run(state["store"].settings_get))

    def shown(values: dict[str, Any]) -> dict[str, Any]:
        on = [s.name for s in cfg.all_switches() if values["switches"].get(s.id) == s.host]
        return {"user": values["user"], "auth": values["auth"], "priv": values["priv"], "has_keys": bool(values["sealed"]),
                "choices": {"auth": AUTH, "priv": PRIV}, "switches": on, "off_s": values["off_s"] or OFF_S}

    @app.get("/api/writes")
    async def settings_shown(user=Depends(admin)):
        return shown(await current())

    @app.post("/api/writes", dependencies=[Depends(same_origin)])
    async def settings_save(body: WriteSettings, request: Request, user=Depends(admin)):
        await confirm(user, body.own_password)
        if body.auth not in AUTH or body.priv not in PRIV:
            raise HTTPException(422, "unknown protocol")
        name = body.user.strip()
        if not name.isprintable():
            raise HTTPException(422, "the user name has characters a switch cannot take")
        for key in (body.auth_key, body.priv_key):
            if key and len(key) < 8:
                raise HTTPException(422, "passwords have at least 8 characters")
        async with saving:
            values = await current()
            sealed = ""
            if name:
                old = await run(credentials, cfg.database, values) or {}
                keys = {"auth_key": body.auth_key or old.get("auth_key"), "priv_key": body.priv_key or old.get("priv_key")}
                if not all(keys.values()):
                    raise HTTPException(422, "a user name and both passwords are needed")
                sealed = settings.seal(cfg.database, keys)
            values.update(user=name, auth=body.auth, priv=body.priv, sealed=sealed)
            await run(state["store"].settings_set, {KEY: json.dumps(values)})
        request.state.journal_detail = "set" if name else "removed"
        return shown(values)

    @app.post("/api/writes/off-time", dependencies=[Depends(same_origin)])
    async def off_time(body: OffTime, request: Request, user=Depends(admin)):
        async with saving:
            values = await current()
            if values["off_s"] != body.seconds:
                values["off_s"] = body.seconds
                await run(state["store"].settings_set, {KEY: json.dumps(values)})
        request.state.journal_detail = f"{body.seconds} s"
        return shown(values)

    @app.get("/api/writes/switch/{switch_id}")
    async def switch_shown(switch_id: str, user=Depends(admin)):
        sw = cfg.switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        values = await current()
        jobs = {port: job for (sid, port), job in state["poe"].jobs.items() if sid == switch_id}
        ready = bool(values["sealed"]) or own_credentials(sw) is not None
        if values["switches"].get(sw.id) == sw.host and ready:
            state["poe"].warm(sw.id)                   # the session is open when somebody clicks
        leds = state["poe"].leds_now.get(sw.id) or ((await state["store"].aget(sw.id) or {}).get("snapshot") or {}).get("leds")
        return {"enabled": values["switches"].get(sw.id) == sw.host, "ready": ready, "own_v3": own_credentials(sw) is not None, "jobs": jobs, "off_s": values["off_s"] or OFF_S,
                "leds": leds}

    @app.post("/api/writes/switch", dependencies=[Depends(same_origin)])
    async def switch_save(body: SwitchWrites, request: Request, user=Depends(admin)):
        if body.enabled:                        # switching it off asks nothing
            await confirm(user, body.own_password)
        sw = cfg.switch(body.switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        async with saving:
            values = await current()
            ready = bool(values["sealed"]) or own_credentials(sw) is not None
            if body.enabled and not ready:
                raise HTTPException(409, "this switch has no SNMPv3 access with encryption and there is no write user: set the switch to v3 first")
            if body.enabled:
                values["switches"][sw.id] = sw.host
            else:
                values["switches"].pop(sw.id, None)
            await run(state["store"].settings_set, {KEY: json.dumps(values)})
        request.state.journal_detail = f"{sw.id}: {'on' if body.enabled else 'off'}"
        return {"enabled": body.enabled, "ready": ready}

    @app.post("/api/switches/{switch_id}/ports/{port}/poe-restart", dependencies=[Depends(same_origin)])
    async def poe_restart(switch_id: str, port: int, request: Request, user=Depends(admin)):
        try:
            await state["poe"].begin(switch_id, port, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/locate", dependencies=[Depends(same_origin)])
    async def locate(switch_id: str, request: Request, user=Depends(admin)):
        try:
            await state["poe"].locate(switch_id, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/dark-mode", dependencies=[Depends(same_origin)])
    async def dark_mode(switch_id: str, body: DarkMode, request: Request, user=Depends(admin)):
        try:
            await state["poe"].dark(switch_id, body.on, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}
