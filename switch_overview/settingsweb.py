"""The settings that used to live in config.yaml, shown and changed in the web UI.

Administrators only. A change is checked exactly like the config file is at start, then stored
(settings.py) and put into effect without a restart. Secrets never travel to the browser: it gets
KEEP instead and sends that back to leave a secret as it is.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod
from . import config, settings

log = logging.getLogger("switch_overview.settings")

KEEP = "__keep__"
SNMP_SECRETS = ("community", "auth_key", "priv_key")
MAX_SITES, MAX_SWITCHES = 500, 2000

GENERAL = ("title", "poll_interval_minutes", "refresh_on_view_seconds", "live_min_seconds", "max_parallel_polls",
           "client_search_days", "color_editors")
LOGIN = ("session_hours", "idle_minutes", "idle_exempt", "otp", "otp_grace_logins", "otp_issuer",
         "password_min", "password_days")
BACKUP_FILES = "/etc/switch-overview/"          # keys and credentials named in the web UI must lie here
SITE_KEYS = {"id", "name", "description", "switches", "routers"}
SWITCH_KEYS = {"id", "name", "host", "snmp", "model", "fiber_ports"}


class Change(BaseModel):
    model_config = {"extra": "forbid"}
    values: dict[str, Any] = Field(max_length=40)
    confirm_self: bool = False
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)    # backup, ldap, sso: asked again
    code: str = Field("", max_length=64)


# sections that ask for the administrator's password again (and the one-time code for backup). Empty since
# 2026-12-17: administrators know what they do. Add "backup", "ldap", "sso" here to ask again.
ASK_AGAIN: frozenset[str] = frozenset()


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _clean(values: dict[str, Any], allowed) -> dict[str, Any]:
    """Only known keys; an empty field means: the default."""
    unknown = set(values) - set(allowed)
    if unknown:
        raise config.ConfigError(f"unknown setting(s): {', '.join(sorted(unknown))}")
    return {k: v for k, v in values.items() if not _empty(v)}


# --- secrets -------------------------------------------------------------------------------
def _switches(ui: dict[str, Any]):
    for site in ui.get("sites") or []:
        for kind in ("switches", "routers"):
            yield from site.get(kind) or []


def _secret_places(ui: dict[str, Any]):
    """-> every (mapping, key) of the settings that holds a secret."""
    creds = [ui.get("snmp_defaults")] + [sw.get("snmp") for sw in _switches(ui)]
    for c in creds:
        for key in SNMP_SECRETS:
            if c and c.get(key):
                yield c, key
    login = ui.get("auth") or {}
    for section, key in (("ldap", "bind_password"), ("oidc", "client_secret")):
        if (login.get(section) or {}).get(key):
            yield login[section], key


def masked(ui: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(ui)
    for mapping, key in _secret_places(out):
        mapping[key] = KEEP
    return out


def _kept(new: dict[str, Any] | None, old: dict[str, Any] | None, keys, what: str) -> None:
    """Puts the stored secrets back where the browser sent KEEP."""
    for key in keys:
        if new and new.get(key) == KEEP:
            if not (old or {}).get(key):
                raise config.ConfigError(f"{what}: type the {key.replace('_', ' ')} again")
            new[key] = old[key]


def _no_keep(value: Any) -> None:
    """KEEP anywhere it could not be resolved must never be stored as a password."""
    if value == KEEP:
        raise config.ConfigError("type the secret again")
    for v in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        _no_keep(v)


# --- sections ------------------------------------------------------------------------------
def _sites(values: dict[str, Any], old: dict[str, Any], taken: set[str], taken_sites: set[str]) -> list[dict[str, Any]]:
    sites = values.get("sites")
    if set(values) != {"sites"} or not isinstance(sites, list) or len(sites) > MAX_SITES:
        raise config.ConfigError("'sites' must be a list")
    before = {sw["id"]: sw for sw in _switches(old)}
    known_sites = {s["id"] for s in old.get("sites") or []}
    ids, site_ids, out, count = set(), set(), [], 0
    for raw in sites:
        if not isinstance(raw, dict):
            raise config.ConfigError("every site needs a 'name'")
        site = _clean(raw, SITE_KEYS)
        sid = site.get("id")
        if sid not in known_sites:           # new: an id nothing else uses
            sid = _unused(config.slug(site.get("name", "")), site_ids | taken_sites | known_sites)
        if sid in site_ids:
            raise config.ConfigError(f"duplicate site id '{sid}'")
        site_ids.add(sid)
        site["id"] = sid
        for kind in ("switches", "routers"):
            entries = []
            for item in site.pop(kind, []) or []:
                if not isinstance(item, dict):
                    raise config.ConfigError("every switch needs a 'host'")
                sw = _clean(item, SWITCH_KEYS)
                count += 1
                swid = sw.get("id")
                previous = before.get(swid)
                if previous is None:
                    swid = _unused(config.slug(sw.get("name") or sw.get("host", "")), ids | taken | set(before))
                if swid in ids:
                    raise config.ConfigError(f"duplicate switch id '{swid}'")
                ids.add(swid)
                sw["id"] = swid
                if "snmp" in sw:
                    if not isinstance(sw["snmp"], dict):
                        raise config.ConfigError("snmp must be a mapping")
                    sw["snmp"] = {k: v for k, v in sw["snmp"].items() if v is not None and v != ""}
                    _kept(sw["snmp"], (previous or {}).get("snmp"), SNMP_SECRETS, f"switch '{swid}'")
                    if not sw["snmp"]:
                        del sw["snmp"]
                entries.append(sw)
            if entries:
                site[kind] = entries
        out.append(site)
    if count > MAX_SWITCHES:
        raise config.ConfigError(f"at most {MAX_SWITCHES} switches")
    return out


def _unused(base: str, taken: set[str]) -> str:
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def changed(ui: dict[str, Any], section: str, values: dict[str, Any], taken: set[str] = frozenset(),
            taken_sites: set[str] = frozenset()) -> dict[str, Any]:
    """The settings with one section replaced by what the browser sent. Nothing is checked here
    beyond the shape: the result goes through config.parse like a file."""
    new = copy.deepcopy(ui)
    login = new.setdefault("auth", {})
    if section == "general":
        clean = _clean(values, GENERAL)
        for key in GENERAL:
            new.pop(key, None)
        new.update(clean)
    elif section == "snmp":
        creds = _clean(values, config.SnmpCreds.__dataclass_fields__)
        _kept(creds, ui.get("snmp_defaults"), SNMP_SECRETS, "SNMP")
        new["snmp_defaults"] = creds
    elif section == "discovery":
        new["discovery"] = _clean(values, ("users", "networks"))
    elif section == "login":
        clean = _clean(values, LOGIN)
        for key in LOGIN:
            login.pop(key, None)
        login.update(clean)
    elif section in ("ldap", "sso"):
        name, secret, address = (("ldap", "bind_password", "url") if section == "ldap"
                                 else ("oidc", "client_secret", "issuer"))
        fields = authmod.LdapCfg if section == "ldap" else authmod.ssomod.OidcCfg
        clean = _clean(values, {*fields.__dataclass_fields__, "enabled"})
        previous = (ui.get("auth") or {}).get(name) or {}
        if clean.get(secret) == KEEP and clean.get(address) != previous.get(address):
            # the stored secret is for that server only: never send it somewhere new unasked
            raise config.ConfigError(f"the {address} changed: type the {secret.replace('_', ' ')} again")
        _kept(clean, previous, (secret,), section)
        if clean:
            login[name] = clean
        else:
            login.pop(name, None)
    elif section == "backup":
        clean = _clean(values, settings.UI_BACKUP)
        entries = clean.get("destinations") or []
        if not isinstance(entries, list) or len(entries) > 10 or not all(isinstance(d, dict) for d in entries):
            raise config.ConfigError("'destinations' must be a list of at most 10")
        clean["destinations"] = [{k: v for k, v in d.items() if not _empty(v)} for d in entries]
        before = [d for d in (ui.get("backup") or {}).get("destinations") or []]
        for d in clean["destinations"]:
            for key in ("key", "known_hosts", "credentials_file"):
                value = str(d.get(key) or "")
                if value and not value.startswith(BACKUP_FILES) and not any(o.get(key) == value for o in before):
                    raise config.ConfigError(f"{key}: a file under {BACKUP_FILES}")
        if not clean["destinations"]:
            del clean["destinations"]
        new["backup"] = clean
    elif section == "sites":
        new["sites"] = _sites(values, ui, taken, taken_sites)
    else:
        raise HTTPException(404, "unknown settings section")
    if not new["auth"]:
        del new["auth"]
    _no_keep(new)
    return new


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, same_origin, lock: asyncio.Lock) -> None:
    """'lock': the one that guards every other change of sites and switches."""

    def current() -> dict[str, Any] | None:
        text = state["store"].config_get(settings.NAME)
        return None if text is None else settings.unseal(cfg.database, text)

    async def confirm(user: dict[str, Any], password: str, code: str | None) -> None:
        """Password again, and a one-time code where one is set up (SSO: a fresh sign-in).
        code None: the password is enough."""
        auth = state["auth"]
        if user["source"] == "oidc":
            if user["confirmed"] < time.time():
                raise HTTPException(403, "please confirm it is you: sign in again")
            return
        try:
            if not await auth.reauth(user, password):
                raise HTTPException(403, "your own password is not correct")
            if code is not None and (await auth.otp_status(user["source"], user["username"])).get("enrolled") \
                    and not await auth.check_code(user, code):
                raise HTTPException(403, "the one-time password is not correct")
        except PermissionError as exc:
            raise HTTPException(429, str(exc))

    async def need() -> dict[str, Any]:
        ui = await asyncio.to_thread(current)
        if ui is None or cfg.file_raw is None:
            raise HTTPException(409, "the settings are still those of config.yaml (restart the service)")
        return ui

    @app.get("/api/settings")
    async def shown(user=Depends(admin)):
        ui = await asyncio.to_thread(current)
        if ui is None or cfg.file_raw is None:
            return {"managed": False}
        return {"managed": True, "keep": KEEP, "values": masked(ui),
                "added": {sw.id: sw.snmp_from for sw in cfg.all_switches() if sw.snmp_from}}

    @app.post("/api/settings/{section}", dependencies=[Depends(same_origin)])
    async def change(section: str, body: Change, request: Request, user=Depends(admin)):
        request.state.journal_detail = f"section {section[:20]}"      # never the values: they hold secrets
        if section in ASK_AGAIN:
            if section == "backup":                # it decides where copies of everything go
                await confirm(user, body.own_password, body.code)
            else:                                  # ldap, sso: they decide who gets in
                await confirm(user, body.own_password, None)
        async with lock:
            ui = await need()
            store = state["store"]
            discovered = await asyncio.to_thread(store.discovered_all)
            taken = {r["switch_id"] for r in discovered if r.get("switch_id")}
            created = await asyncio.to_thread(store.sites_created)
            try:
                new = changed(ui, section, body.values, taken, {sid for sid, _ in created})
                new_cfg = config.parse(settings.merge(cfg.file_raw, new))
                new_cfg.file_raw = cfg.file_raw
                await asyncio.to_thread(state["check_settings"], new_cfg)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise HTTPException(422, str(exc) if isinstance(exc, ValueError) else "that value does not fit here") from None
            if section == "sites":
                _still_used(ui, new, discovered)
            if not body.confirm_self and section in ("ldap", "sso"):
                mine = "ldap" if section == "ldap" else "oidc"
                if user["source"] == mine and (ui.get("auth") or {}).get(mine) != (new.get("auth") or {}).get(mine):
                    raise HTTPException(409, "SELF: you signed in this way; a mistake here can lock you out "
                                             "(a local administrator of config.yaml still gets in)")
            await asyncio.to_thread(store.config_set, settings.NAME, settings.seal(cfg.database, new))
            if section == "sites":
                await asyncio.to_thread(_tidy, store, ui, new)
            await state["apply_settings"](new_cfg)
        log.warning("user %s changed the settings: %s", user["username"], section)
        return {"ok": True}

    def _still_used(old: dict[str, Any], new: dict[str, Any], discovered) -> None:
        """A switch whose SNMP settings added switches use cannot simply go away."""
        gone = {sw["id"] for sw in _switches(old)} - {sw["id"] for sw in _switches(new)}
        users = [r for r in discovered if r.get("snmp_from") in gone and r.get("site_id")]
        if users:
            raise HTTPException(422, f"{len(users)} added switch(es) use the SNMP settings of "
                                     f"'{users[0]['snmp_from']}': remove them first, or keep it")

    def _tidy(store, old: dict[str, Any], new: dict[str, Any]) -> None:
        """What was stored about entries that no longer exist, and names the editor replaces."""
        now = {sw["id"] for sw in _switches(new)}
        for sw in _switches(old):
            if sw["id"] not in now:
                store.restore("switch", sw["id"])
        names = {s["id"]: s.get("name") for s in old.get("sites") or []}
        for site in new.get("sites") or []:
            if names.get(site["id"]) != site.get("name"):
                store.site_name_forget(site["id"])
        there = {s["id"] for s in new.get("sites") or []}
        for sid in names:
            if sid not in there:
                store.restore("site", sid)
                store.site_name_forget(sid)
                store.site_floor_set(sid, "")
