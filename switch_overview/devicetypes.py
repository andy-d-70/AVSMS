"""What kind of thing a device is, as an administrator says it (AP, switch, phone ...). Kept per MAC address, so it
follows a device that is moved. A device without a type is simply unknown."""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import neighbors
from .config import AppCfg

KEY = "device_types"
TYPES = ("AP", "switch", "router", "phone", "camera", "AV device", "printer", "server", "other")
NETWORK = {"switch", "router"}                  # a port with one of these behind it is a link, never a client port
MAC = re.compile(r"[0-9a-f]{12}")
_lock = threading.Lock()


def plain(mac: str) -> str:
    return mac.replace(":", "").replace("-", "").lower()


def load(values: dict[str, str]) -> dict[str, str]:
    try:
        found = json.loads(values.get(KEY) or "{}")
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def paint(store, items: list[dict[str, Any]]) -> None:
    """Blocking. Adds "type" to device rows that have one."""
    types = load(store.settings_get())
    for item in items:
        if kind := types.get(plain(item.get("mac") or "")):
            item["type"] = kind


def on_ports(types: dict[str, str], rows: dict[str, dict[str, Any]], sightings: dict[str, list], sid: str,
             uplinks: set[int], since: float) -> dict[int, list[str]]:
    """{port: types seen there}: by the LLDP neighbour, and by the address table except on links to switches (where
    everything that sits further away shows up too)."""
    found: dict[int, set[str]] = {}
    for port in ((rows.get(sid) or {}).get("snapshot") or {}).get("ports") or []:
        for n in neighbors.of(port):
            if kind := types.get(plain(n.get("chassis") or "")):
                found.setdefault(port["port"], set()).add(kind)
    for mac, kind in types.items():
        for switch_id, number, _vlan, _peers, seen in sightings.get(mac) or []:
            if switch_id == sid and number not in uplinks and seen >= since:
                found.setdefault(number, set()).add(kind)
    return {number: sorted(kinds) for number, kinds in found.items()}


def bridges(rows: dict[str, dict[str, Any]], macs: set[str]) -> list[str]:
    """Those of the addresses that introduce themselves over LLDP as a switch (and not as an access point or phone)."""
    said = {plain(n.get("chassis") or "") for row in rows.values()
            for port in ((row.get("snapshot") or {}).get("ports") or [])
            for n in neighbors.of(port) if n.get("bridge")}
    return sorted(macs & said)


class Types(BaseModel):
    macs: list[str] = Field(min_length=1, max_length=500)
    type: str = Field("", max_length=20)         # empty: no type
    anyway: bool = False
    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, admin, same_origin) -> None:
    @app.post("/api/device-types", dependencies=[Depends(same_origin)])
    async def save(body: Types, request: Request, user=Depends(admin)):
        macs = {plain(m) for m in body.macs}
        if not all(MAC.fullmatch(m) for m in macs):
            raise HTTPException(422, "not a MAC address")
        if body.type and body.type not in TYPES:
            raise HTTPException(422, "unknown device type")

        def write() -> None:
            store = state["store"]
            if body.type == "AP" and not body.anyway and (odd := bridges(store.snapshots_all(), macs)):
                raise HTTPException(409, f"{len(odd)} of them say over LLDP that they are a switch")
            with _lock:
                types = load(store.settings_get())
                new = {**{m: t for m, t in types.items() if m not in macs}, **({m: body.type for m in macs} if body.type else {})}
                if new != types:
                    store.settings_set({KEY: json.dumps(new)})

        await asyncio.to_thread(write)
        request.state.journal_detail = f"{len(macs)} device(s): {body.type or 'no type'}"
        return {"ok": True, "devices": len(macs)}
