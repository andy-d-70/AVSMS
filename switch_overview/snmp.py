"""Read-only SNMP (v2c or v3) polling of NETGEAR AV Line switches.

Standard MIBs, except one NETGEAR table for spanning tree. There is no SET code in
this project on purpose.
Points that still need verification on real hardware are marked UNVERIFIED.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from typing import Any

import hashlib

from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine,
    UdpTransportTarget, UsmUserData, bulk_walk_cmd, get_cmd, next_cmd,
)

from .config import SwitchCfg
from .models import detect_model, port_media

log = logging.getLogger("switch_overview.snmp")

# --- SNMPv2-MIB --------------------------------------------------------------
SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
# --- IF-MIB ------------------------------------------------------------------
IF_TYPE = "1.3.6.1.2.1.2.2.1.3"
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"        # 1 up, 2 down
IF_OPER = "1.3.6.1.2.1.2.2.1.8"         # 1 up, 2 down, ...
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"      # NETGEAR: "0/1" or "1/0/1"
IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"  # Mbit/s
IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18"    # port description set by the admin
# --- ENTITY-MIB --------------------------------------------------------------
ENT_MODEL = "1.3.6.1.2.1.47.1.1.1.1.13"
ENT_CLASS = "1.3.6.1.2.1.47.1.1.1.1.5"            # 3 = chassis
ENT_FIRMWARE = "1.3.6.1.2.1.47.1.1.1.1.10"        # UNVERIFIED on NETGEAR; else taken from sysDescr
ENT_SERIAL = "1.3.6.1.2.1.47.1.1.1.1.11"          # UNVERIFIED on NETGEAR
BRIDGE_ADDRESS = "1.3.6.1.2.1.17.1.1.0"           # dot1dBaseBridgeAddress: the MAC of the switch
# --- BRIDGE-MIB / Q-BRIDGE-MIB ----------------------------------------------
BASEPORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"       # dot1dBasePortIfIndex.{bridgePort}
Q_PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"             # dot1qPvid.{bridgePort}
Q_VLAN_NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"        # dot1qVlanStaticName.{vid}
Q_CUR_EGRESS = "1.3.6.1.2.1.17.7.1.4.2.1.4"       # dot1qVlanCurrentEgressPorts.{timeMark}.{vid}
Q_CUR_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.2.1.5"     # dot1qVlanCurrentUntaggedPorts.{timeMark}.{vid}
Q_STATIC_EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"    # dot1qVlanStaticEgressPorts.{vid} (fallback)
Q_STATIC_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"  # dot1qVlanStaticUntaggedPorts.{vid} (fallback)
# --- POWER-ETHERNET-MIB (RFC 3621) -------------------------------------------
# pethPsePortDetectionStatus.{group}.{port}  UNVERIFIED: group = unit, port = front port
PETH_DETECT = "1.3.6.1.2.1.105.1.1.1.6"
PETH_CLASS = "1.3.6.1.2.1.105.1.1.1.10"      # pethPsePortPowerClassifications: 1 = class 0 ... 5 = class 4
# --- LLDP-MIB ----------------------------------------------------------------
# lldpRemXxx.{timeMark}.{lldpRemLocalPortNum}.{index}  localPortNum = ifIndex
LLDP_REM_CHASSIS_ID = "1.0.8802.1.1.2.1.4.1.1.5"          # which device it is
LLDP_REM_PORT_ID_SUBTYPE = "1.0.8802.1.1.2.1.4.1.1.6"     # says whether the ID is text or binary
LLDP_REM_PORT_ID = "1.0.8802.1.1.2.1.4.1.1.7"
LLDP_REM_PORT_DESC = "1.0.8802.1.1.2.1.4.1.1.8"
LLDP_REM_SYS_NAME = "1.0.8802.1.1.2.1.4.1.1.9"
LLDP_REM_CAPS = "1.0.8802.1.1.2.1.4.1.1.12"               # lldpRemSysCapEnabled: BITS, first bit is the highest
# lldpRemManAddrIfSubtype.{timeMark}.{localPort}.{index}.{addrSubtype}.{length}.{address}
# The management address is part of the index. UNVERIFIED on NETGEAR.
LLDP_REM_MAN_ADDR = "1.0.8802.1.1.2.1.4.2.1.3"
MAX_NEIGHBORS = 64                    # devices kept per port
# --- NETGEAR spanning tree ----------------------------------------------------------
# The standard dot1dStp tables are absent. Per port (instance 0, CIST), indexed {ifIndex}. Decoded by
# changing single settings and comparing (2026-12): state, cost, edge, Root Guard, TCN Guard, and a counter that
# is probably BPDUs received (its rate on the root port is one per 2 s).
NETGEAR_STP_STATE = "1.3.6.1.4.1.4526.10.1.2.15.11.1.1.0"      # = column 9.1.5
NETGEAR_STP_PORT = "1.3.6.1.4.1.4526.10.1.2.15.9.1"
STP_OPER_EDGE, STP_ADMIN_EDGE, STP_COST = (f"{NETGEAR_STP_PORT}.{n}" for n in (1, 4, 12))
STP_ROOT_GUARD, STP_TCN_GUARD = f"{NETGEAR_STP_PORT}.17", f"{NETGEAR_STP_PORT}.18"
# NETGEAR MIBs (alike for all series): per port table 7 = agentStpPortEntry: .2 MSTP, .4 RSTP, .6 STP BPDUs received
# (.8 SSTP is not on every series: left out)
STP_BPDU_COLUMNS = [f"1.3.6.1.4.1.4526.10.1.2.15.7.1.{n}" for n in (2, 4, 6)]
# agentStpCstPortEntry (9.1.x), 1 enable / 2 disable: .13 BPDU Guard effect, .14 BPDU Filter, .16 Auto Edge, .19 Loop Guard
STP_BPDU_GUARD, STP_BPDU_FILTER, STP_AUTO_EDGE, STP_LOOP_GUARD = (f"{NETGEAR_STP_PORT}.{n}" for n in (13, 14, 16, 19))
STP_DESIGNATED = f"{NETGEAR_STP_PORT}.9"       # designated bridge id (8 octets) of the segment: a port whose is not our own faces the root
Q_FORWARD_ALL_PORTS = "1.3.6.1.2.1.17.7.1.2.4.1.1"   # dot1qForwardAllPorts.{vlan}: standard router ports
SNOOP = "1.3.6.1.4.1.4526.10.1.2.8"                            # agentSwitchConfigGroup (same in all series' MIBs); protocol 1 = IGMP
SNOOP_ON = f"{SNOOP}.6.1.1.2"                                  # global admin mode, .{protocol}: 1 enable, 2 disable
SNOOP_ROUTER = f"{SNOOP}.7.1.1.7"                              # multicast router mode, .{ifIndex}.{protocol}: 1 enable
SNOOP_VLAN = f"{SNOOP}.8.1.1.1"                                # snooping on a VLAN, .{vlan}.{protocol}: 1 enable, 0 disable
SNOOP_QUERIER_ON = f"{SNOOP}.20.1.1.1"                         # querier admin mode, .{protocol}: 1 enable, 2 disable
SNOOP_QUERIER_VLAN = f"{SNOOP}.20.2.1.2"                       # querier oper mode, .{vlan}.{protocol}: 0 off, 1 querier, 2 non-querier
Q_GROUP_PORTS = "1.3.6.1.2.1.17.7.1.2.3.1.2"                   # dot1qTpGroupEgressPorts.{vlan}.{group}
MAX_GROUPS = 4000
STP_COLUMNS = [STP_OPER_EDGE, STP_ADMIN_EDGE, STP_COST, STP_ROOT_GUARD, STP_TCN_GUARD, *STP_BPDU_COLUMNS,
               STP_BPDU_GUARD, STP_BPDU_FILTER, STP_AUTO_EDGE, STP_LOOP_GUARD, STP_DESIGNATED]
# NETGEAR MIB: 1 discarding (shown as "blocked"), 2 learning, 3 forwarding, 4 disabled, 5 manual forwarding, 6 not participating
STP_STATES = {1: "blocked", 2: "learning", 3: "forwarding", 4: "disabled", 5: "manual forwarding", 6: "not participating"}
# 802.1t long path cost = 20 Tbit/s divided by the speed
STP_COST_SPEED = {2000000: 10, 200000: 100, 20000: 1000, 4000: 5000, 2000: 10000, 800: 25000, 500: 40000, 200: 100000}

# --- for the device search -----------------------------------------------------
Q_FDB_PORT = "1.3.6.1.2.1.17.7.1.2.2.1.2"         # dot1qTpFdbPort.{fdbId}.{6 octets of the MAC}
Q_VLAN_FDB = "1.3.6.1.2.1.17.7.1.4.2.1.3"         # dot1qVlanFdbId.{timeMark}.{vlan}
ARP_OLD = "1.3.6.1.2.1.4.22.1.2"                  # ipNetToMediaPhysAddress.{ifIndex}.{IPv4}
ARP_NEW = "1.3.6.1.2.1.4.35.1.4"                  # ipNetToPhysicalPhysAddress.{ifIndex}.1.4.{IPv4}
MAX_MACS = 20000
CLIENT_TIMEOUT_S = 25                             # never at the cost of the poll itself
collect_clients = True                            # off with client_search_days: 0

# --- NETGEAR spanning tree bridge values (instance 0), scalars -------------------
# .2 own priority, .3 own bridge id, .4 root bridge id, .5 root path cost.
NETGEAR_CIST = "1.3.6.1.4.1.4526.10.1.2.15.10.1"
# --- NETGEAR box services: fans, power supplies, temperature, SFP optics ----------
# Meaning inferred; power supply 2 = operational, 11 = standby confirmed
# with the switch's web UI. Failure codes are UNVERIFIED.
BOX = "1.3.6.1.4.1.4526.10.43.1"
FAN_STATE, FAN_RPM = f"{BOX}.6.1.3", f"{BOX}.6.1.4"
PSU_STATE = f"{BOX}.7.1.3"
TEMP_STATE, TEMP_C = f"{BOX}.8.1.4", f"{BOX}.8.1.5"
SFP_TEMP, SFP_VOLT, SFP_BIAS, SFP_TX, SFP_RX, SFP_LOS, SFP_FAULT = (f"{BOX}.18.1.{n}" for n in (2, 3, 4, 5, 6, 8, 9))
# NETGEAR-BOXSERVICES-PRIVATE-MIB. Not in it, but reported by healthy switches: 10 (fan), 11 (standby supply)
FAN_STATES = {1: "not present", 2: "ok", 3: "failed", 4: "powering up", 5: "no power", 6: "not powering", 7: "incompatible"}
PSU_STATES = {**FAN_STATES, 11: "standby"}
FAN_STATES = {**FAN_STATES, 10: "normal (code 10)"}
TEMP_STATES = {0: "low", 1: "ok", 2: "warning", 3: "critical", 4: "shutdown", 5: "not present", 6: "not operational"}
HEALTHY = {"not present", "ok", "powering up", "standby", "normal (code 10)"}
NO_LIGHT = -40000
# vendor MIBs: agentPethPsePortEntry (power in mW, fault code) and agentSwitchCpuProcessGroup (CPU %, memory in KB)
NETGEAR_PETH_MW, NETGEAR_PETH_FAULT = (f"1.3.6.1.4.1.4526.10.15.1.1.1.{n}" for n in (2, 9))
MEM_FREE, MEM_ALL, CPU_60S = (f"1.3.6.1.4.1.4526.10.1.1.4.{n}" for n in (1, 2, 12))
POE_FAULTS = {1: "no main power", 2: "short circuit", 3: "overload", 4: "power denied", 5: "too hot", 6: "start failed"}
HEALTH_COLUMNS = [NETGEAR_CIST, FAN_STATE, FAN_RPM, PSU_STATE, TEMP_STATE, TEMP_C,
                  SFP_TEMP, SFP_VOLT, SFP_BIAS, SFP_TX, SFP_RX, SFP_LOS, SFP_FAULT,
                  NETGEAR_PETH_MW, NETGEAR_PETH_FAULT, MEM_FREE, MEM_ALL, CPU_60S]

REQUIRED = {IF_OPER, IF_NAME}
TEXT_COLUMNS = {IF_NAME, IF_ALIAS, ENT_MODEL, ENT_FIRMWARE, ENT_SERIAL, Q_VLAN_NAME,
                LLDP_REM_PORT_ID, LLDP_REM_PORT_DESC, LLDP_REM_SYS_NAME}
IF_IN_ERRORS = "1.3.6.1.2.1.2.2.1.14"
IF_OUT_ERRORS = "1.3.6.1.2.1.2.2.1.20"
LAG_ATTACHED = "1.2.840.10006.300.43.1.2.1.1.13"       # port ifIndex -> ifIndex of its aggregation
PETH_MAIN_POWER = "1.3.6.1.2.1.105.1.3.1.1.2"          # watts, per power group
PETH_MAIN_USED = "1.3.6.1.2.1.105.1.3.1.1.4"

COLUMNS = [IF_IN_ERRORS, IF_OUT_ERRORS, LAG_ATTACHED, PETH_MAIN_POWER, PETH_MAIN_USED, IF_TYPE, IF_ADMIN, IF_OPER, IF_NAME, IF_HIGH_SPEED, IF_ALIAS, ENT_MODEL, ENT_CLASS, ENT_FIRMWARE, ENT_SERIAL,
           BASEPORT_IFINDEX, Q_PVID, Q_VLAN_NAME, Q_CUR_EGRESS, Q_CUR_UNTAGGED,
           Q_STATIC_EGRESS, Q_STATIC_UNTAGGED, PETH_DETECT, PETH_CLASS,
           LLDP_REM_SYS_NAME, LLDP_REM_PORT_DESC, LLDP_REM_PORT_ID, LLDP_REM_PORT_ID_SUBTYPE,
           LLDP_REM_MAN_ADDR, LLDP_REM_CHASSIS_ID, LLDP_REM_CAPS, NETGEAR_STP_STATE, *STP_COLUMNS, *HEALTH_COLUMNS,
           SNOOP_ON, SNOOP_ROUTER, SNOOP_VLAN, SNOOP_QUERIER_ON, SNOOP_QUERIER_VLAN]

ETHERNET_IFTYPES = {6, 62, 69, 117}
OPER_STATES = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant",
               6: "notPresent", 7: "lowerLayerDown"}
POE_STATES = {1: "disabled", 2: "searching", 3: "delivering", 4: "fault",
              5: "test", 6: "otherFault"}
WALKS_PER_SWITCH = 4   # parallel table walks per switch, keeps switch CPU load low
_NAME_RE = re.compile(r"^(?:(\d+)/)?(\d+)/(\d+)$")

_AUTH = {"none": hl.usmNoAuthProtocol, "MD5": hl.usmHMACMD5AuthProtocol,
         "SHA": hl.usmHMACSHAAuthProtocol, "SHA224": hl.usmHMAC128SHA224AuthProtocol,
         "SHA256": hl.usmHMAC192SHA256AuthProtocol, "SHA384": hl.usmHMAC256SHA384AuthProtocol,
         "SHA512": hl.usmHMAC384SHA512AuthProtocol}
_PRIV = {"none": hl.usmNoPrivProtocol, "DES": hl.usmDESPrivProtocol, "AES": hl.usmAesCfb128Protocol,
         "AES192": hl.usmAesBlumenthalCfb192Protocol, "AES256": hl.usmAesBlumenthalCfb256Protocol,
         "AES192C": hl.usmAesCfb192Protocol, "AES256C": hl.usmAesCfb256Protocol}

# One SNMP engine per distinct v3 credential set (pysnmp keeps USM users per engine,
# so the same user name with different keys on two switches must not share one).
_engines: dict[str, SnmpEngine] = {}


def reset_engines() -> None:
    """Needed when SNMP moves to another event loop."""
    _engines.clear()


def engine(key: str = "v2c") -> SnmpEngine:
    eng = _engines.get(key)
    if eng is None:
        eng = _engines[key] = SnmpEngine()
    return eng


def _auth_data(c) -> tuple[str, Any]:
    """-> (engine key, pysnmp auth object)"""
    if c.version == "2c":
        return "v2c", CommunityData(c.community, mpModel=1)
    key = hashlib.sha256("\0".join(str(x) for x in (
        c.user, c.auth_protocol, c.auth_key, c.priv_protocol, c.priv_key)).encode()).hexdigest()
    return key, UsmUserData(
        c.user,
        authKey=c.auth_key if c.auth_protocol != "none" else None,
        privKey=c.priv_key if c.priv_protocol != "none" else None,
        authProtocol=_AUTH[c.auth_protocol], privProtocol=_PRIV[c.priv_protocol])


def _val(v: Any) -> Any:
    """SNMP value -> int | bytes | None. Text is decoded later where needed."""
    cls = v.__class__.__name__
    if cls in ("NoSuchObject", "NoSuchInstance", "EndOfMibView", "Null"):
        return None
    if hasattr(v, "asOctets"):
        return bytes(v.asOctets())
    try:
        return int(v)
    except Exception:
        return v.prettyPrint()


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
MAX_TEXT = 255
_MAC_TEXT = re.compile(r"[0-9a-fA-F]{2}([:-])(?:[0-9a-fA-F]{2}\1){4}[0-9a-fA-F]{2}")


def text(v: Any) -> str:
    """Decodes untrusted device text (e.g. LLDP from any neighbor): removes control
    characters (terminal escape sequences) and limits the length."""
    if isinstance(v, bytes):
        s = v.decode("utf-8", "replace")
    else:
        s = "" if v is None else str(v)
    return _CONTROL_RE.sub("", s).strip()[:MAX_TEXT]


def port_id(raw: Any, subtype: Any) -> str:
    """An LLDP port ID is text, or binary such as a MAC address (subtype 3) or a network
    address (4). Binary ones are written out instead of being read as text."""
    if not isinstance(raw, bytes):
        return text(raw)
    if subtype == 3 and len(raw) == 6:
        return raw.hex(":")
    if subtype == 4 and len(raw) == 5 and raw[0] == 1:          # IANA family 1 = IPv4
        return ".".join(map(str, raw[1:]))
    try:
        plain = raw.rstrip(b"\x00").decode()
    except UnicodeDecodeError:
        plain = None
    if plain is not None and plain.isprintable():
        return text(plain)
    return raw.hex(":")[:MAX_TEXT]


def portlist(bitmap: bytes) -> list[int]:
    """Q-BRIDGE PortList: first octet MSB = bridge port 1."""
    return [i * 8 + bit + 1 for i, byte in enumerate(bitmap)
            for bit in range(8) if byte & (0x80 >> bit)]


class Session:
    def __init__(self, sw: SwitchCfg):
        self.sw = sw
        self.engine_key, self.auth = _auth_data(sw.snmp)
        self.target = None
        self.sem = asyncio.Semaphore(WALKS_PER_SWITCH)
        self.timings: dict[str, list[int]] = {}          # table -> [milliseconds, rows]: what each one costs (not kept in the snapshot)
        self.requests = 0                                # answers received by walks since it was last set to 0 (the measurement)

    async def open(self) -> None:
        self.target = await UdpTransportTarget.create(
            (self.sw.host, self.sw.snmp.port),
            timeout=self.sw.snmp.timeout, retries=self.sw.snmp.retries)

    async def get(self, oids: list[str]) -> dict[str, Any]:
        err, status, _idx, binds = await get_cmd(
            engine(self.engine_key), self.auth, self.target, ContextData(),
            *[ObjectType(ObjectIdentity(o)) for o in oids])
        if err:
            raise ConnectionError(str(err))
        if status:
            raise ConnectionError(status.prettyPrint())
        return {str(name): _val(val) for name, val in binds}

    async def after(self, oid: str) -> str | None:
        """The next OID the switch has after this one (for jumping over a subtree), None at the end of the MIB."""
        err, status, _idx, binds = await next_cmd(
            engine(self.engine_key), self.auth, self.target, ContextData(), ObjectType(ObjectIdentity(oid)))
        if err or status or not binds:
            return None
        return str(binds[0][0])

    async def walk(self, base: str, limit: int | None = None) -> dict[str, Any]:
        """Walks one column, returns {index-suffix: value}. Missing tables give {}. limit: stop after that many values.
        The time counts from the moment the walk may start, not from the wait for a free place."""
        async with self.sem:
            begun = time.monotonic()
            out = await self._walk(base, limit)
        rec = self.timings.setdefault(base, [0, 0])
        rec[0] += round((time.monotonic() - begun) * 1000)
        rec[1] += len(out)
        return out

    async def _walk(self, base: str, limit: int | None) -> dict[str, Any]:
        out: dict[str, Any] = {}
        prefix = base + "."
        async for err, status, _idx, binds in bulk_walk_cmd(
                engine(self.engine_key), self.auth, self.target, ContextData(), 0, 50,
                ObjectType(ObjectIdentity(base)), lexicographicMode=False):
            self.requests += 1
            if err:
                raise ConnectionError(str(err))
            if status:
                log.debug("%s: walk %s: %s", self.sw.id, base, status.prettyPrint())
                break
            for name, val in binds:
                oid = str(name)
                if not oid.startswith(prefix):
                    return out
                v = _val(val)
                if v is not None:
                    out[oid[len(prefix):]] = v
                if limit and len(out) >= limit:
                    return out
        return out


def _num(d: dict[str, Any]) -> dict[int, Any]:
    return {int(k): v for k, v in d.items() if k.isdigit()}


def _last(d: dict[str, Any]) -> dict[int, Any]:
    """Index '{timeMark}.{vid}' or '{vid}' -> {vid: value}"""
    return {int(k.rsplit(".", 1)[-1]): v for k, v in d.items()}


_HINTS = (("digest", "authentication failed - wrong auth_key or auth_protocol?"),
          ("unknown user", "unknown SNMPv3 user on the switch"),
          ("unknownusername", "unknown SNMPv3 user on the switch"),
          ("decrypt", "decryption failed - wrong priv_key or priv_protocol?"),
          ("unsupported security level", "security level not allowed for this user on the switch"),
          ("no snmp response", "no answer - host down, firewall, wrong port, or wrong community/user"))


def explain(exc: BaseException) -> str:
    """Adds a short hint to pysnmp's error texts (never includes credentials)."""
    msg = str(exc) or exc.__class__.__name__
    low = msg.lower()
    for needle, hint in _HINTS:
        if needle in low:
            return f"{msg} ({hint})"
    return msg


