"""Inventory > Racks: racks are defined here (name, site, location, height in U, note); a switch sits in one of them at a
position (the lowest unit) and takes some units. Not a data centre tool: just to see where things are.
Administrators define racks; everyone with the Inventory feature sees the racks of the sites they may see.
Written only when somebody saves."""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import access, features

MAX_HEIGHT = 60
MAX_ITEMS = 100


def clean(text: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


class RackBody(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=64)
    site_id: str = Field("", max_length=255)
    location: str = Field("", max_length=120)
    height: int = Field(42, ge=1, le=MAX_HEIGHT)
    note: str = Field("", max_length=300)


class Item(BaseModel):
    """One thing to put into a rack, to move or to take out: a switch (switch_id), another device there already
    (device_id) or a new one (name)."""
    model_config = {"extra": "forbid"}
    switch_id: str = Field("", max_length=255)
    device_id: str = Field("", max_length=32)
    name: str = Field("", max_length=64)
    kind: str = Field("", max_length=40)
    note: str = Field("", max_length=120)
    position: int | None = Field(None, ge=1, le=MAX_HEIGHT)
    units: int = Field(1, ge=1, le=MAX_HEIGHT)
    remove: bool = False


class RackChange(RackBody):
    items: list[Item] = Field(default_factory=list, max_length=MAX_ITEMS)       # moved along with a new height


class Layout(BaseModel):
    model_config = {"extra": "forbid"}
    items: list[Item] = Field(min_length=1, max_length=MAX_ITEMS)


def planned(store, cfg, rack_id: str, height: int, items: list[Item]) -> list[dict[str, Any]]:
    """What store.rack_apply is to write; raises unless everything fits afterwards: inside the rack, nothing twice."""
    others = {d["id"]: d for d in store.rack_others() if d["rack_id"] == rack_id}
    inside = {("s", sid): (sw.name, p["position"], p["units"]) for sid, p in store.rack_places().items()
              if p["rack_id"] == rack_id and (sw := cfg.switch(sid))}
    inside.update({("d", i): (d["name"], d["position"], d["units"]) for i, d in others.items()})
    out, seen = [], set()
    for item in items:
        if item.switch_id:
            sw = cfg.switch(item.switch_id)
            if sw is None:
                raise HTTPException(404, "unknown switch")
            key, name = ("s", sw.id), sw.name
            out.append({"switch_id": sw.id, "position": item.position, "units": item.units, "remove": item.remove})
        else:
            old = others.get(item.device_id)
            if item.device_id and old is None:
                raise HTTPException(404, "no such device in this rack")
            name = clean(item.name) or (old or {}).get("name", "")
            if not name:
                raise HTTPException(422, "a device needs a name")
            given = bool(clean(item.name))                  # without a name only the place changes
            entry = {"id": item.device_id or uuid.uuid4().hex[:12], "name": name,
                     "kind": clean(item.kind) if given else old["kind"], "note": clean(item.note) if given else old["note"],
                     "position": item.position, "units": item.units, "remove": item.remove}
            key = ("d", entry["id"])
            out.append(entry)
        if key in seen:
            raise HTTPException(422, f"{name}: listed twice")
        seen.add(key)
        if item.remove:
            inside.pop(key, None)
        else:
            inside[key] = (name, item.position, item.units)
    taken: dict[int, str] = {}
    for name, position, units in inside.values():
        if position is None:
            continue
        if position + units - 1 > height:
            raise HTTPException(422, f"{name}: does not fit in {height} units")
        for unit in range(position, position + units):
            if unit in taken:
                raise HTTPException(422, f"{name}: the same place as {taken[unit]}")
            taken[unit] = name
    return out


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
    for other in store.rack_others():
        if other["rack_id"] == rack_id and other["position"] is not None \
                and position <= other["position"] + other["units"] - 1 and other["position"] <= position + units - 1:
            raise HTTPException(422, "another device is in that place")


def register(app: FastAPI, state: dict[str, Any], cfg, require_user, same_origin) -> None:
    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators define racks")
        return user

    # checked and written as one step: two people cannot fill one place (web.py set_rack takes it too)
    saving = state["rack_lock"] = asyncio.Lock()

    def valid_site(site_id: str) -> None:
        if site_id and cfg.site(site_id) is None:
            raise HTTPException(422, "no such site")

    @app.get("/api/racks")
    async def racks(user=Depends(require_user)):
        features.need(user, "inventory")
        seen, store = access.view(cfg, user), state["store"]
        listed, places, others = await asyncio.to_thread(lambda: (store.racks_all(), store.rack_places(), store.rack_others()))
        mine = {sw.id: (site, sw) for site in seen.sites for sw in site.switches}
        out = []
        for rack in listed:
            devices = [{"id": sid, "name": mine[sid][1].name, "host": mine[sid][1].host, "site": mine[sid][0].name,
                        "position": place["position"], "units": place["units"]}
                       for sid, place in places.items() if place["rack_id"] == rack["id"] and sid in mine]
            site = cfg.site(rack["site_id"]) if rack["site_id"] else None
            if not (user["admin"] or devices or (site and seen.site(site.id)) or not rack["site_id"]):
                continue
            if user["admin"] or not rack["site_id"] or (site and seen.site(site.id)):
                devices += [{**{k: v for k, v in d.items() if k != "rack_id"}, "other": True, "host": "", "site": ""}
                            for d in others if d["rack_id"] == rack["id"]]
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

    async def apply(rack_id: str, height: int | None, rack: tuple | None, items: list[Item]) -> str:
        async with saving:
            store = state["store"]
            now = next((r for r in await asyncio.to_thread(store.racks_all) if r["id"] == rack_id), None)
            if now is None:
                raise HTTPException(404, "no such rack")
            changes = await asyncio.to_thread(planned, store, cfg, rack_id, height or now["height"], items)
            try:
                await asyncio.to_thread(store.rack_apply, rack_id, rack, changes)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            return now["name"]

    @app.put("/api/racks/{rack_id}", dependencies=[Depends(same_origin)])
    async def change_rack(rack_id: str, body: RackChange, request: Request, user=Depends(administrator)):
        rack = fields(body)
        await apply(rack_id, body.height, rack, body.items)
        request.state.journal_detail = rack[0]
        return {"ok": True}

    @app.post("/api/racks/{rack_id}/layout", dependencies=[Depends(same_origin)])
    async def layout(rack_id: str, body: Layout, request: Request, user=Depends(administrator)):
        name = await apply(rack_id, None, None, body.items)
        request.state.journal_detail = f"{name}: {len(body.items)} device{'' if len(body.items) == 1 else 's'}"
        return {"ok": True}

    @app.delete("/api/racks/{rack_id}", dependencies=[Depends(same_origin)])
    async def delete_rack(rack_id: str, request: Request, user=Depends(administrator)):
        if not await asyncio.to_thread(state["store"].rack_delete, rack_id):
            raise HTTPException(404, "no such rack")
        request.state.journal_detail = rack_id
        return {"ok": True}
