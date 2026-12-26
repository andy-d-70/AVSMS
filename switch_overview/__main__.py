"""Command line entry point.

  python -m switch_overview check-config  [--config FILE]
  python -m switch_overview poll [SWITCH_ID ...] [--config FILE]
  python -m switch_overview show SWITCH_ID [--config FILE]
  python -m switch_overview serve [--config FILE]
  python -m switch_overview passwd USERNAME [--config FILE | --file HTPASSWD]
  python -m switch_overview otp-reset USERNAME [--source local|htpasswd|ldap] [--config FILE]
  python -m switch_overview settings show|import [KEY ...]|reset [--config FILE]
  python -m switch_overview backup run|verify FILE|extract FILE DIR|list|schedule|check-password
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import os
import sqlite3
import ssl
import sys
import time

import yaml

from . import config, demo, diag, inventory, neighbors, settings, snmp
from .poller import Poller
from .store import Store


def _refuse_root() -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.exit("Refusing to run as root. Run switch-overview as an unprivileged user.")


def _backend(cfg: config.AppCfg):
    return demo.poll_switch if cfg.demo else snmp.poll_device


def _validate_web(cfg: config.AppCfg):
    """auth + web sections are validated here (they belong to the web modules)."""
    from pydantic import ValidationError

    from . import auth
    from .web import WebCfg
    try:
        return auth.parse(cfg.auth), WebCfg(**cfg.web)
    except ValidationError as exc:
        raise config.ConfigError(f"web: {exc.errors()[0]['loc']}: {exc.errors()[0]['msg']}") from None


def cmd_check_config(cfg: config.AppCfg, args) -> int:
    from . import backup
    written = config.load(args.config)          # the file on its own too: the installer checks what it writes
    _validate_web(written)
    backup.parse(written.backup)
    auth_cfg, web = _validate_web(cfg)
    print(f"web: {'https' if web.https else 'http'}://{web.listen}:{web.effective_port} "
          f"(tls={web.tls.mode}), secure cookies={web.secure}\n"
          f"     allowed clients: {', '.join(web.allowed_clients) or 'NOBODY (list is empty)'}; "
          f"trusted proxies: {', '.join(web.trusted_proxies) or '-'}\n     "
          f"login: htpasswd={auth_cfg.htpasswd or '-'}, ldap={'on' if auth_cfg.ldap else 'off'}, "
          f"sso={auth_cfg.oidc.issuer if auth_cfg.oidc else 'off'}")
    bcfg = backup.parse(cfg.backup)
    print(f"     backup: {bcfg.schedule if bcfg.destinations else 'off'}"
          f"{''.join(f'; {d.label}' for d in bcfg.destinations)}")
    _add_from_web(cfg)
    n = len(cfg.all_switches())
    print(f"OK: {len(cfg.sites)} site(s), {n} switch(es), "
          f"poll every {cfg.poll_interval_s / 60:g} min, demo={cfg.demo}")
    for site in cfg.sites:
        print(f"  {site.id}: {site.name} ({len(site.switches)} switches)")
        for sw in site.switches:
            print(f"    {sw.id}: {sw.name} [{sw.host}] SNMP {sw.snmp.level}")
    return 0


def _add_from_web(cfg: config.AppCfg) -> None:
    """Adds the sites and switches made in the web UI, without creating or changing the database."""
    if cfg.database == ":memory:" or not os.path.exists(cfg.database):
        return
    try:
        store = Store.reader(cfg.database)
        try:
            inventory.apply(cfg, store.discovered_all(), store.moves_all(), store.removed_all(),
                            store.sites_created(), store.site_parents(), store.also_all())
        finally:
            store.close()
    except sqlite3.Error as exc:         # e.g. from an older version: serve brings it up to date
        print(f"(switches added in the web UI are not counted: {exc})")


def _open_store(cfg: config.AppCfg) -> Store:
    """Opens the database and adds the switches that were added in the web UI."""
    store = Store(cfg.database)
    inventory.apply(cfg, store.discovered_all(), store.moves_all(), store.removed_all())
    return store


def cmd_poll(cfg: config.AppCfg, args) -> int:
    store = _open_store(cfg)
    targets = [cfg.switch(i) for i in args.switch_ids] if args.switch_ids else cfg.all_switches()
    if None in targets:
        print("unknown switch id; see check-config", file=sys.stderr)
        return 2

    async def run() -> list[bool]:
        poller = Poller(cfg, store, _backend(cfg))
        return await asyncio.gather(*[poller.poll(sw) for sw in targets])

    t0 = time.monotonic()
    results = asyncio.run(run())
    for sw, ok in zip(targets, results):
        row = store.get(sw.id) or {}
        print(f"{'ok  ' if ok else 'FAIL'} {sw.id:24} {row.get('error') or ''}")
    print(f"{sum(results)}/{len(results)} ok in {time.monotonic() - t0:.1f} s")
    store.close()
    return 0 if all(results) else 1


def cmd_diag(cfg: config.AppCfg, args) -> int:
    store = _open_store(cfg)
    sw = cfg.switch(args.switch_id)
    store.close()
    if not sw:
        print("unknown switch id; see check-config", file=sys.stderr)
        return 2
    if cfg.demo:
        print("demo mode: there is no switch to ask", file=sys.stderr)
        return 2
    try:
        print("\n".join(asyncio.run(diag.diagnose(sw, args.extended, args.tree))))
    except ConnectionError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_switches(cfg: config.AppCfg, args) -> int:
    _open_store(cfg).close()                # adds the switches that were added in the web UI, like poll and diag
    for site in cfg.sites:
        for sw in site.switches:
            print(f"{sw.id}\t{site.name}\t{sw.name}\t{sw.host}")
    return 0


def cmd_show(cfg: config.AppCfg, args) -> int:
    store = _open_store(cfg)
    sw = cfg.switch(args.switch_id)
    if not sw:
        print("unknown switch id; see check-config", file=sys.stderr)
        return 2
    row = store.get(sw.id)
    store.close()
    if not row or not row["snapshot"]:
        print("no data yet; run 'poll' first")
        return 1
    snap = row["snapshot"]
    age = time.time() - row["last_ok"]
    print(f"{cfg.site(sw.site_id).name} / {sw.name} [{sw.host}]  {snap['model']}  "
          f"(data {age:.0f} s old{', last poll failed: ' + row['error'] if row['error'] else ''})")
    vlans = snap["vlans"]
    print(f"{'port':>4} {'link':5} {'untagged':18} {'tagged':30} description / neighbor")
    for p in snap["ports"]:
        utg = ",".join(f"{v} {vlans.get(str(v), '')}".strip() for v in p["untagged"]) or (
            f"pvid {p['pvid']}" if p["pvid"] else "-")
        tg = ",".join(str(v) for v in p["tagged"]) or "-"
        nb = ", ".join(n["sys_name"] for n in neighbors.of(p) if n.get("sys_name"))
        if p.get("stp") == "blocked":
            nb = f"[blocked by STP] {nb}"
        print(f"{p['port']:>4} {p['oper']:5} {utg[:18]:18} {tg[:30]:30} {p['alias']} {nb}")
    return 0


def tls_files(cfg: config.AppCfg, web) -> tuple[str | None, str | None]:
    from . import tls
    if web.tls.mode == "files":
        return tls.check_files(web.tls.cert_file, web.tls.key_file)
    if web.tls.mode == "self-signed":
        hosts = tls.check_hosts(web.tls.hostnames or tls.default_hosts())
        directory = web.tls.dir or os.path.join(os.path.dirname(os.path.abspath(cfg.database)), "tls")
        return tls.ensure_self_signed(directory, hosts)
    return None, None


def cmd_serve(cfg: config.AppCfg, args) -> int:

    import uvicorn

    from .web import create_app
    store = Store(cfg.database)
    try:
        settings.take_over(cfg, store)        # the first start copies config.yaml into the database
    finally:
        store.close()
    cfg = settings.load(args.config)
    cfg.config_path = args.config
    _auth, web = _validate_web(cfg)
    log = logging.getLogger("switch_overview")
    local = web.listen in ("127.0.0.1", "::1", "localhost")
    if not web.https and not local:
        log.warning("plain HTTP on %s: passwords travel unencrypted unless a reverse proxy "
                    "is the only client. Consider web.tls.mode.", web.listen)
    if not web.allowed_clients:
        log.warning("web.allowed_clients is empty: NOBODY can use the web interface. "
                    "Add client IPs/networks to the config.")
    cert, key = tls_files(cfg, web)
    log.warning("listening on %s://%s:%d", "https" if cert else "http", web.listen, web.effective_port)
    logging.getLogger("uvicorn.access").addFilter(_NoQuery())
    app = create_app(cfg)
    if hosts := getattr(args, "allowed_hosts", None):      # the Windows app: only these names, see winapp
        from starlette.middleware.trustedhost import TrustedHostMiddleware
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    uvicorn.run(app, host=web.listen, port=web.effective_port, log_level=args.log_level,
                log_config=None,      # its lines go through our handlers, also into the log file
                proxy_headers=False,  # X-Forwarded-For is handled in web.py (trusted_proxies)
                server_header=False,
                ssl_certfile=cert, ssl_keyfile=key, ssl_version=ssl.PROTOCOL_TLS_SERVER,
                ssl_context_factory=_tls13 if cert else None,
                timeout_graceful_shutdown=10)   # a restart does not wait longer for open connections
    return 0


class _NoQuery(logging.Filter):
    """Query strings stay out of the request log: the single sign-on answer carries a
    one-time code in its address."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:    # uvicorn's access line
            args = list(record.args)
            args[2] = str(args[2]).split("?", 1)[0]
            record.args = tuple(args)
        return True


