"""Tests one set of SNMP settings against one switch: can it be read, and can it be written (administrators).

The write test sets sysLocation to the value it just read, so nothing changes on the switch. The result is a list of
steps, each ok or not, with a reason in plain words. Never anything secret: not the community, not a key.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

from . import config, snmp

log = logging.getLogger(__name__)
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
REFUSED = ("noaccess", "authorizationerror", "notwritable", "readonly", "no access")


def reason(exc: BaseException) -> str:
    """What went wrong, short, without secrets (pysnmp's texts and snmp.explain's hint)."""
    return snmp.explain(exc)


async def _read(sw: config.SwitchCfg) -> tuple[str | None, bytes | None]:
    s = snmp.Session(sw)
    await s.open()
    got = await s.get([SYS_LOCATION])
    value = got.get(SYS_LOCATION)
    return None, value if isinstance(value, bytes) else b""


async def _write_same(sw: config.SwitchCfg, value: bytes) -> None:
    s = snmp.Session(sw)
    await s.open()
    err, status, _idx, _binds = await hl.set_cmd(
        snmp.engine(s.engine_key), s.auth, s.target, hl.ContextData(),
        hl.ObjectType(hl.ObjectIdentity(SYS_LOCATION), v2c.OctetString(value)))
    if err:
        raise ConnectionError(str(err))
    if status:
        raise PermissionError(status.prettyPrint())


async def run(sw: config.SwitchCfg, creds: config.SnmpCreds) -> list[dict[str, Any]]:
    """-> [{"step", "ok", "detail"}]. The write step only follows a read that worked."""
    probe = replace(sw, snmp=creds)
    steps: list[dict[str, Any]] = []
    try:
        _, value = await _read(probe)
    except (ConnectionError, OSError) as exc:
        return [{"step": "Read", "ok": False, "detail": reason(exc)}]
    steps.append({"step": "Read", "ok": True, "detail": f"SNMP {creds.version}, the switch answers"})
    try:
        await _write_same(probe, value or b"")
    except PermissionError as exc:
        low = str(exc).lower().replace(" ", "")
        refused = any(r.replace(" ", "") in low for r in REFUSED)
        steps.append({"step": "Write", "ok": False,
                      "detail": "no write access with these settings" if refused else f"the switch refused: {exc}"})
    except (ConnectionError, OSError) as exc:
        steps.append({"step": "Write", "ok": False, "detail": reason(exc)})
    else:
        steps.append({"step": "Write", "ok": True,
                      "detail": "the location was written back unchanged"})
    return steps