NEAR_BITS = 22          # this much in common with the switch that sees it: the same management network


def common_bits(a: Any, b: Any) -> int:
    """Leading bits two IPv4 addresses share; 0 when one of them is none."""
    try:
        return 32 - (int(ipaddress.IPv4Address(a)) ^ int(ipaddress.IPv4Address(b))).bit_length()
    except ValueError:
        return 0


def man_addresses(table: dict[str, Any]) -> dict[tuple[str, ...], list[str]]:
    """{(timeMark, local port, index): IPv4 management addresses} from lldpRemManAddrTable."""
    out: dict[tuple[str, ...], list[str]] = {}
    for key in sorted(table):
        parts = key.split(".")
        # timeMark, localPort, remIndex, subtype 1 (IPv4), length 4, a, b, c, d
        if len(parts) == 9 and parts[3:5] == ["1", "4"] and all(x.isdigit() for x in parts):
            if all(int(x) <= 255 for x in parts[5:]):
                out.setdefault(tuple(parts[:3]), []).append(".".join(parts[5:]))
    return out


def lldp_neighbors(w: dict[str, dict[str, Any]], near: str = "") -> dict[int, list[dict[str, Any]]]:
    """{local port: devices seen there}. Each LLDP entry stays on its own; entries are
    put together only if they are one device (same chassis ID, or same name and
    address), e.g. a router that announces each of its VLAN interfaces. Of its addresses the one
    in the network of `near` (the switch that sees it) counts: its management address."""
    entries: dict[tuple[str, ...], dict[str, str]] = {}
    subtypes = w.get(LLDP_REM_PORT_ID_SUBTYPE, {})
    for col, key in ((LLDP_REM_SYS_NAME, "sys_name"), (LLDP_REM_PORT_DESC, "port_desc"),
                     (LLDP_REM_PORT_ID, "port_id")):
        for k, v in w.get(col, {}).items():
            parts = k.split(".")
            value = port_id(v, subtypes.get(k)) if key == "port_id" else text(v)
            if len(parts) == 3 and all(x.isdigit() for x in parts) and value:
                entries.setdefault(tuple(parts), {})[key] = value
    addresses = man_addresses(w.get(LLDP_REM_MAN_ADDR, {}))
    chassis = w.get(LLDP_REM_CHASSIS_ID, {})

    ports: dict[int, list[tuple[set, list[dict[str, str]]]]] = {}
    for index in sorted(entries, key=lambda i: [int(x) for x in i]):
        entry = entries[index]
        if index in addresses:
            entry["address"] = max(addresses[index], key=lambda a: common_bits(a, near))
        caps = w.get(LLDP_REM_CAPS, {}).get(".".join(index))
        # the first octet that says anything: some switches send two, with an empty one first
        bits = next((b for b in caps if b), 0) if isinstance(caps, bytes) else 0
        # a bridge that is not an access point (0x10) or a telephone (0x04, they have a small switch)
        if bits & 0x20 and not bits & 0x14:
            entry["bridge"] = True
        if bits & 0x10:
            entry["ap"] = True
        who: set = set()
        if chassis.get(".".join(index)):
            who.add(("chassis", chassis[".".join(index)]))
            raw = chassis[".".join(index)]
            if isinstance(raw, bytes) and len(raw) == 6:       # a MAC address: lets the list of devices
                entry["chassis"] = raw.hex(":")                # tell a neighbour switch from its clients
            elif _MAC_TEXT.fullmatch(written := text(raw)):    # some devices write the MAC out as text
                entry["chassis"] = written.lower().replace("-", ":")
        if entry.get("sys_name") and entry.get("address"):
            who.add(("name", entry["sys_name"].casefold(), entry["address"]))
        groups = ports.setdefault(int(index[1]), [])
        group = next((g for g in groups if g[0] & who), None)
        if group:
            group[0].update(who)
            group[1].append(entry)
        elif len(groups) < MAX_NEIGHBORS:
            groups.append((who, [entry]))

    out: dict[int, list[dict[str, Any]]] = {}
    for port, groups in ports.items():
        for _who, members in groups:
            device: dict[str, Any] = dict(max(members, key=len))     # the fullest entry
            for other in members:                                    # same device: fill gaps
                for key in ("sys_name", "address"):
                    if other.get(key):
                        device.setdefault(key, other[key])
            best = max((m["address"] for m in members if m.get("address")), key=lambda a: common_bits(a, near), default="")
            if common_bits(best, near) >= NEAR_BITS:
                device["address"] = best
            for flag in ("bridge", "ap"):
                if any(m.get(flag) for m in members):
                    device[flag] = True
            if len(members) > 1:
                device["entries"] = len(members)
            out.setdefault(port, []).append(device)
    return out


