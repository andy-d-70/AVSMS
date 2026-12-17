"""Where is a device? Client devices seen in the switches' MAC address tables, with the
IP address from ARP tables, the name from reverse DNS and the vendor from the MAC address.

These are data about people's devices: they are kept `client_search_days` (0 = not
collected at all), shown only to users who see the switch the device is on, and never
sent to outside services (names are asked from your own DNS server). The vendor comes from the local IEEE list (Debian package ieee-data).

Gateways that are not switches of the overview can be listed as "address sources": only
their ARP table is read. SNMP credentials go there, so: administrators only, and only
inside the discovery networks.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import access, inventory, neighbors, snmp
from .config import AppCfg

log = logging.getLogger("switch_overview.clients")

OUI_FILES = ("/usr/share/ieee-data/oui.txt", "/var/lib/ieee-data/oui.txt")
MAX_SOURCES = 8
SOURCE_TIMEOUT_S = 40
LOOKUPS = 20               # DNS names asked per round
TICK_S = 60
_OUI_LINE = re.compile(r"^([0-9A-F]{6})\s+\(base 16\)\s+(.+?)\s*$")


@lru_cache(maxsize=1)
def _vendors() -> dict[str, str]:
    for name in OUI_FILES:
        try:
            with Path(name).open(encoding="utf-8", errors="replace") as f:
                return {m[1].lower(): m[2][:80] for m in map(_OUI_LINE.match, f) if m}
        except OSError:
            continue
    return {}


def vendor(mac: str) -> str:
    """mac: 12 hex digits."""
    if int(mac[:2], 16) & 2:
        return "private (random) address"
    return _vendors().get(mac[:6], "")


def colons(mac: str) -> str:
    return ":".join(mac[i:i + 2] for i in range(0, 12, 2))


def locate(sightings: list[tuple], uplinks: set[tuple[str, int]], window: float) -> tuple:
    """The sighting that says where the device is: recent, not on a link between switches,
    and on the port with the fewest other addresses. (switch, port, vlan, peers, seen)"""
    newest = max(s[4] for s in sightings)
    recent = [s for s in sightings if s[4] >= newest - window]
    return min(recent, key=lambda s: ((s[0], s[1]) in uplinks, s[3], -s[4]))


NEIGHBOUR_SPAN = 0x1000     # a switch's port and management addresses lie close to its base address


def own_mac(text: Any) -> int | None:
    """An LLDP chassis or port ID that is a MAC address, as a number."""
    digits = re.sub(r"[:.-]", "", text) if isinstance(text, str) else ""
    return int(digits, 16) if len(digits) == 12 and re.fullmatch(r"[0-9a-fA-F]{12}", digits) else None


def is_neighbour(mac: str, own: list[int]) -> bool:
    """Is this MAC address one of the neighbouring switch itself (same maker, close to what it announced)?"""
    value = int(mac, 16)
    return any(value >> 24 == m >> 24 and abs(value - m) <= NEIGHBOUR_SPAN for m in own)


def index(cfg: AppCfg, seen: AppCfg, rows: dict[str, dict[str, Any]], sightings: dict[str, list[tuple]],
          addresses: dict[str, list[tuple[str, str]]]) -> list[dict[str, Any]]:
    """Search entries for the devices that are on a switch this user sees."""
    sys_names = neighbors.names_of(rows)
    uplinks, named, theirs = set(), {}, {}
    for sw in cfg.all_switches():
        for port in ((rows.get(sw.id) or {}).get("snapshot") or {}).get("ports") or []:
            found = neighbors.of(port)
            if any(neighbors.known_switch(cfg, sw.id, n, sys_names) for n in found):
                uplinks.add((sw.id, port.get("port")))
                theirs[(sw.id, port.get("port"))] = [m for n in found for m in (own_mac(n.get("chassis")), own_mac(n.get("port_id"))) if m]
            elif len(found) == 1:
                named[(sw.id, port.get("port"))] = found[0].get("sys_name") or ""
    switch_hosts = {sw.host for sw in cfg.all_switches()}
    window = 2.5 * cfg.poll_interval_s
    items = []
    for mac, found in sightings.items():
        found = [s for s in found if cfg.switch(s[0])]
        if not found:
            continue
        switch_id, port, vlan, peers, when = locate(found, uplinks, window)
        sw = seen.switch(switch_id)
        ips = addresses.get(mac, [])
        if not sw or sw.id in cfg.disabled or any(ip in switch_hosts for ip, _ in ips):
            continue                    # not theirs to see, old news of a disabled switch, or a switch itself
        rules = access.port_rules(seen, switch_id)
        if rules is not None:           # a port restriction: only devices on a port and VLAN of theirs
            there = next((p for p in ((rows.get(switch_id) or {}).get("snapshot") or {}).get("ports") or []
                          if p.get("port") == port), None)
            kind, allowed = access.port_kind(cfg, switch_id, there or {"port": port}, rules, sys_names)
            if kind not in ("own", "uplink") or (allowed is not None and vlan not in allowed):
                continue
        dns = next((ptr for _, ptr in ips if ptr), "")
        lldp = named.get((switch_id, port), "") if peers == 1 else ""
        if (switch_id, port) in theirs and is_neighbour(mac, theirs[(switch_id, port)]):
            continue                    # a MAC address of the neighbouring switch itself, not a device
        maker = vendor(mac)
        items.append({"switch": sw.id, "switch_name": sw.name, "site": seen.site(sw.site_id).name, "port": port,
                      "name": dns or lldp or (ips[0][0] if ips else "") or colons(mac), "mac": mac,
                      "words": [w for w in (*(ip for ip, _ in ips), colons(mac), maker, lldp, dns) if w],
                      "ips": [ip for ip, _ in ips][:4], "vendor": maker, "dns": dns, "lldp": lldp,
                      "vlan": vlan if access.vlan_ok(seen, vlan) else None, "seen": when, "uplink": (switch_id, port) in uplinks})
    return items


def present(cfg: AppCfg, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only the devices a switch still showed in its last polls: unplugged ones stay in the device search
    (kept client_search_days) but not in the lists of ports, the VLAN trace and the makers."""
    limit = time.time() - 2.5 * cfg.poll_interval_s
    return [i for i in items if (i.get("seen") or 0) >= limit]


