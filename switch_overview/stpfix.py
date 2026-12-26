"""Resolving spanning tree issues (administrators): client ports, one at a time, on switches that may be written.

What counts as an issue comes from stpadvice. Links between switches are only advised, never written. Every port is
written, read back (which also proves the switch still answers) and only then the next one; the first failure stops.
Nothing is saved on the switch: a power cycle brings the old settings back. NOT verified on hardware yet.

Issues of a port without a link (a spare) can be acknowledged: they stop counting until the port gets a link or the
acknowledgement is taken back. Nothing is written to the switch for that.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import baseline, devicetypes, neighbors, snmp, stpadvice, topology, writes
from .config import AppCfg

VENDOR = "1.3.6.1.4.1.4526.10.1.2.15."
CST_PRIORITY = VENDOR + "8.11.0"                # agentStpCstBridgePriority
BPDU_GUARD_MODE = VENDOR + "13.0"               # agentStpBpduGuardMode, whole switch: 1 on
SETTLE_S = 5                                    # after a priority change, before going on
REREAD_TRIES, REREAD_WAIT_S = 3, 5              # a switch that was just written may be slow to answer
ACKS = "stp_acks"                               # setting: switch -> port -> who, why, when
_acks_lock = threading.Lock()
# issue of a client port -> (per port column, value, what is said)
FIXES = {"edge": (snmp.STP_ADMIN_EDGE, 1, "edge port on"), "autoedge": (snmp.STP_AUTO_EDGE, 1, "auto edge on"),
         "filter": (snmp.STP_BPDU_FILTER, 2, "BPDU filter off"), "root": (snmp.STP_ROOT_GUARD, 1, "Root Guard on"),
         "tcn": (snmp.STP_TCN_GUARD, 1, "TCN Guard on")}


def link_ports(cfg: AppCfg, rows: dict[str, dict[str, Any]], links: list[dict[str, Any]], sid: str) -> set[int]:
    """Every port that may lead to another switch: in doubt it counts as one and is left alone."""
    found = {l[end + "_port"] for l in links for end in ("a", "b") if l[end] == sid and l[end + "_port"] is not None}
    sys_names = neighbors.names_of(rows)
    for port in ((rows.get(sid) or {}).get("snapshot") or {}).get("ports") or []:
        sw = cfg.switch(sid)
        if (port.get("lag") or port.get("stp") == "blocked" or (port.get("stpx") or {}).get("root_port")
                or any(neighbors.known_switch(cfg, sw.id, n, sys_names) for n in neighbors.of(port))):
            found.add(port["port"])
    return found


def load_acks(values: dict[str, str]) -> dict[str, dict[str, dict[str, Any]]]:
    try:
        found = json.loads(values.get(ACKS) or "{}")
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def change_acks(store, sid: str, add: dict[int, dict[str, Any]], drop: list[int]) -> None:
    """Blocking. Written only when something changes."""
    with _acks_lock:
        acks = load_acks(store.settings_get())
        mine = dict(acks.get(sid) or {})
        for number in drop:
            mine.pop(str(number), None)
        mine.update({str(number): entry for number, entry in add.items()})
        if mine == (acks.get(sid) or {}):
            return
        acks[sid] = mine
        store.settings_set({ACKS: json.dumps({k: v for k, v in acks.items() if v})})


async def expire_acks(store, sid: str, snap: dict[str, Any]) -> None:
    """After every good poll: a port that got a link is to be looked at again."""
    up = [p["port"] for p in snap.get("ports") or [] if p.get("oper") == "up"]
    await asyncio.to_thread(change_acks, store, sid, {}, up)


def overview(cfg: AppCfg, rows: dict[str, dict[str, Any]], acks: dict[str, Any] | None = None,
             types: dict[str, str] | None = None, sightings: dict[str, list] | None = None,
             wanted: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Every switch (the search finds them all): its issues by port, the priority it should have, BPDU Guard."""
    advised = stpadvice.advise(cfg, rows, wanted)
    links = topology.build(cfg, rows)["links"]
    priority = {s["id"]: (s["priority"], s["recommended"]) for n in advised["plan"] for s in n["switches"] if s["recommended"] is not None}
    ports: dict[str, dict[int, list[dict[str, str]]]] = {}
    for advice in advised["advice"]:
        for entry in advice.get("ports") or []:
            for number in entry["ports"]:
                ports.setdefault(entry["id"], {}).setdefault(number, []).append(
                    {"kind": advice.get("kind", ""), "title": advice["title"]})
    out = []
    for sw in cfg.all_switches():
        if sw.kind != "switch" or sw.id in cfg.disabled:
            continue
        snap = (rows.get(sw.id) or {}).get("snapshot") or {}
        by_number = {p["port"]: p for p in snap.get("ports") or []}
        uplinks = link_ports(cfg, rows, links, sw.id)
        kinds_on = devicetypes.on_ports(types or {}, rows, sightings or {}, sw.id, uplinks, time.time() - 2.5 * cfg.poll_interval_s)
        uplinks |= {n for n, found in kinds_on.items() if devicetypes.NETWORK & set(found)}     # said to be a switch: a link
        listed = []
        issued = ports.get(sw.id, {})
        for number in sorted(set(issued) | (uplinks & set(by_number))):      # links are always shown, never written
            issues = issued.get(number, [])
            port = by_number.get(number) or {}
            kinds = [i["kind"] for i in issues]
            fix = [k for k in kinds if k in FIXES and number not in uplinks and port.get("ifindex")]
            # something behind the port sends BPDUs: calling it an edge port could close a loop
            if "bpdu_now" in kinds or (port.get("stpx") or {}).get("admin_edge"):
                fix = [k for k in fix if k != "edge"]
            seen = neighbors.of(port)
            spare = bool(issues) and port.get("admin") != "down" and port.get("oper") != "up"
            listed.append({"port": number, "name": port.get("alias") or port.get("name") or "",
                           "neighbor": (seen[0].get("sys_name") or seen[0].get("chassis") or "") if seen else "",
                           "stp": port.get("stp"), "uplink": number in uplinks, "issues": issues, "fix": fix, "can_ack": spare, "types": kinds_on.get(number, []),
                           "ack": ((acks or {}).get(sw.id) or {}).get(str(number)) if spare else None})
        have, want = priority.get(sw.id, (None, None))
        site = cfg.site(sw.site_id)
        out.append({"id": sw.id, "name": sw.name, "site": cfg.label(site) if site else "", "ports": listed,
                    "priority": None if want is None else {"have": have, "want": want},
                    "bpdu_guard": any(i["kind"] == "guard" for p in listed if not p["ack"] for i in p["issues"])})
    return out


