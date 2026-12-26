"""Refresh site: reads all switches of a site and of its subsites now, instead of waiting for the next poll.
Anyone who sees the site may ask (it only reads). It runs in the background, a few switches at a time (the poller's own
limit), and at most once a minute per site. Nothing is written for the job itself: the polls store their results as usual."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from . import access

log = logging.getLogger("switch_overview.siterefresh")
COOLDOWN_S = 60


def register(app: FastAPI, state: dict[str, Any], cfg, require_user, same_origin) -> None:
    running: dict[str, set[str]] = {}          # the site that was asked -> the sites it covers, while the job runs
    waiting: dict[str, set[str]] = {}          # the site that was asked -> the switches not read yet
    last: dict[str, float] = {}                # the site that was asked -> when
    tasks: set[asyncio.Task] = set()

    def covered(seen, site_id: str) -> list:
        site = seen.site(site_id)
        if site is None:
            return []
        return [site, *[s for s in seen.sites if s.parent == site_id]]

    async def job(site_id: str, switches: list, who: dict | None) -> None:
        poller = state["poller"]
        async def one(sw) -> None:
            try:
                await poller.poll(sw)
                if who and (read := state.get("vlan_read")):      # an administrator's refresh: colours too
                    await read(sw, who)
            finally:
                waiting.get(site_id, set()).discard(sw.id)          # done, answered or not

        try:
            await asyncio.gather(*[one(sw) for sw in switches], return_exceptions=True)
        except Exception:                       # a failed poll is noted by the poller; this must not stay "running"
            log.exception("refresh of %s", site_id)
        finally:
            running.pop(site_id, None)
            waiting.pop(site_id, None)

    @app.post("/api/site-refresh/{site_id}", dependencies=[Depends(same_origin)])
    async def refresh_site(site_id: str, user=Depends(require_user)):
        seen = access.view(cfg, user)
        sites = covered(seen, site_id)
        if not sites:
            raise HTTPException(404, "no such site")
        if site_id in running:
            return {"started": False, "running": True, "wait": 0}
        wait = round(COOLDOWN_S - (time.monotonic() - last.get(site_id, -COOLDOWN_S)))
        if wait > 0:
            return {"started": False, "running": False, "wait": wait}
        ids = {sw.id for s in sites for sw in s.switches}
        switches = [sw for sw in (cfg.switch(i) for i in sorted(ids)) if sw is not None and sw.id not in cfg.disabled]
        last[site_id] = time.monotonic()
        running[site_id] = {s.id for s in sites}
        waiting[site_id] = {sw.id for sw in switches}
        task = asyncio.create_task(job(site_id, switches, user if user["admin"] else None))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return {"started": True, "running": True, "wait": 0, "switches": len(switches)}

    @app.get("/api/site-refresh")
    async def refreshing(user=Depends(require_user)):
        seen = access.view(cfg, user)
        visible = {sw.id for site in seen.sites for sw in site.switches}
        return {"sites": sorted({i for covers in running.values() for i in covers if seen.site(i) is not None}),
                "switches": sorted({i for ids in waiting.values() for i in ids if i in visible})}
