"""The one look of every mail: the logo, heading and subtitle of the login page over the message, as
plain text and HTML. No pictures and nothing from outside, so it shows the same everywhere.
Everything that goes into the HTML is escaped; only addresses this program wrote become links."""
from __future__ import annotations

import html
import re
import time
from typing import Any, Sequence

BAR, ACCENT, INK, MUTED, LINE, PAGE = "#172033", "#6d4bd8", "#1f2328", "#6a737d", "#e1e4e8", "#eef0f3"
LOGO = ("#7c5cff", "#2a9d8f", "#e9c46a", "#e76f51")
HEADING, SUBTITLE = "AV Switch Management System", "Read-only VLAN and port overview"

TEXTS = {
    "en": {"open": "Open in the app", "auto": "Automatic mail, do not reply", "From": "From", "About": "About", "Sent": "Sent",
           "Switch": "Switch", "Site": "Site", "Time": "Time", "Given": "Given",
           "request": "Request #{}", "report": "Report #{}", "messages": "{} new messages", "more": "and {} more",
           "announce": "Announcement", "offline": "Switch stopped answering", "online": "Switch answers again",
           "restart": "Switch restarted", "hardware": "Hardware problem", "port": "Port", "baseline": "Differs from the baseline", "discovered": "New switch found",
           "server": "This server", "test": "A test: this is where your alerts arrive.",
           "open_": "Waiting", "accepted": "Accepted, being worked on", "approved": "Approved", "denied": "Denied",
           "done": "Done", "sent": "Sent to the project",
           "site": "Access to a site", "vlan": "A VLAN", "ports": "Ports on a switch", "right": "A right on a site",
           "feature": "Vendors or Inventory", "otp": "Reset of the one-time password", "other": "Something else",
           "bug": "Bug", "featurereport": "Missing feature"},
    "de": {"open": "In der App öffnen", "auto": "Automatische Nachricht, bitte nicht antworten", "From": "Von", "About": "Betrifft",
           "Sent": "Gesendet", "Switch": "Switch", "Site": "Standort", "Time": "Zeit", "Given": "Erteilt",
           "request": "Anfrage #{}", "report": "Meldung #{}", "messages": "{} neue Nachrichten", "more": "und {} weitere",
           "announce": "Mitteilung", "offline": "Switch antwortet nicht mehr", "online": "Switch antwortet wieder",
           "restart": "Switch wurde neu gestartet", "hardware": "Hardwareproblem", "port": "Port", "baseline": "Weicht von der Vorgabe ab",
           "discovered": "Neuer Switch gefunden", "server": "Dieser Server",
           "test": "Ein Test: hier kommen Ihre Meldungen an.",
           "open_": "Wartet", "accepted": "Angenommen, in Arbeit", "approved": "Genehmigt", "denied": "Abgelehnt",
           "done": "Erledigt", "sent": "An das Projekt gesendet",
           "site": "Zugang zu einem Standort", "vlan": "Ein VLAN", "ports": "Ports an einem Switch",
           "right": "Ein Recht an einem Standort", "feature": "Hersteller oder Inventar",
           "otp": "Einmalpasswort zurücksetzen", "other": "Etwas anderes",
           "bug": "Fehler", "featurereport": "Fehlende Funktion"},
}


class Text(str):
    """The plain text of a mail that brings its HTML form along (mail.send)."""
    html: str = ""
    thread: str = ""        # mails with the same value belong together


def word(lang: str, key: str, *values: Any) -> str:
    return TEXTS.get(lang, TEXTS["en"]).get(key, TEXTS["en"].get(key, key)).format(*values)


def when(at: float) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(at))


def subject(text: str) -> str:
    return " ".join(f"[AV Switch] {text}".split())[:200]


def _esc(text: str) -> str:
    return html.escape(text).replace("\n", "<br>")


def _linked(text: str) -> str:
    return re.sub(r"(https://[^\s<]+)", rf'<a href="\1" style="color:{ACCENT}">\1</a>', _esc(text))