_raw_cache: dict = {"store": None, "gen": -1, "sightings": {}, "addresses": {}, "rows": {}, "at": 0.0, "cost": 0.0}
_raw_lock = threading.Lock()
RAW_STALE_FACTOR, RAW_STALE_MAX_S = 20, 30.0


def _raw(store) -> tuple:
    """Cached (sightings, addresses, snapshot rows). Rebuilt after a new successful poll, but not more often than the
    rebuild is worth: with many switches a poll comes every second, and every one would make the next search rebuild
    everything. The data may be as old as 20 times the time a rebuild takes (at most 30 s): a few hundredths of a
    second with a few switches, so nothing changes there; about ten seconds when a rebuild takes half a second."""
    gen, now = store.generation(), time.monotonic()
    with _raw_lock:
        same = _raw_cache["store"] is store
        if same and (_raw_cache["gen"] == gen or now - _raw_cache["at"] < min(RAW_STALE_MAX_S, RAW_STALE_FACTOR * _raw_cache["cost"])):
            return _raw_cache["sightings"], _raw_cache["addresses"], _raw_cache["rows"]
    begun = time.monotonic()
    sightings, addresses = store.clients_all()
    rows = store.snapshots_all()
    with _raw_lock:
        _raw_cache.update({"store": store, "gen": gen, "sightings": sightings, "addresses": addresses, "rows": rows,
                           "at": time.monotonic(), "cost": time.monotonic() - begun})
    return sightings, addresses, rows


def items_for(store, cfg: AppCfg, seen: AppCfg) -> list[dict[str, Any]]:
    """The client devices this user may see that are still plugged in. Blocking."""
    if not cfg.client_search_days:
        return []
    sightings, addresses, rows = _raw(store)
    if not dns_enabled(store):
        addresses = unnamed(addresses)
    return present(cfg, index(cfg, seen, rows, sightings, addresses))


def items_for_all(store, cfg: AppCfg, seen: AppCfg) -> list[dict[str, Any]]:
    """All client devices within client_search_days (not filtered to only currently-plugged-in).
    Used to show bare MACs on ports where the device was recently seen but is no longer present."""
    if not cfg.client_search_days:
        return []
    sightings, addresses, rows = _raw(store)
    if not dns_enabled(store):
        addresses = unnamed(addresses)
    return index(cfg, seen, rows, sightings, addresses)


def by_port(items: list[dict[str, Any]]) -> dict[tuple[str, int], list[dict[str, Any]]]:
    """Devices that are connected to a port (not merely learned over a link to another switch)."""
    found: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for item in items:
        if not item["uplink"]:
            found.setdefault((item["switch"], item["port"]), []).append(item)
    return found


