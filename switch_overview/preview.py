"""Devices that are not (yet) part of the overview: looking at one without adding it, and
discovery over many switches or from a device that is not added.

Such a device is read with the SNMP settings that reached it; the answer stays in memory
only, a short while for its page and longer so that discovery can go on from it. Nothing
of it is stored or polled later. Same rules as for discovery: listed entries only,
permitted users, discovery.networks. An address to probe is always one that a switch or
device reported, never one from the browser alone.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from dataclasses import replace
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import access, inventory, neighbors
from .config import AppCfg, slug
from .models import is_router
from .models import is_switch
from .poller import POLL_TIMEOUT_S

log = logging.getLogger("switch_overview.preview")

KEEP_S = 60             # a page shows the same answer this long
AGAIN_S = 5             # "Read again" asks the device at most this often
REMEMBER_S = 1800       # its neighbours stay known for discovery
MAX_KEPT = 100
READERS = 4             # devices read at the same time
PER_REQUEST = 20        # not-added devices read for one list of neighbours
FOUND = "found:"        # prefix of a not-added device among the sources


class Sources(BaseModel):
    site: str = Field("", max_length=255)
    nodes: list[str] = Field(default_factory=list, max_length=200)   # empty: all switches of the scope

    model_config = {"extra": "forbid"}


class Through(BaseModel):
    host: str = Field(max_length=64)
    port: int
    address: str = Field(max_length=64)

    model_config = {"extra": "forbid"}


class Dismiss(BaseModel):
    address: str = Field(max_length=64)
    name: str = Field("", max_length=200)

    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, discoverer, same_origin,
             entry, described, decorate, vlan_colors, vlan_types, probe, visible) -> None:
    kept: dict[str, tuple[float, str, dict | None, str | None]] = {}   # address -> when, settings, data, error
    readers = asyncio.Semaphore(READERS)

    def settings_of(row: dict[str, Any]):
        try:       # SNMP credentials go there: same rules as for a probe
            neighbors.probe_address(cfg, {"address": row["host"]})
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        parent = inventory.template(cfg, row["snmp_from"])
        if not parent:
            raise HTTPException(422, "its SNMP settings are gone; discover it again")
        return parent

    async def read(row: dict[str, Any], user: dict[str, Any], max_age: float, wait: bool = False):
        """-> (when, settings, data, error), from memory if not older than max_age."""
        host, parent = row["host"], settings_of(row)
        found = kept.get(host)
        if found and found[1] == row["snmp_from"] and time.time() - found[0] < max_age:
            return found
        if readers.locked() and not wait:
            raise HTTPException(429, "other devices are being read, try again in a few seconds")
        async with readers:
            log.warning("user %s reads %s (not added)", user["username"], host)
            sw = replace(parent, id=f"look-{slug(host)}", name=row["found_name"] or host, host=host,
                         model=None, fiber_ports=None,
                         kind="router" if is_router(row.get("model"), row.get("descr")) else "switch")
            data = error = None
            try:
                data = await asyncio.wait_for(state["poller"].poll_fn(sw), POLL_TIMEOUT_S)
                data.pop("seen", None)          # nothing is kept of a device that is not added
                data.pop("table_ms", None)
            except Exception as exc:  # unreachable, timeout, bad community ...
                error = str(exc) or exc.__class__.__name__
            now = time.time()
            kept.pop(host, None)
            for old in [h for h, v in kept.items() if now - v[0] >= REMEMBER_S]:
                del kept[old]
            while len(kept) >= MAX_KEPT:
                del kept[next(iter(kept))]
            kept[host] = (now, row["snmp_from"], data, error)
            return kept[host]

    @app.post("/api/discovered/{host}/look", dependencies=[Depends(same_origin)])
    async def look(host: str, again: bool = False, user=Depends(discoverer)):
        row = await entry(host, user)
        if any(s.host == host for s in cfg.all_switches()):
            raise HTTPException(409, "this switch is in the overview: open it there")
        when, _settings, data, error = await read(row, user, AGAIN_S if again else KEEP_S)
        data = copy.deepcopy(data)          # decorating changes it, differently per user
        if data:
            await decorate("", data, access.view(cfg, user))
            if not user["admin"] and data.get("kind") == "router":
                data["interfaces"] = []
        return {"id": f"look:{host}", "preview": True, "name": row["found_name"] or host, "host": host,
                "entry": await described(host, user), "vlan_colors": await vlan_colors("", user),
                "vlan_types": await vlan_types("", user), "last_ok": when if data else None,
                "error": error, "data": data}

    @app.post("/api/explore/targets", dependencies=[Depends(same_origin)])
    async def targets(body: Sources, user=Depends(discoverer)):
        """The neighbours that could be asked now: of the given switches and found devices,
        or of all switches of a site (or of all). Known ones are left out."""
        mine = access.view(cfg, user)
        if body.site and not mine.site(body.site):
            raise HTTPException(404, "unknown site")
        wanted = mine.within(body.site)
        sources = body.nodes or [s.id for s in mine.all_switches() if not body.site or s.site_id in wanted]
        store = state["store"]
        rows = await asyncio.to_thread(store.discovered_all)
        listed = {r["host"]: r for r in rows}
        status = await store.astatus_all()
        own = await asyncio.to_thread(state["store"].router_addresses)
        sys_names = neighbors.names((sid, (st.get("summary") or {}).get("sys_name"), own.get(sid, ())) for sid, st in status.items())
        hosts = {s.host for s in cfg.all_switches()}
        shared = await asyncio.to_thread(store.virtual_addresses)
        dismissed = await asyncio.to_thread(store.dismissed_all)
        found, seen, known, outside, failed = [], set(), set(), set(), []
        own_switches, silent, ignored = set(), set(), set()   # neighbours skipped, for the explanation
        behind = [listed.get(s[len(FOUND):]) for s in dict.fromkeys(sources) if s.startswith(FOUND)]
        behind = [r for r in behind if r and visible(r, user) and r["host"] not in dismissed]

        async def neighbours_of(row: dict[str, Any]):
            try:
                _when, _settings, data, error = await read(row, user, REMEMBER_S, wait=True)
            except HTTPException as exc:
                return None, exc.detail
            return data, error

        answers = dict(zip((r["host"] for r in behind[:PER_REQUEST]),
                           await asyncio.gather(*map(neighbours_of, behind[:PER_REQUEST]))))
        for source in dict.fromkeys(sources):
            if source.startswith(FOUND):
                row = listed.get(source[len(FOUND):])
                if not row or row["host"] not in answers:
                    continue
                data, error = answers[row["host"]]
                if error:
                    failed.append({"host": row["host"], "name": row["found_name"] or row["host"], "reason": error})
                data, own, name = copy.deepcopy(data), "", row["found_name"] or row["host"]
            else:
                sw = mine.switch(source)
                if not sw or sw.id in cfg.disabled:
                    continue
                data, own, name = ((await store.aget(sw.id)) or {}).get("snapshot"), sw.id, sw.name
            access.scrub(cfg, mine, own, data, sys_names)
            parent_host = row["host"] if source.startswith(FOUND) else sw.host
            heard = [n for port in (data or {}).get("ports") or [] for n in neighbors.of(port)]
            known_at = await asyncio.to_thread(store.addresses_of, neighbors.macs_of(heard))
            for port in (data or {}).get("ports") or []:
                for i, n in enumerate(neighbors.of(port)):
                    address = neighbors.ask_address(cfg, parent_host, n, known_at) or None
                    same = neighbors.known_switch(cfg, own, n, sys_names)
                    if address in shared:
                        continue                                # a VRRP/CARP address: ask the router, not the role
                    if same or address in hosts:
                        own_switches.add(same or address)
                        continue
                    if not address:
                        silent.add((n.get("sys_name") or f"{source} {port['port']} {i}").casefold())
                        continue
                    if address in dismissed:
                        ignored.add(address)
                        continue
                    if address in listed:
                        known.add(address)
                    elif address not in seen:
                        try:
                            neighbors.probe_address(cfg, {"address": address})
                        except ValueError:
                            outside.add(address)
                            continue
                        seen.add(address)
                        found.append({"from": source, "from_name": name, "port": port["port"],
                                      "address": address, "name": n.get("sys_name") or ""})
        again = [{"host": a, "switch": is_switch(listed[a]["model"], listed[a]["descr"])}
                 for a in sorted(known) if visible(listed[a], user)]
        return {"targets": found, "known": len(known), "listed": again, "outside": len(outside),
                "in_overview": len(own_switches), "no_address": len(silent), "outside_addresses": sorted(outside)[:10],
                "failed": failed, "skipped": max(0, len(behind) - PER_REQUEST), "dismissed": len(ignored)}

    @app.post("/api/explore/probe", dependencies=[Depends(same_origin)])
    async def through(body: Through, user=Depends(discoverer)):
        """Ask a neighbour of a device that is not added."""
        row = await entry(body.host, user)
        parent = settings_of(row)
        found = kept.get(body.host)
        if not found or not found[2] or time.time() - found[0] >= REMEMBER_S:
            raise HTTPException(409, "what this device reported is no longer kept: discover from it again")
        heard = [n for p in found[2].get("ports") or [] if p.get("port") == body.port for n in neighbors.of(p)]
        known_at = await asyncio.to_thread(state["store"].addresses_of, neighbors.macs_of(heard))
        asked = next((a for n in heard for a in [neighbors.ask_address(cfg, body.host, n, known_at)]
                      if body.address in (a, n.get("address"))), None)
        if asked is None:
            raise HTTPException(404, "no such neighbour on this port")
        try:
            address = neighbors.probe_address(cfg, {"address": asked})
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if any(s.host == address for s in cfg.all_switches()):     # also one this user may not see
            raise HTTPException(409, "there is nothing to ask at this address")
        return await probe(parent, address, user, row["seen_on"], row["seen_port"], body.host, body.port)

    def only_admins(user: dict[str, Any]) -> None:
        """The list holds addresses from every site, and a dismissal counts for everybody."""
        if not user["admin"]:
            raise HTTPException(403, "administrators only")

    @app.post("/api/explore/dismiss", dependencies=[Depends(same_origin)])
    async def dismiss(body: Dismiss, user=Depends(discoverer)):
        """Stop offering this address for discovery, until it is restored."""
        try:
            address = neighbors.probe_address(cfg, {"address": body.address})
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        store = state["store"]
        await asyncio.to_thread(store.dismissed_add, address, body.name, time.time())
        # the list row goes too, unless it is a switch of the overview or one this user may not see
        row = next((r for r in await asyncio.to_thread(store.discovered_all) if r["host"] == address), None)
        if row and visible(row, user) and not any(s.host == address for s in cfg.all_switches()):
            await asyncio.to_thread(store.discovered_delete, address, None)
        log.warning("user %s dismissed %s: not offered again", user["username"], address)
        return {"ok": True}

    @app.post("/api/explore/dismissed/{host}/restore", dependencies=[Depends(same_origin)])
    async def undismiss(host: str, user=Depends(discoverer)):
        only_admins(user)
        if not await asyncio.to_thread(state["store"].dismissed_remove, host):
            raise HTTPException(404, "not on the list")
        log.warning("user %s restored %s to discovery", user["username"], host)
        return {"ok": True}
