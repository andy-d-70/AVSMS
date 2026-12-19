"""Scheduling of SNMP polls.

- Background: every switch is polled every `poll_interval_minutes`.
- On view: `view(switch_id)` answers at once with the stored data and, if it is older
  than `refresh_on_view_seconds`, polls in the background (`refresh`). Concurrent requests for the same switch share one
  poll (per-switch lock), so many viewers never cause a burst of SNMP traffic.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Awaitable, Callable

from .config import AppCfg, SwitchCfg
from .store import Store

log = logging.getLogger("switch_overview.poller")

POLL_TIMEOUT_S = 60      # hard limit for one switch poll
RETRY_S = 120            # a switch that has just stopped answering is asked again after this, once
CLIENT_FRESH_S = 300     # quick re-polls rewrite an unchanged client device at most this often
TICK_S = 10              # how often the scheduler checks for due switches

PollFn = Callable[[SwitchCfg], Awaitable[dict[str, Any]]]


class Poller:
    def __init__(self, cfg: AppCfg, store: Store, poll_fn: PollFn):
        self.cfg = cfg
        self.store = store
        self.poll_fn = poll_fn
        self.sem = asyncio.Semaphore(cfg.max_parallel_polls)
        self.locks: dict[str, asyncio.Lock] = {s.id: asyncio.Lock() for s in cfg.all_switches()}
        self.next_due: dict[str, float] = {}
        self.failing: set[str] = set()       # switches whose last poll failed (the quick retry is used up)
        self.table_times: dict[str, dict[str, list[int]]] = {}    # switch -> table -> [ms, rows] of the last poll; memory only
        self._task: asyncio.Task | None = None
        self._running: set[asyncio.Task] = set()
        self.on_forget: Callable[[str], None] | None = None
        self.after_poll: Callable[[dict[str, Any]], None] | None = None    # a quick, non-blocking look at a good snapshot (warms caches)
        self.on_poll: Callable[[str, dict[str, Any], float], Awaitable[None]] | None = None    # traps.Monitor
        self.on_ports: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None    # STP acknowledgements end with a link

    # --- one poll ------------------------------------------------------------
    async def poll(self, sw: SwitchCfg) -> bool:
        """Polls one switch and stores the result. Returns True on success."""
        lock = self.locks.setdefault(sw.id, asyncio.Lock())
        async with lock:
            return await self._poll_locked(sw)

    async def _poll_locked(self, sw: SwitchCfg) -> bool:
        async with self.sem:
            if sw.id in self.cfg.disabled:       # also one that was waiting for its turn
                return False
            when, begun = time.time(), time.monotonic()
            retry = False
            try:
                snap = await asyncio.wait_for(self.poll_fn(sw), POLL_TIMEOUT_S)
            except Exception as exc:  # unreachable, timeout, bad community ...
                msg = str(exc) or exc.__class__.__name__
                log.warning("poll %s failed: %s", sw.id, msg)
                await self.store.asave_error(sw.id, when, msg, time.monotonic() - begun)
                ok = False
                retry = sw.id not in self.failing
                self.failing.add(sw.id)
            else:
                seen = snap.pop("seen", None)           # client devices have their own, short-lived tables
                tables = snap.pop("table_ms", None)     # what each table cost: shown on the server page, never stored
                if tables:
                    self.table_times[sw.id] = tables
                await self.store.asave_ok(sw.id, when, snap, time.monotonic() - begun)
                if self.on_poll:
                    try:
                        await self.on_poll(sw.id, snap, when)
                    except Exception:            # the poll itself succeeded
                        log.exception("poll %s: looking for changes failed", sw.id)
                if self.on_ports:
                    try:
                        await self.on_ports(sw.id, snap)
                    except Exception:
                        log.exception("poll %s: looking at the ports failed", sw.id)
                if self.after_poll:
                    try:
                        self.after_poll(snap)
                    except Exception:
                        log.exception("poll %s: the follow-up failed", sw.id)
                if seen and self.cfg.client_search_days:
                    await asyncio.to_thread(self.store.clients_save, sw.id, seen, when,
                                            min(self.cfg.poll_interval_s / 2, CLIENT_FRESH_S))
                log.debug("poll %s ok in %s ms", sw.id, snap.get("poll_ms"))
                ok = True
                self.failing.discard(sw.id)
        quick = not ok and retry and RETRY_S < self.cfg.poll_interval_s
        self.next_due[sw.id] = when + (RETRY_S if quick else self.cfg.poll_interval_s)
        return ok

    def enable(self, switch_id: str) -> None:
        """Enabled again: poll at the next tick, or at once if somebody opens it."""
        self.cfg.disabled.pop(switch_id, None)
        self.next_due[switch_id] = 0

    def reconfigure(self, before: dict[str, SwitchCfg]) -> None:
        """Switches or polling settings changed in the web UI; 'before': the switches until now."""
        self.sem = asyncio.Semaphore(self.cfg.max_parallel_polls)
        now = {s.id: s for s in self.cfg.all_switches()}
        for gone in set(before) - set(now):
            self.forget(gone)
        for sid, sw in now.items():
            old = before.get(sid)
            if old is None or (old.host, old.snmp) != (sw.host, sw.snmp):
                self.next_due[sid] = 0               # new or reachable differently: ask at the next tick
                self.failing.discard(sid)
            else:                                    # a shorter interval counts at once
                self.next_due[sid] = min(self.next_due.get(sid, 0), time.time() + self.cfg.poll_interval_s)

    def forget(self, switch_id: str) -> None:
        """A switch was removed: its id may be used again later."""
        self.next_due.pop(switch_id, None)
        self.failing.discard(switch_id)
        self.table_times.pop(switch_id, None)
        self.cfg.disabled.pop(switch_id, None)
        if self.on_forget:
            self.on_forget(switch_id)

    # --- on view -------------------------------------------------------------
    def _age(self, max_age: float | None) -> float:
        return self.cfg.refresh_on_view_s if max_age is None else max_age

    async def refresh(self, switch_id: str, max_age: float | None = None) -> dict[str, Any] | None:
        """Returns stored data, polling first if it is older than refresh_on_view."""
        sw = self.cfg.switch(switch_id)
        if sw is None:
            return None
        lock = self.locks.setdefault(sw.id, asyncio.Lock())
        if lock.locked():          # a poll is running: wait for it, do not start another
            async with lock:
                pass
        else:
            async with lock:
                row = await self.store.aget(sw.id)
                if sw.id not in self.cfg.disabled and (
                        not row or time.time() - row["last_poll"] >= self._age(max_age)):
                    await self._poll_locked(sw)
        return await self.store.aget(sw.id)

    async def view(self, switch_id: str, max_age: float | None = None) -> tuple[dict[str, Any] | None, bool]:
        """-> (stored data, newer data is on the way). Waits only for a never polled switch."""
        sw = self.cfg.switch(switch_id)
        if sw is None:
            return None, False
        row = await self.store.aget(sw.id)
        if sw.id in self.cfg.disabled:
            return row, False
        if not row:
            return await self.refresh(sw.id), False
        busy = self.locks.setdefault(sw.id, asyncio.Lock()).locked()
        if not busy and time.time() - row["last_poll"] < self._age(max_age):
            return row, False
        if not busy:
            self._spawn(self.refresh(sw.id, max_age))
        return row, True

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    # --- background schedule -------------------------------------------------
    async def start(self) -> None:
        status = await self.store.astatus_all()
        now = time.time()
        interval = self.cfg.poll_interval_s
        for sw in self.cfg.all_switches():
            last = (status.get(sw.id) or {}).get("last_poll")
            if last is None or now - last >= interval:
                # due now; spread first polls over a short window
                self.next_due[sw.id] = now + random.uniform(0, min(30.0, interval))
            else:
                self.next_due[sw.id] = last + interval
        removed = await asyncio.to_thread(self.store.prune, {s.id for s in self.cfg.all_switches()})
        self.cfg.disabled.clear()
        self.cfg.disabled.update(await asyncio.to_thread(self.store.disabled_all))
        if removed:
            log.info("removed %d switch(es) no longer in config from database", removed)
        self._task = asyncio.create_task(self._loop())
        log.info("polling %d switches every %.0f min", len(self.next_due), interval / 60)

    async def stop(self) -> None:
        tasks = [t for t in (self._task, *self._running) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            now = time.time()
            for sw in self.cfg.all_switches():
                if sw.id not in self.cfg.disabled and self.next_due.get(sw.id, 0) <= now and not self.locks.setdefault(sw.id, asyncio.Lock()).locked():
                    self.next_due[sw.id] = now + self.cfg.poll_interval_s  # no re-trigger
                    self._spawn(self.poll(sw))
            await asyncio.sleep(TICK_S)
