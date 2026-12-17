"""Saved views of the map: up to three per user, each with a name. A view is what the map shows (which sites, the centre
switch and its hops, the highlighted VLAN, the switches of the checkboxes, the zoom). Written only when the user saves."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Path
from pydantic import BaseModel, Field

SLOTS = 3


class Centre(BaseModel):
    model_config = {"extra": "forbid"}
    id: str = Field(max_length=255)
    hops: int = Field(ge=0, le=5)


class View(BaseModel):
    model_config = {"extra": "forbid"}
    hash: str = Field("#/map", pattern=r"^#/map(/[A-Za-z0-9%._,~-]{1,500})?$")     # which sites
    centre: Centre | None = None
    vlan: int | None = Field(None, ge=1, le=4094)
    core: bool = True
    routers: bool = True
    devices: bool = False
    speed: bool = False
    warn: bool = False
    box: list[float] | None = Field(None, min_length=4, max_length=4)         # the zoom and where it looks (viewBox)


class Save(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=40)
    view: View


def key_of(user: dict[str, Any]) -> str:
    return f"{user['source']}:{user['username']}"


def register(app: FastAPI, state: dict[str, Any], require_user, same_origin) -> None:
    @app.get("/api/map-views")
    async def listed(user=Depends(require_user)):
        return {"views": await asyncio.to_thread(state["store"].map_views, key_of(user))}

    @app.put("/api/map-views/{slot}", dependencies=[Depends(same_origin)])
    async def save(body: Save, slot: int = Path(ge=1, le=SLOTS), user=Depends(require_user)):
        name = " ".join(body.name.split())
        if not name:
            raise HTTPException(422, "the view needs a name")
        await asyncio.to_thread(state["store"].map_view_set, key_of(user), slot, name, body.view.model_dump())
        return {"views": await asyncio.to_thread(state["store"].map_views, key_of(user))}

    @app.delete("/api/map-views/{slot}", dependencies=[Depends(same_origin)])
    async def delete(slot: int = Path(ge=1, le=SLOTS), user=Depends(require_user)):
        await asyncio.to_thread(state["store"].map_view_delete, key_of(user), slot)
        return {"views": await asyncio.to_thread(state["store"].map_views, key_of(user))}
