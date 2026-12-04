"""LLDP neighbours: match them to configured switches, and probe one on request.

Security: a neighbour's name and management address are claims made by whatever is
plugged in. Probing sends the SNMP credentials of the switch that saw it to that
address, so it happens only on request, for permitted users, inside the networks in
discovery.networks. The address always comes from stored switch data.
"""
from __future__ import annotations

import ipaddress
from dataclasses import replace
from typing import Any

import yaml

from .config import AppCfg, SwitchCfg, slug


def known_switch(cfg: AppCfg, own_id: str, lldp: dict[str, str],
                 sys_names: dict[str, str]) -> str | None:
    """Id of the configured switch this neighbour is: by address, else by a unique name."""
    address, name = lldp.get("address"), (lldp.get("sys_name") or "").casefold()
    for sw in cfg.all_switches():
        if sw.id != own_id and address and sw.host == address:
            return sw.id
    if not name:
        return None
    hits = [sid for sid, n in sys_names.items()
            if n and n.casefold() == name and sid != own_id and cfg.switch(sid)]
    return hits[0] if len(hits) == 1 else None


def probe_address(cfg: AppCfg, lldp: dict[str, str] | None) -> str:
    """The neighbour's address if it may be probed; ValueError with the reason if not."""
    address = (lldp or {}).get("address")
    if not address:
        raise ValueError("the neighbour does not report an IPv4 management address")
    ip = ipaddress.ip_address(address)
    if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local:
        raise ValueError(f"{address} cannot be probed")
    if not any(ip in ipaddress.ip_network(n, strict=False) for n in cfg.discovery_networks):
        raise ValueError(f"{address} is not inside discovery.networks")
    return address


def target(parent: SwitchCfg, address: str) -> SwitchCfg:
    """Probe with the parent's SNMP settings, short timeout."""
    return replace(parent, id=f"discover-{slug(address)}", name=address, host=address,
                   snmp=replace(parent.snmp, timeout=min(parent.snmp.timeout, 3.0), retries=1),
                   model=None, fiber_ports=None)


def config_snippet(found: dict[str, Any], address: str) -> str:
    """YAML lines to add under a site. Never contains credentials."""
    return yaml.safe_dump([{"name": found.get("name") or address, "host": address}],
                          sort_keys=False, allow_unicode=True)
