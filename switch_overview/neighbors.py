"""LLDP neighbours: match them to configured switches, and probe one on request.

Security: a neighbour's name and management address are claims made by whatever is
plugged in. Probing sends the SNMP credentials of the switch that saw it to that
address, so it happens only on request, for permitted users, inside the networks in
discovery.networks. The address always comes from stored switch data.
"""
from __future__ import annotations

import ipaddress
from typing import Any
from dataclasses import replace

from .config import AppCfg, SwitchCfg, slug


def of(port: dict) -> list[dict]:
    """The neighbours seen on a port. Data stored by older versions has one, as "lldp"."""
    if "neighbors" in port:
        return port["neighbors"] or []
    return [port["lldp"]] if port.get("lldp") else []


class Names(dict):
    """{id: system name}, and which router owns which of its interface addresses (IP and MAC)."""
    owners: dict[str, set[str]]


def virtual_mac(mac: Any) -> bool:
    """The shared MAC of a VRRP (IPv4 00-01, IPv6 00-02) or CARP address: it names a role, not a device."""
    return str(mac or "").lower().startswith(("00:00:5e:00:01:", "00:00:5e:00:02:"))


def virtual_addresses(snapshot: dict) -> set[str]:
    """IP addresses a router holds on a VRRP or CARP interface."""
    return {str(ip).split("/")[0] for item in (snapshot or {}).get("interfaces") or []
            if virtual_mac(item.get("mac")) for ip in item.get("ips") or []}


def router_addresses(snapshot: dict) -> list[str]:
    """Every IP and MAC address of a router's interfaces. A router announces itself on each link with the
    address of that link, which need not be the one it is polled at."""
    if (snapshot or {}).get("kind") != "router":
        return []
    found: set[str] = set()
    for item in snapshot.get("interfaces") or []:
        if virtual_mac(item.get("mac")):          # shared by the pair: says nothing about which one it is
            continue
        found.update(str(ip).split("/")[0] for ip in item.get("ips") or [])
        if item.get("mac"):
            found.add(str(item["mac"]).lower())
    return sorted(found)


NEAR_BITS = 22          # this much in common with the switch that sees it: the same management network


def _common(a: Any, b: Any) -> int:
    """Leading bits two IPv4 addresses share; 0 when one of them is none."""
    try:
        return 32 - (int(ipaddress.IPv4Address(a)) ^ int(ipaddress.IPv4Address(b))).bit_length()
    except ValueError:
        return 0


def macs_of(entries: list[dict]) -> set[str]:
    """The chassis MACs of neighbours, as the address tables write them."""
    return {str(n["chassis"]).replace(":", "").lower() for n in entries if n.get("chassis")}


def ask_address(cfg: AppCfg, parent_host: str, lldp: dict, known: dict[str, list[str]]) -> str:
    """The address to ask a neighbour at. A router announces itself on a link with that link's address, which is
    often not the one it answers SNMP on: if the address tables hold one for the same MAC in the network of the
    switch that sees it, that one is taken. known: {MAC as 12 hex digits: addresses}."""
    announced = lldp.get("address") or ""
    mine = known.get(str(lldp.get("chassis") or "").replace(":", "").lower())
    if not mine or _common(announced, parent_host) >= NEAR_BITS:
        return announced
    best = max(mine, key=lambda ip: _common(ip, parent_host))
    if _common(best, parent_host) < NEAR_BITS:
        return announced
    try:
        return probe_address(cfg, {"address": best})
    except ValueError:
        return announced


def names(entries) -> Names:
    """entries: (id, system name, router addresses)."""
    out, owners = Names(), {}
    for sid, name, addresses in entries:
        out[sid] = name or ""
        for address in addresses:
            owners.setdefault(address, set()).add(sid)
    out.owners = owners
    return out


def names_of(rows: dict) -> Names:
    """From stored poll data: {id: {"snapshot": ...}}."""
    return names((sid, (((r.get("snapshot") or {}).get("sys")) or {}).get("name"), router_addresses(r.get("snapshot")))
                 for sid, r in rows.items())


def known_switch(cfg: AppCfg, own_id: str, lldp: dict[str, str],
                 sys_names: dict[str, str]) -> str | None:
    """Id of the configured device this neighbour is: by its polled address, by an address only one router
    has (shared ones, as with VRRP, say nothing), else by a unique name."""
    address, name = lldp.get("address"), (lldp.get("sys_name") or "").casefold()
    for sw in cfg.all_switches():
        if sw.id != own_id and address and sw.host == address:
            return sw.id
    owners = getattr(sys_names, "owners", {})
    for key in ((lldp.get("chassis") or "").lower(), address):
        mine = owners.get(key) if key else None
        if mine and len(mine) == 1:
            found = next(iter(mine))
            if found != own_id and cfg.switch(found):
                return found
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
    if not any(ip in ipaddress.ip_network(n, strict=False) for n in cfg.allowed_networks()):
        raise ValueError(f"{address} is not inside discovery.networks")
    return address


def target(parent: SwitchCfg, address: str) -> SwitchCfg:
    """Probe with the parent's SNMP settings, short timeout."""
    return replace(parent, id=f"discover-{slug(address)}", name=address, host=address,
                   snmp=replace(parent.snmp, timeout=min(parent.snmp.timeout, 3.0), retries=1),
                   model=None, fiber_ports=None)

