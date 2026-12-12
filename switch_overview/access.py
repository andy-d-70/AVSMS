"""Which sites a user may see. Admins see everything; everybody else only the sites an
administrator selected for them - none until then.

Enforced here, on the server, for everything that carries site data. A permitted
switch also reports its LLDP neighbors; whatever points to a switch the user may not see
is removed. user["sites"]: None = all, else a set of site ids.
"""
from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any

from . import neighbors, vlanrules
from .config import AppCfg, SwitchCfg


def view(cfg: AppCfg, user: dict[str, Any]) -> AppCfg:
    """The configuration as this user may see it."""
    allowed = user["sites"]
    if allowed is None:
        return cfg
    tagged = user.get("tag_switches") or set()      # switches seen through a tag of their own
    seen = copy.copy(cfg)

    def keep(s):
        if s.id in allowed:
            return replace(s, switches=[replace(sw, also=tuple(a for a in sw.also if a in allowed)) for sw in s.switches])
        only = [replace(sw, also=tuple(a for a in sw.also if a in allowed)) for sw in s.switches if sw.id in tagged]
        return replace(s, switches=only) if only else None

    seen._vlans = user.get("vlans")         # None = every VLAN, else a frozenset (see vlanrules)
    seen._ports = user.get("ports") or {}   # port restrictions per switch (see portlimits)
    seen.sites = [s for s in map(keep, cfg.sites) if s]
    # A switch of a hidden site that is also shown in a visible one appears there, and its home
    # is not told. Not for actions ("home_only"): managing follows the home site alone.
    if not user.get("home_only"):
        by_id = {s.id: s for s in seen.sites}
        for site in cfg.sites:
            for sw in [] if site.id in allowed else site.switches:
                shown = [a for a in sw.also if a in by_id]
                if shown and sw.id not in tagged:
                    by_id[shown[0]].switches.append(replace(sw, site_id=shown[0], also=tuple(shown[1:])))
    seen._by_id = {sw.id: sw for s in seen.sites for sw in s.switches}
    return seen


def vlan_ok(seen: AppCfg, vid: int | None) -> bool:
    """May this user see this VLAN? (No VLAN at all is fine.)"""
    limit = getattr(seen, "_vlans", None)
    return limit is None or vid is None or vid in limit


def vlans_of(seen: AppCfg) -> frozenset[int] | None:
    return getattr(seen, "_vlans", None)


# --- port restrictions (portlimits.py) ----------------------------------------------
def port_rules(seen: AppCfg, switch_id: str) -> dict[int, frozenset[int] | None] | None:
    """{port: usable VLANs} of a restricted switch; None: this user sees all its ports."""
    return getattr(seen, "_ports", {}).get(switch_id)


def _usable(rules: dict[int, frozenset[int] | None]) -> frozenset[int] | None:
    """The VLANs of all restricted ports together (None = all)."""
    if any(v is None for v in rules.values()):
        return None
    return frozenset().union(*rules.values())


def port_kind(cfg: AppCfg, switch_id: str, port: dict[str, Any], rules: dict[int, frozenset[int] | None],
              names: dict[str, str]) -> tuple[str, frozenset[int] | None]:
    """What a port of a restricted switch is to this user, and the VLANs they see on it:
    uplink (a link to another switch: may be read, never changed), own, others (theirs by
    number, but in use with a VLAN that is not), outside."""
    if any(neighbors.known_switch(cfg, switch_id, n, names) for n in neighbors.of(port)):
        return "uplink", _usable(rules)
    number = port.get("port")
    if number not in rules:
        return "outside", frozenset()
    allowed = rules[number]
    if allowed is None:
        return "own", None
    used = set(port.get("untagged") or []) | set(port.get("tagged") or [])
    if port.get("oper") != "up" and not port.get("tagged"):
        used -= {1}                             # an idle port in the default VLAN is free
    return ("others", frozenset()) if used - allowed else ("own", allowed)


