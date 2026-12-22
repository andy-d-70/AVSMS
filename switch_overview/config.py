"""Configuration loading and validation (YAML text file).

Configuration lives in one file. What is changed through the web UI is stored in the
database: imported VLAN colours, added switches (inventory.py), users and roles
created there, and the order of sites and switches.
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

TOP_LEVEL_KEYS = {"title", "poll_interval_minutes", "refresh_on_view_seconds", "live_min_seconds", "max_parallel_polls", "client_search_days",
                  "database", "demo", "snmp_defaults", "vlan_colors", "auth", "web", "sites",
                  "color_editors", "discovery", "admins", "backup"}


class ConfigError(ValueError):
    pass


def bracket_hint(key: str) -> str:
    return f"{key} must be a list - use square brackets, also for one entry: {key.rsplit('.', 1)[-1]}: [value]"


AUTH_PROTOCOLS = ("none", "MD5", "SHA", "SHA224", "SHA256", "SHA384", "SHA512")
# AES192/AES256: key extension after Blumenthal (net-snmp style);
# AES192C/AES256C: after Reeder (Cisco style). Which one a switch uses: see its docs.
PRIV_PROTOCOLS = ("none", "DES", "AES", "AES192", "AES256", "AES192C", "AES256C")
WEAK = {"MD5", "DES"}
DEFAULT_COMMUNITIES = {"public", "private"}   # factory settings: anyone on the network knows them


PRODUCT = "AV Switch Management System"
OLD_TITLES = ("Switch Overview", "AV Switch Overview")      # defaults the installer wrote before the rename


def product_title(title: str) -> str:
    """A title the operator chose stays; an old default becomes the new name."""
    return PRODUCT if title in OLD_TITLES else title


@dataclass(frozen=True)
class SnmpCreds:
    version: str = "2c"                                    # "2c" or "3"
    community: str = field(default="public", repr=False)  # v2c; secret: never in repr/logs
    # SNMPv3 (USM). Security level follows from what is set:
    # auth none -> noAuthNoPriv, auth only -> authNoPriv, auth + priv -> authPriv
    user: str | None = None
    auth_protocol: str = "none"
    auth_key: str | None = field(default=None, repr=False)
    priv_protocol: str = "none"
    priv_key: str | None = field(default=None, repr=False)
    port: int = 161
    timeout: float = 2.0
    retries: int = 1

    @property
    def default_community(self) -> bool:
        return self.version != "3" and self.community.lower() in DEFAULT_COMMUNITIES

    @property
    def level(self) -> str:
        if self.version != "3":
            return f"v{self.version}"
        if self.auth_protocol == "none":
            return "v3 noAuthNoPriv"
        if self.priv_protocol == "none":
            return f"v3 authNoPriv ({self.auth_protocol})"
        return f"v3 authPriv ({self.auth_protocol}/{self.priv_protocol})"


@dataclass(frozen=True)
class SwitchCfg:
    id: str
    name: str
    host: str
    site_id: str
    snmp: SnmpCreds
    kind: str = "switch"                  # "switch" or "router"
    model: str | None = None              # override auto-detected model
    fiber_ports: tuple[int, ...] | None = None  # override which ports are drawn as SFP
    snmp_from: str | None = None          # added from discovery: config switch whose SNMP settings it uses
    also: tuple[str, ...] = ()            # further sites it is shown in (site_id stays its home)


@dataclass
class SiteCfg:
    id: str
    name: str
    description: str = ""
    switches: list[SwitchCfg] = field(default_factory=list)
    added: bool = False                   # site created in the web UI
    parent: str = ""                      # id of the site this is a subsite of (subsites.py)
    floor: str = ""                       # optional, shown in front of the name (set in the web UI)

    @property
    def title(self) -> str:
        return f"{self.floor} \u00b7 {self.name}" if self.floor else self.name


@dataclass
class AppCfg:
    title: str = "AV Switch Management System"
    poll_interval_s: float = 900.0
    refresh_on_view_s: float = 60.0
    live_min_s: float = 10.0             # live view: a switch is not polled more often
    max_parallel_polls: int = 8
    client_search_days: int = 7             # how long seen devices are kept; 0 = not collected
    database: str = "/var/lib/switch-overview/data.db"
    demo: bool = False
    # sites and switches exactly as in the file, kept by inventory.apply() before it moves any
    file_layout: list[tuple[SiteCfg, list[SwitchCfg]]] | None = field(default=None, repr=False)
    vlan_colors: dict[int, str] = field(default_factory=dict)
    admins: tuple[str, ...] = ()              # web users who may do everything
    color_editors: tuple[str, ...] = ()       # web users who may import VLAN colours
    discovery_users: tuple[str, ...] = ()     # web users who may probe LLDP neighbours
    discovery_networks: tuple[str, ...] = ()  # only addresses in these are ever probed
    discovery_added: tuple[str, ...] = ()     # private subnets added in the web UI (scan.py)
    snmp_defaults: SnmpCreds = field(default_factory=SnmpCreds)
    snmp_profiles: dict[int, tuple[str, SnmpCreds]] = field(default_factory=dict, repr=False)    # id -> (name, settings), set from the database (snmpprofiles.py)
    auth: dict[str, Any] = field(default_factory=dict)   # validated by the auth module
    web: dict[str, Any] = field(default_factory=dict)    # validated by the web module
    backup: dict[str, Any] = field(default_factory=dict)  # validated by the backup module
    sites: list[SiteCfg] = field(default_factory=list)
    _by_id: dict[str, SwitchCfg] = field(default_factory=dict, repr=False)
    file_raw: dict[str, Any] | None = field(default=None, repr=False)     # config.yaml itself (settings.py)
    config_path: str = ""                                                 # where config.yaml is (set by "serve")
    # config.yaml entries removed in the web UI: {("site"|"switch", id): since when}
    removed: dict[tuple[str, str], float] = field(default_factory=dict, repr=False)
    # not polled: {switch id: since when}; from the database, shared by all views of this config
    disabled: dict[str, float] = field(default_factory=dict, repr=False)

    def switch(self, sid: str) -> SwitchCfg | None:
        return self._by_id.get(sid)

    def site(self, site_id: str) -> SiteCfg | None:
        return next((s for s in self.sites if s.id == site_id), None)

    def within(self, site_id: str) -> set[str]:
        """A site and its subsites."""
        return {site_id} | {s.id for s in self.sites if s.parent == site_id}

    def label(self, site: SiteCfg) -> str:
        parent = self.site(site.parent) if site.parent else None
        if not parent:
            return site.title
        return f"{parent.title} \u203a {site.name if site.floor == parent.floor else site.title}"

    def allowed_networks(self) -> tuple[str, ...]:
        """Where SNMP credentials may be sent. No discovery.networks: discovery is off."""
        return self.discovery_networks + self.discovery_added if self.discovery_networks else ()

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


def _names(value: Any, what: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ConfigError(bracket_hint(what))
    return tuple(value)


def _discovery(raw: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """-> (users, networks). Probing sends SNMP credentials, so both default to none."""
    raw = raw or {}
    if not isinstance(raw, dict) or set(raw) - {"users", "networks"}:
        raise ConfigError("discovery: only 'users' and 'networks' are allowed")
    networks = raw.get("networks") or []
    if not isinstance(networks, list):
        raise ConfigError(bracket_hint("discovery.networks"))
    for n in networks:
        try:
            net = ipaddress.ip_network(str(n), strict=False)
        except ValueError:
            raise ConfigError(f"discovery.networks: '{n}' is not an IP network") from None
        if net.prefixlen < (16 if net.version == 4 else 48):
            raise ConfigError(f"discovery.networks: '{n}' is too wide (IPv4 /16, IPv6 /48 at most)")
    return _names(raw.get("users"), "discovery.users"), tuple(str(n) for n in networks)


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


def _choice(value: Any, allowed: tuple[str, ...], what: str) -> str:
    v = "none" if value in (None, False, "") else str(value)
    for a in allowed:
        if v.upper() == a.upper():
            return a
    raise ConfigError(f"snmp {what} must be one of: {', '.join(allowed)}")


def _creds(base: dict, override: dict | None, where: str = "snmp_defaults") -> SnmpCreds:
    """Per-switch settings override snmp_defaults; nothing set -> SNMP v2c."""
    merged = {**base, **(override or {})}
    unknown = set(merged) - set(SnmpCreds.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"{where}: unknown snmp option(s): {', '.join(sorted(unknown))}")
    version = str(merged.get("version", "2c")).lower().lstrip("v")
    version = {"2": "2c"}.get(version, version)
    if version not in ("2c", "3"):
        raise ConfigError(f"{where}: snmp version must be 2c or 3")
    try:
        c = SnmpCreds(
            version=version, community=merged.get("community", "public"),
            user=merged.get("user"),
            auth_protocol=_choice(merged.get("auth_protocol"), AUTH_PROTOCOLS, "auth_protocol"),
            auth_key=merged.get("auth_key"),
            priv_protocol=_choice(merged.get("priv_protocol"), PRIV_PROTOCOLS, "priv_protocol"),
            priv_key=merged.get("priv_key"),
            port=int(merged.get("port", 161)), timeout=float(merged.get("timeout", 2.0)),
            retries=int(merged.get("retries", 1)))
    except ConfigError as exc:                 # a wrong protocol name: say that, not something about numbers
        raise ConfigError(f"{where}: {exc}") from None
    except (TypeError, ValueError):
        raise ConfigError(f"{where}: snmp port/timeout/retries must be numbers") from None
    if not 0 < c.port < 65536 or not 0.2 <= c.timeout <= 30 or not 0 <= c.retries <= 5:
        raise ConfigError(f"{where}: snmp port/timeout/retries out of range")
    if c.version == "2c":
        if not isinstance(c.community, str) or not c.community:
            raise ConfigError(f"{where}: snmp community must be a non-empty string")
        return c
    # --- v3 checks ---
    if not c.user or not isinstance(c.user, str):
        raise ConfigError(f"{where}: snmp v3 needs 'user'")
    if c.auth_protocol == "none" and c.auth_key:
        raise ConfigError(f"{where}: auth_key given but auth_protocol is none")
    if c.auth_protocol != "none" and (not isinstance(c.auth_key, str) or len(c.auth_key) < 8):
        raise ConfigError(f"{where}: auth_key must be at least 8 characters")
    if c.priv_protocol != "none":
        if c.auth_protocol == "none":
            raise ConfigError(f"{where}: encryption (priv) needs authentication (auth) too")
        if not isinstance(c.priv_key, str) or len(c.priv_key) < 8:
            raise ConfigError(f"{where}: priv_key must be at least 8 characters")
    elif c.priv_key:
        raise ConfigError(f"{where}: priv_key given but priv_protocol is none")
    weak = {c.auth_protocol, c.priv_protocol} & WEAK
    if weak:
        log.warning("%s: weak SNMPv3 algorithm(s) %s; use SHA256/AES if the switch supports it",
                    where, "/".join(sorted(weak)))
    return c


def _warn_permissions(path: str) -> None:
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return
    if mode & stat.S_IROTH:
        log.warning("config file %s is world-readable; it contains SNMP credentials. "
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
        title=product_title(str(raw.get("title", PRODUCT))),
        poll_interval_s=_number(raw, "poll_interval_minutes", 15, 1, 1440) * 60,
        refresh_on_view_s=_number(raw, "refresh_on_view_seconds", 60, 0, 86400),
        live_min_s=_number(raw, "live_min_seconds", 10, 5, 3600),
        max_parallel_polls=int(_number(raw, "max_parallel_polls", 8, 1, 64)),
        client_search_days=int(_number(raw, "client_search_days", 7, 0, 90)),
        database=str(raw.get("database", AppCfg.database)),
        demo=bool(raw.get("demo", False)),
        auth=dict(raw.get("auth") or {}),
        web=dict(raw.get("web") or {}),
        backup=dict(raw.get("backup") or {}),
        admins=_names(raw.get("admins"), "admins"),
        color_editors=_names(raw.get("color_editors"), "color_editors"),
    )
    cfg.discovery_users, cfg.discovery_networks = _discovery(raw.get("discovery"))

    for vid, color in (raw.get("vlan_colors") or {}).items():
        try:
            vid = int(vid)
        except (TypeError, ValueError):
            raise ConfigError(f"vlan_colors: '{vid}' is not a VLAN ID") from None
        if not 1 <= vid <= 4094 or not _COLOR_RE.match(str(color)):
            raise ConfigError(f"vlan_colors: VLAN {vid} needs ID 1-4094 and color '#rrggbb'")
        cfg.vlan_colors[vid] = str(color).lower()

    snmp_defaults = dict(raw.get("snmp_defaults") or {})
    if snmp_defaults:
        cfg.snmp_defaults = _creds(snmp_defaults, None)  # validated even if no switch uses them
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
                snmp=_creds(snmp_defaults, sw.get("snmp"), f"switch '{swid}'"),
                model=sw.get("model"), fiber_ports=parse_ports(sw.get("fiber_ports")),
            )
            cfg._by_id[swid] = switch
            site.switches.append(switch)
        for rw in s.get("routers") or []:
            if not isinstance(rw, dict) or not rw.get("host"):
                raise ConfigError(f"site '{site.name}': every router needs a 'host'")
            host = str(rw["host"]).strip()
            if not _valid_host(host):
                raise ConfigError(f"site '{site.name}': invalid host '{host}'")
            rwid = slug(rw.get("id") or rw.get("name") or host)
            if rwid in cfg._by_id:
                raise ConfigError(f"duplicate router id '{rwid}' (set an explicit 'id')")
            router = SwitchCfg(
                id=rwid, name=str(rw.get("name") or host), host=host, site_id=sid,
                snmp=_creds(snmp_defaults, rw.get("snmp"), f"router '{rwid}'"),
                kind="router",
            )
            cfg._by_id[rwid] = router
            site.switches.append(router)
        cfg.sites.append(site)
    default = [s.id for s in cfg._by_id.values() if s.snmp.default_community]
    if default and not cfg.demo:
        log.warning("%d switch(es) use the factory SNMP community (public/private), anyone on the network can read "
                    "them: %s. Set your own on the switch and in config.yaml, or use SNMPv3",
                    len(default), ", ".join(default[:10]) + (" ..." if len(default) > 10 else ""))
    return cfg
