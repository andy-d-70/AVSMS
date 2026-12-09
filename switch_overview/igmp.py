"""IGMP snooping overview and advice (administrators only, read only).

Uses what the last polls read from the NETGEAR snooping tables (snmp.igmp_switch, snmp.igmp_port) and the learnt
multicast groups of the standard bridge tables. Says where snooping is off, where nothing queries, which ports are
static multicast router ports, and which client ports probably have a switch behind them. Nothing is changed on a switch.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from . import neighbors
from .config import AppCfg
from .stpadvice import _ports

BEHIND_MIN_GROUPS = 10            # fewer groups through a port say nothing
BEHIND_SHARE = 0.5                # a port that carries half of the switch's groups


def overview(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    names = {sw.id: sw.name for sw in cfg.all_switches()}
    sys_names = {sid: (((r.get("snapshot") or {}).get("sys") or {}).get("name") or "") for sid, r in rows.items()}
    switches: list[dict[str, Any]] = []
    for sw in cfg.all_switches():
        snap = (rows.get(sw.id) or {}).get("snapshot")
        if not snap or sw.id in cfg.disabled or not snap.get("igmp"):
            continue
        ig = snap["igmp"]
        ports = snap.get("ports") or []
        behind = []
        for port in ports:
            groups = (port.get("mcast") or {}).get("groups") or 0
            if (groups >= BEHIND_MIN_GROUPS and groups >= BEHIND_SHARE * ig["groups"] and (port.get("stpx") or {}).get("bpdu")
                    and not port.get("lag") and not any(neighbors.known_switch(cfg, sw.id, n, sys_names) for n in neighbors.of(port))):
                behind.append(port["port"])
        switches.append({"id": sw.id, "name": names[sw.id], "on": ig["on"], "querier_on": ig["querier_on"],
                         "vlans_on": len(ig["vlans_on"]), "vlans_off": ig["vlans_off"], "queriers": ig["queriers"], "groups": ig["groups"],
                         "router_ports": [p["port"] for p in ports if (p.get("mcast") or {}).get("router")],
                         "router_ports_seen": [p["port"] for p in ports if (p.get("mcast") or {}).get("fwd_all") and not (p.get("mcast") or {}).get("router")],
                         "router_ports6": [p["port"] for p in ports if (p.get("mcast") or {}).get("router6")], "mld": ig.get("mld"), "behind": behind})
    switches.sort(key=lambda s: s["name"])
    return {"switches": switches, "advice": advise(switches), "note": NOTE}


def advise(switches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(level: str, title: str, text: str, chosen: list[dict[str, Any]]) -> None:
        if chosen:
            out.append({"level": level, "title": title, "text": text, "switches": [{"id": s["id"], "name": s["name"]} for s in chosen][:50]})

    add("info", "IGMP snooping is off", "Snooping is switched off on these switches: multicast is flooded to every port of the VLAN.",
        [s for s in switches if not s["on"]])
    live = [s for s in switches if s["on"]]
    if live and not any(s["queriers"] for s in switches):
        add("warn", "No IGMP querier found", "Snooping is on, but no switch acts as querier in any VLAN. Without a querier (here or on a multicast router) "
            "the learnt groups time out and multicast may stop reaching its receivers. Check that a router queries these VLANs, or enable the "
            "snooping querier on one switch per VLAN.", live)
    add("info", "VLANs with snooping off", "On these switches snooping is on, but not in every VLAN (" + "; ".join(
        f"{s['name']}: {len(s['vlans_off'])} off, e.g. {', '.join(str(v) for v in s['vlans_off'][:5])}" for s in live if s["vlans_off"][:1]) + ").",
        [s for s in live if s["vlans_off"]])
    add("info", "Static multicast router ports", "Ports set as multicast router ports (all learnt groups are sent there): " + "; ".join(
        f"{s['name']}: {_ports(s['router_ports'])}" for s in switches if s["router_ports"]) + ".", [s for s in switches if s["router_ports"]])
    add("info", "Router ports reported by the standard table", "The standard bridge table (forward-all) lists these ports as multicast router ports "
        "in addition to the static ones (it may include ports learnt from queries): " + "; ".join(
            f"{s['name']}: {_ports(s['router_ports_seen'])}" for s in switches if s["router_ports_seen"]) + ".", [s for s in switches if s["router_ports_seen"]])
    add("info", "MLD (IPv6) snooping is off", "IGMP snooping is on, but MLD snooping is off: IPv6 multicast is flooded.",
        [s for s in live if s["mld"] is not None and not s["mld"]["on"]])
    add("info", "A switch is probably behind these client ports", "The port carries most of the switch's multicast groups and received spanning tree "
        "messages: a small switch or a device with its own bridge. Ports: " + "; ".join(f"{s['name']}: {_ports(s['behind'])}" for s in switches if s["behind"]) + ".",
        [s for s in switches if s["behind"]])
    order = {"warn": 0, "info": 1}
    out.sort(key=lambda a: order[a["level"]])
    return out


NOTE = ("From the last polls: the NETGEAR snooping tables (places taken from the published NETGEAR MIBs; the same on M4250, M4350 and M4300) and the "
        "learnt multicast groups. IGMP groups and MLD settings (the group count includes IPv6 groups, which the standard table lists by MAC address). Static router ports from the NETGEAR table; ports learnt from queries are only shown if the standard forward-all table lists them (the NETGEAR MIBs have no table for them). Nothing is changed on any switch.")


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user) -> None:
    @app.get("/api/igmp")
    async def igmp(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the IGMP overview")
        rows = await asyncio.to_thread(state["store"].snapshots_all)
        return await asyncio.to_thread(overview, cfg, rows)
