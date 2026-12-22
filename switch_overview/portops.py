"""Actions on one switch for daily operation (administrators): the description of a port, PoE off and on at several ports,
the cable test, the fan mode, and the switch's own event log (read only).

Security: every change follows the rules of writes.py (off until switched on for the switch, SNMPv3 with authentication and
encryption). The only objects set are ifAlias, pethPsePortAdminEnable (writes.Cycler, which puts power back), the two
objects of the cable tester and the fan mode. The cable test takes the link down: never on an uplink. The fans are never
switched off. Vendor objects are from the vendor's MIBs.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

from . import config, live, neighbors, portadmin, snmp, writes

log = logging.getLogger("switch_overview.portops")
NG = "1.3.6.1.4.1.4526.10."
CABLE_STATUS, CABLE_PORT, CABLE_RESULT, CABLE_MIN, CABLE_MAX, CABLE_AT = (f"{NG}1.4.{n}.0" for n in range(1, 7))
FAN_MODE = f"{NG}43.1.21.0"
TRAP_TIME, TRAP_TEXT = f"{NG}1.1.2.4.1.2", f"{NG}1.1.2.4.1.3"
FAN_MODES = {1: "auto", 2: "cool", 3: "off", 4: "quiet"}
RESULTS = {1: "normal", 2: "open", 3: "short", 4: "unknown"}
RUNNING, SUCCESS = 1, 2
CABLE_TRIES, CABLE_WAIT_S = 20, 2
MAX_PORTS, MAX_EVENTS = 48, 200


async def put(sw: config.SwitchCfg, creds: dict[str, str], binds: list[tuple[str, Any]]) -> None:
    """One SET: int -> Integer32, bytes -> OctetString."""
    link = await writes._link(sw, creds)
    try:
        async with link.lock:
            await link.ask(hl.set_cmd, *[hl.ObjectType(hl.ObjectIdentity(o), v2c.Integer(v) if isinstance(v, int) else v2c.OctetString(v))
                                         for o, v in binds])
    except BaseException:
        writes._drop(sw.id)
        raise


async def get(sw: config.SwitchCfg, creds: dict[str, str], oids: list[str]) -> list[Any]:
    return await writes._exchange(sw, creds, oids, None)


async def events(sw: config.SwitchCfg) -> list[dict[str, str]]:
    """The switch's trap log, read with the polling access: [{"at": uptime as the switch writes it, "text"}], as listed by it."""
    s = snmp.Session(sw)
    await s.open()
    times, texts = await s.walk(TRAP_TIME, MAX_EVENTS), await s.walk(TRAP_TEXT, MAX_EVENTS)
    return [{"at": snmp.text(times.get(i)) or "", "text": snmp.text(v) or ""}
            for i, v in sorted(texts.items(), key=lambda x: [int(n) for n in x[0].split(".") if n.isdigit()])]


class Description(BaseModel):
    model_config = {"extra": "forbid"}
    text: str = Field("", max_length=64, pattern=r"^[ -~]*$")          # printable ASCII: what a switch takes


class Ports(BaseModel):
    model_config = {"extra": "forbid"}
    ports: list[int] = Field(min_length=1, max_length=MAX_PORTS)


