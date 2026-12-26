#!/usr/bin/env python3
"""Build the static demo: the real web UI on made-up data, without any server code.

Runs the app once on config.demo.yaml, records its answers and writes a folder of
plain files for any web server. Needs requirements-dev.txt.

    python tools/build_demo.py [OUTPUT_DIR]        # default: dist/demo
"""
from __future__ import annotations

import json
import urllib.parse
import logging
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bcrypt                                           # noqa: E402
import yaml                                             # noqa: E402
from fastapi.testclient import TestClient               # noqa: E402

from switch_overview import baseline, config, demo      # noqa: E402
from switch_overview.store import Store                 # noqa: E402
from switch_overview.web import create_app              # noqa: E402

STATIC = ROOT / "switch_overview" / "static"
USER = "demo"
CORE = "broadcast-core"                                 # centre of the demo network
FOUND = [("203.0.113.21", "ptz-camera-1", "stage-left", 3), ("203.0.113.34", "amp-rack", "foh-rack", 2),
         ("203.0.113.57", "touch-panel-lobby", "floor-1", 7)]


def settings(tmp: Path) -> config.AppCfg:
    raw = yaml.safe_load((ROOT / "config.demo.yaml").read_text())
    password = secrets.token_urlsafe(16)                # only for this build run
    (tmp / "htpasswd").write_text(f"{USER}:{bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()}\n")
    raw.update(database=str(tmp / "demo.db"), admins=[USER],
               discovery={"users": [USER], "networks": ["203.0.113.0/24"]},
               auth={"htpasswd": str(tmp / "htpasswd"), "idle_minutes": 0, "otp": "off"})     # no banner for visitors
    raw["web"].update(allowed_clients=["192.0.2.50"], secure_cookies=False)
    raw["sites"][0]["routers"] = [{"name": "Gateway A", "host": "192.0.2.9"}, {"name": "Gateway B", "host": "192.0.2.10"}]
    cfg = config.parse(raw)
    cfg.demo_password = password
    return cfg


def poller(cfg: config.AppCfg):
    """The demo data, plus uplinks to one core switch so that the map shows a network."""
    others = [sw for sw in cfg.all_switches() if sw.id != CORE and sw.kind == "switch" and not sw.host.endswith(".99")]
    core = cfg.switch(CORE)

    def link(port: dict, to, port_id: str) -> None:
        port.update(oper="up", stp="forwarding", speed=10000, alias="Uplink", pvid=40, untagged=[40],
                    tagged=[10, 11, 20, 30, 50],
                    neighbors=[{"sys_name": to.name.replace(" ", "-"), "port_desc": port_id,
                                "port_id": port_id, "address": to.host}])

    def router(sw) -> dict:                             # a VRRP pair: both hold the same virtual address
        last = sw.host.rsplit(".", 1)[1]
        return {"sys": {"name": sw.name, "descr": "RouterOS (demo)"}, "model": "RouterOS", "kind": "router", "interfaces": [
            {"name": "ether1", "type": "ether", "oper": "up", "speed": 1000},
            {"name": "ether2", "type": "ether", "oper": "up", "speed": 1000},       # to the standby port of the core
            {"name": "vlan30", "type": "vlan", "comment": "office", "vlan": 30, "ips": [f"198.51.100.{last}/24"]},
            {"name": "vrrp30", "type": "vrrp", "mac": "00:00:5e:00:01:1e", "ips": ["198.51.100.254/32"]}]}

    async def poll(sw):
        if sw.kind == "router":
            return router(sw)
        snap = await demo.poll_switch(sw)
        ports = snap["ports"]
        if sw.id == CORE:
            gateways = [r for r in cfg.all_switches() if r.kind == "router"]
            for port, other in zip(ports, others + gateways):
                link(port, other, "vrrp30" if other.kind == "router" else "uplink")     # RouterOS names a virtual one
            for port in ports[len(others) + len(gateways):][:1]:         # where the second router waits: it says nothing
                port.update(oper="up", stp="forwarding", speed=10000, alias="Router standby", pvid=40, untagged=[40], tagged=[30], neighbors=[])
        elif sw in others:
            link(ports[-1], core, f"0/{others.index(sw) + 1}")
            ports[-1]["stpx"] = {"root_port": True}                      # the way to the core
            if sw.id == "stage-left":
                ports[3].update(oper="up", stp="forwarding", speed=1000, alias="Access point", pvid=40, untagged=[40], tagged=[10, 30],
                                neighbors=[{"sys_name": "wifi-stage", "port_desc": "eth0", "address": "203.0.113.77",
                                            "ap": True}])
            if sw.id == "foh-rack":                                      # a switch that is not added in the program
                ports[4].update(oper="up", stp="forwarding", speed=1000, alias="Lighting switch", pvid=50, untagged=[50], tagged=[],
                                neighbors=[{"sys_name": "lighting-switch", "port_desc": "port 1",
                                            "address": "203.0.113.90", "bridge": True}])
        return snap

    return poll


