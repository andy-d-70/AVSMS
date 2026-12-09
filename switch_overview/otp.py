"""One-time passwords (TOTP, RFC 6238): the codes of any authenticator app (Microsoft Authenticator, Google Authenticator,
Aegis, 1Password ...). Pure functions plus the key that protects the stored secrets; the login steps are in auth.py.

A code is six digits, valid for 30 seconds; the step before and after count too (clocks differ). A step that was
used once is never accepted again. Secrets are stored encrypted (Fernet) with a key file next to the database;
backup codes are stored as hashes and work once.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
import segno

STEP_S = 30
DIGITS = 6
WINDOW = 1
BACKUP_COUNT = 8
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"          # no look-alikes (i l o 0 1)


def new_secret() -> str:
    """20 random bytes as base32 text (what authenticator apps take as the key)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return f"{number:0{DIGITS}d}"


def code_now(secret: str, now: float | None = None) -> str:
    return _code(secret, int((time.time() if now is None else now) // STEP_S))


def normalize(code: str) -> str:
    return "".join(ch for ch in code if not ch.isspace() and ch != "-").lower()


def is_totp(code: str) -> bool:
    return len(code) == DIGITS and code.isdigit()


def verify(secret: str, code: str, last_step: int = 0, now: float | None = None) -> int | None:
    """The step number the code belongs to, or None. A step not after `last_step` is refused (a code works once)."""
    code = normalize(code)
    if not is_totp(code):
        return None
    current = int((time.time() if now is None else now) // STEP_S)
    found = None
    for step in range(current - WINDOW, current + WINDOW + 1):      # all steps are compared: no early exit
        if hmac.compare_digest(_code(secret, step), code) and step > last_step:
            found = step
    return found


def uri(issuer: str, account: str, secret: str) -> str:
    label = quote(f"{issuer}:{account}", safe="")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}&algorithm=SHA1&digits={DIGITS}&period={STEP_S}"


def qr(text: str) -> str:
    """The QR code as an image address (SVG), for an <img> on the page."""
    return segno.make(text, error="m").svg_data_uri(scale=5, border=2)


def backup_codes() -> list[str]:
    return [f"{(c := ''.join(secrets.choice(ALPHABET) for _ in range(10)))[:5]}-{c[5:]}" for _ in range(BACKUP_COUNT)]


class Vault:
    """Encrypts the stored secrets. The key lives in a file (0600) next to the database; without a path it lasts
    until the program stops (tests, in-memory database)."""

    def __init__(self, path: str | None):
        if path and os.path.exists(path):
            with open(path, "rb") as handle:
                key = handle.read().strip()
        else:
            key = Fernet.generate_key()
            if path:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(key)
        self._fernet = Fernet(key)
        self._mac_key = hashlib.sha256(b"backup codes" + key).digest()

    def mac(self, code: str) -> str:
        """Keyed hash of a backup code: a copy of the database alone does not allow guessing them offline."""
        return hmac.new(self._mac_key, normalize(code).encode(), hashlib.sha256).hexdigest()

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str | None:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except (InvalidToken, ValueError):
            return None
