"""Which switches run older firmware or boot code than another one of the same model."""
from __future__ import annotations

import re
from typing import Any


def _number(version: Any) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", str(version or ""))[:8])


def older(status: dict[str, dict[str, Any]]) -> set[str]:
    """status: {switch id: {"summary": {"model", "firmware", "boot"}}}, offline ones with what they said last.
    A version that is not known counts neither way."""
    newest: dict[tuple[str, str], tuple[int, ...]] = {}
    said = [(sid, (st.get("summary") or {})) for sid, st in status.items()]
    for _sid, s in said:
        for what in ("firmware", "boot"):
            if s.get("model") and (v := _number(s.get(what))):
                newest[s["model"], what] = max(v, newest.get((s["model"], what), ()))
    return {sid for sid, s in said for what in ("firmware", "boot")
            if s.get("model") and (v := _number(s.get(what))) and v < newest[s["model"], what]}
