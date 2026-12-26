"""The few values a check before a change needs, read now: admin state, link aggregation and LLDP neighbours of the named
ports, on top of what the last poll stored. A whole poll takes a switch many seconds; this is a handful of requests."""
from __future__ import annotations

import asyncio
from typing import Any

from . import config, snmp, writes


async def patch(state: dict[str, Any], switch_id: str, changes: dict[int, dict[str, Any]]) -> None:
    """After a write: stored at once, so that nobody waits. A running poll may have read the old value and would store it
    over the new one: then it is stored once more when that poll is done."""
    lock = state["poller"].locks.setdefault(switch_id, asyncio.Lock())

    async def again() -> None:
        async with lock:
            await asyncio.to_thread(state["store"].ports_patch, switch_id, changes)

    busy = lock.locked()
    await asyncio.to_thread(state["store"].ports_patch, switch_id, changes)
    if busy:
        state["poller"]._spawn(again())


async def ports(state: dict[str, Any], sw: config.SwitchCfg, numbers: list[int]) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """-> (stored snapshot, {port number: port with the live values}). Raises writes.Refused if the switch does not answer."""
    store = state["store"]
    row = (await store.aget(sw.id)) or {}
    if not (row.get("snapshot") or {}).get("ports") or row.get("error"):       # nothing to build on: read all of it
        if not await state["poller"].poll(sw):
            raise writes.Refused(502, "the switch does not answer")
        row = (await store.aget(sw.id)) or {}
    snap = row.get("snapshot") or {}
    by_number = {p.get("port"): dict(p) for p in snap.get("ports") or []}
    wanted = {by_number[n]["ifindex"]: n for n in numbers if by_number.get(n, {}).get("ifindex")}
    if not wanted:
        return snap, by_number
    try:
        seen = await state["port_ops_io"]["look"](sw, wanted)
    except (ConnectionError, OSError):
        raise writes.Refused(502, "the switch does not answer") from None
    for number in numbers:
        port = by_number.get(number)
        if not port or not port.get("ifindex"):
            continue
        now = seen.get(port["ifindex"])
        if not now:
            raise writes.Refused(502, f"the switch did not answer for port {number}")
        port.pop("lag", None)
        before = port.get("oper")
        port.update(now)
        snmp.link_changed(port, before)
        snmp.settle(port)
    return snap, by_number
