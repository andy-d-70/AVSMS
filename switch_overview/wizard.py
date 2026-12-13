"""The setup check for administrators: what a new installation should look at, with the current
state of each. It opens by itself once, at the very first installation; later from the menu."""
from __future__ import annotations

import asyncio
import logging
import socket
import subprocess
import time
from typing import Any

from fastapi import Depends, FastAPI

from . import backup, mail, routing, status

log = logging.getLogger("switch_overview.wizard")

NAME = "setup"                  # settings table: "pending" until the check was opened once
PROBE = "api.github.com"        # only asked when an administrator opens the check


def first_start(store) -> None:
    """At every start, decides once: a new installation shows the check, an updated one not."""
    if NAME not in store.settings_get():
        used = bool(store.journal_get(1)) or bool(store.polled())
        store.settings_set({NAME: "done" if used else "pending"})


def internet() -> str:
    try:
        with socket.create_connection((PROBE, 443), timeout=3):
            return "ok"
    except OSError:
        return "info"


def names() -> str:
    try:
        socket.getaddrinfo(PROBE, 443)
        return "ok"
    except OSError:
        return "warn"


def clock() -> str:
    try:
        out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "info"
    return {"yes": "ok", "no": "warn"}.get(out, "info")


def register(app: FastAPI, state: dict[str, Any], cfg, web, admin, same_origin) -> None:
    def checks(user: dict[str, Any], otp: dict[str, Any]) -> list[dict[str, str]]:
        """Blocking. -> [{name, state ok|warn|info, detail}]"""
        store = state["store"]
        values = store.settings_get()
        out = []

        def add(name: str, result: str, detail: str = "") -> None:
            out.append({"name": name, "state": result, "detail": detail})

        add("dns", "ok" if cfg.demo else names())
        add("internet", "ok" if cfg.demo else internet())
        add("time", "ok" if cfg.demo else clock())
        expires = status.certificate(cfg, web)["expires"]
        if expires is not None:
            add("certificate", "ok" if expires - time.time() > status.CERT_DAYS * 86400 else "warn",
                time.strftime("%Y-%m-%d", time.localtime(expires)))
        add("allowlist", "ok" if web.allowed_clients else "info")
        factory = 0 if cfg.demo else sum(1 for s in cfg.all_switches() if s.snmp.default_community)
        add("community", "warn" if factory else "ok", str(factory) if factory else "")
        add("switches", "ok" if cfg.all_switches() else "warn", str(len(cfg.all_switches())))
        if state["auth"].cfg.otp == "off":
            add("otp", "warn")
        elif otp.get("mode") != "provider":
            add("otp", "ok" if otp.get("enrolled") else "warn")
        try:
            bcfg = backup.parse(cfg.backup)
            if bcfg.schedule.lower() == "off" or not bcfg.destinations:
                add("backup", "warn", "off")
            else:
                backup.read_password(bcfg.password_file)
                last = backup.read_status(cfg)
                add("backup", "warn" if last and not last.get("ok") else "ok",
                    "failed" if last and not last.get("ok") else "")
        except backup.BackupError:
            add("backup", "warn", "password")
        except ValueError:
            add("backup", "warn", "off")
        add("mail", "ok" if mail.load(values.get("mail"))["method"] != "off" else "info")
        add("routing", "ok" if routing.load(values)["rows"] else "info")
        return out

    @app.get("/api/setup")
    async def shown(user=Depends(admin)):
        otp = await state["auth"].otp_status(user["source"], user["username"])
        return {"checks": await asyncio.to_thread(checks, user, otp)}

    @app.post("/api/setup/done", dependencies=[Depends(same_origin)])
    async def done(user=Depends(admin)):
        await asyncio.to_thread(state["store"].settings_set, {NAME: "done"})
        return {"ok": True}
