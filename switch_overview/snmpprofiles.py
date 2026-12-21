"""SNMP profiles: named sets of SNMP settings (administrators), kept sealed in the database.

The profile "Default" is the snmp_defaults of config.yaml and is changed under Settings; the others are made here.
A profile is only a template: nothing is written to a switch, and a switch is not linked to it. Which switches use
one is found by comparing their settings ("in use"). Secrets are never sent to the browser or written to the journal.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import config, inventory, snmpown

log = logging.getLogger(__name__)
PRIV_CHOICES = ("none", "AES")           # AES = AES128, the only encryption offered
KEY_MIN, KEY_MAX = 8, 32                 # as on the switches
DEFAULT_ID = 0


class Profile(BaseModel):
    model_config = {"extra": "forbid"}
    id: int | None = None
    name: str = Field(min_length=1, max_length=64)
    values: dict[str, str] = Field(default_factory=dict, max_length=20)     # "" for a secret keeps the stored one


class Copy(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=64)


def check(creds: config.SnmpCreds) -> None:
    """The limits of a profile, on top of what config._creds checks. Raises ConfigError."""
    if creds.version != "3":
        return
    if creds.priv_protocol not in PRIV_CHOICES:
        raise config.ConfigError("encryption: AES (AES128) or none")
    for key in (creds.auth_key, creds.priv_key):
        if key and not KEY_MIN <= len(key) <= KEY_MAX:
            raise config.ConfigError(f"keys have {KEY_MIN} to {KEY_MAX} characters")
    if creds.user and not 1 <= len(creds.user) <= 30:
        raise config.ConfigError("the user name has 1 to 30 characters")


def creds_of(entry: dict[str, Any]) -> config.SnmpCreds:
    return config._creds({}, entry, "profile")


def shown(creds: config.SnmpCreds) -> dict[str, Any]:
    out = {k: getattr(creds, k) for k in snmpown.SHOWN}
    out["has"] = {k: bool(getattr(creds, k)) and (k != "community" or creds.version == "2c") for k in snmpown.SECRETS}
    return out


def same(a: config.SnmpCreds, b: config.SnmpCreds) -> bool:
    """The same access? Only what the version uses counts (a v3 switch may carry the default community)."""
    if a.version != b.version or (a.port, a.timeout, a.retries) != (b.port, b.timeout, b.retries):
        return False
    if a.version == "2c":
        return a.community == b.community
    return (a.user, a.auth_protocol, a.auth_key, a.priv_protocol, a.priv_key) == (b.user, b.auth_protocol, b.auth_key, b.priv_protocol, b.priv_key)


def usage(cfg: config.AppCfg, own: dict[str, dict[str, Any]], profiles: list[dict[str, Any]]) -> dict[int, list[dict[str, str]]]:
    """{profile id: the switches whose settings are the same as the profile's}. A switch with the settings of two
    profiles is listed under both."""
    sites = {s.id: s.title for s in cfg.sites}
    found: dict[int, list[dict[str, str]]] = {DEFAULT_ID: []}
    mine = {p["id"]: creds_of(p["snmp"]) for p in profiles}
    for sw in cfg.all_switches():
        entry = {"id": sw.id, "name": sw.name, "site": sites.get(sw.site_id, "")}
        if same(sw.snmp, cfg.snmp_defaults):
            found[DEFAULT_ID].append(entry)
        for pid, creds in mine.items():
            if same(sw.snmp, creds):
                found.setdefault(pid, []).append(entry)
    for rows in found.values():
        rows.sort(key=lambda r: (r["site"].casefold(), r["name"].casefold()))
    return found


def load(cfg: config.AppCfg, profiles: list[dict[str, Any]]) -> None:
    """Makes the profiles known to the rest of the app (a network scan or a source can be set up with one)."""
    found = {}
    for p in profiles:
        try:
            found[p["id"]] = (p["name"], creds_of(p["snmp"]))
        except config.ConfigError:
            continue
    cfg.snmp_profiles = found


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, administrator, same_origin) -> None:
    lock = asyncio.Lock()

    async def listing() -> dict[str, Any]:
        store = state["store"]
        profiles, own = await asyncio.gather(asyncio.to_thread(store.snmp_profiles_all), asyncio.to_thread(store.snmp_all))
        used = usage(cfg, own, profiles)
        rows = [{"id": DEFAULT_ID, "name": "Default", "default": True, **shown(cfg.snmp_defaults), "used": used[DEFAULT_ID]}]
        for p in profiles:
            try:
                rows.append({"id": p["id"], "name": p["name"], "default": False, **shown(creds_of(p["snmp"])),
                             "used": used.get(p["id"], [])})
            except config.ConfigError:
                continue
        return {"profiles": rows, "auth": [a for a in config.AUTH_PROTOCOLS], "priv": list(PRIV_CHOICES)}

    async def stored(pid: int) -> dict[str, Any]:
        for p in await asyncio.to_thread(state["store"].snmp_profiles_all):
            if p["id"] == pid:
                return p
        raise HTTPException(404, "unknown profile")

    @app.get("/api/snmp-profiles")
    async def get_profiles(user=Depends(administrator)):
        return await listing()

    @app.post("/api/snmp-profiles", dependencies=[Depends(same_origin)])
    async def save(body: Profile, request: Request, user=Depends(administrator)):
        name = body.name.strip()
        if not name or not name.isprintable():
            raise HTTPException(422, "a name: printable characters only")
        if name.casefold() == "default":
            raise HTTPException(422, "the name Default is taken")
        request.state.journal_detail = name[:64]                 # never the values: they hold secrets
        async with lock:
            current = await stored(body.id) if body.id is not None else None
            base = creds_of(current["snmp"]) if current else config.SnmpCreds()
            try:
                creds = snmpown.creds_of(base, body.values)
                check(creds)
            except config.ConfigError as exc:
                raise HTTPException(422, str(exc)) from None
            value = {k: v for k, v in asdict(creds).items() if v is not None}
            try:
                pid = await asyncio.to_thread(state["store"].snmp_profile_save, body.id, name, value)
            except sqlite3.IntegrityError:
                raise HTTPException(409, "a profile with this name exists") from None
        log.warning("user %s saved the SNMP profile %s", user["username"], name)
        load(cfg, await asyncio.to_thread(state["store"].snmp_profiles_all))
        return {"id": pid, **await listing()}

    @app.post("/api/snmp-profiles/{pid}/copy", dependencies=[Depends(same_origin)])
    async def copy(pid: int, body: Copy, request: Request, user=Depends(administrator)):
        name = body.name.strip()
        if not name or not name.isprintable() or name.casefold() == "default":
            raise HTTPException(422, "a name: printable characters only, not Default")
        request.state.journal_detail = name[:64]
        async with lock:
            if pid == DEFAULT_ID:
                value = {k: v for k, v in asdict(cfg.snmp_defaults).items() if v is not None}
            else:
                value = (await stored(pid))["snmp"]
            try:
                await asyncio.to_thread(state["store"].snmp_profile_save, None, name, value)
            except sqlite3.IntegrityError:
                raise HTTPException(409, "a profile with this name exists") from None
        load(cfg, await asyncio.to_thread(state["store"].snmp_profiles_all))
        return await listing()

    @app.delete("/api/snmp-profiles/{pid}", dependencies=[Depends(same_origin)])
    async def delete(pid: int, request: Request, user=Depends(administrator)):
        if pid == DEFAULT_ID:
            raise HTTPException(422, "the default profile cannot be deleted")
        found = await stored(pid)
        request.state.journal_detail = found["name"][:64]
        ref = f"{inventory.PROFILE}{pid}"
        store = state["store"]
        users = [r["host"] for r in await asyncio.to_thread(store.discovered_all) if r.get("snmp_from") == ref and r.get("site_id")] \
            + [r["host"] for r in await asyncio.to_thread(store.arp_sources) if r.get("snmp_from") == ref]
        if users:       # added from a scan with it: they follow the profile, so it has to stay
            raise HTTPException(409, f"switches added with this profile follow it ({', '.join(users[:3])}): remove them or change their SNMP settings first")
        await asyncio.to_thread(store.snmp_profile_delete, pid)     # switches with settings of their own keep them
        load(cfg, await asyncio.to_thread(store.snmp_profiles_all))
        return await listing()
