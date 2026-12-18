"""`diag SWITCH_ID`: read-only facts about a switch that the app does not understand yet.

Prints port numbers, interface names like "0/11" and small integers only - no
addresses, names or MACs, so the output can be passed on.
"""
from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from typing import Any

from . import __version__, models, snmp
from .config import SwitchCfg

LLDP_LOC_PORT_ID = "1.0.8802.1.1.2.1.3.7.1.3"          # lldpLocPortId.{lldpLocPortNum}
NETGEAR_STP = "1.3.6.1.4.1.4526.10.1.2.15"             # vendor spanning tree tables; meaning UNVERIFIED
STD_STP = "1.3.6.1.2.1.17.2"                           # BRIDGE-MIB spanning tree: scalars, dot1dStpPortTable (15), RSTP extension (19)
NETGEAR_PRIVATE = "1.3.6.1.4.1.4526.10"                # the whole NETGEAR switching MIB: for the tree overview only
IGMP_MIB = "1.3.6.1.2.1.85"                            # IGMP-STD-MIB: igmpInterfaceTable (querier, version, timers)
PORT_NAME = re.compile(r"^(\d{1,3}/){0,3}\d{1,4}$|^(lag|ch|vlan) ?\d{1,4}$", re.I)
MAX_VALUES, MAX_LISTED = 6, 8
TREE_ROWS, TREE_LINES, TREE_DEPTH = 150000, 250, 3
BRANCH_ROWS = 5000          # a branch with more values than this (address tables, counters) is cut off, the walk goes on after it
COLUMN_ROWS = (20, 400)     # per port tables: a column with this many values; shorter are scalars, longer are address tables
# agentSwitchConfigGroup (NETGEAR fastpathswitching MIB, from the published NETGEAR MIBs): .6 snooping global, .7 per interface
# (index ifIndex.protocol), .8 per VLAN (vlan.protocol), .9 static multicast router ports (ifIndex.vlan.protocol), .20 querier
SNOOPING = [("global", "1.3.6.1.4.1.4526.10.1.2.8.6"), ("per interface", "1.3.6.1.4.1.4526.10.1.2.8.7"), ("per VLAN", "1.3.6.1.4.1.4526.10.1.2.8.8"),
            ("querier", "1.3.6.1.4.1.4526.10.1.2.8.20")]
STATIC_ROUTERS = "1.3.6.1.4.1.4526.10.1.2.8.9"           # one row per interface and VLAN: too many to print, only the enabled are
STATIC_ROUTER_ROWS = 60000
Q_TP_GROUP = "1.3.6.1.2.1.17.7.1.2.3"                  # dot1qTpGroupTable: multicast groups per VLAN, learnt by IGMP snooping
Q_FORWARD_ALL = "1.3.6.1.2.1.17.7.1.2.4"               # dot1qForwardAllTable: ports that get all multicast (router ports)
Q_FORWARD_UNREG = "1.3.6.1.2.1.17.7.1.2.5"             # dot1qForwardUnregisteredTable


SAFE_TEXT = re.compile(r"[^A-Za-z0-9._+-]")


def identity(model_names: dict[str, Any], descr: Any) -> str:
    """One line to tell the dumps apart: the switch model (letters, digits and - + . only, 40 characters at most) and the
    version of this program. Not what the switch calls itself: that can hold a name or an address."""
    model = models.detect_model(*(snmp.text(v) for v in model_names.values()), snmp.text(descr)) or ""
    return f"DUMP OF: model {SAFE_TEXT.sub('', model)[:40] or '?'} | switch-overview {__version__}"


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


