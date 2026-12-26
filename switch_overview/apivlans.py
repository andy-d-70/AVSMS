"""VLAN names, types and colours from the switch's web API, optional: SNMP does not carry types and colours.

Read only: sign in, list the VLANs, sign out. Use an account of the lowest level: the switch itself refuses it any
change. Runs only when an administrator presses Refresh. The switch's certificate is remembered at the first contact;
a different one later is refused before the password is sent.
"""
from __future__ import annotations

import asyncio
import hashlib
import http.client
import json
import logging
import re
import ssl
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import config, journal, snmp
from .models import has_av_api

log = logging.getLogger("switch_overview.apivlans")

PORT, TIMEOUT_S, MAX_ANSWER, COOLDOWN_S = 4443, 10, 1_000_000, 30
USER_KEY, PINS_KEY = "api_user", "api_pins"          # settings; the first is stored sealed
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


class ApiError(Exception):
    pass


def read(host: str, user: str, password: str, pin: str | None, port: int = PORT) -> tuple[list[dict[str, Any]], str]:
    """-> (the VLAN list as the switch gives it, the certificate's SHA-256). Blocking."""
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE          # self-signed: the pin below decides
    conn = http.client.HTTPSConnection(host, port, timeout=TIMEOUT_S, context=context)
    seen = ""

    def ask(method: str, path: str, body: Any = None, session: str = "") -> dict[str, Any]:
        nonlocal seen, pin
        if conn.sock is None:
            conn.connect()
            seen = hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
            if pin and seen != pin:
                raise ApiError("the certificate is not the one remembered")
            pin = seen                                  # a reconnect must show the same one
        headers = {"Content-Type": "application/json", **({"Session": session} if session else {})}
        conn.request(method, f"/api/v1/{path}", None if body is None else json.dumps(body), headers)
        answer = conn.getresponse()
        raw = answer.read(MAX_ANSWER + 1)
        if answer.status != 200 or len(raw) > MAX_ANSWER:
            raise ApiError(f"the switch answered {answer.status}")
        found = json.loads(raw)
        return found if isinstance(found, dict) else {}

    try:
        signed = ask("POST", "login", {"user": {"name": user, "password": password}}).get("user")
        session = signed.get("session") if isinstance(signed, dict) else None
        if not isinstance(session, str) or not session:
            raise ApiError("sign-in refused")
        try:
            rows = ask("GET", "profile/list_ex", session=session).get("profileList")
        finally:
            try:
                ask("POST", "logout", session=session)
            except (ApiError, OSError, ValueError, http.client.HTTPException):
                log.info("%s: sign-out failed", host)
        if not isinstance(rows, list):
            raise ApiError("no VLAN list in the answer")
        return rows, seen
    except (OSError, http.client.HTTPException) as exc:
        raise ApiError(f"not reached: {exc}") from None
    except ValueError:
        raise ApiError("the answer is not readable") from None
    finally:
        conn.close()


