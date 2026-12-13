"""Screen and window sizes of the browsers that use the app, to decide how to lay out the pages
(phones first). Counted per size and page; no user names or addresses are kept."""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

PAGES = ("sites", "switch", "look", "map", "vlans", "devices", "status", "users", "settings", "security", "journal", "inventory", "intercom", "setup")


class Size(BaseModel):
    model_config = {"extra": "forbid"}
    screen_w: int = Field(..., ge=1, le=20000)
    screen_h: int = Field(..., ge=1, le=20000)
    view_w: int = Field(..., ge=1, le=20000)
    view_h: int = Field(..., ge=1, le=20000)
    dpr: float = Field(..., ge=0.1, le=10, allow_inf_nan=False)
    standalone: bool = False
    page: Literal[PAGES]
    height: int = Field(..., ge=0, le=1_000_000)


def agent(user_agent: str) -> tuple[str, str]:
    """-> (device, browser) from fixed words; the header itself is not stored."""
    ua = user_agent[:500]
    device = next((name for name, mark in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                           ("Mac", "Macintosh"), ("Linux", "Linux")) if mark in ua), "other")
    browser = next((name for name, mark in (("Edge", r"Edg(e|A|iOS)?/"), ("Firefox", r"(Firefox|FxiOS)/"), ("Chrome", r"(Chrome|CriOS)/"),
                                            ("Safari", r"Safari/")) if re.search(mark, ua)), "other")
    return device, browser


def register(app: FastAPI, state: dict[str, Any], require_user, same_origin) -> None:
    @app.post("/api/client-size", dependencies=[Depends(same_origin)])
    async def add(body: Size, request: Request, user=Depends(require_user)):
        key = (*agent(request.headers.get("user-agent", "")), f"{body.screen_w}x{body.screen_h}",
               f"{body.view_w}x{body.view_h}", round(body.dpr, 2), int(body.standalone), body.page)
        await asyncio.to_thread(state["store"].size_add, key, body.height, time.time())
        return {"ok": True}

    @app.get("/api/client-size")
    async def all_sizes(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the screen sizes")
        return {"rows": await asyncio.to_thread(state["store"].sizes_all)}
