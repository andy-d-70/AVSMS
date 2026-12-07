"""Authentication: htpasswd users (bcrypt), users created in the web UI (bcrypt, in the
database), optional LDAP / Active Directory and single sign-on (sso.py). A user is
administrator or viewer; roles.py gives viewers more rights on chosen sites.

Sessions are server-side: the browser gets a random token, the database stores
only its SHA-256 hash. Logout and expiry therefore really end a session.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import ssl
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import bcrypt

from . import sso as ssomod
from .config import ConfigError
from .store import Store

log = logging.getLogger("switch_overview.auth")

USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
MAX_PASSWORD = 256
BCRYPT_MAX = 72                 # bcrypt only uses 72 bytes (same as htpasswd -B)
BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")
DEFAULT_ROUNDS = 12
_dummy_hash: bytes | None = None


def _dummy() -> bytes:
    """Hash checked for unknown users so they take as long as known ones
    (no user enumeration by timing). Same cost as our own `passwd` command."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt(DEFAULT_ROUNDS))
    return _dummy_hash


def _pw_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:BCRYPT_MAX]


MIN_PASSWORD = 14               # for new passwords; existing ones keep working


def hash_password(password: str) -> str:
    """For new passwords. ValueError with a text for the user."""
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"the password needs at least {MIN_PASSWORD} characters")
    if len(password.encode("utf-8")) > BCRYPT_MAX:
        raise ValueError(f"the password is too long (at most {BCRYPT_MAX} bytes)")
    return bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt(DEFAULT_ROUNDS)).decode()


def stamp_of(hashed: str | bytes | None) -> str:
    """Changes with the password, without telling anything about it."""
    if not hashed:
        return ""
    return hashlib.sha256(hashed if isinstance(hashed, bytes) else hashed.encode()).hexdigest()[:16]


def name_key(source: str, username: str) -> str:
    """Directory and SSO names are case-insensitive, local names are not."""
    return username.casefold() if source in ("ldap", "oidc") else username


# --- htpasswd ----------------------------------------------------------------
class Htpasswd:
    """Reads an Apache-style htpasswd file; only bcrypt entries are accepted.
    The file is re-read automatically when it changes."""

    def __init__(self, path: str | None):
        self.path = path
        self._mtime: float | None = None
        self._users: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def _load(self) -> dict[str, bytes]:
        if not self.path:
            return {}
        try:
            mtime = os.stat(self.path).st_mtime
        except FileNotFoundError:
            log.warning("htpasswd file %s not found", self.path)
            return {}
        with self._lock:
            if mtime != self._mtime:
                users: dict[str, bytes] = {}
                with open(self.path, "r", encoding="utf-8") as fh:
                    for n, line in enumerate(fh, 1):
                        line = line.strip()
                        if not line or line.startswith("#") or ":" not in line:
                            continue
                        user, hashed = line.split(":", 1)
                        if not hashed.startswith(BCRYPT_PREFIXES):
                            log.warning("htpasswd line %d (%s): not bcrypt, ignored. "
                                        "Use 'htpasswd -B'.", n, user)
                            continue
                        if hashed[4:6].isdigit() and int(hashed[4:6]) < 10:
                            log.warning("htpasswd user %s: weak bcrypt cost %s, recreate with "
                                        "'htpasswd -B -C 12'", user, hashed[4:6])
                        users[user] = hashed.encode()
                self._users, self._mtime = users, mtime
            return self._users

    def has_user(self, username: str) -> bool:
        return username in self._load()

    def stamp(self, username: str) -> str:
        return stamp_of(self._load().get(username))

    def names(self) -> list[str]:
        return list(self._load())

    def verify(self, username: str, password: str) -> bool:
        hashed = self._load().get(username)
        try:
            ok = bcrypt.checkpw(_pw_bytes(password), hashed or _dummy())
        except ValueError:  # malformed hash in file
            log.warning("htpasswd: malformed hash for user %s", username)
            return False
        return ok and hashed is not None


