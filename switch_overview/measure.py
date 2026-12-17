"""Measure one switch: its tables are read one after the other and timed (see snmp.measure). Administrators only; one
measurement at a time, because it loads the switch like a whole poll. Reads only; nothing is stored."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

TIMEOUT_S = 180


class Body(BaseModel):
    model_config = {"extra": "forbid"}
    switch_id: str = Field(max_length=255)


def register(app: FastAPI, state: dict[str, Any], cfg, require_user, same_origin) -> None:
    busy = asyncio.Lock()

    @app.post("/api/status/measure", dependencies=[Depends(same_origin)])
    async def measure_one(body: Body, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators measure a switch")
        sw = cfg.switch(body.switch_id)
        if sw is None:
            raise HTTPException(404, "no such switch")
        if busy.locked():
            raise HTTPException(409, "another measurement is running")
        async with busy:
            try:
                return await asyncio.wait_for(state["measure"](sw), TIMEOUT_S)
            except (ConnectionError, OSError) as exc:
                raise HTTPException(502, f"the switch did not answer: {str(exc)[:200]}") from None
            except asyncio.TimeoutError:
                raise HTTPException(504, "the measurement took too long") from None