class Fix(BaseModel):
    switch_id: str = Field(max_length=255)
    ports: list[int] | None = Field(None, max_length=600)       # None: every client port with an issue
    priority: bool = False
    bpdu_guard: bool = False
    model_config = {"extra": "forbid"}


class Ack(BaseModel):
    switch_id: str = Field(max_length=255)
    ports: list[int] = Field(max_length=600)
    reason: str = Field("", max_length=200)
    ack: bool = True
    model_config = {"extra": "forbid"}


class Refresh(BaseModel):
    switch_id: str = Field(max_length=255)
    model_config = {"extra": "forbid"}


class _Stop(Exception):
    pass


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, admin, same_origin) -> None:
    run = asyncio.to_thread

    async def current() -> list[dict[str, Any]]:
        values = await run(state["store"].settings_get)
        sightings = (await run(state["store"].clients_all))[0] if cfg.client_search_days else {}
        return await run(overview, cfg, await run(state["store"].snapshots_all), load_acks(values), devicetypes.load(values), sightings,
                         stpadvice.profile(values))

    @app.get("/api/stp/switches")
    async def switches(user=Depends(admin)):
        values = await run(state["store"].settings_get)
        may_write, allowed = writes.load(values), baseline.load(values, baseline.ALLOWED)
        found = await current()
        aside = stpadvice.ignored(values)
        for entry in found:
            if f"priority:{entry['id']}" in aside:
                entry["priority"] = None
            sw = cfg.switch(entry["id"])
            entry["writable"] = may_write["switches"].get(sw.id) == sw.host and bool(may_write["sealed"])
            entry["allowed"] = allowed.get(sw.id) == sw.host
        return {"switches": found}

    @app.post("/api/stp/refresh", dependencies=[Depends(same_origin)])
    async def refresh(body: Refresh, user=Depends(admin)):
        sw = cfg.switch(body.switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        if not await state["poller"].poll(sw):
            raise HTTPException(502, "the switch does not answer the poll")
        return {"ok": True}

    @app.post("/api/stp/ack", dependencies=[Depends(same_origin)])
    async def ack(body: Ack, request: Request, user=Depends(admin)):
        entry = next((s for s in await current() if s["id"] == body.switch_id), None)
        if not entry:
            raise HTTPException(404, "unknown switch")
        add, drop = {}, []
        if body.ack:
            reason = body.reason.strip()
            if not reason:
                raise HTTPException(400, "a reason is needed")
            known = {p["port"] for p in entry["ports"] if p["can_ack"]}
            add = {n: {"by": user["username"], "reason": reason, "at": int(time.time())} for n in body.ports if n in known}
            if not add:
                raise HTTPException(400, "only ports with issues that are not shut down and have no link can be acknowledged")
        else:
            drop = body.ports
        await run(change_acks, state["store"], body.switch_id, add, drop)
        done = sorted(add) if body.ack else sorted(drop)
        request.state.journal_detail = f"{body.switch_id}: port(s) {', '.join(map(str, done))} {'acknowledged' if body.ack else 'back'}"[:200]
        return {"ok": True, "ports": done}

    @app.post("/api/stp/fix", dependencies=[Depends(same_origin)])
    async def fix(body: Fix, request: Request, user=Depends(admin)):
        sw = cfg.switch(body.switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        try:
            sw, creds = await state["poe"].ready(sw.id)         # the same rules as for every write
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text) from None
        if baseline.load(await run(state["store"].settings_get), baseline.ALLOWED).get(sw.id) != sw.host:
            raise HTTPException(403, "corrections are not allowed for this switch")
        checker = state["baseline"]
        async with checker.writing.setdefault(sw.id, asyncio.Lock()):
            checker.start_log(sw.id)
            try:
                result = await resolve(checker, sw, creds, body)
            finally:
                checker.end_log(sw.id)
        request.state.journal_detail = (f"{sw.id}: {result['written']} change(s)" + (" , stopped" if result["failed"] else ""))[:200]
        return result

    async def resolve(checker, sw, creds, body: Fix) -> dict[str, Any]:
        done: list[str] = []

        def note(*lines: str) -> None:
            checker.note(sw.id, *lines)

        async def reread() -> dict[str, Any]:
            note("reading the switch again")
            for attempt in range(1, REREAD_TRIES + 1):
                if await state["poller"].poll(sw):
                    break
                if attempt == REREAD_TRIES:
                    raise _Stop("the switch does not answer the poll")
                note(f"no answer, trying again in {REREAD_WAIT_S} seconds ({attempt + 1} of {REREAD_TRIES})")
                await asyncio.sleep(REREAD_WAIT_S)
            found = next((s for s in await current() if s["id"] == sw.id), None)
            return found or {"ports": [], "priority": None, "bpdu_guard": False}

        async def change(what: str, binds: list[tuple[str, Any]]) -> None:
            note(f"write {what}", *[f"    set [{o}] = {baseline.raw_text(v)}" for o, v in binds])
            if refused := await checker.send_io(sw, creds, [(what, binds)]):
                raise _Stop(refused[0])
            oids = [o for o, _ in binds]
            try:
                got = await checker.read_io(sw, creds, oids)
            except ConnectionError as exc:
                raise _Stop(f"{what}: no answer after writing ({exc})") from None
            note(*[f"    read [{o}] = {baseline.raw_text(v)}" for o, v in zip(oids, got)])
            wrong = [o for (o, v), g in zip(binds, got) if g != (v[1] if isinstance(v, tuple) else v)]
            if wrong or len(got) != len(oids):
                raise _Stop(f"{what}: the switch does not say what was written")
            note("    the switch answers and says what was written")
            done.append(what)

        failed = ""
        try:
            entry = await reread()                              # decide on what the switch says now
            if body.priority and entry["priority"]:
                want = entry["priority"]["want"]
                await change(f"bridge priority {want}", [(CST_PRIORITY, ("unsigned", want))])
                await reread()
                note(f"waiting {SETTLE_S} seconds")
                await asyncio.sleep(SETTLE_S)
                entry = await reread()
            index = {p["port"]: p["ifindex"] for p in
                     ((await run(state["store"].snapshots_all)).get(sw.id, {}).get("snapshot") or {}).get("ports") or []
                     if p.get("ifindex")}
            for port in entry["ports"]:
                if not port["fix"] or (port["ack"] if body.ports is None else port["port"] not in body.ports):
                    continue
                columns = [FIXES[k] for k in port["fix"]]
                await change(f"port {port['port']}: {', '.join(c[2] for c in columns)}",
                             [(f"{column}.{index[port['port']]}", value) for column, value, _ in columns])
            if body.bpdu_guard and entry["bpdu_guard"]:
                rows = await run(state["store"].snapshots_all)
                uplinks = link_ports(cfg, rows, topology.build(cfg, rows)["links"], sw.id)
                edge = [p["port"] for p in (rows[sw.id]["snapshot"].get("ports") or [])
                        if p["port"] in uplinks and (p.get("stpx") or {}).get("admin_edge")]
                if edge:
                    raise _Stop(f"BPDU Guard left alone: link port(s) {', '.join(map(str, edge))} are set as edge ports")
                await change("BPDU Guard on (whole switch)", [(BPDU_GUARD_MODE, 1)])
        except _Stop as exc:
            failed = str(exc)
            note(f"STOPPED: {failed}")
        left: list[str] = []
        unconfirmed = False
        try:
            entry = await reread()                              # the proof: what is still to be said
            left = [f"port {p['port']}" for p in entry["ports"] if p["fix"] and (not p["ack"] if body.ports is None else p["port"] in body.ports)]
            if body.priority and entry["priority"]:
                left.append("bridge priority")
        except _Stop as exc:
            failed = failed or str(exc)
            unconfirmed = True                                  # what is open is not known then
            note(f"STOPPED: {exc}")
        said = ("UNCONFIRMED: the switch did not answer the last read, press Refresh" if unconfirmed
                else f"still open: {', '.join(left)}" if left else "nothing left open of what was chosen")
        note(f"summary: {len(done)} change(s), {said}", "nothing was saved on the switch")
        return {"written": len(done), "done": done, "failed": failed, "left": left, "unconfirmed": unconfirmed}
