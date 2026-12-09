"""Roles: what a user who is not an administrator may do beyond looking, per site.

Everybody else is view only. A role is a named set of rights; an assignment gives a role
to a user, or to a directory group (LDAP or SSO), for chosen sites - and with it the
right to see those sites. The config.yaml lists color_editors and discovery.users keep
working: they give that right on all sites the user can see.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import auth as authmod
from .config import AppCfg
from .store import Store

log = logging.getLogger("switch_overview.roles")

RIGHTS = ("switches", "discover", "colors")        # disable/enable, discover and add, site colours
_LISTS = {"discover": "discovery_users", "colors": "color_editors"}


def permissions(user: dict[str, Any], cfg: AppCfg, store: Store, listed) -> tuple[set[str], dict[str, set[str]]]:
    """-> (sites a non-admin sees, {right: sites it holds for}). Blocking."""
    key = authmod.name_key(user["source"], user["username"])
    sites = store.sites_of(user["source"], key)
    rights: dict[str, set[str]] = {r: set() for r in RIGHTS}
    for names, site in store.grants_of(user["source"], key, user.get("groups") or []):
        sites.add(site)
        for right in names:
            if right in rights:
                rights[right].add(site)
    for right, option in _LISTS.items():
        if listed(user, getattr(cfg, option)):
            rights[right] |= sites
    # what is given for a site holds for its subsites too
    for given in (sites, *rights.values()):
        given |= {s.id for s in cfg.sites if s.parent in given}
    return sites, rights


def may(user: dict[str, Any], right: str) -> bool:
    """On at least one site."""
    return user["admin"] or bool(user["rights"][right])


def narrowed(user: dict[str, Any], right: str) -> dict[str, Any]:
    """The user as seen by an action: only the sites where the right is held."""
    return user if user["admin"] else {**user, "sites": user["rights"][right], "home_only": True, "tag_switches": set()}


class _Body(BaseModel):
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)

    model_config = {"extra": "forbid"}


class Role(_Body):
    name: str = Field(min_length=1, max_length=64)
    rights: list[Literal["switches", "discover", "colors"]] = Field(default_factory=list, max_length=3)

    @field_validator("name")
    @classmethod
    def _clean(cls, v):
        v = " ".join(v.split())
        if not v or not v.isprintable():
            raise ValueError("a role needs a name")
        return v


class RoleName(_Body):
    name: str = Field(max_length=64)


class Grant(_Body):
    kind: Literal["user", "group"]
    source: Literal["local", "htpasswd", "ldap", "oidc"]
    name: str = Field(min_length=1, max_length=512)        # a group may be a long LDAP DN
    role: str = Field(max_length=64)
    sites: list[str] = Field(max_length=1000)              # empty = take the role away


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, admin, confirm, same_origin) -> None:
    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    @app.get("/api/roles")
    async def overview(user=Depends(admin)):
        auth = state["auth"]
        grants = await run(state["store"].grants_all)
        for g in grants:
            g["sites"] = [s for s in g["sites"] if cfg.site(s)]
        return {"rights": RIGHTS, "roles": await run(state["store"].roles_all), "grants": grants,
                "group_sources": [s for s, on in (("ldap", auth.ldap), ("oidc", auth.sso)) if on],
                "sites": [{"id": s.id, "name": cfg.label(s)} for s in cfg.sites]}

    @app.post("/api/roles", dependencies=[Depends(same_origin)])
    async def save(body: Role, user=Depends(admin)):
        await confirm(user, body.own_password)
        await run(state["store"].role_put, body.name, sorted(set(body.rights)))
        log.warning("user %s set role %r: %s", user["username"], body.name, ",".join(body.rights) or "view")
        return {"ok": True}

    @app.post("/api/roles/delete", dependencies=[Depends(same_origin)])
    async def delete(body: RoleName, user=Depends(admin)):
        await confirm(user, body.own_password)
        await run(state["store"].role_delete, body.name)
        log.warning("user %s deleted role %r and its assignments", user["username"], body.name)
        return {"ok": True}

    @app.post("/api/grants", dependencies=[Depends(same_origin)])
    async def assign(body: Grant, user=Depends(admin)):
        await confirm(user, body.own_password)
        if body.role not in [r["name"] for r in await run(state["store"].roles_all)]:
            raise HTTPException(422, "unknown role")
        if body.kind == "group" and body.source not in ("ldap", "oidc"):
            raise HTTPException(422, "groups come from a directory or SSO")
        name = body.name.strip()
        name = name.casefold() if body.kind == "group" else authmod.name_key(body.source, name)
        sites = [s for s in body.sites if cfg.site(s)]
        if body.sites and not sites:
            raise HTTPException(422, "these sites do not exist any more")
        await run(state["store"].grant_set, body.kind, body.source, name, body.role, sites)
        log.warning("user %s assigned role %r to %s %s %s: %s", user["username"], body.role, body.source,
                    body.kind, name, ", ".join(sites) or "removed")
        return {"ok": True}
