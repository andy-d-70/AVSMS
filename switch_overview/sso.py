"""Single sign-on with OpenID Connect (authorization code flow with PKCE), e.g. Microsoft
Entra ID. The password is only ever entered at the provider.

Checked on every sign-in: the answer belongs to a sign-in this browser started (state and
a cookie, used once), the ID token is signed by the provider (RS256), is meant for this
application, comes from the configured issuer, is not expired and carries our nonce.
Needs outbound HTTPS from the server to the provider.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

import jwt

from .config import ConfigError

log = logging.getLogger("switch_overview.sso")

FLOW_S = 600                  # time to sign in at the provider
MAX_FLOWS = 1000
CACHE_S = 3600                # provider settings and keys
KEY_RETRY_S = 60              # an unknown key id reloads the keys at most this often
FRESH_S = 300                 # "confirm it is you": signed in at the provider this recently
CALLBACK = "/api/sso/callback"


@dataclass
class OidcCfg:
    issuer: str                       # Entra ID: https://login.microsoftonline.com/<tenant-id>/v2.0
    client_id: str
    client_secret: str = field(repr=False, default="")
    redirect_uri: str = ""            # https://<this server>/api/sso/callback, as registered
    username_claim: str = "preferred_username"
    groups_claim: str = "groups"      # or "roles" for Entra app roles
    allowed_groups: tuple[str, ...] = ()   # empty = everybody the provider lets in
    admin_groups: tuple[str, ...] = ()
    button: str = "Sign in with SSO"
    scopes: str = "openid profile"


def parse(raw: dict[str, Any] | None) -> OidcCfg | None:
    if not raw or not raw.get("enabled", True):
        return None
    raw = {k: v for k, v in raw.items() if k != "enabled"}
    unknown = set(raw) - set(OidcCfg.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"unknown auth.oidc option(s): {', '.join(sorted(unknown))}")
    for key in ("allowed_groups", "admin_groups"):
        value = raw.get(key) or []
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise ConfigError(f"auth.oidc.{key} must be a list, e.g. [group-id]")
        raw[key] = tuple(v.casefold() for v in value)
    for key in ("issuer", "client_id", "client_secret", "redirect_uri"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise ConfigError(f"auth.oidc.{key} is missing")
    cfg = OidcCfg(**raw)
    if not cfg.issuer.startswith("https://"):
        raise ConfigError("auth.oidc.issuer must start with https://")
    if not cfg.redirect_uri.startswith("https://") or not cfg.redirect_uri.endswith(CALLBACK):
        raise ConfigError(f"auth.oidc.redirect_uri must be https://<this server>{CALLBACK}")
    return cfg


class Denied(Exception):
    """The provider signed the user in, but they may not use this application."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):          # the client secret goes to one address only
        return None


