"""Patching: access ports into another untagged VLAN, and saving the switch configuration.

On the rails of writes.py: administrators only, its write user and per-switch opt-in, one write at a
time per switch, tried models only. Only plain access ports are touched (one untagged VLAN, no tagged ones),
never links to switches or link aggregations, and only into a VLAN that is on the switch already. The
only objects ever set: the port's bit in dot1qVlanStaticEgressPorts and ...UntaggedPorts of the two
VLANs, dot1qPvid of the port, and agentSaveConfig = 1.

A job runs here on the server, so a phone that locks does not stop it halfway: patch and read back,
restart the chosen devices, save. It does not save if a port failed or PoE is not confirmed on. Ports
of a running job are noted; after a crash a half-moved port is put back at the next start.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

from . import config, journal, neighbors, snmp, writes
from .writes import Refused

log = logging.getLogger("switch_overview.patching")

UNSAVED, PENDING = "unsaved_patches", "patch_pending"
EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"
UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"
PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
BASE_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
SAVE = "1.3.6.1.4.1.4526.10.1.3.1.0"        # agentSaveConfig. Its neighbour .2.0 clears the configuration.
SAVE_STATE = "1.3.6.1.4.1.4526.10.1.3.11.0"
SAVED, SAVE_FAILED = 3, 4

WRITABLE = re.compile(rf"(?:{re.escape(EGRESS)}|{re.escape(UNTAGGED)}|{re.escape(PVID)})\.[1-9]\d{{0,3}}|{re.escape(SAVE)}")
MAX_PORTS = 64
GET_MAX = 20            # objects per request: a switch may refuse a big one
SAVE_POLL_S, SAVE_FOR_S = 0.5, 30
LLDP = (snmp.LLDP_REM_CHASSIS_ID, snmp.LLDP_REM_SYS_NAME, snmp.LLDP_REM_MAN_ADDR)


# --- the switch ----------------------------------------------------------------------------
class Device:
    """One SNMPv3 conversation with a switch, with the write user."""

    def __init__(self, sw: config.SwitchCfg, creds: dict[str, str]):
        self.sw = sw
        self.user = hl.UsmUserData(creds["user"], creds["auth_key"], creds["priv_key"],
                                   authProtocol=snmp._AUTH[creds["auth"]], privProtocol=snmp._PRIV[creds["priv"]])
        self.engine = hl.SnmpEngine()
        self.target = None

    async def open(self) -> None:
        self.target = await hl.UdpTransportTarget.create((self.sw.host, self.sw.snmp.port), timeout=4, retries=1)

    def close(self) -> None:
        self.engine.close_dispatcher()

    @staticmethod
    def _fail(err, status) -> ConnectionError:
        return ConnectionError(snmp.explain(Exception(str(err or status.prettyPrint()))))

    async def get(self, oids: list[str]) -> list[Any]:
        err, status, _, out = await hl.get_cmd(self.engine, self.user, self.target, hl.ContextData(),
                                               *[hl.ObjectType(hl.ObjectIdentity(o)) for o in oids])
        if err or status:
            raise self._fail(err, status)
        return [snmp._val(v) for _, v in out]

    async def walk(self, base: str) -> dict[str, Any]:
        found: dict[str, Any] = {}
        async for err, status, _, binds in hl.bulk_walk_cmd(self.engine, self.user, self.target, hl.ContextData(), 0, 25,
                                                            hl.ObjectType(hl.ObjectIdentity(base)), lexicographicMode=False):
            if err or status:
                raise self._fail(err, status)
            for name, value in binds:
                oid = str(name)
                if not oid.startswith(base + "."):
                    return found
                if (v := snmp._val(value)) is not None:
                    found[oid[len(base) + 1:]] = v
        return found

    async def set(self, values: list[tuple[str, Any]]) -> None:
        binds = []
        for oid, value in values:
            typed = (v2c.OctetString(value) if isinstance(value, bytes)
                     else v2c.Gauge32(value) if oid.startswith(PVID + ".") else v2c.Integer(value))
            binds.append(hl.ObjectType(hl.ObjectIdentity(oid), typed))
        err, status, _, _ = await hl.set_cmd(self.engine, self.user, self.target, hl.ContextData(), *binds)
        if err or status:
            raise self._fail(err, status)


async def _set(dev, values: list[tuple[str, Any]]) -> None:
    for oid, value in values:
        if not WRITABLE.fullmatch(oid) or (oid == SAVE and value != 1):
            raise ValueError(f"not an object this app writes: {oid}")
    await dev.set(values)


def has(bitmap: bytes, port: int) -> bool:
    i = port - 1
    return i // 8 < len(bitmap) and bool(bitmap[i // 8] & (0x80 >> i % 8))


def with_bit(bitmap: bytes, port: int, on: bool) -> bytes:
    out, i = bytearray(bitmap), port - 1
    if i // 8 >= len(out):
        raise ConnectionError("the switch's port list is too short for this port")
    if on:
        out[i // 8] |= 0x80 >> i % 8
    else:
        out[i // 8] &= ~(0x80 >> i % 8) & 0xFF
    return bytes(out)


async def get_many(dev, oids: list[str]) -> list[Any]:
    found: list[Any] = []
    for i in range(0, len(oids), GET_MAX):
        found += await dev.get(oids[i:i + GET_MAX])
    return found


async def tables(dev) -> tuple[dict[int, bytes], dict[int, bytes]]:
    egress = {int(k): v for k, v in (await dev.walk(EGRESS)).items() if k.isdigit() and isinstance(v, bytes)}
    untagged = {int(k): v for k, v in (await dev.walk(UNTAGGED)).items() if k.isdigit() and isinstance(v, bytes)}
    return egress, untagged


def of_port(egress: dict[int, bytes], untagged: dict[int, bytes], port: int) -> tuple[list[int], list[int]]:
    """-> (VLANs the port is untagged in, VLANs it is tagged in)"""
    u = sorted(v for v, b in untagged.items() if has(b, port))
    return u, sorted(v for v, b in egress.items() if has(b, port) and v not in u)


def others_changed(before: tuple[dict, dict], after: tuple[dict, dict], port: int) -> list[int]:
    """VLANs in which anything but this port's own bit is different."""
    found = set()
    for a, b in zip(before, after):
        for vid in a.keys() | b.keys():
            if vid not in a or vid not in b or with_bit(a[vid], port, False) != with_bit(b[vid], port, False):
                found.add(vid)
    return sorted(found)


