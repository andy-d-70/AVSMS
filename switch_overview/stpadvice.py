"""Spanning tree advice (administrators only, read only).

Looks at what the last polls read of spanning tree (bridge priority, whether a switch is the root, which ports are
blocked) and of the links between the switches, and says what could be better: the root should be the best
connected switch, there should be a backup root, equal priorities leave the root to a MAC address, a blocked link
should not be the faster one. It never changes anything on a switch; the figures are advice to act on by hand.
The NETGEAR spanning tree tables are read as "inferred, unverified" (see the README): treat the advice accordingly.
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from . import neighbors, topology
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


LISTED_PORTS = 12
RECENT_S = 7 * 86400          # a BPDU counter that rose within a week: something behind the port still sends


def _ports(numbers: list[int]) -> str:
    shown = ", ".join(str(n) for n in sorted(numbers)[:LISTED_PORTS])
    return shown + (f" and {len(numbers) - LISTED_PORTS} more" if len(numbers) > LISTED_PORTS else "")


def client_ports(cfg: AppCfg, rows: dict[str, dict[str, Any]], names: dict[str, str]) -> tuple[list[dict[str, Any]], int]:
    """Advice on the ports that devices are plugged into (not a link to another switch, not part of an aggregation).
    Uses the per port values of the NETGEAR table (snmp.stp_port); a switch that gave none is left out."""
    sys_names = {sid: (((r.get("snapshot") or {}).get("sys") or {}).get("name") or "") for sid, r in rows.items()}
    found: dict[str, dict[str, list[tuple[str, list[int]]]]] = {k: {} for k in ("edge", "bpdu", "bpdu_now", "root", "tcn", "unused", "guard", "autoedge", "filter")}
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
            if not up and not port.get("neighbors"):
                bad["unused"].append(port["port"])
            if more.get("edge") is False and up and port.get("stp") == "forwarding":
                bad["edge"].append(port["port"])
            if more.get("bpdu_at") and now - more["bpdu_at"] <= RECENT_S:
                bad["bpdu_now"].append(port["port"])
            elif (more.get("bpdu") or 0) > 0:
                bad["bpdu"].append(port["port"])
            if up and (more.get("admin_edge") or more.get("edge")) and more.get("bpdu_guard") is False:
                bad["guard"].append(port["port"])
            if up and more.get("auto_edge") is False and not more.get("admin_edge"):
                bad["autoedge"].append(port["port"])
            if more.get("bpdu_filter") is True:
                bad["filter"].append(port["port"])
            if more.get("root_guard") is False:
                bad["root"].append(port["port"])
            if more.get("tcn_guard") is False:
                bad["tcn"].append(port["port"])
        for kind, numbers in bad.items():
            if numbers:
                found[kind].setdefault(sw.id, []).append(("", numbers))
    out: list[dict[str, Any]] = []

    def add(level: str, title: str, text: str, kind: str) -> None:
        if found[kind]:
            lines = "; ".join(f"{names.get(i, i)}: {_ports(v[0][1])}" for i, v in sorted(found[kind].items(), key=lambda x: names.get(x[0], x[0]))[:20])
            out.append({"level": level, "title": title, "text": f"{text} {lines}.",
                        "switches": [{"id": i, "name": names.get(i, i)} for i in sorted(found[kind])][:50]})

    add("warn", "Client ports that are not acting as edge ports", "A device is plugged in, but spanning tree does not treat the port as an edge "
        "port: it waits before forwarding and a topology change follows when the device starts. Auto Edge may be off, or the device sends spanning tree "
        "messages (a small switch). Ports:", "edge")
    add("warn", "Spanning tree messages keep arriving on client ports", "The BPDU counter of these ports rose within the last week: something behind them "
        "(a small switch, or a device with its own spanning tree) is sending BPDUs. Without BPDU Guard it can join the tree. Ports:", "bpdu_now")
    add("info", "Client ports that received spanning tree messages", "These ports counted BPDUs (MSTP, RSTP or STP), but none was seen to arrive since this "
        "server has watched: a device that sent some when its link came up, or before. Ports:", "bpdu")
    add("info", "Edge client ports without BPDU Guard", "These ports are edge ports, but BPDU Guard is not in effect: a switch plugged in here would join the "
        "spanning tree instead of being shut down. Ports:", "guard")
    add("info", "Client ports with Auto Edge off", "Auto Edge is off and the port is not set as an edge port by hand, so it never becomes one by itself. Ports:", "autoedge")
    add("warn", "Client ports with BPDU Filter on", "The port neither sends nor accepts BPDUs, so a loop made behind it is never seen by spanning tree. "
        "Use it only where you really need it. Ports:", "filter")
    add("info", "Client ports without Root Guard", "Your baseline has Root Guard on every client port, so a device behind it can never become the root. Ports:", "root")
    add("info", "Client ports without TCN Guard", "Your baseline has TCN Guard on every client port, so a device that comes and goes does not "
        "flush the address tables of the network. Ports:", "tcn")
    add("info", "Unused ports that are not shut down", "Your baseline shuts unused ports down. These are enabled with no link and no neighbour. Ports:", "unused")
    return out, read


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
    root_guarded: dict[str, list[int]] = {}
    for sid in info:
        found = [p["port"] for p in (rows[sid]["snapshot"].get("ports") or []) if (p.get("stpx") or {}).get("root_port") and (p.get("stpx") or {}).get("root_guard")]
        if found:
            root_guarded[sid] = found
    if root_guarded:
        add("warn", "Root Guard on the root port", "Root Guard belongs on ports that face away from the root. On the port that leads to the root it can put the "
            "uplink into the discarding state as soon as the root bridge sends better information, and cut the switch off. Ports: " + "; ".join(
                f"{names.get(i, i)}: {_ports(v)}" for i, v in sorted(root_guarded.items(), key=lambda x: names.get(x[0], x[0]))[:20]) + ". "
            "(The root port is inferred: a forwarding port whose segment is led by another bridge.)", sorted(root_guarded))
    advice += client_ports(cfg, rows, names)[0]
    order = {"warn": 0, "info": 1}
    advice.sort(key=lambda a: order[a["level"]])
    return {"advice": advice, "networks": len(networks), "checked": len(info), "note": NOTE}


NOTE = ("Advice from the last polls: bridge priority, root and blocked ports of the NETGEAR table (its meaning is inferred, not verified), "
        "and the LLDP links; for client ports also edge, Root Guard, TCN Guard BPDU Guard, Auto Edge, BPDU Filter and the BPDUs received (MSTP, RSTP, STP; places from the NETGEAR MIBs, decoded on an M4250). "
        "The client port checks follow one baseline (edge, Root Guard and TCN Guard on, unused ports shut). Nothing is changed on any switch.")


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user) -> None:
    @app.get("/api/stp")
    async def stp(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the spanning tree advice")
        rows = await asyncio.to_thread(state["store"].snapshots_all)
        return await asyncio.to_thread(advise, cfg, rows)
