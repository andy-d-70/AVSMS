"""Two small VLAN functions: notes on VLANs, and a list of VLANs a user may see.

A note is one short text per VLAN, written by administrators, read by everybody who sees the VLAN.
A list ("1, 10-20, 100-120") limits a user to those VLANs: everything else is removed from what
the server sends - ports, VLAN lists, colours, changes, devices - not just hidden on screen.
Administrators are never limited; an empty list means no limit.
"""
from __future__ import annotations

import asyncio
import logging
import re
from functools import lru_cache
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import auth as authmod

log = logging.getLogger("switch_overview.vlanrules")

MAX_SPEC, MAX_NOTE, MAX_ENTRIES = 500, 200, 2000
PART = re.compile(r"^(\d{1,4})(?:-(\d{1,4}))?$")


@lru_cache(maxsize=512)          # read again on every request of a limited user; the sets are immutable
def parse(spec: str) -> frozenset[int] | None:
    """'1, 10-20' -> {1, 2000..2022}; empty -> None (no limit). ValueError says what is wrong."""
    spec = (spec or "").strip()
    if not spec:
        return None
    if len(spec) > MAX_SPEC:
        raise ValueError(f"at most {MAX_SPEC} characters")
    found: set[int] = set()
    for part in re.split(r"[,;\s]+", re.sub(r"\s*-\s*", "-", spec).strip(" ,;")):
        m = PART.match(part)
        if not m:
            raise ValueError(f"{part!r} is not a VLAN or a range like 10-20")
        low, high = int(m[1]), int(m[2] or m[1])
        if not (1 <= low <= high <= 4094):
            raise ValueError(f"{part!r}: VLANs are 1 to 4094, a range runs upwards")
        found.update(range(low, high + 1))
    return frozenset(found)


def expand(spec: str, groups_by_name: dict[str, frozenset[int]]) -> frozenset[int] | None:
    """Like parse() but also resolves VLAN group names (case-insensitive).
    Groups are looked up in groups_by_name (name.lower() → ids).
    Unknown tokens raise ValueError."""
    spec = (spec or "").strip()
    if not spec:
        return None
    if len(spec) > MAX_SPEC:
        raise ValueError(f"at most {MAX_SPEC} characters")
    found: set[int] = set()
    for raw in re.split(r"[,;]+", spec):
        part = raw.strip()
        if not part:
            continue
        m = PART.match(re.sub(r"\s*-\s*", "-", part))
        if m:
            low, high = int(m[1]), int(m[2] or m[1])
            if not (1 <= low <= high <= 4094):
                raise ValueError(f"{part!r}: VLANs are 1 to 4094, a range runs upwards")
            found.update(range(low, high + 1))
        else:
            vids = groups_by_name.get(part.lower())
            if vids is None:
                raise ValueError(f"{part!r} is not a VLAN, a range, or a known group name")
            found.update(vids)
    return frozenset(found) if found else None


def spec_of(vids: frozenset[int] | set[int]) -> str:
    """The shortest way to write a set: 1, 10-20."""
    out: list[list[int]] = []
    for v in sorted(vids):
        if out and v == out[-1][-1] + 1:
            out[-1].append(v)
        else:
            out.append([v])
    return ", ".join(str(r[0]) if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in out)


def limit_snapshot(snapshot: dict[str, Any] | None, allowed: frozenset[int]) -> None:
    """Removes, in place, every VLAN that is not allowed from one switch's data."""
    if not snapshot:
        return
    snapshot["vlans"] = {k: v for k, v in (snapshot.get("vlans") or {}).items() if k.isdigit() and int(k) in allowed}
    for port in snapshot.get("ports") or []:
        hidden = 0
        for how in ("untagged", "tagged"):
            have = port.get(how) or []
            port[how] = [v for v in have if v in allowed]
            hidden += len(have) - len(port[how])
        if port.get("pvid") not in allowed:
            port["pvid"] = None
        if hidden:
            port["vlans_hidden"] = hidden


def limit_summary(summary: dict[str, Any] | None, allowed: frozenset[int]) -> dict[str, Any] | None:
    """The compact per-port data of the site list: [port, fiber, state, untagged, tagged]."""
    if not summary or "panel" not in summary:
        return summary
    return {**summary, "panel": [[p[0], p[1], p[2], p[3] if p[3] in allowed else None, [v for v in p[4] if v in allowed]]
                                 for p in summary["panel"]]}


def limit_map(found: dict[Any, Any], allowed: frozenset[int] | None) -> dict[Any, Any]:
    if allowed is None:
        return found
    return {k: v for k, v in found.items() if str(k).isdigit() and int(k) in allowed}


def limit_changes(changes: list[dict[str, Any]], allowed: frozenset[int]) -> list[dict[str, Any]]:
    """A change that talks about VLANs stays only if every number in it is allowed (names with digits: hidden too)."""
    keep = []
    for c in changes:
        what = c.get("what") or ""
        if re.search(r"vlan|pvid", what, re.I):
            ids = [int(x) for x in re.findall(r"\d+", what)]
            if not ids or any(i not in allowed for i in ids):
                continue
        keep.append(c)
    return keep


