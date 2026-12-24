"""Topology map: switches and their links from the stored LLDP data, and saved layouts.

Nothing is polled or probed here. LLDP names and port IDs are claims of the devices.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from . import access
from . import auth as authmod, neighbors
from .config import AppCfg
from .models import is_switch

log = logging.getLogger("switch_overview.topology")


def _vlans(port: dict[str, Any]) -> set[int]:
    return set(port.get("untagged") or []) | set(port.get("tagged") or [])


def _pair(x_ports: list[dict], y_ports: list[dict]) -> list[tuple[dict | None, dict | None]]:
    """Matches the ports of two switches that see each other (several links possible):
    first by the port ID one reports about the other, the rest in port order."""
    rest, pairs, open_x = list(y_ports), [], []
    for x in x_ports:
        y = next((y for y in rest if x["lldp"].get("port_id") == y.get("name")
                  or y["lldp"].get("port_id") == x.get("name")), None)
        if y:
            rest.remove(y)
            pairs.append((x, y))
        else:
            open_x.append(x)
    pairs += zip(open_x, rest)
    pairs += [(x, None) for x in open_x[len(rest):]]
    pairs += [(None, y) for y in rest[len(open_x):]]
    return pairs


MAX_DIFF = 200


def _way(port: dict[str, Any], vid: int) -> str:
    return "untagged" if vid in (port.get("untagged") or []) else "tagged" if vid in (port.get("tagged") or []) else "none"


def vlan_diff(pa: dict[str, Any] | None, pb: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The VLANs the two ends of a link carry differently: [{vlan, a, b}] with untagged | tagged | none per end."""
    if not (pa and pb):
        return []
    every = set(pa.get("untagged") or []) | set(pa.get("tagged") or []) | set(pb.get("untagged") or []) | set(pb.get("tagged") or [])
    return [{"vlan": v, "a": _way(pa, v), "b": _way(pb, v)} for v in sorted(every) if _way(pa, v) != _way(pb, v)][:MAX_DIFF]


