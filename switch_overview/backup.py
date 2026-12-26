"""Encrypted backups: database, config, OTP key and htpasswd file in one file that cannot be
opened without the operator's password.

File format (version 1), all integers big-endian:
  header  "SOBACKUP" | version 1 | kdf 1 (scrypt) | log2 N | r | p | salt 16 | nonce prefix 7 | chunk size 4
  body    chunks of AES-256-GCM, nonce = prefix + counter 4 + last-chunk flag 1, header as associated data
The key comes from the password with scrypt. The flag on the last chunk makes a cut-off file fail,
like a wrong password or any changed byte. A tar.gz is streamed into the encryption: no plaintext
archive is ever written to disk.
"""
from __future__ import annotations

import calendar
import contextlib
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shlex
import sqlite3
import stat
import struct
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, BinaryIO

import yaml
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import __version__, winport

log = logging.getLogger("switch_overview.backup")

BINARY = getattr(os, "O_BINARY", 0)          # Windows: no newline translation
MAGIC = b"SOBACKUP"
VERSION = 1
KDF_SCRYPT = 1
LOG2_N, R, P = 17, 8, 1               # 128 MiB, about a second
CHUNK = 1 << 20
_HEADER = struct.Struct(">8sBBBBB16s7sI")
HEADER_SIZE = _HEADER.size
TAG = 16
MIN_PASSWORD = 14                      # same policy as web passwords
MAX_PASSWORD = 1024
DEFAULT_PASSWORD_FILE = "/etc/switch-overview/backup_password"
PRE_UPGRADE_DIR = "/opt/switch-overview/backups"
PRE_UPGRADE_KEEP = 10
MEMBERS = ("data.db", "config.yaml", "otp.key", "htpasswd")
MANIFEST = "manifest.json"
MAX_MEMBER = 8 << 30
NAME_RE = re.compile(r"^backup-\d{8}-\d{6}(-pre-upgrade)?\.tar\.gz\.enc$")
_PATH_RE = re.compile(r"^[A-Za-z0-9._/@+-]{1,200}$")
_USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.:-]{1,253}$")
_SHARE_RE = re.compile(r"^//[A-Za-z0-9.:-]{1,253}/[A-Za-z0-9._$ -]{1,80}$")
_SCHEDULE_RE = re.compile(r"^[A-Za-z0-9 *:,./~-]{1,100}$")
TYPES = ("local", "nfs", "scp", "smb")
STATUS_FILE = "backup-status.json"
TIMEOUT_S = 900


class BackupError(Exception):
    pass


# --- password ---------------------------------------------------------------------
def password_problem(password: str) -> str | None:
    """Why this password may not be used, or None."""
    if len(password) < MIN_PASSWORD:
        return f"the backup password needs at least {MIN_PASSWORD} characters"
    if len(password) > MAX_PASSWORD:
        return f"the backup password is too long (at most {MAX_PASSWORD} characters)"
    if len(set(password)) < 4:
        return "the backup password needs at least 4 different characters"
    return None


