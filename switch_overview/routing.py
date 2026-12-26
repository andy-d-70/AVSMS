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
from typing import Any, Callable, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth as authmod, mail, mailview, netaccess, settings, winport

log = logging.getLogger("switch_overview.routing")

TEAMS, REST, KEEP = "teams", "rest", "__keep__"
EVERY_S = 60                 # how often new messages are sent on
REPEAT_S = 3600              # the same switch and event again: not mailed for this long
MAX_LINES = 30               # in one mail or Teams post
SYSTEM_TYPES = ("offline", "online", "restart", "hardware", "port", "discovered", "server", "baseline")
ADMIN_TYPES = ("restart", "discovered", "server", "baseline")           # only administrators get these
MAIL_TYPES = (*SYSTEM_TYPES, "announce")                    # what a user may also have by mail
SHARED = tuple(t for t in SYSTEM_TYPES if t != "discovered")     # to Teams and alert mails, unless changed
TOPICS = {"site": "access to a site", "vlan": "a VLAN", "ports": "ports on a switch", "right": "a right on a site",
          "feature": "Vendors or Inventory", "otp": "a reset of the one-time password", "other": "something else"}


def load(values: dict[str, str]) -> dict[str, Any]:
    try:
        stored = json.loads(values.get("routing") or "{}")
    except ValueError:
        stored = {}
    types = stored.get("types")
    return {"rows": stored.get("rows") or {}, "teams": stored.get("teams") or "",
            "types": list(SHARED) if types is None else types}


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


def own_address(store, source: str, username: str) -> str:
    """Where this user's own mail goes; "" without mail set up or without an address. The address is the one
    of a local user, or for an administrator the one in "Who is alerted". Blocking."""
    values = store.settings_get()
    if mail.load(values.get("mail"))["method"] == "off":
        return ""
    row = load(values)["rows"].get(f"{source}:{username}", {})
    if row.get("address"):
        return row["address"]
    user = store.user_get(source, username) if source == "local" else None
    return user["email"] if user else ""


