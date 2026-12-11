"""The inventory list (administrators): one line per switch with model, serial number,
firmware, MAC address and state. Read only. Sorting, choosing and printing happen in the browser.
"""
from __future__ import annotations

import asyncio

from fastapi import Depends, FastAPI, HTTPException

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
                "uptime_s": row.get("uptime_s"), "last_ok": row.get("last_ok"), "state": state})
    return {"sites": [{"id": s.id, "name": cfg.label(s)} for s in cfg.sites], "switches": switches}


def register(app: FastAPI, state: dict, cfg: AppCfg, require_user) -> None:
    @app.get("/api/inventory")
    async def inventory(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "administrators only")
        return listing(cfg, await asyncio.to_thread(state["store"].inventory_rows))