def colours(rows: list[Any]) -> tuple[dict[int, str], dict[int, str]]:
    """-> ({vlan: colour}, {vlan: type}). The default VLAN keeps the app's own colour."""
    found: dict[int, str] = {}
    kinds: dict[int, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        vid, colour, kind = row.get("vlanId"), row.get("color"), snmp.text(row.get("profileType"))[:40]
        if isinstance(vid, int) and 1 <= vid <= 4094 and isinstance(colour, str) and _COLOUR.fullmatch(colour) and kind != "Default":
            found[vid], kinds[vid] = colour.lower(), kind
    return found, kinds


def apply(store, site: str, found: dict[int, str], kinds: dict[int, str]) -> int:
    """Puts them on the switch's site; a colour chosen by hand stays. Writes only what differs. -> VLANs changed"""
    by_hand = store.colors_by_hand()
    have = store.colors_get(site)
    for vid in by_hand & set(have):
        store.colors_clear(site, vid)                # the hand-picked one (all sites) shows again
    changed = {v: c for v, c in found.items() if v not in by_hand and have.get(v) != (c, kinds.get(v, ""))}
    if changed:
        store.colors_set(changed, kinds, site)
    return len(changed)


class ApiUser(BaseModel):
    user: str = Field("", max_length=64)
    password: str = Field("", max_length=128)        # empty with the same user: as it is
    forget_certificates: bool = False
    model_config = {"extra": "forbid"}


class Test(BaseModel):
    switch_id: str = Field(max_length=255)
    user: str = Field(min_length=1, max_length=64)
    password: str = Field("", max_length=128)        # empty with the saved user: the saved one
    model_config = {"extra": "forbid"}


def listed(rows: list[Any]) -> list[dict[str, Any]]:
    """The VLANs of an answer, for showing: nothing of it is trusted."""
    out = [{"id": r["vlanId"], "name": snmp.text(r.get("name"))[:40], "type": snmp.text(r.get("profileType"))[:40],
            "color": c.lower() if isinstance(c := r.get("color"), str) and _COLOUR.fullmatch(c) else ""}
           for r in rows if isinstance(r, dict) and isinstance(r.get("vlanId"), int)]
    return sorted(out, key=lambda v: v["id"])


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, administrator, same_origin) -> None:
    results: dict[str, dict[str, Any]] = {}          # memory only
    lock = asyncio.Lock()                            # one sign-in at a time

    def supported(snap: dict[str, Any] | None) -> bool:
        return bool(snap) and has_av_api(snap.get("model"), (snap.get("sys") or {}).get("descr"))

    def account(values: dict[str, str]) -> dict[str, str]:
        try:
            return json.loads(values.get(USER_KEY) or "{}")
        except ValueError:
            return {}

    async def read_switch(sw: config.SwitchCfg, who: dict[str, Any]) -> None:
        store = state["store"]
        if cfg.demo or sw.kind == "router" or sw.id in cfg.disabled or not account(await asyncio.to_thread(store.settings_get)):
            return
        record = (await asyncio.to_thread(store.get, sw.id)) or {}
        # the password goes only to a switch that answered just now and is of a model that has this interface
        if record.get("error") or not supported(record.get("snapshot")):
            return
        async with lock:
            values = await asyncio.to_thread(store.settings_get)
            login = account(values)
            if not login or time.time() - results.get(sw.id, {}).get("at", 0) < COOLDOWN_S:
                return
            pins = json.loads(values.get(PINS_KEY) or "{}")
            try:
                rows, seen = await asyncio.to_thread(read, sw.host, login["user"], login["password"], pins.get(sw.host))
            except ApiError as exc:
                log.warning("VLANs of %s over the API: %s", sw.id, exc)
                results[sw.id] = {"at": time.time(), "name": sw.name, "ok": False, "text": str(exc)}
                return
            if pins.get(sw.host) != seen:
                await asyncio.to_thread(store.settings_set, {PINS_KEY: json.dumps({**pins, sw.host: seen})})
            found, kinds = colours(rows)
            changed = await asyncio.to_thread(apply, store, sw.site_id, found, kinds)
            results[sw.id] = {"at": time.time(), "name": sw.name, "ok": True, "text": f"{len(found)} VLAN colours read"}
            if changed:
                state["changes"] += 1
                await asyncio.to_thread(journal.record, store, who, "vlan_read", sw.id, f"{changed} VLAN colour(s) changed")

    state["vlan_read"] = read_switch

    @app.get("/api/api-user")
    async def get_user(user=Depends(administrator)):
        login = account(await asyncio.to_thread(state["store"].settings_get))
        return {"user": login.get("user", ""), "set": bool(login), "results": sorted(results.values(), key=lambda r: r["name"])}

    @app.post("/api/api-user", dependencies=[Depends(same_origin)])
    async def set_user(body: ApiUser, request: Request, user=Depends(administrator)):
        store = state["store"]
        login = account(await asyncio.to_thread(store.settings_get))
        name, password = body.user.strip(), body.password
        if name and not password:
            password = login.get("password", "") if name == login.get("user") else ""
            if not password:
                raise HTTPException(422, "a password is needed")
        values = {USER_KEY: json.dumps({"user": name, "password": password}) if name else ""}
        if body.forget_certificates:
            values[PINS_KEY] = ""
        await asyncio.to_thread(store.settings_set, values)
        results.clear()
        request.state.journal_detail = "set" if name else "removed"
        return {"ok": True}

    @app.post("/api/api-user/test", dependencies=[Depends(same_origin)])
    async def test(body: Test, user=Depends(administrator)):
        """Signs in to one switch and lists its VLANs. Nothing is saved, no colour changes."""
        sw = cfg.switch(body.switch_id)
        if not sw or sw.kind == "router" or cfg.demo:
            raise HTTPException(404, "unknown switch")
        values = await asyncio.to_thread(state["store"].settings_get)
        login, name = account(values), body.user.strip()
        password = body.password or (login.get("password", "") if name == login.get("user") else "")
        if not password:
            raise HTTPException(422, "a password is needed")
        snap = ((await asyncio.to_thread(state["store"].get, sw.id)) or {}).get("snapshot")
        if snap and not supported(snap):                  # not yet polled: the administrator's choice
            return {"ok": False, "text": "not a model with this interface", "vlans": []}
        pin = json.loads(values.get(PINS_KEY) or "{}").get(sw.host)
        async with lock:
            try:
                rows, _seen = await asyncio.to_thread(read, sw.host, name, password, pin)
            except ApiError as exc:
                return {"ok": False, "text": str(exc), "vlans": []}
        return {"ok": True, "text": "", "vlans": listed(rows)}

    @app.post("/api/vlan-read/{switch_id}", dependencies=[Depends(same_origin)])
    async def vlan_read(switch_id: str, user=Depends(administrator)):
        sw = cfg.switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        await read_switch(sw, user)
        return {"result": results.get(sw.id)}
