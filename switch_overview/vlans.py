"""VLAN list and tracer: where does a VLAN exist - site, switch, port.

Answered from the stored poll data only; nothing is polled here. VLAN names and neighbor
names are claims of the devices.
"""
from __future__ import annotations

import asyncio
import re
from collections import Counter
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Path

from . import access, clients, makers, neighbors, comments, features
from .config import AppCfg


def _snapshot(rows: dict[str, dict[str, Any]], switch_id: str) -> dict[str, Any] | None:
    return (rows.get(switch_id) or {}).get("snapshot")


def _readable(name: str) -> bool:
    """A name somebody can read: not a MAC address or hex dump, mostly letters and digits."""
    return bool(name) and "\ufffd" not in name and not re.fullmatch(r"(?i)([0-9a-f]{2}:){3,}[0-9a-f]{2}", name) \
        and sum(c.isalnum() for c in name) * 2 >= len(name)


def _neighbor_mac(found: list[dict[str, Any]]) -> str:
    """12 hex digits of the first neighbor that tells its MAC address, or ""."""
    for n in found:
        mac = clients.own_mac(n.get("chassis")) or clients.own_mac(n.get("port_id"))
        if mac:
            return f"{mac:012x}"
    return ""


def _neighbor(port: dict[str, Any]) -> str:
    """Its name; if it has none to read, its IP or MAC address."""
    found = neighbors.of(port)
    mac = _neighbor_mac(found)
    name = next((n["sys_name"] for n in found if _readable(n.get("sys_name", ""))), "") \
        or next((n["address"] for n in found if n.get("address")), "") or (clients.colons(mac) if mac else "") \
        or next((n["sys_name"] for n in found if n.get("sys_name")), "")
    return f"{name} +{len(found) - 1}" if name and len(found) > 1 else name


def _members(snap: dict[str, Any]) -> dict[int, list[tuple[dict, str]]]:
    """VLAN id -> [(port, "untagged" | "tagged")]"""
    found: dict[int, list] = {}
    for port in snap.get("ports") or []:
        for how in ("untagged", "tagged"):
            for vid in port.get(how) or []:
                found.setdefault(int(vid), []).append((port, how))
    return found


def _device_label(item: dict[str, Any]) -> str:
    """Name, else IP address, else MAC address."""
    name = item.get("name") or ""
    if _readable(name):
        return name
    return next(iter(item.get("ips") or []), "") or (clients.colons(item["mac"]) if item.get("mac") else name)


