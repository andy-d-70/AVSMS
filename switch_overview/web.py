"""FastAPI web app: login, JSON API and static UI. Nothing is ever written to a switch.

Meant to run on 127.0.0.1 behind Caddy (HTTPS). Every API call except
/api/login needs a valid session.
"""
from __future__ import annotations

from functools import partial

import asyncio
import dataclasses
import hashlib
import ipaddress
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import __version__
from . import auth as authmod
from . import backup as backupmod
from .status import OF_SWITCHES
from . import access, admin, apivlans, assets, baseline, clients, comments, config, dbcheck, demo, devicetypes, dns as dnslib, features, find, freeze, igmp, intercom, inventory, journal, mapviews, measure, racks, siterefresh, mail, makers, neighbors, netaccess, netbox, news, otpweb, patching, portable, portadmin, portlimits, portops, preview, removal, roles, routing, scan, settingsweb, simulate, sizes, snmp, snmpown, snmpprofiles, stpadvice, stpfix, subsites, sso as ssomod, versions, status, syslogin, syslogout, tags, topology, traps, update, vlanrules, vlans, wizard, writes, winport
from .worker import Worker
from .models import is_router, is_switch
from .poller import Poller
from .store import OFFLINE_ACK, SERVER_ACKS, SCANNED, Store, summarize

log = logging.getLogger("switch_overview.web")
STATIC = Path(__file__).parent / "static"

# What the pages are made of. Changes with every update, also between releases: an open tab compares it and reloads.
def _ui_build() -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in STATIC.rglob("*") if p.is_file()):
        digest.update(path.relative_to(STATIC).as_posix().encode() + b"\0" + path.read_bytes())
    return f"{__version__}-{digest.hexdigest()[:12]}"


UI_BUILD = _ui_build()


# index.html with version-stamped static URLs, built once at import time.
# Browsers always revalidate index.html (no-cache); stamped URLs bust the
# cache for JS/CSS on version bumps while allowing browser caching between them.
def _build_index() -> bytes:
    import re as _re
    raw = (STATIC / "index.html").read_text()
    raw = _re.sub(
        r'((?:href|src)="/static/[^"]+\.[a-z]+)',
        lambda m: f'{m.group(1)}?v={UI_BUILD}',
        raw,
    )
    return raw.encode()

_INDEX_HTML: bytes = _build_index()

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                               "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                               "base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


# Largest request body: nothing the app asks for is bigger. The few routes anybody may reach without a
# session (sign-in, password reset) get a much smaller one. A body without a length is refused.
MAX_BODY = 1_000_000
MAX_BODY_ANONYMOUS = 8_192
ANONYMOUS_PATHS = ("/api/login", "/api/reset")


class TlsCfg(BaseModel):
    mode: Literal["off", "self-signed", "files"] = "off"
    cert_file: str | None = None         # mode files: own certificate (full chain, PEM)
    key_file: str | None = None
    hostnames: list[str] | None = None   # mode self-signed: names/IPs in the certificate
    dir: str | None = None               # mode self-signed: default <database dir>/tls

    model_config = {"extra": "forbid"}

    @field_validator("mode", mode="before")
    @classmethod
    def _yaml_off(cls, v):
        return "off" if v is False else v    # YAML reads unquoted `off` as false

    @field_validator("hostnames", mode="before")
    @classmethod
    def _list(cls, v):
        if isinstance(v, str):
            raise ValueError(config.bracket_hint("web.tls.hostnames"))
        return v


class WebCfg(BaseModel):
    listen: str = "127.0.0.1"
    port: int | None = Field(None, ge=1024, le=65535)  # default 8443 with TLS, else 8080
    secure_cookies: bool = True          # forced on with TLS; false only for plain-http tests
    tls: TlsCfg = TlsCfg()
    # Reverse proxies whose X-Forwarded-For is trusted (IPs or networks).
    trusted_proxies: list[str] = ["127.0.0.1", "::1"]
    # Who may use the web interface (IPs or networks). Empty = nobody.
    allowed_clients: list[str] = []

    model_config = {"extra": "forbid"}

    @field_validator("trusted_proxies", "allowed_clients", mode="before")
    @classmethod
    def _list(cls, v, info):
        if isinstance(v, str):
            raise ValueError(config.bracket_hint(f"web.{info.field_name}"))
        return v

    @field_validator("trusted_proxies", "allowed_clients")
    @classmethod
    def _networks(cls, v, info):
        netaccess.parse_networks(v, info.field_name)
        return v

    @property
    def https(self) -> bool:
        return self.tls.mode != "off"

    @property
    def effective_port(self) -> int:
        return self.port or (8443 if self.https else 8080)

    @property
    def secure(self) -> bool:
        return self.https or self.secure_cookies


class Language(BaseModel):
    model_config = {"extra": "forbid"}
    language: Literal["en", "de"]


class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=authmod.MAX_PASSWORD)

    model_config = {"extra": "forbid"}


_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DISCOVER_MIN_S = 10          # same neighbour address at most every 10 s


class Colors(BaseModel):
    colors: dict[int, str] = Field(min_length=1, max_length=4094)
    types: dict[int, str] = Field(default_factory=dict, max_length=4094)
    site: str = Field("", max_length=255)        # "" = all sites
    manual: bool = False                         # chosen by hand in the VLAN list (the import's colour stays)

    model_config = {"extra": "forbid"}

    @field_validator("colors")
    @classmethod
    def _valid(cls, v):
        for vid, color in v.items():
            if not 1 <= vid <= 4094 or not _COLOR_RE.match(color):
                raise ValueError("every entry needs a VLAN ID 1-4094 and a color #rrggbb")
        return {vid: color.lower() for vid, color in v.items()}

    @field_validator("types")
    @classmethod
    def _types(cls, v):
        return {vid: snmp.text(t)[:64] for vid, t in v.items()}     # shown as text only


LOGIN_DEFAULTS = {"heading": "AV Switch Management System", "subtitle": "AV Switch Management System"}
OLD_LOGIN_DEFAULTS = {"subtitle": "Read-only VLAN and port overview"}      # saved unchanged by the form: still a default


def login_text(stored: dict[str, str], key: str) -> str:
    value = stored.get(f"login_{key}")
    return value if value and value != OLD_LOGIN_DEFAULTS.get(key) else LOGIN_DEFAULTS[key]


# General options for everybody; a user may override them in the browser. key: (default, allowed values)
OPTIONS = {"handout_format": ("pdf", ("pdf", "png")), "handout_paper": ("a4", ("a4", "a3", "letter", "legal")),
           "handout_colors": ("colour", ("colour", "mono")), "client_dns": ("on", ("on", "off")),
           "patch_console": ("on", ("on", "off"))}


class Options(BaseModel):
    handout_format: Literal["pdf", "png"] = "pdf"
    handout_paper: Literal["a4", "a3", "letter", "legal"] = "a4"
    handout_colors: Literal["colour", "mono"] = "colour"
    client_dns: Literal["on", "off"] = "on"
    patch_console: Literal["on", "off"] = "on"

    model_config = {"extra": "forbid"}


class LoginCode(BaseModel):
    ticket: str = Field(max_length=100)
    code: str = Field(max_length=40)

    model_config = {"extra": "forbid"}


class LoginText(BaseModel):
    """Shown on the login page, i.e. to every allowed client before logging in."""
    heading: str = Field("", max_length=64)       # "" = the default
    subtitle: str = Field("", max_length=160)

    model_config = {"extra": "forbid"}

    @field_validator("heading", "subtitle")
    @classmethod
    def _clean(cls, v):
        return snmp.text(v)


class AlsoIn(BaseModel):
    sites: list[str] = Field(max_length=100)

    model_config = {"extra": "forbid"}


class Offline(BaseModel):
    ack: bool = True

    model_config = {"extra": "forbid"}


class ServerAck(BaseModel):
    model_config = {"extra": "forbid"}
    key: str = Field(..., min_length=1, max_length=80)
    ack: bool = True


class Acknowledge(BaseModel):
    problem: str = Field(min_length=1, max_length=200)
    ack: bool = True

    model_config = {"extra": "forbid"}


class Enabled(BaseModel):
    enabled: bool

    model_config = {"extra": "forbid"}


class Rack(BaseModel):
    rack: str = Field("", max_length=32)      # the label of a rack (made if there is none of that name); empty: none
    rack_id: str | None = Field(None, max_length=32)     # or one of the racks (Inventory > Racks), with a place in it
    position: int | None = Field(None, ge=1, le=racks.MAX_HEIGHT)
    units: int = Field(1, ge=1, le=racks.MAX_HEIGHT)

    model_config = {"extra": "forbid"}


