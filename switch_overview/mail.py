"""Sending mail, for password resets: by SMTP, or through Microsoft 365 (Graph API with the
app's own sign-in; password SMTP is being switched off there). The settings are made by an
administrator in the web UI. Mail only leaves over verified TLS.
"""
from __future__ import annotations

import json
import re
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

TIMEOUT_S = 15
FIELDS = {"method": "off", "base_url": "", "sender": "", "smtp_host": "", "smtp_port": 587,
          "smtp_security": "starttls", "smtp_user": "", "smtp_password": "", "tenant": "",
          "client_id": "", "client_secret": ""}
SECRETS = ("smtp_password", "client_secret")
# a stored secret is only kept while it still goes to the same place
SECRET_TIED_TO = {"smtp_password": ("smtp_host", "smtp_port", "smtp_security", "smtp_user"),
                  "client_secret": ("tenant", "client_id")}
_ADDRESS = re.compile(r"^[^@\s,;:<>()\[\]\\\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252}[A-Za-z0-9])?$|^[0-9a-fA-F:]+$")


class MailError(Exception):
    """With a text for the administrator; never contains a secret."""


def valid_address(address: str) -> bool:
    return len(address) <= 254 and address.isprintable() and bool(_ADDRESS.match(address))


def load(stored: str | None) -> dict[str, Any]:
    try:
        values = json.loads(stored) if stored else {}
    except ValueError:
        values = {}
    return {**FIELDS, **{k: v for k, v in values.items() if k in FIELDS}}


def check(new: dict[str, Any], old: dict[str, Any]) -> dict[str, Any]:
    """The settings to store, or ValueError with a text for the administrator.
    Only the fields of the chosen method are kept."""
    method = new["method"]
    if method == "off":
        return dict(FIELDS)
    new = {k: (v.strip() if isinstance(v, str) and k not in SECRETS else v) for k, v in new.items()}
    url = urllib.parse.urlsplit(new["base_url"])
    try:
        url.port
    except ValueError:
        raise ValueError("the base URL has a wrong port") from None
    if (url.scheme != "https" or not url.hostname or url.path not in ("", "/") or url.query or url.fragment
            or url.username or not url.netloc.isprintable() or " " in url.netloc):
        raise ValueError("base URL: https://name of this app (or of the reverse proxy), without a path")
    if not valid_address(new["sender"]):
        raise ValueError("the sender is not a mail address")
    used = ("smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_password") if method == "smtp" \
        else ("tenant", "client_id", "client_secret")
    result = {**FIELDS, "method": method, "base_url": f"https://{url.netloc}", "sender": new["sender"],
              **{k: new[k] for k in used}}
    secret = "smtp_password" if method == "smtp" else "client_secret"
    if not result[secret] and old.get("method") == method \
            and all(old[k] == result[k] for k in SECRET_TIED_TO[secret]):
        result[secret] = old[secret]
    if method == "smtp":
        if not _HOST.match(result["smtp_host"]):
            raise ValueError("SMTP server: a host name or IP address")
        if not 0 < result["smtp_port"] < 65536:
            raise ValueError("SMTP port: 1 to 65535")
        if result["smtp_user"] and not result["smtp_password"]:
            raise ValueError("enter the SMTP password (again, if server or user changed)")
        if not result["smtp_user"]:
            result["smtp_password"] = ""
    else:
        if not _HOST.match(result["tenant"]) or ":" in result["tenant"]:
            raise ValueError("tenant: the directory (tenant) ID")
        if not result["client_id"] or not result["client_secret"]:
            raise ValueError("enter application ID and secret (again, if tenant or application changed)")
    return result


def send(settings: dict[str, Any], to: str, subject: str, text: str) -> None:
    """Blocking; call in a worker thread."""
    if settings["method"] == "smtp":
        _smtp(settings, to, subject, text)
    elif settings["method"] == "m365":
        _graph(settings, to, subject, text)
    else:
        raise MailError("mail is not set up")


def _smtp(s: dict[str, Any], to: str, subject: str, text: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = s["sender"], to, subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=s["sender"].rsplit("@", 1)[1])
    message.set_content(str(text))
    if html := getattr(text, "html", ""):
        message.add_alternative(html, subtype="html")
    if thread := getattr(text, "thread", ""):              # one request: the mail program keeps them together
        ref = f"<av-switch-{thread}@{s['sender'].rsplit('@', 1)[1]}>"
        message["References"] = message["In-Reply-To"] = ref
    context = ssl.create_default_context()
    try:
        if s["smtp_security"] == "tls":
            server = smtplib.SMTP_SSL(s["smtp_host"], s["smtp_port"], timeout=TIMEOUT_S, context=context)
        else:
            server = smtplib.SMTP(s["smtp_host"], s["smtp_port"], timeout=TIMEOUT_S)
        with server:
            if s["smtp_security"] != "tls":
                server.starttls(context=context)         # fails rather than sending unencrypted
            if s["smtp_user"]:
                server.login(s["smtp_user"], s["smtp_password"])
            server.send_message(message)
    except (OSError, smtplib.SMTPException, UnicodeError) as exc:     # ssl errors are OSError
        raise MailError(f"SMTP: {str(exc)[:200]}") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):          # secrets go to one address only
        return None


def _post(url: str, data: bytes, headers: dict[str, str]) -> bytes:
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_S) as reply:
            return reply.read(1_000_000)
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(exc.read(10_000)).get("error", "")
            error = error.get("code", "") if isinstance(error, dict) else error
        except (ValueError, AttributeError):
            error = ""
        raise MailError(f"Microsoft answered {exc.code} {str(error)[:100]}".strip()) from None
    except OSError as exc:
        raise MailError(f"cannot reach Microsoft: {str(exc)[:200]}") from None


def _graph(s: dict[str, Any], to: str, subject: str, text: str, post=None) -> None:
    post = post or _post
    form = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": s["client_id"],
                                   "client_secret": s["client_secret"],
                                   "scope": "https://graph.microsoft.com/.default"}).encode()
    reply = post(f"https://login.microsoftonline.com/{s['tenant']}/oauth2/v2.0/token", form,
                 {"Content-Type": "application/x-www-form-urlencoded"})
    try:
        token = json.loads(reply)["access_token"]
    except (ValueError, KeyError, TypeError):
        raise MailError("Microsoft sent no access token") from None
    body = {"message": {"subject": subject, "body": {"contentType": "HTML", "content": text.html} if getattr(text, "html", "")
                        else {"contentType": "Text", "content": text},
                        "toRecipients": [{"emailAddress": {"address": to}}]},
            "saveToSentItems": False}
    post(f"https://graph.microsoft.com/v1.0/users/{urllib.parse.quote(s['sender'], safe='@')}/sendMail",
         json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
