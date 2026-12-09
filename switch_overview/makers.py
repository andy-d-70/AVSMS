"""Maker and neighbour patterns, saved device lists, and the colour tags that follow a maker.

A pattern is a few terms separated by "," or "|". A term with * or ? must match the whole name, any other term
is found anywhere in it (case ignored). A term that starts with "-" or "!" leaves out what it matches.
"acme, netgear*" "axis|-axis bar" "*camera". Tags that follow a maker only colour: they give no rights.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Callable, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import auth as authmod
from .store import Store

log = logging.getLogger("switch_overview.makers")

MAX_TERMS, MAX_TERM, MAX_LISTS = 20, 80, 50
MAX_PATTERN, MAX_NAME = 400, 200


def glob(term: str, name: str) -> bool:
    """Whole-name match with * and ? (case ignored). Greedy two-pointer walk: no backtracking blow-up, at most
    len(term) x len(name) steps, whatever the user typed."""
    t, n = term.casefold(), name.casefold()
    i = j = 0
    star, mark = -1, 0
    while j < len(n):
        if i < len(t) and (t[i] == "?" or t[i] == n[j]) and t[i] != "*":
            i, j = i + 1, j + 1
        elif i < len(t) and t[i] == "*":
            star, mark = i, j
            i += 1
        elif star >= 0:
            mark += 1
            i, j = star + 1, mark
        else:
            return False
    while i < len(t) and t[i] == "*":
        i += 1
    return i == len(t)


def matcher(text: str) -> Callable[[str], bool]:
    """A function that says whether a name fits the pattern. An empty pattern fits nothing."""
    include: list[Callable[[str], bool]] = []
    exclude: list[Callable[[str], bool]] = []
    for raw in re.split(r"[,|]", (text or "")[:MAX_PATTERN])[:MAX_TERMS]:
        term = raw.strip()[:MAX_TERM + 1]
        out = term[:1] in ("-", "!")
        term = term[1:].strip() if out else term
        if not term:
            continue
        if "*" in term or "?" in term:
            hit = (lambda w: lambda name: glob(w, name))(term)
        else:
            hit = (lambda w: lambda name: w in name.casefold())(term.casefold())
        (exclude if out else include).append(hit)

    def fits(name: str) -> bool:
        name = (name or "")[:MAX_NAME]
        if not name or not (include or exclude) or any(h(name) for h in exclude):
            return False
        return any(h(name) for h in include) if include else True
    return fits


def paint(store: Store, items: list[dict[str, Any]]) -> None:
    """Put the tags that follow a maker on the devices: item["tags"] = [{name, color}]. Blocking."""
    rules = store.tag_makers_all()
    if not rules:
        return
    colors, _, _ = store.tags_all()
    fits = [(tag, matcher(pattern)) for tag, pattern in rules if tag in colors]
    for item in items:
        names = sorted({tag for tag, f in fits if f(item.get("vendor") or "")}, key=str.casefold)
        if names:
            item["tags"] = [{"name": n, "color": colors[n]} for n in names]


class Saved(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    mode: Literal["maker", "neighbour"]
    query: str = Field(min_length=1, max_length=400)
    vlan: int | None = Field(None, ge=1, le=4094)
    shared: bool = False

    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg, require_user, admin_ok, same_origin) -> None:
    def who(user: dict[str, Any]) -> tuple[str, str]:
        return user["source"], authmod.name_key(user["source"], user["username"])

    @app.get("/api/lists")
    async def lists(user=Depends(require_user)):
        return {"lists": await asyncio.to_thread(state["store"].lists_for, *who(user))}

    @app.post("/api/lists", dependencies=[Depends(same_origin)])
    async def save(body: Saved, user=Depends(require_user)):
        name = body.name.strip()
        if not name or not name.isprintable():
            raise HTTPException(422, "a list name: printable characters, 1 to 40")
        if body.shared and not admin_ok(user):
            raise HTTPException(403, "only administrators share a list")
        store: Store = state["store"]
        source, key = who(user)
        if await asyncio.to_thread(store.list_count, source, key) >= MAX_LISTS:
            raise HTTPException(422, f"at most {MAX_LISTS} saved lists")
        await asyncio.to_thread(store.list_add, source, key, name, body.mode, body.query.strip(), body.vlan, body.shared)
        return {"lists": await asyncio.to_thread(store.lists_for, source, key)}

    @app.delete("/api/lists/{list_id}", dependencies=[Depends(same_origin)])
    async def delete(list_id: int, user=Depends(require_user)):
        store: Store = state["store"]
        source, key = who(user)
        if not await asyncio.to_thread(store.list_delete, list_id, source, key, admin_ok(user)):
            raise HTTPException(404, "no such list")
        return {"lists": await asyncio.to_thread(store.lists_for, source, key)}