def set_htpasswd_user(path: str, username: str, password: str | None,
                      rounds: int = DEFAULT_ROUNDS) -> bool:
    """Adds/replaces a user, or removes it if password is None.
    Atomic write, mode 640. Returns False if a user to remove did not exist."""
    if not USERNAME_RE.match(username):
        raise ValueError("invalid username (allowed: letters, digits, . _ @ -, max 64)")
    lines: list[str] = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            lines = list(fh)
    kept = [ln for ln in lines if ln.split(":", 1)[0] != username]
    if password is None and len(kept) == len(lines):
        return False
    if password is not None:
        kept.append(f"{username}:{bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt(rounds)).decode()}\n")
    lines = kept
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".htpasswd.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    return True


# --- LDAP / Active Directory ---------------------------------------------------
@dataclass
class LdapCfg:
    url: str                                   # ldaps://dc1.example.org or ldap://... + start_tls
    start_tls: bool = False
    ca_file: str | None = None                 # CA bundle for the LDAP server certificate
    timeout: float = 5.0
    # Mode A (search + bind): service account finds the user's DN
    bind_dn: str | None = None
    bind_password: str | None = field(default=None, repr=False)
    user_base: str | None = None
    user_filter: str = "(&(objectClass=user)(sAMAccountName={username}))"
    # Mode B (direct bind): e.g. "{username}@example.org" (AD UPN) or
    # "uid={username},ou=people,dc=example,dc=org"
    user_template: str | None = None
    # Optional: user must be a member of this group (DN). AD nested groups supported.
    required_group: str | None = None


def parse_ldap(raw: dict[str, Any] | None) -> LdapCfg | None:
    if not raw or not raw.get("enabled", True):
        return None
    raw = {k: v for k, v in raw.items() if k != "enabled"}
    unknown = set(raw) - set(LdapCfg.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"unknown auth.ldap option(s): {', '.join(sorted(unknown))}")
    try:
        cfg = LdapCfg(**raw)
    except TypeError as exc:
        raise ConfigError(f"auth.ldap: {exc}") from None
    if cfg.url.startswith("ldap://") and not cfg.start_tls:
        raise ConfigError("auth.ldap: plain ldap:// needs start_tls: true (passwords!)")
    if not cfg.url.startswith(("ldap://", "ldaps://")):
        raise ConfigError("auth.ldap.url must start with ldaps:// or ldap://")
    if not cfg.user_template and not (cfg.bind_dn and cfg.user_base):
        raise ConfigError("auth.ldap: set user_template, or bind_dn + bind_password + user_base")
    if cfg.required_group and not cfg.user_base:
        raise ConfigError("auth.ldap.required_group needs user_base (to look up the user)")
    return cfg