def _fetch(url: str, data: dict[str, str] | None = None) -> dict[str, Any]:
    body = urllib.parse.urlencode(data).encode() if data else None
    request = urllib.request.Request(url, data=body, headers={"Accept": "application/json"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as reply:
            return json.loads(reply.read(1_000_000))
    except urllib.error.HTTPError as exc:       # the provider's reason, never the request
        try:
            reason = json.loads(exc.read(10_000)).get("error", "")
        except ValueError:
            reason = ""
        raise ConnectionError(f"provider answered {exc.code} {reason}".strip()) from None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Oidc:
    """Blocking; call in a worker thread."""

    def __init__(self, cfg: OidcCfg, fetch: Callable[..., dict[str, Any]] | None = None):
        self.cfg = cfg
        self.fetch = fetch or _fetch
        self._lock = threading.Lock()
        self._flows: dict[str, dict[str, Any]] = {}
        self._meta: tuple[float, dict[str, Any]] | None = None
        self._keys: tuple[float, list[dict[str, Any]]] = (0.0, [])

    def provider(self) -> dict[str, Any]:
        if self._meta and time.time() - self._meta[0] < CACHE_S:
            return self._meta[1]
        meta = self.fetch(self.cfg.issuer.rstrip("/") + "/.well-known/openid-configuration")
        if meta.get("issuer") != self.cfg.issuer:
            raise ConnectionError(f"the provider calls itself {meta.get('issuer')!r}: set auth.oidc.issuer "
                                  "to exactly that (for Entra ID with your tenant id, not 'common')")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not str(meta.get(key, "")).startswith("https://"):
                raise ConnectionError(f"the provider's {key} is not https")
        self._meta = (time.time(), meta)
        return meta

    def start(self, confirm: bool = False) -> tuple[str, str]:
        """-> (address at the provider, cookie value that ties the answer to this browser).
        confirm: the user has to enter their credentials again."""
        meta = self.provider()
        state, nonce, verifier, cookie = (secrets.token_urlsafe(32) for _ in range(4))
        with self._lock:
            now = time.time()
            self._flows = {k: v for k, v in self._flows.items() if v["until"] > now}
            while len(self._flows) >= MAX_FLOWS:
                self._flows.pop(next(iter(self._flows)))
            self._flows[state] = {"cookie": _digest(cookie), "nonce": nonce, "verifier": verifier,
                                  "confirm": confirm, "until": now + FLOW_S}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = {"client_id": self.cfg.client_id, "response_type": "code", "scope": self.cfg.scopes,
                 "redirect_uri": self.cfg.redirect_uri, "state": state, "nonce": nonce,
                 "code_challenge": challenge, "code_challenge_method": "S256"}
        if confirm:
            query.update(prompt="login", max_age="0")
        sep = "&" if "?" in meta["authorization_endpoint"] else "?"
        return meta["authorization_endpoint"] + sep + urllib.parse.urlencode(query), cookie

    def finish(self, state: str, code: str, cookie: str) -> dict[str, Any]:
        """-> {"username", "subject", "groups", "confirmed"}. ValueError, ConnectionError
        or Denied."""
        with self._lock:
            flow = self._flows.pop(state, None)         # good for one answer only
        if not flow or flow["until"] < time.time() or not hmac.compare_digest(flow["cookie"], _digest(cookie)):
            raise ValueError("the answer does not belong to a sign-in started in this browser")
        meta = self.provider()
        reply = self.fetch(meta["token_endpoint"], {
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.cfg.redirect_uri,
            "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret,
            "code_verifier": flow["verifier"]})
        claims = self.verify(str(reply.get("id_token", "")))
        if not hmac.compare_digest(str(claims.get("nonce", "")).encode(), flow["nonce"].encode()):
            raise ValueError("wrong nonce in the ID token")
        name = claims.get(self.cfg.username_claim)
        if not isinstance(name, str) or not 0 < len(name) <= 128 or not name.isprintable() or "/" in name:
            raise ValueError(f"the ID token has no usable '{self.cfg.username_claim}' claim")
        groups = claims.get(self.cfg.groups_claim) or []
        if isinstance(groups, str):
            groups = [groups]
        if self.cfg.groups_claim in (claims.get("_claim_names") or {}):
            log.warning("sso: %s is in too many groups for the token; let the provider send only "
                        "groups assigned to the application", name)
        groups = sorted({g.casefold() for g in groups if isinstance(g, str) and 0 < len(g) <= 512})[:500]
        if self.cfg.allowed_groups and not set(groups) & set(self.cfg.allowed_groups):
            raise Denied(f"{name} is in none of auth.oidc.allowed_groups")
        signed_in = claims.get("auth_time")
        confirmed = flow["confirm"] and isinstance(signed_in, int) and time.time() - signed_in < FRESH_S
        if flow["confirm"] and not confirmed:
            log.warning("sso: %s: no recent 'auth_time' in the ID token, so this sign-in does not confirm "
                        "changes (Entra ID: add the optional ID token claim auth_time)", name)
        return {"username": name.casefold(), "subject": str(claims["sub"]), "groups": groups,
                "confirmed": bool(confirmed)}

    def verify(self, token: str) -> dict[str, Any]:
        """The claims of an ID token that passes every check, else ValueError."""
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            claims = jwt.decode(token, self._key(kid), algorithms=["RS256"], audience=self.cfg.client_id,
                                issuer=self.cfg.issuer, leeway=60,
                                options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        except jwt.PyJWTError as exc:
            raise ValueError(f"ID token refused: {exc}") from None
        audience = claims["aud"]
        if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != self.cfg.client_id:
            raise ValueError("ID token refused: issued to another application")
        return claims

    def _key(self, kid: str | None):
        loaded, keys = self._keys
        match = next((k for k in keys if k.get("kid") == kid), None)
        age = time.time() - loaded
        if age >= CACHE_S or (match is None and age >= KEY_RETRY_S):     # keys are rotated
            keys = self.fetch(self.provider()["jwks_uri"]).get("keys") or []
            self._keys = (time.time(), keys)
            match = next((k for k in keys if k.get("kid") == kid), None)
        if not match or match.get("kty") != "RSA":
            raise ValueError("ID token signed with a key the provider does not publish")
        return jwt.PyJWK(match, algorithm="RS256").key