async def move(dev, port: int, to: int) -> None:
    """Makes `to` the one untagged VLAN of the port, in the order tried on hardware. Reads first, so it
    also undoes, and finishes what was left half done. Raises unless the switch reports the result."""
    before = egress, untagged = await tables(dev)
    if to not in egress or to not in untagged:
        raise ConnectionError(f"VLAN {to} is not on the switch")
    if not (has(egress[to], port) and has(untagged[to], port)):
        await _set(dev, [(f"{EGRESS}.{to}", with_bit(egress[to], port, True)),
                         (f"{UNTAGGED}.{to}", with_bit(untagged[to], port, True))])
    if (await dev.get([f"{PVID}.{port}"]))[0] != to:
        await _set(dev, [(f"{PVID}.{port}", to)])
    egress, untagged = await tables(dev)
    for vid in of_port(egress, untagged, port)[0]:
        if vid != to:
            # read again right before: a port list is written as a whole
            e, u = await dev.get([f"{EGRESS}.{vid}", f"{UNTAGGED}.{vid}"])
            await _set(dev, [(f"{EGRESS}.{vid}", with_bit(e, port, False)), (f"{UNTAGGED}.{vid}", with_bit(u, port, False))])
    egress, untagged = await tables(dev)
    if of_port(egress, untagged, port) != ([to], []) or (await dev.get([f"{PVID}.{port}"]))[0] != to:
        raise ConnectionError("the switch does not report the port as asked")
    if changed := others_changed(before, (egress, untagged), port):
        raise ConnectionError(f"more than this port changed on the switch meanwhile (VLAN {', '.join(map(str, changed))}): "
                              "check it in the switch's web UI")


async def save(dev) -> None:
    await _set(dev, [(SAVE, 1)])
    deadline = time.monotonic() + SAVE_FOR_S
    while True:
        await asyncio.sleep(SAVE_POLL_S)
        state = (await dev.get([SAVE_STATE]))[0]
        if state == SAVED:
            return
        if state == SAVE_FAILED:
            raise ConnectionError("the switch says that saving failed")
        if time.monotonic() >= deadline:
            raise ConnectionError("the switch did not confirm the save")