class LdapAuth:
    def __init__(self, cfg: LdapCfg, server_factory=None, connection_factory=None):
        import ldap3  # imported lazily: only needed when LDAP is configured
        self.cfg = cfg
        self._ldap3 = ldap3
        self._server_factory = server_factory
        self._conn = connection_factory or ldap3.Connection

    def _server(self):
        if self._server_factory:
            return self._server_factory()
        ldap3 = self._ldap3
        tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=self.cfg.ca_file,
                        version=ssl.PROTOCOL_TLS_CLIENT)
        return ldap3.Server(self.cfg.url, use_ssl=self.cfg.url.startswith("ldaps://"),
                            tls=tls, connect_timeout=self.cfg.timeout, get_info=ldap3.NONE)

    def _connect(self, user: str | None, password: str | None):
        conn = self._conn(self._server(), user=user, password=password,
                          receive_timeout=self.cfg.timeout, raise_exceptions=False,
                          auto_referrals=False)
        if self.cfg.start_tls:
            conn.open()
            conn.start_tls()
        return conn

    def verify(self, username: str, password: str, groups: list[str] | None = None) -> bool:
        """Blocking; call in a worker thread. Fills 'groups' with the DNs of the user's
        direct groups (needs user_base; for role assignments). Never accepts empty passwords
        (an empty password would be an 'unauthenticated bind' that succeeds)."""
        if not password:
            return False
        from ldap3.utils.conv import escape_filter_chars
        from ldap3.utils.dn import escape_rdn
        c = self.cfg
        try:
            user_dn = None
            if c.bind_dn:
                svc = self._connect(c.bind_dn, c.bind_password)
                if not svc.bind():
                    log.error("LDAP service bind failed: %s", svc.result.get("description"))
                    return False
                flt = c.user_filter.replace("{username}", escape_filter_chars(username))
                svc.search(c.user_base, flt, attributes=["distinguishedName"], size_limit=2)
                if len(svc.entries) == 1 and groups is not None:
                    groups.extend(self._groups(svc, svc.entries[0].entry_dn))
                if len(svc.entries) != 1:
                    svc.unbind()
                    return False
                user_dn = svc.entries[0].entry_dn
                if c.required_group and not self._in_group(svc, user_dn):
                    svc.unbind()
                    log.info("LDAP user %s not in required group", username)
                    return False
                svc.unbind()
            # DN template -> escape for DN; UPN template ("{username}@domain") -> as is
            # (username is already limited to USERNAME_RE characters)
            bind_as = user_dn or c.user_template.replace(
                "{username}", escape_rdn(username) if "=" in c.user_template else username)
            conn = self._connect(bind_as, password)
            ok = bool(conn.bind())
            if ok and c.required_group and not c.bind_dn:
                # direct bind mode: check group with the user's own connection
                flt = c.user_filter.replace("{username}", escape_filter_chars(username))
                conn.search(c.user_base, flt, attributes=["distinguishedName"], size_limit=2)
                ok = len(conn.entries) == 1 and self._in_group(conn, conn.entries[0].entry_dn)
            if ok and groups is not None and not c.bind_dn and c.user_base:
                flt = c.user_filter.replace("{username}", escape_filter_chars(username))
                conn.search(c.user_base, flt, attributes=["distinguishedName"], size_limit=2)
                if len(conn.entries) == 1:
                    groups.extend(self._groups(conn, conn.entries[0].entry_dn))
            conn.unbind()
            return ok
        except Exception as exc:  # network, TLS, server errors -> deny
            log.error("LDAP error: %s", exc.__class__.__name__)
            return False

    def _groups(self, conn, user_dn: str) -> list[str]:
        try:
            conn.search(user_dn, "(objectClass=*)", search_scope=self._ldap3.BASE, attributes=["memberOf"])
            values = conn.entries[0].entry_attributes_as_dict.get("memberOf") or []
            return [str(v).casefold() for v in values][:500]
        except Exception as exc:        # no groups is no reason to refuse the login
            log.warning("LDAP: could not read the groups: %s", exc.__class__.__name__)
            return []

    def _in_group(self, conn, user_dn: str) -> bool:
        from ldap3.utils.conv import escape_filter_chars
        # 1.2.840.113556.1.4.1941 = AD LDAP_MATCHING_RULE_IN_CHAIN (nested groups)
        flt = (f"(|(memberOf:1.2.840.113556.1.4.1941:={escape_filter_chars(self.cfg.required_group)})"
               f"(memberOf={escape_filter_chars(self.cfg.required_group)}))")
        conn.search(user_dn, flt, search_scope=self._ldap3.BASE, attributes=["cn"])
        return len(conn.entries) == 1


# --- rate limiting -------------------------------------------------------------
class RateLimiter:
    """Failed logins per key (client IP, username). In memory, small and bounded."""

    def __init__(self, max_failures: int = 5, window_s: float = 300, max_keys: int = 10000):
        self.max_failures, self.window_s, self.max_keys = max_failures, window_s, max_keys
        self._fails: dict[str, list[float]] = {}

    def _recent(self, key: str, now: float) -> list[float]:
        lst = [t for t in self._fails.get(key, []) if now - t < self.window_s]
        if lst:
            self._fails[key] = lst
        else:
            self._fails.pop(key, None)
        return lst

    def blocked(self, key: str, now: float | None = None) -> bool:
        return len(self._recent(key, now or time.time())) >= self.max_failures

    def fail(self, key: str, now: float | None = None) -> None:
        now = now or time.time()
        if len(self._fails) >= self.max_keys:  # bounded memory under attack
            for k in list(self._fails)[: self.max_keys // 10]:
                self._fails.pop(k, None)
        self._fails.setdefault(key, []).append(now)

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)


# --- facade --------------------------------------------------------------------
@dataclass
class AuthCfg:
    htpasswd: str | None
    ldap: LdapCfg | None
    session_hours: float = 12.0
    idle_minutes: float = 30.0             # logout after this long without activity; 0 = never
    idle_exempt: tuple[str, ...] = ()      # users who stay logged in (e.g. a wall display)
    oidc: ssomod.OidcCfg | None = None


