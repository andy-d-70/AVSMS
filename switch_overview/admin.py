"""Web endpoints for users, roles and the order of sites and switches (admins only,
except changing the own password).

Users created here are stored in the database. The htpasswd file stays read-only for
the service: it is the way in if the database is lost. Directory (LDAP) users only get
a role; their password stays in the directory.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import baseline, devicetypes, stpfix, syslogin, vlanfix, auth as authmod
from . import features, intercom, journal, mail, patching, reset, roles, routing, security, tags, traps, vlanrules, wizard, writes

log = logging.getLogger("switch_overview.admin")

Role = Literal["admin", "viewer"]
Source = Literal["local", "htpasswd", "ldap", "oidc"]
Password = Field("", max_length=authmod.MAX_PASSWORD)


class _Body(BaseModel):
    model_config = {"extra": "forbid"}


class Confirm(_Body):
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)    # SSO users have none


class NewUser(Confirm):
    username: str = Field(max_length=128)
    source: Literal["local", "ldap", "oidc"] = "local"
    role: Role = "viewer"
    password: str = Password
    sites: list[str] = Field(default_factory=list, max_length=1000)    # what a viewer may see
    email: str = Field("", max_length=254)                             # local users: password reset


class Change(Confirm):
    role: Role
    password: str = Password          # empty = unchanged
    sites: list[str] | None = Field(None, max_length=1000)             # None = unchanged
    email: str | None = Field(None, max_length=254)                    # None = unchanged


class OwnPassword(Confirm):
    own_password: str = Field(max_length=authmod.MAX_PASSWORD)
    password: str = Field(max_length=authmod.MAX_PASSWORD)


class OtpExempt(Confirm):
    exempt: bool


class Order(_Body):
    sites: list[str] = Field(max_length=1000)
    switches: list[str] = Field(max_length=5000)


class TagOrder(_Body):
    tags: list[str] = Field(max_length=200)


class Retention(BaseModel):
    model_config = {"extra": "forbid"}
    days: int = Field(..., ge=1, le=3650)
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


def register(app: FastAPI, state: dict[str, Any], cfg, cookie: str, require_user, same_origin,
             listed, web_cfg) -> None:
    def admin(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators may do this")
        return user

    async def confirm(user: dict[str, Any], password: str, *, dangerous: bool = False) -> None:
        """The administrator's own password again. Asked only for what is marked dangerous: since 2026-12-17 that is
        changing one's own password; every other administrator action goes without (administrators know what they do)."""
        if not dangerous:
            return
        # 403, not 401: a typo here must not log the user out
        if user["source"] == "oidc":             # no password here: a recent sign-in instead
            if user["confirmed"] < time.time():
                raise HTTPException(403, "please confirm it is you: sign in again")
            return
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

    def address(email: str, source: str) -> str:
        email = email.strip()
        if email and source != "local":
            raise HTTPException(422, "only users created here get a reset mail")
        if email and not mail.valid_address(email):
            raise HTTPException(422, "this is not a mail address")
        return email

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
        otps = await run(state["store"].otp_all)
        for u in found:
            u["me"] = is_me(user, u["source"], u["username"])
            row = otps.get((u["source"], u["username"]))
            applies = state["auth"].otp_applies(u["source"])
            u["otp"] = (None if not applies else "on" if row and row["enabled"]
                        else f"{row['grace'] if row else state['auth'].cfg.otp_grace_logins} left" if state["auth"].cfg.otp == "required" else "off")
            u["otp_exempt"] = bool(row and row.get("exempt")) if applies else None
            u["sites"] = sorted(s for s in grants.get((u["source"], u["username"]), []) if cfg.site(s))
        return {"users": found, "ldap": state["auth"].ldap is not None, "sso": state["auth"].sso is not None,
                "sites": [{"id": s.id, "name": cfg.label(s)} for s in cfg.sites]}

    @app.post("/api/users", dependencies=[Depends(same_origin)])
    async def add(body: NewUser, user=Depends(admin)):
        if body.source == "oidc":                    # the name as the provider sends it
            valid = body.username.isprintable() and "/" not in body.username and body.username.strip(". ")
        else:
            valid = authmod.USERNAME_RE.match(body.username) and body.username.strip(".")
        if not valid:
            raise HTTPException(422, "user name: letters, digits and . _ @ - (at most 64)")
        name = authmod.name_key(body.source, body.username)
        if body.source in ("ldap", "oidc"):
            if not (state["auth"].ldap if body.source == "ldap" else state["auth"].sso):
                raise HTTPException(422, "no directory is configured" if body.source == "ldap"
                                    else "single sign-on is not configured")
            if body.password:
                raise HTTPException(422, "directory users keep their directory password")
            hashed = None
        else:
            hashed = await new_hash(body.password)
        email = address(body.email, body.source)
        local = ("local", "htpasswd")                # these two share one login form
        taken = {u["username"].casefold() for u in await everyone()
                 if (u["source"] in local if body.source in local else u["source"] == body.source)}
        if name.casefold() in taken:
            raise HTTPException(409, "this user exists already")
        await run(state["store"].user_put, body.source, name, body.role, hashed)
        await run(state["store"].otp_delete, body.source, name)       # a new user never inherits an old one-time password
        await run(features.put, state["store"], body.source, name, [])
        if email:
            await run(state["store"].user_email, name, email)
        await grant(body.source, name, body.sites)
        log.warning("user %s added %s user %s (%s)", user["username"], body.source, name, body.role)
        journal.record(state["store"], user, "user_add", f"{body.source}/{name}", body.role)
        return {"ok": True}

    @app.post("/api/users/{source}/{username}", dependencies=[Depends(same_origin)])
    async def change(source: Source, username: str, body: Change, user=Depends(admin)):
        target = await existing(source, username)
        name = target["username"]
        email = None if body.email is None else address(body.email, source)
        if is_me(user, source, name):
            # the own mail address only: role and password have their own rules
            if email is None or body.password or body.sites is not None or body.role != target["role"]:
                raise HTTPException(422, "you cannot change your own role; use 'Change password' for that")
            await run(state["store"].user_email, name, email)
            log.warning("user %s changed their mail address", user["username"])
            return {"ok": True}
        if body.password and source != "local":
            raise HTTPException(422, "this password cannot be changed here")
        if target["from_config"] and body.role != "admin":
            raise HTTPException(422, "admin by config.yaml (admins); change it there")
        hashed = await new_hash(body.password) if body.password else None
        await run(state["store"].user_put, source, name, body.role, hashed)
        if email is not None and source == "local" and email != target.get("email"):
            await run(state["store"].user_email, name, email)
        if body.sites is not None:
            await grant(source, name, body.sites)
        if hashed:
            await run(state["store"].session_delete_user, source, name)
        detail = body.role + (", password changed" if hashed else "")
        log.warning("user %s changed %s user %s: %s%s", user["username"], source, name, body.role,
                    ", new password" if hashed else "")
        journal.record(state["store"], user, "user_change", f"{source}/{name}", detail)
        return {"ok": True}

    @app.post("/api/users/{source}/{username}/delete", dependencies=[Depends(same_origin)])
    async def delete(source: Source, username: str, body: Confirm, user=Depends(admin)):
        name = (await existing(source, username))["username"]
        if is_me(user, source, name):
            raise HTTPException(422, "you cannot delete yourself")
        if source == "htpasswd":
            raise HTTPException(422, "this user is in the htpasswd file; remove it on the server")
        await run(state["store"].user_delete, source, name)
        await run(features.put, state["store"], source, name, [])
        await run(state["store"].session_delete_user, source, name)
        log.warning("user %s deleted %s user %s", user["username"], source, name)
        journal.record(state["store"], user, "user_delete", f"{source}/{name}")
        return {"ok": True}

    @app.post("/api/users/{source}/{username}/otp-reset", dependencies=[Depends(same_origin)])
    async def otp_reset(source: Source, username: str, body: Confirm, user=Depends(admin)):
        name = (await existing(source, username))["username"]
        if source not in authmod.OTP_SOURCES:
            raise HTTPException(422, "single sign-on users get their second factor from the provider")
        if is_me(user, source, name):
            raise HTTPException(422, "ask another administrator, or use 'otp-reset' on the server")
        await run(state["store"].otp_reset, source, name, 0)
        await run(state["store"].session_delete_user, source, name)
        log.warning("user %s reset the one-time password of %s user %s", user["username"], source, name)
        journal.record(state["store"], user, "otp_reset", f"{source}/{name}")
        return {"ok": True}

    @app.post("/api/users/{source}/{username}/otp-exempt", dependencies=[Depends(same_origin)])
    async def otp_exempt(source: Source, username: str, body: OtpExempt, user=Depends(admin)):
        name = (await existing(source, username))["username"]
        if source not in authmod.OTP_SOURCES:
            raise HTTPException(422, "single sign-on users get their second factor from the provider")
        await run(state["store"].otp_set_exempt, source, name, body.exempt)
        action = "otp_exempt" if body.exempt else "otp_unexempt"
        log.warning("user %s %s %s user %s", user["username"], "exempted" if body.exempt else "un-exempted", source, name)
        journal.record(state["store"], user, action, f"{source}/{name}")
        return {"ok": True}

    @app.post("/api/me/password", dependencies=[Depends(same_origin)])
    async def own_password(body: OwnPassword, request: Request, user=Depends(require_user)):
        if user["source"] != "local":
            raise HTTPException(422, "this password is not managed here")
        await confirm(user, body.own_password, dangerous=True)
        hashed = await new_hash(body.password)
        row = await run(state["store"].user_get, "local", user["username"])
        await run(state["store"].user_put, "local", user["username"], row["role"], hashed)
        keep = authmod.token_hash(request.cookies.get(cookie) or "")
        await run(state["store"].session_delete_user, "local", user["username"], keep)
        await run(state["store"].session_stamp, keep, authmod.stamp_of(hashed))     # this one stays
        log.warning("user %s changed their password", user["username"])
        return {"ok": True}

    roles.register(app, state, cfg, admin, confirm, same_origin)
    tags.register(app, state, cfg, admin, confirm, same_origin)
    vlanrules.register(app, state, admin, confirm, same_origin, require_user)
    reset.register(app, state, admin, confirm, same_origin)
    security.register(app, state, cfg, admin, confirm, same_origin, cookie, everyone, is_me, web_cfg)
    intercom.register(app, state, cfg, admin, confirm, same_origin, require_user, everyone, listed)
    routing.register(app, state, cfg, admin, confirm, same_origin, listed, everyone)
    wizard.register(app, state, cfg, web_cfg, admin, same_origin)
    traps.register(app, state, cfg, require_user, admin, confirm, same_origin, everyone)
    writes.register(app, state, cfg, admin, confirm, same_origin)
    patching.register(app, state, cfg, admin, same_origin)
    baseline.register(app, state, cfg, admin, same_origin)
    stpfix.register(app, state, cfg, admin, same_origin)
    devicetypes.register(app, state, cfg, admin, same_origin)
    syslogin.register(app, state, cfg, admin, same_origin)
    vlanfix.register(app, state, cfg, admin, same_origin)

    @app.post("/api/order", dependencies=[Depends(same_origin)])
    async def order(body: Order, user=Depends(admin)):
        sites = {s.id for s in cfg.sites}
        switches = {s.id for s in cfg.all_switches()}
        rows = [("site", i, n) for n, i in enumerate(body.sites) if i in sites]
        rows += [("switch", i, n) for n, i in enumerate(body.switches) if i in switches]
        await run(state["store"].order_set, rows)
        log.info("user %s changed the order of sites and switches", user["username"])
        return {"ok": True}

    @app.post("/api/order/tags", dependencies=[Depends(same_origin)])
    async def tag_order(body: TagOrder, user=Depends(admin)):
        known, _, _ = await run(state["store"].tags_all)
        await run(state["store"].tag_order_set, [n for n in dict.fromkeys(body.tags) if n in known])
        log.info("user %s changed the order of the colour tags", user["username"])
        return {"ok": True}

    @app.delete("/api/order", dependencies=[Depends(same_origin)])
    async def reset_order(user=Depends(admin)):
        await run(state["store"].order_set, [])
        log.info("user %s reset the order of sites and switches", user["username"])
        return {"ok": True}

    @app.get("/api/journal")
    async def get_journal(user=Depends(admin), limit: int = 500, offset: int = 0,
                          who: str = Query("", max_length=100), action: str = Query("", max_length=80)):
        store = state["store"]
        rows = await run(store.journal_get, max(1, min(limit, 50_000)), max(offset, 0), who.strip(), action)
        return {"rows": rows, "actions": await run(store.journal_actions), "days": await run(journal.keep_days, store)}

    @app.post("/api/journal/retention", dependencies=[Depends(same_origin)])
    async def journal_retention(body: Retention, user=Depends(admin)):
        store = state["store"]
        await run(store.settings_set, {"journal_days": str(body.days)})
        await run(journal.prune, store)
        log.warning("user %s set the journal to keep %d days", user["username"], body.days)
        journal.record(store, user, "journal_days", "", f"{body.days} days")
        return {"ok": True}
