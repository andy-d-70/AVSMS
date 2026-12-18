"""Password reset by mail, and the mail settings (administrators only).

Only for users created in the web UI: the app cannot change the htpasswd file, and
directory and single sign-on users have their password there. The link carries a one-time
token after "#", so it never reaches a server or proxy log; only its hash is stored. The
link is built from the configured base URL, never from what a request claims.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod, mailview
from . import mail

log = logging.getLogger("switch_overview.reset")

VALID_S = 1800
MAX_SENDING = 20              # mails on their way at once


class _Body(BaseModel):
    model_config = {"extra": "forbid"}


class MailSettings(_Body):
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)
    method: Literal["off", "smtp", "m365"]
    base_url: str = Field("", max_length=300)
    sender: str = Field("", max_length=254)
    smtp_host: str = Field("", max_length=253)
    smtp_port: int = 587
    smtp_security: Literal["starttls", "tls"] = "starttls"
    smtp_user: str = Field("", max_length=254)
    smtp_password: str = Field("", max_length=500)
    tenant: str = Field("", max_length=253)
    client_id: str = Field("", max_length=100)
    client_secret: str = Field("", max_length=500)


class TestMail(_Body):
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)
    to: str = Field(max_length=254)


class Request_(_Body):
    username: str = Field(max_length=64)


class NewPassword(_Body):
    token: str = Field(max_length=100)
    password: str = Field(max_length=authmod.MAX_PASSWORD)


def register(app: FastAPI, state: dict[str, Any], admin, confirm, same_origin) -> None:
    asked = authmod.RateLimiter(max_failures=3, window_s=3600)       # mails per user name
    asked_from = authmod.RateLimiter(max_failures=10, window_s=3600)  # requests per client
    guessed = authmod.RateLimiter()                                   # wrong tokens per client
    sending: set[asyncio.Task] = set()

    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    async def settings() -> dict[str, Any]:
        return mail.load((await run(state["store"].settings_get)).get("mail"))

    async def send(values: dict[str, Any], to: str, subject: str, text: str) -> None:
        def made() -> mailview.Text:
            brand = state.get("brand")
            return mailview.letter(brand() if brand else (mailview.HEADING, mailview.SUBTITLE), "en", [{"text": text}])

        await run(state.get("mail") or mail.send, values, to, subject, await run(made))

    def later(job) -> None:
        """In the background, so the answer takes as long for every user name."""
        if len(sending) >= MAX_SENDING:
            job.close()
            log.warning("too many mails waiting; one was dropped")
            return
        task = asyncio.get_running_loop().create_task(job)
        sending.add(task)
        task.add_done_callback(sending.discard)

    # --- settings -------------------------------------------------------------
    def shown(values: dict[str, Any]) -> dict[str, Any]:
        """Secrets are never sent back; only whether there is one."""
        return {**{k: v for k, v in values.items() if k not in mail.SECRETS},
                **{f"has_{k}": bool(values[k]) for k in mail.SECRETS}}

    @app.get("/api/mail")
    async def get_mail(user=Depends(admin)):
        return shown(await settings())

    @app.post("/api/mail", dependencies=[Depends(same_origin)])
    async def set_mail(body: MailSettings, user=Depends(admin)):
        try:
            values = mail.check(body.model_dump(exclude={"own_password"}), await settings())
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        stored = "" if values["method"] == "off" else json.dumps(values)
        await run(state["store"].settings_set, {"mail": stored})
        if not stored:
            await run(state["store"].reset_delete)
        log.warning("user %s changed the mail settings: %s %s", user["username"], values["method"],
                    values["base_url"])
        return shown(values)

    @app.post("/api/mail/test", dependencies=[Depends(same_origin)])
    async def test_mail(body: TestMail, user=Depends(admin)):
        if not mail.valid_address(body.to):
            raise HTTPException(422, "this is not a mail address")
        values = await settings()
        try:
            await send(values, body.to, "AV Switch Management System: test mail",
                       f"Mail works. Reset links will point to {values['base_url']}\n")
        except mail.MailError as exc:
            log.warning("test mail failed: %s", exc)
            raise HTTPException(502, str(exc))
        return {"ok": True}

    # --- forgot password (no login) -------------------------------------------
    async def resettable(username: str) -> dict[str, Any] | None:
        """A user created here, with a mail address, not hidden by an htpasswd entry."""
        if await run(state["auth"].htpasswd.has_user, username):
            return None
        row = await run(state["store"].user_get, "local", username)
        return row if row and row["hash"] and row["email"] else None

    async def offer(username: str, values: dict[str, Any]) -> None:
        row = await resettable(username)
        if not row:
            log.info("password reset asked for %r: no local user with a mail address", username)
            return
        token = secrets.token_urlsafe(32)
        await run(state["store"].reset_put, authmod.token_hash(token), username,
                  authmod.stamp_of(row["hash"]), time.time() + VALID_S)
        try:
            await send(values, row["email"], "AV Switch Management System: set a new password",
                       f"Somebody, probably you, asked for a new password for the user {username}.\n\n"
                       f"Set it here, within {VALID_S // 60} minutes:\n"
                       f"{values['base_url']}/#/reset/{token}\n\n"
                       "If it was not you, ignore this mail: your password stays as it is.\n")
            log.warning("password reset mail sent for user %s", username)
        except mail.MailError as exc:
            log.error("password reset mail for user %s failed: %s", username, exc)

    @app.post("/api/reset/request", dependencies=[Depends(same_origin)])
    async def request_reset(body: Request_, request: Request):
        values = await settings()
        if values["method"] == "off":
            raise HTTPException(404, "password reset by mail is not set up")
        ip = request.state.client_ip
        if asked_from.blocked(ip):
            raise HTTPException(429, "too many requests, try again later")
        asked_from.fail(ip)
        name = body.username.strip()
        if authmod.USERNAME_RE.match(name) and not asked.blocked(name.lower()):
            asked.fail(name.lower())
            later(offer(name, values))
        return {"ok": True}            # the same for every name

    @app.post("/api/reset", dependencies=[Depends(same_origin)])
    async def reset_password(body: NewPassword, request: Request):
        ip = request.state.client_ip
        if guessed.blocked(ip):
            raise HTTPException(429, "too many attempts, try again later")
        digest, store = authmod.token_hash(body.token), state["store"]
        found = await run(store.reset_get, digest, time.time())
        row = await resettable(found[0]) if found else None
        if not row or authmod.stamp_of(row["hash"]) != found[1]:
            guessed.fail(ip)
            raise HTTPException(403, "this link is not valid any more: ask for a new one")
        try:
            hashed = await run(authmod.hash_password, body.password)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        name = found[0]
        if not await run(store.reset_take, digest):             # good for one use
            raise HTTPException(403, "this link is not valid any more: ask for a new one")
        await run(store.user_put, "local", name, row["role"], hashed)
        await run(store.session_delete_user, "local", name)
        state["auth"].limiter.reset(f"user:{name.lower()}")
        log.warning("password of user %s reset by mail link, from %s", name, ip)
        values = await settings()

        async def tell() -> None:
            try:
                await send(values, row["email"], "AV Switch Management System: password changed",
                           f"The password of the user {name} was just changed with a reset link.\n"
                           "If this was not you, tell your administrator.\n")
            except mail.MailError as exc:
                log.error("confirmation mail for user %s failed: %s", name, exc)

        later(tell())
        return {"ok": True}