def _tls13(_config, default_context):
    """Built-in HTTPS speaks TLS 1.3 only."""
    context = default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    return context


LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def _log_to_file(path: str) -> None:
    """In addition to stderr (journal / pm2). logrotate renames the file; the handler notices."""
    try:
        handler = logging.handlers.WatchedFileHandler(path, encoding="utf-8")
    except OSError as exc:
        logging.getLogger("switch_overview").error("cannot write the log file %s: %s", path, exc.strerror)
        return
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logging.getLogger().addHandler(handler)


def cmd_passwd(cfg: config.AppCfg | None, args) -> int:
    import getpass

    from . import auth
    path = args.file or (cfg.auth.get("htpasswd") if cfg else None)
    if not path:
        print("no htpasswd file: set auth.htpasswd in the config or use --file", file=sys.stderr)
        return 2
    if args.delete:
        if not auth.set_htpasswd_user(path, args.username, None):
            print(f"{args.username} not found in {path}", file=sys.stderr)
            return 1
        print(f"removed {args.username} from {path} (their sessions end on next request)")
        return 0
    pw = getpass.getpass("Password: ")
    minimum = auth.parse(cfg.auth).password_min
    if len(pw) < minimum:
        print(f"password too short (min. {minimum} characters)", file=sys.stderr)
        return 2
    if pw != getpass.getpass("Repeat:   "):
        print("passwords do not match", file=sys.stderr)
        return 2
    auth.set_htpasswd_user(path, args.username, pw)
    print(f"saved {args.username} in {path}")
    return 0


