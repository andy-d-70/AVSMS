"""'What's new': docs/WHATS-NEW.md as data for the program. Plain text only: the page shows it
as text nodes. A release is '## version' (then optionally 'Released: 2026-12-09'), a topic '### title', then paragraphs."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

FILE = Path(__file__).resolve().parent.parent / "docs" / "WHATS-NEW.md"
_cache: dict[str, Any] = {"stamp": None, "releases": []}


def _plain(text: str) -> str:
    return re.sub(r"[`*]", "", text).strip()


def parse(text: str) -> list[dict[str, Any]]:
    releases: list[dict[str, Any]] = []
    topic = None
    for line in text.splitlines():
        if line.startswith("## "):
            releases.append({"version": _plain(line[3:]), "date": "", "topics": []})
            topic = None
        elif line.startswith("### ") and releases:
            topic = {"title": _plain(line[4:]), "text": []}
            releases[-1]["topics"].append(topic)
        elif releases and topic is None and (m := re.match(r"^Released:\s*(\d{4}-\d{2}-\d{2})\s*$", line)):
            releases[-1]["date"] = m[1]
        elif topic is not None and line.strip():
            topic["text"].append(_plain(line))
    return releases


def releases() -> list[dict[str, Any]]:
    """Newest first as written in the file; read again when the file changes. Blocking."""
    try:
        stamp = FILE.stat().st_mtime_ns
    except OSError:
        return []
    if _cache["stamp"] != stamp:
        _cache.update(stamp=stamp, releases=parse(FILE.read_text(encoding="utf-8", errors="replace")[:200_000]))
    return _cache["releases"]
