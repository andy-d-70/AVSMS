"""Front-panel layout guesses for NETGEAR M4250 / M4350 models.

NETGEAR AV model names encode the port layout, in front-panel order, e.g.
  M4250-26G4F-PoE+  -> 26 x 1G copper, then 4 x SFP
  M4250-40G8F-PoE+  -> 40 x 1G copper, then 8 x SFP
  M4350-24X4V       -> 24 x 10G copper, then 4 x 25G SFP28
  M4350-44M4X4V     -> 44 x multi-gig copper, 4 x 10G copper, 4 x SFP28
  M4350-16V4C       -> 16 x SFP28, 4 x QSFP28

Letters (interpretation, unverified - override per switch with `fiber_ports`):
  G = 1G copper, M = multi-gig copper, X = 10G copper,
  F = 1G SFP, XF = 10G SFP+, V = 25G SFP28, C = 100G QSFP28
"""
from __future__ import annotations

import re

COPPER = {"G", "M", "X"}
FIBER = {"F", "XF", "V", "C"}
_MODEL_RE = re.compile(r"\b(M4[23]50-[0-9A-Z]+(?:-[A-Za-z0-9+]+)?)")
_TOKEN_RE = re.compile(r"(\d+)(XF|G|M|X|F|V|C)")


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
    m = re.match(r"M4[23]50-([0-9A-Z]+)", model)
    if not m:
        return []
    media: list[str] = []
    for count, kind in _TOKEN_RE.findall(m.group(1)):
        media.extend(["fiber" if kind in FIBER else "copper"] * int(count))
    return media