def parse(raw: dict[str, Any]) -> AuthCfg:
    unknown = set(raw) - {"htpasswd", "ldap", "oidc", "session_hours", "idle_minutes", "idle_exempt"}
    if unknown:
        raise ConfigError(f"unknown auth option(s): {', '.join(sorted(unknown))}")
    cfg = AuthCfg(htpasswd=raw.get("htpasswd"), ldap=parse_ldap(raw.get("ldap")),
                  session_hours=float(raw.get("session_hours", 12)),
                  idle_minutes=float(raw.get("idle_minutes", 30)),
                  oidc=ssomod.parse(raw.get("oidc")))
    exempt = raw.get("idle_exempt") or []
    if not isinstance(exempt, list) or not all(isinstance(n, str) and n for n in exempt):
        raise ConfigError("auth.idle_exempt must be a list of user names, e.g. [display]")
    cfg.idle_exempt = tuple(exempt)
    if not 0 <= cfg.idle_minutes <= 1440:
        raise ConfigError("auth.idle_minutes must be between 0 (never) and 1440")
    if not cfg.htpasswd and not cfg.ldap and not cfg.oidc:
        raise ConfigError("auth: configure 'htpasswd', 'ldap' and/or 'oidc' (login is always required)")
    if not 0.1 <= cfg.session_hours <= 168:
        raise ConfigError("auth.session_hours must be between 0.1 and 168")
    return cfg


