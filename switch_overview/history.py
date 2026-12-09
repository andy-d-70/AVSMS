"""What changed between two polls of a switch: VLAN and port settings.

Link up/down, neighbours and counters are left out: in daily use they change all the time.
"""
from __future__ import annotations

from typing import Any

KEEP_DAYS = 90
KEEP_PER_SWITCH = 200
SHOWN = 50
MAX_PER_POLL = 100          # a restored configuration changes everything at once


def _ids(values) -> str:
    return ", ".join(str(v) for v in sorted(values)) or "none"


def _port(old: dict[str, Any], new: dict[str, Any], vlans: bool) -> list[str]:
    found = []
    if vlans:
        before, after = set(old.get("untagged") or []), set(new.get("untagged") or [])
        if before != after:
            found.append(f"untagged VLAN: {_ids(before)} → {_ids(after)}")
        elif old.get("pvid") != new.get("pvid"):
            found.append(f"PVID: {old.get('pvid')} → {new.get('pvid')}")
        before, after = set(old.get("tagged") or []), set(new.get("tagged") or [])
        if before != after:
            found.append("tagged VLANs: " + " ".join(
                [f"+{v}" for v in sorted(after - before)] + [f"−{v}" for v in sorted(before - after)]))
    if (old.get("alias") or "") != (new.get("alias") or ""):
        found.append(f"description: “{old.get('alias') or ''}” → “{new.get('alias') or ''}”")
    if old.get("admin") != new.get("admin"):
        found.append("port enabled" if new.get("admin") == "up" else "port disabled")
    return found


def bpdu_rises(old: dict[str, Any] | None, new: dict[str, Any], when: float) -> None:
    """Marks in `new` (in place) the ports whose BPDU counter rose since the last poll: stpx["bpdu_at"] = time of the last rise,
    carried over from the last snapshot while the counter stands still. A counter that fell (switch restarted) starts again."""
    before = {p.get("port"): (p.get("stpx") or {}) for p in (old or {}).get("ports") or []}
    for port in new.get("ports") or []:
        now, was = port.get("stpx"), before.get(port.get("port")) or {}
        if not now or not isinstance(now.get("bpdu"), int):
            continue
        if isinstance(was.get("bpdu"), int) and now["bpdu"] > was["bpdu"]:
            now["bpdu_at"] = when
        elif isinstance(was.get("bpdu"), int) and now["bpdu"] >= was["bpdu"] and was.get("bpdu_at"):
            now["bpdu_at"] = was["bpdu_at"]


def changes(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[int | None, str]]:
    """[(port or None for the switch itself, text)]"""
    if old.get("model") and new.get("model") and old["model"] != new["model"]:
        return [(None, f"model: {old['model']} → {new['model']}")]
    found: list[tuple[int | None, str]] = []
    was, now = old.get("vlans") or {}, new.get("vlans") or {}
    # an empty table is a failed read, not a switch without VLANs
    vlans = bool(was and now)
    if vlans:
        for vid in sorted(set(was) | set(now), key=int):
            if vid not in was:
                found.append((None, f"VLAN {vid} added {now[vid]}".strip()))
            elif vid not in now:
                found.append((None, f"VLAN {vid} removed {was[vid]}".strip()))
            elif was[vid] != now[vid]:
                found.append((None, f"VLAN {vid} renamed: “{was[vid]}” → “{now[vid]}”"))
    before = {p.get("port"): p for p in old.get("ports") or []}
    for port in new.get("ports") or []:
        other = before.get(port.get("port"))
        if other:
            found += [(port["port"], text) for text in _port(other, port, vlans)]
    return found[:MAX_PER_POLL]
