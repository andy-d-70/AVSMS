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
PORT_NAME = re.compile(r"^(\d{1,3}/){0,3}\d{1,4}$|^(lag|ch|vlan) ?\d{1,4}$", re.I)
MAX_VALUES, MAX_LISTED = 6, 8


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


def column_report(table: dict[str, Any]) -> list[str]:
    """Integer columns (index ends in the port number) in which a few values differ."""
    columns: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for index, value in table.items():
        column, _, port = index.rpartition(".")
        if column and port.isdigit() and isinstance(value, int):
            columns[column][value].append(int(port))
    lines = ["STP (vendor table): columns in which ports differ"]
    for column, values in columns.items():
        if 1 < len(values) <= MAX_VALUES:
            parts = [f"{v}: ports {sorted(p)}" if len(p) <= MAX_LISTED else f"{v}: {len(p)} ports"
                     for v, p in sorted(values.items())]
            lines.append(f"  column {column}  ->  " + " | ".join(parts))
    return lines if len(lines) > 1 else ["STP (vendor table): nothing answered, or all ports are alike"]


async def diagnose(sw: SwitchCfg) -> list[str]:
    try:
        s = snmp.Session(sw)
        await s.open()
        await s.get([snmp.SYS_DESCR])                     # fails early with a clear message
        if_names = await s.walk(snmp.IF_NAME)
        local_ids = await s.walk(LLDP_LOC_PORT_ID)
        remote = await s.walk(snmp.LLDP_REM_PORT_ID_SUBTYPE)
        stp = await s.walk(NETGEAR_STP)
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(snmp.explain(exc)) from None
    return lldp_report(if_names, local_ids, remote) + [""] + column_report(stp)