class Authenticator:
    def __init__(self, cfg: AuthCfg, store: Store, ldap: LdapAuth | None = None,
                 sso: ssomod.Oidc | None = None):
        self.cfg = cfg
        self.store = store
        self.htpasswd = Htpasswd(cfg.htpasswd)
        self.ldap = ldap or (LdapAuth(cfg.ldap) if cfg.ldap else None)
        self.sso = sso or (ssomod.Oidc(cfg.oidc) if cfg.oidc else None)
        self.limiter = RateLimiter()
        self._attempts = {kind: deque(maxlen=10000) for kind in ("failed", "blocked")}     # Status page

    async def sso_login(self, identity: dict[str, Any], client_ip: str) -> str:
        """A session for a user the provider has signed in. Denied if the name is taken."""
        name = identity["username"]
        if not await asyncio.to_thread(self.store.sso_bind, name, identity["subject"]):
            raise ssomod.Denied(f"{name} now belongs to another account at the provider; "
                                "an administrator has to delete the old user first")
        await asyncio.to_thread(self.store.user_ensure, "oidc", name)
        until = time.time() + ssomod.FRESH_S * 2 if identity["confirmed"] else 0
        return await self._session_new(name, "oidc", identity["groups"], until, client_ip)

    async def _session_new(self, username: str, source: str, groups: list[str], confirmed: float,
                           client_ip: str) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        await asyncio.to_thread(self.store.session_create, _hash(token), username, source,
                                now, now + self.cfg.session_hours * 3600, groups, confirmed,
                                await asyncio.to_thread(self.password_stamp, source, username))
        log.info("login %s (%s) from %s", username, source, client_ip)
        return token

    async def login(self, username: str, password: str, client_ip: str) -> str | None:
        """Returns a new session token, or None. Raises PermissionError if rate limited."""
        ip_key, user_key = f"ip:{client_ip}", f"user:{username.lower()}"
        if self.limiter.blocked(ip_key) or self.limiter.blocked(user_key):
            self._attempts["blocked"].append(time.time())
            raise PermissionError("too many failed logins, try again later")
        source, groups = None, []
        if USERNAME_RE.match(username) and 0 < len(password) <= MAX_PASSWORD:
            source = await asyncio.to_thread(self._verify_local, username, password)
            if source:
                pass
            elif self.ldap and await asyncio.to_thread(self.ldap.verify, username, password, groups):
                source = "ldap"
        if not source:
            self._attempts["failed"].append(time.time())
            self.limiter.fail(ip_key)
            self.limiter.fail(user_key)
            log.warning("login failed for user %r from %s", username[:64], client_ip)
            return None
        self.limiter.reset(user_key)
        return await self._session_new(username, source, groups, 0, client_ip)

    def attempts(self, kind: str) -> int:
        """Failed or refused password logins of the last 24 hours (since the start)."""
        since = time.time() - 86400
        return sum(1 for when in list(self._attempts[kind]) if when >= since)

    def password_stamp(self, source: str, username: str) -> str:
        """"" where the password is not ours (directory, SSO) or the user is gone."""
        if source == "htpasswd":
            return self.htpasswd.stamp(username)
        if source == "local":
            row = self.store.user_get("local", username)
            return stamp_of(row["hash"]) if row else ""
        return ""

    def _verify_local(self, username: str, password: str) -> str | None:
        """htpasswd file first (it wins), then users created in the UI. Exactly one
        bcrypt check, also for unknown names (no user enumeration by timing)."""
        if self.htpasswd.has_user(username):
            return "htpasswd" if self.htpasswd.verify(username, password) else None
        row = self.store.user_get("local", username)
        hashed = row["hash"].encode() if row and row["hash"] else _dummy()
        ok = bcrypt.checkpw(_pw_bytes(password), hashed)
        return "local" if ok and row else None

    async def reauth(self, user: dict[str, Any], password: str) -> bool:
        """The logged-in user's own password, asked again before changing users.
        Raises PermissionError if rate limited."""
        key = f"reauth:{user['source']}:{user['username']}"
        if self.limiter.blocked(key):
            raise PermissionError("too many wrong passwords, try again later")
        ok = False
        if 0 < len(password) <= MAX_PASSWORD:
            if user["source"] == "ldap":
                ok = bool(self.ldap) and await asyncio.to_thread(self.ldap.verify, user["username"], password)
            else:
                ok = await asyncio.to_thread(self._verify_local, user["username"], password) == user["source"]
        if ok:
            self.limiter.reset(key)
        else:
            self.limiter.fail(key)
        return ok

    async def has_admin_role(self, user: dict[str, Any]) -> bool:
        row = await asyncio.to_thread(self.store.user_get, user["source"],
                                      name_key(user["source"], user["username"]))
        return bool(row) and row["role"] == "admin"

    def idle_limit(self, s: dict[str, Any]) -> float:
        """Seconds without activity after which this session ends; 0 = no such limit."""
        name = name_key(s["source"], s["username"])
        if s["source"] == "oidc":           # as in the other config lists: "sso:name"
            name = f"sso:{name}"
        exempt = any(name == name_key(s["source"], n) for n in self.cfg.idle_exempt)
        return 0 if exempt else self.cfg.idle_minutes * 60

    async def session(self, token: str | None, active: bool = True) -> dict[str, Any] | None:
        """The session of a token. active=False: only a look, does not count as activity."""
        if not token or len(token) > 100:
            return None
        now = time.time()
        s = await asyncio.to_thread(self.store.session_get, _hash(token), now)
        if s:
            limit = self.idle_limit(s)
            if limit and now - s["last_seen"] > limit:
                await asyncio.to_thread(self.store.session_delete, _hash(token))
                log.info("session of %s ended after %.0f minutes without activity",
                         s["username"], limit / 60)
                return None
            if active and now - s["last_seen"] > min(15, limit / 4 or 15):   # not a write per request
                await asyncio.to_thread(self.store.session_touch, _hash(token), now)
        # user removed, or the password changed (also in the htpasswd file): the session ends
        if s and s["source"] in ("htpasswd", "local"):
            stamp = await asyncio.to_thread(self.password_stamp, s["source"], s["username"])
            if not stamp or stamp != s["stamp"]:
                await asyncio.to_thread(self.store.session_delete, _hash(token))
                return None
        if s and s["source"] == "oidc" and (not self.sso or not await asyncio.to_thread(
                self.store.user_get, "oidc", s["username"])):   # SSO switched off, or user deleted
            await asyncio.to_thread(self.store.session_delete_user, "oidc", s["username"])
            return None
        return s

    async def logout(self, token: str | None) -> None:
        if token:
            await asyncio.to_thread(self.store.session_delete, _hash(token))


def token_hash(token: str) -> str:
    return _hash(token)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
