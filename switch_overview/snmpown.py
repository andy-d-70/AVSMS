"""SNMP settings of one switch, set from its ☰ menu (administrators).

Stored sealed, bound to the address they were saved for, and laid over what
config.yaml or "use the settings of switch X" says (inventory.apply). Secrets
are never sent to the browser.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import asdict, replace
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import config, snmp, snmptest, writes

log = logging.getLogger(__name__)
SECRETS = ("community", "auth_key", "priv_key")
SHOWN = ("version", "user", "auth_protocol", "priv_protocol", "port", "timeout", "retries")


class SiteApply(BaseModel):
    model_config = {"extra": "forbid"}
    profile: int
    switches: list[str] = Field(max_length=200)
    apply: bool = False        # False = only test


class Change(BaseModel):
    model_config = {"extra": "forbid"}
    values: dict[str, str] = Field(default_factory=dict, max_length=20)
    copy_from: str = Field("", max_length=128)
    profile: int | None = None   # use the settings of an SNMP profile (0 = Default), see snmpprofiles.py
    reset: bool = False       # back to what config.yaml says
    anyway: bool = False      # save although the switch does not answer with them


def apply(switch: config.SwitchCfg, own: dict[str, dict[str, Any]]) -> config.SwitchCfg:
    """The switch with its own settings, if there are any for this address."""
    entry = own.get(switch.id)
    if not entry or entry.get("host") != switch.host:
        return switch
    try:
        return replace(switch, snmp=config._creds({}, entry.get("snmp"), f"switch '{switch.id}'"))
    except config.ConfigError as exc:
        log.warning("own SNMP settings ignored: %s", exc)
        return switch


def creds_of(current: config.SnmpCreds, values: dict[str, str]) -> config.SnmpCreds:
    """What was typed; an empty secret keeps the one in use. Raises ConfigError."""
    merged = {k: v.strip() if k not in SECRETS else v for k, v in values.items() if v.strip()}
    version = merged.get("version", current.version)
    needed = ("community",) if version == "2c" else ("auth_key",) * (merged.get("auth_protocol", "none") != "none") \
        + ("priv_key",) * (merged.get("priv_protocol", "none") != "none")
    for key in needed:
        if key not in merged and current.version == version and getattr(current, key):
            merged[key] = getattr(current, key)
    if version == "2c" and "community" not in merged:
        raise config.ConfigError("a community is needed")
    return config._creds({}, merged)


TESTED_S = 600                  # a passed test counts for this long
_passed: dict[tuple, float] = {}  # (switch id, address, what was tested) -> when; in memory only, never the keys themselves


def _finger(sw: config.SwitchCfg, creds: config.SnmpCreds) -> tuple:
    return (sw.id, sw.host, hashlib.sha256(repr(sorted(asdict(creds).items())).encode()).hexdigest())


def tested(sw: config.SwitchCfg, creds: config.SnmpCreds) -> bool:
    """Did exactly these settings pass the read and write test on this switch a moment ago (the Test button)?"""
    when = _passed.get(_finger(sw, creds))
    return when is not None and time.monotonic() - when < TESTED_S


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, administrator, same_origin,
             lock: asyncio.Lock, reapply) -> None:
    def known(switch_id: str) -> config.SwitchCfg:
        sw = cfg.switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        return sw

    async def chosen_profile(profile: int) -> config.SnmpCreds:
        if profile == 0:
            return cfg.snmp_defaults
        for p in await asyncio.to_thread(state["store"].snmp_profiles_all):
            if p["id"] == profile:
                return config._creds({}, p["snmp"], "profile")
        raise HTTPException(404, "unknown profile")

    async def chosen(sw: config.SwitchCfg, body: Change) -> config.SnmpCreds:
        """The settings asked for: a profile's, another switch's, or the typed ones. Raises ConfigError / HTTPException."""
        if body.profile is not None:
            return await chosen_profile(body.profile)
        return known(body.copy_from).snmp if body.copy_from else creds_of(sw.snmp, body.values)

    @app.get("/api/switches/{switch_id}/snmp")
    async def shown(switch_id: str, user=Depends(administrator)):
        sw = known(switch_id)
        own = await asyncio.to_thread(state["store"].snmp_all)
        sites = {site.id: site.title for site in cfg.sites}
        values = writes.load(await asyncio.to_thread(state["store"].settings_get))
        # read with v2c, yet changes are switched on: they go out with the system-wide v3 write user, which the form does not show
        write_user = sw.snmp.version != "3" and values["switches"].get(sw.id) == sw.host
        return {**{k: getattr(sw.snmp, k) for k in SHOWN}, "write_user": write_user,
                "has": {k: bool(getattr(sw.snmp, k)) and (k != "community" or sw.snmp.version == "2c") for k in SECRETS},
                "own": own.get(sw.id, {}).get("host") == sw.host,
                "profiles": [{"id": 0, "name": "Default"}] + [{"id": p["id"], "name": p["name"]}
                                                              for p in await asyncio.to_thread(state["store"].snmp_profiles_all)],
                "others": sorted(({"id": s.id, "name": s.name, "site": sites.get(s.site_id, "")}
                                  for s in cfg.all_switches() if s.id != sw.id),
                                 key=lambda o: (o["site"].casefold(), o["name"].casefold()))}

    @app.post("/api/sites/{site_id}/snmp", dependencies=[Depends(same_origin)])
    async def site_snmp(site_id: str, body: SiteApply, request: Request, user=Depends(administrator)):
        """Test, and if asked apply, an SNMP profile for the chosen switches of a site. Per switch the same rules as in the
        switch's own dialog: it is saved only after the read worked, and for v3 also the write. One answer per switch."""
        site = cfg.site(site_id)
        if not site:
            raise HTTPException(404, "unknown site")
        mine = {sw.id: sw for sw in site.switches if sw.kind == "switch"}
        chosen = [mine[i] for i in dict.fromkeys(body.switches) if i in mine]
        if not chosen:
            raise HTTPException(422, "no switches chosen")
        try:
            creds = await chosen_profile(body.profile)
        except config.ConfigError as exc:
            raise HTTPException(422, str(exc)) from None
        request.state.journal_detail = f"{site.name[:60]}: {len(chosen)} switches, {'apply' if body.apply else 'test'}"
        gate = asyncio.Semaphore(4)

        async def one(sw: config.SwitchCfg) -> dict[str, Any]:
            async with gate:
                if cfg.demo:
                    steps = [{"step": "Read", "ok": True, "detail": "demo"}, {"step": "Write", "ok": True, "detail": "demo"}]
                else:
                    steps = await snmptest.run(sw, creds)
            read, write = steps[0]["ok"], len(steps) > 1 and steps[1]["ok"]
            ok = read and (creds.version != "3" or write)
            detail = "; ".join(f"{s['step']}: {s['detail']}" for s in steps if not s["ok"]) or "read and write work"
            return {"id": sw.id, "name": sw.name, "ok": ok, "detail": detail, "applied": False, "_sw": sw}

        results = await asyncio.gather(*(one(sw) for sw in chosen))
        if body.apply and any(r["ok"] for r in results):
            async with lock:
                for r in results:
                    if r["ok"]:
                        sw = r.pop("_sw")
                        await asyncio.to_thread(state["store"].snmp_set, sw.id,
                                                {"host": sw.host, "snmp": {k: v for k, v in asdict(creds).items() if v is not None}})
                        r["applied"] = True
                await reapply()
            for r in results:
                if r["applied"]:
                    asyncio.create_task(state["poller"].refresh(r["id"], 0))
        for r in results:
            r.pop("_sw", None)
        log.warning("user %s %s an SNMP profile on %d switches of %s: %d ok", user["username"],
                    "applied" if body.apply else "tested", len(results), site.name, sum(1 for r in results if r["ok"]))
        return {"results": results}

    @app.post("/api/switches/{switch_id}/snmp/test", dependencies=[Depends(same_origin)])
    async def test(switch_id: str, body: Change, request: Request, user=Depends(administrator)):
        """Read and write test of the settings as typed (or of another switch's), nothing saved, nothing changed on the switch."""
        sw = known(switch_id)
        request.state.journal_detail = sw.name[:100]
        try:
            creds = await chosen(sw, body)
        except config.ConfigError as exc:
            raise HTTPException(422, str(exc).removeprefix("snmp_defaults: ")) from None
        if cfg.demo:
            return {"steps": [{"step": "Read", "ok": True, "detail": "demo: no switch is asked"},
                              {"step": "Write", "ok": True, "detail": "demo: no switch is asked"}]}
        steps = await snmptest.run(sw, creds)
        if all(x["ok"] for x in steps):
            for old in [k for k, t in _passed.items() if time.monotonic() - t >= TESTED_S]:
                del _passed[old]
            _passed[_finger(sw, creds)] = time.monotonic()      # Save does not ask the switch again
        return {"steps": steps}

    @app.post("/api/switches/{switch_id}/snmp", dependencies=[Depends(same_origin)])
    async def change(switch_id: str, body: Change, request: Request, user=Depends(administrator)):
        sw = known(switch_id)
        request.state.journal_detail = sw.name[:100]      # never the values: they hold secrets
        value = None
        if not body.reset:
            try:
                creds = await chosen(sw, body)
            except config.ConfigError as exc:
                raise HTTPException(422, str(exc).removeprefix("snmp_defaults: ")) from None
            if tested(sw, creds):
                pass                                    # the Test button just proved these settings: not asked again
            elif creds.version == "3" and sw.snmp.version != "3" and not cfg.demo:
                # moving to v3: only after a read AND a write with the v3 user worked; otherwise the switch stays as it is
                steps = await snmptest.run(sw, creds)
                if not all(x["ok"] for x in steps):
                    bad = "; ".join(f"{x['step']}: {x['detail']}" for x in steps if not x["ok"])
                    raise HTTPException(409, f"TESTFAILED: not changed to v3, the test failed ({bad})")
            elif not body.anyway and not cfg.demo:
                try:
                    await snmp.identify(replace(sw, snmp=creds))
                except ConnectionError as exc:
                    raise HTTPException(409, f"NOANSWER: {sw.name} does not answer with these settings ({exc})") from None
            value = {"host": sw.host, "snmp": {k: v for k, v in asdict(creds).items() if v is not None}}
        async with lock:
            await asyncio.to_thread(state["store"].snmp_set, sw.id, value)
            await reapply()
        log.warning("user %s %s the SNMP settings of %s", user["username"], "reset" if body.reset else "changed", sw.name)
        await state["poller"].refresh(sw.id, 0)
        return {"ok": True}