def restrict(cfg: AppCfg, seen: AppCfg, switch_id: str, snapshot: dict[str, Any] | None,
             names: dict[str, str]) -> None:
    """Applies, in place, the user's port restriction of one switch. Ports that are not theirs
    keep their number and shape for the front panel, and nothing else."""
    rules = port_rules(seen, switch_id)
    if rules is None or not snapshot:
        return
    ports = snapshot.get("ports") or []
    for i, port in enumerate(ports):
        kind, allowed = port_kind(cfg, switch_id, port, rules, names)
        if kind in ("own", "uplink"):
            if allowed is not None:
                vlanrules.limit_snapshot({"ports": [port]}, allowed)
            port["access"] = kind
            continue
        ports[i] = {**{k: port.get(k) for k in ("port", "ifindex", "name", "media")},
                    "admin": port.get("admin") if kind == "others" else "up",
                    "oper": port.get("oper") if kind == "others" else "unknown",
                    "speed": 0, "alias": "", "pvid": None, "untagged": [], "tagged": [], "poe": None,
                    "neighbors": [], "access": kind}
    every = _usable(rules)
    if every is not None:
        snapshot["vlans"] = {k: v for k, v in (snapshot.get("vlans") or {}).items() if k.isdigit() and int(k) in every}


def port_changes(seen: AppCfg, switch_id: str, snapshot: dict[str, Any] | None,
                 changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The change history of a restricted switch: its own and uplink ports, and their VLANs.
    'snapshot' is the one restrict() has already been applied to."""
    rules = port_rules(seen, switch_id)
    if rules is None:
        return changes
    mine = {p.get("port") for p in (snapshot or {}).get("ports") or [] if p.get("access") in ("own", "uplink")}
    kept = [c for c in changes if c.get("port") is None or c["port"] in mine]
    every = _usable(rules)
    return kept if every is None else vlanrules.limit_changes(kept, every)


def link_vlans(seen: AppCfg, a: str, b: str) -> frozenset[int] | None:
    """The VLANs a link between two switches may be compared by: what a restriction hides on one
    end must not show up as a difference seen from the other."""
    found = None
    for switch_id in (a, b):
        rules = port_rules(seen, switch_id)
        mine = None if rules is None else _usable(rules)
        if mine is not None:
            found = mine if found is None else found & mine
    return found


def sys_names(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    return neighbors.names_of(rows)


def hides(cfg: AppCfg, seen: AppCfg, own_id: str, lldp: dict[str, str], names: dict[str, str]) -> bool:
    """Does this neighbor claim point to a switch the user may not see?"""
    other = neighbors.known_switch(cfg, own_id, lldp, names)
    if other:
        return seen.switch(other) is None
    # not clearly one switch: hide whatever names a hidden one
    hidden: list[SwitchCfg] = [sw for sw in cfg.all_switches() if seen.switch(sw.id) is None]
    claimed = (lldp.get("sys_name") or "").casefold()
    known = {n.casefold() for sw in hidden for n in (sw.name, sw.host, names.get(sw.id) or "") if n}
    return claimed in known or lldp.get("address") in {sw.host for sw in hidden}


def scrub(cfg: AppCfg, seen: AppCfg, switch_id: str, snapshot: dict[str, Any] | None,
          names: dict[str, str]) -> None:
    """Removes, in place, the neighbors of one switch that the user may not see."""
    if seen is cfg:
        return
    restrict(cfg, seen, switch_id, snapshot, names)        # before neighbours are taken out
    if vlans_of(seen) is not None:
        vlanrules.limit_snapshot(snapshot, vlans_of(seen))
        if snapshot and snapshot.get("kind") == "router":
            snapshot["interfaces"] = []          # names and comments would tell of other VLANs
    for port in (snapshot or {}).get("ports") or []:
        found = neighbors.of(port)
        port.pop("lldp", None)
        port["neighbors"] = [n for n in found if not hides(cfg, seen, switch_id, n, names)]


def rows_for(cfg: AppCfg, seen: AppCfg, rows: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Stored poll data of the visible switches only, scrubbed."""
    if seen is cfg:
        return rows
    names = sys_names(rows)
    kept = {sid: row for sid, row in rows.items() if seen.switch(sid)}
    for sid, row in kept.items():
        scrub(cfg, seen, sid, row.get("snapshot"), names)
    return kept
