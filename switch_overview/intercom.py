"""Intercom: the in-app inbox. Users ask the administrators for something (one request, seen and
answered by all of them), administrators announce, and the server notes what happens to switches.
No chat: a request gets one answer. Approving a request for rights applies them at once."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import __version__, access, auth as authmod, config, features, journal, portlimits, routing, traps, vlanrules

log = logging.getLogger("switch_overview.intercom")

TOPICS = ("site", "vlan", "ports", "right", "feature", "otp", "other")
PROJECT = "https://github.com/andy-d-70/av-switch-management/"      # where reports may be taken
MESSAGE_DAYS = 30
MAX_OPEN = 20                # requests of one user that nobody has answered yet
MAX_PER_HOUR = 20
MAX_TEXT = 1000
SHOWN = 200
WARN_DAYS = 180              # keeping longer than this is pointed out


def days(settings: dict[str, str], key: str, default: int) -> int:
    try:
        return int(settings.get(key) or default)
    except ValueError:
        return default


def prune(store) -> None:
    store.messages_prune(time.time() - days(store.settings_get(), "message_days", MESSAGE_DAYS) * 86400)


def me_of(user: dict[str, Any]) -> tuple[str, str]:
    return user["source"], authmod.name_key(user["source"], user["username"])


def wanted_types(prefs: dict[str, Any], admin: bool) -> list[str]:
    """Never chosen: an administrator gets everything, a user what the one tick of before said."""
    if prefs["types"] is not None:
        return prefs["types"]
    return list(routing.SYSTEM_TYPES) if admin or prefs["system"] else []


def visible(store, cfg, user: dict[str, Any], alerted=None, types: list[str] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """-> (what this user's inbox holds, newest first, each with "new"), prefs. Blocking.
    alerted: for administrators, whether the columns of a message are theirs (routing.py).
    types: the system messages wanted, in place of the inbox choice of the user (for mail)."""
    source, name = me_of(user)
    prefs = store.intercom_prefs(source, name)
    wanted = types if types is not None else wanted_types(prefs, user["admin"])
    seen = access.view(cfg, user)
    sites = {s.id for s in seen.sites}
    groups = {g.casefold() for g in user.get("groups") or ()}
    found = []
    targets = None if user["admin"] else store.uplink_alerts_all()
    for m in store.messages_all():
        mine = m["source"] == source and m["username"] == name
        sw = seen.switch(m["switch_id"]) if m["switch_id"] else None
        ours = bool(user["admin"] and alerted and alerted(routing.columns_of(cfg, m, seen)))
        if m["kind"] == "system":
            want = m["topic"] in wanted
            if m["topic"] == "baseline" and not user["admin"]:
                continue
            if m["topic"] == "server":
                if not (user["admin"] and want and (ours or prefs["system"])):
                    continue
            elif m["topic"] == "discovered":
                if not (user["admin"] and want):
                    continue
            elif not sw:
                continue
            elif m["topic"] == "port":
                if user["admin"]:
                    if not want or m["meta"].get("cls") == "user" or not (ours or prefs["system"]):    # user ports: in the log
                        continue
                elif not traps.may_get(m, cfg, sw, user, targets, want):    # chosen uplinks and important ports arrive anyway
                    continue
                elif (sw.id in (user.get("ports") or {}) and m["meta"].get("port") not in user["ports"][sw.id]
                      and m["meta"].get("alias")):            # a chosen uplink, but not a port they may read
                    m["text"] = m["text"].replace(f" ({m['meta']['alias']})", "", 1)
            elif m["topic"] == "restart" and not user["admin"]:
                continue
            elif not (want and (ours or not user["admin"] or prefs["system"])):
                continue
        elif m["kind"] in ("request", "report"):
            if not (mine or user["admin"]) or m["status"] == "withdrawn":
                continue
        elif not (user["admin"] or m["to_kind"] == "all"
                  or (m["to_kind"] == "site" and m["to_name"] in sites)
                  or (m["to_kind"] == "user" and m["to_name"] == f"{source}:{name}")
                  or (m["to_kind"] == "group" and m["to_name"].casefold() in groups)):
            continue
        m["mine"] = mine
        site = cfg.site(sw.site_id if sw else m["site"]) if (sw or m["site"] in sites) else None
        m["site_name"] = cfg.label(site) if site else ""
        m["switch_name"] = sw.name if sw else ""
        news = m["changed"] > prefs["seen"]
        if m["kind"] in ("request", "report") and user["admin"]:
            # one shared item for all administrators: it stays new until one of them has answered it
            m["new"] = m["status"] == "open" and not mine and ours or mine and m["status"] != "open" and news
        elif m["kind"] in ("request", "report"):
            m["new"] = m["status"] != "open" and news
        elif m["kind"] == "system":
            m["new"] = news and (ours or not user["admin"])
        else:
            m["new"] = not mine and news
        key = f"{source}:{name}"
        m["acked"] = key in m["acks"]
        m["new"] = bool(m["new"]) and not m["acked"]
        # administrators see who has acknowledged; a user only their own, not who else reads along
        m["acks"] = [{"by": by, "at": at} for k, (by, at) in m["acks"].items() if user["admin"] or k == key]
        found.append(m)
    return found[:SHOWN], prefs


def unread(store, cfg, user: dict[str, Any], alerted=None) -> int:
    return sum(1 for m in visible(store, cfg, user, alerted)[0] if m["new"])


def text_of(raw: str, required: bool = True) -> str:
    text = "".join(c for c in raw if c.isprintable() or c == "\n").strip()
    if required and not text:
        raise HTTPException(422, "say in a few words what it is about")
    return text


class Ask(BaseModel):
    model_config = {"extra": "forbid"}
    topic: Literal["site", "vlan", "ports", "right", "feature", "otp", "other"]
    site: str = Field("", max_length=255)
    switch_id: str = Field("", max_length=255)
    text: str = Field(max_length=MAX_TEXT)


class Announce(BaseModel):
    model_config = {"extra": "forbid"}
    to: Literal["all", "site", "user", "group"]
    name: str = Field("", max_length=600)        # site id, "source:user" or group name
    text: str = Field(max_length=MAX_TEXT)


class Grant(BaseModel):
    """What an approval gives; only the fields of the request's topic count."""
    model_config = {"extra": "forbid"}
    sites: list[str] = Field(default_factory=list, max_length=1000)
    switch_id: str = Field("", max_length=255)
    ports: str = Field("", max_length=200)
    vlans: str = Field("", max_length=500)
    role: str = Field("", max_length=64)
    features: list[str] = Field(default_factory=list, max_length=10)


class Approve(BaseModel):
    model_config = {"extra": "forbid"}
    give: Grant = Field(default_factory=Grant)
    answer: str = Field("", max_length=MAX_TEXT)


class Report(BaseModel):
    model_config = {"extra": "forbid"}
    topic: Literal["bug", "feature"]
    title: str = Field(max_length=120)
    text: str = Field(max_length=4000)
    page: str = Field("", max_length=100)
    browser: str = Field("", max_length=200)
    security: bool = False


class Answer(BaseModel):
    model_config = {"extra": "forbid"}
    action: Literal["deny", "accept", "done", "sent"]
    answer: str = Field("", max_length=MAX_TEXT)
    link: str = Field("", max_length=300)           # sent: the issue at the project


class Picked(BaseModel):
    model_config = {"extra": "forbid"}
    ids: list[int] = Field(min_length=1, max_length=500)


class Prefs(BaseModel):
    model_config = {"extra": "forbid"}
    system: bool | None = None                  # administrators: the warnings assigned to others too
    types: list[Literal[routing.SYSTEM_TYPES]] | None = Field(None, max_length=20)
    mail: list[Literal[routing.MAIL_TYPES]] | None = Field(None, max_length=20)


class Keeping(BaseModel):
    model_config = {"extra": "forbid"}
    message_days: int = Field(ge=1, le=3650)
    journal_days: int = Field(ge=1, le=3650)
    history_days: int = Field(ge=1, le=3650)
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


def join(old: str, new: str) -> str:
    return ", ".join(p for p in (old.strip(), new.strip()) if p)


def apply(store, cfg, asked: dict[str, Any], give: Grant) -> str:
    """Give the requester what was approved. -> what was done, for journal and requester. Blocking."""
    source, name, topic = asked["source"], asked["username"], asked["topic"]
    wanted = [s for s in give.sites if cfg.site(s)]
    groups_by_name = {g["name"].lower(): frozenset(g["vlan_ids"]) for g in store.vlan_groups_all()}

    def check_vlans(spec: str) -> None:
        try:
            vlanrules.expand(spec, groups_by_name)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    if topic == "site":
        if not wanted:
            raise HTTPException(422, "choose at least one site")
        store.sites_set(source, name, sorted(store.sites_of(source, name) | set(wanted)))
        return "sites: " + ", ".join(cfg.label(cfg.site(s)) for s in wanted)
    if topic == "vlan":
        have = store.vlan_limit_of(source, name)
        if not have:
            raise HTTPException(409, "this user has no VLAN list: they see all VLANs already")
        if not give.vlans.strip():
            raise HTTPException(422, "which VLANs?")
        check_vlans(join(have, give.vlans))
        store.vlan_limit_set(source, name, join(have, give.vlans))
        return f"VLANs: {give.vlans.strip()}"
    if topic == "ports":
        if not cfg.switch(give.switch_id):
            raise HTTPException(422, "choose a switch")
        try:
            numbers = config.parse_ports(give.ports.strip())
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if not numbers or not all(1 <= n <= 1024 for n in numbers):
            raise HTTPException(422, "ports are numbers from 1, e.g. 1-12, 14")
        check_vlans(give.vlans)
        rows = store.port_limits_all()
        user = {"source": source, "username": name, "groups": asked["groups"], "teams": store.teams_of(source, name)}
        # without a restriction they see every port: adding one would take away, not give
        if give.switch_id not in portlimits.compile_for(rows, user, None, groups_by_name):
            raise HTTPException(409, "this user has no port restriction on this switch: they see all its ports")
        own = next((r for r in rows if r["switch_id"] == give.switch_id and r["source"] == source
                    and r["subject"] == name and not r["grp"]), None)
        ports = join(own["ports"] if own else "", give.ports)
        # no VLANs named means all of them: keep that, on either side
        vlans = give.vlans.strip() if not own else join(own["vlans"], give.vlans) if own["vlans"] and give.vlans.strip() else ""
        store.port_limit_set(give.switch_id, source, name, False, ports, vlans)
        return f"{cfg.switch(give.switch_id).name}: ports {give.ports.strip()}, VLANs {give.vlans.strip() or 'all'}"
    if topic == "right":
        if give.role not in [r["name"] for r in store.roles_all()]:
            raise HTTPException(422, "choose a role")
        if not wanted:
            raise HTTPException(422, "choose at least one site")
        have = next((g["sites"] for g in store.grants_all() if (g["kind"], g["source"], g["name"], g["role"])
                     == ("user", source, name, give.role)), [])
        store.grant_set("user", source, name, give.role, sorted(set(have) | set(wanted)))
        return f"role {give.role}: " + ", ".join(cfg.label(cfg.site(s)) for s in wanted)
    if topic == "feature":
        chosen = [f for f in give.features if f in features.NAMES]
        if not chosen:
            raise HTTPException(422, "choose a feature")
        have = features.load(store.settings_get()).get(f"{source}:{name}", [])
        features.put(store, source, name, [*have, *chosen])
        return "features: " + ", ".join(chosen)
    if topic == "otp":
        if source not in authmod.OTP_SOURCES:
            raise HTTPException(422, "single sign-on users get their second factor from the provider")
        store.otp_reset(source, name, 0)
        store.session_delete_user(source, name)
        return "one-time password reset"
    raise HTTPException(422, "there is nothing to apply: accept it, and mark it done when it is")


def register(app: FastAPI, state: dict[str, Any], cfg, admin, confirm, same_origin, require_user, everyone, listed) -> None:
    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    def shown(m: dict[str, Any]) -> dict[str, Any]:
        return {k: m[k] for k in ("id", "at", "changed", "kind", "source", "username", "to_kind", "to_name", "topic",
                                  "site", "site_name", "switch_id", "switch_name", "text", "status", "decided_by",
                                  "answer", "done", "mine", "new", "meta", "acks", "acked")}

    def inbox_of(user: dict[str, Any]):
        alerted = routing.alerts_for(state["store"], cfg, state["auth"], listed, user) if user["admin"] else None
        return visible(state["store"], cfg, user, alerted)

    state["unread"] = lambda user: sum(1 for m in inbox_of(user)[0] if m["new"])

    async def listing(user: dict[str, Any]) -> dict[str, Any]:
        found, prefs = await run(inbox_of, user)
        return {"items": [shown(m) for m in found], "system": prefs["system"],
                "types": wanted_types(prefs, user["admin"]), "mail": prefs["mail"],
                "can_mail": bool(await run(routing.own_address, state["store"], *me_of(user)))}

    async def pending(message_id: int, *states: str) -> dict[str, Any]:
        for m in await run(state["store"].messages_all):
            if m["id"] == message_id and m["kind"] in ("request", "report"):
                if m["status"] not in states:
                    raise HTTPException(409, "somebody has answered this request already")
                return m
        raise HTTPException(404, "this request is gone")

    @app.get("/api/intercom")
    async def inbox(user=Depends(require_user)):
        await run(prune, state["store"])
        return await listing(user)

    @app.post("/api/intercom/requests", dependencies=[Depends(same_origin)])
    async def ask(body: Ask, request: Request, user=Depends(require_user)):
        if user["admin"]:
            raise HTTPException(422, "administrators have nobody to ask")
        source, name = me_of(user)
        store = state["store"]
        seen = access.view(cfg, user)          # only what the user can see may be named
        site = body.site if any(s.id == body.site for s in seen.sites) else ""
        sw = seen.switch(body.switch_id) if body.switch_id else None
        open_, recent = await run(store.requests_of, source, name, time.time() - 3600)
        if open_ >= MAX_OPEN or recent >= MAX_PER_HOUR:
            raise HTTPException(429, "you have many requests waiting: give the administrators a moment")
        await run(store.message_add, {"kind": "request", "source": source, "username": name, "to_kind": "admins",
                                      "topic": body.topic, "site": sw.site_id if sw else site,
                                      "switch_id": sw.id if sw else "", "text": text_of(body.text),
                                      "status": "open", "groups": json.dumps(user.get("groups") or [])})
        request.state.journal_detail = body.topic
        log.info("user %s asked the administrators (%s)", user["username"], body.topic)
        return await listing(user)

    @app.post("/api/intercom/reports", dependencies=[Depends(same_origin)])
    async def report(body: Report, request: Request, user=Depends(require_user)):
        source, name = me_of(user)
        store = state["store"]
        open_, recent = await run(store.requests_of, source, name, time.time() - 3600)
        if open_ >= MAX_OPEN or recent >= MAX_PER_HOUR:
            raise HTTPException(429, "you have many requests waiting: give the administrators a moment")
        meta = {"title": " ".join(text_of(body.title).split()), "page": text_of(body.page, False),
                "browser": text_of(body.browser, False), "version": __version__, "security": body.security}
        await run(store.message_add, {"kind": "report", "source": source, "username": name, "to_kind": "admins",
                                      "topic": body.topic, "text": text_of(body.text), "status": "open",
                                      "meta": json.dumps(meta)})
        request.state.journal_detail = body.topic
        return await listing(user)

    @app.post("/api/intercom/announce", dependencies=[Depends(same_origin)])
    async def announce(body: Announce, request: Request, user=Depends(admin)):
        name = body.name.strip()
        if body.to == "site" and not cfg.site(name):
            raise HTTPException(422, "unknown site")
        if body.to == "user" and name not in {f"{u['source']}:{u['username']}" for u in await everyone()}:
            raise HTTPException(422, "unknown user")
        if body.to == "group" and not name:
            raise HTTPException(422, "which group?")
        source, me = me_of(user)
        await run(state["store"].message_add, {"kind": "announce", "source": source, "username": me,
                                               "to_kind": body.to, "to_name": "" if body.to == "all" else name,
                                               "site": name if body.to == "site" else "", "text": text_of(body.text)})
        request.state.journal_detail = f"to {body.to} {name[:80]}".strip()
        return await listing(user)

    async def settle(message_id: int, before: tuple[str, ...], status: str, user: dict[str, Any], answer: str,
                     done: str = "") -> None:
        if not await run(state["store"].message_status, message_id, before, status, user["username"], answer, done):
            raise HTTPException(409, "somebody has answered this request already")

    @app.post("/api/intercom/{message_id}/approve", dependencies=[Depends(same_origin)])
    async def approve(message_id: int, body: Approve, request: Request, user=Depends(admin)):
        asked = await pending(message_id, "open", "accepted")
        if asked["kind"] != "request":
            raise HTTPException(422, "there is nothing to apply: accept it, and mark it done when it is")
        answer = text_of(body.answer, False)
        # claim it first: two administrators must not apply it twice
        await settle(message_id, (asked["status"],), "approved", user, answer)
        try:
            done = await run(apply, state["store"], cfg, asked, body.give)
        except BaseException:
            await run(state["store"].message_status, message_id, ("approved",), asked["status"], "", "", "")
            raise
        await run(state["store"].message_status, message_id, ("approved",), "approved", user["username"], answer, done)
        request.state.journal_detail = f"{asked['source']}/{asked['username']}: approved, {done}"
        log.warning("user %s approved a request of %s user %s: %s", user["username"], asked["source"],
                    asked["username"], done)
        return await listing(user)

    @app.post("/api/intercom/{message_id}/answer", dependencies=[Depends(same_origin)])
    async def reply(message_id: int, body: Answer, request: Request, user=Depends(admin)):
        before = {"done": ("accepted",), "deny": ("open", "accepted"), "accept": ("open",),
                  "sent": ("open", "accepted")}[body.action]
        asked = await pending(message_id, *before)
        status = {"deny": "denied", "accept": "accepted", "done": "done", "sent": "sent"}[body.action]
        link = body.link.strip()
        if link and not (body.action == "sent" and link.startswith(PROJECT) and link.isprintable() and " " not in link):
            raise HTTPException(422, "the link is one to the project on GitHub")
        if body.action == "sent" and asked["kind"] != "report":
            raise HTTPException(422, "only reports go to the project")
        await settle(message_id, (asked["status"],), status, user, text_of(body.answer, False), link)
        request.state.journal_detail = f"{asked['source']}/{asked['username']}: {status}"
        return await listing(user)

    async def remove(found: dict[str, Any], user: dict[str, Any]) -> None:
        if not user["admin"] and found["kind"] in ("request", "report"):
            # kept, unseen, until it expires: taking back and asking again counts too
            await run(state["store"].message_status, found["id"], (found["status"],), "withdrawn", "", "", "")
        else:
            await run(state["store"].message_delete, found["id"])

    def may_remove(found: dict[str, Any] | None, user: dict[str, Any]) -> bool:
        return bool(found) and bool(user["admin"] or (found["source"], found["username"]) == me_of(user) and found["status"] != "withdrawn")

    # several at once: the same rights as for one; what is gone or not allowed is passed over
    @app.post("/api/intercom/bulk/ack", dependencies=[Depends(same_origin)])
    async def acknowledge_many(body: Picked, user=Depends(require_user)):
        source, name = me_of(user)
        listed = {m["id"] for m in (await run(inbox_of, user))[0] if not m["acked"]} & set(body.ids)
        await run(state["store"].messages_ack, listed, f"{source}:{name}", user["username"])
        return await listing(user)

    @app.post("/api/intercom/bulk/delete", dependencies=[Depends(same_origin)])
    async def delete_many(body: Picked, request: Request, user=Depends(require_user)):
        wanted = set(body.ids)
        chosen = [m for m in await run(state["store"].messages_all) if m["id"] in wanted and may_remove(m, user)]
        withdrawn = [m["id"] for m in chosen if not user["admin"] and m["kind"] in ("request", "report")]
        await run(state["store"].messages_remove, [m["id"] for m in chosen if m["id"] not in withdrawn], withdrawn)
        request.state.journal_detail = f"{len(chosen)} message{'' if len(chosen) == 1 else 's'}"
        return await listing(user)

    @app.post("/api/intercom/{message_id}/ack", dependencies=[Depends(same_origin)])
    async def acknowledge(message_id: int, user=Depends(require_user)):
        if not any(m["id"] == message_id for m in (await run(inbox_of, user))[0]):
            raise HTTPException(404, "this message is gone")
        source, name = me_of(user)
        await run(state["store"].message_ack, message_id, f"{source}:{name}", user["username"])
        return await listing(user)

    @app.post("/api/intercom/{message_id}/delete", dependencies=[Depends(same_origin)])
    async def delete(message_id: int, request: Request, user=Depends(require_user)):
        found = next((m for m in await run(state["store"].messages_all) if m["id"] == message_id), None)
        if not may_remove(found, user):
            raise HTTPException(404, "this message is gone")
        await remove(found, user)
        request.state.journal_detail = f"{found['kind']} of {found['source']}/{found['username']}"
        return await listing(user)

    @app.post("/api/intercom/read", dependencies=[Depends(same_origin)])
    async def read(user=Depends(require_user)):
        await run(state["store"].intercom_seen, *me_of(user))
        return {"ok": True}

    @app.post("/api/intercom/prefs", dependencies=[Depends(same_origin)])
    async def prefs(body: Prefs, user=Depends(require_user)):
        if body.system is not None:
            await run(state["store"].intercom_system, *me_of(user), body.system)
        for column, types in (("types", body.types), ("mail", body.mail)):
            if types is not None:
                kept = [t for t in dict.fromkeys(types) if user["admin"] or t not in routing.ADMIN_TYPES]
                await run(state["store"].intercom_choose, *me_of(user), column, kept)
        return await listing(user)

    def keeping() -> dict[str, Any]:
        settings = state["store"].settings_get()
        return {"message_days": days(settings, "message_days", MESSAGE_DAYS), "journal_days": journal.keep_days(state["store"]),
                "history_days": state["store"].history_days(), "client_days": cfg.client_search_days,
                "warn_days": WARN_DAYS}

    @app.get("/api/retention")
    async def retention(user=Depends(admin)):
        return await run(keeping)

    @app.post("/api/retention", dependencies=[Depends(same_origin)])
    async def set_retention(body: Keeping, request: Request, user=Depends(admin)):
        await confirm(user, body.own_password)         # keeping shorter deletes
        store = state["store"]
        await run(store.settings_set, {"message_days": str(body.message_days), "journal_days": str(body.journal_days),
                                       "history_days": str(body.history_days)})
        for tidy in (prune, journal.prune):
            await run(tidy, store)
        await run(store.changes_prune, time.time() - body.history_days * 86400)
        request.state.journal_detail = (f"messages {body.message_days} d, journal {body.journal_days} d, "
                                        f"change history {body.history_days} d")
        log.warning("user %s set how long data is kept: %s", user["username"], request.state.journal_detail)
        return await run(keeping)
