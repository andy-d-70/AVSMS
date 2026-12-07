"""Which sites a user may see. Admins see everything; everybody else only the sites an
administrator selected for them - none until then.

Enforced here, on the server, for everything that carries site data. A permitted
switch also reports its LLDP neighbors; whatever points to a switch the user may not see
is removed. user["sites"]: None = all, else a set of site ids.
"""
from __future__ import annotations

import copy
from typing import Any

from . import neighbors
from .config import AppCfg, SwitchCfg


def view(cfg: AppCfg, user: dict[str, Any]) -> AppCfg:
    """The configuration as this user may see it."""
    allowed = user["sites"]
    if allowed is None:
        return cfg
    seen = copy.copy(cfg)
    seen.sites = [s for s in cfg.sites if s.id in allowed]
    seen._by_id = {sw.id: sw for s in seen.sites for sw in s.switches}
    return seen


def sys_names(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {sid: (((r.get("snapshot") or {}).get("sys") or {}).get("name") or "") for sid, r in rows.items()}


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
