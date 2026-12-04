"""Web endpoints for users, roles and the order of sites and switches (admins only,
except changing the own password).

Users created here are stored in the database. The htpasswd file stays read-only for
the service: it is the way in if the database is lost. Directory (LDAP) users only get
a role; their password stays in the directory.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod

log = logging.getLogger("switch_overview.admin")

Role = Literal["admin", "viewer"]
Source = Literal["local", "htpasswd", "ldap"]
Password = Field("", max_length=authmod.MAX_PASSWORD)


class _Body(BaseModel):
    model_config = {"extra": "forbid"}


class Confirm(_Body):
    own_password: str = Field(max_length=authmod.MAX_PASSWORD)


class NewUser(Confirm):
    username: str = Field(max_length=64)
    source: Literal["local", "ldap"] = "local"
    role: Role = "viewer"
    password: str = Password
    sites: list[str] = Field(default_factory=list, max_length=1000)    # what a viewer may see


class Change(Confirm):
    role: Role
    password: str = Password          # empty = unchanged
    sites: list[str] | None = Field(None, max_length=1000)             # None = unchanged


class OwnPassword(Confirm):
    password: str = Field(max_length=authmod.MAX_PASSWORD)


class Order(_Body):
    sites: list[str] = Field(max_length=1000)
    switches: list[str] = Field(max_length=5000)


def register(app: FastAPI, state: dict[str, Any], cfg, cookie: str, require_user, same_origin,
             listed) -> None:
    def admin(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators may do this")
        return user

    async def confirm(user: dict[str, Any], password: str) -> None:
        # 403, not 401: a typo here must not log the user out
        try:
            if not await state["auth"].reauth(user, password):
                raise HTTPException(403, "your own password is not correct")
        except PermissionError as exc:
            raise HTTPException(429, str(exc))

    async def new_hash(password: str) -> str:
        try:
            return await asyncio.to_thread(authmod.hash_password, password)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    async def grant(source: str, name: str, sites: list[str]) -> None:
        await run(state["store"].sites_set, source, name, [s for s in sites if cfg.site(s)])

    async def everyone() -> list[dict[str, Any]]:
        """htpasswd users from the file, plus local users and directory roles."""
        rows = await run(state["store"].user_all)
        roles = {(r["source"], r["username"]): r["role"] for r in rows}
        found = [{"source": "htpasswd", "username": n, "role": roles.get(("htpasswd", n), "viewer")}
                 for n in await run(state["auth"].htpasswd.names)]
        found += [r for r in rows if r["source"] != "htpasswd"]
        for u in found:
            u["from_config"] = listed(u, cfg.admins)
        return sorted(found, key=lambda u: u["username"].casefold())

    async def existing(source: str, username: str) -> dict[str, Any]:
        for u in await everyone():
            if u["source"] == source and u["username"] == authmod.name_key(source, username):
                return u
        raise HTTPException(404, "unknown user")

    def is_me(user: dict[str, Any], source: str, username: str) -> bool:
        return user["source"] == source and authmod.name_key(source, user["username"]) == username

    @app.get("/api/users")
    async def users(user=Depends(admin)):
        found = await everyone()
        grants = await run(state["store"].sites_all_users)
        for u in found:
            u["me"] = is_me(user, u["source"], u["username"])
            u["sites"] = sorted(s for s in grants.get((u["source"], u["username"]), []) if cfg.site(s))
        return {"users": found, "ldap": state["auth"].ldap is not None,
                "sites": [{"id": s.id, "name": s.name} for s in cfg.sites]}

    @app.post("/api/users", dependencies=[Depends(same_origin)])
    async def add(body: NewUser, user=Depends(admin)):
        await confirm(user, body.own_password)
        if not authmod.USERNAME_RE.match(body.username) or not body.username.strip("."):
            raise HTTPException(422, "user name: letters, digits and . _ @ - (at most 64)")
        name = authmod.name_key(body.source, body.username)
        if body.source == "ldap":
            if not state["auth"].ldap:
                raise HTTPException(422, "no directory is configured")
            if body.password:
                raise HTTPException(422, "directory users keep their directory password")
            hashed = None
        else:
            hashed = await new_hash(body.password)
        taken = {u["username"].casefold() for u in await everyone()
                 if (u["source"] == "ldap") == (body.source == "ldap")}
        if name.casefold() in taken:
            raise HTTPException(409, "this user exists already")
        await run(state["store"].user_put, body.source, name, body.role, hashed)
        await grant(body.source, name, body.sites)
        log.warning("user %s added %s user %s (%s)", user["username"], body.source, name, body.role)
        return {"ok": True}

    @app.post("/api/users/{source}/{username}", dependencies=[Depends(same_origin)])
    async def change(source: Source, username: str, body: Change, user=Depends(admin)):
        await confirm(user, body.own_password)
        target = await existing(source, username)
        name = target["username"]
        if is_me(user, source, name):
            raise HTTPException(422, "you cannot change your own role; use 'Change password' for that")
        if body.password and source != "local":
            raise HTTPException(422, "this password cannot be changed here")
        if target["from_config"] and body.role != "admin":
            raise HTTPException(422, "admin by config.yaml (admins); change it there")
        hashed = await new_hash(body.password) if body.password else None
        await run(state["store"].user_put, source, name, body.role, hashed)
        if body.sites is not None:
            await grant(source, name, body.sites)
        if hashed:
            await run(state["store"].session_delete_user, source, name)
        log.warning("user %s changed %s user %s: %s%s", user["username"], source, name, body.role,
                    ", new password" if hashed else "")
        return {"ok": True}

    @app.post("/api/users/{source}/{username}/delete", dependencies=[Depends(same_origin)])
    async def delete(source: Source, username: str, body: Confirm, user=Depends(admin)):
        await confirm(user, body.own_password)
        name = (await existing(source, username))["username"]
        if is_me(user, source, name):
            raise HTTPException(422, "you cannot delete yourself")
        if source == "htpasswd":
            raise HTTPException(422, "this user is in the htpasswd file; remove it on the server")
        await run(state["store"].user_delete, source, name)
        await run(state["store"].session_delete_user, source, name)
        log.warning("user %s deleted %s user %s", user["username"], source, name)
        return {"ok": True}

    @app.post("/api/me/password", dependencies=[Depends(same_origin)])
    async def own_password(body: OwnPassword, request: Request, user=Depends(require_user)):
        if user["source"] != "local":
            raise HTTPException(422, "this password is not managed here")
        await confirm(user, body.own_password)
        hashed = await new_hash(body.password)
        row = await run(state["store"].user_get, "local", user["username"])
        await run(state["store"].user_put, "local", user["username"], row["role"], hashed)
        keep = authmod.token_hash(request.cookies.get(cookie) or "")
        await run(state["store"].session_delete_user, "local", user["username"], keep)
        log.warning("user %s changed their password", user["username"])
        return {"ok": True}

    @app.post("/api/order", dependencies=[Depends(same_origin)])
    async def order(body: Order, user=Depends(admin)):
        sites = {s.id for s in cfg.sites}
        switches = {s.id for s in cfg.all_switches()}
        rows = [("site", i, n) for n, i in enumerate(body.sites) if i in sites]
        rows += [("switch", i, n) for n, i in enumerate(body.switches) if i in switches]
        await run(state["store"].order_set, rows)
        log.info("user %s changed the order of sites and switches", user["username"])
        return {"ok": True}

    @app.delete("/api/order", dependencies=[Depends(same_origin)])
    async def reset_order(user=Depends(admin)):
        await run(state["store"].order_set, [])
        log.info("user %s reset the order of sites and switches", user["username"])
        return {"ok": True}
