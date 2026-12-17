"""Generated switch data for trying the app without switches (`demo: true`).

Produces the same snapshot format as snmp.poll_switch. Data is stable per
switch id, so the UI looks the same on every start.
"""
from __future__ import annotations

import asyncio
import random
from typing import Any

from .config import SwitchCfg
from .models import port_media

_MODELS = ["M4250-26G4F-PoE+", "M4250-10G2F-PoE+", "M4350-24X4V", "M4250-40G8F-PoE+"]
_VLANS = {1: "default", 10: "Dante-Primary", 11: "Dante-Secondary", 20: "Video-NDI",
          30: "Control", 40: "Management", 50: "Lighting-sACN"}
_DEVICES = ["Stagebox", "DSP-Core", "Wireless-Receiver", "Mixing-Console", "PTZ-Camera",
            "Touch-Panel", "Amplifier", "Video-Encoder", "Lighting-Node"]


def _ports(sw: SwitchCfg, rnd: random.Random, model: str) -> list[dict[str, Any]]:
    media = port_media(model)
    ports = []
    for i, med in enumerate(media, start=1):
        uplink = i > len(media) - 2              # last two ports: trunks
        up = uplink or rnd.random() < 0.65
        vid = 40 if uplink else rnd.choice([10, 10, 11, 20, 30, 50, 1])
        tagged = sorted(v for v in _VLANS if v not in (1, 40)) if uplink else (
            [11] if vid == 10 and rnd.random() < 0.2 else [])
        ports.append({
            "ifindex": i, "port": i, "name": f"0/{i}",
            "alias": "Uplink" if uplink else rnd.choice(["", "", f"Room {rnd.randint(1, 30)}",
                                                          f"Rack {rnd.choice('ABC')}{rnd.randint(1, 9)}"]),
            "media": med, "admin": "up", "oper": "up" if up else "down",
            "speed": (10000 if "M4350" in model or med == "fiber" else 1000) if up else 0,
            "pvid": vid, "untagged": [vid], "tagged": tagged,
            "poe": ("delivering" if up else "searching") if med == "copper" and "PoE" in model else None,
            "neighbors": [{"sys_name": rnd.choice(_DEVICES), "port_desc": "eth0",
                           "address": f"203.0.113.{rnd.randint(1, 254)}"}]
                         if up and rnd.random() < 0.6 else [],
            "stp": "forwarding" if up else None,
            **({"lag": "lag 1"} if uplink and "Core" in sw.name else {}),
            **({"errors": [17, 0]} if i == 3 and sw.name == "Floor 2" else {}),
        })
    return ports


async def identify(sw: SwitchCfg) -> dict[str, str]:
    await asyncio.sleep(0.05)
    return {"name": f"demo-{sw.host.rsplit('.', 1)[-1]}", "descr": "M4250-10G2XF-PoE+ (demo)",
            "model": "M4250-10G2XF-PoE+"}


def _hardware(sw: SwitchCfg) -> dict[str, str]:
    rnd = random.Random(f"hw:{sw.id}")           # its own sequence: the rest of the demo data stays as it was
    return {"serial": f"DEMO{rnd.randrange(10**8):08d}", "firmware": f"13.0.{rnd.randint(2, 4)}.{rnd.randint(1, 30)}",
            "mac": ":".join(["02", "00", *(f"{rnd.randrange(256):02x}" for _ in range(4))])}


async def poll_switch(sw: SwitchCfg) -> dict[str, Any]:
    await asyncio.sleep(0.05)
    if sw.host.endswith(".99"):  # demo: one unreachable switch
        raise ConnectionError("No SNMP response received before timeout (demo)")
    if sw.kind == "router":
        return {"model": "RouterOS", "kind": "router", "sys": {"name": sw.name, "descr": "RouterOS (demo)"},
                "interfaces": [{"name": "ether1", "type": "ether", "comment": "uplink"}] + [
                    {"name": f"vlan{v}", "type": "vlan", "comment": str(n), "vlan": v} for v, n in list(_VLANS.items())[:4]]}
    rnd = random.Random(sw.id)
    model = sw.model or rnd.choice(_MODELS)
    broken = sw.name == "Floor 2"            # demo: one switch with a failed fan
    return {
        "model": model,
        "hw": _hardware(sw),
        "sys": {"name": sw.name.replace(" ", "-"), "descr": f"{model} (demo)",
                "location": "Demo", "uptime_s": rnd.randint(100_000, 5_000_000)},
        "vlans": {str(k): v for k, v in _VLANS.items()},
        "ports": (ports := _ports(sw, rnd, model)),
        "poll_ms": rnd.randint(40, 180),
        **({"poe_budget": {"total": 480, "used": 8 * sum(p["poe"] == "delivering" for p in ports)}} if "PoE" in model else {}),
        "seen": _seen(sw, rnd, ports),
        "rstp": {"priority": 0 if "Core" in sw.name else 8192 if "FOH" in sw.name else 32768, "root": "Core" in sw.name},
        "health": {"temp": rnd.randint(31, 52), "psus": ["ok", "standby"] if "Core" in sw.name else ["ok"],
                   "fans": [{"state": "failed" if broken and n == 1 else "ok", "rpm": "0" if broken and n == 1 else str(rnd.randint(4100, 4700))}
                            for n in range(2)],
                   "problems": ["Fan 2: failed"] if broken else []},
    }


def _seen(sw: SwitchCfg, rnd: random.Random, ports: list[dict[str, Any]]) -> dict[str, list]:
    """Made-up client devices (locally administered addresses) on some ports."""
    macs, arp = [], []
    for p in ports[:-2]:
        if p["oper"] != "up" or rnd.random() < 0.4:
            continue
        mac = "02" + "".join(f"{rnd.randrange(256):02x}" for _ in range(5))
        macs.append((p.get("pvid") or 1, mac, p["port"]))
        arp.append((mac, f"198.18.{rnd.randrange(250)}.{rnd.randrange(1, 250)}"))
    return {"macs": macs, "arp": arp}


async def arp_table(sw: SwitchCfg) -> list[tuple[str, str]]:
    await asyncio.sleep(0.05)
    return [("020000000001", "198.18.0.1")]


async def measure(sw: SwitchCfg) -> dict[str, Any]:
    await asyncio.sleep(0.05)
    tables = [{"table": name, "ms": ms, "rows": rows, "requests": max(1, rows // 50 + 1), "error": ""}
              for name, ms, rows in (("if oper", 410, 64), ("if name", 380, 64), ("snoop on", 440, 2), ("q fdb port", 1250, 874))]
    return {"request_ms": 3.2, "total_ms": sum(t["ms"] for t in tables), "tables": tables}
