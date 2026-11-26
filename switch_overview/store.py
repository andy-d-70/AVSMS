"""SQLite storage of the latest snapshot per switch.

One small table; the snapshot is stored as JSON. Writes are serialized with a
lock and executed in a worker thread so the event loop never blocks on disk.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS switch_state (
    switch_id  TEXT PRIMARY KEY,
    last_poll  REAL NOT NULL,       -- unix time of the last attempt
    last_ok    REAL,                -- unix time of the last successful poll
    error      TEXT,                -- error of the last attempt, NULL if ok
    snapshot   TEXT                 -- JSON of the last successful poll
);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, mode=0o700, exist_ok=True)
            if not os.path.exists(path):  # create private (contains network layout)
                os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # --- sync API (used from worker threads / CLI) ---------------------------
    def save_ok(self, switch_id: str, when: float, snapshot: dict[str, Any]) -> None:
        data = json.dumps(snapshot, separators=(",", ":"))
        with self._lock:
            self._db.execute(
                "INSERT INTO switch_state (switch_id, last_poll, last_ok, error, snapshot) "
                "VALUES (?, ?, ?, NULL, ?) ON CONFLICT(switch_id) DO UPDATE SET "
                "last_poll=excluded.last_poll, last_ok=excluded.last_ok, error=NULL, "
                "snapshot=excluded.snapshot", (switch_id, when, when, data))

    def save_error(self, switch_id: str, when: float, error: str) -> None:
        # keeps the last good snapshot, only records the failed attempt
        with self._lock:
            self._db.execute(
                "INSERT INTO switch_state (switch_id, last_poll, error) VALUES (?, ?, ?) "
                "ON CONFLICT(switch_id) DO UPDATE SET last_poll=excluded.last_poll, "
                "error=excluded.error", (switch_id, when, error[:500]))

    def status_all(self) -> dict[str, dict[str, Any]]:
        """Lightweight status of all switches (no snapshots)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT switch_id, last_poll, last_ok, error FROM switch_state").fetchall()
        return {r[0]: {"last_poll": r[1], "last_ok": r[2], "error": r[3]} for r in rows}

    def get(self, switch_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT last_poll, last_ok, error, snapshot FROM switch_state "
                "WHERE switch_id = ?", (switch_id,)).fetchone()
        if not row:
            return None
        return {"last_poll": row[0], "last_ok": row[1], "error": row[2],
                "snapshot": json.loads(row[3]) if row[3] else None}

    def prune(self, keep_ids: set[str]) -> int:
        """Remove switches that are no longer in the config."""
        with self._lock:
            ids = [r[0] for r in self._db.execute("SELECT switch_id FROM switch_state")]
            gone = [i for i in ids if i not in keep_ids]
            self._db.executemany("DELETE FROM switch_state WHERE switch_id = ?",
                                 [(i,) for i in gone])
        return len(gone)

    # --- async wrappers ------------------------------------------------------
    async def asave_ok(self, *a) -> None:
        await asyncio.to_thread(self.save_ok, *a)

    async def asave_error(self, *a) -> None:
        await asyncio.to_thread(self.save_error, *a)

    async def aget(self, switch_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get, switch_id)

    async def astatus_all(self) -> dict[str, dict[str, Any]]:
        return await asyncio.to_thread(self.status_all)
