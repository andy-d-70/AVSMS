"""Taking sites and switches that come from config.yaml out of the overview, and back.

The app cannot write config.yaml: what was removed is kept in the database. A removed
switch is not polled and appears nowhere; its stored port data is dropped. Its SNMP
settings stay usable for switches added with them. Administrators only.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import inventory
from .config import AppCfg

log = logging.getLogger("switch_overview.removal")


class Restore(BaseModel):
    kind: Literal["site", "switch"]
    id: str = Field(max_length=255)

    model_config = {"extra": "forbid"}


def listing(cfg: AppCfg) -> list[dict[str, Any]]:
    """What is removed and still in config.yaml: sites first (their switches wait for them)."""
    layout = cfg.file_layout or []
    found = []
    for (kind, ident), _since in sorted(cfg.removed.items(), key=lambda item: (item[0][0] != "site", item[1])):
        for site, switches in layout:
            if kind == "site" and site.id == ident:
                found.append({"kind": kind, "id": ident, "name": site.name,
                              "detail": f"site with {len(switches)} switch{'' if len(switches) == 1 else 'es'}"})
            for sw in switches if kind == "switch" else ():
                if sw.id == ident:
                    found.append({"kind": kind, "id": ident, "name": sw.name,
                                  "detail": f"{sw.host}, in {site.name}"})
    return found


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin,
             lock: asyncio.Lock, reapply) -> None:
    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators remove or restore what config.yaml lists")
        return user

    async def drop(kind: str, ident: str, switch_ids: list[str]) -> None:
        await asyncio.to_thread(state["store"].remove, kind, ident, switch_ids)
        for switch_id in switch_ids:
            state["poller"].forget(switch_id)
        await reapply()

    async def remove_site(site_id: str, user: dict[str, Any]) -> None:
        """Caller holds the lock. Switches moved in from elsewhere go home and keep their data."""
        if not user["admin"]:
            raise HTTPException(403, "only administrators remove a site that is in config.yaml")
        ids = {sw.id for sw in cfg.site(site_id).switches
               if sw.snmp_from or inventory.home(cfg, sw.id).id == site_id}
        await drop("site", site_id, sorted(ids))
        log.warning("user %s removed site %s (%d switches)", user["username"], site_id, len(ids))

    state["remove_site"] = remove_site

    @app.post("/api/switches/{switch_id}/remove", dependencies=[Depends(same_origin)])
    async def remove_switch(switch_id: str, user=Depends(administrator)):
        async with lock:
            sw = cfg.switch(switch_id)
            if not sw:
                raise HTTPException(404, "unknown switch")
            if sw.snmp_from:
                raise HTTPException(422, "this switch was added here: use 'Remove from site'")
            await drop("switch", sw.id, [sw.id])
            log.warning("user %s removed switch %s", user["username"], sw.id)
        return {"ok": True}

    @app.post("/api/removed/restore", dependencies=[Depends(same_origin)])
    async def restore(body: Restore, user=Depends(administrator)):
        async with lock:
            if (body.kind, body.id) not in cfg.removed:
                raise HTTPException(404, "this was not removed")
            store = state["store"]
            moved = {m["switch_id"]: m["site_id"] for m in await asyncio.to_thread(store.moves_all)}
            back = []                                   # config.yaml switches that reappear
            for site, switches in cfg.file_layout or []:
                for sw in switches:
                    shown_in = moved.get(sw.id, site.id)
                    if body.kind == "switch" and sw.id == body.id:
                        if ("site", shown_in) in cfg.removed:
                            raise HTTPException(409, f"restore the site {site.name} first")
                        back.append(sw)
                    elif body.kind == "site" and shown_in == body.id and ("switch", sw.id) not in cfg.removed:
                        back.append(sw)
            hosts = {sw.host for sw in back}
            # config.yaml wins: an address added again in the meantime leaves its added site
            for sw in [s for s in cfg.all_switches() if s.snmp_from and s.host in hosts]:
                await asyncio.to_thread(store.discovered_unplace, sw.host, sw.id)
                state["poller"].forget(sw.id)
            await asyncio.to_thread(store.restore, body.kind, body.id)
            await reapply()
            log.warning("user %s restored %s %s", user["username"], body.kind, body.id)
        return {"ok": True}
