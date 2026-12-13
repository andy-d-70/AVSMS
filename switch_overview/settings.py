"""Settings managed in the web UI.

config.yaml keeps only what is needed to reach the program and to log in the first time (the whole
'web' section, 'database', 'demo', 'admins', auth.htpasswd, auth.admin_allowed_ips,
backup.password_file). Everything else is copied into the database once, when 'serve' starts for
the first time, and is changed in the web UI from then on. It is stored encrypted (SNMP
communities, directory and SSO secrets) with the key file next to the database, in the same shape
as in config.yaml, so the same checks apply to both.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import sqlite3
from typing import Any

import yaml

from . import config, otp

log = logging.getLogger("switch_overview.settings")

NAME = "config_ui"
UI_TOP = ("title", "poll_interval_minutes", "refresh_on_view_seconds", "live_min_seconds", "max_parallel_polls",
          "client_search_days", "snmp_defaults", "vlan_colors", "color_editors", "discovery", "sites")
UI_AUTH = ("session_hours", "idle_minutes", "idle_exempt", "otp", "otp_grace_logins", "otp_issuer",
           "lockout_failures", "lockout_minutes", "password_min", "password_days", "ldap", "oidc")
UI_BACKUP = ("schedule", "keep", "destinations")


def ui_part(raw: dict[str, Any]) -> dict[str, Any]:
    """The part of a config.yaml mapping that the web UI manages."""
    part = {k: copy.deepcopy(raw[k]) for k in UI_TOP if raw.get(k) is not None}
    for section, keys in (("auth", UI_AUTH), ("backup", UI_BACKUP)):
        found = {k: copy.deepcopy(v) for k, v in (raw.get(section) or {}).items() if k in keys}
        if found:
            part[section] = found
    return part


def merge(raw: dict[str, Any], ui: dict[str, Any]) -> dict[str, Any]:
    """The file's own keys plus the settings from the database. What the file says about a
    setting that is managed in the web UI does not count any more."""
    out = {k: copy.deepcopy(v) for k, v in raw.items() if k not in UI_TOP}
    out.update({k: copy.deepcopy(v) for k, v in ui.items() if k in UI_TOP})
    for section, keys in (("auth", UI_AUTH), ("backup", UI_BACKUP)):
        mixed = {k: v for k, v in (out.get(section) or {}).items() if k not in keys}
        mixed.update(copy.deepcopy(ui.get(section) or {}))
        if mixed:
            out[section] = mixed
    return out


def with_ids(ui: dict[str, Any]) -> dict[str, Any]:
    """Writes down the ids the configuration derives from names, so that renaming a site or a
    switch later does not change its id (and lose what is stored for it)."""
    for site in ui.get("sites") or []:
        site["id"] = config.slug(site.get("id") or site.get("name"))
        for kind in ("switches", "routers"):
            for sw in site.get(kind) or []:
                sw["id"] = config.slug(sw.get("id") or sw.get("name") or str(sw.get("host", "")).strip())
    return ui


# --- storage -------------------------------------------------------------------------------
def _vault(database: str) -> otp.Vault:
    return otp.Vault(None if database == ":memory:" else
                     os.path.join(os.path.dirname(os.path.abspath(database)), "otp.key"))


def seal(database: str, ui: dict[str, Any]) -> str:
    return _vault(database).encrypt(json.dumps(ui))


def unseal(database: str, text: str) -> dict[str, Any]:
    plain = _vault(database).decrypt(text)
    if plain is None:
        raise config.ConfigError("the settings in the database cannot be decrypted: otp.key next to the database "
                                 "does not belong to it (restore both from the same backup)")
    return json.loads(plain)


def stored(database: str) -> dict[str, Any] | None:
    """The settings kept in the database, or None if there are none yet. Creates nothing."""
    if database == ":memory:" or not os.path.exists(database):
        return None
    db = sqlite3.connect(f"file:{os.path.abspath(database)}?mode=ro", uri=True, timeout=10)
    try:
        row = db.execute("SELECT value FROM config_store WHERE name=?", (NAME,)).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return None
        raise config.ConfigError(f"cannot read the settings in {database}: {exc}") from None
    finally:
        db.close()
    return unseal(database, row[0]) if row else None


def read_file(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    if not isinstance(raw, dict):
        raise config.ConfigError("config root must be a mapping")
    return raw


def load(path: str) -> config.AppCfg:
    """What the program runs with: config.yaml plus the settings of the web UI."""
    raw = read_file(path)
    config._warn_permissions(path)
    ui = stored(str(raw.get("database", config.AppCfg.database)))
    cfg = config.parse(raw if ui is None else merge(raw, ui))
    cfg.file_raw = raw
    return cfg


def take_over(cfg: config.AppCfg, store) -> bool:
    """At the start of 'serve': the first time, the file's settings are copied into the database."""
    database = cfg.database
    existing = store.config_get(NAME)
    if existing is None:
        ui = with_ids(ui_part(cfg.file_raw))
        config.parse(merge(cfg.file_raw, ui))                 # never store what would not load again
        store.config_set(NAME, seal(database, ui))
        log.warning("settings copied from config.yaml into the database; change them in the web UI from now on")
        return True
    ignored = sorted(ui_part(cfg.file_raw))
    if ignored:
        log.warning("config.yaml also sets %s: not used any more, the web UI's settings count", ", ".join(ignored))
    return False
