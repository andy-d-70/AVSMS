"""Features an administrator switches on per user (Security page). Administrators have all of them.
What a user then sees stays limited to their sites and, with a list of VLANs, to those VLANs."""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import auth as authmod

NAMES = ("vendors", "inventory")
_lock = threading.Lock()


def put(store, source: str, username: str, chosen: list[str]) -> dict[str, list[str]]:
    """Set one user's features (none: forget the user). Blocking."""
    with _lock:
        all_of = load(store.settings_get())
        key = f"{source}:{authmod.name_key(source, username)}"
        all_of.pop(key, None)
        if chosen:
            all_of[key] = [n for n in NAMES if n in chosen]
        store.settings_set({"features": json.dumps(all_of) if all_of else ""})
        return all_of


def load(settings: dict[str, str]) -> dict[str, list[str]]:
    try:
        return json.loads(settings.get("features") or "{}")
    except ValueError:
        return {}                     # unreadable: nothing is switched on


def of(settings: dict[str, str], user: dict[str, Any]) -> list[str]:
    if user["admin"]:
        return list(NAMES)
    mine = load(settings).get(f"{user['source']}:{authmod.name_key(user['source'], user['username'])}", [])
    return [n for n in NAMES if n in mine]


def need(user: dict[str, Any], name: str) -> None:
    if name not in user.get("features", ()):
        raise HTTPException(403, "an administrator has not switched this on for you")


class Chosen(BaseModel):
    model_config = {"extra": "forbid"}
    features: list[str] = Field(max_length=len(NAMES))


def register(app: FastAPI, state: dict[str, Any], require_user, same_origin) -> None:
    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "administrators only")
        return user

    @app.get("/api/security/features")
    async def listed(user=Depends(administrator)):
        return {"names": NAMES, "users": load(await asyncio.to_thread(state["store"].settings_get))}

    @app.post("/api/security/features/{source}/{username}", dependencies=[Depends(same_origin)])
    async def choose(source: str, username: str, body: Chosen, user=Depends(administrator)):
        if source not in ("htpasswd", "local", "ldap", "oidc") or len(username) > 256 or any(n not in NAMES for n in body.features):
            raise HTTPException(422, "unknown user")
        found = await asyncio.to_thread(put, state["store"], source, username, body.features)
        return {"names": NAMES, "users": found}