def record(cfg: config.AppCfg) -> dict:
    """Every answer the UI may ask for, keyed by path."""
    app = create_app(cfg, poll_fn=poller(cfg))
    answers: dict[str, object] = {}
    with TestClient(app, client=("192.0.2.50", 1)) as client:
        def get(path: str, keep: bool = True):
            reply = client.get(path)
            reply.raise_for_status()
            if keep:
                answers[path] = reply.json()
            return reply.json()

        client.post("/api/login", json={"username": USER, "password": cfg.demo_password}).raise_for_status()
        ids = [sw.id for sw in cfg.all_switches()]
        deadline = time.monotonic() + 30
        while True:                                     # opening a switch polls it in the background
            states = [get(f"/api/switches/{i}", keep=False) for i in ids]
            if all(not s["refreshing"] and (s["last_poll"] or s["error"]) for s in states):
                break
            if time.monotonic() > deadline:
                raise RuntimeError("the demo switches did not finish polling")
            time.sleep(0.2)

        store = Store(cfg.database)
        for host, name, seen_on, port in FOUND:
            store.discovered_save(host, name, "M4250-10G2XF-PoE+", "M4250-10G2XF-PoE+ (demo)", seen_on, port,
                                  seen_on, time.time(), f"{name}.example.org", True)

        rack = store.rack_add("Rack A1", "", "Room 2, row 1", 12, "demo")
        store.rack_add("Rack A2", "", "Room 2, row 2", 42, "")
        for n, i in enumerate(ids[:3]):
            store.rack_assign(i, rack, 2 + n * 3, 2 if n == 0 else 1)
        def post(path: str, body: dict) -> None:
            client.post(path, json=body).raise_for_status()

        post("/api/router-pairs", {"router_id": "gateway-a", "backup_id": "gateway-b"})
        core = get(f"/api/switches/{CORE}", keep=False)["data"]["ports"]
        behind = {n.get("switch_id"): p["port"] for p in core for n in p["neighbors"]}
        for router, port_name, port in (("gateway-a", "ether1", behind["gateway-a"]),       # in use: the switch hears it
                                        ("gateway-a", "ether2", max(behind.values()) + 1)):         # standby
            post("/api/declared-links", {"router_id": router, "router_port": port_name, "switch_id": CORE, "switch_port": port})
        for text in ("Rehearsal on Friday from 14:00: please do not patch in the Main Hall.",
                     "New in this demo: patch ports, restart PoE, Locate and Dark mode (all simulated)."):
            post("/api/intercom/announce", {"to": "all", "name": "", "text": text})
        post("/api/baseline", {"site": "", "values": {"ntp": ["192.0.2.123"], "location": "Main building", "ssh": "on",
                                                       "telnet": "off", "tz_hours": "1", "summer_time": "EU"}})
        right = {"ntp": ["192.0.2.123"], "location": "Main building", "ssh": "on", "telnet": "off", "tz_hours": "1", "summer_time": "EU"}
        read = {i: {"at": time.time(), "found": {**right, "tz_name": "CET"}} for i in ids if i not in ("gateway-a", "gateway-b")}
        read["stage-left"]["found"].update(telnet="on", location="")       # something to look at
        read["foh-rack"]["found"].update(ntp=["192.0.2.7"])
        Store(cfg.database).settings_set({baseline.RESULTS: json.dumps(read)})   # the demo has no switch to read
        for i in ids:
            get(f"/api/switches/{i}")
            get(f"/api/switches/{i}/devices")
        for path in ("/api/me", "/api/sites", "/api/devices", "/api/discovered", "/api/users", "/api/vlans", "/api/login-page", "/api/roles", "/api/mail", "/api/scan", "/api/health", "/api/status", "/api/arp-sources", "/api/security", "/api/inventory", "/api/inventory/devices", "/api/racks", "/api/security/features", "/api/settings", "/api/intercom", "/api/retention", "/api/routing", "/api/traps", "/api/writes", "/api/teams", "/api/setup", "/api/baseline", "/api/stp", "/api/stp/switches", "/api/stp/profile", "/api/api-user", "/api/vlan-links", "/api/events", "/api/journal?limit=500&who=&action=", "/api/syslog", "/api/options"):
            get(path)
        switches = [sw.id for sw in cfg.all_switches() if sw.kind == "switch"]
        for path in [f"{p}" for i in switches for p in (f"/api/port-limits/{i}", f"/api/switches/{i}/snmp")]:
            get(path)
        for sw in cfg.all_switches():
            if sw.kind == "router":
                get(f"/api/routers/{sw.id}/uplinks")
        get("/api/vendors")
        get("/api/vendors?by=maker&q=")
        for maker in answers["/api/vendors"]["vendors"]:                      # the lists of devices by maker
            word = urllib.parse.quote(maker['name'], safe="!*'()")
            for path in (f"/api/vendors?q={word}", f"/api/vendors?by=maker&q={word}&exact=1"):
                get(path)
        for site in ["", *(s.id for s in cfg.sites)]:
            get(f"/api/topology?site={site}")
        for vid in sorted({int(v) for i in ids for v in ((answers[f"/api/switches/{i}"]["data"] or {})
                                                         .get("vlans") or {})}):
            get(f"/api/vlans/{vid}")
    answers["/api/health"]["changes"] = 1                # else every heartbeat looks like a change
    answers["/api/syslog"]["proposed"] = "192.0.2.50"    # not the address of the building machine
    answers["/api/me"].update(can_change_password=False, setup_pending=False)     # open on the sites, not the setup
    return answers


def build(out: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        answers = record(settings(Path(tmp)))
    (out / "static").mkdir(parents=True, exist_ok=True)
    for f in STATIC.iterdir():
        if f.suffix in (".js", ".css"):
            shutil.copy(f, out / "static" / f.name)
    shutil.copy(ROOT / "tools" / "demo.js", out / "static" / "demo.js")
    data = json.dumps({"built": time.time(), "answers": answers}, separators=(",", ":"))
    (out / "static" / "demo-data.js").write_text(f"window.DEMO = {data};\n")
    html = (STATIC / "index.html").read_text().replace('"/static/', '"static/')     # works in any folder
    marker = '<script src="static/names.js" defer></script>'
    if marker not in html:
        raise RuntimeError("index.html changed: adjust the marker in build_demo.py")
    html = html.replace(marker, '<script src="static/demo-data.js" defer></script>\n'
                                '<script src="static/demo.js" defer></script>\n' + marker)
    (out / "index.html").write_text(html)


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "demo"
    build(target)
    print(f"demo written to {target} - copy its content to a web server")
