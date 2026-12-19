"""The inventory list: one line per switch with model, serial number, firmware, MAC address and state,
and the devices (by MAC address) as assets with their comments. For administrators and users who have the
feature, limited to what they see. Sorting, choosing and printing happen in the browser.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import access, comments, features, devicetypes
from .config import AppCfg


log = logging.getLogger(__name__)


class SwitchComments(BaseModel):
    model_config = {"extra": "forbid"}
    ids: list[str] = Field(min_length=1, max_length=comments.MAX_BULK)
    text: str = Field(max_length=comments.MAX_TEXT)


class Hidden(BaseModel):
    model_config = {"extra": "forbid"}
    kind: Literal["switch", "device", "vendor", "neighbour"]     # the last two: rows of the vendor lists
    items: list[str] = Field(min_length=1, max_length=5000)
    hidden: bool


def vendor_of(model: str, kind: str | None) -> str:
    """Who made a polled device, from what it reports: the routers say RouterOS or pfSense, the other kind is a NETGEAR
    switch (the only switches the app reads). Empty when it never answered."""
    low = (model or "").lower()
    if kind == "router" or "routeros" in low or "pfsense" in low:
        return "MikroTik" if "routeros" in low else "pfSense" if "pfsense" in low else ""
    return "NETGEAR" if model else ""


def listing(cfg: AppCfg, rows: dict, notes: dict | None = None) -> dict:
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
                "model": row.get("model") or sw.model or "", "vendor": vendor_of(row.get("model") or sw.model or "", row.get("kind")),
                "serial": row.get("serial") or "",
                "firmware": row.get("firmware") or "", "boot": row.get("boot") or "", "mac": row.get("mac") or "",
                "uptime_s": row.get("uptime_s"), "poe_budget": row.get("poe_budget"), "poe_used": row.get("poe_used"),
                "last_ok": row.get("last_ok"), "state": state, "comment": (notes or {}).get(sw.id, "")})
    return {"sites": [{"id": s.id, "name": cfg.label(s)} for s in cfg.sites], "switches": switches}


def device_listing(store, cfg: AppCfg, seen: AppCfg, user: dict) -> dict:
    notes = store.device_comments()
    keep = ("mac", "name", "vendor", "ips", "dns", "site", "switch", "switch_name", "port", "vlan", "seen")
    found = comments.visible(store, cfg, seen, user, notes)
    return {"devices": [{**{k: item.get(k) for k in keep}, **comments.shown(user, notes.get(mac))}
                        for mac, item in found.items()]}


def register(app: FastAPI, state: dict, cfg: AppCfg, require_user, same_origin) -> None:
    @app.get("/api/inventory")
    async def inventory(user=Depends(require_user)):
        features.need(user, "inventory")
        seen, store = access.view(cfg, user), state["store"]
        found = await asyncio.to_thread(lambda: listing(seen, store.inventory_rows(), store.switch_comments()))
        hidden = await asyncio.to_thread(store.inventory_hidden, user["source"], user["username"])
        return {**found, "hidden": {k: hidden[k] for k in ("switch", "device")}}     # the vendor lists have their own

    @app.post("/api/switch-comments", dependencies=[Depends(same_origin)])
    async def comment_switches(body: SwitchComments, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "administrators only")
        ids = [i for i in dict.fromkeys(body.ids) if cfg.switch(i)]
        text = " ".join("".join(c if c.isprintable() else " " for c in body.text).split())
        await asyncio.to_thread(state["store"].switch_comment_save, ids, text, user["username"], time.time())
        log.info("user %s %s the comment of %d switch(es)", user["username"], "set" if text else "removed", len(ids))
        return {"saved": len(ids)}

    @app.post("/api/inventory/hidden", dependencies=[Depends(same_origin)])
    async def hide(body: Hidden, user=Depends(require_user)):      # the user's own view: changes nothing for others
        features.need(user, "vendors" if body.kind in ("vendor", "neighbour") else "inventory")
        fits = re.compile({"device": r"[0-9a-f]{12}", "switch": r"[A-Za-z0-9_.:\-]{1,255}"}.get(body.kind, r"[^\x00-\x1f]{1,255}"))
        items = [i for i in dict.fromkeys(body.items) if fits.fullmatch(i)]
        await asyncio.to_thread(state["store"].inventory_hide, user["source"], user["username"], body.kind, items, body.hidden)
        return {"ok": True}

    @app.get("/api/inventory/devices")
    async def devices(user=Depends(require_user)):
        features.need(user, "inventory")
        found = await asyncio.to_thread(device_listing, state["store"], cfg, access.view(cfg, user), user)
        if user["admin"]:
            await asyncio.to_thread(devicetypes.paint, state["store"], found["devices"])
        return found
