"""Front-panel layout of NETGEAR M4250 / M4350 (guessed from the name) and M4300 models.

NETGEAR AV model names encode the port layout, in front-panel order, e.g.
  M4250-26G4F-PoE+  -> 26 x 1G copper, then 4 x SFP
  M4250-40G8F-PoE+  -> 40 x 1G copper, then 8 x SFP
  M4350-24X4V       -> 24 x 10G copper, then 4 x 25G SFP28
  M4350-44M4X4V     -> 44 x multi-gig copper, 4 x 10G copper, 4 x SFP28
  M4350-16V4C       -> 16 x SFP28, 4 x QSFP28

Letters (interpretation, unverified - override per switch with `fiber_ports`):
  G = 1G copper, M = multi-gig copper, X = 10G copper,
  F = 1G SFP, XF = 10G SFP+, V = 25G SFP28, C = 100G QSFP28

M4300 names do not encode the layout this way, so only listed models are marked; others
are drawn as copper (override with `fiber_ports`). "combo" = one port with a copper and
an SFP+ socket, of which one is in use.
"""
from __future__ import annotations

import re

COPPER = {"G", "M", "X"}
FIBER = {"F", "XF", "V", "C"}
_MODEL_RE = re.compile(r"\b(M4(?:250|300|350)-[0-9A-Z]+(?:-[A-Za-z0-9+]+)?)")
# M4300-48X: ports 45-48 are combo ports (45T-48T / 45F-48F in NETGEAR's installation guide)
KNOWN = {"M4300-48X": ["copper"] * 44 + ["combo"] * 4}
_TOKEN_RE = re.compile(r"(\d+)(XF|G|M|X|F|V|C)")


def is_switch(model: str | None, descr: str | None) -> bool:
    """Whether a device that answered SNMP is a switch: a supported model, or its own
    description says so. Anything else (router, server, ...) is greyed out in the UI."""
    return bool(_MODEL_RE.search(f"{model or ''} {descr or ''}")
                or re.search(r"\bswitch(es|ing)?\b", descr or "", re.I))


def has_av_api(model: str | None, descr: str | None) -> bool:
    """A NETGEAR AV Line model, whose web interface the API user signs in to."""
    return bool(_MODEL_RE.search(f"{model or ''} {descr or ''}"))


def is_router(model: str | None, descr: str | None) -> bool:
    """A MikroTik device running RouterOS, or a pfSense firewall: polled through its interface table."""
    return bool(re.search(r"\b(RouterOS|MikroTik|pfSense)\b", f"{model or ''} {descr or ''}", re.I))


def detect_model(*texts: str | None) -> str | None:
    for t in texts:
        if not t:
            continue
        m = _MODEL_RE.search(t)
        if m:
            return m.group(1)
    for t in texts:
        if t and t.strip():
            return t.strip().split()[0]
    return None


def port_media(model: str | None) -> list[str]:
    """Returns the media type per front-panel port (index 0 = port 1)."""
    if not model:
        return []
    if model in KNOWN:
        return list(KNOWN[model])
    m = re.match(r"M4[23]50-([0-9A-Z]+)", model)
    if not m:
        return []
    media: list[str] = []
    for count, kind in _TOKEN_RE.findall(m.group(1)):
        media.extend(["fiber" if kind in FIBER else "copper"] * int(count))
    return media
