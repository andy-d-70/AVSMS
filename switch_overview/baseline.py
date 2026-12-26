"""Switch baseline: administrators say how a switch should be set; the switches are read in the background and the
differences listed. Corrections need writing to be switched on for the switch (writes.py: SNMPv3 with authentication and
encryption) AND, separately, corrections to be allowed for it here (a decision of its own): the permission to
restart a PoE port does not include changing a switch's configuration.

Reading uses the switch's polling credential. Management address, mask, gateway and VLAN are only ever compared,
never written. Objects from the published NETGEAR MIBs; apart from SSH on/off NOT verified on hardware.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

from . import config, snmp, writes

log = logging.getLogger("switch_overview.baseline")

KEY, RESULTS, ACCEPTED, ALLOWED = "baseline", "baseline_results", "baseline_accepted", "baseline_writes"
RECEIVER = "syslog_receiver"                     # the app as syslog host, see syslogin.py
EVERY_S, TICK_S, FIRST_S, MAX_LIST, SYSLOG_PORT, TLS_PORT = 86400, 3600, 90, 8, 514, 6514

NG = "1.3.6.1.4.1.4526.10."
ON_OFF = {1: "on", 2: "off"}
SYSLOG_ON = NG + "14.1.4.1.0"
LOG_HOST = NG + "14.1.4.5.1."                 # .2 address type, .3 address, .4 port, .7 row status, .8 TLS (1 on)
NTP = NG + "168.1.1.8.1."                     # .2 address type, .3 address, .11 row status
DNS_STATUS = NG + "37.1.2.1.1.3"              # index: address type, length, address
SSH_KEYS = NG + "11.2.6.0"
SAVE = NG + "1.3.1.0"
KEY_SETS = {1: {"dsa"}, 2: {"rsa"}, 3: {"dsa", "rsa"}, 4: set(), 5: {"ecdsa"}, 6: {"dsa", "rsa", "ecdsa"},
            7: {"rsa", "dsa"}, 8: {"rsa", "ecdsa"}, 9: {"dsa", "ecdsa"}}
YES_NO = {1: "yes", 2: "no"}

# name -> label, oid, kind, what can be chosen or typed, whether it can be corrected
FIELDS: dict[str, dict[str, Any]] = {
    "syslog_on": {"label": "Syslog", "oid": SYSLOG_ON, "kind": "choice", "map": ON_OFF, "write": True},
    "syslog_hosts": {"label": "Syslog servers", "kind": "list", "write": True},
    "ntp": {"label": "NTP servers", "kind": "list", "write": True},
    "dns": {"label": "DNS servers", "kind": "list", "write": False},   # until the byte order is tested
    "domain": {"label": "DNS domain", "oid": NG + "37.1.1.2.0", "kind": "text", "write": True},
    "tz_hours": {"label": "Time zone: hours", "oid": NG + "42.2.1.0", "kind": "int", "range": (-12, 13), "write": True},
    "tz_minutes": {"label": "Time zone: minutes", "oid": NG + "42.2.2.0", "kind": "int", "range": (0, 59), "write": True},
    "tz_name": {"label": "Time zone: name", "oid": NG + "42.2.3.0", "kind": "text", "write": False,
                "show": True},               # only a label: the clock follows offset and summer time
    "summer_time": {"label": "Summer time", "oid": NG + "42.3.1.0", "kind": "choice", "write": True,
                    "map": {0: "none", 1: "recurring", 2: "EU", 3: "USA", 4: "once", 5: "Australia"}},
    "location": {"label": "Location", "oid": "1.3.6.1.2.1.1.6.0", "kind": "text", "write": True},
    "contact": {"label": "Contact", "oid": "1.3.6.1.2.1.1.4.0", "kind": "text", "write": True},
    "netmask": {"label": "Management subnet mask", "oid": NG + "1.2.3.2.0", "kind": "ip", "write": False},
    "gateway": {"label": "Management gateway", "oid": NG + "1.2.3.3.0", "kind": "ip", "write": False},
    "mgmt_vlan": {"label": "Management VLAN", "oid": NG + "1.2.3.11.0", "kind": "int", "range": (1, 4094), "write": False},
    "addressing": {"label": "Management address by", "oid": NG + "1.2.3.7.0", "kind": "choice", "write": False,
                   "map": {1: "static", 2: "BootP", 3: "DHCP"}},
    "ssh": {"label": "SSH", "oid": NG + "11.2.1.0", "kind": "choice", "map": ON_OFF, "write": True},
    "telnet": {"label": "Telnet", "oid": NG + "1.2.1.2.3.0", "kind": "choice", "map": ON_OFF, "write": True},
    "ecdsa_key": {"label": "SSH ECDSA key", "kind": "choice", "map": YES_NO, "write": False},
    "dsa_key": {"label": "SSH DSA key", "kind": "choice", "map": YES_NO, "write": False},
}
LABEL = r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
MANAGEMENT = ("netmask", "gateway", "mgmt_vlan", "addressing")
HOST = re.compile(rf"^(?=.{{1,253}}$){LABEL}(\.{LABEL})*$")     # labels joined by single dots


# --- the baseline ----------------------------------------------------------------
def _address(value: str) -> str:
    """An IP address or a host name, written one way."""
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if not HOST.match(value) or re.fullmatch(r"[0-9.]+", value):
            raise ValueError(f"'{value}' is not an address or a name") from None
        return value.lower()


def _server(value: str) -> str:
    """'host[:port] [udp|tls]' of a syslog server -> 'host:port udp' or 'host:port tls'.
    The switches send UDP, or TLS (over TCP); plain TCP is not offered by them."""
    *first, mode = value.lower().split()
    if mode not in ("udp", "tls"):
        if mode == "tcp" or len(first):
            raise ValueError(f"'{value}': the transport is udp or tls (plain TCP is not offered by the switches)")
        first, mode = [mode], "udp"
    if len(first) != 1:
        raise ValueError(f"'{value}': write address:port and then udp or tls")
    host, port = first[0], str(TLS_PORT if mode == "tls" else SYSLOG_PORT)
    if m := re.fullmatch(r"\[(.+)\](?::(\d+))?|([^:]+):(\d+)", host):
        host, port = m.group(1) or m.group(3), m.group(2) or m.group(4) or port
    if not 1 <= int(port) <= 65535:
        raise ValueError(f"'{value}': the port is 1-65535")
    return f"{_address(host)}:{int(port)} {mode}"


def clean(values: dict[str, Any]) -> dict[str, Any]:
    """What was typed -> what is stored; empty entries are left out (= not checked). Raises ValueError."""
    out: dict[str, Any] = {}
    for name, value in values.items():
        field = FIELDS.get(name)
        if not field:
            raise ValueError(f"unknown setting '{name}'")
        if field.get("show"):               # shown from the switch, never part of a baseline
            continue
        if field["kind"] == "list":
            if not isinstance(value, list):
                raise ValueError(f"{field['label']}: a list is needed")
            items = [str(v).strip() for v in value if str(v).strip()]
            items = [_server(v) if name == "syslog_hosts" else _address(v) for v in items]
            if name == "dns":
                for v in items:
                    ipaddress.ip_address(v)
            if len(items) > MAX_LIST:
                raise ValueError(f"{field['label']}: at most {MAX_LIST}")
            if items:
                out[name] = list(dict.fromkeys(items))
            continue
        text = str(value).strip()
        if not text:
            continue
        if field["kind"] == "int":
            low, high = field["range"]
            if not re.fullmatch(r"-?\d+", text) or not low <= int(text) <= high:
                raise ValueError(f"{field['label']}: {low} to {high}")
            text = str(int(text))
        elif field["kind"] == "choice" and text not in field["map"].values():
            raise ValueError(f"{field['label']}: {', '.join(field['map'].values())}")
        elif field["kind"] == "ip":
            text = str(ipaddress.IPv4Address(text))
            if name == "netmask" and not re.fullmatch(r"1+0*", f"{int(ipaddress.IPv4Address(text)):032b}"):
                raise ValueError(f"'{text}' is not a subnet mask")
        elif name == "domain" and not HOST.match(text):
            raise ValueError(f"'{text}' is not a domain name")
        elif field["kind"] == "text" and (len(text) > 64 or not text.isascii() or not text.isprintable()):
            raise ValueError(f"{field['label']}: up to 64 plain characters")
        out[name] = text
    return out


def load(values: dict[str, str], key: str = KEY) -> dict[str, Any]:
    try:
        stored = json.loads(values.get(key) or "{}")
    except ValueError:
        stored = {}
    return stored if isinstance(stored, dict) else {}


FIRST_PROFILE, MAX_PROFILES = "Default", 20


def normal(base: dict[str, Any]) -> dict[str, Any]:
    """The stored baselines in today's shape: named ones, the default among them, who uses which, and what a site
    replaces. What older versions stored as "global" is the baseline "Default"."""
    profiles = base.get("profiles") or {FIRST_PROFILE: base.get("global") or {}}
    default = base.get("default") if base.get("default") in profiles else next(iter(profiles))
    return {"profiles": profiles, "default": default, "sites": base.get("sites") or {}, "assign": base.get("assign") or {}}


def used(base: dict[str, Any], sites: list[str], switch_id: str = "") -> str:
    """The name of the baseline for a switch: its own choice, else the nearest site's, else the default."""
    base = normal(base)
    for key in (f"switch:{switch_id}", *(f"site:{s}" for s in reversed(sites))):
        if base["assign"].get(key) in base["profiles"]:
            return base["assign"][key]
    return base["default"]


