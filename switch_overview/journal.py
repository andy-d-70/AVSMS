"""Append-only log of admin-initiated changes (never raises)."""
from __future__ import annotations

import logging

log = logging.getLogger("switch_overview.journal")


def record(store, user: dict, action: str, target: str = "", detail: str = "") -> None:
    try:
        store.journal_add(user["source"], user["username"], action, target, detail)
    except Exception:
        log.debug("journal write failed", exc_info=True)