def read_password(path: str) -> str:
    """The password from its file (owner and group only). BackupError if missing or weak."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise BackupError(f"no backup password: {path} does not exist (install.sh --setup backup)") from None
    if st.st_mode & (stat.S_IROTH | stat.S_IWOTH):
        raise BackupError(f"{path} can be read or changed by everybody: chmod 640 it")
    with open(path, encoding="utf-8") as fh:
        password = fh.read().rstrip("\r\n")
    problem = password_problem(password)
    if problem:
        raise BackupError(f"{path}: {problem}")
    return password


# --- encryption ------------------------------------------------------------------------
def _key(password: str, salt: bytes, log2n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=1 << log2n, r=r, p=p).derive(password.encode("utf-8"))


def _nonce(prefix: bytes, counter: int, last: bool) -> bytes:
    if counter >= 1 << 32:
        raise BackupError("file too large")
    return prefix + struct.pack(">IB", counter, 1 if last else 0)


class EncryptWriter(io.RawIOBase):
    """Write plaintext, get the encrypted file. close() writes the last chunk (also when empty)."""

    def __init__(self, out: BinaryIO, password: str, log2n: int = LOG2_N, chunk: int = CHUNK):
        super().__init__()
        salt, self._prefix = secrets.token_bytes(16), secrets.token_bytes(7)
        self._header = _HEADER.pack(MAGIC, VERSION, KDF_SCRYPT, log2n, R, P, salt, self._prefix, chunk)
        self._aead = AESGCM(_key(password, salt, log2n, R, P))
        self._out, self._chunk, self._buf, self._n = out, chunk, bytearray(), 0
        out.write(self._header)

    def writable(self) -> bool:
        return True

    def _emit(self, data: bytes, last: bool) -> None:
        self._out.write(self._aead.encrypt(_nonce(self._prefix, self._n, last), data, self._header))
        self._n += 1

    def write(self, data) -> int:
        self._buf += data
        while len(self._buf) > self._chunk:            # the last chunk is only known at close()
            self._emit(bytes(self._buf[:self._chunk]), False)
            del self._buf[:self._chunk]
        return len(data)

    def close(self) -> None:
        if not self.closed:
            self._emit(bytes(self._buf), True)
            self._buf.clear()
            self._out.flush()
        super().close()


class DecryptReader(io.RawIOBase):
    """Read the plaintext of an encrypted file. BackupError on a wrong password or any damage."""

    def __init__(self, src: BinaryIO, password: str):
        super().__init__()
        header = src.read(HEADER_SIZE)
        if len(header) != HEADER_SIZE:
            raise BackupError("not a backup file (too short)")
        magic, version, kdf, log2n, r, p, salt, prefix, chunk = _HEADER.unpack(header)
        if magic != MAGIC:
            raise BackupError("not a backup file of this app")
        if version != VERSION or kdf != KDF_SCRYPT:
            raise BackupError(f"backup format {version} is not known to this version; use a newer one")
        if not (14 <= log2n <= 20 and 1 <= r <= 16 and 1 <= p <= 4 and 4096 <= chunk <= 16 << 20):
            raise BackupError("the backup file header is damaged")
        self._aead = AESGCM(_key(password, salt, log2n, r, p))
        self._src, self._header, self._prefix, self._chunk = src, header, prefix, chunk
        self._n, self._done, self._plain = 0, False, b""
        self._ahead = src.read(chunk + TAG)

    def readable(self) -> bool:
        return True

    def _next(self) -> None:
        block = self._ahead
        self._ahead = self._src.read(self._chunk + TAG)
        last = not self._ahead
        try:
            self._plain = self._aead.decrypt(_nonce(self._prefix, self._n, last), block, self._header)
        except InvalidTag:
            raise BackupError("wrong password, or the file is damaged or incomplete") from None
        self._n += 1
        self._done = last

    def readinto(self, b) -> int:
        while not self._plain and not self._done:
            self._next()
        n = min(len(b), len(self._plain))
        b[:n] = self._plain[:n]
        self._plain = self._plain[n:]
        return n


# --- configuration -----------------------------------------------------------------------
@dataclass(frozen=True)
class Destination:
    type: str
    path: str
    host: str | None = None
    user: str | None = None
    port: int = 22
    key: str | None = None
    known_hosts: str | None = None
    share: str | None = None
    credentials_file: str | None = None

    @property
    def label(self) -> str:
        if self.type == "scp":
            return f"scp {self.user}@{self.host}:{self.path}"
        if self.type == "smb":
            return f"smb {self.share}/{self.path}"
        return f"{self.type} {self.path}"


@dataclass(frozen=True)
class BackupCfg:
    password_file: str = DEFAULT_PASSWORD_FILE
    schedule: str = "off"                 # systemd OnCalendar, e.g. "*-*-* 02:00:00"; off = no scheduled backups
    keep: int = 7
    destinations: tuple[Destination, ...] = field(default_factory=tuple)


def _safe_path(value: Any, where: str, absolute: bool) -> str:
    path = str(value or "")
    if not _PATH_RE.match(path) or ".." in path.split("/") or (absolute and not path.startswith("/")):
        raise ValueError(f"{where}: path '{path}' must be {'an absolute path' if absolute else 'a path'} "
                         "of letters, digits and . _ / @ + - (no '..')")
    return path.rstrip("/") or "/"


def parse(raw: dict[str, Any] | None) -> BackupCfg:
    raw = raw or {}
    unknown = set(raw) - {"password_file", "schedule", "keep", "destinations"}
    if unknown:
        raise ValueError(f"unknown backup option(s): {', '.join(sorted(unknown))}")
    schedule = str(raw.get("schedule", "off")).strip()
    if not _SCHEDULE_RE.match(schedule):
        raise ValueError("backup.schedule: a systemd calendar time like '*-*-* 02:00:00' or 'daily', or 'off'")
    keep = raw.get("keep", 7)
    if not isinstance(keep, int) or isinstance(keep, bool) or not 1 <= keep <= 365:
        raise ValueError("backup.keep must be a whole number from 1 to 365")
    dests = []
    items = raw.get("destinations") or []
    if not isinstance(items, list):
        raise ValueError("backup.destinations must be a list")
    for n, d in enumerate(items, 1):
        where = f"backup.destinations[{n}]"
        if not isinstance(d, dict) or d.get("type") not in TYPES:
            raise ValueError(f"{where}: type must be one of {', '.join(TYPES)}")
        allowed = {"type", "path"} | {"scp": {"host", "user", "port", "key", "known_hosts"},
                                      "smb": {"share", "credentials_file"}}.get(d["type"], set())
        if set(d) - allowed:
            raise ValueError(f"{where}: unknown option(s) for {d['type']}: {', '.join(sorted(set(d) - allowed))}")
        kind = d["type"]
        if kind in ("local", "nfs"):
            dests.append(Destination(kind, _safe_path(d.get("path"), where, True)))
        elif kind == "scp":
            host, user, port = str(d.get("host") or ""), str(d.get("user") or ""), d.get("port", 22)
            if not _HOST_RE.match(host) or host.startswith("-"):
                raise ValueError(f"{where}: invalid host '{host}'")
            if not _USER_RE.match(user) or user.startswith("-"):
                raise ValueError(f"{where}: invalid user '{user}'")
            if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
                raise ValueError(f"{where}: port must be 1-65535")
            dests.append(Destination(kind, _safe_path(d.get("path"), where, False), host=host, user=user, port=port,
                                     key=_safe_path(d.get("key") or "/etc/switch-overview/backup_ssh_key", where, True),
                                     known_hosts=_safe_path(d.get("known_hosts") or "/etc/switch-overview/backup_known_hosts",
                                                            where, True)))
        else:
            share = str(d.get("share") or "")
            if not _SHARE_RE.match(share):
                raise ValueError(f"{where}: share must look like //server/share")
            dests.append(Destination(kind, _safe_path(d.get("path"), where, False), share=share,
                                     credentials_file=_safe_path(d.get("credentials_file") or
                                                                 "/etc/switch-overview/backup_smb_credentials", where, True)))
    if schedule.lower() != "off" and not dests:
        raise ValueError("backup.schedule is set, but backup.destinations is empty")
    return BackupCfg(password_file=_safe_path(raw.get("password_file") or DEFAULT_PASSWORD_FILE, "backup.password_file", True),
                     schedule=schedule, keep=keep, destinations=tuple(dests))


# --- archive ---------------------------------------------------------------------------
def sources(cfg, config_path: str) -> dict[str, str]:
    """Member name -> file on this server (only files that exist)."""
    state = os.path.dirname(os.path.abspath(cfg.database))
    found = {"data.db": cfg.database, "config.yaml": config_path, "otp.key": os.path.join(state, "otp.key")}
    htpasswd = (cfg.auth or {}).get("htpasswd")
    if htpasswd:
        found["htpasswd"] = str(htpasswd)
    return {k: v for k, v in found.items() if k == "data.db" or os.path.isfile(v)}


def _copy_db(src: str, dst: str) -> None:
    """A consistent copy of the live database (SQLite online backup; the app may keep running)."""
    if not os.path.isfile(src):
        raise BackupError(f"database {src} not found")
    a, b = sqlite3.connect(src, timeout=30), sqlite3.connect(dst)
    try:
        a.backup(b)
    finally:
        b.close()
        a.close()


def _add(tar: tarfile.TarFile, name: str, path: str) -> str:
    """Adds one file; returns its SHA-256."""
    digest = hashlib.sha256()
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode = os.path.getsize(path), int(time.time()), 0o600

    class Hashing:
        def __init__(self, fh):
            self.fh = fh

        def read(self, n: int = -1) -> bytes:
            data = self.fh.read(n)
            digest.update(data)
            return data

    with open(path, "rb") as fh:
        tar.addfile(info, Hashing(fh))
    return digest.hexdigest()


def write_backup(out_path: str, files: dict[str, str], password: str, work: str, log2n: int = LOG2_N) -> dict[str, Any]:
    """Writes the encrypted backup of these files (the database copied safely first)."""
    db_copy = os.path.join(work, "data.db")
    _copy_db(files["data.db"], db_copy)
    manifest: dict[str, Any] = {"format": VERSION, "app": __version__, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                "files": {}}
    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | BINARY, 0o600)
    try:
        with os.fdopen(fd, "wb") as raw:
            enc = EncryptWriter(raw, password, log2n)
            with tarfile.open(fileobj=enc, mode="w|gz", format=tarfile.PAX_FORMAT) as tar:
                for name in MEMBERS:
                    if name in files:
                        manifest["files"][name] = _add(tar, name, db_copy if name == "data.db" else files[name])
                body = json.dumps(manifest, indent=1).encode()
                info = tarfile.TarInfo(MANIFEST)
                info.size, info.mtime, info.mode = len(body), int(time.time()), 0o600
                tar.addfile(info, io.BytesIO(body))
            enc.close()
            os.fsync(raw.fileno())
    except BaseException:
        os.unlink(out_path)
        raise
    finally:
        os.unlink(db_copy)
    return manifest


def open_backup(path: str, password: str, into: str | None, work: str | None = None) -> dict[str, Any]:
    """Decrypts and checks a backup: every byte authenticated, the file list, the checksums, the
    database (SQLite integrity check) and the config (YAML). With 'into' the files are written there
    (a new, private directory); else only the database and config are kept for their check, in a
    temporary directory below 'work' (default: the system's).
    Returns the manifest. BackupError if anything is wrong."""
    got: dict[str, str] = {}
    manifest = None
    with tempfile.TemporaryDirectory(prefix=".backup-check-", dir=into or work) as tmp:
        target = into or tmp
        with open(path, "rb") as fh:
            reader = io.BufferedReader(DecryptReader(fh, password), CHUNK)
            try:
                with tarfile.open(fileobj=reader, mode="r|gz") as tar:
                    for member in tar:
                        if member.name not in MEMBERS + (MANIFEST,) or not member.isreg() or member.size > MAX_MEMBER:
                            raise BackupError(f"unexpected entry in the backup: {member.name[:60]!r}")
                        if member.name in got or (member.name == MANIFEST and manifest is not None):
                            raise BackupError(f"entry twice in the backup: {member.name}")
                        src = tar.extractfile(member)
                        if member.name == MANIFEST:
                            manifest = json.loads(src.read(1 << 20))
                            continue
                        digest = hashlib.sha256()
                        keep = into is not None or member.name in ("data.db", "config.yaml")
                        dest = os.path.join(target, member.name)
                        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | BINARY, 0o600) if keep else None
                        with (os.fdopen(fd, "wb") if fd is not None else io.BytesIO()) as out:
                            while block := src.read(CHUNK):
                                digest.update(block)
                                if fd is not None:
                                    out.write(block)
                        got[member.name] = digest.hexdigest()
            except (tarfile.TarError, OSError, EOFError, ValueError) as exc:
                raise BackupError(f"the backup cannot be unpacked: {exc.__class__.__name__}") from None
        if not isinstance(manifest, dict) or manifest.get("files") != got:
            raise BackupError("the backup's file list or checksums do not match")
        if "data.db" not in got:
            raise BackupError("the backup has no database")
        con = sqlite3.connect(Path(target, "data.db").resolve().as_uri() + "?mode=ro", uri=True)
        try:
            result = con.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.DatabaseError as exc:
            raise BackupError(f"the database in the backup cannot be read: {exc}") from None
        finally:
            con.close()
        if result != "ok":
            raise BackupError(f"the database in the backup is damaged: {result[:200]}")
        if "config.yaml" in got:
            with open(os.path.join(target, "config.yaml"), encoding="utf-8") as fh:
                try:
                    if not isinstance(yaml.safe_load(fh), dict):
                        raise BackupError("the config in the backup is not a mapping")
                except yaml.YAMLError:
                    raise BackupError("the config in the backup is not valid YAML") from None
    return manifest


# --- destinations ----------------------------------------------------------------------------
def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "HOME": os.environ.get("HOME", "/nonexistent")}
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S, env=env, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise BackupError(f"{cmd[0]} is not installed") from None
    except subprocess.TimeoutExpired:
        raise BackupError(f"{cmd[0]} took longer than {TIMEOUT_S} s") from None


def _tail(proc: subprocess.CompletedProcess) -> str:
    text = " ".join((proc.stderr or proc.stdout or "").split())
    return text[-300:] or f"exit code {proc.returncode}"


def _rotate_names(names: list[str], keep: int, pre_upgrade: bool) -> list[str]:
    """Which of these file names are too many (oldest first). Only names of one kind count."""
    mine = sorted(n for n in names if NAME_RE.match(n) and n.endswith("-pre-upgrade.tar.gz.enc") == pre_upgrade)
    return mine[:-keep] if len(mine) > keep else []


def _mounted_nfs(path: str) -> bool:
    """Whether 'path' lies on an NFS mount (else a missing mount would fill the local disk)."""
    best, kind = "", ""
    real = os.path.realpath(path)
    try:
        with open("/proc/self/mounts", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 3:
                    point = parts[1].replace("\\040", " ")
                    if (real == point or real.startswith(point.rstrip("/") + "/")) and len(point) > len(best):
                        best, kind = point, parts[2]
    except OSError:
        return False
    return kind.startswith("nfs")


def _to_local(file: str, d: Destination, keep: int, pre_upgrade: bool) -> None:
    if d.type == "nfs" and not _mounted_nfs(d.path):
        raise BackupError(f"{d.path} is not an NFS mount (mount it first, e.g. in /etc/fstab)")
    os.makedirs(d.path, mode=0o700, exist_ok=True)
    name = os.path.basename(file)
    tmp = os.path.join(d.path, f".{name}.part")
    try:
        with open(file, "rb") as src, open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | BINARY, 0o600), "wb") as dst:
            while block := src.read(CHUNK):
                dst.write(block)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(tmp, os.path.join(d.path, name))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)            # a full disk leaves no half file behind
        raise
    if os.path.getsize(os.path.join(d.path, name)) != os.path.getsize(file):
        raise BackupError("the copy has another size")
    for old in _rotate_names(os.listdir(d.path), keep, pre_upgrade):
        os.unlink(os.path.join(d.path, old))


def _ssh_base(d: Destination) -> list[str]:
    return ["-F", "/dev/null", "-i", d.key, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={d.known_hosts}",
            "-o", "ConnectTimeout=20"]


def _to_scp(file: str, d: Destination, keep: int) -> None:
    target = f"{d.user}@{d.host}"
    ssh = ["ssh", *_ssh_base(d), "-p", str(d.port), target, "--"]
    name = os.path.basename(file)
    proc = _run([*ssh, "mkdir", "-p", "--", shlex.quote(d.path)])
    if proc.returncode:
        raise BackupError(f"cannot create {d.path}: {_tail(proc)}")
    host = f"[{d.host}]" if ":" in d.host else d.host
    proc = _run(["scp", *_ssh_base(d), "-P", str(d.port), "-q", file, f"{d.user}@{host}:{d.path}/{name}"])
    if proc.returncode:
        raise BackupError(f"copy failed: {_tail(proc)}")
    proc = _run([*ssh, "ls", "-1", "--", shlex.quote(d.path)])
    if proc.returncode:
        raise BackupError(f"cannot list {d.path}: {_tail(proc)}")
    names = proc.stdout.split()
    if name not in names:
        raise BackupError("the file is not there after the copy")
    for old in _rotate_names(names, keep, False):
        _run([*ssh, "rm", "-f", "--", shlex.quote(f"{d.path}/{old}")])


def _smb(d: Destination, commands: str) -> subprocess.CompletedProcess:
    return _run(["smbclient", d.share, "-A", d.credentials_file, "-m", "SMB3", "-c", commands])


def _smb_list(d: Destination) -> dict[str, int]:
    proc = _smb(d, f'cd "{d.path}"; ls')
    if proc.returncode or "NT_STATUS_" in proc.stdout:
        raise BackupError(f"cannot list {d.path}: {_tail(proc)}")
    found = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and NAME_RE.match(parts[0]) and parts[2].isdigit():
            found[parts[0]] = int(parts[2])
    return found


def _to_smb(file: str, d: Destination, keep: int) -> None:
    if not os.path.isfile(d.credentials_file):
        raise BackupError(f"{d.credentials_file} not found (install.sh --setup backup)")
    path = ""
    for part in [p for p in d.path.split("/") if p]:
        path = f"{path}/{part}" if path else part
        _smb(d, f'mkdir "{path}"')              # exists already: fine
    name = os.path.basename(file)
    proc = _smb(d, f'cd "{d.path}"; put "{file}" "{name}"')
    if proc.returncode or "NT_STATUS_" in proc.stdout + proc.stderr:
        raise BackupError(f"copy failed: {_tail(proc)}")
    found = _smb_list(d)
    if found.get(name) != os.path.getsize(file):
        raise BackupError("the file on the share has another size")
    for old in _rotate_names(list(found), keep, False):
        _smb(d, f'cd "{d.path}"; del "{old}"')


def send(file: str, d: Destination, keep: int, pre_upgrade: bool = False) -> None:
    if d.type in ("local", "nfs"):
        _to_local(file, d, keep, pre_upgrade)
    elif d.type == "scp":
        _to_scp(file, d, keep)
    else:
        _to_smb(file, d, keep)


# --- the backup job ---------------------------------------------------------------------------
def _journal(db: str, action: str, detail: str) -> None:
    """A line in the admin journal, without touching the schema (the running app may be older)."""
    try:
        con = sqlite3.connect(db, timeout=10)
        with con:
            con.execute("INSERT INTO admin_journal (ts, source, admin, action, target, detail) VALUES (?, ?, ?, ?, ?, ?)",
                        (time.time(), "system", "backup", action, "", detail[:500]))
        con.close()
    except sqlite3.Error:
        log.debug("journal write failed", exc_info=True)


def status_path(cfg) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(cfg.database)), STATUS_FILE)


def read_status(cfg) -> dict[str, Any] | None:
    try:
        with open(status_path(cfg), encoding="utf-8") as fh:
            found = json.load(fh)
        return found if isinstance(found, dict) else None
    except (OSError, ValueError):
        return None


def _write_status(cfg, data: dict[str, Any]) -> None:
    path = status_path(cfg)
    tmp = f"{path}.tmp"
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except OSError:
        log.warning("cannot write %s", path)


def file_name(pre_upgrade: bool, when: float | None = None) -> str:
    return f"backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(when))}{'-pre-upgrade' if pre_upgrade else ''}.tar.gz.enc"


def next_after(schedule: str, moment: float) -> float | None:
    """The first time after 'moment' that a systemd calendar expression names, or None."""
    try:
        proc = subprocess.run(["systemd-analyze", "calendar", f"--base-time=@{int(moment)}", "--", schedule],
                              capture_output=True, text=True, timeout=20, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"\(in UTC\): \w+ ([0-9-]+ [0-9:]+) UTC", proc.stdout) \
        or re.search(r"Next elapse: \w+ ([0-9-]+ [0-9:]+) UTC", proc.stdout)
    if not found:
        return None
    return calendar.timegm(time.strptime(found.group(1), "%Y-%m-%d %H:%M:%S"))


def due(cfg, bcfg: BackupCfg, now: float | None = None) -> bool:
    """For the timer, which only wakes up: is a scheduled backup to be made now?"""
    if bcfg.schedule.lower() == "off" or not bcfg.destinations:
        return False
    last = read_status(cfg)
    if not last or not isinstance(last.get("at"), (int, float)):
        return True
    now = time.time() if now is None else now
    following = next_after(bcfg.schedule, last["at"])
    return now >= (following if following is not None else last["at"] + 86400)


# "Backup now": under systemd the app may not write the backup folders (ProtectSystem=strict), so it leaves this
# file and switch-overview-backup.path starts the backup unit, which takes the file away
def request_path(cfg) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(cfg.database)), "backup.request")


def request(cfg) -> None:
    os.close(os.open(request_path(cfg), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))


def take_request(cfg) -> bool:
    """Whether a backup was asked for. The file is also there, saying "delete", only to start the unit."""
    try:
        with open(request_path(cfg), "rb") as fh:
            word = fh.read(16)
        os.unlink(request_path(cfg))
    except OSError:
        return False
    return word != b"delete"


# deleting goes the same way: the names are left in a file and the backup unit removes them
def delete_path(cfg) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(cfg.database)), "backup.delete")


def request_delete(cfg, names: list[str]) -> None:
    fd = os.open(delete_path(cfg), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, "".join(f"{n}\n" for n in names).encode())
    finally:
        os.close(fd)
    try:                                    # a waiting "Backup now" stays one
        fd = os.open(request_path(cfg), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    try:
        os.write(fd, b"delete")
    finally:
        os.close(fd)


def take_deletes(cfg) -> list[str]:
    taken = delete_path(cfg) + ".taken"
    try:                            # renamed first: what is asked for meanwhile starts a new list
        os.replace(delete_path(cfg), taken)
        with open(taken, encoding="utf-8", errors="replace") as fh:
            names = fh.read().split()
        os.unlink(taken)
    except OSError:
        return []
    return names


def local_folders(bcfg: BackupCfg) -> list[str]:
    """The backup folders on this server itself: only there a backup is ever deleted by hand."""
    return [*(d.path for d in bcfg.destinations if d.type == "local"), PRE_UPGRADE_DIR, DEFAULT_FOLDER]


def delete(bcfg: BackupCfg, names: list[str]) -> list[str]:
    """Removes these backups from the folders on this server; anything not named like a backup is left alone."""
    removed = set()
    for folder in local_folders(bcfg):
        for name in names:
            if NAME_RE.match(name):
                try:
                    os.unlink(os.path.join(folder, name))
                    removed.add(name)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning("backup: cannot delete %s in %s: %s", name, folder, exc.strerror)
    return sorted(removed)


def running(cfg) -> bool:
    with open(os.path.join(os.path.dirname(os.path.abspath(cfg.database)), ".backup.lock"), "a") as lock:
        try:
            winport.try_lock(lock)
        except OSError:
            return True
        winport.unlock(lock)
    return False


# the folder "on this server" that install.sh makes (mode 700, the service user's), next to the program
DEFAULT_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backups")
PATH_UNIT = "/etc/systemd/system/switch-overview-backup.path"


# --- the files in the folders on this server, for download and for restore -------------------
MAX_UPLOAD = 512 << 20


def upload_folder(cfg) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(cfg.database)), "uploads")


def costly(path: str) -> bool:
    """Whether opening this file asks for more memory or time than a backup of this program does (a made-up header)."""
    with open(path, "rb") as fh:
        header = fh.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE:
        return False                                    # not a backup: said by open_backup
    _magic, _version, _kdf, log2n, r, p, *_rest = _HEADER.unpack(header)
    return log2n > LOG2_N or r > R or p > P


def files(bcfg: BackupCfg) -> list[dict[str, Any]]:
    """The backups in the local and NFS destinations and in the program's backup folder, the newest first.
    Only regular files with a backup's name: nothing else can be asked for."""
    found: dict[str, dict[str, Any]] = {}
    for folder in (*(d.path for d in bcfg.destinations if d.type in ("local", "nfs")), PRE_UPGRADE_DIR, DEFAULT_FOLDER):
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if NAME_RE.match(e.name) and e.is_file(follow_symlinks=False) and e.name not in found:
                        info = e.stat(follow_symlinks=False)
                        found[e.name] = {"name": e.name, "size": info.st_size, "at": info.st_mtime, "path": e.path}
        except OSError:
            continue                    # not there (yet), or a share that is not mounted
    local = local_folders(bcfg)
    for name, f in found.items():          # "deletable": a copy lies on this server (not only on a share)
        f["deletable"] = any(os.path.isfile(os.path.join(folder, name)) for folder in local)
    return sorted(found.values(), key=lambda f: f["name"], reverse=True)


def failed(cfg, error: str) -> None:
    """A scheduled backup that could not even start: remembered, so it is shown and not retried at once."""
    _write_status(cfg, {"at": time.time(), "ok": False, "pre_upgrade": False, "destinations": [], "error": error[:500]})


def run(cfg, config_path: str, bcfg: BackupCfg, pre_upgrade_dir: str | None = None, log2n: int = LOG2_N) -> dict[str, Any]:
    """Makes one backup, checks that it opens, and copies it to every destination (pre-upgrade:
    only to that directory). Returns the status; raises BackupError if no checked backup exists."""
    if pre_upgrade_dir:
        pre_upgrade_dir = _safe_path(pre_upgrade_dir, "pre-upgrade directory", True)
    password = read_password(bcfg.password_file)
    state = os.path.dirname(os.path.abspath(cfg.database))
    lock = open(os.path.join(state, ".backup.lock"), "a")
    for left in range(9, -1, -1):       # "is one running?" (running()) holds the lock for an instant: not a backup
        try:
            winport.try_lock(lock)
            break
        except OSError:
            if not left:
                lock.close()
                raise BackupError("another backup is running") from None
            time.sleep(0.1)
    started = time.time()
    status: dict[str, Any] = {"at": started, "ok": False, "pre_upgrade": bool(pre_upgrade_dir), "destinations": []}
    try:
        with tempfile.TemporaryDirectory(prefix=".backup-", dir=state) as work:
            name = file_name(bool(pre_upgrade_dir), started)
            out = os.path.join(work, name)
            try:
                manifest = write_backup(out, sources(cfg, config_path), password, work, log2n)
                open_backup(out, password, None, work)
            except (BackupError, OSError, sqlite3.Error) as exc:
                status["error"] = f"backup not made: {exc}"
                raise BackupError(status["error"]) from None
            status.update(file=name, size=os.path.getsize(out), verified=True, files=sorted(manifest["files"]))
            targets = [Destination("local", pre_upgrade_dir)] if pre_upgrade_dir else list(bcfg.destinations)
            keep = PRE_UPGRADE_KEEP if pre_upgrade_dir else bcfg.keep
            for d in targets:
                try:
                    send(out, d, keep, bool(pre_upgrade_dir))
                    status["destinations"].append({"name": d.label, "ok": True})
                except (BackupError, OSError) as exc:
                    log.error("backup to %s failed: %s", d.label, exc)
                    status["destinations"].append({"name": d.label, "ok": False, "error": str(exc)[:300]})
            if not targets:
                status["error"] = "no destination configured"
            status["ok"] = bool(targets) and all(x["ok"] for x in status["destinations"])
    finally:
        status["took"] = round(time.time() - started, 1)
        if not pre_upgrade_dir:
            _write_status(cfg, status)
        failed = [x["name"] for x in status["destinations"] if not x["ok"]]
        detail = status.get("file", "") + (f"; failed: {', '.join(failed)}" if failed else "") + \
            (f"; {status['error']}" if status.get("error") else "")
        _journal(cfg.database, ("pre_upgrade_" if pre_upgrade_dir else "") + ("backup_ok" if status["ok"] else "backup_failed"), detail)
        winport.unlock(lock)
        lock.close()
    return status


def main(argv: list[str] | None = None) -> int:
    """Small entry point for install.sh, independent of the rest of the app (an update may bring
    new dependencies that are not installed yet when the backup before it runs):
      python -m switch_overview.backup check-password      (password on stdin)
      python -m switch_overview.backup run --config FILE [--pre-upgrade-dir DIR]"""
    import argparse
    import sys

    from . import settings
    ap = argparse.ArgumentParser(prog="switch_overview.backup")
    ap.add_argument("action", choices=["run", "check-password"])
    ap.add_argument("--config", default="/etc/switch-overview/config.yaml")
    ap.add_argument("--pre-upgrade-dir")
    args = ap.parse_args(argv)
    if args.action == "check-password":
        problem = password_problem(sys.stdin.read().rstrip("\r\n"))
        if problem:
            print(problem, file=sys.stderr)
        return 1 if problem else 0
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.exit("Refusing to run as root. Run it as the service user.")
    logging.basicConfig(level="WARNING", format="%(levelname)s %(message)s")
    try:
        cfg = settings.load(args.config)
        status = run(cfg, args.config, parse(cfg.backup), args.pre_upgrade_dir)
    except (BackupError, OSError, ValueError) as exc:
        print(f"backup: {exc}", file=sys.stderr)
        return 1
    print(f"backup {status.get('file')}: made and checked ({status.get('size', 0) / 1e6:.1f} MB)")
    for d in status["destinations"]:
        print(f"  {d['name']}: {'OK' if d['ok'] else 'FAILED: ' + d.get('error', '')}")
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
