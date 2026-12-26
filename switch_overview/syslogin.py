"""The app as syslog host of the switches, for debugging changes (administrators). Off until switched on.

UDP on a port of choice (default 5514: no root rights needed). Only datagrams from the addresses of configured
switches are kept, and UDP can be faked: these lines help to debug and never decide anything. Kept for a few hours
(default 2) in a small database of its own next to the main one, written in batches to spare an SSD. No archive.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import baseline, snmp, winport
from .config import AppCfg

log = logging.getLogger("switch_overview.syslogin")
FLUSH_S, DEFAULT_PORT, DEFAULT_HOURS = 15, 5514, 2
MAX_ROWS, MAX_WAITING, PER_SOURCE_S, LINE = 20000, 2000, 50, 400


class Receiver(asyncio.DatagramProtocol):
    def __init__(self, state: dict[str, Any], cfg: AppCfg):
        self.state, self.cfg = state, cfg
        self.path = str(Path(cfg.database).with_name("switch-syslog.db"))
        self.transport: asyncio.DatagramTransport | None = None
        self.task: asyncio.Task | None = None
        self.sources: dict[str, str] = {}               # address -> switch id
        self.waiting: list[tuple[float, str, str]] = []
        self.rate: dict[str, tuple[int, int]] = {}       # address -> (second, lines in it)
        self.hours, self.error = DEFAULT_HOURS, ""
        self.received = self.rejected = 0

    # --- the network ----------------------------------------------------------
    def datagram_received(self, data: bytes, addr: tuple) -> None:
        source = addr[0].removeprefix("::ffff:")
        sid = self.sources.get(source)
        second = int(time.time())
        seen, count = self.rate.get(source, (second, 0))
        count = count + 1 if seen == second else 1
        if sid:
            self.rate[source] = (second, count)
        if not sid or count > PER_SOURCE_S or len(self.waiting) >= MAX_WAITING:
            self.rejected += 1
            return
        self.received += 1
        self.waiting.append((time.time(), sid, snmp.text(data[:LINE])))

    def _addresses(self) -> dict[str, str]:
        found = {}
        for sw in self.cfg.all_switches():
            try:
                found[socket.getaddrinfo(sw.host, None, family=socket.AF_INET)[0][4][0]] = sw.id
            except OSError:
                pass
        return found

    # --- the disk -------------------------------------------------------------
    def _write(self, lines: list[tuple[float, str, str]]) -> None:
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute("CREATE TABLE IF NOT EXISTS lines (at REAL, switch_id TEXT, text TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS lines_at ON lines (at)")
            db.executemany("INSERT INTO lines VALUES (?, ?, ?)", lines)
            db.execute("DELETE FROM lines WHERE at < ?", (time.time() - self.hours * 3600,))
            db.execute("DELETE FROM lines WHERE rowid <= (SELECT max(rowid) FROM lines) - ?", (MAX_ROWS,))

    def lines(self, sid: str, since: float = 0, limit: int = 500) -> list[tuple[float, str]]:
        """The newest lines of one switch, oldest first; what still waits to be written included."""
        since = max(since, time.time() - self.hours * 3600)
        found: list[tuple[float, str]] = []
        if Path(self.path).exists():
            with sqlite3.connect(self.path, timeout=10) as db:
                found = db.execute("SELECT at, text FROM lines WHERE switch_id=? AND at>=? ORDER BY at DESC LIMIT ?",
                                   (sid, since, limit)).fetchall()[::-1]
        found += [(at, text) for at, s, text in list(self.waiting) if s == sid and at >= since]
        return found[-limit:]

    async def flush(self) -> None:
        lines, self.waiting = self.waiting, []
        try:
            await asyncio.to_thread(self._write, lines)
        except sqlite3.Error:
            log.warning("syslog lines not stored", exc_info=True)

    async def _loop(self) -> None:
        for round_ in range(1, 10**9):
            await asyncio.sleep(FLUSH_S)
            if self.waiting or round_ % 20 == 0:        # old lines also go when nothing new comes
                await self.flush()
            if round_ % 40 == 0:                        # switches added or moved
                self.sources = await asyncio.to_thread(self._addresses)

    # --- on and off -----------------------------------------------------------
    async def apply(self) -> None:
        """Opens or closes the port according to the settings."""
        await self.stop()
        set_ = baseline.load(await asyncio.to_thread(self.state["store"].settings_get), baseline.RECEIVER)
        self.hours, self.error = set_.get("hours") or DEFAULT_HOURS, ""
        if not set_.get("enabled") or self.cfg.demo or winport.portable:      # the portable app listens to nobody
            return
        self.sources = await asyncio.to_thread(self._addresses)
        try:
            self.transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: self, local_addr=("0.0.0.0", set_.get("port") or DEFAULT_PORT))
        except OSError as exc:
            self.error = str(exc)
            log.warning("syslog receiver: %s", exc)
            return
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        if self.transport:
            self.transport.close()
            self.transport = None
        if self.waiting:
            await self.flush()


def own_address(cfg: AppCfg) -> str:
    """The address this server uses towards its switches: a proposal. No packet is sent."""
    for sw in cfg.all_switches():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((sw.host, 514))
                return s.getsockname()[0]
        except OSError:
            continue
    return ""


class Settings(BaseModel):
    enabled: bool
    address: str = Field("", max_length=64)
    port: int = Field(DEFAULT_PORT, ge=1024, le=65535)
    hours: int = Field(DEFAULT_HOURS, ge=1, le=48)
    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, admin, same_origin) -> None:
    run = asyncio.to_thread

    async def shown() -> dict[str, Any]:
        set_ = baseline.load(await run(state["store"].settings_get), baseline.RECEIVER)
        r = state["switchlog"]
        return {"enabled": bool(set_.get("enabled")), "port": set_.get("port") or DEFAULT_PORT, "hours": set_.get("hours") or DEFAULT_HOURS,
                "address": set_.get("address") or "", "proposed": await run(own_address, cfg), "listening": bool(r.transport),
                "error": r.error, "received": r.received, "rejected": r.rejected}

    @app.get("/api/syslog")
    async def current(user=Depends(admin)):
        return await shown()

    @app.post("/api/syslog", dependencies=[Depends(same_origin)])
    async def save(body: Settings, request: Request, user=Depends(admin)):
        address = body.address.strip()
        if body.enabled:
            try:
                ipaddress.IPv4Address(address)
            except ValueError:
                raise HTTPException(422, "enter the IPv4 address the switches reach this server at") from None
        await run(state["store"].settings_set, {baseline.RECEIVER: json.dumps({**body.model_dump(), "address": address})})
        await state["switchlog"].apply()
        request.state.journal_detail = f"{'on' if body.enabled else 'off'}, port {body.port}, {body.hours} h"
        return await shown()

    @app.get("/api/syslog/lines")
    async def lines(switch_id: str, user=Depends(admin)):
        if not cfg.switch(switch_id):
            raise HTTPException(404, "unknown switch")
        found = await run(state["switchlog"].lines, switch_id)
        return {"lines": [f"{time.strftime('%H:%M:%S', time.localtime(at))}  {text}" for at, text in found]}
