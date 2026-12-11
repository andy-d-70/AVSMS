"""The topology as CSV files for the bulk import of NetBox (administrators): sites, devices, VLANs,
interfaces and the cables between known switches. Nothing is sent anywhere; NetBox is not asked.

Column names follow the import forms of NetBox (dcim and ipam, bulk_import.py). One VLAN group per
top-level site, so that the same VLAN number may mean different things at different places.
"""
from __future__ import annotations

import asyncio
import csv
import io
import zipfile
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Response

from . import topology
from .config import AppCfg, SiteCfg, slug

README = """Import into NetBox, in this order. For each file open the page named here, press "Import"
and upload the file (or paste its content). A file that is missing has nothing to import.

{order}

Not included: IP addresses (subnet masks are not read), racks, patch panels, and cables to devices
that are not in this overview. Cables come from LLDP: check them against what you know.
Interface types of SFP ports without a link are guessed from the model name.
"""
PAGES = {
    "manufacturers": "Devices > Manufacturers", "device-types": "Devices > Device Types",
    "device-roles": "Devices > Device Roles", "sites": "Organization > Sites",
    "locations": "Organization > Locations", "devices": "Devices > Devices",
    "vlan-groups": "IPAM > VLAN Groups", "vlans": "IPAM > VLANs",
    "interfaces": "Devices > Interfaces", "cables": "Connections > Cables",
}


