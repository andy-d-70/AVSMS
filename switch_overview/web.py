"""FastAPI web app: login, read-only JSON API and static UI.

Meant to run on 127.0.0.1 behind Caddy (HTTPS). Every API call except
/api/login needs a valid session.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import auth as authmod
from . import config, demo, netaccess, snmp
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


def create_app(cfg: config.AppCfg, poll_fn=None, ldap=None) -> FastAPI:
    web = WebCfg(**cfg.web)
    auth_cfg = authmod.parse(cfg.auth)
    cookie = "__Host-session" if web.secure else "session"
    state: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(cfg.database)
        poller = Poller(cfg, store, poll_fn or (demo.poll_switch if cfg.demo else snmp.poll_switch))
        state.update(store=store, poller=poller,
                     auth=authmod.Authenticator(auth_cfg, store, ldap))
        await poller.start()
        try:
            yield
        finally:
            await poller.stop()
            store.close()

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
        s = await state["auth"].session(request.cookies.get(cookie))
        if not s:
            raise HTTPException(401, "login required")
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

    @app.get("/api/me")
    async def me(user=Depends(require_user)):
        return {"user": user["username"], "title": cfg.title, "demo": cfg.demo}

    # --- data (read-only) ----------------------------------------------------
    @app.get("/api/sites")
    async def sites(_user=Depends(require_user)):
        status = await state["store"].astatus_all()
        return {
            "title": cfg.title,
            "poll_interval_s": cfg.poll_interval_s,
            "vlan_colors": {str(k): v for k, v in cfg.vlan_colors.items()},
            "sites": [{
                "id": site.id, "name": site.name, "description": site.description,
                "switches": [{"id": sw.id, "name": sw.name, "host": sw.host,
                              **(status.get(sw.id) or {})} for sw in site.switches],
            } for site in cfg.sites],
        }

    @app.get("/api/switches/{switch_id}")
    async def switch(switch_id: str, _user=Depends(require_user)):
        sw = cfg.switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        row = await state["poller"].refresh(sw.id) or {}
        site = cfg.site(sw.site_id)
        return {"id": sw.id, "name": sw.name, "host": sw.host,
                "site": {"id": site.id, "name": site.name},
                "vlan_colors": {str(k): v for k, v in cfg.vlan_colors.items()},
                "last_poll": row.get("last_poll"), "last_ok": row.get("last_ok"),
                "error": row.get("error"), "data": row.get("snapshot")}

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
