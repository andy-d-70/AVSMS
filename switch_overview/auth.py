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

from . import journal
from . import otp as otpmod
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
PASSWORD_FLOOR = 12             # the lowest minimum an administrator may set
_policy = {"min": MIN_PASSWORD}       # auth.password_min of the running app


def hash_password(password: str) -> str:
    """For new passwords. ValueError with a text for the user."""
    if len(password) < _policy["min"]:
        raise ValueError(f"the password needs at least {_policy['min']} characters")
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

    def fail(self, key: str, now: float | None = None) -> bool:
        """Record a failure. Returns True when this failure first causes a lockout."""
        now = now or time.time()
        if len(self._fails) >= self.max_keys:  # bounded memory under attack
            for k in list(self._fails)[: self.max_keys // 10]:
                self._fails.pop(k, None)
        lst = self._recent(key, now)
        was_blocked = len(lst) >= self.max_failures
        lst.append(now)
        self._fails[key] = lst
        return not was_blocked and len(lst) >= self.max_failures

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)

    def count(self, key: str, now: float | None = None) -> int:
        return len(self._recent(key, now or time.time()))

    def locked(self, now: float | None = None) -> list[tuple[str, int, float]]:
        """(key, failures, locked until) of every key locked now."""
        now = now or time.time()
        out = []
        for key in list(self._fails):
            lst = self._recent(key, now)
            if len(lst) >= self.max_failures:
                out.append((key, len(lst), lst[-self.max_failures] + self.window_s))
        return out


RECENT_FAILURES = 200          # failed or refused logins kept in memory for the Security page
LOCK_KINDS = {"ip": "address", "user": "user name", "otp": "one-time password of", "otpip": "one-time passwords from"}


# --- facade --------------------------------------------------------------------
@dataclass
class AuthCfg:
    htpasswd: str | None
    ldap: LdapCfg | None
    session_hours: float = 12.0
    idle_minutes: float = 30.0             # logout after this long without activity; 0 = never
    idle_exempt: tuple[str, ...] = ()      # users who stay logged in (e.g. a wall display)
    oidc: ssomod.OidcCfg | None = None
    otp: str = "required"                  # required | optional | off: one-time passwords for password users
    otp_grace_logins: int = 5              # logins without one before it must be set up (required)
    otp_issuer: str = "AV Switch Management System"    # the name the authenticator app shows
    lockout_failures: int = 5             # wrong passwords before lockout
    lockout_minutes: int = 5              # how long the lockout lasts
    admin_allowed_ips: tuple[str, ...] = ()  # if set, admin login only from these IPs/subnets
    password_min: int = MIN_PASSWORD       # length of new passwords
    password_days: int = 0                 # users created in the app change theirs after so long; 0 = never


OTP_SOURCES = ("local", "htpasswd", "ldap")   # SSO users: the provider asks for its own second factor
OTP_MODES = ("required", "optional", "off")
TICKET_S = 300                                # a login waiting for its code
TICKET_TRIES = 5
MAX_TICKETS = 1000


