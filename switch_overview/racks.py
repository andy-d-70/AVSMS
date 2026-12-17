"""Inventory > Racks: racks are defined here (name, site, location, height in U, note); a switch sits in one of them at a
position (the lowest unit) and takes some units. Not a data centre tool: just to see where things are.
Administrators define racks; everyone with the Inventory feature sees the racks of the sites they may see.
Written only when somebody saves."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import access, features

MAX_HEIGHT = 60


def clean(text: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


class RackBody(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=64)
    site_id: str = Field("", max_length=255)
    location: str = Field("", max_length=120)
    height: int = Field(42, ge=1, le=MAX_HEIGHT)
    note: str = Field("", max_length=300)


def check_place(store, rack_id: str, switch_id: str, position: int | None, units: int) -> None:
    """The place must be inside the rack and free. position None: in the rack, no place yet."""
    rack = next((r for r in store.racks_all() if r["id"] == rack_id), None)
    if rack is None:
        raise HTTPException(404, "no such rack")
    if position is None:
        return
    if position < 1 or units < 1 or position + units - 1 > rack["height"]:
        raise HTTPException(422, f"the place must be inside the rack (1 to {rack['height']} units)")
    for other, place in store.rack_places().items():
        if other == switch_id or place["rack_id"] != rack_id or place["position"] is None:
            continue
        if position <= place["position"] + place["units"] - 1 and place["position"] <= position + units - 1:
            raise HTTPException(422, "another device is in that place")


def register(app: FastAPI, state: dict[str, Any], cfg, require_user, same_origin) -> None:
    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators define racks")
        return user

    def valid_site(site_id: str) -> None:
        if site_id and cfg.site(site_id) is None:
            raise HTTPException(422, "no such site")

    @app.get("/api/racks")
    async def racks(user=Depends(require_user)):
        features.need(user, "inventory")
        seen, store = access.view(cfg, user), state["store"]
        listed, places = await asyncio.to_thread(lambda: (store.racks_all(), store.rack_places()))
        mine = {sw.id: (site, sw) for site in seen.sites for sw in site.switches}
        out = []
        for rack in listed:
            devices = [{"id": sid, "name": mine[sid][1].name, "host": mine[sid][1].host, "site": mine[sid][0].name,
                        "position": place["position"], "units": place["units"]}
                       for sid, place in places.items() if place["rack_id"] == rack["id"] and sid in mine]
            site = cfg.site(rack["site_id"]) if rack["site_id"] else None
            if not (user["admin"] or devices or (site and seen.site(site.id)) or not rack["site_id"]):
                continue
            out.append({**rack, "site_name": site.title if site else "", "devices": sorted(
                devices, key=lambda d: (d["position"] is None, -(d["position"] or 0), d["name"].casefold()))})
        return {"racks": out, "sites": [{"id": s.id, "name": s.title} for s in seen.sites], "may_edit": bool(user["admin"])}

    def fields(body: RackBody) -> tuple[str, str, str, int, str]:
        valid_site(body.site_id)
        name = clean(body.name)
        if not name:
            raise HTTPException(422, "a rack needs a name")
        return name, body.site_id, clean(body.location), body.height, clean(body.note)

    @app.post("/api/racks", dependencies=[Depends(same_origin)])
    async def add_rack(body: RackBody, request: Request, user=Depends(administrator)):
        name, *rest = fields(body)
        try:
            rack_id = await asyncio.to_thread(state["store"].rack_add, name, *rest)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        request.state.journal_detail = name
        return {"ok": True, "id": rack_id}

    @app.put("/api/racks/{rack_id}", dependencies=[Depends(same_origin)])
    async def change_rack(rack_id: str, body: RackBody, request: Request, user=Depends(administrator)):
        name, site_id, location, height, note = fields(body)
        store = state["store"]
        top = max((p["position"] + p["units"] - 1 for p in (await asyncio.to_thread(store.rack_places)).values()
                   if p["rack_id"] == rack_id and p["position"] is not None), default=0)
        if height < top:
            raise HTTPException(422, f"a device is in unit {top}: the rack cannot be lower than that")
        try:
            found = await asyncio.to_thread(store.rack_update, rack_id, name, site_id, location, height, note)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        if not found:
            raise HTTPException(404, "no such rack")
        request.state.journal_detail = name
        return {"ok": True}

    @app.delete("/api/racks/{rack_id}", dependencies=[Depends(same_origin)])
    async def delete_rack(rack_id: str, request: Request, user=Depends(administrator)):
        if not await asyncio.to_thread(state["store"].rack_delete, rack_id):
            raise HTTPException(404, "no such rack")
        request.state.journal_detail = rack_id
        return {"ok": True}