def tree_report(table: dict[str, Any], depth: int = TREE_DEPTH, capped: frozenset[str] = frozenset()) -> list[str]:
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
             + ("   (the walk stopped at the limit)" if len(table) >= TREE_ROWS else "")
             + ("   (branches marked * were cut off at %d values)" % BRANCH_ROWS if capped else "")]
    key = lambda k: [int(x) if x.isdigit() else 0 for x in k.split(".")]      # noqa: E731
    single = [n for n, b in branches.items() if b["n"] == 1]          # scalars: one number each, not worth a line
    shown = [n for n in branches if n not in single]
    if single:
        lines.append(f"  ({len(single)} branches with a single value are not listed)")
    for name in sorted(shown, key=key)[:TREE_LINES]:
        b = branches[name]
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(b["kinds"].items()))
        lines.append(f"  {name:<14} {b['n']:>6} values  {len(b['cols']):>3} columns  ({kinds}){' *' if any((name + '.').startswith(c) for c in capped) else ''}")
    if len(shown) > TREE_LINES:
        lines.append(f"  ... {len(shown) - TREE_LINES} more branches")
    return lines


def private_columns_report(table: dict[str, Any]) -> list[str]:
    """Per port columns of the private tree in which a few ports differ from the rest (a setting on one port, for example
    a multicast router port): finds where a setting lives when the configuration shows on which ports it is set.
    """
    columns: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for index, value in table.items():
        column, _, port = index.rpartition(".")
        if column and port.isdigit() and isinstance(value, int) and not isinstance(value, bool):
            columns[column][value].append(int(port))
    lines = ["NETGEAR private tree: per port columns in which only a few ports differ"]
    for column in sorted(columns, key=lambda c: [int(x) if x.isdigit() else 0 for x in c.split(".")]):
        values = columns[column]
        rows = sum(len(p) for p in values.values())
        if COLUMN_ROWS[0] <= rows <= COLUMN_ROWS[1] and 1 < len(values) <= MAX_VALUES and min(len(p) for p in values.values()) <= MAX_LISTED:
            lines.append(f"  column {column}  ->  " + " | ".join(
                f"{v}: ports {sorted(p)}" if len(p) <= MAX_LISTED else f"{v}: {len(p)} ports" for v, p in sorted(values.items())))
    return lines[:150] if len(lines) > 1 else lines + ["  (none)"]


def bitmap_columns_report(table: dict[str, Any]) -> list[str]:
    """Columns whose values are port lists (bytes, first bit = port 1) in which only a few ports are ever set: a list of
    multicast router ports, for example. Prints column, rows and the port numbers with how many rows set each."""
    columns: dict[str, list[bytes]] = defaultdict(list)
    for index, value in table.items():
        if isinstance(value, (bytes, bytearray)) and 1 <= len(value) <= 16:
            columns[index.rpartition(".")[0]].append(bytes(value))
    lines = ["NETGEAR private tree: port list columns (bytes) in which only a few ports are set"]
    for column in sorted(columns, key=lambda c: [int(x) if x.isdigit() else 0 for x in c.split(".")]):
        count: dict[int, int] = defaultdict(int)
        for value in columns[column]:
            for port in bitmap_ports(value, {}):
                count[port] += 1
        if 0 < len(count) <= 8 and len(columns[column]) <= 400:
            lines.append(f"  column {column}  ->  {len(columns[column])} row(s), ports set: " + ", ".join(f"{p} x{n}" for p, n in sorted(count.items())))
    return lines[:100] if len(lines) > 1 else lines + ["  (none)"]


