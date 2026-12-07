"""Is there a newer release on GitHub? Asked only when an administrator clicks.

One HTTPS GET of the public release list, with a generic User-Agent and nothing about this
installation in it. Nothing is downloaded or installed. The answer is not trusted: only
tags that look like a version are used, and the link is built here, not taken from it.
"""
from __future__ import annotations

import asyncio
import http.client
import json
import logging
import re
import time
import urllib.request
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException

from . import __version__

REPO = "andy-d-70/netgear-avline-visualizer"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
PAGE = f"https://github.com/{REPO}/releases/tag/"
CACHE_S = 600
_TAG = re.compile(r"v?(\d{1,4})\.(\d{1,4})(?:\.(\d{1,4}))?(?:-(alpha|beta|rc)\.?(\d{0,4}))?")
_STAGE = {"alpha": 0, "beta": 1, "rc": 2, None: 3}

log = logging.getLogger("switch_overview.update")


def version_key(tag: Any) -> tuple[int, ...] | None:
    """Sortable form of "v0.1.0-beta"; None if it is not a version."""
    m = _TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not m:
        return None
    major, minor, patch, stage, number = m.groups()
    return int(major), int(minor), int(patch or 0), _STAGE[stage], int(number or 0)


def newest(releases: Any) -> str:
    """The highest version tag among the published releases, pre-releases included; "" if none."""
    tags = [r.get("tag_name") for r in releases if isinstance(r, dict) and not r.get("draft")] \
        if isinstance(releases, list) else []
    return max((t for t in tags if version_key(t)), key=version_key, default="")


def fetch_releases() -> Any:
    request = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "switch-overview"})
    with urllib.request.urlopen(request, timeout=8) as answer:      # TLS is verified
        return json.loads(answer.read(2_000_000))


def register(app: FastAPI, require_user, same_origin, fetch: Callable[[], Any] | None = None) -> None:
    fetch = fetch or fetch_releases
    lock = asyncio.Lock()
    cache: dict[str, Any] = {}

    @app.post("/api/update-check", dependencies=[Depends(same_origin)])
    async def check(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators may check for updates")
        async with lock:
            if time.monotonic() - cache.get("at", -CACHE_S) >= CACHE_S:
                log.info("user %s checks GitHub for a newer release", user["username"])
                try:
                    cache.update(tag=newest(await asyncio.to_thread(fetch)), at=time.monotonic())
                except (OSError, ValueError, http.client.HTTPException) as exc:
                    log.warning("update check failed: %s", exc)
                    raise HTTPException(502, "GitHub could not be reached from this server. Behind a proxy: "
                                             "sudo ./install.sh --setup proxy")
        tag = cache["tag"]
        return {"current": __version__, "latest": tag.removeprefix("v"), "url": PAGE + tag if tag else "",
                "newer": bool(tag) and version_key(tag) > version_key(__version__)}