def cmd_settings(cfg: config.AppCfg | None, args) -> int:
    """The settings of the web UI from the command line: look, take over parts of config.yaml again,
    or forget them all (when a setting locks you out). Restart the service afterwards."""
    raw = settings.read_file(args.config)
    database = str(raw.get("database", config.AppCfg.database))
    store = Store(database)
    try:
        text = store.config_get(settings.NAME)
        if args.action == "reset":
            store.config_set(settings.NAME, settings.seal(database, settings.with_ids(settings.ui_part(raw))))
            print("the settings are those of config.yaml again; restart the service")
            return 0
        if text is None:
            print("no settings in the database yet: config.yaml counts (they are copied at the next start)")
            return 0
        ui = settings.unseal(database, text)
        if args.action == "show":
            from .settingsweb import masked
            print(yaml.safe_dump(masked(ui), sort_keys=False, allow_unicode=True).rstrip())
            return 0
        known = [*settings.UI_TOP, *(f"auth.{k}" for k in settings.UI_AUTH), *(f"backup.{k}" for k in settings.UI_BACKUP)]
        if not args.keys or set(args.keys) - set(known):
            print(f"settings import needs one or more of: {', '.join(known)}", file=sys.stderr)
            return 2
        fresh = settings.with_ids(settings.ui_part(raw))
        for key in args.keys:
            section, _, name = key.rpartition(".")
            source, target = fresh.get(section, {}) if section else fresh, ui.setdefault(section, {}) if section else ui
            if name in source:
                target[name] = source[name]
            else:
                target.pop(name, None)
        config.parse(settings.merge(raw, ui))           # nothing that would not load again
        store.config_set(settings.NAME, settings.seal(database, ui))
        print(f"taken over from config.yaml: {', '.join(args.keys)}; restart the service")
        return 0
    finally:
        store.close()


