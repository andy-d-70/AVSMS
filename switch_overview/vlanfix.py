"""VLANs that the two ends of a link carry differently (administrators): say so, and add what is missing.

Only one thing is ever written: a VLAN the other end carries tagged, and this end not at all, is added as a tagged
member. Nothing is removed and no PVID or untagged VLAN changes, so the management VLAN of a link can never be taken
away. Only ports in "general" mode are written: a trunk can be an Auto-Trunk (on by default), which the switch manages
itself, and SNMP does not tell which kind it is. NOT verified on hardware yet.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import baseline, patching, topology, writes
from .config import AppCfg

PORT_MODE = "1.3.6.1.4.1.4526.10.1.2.8.37.1.2"          # agentSwitchportMode.{ifIndex}: 1 access, 2 trunk, 3 general
MODES = {1: "access", 2: "trunk", 3: "general"}


def links(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Per link with a difference: what can be added where, and what is only said."""
    out = []
    for link in topology.build(cfg, rows)["links"]:
        if link["off"] or not link.get("diff") or not (cfg.switch(link["a"]) and cfg.switch(link["b"])):
            continue
        add, advice = [], []
        for d in link["diff"]:
            for side, other in (("a", "b"), ("b", "a")):
                if d[side] == "none" and d[other] == "tagged":
                    sid, number = link[side], link[side + "_port"]
                    snap = (rows.get(sid) or {}).get("snapshot") or {}
                    port = next((p for p in snap.get("ports") or [] if p["port"] == number), {})
                    why = ("this switch does not have the VLAN: create it there first" if str(d["vlan"]) not in (snap.get("vlans") or {})
                           else "the port is in a link aggregation" if port.get("lag")
                           else "a router: advice only" if cfg.switch(sid).kind != "switch" else "")
                    add.append({"switch_id": sid, "port": number, "vlan": d["vlan"], "why_not": why})
                    break
            else:
                advice.append({"vlan": d["vlan"], "a": d["a"], "b": d["b"]})
        out.append({"a": link["a"], "b": link["b"], "a_port": link["a_port"], "b_port": link["b_port"], "add": add, "advice": advice})
    return out


async def add_tagged(dev, port: int, vlan: int) -> None:
    """Adds the port to the VLAN as a tagged member; reads first and afterwards. Raises unless the switch says so."""
    before = egress, untagged = await patching.tables(dev)
    if vlan not in egress or vlan not in untagged:
        raise ConnectionError(f"VLAN {vlan} is not on the switch")
    if not patching.has(egress[vlan], port):
        await patching._set(dev, [(f"{patching.EGRESS}.{vlan}", patching.with_bit(egress[vlan], port, True))])
    after = await patching.tables(dev)
    if not patching.has(after[0][vlan], port) or patching.has(after[1][vlan], port):
        raise ConnectionError("the switch does not report the port as a tagged member")
    if changed := patching.others_changed(before, after, port):
        raise ConnectionError(f"more than this port changed on the switch meanwhile (VLAN {', '.join(map(str, changed))})")


class Fix(BaseModel):
    switch_id: str = Field(max_length=255)
    port: int = Field(ge=1, le=1024)
    vlans: list[int] = Field(min_length=1, max_length=200)
    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, admin, same_origin) -> None:
    run = asyncio.to_thread

    async def current() -> list[dict[str, Any]]:
        return await run(links, cfg, await run(state["store"].snapshots_all))

    @app.get("/api/vlan-links")
    async def shown(user=Depends(admin)):
        values = await run(state["store"].settings_get)
        may_write, allowed = writes.load(values), baseline.load(values, baseline.ALLOWED)
        found = await current()
        ids = {sid for l in found for sid in (l["a"], l["b"])}
        switches = {}
        for sid in ids:
            sw = cfg.switch(sid)
            switches[sid] = {"name": sw.name, "writable": may_write["switches"].get(sid) == sw.host and bool(may_write["sealed"]),
                             "allowed": allowed.get(sid) == sw.host}
        return {"links": found, "switches": switches}

    @app.post("/api/vlan-links/fix", dependencies=[Depends(same_origin)])
    async def fix(body: Fix, request: Request, user=Depends(admin)):
        sw = cfg.switch(body.switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        try:
            sw, creds = await state["poe"].ready(sw.id)
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text) from None
        if baseline.load(await run(state["store"].settings_get), baseline.ALLOWED).get(sw.id) != sw.host:
            raise HTTPException(403, "corrections are not allowed for this switch")
        busy = state["patch"].busy                          # one write per switch, whatever kind
        if sw.id in busy:
            raise HTTPException(409, "something else is running on this switch: wait for it")
        busy.add(sw.id)
        checker = state["baseline"]
        checker.start_log(sw.id)
        try:
            result = await resolve(checker, sw, creds, body)
        finally:
            checker.end_log(sw.id)
            busy.discard(sw.id)
        request.state.journal_detail = f"{sw.id} port {body.port}: VLAN {', '.join(map(str, result['done']))}"[:200]
        return result

    async def resolve(checker, sw, creds, body: Fix) -> dict[str, Any]:
        def note(*lines: str) -> None:
            checker.note(sw.id, *lines)

        async def missing() -> dict[int, str]:
            note("reading the switch again")
            if not await state["poller"].poll(sw):
                raise HTTPException(502, "the switch does not answer the poll")
            return {a["vlan"]: a["why_not"] for l in await current() for a in l["add"]
                    if a["switch_id"] == sw.id and a["port"] == body.port}

        now = await missing()                               # decide on what the switches say now
        snap = (await run(state["store"].snapshots_all)).get(sw.id, {}).get("snapshot") or {}
        ifindex = next((p.get("ifindex") for p in snap.get("ports") or [] if p["port"] == body.port), None)
        done: list[int] = []
        failed = ""
        try:
            mode = (await state["patch"]._run(sw, creds, lambda dev: dev.get([f"{PORT_MODE}.{ifindex}"])))[0]
            note(f"port {body.port} mode [{PORT_MODE}.{ifindex}] = {MODES.get(mode, baseline.raw_text(mode))}")
            if mode != 3:
                raise ConnectionError(f"port {body.port} is not in general mode ({MODES.get(mode, 'unknown')}): advice only"
                                      + (", it may be an Auto-Trunk" if mode == 2 else ""))
            for vlan in body.vlans:
                if now.get(vlan) != "":
                    note(f"VLAN {vlan}: left alone ({now.get(vlan) or 'not missing on this port any more'})")
                    continue
                note(f"add VLAN {vlan} tagged to port {body.port}")
                await state["patch"]._run(sw, creds, lambda dev, vlan=vlan: add_tagged(dev, body.port, vlan))
                note("    the switch answers and says what was written")
                done.append(vlan)
        except ConnectionError as exc:
            failed = str(exc)
            note(f"STOPPED: {failed}")
        left = await missing()                              # the proof
        open_ = [v for v in body.vlans if v in left]
        note(f"summary: {len(done)} VLAN(s) added, " + (f"still missing: {', '.join(map(str, open_))}" if open_ else "nothing left open"),
             "nothing was saved on the switch")
        return {"done": done, "failed": failed, "left": open_}
