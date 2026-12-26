"""The Status page (administrators): how the server and the polling are doing.

Everything is read locally and stays in the app's database; nothing is sent anywhere.
A sample is stored every few minutes and kept for a week. In demo mode the figures are
made up, so the published demo carries nothing about the machine that built it.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import platform
import shutil
import time
from collections import deque
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from . import __version__, intercom, journal, routing, winport
from .config import AppCfg

log = logging.getLogger("switch_overview.status")

SAMPLE_S = 300
KEEP_S = 7 * 86400
FIRST_S = 30                # first sample after a start: the first polls are done by then
DAY_S = 86400
DISK_LOW = 10               # percent free
MEMORY_LOW = 10             # percent available
POLL_BUSY = 60              # percent of the poll interval one round needs: warned early, there is time to act
CERT_DAYS = 30


class Recent(logging.Handler):
    """Errors of the last day, in memory, for the Status page."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.items: deque[tuple[float, str, str]] = deque(maxlen=200)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.items.append((record.created, record.name, record.getMessage()[:300]))
        except Exception:           # logging must never fail
            self.handleError(record)

    def last_day(self) -> list[dict[str, Any]]:
        since = time.time() - DAY_S
        return [{"when": w, "source": n, "text": t} for w, n, t in list(self.items) if w >= since]


# --- the machine ------------------------------------------------------------
OF_SWITCHES = "community:"        # warnings with such a key are about switches, not about this server

def _proc(path: str, *keys: str) -> dict[str, int]:
    """Numbers of "Key:  123 kB" lines."""
    found: dict[str, int] = {}
    try:
        with open(path, encoding="ascii") as f:
            for line in f:
                key, _, rest = line.partition(":")
                if key in keys:
                    found[key] = int(rest.split()[0])
    except (OSError, ValueError, IndexError):
        pass
    return found


_own: dict[str, Any] = {"at": 0.0, "bytes": None}


def own_disk(database: str, now: float | None = None) -> int:
    """Bytes on disk of this software: the program folder (virtual environment included) and the data
    folder. Counted at most once an hour; links are not followed."""
    now = time.monotonic() if now is None else now
    if _own["bytes"] is not None and now - _own["at"] < 3600:
        return _own["bytes"]
    program = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = os.path.dirname(os.path.abspath(database))
    roots = [program] + ([] if data == program or data.startswith(program + os.sep) else [data])
    total = 0
    for root in roots:
        for folder, _dirs, files in os.walk(root):
            for name in files:
                try:
                    info = os.lstat(os.path.join(folder, name))
                except OSError:
                    continue
                blocks = getattr(info, "st_blocks", None)        # not on Windows: the file's size
                total += info.st_size if blocks is None else blocks * 512
    _own.update(at=now, bytes=total)
    return total


