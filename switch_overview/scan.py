"""Asking every address of a network, for switches that no neighbour reports.

Security: the SNMP credentials are sent to every address of the range, whatever sits
there. So it only runs on request, for administrators, inside discovery.networks, over a
limited number of addresses, one scan at a time. Answers go to the discovered list;
nothing is added to a site.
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


class Scan(BaseModel):
    network: str = Field(max_length=64)
    snmp_from: str = Field(inventory.DEFAULTS, max_length=255)

    model_config = {"extra": "forbid"}


def addresses(cfg: AppCfg, text: str) -> list[str]:
    """The addresses to ask; ValueError with the reason if the range may not be scanned."""
    try:
        net = ipaddress.ip_network(text.strip(), strict=False)
    except ValueError:
        raise ValueError("a network like 192.0.2.0/24") from None
    allowed = [ipaddress.ip_network(n, strict=False) for n in cfg.discovery_networks]
    if net.version != 4 or not any(a.version == 4 and net.subnet_of(a) for a in allowed):
        raise ValueError(f"{net} is not inside discovery.networks")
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
        return {"networks": list(cfg.discovery_networks),
                "job": {**job, "running": running()} if job else None}

    async def keep(template, address: str, found: dict, lookups: asyncio.Semaphore) -> None:
        async with lookups:
            ptr, ptr_ok = await reverse_checked(address)
        await asyncio.to_thread(
            state["store"].discovered_save, address, found.get("name", ""), found.get("model", ""),
            found.get("descr", ""), SCANNED, 0, template.id, time.time(), ptr, ptr_ok)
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
        try:
            targets = addresses(cfg, body.network)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if running():
            raise HTTPException(409, "a scan is running already")
        job.clear()
        job.update(network=body.network.strip(), total=len(targets), done=0, found=[])
        log.warning("user %s scans %s: %d addresses", user["username"], job["network"], len(targets))
        task[:] = [asyncio.create_task(run(template, targets))]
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
