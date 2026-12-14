"""Creating sites in the web UI, and putting a site under another one (one level only).

Access to a site includes its subsites (roles.permissions), so who may be under whom
is for administrators only. config.yaml stays as it is: the structure is in the database.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import inventory, snmp
from .config import AppCfg, SiteCfg, slug

log = logging.getLogger("switch_overview.subsites")

MAX_SITES = 500


class NewSite(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    parent: str = Field("", max_length=255)
    floor: str = Field("", max_length=12)

    model_config = {"extra": "forbid"}

    @field_validator("name", "floor")
    @classmethod
    def _clean(cls, v):
        return snmp.text(v).strip()


class Parent(BaseModel):
    parent: str = Field("", max_length=255)        # empty: a top-level site

    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin,
             lock: asyncio.Lock, reapply) -> None:
    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators create and arrange sites")
        return user

    def above(parent_id: str) -> SiteCfg:
        parent = cfg.site(parent_id)
        if not parent:
            raise HTTPException(404, "unknown site")
        if parent.parent:
            raise HTTPException(422, "a subsite cannot have subsites of its own")
        return parent

    async def keep(site: SiteCfg) -> None:
        """A site created in the web UI lives on while it is empty."""
        if site.added:
            await asyncio.to_thread(state["store"].site_create, site.id, site.name)

    @app.post("/api/sites", dependencies=[Depends(same_origin)])
    async def create(body: NewSite, user=Depends(administrator)):
        async with lock:
            if not body.name:
                raise HTTPException(422, "a site name is needed")
            if any(s.name.casefold() == body.name.casefold() for s in cfg.sites):
                raise HTTPException(409, "there is already a site with this name")
            if len(cfg.sites) >= MAX_SITES:
                raise HTTPException(409, f"there are {MAX_SITES} sites already")
            parent = above(body.parent) if body.parent else None
            taken = {s.id for s in cfg.sites} | inventory.file_ids(cfg)[1]
            site_id = inventory.unique(slug(body.name), taken)
            store = state["store"]
            await asyncio.to_thread(store.site_forget_grants, site_id)     # nothing from an earlier one
            await asyncio.to_thread(store.site_create, site_id, body.name)
            await asyncio.to_thread(store.site_floor_set, site_id, body.floor)
            if parent:
                await keep(parent)
                await asyncio.to_thread(store.parent_set, site_id, parent.id)
            await reapply()
            log.warning("user %s created site %s%s", user["username"], site_id,
                        f" under {parent.id}" if parent else "")
        return {"site_id": site_id}

    @app.post("/api/sites/{site_id}/parent", dependencies=[Depends(same_origin)])
    async def put_under(site_id: str, body: Parent, user=Depends(administrator)):
        async with lock:
            site = cfg.site(site_id)
            if not site:
                raise HTTPException(404, "unknown site")
            if body.parent:
                parent = above(body.parent)
                if parent is site:
                    raise HTTPException(422, "a site cannot be under itself")
                if len(cfg.within(site.id)) > 1:
                    raise HTTPException(422, "this site has subsites: move those out first")
                await keep(site)
                await keep(parent)
            await asyncio.to_thread(state["store"].parent_set, site.id, body.parent)
            await reapply()
            log.warning("user %s put site %s %s", user["username"], site.id,
                        f"under {body.parent}" if body.parent else "at the top level")
        return {"ok": True}