def host(database: str) -> dict[str, Any]:
    cpus = os.cpu_count() or 1
    memory = _proc("/proc/meminfo", "MemTotal", "MemAvailable")
    total, free = memory.get("MemTotal"), memory.get("MemAvailable")
    app = _proc("/proc/self/status", "VmRSS").get("VmRSS")
    try:
        disk = shutil.disk_usage(os.path.dirname(os.path.abspath(database)))
    except OSError:
        disk = None
    try:
        with open("/proc/uptime", encoding="ascii") as f:
            uptime = float(f.read().split()[0])
    except (OSError, ValueError):
        uptime = None
    try:
        system = platform.freedesktop_os_release().get("PRETTY_NAME", platform.system())
    except OSError:
        system = platform.system()
    if winport.WINDOWS:                  # no load average there
        load, percent = [], winport.cpu_percent()
        total_b, free_b = winport.memory()
        total, free = (total_b // 1024, free_b // 1024) if total_b else (None, None)
    else:
        load = os.getloadavg()
        percent = round(100 * load[1] / cpus, 1)
    return {"app_disk": own_disk(database), "system": system, "python": platform.python_version(), "cpus": cpus,
            "load": [round(v, 2) for v in load], "cpu": percent,
            "memory_total": total * 1024 if total else None,
            "memory_free": free * 1024 if free is not None else None,
            "memory": round(100 * (1 - free / total), 1) if total and free is not None else None,
            "app_memory": app * 1024 if app else None,
            "disk_total": disk.total if disk else None, "disk_free": disk.free if disk else None,
            "disk": round(100 * disk.free / disk.total, 1) if disk and disk.total else None,
            "uptime": uptime}


def demo_host() -> dict[str, Any]:
    gib = 1 << 30
    return {"app_disk": 310_000_000, "system": "Debian GNU/Linux 13 (demo)", "python": "3.13", "cpus": 1, "load": [0.2, 0.16, 0.14],
            "cpu": 16.0, "memory_total": gib, "memory_free": int(0.58 * gib), "memory": 42.0,
            "app_memory": 90 << 20, "disk_total": 20 * gib, "disk_free": 15 * gib, "disk": 75.0,
            "uptime": 12 * DAY_S}


def demo_history(now: float) -> list[tuple]:
    rows = []
    for i in range(KEEP_S // SAMPLE_S):
        when = now - KEEP_S + (i + 1) * SAMPLE_S
        wave = (i * 7919 % 97) / 97
        day = 1 - abs((when % DAY_S) / DAY_S - 0.5) * 2
        rows.append((when, round(8 + 10 * day + 6 * wave, 1), round(40 + 3 * day + wave, 1),
                     round(6 + 2 * wave, 1)))
    return rows


def database_size(path: str) -> int:
    return sum(os.path.getsize(path + suffix) for suffix in ("", "-wal") if os.path.exists(path + suffix))


def bytes_written(path: str = "/proc/self/io") -> int | None:
    """What this process has caused to be written to disk since it started (the kernel counts it; reading is free)."""
    try:
        with open(path) as f:
            return next((int(line.split()[1]) for line in f if line.startswith("write_bytes:")), None)
    except (OSError, ValueError, IndexError):
        return None


def log_size() -> int | None:
    """The log file and its rotated copies."""
    for handler in logging.getLogger().handlers:
        name = getattr(handler, "baseFilename", None)
        if name:
            folder, base = os.path.split(name)
            try:
                return sum(e.stat().st_size for e in os.scandir(folder) if e.name.startswith(base))
            except OSError:
                return None
    return None


def certificate(cfg: AppCfg, web) -> dict[str, Any]:
    """-> {mode, expires}; expires is None where the app has no certificate."""
    mode = web.tls.mode
    path = None
    if mode == "files":
        path = web.tls.cert_file
    elif mode == "self-signed":
        path = os.path.join(web.tls.dir or os.path.join(os.path.dirname(os.path.abspath(cfg.database)), "tls"),
                            "cert.pem")
    expires = None
    if path:
        try:
            from cryptography import x509
            with open(path, "rb") as f:
                expires = x509.load_pem_x509_certificate(f.read()).not_valid_after_utc.timestamp()
        except (OSError, ValueError):
            pass
    return {"mode": mode, "expires": expires}


# --- polling ----------------------------------------------------------------
def round_seconds(seconds: list[float], parallel: int) -> float | None:
    """About how long one round over all switches takes."""
    return max(max(seconds), sum(seconds) / max(1, parallel)) if seconds else None


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, web, require_user) -> None:
    started = time.time()
    errors = Recent()
    task: list[asyncio.Task] = []

    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators see the server status")
        return user

    def active() -> list:
        return [s for s in cfg.all_switches() if s.id not in cfg.disabled]

    def figures() -> dict[str, Any]:
        """Blocking: what both the page and the warnings need."""
        took = state["store"].poll_times()
        shown = active()
        seconds = [took[s.id] for s in shown if took.get(s.id) is not None]
        needed = round_seconds(seconds, cfg.max_parallel_polls)
        return {"host": demo_host() if cfg.demo else host(cfg.database), "took": took, "switches": shown,
                "round": needed,
                "busy": round(100 * needed / cfg.poll_interval_s, 1) if needed is not None else None,
                "certificate": certificate(cfg, web)}

    def factory_of(switches: list) -> list[str]:
        return [] if cfg.demo else [s.id for s in switches if s.snmp.default_community]

    def warnings_of(found: dict[str, Any]) -> list[tuple[str, str]]:
        """-> (key, text). The key says what an acknowledgement covers: while it stays the same
        the warning stays quiet; a new switch or another failed backup gives a new key."""
        h, cert, out = found["host"], found["certificate"], []
        if h["disk"] is not None and h["disk"] < DISK_LOW:
            out.append(("disk", f"Disk almost full: {h['disk']:g} % free"))
        if h["memory"] is not None and 100 - h["memory"] < MEMORY_LOW:
            out.append(("memory", f"Little memory left: {100 - h['memory']:.0f} % available"))
        if found["busy"] is not None and found["busy"] > POLL_BUSY:
            out.append(("polling", f"Reading all switches takes {found['round']:.0f} s of the {cfg.poll_interval_s // 60} min between two rounds: raise \"Switches read at the same time\" or the interval in the settings"))
        if cert["expires"] is not None and cert["expires"] - time.time() < CERT_DAYS * DAY_S:
            days = int((cert["expires"] - time.time()) // DAY_S)
            out.append((f"cert:{int(cert['expires'])}:{days < 0}",
                        f"The certificate expires in {days} days" if days >= 0 else "The certificate has expired"))
        factory = [s for s in found["switches"] if s.id in factory_of(found["switches"])]
        default = [s.name for s in factory]
        if default:
            which = hashlib.sha256("\n".join(sorted(s.id for s in factory)).encode()).hexdigest()[:16]
            names = ", ".join(default[:5]) + (" …" if len(default) > 5 else "")
            out.append((f"{OF_SWITCHES}{which}", f"{len(default)} switches use the factory SNMP community (public/private): {names}"
                        if len(default) > 1 else f"1 switch uses the factory SNMP community (public/private): {names}"))
        out += backup_warnings()
        return out

    def backup_warnings() -> list[tuple[str, str]]:
        """Scheduled backups: the last one failed, or none for two days."""
        from . import backup
        try:
            bcfg = backup.parse(cfg.backup)
        except ValueError:
            return [("backup-config", "The backup settings in config.yaml are not valid")]
        if not bcfg.destinations or bcfg.schedule.lower() == "off":
            return []
        last = backup.read_status(cfg)
        if not last:
            return [("backup-none", "No scheduled backup has run yet")]
        if not last.get("ok"):
            return [(f"backup-failed:{int(last.get('at', 0))}", "The last backup failed (Security page)")]
        if time.time() - last.get("at", 0) > 2 * DAY_S:
            return [(f"backup-old:{int(last.get('at', 0))}", "No backup for more than two days")]
        return []

    def sample() -> None:
        found = figures()
        h = found["host"]
        state["store"].sample_add(time.time(), h["cpu"], h["memory"], found["busy"], KEEP_S)
        journal.prune(state["store"])
        intercom.prune(state["store"])
        if not cfg.demo:
            routing.note_server(state["store"], warnings_of(found), factory_of(found["switches"]))

    async def sampler() -> None:
        await asyncio.sleep(FIRST_S)
        while True:
            try:
                await asyncio.to_thread(sample)
            except Exception:       # a failed sample must not end the others
                log.exception("status sample failed")
            await asyncio.sleep(SAMPLE_S)

    async def start() -> None:
        logging.getLogger().addHandler(errors)
        task[:] = [asyncio.create_task(sampler())]

    async def stop() -> None:
        logging.getLogger().removeHandler(errors)
        for t in task:
            t.cancel()
        await asyncio.gather(*task, return_exceptions=True)

    def page() -> dict[str, Any]:
        found = figures()
        store, auth, now = state["store"], state["auth"], time.time()
        status = store.status_all()
        names = {site.id: site.title for site in cfg.sites}
        switches = [{"id": s.id, "name": s.name, "site": names.get(s.site_id, ""), "seconds": found["took"].get(s.id),
                     "last_poll": (status.get(s.id) or {}).get("last_poll"),
                     "error": (status.get(s.id) or {}).get("error")} for s in found["switches"]]
        switches.sort(key=lambda s: (s["error"] is None, -(s["seconds"] or 0), s["name"].casefold()))
        history = demo_history(now) if cfg.demo else store.samples(now - KEEP_S)
        warned = warnings_of(found)
        return {
            "warnings": [text for key, text in warned if not key.startswith(OF_SWITCHES)],
            "switch_warnings": [text for key, text in warned if key.startswith(OF_SWITCHES)],
            "polling": {"interval": cfg.poll_interval_s, "parallel": cfg.max_parallel_polls,
                        "round": found["round"], "busy": found["busy"], "switches": switches,
                        "disabled": len(cfg.disabled)},
            "host": found["host"],
            "app": {"version": __version__, "started": started, "database": database_size(cfg.database),
                    "log": log_size(), "errors": errors.last_day(),
                    "written": 6_000_000 if cfg.demo else bytes_written()},
            "access": {"sessions": store.session_count(now, auth.cfg.idle_minutes * 60),
                       "failed": auth.attempts("failed"), "blocked": auth.attempts("blocked"),
                       "certificate": found["certificate"]},
            "history": {"step": SAMPLE_S, "span": KEEP_S, "now": now, "rows": history},
        }

    @app.get("/api/status")
    async def status_page(user=Depends(administrator)):
        return await asyncio.to_thread(page)

    @app.get("/api/status/tables")
    async def poll_tables(user=Depends(administrator)):
        """What each SNMP table cost in the last poll of each switch (memory only; empty until a poll has run)."""
        from .snmp import TABLE_NAMES
        found = getattr(state.get("poller"), "table_times", {})
        names = {s.id for s in active()}
        sums: dict[str, list[int]] = {}               # table -> [switches, ms total, ms slowest, rows total]
        for sid, tables in list(found.items()):
            if sid not in names:
                continue
            for oid, (ms, rows) in tables.items():
                row = sums.setdefault(oid, [0, 0, 0, 0])
                row[0] += 1
                row[1] += ms
                row[2] = max(row[2], ms)
                row[3] += rows
        total = sum(r[1] for r in sums.values()) or 1
        rows = sorted(({"table": TABLE_NAMES.get(oid, oid), "switches": r[0], "ms_avg": round(r[1] / r[0]), "ms_max": r[2],
                        "rows_avg": round(r[3] / r[0]), "share": round(100 * r[1] / total, 1)} for oid, r in sums.items()),
                      key=lambda x: -x["share"])
        return {"switches": len([1 for sid in found if sid in names]), "rows": rows}

    state["status_start"], state["status_stop"] = start, stop
    state["status_warnings"] = lambda: warnings_of(figures())
    state["factory_switches"] = lambda: factory_of(active())
