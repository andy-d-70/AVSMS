"""Who is alerted about what: one grid, set by the administrators. Rows are the administrators and
a Microsoft Teams channel, columns are requests, the switch warnings of each site and the server's
warnings. A column nobody has ticked goes to whoever has ticked "everything else"; if nobody has,
all administrators get it in the Intercom. Nothing is hidden by it: it only says who is alerted."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.parse
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod, mail, netaccess, settings

log = logging.getLogger("switch_overview.routing")

TEAMS, REST, KEEP = "teams", "rest", "__keep__"
EVERY_S = 60                 # how often new messages are sent on
REPEAT_S = 3600              # the same switch and event again: not mailed for this long
MAX_LINES = 30               # in one mail or Teams post
TOPICS = {"site": "access to a site", "vlan": "a VLAN", "ports": "ports on a switch", "right": "a right on a site",
          "feature": "Vendors or Inventory", "otp": "a reset of the one-time password", "other": "something else"}


def load(values: dict[str, str]) -> dict[str, Any]:
    try:
        stored = json.loads(values.get("routing") or "{}")
    except ValueError:
        stored = {}
    return {"rows": stored.get("rows") or {}, "teams": stored.get("teams") or ""}


def key_of(source: str, username: str) -> str:
    return f"{source}:{authmod.name_key(source, username)}"


def seen_admins(values: dict[str, str]) -> set[str]:
    try:
        return set(json.loads(values.get("seen_admins") or "[]"))
    except ValueError:
        return set()


def admin_keys(store, cfg, auth, listed) -> set[str]:
    """Every account known to administer: by role, by config.yaml, or seen with a directory
    group that makes it one. Blocking."""
    users = [(u["source"], u["username"], u["role"]) for u in store.user_all()]
    users += [("htpasswd", n, "") for n in auth.htpasswd.names()]
    found = {key_of(s, n) for s, n, role in users
             if role == "admin" or listed({"source": s, "username": n}, cfg.admins)}
    return found | seen_admins(store.settings_get())


def columns_of(cfg, m: dict[str, Any], seen=None) -> list[str]:
    """The column a message falls in; a subsite without ticks of its own counts as its parent."""
    if m["kind"] in ("request", "report"):
        return ["requests"]
    if m["kind"] != "system":
        return []
    if m["topic"] == "server":
        return ["server"]
    if m["topic"] == "port" and m["meta"].get("cls") == "user":
        return []                # a user's own port: administrators have it in the event log
    sw = (seen or cfg).switch(m["switch_id"])
    site = cfg.site(sw.site_id) if sw else None
    if not site:
        return []
    return [f"site:{i}" for i in (site.id, getattr(site, "parent", None)) if i]


def resolve(routing: dict[str, Any], columns: list[str], admins: set[str]) -> tuple[set[str], bool]:
    """-> (who is alerted, whether nobody was chosen and so all administrators are)."""
    for column in [*columns, REST]:
        found = {k for k, row in routing["rows"].items()
                 if column in row.get("cols", ()) and (k == TEAMS or k in admins)}
        if found:
            return found, False
    return set(admins), True


def alerts_for(store, cfg, auth, listed, user: dict[str, Any]) -> Callable[[list[str]], bool]:
    """For one administrator: is a message in these columns for them? Blocking."""
    routing = load(store.settings_get())
    me = key_of(user["source"], user["username"])
    admins = admin_keys(store, cfg, auth, listed) | {me}
    return lambda columns: bool(columns) and me in resolve(routing, columns, admins)[0]


def note_server(store, warnings: list[tuple[str, str]]) -> None:
    """A server warning that was not there before becomes a system message."""
    values = store.settings_get()
    try:
        known = set(json.loads(values.get("server_seen") or "[]"))
    except ValueError:
        known = set()
    for key, text in warnings:
        if key not in known:
            store.message_add({"kind": "system", "topic": "server", "text": text[:300]})
    store.settings_set({"server_seen": json.dumps(sorted(k for k, _ in warnings)) if warnings else ""})


def line(cfg, m: dict[str, Any]) -> str:
    sw = cfg.switch(m["switch_id"]) if m["switch_id"] else None
    site = cfg.site(sw.site_id if sw else m["site"]) if (sw or m["site"]) else None
    where = " (".join(filter(None, (sw.name if sw else "", cfg.label(site) if site else ""))) + (")" if sw and site else "")
    text = " ".join(m["text"].split())[:300]
    if m["kind"] == "request":
        return f"{m['username']} asks for {TOPICS.get(m['topic'], m['topic'])}{f' [{where}]' if where else ''}: {text}"
    if m["kind"] == "report":
        return (f"{m['username']} reports {'a bug' if m['topic'] == 'bug' else 'a missing feature'}: "
                f"{m['meta'].get('title', '')}")
    if m["topic"] == "offline":
        return f"{where} stopped answering"
    if m["topic"] == "online":
        return f"{where} answers again"
    if m["topic"] == "restart":
        return f"{where} restarted"
    return f"{where}: {text}" if where else text


def card(title: str, lines: list[str]) -> bytes:
    """The Adaptive Card a Teams 'Workflows' webhook expects."""
    # TextBlocks read Markdown: what somebody typed must not turn into a link with another name
    body = [{"type": "TextBlock", "text": title, "weight": "Bolder", "wrap": True},
            *({"type": "TextBlock", "text": t.replace("](", "] ("), "wrap": True} for t in lines)]
    return json.dumps({"type": "message", "attachments": [{
        "contentType": "application/vnd.microsoft.card.adaptive",
        "content": {"type": "AdaptiveCard", "version": "1.4", "body": body}}]}).encode()


def post_teams(url: str, title: str, lines: list[str]) -> None:
    try:
        netaccess.ensure_public(urllib.parse.urlsplit(url).hostname or "")      # also when it was saved long ago
    except ValueError as exc:
        raise mail.MailError(str(exc)) from None
    mail._post(url, card(title, lines), {"Content-Type": "application/json"})


def teams_url(cfg, routing: dict[str, Any]) -> str:
    if not routing["teams"]:
        return ""
    try:
        return settings.unseal(cfg.database, routing["teams"]).get("url", "")
    except Exception:               # another otp.key: it has to be typed again
        log.warning("the Teams webhook cannot be read (otp.key changed): enter it again")
        return ""


class Sender:
    """Sends what is new, one mail or post per recipient and round."""

    def __init__(self, state: dict[str, Any], cfg, listed):
        self.state, self.cfg, self.listed = state, cfg, listed
        self.sent: dict[tuple, float] = {}
        self.task: asyncio.Task | None = None

    def batches(self) -> list[tuple[str, str, list[str]]]:
        """-> [(kind mail|teams, address or url, lines)]; moves the pointer on. Blocking."""
        store = self.state["store"]
        values = store.settings_get()
        last = store.message_last()
        start = values.get("routing_sent")
        if start is None or not start.isdigit() or int(start) > last:
            store.settings_set({"routing_sent": str(last)})
            return []
        new = [m for m in store.messages_all() if m["id"] > int(start)]
        if not new:
            return []
        store.settings_set({"routing_sent": str(last)})      # first: a failure is not repeated for ever
        routing, now = load(values), time.time()
        mail_on = mail.load(values.get("mail"))["method"] != "off"
        admins = admin_keys(store, self.cfg, self.state["auth"], self.listed)
        self.sent = {k: t for k, t in self.sent.items() if now - t < REPEAT_S}
        lines: dict[str, list[str]] = {}
        for m in sorted(new, key=lambda m: m["id"]):
            columns = columns_of(self.cfg, m)
            if not columns or m["status"] == "withdrawn":
                continue
            found, everybody = resolve(routing, columns, admins)
            if everybody:                           # nobody chosen: the Intercom only
                continue
            for key in found:
                if m["kind"] == "system" and m["topic"] != "port":      # ports: the delay and "unstable" limit them
                    what = (key, m["switch_id"], m["topic"], m["text"])
                    if what in self.sent:
                        continue
                    self.sent[what] = now
                lines.setdefault(key, []).append(line(self.cfg, m))
        out = []
        for key, found in lines.items():
            more = len(found) - MAX_LINES
            found = found[:MAX_LINES] + ([f"and {more} more"] if more > 0 else [])
            row = routing["rows"][key]
            if key == TEAMS:
                if url := teams_url(self.cfg, routing):
                    out.append(("teams", url, found))
            elif mail_on and row.get("mail") and row.get("address"):
                out.append(("mail", row["address"], found))
        return out

    async def deliver(self, kind: str, target: str, lines: list[str]) -> None:
        title = f"AVSMS: {len(lines)} new message{'s' if len(lines) != 1 else ''}"
        if kind == "teams":
            await asyncio.to_thread(self.state.get("teams") or post_teams, target, title, lines)
            return
        values = mail.load((await asyncio.to_thread(self.state["store"].settings_get)).get("mail"))
        text = "\n".join(lines) + f"\n\n{values['base_url']}/#/intercom\n"
        await asyncio.to_thread(self.state.get("mail") or mail.send, values, target, title, text)

    async def round(self) -> None:
        if self.cfg.demo:
            return
        for kind, target, lines in await asyncio.to_thread(self.batches):
            try:
                await self.deliver(kind, target, lines)
            except mail.MailError as exc:
                log.warning("alert by %s not sent: %s", kind, exc)

    async def _loop(self) -> None:
        while True:
            try:
                await self.round()
            except Exception:       # a failed round must not end the others
                log.exception("sending alerts failed")
            await asyncio.sleep(EVERY_S)

    async def start(self) -> None:
        await self.round()          # sets the pointer before anything new can arrive
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


class Row(BaseModel):
    model_config = {"extra": "forbid"}
    key: str = Field(min_length=1, max_length=600)
    cols: list[str] = Field(default_factory=list, max_length=600)
    mail: bool = False
    address: str = Field("", max_length=254)


class Grid(BaseModel):
    model_config = {"extra": "forbid"}
    rows: list[Row] = Field(max_length=500)
    teams_url: str = Field("", max_length=2000)
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


def register(app: FastAPI, state: dict[str, Any], cfg, admin, confirm, same_origin, listed, everyone) -> None:
    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    def columns() -> list[dict[str, str]]:
        return [{"id": "requests", "label": ""}, *({"id": f"site:{s.id}", "label": cfg.label(s)} for s in cfg.sites),
                {"id": "server", "label": ""}, {"id": REST, "label": ""}]

    async def grid() -> dict[str, Any]:
        values = await run(state["store"].settings_get)
        routing, admins = load(values), await run(admin_keys, state["store"], cfg, state["auth"], listed)
        names = {key_of(u["source"], u["username"]): u["username"] for u in await everyone()}
        rows = [{"key": k, "name": names.get(k, k.partition(":")[2]),
                 "cols": routing["rows"].get(k, {}).get("cols", []), "mail": bool(routing["rows"].get(k, {}).get("mail")),
                 "address": routing["rows"].get(k, {}).get("address", "")}
                for k in sorted(admins, key=lambda k: k.partition(":")[2])]
        return {"columns": columns(), "rows": rows, "keep": KEEP,
                "teams": {"cols": routing["rows"].get(TEAMS, {}).get("cols", []), "set": bool(routing["teams"])},
                "mail_ready": mail.load(values.get("mail"))["method"] != "off"}

    @app.get("/api/routing")
    async def shown(user=Depends(admin)):
        return await grid()

    @app.post("/api/routing", dependencies=[Depends(same_origin)])
    async def save(body: Grid, request: Request, user=Depends(admin)):
        await confirm(user, body.own_password)          # it decides where messages are sent
        store = state["store"]
        values = await run(store.settings_get)
        old, admins = load(values), await run(admin_keys, store, cfg, state["auth"], listed)
        known = {c["id"] for c in columns()}
        rows: dict[str, Any] = {}
        for row in body.rows:
            if row.key != TEAMS and row.key not in admins:
                raise HTTPException(422, "only administrators and Teams can be alerted")
            address = row.address.strip()
            if address and not mail.valid_address(address):
                raise HTTPException(422, "this is not a mail address")
            if row.mail and not address:
                raise HTTPException(422, "a mail address is needed to alert by mail")
            cols = [c for c in dict.fromkeys(row.cols) if c in known]
            if cols or address:
                rows[row.key] = {"cols": cols, "mail": row.mail, "address": address}
        url, sealed = body.teams_url.strip(), old["teams"]
        if url != KEEP:
            if url:
                parsed = urllib.parse.urlsplit(url)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or not url.isprintable() or " " in url:
                    raise HTTPException(422, "the Teams webhook is an https address")
                try:
                    await run(netaccess.ensure_public, parsed.hostname)
                except ValueError:
                    raise HTTPException(422, "the Teams webhook must be a public address that can be looked up (internal addresses are refused)") from None
                sealed = settings.seal(cfg.database, {"url": url})
            else:
                sealed = ""
        await run(store.settings_set, {"routing": json.dumps({"rows": rows, "teams": sealed}) if rows or sealed else ""})
        request.state.journal_detail = f"{len(rows)} recipient(s)"
        log.warning("user %s changed who is alerted", user["username"])
        return await grid()

    @app.post("/api/routing/test", dependencies=[Depends(same_origin)])
    async def test(user=Depends(admin)):
        routing = load(await run(state["store"].settings_get))
        row = routing["rows"].get(key_of(user["source"], user["username"]), {})
        targets = [("teams", teams_url(cfg, routing)), ("mail", row.get("address", ""))]
        results = []
        for kind, target in targets:
            if not target:
                continue
            try:
                await state["alerts"].deliver(kind, target, ["A test: this is where your alerts arrive."])
                results.append({"kind": kind, "ok": True, "error": ""})
            except mail.MailError as exc:
                results.append({"kind": kind, "ok": False, "error": str(exc)})
        if not results:
            raise HTTPException(422, "nothing to test: save a Teams webhook or your own mail address first")
        return {"results": results}