async def on_device(sw: config.SwitchCfg, creds: dict[str, str], work):
    dev = Device(sw, creds)
    try:
        await dev.open()
        return await work(dev)
    finally:
        dev.close()


# --- what happened, for the debug console ----------------------------------------------------
class Trace:
    """Timed lines about one patch job, in memory only. Never credentials."""

    def __init__(self, what: str):
        self.id, self.begun, self.lines = str(time.time_ns()), time.monotonic(), []
        self.add(what)

    def add(self, text: str) -> None:
        if len(self.lines) < 1000:
            self.lines.append(f"{time.monotonic() - self.begun:6.1f}  {text}")


def describe(oid: str, value: Any) -> str:
    for base, what in ((EGRESS, "member ports"), (UNTAGGED, "untagged ports")):
        if oid.startswith(base + "."):
            return f"VLAN {oid.rsplit('.', 1)[1]}: write {what}"
    if oid.startswith(PVID + "."):
        return f"port {oid.rsplit('.', 1)[1]}: write PVID {value}"
    return "tell the switch to save" if oid == SAVE else oid


class Traced:
    """A device that writes down what is set on it, how long it took and what came back."""

    def __init__(self, dev, trace: Trace):
        self.dev, self.trace = dev, trace

    async def _timed(self, what: str, call, quiet: bool):
        begun = time.monotonic()
        try:
            result = await call
        except ConnectionError as exc:
            self.trace.add(f"  {what}: ERROR after {time.monotonic() - begun:.1f} s: {exc}")
            raise
        if not quiet:
            self.trace.add(f"  {what}: ok ({time.monotonic() - begun:.1f} s)")
        return result

    async def get(self, oids: list[str]) -> list[Any]:
        result = await self._timed("read", self.dev.get(oids), quiet=True)
        if oids == [SAVE_STATE]:
            words = {1: "not started", 2: "saving", 3: "complete", 4: "failed"}
            self.trace.add(f"  switch says: save {words.get(result[0], result[0])}")
        return result

    async def walk(self, base: str) -> dict[str, Any]:
        return await self._timed("read VLAN table", self.dev.walk(base), quiet=True)

    async def set(self, values: list[tuple[str, Any]]) -> None:
        await self._timed(" + ".join(describe(o, v) for o, v in values), self.dev.set(values), quiet=False)


