"""Comments on devices. The MAC address is the asset: a comment stays with it wherever it is plugged
in, and keeps it listed after the sighting history has forgotten it.

Who may change a comment: administrators every one; a user only an empty one or their own, never one
an administrator wrote or changed."""
from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import access, clients
from .config import AppCfg

MAX_BULK, MAX_TEXT = 500, 300
MAC = re.compile(r"[0-9a-f]{12}")
LAST = ("switch", "switch_name", "site", "port", "name", "ips", "vendor", "dns", "lldp", "vlan", "seen", "uplink")


class Comments(BaseModel):
    model_config = {"extra": "forbid"}
    macs: list[str] = Field(min_length=1, max_length=MAX_BULK)
    text: str = Field(max_length=MAX_TEXT)


def may_change(user: dict[str, Any], row: dict[str, Any] | None) -> bool:
    return bool(user["admin"] or not row or (not row["by_admin"] and row["admin_at"] is None
                and (row["source"], row["username"]) == (user["source"], user["username"])))


def shown(user: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
    named = row and (user["admin"] or (row["source"], row["username"]) == (user["source"], user["username"]))
    return {"comment": row["text"] if row else "", "comment_by": row["username"] if named else "",     # no user names for users
            "comment_admin_at": row["admin_at"] if row else None, "comment_locked": not may_change(user, row)}


def visible(store, cfg: AppCfg, seen: AppCfg, user: dict[str, Any], notes: dict | None = None) -> dict[str, dict[str, Any]]:
    """MAC -> device: every one this user may see, plugged in or not. Blocking."""
    found = {i["mac"]: i for i in clients.items_for_all(store, cfg, seen)}
    for mac, row in (store.device_comments() if notes is None else notes).items():
        last = row["last"]
        if mac in found:
            now = {k: found[mac].get(k) for k in LAST}
            if now["switch"] != last.get("switch") or now["port"] != last.get("port") or (now["seen"] or 0) - (last.get("seen") or 0) > 86400:
                store.device_comment_seen(mac, now)
        elif (sw := seen.switch(last.get("switch") or "")) and (         # named as it is today, and as this user may see it
                (rules := access.port_rules(seen, sw.id)) is None or
                (last.get("port") in rules and (rules[last.get("port")] is None or last.get("vlan") in rules[last.get("port")]))):
            found[mac] = {**last, "mac": mac, "switch_name": sw.name, "site": seen.site(sw.site_id).name,
                          "dns": last.get("dns") if clients.dns_enabled(store) else "",
                          "vlan": last.get("vlan") if access.vlan_ok(seen, last.get("vlan")) else None}
    if user.get("vlans") is not None:             # a list of VLANs: only devices in one of them
        found = {mac: i for mac, i in found.items() if i.get("vlan") is not None}
    return found


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin) -> None:
    writing = threading.Lock()       # the check "may change" and the write belong together

    @app.post("/api/device-comments", dependencies=[Depends(same_origin)])
    async def save(body: Comments, user=Depends(require_user)):
        if not user.get("features"):
            raise HTTPException(403, "an administrator has not switched this on for you")
        macs = list(dict.fromkeys(m.replace(":", "").lower() for m in body.macs))
        if not all(MAC.fullmatch(m) for m in macs):
            raise HTTPException(422, "not a MAC address")
        text = " ".join("".join(c if c.isprintable() else " " for c in body.text).split())

        def write() -> tuple[int, int]:
            store = state["store"]
            devices = visible(store, cfg, access.view(cfg, user), user)
            old, rows, skipped, now = store.device_comments(), [], 0, time.time()
            for mac in macs:
                row = old.get(mac)
                if mac not in devices or not may_change(user, row):
                    skipped += 1
                    continue
                if not text and not row:
                    continue
                last = {k: devices[mac].get(k) for k in LAST}
                theirs = row and not row["by_admin"] and (row["source"], row["username"]) != (user["source"], user["username"])
                if user["admin"] and row and (theirs or row["admin_at"] is not None):     # stays the user's, marked
                    rows.append((mac, text, row["source"], row["username"], 0, row["at"], now, last))
                else:
                    rows.append((mac, text, user["source"], user["username"], int(user["admin"]), now, None, last))
            store.device_comment_save(rows)
            return len(rows), skipped

        def locked() -> tuple[int, int]:
            with writing:
                return write()

        saved, skipped = await asyncio.to_thread(locked)
        return {"saved": saved, "skipped": skipped}