def letter(brand: Sequence[str], lang: str, blocks: Sequence[dict[str, Any]], link: str = "", thread: str = "") -> Text:
    """blocks: {"title", "facts": [(label, value)], "thread": [(who, at, text, more)], "quote", "text"},
    each part optional. "text" is this program's own wording (its links work), the rest is as written."""
    heading, subtitle = brand
    plain: list[str] = []
    body: list[str] = []
    for block in blocks:
        if title := block.get("title"):
            plain.append(title.upper())
            body.append(f'<p style="margin:0 0 10px;font-size:16px;font-weight:bold">{_esc(title)}</p>')
        if facts := [(k, v) for k, v in block.get("facts", ()) if v]:
            plain += [f"{k}: {v}" for k, v in facts]
            rows = "".join(f'<tr><td style="padding:1px 16px 1px 0;color:{MUTED}">{_esc(k)}</td><td>{_esc(v)}</td></tr>'
                           for k, v in facts)
            body.append(f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 0 12px">{rows}</table>')
        for depth, (who, at, said, more) in enumerate(block.get("thread", ())):
            pad = "    " * depth
            plain += ["", f"{pad}{who} · {when(at)}", *(f"{pad}> {line}" for line in said.split("\n")),
                      *([f"{pad}{more}"] if more else [])]
            body.append(f'<div style="margin:0 0 12px {24 * depth}px"><div style="color:{MUTED};font-size:12px">'
                        f'{_esc(who)} · {when(at)}</div><div style="border-left:3px solid {ACCENT};padding:2px 0 2px 10px">'
                        f'{_esc(said) or "&nbsp;"}</div>' + (f'<div style="padding:2px 0 0 13px">{_esc(more)}</div>' if more else "")
                        + "</div>")
        if quote := block.get("quote"):
            plain += ["", *(f"> {line}" for line in quote.split("\n"))]
            body.append(f'<div style="margin:0 0 12px;border-left:3px solid {ACCENT};padding:2px 0 2px 10px">{_esc(quote)}</div>')
        if said := block.get("text"):
            plain.append(said)
            body.append(f'<p style="margin:0 0 12px">{_linked(said)}</p>')
        plain.append("")
    button = ""
    if link:
        plain.append(f"{word(lang, 'open')}: {link}")
        button = (f'<p style="margin:16px 0 0"><a href="{html.escape(link)}" style="display:inline-block;background:{ACCENT};'
                  f'color:#ffffff;text-decoration:none;padding:9px 18px;border-radius:6px">{_esc(word(lang, "open"))}</a></p>')
    plain += ["", "-- ", f"{heading} · {word(lang, 'auto')}"]
    logo = "".join(f'<td width="7" height="18" bgcolor="{c}" style="font-size:0;line-height:0">&nbsp;</td>' for c in LOGO)
    result = Text("\n".join(plain).strip() + "\n")
    result.thread = thread
    result.html = (
        f'<!doctype html><html lang="{lang}"><body style="margin:0;padding:16px;background:{PAGE};color:{INK};'
        f'font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.45">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;margin:0 auto">'
        f'<tr><td bgcolor="{BAR}" style="padding:14px 20px;color:#ffffff;border-radius:8px 8px 0 0">'
        f'<table role="presentation" cellpadding="0" cellspacing="0"><tr><td style="padding-right:12px">'
        f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>{logo}</tr></table></td>'
        f'<td style="color:#ffffff"><b style="font-size:16px">{_esc(heading)}</b><br>'
        f'<span style="font-size:12px;color:#c3c9d5">{_esc(subtitle)}</span></td></tr></table></td></tr>'
        f'<tr><td bgcolor="#ffffff" style="padding:20px">{"".join(body)}{button}</td></tr>'
        f'<tr><td bgcolor="#ffffff" style="padding:10px 20px;border-top:1px solid {LINE};color:{MUTED};font-size:12px;'
        f'border-radius:0 0 8px 8px">{_esc(heading)} · {_esc(word(lang, "auto"))}</td></tr></table></body></html>')
    return result
