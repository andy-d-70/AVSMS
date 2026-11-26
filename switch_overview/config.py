"""Configuration loading and validation (YAML text file).

All configuration lives in one file. Nothing is configured through the web UI.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import stat
from dataclasses import dataclass, field
from typing import Any

import yaml

log = logging.getLogger("switch_overview.config")

_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
                          r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

TOP_LEVEL_KEYS = {"title", "poll_interval_minutes", "refresh_on_view_seconds", "max_parallel_polls",
                  "database", "demo", "snmp_defaults", "vlan_colors", "auth", "web", "sites"}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SnmpCreds:
    community: str = field(default="public", repr=False)  # secret: never in repr/logs
    port: int = 161
    timeout: float = 2.0
    retries: int = 1


@dataclass(frozen=True)
class SwitchCfg:
    id: str
    name: str
    host: str
    site_id: str
    snmp: SnmpCreds
    model: str | None = None              # override auto-detected model
    fiber_ports: tuple[int, ...] | None = None  # override which ports are drawn as SFP


@dataclass
class SiteCfg:
    id: str
    name: str
    description: str = ""
    switches: list[SwitchCfg] = field(default_factory=list)


@dataclass
class AppCfg:
    title: str = "Switch Overview"
    poll_interval_s: float = 900.0
    refresh_on_view_s: float = 60.0
    max_parallel_polls: int = 8
    database: str = "/var/lib/switch-overview/data.db"
    demo: bool = False
    vlan_colors: dict[int, str] = field(default_factory=dict)
    auth: dict[str, Any] = field(default_factory=dict)   # validated by the auth module
    web: dict[str, Any] = field(default_factory=dict)    # validated by the web module
    sites: list[SiteCfg] = field(default_factory=list)
    _by_id: dict[str, SwitchCfg] = field(default_factory=dict, repr=False)

    def switch(self, sid: str) -> SwitchCfg | None:
        return self._by_id.get(sid)

    def site(self, site_id: str) -> SiteCfg | None:
        return next((s for s in self.sites if s.id == site_id), None)

    def all_switches(self) -> list[SwitchCfg]:
        return list(self._by_id.values())


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or "x"


def parse_ports(spec: Any) -> tuple[int, ...] | None:
    """'25-28,31' or [25, 26] -> (25, 26, 27, 28, 31)"""
    if spec is None:
        return None
    if isinstance(spec, list):
        return tuple(int(x) for x in spec)
    out: list[int] = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
            if not 0 < a <= b <= 1024:
                raise ConfigError(f"invalid port range '{part}'")
            out.extend(range(a, b + 1))
        else:
            out.append(int(part))
    return tuple(out)


def _valid_host(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(_HOSTNAME_RE.match(host))


def _number(raw: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(raw.get(key, default))
    except (TypeError, ValueError):
        raise ConfigError(f"'{key}' must be a number") from None
    if not lo <= v <= hi:
        raise ConfigError(f"'{key}' must be between {lo:g} and {hi:g}")
    return v


def _creds(base: dict, override: dict | None) -> SnmpCreds:
    merged = {**base, **(override or {})}
    unknown = set(merged) - set(SnmpCreds.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"unknown snmp option(s): {', '.join(sorted(unknown))} "
                          "(only SNMP v2c read-only is supported)")
    try:
        c = SnmpCreds(community=merged.get("community", "public"), port=int(merged.get("port", 161)),
                      timeout=float(merged.get("timeout", 2.0)), retries=int(merged.get("retries", 1)))
    except (TypeError, ValueError):
        raise ConfigError("snmp port/timeout/retries must be numbers") from None
    if not isinstance(c.community, str) or not c.community:
        raise ConfigError("snmp community must be a non-empty string")
    if not 0 < c.port < 65536 or not 0.2 <= c.timeout <= 30 or not 0 <= c.retries <= 5:
        raise ConfigError("snmp port/timeout/retries out of range")
    return c


def _warn_permissions(path: str) -> None:
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return
    if mode & stat.S_IROTH:
        log.warning("config file %s is world-readable; it contains SNMP communities. "
                    "Use chmod 640.", path)


def load(path: str) -> AppCfg:
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    _warn_permissions(path)
    return parse(raw)


def parse(raw: dict[str, Any]) -> AppCfg:
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")
    unknown = set(raw) - TOP_LEVEL_KEYS
    if unknown:
        raise ConfigError(f"unknown config key(s): {', '.join(sorted(unknown))}")

    cfg = AppCfg(
        title=str(raw.get("title", "Switch Overview")),
        poll_interval_s=_number(raw, "poll_interval_minutes", 15, 1, 1440) * 60,
        refresh_on_view_s=_number(raw, "refresh_on_view_seconds", 60, 0, 86400),
        max_parallel_polls=int(_number(raw, "max_parallel_polls", 8, 1, 64)),
        database=str(raw.get("database", AppCfg.database)),
        demo=bool(raw.get("demo", False)),
        auth=dict(raw.get("auth") or {}),
        web=dict(raw.get("web") or {}),
    )

    for vid, color in (raw.get("vlan_colors") or {}).items():
        try:
            vid = int(vid)
        except (TypeError, ValueError):
            raise ConfigError(f"vlan_colors: '{vid}' is not a VLAN ID") from None
        if not 1 <= vid <= 4094 or not _COLOR_RE.match(str(color)):
            raise ConfigError(f"vlan_colors: VLAN {vid} needs ID 1-4094 and color '#rrggbb'")
        cfg.vlan_colors[vid] = str(color).lower()

    snmp_defaults = dict(raw.get("snmp_defaults") or {})
    _creds(snmp_defaults, None)  # validate defaults even if no switch uses them
    site_ids: set[str] = set()
    for s in raw.get("sites") or []:
        if not isinstance(s, dict) or not s.get("name"):
            raise ConfigError("every site needs a 'name'")
        sid = slug(s.get("id") or s["name"])
        if sid in site_ids:
            raise ConfigError(f"duplicate site id '{sid}' (set an explicit 'id')")
        site_ids.add(sid)
        site = SiteCfg(id=sid, name=str(s["name"]), description=str(s.get("description", "")))
        for sw in s.get("switches") or []:
            if not isinstance(sw, dict) or not sw.get("host"):
                raise ConfigError(f"site '{site.name}': every switch needs a 'host'")
            host = str(sw["host"]).strip()
            if not _valid_host(host):
                raise ConfigError(f"site '{site.name}': invalid host '{host}'")
            swid = slug(sw.get("id") or sw.get("name") or host)
            if swid in cfg._by_id:
                raise ConfigError(f"duplicate switch id '{swid}' (set an explicit 'id')")
            switch = SwitchCfg(
                id=swid, name=str(sw.get("name") or host), host=host, site_id=sid,
                snmp=_creds(snmp_defaults, sw.get("snmp")),
                model=sw.get("model"), fiber_ports=parse_ports(sw.get("fiber_ports")),
            )
            cfg._by_id[swid] = switch
            site.switches.append(switch)
        cfg.sites.append(site)
    return cfg
