"""Export to a syslog server: the journal, and the warnings and errors of the app.

RFC 5424 messages over UDP, TCP or TLS (octet-counted framing, RFC 6587 / 5425). One thread
does all the sending, so a slow or dead server never holds up a request. Journal entries
are read from the database, so those of the backup job are included and none is lost while
the server cannot be reached (they are sent once it answers again, TCP and TLS only: UDP
cannot tell).
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import ssl
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from . import winport

log = logging.getLogger("switch_overview.syslog")

APP = "av-switch"
FACILITY = 16                    # local0
ERROR, WARNING, INFO = 3, 4, 6
TIMEOUT_S = 5
EVERY_S = 2
RETRY_S = 30
BATCH = 200
MAX_BYTES = 2048
PROTOCOLS = ("udp", "tcp", "tls")
HOST_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,253}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
WARNING_ACTIONS = ("login_failed", "ip_refused", "lockout", "backup_failed", "pre_upgrade_backup_failed")


def load(raw: str | None) -> dict[str, Any] | None:
    """The stored setting -> {host, port, proto}, or None = off."""
    try:
        found = json.loads(raw or "")
        if HOST_RE.match(found["host"]) and found["proto"] in PROTOCOLS and 0 < int(found["port"]) < 65536:
            return {"host": found["host"], "port": int(found["port"]), "proto": found["proto"]}
    except (ValueError, KeyError, TypeError):
        pass
    return None


def message(when: float, severity: int, msgid: str, text: str) -> bytes:
    stamp = datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    host = socket.gethostname()[:255] or "-"
    line = f"<{FACILITY * 8 + severity}>1 {stamp} {host} {APP} {os.getpid()} {msgid} - {_CONTROL.sub(' ', text)}"
    return line.encode("utf-8", "replace")[:MAX_BYTES]


def send(target: dict[str, Any], messages: list[bytes]) -> None:
    """Blocking. Raises OSError (ssl errors are OSErrors) if it cannot be delivered."""
    host, port, proto = target["host"], target["port"], target["proto"]
    if proto == "udp":
        family, kind, number, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
        with socket.socket(family, kind, number) as s:
            s.settimeout(TIMEOUT_S)
            for m in messages:
                s.sendto(m, address)
        return
    raw = socket.create_connection((host, port), timeout=TIMEOUT_S)
    try:
        if proto == "tls":                   # certificate and name are checked (system trust store)
            context = ssl.create_default_context()
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            raw = context.wrap_socket(raw, server_hostname=host)
        raw.sendall(b"".join(str(len(m)).encode() + b" " + m for m in messages))
    finally:
        raw.close()


def journal_message(row: dict[str, Any]) -> bytes:
    text = f"{row['action']} user={row['admin']} source={row['source']}"
    if row["target"]:
        text += f" target={row['target']}"
    if row["detail"]:
        text += f" {row['detail']}"
    return message(row["ts"], WARNING if row["action"] in WARNING_ACTIONS else INFO, "journal", text)


class Forwarder(logging.Handler):
    def __init__(self, store):
        super().__init__(logging.WARNING)
        self.store = store
        self.target = None if winport.portable else load(store.settings_get().get("syslog"))
        self.state: dict[str, Any] = {"error": None, "sent_at": None}
        self._lines: deque[bytes] = deque(maxlen=1000)
        self._wake = threading.Event()
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="syslog", daemon=True)

    def emit(self, record: logging.LogRecord) -> None:
        if not self.target or record.name == log.name:      # our own trouble must not feed itself
            return
        try:
            level = ERROR if record.levelno >= logging.ERROR else WARNING
            self._lines.append(message(record.created, level, "app", f"{record.name}: {record.getMessage()}"))
        except Exception:
            self.handleError(record)

    def configure(self, target: dict[str, Any] | None) -> None:
        """Blocking. Switched on: from now on, the old journal is not sent."""
        if target and not self.target:
            self.store.settings_set({"syslog_cursor": str(self.store.journal_last_id())})
        self.store.settings_set({"syslog": json.dumps(target) if target else ""})
        self._lines.clear()
        self.state = {"error": None, "sent_at": None}
        self.target = target
        self._wake.set()

    def flush_once(self) -> None:
        """Blocking: what is waiting, one batch of each kind."""
        target = self.target
        if not target:
            return
        cursor = int(self.store.settings_get().get("syslog_cursor") or 0)
        rows = self.store.journal_after(cursor, BATCH)
        lines = [self._lines.popleft() for _ in range(min(len(self._lines), BATCH))]
        if not rows and not lines:
            return
        try:
            send(target, [journal_message(r) for r in rows] + lines)
        except OSError as exc:
            self._lines.extendleft(reversed(lines))
            if not self.state["error"]:
                log.warning("cannot send to syslog server %s:%d (%s): %s", target["host"], target["port"], target["proto"], exc)
            self.state["error"] = str(exc)[:200]
            raise
        if rows:
            self.store.settings_set({"syslog_cursor": str(rows[-1]["id"])})
        self.state = {"error": None, "sent_at": time.time()}

    def _run(self) -> None:
        while not self._stop:
            wait = EVERY_S
            try:
                self.flush_once()
            except OSError:
                wait = RETRY_S
            except Exception:
                log.warning("syslog export failed", exc_info=True)
                wait = RETRY_S
            self._wake.wait(wait)
            self._wake.clear()

    def start(self) -> None:
        logging.getLogger().addHandler(self)
        self._thread.start()

    def stop(self) -> None:
        logging.getLogger().removeHandler(self)
        self._stop = True
        self._wake.set()
        self._thread.join(TIMEOUT_S + 1)
