"""FastAPI web app: login, JSON API and static UI. Nothing is ever written to a switch.

Meant to run on 127.0.0.1 behind Caddy (HTTPS). Every API call except
/api/login needs a valid session.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import __version__
from . import auth as authmod
from . import access, admin, config, demo, dns as dnslib, find, inventory, neighbors, netaccess, snmp, topology, update, vlans
from .worker import Worker
from .poller import Poller
from .store import Store

log = logging.getLogger("switch_overview.web")
STATIC = Path(__file__).parent / "static"

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                               "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                               "base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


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


class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=authmod.MAX_PASSWORD)

    model_config = {"extra": "forbid"}


_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DISCOVER_MIN_S = 10          # same neighbour address at most every 10 s


class Colors(BaseModel):
    colors: dict[int, str] = Field(min_length=1, max_length=4094)
    types: dict[int, str] = Field(default_factory=dict, max_length=4094)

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

    model_config = {"extra": "forbid"}

    @field_validator("name")
    @classmethod
    def _clean(cls, v):
        return snmp.text(v)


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


def listed(user: dict[str, Any], names: tuple[str, ...]) -> bool:
    """Directory names are case-insensitive, local (htpasswd) names are not."""
    if user.get("source") == "ldap":
        return user["username"].casefold() in {n.casefold() for n in names}
    return user["username"] in names


def create_app(cfg: config.AppCfg, poll_fn=None, ldap=None, identify_fn=None, dns=None, releases_fn=None) -> FastAPI:
    web = WebCfg(**cfg.web)
    auth_cfg = authmod.parse(cfg.auth)
    cookie = "__Host-session" if web.secure else "session"
    state: dict[str, Any] = {}
    identify = identify_fn or (demo.identify if cfg.demo else snmp.identify)
    dns = dns or dnslib                   # needs resolve() and reverse()
    probe_lock = asyncio.Lock()           # one probe at a time
    probed: dict[str, float] = {}
    inventory_lock = asyncio.Lock()       # one change to the added switches at a time

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(cfg.database)
        snmp.reset_engines()
        worker = Worker()                  # SNMP decoding must not stall web requests
        state["identify"] = worker.wrap(identify)
        poller = Poller(cfg, store, worker.wrap(
            poll_fn or (demo.poll_switch if cfg.demo else snmp.poll_switch)))
        state.update(store=store, poller=poller,
                     auth=authmod.Authenticator(auth_cfg, store, ldap))
        inventory.apply(cfg, store.discovered_all(), store.moves_all())   # before start(): it prunes unknown ids
        for site_id, name in store.site_names().items():      # renamed in the web UI
            if (site := cfg.site(site_id)) and not site.added:
                site.name = name
        await poller.start()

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
            await poller.stop()
            await asyncio.to_thread(worker.stop)
            store.close()

    async def reapply() -> None:               # after any change to switches or sites
        store = state["store"]
        inventory.apply(cfg, await asyncio.to_thread(store.discovered_all),
                        await asyncio.to_thread(store.moves_all))

    async def reverse_checked(address: str) -> tuple[str, bool]:
        """PTR name, and whether its A record points back to the address."""
        ptr = snmp.text(await dns.reverse(address))
        return ptr, bool(ptr) and address in await dns.resolve(ptr)

    async def look_up(host: str) -> None:
        ptr, ptr_ok = await reverse_checked(host)
        if ptr:                                 # a failed lookup keeps what was known
            await asyncio.to_thread(state["store"].discovered_dns, host, ptr, ptr_ok)

    app = FastAPI(title="Switch Overview", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    refused_log = netaccess.LogThrottle()
    trusted = netaccess.parse_networks(web.trusted_proxies, "trusted_proxies")
    allowlist = netaccess.parse_networks(web.allowed_clients, "allowed_clients")

    @app.middleware("http")
    async def headers(request: Request, call_next):
        xff = ",".join(request.headers.getlist("x-forwarded-for")) or None
        ip = netaccess.client_ip(request.client.host if request.client else None, xff, trusted)
        request.state.client_ip = str(ip) if ip else "unknown"
        if not netaccess.allowed(ip, allowlist):
            if refused_log.should_log(request.state.client_ip):   # no log flooding by scanners
                log.warning("refused %s %s from %s (not in web.allowed_clients; "
                            "further refusals from this address logged every 10 min)",
                            request.method, request.url.path[:100], request.state.client_ip)
            response = Response("access denied\n", status_code=403, media_type="text/plain")
            response.headers.update(SECURITY_HEADERS)
            return response
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        else:   # UI files: browser must revalidate, so updates are used at once
            response.headers["Cache-Control"] = "no-cache"
        if web.secure:  # served via HTTPS (built-in or Caddy)
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    def client_ip(request: Request) -> str:
        return request.state.client_ip      # set by the middleware (proxy-aware)

    async def require_user(request: Request) -> dict[str, Any]:
        s = await state["auth"].session(request.cookies.get(cookie))      # counts as activity
        if not s:
            raise HTTPException(401, "login required")
        s["admin"] = listed(s, cfg.admins) or await state["auth"].has_admin_role(s)
        s["sites"] = None if s["admin"] else await asyncio.to_thread(
            state["store"].sites_of, s["source"], authmod.name_key(s["source"], s["username"]))
        return s

    def same_origin(request: Request) -> None:
        """CSRF guard for POSTs, in addition to SameSite=Strict cookies."""
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            raise HTTPException(403, "cross-origin request refused")

    # --- auth --------------------------------------------------------------
    @app.post("/api/login", dependencies=[Depends(same_origin)])
    async def login(body: Login, request: Request, response: Response):
        try:
            token = await state["auth"].login(body.username, body.password, client_ip(request))
        except PermissionError as exc:
            raise HTTPException(429, str(exc))
        if not token:
            raise HTTPException(401, "invalid username or password")
        response.set_cookie(cookie, token, max_age=int(auth_cfg.session_hours * 3600),
                            httponly=True, secure=web.secure, samesite="strict", path="/")
        return {"ok": True}

    @app.post("/api/logout", dependencies=[Depends(same_origin)])
    async def logout(request: Request, response: Response):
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

    @app.post("/api/session", dependencies=[Depends(same_origin)])
    async def session_active(_user=Depends(require_user)):
        return {"ok": True}

    @app.get("/api/me")
    async def me(user=Depends(require_user)):
        return {"user": user["username"], "title": cfg.title, "demo": cfg.demo, "version": __version__,
                "idle_minutes": state["auth"].idle_limit(user) / 60,
                "admin": user["admin"], "can_change_password": user["source"] == "local",
                "can_edit_colors": user["admin"] or listed(user, cfg.color_editors),
                "can_discover": (user["admin"] or listed(user, cfg.discovery_users))
                                and bool(cfg.discovery_networks)}

    async def vlan_colors() -> dict[str, str]:
        """config.yaml colours, overridden by imported ones."""
        imported = await asyncio.to_thread(state["store"].colors_get)
        return {str(k): v for k, v in {**cfg.vlan_colors, **imported}.items()}

    async def vlan_types() -> dict[str, str]:
        return {str(k): v for k, v in (await asyncio.to_thread(state["store"].types_get)).items()}

    def placed(sw, seen) -> dict[str, Any]:
        """What the ☰ of a switch needs: added here, or moved away from its config.yaml site."""
        origin = inventory.home(cfg, sw.id)
        moved = origin and origin.id != sw.site_id and seen.site(origin.id)
        return {"added": bool(sw.snmp_from), "home": {"id": origin.id, "name": origin.name} if moved else None}

    # --- data (read-only) ----------------------------------------------------
    @app.get("/api/sites")
    async def sites(user=Depends(require_user)):
        seen = access.view(cfg, user)
        status = await state["store"].astatus_all()
        pos = await asyncio.to_thread(state["store"].order_get)

        def ordered(kind: str, items: list) -> list:      # unknown ones keep the config order, last
            return sorted(items, key=lambda x: pos.get((kind, x.id), len(pos) + 10**6))

        return {
            "title": cfg.title,
            "poll_interval_s": cfg.poll_interval_s,
            "vlan_colors": await vlan_colors(), "vlan_types": await vlan_types(),
            "sites": [{
                "id": site.id, "name": site.name, "description": site.description,
                "added": site.added,                       # only these can be deleted
                "switches": [{"id": sw.id, "name": sw.name, "host": sw.host, **placed(sw, seen),
                              **(status.get(sw.id) or {})} for sw in ordered("switch", site.switches)],
            } for site in ordered("site", seen.sites)],
        }

    @app.get("/api/switches/{switch_id}")
    async def switch(switch_id: str, user=Depends(require_user)):
        seen = access.view(cfg, user)
        sw = seen.switch(switch_id)                   # a hidden switch is an unknown one
        if not sw:
            raise HTTPException(404, "unknown switch")
        row, refreshing = await state["poller"].view(sw.id)
        row = row or {}
        site = cfg.site(sw.site_id)
        snapshot = row.get("snapshot")
        if snapshot:
            status = await state["store"].astatus_all()
            sys_names = {sid: (st.get("summary") or {}).get("sys_name") for sid, st in status.items()}
            access.scrub(cfg, seen, sw.id, snapshot, sys_names)
            for port in snapshot.get("ports") or []:
                if port.get("lldp"):
                    other_id = neighbors.known_switch(cfg, sw.id, port["lldp"], sys_names)
                    port["lldp"]["switch_id"] = other_id
                    other = seen.switch(other_id) if other_id else None
                    if other and other.snmp_from:           # added in the UI: can be taken out again
                        port["lldp"]["added"] = {"host": other.host, "site": seen.site(other.site_id).name}
        return {"id": sw.id, "name": sw.name, "host": sw.host,
                "site": {"id": site.id, "name": site.name},
                **placed(sw, seen),
                "vlan_colors": await vlan_colors(), "vlan_types": await vlan_types(),
                "last_poll": row.get("last_poll"), "last_ok": row.get("last_ok"),
                "error": row.get("error"), "data": snapshot, "refreshing": refreshing}

    # --- changes (permitted users only) ----------------------------------------
    def color_editor(user=Depends(require_user)):
        if not (user["admin"] or listed(user, cfg.color_editors)):
            raise HTTPException(403, "you are not in color_editors")
        return user

    @app.post("/api/vlan-colors", dependencies=[Depends(same_origin)])
    async def import_colors(body: Colors, user=Depends(color_editor)):
        await asyncio.to_thread(state["store"].colors_set, body.colors, body.types)
        log.warning("user %s imported %d VLAN colour(s)", user["username"], len(body.colors))
        return {"vlan_colors": await vlan_colors()}

    @app.delete("/api/vlan-colors", dependencies=[Depends(same_origin)])
    async def clear_colors(user=Depends(color_editor)):
        await asyncio.to_thread(state["store"].colors_clear)
        log.warning("user %s removed the imported VLAN colours", user["username"])
        return {"vlan_colors": await vlan_colors()}

    def discoverer(user=Depends(require_user)):
        if not (user["admin"] or listed(user, cfg.discovery_users)):
            raise HTTPException(403, "you are not in discovery.users")
        return user

    def visible(row: dict[str, Any], user: dict[str, Any]) -> bool:
        """A discovered entry belongs to the site it is in, else to where it was seen;
        one entered by hand and not added belongs to no site."""
        if user["sites"] is None:
            return True
        seen = access.view(cfg, user)
        current = next((s for s in cfg.all_switches() if s.host == row["host"]), None)
        if current:
            return seen.switch(current.id) is not None
        if row["site_id"]:
            return row["site_id"] in user["sites"]
        return not row["seen_on"] or seen.switch(row["seen_on"]) is not None

    def describe(row: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
        """One discovered entry as the UI needs it."""
        mine = access.view(cfg, user)
        seen = mine.switch(row["seen_on"])
        site = cfg.site(seen.site_id) if seen else None
        current = next((s for s in cfg.all_switches() if s.host == row["host"]), None)
        where = seen.name if seen else row["seen_on"] if mine is cfg else "another site"
        return {"host": row["host"], "name": row["found_name"], "model": row["model"],
                "descr": row["descr"], "found_at": row["found_at"],
                "ptr": row["ptr"], "ptr_ok": bool(row["ptr_ok"]),
                "seen_on": {"name": where, "port": row["seen_port"]}
                           if row["seen_on"] else None,
                "this_site": {"id": site.id, "name": site.name} if site else None,
                "switch_id": current.id if current else None,    # shown and polled now
                "site": {"id": current.site_id, "name": cfg.site(current.site_id).name} if current else None,
                "added": bool(row["site_id"])}                   # added in the web UI

    async def entry(host: str, user: dict[str, Any]) -> dict[str, Any]:
        rows = await asyncio.to_thread(state["store"].discovered_all)
        row = next((r for r in rows if r["host"] == host), None)
        if not row or not visible(row, user):
            raise HTTPException(404, "not in the list of discovered switches")
        return row

    @app.get("/api/discovered")
    async def discovered(user=Depends(discoverer)):
        rows = await asyncio.to_thread(state["store"].discovered_all)
        return {"entries": [describe(r, user) for r in rows if visible(r, user)],
                "snmp_sources": [{"id": inventory.DEFAULTS, "name": "Default SNMP settings"}] + [
                    {"id": s.id, "name": f"Same as {s.name}"} for s in access.view(cfg, user).all_switches() if not s.snmp_from]}

    async def probe(template: config.SwitchCfg, address: str, user: dict, seen_on: str, port: int):
        """Ask one device for name and model and remember it. 'address' is already checked."""
        if probe_lock.locked() or time.monotonic() - probed.get(address, -DISCOVER_MIN_S) < DISCOVER_MIN_S:
            raise HTTPException(429, "discovery is busy, try again in a few seconds")
        async with probe_lock:
            probed[address] = time.monotonic()
            log.warning("user %s probes %s (%s)", user["username"], address,
                        f"seen on {seen_on} port {port}" if seen_on else "entered by hand")
            try:
                found = await asyncio.wait_for(state["identify"](neighbors.target(template, address)), 20)
            except (ConnectionError, OSError, TimeoutError) as exc:
                return {"address": address, "ok": False, "error": str(exc) or "timeout"}
            ptr, ptr_ok = await reverse_checked(address)
        await asyncio.to_thread(
            state["store"].discovered_save, address, found.get("name", ""), found.get("model", ""),
            found.get("descr", ""), seen_on, port, template.id if template.id == inventory.DEFAULTS
            else template.snmp_from or template.id, time.time(), ptr, ptr_ok)
        return {"ok": True, "address": address, "entry": describe(await entry(address, user), user)}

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
        return {"entry": describe(await entry(host, user), user)}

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
            if any(s is not site and s.name.casefold() == body.name.casefold() for s in cfg.sites):
                raise HTTPException(409, "there is already a site with this name")
            await asyncio.to_thread(state["store"].site_rename, site_id, body.name, not site.added)
            site.name = body.name
            log.warning("user %s renamed site %s", user["username"], site_id)
        return {"ok": True}

    @app.delete("/api/sites/{site_id}", dependencies=[Depends(same_origin)])
    async def delete_site(site_id: str, user=Depends(discoverer)):
        async with inventory_lock:
            site = access.view(cfg, user).site(site_id)
            if not site:
                raise HTTPException(404, "unknown site")
            if not site.added:
                raise HTTPException(422, "this site is set in config.yaml: remove it there")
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

    @app.post("/api/switches/{switch_id}/ports/{port}/discover", dependencies=[Depends(same_origin)])
    async def discover(switch_id: str, port: int, user=Depends(discoverer)):
        seen = access.view(cfg, user)
        sw = seen.switch(switch_id)
        row = (await state["store"].aget(switch_id) if sw else None) or {}
        if sw:
            status = await state["store"].astatus_all()
            access.scrub(cfg, seen, sw.id, row.get("snapshot"),
                         {sid: (st.get("summary") or {}).get("sys_name") for sid, st in status.items()})
        ports = (row.get("snapshot") or {}).get("ports") or []
        lldp = next((p.get("lldp") for p in ports if p.get("port") == port), None)
        if not lldp:
            raise HTTPException(404, "no neighbour known on this port")
        try:
            address = neighbors.probe_address(cfg, lldp)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return await probe(sw, address, user, switch_id, port)

    admin.register(app, state, cfg, cookie, require_user, same_origin, listed)
    topology.register(app, state, cfg, require_user, same_origin, vlan_colors)
    vlans.register(app, state, cfg, require_user, vlan_colors, vlan_types)
    find.register(app, state, cfg, require_user)
    update.register(app, require_user, same_origin, releases_fn)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "not found")}, status_code=404)
        return FileResponse(STATIC / "index.html")  # SPA: unknown paths load the UI

    # --- static UI (no secrets in it; data comes from the API) ----------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index():
        return FileResponse(STATIC / "index.html")

    return app
