"""Colour tags (like the coloured dots of a hypervisor): names with a colour, put on sites and
switches by administrators. A user can be given tags: then they see what carries them, in
addition to the sites selected for them. A tag on a site covers its switches and subsites; a tag
on a switch shows that switch alone. Several tags per item and per user: one match is enough.
Tags give the right to look, never a right to change something.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import auth as authmod
from . import makers
from .config import AppCfg
from .store import Store

log = logging.getLogger("switch_overview.tags")

MAX_TAGS, MAX_LINKS = 32, 6000
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def visible(cfg: AppCfg, store: Store, user: dict[str, Any]) -> tuple[set[str], set[str]]:
    """(site ids, switch ids) this user sees through tags. Blocking."""
    mine = store.tags_of_user(user["source"], authmod.name_key(user["source"], user["username"]))
    mine |= store.tags_of_groups(user["source"], list(user.get("groups") or []))
    if not mine:
        return set(), set()
    _, items, _ = store.tags_all()
    sites = {i for t, k, i in items if t in mine and k == "site" and cfg.site(i)}
    sites |= {s.id for s in cfg.sites if s.parent in sites}                 # subsites
    switches = {i for t, k, i in items if t in mine and k == "switch" and cfg.switch(i)}
    return sites, switches


def labels(store: Store) -> dict[tuple[str, str], list[dict[str, str]]]:
    """{(kind, id): [{name, color, pos}]}, in the order set for the tags, else by name. Blocking."""
    colors, items, _ = store.tags_all()
    order = {name: pos for (kind, name), pos in store.order_get().items() if kind == "tag"}
    found: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for tag, kind, item in sorted(items, key=lambda x: (order.get(x[0], len(order)), x)):
        if tag in colors:
            mark = {"name": tag, "color": colors[tag]}
            if tag in order:
                mark["pos"] = order[tag]
            found.setdefault((kind, item), []).append(mark)
    return found


class Tag(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    color: str

    model_config = {"extra": "forbid"}


class Link(BaseModel):
    tag: str = Field(max_length=24)
    kind: Literal["site", "switch"]
    item: str = Field(max_length=200)

    model_config = {"extra": "forbid"}


class SiteTag(BaseModel):
    add: str = Field("", max_length=24)
    color: str = ""                                  # only for a tag that does not exist yet
    remove: str = Field("", max_length=24)

    model_config = {"extra": "forbid"}


class Grant(BaseModel):
    source: Literal["htpasswd", "local", "ldap", "oidc"]
    username: str = Field(max_length=64)
    tag: str = Field(max_length=24)

    model_config = {"extra": "forbid"}


class GroupGrant(BaseModel):
    source: Literal["ldap", "oidc"]
    group: str = Field(min_length=1, max_length=512)          # a group may be a long LDAP DN
    tag: str = Field(max_length=24)

    model_config = {"extra": "forbid"}


class MakerRule(BaseModel):
    tag: str = Field(max_length=24)
    pattern: str = Field(min_length=1, max_length=makers.MAX_TERM * 4)

    model_config = {"extra": "forbid"}


class Tags(BaseModel):
    tags: list[Tag] = Field(max_length=MAX_TAGS)
    items: list[Link] = Field(max_length=MAX_LINKS)
    users: list[Grant] = Field(max_length=MAX_LINKS)
    groups: list[GroupGrant] | None = Field(None, max_length=MAX_LINKS)      # None: leave the group grants alone
    makers: list[MakerRule] | None = Field(None, max_length=MAX_TAGS * 8)   # None: leave the maker patterns alone
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)

    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, admin, confirm, same_origin) -> None:
    async def listing() -> dict[str, Any]:
        colors, items, users = await asyncio.to_thread(state["store"].tags_all)
        order = {n: p for (k, n), p in (await asyncio.to_thread(state["store"].order_get)).items() if k == "tag"}
        groups = await asyncio.to_thread(state["store"].tag_groups_all)
        auth = state["auth"]
        return {"tags": [{"name": n, "color": c} for n, c in sorted(colors.items(), key=lambda x: (order.get(x[0], len(order)), x[0].casefold()))],
                "items": [{"tag": t, "kind": k, "item": i} for t, k, i in sorted(items)
                          if (cfg.site(i) if k == "site" else cfg.switch(i))],
                "users": [{"source": s, "username": u, "tag": t} for s, u, t in sorted(users)],
                "groups": [{"source": s, "group": g, "tag": t} for s, g, t in sorted(groups)],
                "makers": [{"tag": t, "pattern": p} for t, p in sorted(await asyncio.to_thread(state["store"].tag_makers_all))],
                "group_sources": [s for s, on in (("ldap", auth.ldap), ("oidc", auth.sso)) if on],
                "sites": [{"id": s.id, "name": cfg.label(s), "switches": [{"id": w.id, "name": w.name} for w in s.switches]}
                          for s in cfg.sites]}

    @app.get("/api/tags")
    async def get_tags(user=Depends(admin)):
        return await listing()

    @app.post("/api/sites/{site_id}/tags", dependencies=[Depends(same_origin)])
    async def site_tags(site_id: str, body: SiteTag, user=Depends(admin)):
        """Add, remove or replace (both) a tag on this site only; the tag itself and its grants are not touched."""
        if not cfg.site(site_id):
            raise HTTPException(404, "unknown site")
        colors, _, _ = await asyncio.to_thread(state["store"].tags_all)
        add, name = None, body.add.strip()
        if name:
            known = next((n for n in colors if n.casefold() == name.casefold()), None)
            if known:
                add = (known, colors[known])
            elif not name.isprintable() or not COLOR_RE.match(body.color):
                raise HTTPException(422, "a new tag needs a printable name and a colour #rrggbb")
            elif len(colors) >= MAX_TAGS:
                raise HTTPException(422, "too many tags")
            else:
                add = (name, body.color.lower())
        if not add and not body.remove:
            raise HTTPException(422, "no tag chosen")
        if await asyncio.to_thread(state["store"].tag_site, site_id, add, body.remove or None):
            log.warning("user %s changed the colour tags of site %s", user["username"], site_id)
        return {"ok": True}

    @app.post("/api/tags", dependencies=[Depends(same_origin)])
    async def set_tags(body: Tags, user=Depends(admin)):
        colors: dict[str, str] = {}
        for t in body.tags:
            name = t.name.strip()
            if not name or not name.isprintable():
                raise HTTPException(422, "tag names: printable characters, 1 to 24")
            if not COLOR_RE.match(t.color):
                raise HTTPException(422, "a tag colour is #rrggbb")
            if name.casefold() in {n.casefold() for n in colors}:
                raise HTTPException(422, f"the tag {name!r} exists twice")
            colors[name] = t.color.lower()
        items = {(l.tag, l.kind, l.item) for l in body.items
                 if l.tag in colors and (cfg.site(l.item) if l.kind == "site" else cfg.switch(l.item))}
        users = {(g.source, authmod.name_key(g.source, g.username), g.tag) for g in body.users if g.tag in colors and g.username}
        groups = None if body.groups is None else sorted(
            {(g.source, g.group.strip().casefold(), g.tag) for g in body.groups if g.tag in colors and g.group.strip()})
        rules = None if body.makers is None else sorted(
            {(m.tag, m.pattern.strip()) for m in body.makers if m.tag in colors and m.pattern.strip()})
        await asyncio.to_thread(state["store"].tags_replace, colors, sorted(items), sorted(users), groups, rules)
        log.warning("user %s changed the colour tags: %d tags, %d on sites or switches, %d for users, %d for groups",
                    user["username"], len(colors), len(items), len(users), len(groups or ()))
        return await listing()