def cmd_otp_reset(cfg: config.AppCfg, args) -> int:
    """For a lost phone, also of the last administrator: the user sets the one-time password up again at the next login."""
    from . import auth
    store = Store(cfg.database)
    name = auth.name_key(args.source, args.username)
    if not store.otp_get(args.source, name):
        print(f"{args.source} user {name} has no one-time password here (sources: local, htpasswd, ldap)", file=sys.stderr)
        return 1
    store.otp_reset(args.source, name, 0)
    store.session_delete_user(args.source, name)
    logging.getLogger("switch_overview").warning("one-time password of %s user %s reset on the command line", args.source, name)
    print(f"reset: {name} sets up a new one-time password at the next login")
    return 0


def _backup_password(bcfg, args) -> str:
    """From the password file; asked for when that cannot be read (e.g. on a new server)."""
    from . import backup
    if not args.ask:
        try:
            return backup.read_password(args.password_file or bcfg.password_file)
        except (backup.BackupError, OSError) as exc:
            if not sys.stdin.isatty():
                raise backup.BackupError(str(exc)) from None
            print(f"{exc}", file=sys.stderr)
    import getpass
    return getpass.getpass("Backup password: ")


def cmd_backup(cfg: config.AppCfg, args) -> int:
    from . import backup
    # "Backup now" in the web page, under systemd: taken first, so that a failure cannot start this again and again
    asked = args.action == "run" and args.if_due and backup.take_request(cfg)
    bcfg = backup.parse(cfg.backup)
    try:
        if args.action == "schedule":                   # for install.sh: the timer, or "off"
            print(bcfg.schedule if bcfg.destinations and bcfg.schedule.lower() != "off" else "off")
            return 0
        if args.action == "check-password":             # for install.sh: the policy, password on stdin
            problem = backup.password_problem(sys.stdin.read().rstrip("\r\n"))
            if problem:
                print(problem, file=sys.stderr)
            return 1 if problem else 0
        if args.action == "list":
            dirs = [d.path for d in bcfg.destinations if d.type in ("local", "nfs")] + [backup.PRE_UPGRADE_DIR]
            for path in dict.fromkeys(dirs):
                try:
                    names = sorted(n for n in os.listdir(path) if backup.NAME_RE.match(n))
                except OSError as exc:
                    print(f"{path}: {exc.strerror}")
                    continue
                print(f"{path}: {len(names)} backup(s)")
                for n in names:
                    print(f"  {n}  {os.path.getsize(os.path.join(path, n)) / 1e6:.1f} MB")
            last = backup.read_status(cfg)
            if last:
                print(f"last scheduled backup: {time.strftime('%F %T', time.localtime(last['at']))} "
                      f"{'OK' if last.get('ok') else 'FAILED'}")
            return 0
        if args.action == "run":
            if args.if_due:                             # the timer: quiet unless the schedule says so
                for name in backup.delete(bcfg, backup.take_deletes(cfg)):    # asked for in the web page
                    print(f"backup {name}: deleted")
                if not (asked or backup.due(cfg, bcfg)):
                    return 0
                try:
                    status = backup.run(cfg, args.config, bcfg)
                except backup.BackupError as exc:
                    if "another backup" not in str(exc):
                        backup.failed(cfg, str(exc))
                    raise
            else:
                status = backup.run(cfg, args.config, bcfg, args.pre_upgrade_dir)
            print(f"backup {status.get('file')}: made and checked ({status.get('size', 0) / 1e6:.1f} MB)")
            for d in status["destinations"]:
                print(f"  {d['name']}: {'OK' if d['ok'] else 'FAILED: ' + d.get('error', '')}")
            if status.get("error"):
                print(f"  {status['error']}")
            return 0 if status["ok"] else 1
        if not args.file:
            print(f"backup {args.action} needs the backup file", file=sys.stderr)
            return 2
        password = _backup_password(bcfg, args)
        if args.action == "verify":
            manifest = backup.open_backup(args.file, password, None)
            print(f"OK: {os.path.basename(args.file)} opens and is complete; made {manifest.get('created')} by "
                  f"version {manifest.get('app')}; files: {', '.join(sorted(manifest['files']))}")
            return 0
        if not args.dir:
            print("backup extract needs a directory", file=sys.stderr)
            return 2
        os.makedirs(args.dir, mode=0o700, exist_ok=False)
        manifest = backup.open_backup(args.file, password, args.dir)
        print(f"OK: extracted to {args.dir}: {', '.join(sorted(manifest['files']))}")
        return 0
    except backup.BackupError as exc:
        print(f"backup: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="switch_overview",
                                 description="AV Switch Management System: VLAN and port overview for AV switches")
    ap.add_argument("--config", default=os.environ.get("SWITCH_OVERVIEW_CONFIG",
                                                       "/etc/switch-overview/config.yaml"))
    ap.add_argument("--log-level", default="warning")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config", help="validate the config file")
    p = sub.add_parser("poll", help="poll switches now and store the result")
    p.add_argument("switch_ids", nargs="*")
    s = sub.add_parser("show", help="print stored data of one switch")
    s.add_argument("switch_id")
    d = sub.add_parser("diag", help="read-only facts about LLDP and spanning tree, safe to pass on")
    d.add_argument("switch_id")
    d.add_argument("--extended", action="store_true", help="also the standard BRIDGE-MIB spanning tree and IGMP tables")
    d.add_argument("--tree", action="store_true", help="also an overview of the NETGEAR private tree: counts per branch, no values (slower)")
    sub.add_parser("switches", help="list the switches of the config: id, site, name, address (for scripts)")
    serve = sub.add_parser("serve", help="run the web app and background polling")
    serve.add_argument("--log-file", help="also write the log to this file")
    pw = sub.add_parser("passwd", help="add/change (bcrypt) or delete a local user")
    pw.add_argument("username")
    pw.add_argument("--file", help="htpasswd file (default: auth.htpasswd from config)")
    pw.add_argument("--delete", action="store_true")
    o = sub.add_parser("otp-reset", help="forget a user's one-time password (lost phone); it is set up again at the next login")
    o.add_argument("username")
    o.add_argument("--source", default="htpasswd", choices=["local", "htpasswd", "ldap"],
                   help="where the user comes from (default htpasswd; local = created in the web UI)")
    st = sub.add_parser("settings", help="settings of the web UI: show, import KEY... from config.yaml, reset to config.yaml")
    st.add_argument("action", choices=["show", "import", "reset"])
    st.add_argument("keys", nargs="*", help="e.g. snmp_defaults discovery auth.ldap")
    b = sub.add_parser("backup", help="encrypted backup: run, verify FILE, extract FILE DIR, list")
    b.add_argument("action", choices=["run", "verify", "extract", "list", "schedule", "check-password"])
    b.add_argument("--if-due", action="store_true", help="run: only if the schedule says so (used by the timer)")
    b.add_argument("file", nargs="?")
    b.add_argument("dir", nargs="?")
    b.add_argument("--pre-upgrade-dir", help="run: only into this directory, named ...-pre-upgrade")
    b.add_argument("--password-file", help="verify/extract: another password file")
    b.add_argument("--ask", action="store_true", help="verify/extract: ask for the password")
    args = ap.parse_args(argv)

    _refuse_root()
    logging.basicConfig(level=args.log_level.upper(),
                        format=LOG_FORMAT)
    if getattr(args, "log_file", None):
        _log_to_file(args.log_file)
    if args.cmd == "passwd" and args.file:
        return cmd_passwd(None, args)
    cmds = {"check-config": cmd_check_config, "poll": cmd_poll, "show": cmd_show, "diag": cmd_diag, "switches": cmd_switches,
            "serve": cmd_serve, "passwd": cmd_passwd, "otp-reset": cmd_otp_reset,
            "backup": cmd_backup, "settings": cmd_settings}
    try:
        # "settings" must work when the stored settings are what is broken
        cfg = None if args.cmd == "settings" else settings.load(args.config)
        return cmds[args.cmd](cfg, args)
    except (OSError, config.ConfigError, ValueError, TypeError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