def shared_entries(cfg: AppCfg, rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    """{entry added at a VRRP/CARP address: the real router holding that address}: the same router seen twice."""
    held = {sid: neighbors.virtual_addresses(row.get("snapshot")) for sid, row in rows.items()}
    found = {}
    for sw in cfg.all_switches():
        if sw.kind != "router":
            continue
        for other, addresses in held.items():
            if sw.host in addresses and other != sw.id and (real := cfg.switch(other)) and real.host not in addresses:
                found[sw.id] = other
                break
    return found


def build(cfg: AppCfg, rows: dict[str, dict[str, Any]], site_ids: str | list[str] = "") -> dict[str, Any]:
    """rows: switch id -> {"snapshot", "error"}. With one or several sites: the switches of others
    are marked external; the map draws them in the background."""
    ghosts = shared_entries(cfg, rows)                  # they name no device and take no links
    sys_names = neighbors.names_of({sid: row for sid, row in rows.items() if sid not in ghosts})
    seen: dict[tuple[str, str], dict[str, list]] = {}
    devices, names, carried = [], {}, {}
    for sw in cfg.all_switches():
        snap = (rows.get(sw.id) or {}).get("snapshot") or {}
        names.update({k: v for k, v in (snap.get("vlans") or {}).items() if v})
        carried[sw.id] = set()
        for port in snap.get("ports") or []:
            carried[sw.id] |= _vlans(port)
            linked, others = set(), 0
            for lldp in neighbors.of(port):
                other = neighbors.known_switch(cfg, sw.id, lldp, sys_names)
                other = ghosts.get(other, other)
                if not other:                  # the first keeps the id saved layouts know
                    devices.append({"id": f"dev:{sw.id}:{port['port']}" + (f":{others}" if others else ""),
                                    "switch": sw.id, "port": port["port"],
                                    "name": lldp.get("sys_name") or lldp.get("port_id") or "unknown",
                                    "address": lldp.get("address") or "", "vlans": sorted(_vlans(port)),
                                    "up": port.get("oper") == "up", "blocked": port.get("stp") == "blocked",
                                    "off": sw.id in cfg.disabled})
                    others += 1
                elif other not in linked:
                    linked.add(other)
                    pair = tuple(sorted((sw.id, other)))
                    seen.setdefault(pair, {pair[0]: [], pair[1]: []})[sw.id].append({**port, "lldp": lldp})
    chosen = [s for s in ([site_ids] if isinstance(site_ids, str) else site_ids) if s]
    wanted = set().union(*(cfg.within(s) for s in chosen))
    inside = {s.id for s in cfg.all_switches() if not chosen or s.site_id in wanted or wanted & set(s.also)}
    links = []
    for (a, b), ports in seen.items():
        only = access.link_vlans(cfg, a, b)
        for pa, pb in _pair(ports[a], ports[b]):
            if only is not None:
                pa, pb = ({**p, "untagged": [v for v in p.get("untagged") or [] if v in only],
                           "tagged": [v for v in p.get("tagged") or [] if v in only]} if p else None for p in (pa, pb))
            known = pa or pb
            vlans = (_vlans(pa) if pa else set()) | (_vlans(pb) if pb else set())
            links.append({
                "a": a, "b": b,
                "a_port": pa["port"] if pa else None, "b_port": pb["port"] if pb else None,
                "speed": known.get("speed") or 0, "up": known.get("oper") == "up",
                "vlans": sorted(vlans),
                # spanning tree holds one end back: nothing flows over this link
                "blocked": any(p and p.get("stp") == "blocked" for p in (pa, pb)),
                # which end holds it back (switch, port): the end spanning tree has blocked
                "blocked_at": [{"switch": sid, "port": p["port"]} for sid, p in ((a, pa), (b, pb)) if p and p.get("stp") == "blocked"],
                "diff": vlan_diff(pa, pb),
                "off": a in cfg.disabled or b in cfg.disabled,      # old news of a disabled switch
                # the two ends do not carry the same VLANs the same way
                "mismatch": bool(pa and pb) and (set(pa.get("untagged") or []) != set(pb.get("untagged") or [])
                                                 or set(pa.get("tagged") or []) != set(pb.get("tagged") or [])),
            })
    nodes = []
    for sw in cfg.all_switches():
        row = rows.get(sw.id) or {}
        site = cfg.site(sw.site_id)
        nodes.append({"id": sw.id, "name": sw.name, "host": sw.host, "site_id": site.id,
                      "site_name": cfg.label(site), "external": sw.id not in inside,
                      "kind": sw.kind,
                      "model": (row.get("snapshot") or {}).get("model") or "",
                      "state": "disabled" if sw.id in cfg.disabled else
                               "bad" if row.get("error") else "ok" if row.get("snapshot") else "none",
                      "vlans": sorted(carried.get(sw.id, ())),
                      "priority": ((row.get("snapshot") or {}).get("rstp") or {}).get("priority"),
                      "problems": ((row.get("snapshot") or {}).get("health") or {}).get("problems") or [],
                      "also": [cfg.label(s) for s in map(cfg.site, sw.also) if s]})
    if chosen:                         # the cores and aggregates that join the shown switches into one topology: dimmed, not hidden
        for sid in needed_spine(cfg, {n["id"] for n in nodes if not n["external"]}, links):
            next(n for n in nodes if n["id"] == sid)["spine"] = True
    for node in nodes:
        if node["id"] in ghosts:
            node["virtual"] = True
    return {"nodes": nodes, "links": links, "vlan_names": names,
            "devices": [d for d in devices if d["switch"] in inside]}


MAX_SPINE = 60


def _port_of(rows: dict[str, dict[str, Any]], switch_id: str, number: int | None) -> dict[str, Any] | None:
    for port in ((rows.get(switch_id) or {}).get("snapshot") or {}).get("ports") or []:
        if number is not None and port.get("port") == number:
            return port
    return None


def needed_spine(cfg: AppCfg, visible: set[str], links: list[dict[str, Any]]) -> set[str]:
    """Hidden switches that join switches the user sees which are not linked among themselves:
    on a shortest way between two of them, through hidden switches only (the cores and aggregates).
    A leaf of a hidden site is never one of them."""
    near: dict[str, set[str]] = {}
    for link in links:
        near.setdefault(link["a"], set()).add(link["b"])
        near.setdefault(link["b"], set()).add(link["a"])
    hidden = {sw.id for sw in cfg.all_switches() if sw.id not in visible and sw.id not in cfg.disabled}
    part: dict[str, str] = {}                            # which visible switches are linked among themselves
    for start in sorted(visible):
        if start in part:
            continue
        part[start], todo = start, [start]
        while todo:
            for other in near.get(todo.pop(), ()):
                if other in visible and other not in part:
                    part[other] = start
                    todo.append(other)

    def steps(source: str) -> dict[str, int]:
        found, queue = {source: 0}, [source]
        for at in queue:
            for other in near.get(at, ()):
                if other not in found and (other in hidden or other in visible):
                    found[other] = found[at] + 1
                    if other in hidden:                  # a visible switch ends a way, it is not on the way
                        queue.append(other)
        return found

    reach = {sid: steps(sid) for sid in visible if near.get(sid)}
    needed: set[str] = set()
    ids = sorted(reach)
    for i, u in enumerate(ids):
        for v in ids[i + 1:]:
            if part[u] == part[v] or v not in reach[u]:
                continue
            length = reach[u][v]
            needed |= {w for w in hidden if w in reach[u] and w in reach[v] and reach[u][w] + reach[v][w] == length}
            if len(needed) > MAX_SPINE:
                return set(sorted(needed)[:MAX_SPINE])
    return needed


def add_spine(data: dict[str, Any], cfg: AppCfg, seen: AppCfg, rows: dict[str, dict[str, Any]],
              everything: dict[str, dict[str, Any]], chosen: list[str]) -> None:
    """For a user who sees only some sites: the cores and aggregates that join their switches, so that the map
    is not a heap of islands. Bare nodes: the name and the links, nothing else (no address, model, VLANs, ports of
    the hidden switch, no state). rows: what the user may see (scrubbed); everything: the stored data of all."""
    visible = {sw.id for sw in seen.all_switches()}
    if not visible or len(visible) == len(cfg.all_switches()):
        return
    full = build(cfg, everything)["links"]
    needed = needed_spine(cfg, visible, full)
    if not needed:
        return
    for sid in sorted(needed):
        sw = cfg.switch(sid)
        data["nodes"].append({"id": sid, "name": sw.name, "host": "", "site_id": f"bare:{sid}", "site_name": "",
                              "external": bool(chosen), "model": "", "state": "none", "vlans": [], "priority": None,
                              "problems": [], "also": [], "bare": True})
    for link in full:
        a, b = link["a"], link["b"]
        if not ({a, b} <= visible | needed) or not ({a, b} & needed):
            continue
        ends = [(x, port) for x, port in ((a, link["a_port"]), (b, link["b_port"])) if x in visible]
        port = _port_of(rows, *ends[0]) if ends else None          # the end the user may see; the hidden end is not told
        data["links"].append({
            "a": a, "b": b, "a_port": link["a_port"] if a in visible else None, "b_port": link["b_port"] if b in visible else None,
            "speed": (port.get("speed") or 0) if port else 0, "up": port.get("oper") == "up" if port else True,
            "vlans": sorted(_vlans(port)) if port else [], "blocked": bool(port and port.get("stp") == "blocked"),
            "off": False, "mismatch": False})


def add_found(data: dict[str, Any], cfg: AppCfg, rows: dict[str, dict[str, Any]],
              entries: list[dict[str, Any]]) -> None:
    """Discovered devices that are not added, linked to the switch (or found device) that
    reports them. Only those that hang off a switch of this map."""
    waiting = {e["host"]: e for e in entries}
    nodes = {n["id"]: n for n in data["nodes"]}
    added: dict[str, dict[str, Any]] = {}
    links: dict[tuple[str, str], dict[str, Any]] = {}
    # an address of a router or switch of the map (its own, or a shared one such as VRRP): the device is on the map already
    owned = {ip: sid for sid, row in rows.items() if sid in nodes and not nodes[sid]["external"]
             for ifc in ((row.get("snapshot") or {}).get("interfaces") or []) for ip in ifc.get("ips") or []}

    def link(parent: str, host: str, port: int, about: dict[str, Any]) -> None:
        node = nodes[parent]
        if host in owned and owned[host] != parent:
            if any({l["a"], l["b"]} == {parent, owned[host]} for l in data["links"]):
                return                                  # the link is drawn already
            links.setdefault((parent, host), {
                "a": parent, "b": owned[host], "a_port": port or None, "b_port": None,
                "speed": about.get("speed") or 0, "up": about.get("oper", "up") == "up",
                "vlans": sorted(_vlans(about)), "blocked": about.get("stp") == "blocked",
                "off": parent in cfg.disabled, "mismatch": False})
            return
        if host not in added:
            e = waiting[host]
            added[host] = nodes[f"found:{host}"] = {
                "id": f"found:{host}", "name": e["found_name"] or host, "host": host, "model": e["model"],
                "site_id": node["site_id"], "site_name": node["site_name"], "external": False,
                "found": True, "state": "found", "vlans": [],
                "other": not is_switch(e["model"], e.get("descr"))}
        links.setdefault((parent, host), {
            "a": parent, "b": f"found:{host}", "a_port": port or None, "b_port": None,
            "speed": about.get("speed") or 0, "up": about.get("oper", "up") == "up",
            "vlans": sorted(_vlans(about)), "blocked": about.get("stp") == "blocked",
            "off": parent in cfg.disabled, "mismatch": False})

    sys_names = neighbors.names_of(rows)
    for sw in cfg.all_switches():
        if sw.id not in nodes or nodes[sw.id]["external"]:
            continue
        for port in ((rows.get(sw.id) or {}).get("snapshot") or {}).get("ports") or []:
            for lldp in neighbors.of(port):
                if lldp.get("address") in waiting:
                    link(sw.id, lldp["address"], port["port"], port)
                elif lldp.get("chassis") and not neighbors.known_switch(cfg, sw.id, lldp, sys_names):
                    # asked at another address of the same device (see neighbors.ask_address)
                    name = (lldp.get("sys_name") or "").casefold()
                    for host, e in waiting.items():
                        if name and (e.get("found_name") or "").casefold() == name and e.get("seen_on") == sw.id \
                                and e.get("seen_port") == port["port"]:
                            link(sw.id, host, port["port"], port)
    more = True
    while more:                                     # chains behind found devices
        more = False
        for host, e in waiting.items():
            if host not in added and e["via"] in added:
                link(f"found:{e['via']}", host, e["via_port"], {})
                more = True
    data["nodes"] += added.values()
    data["links"] += links.values()
    data["devices"] = [d for d in data["devices"] if d["address"] not in added]


def add_declared(data: dict[str, Any], cfg: AppCfg, rows: dict[str, dict[str, Any]],
                 declared: list[dict[str, Any]], admin: bool) -> None:
    """Links an administrator declared, where both ends are shown: down as soon as one of the two ports has no link."""
    shown = {n["id"] for n in data["nodes"] if not n.get("bare")}
    for d in declared:
        a, b = d["router_id"], d["switch_id"]
        if a not in shown or b not in shown:
            continue
        port = _port_of(rows, b, d["switch_port"])
        detected = next((l for l in data["links"] if not l.get("declared")
                         and ((l["a"], l["b"], l.get("b_port")) == (a, b, d["switch_port"])
                              or (l["b"], l["a"], l.get("a_port")) == (a, b, d["switch_port"]))), None)
        if detected:                        # in use and seen by the switch: one line, with the router's interface
            if admin:
                detected["a_name" if detected["a"] == a else "b_name"] = d["router_port"]
            continue
        mine = next((i for i in ((rows.get(a) or {}).get("snapshot") or {}).get("interfaces") or []
                     if i.get("name") == d["router_port"]), None)
        data["links"].append({
            "a": a, "b": b, "a_port": None, "b_port": d["switch_port"], "declared": d["id"],
            **({"a_name": d["router_port"]} if admin else {}),       # interfaces of routers are for administrators
            "speed": (port or {}).get("speed") or 0, "vlans": [], "blocked": False, "mismatch": False,
            "up": bool(port and port.get("oper") == "up" and mine and mine.get("oper") == "up"),
            "off": a in cfg.disabled or b in cfg.disabled})


def declared_on(seen: AppCfg, declared: list[dict[str, Any]], switch_id: str, ports: list[dict[str, Any]], admin: bool) -> None:
    """Puts the declared links on the ports of a switch page: a router sends nothing on a standby port.
    Only routers the viewer sees; the name of the router's interface for administrators, as on the map."""
    for d in declared:
        router = seen.switch(d["router_id"])
        if d["switch_id"] != switch_id or not router:
            continue
        for port in ports:
            if port.get("port") == d["switch_port"] and not port.get("access"):
                port.setdefault("declared", []).append(
                    {"router_id": router.id, "router": router.name, "interface": d["router_port"] if admin else ""})


def router_uplinks(cfg: AppCfg, rows: dict[str, dict[str, Any]], declared: list[dict[str, Any]], rid: str) -> list[dict[str, Any]]:
    """Where a router hangs: switch ports that see it over LLDP, and the links declared for it (a standby uplink).
    "interface" is the router's name for its end, empty where the switch does not learn it."""
    sys_names = neighbors.names_of(rows)
    names = [i.get("name") or "" for i in ((rows.get(rid) or {}).get("snapshot") or {}).get("interfaces") or []]
    found = []
    for sw in cfg.all_switches():
        if sw.kind == "router":
            continue
        for port in ((rows.get(sw.id) or {}).get("snapshot") or {}).get("ports") or []:
            for n in neighbors.of(port):
                if neighbors.known_switch(cfg, sw.id, n, sys_names) != rid:
                    continue
                said = [str(n.get(k) or "") for k in ("port_id", "port_desc")]
                mine = next((x for s in said for x in (s, s.rsplit("/", 1)[-1]) if x in names), "")
                found.append({"switch_id": sw.id, "switch": sw.name, "port": port["port"], "interface": mine, "declared": None,
                              "up": port.get("oper") == "up", "blocked": port.get("stp") == "blocked"})
    for d in declared:
        sw = cfg.switch(d["switch_id"])
        if d["router_id"] != rid or not sw:
            continue
        port = _port_of(rows, sw.id, d["switch_port"]) or {}
        # the switch hears the router on that very port: then it is an uplink in use, and the declaration says
        # which physical interface it is (a router may announce only its virtual ones)
        seen_there = [u for u in found if u["declared"] is None and (u["switch_id"], u["port"]) == (sw.id, d["switch_port"])]
        found = [u for u in found if u not in seen_there]
        found.append({"switch_id": sw.id, "switch": sw.name, "port": d["switch_port"], "interface": d["router_port"],
                      "declared": d["id"], **({"active": True} if seen_there else {}), "up": port.get("oper") == "up", "blocked": port.get("stp") == "blocked"})
    return found


def vrrp_roles(cfg: AppCfg, pairs: list, seen: AppCfg | None = None) -> dict[str, dict[str, str]]:
    """{router id: {"role": "master" | "backup", "with": name of the other one, if the viewer sees it}}."""
    out: dict[str, dict[str, str]] = {}
    for master, backup in pairs:
        if cfg.switch(master) and cfg.switch(backup):
            for own, role, other in ((master, "master", backup), (backup, "backup", master)):
                peer = (seen or cfg).switch(other)
                out[own] = {"role": role, "with": peer.name if peer else ""}
    return out


class Pair(BaseModel):
    """The failover router of a router; empty: none."""
    model_config = {"extra": "forbid"}
    router_id: str = Field(max_length=255)
    backup_id: str = Field(max_length=255)


class Declared(BaseModel):
    """A link SNMP cannot see: router interface to switch port."""
    model_config = {"extra": "forbid"}
    router_id: str = Field(max_length=255)
    router_port: str = Field(min_length=1, max_length=255)
    switch_id: str = Field(max_length=255)
    switch_port: int = Field(ge=1, le=10000)


class Layout(BaseModel):
    """A saved view: node positions, visible area and filters."""
    site: str = Field("", max_length=255)
    more: list[str] = Field([], max_length=50)       # further sites shown together with it
    positions: dict[str, tuple[float, float]] = Field(max_length=5000)
    view: tuple[float, float, float, float]
    devices: bool = False
    core: bool = True                    # a site's map shows the core and the way to it
    routers: bool = True                 # routers and firewalls shown
    speed: bool = False                  # link speed labels
    warn: bool = False                   # mark links with differing VLAN settings
    vlan: int | None = Field(None, ge=1, le=4094)

    model_config = {"extra": "forbid", "allow_inf_nan": False}

    @field_validator("positions")
    @classmethod
    def _bounded(cls, v):
        if any(len(k) > 300 or max(abs(x), abs(y)) > 1e6 for k, (x, y) in v.items()):
            raise ValueError("positions out of range")
        return v


MAX_VIEW_BYTES = 300_000


def layout_key(sites: list[str]) -> str:
    """One saved view per site, and one per combination of sites."""
    return "\n".join(sorted({s for s in sites if s}))


def register(app: FastAPI, state: dict[str, Any], cfg: AppCfg, require_user, same_origin,
             vlan_colors, found_for) -> None:
    def owner(user: dict[str, Any]) -> tuple[str, str]:
        return user["source"], authmod.name_key(user["source"], user["username"])

    def scope(sites: list[str], seen: AppCfg = cfg) -> str:
        if len(sites) > 51 or any(s and not seen.site(s) for s in sites):
            raise HTTPException(404, "unknown site")
        return layout_key(sites)

    @app.get("/api/topology")
    async def topology(site: list[str] = Query([]), user=Depends(require_user)):
        seen = access.view(cfg, user)
        key = scope(site, seen)
        chosen = key.split("\n") if key else []
        store = state["store"]
        everything = await asyncio.to_thread(store.snapshots_all)
        whole = copy.deepcopy(everything) if seen is not cfg else everything     # access.rows_for scrubs in place
        rows = access.rows_for(cfg, seen, everything)
        data = build(seen, rows, chosen)
        if seen is not cfg:
            add_spine(data, cfg, seen, rows, whole, chosen)
        add_found(data, seen, rows, await found_for(user))
        add_declared(data, seen, whole, await asyncio.to_thread(store.links_declared), bool(user["admin"]))
        roles_ = vrrp_roles(cfg, await asyncio.to_thread(store.router_pairs), seen)
        for node in data["nodes"]:
            if node["id"] in roles_ and not node.get("bare"):
                node["vrrp"] = roles_[node["id"]]
        data["sites"] = [{"id": s.id, "name": seen.label(s)} for s in seen.sites]
        data["vlan_colors"] = await vlan_colors(chosen[0] if len(chosen) == 1 else "", user)
        own = await asyncio.to_thread(store.own_layout_get, *owner(user), key)
        layout = own or await asyncio.to_thread(store.layout_get, key)
        data["layout_own"] = own is not None
        if layout and seen is not cfg:      # positions of what is shown only; fit to it
            shown = {n["id"] for n in data["nodes"]} | {d["id"] for d in data["devices"]}
            layout = {**layout, "view": layout["view"] if own else None,
                      "positions": {k: v for k, v in layout["positions"].items() if k in shown}}
        if layout and not access.vlan_ok(seen, layout.get("vlan")):
            layout = {**layout, "vlan": None}           # the saved highlight is a VLAN this user does not see
        data["layout"] = layout
        return data

    def administrator(user=Depends(require_user)):
        if not user["admin"]:
            raise HTTPException(403, "only administrators declare links")
        return user

    @app.get("/api/routers/{router_id}/uplinks")
    async def uplinks(router_id: str, user=Depends(administrator)):
        router = cfg.switch(router_id)
        if not router or router.kind != "router":
            raise HTTPException(404, "unknown switch")
        store = state["store"]
        return {"uplinks": router_uplinks(cfg, await asyncio.to_thread(store.snapshots_all),
                                          await asyncio.to_thread(store.links_declared), router_id)}

    @app.post("/api/declared-links", dependencies=[Depends(same_origin)])
    async def declare(body: Declared, request: Request, user=Depends(administrator)):
        router, sw = cfg.switch(body.router_id), cfg.switch(body.switch_id)
        if not router or router.kind != "router" or not sw or sw.kind == "router":
            raise HTTPException(404, "unknown switch")
        store = state["store"]
        rows = await asyncio.to_thread(store.snapshots_all)
        names = [i.get("name") for i in ((rows.get(router.id) or {}).get("snapshot") or {}).get("interfaces") or []]
        if body.router_port not in names:
            raise HTTPException(422, "the router has no interface of this name")
        if not _port_of(rows, sw.id, body.switch_port):
            raise HTTPException(422, "the switch has no port with this number")
        await asyncio.to_thread(store.link_declare, router.id, body.router_port, sw.id, body.switch_port)
        request.state.journal_detail = f"{router.id} {body.router_port} to {sw.id} port {body.switch_port}"
        return {"ok": True}

    @app.post("/api/router-pairs", dependencies=[Depends(same_origin)])
    async def pair(body: Pair, request: Request, user=Depends(administrator)):
        routers = [cfg.switch(i) for i in (body.router_id, body.backup_id) if i]
        if not body.router_id or any(not r or r.kind != "router" for r in routers):
            raise HTTPException(404, "unknown router")
        if body.router_id == body.backup_id:
            raise HTTPException(422, "a router cannot be its own backup")
        await asyncio.to_thread(state["store"].router_pair_set, body.router_id, body.backup_id)
        request.state.journal_detail = f"{body.router_id} backup {body.backup_id or 'none'}"
        return {"ok": True}

    @app.delete("/api/declared-links/{link_id}", dependencies=[Depends(same_origin)])
    async def forget(link_id: int, request: Request, user=Depends(administrator)):
        if not await asyncio.to_thread(state["store"].link_forget, link_id):
            raise HTTPException(404, "this link is gone")
        request.state.journal_detail = str(link_id)
        return {"ok": True}

    @app.post("/api/layout", dependencies=[Depends(same_origin)])
    async def save(body: Layout, user=Depends(require_user)):
        key = scope([body.site, *body.more], access.view(cfg, user))
        data = body.model_dump(exclude={"site", "more"})
        if len(json.dumps(data)) > MAX_VIEW_BYTES:          # every user may store views: keep them small
            raise HTTPException(422, "this map view is too large to save")
        if not await asyncio.to_thread(state["store"].own_layout_set, *owner(user), key, data):
            raise HTTPException(409, "you have too many saved map views: reset one first")
        return {"ok": True}

    @app.delete("/api/layout", dependencies=[Depends(same_origin)])
    async def remove(site: list[str] = Query([]), user=Depends(require_user)):
        key = scope(site, access.view(cfg, user))
        store = state["store"]
        if await asyncio.to_thread(store.own_layout_get, *owner(user), key) is not None:
            await asyncio.to_thread(store.own_layout_set, *owner(user), key, None)
        elif user["admin"]:         # none of their own: the view an older version saved for everyone
            await asyncio.to_thread(store.layout_set, key, None)
            log.info("user %s reset the shared map '%s'", user["username"], key.replace("\n", " + ") or "all sites")
        return {"ok": True}