def cell(value: Any) -> str:
    """Text from switches and neighbours is untrusted: a spreadsheet must not run it."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def table(rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    columns = list(dict.fromkeys(k for r in rows for k in r))
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows([cell(r.get(k, "")) for k in columns] for r in rows)
    return out.getvalue()


def unique(wanted: str, used: set[str], suffix: str) -> str:
    name = wanted[:64]
    n = 1
    while name.casefold() in used:
        n += 1
        extra = f" ({suffix})" if n == 2 else f" ({suffix} {n})"
        name = wanted[:64 - len(extra)] + extra
    used.add(name.casefold())
    return name


def kind_of(port: dict[str, Any], model: str) -> str:
    speed = port.get("speed") or 0
    family = model.split("-")[1] if "-" in model else ""          # "10G2XF", "12M2XF", "48X"
    if port.get("media") == "fiber":
        if speed >= 100000:
            return "100gbase-x-qsfp28"
        if speed >= 25000:
            return "25gbase-x-sfp28"
        return "10gbase-x-sfpp" if speed >= 10000 or "X" in family else "1000base-x-sfp"
    if speed >= 10000:
        return "10gbase-t"
    if speed == 5000:
        return "5gbase-t"
    return "2.5gbase-t" if speed == 2500 or "M" in family else "1000base-t"


def files(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    top = {s.id: (cfg.site(s.parent) or s) if s.parent else s for s in cfg.sites}
    site_names: dict[str, str] = {}
    used_sites: set[str] = set()
    used_slugs: set[str] = set()
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in PAGES}

    def slugged(text: str) -> str:
        base = slug(text)[:90]
        found, n = base, 1
        while found in used_slugs:
            n += 1
            found = f"{base}-{n}"
        used_slugs.add(found)
        return found

    def top_name(site: SiteCfg) -> str:
        if site.id not in site_names:
            site_names[site.id] = unique(site.name, used_sites, site.id)
            out["sites"].append({"name": site_names[site.id], "slug": slugged(site_names[site.id]), "status": "active",
                                 "description": site.description[:200]})
        return site_names[site.id]

    places: dict[str, tuple[str, str]] = {}                      # site id -> (NetBox site, location)
    for site in cfg.sites:
        main = top_name(top[site.id])
        places[site.id] = (main, site.name if site.parent else "")
        if site.parent:
            out["locations"].append({"site": main, "name": site.name, "slug": slugged(f"{main} {site.name}"), "status": "active"})

    makers: set[str] = set()
    types: set[tuple[str, str]] = set()
    roles: set[str] = set()
    device_names: dict[str, str] = {}
    used_devices: set[str] = set()
    vlans: dict[str, dict[int, str]] = {}                        # NetBox site -> VLAN id -> name
    ports: dict[tuple[str, int], str] = {}                       # (switch id, port) -> interface name

    for sw in cfg.all_switches():
        snap = (rows.get(sw.id) or {}).get("snapshot") or {}
        router = sw.kind == "router"
        maker = ("pfSense" if "pfsense" in str(snap.get("model") or "").lower() else "MikroTik") if router else "NETGEAR"
        model = (snap.get("model") or sw.model or ("RouterOS" if router else "Unknown model"))[:100]
        role = "Router" if router else "Switch"
        site, location = places[sw.site_id]
        name = device_names[sw.id] = unique(sw.name, used_devices, sw.host)
        makers.add(maker)
        types.add((maker, model))
        roles.add(role)
        out["devices"].append({"name": name, "role": role, "manufacturer": maker, "device_type": model, "site": site,
                               "location": location, "status": "offline" if sw.id in cfg.disabled else "active",
                               "serial": ((snap.get("hw") or {}).get("serial") or "")[:50],
                               "comments": f"Management address {sw.host}"})
        group = f"{site} VLANs"
        known = vlans.setdefault(site, {})
        for vid, text in (snap.get("vlans") or {}).items():
            if str(vid).isdigit() and 1 <= int(vid) <= 4094 and not known.get(int(vid)):
                known[int(vid)] = text or ""
        for port in snap.get("ports") or []:
            label = (port.get("name") or str(port["port"]))[:64]
            ports[(sw.id, port["port"])] = label
            untagged, tagged = port.get("untagged") or [], port.get("tagged") or []
            for vid in (*untagged, *tagged):
                known.setdefault(vid, "")
            out["interfaces"].append({
                "device": name, "name": label, "type": kind_of(port, model),
                "enabled": "false" if port.get("admin") == "down" else "true",
                "description": (port.get("alias") or "")[:200],
                "mode": "tagged" if tagged else "access" if untagged else "",
                "vlan_group": group if untagged or tagged else "",
                "untagged_vlan": untagged[0] if untagged else "",
                "tagged_vlans": ",".join(map(str, tagged))})
        for item in snap.get("interfaces") or []:                # MikroTik
            if item.get("name"):
                out["interfaces"].append({"device": name, "name": item["name"][:64],
                                          "type": "virtual" if item.get("type") in ("vlan", "bridge", "loopback") else "other",
                                          "enabled": "true", "description": (item.get("comment") or "")[:200]})

    for site, known in vlans.items():
        if not known:
            continue
        group = f"{site} VLANs"
        out["vlan-groups"].append({"name": group, "slug": slugged(group)})
        used: set[str] = set()
        for vid, text in sorted(known.items()):
            out["vlans"].append({"group": group, "vid": vid, "name": unique(text or f"VLAN {vid}", used, str(vid)), "status": "active"})

    taken: set[tuple[str, int]] = set()                          # NetBox allows one cable per interface
    for link in topology.build(cfg, rows)["links"]:
        ends = ((link["a"], link["a_port"]), (link["b"], link["b_port"]))
        if not all(end in ports for end in ends) or any(end in taken for end in ends):
            continue
        taken.update(ends)
        out["cables"].append({
            **{f"side_{side}_{k}": v for side, (sid, port) in zip("ab", ends) for k, v in (
                ("site", places[cfg.switch(sid).site_id][0]), ("device", device_names[sid]),
                ("type", "dcim.interface"), ("name", ports[(sid, port)]))},
            "status": "connected" if link["up"] else "planned"})

    out["manufacturers"] = [{"name": m, "slug": slug(m)} for m in sorted(makers)]
    out["device-types"] = [{"manufacturer": m, "model": t, "slug": slugged(f"{m} {t}")} for m, t in sorted(types)]
    out["device-roles"] = [{"name": r, "slug": slug(r), "color": "2196f3" if r == "Switch" else "ff9800"} for r in sorted(roles)]
    return {f"{n:02}-{key}.csv": table(out[key]) for n, key in enumerate(PAGES, start=1) if out[key]}


def archive(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> bytes:
    made = files(cfg, rows)
    order = "\n".join(f"  {name:24} {PAGES[name[3:-4]]}" for name in made)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(order=order))
        for name, text in made.items():
            z.writestr(name, text)
    return buffer.getvalue()


def register(app: FastAPI, state: dict, cfg: AppCfg, require_user) -> None:
    @app.get("/api/export/netbox")
    async def export(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "administrators only")
        rows = await asyncio.to_thread(state["store"].snapshots_all)
        body = await asyncio.to_thread(archive, cfg, rows)
        return Response(body, media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="netbox-import.zip"'})