def note_server(store, warnings: list[tuple[str, str]], factory: list[str] | tuple = ()) -> None:
    """A server warning that was not there before becomes a system message. The one about the factory
    community is new only when a switch is on it that was not there before."""
    values = store.settings_get()
    try:
        known = set(json.loads(values.get("server_seen") or "[]"))
    except ValueError:
        known = set()
    seen = {f"community:{i}" for i in factory}
    for key, text in warnings:
        new = not seen <= known if key.startswith("community:") else key not in known
        if new:
            store.message_add({"kind": "system", "topic": "server", "text": text[:300]})
    keys = sorted({k for k, _ in warnings if not k.startswith("community:")} | seen | {k for k in known if k.startswith("community:")})       # told once per switch
    store.settings_set({"server_seen": json.dumps(keys) if keys else ""})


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
    """Sends what is new: one post to Teams and one mail per address and round, and one mail per
    request or report for each change of it, to the administrators and to who wrote it."""

    def __init__(self, state: dict[str, Any], cfg, listed):
        self.state, self.cfg, self.listed = state, cfg, listed
        self.sent: dict[tuple, float] = {}
        self.task: asyncio.Task | None = None

    def brand(self) -> tuple[str, str]:
        brand = self.state.get("brand")
        return brand() if brand else (mailview.HEADING, mailview.SUBTITLE)

    def language(self, values: dict[str, str], source: str, username: str) -> str:
        chosen = values.get(f"language:{source}:{username}", "")
        return chosen if chosen in mailview.TEXTS else "en"

    def block(self, m: dict[str, Any], lang: str) -> tuple[str, dict[str, Any]]:
        """-> (subject, block) of a system message or an announcement."""
        if m["kind"] == "announce":
            title = mailview.word(lang, "announce")
            return f"{title}: {m['username']}", {"title": title, "thread": [(m["username"], m["at"], m["text"], "")]}
        sw = self.cfg.switch(m["switch_id"]) if m["switch_id"] else None
        site = self.cfg.site(sw.site_id) if sw else None
        title = mailview.word(lang, m["topic"])
        where = f"{sw.name} ({self.cfg.label(site)})" if sw and site else ""
        return f"{title}: {where or m['text']}", {
            "title": title, "quote": m["text"],
            "facts": [(mailview.word(lang, "Switch"), sw.name if sw else ""),
                      (mailview.word(lang, "Site"), self.cfg.label(site) if site else ""),
                      (mailview.word(lang, "Time"), mailview.when(m["at"]))]}

    def thread(self, m: dict[str, Any], lang: str) -> tuple[str, dict[str, Any]]:
        """-> (subject, block) of a request or report: the question and, once there is one, the answer."""
        report = m["kind"] == "report"
        about = m["meta"].get("title", "") if report else mailview.word(lang, m["topic"])
        sw = self.cfg.switch(m["switch_id"]) if m["switch_id"] else None
        site = self.cfg.site(sw.site_id if sw else m["site"]) if (sw or m["site"]) else None
        where = " · ".join(filter(None, (sw.name if sw else "", self.cfg.label(site) if site else "")))
        number = mailview.word(lang, m["kind"], m["id"])
        status = mailview.word(lang, "open_" if m["status"] == "open" else m["status"])
        said = [(m["username"], m["at"], m["text"], "")]
        if m["decided_by"]:
            given = m["done"] if not report else m["done"] and f"{m['done']}"
            said.append((m["decided_by"], m["changed"], m["answer"],
                         f"{mailview.word(lang, 'Given')}: {given}" if given and not report else given or ""))
        kind = mailview.word(lang, "featurereport" if m["topic"] == "feature" else m["topic"]) if report else ""
        # the subject stays the same from the question to the last answer
        return f"{number}: {about}, {m['username']}", {
            "title": f"{number} · {status}", "thread": said,
            "facts": [(mailview.word(lang, "From"), m["username"]),
                      (mailview.word(lang, "About"), " · ".join(filter(None, (kind or about, about if kind else where)))),
                      (mailview.word(lang, "Sent"), mailview.when(m["at"]))]}

    def admin_address(self, store, routing: dict[str, Any], key: str) -> str:
        row = routing["rows"].get(key, {})
        if row.get("address"):                       # in the grid: its tick decides
            return row["address"] if row.get("mail") else ""
        source, _, name = key.partition(":")
        user = store.user_get(source, name) if source == "local" else None
        return user["email"] if user else ""

    def personal(self, store, values: dict[str, str], fresh: set[int]) -> list[tuple[str, str, dict[str, Any]]]:
        """-> [(address, language, message)] of what users chose to have by mail, as their inbox would show it."""
        rights = self.state.get("account")
        if not rights or not fresh:
            return []
        from . import intercom                     # imports this module
        found = []
        for source, username in store.intercom_mailed():
            chosen = store.intercom_prefs(source, username)["mail"]
            address = chosen and own_address(store, source, username)
            user = address and rights(source, username)
            if not user:
                continue
            alerted = alerts_for(store, self.cfg, self.state["auth"], self.listed, user) if user["admin"] else None
            lang = self.language(values, source, username)
            for m in intercom.visible(store, self.cfg, user, alerted, types=chosen)[0]:
                wanted = m["topic"] if m["kind"] == "system" else m["kind"]
                if m["id"] in fresh and wanted in chosen and not (m["kind"] == "announce" and m["mine"]):
                    found.append((address, lang, m))
        return found

    def batches(self) -> list[tuple[str, str, str, mailview.Text | list[str]]]:
        """-> [(mail, address, subject, text) or (teams, url, "", lines)]; moves the pointers on. Blocking."""
        if winport.portable:                                    # the portable app sends nothing out
            return []
        store = self.state["store"]
        values = store.settings_get()
        last, changed = store.message_newest()
        start, since = values.get("routing_sent"), values.get("routing_changed")
        try:
            start, since = int(start), float(since if since is not None else time.time())
        except (TypeError, ValueError):
            start = None
        if start is None or start > last or "routing_changed" not in values:
            store.settings_set({"routing_sent": str(last if start is None or start > last else start),
                                "routing_changed": str(time.time())})
            return []
        if last <= start and changed <= since:
            return []
        # first: a failure is not repeated for ever
        store.settings_set({"routing_sent": str(last), "routing_changed": str(max(changed, since))})
        everything = sorted(store.messages_all(), key=lambda m: m["id"])
        new = [m for m in everything if start < m["id"] <= last]
        threads = [m for m in everything if m["kind"] in ("request", "report") and since < m["changed"] <= changed
                   and m["status"] != "withdrawn" and not (m["status"] == "approved" and not m["done"])]
        routing, now = load(values), time.time()
        settings_mail = mail.load(values.get("mail"))
        mail_on, base = settings_mail["method"] != "off", settings_mail["base_url"]
        admins = admin_keys(store, self.cfg, self.state["auth"], self.listed)
        self.sent = {k: t for k, t in self.sent.items() if now - t < REPEAT_S}
        lines: dict[str, list[str]] = {}
        inbox: dict[str, dict[int, tuple[str, str, dict[str, Any]]]] = {}       # address -> message -> once

        def put(address: str, lang: str, m: dict[str, Any]) -> None:
            inbox.setdefault(address.lower(), {}).setdefault(m["id"], (address, lang, m))

        def repeated(key: str, m: dict[str, Any]) -> bool:
            if m["kind"] != "system" or m["topic"] == "port":      # ports: the delay and "unstable" limit them
                return False
            what = (key, m["switch_id"], m["topic"], m["text"])
            if what in self.sent:
                return True
            self.sent[what] = now
            return False

        for m in new:
            columns = ["server"] if m["topic"] == "discovered" else columns_of(self.cfg, m)
            if not columns or m["status"] == "withdrawn" or (m["kind"] == "system" and m["topic"] not in routing["types"]):
                continue
            found, everybody = resolve(routing, columns, admins)
            if everybody:                           # nobody chosen: the Intercom only
                continue
            for key in found:
                row = routing["rows"][key]
                if key == TEAMS:
                    if not repeated(key, m):
                        lines.setdefault(key, []).append(line(self.cfg, m))
                elif m["kind"] == "system" and row.get("mail") and row.get("address") and not repeated(row["address"].lower(), m):
                    put(row["address"], self.language(values, *key.split(":", 1)), m)
        out: list[tuple[str, str, str, mailview.Text | list[str]]] = []
        if lines and (url := teams_url(self.cfg, routing)):
            found = lines[TEAMS]
            more = len(found) - MAX_LINES
            out.append(("teams", url, "", found[:MAX_LINES] + ([f"and {more} more"] if more > 0 else [])))
        if not mail_on:
            return out
        brand = self.brand()
        for m in threads:                          # to the administrators of requests and to who wrote it
            to: dict[str, tuple[str, str]] = {}
            for key in resolve(routing, ["requests"], admins)[0] - {TEAMS}:
                if address := self.admin_address(store, routing, key):
                    to[address.lower()] = (address, self.language(values, *key.split(":", 1)))
            if address := own_address(store, m["source"], m["username"]):
                to[address.lower()] = (address, self.language(values, m["source"], m["username"]))
            for address, lang in to.values():
                subject, block = self.thread(m, lang)
                out.append(("mail", address, mailview.subject(subject), mailview.letter(
                    brand, lang, [block], f"{base}/#/intercom", thread=f"{m['kind']}-{m['id']}-{int(m['at'])}")))
        for address, lang, m in self.personal(store, values, {m["id"] for m in new if m["kind"] in ("system", "announce")}):
            if m["id"] in inbox.get(address.lower(), {}) or not repeated(address.lower(), m):
                put(address, lang, m)
        for found in inbox.values():
            entries = [found[i] for i in sorted(found)]
            address, lang, _ = entries[0]
            made = [self.block(m, lang) for _, _, m in entries[:MAX_LINES]]
            subject = made[0][0] if len(entries) == 1 else mailview.word(lang, "messages", len(entries))
            blocks = [block for _, block in made]
            if len(entries) > MAX_LINES:
                blocks.append({"text": mailview.word(lang, "more", len(entries) - MAX_LINES)})
            out.append(("mail", address, mailview.subject(subject), mailview.letter(brand, lang, blocks, f"{base}/#/intercom")))
        return out

    async def deliver(self, kind: str, target: str, subject: str, text: mailview.Text | list[str]) -> None:
        if kind == "teams":
            title = subject or f"AV Switch Management: {len(text)} new message{'s' if len(text) != 1 else ''}"
            await asyncio.to_thread(self.state.get("teams") or post_teams, target, title, text)
            return
        values = mail.load((await asyncio.to_thread(self.state["store"].settings_get)).get("mail"))
        await asyncio.to_thread(self.state.get("mail") or mail.send, values, target, subject, text)

    async def test(self, kind: str, target: str) -> None:
        words = mailview.TEXTS["en"]["test"]
        if kind == "teams":
            await self.deliver(kind, target, "", [words])
            return
        base = mail.load((await asyncio.to_thread(self.state["store"].settings_get)).get("mail"))["base_url"]
        brand = await asyncio.to_thread(self.brand)
        await self.deliver(kind, target, mailview.subject("Test"), mailview.letter(brand, "en", [{"text": words}], f"{base}/#/intercom"))

    async def round(self) -> None:
        if self.cfg.demo:
            return
        for kind, target, subject, text in await asyncio.to_thread(self.batches):
            try:
                await self.deliver(kind, target, subject, text)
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
    types: list[Literal[SYSTEM_TYPES]] | None = Field(None, max_length=20)     # None = as before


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
                "mail_ready": mail.load(values.get("mail"))["method"] != "off",
                "types": list(SYSTEM_TYPES), "shared": routing["types"]}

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
        types = old["types"] if body.types is None else list(dict.fromkeys(body.types))
        keep = rows or sealed or set(types) != set(SHARED)
        await run(store.settings_set, {"routing": json.dumps({"rows": rows, "teams": sealed, "types": types}) if keep else ""})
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
                await state["alerts"].test(kind, target)
                results.append({"kind": kind, "ok": True, "error": ""})
            except mail.MailError as exc:
                results.append({"kind": kind, "ok": False, "error": str(exc)})
        if not results:
            raise HTTPException(422, "nothing to test: save a Teams webhook or your own mail address first")
        return {"results": results}