class Source(BaseModel):
    host: str = Field(max_length=64)
    snmp_from: str = Field(inventory.DEFAULTS, max_length=255)

    model_config = {"extra": "forbid"}


class Host(BaseModel):
    host: str = Field(max_length=64)

    model_config = {"extra": "forbid"}


def dns_enabled(store) -> bool:
    """Administrators can switch the DNS names of client devices off (General options)."""
    return store.settings_get().get("opt_client_dns") != "off"


def unnamed(addresses: dict[str, list[tuple[str, str]]]) -> dict[str, list[tuple[str, str]]]:
    return {mac: [(ip, "") for ip, _ in found] for mac, found in addresses.items()}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin, reverse) -> None:
    task: list[asyncio.Task] = []

    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators set address sources")
        return user

    def keep_s() -> float:
        return cfg.client_search_days * 86400

    async def listing() -> dict[str, Any]:
        sources = await asyncio.to_thread(state["store"].arp_sources)
        return {"days": cfg.client_search_days, "vendors": bool(await asyncio.to_thread(_vendors)),
                "sources": [{k: s[k] for k in ("host", "last", "entries", "error")} for s in sources]}

    async def read(source: dict[str, Any]) -> None:
        store, host = state["store"], source["host"]
        try:
            template = inventory.template(cfg, source["snmp_from"])
            if not template:
                raise ValueError("its SNMP settings are gone")
            neighbors.probe_address(cfg, {"address": host})
            pairs = await asyncio.wait_for(state["arp"](neighbors.target(template, host)), SOURCE_TIMEOUT_S)
        except Exception as exc:
            await asyncio.to_thread(store.arp_source_done, host, time.time(), 0, str(exc)[:200] or "timeout")
            return
        await asyncio.to_thread(store.addresses_save, pairs, time.time())
        await asyncio.to_thread(store.arp_source_done, host, time.time(), len(pairs), None)

    async def round_() -> None:
        store = state["store"]
        for source in await asyncio.to_thread(store.arp_sources):
            if time.time() - (source["last"] or 0) >= cfg.poll_interval_s:
                await read(source)
        if await asyncio.to_thread(dns_enabled, store):
            for ip in await asyncio.to_thread(store.addresses_unnamed, LOOKUPS):
                await asyncio.to_thread(store.address_named, ip, snmp.text(await reverse(ip)))
        await asyncio.to_thread(store.clients_expire, time.time() - keep_s())

    async def loop() -> None:
        while True:
            try:
                await round_()
            except Exception:
                log.exception("device search: housekeeping failed")
            await asyncio.sleep(TICK_S)

    async def start() -> None:
        if cfg.client_search_days:
            task[:] = [asyncio.create_task(loop())]
        else:                                              # switched off: nothing is kept
            await asyncio.to_thread(state["store"].clients_expire, time.time() + 1)

    async def stop() -> None:
        for t in task:
            t.cancel()
        await asyncio.gather(*task, return_exceptions=True)

    state["clients_start"], state["clients_stop"] = start, stop

    @app.get("/api/arp-sources")
    async def sources(user=Depends(administrator)):
        return await listing()

    @app.post("/api/arp-sources", dependencies=[Depends(same_origin)])
    async def add(body: Source, user=Depends(administrator)):
        if not cfg.client_search_days:
            raise HTTPException(422, "the device search is switched off (client_search_days: 0)")
        host = body.host.strip()
        try:
            neighbors.probe_address(cfg, {"address": host})
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if not inventory.template(cfg, body.snmp_from):
            raise HTTPException(422, "unknown SNMP settings")
        store = state["store"]
        existing = await asyncio.to_thread(store.arp_sources)
        if len(existing) >= MAX_SOURCES and host not in {s["host"] for s in existing}:
            raise HTTPException(409, f"at most {MAX_SOURCES} address sources")
        await asyncio.to_thread(store.arp_source_set, host, body.snmp_from)
        log.warning("user %s added address source %s", user["username"], host)
        await read({"host": host, "snmp_from": body.snmp_from})
        return await listing()

    @app.post("/api/arp-sources/remove", dependencies=[Depends(same_origin)])
    async def remove(body: Host, user=Depends(administrator)):
        await asyncio.to_thread(state["store"].arp_source_delete, body.host)
        log.warning("user %s removed address source %s", user["username"], body.host)
        return await listing()