class Fan(BaseModel):
    model_config = {"extra": "forbid"}
    mode: Literal["auto", "cool", "quiet"]


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, same_origin) -> None:
    def io(name: str):
        return state["port_ops_io"][name]

    async def ready(sid: str) -> tuple[config.SwitchCfg, dict[str, str]]:
        try:
            return await state["poe"].ready(sid)
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text)

    async def port_of(sw: config.SwitchCfg, number: int, now: bool = True) -> dict[str, Any]:
        """The port as stored; now: with admin state, aggregation and neighbours read this moment."""
        try:
            if now:
                _snap, by_number = await live.ports(state, sw, [number])
                found = by_number.get(number)
            else:
                snap = ((await state["store"].aget(sw.id)) or {}).get("snapshot") or {}
                if not snap.get("ports"):                       # never read: read it now
                    await state["poller"].poll(sw)
                    snap = ((await state["store"].aget(sw.id)) or {}).get("snapshot") or {}
                found = next((p for p in snap.get("ports") or [] if p.get("port") == number), None)
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text)
        if not found or not found.get("ifindex"):
            raise HTTPException(404, f"port {number} is not known on this switch")
        return found

    class Busy:
        """One change at a time per switch."""
        def __init__(self, sid: str):
            self.sid = sid

        def __enter__(self):
            if self.sid in state["poe"].busy:
                raise HTTPException(409, "something else is running on this switch: wait for it")
            state["poe"].busy.add(self.sid)

        def __exit__(self, *exc):
            state["poe"].busy.discard(self.sid)

    @app.post("/api/switches/{switch_id}/ports/{port}/description", dependencies=[Depends(same_origin)])
    async def describe(switch_id: str, port: int, body: Description, request: Request, user=Depends(admin)):
        sw, creds = await ready(switch_id)
        with Busy(switch_id):
            found = await port_of(sw, port, now=False)
            oid, text = f"{snmp.IF_ALIAS}.{found['ifindex']}", body.text.strip()
            try:
                await io("put")(sw, creds, [(oid, text.encode())])
                back = (await io("get")(sw, creds, [oid]))[0]
            except ConnectionError as exc:
                raise HTTPException(502, f"the switch refused: {exc}")
            if (snmp.text(back) or "") != text:
                raise HTTPException(502, "the switch did not take the description")
            request.state.journal_detail = f"{sw.name[:60]} port {port}: {text}"
            log.warning("user %s set the description of port %d of %s", user["username"], port, sw.name)
            await live.patch(state, switch_id, {port: {"alias": text}})
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/poe-cycle/preview", dependencies=[Depends(same_origin)])
    async def cycle_preview(switch_id: str, body: Ports, user=Depends(admin)):
        try:
            _sw, _creds, rows = await state["poe"].plan_many(switch_id, sorted(set(body.ports)))
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"rows": rows}

    @app.post("/api/switches/{switch_id}/poe-cycle", dependencies=[Depends(same_origin)])
    async def cycle(switch_id: str, body: Ports, request: Request, user=Depends(admin)):
        ports = sorted(set(body.ports))
        try:
            rows = await state["poe"].begin_many(switch_id, ports, user, request.state.client_ip)
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text)
        request.state.journal_detail = f"{switch_id}: ports {','.join(str(r['port']) for r in rows if not r['skip'])[:120]}"
        return {"rows": rows}

    @app.get("/api/switches/{switch_id}/poe-cycle")
    async def cycle_state(switch_id: str, user=Depends(admin)):
        jobs = {port: job for (sid, port), job in state["poe"].jobs.items() if sid == switch_id and isinstance(port, int)}
        return {"running": switch_id in state["poe"].busy, "jobs": jobs}

    @app.post("/api/switches/{switch_id}/ports/{port}/cable-test", dependencies=[Depends(same_origin)])
    async def cable_test(switch_id: str, port: int, request: Request, user=Depends(admin)):
        sw, creds = await ready(switch_id)
        with Busy(switch_id):
            found = await port_of(sw, port)
            if found.get("admin") == "down":
                raise HTTPException(409, "not tested: this port is disabled")
            names = neighbors.names_of(await asyncio.to_thread(state["store"].snapshots_all))
            remembered = set((await asyncio.to_thread(state["store"].uplink_ports_all)).get(switch_id, {}))
            if reason := portadmin.uplink_reason(cfg, switch_id, found, remembered, names):
                raise HTTPException(409, f"not tested: the link would go down and the port is {reason}")
            request.state.journal_detail = f"{sw.name[:60]} port {port}"
            log.warning("user %s ran the cable test on port %d of %s", user["username"], port, sw.name)
            try:
                await io("put")(sw, creds, [(CABLE_PORT, found["ifindex"])])
                await io("put")(sw, creds, [(CABLE_STATUS, RUNNING)])
                for _ in range(CABLE_TRIES):
                    await asyncio.sleep(CABLE_WAIT_S)
                    status = (await io("get")(sw, creds, [CABLE_STATUS]))[0]
                    if status != RUNNING:
                        break
                if status != SUCCESS:
                    raise HTTPException(502, "the switch could not test this port")
                result, shortest, longest, at = await io("get")(sw, creds, [CABLE_RESULT, CABLE_MIN, CABLE_MAX, CABLE_AT])
            except ConnectionError as exc:
                raise HTTPException(502, f"the switch refused: {exc}")
        return {"result": RESULTS.get(result, "unknown"), "min_m": shortest or 0, "max_m": longest or 0, "fault_m": at or 0}

    @app.get("/api/switches/{switch_id}/fan")
    async def fan_shown(switch_id: str, user=Depends(admin)):
        sw, creds = await ready(switch_id)
        try:
            mode = (await io("get")(sw, creds, [FAN_MODE]))[0]
        except ConnectionError as exc:
            raise HTTPException(502, f"not read: {exc}")
        if mode not in FAN_MODES:
            raise HTTPException(404, "this switch has no fan setting")
        return {"mode": FAN_MODES[mode]}

    @app.post("/api/switches/{switch_id}/fan", dependencies=[Depends(same_origin)])
    async def fan_set(switch_id: str, body: Fan, request: Request, user=Depends(admin)):
        sw, creds = await ready(switch_id)
        value = next(n for n, name in FAN_MODES.items() if name == body.mode)
        with Busy(switch_id):
            try:
                await io("put")(sw, creds, [(FAN_MODE, value)])
                back = (await io("get")(sw, creds, [FAN_MODE]))[0]
            except ConnectionError as exc:
                raise HTTPException(502, f"the switch refused: {exc}")
        if back != value:
            raise HTTPException(502, "the switch did not take the mode")
        request.state.journal_detail = f"{sw.name[:60]}: {body.mode}"
        log.warning("user %s set the fan mode of %s to %s", user["username"], sw.name, body.mode)
        return {"mode": body.mode}

    @app.post("/api/switches/{switch_id}/rediscover", dependencies=[Depends(same_origin)])
    async def rediscover(switch_id: str, request: Request, user=Depends(admin)):
        """Read the switch from scratch now. Nothing is deleted: history, comments, tags and settings stay."""
        sw = cfg.switch(switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        if switch_id in cfg.disabled:
            raise HTTPException(409, "this switch is disabled")
        writes._drop(switch_id)                       # a session from before a restart of the switch is no use
        request.state.journal_detail = sw.name[:100]
        ok = await state["poller"].poll(sw)
        row = (await state["store"].aget(switch_id)) or {}
        snap = row.get("snapshot") or {}
        return {"ok": ok, "error": "" if ok else str(row.get("error") or "")[:200], "model": snap.get("model") or "",
                "ports": len(snap.get("ports") or []), "missing": snap.get("missing") or []}

    @app.get("/api/switches/{switch_id}/events")
    async def event_log(switch_id: str, user=Depends(admin)):
        sw = cfg.switch(switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        if cfg.demo:
            return {"events": []}
        try:
            return {"events": await io("events")(sw)}
        except (ConnectionError, OSError) as exc:
            raise HTTPException(502, f"not read: {snmp.explain(exc)}")