async def identify(sw: SwitchCfg) -> dict[str, str]:
    """Minimal read-only probe of one device: name, description, model."""
    try:
        s = Session(sw)
        await s.open()
        sysv = await s.get([SYS_DESCR, SYS_NAME])
        try:
            models = await s.walk(ENT_MODEL)
        except (ConnectionError, OSError):
            models = {}
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(explain(exc)) from None
    descr = text(sysv.get(SYS_DESCR))
    return {"name": text(sysv.get(SYS_NAME)), "descr": descr,
            "model": detect_model(*(text(v) for v in models.values()), descr) or ""}


async def poll_switch(sw: SwitchCfg) -> dict[str, Any]:
    try:
        return await _poll_switch(sw)
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(explain(exc)) from None


# --- RouterOS (MikroTik) polling ---------------------------------------------
# mtxrInterfaceTable: 1.3.6.1.4.1.14988.1.1.24.1.1
_MTX_VERSION = "1.3.6.1.4.1.14988.1.1.4.4.0"       # MIKROTIK-MIB mtxrLicVersion: the RouterOS version
_MIKROTIK_IF = "1.3.6.1.4.1.14988.1.1.24.1.1"
# MIKROTIK-MIB mtxrNeighborTable: what the router itself has discovered, with the interface (ifIndex) it was seen on
_MTX_NEIGHBOR = "1.3.6.1.4.1.14988.1.1.11.1.1"
_MTX_NB_IP, _MTX_NB_MAC, _MTX_NB_NAME, _MTX_NB_IF = (f"{_MTX_NEIGHBOR}.{n}" for n in (2, 3, 6, 8))
_MTX_IF_NAME    = f"{_MIKROTIK_IF}.2"
_MTX_IF_COMMENT = f"{_MIKROTIK_IF}.3"
_MTX_IF_TYPE    = f"{_MIKROTIK_IF}.4"


