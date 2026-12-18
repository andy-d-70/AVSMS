"""Database check: SQLite's own integrity check and a few figures, only when an administrator asks. It reads through a
connection of its own (read only), so polling goes on. The last result is kept in memory: nothing is written."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException


def check(path: str) -> dict[str, Any]:
    started = time.monotonic()
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        def one(sql: str) -> Any:
            return db.execute(sql).fetchone()[0]

        try:
            problems = [r[0] for r in db.execute("PRAGMA integrity_check(20)") if r[0] != "ok"]
            names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            tables = [{"name": n, "rows": one('SELECT count(*) FROM "' + n.replace('"', '""') + '"')} for n in names]
            pages, page_bytes, free = one("PRAGMA page_count"), one("PRAGMA page_size"), one("PRAGMA freelist_count")
        except sqlite3.DatabaseError as exc:          # so damaged that it cannot be read
            problems, tables, pages, page_bytes, free = [str(exc)[:200]], [], 0, 0, 0
    finally:
        db.close()

    def size(name: str) -> int:
        try:
            return os.path.getsize(name)
        except OSError:
            return 0

    return {"when": time.time(), "took_ms": round((time.monotonic() - started) * 1000), "problems": problems,
            "file_bytes": size(path), "wal_bytes": size(path + "-wal"), "pages": pages, "page_bytes": page_bytes,
            "free_pages": free, "tables": sorted(tables, key=lambda t: (-t["rows"], t["name"]))}


def register(app: FastAPI, state: dict[str, Any], require_user, same_origin) -> None:
    busy = asyncio.Lock()
    last: dict[str, Any] = {"when": None}

    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators check the database")
        return user

    @app.get("/api/status/database")
    async def last_check(user=Depends(administrator)):
        return last

    @app.post("/api/status/database", dependencies=[Depends(same_origin)])
    async def check_now(user=Depends(administrator)):
        if busy.locked():
            raise HTTPException(409, "a check is running")
        async with busy:
            try:
                found = await asyncio.to_thread(check, state["store"].path)
            except sqlite3.Error as exc:
                raise HTTPException(503, f"the database could not be opened: {str(exc)[:200]}") from None
            last.clear()
            last.update(found)
            return last