class Place(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    site: Literal["this", "existing", "new"]
    site_id: str = Field("", max_length=255)      # for "existing"
    site_name: str = Field("", max_length=64)

    model_config = {"extra": "forbid"}

    @field_validator("name", "site_name")
    @classmethod
    def _clean(cls, v):
        return snmp.text(v)


class Move(BaseModel):
    site: Literal["existing", "new"]
    site_id: str = Field("", max_length=255)
    site_name: str = Field("", max_length=64)

    model_config = {"extra": "forbid"}

    @field_validator("site_name")
    @classmethod
    def _clean(cls, v):
        return snmp.text(v)


class SiteName(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    floor: str | None = Field(None, max_length=12)          # not sent: unchanged; empty: none

    model_config = {"extra": "forbid"}

    @field_validator("name", "floor")
    @classmethod
    def _clean(cls, v):
        return None if v is None else snmp.text(v).strip()


class Check(BaseModel):
    address: str = Field(min_length=1, max_length=253)     # IP or host name
    snmp_from: str = Field(inventory.DEFAULTS, max_length=255)

    model_config = {"extra": "forbid"}


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


EXPIRED_MAY = ("/api/me", "/api/me/password", "/api/session")


def listed(user: dict[str, Any], names: tuple[str, ...]) -> bool:
    """Directory names are case-insensitive, local (htpasswd) names are not. SSO users are
    meant only by entries written "sso:name", so no name from the provider matches one
    that was written for a local account."""
    if user.get("source") == "oidc":
        return f"sso:{user['username']}".casefold() in {n.casefold() for n in names}
    if user.get("source") == "ldap":
        return user["username"].casefold() in {n.casefold() for n in names}
    return user["username"] in names


def create_app(cfg: config.AppCfg, poll_fn=None, ldap=None, identify_fn=None, dns=None, releases_fn=None,
               sso=None, mail_fn=None, engine_fn=None, poe_fn=None,
               led_fn=None, patch_fn=None, admin_fn=None, port_ops=None) -> FastAPI:
    web = WebCfg(**cfg.web)
    auth_cfg = authmod.parse(cfg.auth)
    cookie = "__Host-session" if web.secure else "session"
    state: dict[str, Any] = {"mail": mail_fn}
    identify = identify_fn or (demo.identify if cfg.demo else snmp.identify)
    dns = dns or dnslib                   # needs resolve() and reverse()
    probe_lock = asyncio.Lock()           # one probe at a time
    neighbour_names: dict[str, tuple[float, str]] = {}    # LLDP address -> (ask again after, PTR name)
    lookups: set[asyncio.Task] = set()                    # running lookups, so that they are not dropped half way

    NAME_HIT_S, NAME_MISS_S, NAME_ASKED_S = 6 * 3600, 600, 30

    def look_up_names(addresses) -> None:
        """Starts the lookups that are due and returns at once: what is asked now is there at the next look."""
        now = time.monotonic()

        async def ask(address: str) -> None:
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                return
            # private addresses only: what a device announces must not make us ask the world about an address
            if not ip.is_private or ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip.is_multicast:
                return
            name = snmp.text(await dns.reverse(address))
            neighbour_names[address] = (time.monotonic() + (NAME_HIT_S if name else NAME_MISS_S), name)

        due = [x for x in dict.fromkeys(addresses) if neighbour_names.get(x, (0, ""))[0] <= now][:16]
        if len(neighbour_names) > 4096:
            neighbour_names.clear()
        for x in due:
            neighbour_names[x] = (now + NAME_ASKED_S, neighbour_names.get(x, (0, ""))[1])     # not asked twice while on its way
            task = asyncio.create_task(ask(x))
            lookups.add(task)
            task.add_done_callback(lookups.discard)

    async def name_neighbours(snapshot: dict[str, Any]) -> None:
        """DNS names for the addresses that neighbours announce. Kept in memory and never waited for: an old name is
        shown while a new one is asked for; the poll asks for them in advance."""
        found = [n for p in snapshot.get("ports") or [] for n in p["neighbors"] if n.get("address")]
        if not found or not await asyncio.to_thread(clients.dns_enabled, state["store"]):
            return
        look_up_names(n["address"] for n in found)
        for n in found:
            if name := neighbour_names.get(n["address"], (0, ""))[1]:
                n["dns"] = name

    def warm_names(snap: dict[str, Any]) -> None:
        """After every good poll: ask for the names of its neighbours, so that no page has to."""
        if state["store"] is None or not clients.dns_enabled(state["store"]):
            return
        look_up_names(n["address"] for p in snap.get("ports") or [] for n in neighbors.of(p) if n.get("address"))
    probed: dict[str, float] = {}
    inventory_lock = asyncio.Lock()       # one change to the added switches at a time

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(cfg.database)
        snmp.reset_engines()
        worker = Worker()                  # SNMP decoding must not stall web requests
        state["identify"] = worker.wrap(identify)
        snmp.collect_clients = cfg.client_search_days > 0
        state["arp"] = worker.wrap(demo.arp_table if cfg.demo else snmp.arp_table)
        state["measure"] = worker.wrap(demo.measure if cfg.demo else snmp.measure)
        poller = Poller(cfg, store, worker.wrap(
            poll_fn or (demo.poll_switch if cfg.demo else snmp.poll_device)))
        state.update(store=store, poller=poller, frozen=freeze.load(store.settings_get()),
                     auth=authmod.Authenticator(auth_cfg, store, ldap, sso,
                                               admins=frozenset(cfg.admins)))
        snmpprofiles.load(cfg, store.snmp_profiles_all())
        inventory.apply(cfg, store.discovered_all(), store.moves_all(),     # before start(): it prunes unknown ids
                        store.removed_all(), store.sites_created(), store.site_parents(), store.also_all(), store.snmp_all())
        cfg.discovery_added = tuple(store.networks_all())
        set_names()
        store.seal_secrets()               # plain text from an earlier version
        wizard.first_start(store)          # before anything is polled or recorded
        forwarder = state["syslog"] = syslogout.Forwarder(store)
        forwarder.start()
        state["engine_id"] = worker.wrap(engine_fn or snmp.engine_id)
        state["traps"] = app.state.traps = monitor = traps.Monitor(state, cfg)
        poller.on_poll, poller.on_forget = monitor.on_poll, monitor.forget
        poller.after_poll = warm_names
        poller.on_ports = partial(stpfix.expire_acks, store)
        await monitor.start()              # before the polls: it learns from the stored ones first
        await poller.start()
        real = poe_fn is None and led_fn is None            # tests give their own functions: nothing real is opened then
        state["poe"] = writes.Cycler(state, cfg, worker.wrap(poe_fn or writes.poe_port),
                                      worker.wrap(led_fn or writes.led_modes),
                                      worker.wrap(writes.led_flip) if real else None,
                                      worker.wrap(writes.warm) if real else None)
        await state["poe"].start()         # switches on again what a crash left off
        state["baseline"] = baseline.Checker(state, cfg, worker.wrap(baseline.fetch), worker.wrap(baseline.send),
                                              worker.wrap(baseline.read_back))
        app.state.baseline = lambda: state["baseline"]        # for the tests
        state["switchlog"] = syslogin.Receiver(state, cfg)
        await state["switchlog"].apply()
        await state["baseline"].start()
        app.state.writes_poller = lambda: state["poller"]   # for the tests
        state["port_admin_io"] = worker.wrap(admin_fn or portadmin.set_admin)
        given = port_ops or {}
        state["port_ops_io"] = {name: worker.wrap(given.get(name) or getattr(portops, name)) for name in ("put", "get", "events")}
        state["port_ops_io"]["look"] = worker.wrap(given.get("look") or snmp.look)
        state["patch"] = patching.Patcher(state, cfg, state["poe"], worker.wrap(patch_fn or patching.on_device))
        await state["patch"].start()
        app.state.patch_busy = lambda: state["poe"].busy    # for the tests
        app.state.patch_jobs = lambda: state["patch"].jobs
        app.state.patch_poller = lambda: state["poller"]
        state["account"], state["brand"] = account, brand
        app.state.alerts = lambda: state["alerts"]           # for the tests
        state["alerts"] = routing.Sender(state, cfg, listed)
        await state["alerts"].start()
        await state["status_start"]()
        await state["clients_start"]()

        async def fill_names() -> None:        # entries without a DNS name, e.g. from before there was one
            for row in await asyncio.to_thread(store.discovered_all):
                if not row["ptr"]:
                    await look_up(row["host"])

        names = asyncio.create_task(fill_names())
        try:
            yield
        finally:
            names.cancel()
            await asyncio.gather(names, return_exceptions=True)
            await state["scan_stop"]()
            await state["status_stop"]()
            await state["alerts"].stop()
            await state["clients_stop"]()
            await state["patch"].stop()
            await state["baseline"].stop()
            await state["switchlog"].stop()
            await state["poe"].stop()          # before the worker: it may still have to switch power on
            await state["traps"].stop()
            await poller.stop()
            await asyncio.to_thread(worker.stop)
            await asyncio.to_thread(forwarder.stop)
            store.close()

    def set_names(of: config.AppCfg = cfg) -> None:     # renamed in the web UI, removed ones too
        names_set = state["store"].site_names()
        for site, _switches in of.file_layout:
            site.name = names_set.get(site.id, site.name)
        floors = state["store"].site_floors()
        for site in of.sites:
            site.floor = floors.get(site.id, "")

    def check_settings(new: config.AppCfg) -> None:
        """What config.parse leaves to the modules that use it: refuse before anything is stored."""
        authmod.parse(new.auth)
        backupmod.parse(new.backup)

    async def apply_settings(new: config.AppCfg) -> None:
        """Puts changed settings into effect without a restart. 'cfg' stays the same object; the
        new sites are complete (with the added switches) before anybody gets to see them."""
        store = state["store"]
        rows = [await asyncio.to_thread(read) for read in (
            store.discovered_all, store.moves_all, store.removed_all, store.sites_created,
            store.site_parents, store.also_all, store.snmp_all)]
        before = {s.id: s for s in cfg.all_switches()}
        new.disabled, new.discovery_added = cfg.disabled, cfg.discovery_added
        new.config_path = cfg.config_path                 # not part of the settings: "Backup now" needs it
        inventory.apply(new, *rows)
        set_names(new)
        for f in dataclasses.fields(config.AppCfg):
            setattr(cfg, f.name, getattr(new, f.name))
        await asyncio.to_thread(state["auth"].reconfigure, authmod.parse(cfg.auth))
        state["poller"].reconfigure(before)
        if set(before) - {s.id for s in cfg.all_switches()}:
            await asyncio.to_thread(store.prune, {s.id for s in cfg.all_switches()})
        snmp.collect_clients = cfg.client_search_days > 0
        await state["clients_stop"]()
        await state["clients_start"]()

    state.update(apply_settings=apply_settings, check_settings=check_settings)

    async def reapply() -> None:               # after any change to switches or sites
        store = state["store"]
        snmpprofiles.load(cfg, await asyncio.to_thread(store.snmp_profiles_all))
        inventory.apply(cfg, await asyncio.to_thread(store.discovered_all),
                        await asyncio.to_thread(store.moves_all), await asyncio.to_thread(store.removed_all),
                        await asyncio.to_thread(store.sites_created), await asyncio.to_thread(store.site_parents),
                        await asyncio.to_thread(store.also_all), await asyncio.to_thread(store.snmp_all))
        set_names()

    async def reverse_checked(address: str) -> tuple[str, bool]:
        """PTR name, and whether its A record points back to the address."""
        ptr = snmp.text(await dns.reverse(address))
        return ptr, bool(ptr) and address in await dns.resolve(ptr)

    async def look_up(host: str) -> None:
        ptr, ptr_ok = await reverse_checked(host)
        if ptr:                                 # a failed lookup keeps what was known
            await asyncio.to_thread(state["store"].discovered_dns, host, ptr, ptr_ok)

    app = FastAPI(title="AV Switch Management System", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    refused_log = netaccess.LogThrottle()
    trusted = netaccess.parse_networks(web.trusted_proxies, "trusted_proxies")
    allowlist = netaccess.parse_networks(web.allowed_clients, "allowed_clients")

    @app.middleware("http")
    async def headers(request: Request, call_next):
        xff = ",".join(request.headers.getlist("x-forwarded-for")) or None
        ip = netaccess.client_ip(request.client.host if request.client else None, xff, trusted)
        request.state.client_ip = str(ip) if ip else "unknown"
        # the name the browser used, if a trusted proxy replaced the Host header
        peer = netaccess.client_ip(request.client.host if request.client else None, None, [])
        request.state.forwarded_host = (request.headers.get("x-forwarded-host")
                                        if netaccess.allowed(peer, trusted) else None)
        if not netaccess.allowed(ip, allowlist):
            if refused_log.should_log(request.state.client_ip):   # no log flooding by scanners
                log.warning("refused %s %r from %s (not in web.allowed_clients; "
                            "further refusals from this address logged every 10 min)",
                            request.method, request.url.path[:100], request.state.client_ip)
            response = Response("access denied\n", status_code=403, media_type="text/plain")
            response.headers.update(SECURITY_HEADERS)
            return response
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            length = request.headers.get("content-length", "")
            limit = MAX_BODY_ANONYMOUS if request.url.path.startswith(ANONYMOUS_PATHS) else MAX_BODY
            if request.url.path == "/api/backup/upload" or (request.url.path == "/api/portable/import" and winport.portable):     # a whole backup; read only after the admin is checked
                limit = backupmod.MAX_UPLOAD
            if "transfer-encoding" in request.headers and not length:
                refusal = Response("a request needs a length\n", status_code=411, media_type="text/plain")
            elif length and (not length.isdigit() or int(length) > limit):
                refusal = Response("request too large\n", status_code=413, media_type="text/plain")
            else:
                refusal = None
            if refusal is not None:                         # refused before a byte of the body is read
                refusal.headers.update(SECURITY_HEADERS)
                refusal.headers["Connection"] = "close"
                return refusal
        response = await journaled(request, call_next)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-UI-Build"] = UI_BUILD
        else:   # UI files: browser must revalidate, so updates are used at once
            response.headers["Cache-Control"] = "no-cache"
        if web.secure:  # served via HTTPS (built-in or Caddy)
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    async def journaled(request: Request, call_next):
        """Every successful change goes into the journal (which ones: journal.ACTIONS)."""
        if request.method not in ("POST", "PUT", "DELETE"):
            return await call_next(request)
        body = None
        length = request.headers.get("content-length", "")
        if length.isdigit() and 0 < int(length) <= 4096:
            try:
                body = json.loads(await request.body())
            except (ValueError, RecursionError):
                pass
        response = await call_next(request)
        route = request.scope.get("route")
        key = (request.method, getattr(route, "path", ""))
        if response.status_code < 400 and key != ("POST", "/api/logout") and (key in journal.ACTIONS or key in journal.OWN):
            state["changes"] += 1               # open pages draw themselves again (/api/health)
        action = journal.ACTIONS.get(key)
        if action and response.status_code < 400:
            if action == "switch_enabled" and isinstance(body, dict):
                action = "switch_enable" if body.get("enabled") else "switch_disable"
            user = getattr(request.state, "user", None) or {"source": "-", "username": "(not signed in)"}
            target = " ".join(str(v) for v in request.scope.get("path_params", {}).values())
            what = getattr(request.state, "journal_detail", None) or journal.describe(body)
            await asyncio.to_thread(journal.record, state["store"], user, action, target,
                                    f"from {request.state.client_ip}" + (f": {what}" if what else ""))
        return response

    def client_ip(request: Request) -> str:
        return request.state.client_ip      # set by the middleware (proxy-aware)

    def rights_of(s: dict[str, Any]) -> None:
        """What a user with s["admin"] decided may see and do. Blocking."""
        s["sites"], s["rights"] = (None, None) if s["admin"] else roles.permissions(s, cfg, state["store"], listed)
        s["tag_switches"], s["vlans"], s["ports"] = set(), None, {}
        s["features"] = list(features.NAMES) if s["admin"] else features.of(state["store"].settings_get(), s)
        if not s["admin"]:                       # a list of VLANs limits what they see of every switch
            spec = state["store"].vlan_limit_of(s["source"], authmod.name_key(s["source"], s["username"]))
            groups_by_name: dict[str, frozenset[int]] = {}
            if spec:
                groups_raw = state["store"].vlan_groups_all()
                groups_by_name = {g["name"].lower(): frozenset(g["vlan_ids"]) for g in groups_raw}
            try:
                s["vlans"] = vlanrules.expand(spec, groups_by_name)
            except ValueError:                    # a damaged entry: see nothing rather than everything
                s["vlans"] = frozenset()
        if not s["admin"]:                       # port restrictions of single switches
            s["teams"] = state["store"].teams_of(s["source"], authmod.name_key(s["source"], s["username"]))
            limits = state["store"].port_limits_all()
            if limits:
                by_name = {g["name"].lower(): frozenset(g["vlan_ids"])
                           for g in state["store"].vlan_groups_all()}
                s["ports"] = portlimits.compile_for(limits, s, s["vlans"], by_name)
        if not s["admin"]:                       # colour tags add to the sites; they only give the right to look
            tag_sites, s["tag_switches"] = tags.visible(cfg, state["store"], s)
            s["sites"] = s["sites"] | tag_sites

    def account(source: str, username: str) -> dict[str, Any] | None:
        """A user as if signed in, for mail: local users and administrators. Without a session the groups
        of a directory user are not known, so other directory users get None."""
        row = state["store"].user_get(source, username)
        admin = bool(listed({"source": source, "username": username}, cfg.admins) or row and row["role"] == "admin"
                     or routing.key_of(source, username) in routing.seen_admins(state["store"].settings_get()))
        if not admin and not (source == "local" and row):
            return None
        s = {"source": source, "username": username, "groups": [], "admin": admin}
        rights_of(s)
        return s

    def brand() -> tuple[str, str]:
        """Heading and subtitle of the login page, for the mails."""
        stored = state["store"].settings_get()
        return (login_text(stored, "heading"), login_text(stored, "subtitle"))

    async def require_user(request: Request) -> dict[str, Any]:
        # a page that draws itself again after somebody else's change says so: that is not activity
        return await user_of(request, active=request.headers.get("x-background") != "1")

    async def user_of(request: Request, active: bool) -> dict[str, Any]:
        s = await state["auth"].session(request.cookies.get(cookie), active=active)
        if not s:
            raise HTTPException(401, "login required")
        request.state.user = s                   # for the journal
        oidc = state["auth"].cfg.oidc
        s["admin"] = (listed(s, cfg.admins) or await state["auth"].has_admin_role(s)
                      or bool(s["source"] == "oidc" and oidc and set(s["groups"]) & set(oidc.admin_groups)))
        if s["source"] in ("ldap", "oidc"):      # their groups are only known while signed in
            await asyncio.to_thread(note_admin, routing.key_of(s["source"], s["username"]), s["admin"])
        token = simulate.key(request.cookies.get(cookie))
        target = state["simulate"].get(token)
        if target:                                # from here on: the other user's view
            if not s["admin"]:                    # no longer an administrator: back to their own view
                del state["simulate"][token]
            else:
                s = {**s, "source": target[0], "username": target[1], "groups": [], "admin": False,
                     "simulated_by": s["username"]}
        await asyncio.to_thread(rights_of, s)
        # an expired password: nothing but changing it
        if not target and await asyncio.to_thread(expired, s):
            s["password_expired"] = True
            if request.url.path not in EXPIRED_MAY:
                raise HTTPException(403, "your password has expired: change it")
        return s

    def note_admin(key: str, admin: bool) -> None:
        known = routing.seen_admins(state["store"].settings_get())
        if admin != (key in known):
            state["store"].settings_set({"seen_admins": json.dumps(sorted(known ^ {key}))})

    def expired(user: dict[str, Any]) -> bool:
        """Only users created in the app: the others change their password elsewhere."""
        days = state["auth"].cfg.password_days
        if not days or user["source"] != "local":
            return False
        store, key = state["store"], f"pw_at:{user['username']}"
        since = store.settings_get().get(key, "")
        if not since.isdigit():             # set before passwords expired: counted from now
            store.settings_set({key: str(int(time.time()))})
            return False
        return time.time() - int(since) > days * 86400

    def same_origin(request: Request) -> None:
        """CSRF guard for POSTs, in addition to SameSite=Strict cookies."""
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] not in (request.headers.get("host"),
                                                         request.state.forwarded_host):
            raise HTTPException(403, "cross-origin request refused")
        freeze.refuse(state, request)           # every writing route has this dependency
        simulate.refuse(state, request, cookie)

    async def is_admin(who: dict[str, Any]) -> bool:
        return listed(who, cfg.admins) or await state["auth"].has_admin_role(who)

    state["changes"] = int(time.time())          # also differs after a restart (config.yaml read again)
    state["simulate"] = {}
    simulate.register(app, state, cookie, require_user, same_origin, is_admin)

    # --- auth --------------------------------------------------------------
    @app.post("/api/login", dependencies=[Depends(same_origin)])
    async def login(body: Login, request: Request, response: Response):
        try:
            token = await state["auth"].login(body.username, body.password, client_ip(request))
        except PermissionError as exc:
            raise HTTPException(429, str(exc))
        if not token:
            raise HTTPException(401, "invalid username or password")
        if isinstance(token, dict):                 # a one-time password comes next: no session yet
            return token
        response.set_cookie(cookie, token, max_age=int(state["auth"].cfg.session_hours * 3600),
                            httponly=True, secure=web.secure, samesite="strict", path="/")
        s = await state["auth"].session(token, active=False)
        return {"ok": True, "otp": await state["auth"].otp_status(s["source"], s["username"]) if s else None}

    @app.post("/api/login/otp", dependencies=[Depends(same_origin)])
    async def login_otp(body: LoginCode, request: Request, response: Response):
        try:
            found = await state["auth"].login_code(body.ticket, body.code, client_ip(request))
        except PermissionError as exc:
            raise HTTPException(429, str(exc))
        except LookupError as exc:
            raise HTTPException(410, str(exc))
        if not found:
            raise HTTPException(403, "wrong code")
        token, codes = found
        response.set_cookie(cookie, token, max_age=int(state["auth"].cfg.session_hours * 3600),
                            httponly=True, secure=web.secure, samesite="strict", path="/")
        return {"ok": True, **({"backup": codes} if codes else {})}

    # --- single sign-on --------------------------------------------------------
    # Its cookie must be SameSite=Lax: the answer arrives by a redirect from the provider.
    flow_cookie = "__Host-sso" if web.secure else "sso"

    def back(result: str = "") -> RedirectResponse:
        response = RedirectResponse(f"/?sso={result}" if result else "/#/welcome", status_code=303)
        response.delete_cookie(flow_cookie, path="/", secure=web.secure, httponly=True, samesite="lax")
        return response

    @app.get("/api/sso/login")
    async def sso_start(confirm: bool = False):
        provider = state["auth"].sso
        if not provider:
            raise HTTPException(404, "single sign-on is not configured")
        try:
            url, value = await asyncio.to_thread(provider.start, confirm)
        except (ConnectionError, OSError, ValueError) as exc:
            log.error("sso: cannot reach the provider: %s", exc)
            return back("failed")
        response = RedirectResponse(url, status_code=303)
        response.set_cookie(flow_cookie, value, max_age=ssomod.FLOW_S, httponly=True, secure=web.secure,
                            samesite="lax", path="/")
        return response

    @app.get(ssomod.CALLBACK)
    async def sso_callback(request: Request, state_: str = Query("", alias="state", max_length=200),
                           code: str = Query("", max_length=8000), error: str = Query("", max_length=200)):
        provider, ip = state["auth"].sso, client_ip(request)
        if not provider:
            raise HTTPException(404, "single sign-on is not configured")
        if error or not code:
            log.warning("sso: the provider refused the sign-in from %s: %r", ip, error[:80])
            return back("failed")
        try:
            identity = await asyncio.to_thread(provider.finish, state_, code,
                                               request.cookies.get(flow_cookie) or "")
            token = await state["auth"].sso_login(identity, ip)
        except ssomod.Denied as exc:
            log.warning("sso: refused: %s", exc)
            return back("denied")
        except (ConnectionError, OSError, ValueError) as exc:
            log.warning("sso: sign-in from %s failed: %s", ip, exc)
            return back("failed")
        await state["auth"].logout(request.cookies.get(cookie))
        response = back()
        response.set_cookie(cookie, token, max_age=int(state["auth"].cfg.session_hours * 3600),
                            httponly=True, secure=web.secure, samesite="strict", path="/")
        return response

    @app.post("/api/logout", dependencies=[Depends(same_origin)])
    async def logout(request: Request, response: Response):
        s = await state["auth"].session(request.cookies.get(cookie), active=False)
        if s:
            journal.record(state["store"], s, "logout", "", f"from {request.state.client_ip}")
        await state["auth"].logout(request.cookies.get(cookie))
        response.delete_cookie(cookie, path="/", secure=web.secure, httponly=True,
                               samesite="strict")
        return {"ok": True}

    # The page asks here whether it is still logged in; asking is not activity. Only
    # when the user really does something does it report that with the POST.
    @app.get("/api/session")
    async def session_check(request: Request):
        if not await state["auth"].session(request.cookies.get(cookie), active=False):
            raise HTTPException(401, "login required")
        return {"ok": True}

    # For the heartbeat in the top bar. Like the check above it is not activity.
    @app.get("/api/health")
    async def health(request: Request):
        user = await user_of(request, active=False)
        shown = [s.id for s in access.view(cfg, user).all_switches() if s.id not in cfg.disabled]
        failing = await asyncio.to_thread(state["store"].failing)
        status = await state["store"].astatus_all()
        seen = access.view(cfg, user)

        def named(switch_id: str, **more: Any) -> dict[str, Any]:
            sw = seen.switch(switch_id)
            return {"id": switch_id, "name": sw.name, "site": seen.site(sw.site_id).name, **more}

        acks = await asyncio.to_thread(state["store"].acks_all)

        def quiet(i: str) -> dict[str, Any] | None:          # somebody said: known, until it answers again
            return (acks.get(i) or {}).get(OFFLINE_ACK)

        broken = [named(i, problems=found) for i in shown
                  if (found := ((status.get(i) or {}).get("summary") or {}).get("problems"))]
        polled = await asyncio.to_thread(state["store"].polled)
        server = await asyncio.to_thread(server_warnings, acks.get(SERVER_ACKS) or {}) if user["admin"] else []
        return {"changes": state["changes"], "switches": len(shown), "offline": sum(1 for i in shown if i in failing and not quiet(i)), "hardware": len(broken),
                "silent": [named(i, acked=(quiet(i) or {}).get("by")) for i in shown if i in failing][:200], "attention": broken[:200],
                "waiting": sum(1 for i in shown if i not in polled),            # server below: admins only
                "inbox": await asyncio.to_thread(state["unread"], user),
                "warnings": [w["text"] for w in server if not w["by"]], "server": server}

    def server_warnings(acked: dict[str, Any]) -> list[dict[str, Any]]:
        """Blocking. Current warnings with who acknowledged them; an acknowledgement of a
        warning that is gone is forgotten, so it shows again when it comes back. The factory
        community is acknowledged per switch: it comes back only for one that is new."""
        found, factory = state["status_warnings"](), state["factory_switches"]()
        keys = {k for k, _ in found}
        fixed = {OF_SWITCHES + s.id for s in cfg.all_switches() if not s.snmp.default_community}
        for key in set(acked):
            if key in fixed or (not key.startswith(OF_SWITCHES) and key not in keys):
                state["store"].ack_set(SERVER_ACKS, key, None)

        def by(key: str) -> str | None:
            if not key.startswith(OF_SWITCHES):
                return (acked.get(key) or {}).get("by")
            names = [(acked.get(OF_SWITCHES + i) or {}).get("by") for i in factory]
            return names[-1] if names and all(names) else None
        return [{"key": k, "text": t, "by": by(k)} for k, t in found]

    def mark_server(key: str, user: str | None) -> None:
        """Blocking. user None = not acknowledged any more."""
        rows = [OF_SWITCHES + i for i in state["factory_switches"]()] if key.startswith(OF_SWITCHES) else [key]
        for row in rows:
            state["store"].ack_set(SERVER_ACKS, row, user, time.time())

    @app.post("/api/health/server", dependencies=[Depends(same_origin)])
    async def acknowledge_server(body: ServerAck, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators acknowledge server warnings")
        if body.ack and body.key not in {k for k, _ in await asyncio.to_thread(state["status_warnings"])}:
            raise HTTPException(409, "this warning is gone")
        await asyncio.to_thread(mark_server, body.key, user["username"] if body.ack else None)
        log.warning("user %s %s the server warning %r", user["username"],
                    "acknowledged" if body.ack else "took back the acknowledgement of", body.key[:60])
        return {"ok": True}

    @app.post("/api/health/ack-all", dependencies=[Depends(same_origin)])
    async def acknowledge_all(request: Request, user=Depends(require_user)):
        """Everything the heartbeat lists now that this user may acknowledge."""
        store, now, name, done = state["store"], time.time(), user["username"], 0
        if roles.may(user, "switches"):
            seen = access.view(cfg, roles.narrowed(user, "switches"))
            failing = await asyncio.to_thread(store.failing)
            status = await store.astatus_all()                    # problems here: not yet acknowledged
            acks = await asyncio.to_thread(store.acks_all)
            for sw in seen.all_switches():
                if sw.id in cfg.disabled:
                    continue
                todo = list(((status.get(sw.id) or {}).get("summary") or {}).get("problems") or [])
                if sw.id in failing and OFFLINE_ACK not in (acks.get(sw.id) or {}):
                    todo.append(OFFLINE_ACK)
                for problem in todo:
                    await asyncio.to_thread(store.ack_set, sw.id, problem, name, now)
                done += len(todo)
        if user["admin"]:
            acked = (await asyncio.to_thread(store.acks_all)).get(SERVER_ACKS) or {}
            for warning in await asyncio.to_thread(server_warnings, acked):
                if not warning["by"]:
                    await asyncio.to_thread(mark_server, warning["key"], name)
                    done += 1
        request.state.journal_detail = f"{done} warnings"
        log.warning("user %s acknowledged all warnings (%d)", name, done)
        return {"ok": True, "acknowledged": done}

    @app.get("/api/whats-new")
    async def whats_new(user=Depends(require_user)):
        """The notes of the running release first, then older ones (for everybody who is logged in)."""
        found = await asyncio.to_thread(news.releases)
        ahead = [r for r in found if r["version"] == "Unreleased"]       # renamed to the version at a release
        found = [r for r in found if r not in ahead]
        running = [r for r in found if r["version"] == __version__]
        return {"version": __version__, "unreleased": ahead[0] if ahead else None, "running": running[0] if running else (found[0] if found else None),
                "older": [r for r in found if r not in running][: 10]}

    @app.post("/api/session", dependencies=[Depends(same_origin)])
    async def session_active(_user=Depends(require_user)):
        return {"ok": True}

    async def headline() -> str:
        """The heading set for the login page replaces the title in the top bar; none set: the configured title."""
        stored = await asyncio.to_thread(state["store"].settings_get)
        return stored.get("login_heading") or cfg.title

    def language_key(user: dict[str, Any]) -> str:
        return f"language:{user['source']}:{authmod.name_key(user['source'], user['username'])}"

    @app.post("/api/me/language", dependencies=[Depends(same_origin)])
    async def set_language(body: Language, user=Depends(require_user)):
        await asyncio.to_thread(state["store"].settings_set, {language_key(user): body.language})
        return {"ok": True}

    @app.get("/api/me")
    async def me(request: Request, user=Depends(require_user)):
        return {"password_expired": bool(user.get("password_expired")), "password_min": state["auth"].cfg.password_min,
                "portable": winport.portable,
                # tells a new installation from the one before: the browser keeps what it stored for this address
                "install": int(os.path.getmtime(cfg.config_path)) if winport.portable else 0,
                "setup_pending": not winport.portable and user["admin"] and (await asyncio.to_thread(state["store"].settings_get)).get(wizard.NAME) == "pending",
                "user": user["username"], "title": await headline(), "demo": cfg.demo, "version": __version__,
                "idle_minutes": state["auth"].idle_limit(user) / 60,
                "events": user["admin"] or bool(user.get("ports")),
                "admin": user["admin"], "can_change_password": user["source"] == "local",
                "sso": user["source"] == "oidc",
                "otp": None if user.get("simulated_by") else await state["auth"].otp_status(user["source"], user["username"]),
                "can_edit_colors": roles.may(user, "colors") or listed(user, cfg.color_editors),
                "can_discover": (roles.may(user, "discover") or listed(user, cfg.discovery_users))
                                and bool(cfg.discovery_networks),
                "client_ip": client_ip(request), "frozen": state.get("frozen"), "simulated_by": user.get("simulated_by"), "features": user["features"],
                "language": (await asyncio.to_thread(state["store"].settings_get)).get(language_key(user)),
                "freeze_with": await freeze.method(state["auth"], user) if user["admin"] else None}

    def imported(site: str) -> dict[int, tuple[str, str]]:
        """Imports that apply to a site: its own over the one for all sites."""
        store = state["store"]
        return {**store.colors_get(), **(store.colors_get(site) if site else {})}

    async def vlan_colors(site: str = "", user: dict[str, Any] | None = None) -> dict[str, str]:
        """config.yaml colours, overridden by imported ones; only the VLANs the user may see."""
        found = await asyncio.to_thread(imported, site)
        both = {str(k): v for k, v in {**cfg.vlan_colors, **{k: c for k, (c, _) in found.items()}}.items()}
        return vlanrules.limit_map(both, (user or {}).get("vlans"))

    async def vlan_types(site: str = "", user: dict[str, Any] | None = None) -> dict[str, str]:
        store = state["store"]                  # types do not depend on whether the colour is in use
        found = await asyncio.to_thread(lambda: {**store.colors_types(), **(store.colors_types(site) if site else {})})
        return vlanrules.limit_map({str(k): t for k, t in found.items()}, (user or {}).get("vlans"))

    @app.get("/api/login-page")                 # no login: the login page itself asks
    async def login_page():
        stored = await asyncio.to_thread(state["store"].settings_get)
        provider = state["auth"].cfg.oidc
        return {**{key: login_text(stored, key) for key in LOGIN_DEFAULTS},
                "sso": provider.button if provider else "",
                "reset": mail.load(stored.get("mail"))["method"] != "off"}

    @app.post("/api/login-page", dependencies=[Depends(same_origin)])
    async def set_login_page(body: LoginText, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators change the login page")
        await asyncio.to_thread(state["store"].settings_set,
                                {f"login_{k}": "" if v == LOGIN_DEFAULTS[k] else v for k, v in body.model_dump().items()})
        log.warning("user %s changed the text of the login page", user["username"])
        return await login_page()

    @app.get("/api/options")
    async def get_options(user=Depends(require_user)):
        stored = await asyncio.to_thread(state["store"].settings_get)
        return {key: stored.get(f"opt_{key}") if stored.get(f"opt_{key}") in allowed else default
                for key, (default, allowed) in OPTIONS.items()}

    @app.post("/api/options", dependencies=[Depends(same_origin)])
    async def set_options(body: Options, user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators change the general options")
        await asyncio.to_thread(state["store"].settings_set, {f"opt_{k}": v for k, v in body.model_dump().items()})
        log.warning("user %s changed the general options", user["username"])
        return await get_options(user)

    def placed(sw, seen) -> dict[str, Any]:
        """What the ☰ of a switch needs: added here, or moved away from its config.yaml site."""
        origin = inventory.home(cfg, sw.id)
        moved = origin and origin.id != sw.site_id and seen.site(origin.id)
        shown = [seen.site(i) for i in (sw.site_id, *sw.also)]
        return {"added": bool(sw.snmp_from), "home": {"id": origin.id, "name": seen.site(origin.id).title} if moved else None,
                "in_sites": [{"id": s.id, "name": seen.label(s)} for s in shown if s]}

    # --- data (read-only) ----------------------------------------------------
    @app.get("/api/sites")
    async def sites(user=Depends(require_user)):
        seen = access.view(cfg, user)
        status = await state["store"].astatus_all()
        old = versions.older(status)               # before anything is taken out for this user: all switches compare
        pos = await asyncio.to_thread(state["store"].order_get)

        def ordered(kind: str, items: list) -> list:      # unknown ones keep the config order, last
            return sorted(items, key=lambda x: pos.get((kind, x.id), len(pos) + 10**6))

        own = await asyncio.to_thread(state["store"].colors_sites)
        colored = {s.id: {"vlan_colors": await vlan_colors(s.id, user), "vlan_types": await vlan_types(s.id, user),
                          "own_colors": True} for s in seen.sites if s.id in own}

        marks = await asyncio.to_thread(tags.labels, state["store"])
        acks = await asyncio.to_thread(state["store"].acks_all)
        if user.get("vlans") is not None:          # the small front panels name the VLANs of each port
            status = {i: {**st, "summary": vlanrules.limit_summary(st.get("summary"), user["vlans"])} for i, st in status.items()}

        for sid in [i for i in status if seen is not cfg and seen.switch(i) and access.port_rules(seen, i) is not None]:
            row = await state["store"].aget(sid) or {}         # the small panel shows their ports only
            snapshot = row.get("snapshot")
            if snapshot:
                access.scrub(cfg, seen, sid, snapshot,          # names: to know an uplink by its neighbour's name
                             {i: (st.get("summary") or {}).get("sys_name") for i, st in status.items()})
                status[sid] = {**status[sid], "summary": summarize(snapshot)}

        racks = await asyncio.to_thread(state["store"].racks)
        vrrp = topology.vrrp_roles(cfg, await asyncio.to_thread(state["store"].router_pairs), seen)

        def can(site_id: str) -> list[str]:          # for the menus; every action checks again
            return [r for r in roles.RIGHTS if user["admin"] or site_id in user["rights"][r]]

        if not user["admin"]:                  # interfaces of routers are for administrators
            status = {i: {**st, "summary": {k: v for k, v in st["summary"].items() if k != "ifaces"}} if st.get("summary") else st
                      for i, st in status.items()}
        links: dict[str, list[int]] = {}
        if user["admin"] and any(s.kind == "router" for s in seen.all_switches()):
            rows = await asyncio.to_thread(state["store"].snapshots_all)
            declared = await asyncio.to_thread(state["store"].links_declared)
            for router in (s for s in seen.all_switches() if s.kind == "router"):
                mine = [i.get("name") for i in ((rows.get(router.id) or {}).get("snapshot") or {}).get("interfaces") or []
                        if str(i.get("type", "")).startswith(("ether", "wlan", "wifi"))][:64]
                found = topology.router_uplinks(cfg, rows, declared, router.id)
                links[router.id] = [1 if any(u["interface"] == name and (not u["declared"] or u.get("active")) for u in found)
                                    else 2 if any(u["interface"] == name for u in found) else 0 for name in mine]

        return {
            **({"removed": removal.listing(cfg)} if user["admin"] else {}),
            **({"dismissed": [{"host": h, **v} for h, v in sorted((await asyncio.to_thread(state["store"].dismissed_all)).items())]}
               if user["admin"] else {}),
            "title": await headline(),
            "poll_interval_s": cfg.poll_interval_s,
            "vlan_colors": await vlan_colors("", user), "vlan_types": await vlan_types("", user),
            "sites": [{
                "id": site.id, "name": site.title, "plain": site.name, "floor": site.floor,
                "description": site.description,
                "added": site.added,                       # only these can be deleted
                "parent": site.parent if seen.site(site.parent) else "", "label": seen.label(site),
                "can": can(site.id), "tags": marks.get(("site", site.id), []),
                **colored.get(site.id, {}),
                **by_kind([{"id": sw.id, "name": sw.name, "kind": sw.kind, "host": sw.host, **placed(sw, seen), "guest": cfg.switch(sw.id).site_id != site.id,
                              "tags": marks.get(("switch", sw.id), []), "rack": racks.get(sw.id, ""), "vrrp": vrrp.get(sw.id),
                              **(status.get(sw.id) or {}), "disabled": cfg.disabled.get(sw.id),
                              **({"older": True} if sw.id in old else {}),
                              **({"links": links[sw.id]} if sw.id in links else {}),
                              "pos": pos.get(("switch", sw.id)),             # one order for switches and routers
                              "offline_ack": (acks.get(sw.id) or {}).get(OFFLINE_ACK)}
                             for sw in ordered("switch", site.switches + [s for s in seen.all_switches() if site.id in s.also])]),
            } for site in ordered("site", seen.sites)],
        }

    def by_kind(devices: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        return {"switches": [d for d in devices if d["kind"] != "router"],
                "routers": [d for d in devices if d["kind"] == "router"]}

    async def decorate(own_id: str, snapshot: dict[str, Any], seen: config.AppCfg) -> None:
        """Neighbours of a snapshot, as this user may see them, with links to known switches."""
        status = await state["store"].astatus_all()
        own = await asyncio.to_thread(state["store"].router_addresses)
        sys_names = neighbors.names((sid, (st.get("summary") or {}).get("sys_name"), own.get(sid, ())) for sid, st in status.items())
        access.scrub(cfg, seen, own_id, snapshot, sys_names)
        for port in snapshot.get("ports") or []:
            port["neighbors"] = neighbors.of(port)
            port.pop("lldp", None)
            for lldp in port["neighbors"]:
                other_id = neighbors.known_switch(cfg, own_id, lldp, sys_names)
                lldp["switch_id"] = other_id
                if other_id and cfg.switch(other_id).kind == "router":
                    lldp["router"] = True
                chassis = (lldp.get("chassis") or "").replace(":", "")
                if len(chassis) == 12:                  # a MAC address: say it and who made it
                    lldp["vendor"] = clients.vendor(chassis)
                other = seen.switch(other_id) if other_id else None
                if other and other.snmp_from:           # added in the UI: can be taken out again
                    lldp["added"] = {"host": other.host, "site": seen.site(other.site_id).name}
        await name_neighbours(snapshot)

    async def mark_access_points(switch_id: str, snapshot: dict[str, Any]) -> None:
        """Ports with a device an administrator typed as AP (LLDP does not always say it)."""
        store = state["store"]
        types = {m: t for m, t in devicetypes.load(await asyncio.to_thread(store.settings_get)).items() if t == "AP"}
        if not types:
            return
        sightings = (await asyncio.to_thread(store.clients_of, switch_id))[0] if cfg.client_search_days else {}
        links = {p.get("port") for p in snapshot.get("ports") or []
                 if any(n.get("switch_id") or n.get("bridge") for n in neighbors.of(p))}
        found = devicetypes.on_ports(types, {switch_id: {"snapshot": snapshot}}, sightings, switch_id, links,
                                     time.time() - 2.5 * cfg.poll_interval_s)
        for port in snapshot.get("ports") or []:
            if port.get("port") in found and port.get("oper") == "up":
                port["ap"] = True

    async def watcher(request: Request, live: bool = False) -> dict[str, Any]:
        return await user_of(request, active=not live and request.headers.get("x-background") != "1")      # auto-refresh alone must not keep a login alive

    @app.get("/api/switches/{switch_id}")
    async def switch(switch_id: str, live: bool = False, user=Depends(watcher)):
        seen = access.view(cfg, user)
        sw = seen.switch(switch_id)                   # a hidden switch is an unknown one
        if not sw:
            raise HTTPException(404, "unknown switch")
        row, refreshing = await state["poller"].view(sw.id, cfg.live_min_s if live else None)
        row = row or {}
        site = cfg.site(sw.site_id)
        snapshot = row.get("snapshot")
        if snapshot:
            state["patch"].overlay(sw.id, snapshot)
            await decorate(sw.id, snapshot, seen)
            if user["admin"]:                          # device types are the administrators' notes
                await mark_access_points(sw.id, snapshot)
            topology.declared_on(seen, await asyncio.to_thread(state["store"].links_declared), sw.id,
                                 snapshot.get("ports") or [], bool(user["admin"]))
            if not user["admin"] and snapshot.get("kind") == "router":
                snapshot["interfaces"] = []
        changes = await asyncio.to_thread(state["store"].changes_of, sw.id)
        if user.get("vlans") is not None:
            changes = vlanrules.limit_changes(changes, user["vlans"])
        changes = access.port_changes(seen, sw.id, snapshot, changes)
        return {"id": sw.id, "name": sw.name, "host": sw.host,
                "rack": (await asyncio.to_thread(state["store"].racks)).get(sw.id, ""),
                "site": {"id": site.id, "name": site.title},
                "vrrp": topology.vrrp_roles(cfg, await asyncio.to_thread(state["store"].router_pairs), seen).get(sw.id),
                **placed(sw, seen),
                "vlan_colors": await vlan_colors(site.id, user), "vlan_types": await vlan_types(site.id, user),
                "last_poll": row.get("last_poll"), "last_ok": row.get("last_ok"),
                "error": row.get("error"), "data": snapshot, "refreshing": refreshing,
                "disabled": cfg.disabled.get(sw.id),
                "older": sw.id in versions.older(await state["store"].astatus_all()),
                "snmp_version": sw.snmp.version if user["admin"] and sw.kind == "switch" else None,
                "changes": changes,
                "acked": (await asyncio.to_thread(state["store"].acks_all)).get(sw.id, {})}

    # --- changes (permitted users only) ----------------------------------------
    # Each of these returns the user limited to the sites where they hold the right.
    def color_editor(user=Depends(require_user)):
        if not (roles.may(user, "colors") or listed(user, cfg.color_editors)):
            raise HTTPException(403, "you may not change VLAN colours")
        return roles.narrowed(user, "colors")

    def operator(user=Depends(require_user)):
        if not roles.may(user, "switches"):
            raise HTTPException(403, "you may not disable or enable switches")
        return roles.narrowed(user, "switches")

    def color_scope(site: str, user: dict[str, Any]) -> str:
        """All sites is for administrators; others change only sites they see."""
        if not site:
            if not user["admin"]:
                raise HTTPException(403, "only administrators change the colours of all sites")
        elif not access.view(cfg, user).site(site):
            raise HTTPException(404, "unknown site")
        return site

    @app.get("/api/vlan-colors/{vid}")
    async def color_origin(vid: int = PathParam(ge=1, le=4094), user=Depends(require_user)):
        """Where the colour of one VLAN is defined: config.yaml, the import for all sites, the imports of
        sites this user sees. The page shows the all-sites colour; a site's own one wins on its pages.
        Debug help for administrators."""
        if not user["admin"]:
            raise HTTPException(403, "only administrators may look at this")
        seen = access.view(cfg, user)
        store = state["store"]
        everywhere = await asyncio.to_thread(store.colors_get)
        own = await asyncio.to_thread(store.colors_sites)
        scopes = [{"scope": "config.yaml", "color": cfg.vlan_colors[vid]}] if vid in cfg.vlan_colors else []
        if vid in everywhere:
            scopes.append({"scope": "imported for all sites", "color": everywhere[vid][0]})
        for site in seen.sites:
            if site.id in own:
                mine = await asyncio.to_thread(store.colors_get, site.id)
                if vid in mine:
                    scopes.append({"scope": f"imported for the site {seen.label(site)}", "color": mine[vid][0]})
        return {"vlan": vid, "scopes": scopes, "all_sites": (await vlan_colors()).get(str(vid))}

    @app.post("/api/vlan-colors", dependencies=[Depends(same_origin)])
    async def import_colors(body: Colors, user=Depends(color_editor)):
        site = color_scope(body.site, user)
        await asyncio.to_thread(state["store"].colors_set, body.colors, body.types, site, body.manual)
        log.warning("user %s imported %d VLAN colour(s) for %s", user["username"], len(body.colors),
                    site or "all sites")
        return {"vlan_colors": await vlan_colors(site, user)}

    @app.post("/api/vlan-colors/restore", dependencies=[Depends(same_origin)])
    async def restore_color(vlan: int = Query(ge=1, le=4094), user=Depends(color_editor)):
        """A colour changed by hand goes back to the one of the import (all sites)."""
        site = color_scope("", user)
        if not await asyncio.to_thread(state["store"].colors_restore, vlan):
            raise HTTPException(404, "this VLAN has no imported colour")
        log.warning("user %s restored the imported colour of VLAN %d", user["username"], vlan)
        return {"vlan_colors": await vlan_colors(site, user)}

    @app.delete("/api/vlan-colors", dependencies=[Depends(same_origin)])
    async def clear_colors(site: str = "", vlan: int | None = Query(None, ge=1, le=4094), user=Depends(color_editor)):
        site = color_scope(site, user)
        await asyncio.to_thread(state["store"].colors_clear, site, vlan)
        log.warning("user %s removed the imported %s of %s", user["username"],
                    f"colour of VLAN {vlan}" if vlan else "VLAN colours", site or "all sites")
        return {"vlan_colors": await vlan_colors(site, user)}

    def discoverer(user=Depends(require_user)):
        if not (roles.may(user, "discover") or listed(user, cfg.discovery_users)):
            raise HTTPException(403, "you may not discover or manage switches")
        return roles.narrowed(user, "discover")

    def visible(row: dict[str, Any], user: dict[str, Any]) -> bool:
        """A discovered entry belongs to the site it is in, else to where it was seen;
        one entered by hand and not added belongs to no site."""
        current = next((s for s in cfg.all_switches() if s.host == row["host"]), None)
        if not user["admin"] and not current and not is_switch(row["model"], row["descr"]):
            return False                # routers, servers, ...: only administrators see them
        if user["sites"] is None:
            return True
        seen = access.view(cfg, user)
        if current:
            return seen.switch(current.id) is not None
        if row["site_id"]:
            return row["site_id"] in user["sites"]
        return not row["seen_on"] or seen.switch(row["seen_on"]) is not None

    def seen_ports(row: dict[str, Any], snapshot: dict[str, Any] | None) -> list[dict[str, Any]]:
        """All ports of the switch that saw it which have this address now, forwarding first."""
        found = [{"port": p.get("port"), "blocked": p.get("stp") == "blocked"}
                 for p in (snapshot or {}).get("ports") or []
                 if any(n.get("address") == row["host"] for n in neighbors.of(p))]
        return sorted(found, key=lambda p: (p["blocked"], p["port"])) or [
            {"port": row["seen_port"], "blocked": False}]

    def describe(row: dict[str, Any], user: dict[str, Any], polled: dict[str, Any]) -> dict[str, Any]:
        """One discovered entry as the UI needs it."""
        mine = access.view(cfg, user)
        seen = mine.switch(row["seen_on"])
        site = cfg.site(seen.site_id) if seen else None
        current = next((s for s in cfg.all_switches() if s.host == row["host"]), None)
        where = seen.name if seen else row["seen_on"] if mine is cfg else "another site"
        return {"host": row["host"], "name": row["found_name"], "model": row["model"],
                "descr": row["descr"], "found_at": row["found_at"], "first_at": row["first_at"] or row["found_at"],
                "switch": is_switch(row["model"], row["descr"]) or is_router(row["model"], row["descr"]),   # can be added
                "router": is_router(row["model"], row["descr"]),
                "ptr": row["ptr"], "ptr_ok": bool(row["ptr_ok"]),
                "seen_on": {"name": where, "port": row["seen_port"], "ports": seen_ports(
                    row, (polled.get(seen.id) or {}).get("snapshot") if seen else None)}
                           if row["seen_on"] not in ("", SCANNED) else None,
                "scanned": row["seen_on"] == SCANNED and not row["via"],
                "this_site": {"id": site.id, "name": site.title} if site else None,
                "via": {"host": row["via"], "port": row["via_port"]} if row["via"] else None,
                "switch_id": current.id if current else None,    # shown and polled now
                "site": {"id": current.site_id, "name": cfg.site(current.site_id).title} if current else None,
                "added": bool(row["site_id"])}                   # added in the web UI

    async def entry(host: str, user: dict[str, Any]) -> dict[str, Any]:
        rows = await asyncio.to_thread(state["store"].discovered_all)
        row = next((r for r in rows if r["host"] == host), None)
        if not row or not visible(row, user):
            raise HTTPException(404, "not in the list of discovered switches")
        return row

    async def seeing(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Stored data of the switches that saw these entries; no other snapshot is read."""
        ids = {r["seen_on"] for r in rows if r["seen_on"]}
        return await asyncio.to_thread(lambda: {i: state["store"].get(i) or {} for i in ids})

    async def described(host: str, user: dict[str, Any]) -> dict[str, Any]:
        row = await entry(host, user)
        return describe(row, user, await seeing([row]))

    @app.get("/api/discovered")
    async def discovered(user=Depends(discoverer)):
        rows = await asyncio.to_thread(state["store"].discovered_all)
        shared = await asyncio.to_thread(state["store"].virtual_addresses)
        added = {s.host for s in cfg.all_switches()}
        rows = [r for r in rows if visible(r, user) and (r["host"] in added or r["host"] not in shared)]
        polled = await seeing(rows)
        return {"entries": [describe(r, user, polled) for r in rows],
                "snmp_sources": [{"id": inventory.DEFAULTS, "name": "Default SNMP settings"}] + [
                    {"id": s.id, "name": f"Same as {s.name}"} for s in access.view(cfg, user).all_switches() if not s.snmp_from] + [
                    {"id": f"{inventory.PROFILE}{pid}", "name": f"Profile: {name}"}
                    for pid, (name, _c) in sorted(cfg.snmp_profiles.items(), key=lambda kv: kv[1][0].casefold())]}

    async def probe(template: config.SwitchCfg, address: str, user: dict, seen_on: str, port: int,
                    via: str = "", via_port: int = 0):
        """Ask one device for name and model and remember it. 'address' is already checked."""
        if probe_lock.locked() or time.monotonic() - probed.get(address, -DISCOVER_MIN_S) < DISCOVER_MIN_S:
            raise HTTPException(429, "discovery is busy, try again in a few seconds")
        async with probe_lock:
            probed[address] = time.monotonic()
            log.warning("user %s probes %s (%s)", user["username"], address,
                        f"seen by {via} port {via_port}" if via else
                        f"seen on {seen_on} port {port}" if seen_on else "entered by hand")
            try:
                found = await asyncio.wait_for(state["identify"](neighbors.target(template, address)), 20)
            except (ConnectionError, OSError, TimeoutError) as exc:
                return {"address": address, "ok": False, "error": str(exc) or "timeout"}
            ptr, ptr_ok = await reverse_checked(address)
        new = await asyncio.to_thread(
            state["store"].discovered_save, address, found.get("name", ""), found.get("model", ""),
            found.get("descr", ""), seen_on, port, template.id if template.id == inventory.DEFAULTS
            else template.snmp_from or template.id, time.time(), ptr, ptr_ok, via, via_port)
        if new and (is_switch(found.get("model"), found.get("descr")) or is_router(found.get("model"), found.get("descr"))):
            await asyncio.to_thread(state["store"].discovered_note, address, found.get("name") or found.get("model") or "", time.time())
        try:
            return {"ok": True, "address": address, "entry": await described(address, user)}
        except HTTPException:           # kept, but not for this user: a device that is not a switch
            return {"address": address, "ok": False, "error": "no switch found at this address"}

    @app.post("/api/discovered/check", dependencies=[Depends(same_origin)])
    async def check(body: Check, user=Depends(discoverer)):
        """A switch entered by hand: look it up, ask it, put it on the list."""
        wanted = body.address.strip().rstrip(".")
        if not config._valid_host(wanted):
            raise HTTPException(422, "not an IP address or host name")
        template = inventory.template(cfg, body.snmp_from)
        if not template or (body.snmp_from != inventory.DEFAULTS
                            and not access.view(cfg, user).switch(body.snmp_from)):
            raise HTTPException(422, "unknown SNMP settings")
        addresses = [wanted] if _is_ip(wanted) else await dns.resolve(wanted)
        if not addresses:
            raise HTTPException(422, f"'{wanted}' has no IPv4 address in DNS")
        address, reason = None, ""
        for candidate in addresses:
            try:      # SNMP credentials go there: same rules as for a neighbour
                address = neighbors.probe_address(cfg, {"address": candidate})
                break
            except ValueError as exc:
                reason = str(exc)
        if not address:
            raise HTTPException(422, reason)
        if any(s.host.casefold() in (address, wanted.casefold()) for s in cfg.all_switches()):
            raise HTTPException(409, "this switch is already in the overview")
        rows = await asyncio.to_thread(state["store"].discovered_all)
        if any(r["host"] == address and not visible(r, user) for r in rows):
            raise HTTPException(409, "this address is already known")
        return await probe(template, address, user, "", 0)

    @app.post("/api/discovered/{host}/dns", dependencies=[Depends(same_origin)])
    async def look_up_again(host: str, user=Depends(discoverer)):
        await entry(host, user)                 # DNS only, and only for listed addresses
        await look_up(host)
        return {"entry": await described(host, user)}

    @app.post("/api/discovered/{host}/add", dependencies=[Depends(same_origin)])
    async def add(host: str, body: Place, user=Depends(discoverer)):
        mine = access.view(cfg, user)
        if body.site == "new" and not user["admin"]:
            raise HTTPException(403, "only administrators create sites")
        async with inventory_lock:
            row = await entry(host, user)
            if any(s.host == host for s in cfg.all_switches()):
                raise HTTPException(409, "this address is already a switch")
            seen, parent = mine.switch(row["seen_on"]), inventory.template(cfg, row["snmp_from"])
            try:       # it will be polled with credentials: same rules as for a probe
                neighbors.probe_address(cfg, {"address": host})
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            if not parent:
                raise HTTPException(422, "its SNMP settings are gone; discover it again")
            if body.site == "this":
                if not seen:
                    raise HTTPException(422, "the switch that saw it is gone; use a new site")
                site_name = cfg.site(seen.site_id).name
            elif body.site == "existing":
                chosen = mine.site(body.site_id)
                if not chosen:
                    raise HTTPException(422, "this site does not exist any more")
                site_name = chosen.name
            else:
                site_name = body.site_name
            if not body.name or not site_name:
                raise HTTPException(422, "a switch name and a site name are needed")
            switch_id, site_id, site_name = inventory.placement(cfg, body.name, site_name)
            if body.site != "new":              # by id: two sites may have the same name
                site_id = seen.site_id if body.site == "this" else chosen.id
            store = state["store"]
            if not cfg.site(site_id):
                await asyncio.to_thread(store.site_forget_grants, site_id)
            await asyncio.to_thread(store.discovered_place, host, switch_id, body.name, site_id, site_name)
            state["poller"].forget(switch_id)
            await reapply()
            log.warning("user %s added switch %s (%s) to site %s", user["username"], switch_id, host, site_id)
        return {"switch_id": switch_id, "site_id": site_id}

    @app.post("/api/discovered/{host}/move", dependencies=[Depends(same_origin)])
    async def move(host: str, body: Move, user=Depends(discoverer)):
        """Another site for a switch added in the UI; its name, id and data stay."""
        if body.site == "new" and not user["admin"]:
            raise HTTPException(403, "only administrators create sites")
        async with inventory_lock:
            row = await entry(host, user)
            current = next((s for s in cfg.all_switches() if s.host == host), None)
            if not current or not current.snmp_from:
                raise HTTPException(422, "only switches added here can be moved; "
                                         "others are changed in config.yaml")
            if body.site == "existing":
                chosen = access.view(cfg, user).site(body.site_id)
                if not chosen:
                    raise HTTPException(422, "this site does not exist any more")
                site_id, site_name = chosen.id, chosen.name
            else:
                if not body.site_name:
                    raise HTTPException(422, "a site name is needed")
                _sid, site_id, site_name = inventory.placement(cfg, current.name, body.site_name)
            store = state["store"]
            if not cfg.site(site_id):
                await asyncio.to_thread(store.site_forget_grants, site_id)
            await asyncio.to_thread(store.discovered_place, host, row["switch_id"], row["switch_name"],
                                    site_id, site_name)
            await reapply()
            log.warning("user %s moved switch %s to site %s", user["username"], current.id, site_id)
        return {"switch_id": current.id, "site_id": site_id}

    @app.post("/api/discovered/{host}/unadd", dependencies=[Depends(same_origin)])
    async def unadd(host: str, user=Depends(discoverer)):
        """Takes a switch added in the UI out of its site again; it stays in the list."""
        async with inventory_lock:
            row = await entry(host, user)
            if not row["site_id"]:
                raise HTTPException(422, "this switch was not added here")
            store = state["store"]
            current = next((s for s in cfg.all_switches() if s.host == host and s.snmp_from), None)
            switch_id = current.id if current else row["switch_id"]
            await asyncio.to_thread(store.discovered_unplace, host, switch_id)
            state["poller"].forget(switch_id)
            await reapply()
            log.warning("user %s removed switch %s from its site", user["username"], switch_id)
        return {"ok": True}

    @app.delete("/api/discovered/{host}", dependencies=[Depends(same_origin)])
    async def forget(host: str, user=Depends(discoverer)):
        async with inventory_lock:
            row = await entry(host, user)
            store = state["store"]
            current = next((s for s in cfg.all_switches() if s.host == host and s.snmp_from), None)
            await asyncio.to_thread(store.discovered_delete, host, current.id if current else None)
            if current:
                state["poller"].forget(current.id)
            await reapply()
            log.warning("user %s removed discovered entry %s%s", user["username"], host,
                        " and its added switch" if row["site_id"] else "")
        return {"ok": True}

    @app.post("/api/sites/{site_id}", dependencies=[Depends(same_origin)])
    async def rename_site(site_id: str, body: SiteName, user=Depends(discoverer)):
        async with inventory_lock:
            site = access.view(cfg, user).site(site_id)
            if not site:
                raise HTTPException(404, "unknown site")
            if not body.name:
                raise HTTPException(422, "a site name is needed")
            if any(s.id != site_id and s.name.casefold() == body.name.casefold() for s in cfg.sites):
                raise HTTPException(409, "there is already a site with this name")
            real = cfg.site(site_id)                  # the user's view may hold a copy
            if body.name != real.name:
                await asyncio.to_thread(state["store"].site_rename, site_id, body.name, not real.added)
                real.name = body.name
            if body.floor is not None and body.floor != real.floor:
                await asyncio.to_thread(state["store"].site_floor_set, site_id, body.floor)
                real.floor = body.floor
            log.warning("user %s renamed site %s", user["username"], site_id)
        return {"ok": True}

    @app.delete("/api/sites/{site_id}", dependencies=[Depends(same_origin)])
    async def delete_site(site_id: str, user=Depends(discoverer)):
        async with inventory_lock:
            site = access.view(cfg, user).site(site_id)
            if not site:
                raise HTTPException(404, "unknown site")
            if not site.added:                              # in config.yaml: administrators
                await state["remove_site"](site_id, user)
                return {"ok": True}
            if len(cfg.within(site_id)) > 1 and not user["admin"]:
                raise HTTPException(403, "only administrators delete a site that has subsites")
            ids = [sw.id for sw in site.switches if sw.snmp_from]   # config ones keep their data
            store = state["store"]
            await asyncio.to_thread(store.site_delete, site_id, ids)
            for switch_id in ids:
                state["poller"].forget(switch_id)
            await reapply()
            log.warning("user %s deleted site %s (%d switches back to the list)", user["username"], site_id, len(ids))
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/move", dependencies=[Depends(same_origin)])
    async def move_switch(switch_id: str, body: Move, user=Depends(discoverer)):
        """Another site for any switch. config.yaml stays as it is: for its switches the
        new site is kept in the database, and moving back there forgets it."""
        if body.site == "new" and not user["admin"]:
            raise HTTPException(403, "only administrators create sites")
        async with inventory_lock:
            mine = access.view(cfg, user)
            sw = mine.switch(switch_id)
            if not sw:
                raise HTTPException(404, "unknown switch")
            if body.site == "existing":
                chosen = mine.site(body.site_id)
                if not chosen:
                    raise HTTPException(422, "this site does not exist any more")
                site_id, site_name = chosen.id, chosen.name
            else:
                if not body.site_name:
                    raise HTTPException(422, "a site name is needed")
                _sid, site_id, site_name = inventory.placement(cfg, sw.name, body.site_name)
            store = state["store"]
            target = cfg.site(site_id)
            if not target:
                await asyncio.to_thread(store.site_forget_grants, site_id)
            origin = inventory.home(cfg, sw.id)
            if sw.snmp_from:
                rows = await asyncio.to_thread(store.discovered_all)
                row = next(r for r in rows if r["host"] == sw.host)
                await asyncio.to_thread(store.discovered_place, sw.host, row["switch_id"], row["switch_name"],
                                        site_id, site_name)
            elif origin.id == site_id:
                await asyncio.to_thread(store.move_clear, sw.id)
            else:
                await asyncio.to_thread(store.move_set, sw.id, site_id, site_name,
                                        target is None or target.added)
            await reapply()
            log.warning("user %s moved switch %s to site %s", user["username"], sw.id, site_id)
        return {"switch_id": sw.id, "site_id": site_id}

    @app.post("/api/switches/{switch_id}/sites", dependencies=[Depends(same_origin)])
    async def show_in(switch_id: str, body: AlsoIn, user=Depends(require_user)):
        """Further sites a switch is shown in. Who sees a site then sees the switch, so this
        is for administrators."""
        if not user["admin"]:
            raise HTTPException(403, "only administrators show a switch in several sites")
        async with inventory_lock:
            sw = cfg.switch(switch_id)
            if not sw:
                raise HTTPException(404, "unknown switch")
            if any(not cfg.site(i) for i in body.sites):
                raise HTTPException(422, "this site does not exist any more")
            await asyncio.to_thread(state["store"].also_set, sw.id, sorted(set(body.sites) - {sw.site_id}))
            await reapply()
            log.warning("user %s shows switch %s also in: %s", user["username"], sw.id, ", ".join(body.sites) or "-")
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/enabled", dependencies=[Depends(same_origin)])
    async def enable_switch(switch_id: str, body: Enabled, user=Depends(operator)):
        """Disabled: not polled and not asked anything, until enabled again."""
        async with inventory_lock:
            sw = access.view(cfg, user).switch(switch_id)
            if not sw:
                raise HTTPException(404, "unknown switch")
            since = None if body.enabled else cfg.disabled.get(sw.id) or time.time()
            await asyncio.to_thread(state["store"].disabled_set, sw.id, since)
            if body.enabled:
                state["poller"].enable(sw.id)
            else:
                cfg.disabled[sw.id] = since
            log.warning("user %s %s switch %s", user["username"], "enabled" if body.enabled else "disabled", sw.id)
        return {"disabled": since}

    @app.post("/api/switches/{switch_id}/rack", dependencies=[Depends(same_origin)])
    async def set_rack(switch_id: str, body: Rack, request: Request, user=Depends(require_user)):
        """Where the switch is built in. Administrators, and the discover right for its home site."""
        if not (roles.may(user, "discover") or listed(user, cfg.discovery_users)):
            raise HTTPException(403, "you may not change the rack label")
        sw = access.view(cfg, roles.narrowed(user, "discover")).switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        rack = " ".join(body.rack.split())
        if rack and not rack.isprintable():
            raise HTTPException(422, "a rack label: printable characters only")
        store = state["store"]
        if body.rack_id:
            known = next((r for r in await asyncio.to_thread(store.racks_all) if r["id"] == body.rack_id), None)
            if known is None or not (user["admin"] or not known["site_id"] or access.view(cfg, user).site(known["site_id"])):
                raise HTTPException(404, "no such rack")
            async with state["rack_lock"]:
                await asyncio.to_thread(racks.check_place, store, body.rack_id, sw.id, body.position, body.units)
                await asyncio.to_thread(store.rack_assign, sw.id, body.rack_id, body.position, body.units)
            rack = known["name"]
        else:
            await asyncio.to_thread(store.rack_set, sw.id, rack)
        request.state.journal_detail = f"{sw.id}: {rack or 'removed'}"
        log.warning("user %s set the rack of switch %s", user["username"], sw.id)
        return {"ok": True, "rack": rack}

    @app.post("/api/switches/{switch_id}/offline", dependencies=[Depends(same_origin)])
    async def acknowledge_offline(switch_id: str, body: Offline, user=Depends(operator)):
        """A switch that does not answer is known (planned): no red pulse until it answers again."""
        sw = access.view(cfg, user).switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        if body.ack and switch_id not in await asyncio.to_thread(state["store"].failing):
            raise HTTPException(409, "the switch answers")
        await asyncio.to_thread(state["store"].ack_set, sw.id, OFFLINE_ACK,
                                user["username"] if body.ack else None, time.time())
        log.warning("user %s %s the missing answer of switch %s", user["username"],
                    "acknowledged" if body.ack else "took back the acknowledgement of", sw.id)
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/problems", dependencies=[Depends(same_origin)])
    async def acknowledge(switch_id: str, body: Acknowledge, user=Depends(operator)):
        """A hardware problem is known and harmless, until it changes."""
        sw = access.view(cfg, user).switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        snapshot = ((await state["store"].aget(sw.id)) or {}).get("snapshot") or {}
        if body.ack and body.problem not in ((snapshot.get("health") or {}).get("problems") or []):
            raise HTTPException(409, "the switch does not report this any more")
        await asyncio.to_thread(state["store"].ack_set, sw.id, body.problem,
                                user["username"] if body.ack else None, time.time())
        log.warning("user %s %s '%s' of switch %s", user["username"],
                    "acknowledged" if body.ack else "took back the acknowledgement of", body.problem, sw.id)
        return {"ok": True}

    @app.post("/api/switches/{switch_id}/ports/{port}/discover", dependencies=[Depends(same_origin)])
    async def discover(switch_id: str, port: int, address: str = "", user=Depends(discoverer)):
        """'address' only chooses among the neighbours stored for this port."""
        seen = access.view(cfg, user)
        sw = seen.switch(switch_id)
        if sw and sw.id in cfg.disabled:
            raise HTTPException(409, "this switch is disabled")
        row = (await state["store"].aget(switch_id) if sw else None) or {}
        if sw:
            status = await state["store"].astatus_all()
            access.scrub(cfg, seen, sw.id, row.get("snapshot"),
                         {sid: (st.get("summary") or {}).get("sys_name") for sid, st in status.items()})
        ports = (row.get("snapshot") or {}).get("ports") or []
        found = next((neighbors.of(p) for p in ports if p.get("port") == port), [])
        known = await asyncio.to_thread(state["store"].addresses_of, neighbors.macs_of(found))
        ask = [(n, neighbors.ask_address(cfg, sw.host, n, known)) for n in found] if sw else []
        lldp = next(((n, a) for n, a in ask if address in (n.get("address"), a)), None) if address else next(
            ((n, a) for n, a in ask if a), ask[0] if ask else None)
        if not lldp:
            raise HTTPException(404, "no neighbour known on this port")
        try:
            address = neighbors.probe_address(cfg, {"address": lldp[1]})
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return await probe(sw, address, user, switch_id, port)

    status.register(app, state, cfg, web, require_user)
    sizes.register(app, state, require_user, same_origin)
    freeze.register(app, state, require_user, same_origin)
    stpadvice.register(app, state, cfg, require_user, same_origin)
    igmp.register(app, state, cfg, require_user)
    assets.register(app, state, cfg, require_user, same_origin)
    comments.register(app, state, cfg, require_user, same_origin)
    features.register(app, state, require_user, same_origin)
    netbox.register(app, state, cfg, require_user)
    otpweb.register(app, state, require_user, same_origin, client_ip)
    clients.register(app, state, cfg, require_user, same_origin, dns.reverse)
    scan.register(app, state, cfg, require_user, same_origin, reverse_checked)
    removal.register(app, state, cfg, require_user, same_origin, inventory_lock, reapply)
    subsites.register(app, state, cfg, require_user, same_origin, inventory_lock, reapply)
    preview.register(app, state, cfg, discoverer, same_origin, entry, described, decorate,
                     vlan_colors, vlan_types, probe, visible)
    admin.register(app, state, cfg, cookie, require_user, same_origin, listed, web)
    async def found_for(user: dict[str, Any]) -> list[dict[str, Any]]:
        """Discovered, not added devices this user may see: drawn on the map."""
        if not (cfg.discovery_networks and (roles.may(user, "discover") or listed(user, cfg.discovery_users))):
            return []
        mine = roles.narrowed(user, "discover")
        hosts = {s.host for s in cfg.all_switches()}
        rows = await asyncio.to_thread(state["store"].discovered_all)
        hosts |= await asyncio.to_thread(state["store"].virtual_addresses)      # a role of a router, not a device
        return [r for r in rows if r["host"] not in hosts and visible(r, mine)]

    topology.register(app, state, cfg, require_user, same_origin, vlan_colors, found_for)
    vlans.register(app, state, cfg, require_user, vlan_colors, vlan_types)
    find.register(app, state, cfg, require_user)
    mapviews.register(app, state, require_user, same_origin)
    siterefresh.register(app, state, cfg, require_user, same_origin)
    measure.register(app, state, cfg, require_user, same_origin)
    dbcheck.register(app, state, require_user, same_origin)
    racks.register(app, state, cfg, require_user, same_origin)
    makers.register(app, state, cfg, require_user, lambda user: bool(user.get("admin")), same_origin)
    update.register(app, require_user, same_origin, releases_fn)

    def administrator(user=Depends(require_user)) -> dict[str, Any]:
        if not user["admin"]:
            raise HTTPException(403, "administrators only")
        return user

    settingsweb.register(app, state, cfg, administrator, same_origin, inventory_lock)
    portlimits.register(app, state, cfg, administrator, same_origin)
    snmpown.register(app, state, cfg, administrator, same_origin, inventory_lock, reapply)
    snmpprofiles.register(app, state, cfg, administrator, same_origin)
    apivlans.register(app, state, cfg, administrator, same_origin)
    if winport.portable:
        portable.register(app, state, cfg, administrator, same_origin)
    portadmin.register(app, state, cfg, administrator, same_origin)
    portops.register(app, state, cfg, administrator, same_origin)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "not found")}, status_code=404)
        return Response(_INDEX_HTML, media_type="text/html",
                        headers={"Cache-Control": "no-cache"})

    # --- static UI (no secrets in it; data comes from the API) ----------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index():
        return Response(_INDEX_HTML, media_type="text/html",
                        headers={"Cache-Control": "no-cache"})

    return app
