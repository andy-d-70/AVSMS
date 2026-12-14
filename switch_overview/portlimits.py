"""Port restrictions: on one switch, a user (or the members of a directory group) works with some
ports only, and with some VLANs there.

No restriction for a switch: all its ports, limited by the user's VLAN list as everywhere. With
one or more (their own and their groups', which add up): the named ports, each with the VLANs
given for it. What that means for what the browser gets: access.restrict(). Administrators are
never restricted. A restriction only narrows; the right to see the switch comes from the sites.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod
from . import config, vlanrules

log = logging.getLogger("switch_overview.portlimits")

MAX_PORTS_SPEC = 200
MAX_PER_SWITCH = 100


def compile_for(rows: list[dict[str, Any]], user: dict[str, Any], own_vlans: frozenset[int] | None,
                groups_by_name: dict[str, frozenset[int]]) -> dict[str, dict[int, frozenset[int] | None]]:
    """{switch id: {port: VLANs usable there (None = all)}} for the restrictions that fit this user.
    own_vlans: the user's VLAN list, which narrows every restriction further."""
    source, name = user["source"], authmod.name_key(user["source"], user["username"])
    groups = {g.casefold() for g in user.get("groups") or ()}
    found: dict[str, dict[int, frozenset[int] | None]] = {}
    teams = user.get("teams") or ()
    for row in rows:
        if row["source"] == "team":
            if row["subject"] not in teams:
                continue
        elif row["source"] != source:
            continue
        elif (row["subject"].casefold() not in groups) if row["grp"] else (row["subject"] != name):
            continue
        ports = found.setdefault(row["switch_id"], {})      # even a damaged entry restricts
        try:
            numbers = config.parse_ports(row["ports"]) or ()
            vids = vlanrules.expand(row["vlans"], groups_by_name)
        except ValueError:
            continue
        if own_vlans is not None:
            vids = own_vlans if vids is None else vids & own_vlans
        for port in numbers:
            if port not in ports:
                ports[port] = vids
            elif ports[port] is not None:
                ports[port] = None if vids is None else ports[port] | vids
    return found


class Entry(BaseModel):
    model_config = {"extra": "forbid"}
    switch_id: str = Field(min_length=1, max_length=255)
    source: Literal["htpasswd", "local", "ldap", "oidc", "team"]
    subject: str = Field(min_length=1, max_length=512)      # a user name, or a group (may be a long LDAP DN)
    group: bool = False
    ports: str = Field("", max_length=MAX_PORTS_SPEC)       # "" removes the entry
    vlans: str = Field("", max_length=vlanrules.MAX_SPEC)   # "" = no VLAN restriction of its own


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, same_origin) -> None:
    async def listing(switch_id: str) -> dict[str, Any]:
        rows = await asyncio.to_thread(state["store"].port_limits_all)
        return {"limits": [{"source": r["source"], "subject": r["subject"], "group": bool(r["grp"]),
                            "ports": r["ports"], "vlans": r["vlans"]} for r in rows if r["switch_id"] == switch_id]}

    @app.get("/api/port-limits/{switch_id}")
    async def shown(switch_id: str, user=Depends(admin)):
        return await listing(switch_id)

    @app.post("/api/port-limits", dependencies=[Depends(same_origin)])
    async def save(body: Entry, request: Request, user=Depends(admin)):
        if not cfg.switch(body.switch_id):
            raise HTTPException(404, "unknown switch")
        if body.source == "team":
            if not body.group:
                raise HTTPException(422, "a team is a group")
            if body.ports and body.subject not in [str(t["id"]) for t in await asyncio.to_thread(state["store"].teams_all)]:
                raise HTTPException(422, "unknown team")
        elif body.group and body.source not in ("ldap", "oidc"):
            raise HTTPException(422, "groups come from the directory or single sign-on")
        subject = body.subject.strip() if body.group else authmod.name_key(body.source, body.subject.strip())
        if not subject or not subject.isprintable():
            raise HTTPException(422, "a name: printable characters only")
        ports, vlans = body.ports.strip(), body.vlans.strip()
        store = state["store"]
        if ports:
            groups = await asyncio.to_thread(store.vlan_groups_all)
            try:
                numbers = config.parse_ports(ports)
                if not numbers or not all(1 <= n <= 1024 for n in numbers):
                    raise ValueError("ports are numbers from 1, e.g. 1-12, 14")
                vlanrules.expand(vlans, {g["name"].lower(): frozenset(g["vlan_ids"]) for g in groups})
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            have = (await listing(body.switch_id))["limits"]
            if len(have) >= MAX_PER_SWITCH:
                raise HTTPException(422, f"at most {MAX_PER_SWITCH} restrictions per switch")
        await asyncio.to_thread(store.port_limit_set, body.switch_id, body.source, subject, body.group, ports, vlans)
        request.state.journal_detail = (f"{body.switch_id}: {'group ' if body.group else ''}{body.source}/{subject[:64]} "
                                        + (f"ports {ports}, VLANs {vlans or 'all'}" if ports else "removed"))
        log.warning("user %s changed a port restriction: %s", user["username"], request.state.journal_detail)
        return await listing(body.switch_id)
