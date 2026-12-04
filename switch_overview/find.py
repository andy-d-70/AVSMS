"""Index for "find as you type": switches, LLDP neighbors and described ports.

From the stored poll data only. Names, addresses and descriptions are claims of the
devices; the UI shows them as text.
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI

from . import access
from .config import AppCfg


def index(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for site in cfg.sites:
        for sw in site.switches:
            snap = (rows.get(sw.id) or {}).get("snapshot") or {}
            where = {"switch": sw.id, "switch_name": sw.name, "site": site.name}
            items.append({**where, "port": None, "name": sw.name,
                          "words": [sw.host, snap.get("model") or "", (snap.get("sys") or {}).get("name") or ""]})
            for port in snap.get("ports") or []:
                lldp = port.get("lldp") or {}
                alias = port.get("alias") or ""
                if not lldp and not alias:
                    continue
                items.append({**where, "port": port.get("port"),
                              "name": lldp.get("sys_name") or alias or lldp.get("port_id") or "unknown",
                              "words": [w for w in (lldp.get("address"), lldp.get("port_id"),
                                                    lldp.get("port_desc"), alias) if w]})
    return items


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user) -> None:
    @app.get("/api/devices")
    async def devices(user=Depends(require_user)):
        seen = access.view(cfg, user)
        rows = access.rows_for(cfg, seen, await asyncio.to_thread(state["store"].snapshots_all))
        return {"items": index(seen, rows)}