IF_MTU = "1.3.6.1.2.1.2.2.1.4"
IF_MAC = "1.3.6.1.2.1.2.2.1.6"
IP_IF = "1.3.6.1.2.1.4.20.1.2"               # ipAdEntIfIndex.{address}
IP_MASK = "1.3.6.1.2.1.4.20.1.3"
IF_KINDS = {6: "ether", 24: "loopback", 53: "virtual", 135: "vlan", 209: "bridge"}
MAX_ROUTER_INTERFACES = 500


def _vlan_id_from_name(name: str) -> int | None:
    m = re.search(r"\.(\d+)$", name) or re.search(r"vlan(\d+)$", name, re.IGNORECASE)
    if m:
        v = int(m.group(1))
        return v if 1 <= v <= 4094 else None
    return None


def router_interfaces(w: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """RouterOS's own list (name, comment, type), completed with the standard tables by name: state,
    speed, MTU, MAC and IPv4 addresses. Without the own list, the standard names are listed.
    The VLAN number is only a guess from the name: neither table has it."""
    standard = {i: text(v) or "" for i, v in _num(w.get(IF_NAME, {})).items()}
    by_name = {n: i for i, n in standard.items() if n}
    own = w.get(_MTX_IF_NAME) or {}
    order = sorted(own, key=lambda k: [int(x) for x in k.split(".") if x.isdigit()])
    listed = [(text(own[k]) or "", text(w.get(_MTX_IF_COMMENT, {}).get(k)) or "", text(w.get(_MTX_IF_TYPE, {}).get(k)) or "")
              for k in order]
    if not listed:
        alias, kinds = _num(w.get(IF_ALIAS, {})), _num(w.get(IF_TYPE, {}))
        listed = [(n, text(alias.get(i)) or "", IF_KINDS.get(kinds.get(i), "")) for i, n in sorted(standard.items()) if n]
    oper, speed, mtu = _num(w.get(IF_OPER, {})), _num(w.get(IF_HIGH_SPEED, {})), _num(w.get(IF_MTU, {}))
    mac = _num(w.get(IF_MAC, {}))
    addresses: dict[int, list[str]] = {}
    for ip, ifindex in w.get(IP_IF, {}).items():
        mask = w.get(IP_MASK, {}).get(ip)
        bits = _prefix(mask)
        addresses.setdefault(ifindex, []).append(f"{ip}/{bits}" if bits is not None else ip)
    out = []
    for name, comment, kind in listed[:MAX_ROUTER_INTERFACES]:
        entry: dict[str, Any] = {"name": name, "type": kind, "comment": comment}
        if kind == "vlan" and (vid := _vlan_id_from_name(name)):
            entry["vlan"] = vid
        if (i := by_name.get(name)) is not None:
            entry["oper"] = OPER_STATES.get(oper.get(i), "unknown")
            entry.update({k: v for k, v in (("speed", speed.get(i)), ("mtu", mtu.get(i))) if v})
            if isinstance(mac.get(i), bytes) and len(mac[i]) == 6 and any(mac[i]):
                entry["mac"] = mac[i].hex(":")
            if i in addresses:
                entry["ips"] = sorted(addresses[i])[:16]
        out.append(entry)
    return out


def router_neighbors(w: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    """{interface name: devices the router discovered there}."""
    names = {i: text(v) or "" for i, v in _num(w.get(IF_NAME, {})).items()}
    out: dict[str, list[dict[str, str]]] = {}
    for key, ifindex in w.get(_MTX_NB_IF, {}).items():
        here = names.get(ifindex) if isinstance(ifindex, int) else None
        if not here:
            continue
        ip, mac = w.get(_MTX_NB_IP, {}).get(key), w.get(_MTX_NB_MAC, {}).get(key)
        if isinstance(ip, bytes) and len(ip) == 4:
            ip = ".".join(map(str, ip))
        entry = {"name": text(w.get(_MTX_NB_NAME, {}).get(key)) or "", "address": str(text(ip) or ""),
                 "mac": mac.hex(":") if isinstance(mac, bytes) and len(mac) == 6 else ""}
        entry = {k: v for k, v in entry.items() if v and v != "0.0.0.0"}
        seen = out.setdefault(here, [])
        if entry and entry not in seen and len(seen) < MAX_NEIGHBORS:
            seen.append(entry)
    return out


def _prefix(mask: Any) -> int | None:
    """A netmask as the table gives it (four bytes or dotted text) as a prefix length."""
    if isinstance(mask, bytes) and len(mask) == 4:
        number = int.from_bytes(mask, "big")
    else:
        parts = str(text(mask) or "").split(".")
        if len(parts) != 4 or not all(p.isdigit() and int(p) < 256 for p in parts):
            return None
        number = int.from_bytes(bytes(map(int, parts)), "big")
    return bin(number).count("1")


async def _poll_router(sw: SwitchCfg) -> dict[str, Any]:
    t0 = time.monotonic()
    s = Session(sw)
    await s.open()
    sysv = await s.get([SYS_DESCR, SYS_NAME, _MTX_VERSION])
    descr = text(sysv.get(SYS_DESCR)) or ""
    version = (text(sysv.get(_MTX_VERSION)) or "")[:40]        # other routers have no such object
    sys_name = text(sysv.get(SYS_NAME)) or sw.name

    columns = (_MTX_IF_NAME, _MTX_IF_COMMENT, _MTX_IF_TYPE, IF_NAME, IF_TYPE, IF_OPER, IF_HIGH_SPEED, IF_MTU, IF_MAC,
               IF_ALIAS, IP_IF, IP_MASK, _MTX_NB_IP, _MTX_NB_MAC, _MTX_NB_NAME, _MTX_NB_IF)
    found = await asyncio.gather(*[s.walk(c) for c in columns], return_exceptions=True)
    if isinstance(found[0], BaseException) and isinstance(found[3], BaseException):
        raise found[3]                                   # neither interface table answers
    tables = {c: {} if isinstance(t, BaseException) else t for c, t in zip(columns, found)}
    interfaces = router_interfaces(tables)
    heard = router_neighbors(tables)
    for entry in interfaces:
        if entry["name"] in heard:
            entry["neighbors"] = heard[entry["name"]]

    return {
        "sys": {"name": sys_name, "descr": descr},
        "model": sw.model or ("RouterOS" if "RouterOS" in descr else "pfSense" if "pfsense" in descr.lower() else detect_model(descr) or "Router"),
        "kind": "router",
        "interfaces": interfaces,
        **({"hw": {"firmware": version}} if version else {}),
        "took": round(time.monotonic() - t0, 2),
    }


async def poll_device(sw: SwitchCfg) -> dict[str, Any]:
    """Dispatcher: poll a switch or a router depending on sw.kind."""
    if sw.kind == "router":
        try:
            return await _poll_router(sw)
        except (ConnectionError, OSError) as exc:
            raise ConnectionError(explain(exc)) from None
    return await poll_switch(sw)


def arp_pairs(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, str]]:
    """[(MAC as 12 hex digits, IPv4)] from either ARP table."""
    found = set()
    for table, start in ((old, ["*"]), (new, ["*", "1", "4"])):
        for key, value in table.items():
            parts = key.split(".")
            if len(parts) != len(start) + 4 or (len(start) == 3 and parts[1:3] != ["1", "4"]):
                continue
            ip = parts[len(start):]
            if isinstance(value, bytes) and len(value) == 6 and any(value) and all(x.isdigit() and int(x) < 256 for x in ip):
                found.add((value.hex(), ".".join(ip)))
    return sorted(found)[:MAX_MACS]


def fdb_entries(fdb: dict[str, Any], vlan_fdb: dict[str, Any], bridge_ports: dict[str, Any],
                ports: list[dict[str, Any]]) -> list[tuple[int, str, int]]:
    """[(vlan, MAC, front panel port)]; addresses learned on LAGs or by the switch itself are left out."""
    to_if = _num(bridge_ports)
    number = {p["ifindex"]: p["port"] for p in ports}
    vlan_of = {v: k for k, v in _last(vlan_fdb).items()}
    found = []
    for key, bridge_port in fdb.items():
        parts = key.split(".")
        if len(parts) != 7 or not all(x.isdigit() for x in parts) or not isinstance(bridge_port, int):
            continue
        port = number.get(to_if.get(bridge_port, bridge_port))
        octets = [int(x) for x in parts[1:]]
        if port is None or any(o > 255 for o in octets) or octets[0] & 1:       # not a single device
            continue
        found.append((vlan_of.get(int(parts[0]), int(parts[0])), bytes(octets).hex(), port))
    return found[:MAX_MACS]


async def _seen(s: Session, snapshot: dict[str, Any], w: dict[str, dict[str, Any]]) -> dict[str, list]:
    fdb, vlan_fdb, old, new = await asyncio.gather(*[s.walk(c) for c in (Q_FDB_PORT, Q_VLAN_FDB, ARP_OLD, ARP_NEW)],
                                                   return_exceptions=True)
    fdb, vlan_fdb, old, new = ({} if isinstance(t, BaseException) else t for t in (fdb, vlan_fdb, old, new))
    return {"macs": fdb_entries(fdb, vlan_fdb, w[BASEPORT_IFINDEX], snapshot["ports"]), "arp": arp_pairs(old, new)}


async def arp_table(sw: SwitchCfg) -> list[tuple[str, str]]:
    """The ARP table of an address source (a gateway)."""
    try:
        s = Session(sw)
        await s.open()
        await s.get([SYS_DESCR])
        pairs = arp_pairs(await s.walk(ARP_OLD), await s.walk(ARP_NEW))
    except (ConnectionError, OSError) as exc:
        raise ConnectionError(explain(exc)) from None
    if not pairs:
        raise ConnectionError("it answers, but offers no ARP table over SNMP")
    return pairs


async def engine_id(sw: SwitchCfg) -> bytes:
    """The switch's SNMP engine id (snmpEngineID.0): its traps are keyed with it."""
    s = Session(sw)
    await s.open()
    found = (await s.get(["1.3.6.1.6.3.10.2.1.1.0"])).get("1.3.6.1.6.3.10.2.1.1.0")
    if not isinstance(found, bytes):
        raise ConnectionError("the switch does not tell its SNMP engine id")
    return found


LED_OIDS = tuple(f"1.3.6.1.4.1.4526.10.43.1.20.1.{n}.0" for n in (1, 2, 3))     # system, port, PoE LEDs: 0 off, 1 on


async def led_modes(s: Session) -> list[int] | None:
    """[system, port, PoE] on newer NETGEAR firmware; None where the switch has no such objects."""
    try:
        found = await s.get(list(LED_OIDS))
    except ConnectionError:
        return None
    values = [found.get(oid) for oid in LED_OIDS]
    return values if all(v in (0, 1) for v in values) else None


async def look(sw: SwitchCfg, ports: dict[int, int]) -> dict[int, dict[str, Any]]:
    """What can change under some ports, without reading the whole switch (see live.py). ports: {ifindex: port number}.
    {ifindex: {"admin", "oper", "speed", "neighbors", "poe..." on a PoE port, maybe "lag"}}; a port the switch says
    nothing about is left out."""
    s = Session(sw)
    await s.open()
    oids = [f"{column}.{i}" for i in ports for column in (IF_ADMIN, IF_OPER, IF_HIGH_SPEED, LAG_ATTACHED)]
    oids += [f"{column}.1.{n}" for n in ports.values() for column in (PETH_DETECT, PETH_CLASS, NETGEAR_PETH_MW)]
    found = {}
    for at in range(0, len(oids), 20):             # one answer must fit into one packet
        found.update(await s.get(oids[at:at + 20]))
    columns = (LLDP_REM_SYS_NAME, LLDP_REM_PORT_DESC, LLDP_REM_PORT_ID, LLDP_REM_PORT_ID_SUBTYPE, LLDP_REM_MAN_ADDR,
               LLDP_REM_CHASSIS_ID, LLDP_REM_CAPS)
    lldp = lldp_neighbors(dict(zip(columns, await asyncio.gather(*[s.walk(c) for c in columns]))), sw.host)
    out: dict[int, dict[str, Any]] = {}
    for i, number in ports.items():
        admin, oper, lag = (found.get(f"{c}.{i}") for c in (IF_ADMIN, IF_OPER, LAG_ATTACHED))
        if admin not in (1, 2):
            continue
        out[i] = {"admin": "up" if admin == 1 else "down", "neighbors": lldp.get(i, [])}
        if isinstance(oper, int):
            out[i].update(oper=OPER_STATES.get(oper, "unknown"), speed=found.get(f"{IF_HIGH_SPEED}.{i}") or 0)
        detect, kind, mw = (found.get(f"{c}.1.{number}") for c in (PETH_DETECT, PETH_CLASS, NETGEAR_PETH_MW))
        if isinstance(detect, int):
            out[i]["poe"] = POE_STATES.get(detect, str(detect))
            delivering = out[i]["poe"] == "delivering"
            out[i]["poe_mw"] = mw if delivering and isinstance(mw, int) else 0
            out[i]["poe_class"] = kind - 1 if delivering and isinstance(kind, int) and 1 <= kind <= 5 else None
        if isinstance(lag, int) and lag not in (0, i):
            name = await s.get([f"{IF_NAME}.{lag}"])
            out[i]["lag"] = text(name.get(f"{IF_NAME}.{lag}")) or str(lag)
    return out


def link_changed(port: dict[str, Any], before: str | None) -> None:
    """A port read on its own: the SFP levels are from the last full poll, so after a link change they are old."""
    if port.get("optic") and port.get("oper") != before:
        port["optic"] = {k: v for k, v in port["optic"].items() if k not in ("rx", "los")}


def settle(port: dict[str, Any]) -> dict[str, Any]:
    """A port as shown: no empty PoE values, nothing of a link on a disabled port, and no neighbour without a link
    (the switch keeps the LLDP neighbour until it times out)."""
    if port.get("admin") == "down":
        port.update(oper="down", speed=0, neighbors=[], poe_mw=0, poe_class=None)
    elif port.get("oper") == "down" and port.get("neighbors"):
        port["neighbors"] = []
    for key in ("poe_mw", "poe_class"):
        if key in port and (port[key] is None or (key == "poe_mw" and not port[key])):
            del port[key]
    return port


async def _poll_switch(sw: SwitchCfg) -> dict[str, Any]:
    t0 = time.monotonic()
    s = Session(sw)
    await s.open()
    sysv = await s.get([SYS_DESCR, SYS_UPTIME, SYS_NAME, SYS_LOCATION, BRIDGE_ADDRESS])

    results = await asyncio.gather(*[s.walk(c) for c in COLUMNS], return_exceptions=True)
    w: dict[str, dict[str, Any]] = {}
    for col, res in zip(COLUMNS, results):
        if isinstance(res, BaseException):
            if col in REQUIRED:
                raise res
            log.info("%s: optional table %s not available: %s", sw.id, col, res)
            res = {}
        w[col] = res
    try:                   # can be long on a big network: capped
        w[Q_FORWARD_ALL_PORTS] = await s.walk(Q_FORWARD_ALL_PORTS, 500)
        w[Q_GROUP_PORTS] = await s.walk(Q_GROUP_PORTS, MAX_GROUPS)
    except ConnectionError as exc:
        log.info("%s: multicast groups not read: %s", sw.id, exc)
    snapshot = build_snapshot(sw, sysv, w, round((time.monotonic() - t0) * 1000))
    if (leds := await led_modes(s)) is not None:
        snapshot["leds"] = leds
    if collect_clients:
        try:             # taken out again before the snapshot is stored (poller.py)
            snapshot["seen"] = await asyncio.wait_for(_seen(s, snapshot, w), CLIENT_TIMEOUT_S)
        except Exception as exc:
            log.info("%s: MAC and ARP tables not read: %s", sw.id, exc)
        snapshot["poll_ms"] = round((time.monotonic() - t0) * 1000)
    snapshot["table_ms"] = s.timings           # the poller takes it out again (poller.py)
    return snapshot


def _ordered(table: dict[str, Any]) -> list[tuple[str, Any]]:
    """Rows of a table indexed {unit}.{n}, in that order."""
    return sorted(table.items(), key=lambda kv: [int(x) if x.isdigit() else 0 for x in kv[0].split(".")])


def load_of(w: dict[str, dict[str, Any]]) -> dict[str, int]:
    """{"cpu": percent over 60 s, "mem": percent in use}, each only if the switch says it."""
    one = lambda column: next((v for v in (w.get(column) or {}).values() if isinstance(v, int)), None)
    cpu, free, total = one(CPU_60S), one(MEM_FREE), one(MEM_ALL)
    return {**({"cpu": cpu} if cpu is not None and 0 <= cpu <= 100 else {}),
            **({"mem": round(100 * (total - free) / total)} if total and free is not None and 0 <= free <= total else {})}


def health(w: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """Temperature, fans and power supplies; None if the switch reports none of them."""
    problems: list[str] = []

    def states(column: str, known: dict[int, str], what: str) -> list[str]:
        out = []
        for n, (_index, code) in enumerate(_ordered(w.get(column) or {}), start=1):
            out.append(known.get(code, f"code {code}"))
            if out[-1] not in HEALTHY:
                problems.append(f"{what} {n}: {out[-1]}")
        return out

    fans = states(FAN_STATE, FAN_STATES, "Fan")
    rpm = [str(text(v)) for _i, v in _ordered(w.get(FAN_RPM) or {})]
    psus = states(PSU_STATE, PSU_STATES, "Power supply")
    degrees = dict(_ordered(w.get(TEMP_C) or {}))
    temps = [v for v in degrees.values() if isinstance(v, int) and -40 < v < 200]
    for n, (_index, code) in enumerate(_ordered(w.get(TEMP_STATE) or {}), start=1):
        state = TEMP_STATES.get(code, f"code {code}")        # no degrees here: the text must stay the same
        if state not in HEALTHY:
            problems.append(f"Temperature sensor {n}: {state}")
    if not (fans or psus or temps):
        return None
    return {"temp": max(temps) if temps else None, "fans": [{"state": s, "rpm": r} for s, r in zip(fans, rpm + [""] * len(fans))],
            "psus": psus, **load_of(w), "problems": problems[:20]}


def optics(w: dict[str, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """{ifIndex: diagnostics of the SFP module in that port}"""
    scaled = {"temp": (SFP_TEMP, 10), "volt": (SFP_VOLT, 1000), "bias": (SFP_BIAS, 10), "tx": (SFP_TX, 1000), "rx": (SFP_RX, 1000)}
    out: dict[int, dict[str, Any]] = {}
    for key, (column, divide) in scaled.items():
        for ifindex, v in _num(w.get(column) or {}).items():
            if isinstance(v, int):
                if key == "temp" and not -40 <= v / divide <= 150:      # "no reading" comes as -1, unsigned
                    continue
                out.setdefault(ifindex, {})[key] = None if key in ("tx", "rx") and v <= NO_LIGHT else v / divide
    los, fault = _num(w.get(SFP_LOS) or {}), _num(w.get(SFP_FAULT) or {})
    for ifindex, values in out.items():
        values["los"] = los.get(ifindex) == 1
        values["fault"] = text(fault.get(ifindex))
    return out


def bridge(table: dict[str, Any]) -> dict[str, Any] | None:
    """Own RSTP priority, and whether this switch is the root."""
    priority, own, root = table.get("2.0"), table.get("3.0"), table.get("4.0")
    if not isinstance(priority, int) or not 0 <= priority <= 61440:
        return None
    return {"priority": priority, "root": isinstance(own, bytes) and own == root}


def stp_port(w: dict[str, dict[str, Any]], ifindex: int) -> dict[str, Any] | None:
    """What the vendor table says about one port, or None where it says nothing. Truth values: 1 true, 2 false."""
    def flag(column: str) -> bool | None:
        v = w.get(column, {}).get(str(ifindex))
        return {1: True, 2: False}.get(v) if isinstance(v, int) else None

    cost = w.get(STP_COST, {}).get(str(ifindex))
    own, designated = (w.get(NETGEAR_CIST) or {}).get("3.0"), w.get(STP_DESIGNATED, {}).get(str(ifindex))
    # INFERRED (no role column in the MIB): a forwarding port whose segment is led by another bridge is the root port
    root_port = (isinstance(own, bytes) and isinstance(designated, bytes) and len(designated) == 8 and any(designated)
                 and designated != own and w.get(NETGEAR_STP_STATE, {}).get(str(ifindex)) == 3) or None
    counts = [v for c in STP_BPDU_COLUMNS if isinstance(v := w.get(c, {}).get(str(ifindex)), int) and v >= 0]
    found = {"edge": flag(STP_OPER_EDGE), "admin_edge": flag(STP_ADMIN_EDGE), "root_guard": flag(STP_ROOT_GUARD),
             "tcn_guard": flag(STP_TCN_GUARD), "cost": cost if isinstance(cost, int) and cost > 0 else None,
             "bpdu": sum(counts) if counts else None, "bpdu_guard": flag(STP_BPDU_GUARD), "bpdu_filter": flag(STP_BPDU_FILTER),
             "auto_edge": flag(STP_AUTO_EDGE), "loop_guard": flag(STP_LOOP_GUARD),
             "root_port": root_port}
    return {k: v for k, v in found.items() if v is not None} or None


def igmp_port(w: dict[str, dict[str, Any]], ifindex: int) -> dict[str, Any] | None:
    """IGMP snooping facts of one port: multicast router port (static), and how many learnt groups reach it."""
    router = w.get(SNOOP_ROUTER, {}).get(f"{ifindex}.1") == 1
    router6 = w.get(SNOOP_ROUTER, {}).get(f"{ifindex}.2") == 1
    groups = w.get("_group_count", {}).get(ifindex, 0)
    return {k: v for k, v in (("router", router), ("router6", router6), ("fwd_all", ifindex in w.get("_fwd_all", set())),
                              ("groups", groups)) if v} or None


def igmp_switch(w: dict[str, dict[str, Any]], vids: list[int], to_if) -> dict[str, Any] | None:
    """IGMP snooping of the whole switch, or None when the NETGEAR tables gave nothing."""
    on, querier = w.get(SNOOP_ON, {}).get("1"), w.get(SNOOP_QUERIER_ON, {}).get("1")
    per_vlan = {int(k.split(".")[0]): v for k, v in w.get(SNOOP_VLAN, {}).items() if k.endswith(".1") and k.split(".")[0].isdigit()}
    if on is None and not per_vlan:
        return None
    oper = {int(k.split(".")[0]): v for k, v in w.get(SNOOP_QUERIER_VLAN, {}).items() if k.endswith(".1") and k.split(".")[0].isdigit()}
    on6, per6 = w.get(SNOOP_ON, {}).get("2"), {int(k.split(".")[0]): v for k, v in w.get(SNOOP_VLAN, {}).items()
                                                   if k.endswith(".2") and k.split(".")[0].isdigit()}
    return {"on": None if on is None else on == 1, "querier_on": None if querier is None else querier == 1,
            **({"mld": {"on": on6 == 1, "vlans_on": sum(1 for v in vids if per6.get(v) == 1)}} if on6 is not None or per6 else {}),
            "vlans_on": sorted(v for v in vids if per_vlan.get(v) == 1),
            "vlans_off": sorted(v for v in vids if per_vlan.get(v) == 0),
            "queriers": sorted(v for v, m in oper.items() if m == 1 and v in vids),
            "groups": len(w.get(Q_GROUP_PORTS, {}))}


def group_counts(w: dict[str, dict[str, Any]], to_if) -> dict[int, int]:
    """Learnt multicast groups reaching each port (interface number)."""
    count: dict[int, int] = {}
    for value in w.get(Q_GROUP_PORTS, {}).values():
        if isinstance(value, bytes):
            for bp in portlist(value):
                count[to_if(bp)] = count.get(to_if(bp), 0) + 1
    return count


def hardware(sysv: dict[str, Any], w: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Serial number, firmware and MAC address of the switch itself; what it does not tell is left out."""
    classes = w.get(ENT_CLASS) or {}

    def own(column: str) -> str:
        # the chassis entry first: modules and SFPs have serial numbers too
        found = {k: t for k, v in (w.get(column) or {}).items() if (t := text(v))}
        order = sorted(found, key=lambda k: (classes.get(k) != 3, int(k) if k.isdigit() else 0))
        return found[order[0]] if order else ""

    versions = re.findall(r"(?<![\d.])\d+\.\d+\.\d+\.\d+(?![\d.])", text(sysv.get(SYS_DESCR)))
    mac = sysv.get(BRIDGE_ADDRESS)
    found = {"serial": own(ENT_SERIAL), "firmware": own(ENT_FIRMWARE) or (versions[0] if versions else ""),
             # NETGEAR has no object for it: the last of the versions in the description
             "boot": versions[-1] if len(set(versions)) > 1 else "",
             "mac": mac.hex(":") if isinstance(mac, bytes) and len(mac) == 6 and any(mac) else ""}
    return {k: v for k, v in found.items() if v}


def build_snapshot(sw: SwitchCfg, sysv: dict[str, Any], w: dict[str, dict[str, Any]],
                   poll_ms: int) -> dict[str, Any]:
    """Pure function: raw SNMP tables -> snapshot dict (unit-testable)."""
    model = sw.model or detect_model(*(text(v) for v in w[ENT_MODEL].values()),
                                     text(sysv.get(SYS_DESCR)))
    media = port_media(model)
    fiber_override = set(sw.fiber_ports or ())

    # bridge port -> ifIndex (UNVERIFIED on NETGEAR; identity if table missing)
    bp2if = _num(w[BASEPORT_IFINDEX])
    to_if = (lambda bp: bp2if.get(bp, bp)) if bp2if else (lambda bp: bp)
    pvid = {to_if(bp): v for bp, v in _num(w[Q_PVID]).items()}

    egress = _last(w[Q_CUR_EGRESS]) or _last(w[Q_STATIC_EGRESS])
    untag = _last(w[Q_CUR_UNTAGGED]) or _last(w[Q_STATIC_UNTAGGED])
    member_untagged: dict[int, set[int]] = {}
    member_tagged: dict[int, set[int]] = {}
    for vid, bitmap in egress.items():
        if not isinstance(bitmap, bytes):
            continue
        utg = set(portlist(untag.get(vid) or b"")) if isinstance(untag.get(vid), bytes) else set()
        for bp in portlist(bitmap):
            target = member_untagged if bp in utg else member_tagged
            target.setdefault(to_if(bp), set()).add(vid)
    vlans = {vid: text(name) for vid, name in _last(w[Q_VLAN_NAME]).items()}
    for vid in egress:
        vlans.setdefault(vid, "")

    poe: dict[int, str] = {}
    for k, v in w[PETH_DETECT].items():
        parts = k.split(".")
        if len(parts) == 2 and parts[0] == "1":
            poe[int(parts[1])] = POE_STATES.get(v, str(v))
    mw, fault = ({int(k.split(".")[1]): v for k, v in (w.get(oid) or {}).items()
                  if k.startswith("1.") and k.count(".") == 1 and isinstance(v, int)}
                 for oid in (NETGEAR_PETH_MW, NETGEAR_PETH_FAULT))
    poe_class: dict[int, int] = {}                # only meaningful while power is delivered
    for k, v in w.get(PETH_CLASS, {}).items():
        parts = k.split(".")
        if len(parts) == 2 and parts[0] == "1" and isinstance(v, int) and 1 <= v <= 5 and poe.get(int(parts[1])) == "delivering":
            poe_class[int(parts[1])] = v - 1

    lldp = lldp_neighbors(w, sw.host)
    fwd_all = {to_if(bp) for bitmap in w.get(Q_FORWARD_ALL_PORTS, {}).values() if isinstance(bitmap, bytes) for bp in portlist(bitmap)}
    w = {**w, "_group_count": group_counts(w, to_if), "_fwd_all": fwd_all}
    stp = _num(w.get(NETGEAR_STP_STATE, {}))
    sfp = optics(w)
    lag_of = _num(w.get(LAG_ATTACHED, {}))
    in_errors, out_errors = _num(w.get(IF_IN_ERRORS, {})), _num(w.get(IF_OUT_ERRORS, {}))

    names = {i: text(v) for i, v in _num(w[IF_NAME]).items()}
    types, admin, oper = _num(w[IF_TYPE]), _num(w[IF_ADMIN]), _num(w[IF_OPER])
    speed, alias = _num(w[IF_HIGH_SPEED]), _num(w[IF_ALIAS])
    eth = [i for i in sorted(names) if types.get(i) in ETHERNET_IFTYPES]
    if not types:                     # seen: a switch stopped answering this one table; its port names still tell
        eth = [i for i in sorted(names) if _NAME_RE.match(names[i])]
    missing = [what for what, column in (("interface names", IF_NAME), ("interface types", IF_TYPE),
                                         ("link state", IF_OPER), ("admin state", IF_ADMIN)) if not w.get(column)]
    netgear_style = any(_NAME_RE.match(names[i]) for i in eth)

    ports = []
    for seq, ifindex in enumerate(eth, start=1):
        m = _NAME_RE.match(names[ifindex])
        if netgear_style:
            if not m:
                continue  # LAGs, VLAN interfaces, CPU, loopback
            portno = int(m.group(3)) + 100 * int(m.group(2))  # slot != 0 -> add-on module
        else:
            portno = seq
        if fiber_override:
            med = "fiber" if portno in fiber_override else "copper"
        else:
            med = media[portno - 1] if 0 < portno <= len(media) else "copper"
        untagged = sorted(member_untagged.get(ifindex, ()))
        ports.append({
            "ifindex": ifindex,
            "port": portno,
            "name": names[ifindex],
            "alias": text(alias.get(ifindex)),
            "media": med,
            "admin": "up" if admin.get(ifindex) == 1 else "down",
            "oper": OPER_STATES.get(oper.get(ifindex), "unknown"),
            "speed": speed.get(ifindex) or 0,
            "pvid": pvid.get(ifindex),
            "untagged": untagged,
            "tagged": sorted(member_tagged.get(ifindex, set()) - set(untagged)),
            "poe": poe.get(portno),
            **({"poe_mw": mw[portno]} if mw.get(portno) else {}),
            **({"poe_fault": POE_FAULTS[fault[portno]]} if fault.get(portno) in POE_FAULTS else {}),
            **({"poe_class": poe_class[portno]} if portno in poe_class else {}),
            "neighbors": lldp.get(ifindex, []) if admin.get(ifindex) == 1 else [],
            # a port without link blocks nothing worth showing
            "stp": STP_STATES.get(stp.get(ifindex)) if oper.get(ifindex) == 1 else None,
            # spanning tree runs on a link aggregation, not on its members: its root port is each of them
            **({"stpx": more} if (more := {**(stp_port(w, ifindex) or {}), **({"root_port": True} if lag_of.get(ifindex) not in (None, 0, ifindex)
                                                                               and (stp_port(w, lag_of[ifindex]) or {}).get("root_port") else {})}) else {}),
            **({"mcast": cast} if (cast := igmp_port(w, ifindex)) else {}),
            **({"optic": sfp[ifindex]} if ifindex in sfp else {}),
            # a port that is not aggregated names itself or nothing
            **({"lag": names[lag_of[ifindex]]} if lag_of.get(ifindex) not in (None, 0, ifindex)
               and lag_of[ifindex] in names else {}),
            **({"errors": [in_errors.get(ifindex) or 0, out_errors.get(ifindex) or 0]}
               if in_errors.get(ifindex) or out_errors.get(ifindex) else {}),
        })
    ports.sort(key=lambda p: p["port"])

    uptime = sysv.get(SYS_UPTIME)
    box, rstp = health(w), bridge(w.get(NETGEAR_CIST) or {})
    budget = {k: sum(v for v in _num(w.get(oid, {})).values() if isinstance(v, int))
              for k, oid in (("total", PETH_MAIN_POWER), ("used", PETH_MAIN_USED))}
    return {
        **({"poe_budget": budget} if budget["total"] > 0 else {}),
        **({"missing": missing} if missing else {}),
        **({"health": box} if box else {}),
        **({"rstp": rstp} if rstp else {}),
        **({"igmp": snoop} if (snoop := igmp_switch(w, sorted(vlans), to_if)) else {}),
        "model": model,
        **({"hw": hw} if (hw := hardware(sysv, w)) else {}),
        "sys": {"name": text(sysv.get(SYS_NAME)), "descr": text(sysv.get(SYS_DESCR)),
                "location": text(sysv.get(SYS_LOCATION)),
                "uptime_s": round(uptime / 100) if isinstance(uptime, int) else None},
        "vlans": {str(k): v for k, v in sorted(vlans.items())},
        "ports": ports,
        "poll_ms": poll_ms,
    }


async def measure(sw: SwitchCfg) -> dict[str, Any]:
    """Reads every table of a poll one after the other, and times each, to tell a slow switch from a slow program:
    the time of one single request (best of three) next to the time of each table and the answers it needed."""
    s = Session(sw)
    await s.open()
    trips = []
    for _ in range(3):
        begun = time.monotonic()
        await s.get([SYS_UPTIME])
        trips.append(round((time.monotonic() - begun) * 1000, 1))
    tables, started = [], time.monotonic()
    for column in COLUMNS:
        s.requests = 0
        begun = time.monotonic()
        error = ""
        try:
            rows = len(await s._walk(column, None))
        except (ConnectionError, OSError) as exc:
            rows, error = 0, explain(exc)[:120]
        tables.append({"table": TABLE_NAMES.get(column, column), "ms": round((time.monotonic() - begun) * 1000),
                       "rows": rows, "requests": s.requests, "error": error})
    return {"request_ms": min(trips), "total_ms": round((time.monotonic() - started) * 1000), "tables": tables}


# the readable name of a table for the page that shows what each one costs
TABLE_NAMES = {v: k.lower().replace("_", " ") for k, v in list(globals().items())
               if k.isupper() and isinstance(v, str) and v[:1].isdigit()}