def snooping_report(name: str, table: dict[str, Any]) -> list[str]:
    """One IGMP snooping table of the switch: per column (table.entry.column) how the whole number values are spread over the
    first index number (an interface, or a VLAN), listing those few that differ. Numbers only."""
    columns: dict[str, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
    for index, value in table.items():
        parts = index.split(".")
        if len(parts) >= 3 and isinstance(value, int) and not isinstance(value, bool):
            columns[".".join(parts[:3])][value].add(int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0)
    lines = [f"IGMP snooping, {name}: {len(table)} value(s)"]
    for column in sorted(columns, key=lambda c: [int(x) if x.isdigit() else 0 for x in c.split(".")]):
        groups = sorted(columns[column].items())
        if len(groups) <= MAX_VALUES:
            lines.append(f"  column {column}  ->  " + " | ".join(
                f"{v}: {sorted(n)}" if len(n) <= MAX_LISTED else f"{v}: {len(n)} entries" for v, n in groups))
        else:
            lines.append(f"  column {column}  ->  {len(groups)} different values")
    return lines


def static_router_report(table: dict[str, Any], to_name: dict[int, str] | None = None) -> list[str]:
    """Static multicast router ports (ifIndex.VLAN.protocol, 1 = enabled): only the enabled rows, per port with its VLANs."""
    found: dict[int, set[int]] = defaultdict(set)
    for index, value in table.items():
        parts = index.split(".")
        if len(parts) >= 6 and value == 1 and parts[3].isdigit() and parts[4].isdigit() and parts[5] == "1":
            found[int(parts[3])].add(int(parts[4]))
    lines = [f"IGMP snooping, static router ports: {len(table)} row(s) read, {sum(len(v) for v in found.values())} enabled"]
    for port, vlans in sorted(found.items())[:60]:
        shown = sorted(vlans)
        lines.append(f"  port {(to_name or {}).get(port, port)}: {len(vlans)} VLAN(s): " + ", ".join(str(v) for v in shown[:30]) + (" ..." if len(shown) > 30 else ""))
    return lines


def bitmap_ports(value: Any, to_if: dict[int, int]) -> list[int]:
    """Ports set in a Q-BRIDGE port list (first bit = bridge port 1), as interface numbers where known."""
    if not isinstance(value, (bytes, bytearray)):
        return []
    found = [8 * i + b + 1 for i, byte in enumerate(value) for b in range(8) if byte & (0x80 >> b)]
    return sorted(to_if.get(n, n) for n in found)


def multicast_report(group: dict[str, Any], forward_all: dict[str, Any], unregistered: dict[str, Any], to_if: dict[int, int]) -> list[str]:
    """Multicast groups learnt by IGMP snooping (Q-BRIDGE): how many per VLAN, and how many groups reach each port. Group
    addresses are not printed."""
    per_vlan: dict[int, int] = defaultdict(int)
    per_port: dict[int, int] = defaultdict(int)
    for index, value in group.items():
        parts = index.split(".")
        if len(parts) >= 3 and parts[1] == "2" and parts[2].isdigit():            # entry.column(2 = egress ports).vlan.group
            per_vlan[int(parts[2])] += 1
            for port in bitmap_ports(value, to_if):
                per_port[port] += 1
    lines = [f"Multicast groups (Q-BRIDGE dot1qTpGroupTable): {sum(per_vlan.values())} group(s) in {len(per_vlan)} VLAN(s)"]
    if per_vlan:
        lines.append("  per VLAN: " + ", ".join(f"{v}: {n}" for v, n in sorted(per_vlan.items())[:40]))
        lines.append("  groups reaching each port: " + ", ".join(f"{p}: {n}" for p, n in sorted(per_port.items())[:80]))
    for title, table in (("Forward-all (router) ports", forward_all), ("Forward-unregistered ports", unregistered)):
        seen: dict[str, list[str]] = defaultdict(list)
        for index, value in table.items():
            parts = index.split(".")
            if len(parts) >= 3 and parts[-1].isdigit():
                ports = bitmap_ports(value, to_if)
                if ports:
                    seen[parts[1] if len(parts) > 2 else "?"].append(f"VLAN {parts[-1]}: {ports[:20]}{' ...' if len(ports) > 20 else ''}")
        lines.append(f"{title}: " + ("; ".join(f"[column {c}] " + " ".join(v[:10]) for c, v in sorted(seen.items())) if seen else "none"))
    return lines


async def enterprise_branches(s: "snmp.Session", root: str = "1.3.6.1.4.1.4526") -> list[str]:
    """Which branches exist directly under the NETGEAR enterprise number (other MIBs than 4526.10 may hold IGMP)."""
    found: list[str] = []
    cursor = root
    while len(found) < 40:
        nxt = await s.after(cursor)
        if not nxt or not nxt.startswith(root + "."):
            break
        branch = nxt[len(root) + 1:].split(".")[0]
        found.append(branch)
        cursor = f"{root}.{branch}.4294967295"
    return ["NETGEAR enterprise 4526: branches present: " + (", ".join(found) if found else "none")]


async def walk_branches(s: "snmp.Session", root: str, depth: int = TREE_DEPTH) -> tuple[dict[str, Any], frozenset[str]]:
    """The whole MIB under root, branch by branch (the first `depth` numbers): a branch with more than BRANCH_ROWS values
    is cut off and the walk goes on after it. -> ({index: value}, branches that were cut off)"""
    out: dict[str, Any] = {}
    capped: set[str] = set()
    cursor = root
    while len(out) < TREE_ROWS:
        nxt = await s.after(cursor)
        if not nxt or not nxt.startswith(root + "."):
            break
        branch = ".".join(nxt[len(root) + 1:].split(".")[:depth])
        found = await s.walk(f"{root}.{branch}", BRANCH_ROWS)
        out.update({f"{branch}.{k}": v for k, v in found.items()})
        if len(found) >= BRANCH_ROWS:
            capped.add(branch + ".")
        cursor = f"{root}.{branch}.4294967295"
    return out, frozenset(capped)


async def diagnose(sw: SwitchCfg, extended: bool = False, tree: bool = False) -> list[str]:
    try:
        s = snmp.Session(sw)
        await s.open()
        descr = (await s.get([snmp.SYS_DESCR])).get(snmp.SYS_DESCR)       # fails early with a clear message
        model_names = await s.walk(snmp.ENT_MODEL)
        if_names = await s.walk(snmp.IF_NAME)
        local_ids = await s.walk(LLDP_LOC_PORT_ID)
        remote = await s.walk(snmp.LLDP_REM_PORT_ID_SUBTYPE)
        stp = await s.walk(NETGEAR_STP)
        std = await s.walk(STD_STP) if extended else {}
        igmp = await s.walk(IGMP_MIB) if extended else {}
        private, capped = await walk_branches(s, NETGEAR_PRIVATE) if tree else ({}, frozenset())
        enterprise = await enterprise_branches(s) if tree else []
        snooping = [snooping_report(n, t) for n, t in zip((n for n, _ in SNOOPING), await asyncio.gather(
            *[s.walk(o, 5000) for _, o in SNOOPING]))] if extended else []
        routers = await s.walk(STATIC_ROUTERS, STATIC_ROUTER_ROWS) if extended else {}
        group, forward_all, unreg, base = ({}, {}, {}, {})
        if extended:
            group, forward_all, unreg, base = await asyncio.gather(
                *[s.walk(o) for o in (Q_TP_GROUP, Q_FORWARD_ALL, Q_FORWARD_UNREG, snmp.BASEPORT_IFINDEX)])
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(snmp.explain(exc)) from None
    lines = [identity(model_names, descr), ""] + lldp_report(if_names, local_ids, remote) + [""] + column_report(stp)
    if extended:
        for block in snooping:
            lines += [""] + block
        lines += [""] + static_router_report(routers, {int(k): _name(v) for k, v in if_names.items() if k.isdigit()})
        lines += [""] + standard_report(std, igmp) + [""] + multicast_report(
            group, forward_all, unreg, {int(k): v for k, v in base.items() if k.isdigit() and isinstance(v, int)})
    if tree:
        lines += [""] + enterprise + [""] + tree_report(private, capped=capped) + [""] + private_columns_report(private) + [""] + bitmap_columns_report(private)
    return lines
