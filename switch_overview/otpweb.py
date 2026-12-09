"""The user's own one-time password: set up, new backup codes, turn off (only when the config makes it optional).
The login step with the code is in web.py (/api/login/otp); the reset by an administrator in admin.py."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod


class OwnPassword(BaseModel):
    own_password: str = Field(max_length=authmod.MAX_PASSWORD)

    model_config = {"extra": "forbid"}


class Confirm(BaseModel):
    ticket: str = Field(max_length=100)
    code: str = Field(max_length=40)

    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], require_user, same_origin, client_ip) -> None:
    async def password(user: dict[str, Any], given: str) -> None:
        auth = state["auth"]
        if not auth.otp_applies(user["source"]):
            raise HTTPException(422, "one-time passwords are not used for this account")
        try:
            if not await auth.reauth(user, given):
                raise HTTPException(403, "your own password is not correct")
        except PermissionError as exc:
            raise HTTPException(429, str(exc))

    @app.get("/api/me/otp")
    async def status(user=Depends(require_user)):
        return await state["auth"].otp_status(user["source"], user["username"])

    @app.post("/api/me/otp/setup", dependencies=[Depends(same_origin)])
    async def setup(body: OwnPassword, user=Depends(require_user)):
        await password(user, body.own_password)
        return await state["auth"].otp_begin(user)

    @app.post("/api/me/otp/confirm", dependencies=[Depends(same_origin)])
    async def confirm(body: Confirm, request: Request, user=Depends(require_user)):
        try:
            codes = await state["auth"].otp_confirm(user, body.ticket, body.code, client_ip(request))
        except PermissionError as exc:
            raise HTTPException(429, str(exc))
        except LookupError as exc:
            raise HTTPException(410, str(exc))
        if codes is None:
            raise HTTPException(403, "wrong code: check the time on the phone, and enter the code shown now")
        return {"ok": True, "backup": codes}

    @app.post("/api/me/otp/backup", dependencies=[Depends(same_origin)])
    async def backup(body: OwnPassword, user=Depends(require_user)):
        await password(user, body.own_password)
        if not (await state["auth"].otp_status(user["source"], user["username"]))["enrolled"]:
            raise HTTPException(422, "set up the one-time password first")
        return {"backup": await state["auth"].otp_new_backup(user)}

    @app.post("/api/me/otp/disable", dependencies=[Depends(same_origin)])
    async def disable(body: OwnPassword, user=Depends(require_user)):
        await password(user, body.own_password)
        if state["auth"].cfg.otp == "required":
            raise HTTPException(422, "one-time passwords are required here; an administrator can reset yours")
        await asyncio.to_thread(state["store"].otp_delete, user["source"], authmod.name_key(user["source"], user["username"]))
        return {"ok": True}
