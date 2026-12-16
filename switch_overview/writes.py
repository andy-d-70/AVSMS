"""Writes to a switch. There is one: PoE off and on again at one port, to restart what hangs on it.

Security: off until an administrator enters a write user and switches it on for single switches
(both ask for the own password). Administrators only. SNMPv3 with authentication AND encryption,
with a user of its own. The only object ever set is pethPsePortAdminEnable. A switch is bound to
the address it had when writes were switched on. Links to known switches and link aggregations are
refused.

A port must not stay dark: before power goes off the port is noted as pending, "on" is retried and
read back, and what is still pending after a crash or restart is switched on again.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

from . import auth as authmod, config, journal, neighbors, settings, snmp

log = logging.getLogger("switch_overview.writes")

KEY, PENDING = "writes", "poe_pending"
AUTH = ("SHA", "SHA224", "SHA256", "SHA384", "SHA512")
PRIV = ("AES", "AES192", "AES256", "AES192C", "AES256C")
DEFAULTS: dict[str, Any] = {"user": "", "auth": "SHA512", "priv": "AES", "sealed": "", "switches": {}}

ADMIN_OID = "1.3.6.1.2.1.105.1.1.1.3.1."     # pethPsePortAdminEnable.1.<port>: 1 = on, 2 = off
STATUS_OID = "1.3.6.1.2.1.105.1.1.1.6.1."    # pethPsePortDetectionStatus.1.<port>: 3 = delivering power
ON, OFF, DELIVERING = 1, 2, 3
MODELS = ("M4250",)     # where port N is known to be PoE index 1.N; other series number differently

OFF_S = 5
ON_TRIES, ON_WAIT_S = 5, 2
WATCH_S, WATCH_EVERY_S = 40, 2
RECOVER_EVERY_S, RECOVER_FOR_S = 30, 600


def load(values: dict[str, str]) -> dict[str, Any]:
    try:
        stored = json.loads(values.get(KEY) or "{}")
    except ValueError:
        stored = {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def credentials(database: str, values: dict[str, Any]) -> dict[str, str] | None:
    if not (values["user"] and values["sealed"]) or values["auth"] not in AUTH or values["priv"] not in PRIV:
        return None
    try:
        found = settings.unseal(database, values["sealed"])
    except Exception:               # another otp.key: they have to be typed again
        log.warning("the passwords of the write user cannot be read (otp.key changed): enter them again")
        return None
    if not (found.get("auth_key") and found.get("priv_key")):
        return None
    return {"user": values["user"], "auth": values["auth"], "priv": values["priv"], **found}


async def poe_port(sw: config.SwitchCfg, creds: dict[str, str], port: int, value: int | None) -> tuple[int, int]:
    """Sets PoE of one port on or off (value None: only reads). -> (admin state, detection status)"""
    if value not in (None, ON, OFF) or not 1 <= port <= 1024:
        raise ValueError("not a PoE request")
    user = hl.UsmUserData(creds["user"], creds["auth_key"], creds["priv_key"],
                          authProtocol=snmp._AUTH[creds["auth"]], privProtocol=snmp._PRIV[creds["priv"]])
    engine = hl.SnmpEngine()        # its own: never shares keys or caches with the polling user
    try:
        target = await hl.UdpTransportTarget.create((sw.host, sw.snmp.port), timeout=3, retries=1)

        async def ask(command, *binds):
            err, status, _, out = await command(engine, user, target, hl.ContextData(), *binds)
            if err or status:
                raise ConnectionError(snmp.explain(Exception(str(err or status.prettyPrint()))))
            return out

        def what(oid, *v):
            return hl.ObjectType(hl.ObjectIdentity(f"{oid}{port}"), *v)

        if value is not None:
            await ask(hl.set_cmd, what(ADMIN_OID, v2c.Integer(value)))
        out = await ask(hl.get_cmd, what(ADMIN_OID), what(STATUS_OID))
        found = [snmp._val(v) for _, v in out]
        if len(found) != 2 or not all(isinstance(v, int) for v in found):
            raise ConnectionError("the switch has no PoE values for this port")
        return found[0], found[1]
    finally:
        engine.close_dispatcher()


class Refused(Exception):
    def __init__(self, code: int, text: str):
        self.code, self.text = code, text


class Cycler:
    """Runs the PoE restarts, one per switch at a time, and looks after ports that are still off."""

    def __init__(self, state: dict[str, Any], cfg: config.AppCfg, io):
        self.state, self.cfg, self.io = state, cfg, io
        self.jobs: dict[tuple[str, int], dict[str, Any]] = {}      # what the page is told
        self.busy: set[str] = set()                                # switch ids
        self.tasks: set[asyncio.Task] = set()
        self.pending: dict[str, dict[str, Any]] = {}               # "switch|port" -> {host, at}
        self.lock = asyncio.Lock()                                 # writes of the pending list

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def start(self) -> None:
        values = await asyncio.to_thread(self.state["store"].settings_get)
        try:
            self.pending = dict(json.loads(values.get(PENDING) or "{}"))
        except ValueError:
            self.pending = {}
        for key in self.pending:
            sid, _, port = key.rpartition("|")
            self.busy.add(sid)
            self._spawn(self._recover(sid, int(port)))

    async def stop(self) -> None:
        tasks = list(self.tasks)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _note(self, key: str, entry: dict[str, Any] | None) -> None:
        async with self.lock:
            if entry:
                self.pending[key] = entry
            elif self.pending.pop(key, None) is None:
                return
            await asyncio.to_thread(self.state["store"].settings_set,
                                    {PENDING: json.dumps(self.pending) if self.pending else ""})

    async def check(self, sid: str, port: int) -> tuple[config.SwitchCfg, dict[str, str]]:
        """Everything that has to hold before power is touched; raises Refused."""
        store = self.state["store"]
        sw = self.cfg.switch(sid)
        if not sw or sw.kind != "switch":
            raise Refused(404, "unknown switch")
        if self.cfg.demo:
            raise Refused(409, "demo mode: there are no switches to write to")
        if sid in self.cfg.disabled:
            raise Refused(409, "this switch is disabled")
        values = load(await asyncio.to_thread(store.settings_get))
        if values["switches"].get(sid) != sw.host:
            raise Refused(403, "writing is not switched on for this switch")
        creds = await asyncio.to_thread(credentials, self.cfg.database, values)
        if not creds:
            raise Refused(409, "there is no write user: enter it in the settings")
        # asked now: what is plugged in may have changed since the last poll
        if not await self.state["poller"].poll(sw):
            raise Refused(502, "the switch does not answer")
        snap = ((await store.aget(sid)) or {}).get("snapshot") or {}
        if not str(snap.get("model") or "").upper().startswith(MODELS):
            raise Refused(409, "restarting PoE has only been tried on the M4250 so far")
        found = next((p for p in snap.get("ports") or [] if p.get("port") == port), None)
        if not found or not found.get("poe"):
            raise Refused(404, "this port has no PoE")
        if found.get("lag"):
            raise Refused(409, "this port is part of a link aggregation")
        names = neighbors.names_of(await asyncio.to_thread(store.snapshots_all))
        remembered = (await asyncio.to_thread(store.uplink_ports_all)).get(sid, {}).get(port)
        if remembered or any(neighbors.known_switch(self.cfg, sid, n, names) for n in neighbors.of(found)):
            raise Refused(409, "this port is a link to another switch")
        return sw, creds

    async def begin(self, sid: str, port: int, user: dict[str, Any], origin: str) -> None:
        if sid in self.busy:
            raise Refused(409, "a PoE restart is running on this switch: wait for it")
        self.busy.add(sid)
        try:
            sw, creds = await self.check(sid, port)
            try:
                admin, _ = await self.io(sw, creds, port, None)
            except ConnectionError as exc:
                raise Refused(502, f"the write user could not read the port: {exc}")
            if admin != ON:
                raise Refused(409, "PoE is switched off on this port: it is left that way")
            await self._note(f"{sid}|{port}", {"host": sw.host, "at": time.time()})
        except BaseException:
            self.busy.discard(sid)
            raise
        self.jobs[sid, port] = {"state": "running", "text": "PoE is off …"}
        self._spawn(self._cycle(sw, creds, port, user, origin))

    async def _switch_on(self, sw: config.SwitchCfg, creds: dict[str, str], port: int) -> bool:
        for attempt in range(ON_TRIES):
            if attempt:
                await asyncio.sleep(ON_WAIT_S)
            try:
                if (await self.io(sw, creds, port, ON))[0] == ON:
                    return True
            except ConnectionError as exc:
                log.warning("%s port %d: PoE on, attempt %d: %s", sw.id, port, attempt + 1, exc)
        return False

    async def _cycle(self, sw: config.SwitchCfg, creds: dict[str, str], port: int,
                     user: dict[str, Any], origin: str) -> None:
        key, job = (sw.id, port), self.jobs[sw.id, port]
        problem, on = "", False
        try:
            try:
                if (await self.io(sw, creds, port, OFF))[0] != OFF:
                    problem = "the switch did not take the change"
                else:
                    await asyncio.sleep(OFF_S)
            except ConnectionError as exc:
                problem = str(exc)
            # also after an error: an "off" without an answer may have arrived
            on = await self._switch_on(sw, creds, port)
        except asyncio.CancelledError:          # the app is stopping: power first
            if await asyncio.shield(self._switch_on(sw, creds, port)):
                await self._note(f"{sw.id}|{port}", None)
            raise
        except Exception:
            log.exception("%s port %d: PoE restart failed", sw.id, port)
            problem = "internal error, see the server log"
            on = await self._switch_on(sw, creds, port)

        if not on:
            job.update(state="stuck", text="PoE could not be switched on again. Check the port now, in the switch's web UI. "
                                           "The app keeps trying for 10 minutes.")
            log.error("%s port %d: PoE could not be switched on again", sw.id, port)
            await self._record(user, origin, sw, port, "could NOT be switched on again")
            self._spawn(self._recover(sw.id, port))        # keeps the switch busy until it is done
            return
        try:
            await self._note(f"{sw.id}|{port}", None)
            if problem:
                job.update(state="failed", text=f"Not restarted, PoE is on: {problem}")
                await self._record(user, origin, sw, port, f"failed, PoE is on: {problem}")
                return
            await self._record(user, origin, sw, port, "restarted")
            job["text"] = "PoE is on, waiting for the device to draw power …"
            deadline = time.monotonic() + WATCH_S
            while True:
                try:
                    if (await self.io(sw, creds, port, None))[1] == DELIVERING:
                        job.update(state="done", text="Restarted: the port delivers power again.")
                        break
                except ConnectionError:
                    pass
                if time.monotonic() >= deadline:
                    job.update(state="quiet", text="PoE is on again, but no device draws power yet.")
                    break
                await asyncio.sleep(WATCH_EVERY_S)
        finally:
            self.busy.discard(sw.id)

    async def _record(self, user: dict[str, Any], origin: str, sw: config.SwitchCfg, port: int, what: str) -> None:
        log.warning("user %s: PoE restart on %s port %d: %s", user["username"], sw.id, port, what)
        await asyncio.to_thread(journal.record, self.state["store"], user, "poe_restart", f"{sw.id} {port}",
                                f"from {origin}: {what}")

    async def _recover(self, sid: str, port: int) -> None:
        """A port that may still be off: switch it on as soon as the switch takes it."""
        key = f"{sid}|{port}"
        deadline = time.monotonic() + RECOVER_FOR_S
        try:
            while key in self.pending:
                sw = self.cfg.switch(sid)
                values = load(await asyncio.to_thread(self.state["store"].settings_get))
                creds = await asyncio.to_thread(credentials, self.cfg.database, values)
                if sw and creds and sw.host == self.pending[key].get("host"):
                    try:
                        if (await self.io(sw, creds, port, ON))[0] == ON:
                            log.warning("%s port %d: PoE is on again", sid, port)
                            await self._note(key, None)
                            self.jobs[sid, port] = {"state": "quiet", "text": "PoE is on again."}
                            return
                    except ConnectionError as exc:
                        log.warning("%s port %d: PoE is still not confirmed on: %s", sid, port, exc)
                if time.monotonic() >= deadline:
                    # given up: much later, "on" could undo what somebody decided by hand
                    log.error("%s port %d: PoE was not confirmed on within %d minutes, giving up", sid, port, RECOVER_FOR_S // 60)
                    await self._note(key, None)
                    return
                await asyncio.sleep(RECOVER_EVERY_S)
        finally:
            self.busy.discard(sid)


# --- API -----------------------------------------------------------------------------------
class WriteSettings(BaseModel):
    model_config = {"extra": "forbid"}
    user: str = Field("", max_length=32)
    auth: str = "SHA512"
    priv: str = "AES"
    auth_key: str = Field("", max_length=128)        # "" = keep the stored one
    priv_key: str = Field("", max_length=128)
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


class SwitchWrites(BaseModel):
    model_config = {"extra": "forbid"}
    switch_id: str = Field(min_length=1, max_length=255)
    enabled: bool
    own_password: str = Field("", max_length=authmod.MAX_PASSWORD)


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, confirm, same_origin) -> None:
    run = asyncio.to_thread
    saving = asyncio.Lock()

    async def current() -> dict[str, Any]:
        return load(await run(state["store"].settings_get))

    def shown(values: dict[str, Any]) -> dict[str, Any]:
        on = [s.name for s in cfg.all_switches() if values["switches"].get(s.id) == s.host]
        return {"user": values["user"], "auth": values["auth"], "priv": values["priv"], "has_keys": bool(values["sealed"]),
                "choices": {"auth": AUTH, "priv": PRIV}, "switches": on}

    @app.get("/api/writes")
    async def settings_shown(user=Depends(admin)):
        return shown(await current())

    @app.post("/api/writes", dependencies=[Depends(same_origin)])
    async def settings_save(body: WriteSettings, request: Request, user=Depends(admin)):
        await confirm(user, body.own_password)
        if body.auth not in AUTH or body.priv not in PRIV:
            raise HTTPException(422, "unknown protocol")
        name = body.user.strip()
        if not name.isprintable():
            raise HTTPException(422, "the user name has characters a switch cannot take")
        for key in (body.auth_key, body.priv_key):
            if key and len(key) < 8:
                raise HTTPException(422, "passwords have at least 8 characters")
        async with saving:
            values = await current()
            sealed = ""
            if name:
                old = await run(credentials, cfg.database, values) or {}
                keys = {"auth_key": body.auth_key or old.get("auth_key"), "priv_key": body.priv_key or old.get("priv_key")}
                if not all(keys.values()):
                    raise HTTPException(422, "a user name and both passwords are needed")
                sealed = settings.seal(cfg.database, keys)
            values.update(user=name, auth=body.auth, priv=body.priv, sealed=sealed)
            await run(state["store"].settings_set, {KEY: json.dumps(values)})
        request.state.journal_detail = "set" if name else "removed"
        return shown(values)

    @app.get("/api/writes/switch/{switch_id}")
    async def switch_shown(switch_id: str, user=Depends(admin)):
        sw = cfg.switch(switch_id)
        if not sw:
            raise HTTPException(404, "unknown switch")
        values = await current()
        jobs = {port: job for (sid, port), job in state["poe"].jobs.items() if sid == switch_id}
        return {"enabled": values["switches"].get(sw.id) == sw.host, "ready": bool(values["sealed"]), "jobs": jobs}

    @app.post("/api/writes/switch", dependencies=[Depends(same_origin)])
    async def switch_save(body: SwitchWrites, request: Request, user=Depends(admin)):
        if body.enabled:                        # switching it off asks nothing
            await confirm(user, body.own_password)
        sw = cfg.switch(body.switch_id)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        async with saving:
            values = await current()
            if body.enabled and not values["sealed"]:
                raise HTTPException(409, "there is no write user: enter it in the settings")
            if body.enabled:
                values["switches"][sw.id] = sw.host
            else:
                values["switches"].pop(sw.id, None)
            await run(state["store"].settings_set, {KEY: json.dumps(values)})
        request.state.journal_detail = f"{sw.id}: {'on' if body.enabled else 'off'}"
        return {"enabled": body.enabled, "ready": bool(values["sealed"])}

    @app.post("/api/switches/{switch_id}/ports/{port}/poe-restart", dependencies=[Depends(same_origin)])
    async def poe_restart(switch_id: str, port: int, request: Request, user=Depends(admin)):
        try:
            await state["poe"].begin(switch_id, port, user, request.state.client_ip)
        except Refused as exc:
            raise HTTPException(exc.code, exc.text)
        return {"ok": True}
