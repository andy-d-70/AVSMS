"""Switches added in the web UI (discovered or entered by hand), merged into the config.

The database holds only name, address, site and which SNMP settings are used: those of
a config.yaml switch, or snmp_defaults - never credentials. An added switch is active
only while those settings exist and the address is inside discovery.networks.
config.yaml wins: an address configured there is never added a second time. Sites and
switches of the file can be removed in the web UI (see removal.py); their ids stay taken.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Iterable

from . import neighbors, snmpown
from .config import AppCfg, SiteCfg, SwitchCfg, slug
from .models import is_router

DEFAULTS = "@defaults"      # use snmp_defaults; "@" never occurs in a switch id
PROFILE = "@profile:"       # + the id of an SNMP profile (snmpprofiles.py)

log = logging.getLogger("switch_overview.inventory")


def unique(base: str, taken: set[str]) -> str:
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def template(cfg: AppCfg, snmp_from: str) -> SwitchCfg | None:
    """A switch carrying the chosen SNMP settings; None if they are gone."""
    if snmp_from == DEFAULTS:
        return SwitchCfg(id=DEFAULTS, name="", host="", site_id="", snmp=cfg.snmp_defaults)
    if snmp_from.startswith(PROFILE):
        found = cfg.snmp_profiles.get(int(snmp_from[len(PROFILE):] or -1)) if snmp_from[len(PROFILE):].isdigit() else None
        return SwitchCfg(id=snmp_from, name="", host="", site_id="", snmp=found[1]) if found else None
    sw = cfg.switch(snmp_from) or next(               # a removed one keeps its settings
        (s for _site, switches in cfg.file_layout or [] for s in switches if s.id == snmp_from), None)
    return sw if sw and not sw.snmp_from else None


def file_ids(cfg: AppCfg) -> tuple[set[str], set[str]]:
    """-> (switch ids, site ids) of config.yaml, removed ones included."""
    layout = cfg.file_layout or []
    return {sw.id for _site, switches in layout for sw in switches}, {site.id for site, _switches in layout}


def home(cfg: AppCfg, switch_id: str) -> SiteCfg | None:
    """The site config.yaml puts a switch in; None for switches added in the web UI."""
    return next((site for site, switches in cfg.file_layout or []
                 if any(sw.id == switch_id for sw in switches)), None)


def apply(cfg: AppCfg, rows: Iterable[dict[str, Any]], moves: Iterable[dict[str, Any]] = (),
          removed: dict[tuple[str, str], float] | None = None,
          created: Iterable[tuple[str, str]] = (), parents: dict[str, str] | None = None,
          also: dict[str, list[str]] | None = None, own: dict[str, dict] | None = None) -> None:
    """Rebuilds the sites: the file without removed switches, plus the added switches in
    'rows', then 'moves' (config.yaml switches the web UI put into another site), then
    without removed sites. 'created' are web UI sites that exist even while empty,
    'parents' says which site is a subsite of which."""
    if cfg.file_layout is None:
        cfg.file_layout = [(site, list(site.switches)) for site in cfg.sites]
    cfg.sites = [site for site, _switches in cfg.file_layout]
    cfg.removed = dict(removed or {})
    for site, switches in cfg.file_layout:
        # own SNMP settings first: switches added "with the settings of X" follow X
        site.switches = [snmpown.apply(sw, own or {}) for sw in switches if ("switch", sw.id) not in cfg.removed]
    reserved = file_ids(cfg)[0]
    cfg._by_id = {sw.id: sw for site in cfg.sites for sw in site.switches}
    hosts = {sw.host for sw in cfg.all_switches()}
    for site_id, name in created:
        if not cfg.site(site_id):
            cfg.sites.append(SiteCfg(id=site_id, name=name, added=True))
    for row in rows:
        if not row["site_id"] or row["host"] in hosts:
            continue
        parent = template(cfg, row["snmp_from"])
        try:
            neighbors.probe_address(cfg, {"address": row["host"]})
            if not parent:
                raise ValueError(f"switch '{row['snmp_from']}' is no longer in the config")
        except ValueError as exc:
            log.warning("added switch %s is inactive: %s", row["host"], exc)
            continue
        site = cfg.site(row["site_id"])
        if not site:
            site = SiteCfg(id=row["site_id"], name=row["site_name"], added=True)
            cfg.sites.append(site)
        sid = unique(row["switch_id"], set(cfg._by_id) | reserved)
        sw = replace(parent, id=sid, name=row["switch_name"], host=row["host"], site_id=site.id,
                     model=None, fiber_ports=None, snmp_from=parent.id,
                     kind="router" if is_router(row.get("model"), row.get("descr")) else "switch")
        sw = snmpown.apply(sw, own or {})
        site.switches.append(sw)
        cfg._by_id[sid] = sw
        hosts.add(sw.host)
    for move in moves:
        _move(cfg, move)
    cfg.sites = [s for s in cfg.sites if s.added or ("site", s.id) not in cfg.removed]
    parents, there = parents or {}, {s.id for s in cfg.sites}
    for site in cfg.sites:
        site.switches = [replace(sw, also=tuple(sorted((set((also or {}).get(sw.id, ())) & there) - {site.id})))
                         for sw in site.switches]
    cfg._by_id = {sw.id: sw for s in cfg.sites for sw in s.switches}
    for site in cfg.sites:              # one level: the parent must not be a subsite itself
        parent = parents.get(site.id, "")
        site.parent = parent if parent in there and parent != site.id and parents.get(parent) not in there else ""


def placement(cfg: AppCfg, name: str, site_name: str) -> tuple[str, str, str]:
    """-> (switch id, site id, site name). A site with the same name is reused."""
    site = next((s for s in cfg.sites if s.name.casefold() == site_name.casefold()), None)
    switch_ids, site_ids = file_ids(cfg)
    site_id = site.id if site else unique(slug(site_name), {s.id for s in cfg.sites} | site_ids)
    return unique(slug(name), set(cfg._by_id) | switch_ids), site_id, site.name if site else site_name


def _move(cfg: AppCfg, move: dict[str, Any]) -> None:
    sw, origin = cfg.switch(move["switch_id"]), home(cfg, move["switch_id"])
    if not sw or not origin:
        return                                  # no longer in config.yaml
    site = cfg.site(move["site_id"])
    if not site:
        if not move["added"]:                   # that site left config.yaml: stay at home
            log.warning("switch %s: site '%s' is gone, shown in '%s' again", sw.id, move["site_id"], origin.id)
            return
        site = SiteCfg(id=move["site_id"], name=move["site_name"], added=True)
        cfg.sites.append(site)
    current = cfg.site(sw.site_id)
    if site is current:
        return
    moved = replace(sw, site_id=site.id)
    current.switches = [s for s in current.switches if s.id != sw.id]
    site.switches.append(moved)
    cfg._by_id[sw.id] = moved
