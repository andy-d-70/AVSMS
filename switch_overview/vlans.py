"""VLAN list and tracer: where does a VLAN exist - site, switch, port.

Answered from the stored poll data only; nothing is polled here. VLAN names and neighbor
names are claims of the devices.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Path

from . import access, neighbors
from .config import AppCfg


def _snapshot(rows: dict[str, dict[str, Any]], switch_id: str) -> dict[str, Any] | None:
    return (rows.get(switch_id) or {}).get("snapshot")


def _neighbor(port: dict[str, Any]) -> str:
    found = neighbors.of(port)
    name = next((n["sys_name"] for n in found if n.get("sys_name")), "")
    return f"{name} +{len(found) - 1}" if name and len(found) > 1 else name


def _members(snap: dict[str, Any]) -> dict[int, list[tuple[dict, str]]]:
    """VLAN id -> [(port, "untagged" | "tagged")]"""
    found: dict[int, list] = {}
    for port in snap.get("ports") or []:
        for how in ("untagged", "tagged"):
            for vid in port.get(how) or []:
                found.setdefault(int(vid), []).append((port, how))
    return found


def _shown(cfg: AppCfg, site) -> list:
    """The site's own switches and those of other sites that are also shown in it."""
    return [*site.switches, *(sw for s in cfg.sites if s.id != site.id for sw in s.switches if site.id in sw.also)]


def overview(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Every VLAN with, per site, on how many switches and ports it is."""
    names: dict[int, Counter] = {}
    vlans: dict[int, dict[str, dict[str, int]]] = {}
    sites = []
    for site in cfg.sites:
        nodata, shown = 0, _shown(cfg, site)
        for sw in shown:
            if sw.id in cfg.disabled:       # its last data would look current
                continue
            snap = _snapshot(rows, sw.id)
            if not snap:
                nodata += 1
                continue
            defined = {int(k): v for k, v in (snap.get("vlans") or {}).items()}
            members = _members(snap)
            for vid in defined.keys() | members.keys():
                names.setdefault(vid, Counter())
                if defined.get(vid):
                    names[vid][defined[vid]] += 1
                cell = vlans.setdefault(vid, {}).setdefault(site.id, {"switches": 0, "ports": 0, "defined": 0})
                if vid in members:
                    cell["switches"] += 1
                    cell["ports"] += len(members[vid])
                else:                           # known to the switch, but on no port
                    cell["defined"] += 1
        sites.append({"id": site.id, "name": site.name, "switches": len(shown), "nodata": nodata})
    return {"sites": sites, "vlans": [
        {"id": vid, "name": names[vid].most_common(1)[0][0] if names[vid] else "",
         "other_names": [n for n, _ in names[vid].most_common()[1:]], "sites": vlans[vid]}
        for vid in sorted(vlans)]}


def trace(cfg: AppCfg, rows: dict[str, dict[str, Any]], vid: int) -> dict[str, Any]:
    """One VLAN: every switch, and on the switches that have it every port."""
    sites, name = [], Counter()
    sys_names = access.sys_names(rows)

    def other_end(own_id: str, port: dict) -> str:
        """Name of the known switch at the far end of a port, or ""."""
        for lldp in neighbors.of(port):
            other = neighbors.known_switch(cfg, own_id, lldp, sys_names)
            if other and cfg.switch(other):
                return cfg.switch(other).name
        return ""

    for site in cfg.sites:
        switches = []
        for sw in _shown(cfg, site):
            off = sw.id in cfg.disabled
            snap = None if off else _snapshot(rows, sw.id)
            entry = {"id": sw.id, "name": sw.name, "host": sw.host, "state": "disabled" if off else "nodata", "ports": [],
                     "vlan_name": "", "error": bool((rows.get(sw.id) or {}).get("error"))}
            if snap:
                entry["vlan_name"] = (snap.get("vlans") or {}).get(str(vid)) or ""
                if entry["vlan_name"]:
                    name[entry["vlan_name"]] += 1
                entry["ports"] = [{
                    "link_to": (link := other_end(sw.id, p)),
                    "trunk": bool(link) or len(p.get("tagged") or []) > 1,
                    "port": p.get("port"), "how": how, "up": p.get("oper") == "up", "speed": p.get("speed") or 0,
                    "alias": p.get("alias") or "",
                    "neighbor": _neighbor(p), "blocked": p.get("stp") == "blocked",
                } for p, how in _members(snap).get(vid, [])]
                entry["ports"].sort(key=lambda p: p["port"])
                known = str(vid) in (snap.get("vlans") or {})
                entry["state"] = "ports" if entry["ports"] else "defined" if known else "absent"
            switches.append(entry)
        sites.append({"id": site.id, "name": site.name, "switches": switches})
    return {"id": vid, "name": name.most_common(1)[0][0] if name else "", "sites": sites}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, vlan_colors, vlan_types) -> None:
    async def answer(user: dict[str, Any], build, *args) -> dict[str, Any]:
        seen = access.view(cfg, user)
        rows = access.rows_for(cfg, seen, await asyncio.to_thread(state["store"].snapshots_all))
        data = build(seen, rows, *args)
        data["vlan_colors"], data["vlan_types"] = await vlan_colors("", user), await vlan_types("", user)
        notes = await asyncio.to_thread(state["store"].vlan_notes_all)
        data["notes"] = {str(k): t for k, t in notes.items() if access.vlan_ok(seen, k)}
        return data

    @app.get("/api/vlans")
    async def vlan_list(user=Depends(require_user)):
        return await answer(user, overview)

    @app.get("/api/vlans/{vid}")
    async def vlan_trace(vid: int = Path(ge=1, le=4094), user=Depends(require_user)):
        if not access.vlan_ok(access.view(cfg, user), vid):
            raise HTTPException(404, f"VLAN {vid} is on no switch")
        data = await answer(user, trace, vid)
        if not any(sw["state"] in ("ports", "defined") for s in data["sites"] for sw in s["switches"]):
            if not any(sw["state"] == "nodata" for s in data["sites"] for sw in s["switches"]):
                raise HTTPException(404, f"VLAN {vid} is on no switch")
        return data