class Limit(BaseModel):
    source: Literal["htpasswd", "local", "ldap", "oidc"]
    username: str = Field(max_length=64)
    spec: str = Field(max_length=MAX_SPEC)

    model_config = {"extra": "forbid"}


class Limits(BaseModel):
    users: list[Limit] = Field(max_length=MAX_ENTRIES)
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)

    model_config = {"extra": "forbid"}


class Note(BaseModel):
    vlan: int = Field(ge=1, le=4094)
    text: str = Field("", max_length=MAX_NOTE)

class VlanGroupBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    vlan_ids: list[int] = []
    description: str = Field("", max_length=400)

    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], admin, confirm, same_origin, require_user=None) -> None:
    async def listing() -> dict[str, Any]:
        found = await asyncio.to_thread(state["store"].vlan_limits_all)
        return {"users": [{"source": s, "username": u, "spec": spec} for (s, u), spec in sorted(found.items())]}

    @app.get("/api/vlan-limits")
    async def get_limits(user=Depends(admin)):
        return await listing()

    @app.post("/api/vlan-limits", dependencies=[Depends(same_origin)])
    async def set_limits(body: Limits, user=Depends(admin)):
        await confirm(user, body.own_password)
        groups_raw = await asyncio.to_thread(state["store"].vlan_groups_all)
        groups_by_name = {g["name"].lower(): frozenset(g["vlan_ids"]) for g in groups_raw}
        found: dict[tuple[str, str], str] = {}
        for l in body.users:
            name = l.username.strip()
            if not name or not name.isprintable():
                raise HTTPException(422, "a user name: printable characters, 1 to 64")
            try:
                vids = expand(l.spec, groups_by_name)
            except ValueError as exc:
                raise HTTPException(422, f"{name}: {exc}")
            if vids:
                # store the original spec (may contain group names); strip whitespace only
                found[(l.source, authmod.name_key(l.source, name))] = l.spec.strip()
        await asyncio.to_thread(state["store"].vlan_limits_replace, found)
        log.warning("user %s changed the VLAN lists: %d user(s) limited", user["username"], len(found))
        return await listing()

    @app.post("/api/vlan-notes", dependencies=[Depends(same_origin)])
    async def set_note(body: Note, user=Depends(admin)):
        text = " ".join(body.text.split())
        if text and not text.isprintable():
            raise HTTPException(422, "a note: printable characters only")
        await asyncio.to_thread(state["store"].vlan_note_set, body.vlan, text)
        log.info("user %s %s the note of VLAN %d", user["username"], "changed" if text else "removed", body.vlan)
        return {"vlan": body.vlan, "text": text}

    @app.get("/api/vlan-groups")
    async def get_vlan_groups(user=Depends(admin)):
        groups = await asyncio.to_thread(state["store"].vlan_groups_all)
        vlan_names = await asyncio.to_thread(state["store"].vlan_names_known)
        return {"groups": groups, "vlan_names": {str(k): v for k, v in vlan_names.items()}}

    @app.post("/api/vlan-groups", dependencies=[Depends(same_origin)])
    async def create_vlan_group(body: VlanGroupBody, user=Depends(admin)):
        bad = [v for v in body.vlan_ids if not (1 <= v <= 4094)]
        if bad:
            raise HTTPException(422, f"VLANs out of range 1-4094: {bad[:5]}")
        await asyncio.to_thread(state["store"].vlan_group_save, None, body.name.strip(), body.vlan_ids, body.description)
        return {"ok": True}

    @app.put("/api/vlan-groups/{gid}", dependencies=[Depends(same_origin)])
    async def update_vlan_group(gid: int, body: VlanGroupBody, user=Depends(admin)):
        bad = [v for v in body.vlan_ids if not (1 <= v <= 4094)]
        if bad:
            raise HTTPException(422, f"VLANs out of range 1-4094: {bad[:5]}")
        await asyncio.to_thread(state["store"].vlan_group_save, gid, body.name.strip(), body.vlan_ids, body.description)
        return {"ok": True}

    @app.delete("/api/vlan-groups/{gid}", dependencies=[Depends(same_origin)])
    async def delete_vlan_group(gid: int, user=Depends(admin)):
        await asyncio.to_thread(state["store"].vlan_group_delete, gid)
        return {"ok": True}

    if require_user:
        @app.get("/api/vlan-names")
        async def get_vlan_names(user=Depends(require_user)):
            """VLAN IDs+names+notes+types and VLAN group names for the find-as-you-type search box."""
            vlan_names, groups, notes, colors = await asyncio.gather(
                asyncio.to_thread(state["store"].vlan_names_known),
                asyncio.to_thread(state["store"].vlan_groups_all),
                asyncio.to_thread(state["store"].vlan_notes_all),
                asyncio.to_thread(state["store"].colors_get),
            )
            visible = (user or {}).get("vlans")   # frozenset or None
            vlans = []
            for vid, name in sorted(vlan_names.items()):
                if visible is not None and vid not in visible:
                    continue
                _, vtype = colors.get(vid, ("", ""))
                vlans.append({"id": vid, "name": name, "note": notes.get(vid, ""), "type": vtype})
            return {
                "vlans": vlans,
                "groups": [{"name": g["name"], "vlan_ids": g["vlan_ids"], "description": g["description"]} for g in groups],
            }
