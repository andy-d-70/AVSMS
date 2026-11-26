"""Command line entry point.

  python -m switch_overview check-config  [--config FILE]
  python -m switch_overview poll [SWITCH_ID ...] [--config FILE]
  python -m switch_overview show SWITCH_ID [--config FILE]
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time

from . import config, demo, snmp
from .poller import Poller
from .store import Store


def _refuse_root() -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.exit("Refusing to run as root. Run switch-overview as an unprivileged user.")


def _backend(cfg: config.AppCfg):
    return demo.poll_switch if cfg.demo else snmp.poll_switch


def cmd_check_config(cfg: config.AppCfg, _args) -> int:
    n = len(cfg.all_switches())
    print(f"OK: {len(cfg.sites)} site(s), {n} switch(es), "
          f"poll every {cfg.poll_interval_s / 60:g} min, demo={cfg.demo}")
    for site in cfg.sites:
        print(f"  {site.id}: {site.name} ({len(site.switches)} switches)")
        for sw in site.switches:
            print(f"    {sw.id}: {sw.name} [{sw.host}]")
    return 0


def cmd_poll(cfg: config.AppCfg, args) -> int:
    targets = [cfg.switch(i) for i in args.switch_ids] if args.switch_ids else cfg.all_switches()
    if None in targets:
        print("unknown switch id; see check-config", file=sys.stderr)
        return 2
    store = Store(cfg.database)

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


def cmd_show(cfg: config.AppCfg, args) -> int:
    sw = cfg.switch(args.switch_id)
    if not sw:
        print("unknown switch id; see check-config", file=sys.stderr)
        return 2
    store = Store(cfg.database)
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
        nb = (p.get("lldp") or {}).get("sys_name", "")
        print(f"{p['port']:>4} {p['oper']:5} {utg[:18]:18} {tg[:30]:30} {p['alias']} {nb}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="switch_overview",
                                 description="Read-only VLAN/port overview for NETGEAR AV switches")
    ap.add_argument("--config", default=os.environ.get("SWITCH_OVERVIEW_CONFIG",
                                                       "/etc/switch-overview/config.yaml"))
    ap.add_argument("--log-level", default="warning")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config", help="validate the config file")
    p = sub.add_parser("poll", help="poll switches now and store the result")
    p.add_argument("switch_ids", nargs="*")
    s = sub.add_parser("show", help="print stored data of one switch")
    s.add_argument("switch_id")
    args = ap.parse_args(argv)

    _refuse_root()
    logging.basicConfig(level=args.log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        cfg = config.load(args.config)
    except (OSError, config.ConfigError, ValueError, TypeError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    return {"check-config": cmd_check_config, "poll": cmd_poll, "show": cmd_show}[args.cmd](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
