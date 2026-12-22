"""Index for "find as you type": switches, LLDP neighbors, described ports and client devices.

From the stored poll data only. Names, addresses and descriptions are claims of the
devices; the UI shows them as text.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from . import access, clients, makers, neighbors, devicetypes
from .config import AppCfg


def index(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    items, sys_names = [], neighbors.names_of(rows)
    for site in cfg.sites:
        for sw in site.switches:
            snap = (rows.get(sw.id) or {}).get("snapshot") or {}
            where = {"switch": sw.id, "switch_name": sw.name, "site": site.title}
            items.append({**where, "port": None, "name": sw.name,
                          "words": [sw.host, snap.get("model") or "", (snap.get("sys") or {}).get("name") or ""]})
            for port in [] if sw.id in cfg.disabled else snap.get("ports") or []:
                alias = port.get("alias") or ""
                found = neighbors.of(port)
                if not found and not alias:
                    continue
                for lldp in found or [{}]:
                    words = [w for w in (lldp.get("address"), lldp.get("port_id"), lldp.get("port_desc"), alias) if w]
                    item = {**where, "port": port.get("port"),
                            "name": lldp.get("sys_name") or alias or lldp.get("port_id") or "unknown", "words": words}
                    # a neighbour that is a switch of ours: not a second search result, but a port where that switch is seen
                    of = neighbors.known_switch(cfg, sw.id, lldp, sys_names) if lldp else None
                    if of:
                        item["of"] = of
                    items.append(item)
    return items


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user) -> None:
    @app.get("/api/devices")
    async def devices(user=Depends(require_user)):
        seen = access.view(cfg, user)
        everything = await asyncio.to_thread(state["store"].snapshots_all)
        found = []
        if cfg.client_search_days:          # located with all switches, shown by what the user sees
            sightings, addresses = await asyncio.to_thread(state["store"].clients_all)
            if not await asyncio.to_thread(clients.dns_enabled, state["store"]):
                addresses = clients.unnamed(addresses)
            found = await asyncio.to_thread(clients.index, cfg, seen, everything, sightings, addresses)
        rows = access.rows_for(cfg, seen, everything)
        return {"items": index(seen, rows) + found}

    @app.get("/api/switches/{switch_id}/devices")
    async def connected(switch_id: str, user=Depends(require_user)):
        """Client devices located on this switch. Its LLDP neighbours come with the switch itself."""
        seen = access.view(cfg, user)
        if not seen.switch(switch_id):
            raise HTTPException(404, "unknown switch")
        if not cfg.client_search_days:
            return {"days": 0, "items": []}
        everything = await asyncio.to_thread(state["store"].snapshots_all)
        sightings, addresses = await asyncio.to_thread(state["store"].clients_of, switch_id)
        if not await asyncio.to_thread(clients.dns_enabled, state["store"]):
            addresses = clients.unnamed(addresses)
        found = await asyncio.to_thread(clients.index, cfg, seen, everything, sightings, addresses)
        here = [i for i in clients.present(cfg, found) if i["switch"] == switch_id]
        await asyncio.to_thread(makers.paint, state["store"], here)
        if user["admin"]:
            await asyncio.to_thread(devicetypes.paint, state["store"], here)
        return {"days": cfg.client_search_days, "items": here}
