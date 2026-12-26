"""Spanning tree advice (administrators only).

Looks at what the last polls read of spanning tree (bridge priority, whether a switch is the root, which ports are
blocked) and of the links between the switches, and says what could be better: the root should be the best
connected switch, there should be a backup root, equal priorities leave the root to a MAC address, a blocked link
should not be the faster one. The advice itself changes nothing (stpfix.py resolves client ports on request).
The NETGEAR spanning tree tables are read as "inferred, unverified" (see the README): treat the advice accordingly.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import neighbors, topology
from .config import AppCfg

DEFAULT_PRIORITY = 32768
CORE_PRIORITY, BACKUP_PRIORITY = 0, 8192
# distribution: anything from here to below the default is right; the second value is the one suggested
DISTRIBUTION_LOWEST, DISTRIBUTION_PRIORITY = 12288, 16384
PRIORITY_STEP, HIGHEST_PRIORITY = 4096, 61440
MAX_DIAMETER = 7              # switches in a row that the default timers (Max Age 20) are meant for


def _components(ids: set[str], links: list[dict[str, Any]]) -> list[set[str]]:
    near: dict[str, set[str]] = defaultdict(set)
    for link in links:
        near[link["a"]].add(link["b"])
        near[link["b"]].add(link["a"])
    left, found = set(ids), []
    while left:
        group, todo = set(), [min(left)]
        while todo:
            at = todo.pop()
            if at in group:
                continue
            group.add(at)
            todo += [o for o in near[at] if o in ids and o not in group]
        left -= group
        found.append(group)
    return found


# The STP baseline for client ports: what an administrator wants checked. Empty (the start): no setting is checked.
# name -> (the value the port should have, the kind of the finding)
PROFILE = {"admin_edge": (True, "adminedge"), "auto_edge": (True, "autoedge"), "bpdu_guard": (True, "guard"), "root_guard": (True, "root"),
           "loop_guard": (False, "loop"), "tcn_guard": (True, "tcn"), "unused_shut": (None, "unused")}
# offered by "Fill with recommended values": only what vendor and protocol documentation support
RECOMMENDED = ("admin_edge", "auto_edge", "bpdu_guard", "root_guard", "loop_guard")
CHECKED = "stp_profile"


def profile(values: dict[str, str]) -> frozenset[str]:
    try:
        found = json.loads(values.get(CHECKED) or "[]")
    except ValueError:
        return frozenset()
    return frozenset(n for n in found if n in PROFILE) if isinstance(found, list) else frozenset()


LISTED_PORTS = 12
RECENT_S = 7 * 86400          # a BPDU counter that rose within a week: something behind the port still sends


def _ports(numbers: list[int]) -> str:
    shown = ", ".join(str(n) for n in sorted(numbers)[:LISTED_PORTS])
    return shown + (f" and {len(numbers) - LISTED_PORTS} more" if len(numbers) > LISTED_PORTS else "")


def _listed(found: dict[str, list[int]], names: dict[str, str]) -> list[dict[str, Any]]:
    """Per switch: the ports an advice is about; the page counts them and links each."""
    return [{"id": i, "name": names.get(i, i), "ports": sorted(v)}
            for i, v in sorted(found.items(), key=lambda x: names.get(x[0], x[0]))[:50]]


def _walk(start: str, group: set[str], links: list[dict[str, Any]]) -> dict[str, str | None]:
    """{switch: the one it hangs from}, going out from `start`, nearest first. Links spanning tree holds back are
    used only for what cannot be reached without them."""
    parent: dict[str, str | None] = {start: None}
    for usable in ([l for l in links if not l.get("blocked")], links):
        near: dict[str, set[str]] = defaultdict(set)
        for link in usable:
            near[link["a"]].add(link["b"])
            near[link["b"]].add(link["a"])
        queue = list(parent)
        for at in queue:
            for other in sorted(near[at]):
                if other in group and other not in parent:
                    parent[other] = at
                    queue.append(other)
    return parent


def _diameter(parent: dict[str, str | None]) -> int:
    """Switches on the longest way through the tree."""
    deepest: dict[str, int] = {}                     # switch -> switches in the longest chain below and including it
    longest = 0
    for sid in reversed(list(parent)):               # children come after their parents
        mine = deepest.setdefault(sid, 1)
        up = parent[sid]
        if up is None:
            longest = max(longest, mine)
            continue
        other = deepest.get(up, 1)
        longest = max(longest, other + mine)
        deepest[up] = max(other, mine + 1)
    return longest


def plan_network(group: set[str], info: dict[str, dict[str, Any]], links: list[dict[str, Any]],
                 names: dict[str, str]) -> dict[str, Any]:
    """One linked network: each switch's place, its priority and the recommended one. The configured root is the
    core and the next lowest priority below the default the backup; only what is missing is suggested."""
    prio = {i: info[i]["priority"] if info[i]["priority"] is not None else DEFAULT_PRIORITY for i in group}
    best = sorted(group, key=lambda i: (prio[i], -info[i]["degree"], names.get(i, i)))
    chosen = prio[best[0]] < DEFAULT_PRIORITY
    roots = [i for i in best if info[i]["root"]]
    if chosen:
        core = roots[0] if roots else best[0]
    else:                                            # nobody chose: suggest the best connected
        core = min(group, key=lambda i: (-info[i]["degree"], names.get(i, i)))
    parent = _walk(core, group, links)
    lower = [i for i in best if i != core and prio[i] < DEFAULT_PRIORITY]
    if lower:
        backup, backup_set = lower[0], True
    else:
        backup = min((i for i in group if i != core), key=lambda i: (parent.get(i) != core, -info[i]["degree"], names.get(i, i)))
        backup_set = False
    children: dict[str, list[str]] = defaultdict(list)
    for sid, up in parent.items():
        if up is not None:
            children[up].append(sid)

    role: dict[str, str] = {}
    wanted: dict[str, int] = {}
    level: dict[str, int] = {}                       # distribution or access switches above, itself not counted
    rows: list[dict[str, Any]] = []

    def visit(sid: str, depth: int) -> None:
        p, up = prio[sid], parent[sid]
        below = len(children[sid])
        if sid == core:
            role[sid], wanted[sid] = "core", CORE_PRIORITY
            ok = chosen and all(p < prio[o] for o in group if o != sid)
        elif sid == backup:
            role[sid], wanted[sid] = "backup", BACKUP_PRIORITY
            ok = backup_set and prio[core] < p and all(p < prio[o] for o in group if o not in (core, sid))
        elif below > 1 or (below == 1 and p < DEFAULT_PRIORITY):
            role[sid] = "distribution"
            level[sid] = level[up] + 1 if role.get(up) == "distribution" else 0
            wanted[sid] = min(DISTRIBUTION_PRIORITY + level[sid] * PRIORITY_STEP, DEFAULT_PRIORITY - PRIORITY_STEP)
            floor = max(prio[backup] if backup_set else BACKUP_PRIORITY, DISTRIBUTION_LOWEST - 1)
            ok = floor < p < DEFAULT_PRIORITY
        else:
            role[sid] = "access"
            level[sid] = level[up] + 1 if role.get(up) == "access" else 0
            wanted[sid] = min(DEFAULT_PRIORITY + level[sid] * PRIORITY_STEP, HIGHEST_PRIORITY)
            ok = p == wanted[sid]
        rows.append({"id": sid, "name": names.get(sid, sid), "role": role[sid], "depth": depth,
                     "priority": info[sid]["priority"], "recommended": None if ok else wanted[sid],
                     "suggested": (sid == core and not chosen) or (sid == backup and not backup_set)})
        for child in sorted(children[sid], key=lambda i: (i != backup, names.get(i, i))):
            visit(child, depth + 1)

    visit(core, 0)
    return {"name": names.get(core, core), "switches": rows, "diameter": _diameter(parent)}


def client_ports(cfg: AppCfg, rows: dict[str, dict[str, Any]], names: dict[str, str],
                 wanted: frozenset[str] = frozenset()) -> tuple[list[dict[str, Any]], int]:
    """Advice on the ports that devices are plugged into (not a link to another switch, not part of an aggregation).
    Uses the per port values of the NETGEAR table (snmp.stp_port); a switch that gave none is left out."""
    sys_names = neighbors.names_of(rows)
    found: dict[str, dict[str, list[tuple[str, list[int]]]]] = {k: {} for k in ("edge", "bpdu", "bpdu_now", "filter", *(kind for _, kind in PROFILE.values()))}
    read, now = 0, time.time()
    for sw in cfg.all_switches():
        snap = (rows.get(sw.id) or {}).get("snapshot")
        if not snap or sw.id in cfg.disabled:
            continue
        ports = snap.get("ports") or []
        if not any(p.get("stpx") for p in ports):
            continue
        read += 1
        bad: dict[str, list[int]] = {k: [] for k in found}
        for port in ports:
            if port.get("lag") or any(neighbors.known_switch(cfg, sw.id, n, sys_names) for n in neighbors.of(port)):
                continue                                    # a link, or a member of one: not a client port
            more, up, shut = port.get("stpx") or {}, port.get("oper") == "up", port.get("admin") == "down"
            if shut:
                continue
            if "unused_shut" in wanted and not up and not port.get("neighbors"):
                bad["unused"].append(port["port"])
            if more.get("edge") is False and up and port.get("stp") == "forwarding":
                bad["edge"].append(port["port"])
            if more.get("bpdu_at") and now - more["bpdu_at"] <= RECENT_S:
                bad["bpdu_now"].append(port["port"])
            elif (more.get("bpdu") or 0) > 0:
                bad["bpdu"].append(port["port"])
            if more.get("bpdu_filter") is True:            # a hazard, said with every baseline
                bad["filter"].append(port["port"])
            for name in wanted - {"unused_shut"}:
                want, kind = PROFILE[name]
                # BPDU Guard is in effect only on a port that is, or is set to be, an edge port
                if name == "bpdu_guard" and not (up and (more.get("admin_edge") or more.get("edge"))):
                    continue
                if name == "auto_edge" and (not up or more.get("admin_edge")):
                    continue
                if more.get(name) is (not want):
                    bad[kind].append(port["port"])
        for kind, numbers in bad.items():
            if numbers:
                found[kind].setdefault(sw.id, []).append(("", numbers))
    out: list[dict[str, Any]] = []

    def add(level: str, title: str, text: str, kind: str) -> None:
        if found[kind]:
            out.append({"level": level, "title": title, "text": text, "kind": kind, "switches": [],
                        "ports": _listed({i: v[0][1] for i, v in found[kind].items()}, names)})

    add("warn", "Client ports that are not acting as edge ports", "A device is plugged in, but spanning tree does not treat the port as an edge "
        "port: it waits before forwarding and a topology change follows when the device starts. Auto Edge may be off, or the device sends spanning tree "
        "messages (a small switch).", "edge")
    add("warn", "Spanning tree messages keep arriving on client ports", "The BPDU counter of these ports rose within the last week: something behind them "
        "(a small switch, or a device with its own spanning tree) is sending BPDUs. Without BPDU Guard it can join the tree.", "bpdu_now")
    add("info", "Client ports that received spanning tree messages", "These ports counted BPDUs (MSTP, RSTP or STP), but none was seen to arrive since this "
        "server has watched: a device that sent some when its link came up, or before.", "bpdu")
    add("info", "Edge client ports without BPDU Guard", "These ports are edge ports, but BPDU Guard is not in effect: a switch plugged in here would join the "
        "spanning tree instead of being shut down.", "guard")
    add("info", "Client ports with Auto Edge off", "Auto Edge is off and the port is not set as an edge port by hand, so it never becomes one by itself.", "autoedge")
    add("warn", "Client ports with BPDU Filter on", "The port neither sends nor accepts BPDUs, so a loop made behind it is never seen by spanning tree. "
        "Use it only where you really need it.", "filter")
    add("info", "Client ports not set as edge ports", "Your STP baseline wants admin edge on for client ports, so a port forwards as soon as its link is up.", "adminedge")
    add("info", "Client ports without Root Guard", "Your STP baseline has Root Guard on every client port, so a device behind it can never become the root.", "root")
    add("info", "Client ports with Loop Guard on", "Your STP baseline has Loop Guard off on client ports: it is meant for links to other switches.", "loop")
    add("info", "Client ports without TCN Guard", "Your STP baseline has TCN Guard on every client port, so a device that comes and goes does not "
        "flush the address tables of the network.", "tcn")
    add("info", "Unused ports that are not shut down", "Your STP baseline shuts unused ports down. These are enabled with no link and no neighbour.", "unused")
    return out, read


def advise(cfg: AppCfg, rows: dict[str, dict[str, Any]], wanted: frozenset[str] = frozenset()) -> dict[str, Any]:
    names = {sw.id: sw.name for sw in cfg.all_switches()}
    info: dict[str, dict[str, Any]] = {}
    for sw in cfg.all_switches():
        snap = (rows.get(sw.id) or {}).get("snapshot")
        if snap and sw.id not in cfg.disabled:
            rstp = snap.get("rstp") or {}
            info[sw.id] = {"priority": rstp.get("priority"), "root": bool(rstp.get("root")), "read": bool(rstp),
                           "router": sw.kind == "router"}
    links = [l for l in topology.build(cfg, rows)["links"] if l["a"] in info and l["b"] in info and not l["off"]]
    upper = [l for l in links if l["up"]]
    for sid, i in info.items():
        i["degree"] = len({l["b"] if l["a"] == sid else l["a"] for l in upper if sid in (l["a"], l["b"])})

    advice: list[dict[str, Any]] = []

    def add(level: str, title: str, text: str, ids: list[str]) -> None:
        advice.append({"level": level, "title": title, "text": text, "switches": [{"id": i, "name": names.get(i, i)} for i in ids]})

    unread = sorted(i for i, v in info.items() if not v["read"])
    if info and len(unread) == len(info):
        add("info", "No spanning tree data yet", "None of the polled switches gave a spanning tree priority, so there is nothing to judge. "
            "Run the diagnostic (diag) against a switch to see whether the NETGEAR table is readable.", [])
        return {"advice": advice, "networks": 0, "plan": [], "checked": len(info), "note": NOTE}
    if unread:
        add("info", "Spanning tree not read on some switches", "These answered, but without a bridge priority; they are left out of the advice.", unread)

    networks = [g for g in _components({i for i, v in info.items() if v["read"]}, upper) if len(g) > 1]
    for group in networks:
        members = sorted(group, key=lambda i: (-info[i]["degree"], info[i]["priority"] if info[i]["priority"] is not None else DEFAULT_PRIORITY, names.get(i, i)))
        best = members[0]
        label = "this network" if len(networks) == 1 else f"the network around {names.get(best, best)}"
        roots = [i for i in sorted(group) if info[i]["root"]]
        prio = lambda i: info[i]["priority"] if info[i]["priority"] is not None else DEFAULT_PRIORITY      # noqa: E731
        if len(roots) > 1:
            add("warn", "Several roots in one linked network", f"{len(roots)} switches say they are the root in {label}. Either spanning tree is off "
                "on a link between them, the data is stale, or they are separate spanning tree domains.", roots)
        elif len(roots) == 1 and roots[0] != best and info[best]["degree"] > info[roots[0]]["degree"]:
            add("warn", "The root is not the best connected switch",
                f"{names.get(roots[0], roots[0])} (priority {prio(roots[0])}, {info[roots[0]]['degree']} links) is the root, but "
                f"{names.get(best, best)} has {info[best]['degree']} links. The root should be the core: give {names.get(best, best)} "
                f"priority {CORE_PRIORITY} and leave the others higher. Otherwise traffic may take detours.", [roots[0], best])
        lowest = min(prio(i) for i in group)
        tied = [i for i in sorted(group) if prio(i) == lowest]
        if len(group) > 2 and len(tied) == len(group):
            add("warn", "All switches have the same priority", f"Everything in {label} has priority {lowest}: the root is decided by the lowest MAC "
                f"address, often an old or remote switch. Give {names.get(best, best)} {CORE_PRIORITY}.", sorted(group))
        elif len(tied) > 1:
            add("warn", "A tie for the root", f"{len(tied)} switches share the lowest priority ({lowest}); the lowest MAC address wins. "
                "Give the one that should win a lower number.", tied)
        tuned = [i for i in group if prio(i) < DEFAULT_PRIORITY]
        if len(group) >= 4 and len(tuned) < 2:
            second = members[1]
            add("info", "No backup root", f"Only {len(tuned)} switch{'es have' if len(tuned) != 1 else ' has'} a lowered priority in {label}. "
                f"If the root fails, any switch may take over. Give {names.get(second, second)} priority {BACKUP_PRIORITY} as the second choice.", [second])
    rated = {i for i, v in info.items() if v["read"] and not v["router"]}
    plan = [plan_network(g, info, upper, names) for g in sorted(_components(rated, upper), key=min) if len(g) > 1]
    for network in plan:
        if network["diameter"] > MAX_DIAMETER:
            add("warn", "A long chain of switches", f"The longest way through the network around {network['name']} passes {network['diameter']} "
                f"switches. The default spanning tree timers are meant for {MAX_DIAMETER}: shorten the chain or connect switches nearer the core.",
                [network["switches"][0]["id"]])
    for link in links:
        if not link["blocked"]:
            continue
        ends = link.get("blocked_at") or []
        where = " and ".join(f"{names.get(e['switch'], e['switch'])} port {e['port']}" for e in ends) or "one end"
        speeds = [o["speed"] or 0 for o in upper if not o["blocked"] and any(e["switch"] in (o["a"], o["b"]) for e in ends)]
        faster = bool(speeds) and (link["speed"] or 0) > max(speeds)
        add("warn" if faster else "info", "A faster link is blocked" if faster else "A link is blocked by spanning tree",
            (f"Spanning tree holds back {names.get(link['a'], link['a'])} ↔ {names.get(link['b'], link['b'])} at {where} "
             f"({link['speed'] // 1000 if link['speed'] >= 1000 else link['speed']}{'G' if link['speed'] >= 1000 else 'M'}) "
             + ("while slower links carry the traffic. Lower the priority of the switch that should be nearer the root, or set the path cost, so the fast link is used."
                if faster else "as the redundant path. That is normal for a loop; check it is the one you want held back.")), [link["a"], link["b"]])
    root_guarded: dict[str, list[int]] = {}
    for sid in info:
        found = [p["port"] for p in (rows[sid]["snapshot"].get("ports") or []) if (p.get("stpx") or {}).get("root_port") and (p.get("stpx") or {}).get("root_guard")]
        if found:
            root_guarded[sid] = found
    if root_guarded:
        add("warn", "Root Guard on the root port", "Root Guard belongs on ports that face away from the root. On the port that leads to the root it can put the "
            "uplink into the discarding state as soon as the root bridge sends better information, and cut the switch off. "
            "(The root port is inferred: a forwarding port whose segment is led by another bridge.)", [])
        advice[-1]["ports"] = _listed(root_guarded, names)
        advice[-1]["kind"] = "rootport"
    advice += client_ports(cfg, rows, names, wanted)[0]
    order = {"warn": 0, "info": 1}
    advice.sort(key=lambda a: order[a["level"]])
    return {"advice": advice, "networks": len(networks), "plan": plan, "checked": len(info), "note": NOTE}


NOTE = ("Advice from the last polls: bridge priority, root and blocked ports of the NETGEAR table (its meaning is inferred, not verified), "
        "and the LLDP links; for client ports also edge, Root Guard, TCN Guard BPDU Guard, Auto Edge, BPDU Filter and the BPDUs received (MSTP, RSTP, STP; places from the NETGEAR MIBs). "
        "Which client port settings are checked is set under Admin > Baseline > STP. This list changes nothing on a switch.")


# Warnings an administrator has decided to ignore, one per warning and switch: {"priority:<switch>": {note, by, at}}.
# The kinds that can be ignored; more warnings join here.
IGNORED, KINDS = "stp_ignored", ("priority",)


def ignored(values: dict[str, str]) -> dict[str, dict[str, Any]]:
    try:
        found = json.loads(values.get(IGNORED) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


class Profile(BaseModel):
    checked: list[str] = Field(max_length=len(PROFILE))
    model_config = {"extra": "forbid"}


class Ignore(BaseModel):
    kind: str = Field(max_length=20)
    switch_id: str = Field(max_length=255)
    ignore: bool = True
    note: str = Field("", max_length=200)
    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin) -> None:
    saving = asyncio.Lock()

    @app.post("/api/stp/ignore", dependencies=[Depends(same_origin)])
    async def ignore(body: Ignore, request: Request, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators ignore spanning tree warnings")
        if body.kind not in KINDS or (body.ignore and not cfg.switch(body.switch_id)):
            raise HTTPException(404, "unknown warning or switch")
        async with saving:
            found = ignored(await asyncio.to_thread(state["store"].settings_get))
            key = f"{body.kind}:{body.switch_id}"
            if body.ignore:
                found[key] = {"note": body.note.strip(), "by": user["username"], "at": time.time()}
            else:
                found.pop(key, None)
            await asyncio.to_thread(state["store"].settings_set, {IGNORED: json.dumps(found) if found else ""})
        request.state.journal_detail = f"{body.switch_id}: {body.kind} warning {'ignored' if body.ignore else 'shown again'}"
        return {"ok": True}

    @app.get("/api/stp/profile")
    async def get_profile(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the spanning tree advice")
        checked = profile(await asyncio.to_thread(state["store"].settings_get))
        return {"checked": sorted(checked), "recommended": list(RECOMMENDED)}

    @app.post("/api/stp/profile", dependencies=[Depends(same_origin)])
    async def set_profile(body: Profile, request: Request, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators change the STP baseline")
        if unknown := set(body.checked) - set(PROFILE):
            raise HTTPException(422, f"unknown setting: {sorted(unknown)[0][:40]}")
        checked = sorted(set(body.checked))
        await asyncio.to_thread(state["store"].settings_set, {CHECKED: json.dumps(checked) if checked else ""})
        request.state.journal_detail = f"STP: {', '.join(checked) or 'empty'}"
        return {"ok": True}

    @app.get("/api/stp")
    async def stp(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the spanning tree advice")
        rows = await asyncio.to_thread(state["store"].snapshots_all)
        values = await asyncio.to_thread(state["store"].settings_get)
        result = await asyncio.to_thread(advise, cfg, rows, profile(values))
        aside = ignored(values)
        for network in result["plan"]:
            for line in network["switches"]:
                if note := aside.get(f"priority:{line['id']}"):
                    line["ignored"] = {"note": note.get("note", ""), "by": note.get("by", "")}
        names = {sw.id: sw.name for sw in cfg.all_switches()}
        result["ignored"] = [{"kind": kind, "switch_id": sid, "name": names.get(sid, sid), "note": v.get("note", ""), "by": v.get("by", "")}
                             for key, v in sorted(aside.items()) for kind, _, sid in [key.partition(":")]]
        return result
