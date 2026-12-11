"""User simulation: an administrator sees the overview as a local user does. The session stays
the administrator's; what is shown is worked out as for the other user, and nothing can be
changed meanwhile. Kept in memory: a restart ends it."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod

PATH = "/api/simulate"
# what stays possible meanwhile; everything else that writes is refused
ALLOWED = {("DELETE", PATH), ("POST", "/api/logout"), ("POST", "/api/session"), ("POST", "/api/login"),
           ("POST", "/api/login/otp"), ("POST", "/api/discovered/{host}/look")}


class Target(BaseModel):
    model_config = {"extra": "forbid"}
    source: str = Field(pattern="^(local|htpasswd)$")
    username: str = Field(min_length=1, max_length=64)


def key(token: str | None) -> str:
    return authmod.token_hash(token or "")


def refuse(state: dict[str, Any], request: Request, cookie: str) -> None:
    route = request.scope.get("route")
    if (key(request.cookies.get(cookie)) in state["simulate"]
            and (request.method, getattr(route, "path", "")) not in ALLOWED):
        raise HTTPException(403, "you are simulating a user: stop the simulation to change something")


def register(app: FastAPI, state: dict[str, Any], cookie: str, require_user, same_origin, is_admin) -> None:
    @app.post(PATH, dependencies=[Depends(same_origin)])
    async def start(body: Target, request: Request, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators simulate users")
        auth = state["auth"]
        name = authmod.name_key(body.source, body.username)
        if not await asyncio.to_thread(auth.password_stamp, body.source, name):
            raise HTTPException(404, "no such local user")
        if await is_admin({"source": body.source, "username": name, "groups": []}):
            raise HTTPException(422, "an administrator sees everything: nothing to simulate")
        state["simulate"][key(request.cookies.get(cookie))] = (body.source, name)
        return {"ok": True}

    @app.delete(PATH, dependencies=[Depends(same_origin)])
    async def stop(request: Request, user=Depends(require_user)):
        state["simulate"].pop(key(request.cookies.get(cookie)), None)
        return {"ok": True}
