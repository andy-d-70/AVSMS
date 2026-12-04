"""Switches added in the web UI (discovered or entered by hand), merged into the config.

The database holds only name, address, site and which SNMP settings are used: those of
a config.yaml switch, or snmp_defaults - never credentials. An added switch is active
only while those settings exist and the address is inside discovery.networks.
config.yaml wins: an address configured there is never added a second time.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Iterable

from . import neighbors
from .config import AppCfg, SiteCfg, SwitchCfg, slug

DEFAULTS = "@defaults"      # use snmp_defaults; "@" never occurs in a switch id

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
    sw = cfg.switch(snmp_from)
    return sw if sw and not sw.snmp_from else None


def apply(cfg: AppCfg, rows: Iterable[dict[str, Any]]) -> None:
    """Replaces all previously added switches with the added ones in 'rows'."""
    cfg.sites = [s for s in cfg.sites if not s.added]
    for site in cfg.sites:
        site.switches = [sw for sw in site.switches if not sw.snmp_from]
    cfg._by_id = {sw.id: sw for site in cfg.sites for sw in site.switches}
    hosts = {sw.host for sw in cfg.all_switches()}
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
        sid = unique(row["switch_id"], set(cfg._by_id))
        sw = replace(parent, id=sid, name=row["switch_name"], host=row["host"], site_id=site.id,
                     model=None, fiber_ports=None, snmp_from=parent.id)
        site.switches.append(sw)
        cfg._by_id[sid] = sw
        hosts.add(sw.host)


def placement(cfg: AppCfg, name: str, site_name: str) -> tuple[str, str, str]:
    """-> (switch id, site id, site name). A site with the same name is reused."""
    site = next((s for s in cfg.sites if s.name.casefold() == site_name.casefold()), None)
    site_id = site.id if site else unique(slug(site_name), {s.id for s in cfg.sites})
    return unique(slug(name), set(cfg._by_id)), site_id, site.name if site else site_name
