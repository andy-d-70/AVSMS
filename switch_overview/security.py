"""The Security page (administrators): network access, login lockout, the networks each user may
log in from, open sessions and the state of the backups.

Changes that would lock out the administrator making them are refused with 409 and a text
starting with "SELF:" until they are sent again with confirm_self: the page asks first.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import tempfile
import time
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import auth as authmod
from . import backup as backupmod
from . import journal, netaccess, syslogout

log = logging.getLogger("switch_overview.security")

Source = Literal["local", "htpasswd", "ldap", "oidc"]
SELF = "SELF: "


class _Body(BaseModel):
    model_config = {"extra": "forbid"}
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)
    confirm_self: bool = False


class UploadWords(_Body):
    backup_password: str = Field("", max_length=backupmod.MAX_PASSWORD)   # empty = the current one


class Lockout(_Body):
    failures: int | None = Field(None, ge=1, le=100)      # None (both) = back to config.yaml
    minutes: int | None = Field(None, ge=1, le=1440)


class Unlock(_Body):
    key: str = Field(..., min_length=3, max_length=300)


class Syslog(_Body):
    host: str = Field("", max_length=253)                  # empty = off
    port: int = Field(514, ge=1, le=65535)
    proto: Literal["udp", "tcp", "tls"] = "udp"


class IpRule(_Body):
    cidrs: list[str] = Field(default_factory=list, max_length=50)    # empty = no own limit


def register(app: FastAPI, state: dict[str, Any], cfg, admin, confirm, same_origin, cookie: str,
             everyone, is_me, web_cfg) -> None:
    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    def ip_of(request: Request) -> str:
        return request.state.client_ip

    def backup_view() -> dict[str, Any]:
        try:
            bcfg = backupmod.parse(cfg.backup)
        except ValueError as exc:
            return {"error": str(exc)}
        try:
            backupmod.read_password(bcfg.password_file)
            password = "set"
        except backupmod.BackupError as exc:
            password = str(exc)
        except OSError:
            password = "cannot be read by the app"
        return {"schedule": bcfg.schedule if bcfg.destinations else "off", "keep": bcfg.keep,
                "destinations": [d.label for d in bcfg.destinations], "password": password,
                "last": backupmod.read_status(cfg)}

    tasks: set[asyncio.Task] = set()

    def through_systemd() -> bool:
        return "INVOCATION_ID" in os.environ and os.path.exists(backupmod.PATH_UNIT)

    @app.get("/api/backup/now")
    async def backup_state(user=Depends(admin)):
        pending = bool(tasks) or os.path.exists(backupmod.request_path(cfg)) or await run(backupmod.running, cfg)
        return {"pending": pending, "last": await run(backupmod.read_status, cfg), "folder": backupmod.DEFAULT_FOLDER}

    @app.post("/api/backup/now", dependencies=[Depends(same_origin)])
    async def backup_now(user=Depends(admin)):
        try:
            bcfg = backupmod.parse(cfg.backup)
            if not bcfg.destinations:
                raise HTTPException(409, "no backup destination is set up")
            await run(backupmod.read_password, bcfg.password_file)
        except (ValueError, OSError, backupmod.BackupError) as exc:
            raise HTTPException(409, str(exc)) from None
        if (await backup_state(user))["pending"]:
            raise HTTPException(409, "a backup is already running")
        asked = time.time()
        if through_systemd():
            await run(backupmod.request, cfg)
        else:                               # pm2, or started by hand: no sandbox, the app makes it itself
            def make() -> None:
                try:
                    backupmod.run(cfg, cfg.config_path, bcfg)
                except (backupmod.BackupError, OSError) as exc:
                    log.error("backup: %s", exc)
                    if "another backup" not in str(exc):
                        backupmod.failed(cfg, str(exc))
            task = asyncio.create_task(run(make))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        return {"asked": asked}

    @app.get("/api/backup/files")
    async def backup_files(user=Depends(admin)):
        try:
            bcfg = backupmod.parse(cfg.backup)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"files": [{k: f[k] for k in ("name", "size", "at", "deletable")} for f in await run(backupmod.files, bcfg)],
                "uploaded": [{"name": n, "command": restore_command(n)} for n in await run(uploaded)]}

    def uploaded() -> list[str]:
        try:
            return sorted(n for n in os.listdir(backupmod.upload_folder(cfg)) if backupmod.NAME_RE.match(n))
        except FileNotFoundError:
            return []

    def restore_command(name: str) -> str:
        app_dir = os.path.dirname(backupmod.DEFAULT_FOLDER)
        return f"sudo {app_dir}/install.sh --restore {os.path.join(backupmod.upload_folder(cfg), name)}"

    @app.delete("/api/backup/upload", dependencies=[Depends(same_origin)])
    async def backup_upload_delete(request: Request, user=Depends(admin)):
        names = await run(uploaded)
        if not names:
            raise HTTPException(404, "there is no uploaded backup")
        for name in names:
            await run(os.unlink, os.path.join(backupmod.upload_folder(cfg), name))
        request.state.journal_detail = ", ".join(names)
        return {"ok": True}

    async def remove_backups(request: Request, bcfg, names: list[str]) -> dict[str, Any]:
        if through_systemd():       # the app may not write the backup folders: the backup unit deletes
            await run(backupmod.request_delete, cfg, names)
        else:
            await run(backupmod.delete, bcfg, names)
        request.state.journal_detail = ", ".join(names)[:500]
        return {"names": names}

    async def deletable() -> tuple[Any, list[dict[str, Any]]]:
        try:
            bcfg = backupmod.parse(cfg.backup)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return bcfg, await run(backupmod.files, bcfg)

    @app.delete("/api/backup/files/{name}", dependencies=[Depends(same_origin)])
    async def backup_delete(name: str, request: Request, user=Depends(admin)):
        bcfg, found = await deletable()
        if not any(f["name"] == name and f["deletable"] for f in found):
            raise HTTPException(404, "there is no backup of this name")
        return await remove_backups(request, bcfg, [name])

    # all but the newest, so that one click never leaves no backup at all
    @app.post("/api/backup/delete-all", dependencies=[Depends(same_origin)])
    async def backup_delete_all(body: _Body, request: Request, user=Depends(admin)):
        await confirm(user, body.own_password, dangerous=True)
        bcfg, found = await deletable()
        names = [f["name"] for f in found if f["deletable"]][1:]      # the newest one on this server stays
        if not names:
            raise HTTPException(409, "there is nothing to delete: the newest backup stays")
        return await remove_backups(request, bcfg, names)

    # a POST: the own password goes in the body, never in an address
    @app.post("/api/backup/files/{name}", dependencies=[Depends(same_origin)])
    async def backup_download(name: str, body: _Body, user=Depends(admin)):
        await confirm(user, body.own_password, dangerous=True)
        try:
            bcfg = backupmod.parse(cfg.backup)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        found = next((f for f in await run(backupmod.files, bcfg) if f["name"] == name), None)
        if not found:
            raise HTTPException(404, "there is no backup of this name")
        return FileResponse(found["path"], media_type="application/octet-stream", filename=name)

    # The body is one line of JSON with the two passwords, then the file: no password in an address or a header,
    # where a proxy's log would keep it. The file is only kept if it opens with the backup password; restoring
    # stays a command on the server (install.sh --restore), so the web page cannot replace users or settings.
    @app.post("/api/backup/upload", dependencies=[Depends(same_origin)])
    async def backup_upload(request: Request, user=Depends(admin)):
        blocks, head = request.stream(), b""
        async for block in blocks:
            head += block
            if b"\n" in head or len(head) > 16384:
                break
        line, found, start = head.partition(b"\n")
        try:
            given = UploadWords.model_validate_json(line if found else b"")
        except ValueError:
            raise HTTPException(422, "the upload is not complete") from None
        await confirm(user, given.own_password, dangerous=True)
        password = given.backup_password
        if not password:
            try:
                password = await run(backupmod.read_password, backupmod.parse(cfg.backup).password_file)
            except (ValueError, OSError, backupmod.BackupError) as exc:
                raise HTTPException(409, str(exc)) from None
        folder = backupmod.upload_folder(cfg)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".upload-", dir=folder)
        try:
            size = len(start)
            with os.fdopen(fd, "wb") as out:
                await run(out.write, start)
                async for block in blocks:
                    size += len(block)
                    if size > backupmod.MAX_UPLOAD:
                        raise HTTPException(413, "request too large")
                    await run(out.write, block)
            if await run(backupmod.costly, temp):
                raise HTTPException(409, "the backup file header is damaged")
            try:
                await run(backupmod.open_backup, temp, password, None, folder)
            except (backupmod.BackupError, OSError) as exc:
                raise HTTPException(409, str(exc)) from None
            name = request.query_params.get("name", "")
            if not backupmod.NAME_RE.match(name):
                name = backupmod.file_name(False)
            for old in os.listdir(folder):              # one uploaded backup at a time
                if backupmod.NAME_RE.match(old):
                    os.unlink(os.path.join(folder, old))
            target = os.path.join(folder, name)
            os.replace(temp, target)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp)
        request.state.journal_detail = name
        return {"file": name, "size": size, "command": restore_command(name)}

    @app.get("/api/security")
    async def overview(request: Request, user=Depends(admin)):
        auth, store = state["auth"], state["store"]
        own = authmod.token_hash(request.cookies.get(cookie) or "")
        rules = await run(store.user_ips_all)
        sessions = await run(store.session_list, time.time())
        known = {(u["source"], u["username"]) for u in await everyone()}
        return {
            "your_ip": ip_of(request),
            "allowed_clients": list(web_cfg.allowed_clients),
            "admin_allowed_ips": list(auth.cfg.admin_allowed_ips),
            "lockout": {"failures": auth.cfg.lockout_failures, "minutes": auth.cfg.lockout_minutes,
                        "config_failures": auth.config_lockout[0], "config_minutes": auth.config_lockout[1],
                        "changed": (auth.cfg.lockout_failures, auth.cfg.lockout_minutes) != auth.config_lockout},
            "otp": auth.cfg.otp,
            "rules": sorted(({"source": s, "username": n, "cidrs": c, "known": (s, n) in known}
                             for (s, n), c in rules.items()), key=lambda r: r["username"].casefold()),
            "sessions": [{k: v for k, v in s.items() if k != "_hash"} | {"me": s["_hash"] == own} for s in sessions],
            "backup": await run(backup_view),
            "locked": auth.locked(),
            "failures": auth.failures(),
            "syslog": {**(state["syslog"].target or {}), **state["syslog"].state},
        }

    def syslog_target(body: Syslog) -> dict[str, Any] | None:
        host = body.host.strip()
        if not host:
            return None
        if not syslogout.HOST_RE.match(host):
            raise HTTPException(422, "give a host name or an IP address, without protocol or port")
        return {"host": host, "port": body.port, "proto": body.proto}

    @app.post("/api/security/syslog", dependencies=[Depends(same_origin)])
    async def set_syslog(body: Syslog, request: Request, user=Depends(admin)):
        target = syslog_target(body)
        detail = f"{target['host']}:{target['port']} {target['proto']}" if target else "off"
        # before the switch: the old server learns that it is being replaced
        journal.record(state["store"], user, "syslog_set", "", f"from {ip_of(request)}: {detail}")
        await run(state["syslog"].configure, target)
        log.warning("user %s set the syslog export: %s", user["username"], detail)
        return {"ok": True}

    @app.post("/api/security/syslog/test", dependencies=[Depends(same_origin)])
    async def test_syslog(body: Syslog, user=Depends(admin)):
        target = syslog_target(body)
        if not target:
            raise HTTPException(422, "give a host first")
        text = syslogout.message(time.time(), syslogout.INFO, "test", f"test message, sent by {user['username']}")
        try:
            await run(syslogout.send, target, [text])
        except OSError as exc:
            raise HTTPException(502, f"not sent: {str(exc)[:200]}")
        return {"ok": True, "confirmed": target["proto"] != "udp"}

    @app.post("/api/security/lockout", dependencies=[Depends(same_origin)])
    async def lockout(body: Lockout, request: Request, user=Depends(admin)):
        auth = state["auth"]
        if (body.failures is None) != (body.minutes is None):
            raise HTTPException(422, "give both numbers, or neither (back to config.yaml)")
        failures, minutes = (body.failures, body.minutes) if body.failures else auth.config_lockout
        if not body.confirm_self and auth.would_lock(ip_of(request), user["username"], failures):
            raise HTTPException(409, f"{SELF}with {failures} allowed failures you (or your address {ip_of(request)}) "
                                     f"would be locked out at once for {minutes} minutes")
        auth.set_lockout(failures, minutes)
        await run(state["store"].settings_set, {"lockout_failures": str(body.failures or ""),
                                                "lockout_minutes": str(body.minutes or "")})
        log.warning("user %s set the login lockout to %d failures / %d min", user["username"], failures, minutes)
        journal.record(state["store"], user, "lockout_set", "", f"{failures} failures, {minutes} min"
                       + ("" if body.failures else " (config.yaml)"))
        return {"ok": True, "failures": failures, "minutes": minutes}

    @app.post("/api/security/ip-rules/{source}/{username}", dependencies=[Depends(same_origin)])
    async def ip_rule(source: Source, username: str, body: IpRule, request: Request, user=Depends(admin)):
        name = authmod.name_key(source, username)
        if not any(u["source"] == source and u["username"] == name for u in await everyone()):
            # directory and SSO users may log in without an entry here: a rule for them is allowed
            valid = authmod.USERNAME_RE.match(name) if source == "ldap" else \
                source == "oidc" and name.isprintable() and "/" not in name and 0 < len(name) <= 128
            if not valid:
                raise HTTPException(404, "unknown user")
        cidrs = [c.strip() for c in body.cidrs if c.strip()]
        problem = authmod.ip_rule_problem(cidrs)
        if problem:
            raise HTTPException(422, problem)
        nets = netaccess.parse_networks(cidrs, "network")
        canonical = list(dict.fromkeys(str(n) for n in nets))
        here = netaccess.parse_ip(ip_of(request))
        if is_me(user, source, name) and canonical and not netaccess.allowed(here, nets) and not body.confirm_self:
            raise HTTPException(409, f"{SELF}your current address {ip_of(request)} is not in this list: saving "
                                     "ends your session and you cannot log in again from here")
        await run(state["store"].user_ips_set, source, name, canonical or None)
        ended = 0
        if canonical:            # sessions from elsewhere end now; new logins are checked at login
            for token_hash, ip in await run(state["store"].sessions_of, source, name):
                if not netaccess.allowed(netaccess.parse_ip(ip), nets):
                    await run(state["store"].session_delete, token_hash)
                    ended += 1
        detail = (", ".join(canonical) if canonical else "removed") + (f"; {ended} session(s) ended" if ended else "")
        log.warning("user %s set the login networks of %s user %s: %s", user["username"], source, name, detail)
        journal.record(state["store"], user, "ip_rule_set" if canonical else "ip_rule_removed", f"{source}/{name}", detail)
        return {"ok": True, "cidrs": canonical, "ended": ended}

    @app.post("/api/security/unlock", dependencies=[Depends(same_origin)])
    async def unlock(body: Unlock, user=Depends(admin)):
        if not state["auth"].unlock(body.key):
            raise HTTPException(404, "not locked (any more)")
        log.warning("user %s ended the lockout %r", user["username"], body.key[:100])
        journal.record(state["store"], user, "unlock", body.key[:100])
        return {"ok": True}

    @app.post("/api/security/sessions/{session_id}/end", dependencies=[Depends(same_origin)])
    async def end_session(session_id: int, body: _Body, request: Request, user=Depends(admin)):
        own = authmod.token_hash(request.cookies.get(cookie) or "")
        mine = next((s for s in await run(state["store"].session_list, time.time()) if s["id"] == session_id), None)
        if mine and mine["_hash"] == own:
            raise HTTPException(422, "this is your own session: use Log out")
        who = await run(state["store"].session_delete_id, session_id)
        if not who:
            raise HTTPException(404, "no such session (ended already?)")
        log.warning("user %s ended a session of %s user %s", user["username"], who[0], who[1])
        journal.record(state["store"], user, "session_end", f"{who[0]}/{who[1]}")
        return {"ok": True}
