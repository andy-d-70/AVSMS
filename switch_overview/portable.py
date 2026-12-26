"""Backups, export and import of the portable app (no systemd, no shares to mount, Windows paths).

The files are the same encrypted backups the Linux server makes (backup.py), so one of a server can be imported here.
Only the database and its key are taken from an import: this computer keeps its own config.yaml, password and login
rules. An import is checked at once and put in place at the next start, when nothing has the database open.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import backup, config, settings
from .store import Store

log = logging.getLogger("switch_overview.portable")

MIN_PASSWORD = 8                 # the file leaves the computer and holds every switch credential
KEEP, DAY_S = 7, 86400
PENDING = "import-pending"
# what stays behind of an import: logins of the other installation, and what would make this one send to its servers
FORGET = ("DELETE FROM sessions", "DELETE FROM users", "DELETE FROM user_otp", "DELETE FROM user_ips",
          "DELETE FROM settings WHERE key IN ('mail', 'routing', 'traps', 'syslog_receiver', 'syslog', 'syslog_cursor', "
          "'lockout_failures', 'lockout_minutes')")


def data_folder(cfg) -> Path:
    return Path(cfg.database).resolve().parent


def options(cfg) -> dict[str, Any]:
    try:
        found = json.loads((data_folder(cfg) / "portable-backup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    return {"folder": str(found.get("folder") or data_folder(cfg) / "backups"), "daily": found.get("daily") is True,
            "password": str(found.get("password") or "")}


def backups_in(folder: str) -> list[str]:
    try:
        return sorted((n for n in os.listdir(folder) if backup.NAME_RE.match(n)), reverse=True)
    except OSError:
        return []


def make(cfg, config_path: str, password: str, target: Path) -> str:
    """One checked backup in the directory 'target'. -> its name. Blocking."""
    name = backup.file_name(False)
    with tempfile.TemporaryDirectory(prefix=".backup-", dir=data_folder(cfg)) as work:
        out = os.path.join(work, name)
        backup.write_backup(out, backup.sources(cfg, config_path), password, work)
        backup.open_backup(out, password, None, work)
        backup.send(out, backup.Destination("local", str(target)), KEEP)
    return name


def backup_if_due(cfg, config_path: str, now: float | None = None) -> str | None:
    """The daily backup, while the app runs: when the newest one in the folder is a day old or there is none."""
    opt = options(cfg)
    if not opt["daily"] or not opt["password"]:
        return None
    newest = backups_in(opt["folder"])[:1]
    now = time.time() if now is None else now
    if newest and now - os.path.getmtime(os.path.join(opt["folder"], newest[0])) < DAY_S:
        return None
    try:
        name = make(cfg, config_path, opt["password"], Path(opt["folder"]))
    except (backup.BackupError, OSError, sqlite3.Error) as exc:
        log.error("daily backup: %s", exc)
        return None
    log.warning("daily backup %s made", name)
    return name


def adopt(folder: Path, auth: dict[str, Any] | None) -> None:
    """Fits an imported database (and its key, both in 'folder') to this computer."""
    database = str(folder / "data.db")
    ui = settings.stored(database)
    db = sqlite3.connect(database)
    try:
        for statement in FORGET:
            try:
                db.execute(statement)
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):
                    raise
        if ui is not None:
            ui.pop("backup", None)
            ui.pop("auth", None)
            if auth:
                ui["auth"] = auth
            db.execute("UPDATE config_store SET value=? WHERE name=?", (settings.seal(database, ui), settings.NAME))
        db.commit()
    finally:
        db.close()


def loads(cfg, staged: Path) -> None:
    """Whether the app will start on it: the database opens (and is brought up to date), the settings are valid here."""
    database = str(staged / "data.db")
    Store(database).close()
    ui = settings.stored(database)
    if ui is not None:
        config.parse(settings.merge(cfg.file_raw, ui))


def clean_up(data: Path) -> None:
    """At the start: what a broken-off export, import or backup left behind."""
    for pattern in (".export-*", ".import-*", ".upload-*", ".backup-*"):
        for left in data.glob(pattern):
            if left.is_dir():
                shutil.rmtree(left, ignore_errors=True)
            elif left.name != ".backup.lock":
                left.unlink(missing_ok=True)


def take_import(cfg, file: str, password: str) -> None:
    """Checks a backup and puts it aside for the next start. Blocking; BackupError or ConfigError if it is no good."""
    data = data_folder(cfg)
    if backup.costly(file):
        raise backup.BackupError("the backup file header is damaged")
    staged = Path(tempfile.mkdtemp(prefix=".import-", dir=data))
    try:
        backup.open_backup(file, password, str(staged))
        if not (staged / "otp.key").is_file():
            raise backup.BackupError("the backup has no key file, its passwords could not be read")
        for extra in ("config.yaml", "htpasswd"):
            (staged / extra).unlink(missing_ok=True)
        adopt(staged, (settings.stored(cfg.database) or {}).get("auth"))
        loads(cfg, staged)
        shutil.rmtree(data / PENDING, ignore_errors=True)
        staged.rename(data / PENDING)
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def apply_import(data: Path) -> bool:
    """At the start, before anything opens the database. What was there is moved aside, not deleted."""
    staged = data / PENDING
    if not (staged / "data.db").is_file():
        return False
    aside = data / f"before-import-{time.strftime('%Y%m%d-%H%M%S')}"
    aside.mkdir()
    for name in ("data.db", "data.db-wal", "data.db-shm", "otp.key"):
        if (data / name).exists():
            (data / name).replace(aside / name)
    for name in ("data.db", "otp.key"):
        (staged / name).replace(data / name)
    shutil.rmtree(staged, ignore_errors=True)
    log.warning("imported backup put in place; what was there is in %s", aside.name)
    return True


class Export(BaseModel):
    password: str = Field(min_length=MIN_PASSWORD, max_length=1024)
    model_config = {"extra": "forbid"}


class Options(BaseModel):
    folder: str = Field("", max_length=300)
    daily: bool = False
    password: str = Field("", max_length=1024)          # empty: the one saved before
    model_config = {"extra": "forbid"}


class Words(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, administrator, same_origin) -> None:
    run = asyncio.to_thread
    one = asyncio.Lock()

    def view() -> dict[str, Any]:
        opt = options(cfg)
        return {"folder": opt["folder"], "daily": opt["daily"], "password_set": bool(opt["password"]),
                "files": backups_in(opt["folder"])[:KEEP], "pending": (data_folder(cfg) / PENDING).is_dir(),
                "min_password": MIN_PASSWORD}

    @app.get("/api/portable")
    async def show(user=Depends(administrator)):
        return await run(view)

    @app.post("/api/portable/options", dependencies=[Depends(same_origin)])
    async def save(body: Options, user=Depends(administrator)):
        password = body.password or options(cfg)["password"]
        folder = body.folder.strip()
        if body.password and len(body.password) < MIN_PASSWORD:
            raise HTTPException(422, "the backup password needs at least 8 characters")
        if body.daily and not password:
            raise HTTPException(422, "a password is needed")
        if folder and not Path(folder).is_absolute():
            raise HTTPException(422, "give the folder with its full path")
        path = data_folder(cfg) / "portable-backup.json"
        path.write_text(json.dumps({"folder": folder, "daily": body.daily, "password": password}), encoding="utf-8")
        os.chmod(path, 0o600)
        return await run(view)

    @app.post("/api/portable/now", dependencies=[Depends(same_origin)])
    async def now(user=Depends(administrator)):
        opt = options(cfg)
        if not opt["password"]:
            raise HTTPException(422, "a password is needed")
        async with one:
            try:
                await run(make, cfg, cfg.config_path, opt["password"], Path(opt["folder"]))
            except (backup.BackupError, OSError, sqlite3.Error) as exc:
                raise HTTPException(409, f"backup not made: {exc}") from None
        return await run(view)

    @app.post("/api/portable/export", dependencies=[Depends(same_origin)])
    async def export(body: Export, user=Depends(administrator)):
        folder = Path(tempfile.mkdtemp(prefix=".export-", dir=data_folder(cfg)))
        try:
            async with one:
                name = await run(make, cfg, cfg.config_path, body.password, folder)
        except (backup.BackupError, OSError, sqlite3.Error) as exc:
            shutil.rmtree(folder, ignore_errors=True)
            raise HTTPException(409, f"backup not made: {exc}") from None
        return FileResponse(folder / name, media_type="application/octet-stream", filename=name,
                            background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True))

    # one line of JSON with the password, then the file, as for the server's upload: no password in an address
    @app.post("/api/portable/import", dependencies=[Depends(same_origin)])
    async def import_(request: Request, user=Depends(administrator)):
        blocks, head = request.stream(), b""
        async for block in blocks:
            head += block
            if b"\n" in head or len(head) > 16384:
                break
        line, found, start = head.partition(b"\n")
        try:
            password = Words.model_validate_json(line if found else b"").password
        except ValueError:
            raise HTTPException(422, "the upload is not complete") from None
        fd, temp = tempfile.mkstemp(prefix=".upload-", dir=data_folder(cfg))
        try:
            size = len(start)
            with os.fdopen(fd, "wb") as out:
                await run(out.write, start)
                async for block in blocks:
                    size += len(block)
                    if size > backup.MAX_UPLOAD:
                        raise HTTPException(413, "request too large")
                    await run(out.write, block)
            async with one:
                try:
                    await run(take_import, cfg, temp, password)
                except (backup.BackupError, config.ConfigError) as exc:
                    raise HTTPException(409, str(exc)) from None
                except Exception:                               # whatever a strange file causes: refused, nothing changed
                    log.exception("import refused")
                    raise HTTPException(409, "this file cannot be imported (see the log)") from None
        finally:
            Path(temp).unlink(missing_ok=True)
        return await run(view)
