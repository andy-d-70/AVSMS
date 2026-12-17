"""Asking every address of a network, for switches that no neighbour reports.

Security: the SNMP credentials are sent to every address of the range, whatever sits
there. So it only runs on request, for administrators, inside the allowed networks, over a
limited number of addresses, one scan at a time. Answers go to the discovered list;
nothing is added to a site.

Allowed are discovery.networks of config.yaml and, if that is set at all, subnets an
administrator adds here: private (RFC 1918) ones only, none larger than a scan.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import inventory, neighbors
from .config import AppCfg
from .models import is_switch
from .store import SCANNED

log = logging.getLogger("switch_overview.scan")

# "seen on" of what a scan found; no switch id looks like this. Only users who see all
# sites get these entries: they belong to no site.
MAX_ADDRESSES = 1024        # a /22
PARALLEL = 16
LOOKUPS = 2                 # DNS at once: they share the threads the web requests use
ANSWER_S = 20
MAX_ADDED = 32              # subnets added in the web UI
PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class Scan(BaseModel):
    network: str = Field(max_length=64)
    snmp_from: str = Field(inventory.DEFAULTS, max_length=255)
    add: bool = False               # the network may be new: allow it from now on

    model_config = {"extra": "forbid"}


class Network(BaseModel):
    network: str = Field(max_length=64)

    model_config = {"extra": "forbid"}


def parse(text: str) -> ipaddress.IPv4Network:
    try:
        return ipaddress.IPv4Network(text.strip(), strict=False)
    except ValueError:
        raise ValueError("a network like 192.0.2.0/24") from None


def covered(cfg: AppCfg, net: ipaddress.IPv4Network) -> bool:
    allowed = (ipaddress.ip_network(n, strict=False) for n in cfg.allowed_networks())
    return any(a.version == 4 and net.subnet_of(a) for a in allowed)


def addable(cfg: AppCfg, net: ipaddress.IPv4Network) -> None:
    """ValueError with the reason if this subnet cannot be added in the web UI."""
    if not cfg.discovery_networks:
        raise ValueError("discovery is off: set discovery.networks on the server first")
    if not any(net.subnet_of(p) for p in PRIVATE):
        raise ValueError(f"{net} is not a private network (10.x, 172.16-31.x, 192.168.x): "
                         "add it on the server, in discovery.networks")
    if net.num_addresses > MAX_ADDRESSES:
        raise ValueError(f"{net} is too large: at most {MAX_ADDRESSES} addresses (a /22)")
    if len(cfg.discovery_added) >= MAX_ADDED:
        raise ValueError(f"{MAX_ADDED} subnets are added already: remove one first")


def addresses(cfg: AppCfg, text: str) -> list[str]:
    """The addresses to ask; ValueError with the reason if the range may not be scanned."""
    net = parse(text)
    if not covered(cfg, net):
        raise ValueError(f"{net} is not an allowed network")
    if net.num_addresses > MAX_ADDRESSES:
        raise ValueError(f"{net} is too large: at most {MAX_ADDRESSES} addresses (a /22) at once")
    known = {sw.host for sw in cfg.all_switches()}
    found = []
    for ip in net.hosts():
        try:
            address = neighbors.probe_address(cfg, {"address": str(ip)})
        except ValueError:
            continue
        if address not in known:
            found.append(address)
    return found


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin,
             reverse_checked) -> None:
    job: dict[str, Any] = {}
    task: list[asyncio.Task] = []

    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators scan networks")
        return user

    def running() -> bool:
        return bool(task) and not task[0].done()

    def status() -> dict[str, Any]:
        return {"networks": list(cfg.allowed_networks()), "added": list(cfg.discovery_added),
                "job": {**job, "running": running()} if job else None}

    async def keep(template, address: str, found: dict, lookups: asyncio.Semaphore) -> None:
        async with lookups:
            ptr, ptr_ok = await reverse_checked(address)
        new = await asyncio.to_thread(
            state["store"].discovered_save, address, found.get("name", ""), found.get("model", ""),
            found.get("descr", ""), SCANNED, 0, template.id, time.time(), ptr, ptr_ok)
        if new and is_switch(found.get("model"), found.get("descr")):
            await asyncio.to_thread(state["store"].discovered_note, address, found.get("name") or found.get("model") or "", time.time())
        job["found"].append({"host": address, "name": found.get("name", ""), "model": found.get("model", ""),
                             "switch": is_switch(found.get("model"), found.get("descr"))})

    async def ask(template, address: str, gate: asyncio.Semaphore, lookups: asyncio.Semaphore) -> None:
        async with gate:
            try:
                found = await asyncio.wait_for(state["identify"](neighbors.target(template, address)), ANSWER_S)
            except Exception:           # nothing there, or not SNMP: most addresses
                found = None
            try:
                if found is not None:
                    await keep(template, address, found, lookups)
            except Exception:           # one address must not end the scan
                log.exception("scan: %s answered but could not be saved", address)
            job["done"] += 1

    async def run(template, targets: list[str]) -> None:
        gate, lookups = asyncio.Semaphore(PARALLEL), asyncio.Semaphore(LOOKUPS)
        try:
            await asyncio.gather(*(ask(template, a, gate, lookups) for a in targets))
        finally:
            log.warning("scan of %s ended: %d of %d asked, %d answered", job["network"], job["done"],
                        job["total"], len(job["found"]))

    @app.get("/api/scan")
    async def look(user=Depends(administrator)):
        return status()

    @app.post("/api/scan", dependencies=[Depends(same_origin)])
    async def start(body: Scan, user=Depends(administrator)):
        template = inventory.template(cfg, body.snmp_from)
        if not template:
            raise HTTPException(422, "unknown SNMP settings")
        if running():
            raise HTTPException(409, "a scan is running already")
        try:
            net = parse(body.network)
            if body.add and not covered(cfg, net):
                addable(cfg, net)
                state["store"].network_add(str(net), user["username"], time.time())
                cfg.discovery_added = tuple(state["store"].networks_all())
                log.warning("user %s allows discovery in %s", user["username"], net)
            targets = addresses(cfg, body.network)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        job.clear()
        job.update(network=body.network.strip(), total=len(targets), done=0, found=[])
        log.warning("user %s scans %s: %d addresses", user["username"], job["network"], len(targets))
        task[:] = [asyncio.create_task(run(template, targets))]
        return status()

    @app.post("/api/scan/forget", dependencies=[Depends(same_origin)])
    async def forget(body: Network, user=Depends(administrator)):
        if body.network not in cfg.discovery_added:
            raise HTTPException(404, "this subnet was not added here")
        await halt()                       # it may be the one being scanned
        state["store"].network_remove(body.network)
        cfg.discovery_added = tuple(state["store"].networks_all())
        log.warning("user %s removes %s from discovery", user["username"], body.network)
        return status()

    @app.delete("/api/scan", dependencies=[Depends(same_origin)])
    async def stop(user=Depends(administrator)):
        await halt()
        return status()

    async def halt() -> None:
        if running():
            task[0].cancel()
            await asyncio.gather(task[0], return_exceptions=True)

    state["scan_stop"] = halt