def wanted(baseline: dict[str, Any], sites: list[str], switch_id: str = "") -> dict[str, Any]:
    """The baseline for a switch; sites: its site and the parents, the outermost first. The nearer one wins."""
    out = dict(normal(baseline)["profiles"][used(baseline, sites, switch_id)])
    for sid in sites:
        out.update((baseline.get("sites") or {}).get(sid) or {})
    return out


def compare(want: dict[str, Any], found: dict[str, Any], accepted: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per checked setting. state: ok, differs, extra, unreadable, accepted, shown."""
    rows = []
    for name, field in FIELDS.items():
        if field.get("show"):               # listed beside the other time zone entries, never a difference
            if found.get(name) is not None and any(k in want for k in ("tz_hours", "tz_minutes", "summer_time")):
                rows.append({"item": name, "label": field["label"], "want": "", "have": found[name], "fix": False, "state": "shown"})
            continue
        if name not in want:
            continue
        have, expected = found.get(name), want[name]
        row = {"item": name, "label": field["label"], "want": expected, "have": have, "fix": False}
        if have is None:
            row["state"] = "unreadable"
        elif field["kind"] == "list":
            row["missing"] = [v for v in expected if v not in have]
            row["extra"] = [v for v in have if v not in expected]
            row["state"] = "differs" if row["missing"] else "extra" if row["extra"] else "ok"
        else:
            same = have.casefold() == expected.casefold() if name == "domain" else have == expected
            row["state"] = "ok" if same else "differs"
        if row["state"] in ("differs", "extra"):
            row["fix"] = field["write"]
            note = accepted.get(name)
            if note and note.get("have") == have:          # accepted as long as the switch says the same
                row.update(state="accepted", comment=note.get("comment", ""), by=note.get("by", ""), fix=False)
        rows.append(row)
    return rows


def receiver_entry(values: dict[str, str]) -> str:
    """The app itself as a syslog server, while its receiver is on."""
    set_ = load(values, RECEIVER)
    return f"{set_['address']}:{set_['port']} udp" if set_.get("enabled") and set_.get("address") else ""


def expected(base: dict[str, Any], sites: list[str], values: dict[str, str], switch_id: str = "") -> dict[str, Any]:
    """What a switch should say: the baseline, with the app added to the syslog servers while it receives."""
    want = wanted(base, sites, switch_id)
    if (mine := receiver_entry(values)) and mine not in want.get("syslog_hosts", []):
        want["syslog_hosts"] = [*want.get("syslog_hosts", []), mine]
    return want


# --- reading ---------------------------------------------------------------------
def _host_text(kind: Any, raw: Any) -> str:
    if isinstance(raw, bytes) and len(raw) == 4 and kind == 1:
        return str(ipaddress.IPv4Address(raw))
    if isinstance(raw, bytes) and len(raw) == 16 and kind == 2:
        return str(ipaddress.IPv6Address(raw))
    text = snmp.text(raw)
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return text.lower()


def _dns_text(index: str) -> str | None:
    """Index of the DNS server table: address type, length, address. Seen on a switch: an IPv4 address comes with
    its bytes in reverse order (so 192.0.2.53 reads 53.2.0.192); IPv6 is untested and taken as it is."""
    parts = [int(p) for p in index.split(".")]
    raw = bytes(parts[2:]) if len(parts) > 2 and parts[1] == len(parts) - 2 else b""
    if len(raw) == 4:
        raw = raw[::-1]
    return str(ipaddress.ip_address(raw)) if len(raw) in (4, 16) else None


def _syslog_row(host: str, tables: dict[str, dict[str, Any]], index: str) -> str:
    port = tables.get(LOG_HOST + "4", {}).get(index, SYSLOG_PORT)
    return f"{host}:{port} {'tls' if tables.get(LOG_HOST + '8', {}).get(index) == 1 else 'udp'}"


# The management address can sit on the network interface, the service port or a VLAN routing interface: what
# counts is the address the switch is polled at. 0.0.0.0 means "this one is not used", never a value.
IP_IF, IP_MASK = "1.3.6.1.2.1.4.20.1.2", "1.3.6.1.2.1.4.20.1.3"      # .{address}
VLAN_IF = NG + "2.2.5.1.2"                                          # .{vlan} -> ifIndex of its routing interface
# agentSwitchIpInterfaceTable, .{ifIndex}: how the address was set (1 manual, 2 DHCP), address, mask
RIF_METHOD, RIF_IP, RIF_MASK = NG + "2.2.3.1.2", NG + "2.2.3.1.3", NG + "2.2.3.1.4"
RIF_METHODS = {1: "static", 2: "DHCP"}
GATEWAYS = (NG + "1.2.3.3.0", NG + "2.2.2.0", NG + "1.2.4.3.0",     # network interface, IP default, service port
            "1.3.6.1.2.1.4.21.1.7.0.0.0.0")                         # the next hop of the default route
PORT_MASK = NG + "1.2.4.2.0"


def _ip(v: Any) -> str:
    text = str(ipaddress.IPv4Address(v)) if isinstance(v, bytes) and len(v) == 4 else snmp.text(v)
    return "" if text in ("", "0.0.0.0") else text


def management(scalars: dict[str, Any], tables: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Mask, gateway, VLAN and how the address was given, as far as the switch says them."""
    here = str(scalars.get("polled") or "")
    found: dict[str, str] = {}
    mask = _ip(tables.get(IP_MASK, {}).get(here))
    classic = _ip(scalars.get(FIELDS["netmask"]["oid"]))
    # the service port's mask is the management mask only where the service port is what is in use (its gateway is set)
    service = _ip(scalars.get(PORT_MASK)) if _ip(scalars.get(GATEWAYS[2])) else ""
    if mask or classic or service:
        found["netmask"] = mask or classic or service
    if gateway := next((g for oid in GATEWAYS if (g := _ip(scalars.get(oid)))), ""):
        found["gateway"] = gateway
    # the switch's own table of routing interfaces: the row that has the polled address says it all
    row = next((i for i, a in tables.get(RIF_IP, {}).items() if here and _ip(a) == here), None)
    if row is not None:
        if own_mask := _ip(tables.get(RIF_MASK, {}).get(row)):
            found["netmask"] = own_mask
        if (how := tables.get(RIF_METHOD, {}).get(row)) in RIF_METHODS:
            found["addressing"] = RIF_METHODS[how]
    ifindex = int(row) if row is not None and row.isdigit() else tables.get(IP_IF, {}).get(here)
    vlan = next((v for v, i in tables.get(VLAN_IF, {}).items() if ifindex is not None and i == ifindex), None)
    if vlan:                                        # a routing interface: the classic VLAN and protocol do not count
        found["mgmt_vlan"] = str(vlan)
    elif classic:
        if isinstance(v := scalars.get(FIELDS["mgmt_vlan"]["oid"]), int):
            found["mgmt_vlan"] = str(v)
        if (v := scalars.get(FIELDS["addressing"]["oid"])) in FIELDS["addressing"]["map"]:
            found["addressing"] = FIELDS["addressing"]["map"][v]
    elif not tables.get(IP_IF):
        # no address table to go by: the VLAN the switch names counts when it also has a routing interface
        v = scalars.get(FIELDS["mgmt_vlan"]["oid"])
        if isinstance(v, int) and str(v) in tables.get(VLAN_IF, {}):
            found["mgmt_vlan"] = str(v)
    return found


def decode(scalars: dict[str, Any], tables: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What the switch answered -> {setting: value}; a setting it says nothing about is left out."""
    found: dict[str, Any] = {}
    for name, field in FIELDS.items():
        v = scalars.get(field.get("oid", ""))
        if v is None or name in MANAGEMENT:
            continue
        if field["kind"] == "choice":
            if v in field["map"]:
                found[name] = field["map"][v]
        elif field["kind"] == "int":
            found[name] = str(v)
        elif field["kind"] == "ip":
            found[name] = str(ipaddress.IPv4Address(v)) if isinstance(v, bytes) and len(v) == 4 else snmp.text(v)
        else:
            found[name] = snmp.text(v)
    found.update(management(scalars, tables))
    keys = KEY_SETS.get(scalars.get(SSH_KEYS))
    if keys is not None:
        found["ecdsa_key"] = "yes" if "ecdsa" in keys else "no"
        found["dsa_key"] = "yes" if "dsa" in keys else "no"
    if not any(k.startswith(NG) and v is not None for k, v in scalars.items()):
        return found                    # no vendor objects at all: an empty table would say nothing
    for name, table, address in (("syslog_hosts", LOG_HOST, "3"), ("ntp", NTP, "3")):
        kinds = tables.get(table + "2", {})
        rows = []
        for index, raw in sorted(tables.get(table + address, {}).items()):
            host = _host_text(kinds.get(index), raw)
            if host:
                port = tables.get(LOG_HOST + "4", {}).get(index, SYSLOG_PORT)
                rows.append(_syslog_row(host, tables, index) if name == "syslog_hosts" else host)
        found[name] = rows
    found["dns"] = [t for i in sorted(tables.get(DNS_STATUS, {})) if (t := _dns_text(i))]
    return found


TABLES = (LOG_HOST + "2", LOG_HOST + "3", LOG_HOST + "4", LOG_HOST + "8", NTP + "2", NTP + "3", DNS_STATUS)



async def fetch(sw: config.SwitchCfg) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The raw answers of one switch (read only)."""
    try:
        s = snmp.Session(sw)
        await s.open()
        oids = [f["oid"] for f in FIELDS.values() if f.get("oid")] + [SSH_KEYS, PORT_MASK, *GATEWAYS[1:]]
        scalars: dict[str, Any] = {}
        for i in range(0, len(oids), 10):
            scalars.update(await s.get(oids[i:i + 10]))
        tables = {t: await s.walk(t, limit=64) for t in TABLES}
        for table in (IP_IF, IP_MASK, VLAN_IF, RIF_METHOD, RIF_IP, RIF_MASK):
            tables[table] = await s.walk(table, limit=512)
        try:                                        # the address it is polled at, also when the config has a name
            found_ip = await asyncio.get_running_loop().getaddrinfo(sw.host, None, family=socket.AF_INET)
            scalars["polled"] = found_ip[0][4][0]
        except OSError:
            pass
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(snmp.explain(exc)) from None
    return scalars, tables


async def read(sw: config.SwitchCfg) -> dict[str, Any]:
    return decode(*await fetch(sw))


# --- correcting ------------------------------------------------------------------
def _inet(host: str) -> tuple[int, bytes]:
    """InetAddressType and value: ipv4, ipv6 or a DNS name. The switches take the address as text, not packed
    (seen on hardware for IPv4: packed bytes are refused; IPv6 not tried)."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return 16, host.encode()
    return (1 if ip.version == 4 else 2), str(ip).encode()


def _requests(binds: list[tuple[str, Any]]) -> list[tuple[list[tuple[str, Any]], bool]]:
    """One step as the requests the switch accepts: [(binds, may be refused)]. A new row in the syslog or NTP
    table needs more than one (seen on hardware); everything else is sent as it is."""
    oid, value = binds[-1]
    if value == 4 and oid.startswith(LOG_HOST + "7."):
        # creating the row is answered with an error at times but leaves it behind; then type, address, the rest
        return [([binds[-1]], True)] + [([bind], False) for bind in binds[:-1]]
    if value == 4 and oid.startswith(NTP + "11."):
        return [(binds, False), ([(oid, 1)], False)]        # a new row is not in service until set to active
    return [(binds, False)]


def _free(used: set[int], highest: int) -> int:
    for i in range(1, highest + 1):
        if i not in used:
            used.add(i)
            return i
    raise ValueError("the table on the switch is full")


def plan(rows: list[dict[str, Any]], items: list[str], remove_extra: bool,
         tables: dict[str, dict[str, Any]], scalars: dict[str, Any],
         remove_syslog: bool = False) -> list[tuple[str, list[tuple[str, Any]]]]:
    """The writes for the chosen settings: [(what, [(oid, value)])], one request each.
    value: int, str, bytes, or ("unsigned", n). Raises ValueError where a write must not happen."""
    steps: list[tuple[str, list[tuple[str, Any]]]] = []
    by = {r["item"]: r for r in rows}
    for name in items:
        row = by.get(name)
        if not row or not row["fix"]:
            continue
        field, want = FIELDS[name], row["want"]
        if field["kind"] != "list":
            if name == "ssh" and want == "on" and not KEY_SETS.get(scalars.get(SSH_KEYS), set()) & {"rsa", "ecdsa"}:
                raise ValueError("SSH: the switch has no host key yet, create one first")
            if field["kind"] == "choice":
                value: Any = next(k for k, v in field["map"].items() if v == want)
            else:
                value = int(want) if field["kind"] == "int" else want
            steps.append((f"{field['label']}: {want}", [(field["oid"], value)]))
            continue
        # other syslog hosts are somebody else's monitoring: they go only when that is asked for by itself
        extra = row.get("extra", []) if (remove_syslog if name == "syslog_hosts" else remove_extra) else []
        base, status, highest = (LOG_HOST, "7", 64) if name == "syslog_hosts" else (NTP, "11", 8)
        used = {int(i) for i in tables.get(base + "3", {}) if i.isdigit()}
        for index, raw in tables.get(base + "3", {}).items():          # first the removals: they free places
            if not index.isdigit():
                continue
            host = _host_text(tables.get(base + "2", {}).get(index), raw)
            shown = _syslog_row(host, tables, index) if name == "syslog_hosts" else host
            # the same server with the other transport is replaced, also without "remove additional entries"
            replaced = name == "syslog_hosts" and shown.split()[0] in [v.split()[0] for v in row.get("missing", [])]
            if shown in extra or replaced:
                steps.append((f"remove {field['label']}: {shown}", [(f"{base}{status}.{index}", 6)]))     # destroy
                used.discard(int(index))
        for entry in row.get("missing", []):
            server, _, mode = entry.partition(" ")
            host, _, port = server.rpartition(":") if name == "syslog_hosts" else (entry, "", "")
            index = _free(used, highest)
            kind, raw = _inet(host)
            binds: list[tuple[str, Any]] = [(f"{base}2.{index}", kind), (f"{base}3.{index}", raw)]
            if name == "syslog_hosts":
                binds.append((f"{base}4.{index}", ("unsigned", int(port))))
                if mode == "tls":
                    binds.append((f"{base}8.{index}", 1))
            binds.append((f"{base}{status}.{index}", 4))
            steps.append((f"add {field['label']}: {entry}", binds))
    return steps


def _value(v: Any):
    if isinstance(v, tuple):
        return v2c.Gauge32(v[1])
    if isinstance(v, int):
        return v2c.Integer32(v)
    return v2c.OctetString(v.encode() if isinstance(v, str) else v)


async def send(sw: config.SwitchCfg, creds: dict[str, str], steps: list[tuple[str, list[tuple[str, Any]]]]) -> list[str]:
    """Writes the steps with the write user; -> what the switch refused."""
    failed = []
    await writes.warm(sw, creds)        # one harmless read: a kept session that went stale is replaced here
    async def ask(binds):
        link = await writes._link(sw, creds)
        async with link.lock:
            await link.ask(hl.set_cmd, *[hl.ObjectType(hl.ObjectIdentity(o), _value(v)) for o, v in binds])

    for what, binds in steps:
        requests = _requests(binds)
        for request, may_be_refused in requests:
            try:
                await ask(request)
            except ConnectionError as exc:
                if may_be_refused:
                    continue
                failed.append(f"{what}: {exc}")
                oid, value = binds[-1]
                if value == 4 and oid.startswith(LOG_HOST + "7."):
                    try:
                        await ask([(oid, 6)])               # do not leave a half-made row behind
                    except ConnectionError:
                        pass
                writes._drop(sw.id)
                break
    return failed


async def read_back(sw: config.SwitchCfg, creds: dict[str, str], oids: list[str]) -> list[Any]:
    """Reads with the write user: what was written, and that the switch still answers."""
    return await writes._exchange(sw, creds, oids, None)


# --- the debug log ---------------------------------------------------------------
# What was asked, what came back and what was written, kept in memory per switch for the popup. No credentials:
# only object numbers and values of settings pass through here.
LOG_LINES, LOG_ROWS = 1500, 40


def raw_text(v: Any) -> str:
    """An SNMP value as it came: text where it is text, else bytes in hex (4 bytes also as an address)."""
    if v is None:
        return "(no answer)"
    if isinstance(v, tuple):
        return str(v[1])
    if isinstance(v, bytes):
        shown = v.decode("ascii", "replace")
        if v and all(32 <= c < 127 for c in v):
            return f'"{shown}"'
        return "0x" + v.hex() + (f" ({ipaddress.IPv4Address(v)})" if len(v) == 4 else "")
    return snmp.text(str(v)) if isinstance(v, str) else str(v)


def described(scalars: dict[str, Any], tables: dict[str, dict[str, Any]]) -> list[str]:
    """Every value read, raw, and what was made of it."""
    names = {f["oid"]: f["label"] for f in FIELDS.values() if f.get("oid")}
    names.update({SSH_KEYS: "SSH host keys", PORT_MASK: "service port mask", GATEWAYS[1]: "IP default gateway",
                  GATEWAYS[2]: "service port gateway", GATEWAYS[3]: "next hop of the default route",
                  IP_IF: "address -> interface", IP_MASK: "address -> mask", VLAN_IF: "routing VLAN -> interface",
                  RIF_METHOD: "routing interface: address set by", RIF_IP: "routing interface: address", RIF_MASK: "routing interface: mask",
                  LOG_HOST + "2": "syslog address type", LOG_HOST + "3": "syslog address", LOG_HOST + "4": "syslog port",
                  LOG_HOST + "8": "syslog TLS", NTP + "2": "NTP address type", NTP + "3": "NTP address",
                  DNS_STATUS: "DNS servers"})
    lines = [f"read {names[o]} [{o}] = {raw_text(scalars.get(o))}" for o in names if o not in tables]
    for base, found in tables.items():
        lines.append(f"read table {names.get(base, base)} [{base}]: {len(found)} row(s)")
        lines += [f"    .{i} = {raw_text(v)}" for i, v in list(found.items())[:LOG_ROWS]]
    lines.append(f"polled address: {scalars.get('polled') or '(unknown)'}")
    lines += [f"result {FIELDS[k]['label']}: {', '.join(v) if isinstance(v, list) else v}"
              for k, v in decode(scalars, tables).items()]
    return lines


# --- running ---------------------------------------------------------------------
class Checker:
    """Keeps what each switch answered; writes to the database only when that changes."""

    def __init__(self, state: dict[str, Any], cfg: config.AppCfg, fetch_io, send_io, read_io=None):
        self.state, self.cfg, self.fetch_io, self.send_io, self.read_io = state, cfg, fetch_io, send_io, read_io
        self.writing: dict[str, asyncio.Lock] = {}      # one correction per switch at a time
        self.times: dict[str, float] = {}
        self.errors: dict[str, str] = {}
        self.lock = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.manual: asyncio.Task | None = None
        self.logs: dict[str, dict[str, Any]] = {}

    def start_log(self, sid: str) -> None:
        self.logs[sid] = {"lines": [], "running": True, "since": time.time()}

    def note(self, sid: str, *lines: str) -> None:
        """Adds to the log of a running action; without one nothing is kept."""
        entry = self.logs.get(sid)
        if entry and entry["running"] and len(entry["lines"]) < LOG_LINES:
            now = time.strftime("%H:%M:%S")
            entry["lines"] += [f"{now}  {line}" for line in lines]

    def end_log(self, sid: str) -> None:
        if sid in self.logs:
            self.logs[sid]["running"] = False

    def switches(self) -> list[config.SwitchCfg]:
        return [s for s in self.cfg.all_switches() if s.kind == "switch" and s.id not in self.cfg.disabled]

    def sites_of(self, sw: config.SwitchCfg) -> list[str]:
        site = self.cfg.site(sw.site_id)
        return [i for i in (getattr(site, "parent", None), sw.site_id) if i]

    def rows(self, sw: config.SwitchCfg, values: dict[str, str], parsed: tuple | None = None) -> list[dict[str, Any]]:
        base, results, accepted = parsed or (load(values), load(values, RESULTS), load(values, ACCEPTED))
        found = (results.get(sw.id) or {}).get("found")
        if found is None:
            return []
        return compare(expected(base, self.sites_of(sw), values, sw.id), found, accepted.get(sw.id) or {})

    async def check(self, sw: config.SwitchCfg) -> tuple[dict, dict] | None:
        """Reads one switch and keeps the answer; -> the raw answers, None when it did not answer."""
        store = self.state["store"]
        self.times[sw.id] = time.time()
        self.note(sw.id, f"reading {sw.name} ({sw.host}) with the polling access")
        try:
            scalars, tables = await self.fetch_io(sw)
        except Exception as exc:
            self.errors[sw.id] = str(exc) or type(exc).__name__
            self.note(sw.id, f"no answer: {self.errors[sw.id]}")
            return None
        self.note(sw.id, *described(scalars, tables))
        self.errors.pop(sw.id, None)
        async with self.lock:
            values = await asyncio.to_thread(store.settings_get)
            results = load(values, RESULTS)
            before = results.get(sw.id) or {}
            found = decode(scalars, tables)
            accepted = load(values, ACCEPTED).get(sw.id) or {}
            rows = compare(expected(load(values), self.sites_of(sw), values, sw.id), found, accepted)
            differs = sorted(r["item"] for r in rows if r["state"] == "differs")
            if found != before.get("found") or differs != before.get("differs"):
                new = [FIELDS[i]["label"] for i in differs if i not in (before.get("differs") or [])]
                if new:
                    await asyncio.to_thread(store.message_add, {
                        "kind": "system", "topic": "baseline", "switch_id": sw.id,
                        "text": f"differs from the baseline: {', '.join(new)}"[:300]})
                results[sw.id] = {"found": found, "differs": differs, "at": time.time()}
                await asyncio.to_thread(store.settings_set, {RESULTS: json.dumps(results)})
        return scalars, tables

    async def check_all(self, older_than: float = 0) -> None:
        for sw in self.switches():
            if time.time() - self.times.get(sw.id, 0) >= older_than:
                try:
                    await self.check(sw)
                except Exception:
                    log.exception("baseline check of %s", sw.id)

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_S)
        while True:
            if load(await asyncio.to_thread(self.state["store"].settings_get)):
                await self.check_all(EVERY_S - TICK_S / 2)
            await asyncio.sleep(TICK_S)

    async def start(self) -> None:
        if not self.cfg.demo:
            self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        tasks = [t for t in (self.task, self.manual) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class Baseline(BaseModel):
    site: str = Field("", max_length=255)               # "" = a named baseline, else what this site replaces
    profile: str = Field("", max_length=40)             # "" = the default one
    values: dict[str, str | list[str]] = Field(max_length=64)
    model_config = {"extra": "forbid"}


class Profile(BaseModel):
    action: str = Field(pattern="^(add|copy|rename|delete|default)$")
    name: str = Field(min_length=1, max_length=40)
    to: str = Field("", max_length=40)                  # copy, rename: the new name
    model_config = {"extra": "forbid"}


class Assign(BaseModel):
    kind: str = Field(pattern="^(site|switch)$")
    id: str = Field(max_length=255)
    name: str = Field("", max_length=40)                # "": no own choice
    model_config = {"extra": "forbid"}


class Check(BaseModel):
    switch_id: str = Field("", max_length=255)
    model_config = {"extra": "forbid"}


class Accept(BaseModel):
    switch_id: str = Field(max_length=255)
    item: str = Field(max_length=40)
    comment: str = Field("", max_length=200)
    accept: bool = True
    model_config = {"extra": "forbid"}


class AcceptAll(BaseModel):
    switch_id: str = Field(max_length=255)
    comment: str = Field("", max_length=200)
    model_config = {"extra": "forbid"}


class Apply(BaseModel):
    switch_id: str = Field(max_length=255)
    items: list[str] = Field(min_length=1, max_length=40)
    remove_extra: bool = False
    remove_syslog: bool = False                         # also syslog servers that are not in the baseline
    ssh_login_checked: bool = False                     # Telnet is only switched off after this
    model_config = {"extra": "forbid"}


class Allow(BaseModel):
    switch_id: str = Field(max_length=255)
    allowed: bool
    model_config = {"extra": "forbid"}


class Save(BaseModel):
    switch_id: str = Field(max_length=255)
    model_config = {"extra": "forbid"}


def register(app: FastAPI, state: dict[str, Any], cfg: config.AppCfg, admin, same_origin) -> None:
    run = asyncio.to_thread
    saving = asyncio.Lock()

    def switch(sid: str) -> config.SwitchCfg:
        sw = cfg.switch(sid)
        if not sw or sw.kind != "switch":
            raise HTTPException(404, "unknown switch")
        return sw

    async def ready(sid: str):
        try:
            sw, creds = await state["poe"].ready(sid)    # the same rules as for every write
        except writes.Refused as exc:
            raise HTTPException(exc.code, exc.text) from None
        if load(await run(state["store"].settings_get), ALLOWED).get(sid) != sw.host:
            raise HTTPException(403, "corrections are not allowed for this switch")
        return sw, creds

    @app.post("/api/baseline/allow", dependencies=[Depends(same_origin)])
    async def allow(body: Allow, request: Request, user=Depends(admin)):
        sw = switch(body.switch_id)
        async with saving:
            allowed = load(await run(state["store"].settings_get), ALLOWED)
            if body.allowed:
                allowed[sw.id] = sw.host                  # for this address only
            else:
                allowed.pop(sw.id, None)
            await run(state["store"].settings_set, {ALLOWED: json.dumps(allowed) if allowed else ""})
        request.state.journal_detail = f"{sw.id}: {'on' if body.allowed else 'off'}"
        return {"allowed": body.allowed}

    @app.get("/api/baseline")
    async def shown(user=Depends(admin)):
        checker = state["baseline"]
        values = await run(state["store"].settings_get)
        may_write = writes.load(values)
        allowed = load(values, ALLOWED)
        parsed = (load(values), load(values, RESULTS), load(values, ACCEPTED))
        switches = []
        for sw in checker.switches():
            site = cfg.site(sw.site_id)
            switches.append({"id": sw.id, "name": sw.name, "site": cfg.label(site) if site else "",
                             "checked": checker.times.get(sw.id), "error": checker.errors.get(sw.id),
                             "writable": may_write["switches"].get(sw.id) == sw.host and (bool(may_write["sealed"]) or writes.own_credentials(sw) is not None),
                             "allowed": allowed.get(sw.id) == sw.host, "rows": checker.rows(sw, values, parsed),
                             "profile": used(parsed[0], checker.sites_of(sw), sw.id),
                             "own_profile": normal(parsed[0])["assign"].get(f"switch:{sw.id}", "")})
        fields = [{"name": n, "label": f["label"], "kind": f["kind"], "write": f["write"],
                   "choices": list(f["map"].values()) if f["kind"] == "choice" else None} for n, f in FIELDS.items() if not f.get("show")]
        return {"fields": fields, "baseline": normal(load(values)), "sites": [{"id": s.id, "name": cfg.label(s)} for s in cfg.sites],
                "switches": switches, "running": bool(checker.manual and not checker.manual.done()), "demo": cfg.demo,
                "receiver": receiver_entry(values)}

    @app.post("/api/baseline", dependencies=[Depends(same_origin)])
    async def save_baseline(body: Baseline, request: Request, user=Depends(admin)):
        if body.site and not cfg.site(body.site):
            raise HTTPException(404, "unknown site")
        try:
            values = clean(body.values)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        async with saving:
            stored = normal(load(await run(state["store"].settings_get)))
            if body.profile and body.profile not in stored["profiles"]:
                raise HTTPException(404, "unknown baseline")
            if body.site:
                sites = stored["sites"]
                sites[body.site] = values
                if not values:
                    del sites[body.site]
            else:
                stored["profiles"][body.profile or stored["default"]] = values
            await keep(stored)
        request.state.journal_detail = body.site or body.profile or "default"
        return {"values": values}

    async def keep(stored: dict[str, Any]) -> None:
        empty = list(stored["profiles"]) == [FIRST_PROFILE] and not any(stored["profiles"].values()) and not stored["sites"]
        await run(state["store"].settings_set, {KEY: "" if empty else json.dumps(stored)})

    @app.post("/api/baseline/profiles", dependencies=[Depends(same_origin)])
    async def profile(body: Profile, request: Request, user=Depends(admin)):
        async with saving:
            stored = normal(load(await run(state["store"].settings_get)))
            profiles, name, to = stored["profiles"], body.name.strip(), body.to.strip()
            if body.action != "add" and name not in profiles:
                raise HTTPException(404, "unknown baseline")
            new = name if body.action == "add" else to if body.action in ("copy", "rename") else ""
            if body.action in ("add", "copy", "rename"):
                if not new or not new.isprintable():
                    raise HTTPException(422, "a name is needed")
                if new.casefold() in {p.casefold() for p in profiles if not (body.action == "rename" and p == name)}:
                    raise HTTPException(409, "there is a baseline of this name already")
                if body.action != "rename" and len(profiles) >= MAX_PROFILES:
                    raise HTTPException(409, f"at most {MAX_PROFILES} baselines")
            if body.action in ("add", "copy"):
                profiles[new] = dict(profiles[name]) if body.action == "copy" else {}
            elif body.action == "default":
                stored["default"] = name
            elif body.action == "rename":
                profiles[new] = profiles.pop(name)
                stored["default"] = new if stored["default"] == name else stored["default"]
                stored["assign"] = {k: new if v == name else v for k, v in stored["assign"].items()}
            else:
                if name == stored["default"]:
                    raise HTTPException(409, "choose another default first")
                del profiles[name]                        # who used it falls back to the site's choice or the default
                stored["assign"] = {k: v for k, v in stored["assign"].items() if v != name}
            await keep(stored)
        request.state.journal_detail = f"{body.action} {name}{f' to {to}' if to else ''}"
        return {"ok": True}

    @app.post("/api/baseline/assign", dependencies=[Depends(same_origin)])
    async def assign(body: Assign, request: Request, user=Depends(admin)):
        if not (cfg.site(body.id) if body.kind == "site" else switch(body.id)):
            raise HTTPException(404, f"unknown {body.kind}")
        async with saving:
            stored = normal(load(await run(state["store"].settings_get)))
            if body.name and body.name not in stored["profiles"]:
                raise HTTPException(404, "unknown baseline")
            if body.name:
                stored["assign"][f"{body.kind}:{body.id}"] = body.name
            else:
                stored["assign"].pop(f"{body.kind}:{body.id}", None)
            await keep(stored)
        request.state.journal_detail = f"{body.kind} {body.id}: {body.name or 'as before'}"
        return {"ok": True}

    @app.post("/api/baseline/syntax", dependencies=[Depends(same_origin)])
    async def syntax(body: Baseline, user=Depends(admin)):      # while typing: the same rules as saving, stores nothing
        try:
            clean(body.values)
        except ValueError as exc:
            return {"error": str(exc)}
        return {"error": ""}

    @app.post("/api/baseline/check", dependencies=[Depends(same_origin)])
    async def check_now(body: Check, user=Depends(admin)):
        checker = state["baseline"]
        if cfg.demo:
            raise HTTPException(409, "demo mode: there are no switches to read")
        if body.switch_id:
            sw = switch(body.switch_id)
            checker.start_log(sw.id)
            try:
                await checker.check(sw)
            finally:
                checker.end_log(sw.id)
        elif not (checker.manual and not checker.manual.done()):
            checker.manual = asyncio.create_task(checker.check_all())
        return {"ok": True}

    @app.get("/api/baseline/log")
    async def read_log(switch_id: str, user=Depends(admin)):
        sid = switch(switch_id).id
        entry = state["baseline"].logs.get(sid)
        if not entry:
            return {"lines": [], "running": False}
        said = await run(state["switchlog"].lines, sid, entry["since"]) if state.get("switchlog") else []
        lines = entry["lines"] + [f"{time.strftime('%H:%M:%S', time.localtime(at))}  switch says: {text}" for at, text in said]
        return {"lines": sorted(lines, key=lambda line: line[:8]), "running": entry["running"]}

    @app.post("/api/baseline/accept", dependencies=[Depends(same_origin)])
    async def accept(body: Accept, request: Request, user=Depends(admin)):
        sw, checker = switch(body.switch_id), state["baseline"]
        async with saving:
            values = await run(state["store"].settings_get)
            found = (load(values, RESULTS).get(sw.id) or {}).get("found") or {}
            if body.item not in found:
                raise HTTPException(409, "there is nothing to accept")
            accepted = load(values, ACCEPTED)
            mine = accepted.setdefault(sw.id, {})
            if body.accept:
                mine[body.item] = {"have": found[body.item], "comment": snmp.text(body.comment),
                                   "by": user["username"], "at": time.time()}
            else:
                mine.pop(body.item, None)
            await run(state["store"].settings_set, {ACCEPTED: json.dumps(accepted)})
        request.state.journal_detail = f"{sw.id}: {body.item} {'accepted' if body.accept else 'checked again'}"
        return {"rows": checker.rows(sw, await run(state["store"].settings_get))}

    @app.post("/api/baseline/accept-all", dependencies=[Depends(same_origin)])
    async def accept_all(body: AcceptAll, request: Request, user=Depends(admin)):
        sw, checker = switch(body.switch_id), state["baseline"]
        async with saving:
            values = await run(state["store"].settings_get)
            todo = [r["item"] for r in checker.rows(sw, values) if r["state"] in ("differs", "extra")]
            if not todo:
                raise HTTPException(409, "there is nothing to accept")
            found = load(values, RESULTS)[sw.id]["found"]
            accepted = load(values, ACCEPTED)
            for item in todo:
                accepted.setdefault(sw.id, {})[item] = {"have": found[item], "comment": snmp.text(body.comment),
                                                        "by": user["username"], "at": time.time()}
            await run(state["store"].settings_set, {ACCEPTED: json.dumps(accepted)})
        request.state.journal_detail = f"{sw.id}: {', '.join(todo)} accepted"
        return {"rows": checker.rows(sw, await run(state["store"].settings_get))}

    @app.post("/api/baseline/apply", dependencies=[Depends(same_origin)])
    async def apply(body: Apply, request: Request, user=Depends(admin)):
        sw, creds = await ready(body.switch_id)
        async with state["baseline"].writing.setdefault(sw.id, asyncio.Lock()):
            checker = state["baseline"]
            checker.start_log(sw.id)
            try:
                return await correct(checker, sw, creds, body, request)
            except HTTPException as exc:
                checker.note(sw.id, f"stopped: {exc.detail}")
                raise
            finally:
                checker.end_log(sw.id)

    async def correct(checker, sw, creds, body: Apply, request: Request) -> dict[str, Any]:
        raw = await checker.check(sw)                         # decide on what the switch says now
        if raw is None:
            raise HTTPException(502, checker.errors.get(sw.id) or "no answer")
        rows = checker.rows(sw, await run(state["store"].settings_get))
        by = {r["item"]: r for r in rows}
        if "telnet" in body.items and by.get("telnet", {}).get("want") == "off":
            if decode(*raw).get("ssh") != "on" or not body.ssh_login_checked:
                raise HTTPException(409, "Telnet: first switch SSH on, log in by SSH and confirm that it works")
        try:
            steps = plan(rows, body.items, body.remove_extra, raw[1], raw[0], body.remove_syslog)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        checker.note(sw.id, f"{len(steps)} write(s) with the SNMPv3 write user")
        failed: list[str] = []
        for what, binds in steps:
            checker.note(sw.id, f"write {what}", *[f"    set [{o}] = {raw_text(v)}" for o, v in binds])
            refused = await checker.send_io(sw, creds, [(what, binds)])
            failed += refused
            checker.note(sw.id, f"    refused: {refused[0]}" if refused else "    accepted by the switch")
        checker.note(sw.id, "reading back")
        await checker.check(sw)                               # what counts is what the switch says
        rows = checker.rows(sw, await run(state["store"].settings_get))
        still = [r["label"] for r in rows if r["item"] in body.items and r["state"] == "differs"]
        checker.note(sw.id, f"still differs: {', '.join(still)}" if still else "done: the switch says what was written")
        request.state.journal_detail = f"{sw.id}: {', '.join(body.items)}{f' ({len(failed)} refused)' if failed else ''}"
        return {"written": len(steps) - len(failed), "failed": failed, "rows": rows, "still": still}

    @app.post("/api/baseline/save", dependencies=[Depends(same_origin)])
    async def save_on_switch(body: Save, request: Request, user=Depends(admin)):
        sw, creds = await ready(body.switch_id)
        failed = await state["baseline"].send_io(sw, creds, [("save configuration", [(SAVE, 1)])])
        if failed:
            raise HTTPException(502, failed[0])
        request.state.journal_detail = sw.id
        return {"ok": True}
