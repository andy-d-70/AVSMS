"""Which switches run older firmware or boot code than another one of the same series (M4250, M4300, M4350)."""
from __future__ import annotations

import re
from typing import Any


def _number(version: Any) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", str(version or ""))[:8])


def series(model: Any) -> str:
    """"M4250-26G4XF-PoE+" -> "M4250"; a model outside these series is compared with its own kind only."""
    found = re.match(r"M4(?:250|300|350)(?![0-9])", str(model or "").upper())
    return found.group(0) if found else str(model or "")


def older(status: dict[str, dict[str, Any]]) -> set[str]:
    """status: {switch id: {"summary": {"model", "firmware", "boot"}}}, offline ones with what they said last.
    A version that is not known counts neither way."""
    newest: dict[tuple[str, str], tuple[int, ...]] = {}
    said = [(sid, s) for sid, st in status.items() if "ifaces" not in (s := st.get("summary") or {})]     # routers are not compared
    for _sid, s in said:
        for what in ("firmware", "boot"):
            if (kind := series(s.get("model"))) and (v := _number(s.get(what))):
                newest[kind, what] = max(v, newest.get((kind, what), ()))
    return {sid for sid, s in said for what in ("firmware", "boot")
            if (kind := series(s.get("model"))) and (v := _number(s.get(what))) and v < newest[kind, what]}
