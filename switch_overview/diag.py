"""`diag SWITCH_ID`: read-only facts about a switch that the app does not understand yet.

Prints port numbers, interface names like "0/11" and small integers only - no
addresses, names or MACs, so the output can be passed on.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from . import snmp
from .config import SwitchCfg

LLDP_LOC_PORT_ID = "1.0.8802.1.1.2.1.3.7.1.3"          # lldpLocPortId.{lldpLocPortNum}
NETGEAR_STP = "1.3.6.1.4.1.4526.10.1.2.15"             # vendor spanning tree tables; meaning UNVERIFIED
STD_STP = "1.3.6.1.2.1.17.2"                           # BRIDGE-MIB spanning tree: scalars, dot1dStpPortTable (15), RSTP extension (19)
NETGEAR_PRIVATE = "1.3.6.1.4.1.4526.10"                # the whole NETGEAR switching MIB: for the tree overview only
IGMP_MIB = "1.3.6.1.2.1.85"                            # IGMP-STD-MIB: igmpInterfaceTable (querier, version, timers)
PORT_NAME = re.compile(r"^(\d{1,3}/){0,3}\d{1,4}$|^(lag|ch|vlan) ?\d{1,4}$", re.I)
MAX_VALUES, MAX_LISTED = 6, 8
TREE_ROWS, TREE_LINES, TREE_DEPTH = 40000, 250, 3


def _name(value: Any) -> str:
    s = snmp.text(value)
    return s if PORT_NAME.match(s) else "(other text)" if s else "-"


def lldp_report(if_names: dict[str, Any], local_ids: dict[str, Any], remote: dict[str, Any]) -> list[str]:
    """remote: any lldpRem column, indexed {timeMark}.{localPortNum}.{index}."""
    count: dict[str, int] = defaultdict(int)
    for index in remote:
        parts = index.split(".")
        if len(parts) >= 3:
            count[parts[1]] += 1
    lines = ["LLDP: local port number -> neighbours seen, the switch's own name for it, interface of that number"]
    for number in sorted(count, key=int):
        own, interface = _name(local_ids.get(number)), _name(if_names.get(number))
        warn = "" if own == interface else "   <- DIFFERENT"
        lines.append(f"  {number:>4}: {count[number]} neighbour(s), LLDP port '{own}', interface '{interface}'{warn}")
    return lines if count else ["LLDP: no neighbours"]


def column_report(table: dict[str, Any], title: str = "STP (vendor table)") -> list[str]:
    """Integer columns (index ends in the port number) in which a few values differ."""
    columns: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for index, value in table.items():
        column, _, port = index.rpartition(".")
        if column and port.isdigit() and isinstance(value, int):
            columns[column][value].append(int(port))
    lines = [f"{title}: columns in which ports differ"]
    for column, values in columns.items():
        if 1 < len(values) <= MAX_VALUES:
            parts = [f"{v}: ports {sorted(p)}" if len(p) <= MAX_LISTED else f"{v}: {len(p)} ports"
                     for v, p in sorted(values.items())]
            lines.append(f"  column {column}  ->  " + " | ".join(parts))
    return lines if len(lines) > 1 else [f"{title}: nothing answered, or all ports are alike"]


def scalar_report(table: dict[str, Any], title: str) -> list[str]:
    """Whole-number scalars of a table ("7.0" = 3), which say how the switch is set (priority, cost, root port ...)."""
    found = sorted(((int(i.split(".")[0]), v) for i, v in table.items()
                    if re.fullmatch(r"\d{1,3}\.0", i) and isinstance(v, int) and not isinstance(v, bool)))
    return [f"{title}: scalars " + (", ".join(f"{n}={v}" for n, v in found) if found else "none answered")]


def standard_report(std: dict[str, Any], igmp: dict[str, Any]) -> list[str]:
    """The standard bridge spanning tree tables and the IGMP table: only whole numbers are printed."""
    return (scalar_report(std, "STP (standard BRIDGE-MIB)") + column_report(std, "STP (standard BRIDGE-MIB)")
            + [""] + [f"IGMP (standard IGMP-STD-MIB): {len(igmp)} value(s) read"] + column_report(igmp, "IGMP (standard)"))


def tree_report(table: dict[str, Any], depth: int = TREE_DEPTH) -> list[str]:
    """Where a MIB has data: per branch (the first numbers of the index) how many values, in how many columns, of which
    kinds. Counts only: no value, address or name is printed. Finds tables whose place is not known (IGMP snooping ...)."""
    branches: dict[str, dict[str, Any]] = defaultdict(lambda: {"n": 0, "cols": set(), "kinds": defaultdict(int)})
    for index, value in table.items():
        parts = index.split(".")
        b = branches[".".join(parts[:depth])]
        b["n"] += 1
        b["cols"].add(".".join(parts[:depth + 1]))
        b["kinds"]["number" if isinstance(value, int) and not isinstance(value, bool) else "text" if isinstance(value, str) else "other"] += 1
    if not branches:
        return ["NETGEAR private tree: nothing answered"]
    lines = [f"NETGEAR private tree {NETGEAR_PRIVATE}: branch -> values, columns, kinds"
             + ("   (the walk stopped at the limit)" if len(table) >= TREE_ROWS else "")]
    key = lambda k: [int(x) if x.isdigit() else 0 for x in k.split(".")]      # noqa: E731
    for name in sorted(branches, key=key)[:TREE_LINES]:
        b = branches[name]
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(b["kinds"].items()))
        lines.append(f"  {name:<14} {b['n']:>6} values  {len(b['cols']):>3} columns  ({kinds})")
    if len(branches) > TREE_LINES:
        lines.append(f"  ... {len(branches) - TREE_LINES} more branches")
    return lines


async def diagnose(sw: SwitchCfg, extended: bool = False, tree: bool = False) -> list[str]:
    try:
        s = snmp.Session(sw)
        await s.open()
        await s.get([snmp.SYS_DESCR])                     # fails early with a clear message
        if_names = await s.walk(snmp.IF_NAME)
        local_ids = await s.walk(LLDP_LOC_PORT_ID)
        remote = await s.walk(snmp.LLDP_REM_PORT_ID_SUBTYPE)
        stp = await s.walk(NETGEAR_STP)
        std = await s.walk(STD_STP) if extended else {}
        igmp = await s.walk(IGMP_MIB) if extended else {}
        private = await s.walk(NETGEAR_PRIVATE, TREE_ROWS) if tree else {}
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(snmp.explain(exc)) from None
    lines = lldp_report(if_names, local_ids, remote) + [""] + column_report(stp)
    lines += [""] + standard_report(std, igmp) if extended else []
    return lines + ([""] + tree_report(private) if tree else [])
