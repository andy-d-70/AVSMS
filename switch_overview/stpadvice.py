"""Spanning tree advice (administrators only, read only).

Looks at what the last polls read of spanning tree (bridge priority, whether a switch is the root, which ports are
blocked) and of the links between the switches, and says what could be better: the root should be the best
connected switch, there should be a backup root, equal priorities leave the root to a MAC address, a blocked link
should not be the faster one. It never changes anything on a switch; the figures are advice to act on by hand.
The NETGEAR spanning tree tables are read as "inferred, unverified" (see the README): treat the advice accordingly.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from . import topology
from .config import AppCfg

DEFAULT_PRIORITY = 32768
CORE_PRIORITY, BACKUP_PRIORITY = 4096, 8192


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


def advise(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    names = {sw.id: sw.name for sw in cfg.all_switches()}
    info: dict[str, dict[str, Any]] = {}
    for sw in cfg.all_switches():
        snap = (rows.get(sw.id) or {}).get("snapshot")
        if snap and sw.id not in cfg.disabled:
            rstp = snap.get("rstp") or {}
            info[sw.id] = {"priority": rstp.get("priority"), "root": bool(rstp.get("root")), "read": bool(rstp)}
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
        return {"advice": advice, "networks": 0, "checked": len(info), "note": NOTE}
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
    order = {"warn": 0, "info": 1}
    advice.sort(key=lambda a: order[a["level"]])
    return {"advice": advice, "networks": len(networks), "checked": len(info), "note": NOTE}


NOTE = ("Advice from the last polls: bridge priority, root and blocked ports of the NETGEAR table (its meaning is inferred, not verified), "
        "and the LLDP links. Path costs, edge ports and BPDU guard are not read. Nothing is changed on any switch.")


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user) -> None:
    @app.get("/api/stp")
    async def stp(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the spanning tree advice")
        rows = await asyncio.to_thread(state["store"].snapshots_all)
        return await asyncio.to_thread(advise, cfg, rows)