def _port(p: dict[str, Any], how: str, link: str, devs: list[dict[str, Any]],
          all_devs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """One port of a VLAN trace, with what the filters and the handout need."""
    found = neighbors.of(p)
    up = p.get("oper") == "up"
    vlans = set(p.get("untagged") or []) | set(p.get("tagged") or [])
    first = _device_label(devs[0]) if devs else ""
    present_macs = {d["mac"] for d in devs}
    stale = [d["mac"] for d in (all_devs or []) if d["mac"] not in present_macs]
    return {
        "link_to": link, "trunk": bool(link) or len(p.get("tagged") or []) > 1,
        "port": p.get("port"), "how": how, "up": up, "speed": p.get("speed") or 0,
        "alias": p.get("alias") or "",
        "neighbor": _neighbor(p), "blocked": p.get("stp") == "blocked",
        "poe": p.get("poe") or "", "vlans": len(vlans),
        "has_neighbor": bool(found), "clients": len(devs),
        "device": f"{first} +{len(devs) - 1}" if first and len(devs) > 1 else first,
        "device_words": " ".join(w for d in devs[:20] for w in (d.get("vendor"), d.get("mac"), *d.get("ips", [])) if w),
        "empty": not up and not found and not devs,
        "bare_macs": stale[:4],
        # who made what is on the port: the device, else the neighbor, else what was there last
        "vendor": next((d["vendor"] for d in devs if d.get("vendor")), "")
                  or (clients.vendor(mac) if (mac := _neighbor_mac(found) or next(iter(stale), "")) else ""),
    }


def _shown(cfg: AppCfg, site) -> list:
    """The site's own switches and those of other sites that are also shown in it."""
    return [*site.switches, *(sw for s in cfg.sites if s.id != site.id for sw in s.switches if site.id in sw.also)]


def summed(items: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    """One row per vendor or neighbour for the list: how many devices, and per site on which switches and VLANs."""
    found: dict[str, dict[str, Any]] = {}
    for i in items:
        if not (name := i[field]):
            continue
        row = found.setdefault(name, {"name": name, "count": 0, "seen": 0, "sites": {}})
        row["count"] += 1
        row["seen"] = max(row["seen"], i.get("seen") or float("inf"))     # no time: it is there now
        at = row["sites"].setdefault(i["site"], {"count": 0, "switches": set(), "vlans": set()})
        at["count"] += 1
        at["switches"].add(i["switch"])
        if i["vlan"] is not None:
            at["vlans"].add(i["vlan"])
    rows = sorted(found.values(), key=lambda r: r["name"].casefold())[:500]
    for row in rows:
        row["seen"] = 0 if row["seen"] == float("inf") else row["seen"]
        row["sites"] = {s: {"count": a["count"], "switches": sorted(a["switches"]), "vlans": sorted(a["vlans"])}
                        for s, a in row["sites"].items()}
    return rows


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
        sites.append({"id": site.id, "name": site.title, "switches": len(shown), "nodata": nodata})
    return {"sites": sites, "vlans": [
        {"id": vid, "name": names[vid].most_common(1)[0][0] if names[vid] else "",
         "other_names": [n for n, _ in names[vid].most_common()[1:]], "sites": vlans[vid]}
        for vid in sorted(vlans)]}


def trace(cfg: AppCfg, rows: dict[str, dict[str, Any]], vid: int,
          devices: dict[tuple[str, int], list[dict[str, Any]]] | None = None,
          all_devices: dict[tuple[str, int], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """One VLAN: every switch, and on the switches that have it every port. devices: client devices by (switch, port)."""
    devices = devices or {}
    all_devices = all_devices or {}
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
                entry["ports"] = [_port(p, how, other_end(sw.id, p),
                                        devices.get((sw.id, p.get("port")), []),
                                        all_devices.get((sw.id, p.get("port")), []))
                                  for p, how in _members(snap).get(vid, [])]
                entry["ports"].sort(key=lambda p: p["port"])
                known = str(vid) in (snap.get("vlans") or {})
                entry["state"] = "ports" if entry["ports"] else "defined" if known else "absent"
            switches.append(entry)
        sites.append({"id": site.id, "name": site.title, "switches": switches})
    return {"id": vid, "name": name.most_common(1)[0][0] if name else "", "sites": sites}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, vlan_colors, vlan_types) -> None:
    async def answer(user: dict[str, Any], build, *args) -> dict[str, Any]:
        seen = access.view(cfg, user)
        rows = access.rows_for(cfg, seen, await asyncio.to_thread(state["store"].snapshots_all))
        data = build(seen, rows, *args)
        data["vlan_colors"], data["vlan_types"] = await vlan_colors("", user), await vlan_types("", user)
        reset = await asyncio.to_thread(state["store"].colors_reset)          # "back to the imported colour" for these
        data["vlan_reset"] = [v for v in reset if access.vlan_ok(seen, v)]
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
        seen = access.view(cfg, user)
        items, all_items = await asyncio.gather(
            asyncio.to_thread(clients.items_for, state["store"], cfg, seen),
            asyncio.to_thread(clients.items_for_all, state["store"], cfg, seen),
        )
        data = await answer(user, trace, vid, clients.by_port(items), clients.by_port(all_items))
        if not any(sw["state"] in ("ports", "defined") for s in data["sites"] for sw in s["switches"]):
            if not any(sw["state"] == "nodata" for s in data["sites"] for sw in s["switches"]):
                raise HTTPException(404, f"VLAN {vid} is on no switch")
        return data

    @app.get("/api/vendors")
    async def vendors(q: str = "", by: str = "maker", exact: bool = False, user=Depends(require_user)):
        """Who makes the client devices (from the MAC addresses) and which neighbours they sit behind; with q (a pattern,
        see makers.py) the devices of the makers (by=maker) or behind the neighbours (by=neighbour) that match it."""
        features.need(user, "vendors")
        seen = access.view(cfg, user)
        by = "neighbour" if by == "neighbour" else "maker"
        items = await asyncio.to_thread(clients.items_for, state["store"], cfg, seen)
        if user.get("vlans") is not None:             # a list of VLANs: only devices in one of them
            items = [i for i in items if i["vlan"] is not None]
        exact_name = q.strip().casefold()
        if exact and exact_name:
            field = "lldp" if by == "neighbour" else "vendor"
            found = [i for i in items if (i.get(field) or "").casefold() == exact_name]
        else:
            fits = makers.matcher(q)
            found = [i for i in items if fits(name := i["lldp"] if by == "neighbour" else i["vendor"]) or (name and name.casefold() == exact_name)] if exact_name else []
        found.sort(key=lambda i: (i["site"], i["switch_name"], i["port"], i["mac"]))
        found = found[:3000 + 1]
        more, found = max(0, len(found) - 3000), found[:3000]
        await asyncio.to_thread(makers.paint, state["store"], found)
        notes = await asyncio.to_thread(state["store"].device_comments)
        found = [{**i, **comments.shown(user, notes.get(i["mac"]))} for i in found]
        keep = ("comment", "comment_by", "comment_admin_at", "comment_locked", "switch", "switch_name", "site", "port", "name", "mac", "ips", "vendor", "dns", "lldp", "vlan", "seen", "uplink", "tags")
        hidden = await asyncio.to_thread(state["store"].inventory_hidden, user["source"], user["username"])
        return {"days": cfg.client_search_days, "q": q.strip()[:400], "by": by,
                "vendors": summed(items, "vendor"), "neighbours": summed(items, "lldp"),
                "hidden": {k: hidden.get(k, []) for k in ("vendor", "neighbour")},
                "items": [{k: i[k] for k in keep if k in i} for i in found], "more": more,
                "vlan_colors": await vlan_colors("", user), "vlan_types": await vlan_types("", user)}