def parse(raw: dict[str, Any]) -> AuthCfg:
    unknown = set(raw) - {"htpasswd", "ldap", "oidc", "session_hours", "idle_minutes", "idle_exempt",
                          "otp", "otp_grace_logins", "otp_issuer",
                          "lockout_failures", "lockout_minutes", "admin_allowed_ips",
                          "password_min", "password_days"}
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
    cfg.otp = str(raw.get("otp", "required")).lower()
    if cfg.otp not in OTP_MODES:
        raise ConfigError("auth.otp must be required, optional or off")
    grace = raw.get("otp_grace_logins", 5)
    if not isinstance(grace, int) or isinstance(grace, bool) or not 0 <= grace <= 50:
        raise ConfigError("auth.otp_grace_logins must be a whole number from 0 to 50")
    cfg.otp_grace_logins = grace
    issuer = raw.get("otp_issuer", "AV Switch Management System")
    if not isinstance(issuer, str) or not issuer.strip() or len(issuer) > 40 or ":" in issuer:
        raise ConfigError("auth.otp_issuer: a short name (at most 40 characters, no ':')")
    cfg.otp_issuer = issuer.strip()
    if not 0 <= cfg.idle_minutes <= 1440:
        raise ConfigError("auth.idle_minutes must be between 0 (never) and 1440")
    if not cfg.htpasswd and not cfg.ldap and not cfg.oidc:
        raise ConfigError("auth: configure 'htpasswd', 'ldap' and/or 'oidc' (login is always required)")
    if not 0.1 <= cfg.session_hours <= 168:
        raise ConfigError("auth.session_hours must be between 0.1 and 168")
    failures = raw.get("lockout_failures", 5)
    if not isinstance(failures, int) or isinstance(failures, bool) or not 1 <= failures <= 100:
        raise ConfigError("auth.lockout_failures must be a whole number from 1 to 100")
    cfg.lockout_failures = failures
    minutes = raw.get("lockout_minutes", 5)
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 1440:
        raise ConfigError("auth.lockout_minutes must be a whole number from 1 to 1440")
    cfg.lockout_minutes = minutes
    for key, low, high, default in (("password_min", PASSWORD_FLOOR, 64, MIN_PASSWORD), ("password_days", 0, 3650, 0)):
        value = raw.get(key, default)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ConfigError(f"auth.{key} must be a whole number from {low} to {high}")
        setattr(cfg, key, value)
    admin_ips = raw.get("admin_allowed_ips") or []
    if not isinstance(admin_ips, list) or not all(isinstance(x, str) and x for x in admin_ips):
        raise ConfigError("auth.admin_allowed_ips must be a list of IP addresses or CIDR subnets")
    from . import netaccess as _na
    _na.parse_networks(admin_ips, "admin_allowed_ips")   # validates syntax
    cfg.admin_allowed_ips = tuple(admin_ips)
    return cfg


LOCKOUT_KEYS = ("lockout_failures", "lockout_minutes")     # settings table: set on the Security page


def ip_rule_problem(cidrs: list[str]) -> str | None:
    """Why this list of networks cannot be a login rule, or None."""
    from . import netaccess as _na
    if len(cidrs) > 50:
        return "at most 50 networks per user"
    try:
        _na.parse_networks(cidrs, "network")
    except ValueError as exc:
        return str(exc)
    return None


