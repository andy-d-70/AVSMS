"""Freeze: while armed, nobody changes the configuration. Arming and disarming asks for the
one-time password (accounts that have one) or else the password. Looking, acknowledging,
the own account and ending sessions or lockouts keep working."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod, journal

log = logging.getLogger("switch_overview.freeze")

PATH = "/api/freeze"
# changes that stay possible; everything else that writes is refused (new endpoints too)
ALLOWED = journal.NOT_A_CHANGE | {
    ("POST", PATH), ("POST", "/api/logout"), ("POST", "/api/reset"), ("POST", "/api/me/password"),
    ("POST", "/api/me/otp/confirm"), ("POST", "/api/me/otp/backup"), ("POST", "/api/me/otp/disable"),
    ("POST", "/api/switches/{switch_id}/offline"), ("POST", "/api/switches/{switch_id}/problems"),
    ("POST", "/api/health/server"), ("POST", "/api/health/ack-all"),
    ("POST", "/api/security/unlock"), ("POST", "/api/security/sessions/{session_id}/end"),
    ("POST", "/api/simulate"), ("DELETE", "/api/simulate"),
    # messages change nothing; approving a request does, and waits until the freeze is off
    ("POST", "/api/intercom/requests"), ("POST", "/api/intercom/announce"), ("POST", "/api/intercom/reports"),
    ("POST", "/api/setup/done"), ("POST", "/api/routing/test"),
    ("POST", "/api/intercom/{message_id}/answer"), ("POST", "/api/intercom/{message_id}/delete"),
}


class Freeze(BaseModel):
    model_config = {"extra": "forbid"}
    frozen: bool
    secret: str = Field("", max_length=authmod.MAX_PASSWORD)    # code or password


def load(settings: dict[str, str]) -> dict[str, Any] | None:
    try:
        return json.loads(settings.get("frozen") or "null")
    except ValueError:
        return {"by": "?", "since": 0}          # unreadable: stay frozen


def refuse(state: dict[str, Any], request: Request) -> None:
    frozen = state.get("frozen")
    route = request.scope.get("route")
    if frozen and (request.method, getattr(route, "path", "")) not in ALLOWED:
        raise HTTPException(423, "the configuration is frozen: unfreeze it first, with the lock in the top bar")


async def method(auth, user: dict[str, Any]) -> str:
    """-> what this account confirms with: 'otp', 'password' or 'sso'."""
    if (await auth.otp_status(user["source"], user["username"])).get("enrolled"):
        return "otp"
    return "sso" if user["source"] == "oidc" else "password"


def register(app: FastAPI, state: dict[str, Any], require_user, same_origin) -> None:
    async def confirm(user: dict[str, Any], secret: str) -> None:
        auth = state["auth"]
        how = await method(auth, user)
        # 403, not 401: a typo must not log the user out
        if how == "sso":
            if user["confirmed"] < time.time():
                raise HTTPException(403, "please confirm it is you: sign in again")
            return
        try:
            if how == "otp":
                ok = await auth.check_code(user, secret)
            else:
                ok = await auth.reauth(user, secret)
        except PermissionError as exc:
            raise HTTPException(429, str(exc))
        if not ok:
            raise HTTPException(403, "the one-time password is not correct" if how == "otp" else "the password is not correct")

    @app.post(PATH, dependencies=[Depends(same_origin)])
    async def set_freeze(body: Freeze, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators freeze the configuration")
        await confirm(user, body.secret)
        frozen = {"by": user["username"], "since": time.time()} if body.frozen else None
        await asyncio.to_thread(state["store"].settings_set, {"frozen": json.dumps(frozen) if frozen else ""})
        state["frozen"] = frozen
        journal.record(state["store"], user, "freeze" if frozen else "unfreeze")
        log.warning("user %s %s the configuration", user["username"], "froze" if frozen else "unfroze")
        return {"frozen": frozen}