# --- jobs ----------------------------------------------------------------------------------
class Patcher:
    def __init__(self, state: dict[str, Any], cfg: config.AppCfg, cycler: writes.Cycler, run):
        """run(sw, creds, work) -> await work(device), on the SNMP worker."""
        self.state, self.cfg, self.cycler, self.run = state, cfg, cycler, run
        self.busy = cycler.busy                      # one write per switch, whatever kind
        self.jobs: dict[str, dict[str, Any]] = {}    # switch -> what the page is told
        self.undoable: dict[str, dict[str, Any]] = {}
        self.unsaved: dict[str, list[dict[str, Any]]] = {}
        self.pending: dict[str, dict[str, Any]] = {}
        self.tasks: set[asyncio.Task] = set()
        self.lock = asyncio.Lock()
        self.traces: dict[str, Trace] = {}
        self.fresh: dict[str, dict[int, dict[str, Any]]] = {}    # VLANs of just patched ports, until the next full poll is in

    def overlay(self, sid: str, snapshot: dict[str, Any]) -> None:
        if now := self.fresh.get(sid):
            for p in snapshot.get("ports") or []:
                if p.get("port") in now:
                    p.update(now[p["port"]])

    async def _show(self, sw, creds, ports: list[int]) -> None:
        """What the page shows next: the VLANs of these ports, read now. The full poll follows on its own."""
        poller = self.state.get("poller")
        if not poller:
            return
        self._say(sw.id, "reading the new VLANs for the page")

        async def read(dev):
            egress, untagged = await tables(dev)
            pvids = await get_many(dev, [f"{PVID}.{p}" for p in ports])
            found = {}
            for port, pvid in zip(ports, pvids):
                u, t = of_port(egress, untagged, port)
                found[port] = {"untagged": u, "tagged": t, "pvid": pvid}
            return found

        try:
            now = await self._run(sw, creds, read)
        except Exception as exc:
            self._say(sw.id, f"that did not work ({exc}): full read instead")
            now = None
        if now is None:
            await poller.poll(sw)
            return
        self.fresh[sw.id] = now

        async def catch_up() -> None:
            try:
                await poller.poll(sw)        # waits for a poll that is running, so this one has begun after the patch
            except Exception:
                log.exception("%s: poll after a patch", sw.id)
            finally:
                if self.fresh.get(sw.id) is now:
                    del self.fresh[sw.id]

        self._spawn(catch_up())

    def _say(self, sid: str, text: str) -> None:
        if trace := self.traces.get(sid):
            trace.add(text)

    async def _run(self, sw, creds, work):
        trace = self.traces.get(sw.id)
        return await self.run(sw, creds, (lambda dev: work(Traced(dev, trace))) if trace else work)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def start(self) -> None:
        values = await asyncio.to_thread(self.state["store"].settings_get)

        def read(key: str) -> dict:
            try:
                found = json.loads(values.get(key) or "{}")
            except ValueError:
                return {}
            return found if isinstance(found, dict) else {}

        self.unsaved = {sid: [e for e in rows if isinstance(e, dict) and isinstance(e.get("port"), int)]
                        for sid, rows in read(UNSAVED).items() if isinstance(rows, list)}
        self.pending = read(PENDING)
        for sid, note in list(self.pending.items()):
            try:
                ok = all(int(p) > 0 and 0 < int(v["from"]) < 4095 and 0 < int(v["to"]) < 4095 for p, v in note["ports"].items())
            except (KeyError, TypeError, ValueError, AttributeError):
                ok = False
            if not ok:
                log.error("unreadable note about an unfinished patch dropped: %s", sid[:100])
                await self._note(sid, None)
                continue
            self.busy.add(sid)
            self._spawn(self._recover(sid))

    async def stop(self) -> None:
        tasks = list(self.tasks)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _note(self, sid: str, entry: dict[str, Any] | None) -> None:
        async with self.lock:
            if entry:
                self.pending[sid] = entry
            elif self.pending.pop(sid, None) is None:
                return
            await asyncio.to_thread(self.state["store"].settings_set,
                                    {PENDING: json.dumps(self.pending) if self.pending else ""})

    async def _changed(self, sid: str, done: list[dict[str, Any]], user: dict[str, Any] | None) -> None:
        """Ports that are now in another VLAN and not saved. One that is back where it was drops out."""
        if not done:
            return
        async with self.lock:
            rows = {e["port"]: e for e in self.unsaved.get(sid, [])}
            for item in done:
                first = rows.pop(item["port"], {}).get("from", item["from"])
                if first != item["to"]:
                    rows[item["port"]] = {"port": item["port"], "from": first, "to": item["to"], "at": time.time(),
                                          "by": user["username"] if user else "?", "source": user["source"] if user else ""}
            if rows:
                self.unsaved[sid] = [rows[p] for p in sorted(rows)]
            else:
                self.unsaved.pop(sid, None)
            await asyncio.to_thread(self.state["store"].settings_set, {UNSAVED: json.dumps(self.unsaved) if self.unsaved else ""})

    async def _saved(self, sid: str) -> None:
        async with self.lock:
            if self.unsaved.pop(sid, None) is not None:
                await asyncio.to_thread(self.state["store"].settings_set, {UNSAVED: json.dumps(self.unsaved) if self.unsaved else ""})

    async def _record(self, user, origin: str, action: str, target: str, what: str) -> None:
        log.warning("user %s: %s %s: %s", user["username"], action, target, what)
        await asyncio.to_thread(journal.record, self.state["store"], user, action, target, f"from {origin}: {what}")

    async def look(self, sid: str, sw, creds, ports: list[int], vlan: int | None) -> dict[str, Any]:
        """What the switch says now about these ports, and why one may not be patched."""
        store = self.state["store"]
        row = (await store.aget(sid)) or {}
        # The last poll says what the switch is and where its uplinks are. What can change under a port that is
        # about to be patched (VLANs, a neighbour, an aggregation) is read now, for these ports.
        usable = (row.get("snapshot") and not row.get("error")
                  and time.time() - (row.get("last_ok") or 0) < 2 * self.cfg.poll_interval_s)
        if not usable:
            if not await self.state["poller"].poll(sw):
                raise Refused(502, "the switch does not answer")
            row = (await store.aget(sid)) or {}
        snap = row.get("snapshot") or {}
        if not str(snap.get("model") or "").upper().startswith(writes.MODELS):
            raise Refused(409, "patching has not been tried on this switch model yet")

        async def read(dev):
            egress, untagged = await tables(dev)
            scalars = await get_many(dev, [f"{o}.{p}" for p in ports for o in (PVID, BASE_IFINDEX)])
            indexes = scalars[1::2]
            if not all(isinstance(i, int) for i in indexes):
                return egress, untagged, scalars[0::2], [None] * len(ports), [None] * len(ports), {}
            names = await get_many(dev, [f"{IF_NAME}.{i}" for i in indexes])
            attached = await get_many(dev, [f"{snmp.LAG_ATTACHED}.{i}" for i in indexes])
            lldp = snmp.lldp_neighbors({column: await dev.walk(column) for column in LLDP})
            admins = await get_many(dev, [f"{snmp.IF_ADMIN}.{i}" for i in indexes])
            now = [(lldp.get(i, []), a not in (None, 0, i) and isinstance(a, int), up == 2) for i, a, up in zip(indexes, attached, admins)]
            return egress, untagged, scalars[0::2], names, now, lldp

        try:
            egress, untagged, pvids, ifnames, live, _ = await self._run(sw, creds, read)
        except ConnectionError as exc:
            raise Refused(502, f"the write user could not read the ports: {exc}")
        if vlan is not None and (vlan not in egress or vlan not in untagged):
            raise Refused(409, f"VLAN {vlan} is not on this switch: set it up there first")

        known = neighbors.names_of(await asyncio.to_thread(store.snapshots_all))
        remembered = (await asyncio.to_thread(store.uplink_ports_all)).get(sid, {})
        by_port = {p.get("port"): p for p in snap.get("ports") or []}
        for port, now in zip(ports, live):
            if now is not None and port in by_port:
                seen_now, in_lag, off = now
                before = by_port[port]
                # what is read now can only add a reason to refuse: an empty answer does not clear a known neighbour
                by_port[port] = {**before, "neighbors": [*seen_now, *neighbors.of(before)],
                                 **({"lag": before.get("lag") or "lag"} if in_lag else {}), **({"admin": "down"} if off else {})}
        links = {n for n, p in by_port.items()
                 if remembered.get(n) or any(neighbors.known_switch(self.cfg, sid, x, known) for x in neighbors.of(p))}
        warning = ""
        if vlan is not None:
            checkable = [n for n in links if isinstance(n, int) and not by_port[n].get("lag")]
            if checkable and not any(has(egress[vlan], n) for n in checkable):
                if any(by_port[n].get("lag") for n in links):
                    warning = f"Could not check that VLAN {vlan} is on the uplink (link aggregation)."
                else:
                    raise Refused(409, f"VLAN {vlan} is not on the uplink of this switch: set it up there first")
            elif not checkable:
                warning = f"Could not check that VLAN {vlan} is on the uplink (no uplink known)."

        found = []
        for port, pvid, ifname in zip(ports, pvids, ifnames):
            p = by_port.get(port)
            u, t = of_port(egress, untagged, port)
            reason = ""
            if not p or not isinstance(ifname, bytes) or snmp.text(ifname) != f"0/{port}":
                reason = "not a port that can be patched"
            elif p.get("admin") == "down":
                reason = "the port is disabled"
            elif p.get("lag"):
                reason = "part of a link aggregation"
            elif port in links:
                reason = "a link to another switch"
            elif t:
                reason = "has tagged VLANs"
            elif len(u) != 1 or u[0] != pvid:
                reason = "not a plain access port (PVID and untagged VLAN differ)"
            seen = dict.fromkeys(x.get("sys_name") or x.get("address") or "" for x in neighbors.of(p or {}))
            found.append({"port": port, "alias": (p or {}).get("alias") or "", "now": u[0] if len(u) == 1 else None,
                          "ok": not reason, "reason": reason, "poe": (p or {}).get("poe") == "delivering",
                          "neighbor": ", ".join(x for x in seen if x)[:120]})
        return {"ports": found, "warning": warning, "names": snap.get("vlans") or {}}

    async def preview(self, sid: str, ports: list[int], vlan: int) -> dict[str, Any]:
        sw, creds = await self.cycler.ready(sid)
        found = await self.look(sid, sw, creds, ports, vlan)
        return {**found, "unsaved": self.unsaved.get(sid, [])}

    async def begin(self, sid: str, items: list[dict[str, Any]], want_save: bool, user, origin: str, undo: bool = False) -> None:
        if sid in self.busy:
            raise Refused(409, "something else is running on this switch: wait for it")
        self.busy.add(sid)
        word = "undo" if undo else "patch"
        self.traces[sid] = Trace(f"{word}: " + ", ".join(f"port {i['port']} VLAN {i['from']} -> {i['to']}" for i in items))
        try:
            sw, creds = await self.cycler.ready(sid)
            self._say(sid, "checking the ports, their neighbours and the VLANs")
            ports = [i["port"] for i in items]
            targets = {i["to"] for i in items}
            found = await self.look(sid, sw, creds, ports, targets.pop() if len(targets) == 1 and not undo else None)
            for item, now in zip(items, found["ports"]):
                if not now["ok"]:
                    await self._record(user, origin, "patch", f"{sid} {item['port']}", f"refused: {now['reason']}")
                    raise Refused(409, f"port {item['port']}: {now['reason']}")
                if now["now"] != item["from"]:
                    raise Refused(409, f"port {item['port']} was changed by somebody else meanwhile: look again")
            self._say(sid, "check passed")
            await self._note(sid, {"host": sw.host, "ports": {str(i["port"]): {"from": i["from"], "to": i["to"]} for i in items}})
        except BaseException as exc:
            self._say(sid, f"not started: {exc.text if isinstance(exc, Refused) else type(exc).__name__}")
            self.busy.discard(sid)
            raise
        self.undoable.pop(sid, None)
        self.jobs[sid] = {"state": "running", "step": "patching", "by": user["username"], "undo": False, "warning": "",
                          "error": "", "saved": False,
                          "ports": {i["port"]: {"from": i["from"], "to": i["to"], "state": "waiting"} for i in items}}
        self._spawn(self._job(sw, creds, items, want_save, user, origin, undo))

    async def _job(self, sw, creds, items, want_save: bool, user, origin: str, undo: bool) -> None:
        sid, job = sw.id, self.jobs[sw.id]
        done: list[dict[str, Any]] = []
        word = "undo" if undo else "patch"
        final = "failed"                  # told to the page last: by then the switch has been read again
        try:
            for item in items:
                port, was, to = item["port"], item["from"], item["to"]
                job["ports"][port]["state"] = "patching"
                self._say(sid, f"port {port}: VLAN {was} -> {to}")
                if was == to:
                    job["ports"][port]["state"] = "ok"
                    continue
                try:
                    await self._run(sw, creds, lambda dev, p=port, v=to: move(dev, p, v))
                except ConnectionError as exc:
                    job["error"] = f"port {port}: {exc}"
                    self._say(sid, f"port {port}: FAILED: {exc}")
                    self._say(sid, f"port {port}: putting it back into VLAN {was}")
                    try:
                        await self._run(sw, creds, lambda dev, p=port, v=was: move(dev, p, v))
                        job["ports"][port]["state"] = "failed"
                        await self._record(user, origin, word, f"{sid} {port}", f"VLAN {was} -> {to}: failed, put back: {exc}")
                    except ConnectionError as again:
                        job["ports"][port]["state"] = "stuck"
                        job["error"] = f"port {port} could not be put back into VLAN {was}: check it in the switch's web UI ({again})"
                        await self._record(user, origin, word, f"{sid} {port}", f"VLAN {was} -> {to}: failed, NOT put back: {again}")
                    break
                job["ports"][port]["state"] = "ok"
                self._say(sid, f"port {port}: ok, read back, nothing else changed")
                done.append(item)
                await self._record(user, origin, word, f"{sid} {port}", f"VLAN {was} -> {to}: ok")
            for row in job["ports"].values():
                if row["state"] == "waiting":
                    row["state"] = "not done"
            await self._changed(sid, done, user)
            stuck = {str(n): {"from": r["from"], "to": r["to"]} for n, r in job["ports"].items() if r["state"] == "stuck"}
            await self._note(sid, {"host": sw.host, "ports": stuck} if stuck else None)

            power_ok = True
            restart = [i["port"] for i in done if i.get("restart")]
            if restart:
                job["step"] = "restarting"
                self._say(sid, f"PoE off and on: port {', '.join(map(str, restart))}")
                power_ok = await self._power(sw, creds, restart, user, origin, job)
                self._say(sid, "PoE is on again" if power_ok else "PoE: NOT confirmed on")
            if want_save and not job["error"] and power_ok:
                job["step"] = "saving"
                self._say(sid, "saving")
                await self._save(sw, creds, user, origin, job)
            final = "failed" if job["error"] else "done"
            if done:
                self.undoable[sid] = {"items": [{"port": i["port"], "from": i["to"], "to": i["from"], "restart": bool(i.get("restart"))}
                                                for i in done], "save": job["saved"]}
                job["undo"] = not undo
        except asyncio.CancelledError:       # the app is stopping: the note stays, the next start looks at the ports
            raise
        except Exception:
            log.exception("%s: patch job failed", sid)
            final = "failed"
            job["error"] = "internal error, see the server log"
        finally:
            try:
                await self._show(sw, creds, [i["port"] for i in items])
            except Exception:
                log.exception("%s: reading the switch after a patch", sid)
            current = asyncio.current_task()
            if sid in self.pending:               # a port is not as it should be: the switch stays locked
                if not (current and current.cancelling()):
                    self._spawn(self._recover(sid))
            elif not self.cycler.unsettled(sid):  # PoE still recovering: that unlocks the switch when it is done
                self.busy.discard(sid)
            self._say(sid, "finished" if final == "done" else f"stopped: {job['error']}")
            job["state"] = final

    async def _power(self, sw, creds, ports: list[int], user, origin: str, job) -> bool:
        """PoE off and on at the ports that deliver power. False if "on" is not confirmed for one."""
        c, off = self.cycler, []
        try:
            for port in ports:
                try:
                    admin, status = await c.io(sw, creds, port, None)
                except ConnectionError:
                    continue
                if admin != writes.ON or status != writes.DELIVERING:
                    continue
                await c._note(f"{sw.id}|{port}", {"host": sw.host, "at": time.time()})
                off.append(port)
                try:
                    await c.io(sw, creds, port, writes.OFF)
                except ConnectionError as exc:
                    log.warning("%s port %d: PoE off: %s", sw.id, port, exc)
            if off:
                await asyncio.sleep(writes.OFF_S)
        finally:
            ok = True
            for port in off:
                if await asyncio.shield(c._switch_on(sw, creds, port)):
                    await c._note(f"{sw.id}|{port}", None)
                    await self._record(user, origin, "poe_restart", f"{sw.id} {port}", "restarted after a patch")
                else:
                    ok = False
                    job["error"] = f"PoE on port {port} could not be switched on again: check it now. The app keeps trying for 10 minutes."
                    await self._record(user, origin, "poe_restart", f"{sw.id} {port}", "could NOT be switched on again")
                    c._spawn(c._recover(sw.id, port))
        return ok

    async def _save(self, sw, creds, user, origin: str, job) -> None:
        if self.cycler.unsettled(sw.id) or sw.id in self.pending:
            job["error"] = "not saved: PoE or the LEDs of this switch are not back to normal yet"
            return
        try:
            await self._run(sw, creds, save)
        except ConnectionError as exc:
            job["error"] = f"NOT saved: {exc}"
            await self._record(user, origin, "switch_save", sw.id, f"failed: {exc}")
            return
        await self._saved(sw.id)
        job["saved"] = True
        await self._record(user, origin, "switch_save", sw.id, "saved")

    async def undo(self, sid: str, user, origin: str) -> None:
        last = self.undoable.get(sid)
        if not last:
            raise Refused(409, "there is nothing to undo on this switch")
        await self.begin(sid, last["items"], last["save"], user, origin, undo=True)

    async def save_now(self, sid: str, user, origin: str) -> None:
        if sid in self.busy:
            raise Refused(409, "something else is running on this switch: wait for it")
        self.busy.add(sid)
        try:
            sw, creds = await self.cycler.ready(sid)
            job: dict[str, Any] = {"error": "", "saved": False}
            await self._save(sw, creds, user, origin, job)
            if job["error"]:
                raise Refused(502, job["error"])
            if sid in self.jobs:
                self.jobs[sid].update(saved=True)
        finally:
            self.busy.discard(sid)

    async def _recover(self, sid: str) -> None:
        deadline = time.monotonic() + writes.RECOVER_FOR_S
        try:
            while sid in self.pending:
                note = self.pending[sid]
                try:
                    sw, creds = await self.cycler.ready(sid)
                except Refused as exc:
                    log.warning("%s: unfinished patch not looked at yet: %s", sid, exc.text)
                else:
                    if sw.host == note.get("host"):
                        ports = {int(p): v for p, v in note["ports"].items()}

                        async def tidy(dev):
                            moved = []
                            for port, v in ports.items():
                                u, t = of_port(*await tables(dev), port)
                                pvid = (await dev.get([f"{PVID}.{port}"]))[0]
                                if u == [v["to"]] and pvid == v["to"]:
                                    moved.append({"port": port, **v})
                                elif (u != [v["from"]] or pvid != v["from"]) and set(u) <= {v["from"], v["to"]} and not t:
                                    await move(dev, port, v["from"])
                            return moved

                        try:
                            moved = await self.run(sw, creds, tidy)
                        except ConnectionError as exc:
                            log.warning("%s: unfinished patch: %s", sid, exc)
                        else:
                            await self._changed(sid, moved, None)
                            await self._note(sid, None)
                            return
                if time.monotonic() >= deadline:
                    log.error("%s: an unfinished patch could not be looked at within %d minutes: check ports %s",
                              sid, writes.RECOVER_FOR_S // 60, ", ".join(note["ports"]))
                    await self._note(sid, None)
                    return
                await asyncio.sleep(writes.RECOVER_EVERY_S)
        finally:
            if not self.cycler.unsettled(sid):
                self.busy.discard(sid)


# --- API -----------------------------------------------------------------------------------
class PreviewBody(BaseModel):
    model_config = {"extra": "forbid"}
    ports: list[int] = Field(min_length=1, max_length=MAX_PORTS)
    vlan: int = Field(ge=1, le=4094)


class PortItem(BaseModel):
    model_config = {"extra": "forbid"}
    port: int = Field(ge=1, le=1024)
    was: int = Field(ge=1, le=4094)
    restart: bool = False


class PatchBody(BaseModel):
    model_config = {"extra": "forbid"}
    ports: list[PortItem] = Field(min_length=1, max_length=MAX_PORTS)
    vlan: int = Field(ge=1, le=4094)
    save: bool = True


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, same_origin) -> None:
    def patcher() -> Patcher:
        return state["patch"]

    @app.get("/api/patch/unsaved")
    async def mine(user=Depends(admin)):
        found = []
        for sid, rows in patcher().unsaved.items():
            sw = cfg.switch(sid)
            count = sum(1 for e in rows if (e.get("by"), e.get("source")) == (user["username"], user["source"]))
            if sw and count:
                found.append({"id": sid, "name": sw.name, "ports": count})
        return {"switches": found}

    @app.get("/api/patch/switch/{switch_id}")
    async def shown(switch_id: str, user=Depends(admin)):
        if not cfg.switch(switch_id):
            raise HTTPException(404, "unknown switch")
        p = patcher()
        snap = ((await state["store"].aget(switch_id)) or {}).get("snapshot") or {}
        values = writes.load(await asyncio.to_thread(state["store"].settings_get))
        return {"enabled": values["switches"].get(switch_id) == cfg.switch(switch_id).host,
                "available": str(snap.get("model") or "").upper().startswith(writes.MODELS),
                "job": p.jobs.get(switch_id), "unsaved": p.unsaved.get(switch_id, []),
                "log": {"id": t.id, "lines": t.lines} if (t := p.traces.get(switch_id)) else None}

    @app.post("/api/switches/{switch_id}/patch/preview", dependencies=[Depends(same_origin)])
    async def preview(switch_id: str, body: PreviewBody, user=Depends(admin)):
        try:
            return await patcher().preview(switch_id, sorted(set(body.ports)), body.vlan)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)

    @app.post("/api/switches/{switch_id}/patch", dependencies=[Depends(same_origin)])
    async def patch(switch_id: str, body: PatchBody, request: Request, user=Depends(admin)):
        if len({i.port for i in body.ports}) != len(body.ports):
            raise HTTPException(422, "a port is named twice")
        items = [{"port": i.port, "from": i.was, "to": body.vlan, "restart": i.restart}
                 for i in sorted(body.ports, key=lambda i: i.port)]
        try:
            await patcher().begin(switch_id, items, body.save, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/patch/undo", dependencies=[Depends(same_origin)])
    async def undo(switch_id: str, request: Request, user=Depends(admin)):
        try:
            await patcher().undo(switch_id, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/save", dependencies=[Depends(same_origin)])
    async def save_switch(switch_id: str, request: Request, user=Depends(admin)):
        try:
            await patcher().save_now(switch_id, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}