class Authenticator:
    def __init__(self, cfg: AuthCfg, store: Store, ldap: LdapAuth | None = None,
                 sso: ssomod.Oidc | None = None, admins: frozenset[str] = frozenset()):
        self.cfg = cfg
        _policy["min"] = cfg.password_min
        self.config_lockout = (cfg.lockout_failures, cfg.lockout_minutes)   # before the Security page changed them
        self.store = store
        self._admin_names_lower = frozenset(a.lower() for a in admins)
        from . import netaccess as _na
        self._admin_nets = _na.parse_networks(list(cfg.admin_allowed_ips), "admin_allowed_ips") if cfg.admin_allowed_ips else []
        self.htpasswd = Htpasswd(cfg.htpasswd)
        self.ldap = ldap or (LdapAuth(cfg.ldap) if cfg.ldap else None)
        self.sso = sso or (ssomod.Oidc(cfg.oidc) if cfg.oidc else None)
        self.limiter = RateLimiter(max_failures=cfg.lockout_failures,
                                   window_s=cfg.lockout_minutes * 60)
        self._attempts = {kind: deque(maxlen=10000) for kind in ("failed", "blocked")}     # Status page
        self._failures: deque[dict[str, Any]] = deque(maxlen=RECENT_FAILURES)                 # Security page
        self._failed_journal = journal.FailedLogins(store)
        path = getattr(store, "path", ":memory:")         # no store (some tests): a key for this run only
        self.vault = otpmod.Vault(None if path == ":memory:" else os.path.join(os.path.dirname(os.path.abspath(path)), "otp.key"))
        self._tickets: dict[str, dict[str, Any]] = {}       # token hash -> a login or a set-up waiting for its code
        self._tickets_lock = threading.Lock()
        try:
            stored = store.settings_get()
            if all(stored.get(k, "").isdigit() for k in LOCKOUT_KEYS):
                self.set_lockout(int(stored["lockout_failures"]), int(stored["lockout_minutes"]))
        except (AttributeError, ValueError):        # a test double without settings, or a damaged value
            pass

    def reconfigure(self, cfg: AuthCfg) -> None:
        """Settings changed in the web UI: sessions, counted failures and a sign-in under way stay."""
        old, self.cfg = self.cfg, cfg
        _policy["min"] = cfg.password_min
        self.config_lockout = (cfg.lockout_failures, cfg.lockout_minutes)
        if cfg.ldap != old.ldap:
            self.ldap = LdapAuth(cfg.ldap) if cfg.ldap else None
        if cfg.oidc != old.oidc:
            self.sso = ssomod.Oidc(cfg.oidc) if cfg.oidc else None
        stored = self.store.settings_get()
        kept = all(stored.get(k, "").isdigit() for k in LOCKOUT_KEYS)    # set on the Security page
        self.set_lockout(*((int(stored[k]) for k in LOCKOUT_KEYS) if kept else self.config_lockout))

    def set_lockout(self, failures: int, minutes: int) -> None:
        """Takes effect at once; counts already made stay."""
        if not (1 <= failures <= 100 and 1 <= minutes <= 1440):
            raise ValueError("failures 1-100, minutes 1-1440")
        self.cfg.lockout_failures, self.cfg.lockout_minutes = failures, minutes
        self.limiter.max_failures, self.limiter.window_s = failures, minutes * 60

    def would_lock(self, client_ip: str, username: str, failures: int) -> bool:
        """Whether this client or user would be locked out at once with this many failures allowed."""
        return max(self.limiter.count(f"ip:{client_ip}"), self.limiter.count(f"user:{username.lower()}")) >= failures

    def _note(self, username: str, client_ip: str, reason: str) -> None:
        """One failed or refused login: for the Security page (in memory) and the journal."""
        self._failures.append({"at": time.time(), "username": username[:64], "ip": client_ip[:64], "reason": reason})
        if not reason.startswith("refused"):          # those have their own entry (ip_refused)
            self._failed_journal.add(username, client_ip, reason)

    def failures(self, limit: int = 100) -> list[dict[str, Any]]:
        return list(self._failures)[::-1][:limit]

    def locked(self) -> list[dict[str, Any]]:
        """What is locked out now: {key, kind, name, failures, until}."""
        out = []
        for key, n, until in self.limiter.locked():
            kind, _, name = key.partition(":")
            out.append({"key": key, "kind": LOCK_KINDS.get(kind, kind), "name": name[:128], "failures": n, "until": until})
        return sorted(out, key=lambda x: -x["until"])

    def unlock(self, key: str) -> bool:
        """Ends one lockout early. False if that key is not locked."""
        if not any(k == key for k, _, _ in self.limiter.locked()):
            return False
        self.limiter.reset(key)
        return True

    # --- where a user may log in from ------------------------------------------------
    def _is_admin(self, source: str, username: str, groups: list[str]) -> bool:
        if username.lower() in self._admin_names_lower:
            return True
        row = self.store.user_get(source, name_key(source, username))
        if row and row["role"] == "admin":
            return True
        oidc = self.cfg.oidc
        return bool(source == "oidc" and oidc and set(groups) & set(oidc.admin_groups))

    def ip_refusal(self, source: str, username: str, groups: list[str], client_ip: str) -> str | None:
        """Why this user may not log in from this address (admin networks of config.yaml, the
        user's own networks of the Security page), or None. Blocking; call in a thread."""
        from . import netaccess as _na
        ip = _na.parse_ip(client_ip)
        if self._admin_nets and self._is_admin(source, username, groups) and not _na.allowed(ip, self._admin_nets):
            return "administrator outside auth.admin_allowed_ips"
        rule = self.store.user_ips_get(source, name_key(source, username))
        if rule is not None:
            try:
                nets = _na.parse_networks(rule, "user_ips")
            except ValueError:
                return "damaged network rule"         # refuse rather than let everybody in
            if not _na.allowed(ip, nets):
                return "outside the user's allowed networks"
        return None

    async def _gate(self, source: str, username: str, groups: list[str], client_ip: str, count: bool) -> bool:
        """False (and logged, and counted as a failed login) if the address is not allowed."""
        why = await asyncio.to_thread(self.ip_refusal, source, username, groups, client_ip)
        if not why:
            return True
        self._attempts["blocked"].append(time.time())
        self._note(username, client_ip, f"refused: {why}")
        log.warning("login of %s user %r from %s refused: %s", source, username[:64], client_ip, why)
        if count:
            self.limiter.fail(f"ip:{client_ip}")
            self.limiter.fail(f"user:{username.lower()}")
        try:
            await asyncio.to_thread(self.store.journal_add, "system", "system", "ip_refused",
                                    f"{source}/{username[:64]}", f"from {client_ip}: {why}")
        except Exception:
            log.debug("journal write failed for ip_refused", exc_info=True)
        return False

    # --- one-time passwords ------------------------------------------------------
    def otp_applies(self, source: str) -> bool:
        return self.cfg.otp != "off" and source in OTP_SOURCES

    def _ticket(self, **data: Any) -> str:
        token, now = secrets.token_urlsafe(24), time.time()
        with self._tickets_lock:
            for key in [k for k, v in self._tickets.items() if v["expires"] < now]:
                del self._tickets[key]
            while len(self._tickets) >= MAX_TICKETS:
                del self._tickets[next(iter(self._tickets))]
            self._tickets[_hash(token)] = {**data, "expires": now + TICKET_S, "tries": 0}
        return token

    def _ticket_get(self, token: str, kind: tuple[str, ...]) -> dict[str, Any]:
        with self._tickets_lock:
            t = self._tickets.get(_hash(token)) if token and len(token) <= 100 else None
            if not t or t["expires"] < time.time() or t["kind"] not in kind:
                raise LookupError("this step has expired: start again")
            return t

    def _ticket_drop(self, token: str) -> None:
        with self._tickets_lock:
            self._tickets.pop(_hash(token), None)

    def _setup(self, source: str, name: str) -> dict[str, Any]:
        secret = otpmod.new_secret()
        link = otpmod.uri(self.cfg.otp_issuer, name, secret)
        return {"secret": secret, "uri": link, "qr": otpmod.qr(link)}

    def _check(self, source: str, name: str, code: str) -> bool:
        """A code of the app (each once) or an unused backup code."""
        row = self.store.otp_get(source, name)
        if not row or not row["enabled"]:
            return False
        code = otpmod.normalize(code)
        if otpmod.is_totp(code):
            secret = self.vault.decrypt(row["secret"])
            if not secret:
                log.error("the one-time password of %s user %s cannot be read: otp.key is missing or another one; "
                          "reset it (Users page or 'otp-reset')", source, name)
            step = otpmod.verify(secret, code, row["last_step"]) if secret else None
            return step is not None and self.store.otp_step(source, name, step)
        return 8 <= len(code) <= 20 and self.store.otp_use_backup(source, name, self.vault.mac(code))

    def _enable(self, source: str, name: str, secret: str, step: int) -> list[str]:
        codes = otpmod.backup_codes()
        self.store.otp_enable(source, name, self.vault.encrypt(secret), [self.vault.mac(c) for c in codes], step)
        return codes

    def _limited(self, keys: list[str]) -> None:
        if any(self.limiter.blocked(k) for k in keys):
            self._attempts["blocked"].append(time.time())
            self._note(keys[0].split(":")[-1], keys[1].partition(":")[2], "one-time password locked out")
            raise PermissionError("too many wrong codes, try again later")

    def _wrong(self, keys: list[str], token: str, t: dict[str, Any], who: str, client_ip: str) -> None:
        self._attempts["failed"].append(time.time())
        self._note(who, client_ip, "wrong one-time password")
        for k in keys:
            self.limiter.fail(k)
        with self._tickets_lock:
            t["tries"] += 1
            if t["tries"] >= TICKET_TRIES:
                self._tickets.pop(_hash(token), None)
        log.warning("wrong one-time password for user %r from %s", who[:64], client_ip)

    async def login_code(self, token: str, code: str, client_ip: str) -> tuple[str, list[str] | None] | None:
        """Second step of a login: the code (or, when it is being set up now, the first code of the new secret).
        Returns (session token, backup codes when set up now) or None. LookupError: start again; PermissionError: limited."""
        t = self._ticket_get(token, ("login", "enroll"))
        if t.get("ip") != client_ip:                # the step belongs to the browser that gave the password
            raise LookupError("this step has expired: start again")
        keys = [f"otp:{t['source']}:{t['name']}", f"otpip:{client_ip}"]
        self._limited(keys)
        codes = None
        if t["kind"] == "login":
            ok = await asyncio.to_thread(self._check, t["source"], t["name"], code)
        else:
            step = otpmod.verify(t["secret"], code)
            ok = step is not None
            if ok:
                codes = await asyncio.to_thread(self._enable, t["source"], t["name"], t["secret"], step)
                log.warning("user %s set up a one-time password", t["name"])
        if not ok:
            self._wrong(keys, token, t, t["name"], client_ip)
            return None
        self._ticket_drop(token)
        self.limiter.reset(keys[0])
        if not await self._gate(t["source"], t["username"], t["groups"], client_ip, count=False):
            return None
        return await self._session_new(t["username"], t["source"], t["groups"], 0, client_ip), codes

    async def otp_status(self, source: str, username: str) -> dict[str, Any]:
        """What the user sees about their one-time password."""
        if not self.otp_applies(source):
            return {"mode": "off" if self.cfg.otp == "off" else "provider", "enrolled": False}
        row = await asyncio.to_thread(self.store.otp_get, source, name_key(source, username))
        enrolled = bool(row and row["enabled"])
        out: dict[str, Any] = {"mode": self.cfg.otp, "enrolled": enrolled}
        if enrolled:
            out["backup_left"] = len(row["backup"])
        elif self.cfg.otp == "required":
            if row and row.get("exempt"):
                out["exempt"] = True
            else:
                out["left"] = row["grace"] if row else self.cfg.otp_grace_logins
        return out

    async def otp_begin(self, user: dict[str, Any]) -> dict[str, Any]:
        """Set-up from a session: a new secret to scan; it counts once its first code is confirmed."""
        if not self.otp_applies(user["source"]):
            raise ValueError("one-time passwords are not used for this account")
        name = name_key(user["source"], user["username"])
        setup = self._setup(user["source"], name)
        token = self._ticket(kind="setup", source=user["source"], name=name, username=user["username"], groups=[], secret=setup["secret"])
        return {**setup, "ticket": token}

    async def otp_confirm(self, user: dict[str, Any], token: str, code: str, client_ip: str) -> list[str] | None:
        """The first code of a set-up from a session; the backup codes, or None if the code is wrong."""
        t = self._ticket_get(token, ("setup",))
        name = name_key(user["source"], user["username"])
        if (t["source"], t["name"]) != (user["source"], name):
            raise LookupError("this step has expired: start again")
        keys = [f"otp:{t['source']}:{name}", f"otpip:{client_ip}"]
        self._limited(keys)
        step = otpmod.verify(t["secret"], code)
        if step is None:
            self._wrong(keys, token, t, name, client_ip)
            return None
        self._ticket_drop(token)
        self.limiter.reset(keys[0])
        codes = await asyncio.to_thread(self._enable, user["source"], name, t["secret"], step)
        log.warning("user %s set up a one-time password", name)
        return codes

    async def otp_new_backup(self, user: dict[str, Any]) -> list[str]:
        codes = otpmod.backup_codes()
        await asyncio.to_thread(self.store.otp_set_backup, user["source"], name_key(user["source"], user["username"]),
                                [self.vault.mac(c) for c in codes])
        log.warning("user %s made new backup codes", user["username"])
        return codes

    async def sso_login(self, identity: dict[str, Any], client_ip: str) -> str:
        """A session for a user the provider has signed in. Denied if the name is taken."""
        name = identity["username"]
        if not await asyncio.to_thread(self.store.sso_bind, name, identity["subject"]):
            raise ssomod.Denied(f"{name} now belongs to another account at the provider; "
                                "an administrator has to delete the old user first")
        if not await self._gate("oidc", name, identity["groups"], client_ip, count=False):
            raise ssomod.Denied(f"{name} may not sign in from {client_ip}")
        await asyncio.to_thread(self.store.user_ensure, "oidc", name)
        until = time.time() + ssomod.FRESH_S * 2 if identity["confirmed"] else 0
        return await self._session_new(name, "oidc", identity["groups"], until, client_ip)

    async def _session_new(self, username: str, source: str, groups: list[str], confirmed: float,
                           client_ip: str) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        await asyncio.to_thread(self.store.session_create, _hash(token), username, source,
                                now, now + self.cfg.session_hours * 3600, groups, confirmed,
                                await asyncio.to_thread(self.password_stamp, source, username), client_ip)
        log.info("login %s (%s) from %s", username, source, client_ip)
        journal.record(self.store, {"source": source, "username": username}, "login", "", f"from {client_ip}")
        return token

    async def login(self, username: str, password: str, client_ip: str) -> str | dict[str, Any] | None:
        """Returns a new session token; a dict when a one-time password comes next ({"otp": "code" | "enroll", "ticket", and for
        "enroll" the secret, uri and qr to set it up}); None if refused. Raises PermissionError if rate limited."""
        ip_key, user_key = f"ip:{client_ip}", f"user:{username.lower()}"
        if self.limiter.blocked(ip_key) or self.limiter.blocked(user_key):
            self._attempts["blocked"].append(time.time())
            self._note(username, client_ip, "locked out")
            raise PermissionError("too many failed logins, try again later")
        source, groups = None, []
        if USERNAME_RE.match(username) and 0 < len(password) <= MAX_PASSWORD:
            source = await asyncio.to_thread(self._verify_local, username, password)
            if not source and self.ldap and await asyncio.to_thread(self.ldap.verify, username, password, groups):
                source = "ldap"
        if not source:
            self._attempts["failed"].append(time.time())
            self._note(username, client_ip, "wrong user name or password")
            ip_locked = self.limiter.fail(ip_key)
            user_locked = self.limiter.fail(user_key)
            log.warning("login failed for user %r from %s", username[:64], client_ip)
            if user_locked:
                log.warning("account locked out: %r from %s (%d failures in %d min)",
                            username[:64], client_ip,
                            self.cfg.lockout_failures, self.cfg.lockout_minutes)
                try:
                    await asyncio.to_thread(self.store.journal_add, "system", "system", "lockout",
                                            username[:64], f"from {client_ip}")
                except Exception:
                    log.debug("journal write failed for lockout", exc_info=True)
            elif ip_locked:
                log.warning("IP locked out: %s (%d failures in %d min)",
                            client_ip, self.cfg.lockout_failures, self.cfg.lockout_minutes)
            return None
        # where from, before the one-time password: a wrong network never gets that far
        if not await self._gate(source, username, groups, client_ip, count=True):
            return None
        self.limiter.reset(user_key)
        if self.otp_applies(source):
            name = name_key(source, username)
            row = await asyncio.to_thread(self.store.otp_get, source, name)
            if not (row and row.get("exempt")):
                if row and row["enabled"]:
                    return {"otp": "code", "ticket": self._ticket(kind="login", source=source, name=name, username=username, groups=groups, ip=client_ip)}
                if self.cfg.otp == "required" and await asyncio.to_thread(self.store.otp_take_grace, source, name, self.cfg.otp_grace_logins) < 0:
                    setup = self._setup(source, name)
                    token = self._ticket(kind="enroll", source=source, name=name, username=username, groups=groups, secret=setup["secret"],
                                         ip=client_ip)
                    return {"otp": "enroll", "ticket": token, **setup}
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

    async def check_code(self, user: dict[str, Any], code: str) -> bool:
        """A one-time password of the logged-in user, asked again. PermissionError if rate limited."""
        name = name_key(user["source"], user["username"])
        key = f"otp:{user['source']}:{name}"
        if self.limiter.blocked(key):
            raise PermissionError("too many wrong codes, try again later")
        ok = 0 < len(code) <= 64 and await asyncio.to_thread(self._check, user["source"], name, code)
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
