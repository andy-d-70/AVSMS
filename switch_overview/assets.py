"""The inventory list: one line per switch with model, serial number, firmware, MAC address and state,
and the devices (by MAC address) as assets with their comments. For administrators and users who have the
feature, limited to what they see. Sorting, choosing and printing happen in the browser.
"""
from __future__ import annotations

import asyncio

from fastapi import Depends, FastAPI

from . import access, comments, features
from .config import AppCfg


def listing(cfg: AppCfg, rows: dict) -> dict:
    def with_parents(site_id: str) -> list[str]:         # choosing a site includes its subsites
        site = cfg.site(site_id)
        return [site_id, *([site.parent] if site and site.parent else [])]

    switches = []
    for site in cfg.sites:
        for sw in site.switches:
            row = rows.get(sw.id) or {}
            state = ("disabled" if sw.id in cfg.disabled else "offline" if row.get("error")
                     else "online" if row.get("last_ok") else "no data")
            switches.append({
                "id": sw.id, "name": sw.name, "host": sw.host, "site": cfg.label(site),
                "site_ids": sorted({i for s in (sw.site_id, *sw.also) for i in with_parents(s)}),
                "model": row.get("model") or sw.model or "", "serial": row.get("serial") or "",
                "firmware": row.get("firmware") or "", "mac": row.get("mac") or "",
                "uptime_s": row.get("uptime_s"), "poe_budget": row.get("poe_budget"), "poe_used": row.get("poe_used"),
                "last_ok": row.get("last_ok"), "state": state})
    return {"sites": [{"id": s.id, "name": cfg.label(s)} for s in cfg.sites], "switches": switches}


def device_listing(store, cfg: AppCfg, seen: AppCfg, user: dict) -> dict:
    notes = store.device_comments()
    keep = ("mac", "name", "vendor", "ips", "dns", "site", "switch", "switch_name", "port", "vlan", "seen")
    found = comments.visible(store, cfg, seen, user, notes)
    return {"devices": [{**{k: item.get(k) for k in keep}, **comments.shown(user, notes.get(mac))}
                        for mac, item in found.items()]}


def register(app: FastAPI, state: dict, cfg: AppCfg, require_user) -> None:
    @app.get("/api/inventory")
    async def inventory(user=Depends(require_user)):
        features.need(user, "inventory")
        seen = access.view(cfg, user)
        return listing(seen, await asyncio.to_thread(state["store"].inventory_rows))

    @app.get("/api/inventory/devices")
    async def devices(user=Depends(require_user)):
        features.need(user, "inventory")
        return await asyncio.to_thread(device_listing, state["store"], cfg, access.view(cfg, user), user)
