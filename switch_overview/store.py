"""SQLite storage of the latest snapshot per switch.

Small tables; the snapshot is stored as JSON. Writes are serialized with a
lock and executed in a worker thread so the event loop never blocks on disk.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from typing import Any

from . import history, neighbors, otp, snmp

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (         -- device search: kept client_search_days
    mac        TEXT NOT NULL,
    switch_id  TEXT NOT NULL,
    vlan       INTEGER NOT NULL,
    port       INTEGER NOT NULL,
    peers      INTEGER NOT NULL,    -- addresses seen on that port: few = the device sits there
    seen       REAL NOT NULL,
    PRIMARY KEY (mac, switch_id, vlan)
);
CREATE TABLE IF NOT EXISTS client_addresses (
    mac   TEXT NOT NULL,
    ip    TEXT NOT NULL,
    ptr   TEXT,                     -- NULL: not looked up yet
    seen  REAL NOT NULL,
    PRIMARY KEY (mac, ip)
);
CREATE TABLE IF NOT EXISTS arp_sources (     -- gateways whose ARP table is read
    host       TEXT PRIMARY KEY,
    snmp_from  TEXT NOT NULL,
    last       REAL,
    entries    INTEGER NOT NULL DEFAULT 0,
    error      TEXT
);
CREATE TABLE IF NOT EXISTS sites (           -- created in the web UI, or put into a structure there
    id    TEXT PRIMARY KEY,
    name  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS virtual_addresses (  -- VRRP/CARP addresses routers were seen to hold: never a device
    ip        TEXT NOT NULL,
    router_id TEXT NOT NULL,       -- kept when the router is removed: its address still names no device
    PRIMARY KEY (ip, router_id)
);
CREATE TABLE IF NOT EXISTS router_pairs (    -- the failover router an administrator set for a router
    backup_id TEXT PRIMARY KEY,
    master_id TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS declared_links (  -- map: links SNMP cannot see (a standby uplink), set by administrators
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    router_id   TEXT NOT NULL,
    router_port TEXT NOT NULL,
    switch_id   TEXT NOT NULL,
    switch_port INTEGER NOT NULL,
    UNIQUE (router_id, router_port)
);
CREATE TABLE IF NOT EXISTS racks (           -- Inventory > Racks (racks.py)
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    site_id   TEXT NOT NULL DEFAULT '',
    location  TEXT NOT NULL DEFAULT '',
    height    INTEGER NOT NULL DEFAULT 42,
    note      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rack_devices (    -- what else is in a rack: labelled, never polled
    id        TEXT PRIMARY KEY,
    rack_id   TEXT NOT NULL,
    name      TEXT NOT NULL,
    kind      TEXT NOT NULL DEFAULT '',
    note      TEXT NOT NULL DEFAULT '',
    position  INTEGER,
    units     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS switch_racks (    -- the rack of a switch (rack = its name, as shown), and where in it
    switch_id TEXT PRIMARY KEY,
    rack      TEXT NOT NULL,
    rack_id   TEXT,
    position  INTEGER,                       -- the lowest unit it occupies
    units     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS site_floors (     -- optional label in front of a site's name
    site_id    TEXT PRIMARY KEY,
    floor      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS site_parents (    -- subsites
    site_id    TEXT PRIMARY KEY,
    parent_id  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS networks (        -- subnets added in the web UI
    network    TEXT PRIMARY KEY,
    added_by   TEXT NOT NULL,
    added_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS switch_state (
    switch_id  TEXT PRIMARY KEY,
    last_poll  REAL NOT NULL,       -- unix time of the last attempt
    last_ok    REAL,                -- unix time of the last successful poll
    error      TEXT,                -- error of the last attempt, NULL if ok
    snapshot   TEXT,                -- JSON of the last successful poll
    summary    TEXT                 -- small JSON for the site list (model, ports up ...)
);
CREATE TABLE IF NOT EXISTS vlan_colors (
    vlan       INTEGER PRIMARY KEY, -- imported through the UI for all sites
    color      TEXT NOT NULL,       -- #rrggbb, what is shown
    type       TEXT NOT NULL DEFAULT '',  -- profile type from the switch export, e.g. "Audio Dante"
    imported   TEXT                 -- the colour of the import (colour is another one after a change by hand)
);
CREATE TABLE IF NOT EXISTS site_vlan_colors (  -- imported for one site; wins over vlan_colors
    site       TEXT NOT NULL,
    vlan       INTEGER NOT NULL,
    color      TEXT NOT NULL,
    type       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (site, vlan)
);
CREATE TABLE IF NOT EXISTS roles (
    name   TEXT PRIMARY KEY COLLATE NOCASE,
    rights TEXT NOT NULL            -- comma separated: switches, discover, colors
);
CREATE TABLE IF NOT EXISTS grants (          -- a role for a user or directory group, on one site
    kind   TEXT NOT NULL,           -- user | group
    source TEXT NOT NULL,           -- local | htpasswd | ldap | oidc
    name   TEXT NOT NULL,
    role   TEXT NOT NULL COLLATE NOCASE,
    site   TEXT NOT NULL,
    PRIMARY KEY (kind, source, name, role, site)
);
CREATE TABLE IF NOT EXISTS user_otp (        -- one-time passwords (TOTP) of password users
    source     TEXT NOT NULL,
    username   TEXT NOT NULL,                -- as in users (ldap: lower case)
    secret     TEXT NOT NULL DEFAULT '',     -- encrypted (otp.Vault); '' = not set up
    enabled    INTEGER NOT NULL DEFAULT 0,
    last_step  INTEGER NOT NULL DEFAULT 0,   -- a code (step) is accepted once
    grace      INTEGER NOT NULL,             -- logins left without a one-time password
    backup     TEXT NOT NULL DEFAULT '[]',   -- hashes of unused backup codes
    otp_exempt INTEGER NOT NULL DEFAULT 0,   -- 1: OTP skipped for this user (admin set)
    PRIMARY KEY (source, username)
);
CREATE TABLE IF NOT EXISTS sso_ids (         -- which provider account a SSO user name belongs to
    username TEXT PRIMARY KEY,
    subject  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS disabled (        -- switches taken out of polling in the web UI
    switch_id TEXT PRIMARY KEY,
    since     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS resets (          -- pending password reset links
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    stamp      TEXT NOT NULL,
    until      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS samples (         -- Status page: a week of figures
    at      REAL PRIMARY KEY,
    cpu     REAL,                            -- percent of the cores, 5 minute load
    memory  REAL,                            -- percent used
    polling REAL                             -- percent of the poll interval one round needs
);
CREATE TABLE IF NOT EXISTS settings (        -- set by administrators in the web UI
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (        -- the Intercom inbox (intercom.py): requests, announcements, system
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         REAL NOT NULL,
    changed    REAL NOT NULL,
    kind       TEXT NOT NULL,      -- request | report | announce | system
    source     TEXT NOT NULL DEFAULT '',       -- who wrote it
    username   TEXT NOT NULL DEFAULT '',
    to_kind    TEXT NOT NULL DEFAULT '',       -- admins | all | site | user | group
    to_name    TEXT NOT NULL DEFAULT '',
    topic      TEXT NOT NULL DEFAULT '',
    site       TEXT NOT NULL DEFAULT '',
    switch_id  TEXT NOT NULL DEFAULT '',
    text       TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT '',       -- requests: open | accepted | approved | denied | done | withdrawn
    decided_by TEXT NOT NULL DEFAULT '',
    answer     TEXT NOT NULL DEFAULT '',
    done       TEXT NOT NULL DEFAULT '',       -- what an approval gave
    groups     TEXT NOT NULL DEFAULT '',       -- the requester's directory groups then
    meta       TEXT NOT NULL DEFAULT '',       -- reports: title, page, browser, version, security
    acks       TEXT NOT NULL DEFAULT ''        -- who acknowledged it: {"source:user": [name, when]}
);
CREATE TABLE IF NOT EXISTS intercom_users (  -- per user: inbox read up to here; system messages wanted
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    seen     REAL NOT NULL DEFAULT 0,
    system   INTEGER NOT NULL DEFAULT 0,
    types    TEXT NOT NULL DEFAULT '',    -- message types wanted in the inbox (JSON list; '' = never chosen)
    mail     TEXT NOT NULL DEFAULT '',    -- message types wanted by mail (JSON list)
    PRIMARY KEY (source, username)
);
CREATE TABLE IF NOT EXISTS port_limits (     -- on a switch, a user or group works with these ports only (portlimits.py)
    switch_id TEXT NOT NULL,
    source    TEXT NOT NULL,
    subject   TEXT NOT NULL,
    grp       INTEGER NOT NULL,    -- 1: subject is a directory group
    ports     TEXT NOT NULL,
    vlans     TEXT NOT NULL,       -- "" = no VLAN restriction of its own
    PRIMARY KEY (switch_id, source, subject, grp)
);
CREATE TABLE IF NOT EXISTS config_store (    -- settings of the web UI, encrypted (settings.py)
    name  TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS switch_comments (   -- written by administrators, shown in the inventory
    switch_id TEXT PRIMARY KEY,
    text      TEXT NOT NULL,
    username  TEXT NOT NULL,
    at        REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS inventory_hidden (  -- rows a user has taken out of their own inventory lists
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    kind     TEXT NOT NULL,          -- switch | device | vendor | neighbour
    item     TEXT NOT NULL,
    PRIMARY KEY (source, username, kind, item)
);
CREATE TABLE IF NOT EXISTS device_comments (   -- a device (MAC address) as an asset: kept until the comment is removed
    mac      TEXT PRIMARY KEY,
    text     TEXT NOT NULL,
    source   TEXT NOT NULL,          -- who wrote it
    username TEXT NOT NULL,
    by_admin INTEGER NOT NULL,
    at       REAL NOT NULL,
    admin_at REAL,                   -- an administrator changed a user's comment
    last     TEXT NOT NULL           -- where the device was last seen (JSON)
);
CREATE TABLE IF NOT EXISTS user_sites (
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    site     TEXT NOT NULL,         -- a site this user (not an admin) may see
    PRIMARY KEY (source, username, site)
);
CREATE TABLE IF NOT EXISTS tags (            -- colour tags set by administrators
    name  TEXT PRIMARY KEY,
    color TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tag_items (       -- which site or switch carries which tag
    tag   TEXT NOT NULL,
    kind  TEXT NOT NULL,                     -- site | switch
    item  TEXT NOT NULL,
    PRIMARY KEY (tag, kind, item)
);
CREATE TABLE IF NOT EXISTS tag_users (       -- a user who may see what carries the tag (in addition to the sites)
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    tag      TEXT NOT NULL,
    PRIMARY KEY (source, username, tag)
);
CREATE TABLE IF NOT EXISTS tag_groups (      -- a directory group (LDAP, SSO) whose members may see what carries the tag
    source   TEXT NOT NULL,
    grp      TEXT NOT NULL,
    tag      TEXT NOT NULL,
    PRIMARY KEY (source, grp, tag)
);
CREATE TABLE IF NOT EXISTS tag_makers (      -- a tag on the devices whose maker matches a pattern (looks only)
    tag     TEXT NOT NULL,
    pattern TEXT NOT NULL,
    PRIMARY KEY (tag, pattern)
);
CREATE TABLE IF NOT EXISTS saved_lists (     -- a saved device search: the query is kept, the result is read again on recall
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    name     TEXT NOT NULL,
    mode     TEXT NOT NULL,                  -- maker | neighbour
    query    TEXT NOT NULL,
    vlan     INTEGER,
    shared   INTEGER NOT NULL DEFAULT 0      -- 1: every user can recall it (made by an administrator)
);
CREATE TABLE IF NOT EXISTS user_vlans (      -- the VLANs this user (not an admin) may see; no row = all
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    spec     TEXT NOT NULL,         -- "1, 10-20"
    PRIMARY KEY (source, username)
);
CREATE TABLE IF NOT EXISTS vlan_notes (      -- one short note per VLAN, written by administrators
    vlan INTEGER PRIMARY KEY,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vlan_groups (     -- named sets of VLANs for per-user limits and capability rules
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    vlan_ids    TEXT NOT NULL,               -- JSON array of integers, sorted
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS switch_sites (  -- config.yaml switches moved in the web UI
    switch_id  TEXT PRIMARY KEY,
    site_id    TEXT NOT NULL,
    site_name  TEXT NOT NULL,
    added      INTEGER NOT NULL           -- 1: a site created in the web UI
);
CREATE TABLE IF NOT EXISTS switch_also (   -- further sites a switch is shown in
    switch_id  TEXT NOT NULL,
    site_id    TEXT NOT NULL,
    PRIMARY KEY (switch_id, site_id)
);
CREATE TABLE IF NOT EXISTS changes (       -- VLAN and port settings that differ from the poll before
    switch_id  TEXT NOT NULL,
    at         REAL NOT NULL,
    port       INTEGER,
    what       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS changes_switch ON changes (switch_id, at);
CREATE TABLE IF NOT EXISTS switch_snmp (   -- own SNMP settings set from a switch's menu
    switch_id  TEXT PRIMARY KEY,
    value      TEXT NOT NULL            -- sealed: {host, snmp}
);
CREATE TABLE IF NOT EXISTS snmp_profiles ( -- named SNMP access sets (snmpprofiles.py)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    value      TEXT NOT NULL            -- sealed: the SNMP settings
);
CREATE TABLE IF NOT EXISTS acks (          -- hardware problems somebody declared harmless
    switch_id  TEXT NOT NULL,
    problem    TEXT NOT NULL,
    user       TEXT NOT NULL,
    at         REAL NOT NULL,
    PRIMARY KEY (switch_id, problem)
);
CREATE TABLE IF NOT EXISTS admin_journal (  -- sign-ins and changes (journal.py); admin = the user
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    source  TEXT NOT NULL,     -- admin's auth source
    admin   TEXT NOT NULL,     -- admin's username
    action  TEXT NOT NULL,
    target  TEXT NOT NULL DEFAULT '',
    detail  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS admin_journal_ts ON admin_journal (ts DESC);
CREATE TABLE IF NOT EXISTS events (         -- port changes from traps, restarts (traps.py); port 0 = the switch
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    switch_id TEXT NOT NULL,
    port      INTEGER NOT NULL,
    kind      TEXT NOT NULL,
    detail    TEXT NOT NULL,
    at        REAL NOT NULL,                  -- first time
    last_at   REAL NOT NULL,                  -- of repeats, which are counted, not stored
    n         INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_switch ON events (switch_id, last_at);
CREATE INDEX IF NOT EXISTS events_time ON events (last_at);
CREATE TABLE IF NOT EXISTS uplink_ports (   -- learnt while the port was up; link = to a known switch, else a trunk
    switch_id TEXT NOT NULL,
    port      INTEGER NOT NULL,
    link      INTEGER NOT NULL,
    PRIMARY KEY (switch_id, port)
);
CREATE TABLE IF NOT EXISTS port_marks (     -- ports an administrator marked important
    switch_id TEXT NOT NULL,
    port      INTEGER NOT NULL,
    PRIMARY KEY (switch_id, port)
);
CREATE TABLE IF NOT EXISTS map_views (      -- up to 3 saved views of the map per user
    user  TEXT NOT NULL,            -- source:username
    slot  INTEGER NOT NULL,         -- 1 to 3
    name  TEXT NOT NULL,
    view  TEXT NOT NULL,            -- small JSON, checked on the way in
    PRIMARY KEY (user, slot)
);
CREATE TABLE IF NOT EXISTS teams (          -- named sets of users, for alerts and port restrictions
    id   INTEGER PRIMARY KEY AUTOINCREMENT,  -- never used again: restrictions point to it
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS team_members (
    team_id  INTEGER NOT NULL,
    source   TEXT NOT NULL,
    username TEXT NOT NULL,
    PRIMARY KEY (team_id, source, username)
);
CREATE TABLE IF NOT EXISTS uplink_alerts (  -- who besides the administrators hears about uplinks
    scope  TEXT NOT NULL,                    -- 'site' or 'switch'
    ident  TEXT NOT NULL,
    kind   TEXT NOT NULL,                    -- 'all', 'team', 'user'
    source TEXT NOT NULL,
    name   TEXT NOT NULL,
    PRIMARY KEY (scope, ident, kind, source, name)
);
CREATE TABLE IF NOT EXISTS trap_engines (   -- each switch's SNMP engine id, needed to read its traps
    switch_id TEXT PRIMARY KEY,
    host      TEXT NOT NULL,
    engine    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS removed (       -- config.yaml sites and switches removed in the web UI
    kind  TEXT NOT NULL,                   -- 'site' or 'switch'
    id    TEXT NOT NULL,
    since REAL NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS site_names (
    id   TEXT PRIMARY KEY,          -- a config.yaml site renamed in the web UI
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS discovered (
    host        TEXT PRIMARY KEY,   -- IPv4 address that answered a discovery probe
    found_name  TEXT NOT NULL,      -- claims of the device (sysName, model, sysDescr)
    model       TEXT NOT NULL,
    descr       TEXT NOT NULL,
    seen_on     TEXT NOT NULL,      -- switch id and port that reported it; '' = entered by hand
    seen_port   INTEGER NOT NULL,
    snmp_from   TEXT NOT NULL,      -- config switch id or @defaults: whose SNMP settings
    found_at    REAL NOT NULL,      -- the last sighting
    first_at    REAL,               -- the first one (the "new" tag of the Sites page)
    switch_id   TEXT,               -- the next four are set once it has been added
    switch_name TEXT,
    site_id     TEXT,
    site_name   TEXT,
    ptr         TEXT NOT NULL DEFAULT '',    -- DNS name of the address
    ptr_ok      INTEGER NOT NULL DEFAULT 0,  -- that name resolves back to the address
    via         TEXT NOT NULL DEFAULT '',    -- reported by this not-added device, port below;
    via_port    INTEGER NOT NULL DEFAULT 0   -- seen_on is then where that chain started
);
CREATE TABLE IF NOT EXISTS dismissed (     -- addresses discovery stops offering, until restored here
    host  TEXT PRIMARY KEY,                -- the address; may or may not also be in 'discovered'
    name  TEXT NOT NULL DEFAULT '',        -- what it called itself or its switch/port, for the list
    since REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    source     TEXT NOT NULL,       -- local (created in the UI) | htpasswd | ldap
    username   TEXT NOT NULL,       -- ldap: lower case
    hash       TEXT,                -- bcrypt, only for local users
    role       TEXT NOT NULL,       -- admin | viewer
    email      TEXT NOT NULL DEFAULT '',   -- local users: where a password reset goes
    PRIMARY KEY (source, username)
);
CREATE TABLE IF NOT EXISTS ordering (
    kind       TEXT NOT NULL,       -- site | switch | tag
    id         TEXT NOT NULL,
    pos        INTEGER NOT NULL,
    PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS layouts (
    site       TEXT PRIMARY KEY,    -- '' = all sites
    data       TEXT NOT NULL        -- JSON: positions, view, filters of the topology map
);
CREATE TABLE IF NOT EXISTS user_layouts (   -- a user's own saved map views; layouts above: the old shared ones
    source     TEXT NOT NULL,
    username   TEXT NOT NULL,       -- as name_key() gives it
    site       TEXT NOT NULL,
    data       TEXT NOT NULL,
    PRIMARY KEY (source, username, site)
);
CREATE TABLE IF NOT EXISTS client_sizes (   -- screen and window sizes of the browsers, without user names
    device     TEXT NOT NULL,
    browser    TEXT NOT NULL,
    screen     TEXT NOT NULL,       -- "390x844"
    view       TEXT NOT NULL,
    dpr        REAL NOT NULL,
    standalone INTEGER NOT NULL,
    page       TEXT NOT NULL,
    height     INTEGER NOT NULL,    -- tallest page seen at this size: how much scrolling
    count      INTEGER NOT NULL,
    last       REAL NOT NULL,
    PRIMARY KEY (device, browser, screen, view, dpr, standalone, page)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,    -- sha256 of the cookie value, never the token itself
    username   TEXT NOT NULL,
    source     TEXT NOT NULL,       -- htpasswd | ldap
    created    REAL NOT NULL,
    expires    REAL NOT NULL,
    last_seen  REAL NOT NULL DEFAULT 0,    -- last activity, for the idle logout
    groups     TEXT NOT NULL DEFAULT '[]', -- directory groups at login, for role assignments
    confirmed  REAL NOT NULL DEFAULT 0,    -- SSO: until when changes to users are confirmed
    stamp      TEXT NOT NULL DEFAULT '',   -- of the password at login: a new one ends it
    ip         TEXT NOT NULL DEFAULT ''    -- client address at login (Security page, IP rules)
);
CREATE TABLE IF NOT EXISTS user_ips (       -- a user may log in only from these networks; no row = no own limit
    source     TEXT NOT NULL,
    username   TEXT NOT NULL,       -- as name_key() gives it
    cidrs      TEXT NOT NULL,       -- JSON list of networks
    PRIMARY KEY (source, username)
);
"""


def summarize(snapshot: dict[str, Any]) -> dict[str, Any]:
    ports = snapshot.get("ports") or []
    return {"model": snapshot.get("model"),
            "problems": ((snapshot.get("health") or {}).get("problems") or [])[:20],
            "sys_name": (snapshot.get("sys") or {}).get("name"),
            **({"poe": snapshot["poe_budget"]} if snapshot.get("poe_budget") else {}),
            **{k: v for k in ("firmware", "boot") if (v := (snapshot.get("hw") or {}).get(k))},
            **({"missing": snapshot["missing"]} if snapshot.get("missing") else {}),
            # a router: its physical interfaces, 1 up | 0 not, for the tile in the site list
            **({"ifaces": [int(i.get("oper") == "up") for i in snapshot.get("interfaces") or []
                           if str(i.get("type", "")).startswith(("ether", "wlan", "wifi"))][:64]}
               if snapshot.get("kind") == "router" else {}),
            "ports_total": len(ports),
            "ports_up": sum(1 for p in ports if p.get("oper") == "up"),
            **({"stp_blocked": n} if (n := sum(1 for p in ports if p.get("oper") == "up" and p.get("stp") == "blocked")) else {}),
            # compact per-port data for the small front panel in the site list:
            # [port, fiber 0/1, 2 up | 1 down | 0 disabled, untagged VLAN, tagged VLANs (max 8)]
            "panel": [[p.get("port"), int(p.get("media") in ("fiber", "combo")),
                       0 if p.get("admin") == "down" else 2 if p.get("oper") == "up" else 1,
                       (p.get("untagged") or [None])[0], (p.get("tagged") or [])[:8]]
                      for p in ports]}


_CAP_SYSTEM = ("DELETE FROM messages WHERE kind='system' AND id NOT IN "
               "(SELECT id FROM messages WHERE kind='system' ORDER BY id DESC LIMIT 1000)")
EVENTS_PER_SWITCH = 500


SCANNED = "(scan)"        # discovered.seen_on of what a network scan found


MAX_CLIENT_ROWS = 300_000


OFFLINE_ACK = "offline"        # in the acks table: a switch that does not answer is known; ends with its next answer
SERVER_ACKS = "@server"        # acks.switch_id of an acknowledged server warning (problem = its key)

SEALED = ("mail", "api_user")          # settings stored encrypted: they hold a password or client secret
_SEAL = "enc:"


class Store:
    @classmethod
    def reader(cls, path: str) -> "Store":
        """Read only: no file, table or column is created or changed."""
        store = cls.__new__(cls)
        store.path, store._keys, store._lock, store._gen = path, None, threading.Lock(), 0
        store._db = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True, timeout=10,
                                    check_same_thread=False, isolation_level=None)
        return store

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, mode=0o700, exist_ok=True)
            if not os.path.exists(path):  # create private (contains network layout)
                os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self._keys: otp.Vault | None = None
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        self._full_reads = threading.BoundedSemaphore(2)      # a full read of all snapshots is big: at most two at once
        self._gen = 0          # incremented on every successful poll; clients.py cache key
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)
            if "meta" not in {r[1] for r in self._db.execute("PRAGMA table_info(messages)")}:
                self._db.execute("ALTER TABLE messages ADD COLUMN meta TEXT NOT NULL DEFAULT ''")
            for column in ("types", "mail"):
                if column not in {r[1] for r in self._db.execute("PRAGMA table_info(intercom_users)")}:
                    self._db.execute(f"ALTER TABLE intercom_users ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if "acks" not in {r[1] for r in self._db.execute("PRAGMA table_info(messages)")}:
                self._db.execute("ALTER TABLE messages ADD COLUMN acks TEXT NOT NULL DEFAULT ''")
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(switch_state)")}
            if "summary" not in cols:  # upgrade from first schema
                self._db.execute("ALTER TABLE switch_state ADD COLUMN summary TEXT")
            if "took" not in cols:
                self._db.execute("ALTER TABLE switch_state ADD COLUMN took REAL")
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(sessions)")}
            if "last_seen" not in cols:         # older sessions count as idle: log in again
                self._db.execute("ALTER TABLE sessions ADD COLUMN last_seen REAL NOT NULL DEFAULT 0")
            if "groups" not in cols:
                self._db.execute("ALTER TABLE sessions ADD COLUMN groups TEXT NOT NULL DEFAULT '[]'")
                self._db.execute("ALTER TABLE sessions ADD COLUMN confirmed REAL NOT NULL DEFAULT 0")
            if "stamp" not in cols:             # password logins from before: log in again
                self._db.execute("ALTER TABLE sessions ADD COLUMN stamp TEXT NOT NULL DEFAULT ''")
            if "ip" not in cols:
                self._db.execute("ALTER TABLE sessions ADD COLUMN ip TEXT NOT NULL DEFAULT ''")
            if "email" not in {r[1] for r in self._db.execute("PRAGMA table_info(users)")}:
                self._db.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
            if "otp_exempt" not in {r[1] for r in self._db.execute("PRAGMA table_info(user_otp)")}:
                self._db.execute("ALTER TABLE user_otp ADD COLUMN otp_exempt INTEGER NOT NULL DEFAULT 0")
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(vlan_colors)")}
            if "type" not in cols:
                self._db.execute("ALTER TABLE vlan_colors ADD COLUMN type TEXT NOT NULL DEFAULT ''")
            if "imported" not in cols:
                self._db.execute("ALTER TABLE vlan_colors ADD COLUMN imported TEXT")
                self._db.execute("UPDATE vlan_colors SET imported = color")      # what is stored so far came from the import
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(switch_racks)")}
            if "rack_id" not in cols:          # the labels of before become racks
                self._db.execute("ALTER TABLE switch_racks ADD COLUMN rack_id TEXT")
                self._db.execute("ALTER TABLE switch_racks ADD COLUMN position INTEGER")
                self._db.execute("ALTER TABLE switch_racks ADD COLUMN units INTEGER NOT NULL DEFAULT 1")
                for (label,) in self._db.execute("SELECT DISTINCT rack FROM switch_racks").fetchall():
                    rack_id = uuid.uuid4().hex[:12]
                    self._db.execute("INSERT INTO racks (id, name) VALUES (?, ?)", (rack_id, label))
                    self._db.execute("UPDATE switch_racks SET rack_id=? WHERE rack=?", (rack_id, label))
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(discovered)")}
            if "ptr" not in cols:
                self._db.execute("ALTER TABLE discovered ADD COLUMN ptr TEXT NOT NULL DEFAULT ''")
                self._db.execute("ALTER TABLE discovered ADD COLUMN ptr_ok INTEGER NOT NULL DEFAULT 0")
            if "first_at" not in cols:
                self._db.execute("ALTER TABLE discovered ADD COLUMN first_at REAL")
                self._db.execute("UPDATE discovered SET first_at = found_at")      # what is there counts as seen
            if "via" not in {r[1] for r in self._db.execute("PRAGMA table_info(discovered)")}:
                self._db.execute("ALTER TABLE discovered ADD COLUMN via TEXT NOT NULL DEFAULT ''")
                self._db.execute("ALTER TABLE discovered ADD COLUMN via_port INTEGER NOT NULL DEFAULT 0")
            self._upgrade_summaries()

    def _upgrade_summaries(self) -> None:
        """Rebuild summaries stored by older versions, so the site list has pictures."""
        old = self._db.execute(
            "SELECT switch_id, snapshot FROM switch_state WHERE snapshot IS NOT NULL "
            "AND (summary IS NULL OR instr(summary, '\"panel\":') = 0)").fetchall()
        for switch_id, snapshot in old:
            self._db.execute("UPDATE switch_state SET summary = ? WHERE switch_id = ?",
                             (json.dumps(summarize(json.loads(snapshot)), separators=(",", ":")),
                              switch_id))

    @contextlib.contextmanager
    def _transaction(self):
        """All statements inside, or none: a failure never leaves a transaction open."""
        with self._lock:
            self._db.execute("BEGIN")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # --- sync API (used from worker threads / CLI) ---------------------------
    def generation(self) -> int:
        """Monotonically increasing; incremented on every successful poll. Used by the clients index cache."""
        return self._gen

    def save_ok(self, switch_id: str, when: float, snapshot: dict[str, Any], took: float | None = None) -> None:
        summary = json.dumps(summarize(snapshot), separators=(",", ":"))
        with self._lock:
            self._db.execute("DELETE FROM acks WHERE switch_id=? AND problem=?", (switch_id, OFFLINE_ACK))
            present = (snapshot.get("health") or {}).get("problems") or []
            if "health" in snapshot:                    # an ack ends with the problem it was for
                self._db.execute(f"DELETE FROM acks WHERE switch_id=? AND problem NOT IN ({','.join('?' * len(present))})",
                                 (switch_id, *present))
            if snapshot.get("kind") == "router":       # nothing is written while nothing changes
                shared = neighbors.virtual_addresses(snapshot)
                held = {r[0] for r in self._db.execute("SELECT ip FROM virtual_addresses WHERE router_id=?", (switch_id,))}
                self._db.executemany("INSERT INTO virtual_addresses VALUES (?, ?)", [(ip, switch_id) for ip in shared - held])
                own = set(neighbors.router_addresses(snapshot)) - shared           # a real address is not a role
                self._db.executemany("DELETE FROM virtual_addresses WHERE ip=?", [(ip,) for ip in own])
                self._db.executemany("DELETE FROM virtual_addresses WHERE ip=? AND router_id=?",
                                     [(ip, switch_id) for ip in held - shared])
            before = self._db.execute("SELECT snapshot FROM switch_state WHERE switch_id=?", (switch_id,)).fetchone()
            last = json.loads(before[0]) if before and before[0] else None
            history.bpdu_rises(last, snapshot, when)
            was, up = (((x or {}).get("sys") or {}).get("uptime_s") for x in (last, snapshot))
            # the counter also starts again after 497 days: that is not a restart
            restarted = was is not None and up is not None and up < was - 60 and was < 400 * 86400
            self._news(switch_id, when, snapshot, restarted)
            if restarted:
                self._db.execute("INSERT INTO events (switch_id, port, kind, detail, at, last_at, n) "
                                 "VALUES (?, 0, 'restart', '', ?, ?, 1)", (switch_id, when, when))
            data = json.dumps(snapshot, separators=(",", ":"))
            found = history.changes(last, snapshot) if last and before[0] != data else []
            if found:
                self._db.executemany("INSERT INTO changes VALUES (?, ?, ?, ?)",
                                     [(switch_id, when, port, what[:300]) for port, what in found])
                self._db.execute("DELETE FROM changes WHERE switch_id=? AND (at < ? OR rowid NOT IN "
                                 "(SELECT rowid FROM changes WHERE switch_id=? ORDER BY at DESC, rowid DESC LIMIT ?))",
                                 (switch_id, when - self._history_days() * 86400, switch_id, history.KEEP_PER_SWITCH))
            self._db.execute(
                "INSERT INTO switch_state (switch_id, last_poll, last_ok, error, snapshot, summary, took) "
                "VALUES (?, ?, ?, NULL, ?, ?, ?) ON CONFLICT(switch_id) DO UPDATE SET "
                "last_poll=excluded.last_poll, last_ok=excluded.last_ok, error=NULL, "
                "snapshot=excluded.snapshot, summary=excluded.summary, took=excluded.took",
                (switch_id, when, when, data, summary, took))
            self._gen += 1

    def _news(self, switch_id: str, when: float, snapshot: dict[str, Any] | None, restarted: bool = False) -> None:
        """Before a poll is saved (lock held): a system message when a switch stops or starts
        answering, or reports a new hardware problem. snapshot None: the poll failed."""
        row = self._db.execute("SELECT error, last_ok, summary FROM switch_state WHERE switch_id=?",
                               (switch_id,)).fetchone()
        if not row or not row[1]:                    # never answered yet: nothing has changed
            return
        found = []
        if snapshot is None:
            if row[0] is None:
                found.append(("offline", ""))
        else:
            if row[0] is not None:
                found.append(("online", ""))
            if restarted:
                found.append(("restart", ""))
            if "health" in snapshot and row[2]:
                before = set(json.loads(row[2]).get("problems") or [])
                found += [("hardware", p) for p in (snapshot["health"] or {}).get("problems") or [] if p not in before][:5]
        for topic, text in found:
            self._db.execute("INSERT INTO messages (at, changed, kind, topic, switch_id, text) VALUES (?, ?, 'system', ?, ?, ?)",
                             (when, when, topic, switch_id, text[:300]))
        if found:
            self._db.execute(_CAP_SYSTEM)

    def _history_days(self) -> int:
        row = self._db.execute("SELECT value FROM settings WHERE key='history_days'").fetchone()
        return int(row[0]) if row and row[0].isdigit() else history.KEEP_DAYS

    def history_days(self) -> int:
        with self._lock:
            return self._history_days()

    def changes_prune(self, before: float) -> None:
        with self._lock:
            self._db.execute("DELETE FROM changes WHERE at < ?", (before,))

    # --- Intercom (intercom.py) ----------------------------------------------------
    MESSAGE_COLUMNS = ("id", "at", "changed", "kind", "source", "username", "to_kind", "to_name", "topic", "site",
                       "switch_id", "text", "status", "decided_by", "answer", "done", "groups", "meta", "acks")

    def message_add(self, values: dict[str, str]) -> None:
        keys = [k for k in self.MESSAGE_COLUMNS if k in values]
        now = time.time()
        with self._lock:
            self._db.execute(f"INSERT INTO messages (at, changed, {', '.join(keys)}) VALUES (?, ?, {', '.join('?' * len(keys))})",
                             (now, now, *(values[k] for k in keys)))
            if values.get("kind") == "system":
                self._db.execute(_CAP_SYSTEM)

    def messages_all(self) -> list[dict[str, Any]]:
        """Newest change first."""
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(self.MESSAGE_COLUMNS)} FROM messages ORDER BY changed DESC, id DESC").fetchall()
        found = [dict(zip(self.MESSAGE_COLUMNS, r)) for r in rows]
        for m in found:
            m["groups"] = json.loads(m["groups"] or "[]")
            m["meta"] = json.loads(m["meta"] or "{}")
            m["acks"] = json.loads(m["acks"] or "{}")
        return found

    def message_status(self, message_id: int, before: tuple[str, ...], status: str, by: str, answer: str, done: str) -> bool:
        """False if the request is not in one of these states (any more)."""
        with self._lock:
            return self._db.execute(f"UPDATE messages SET status=?, decided_by=?, answer=?, done=?, changed=? "
                                    f"WHERE id=? AND status IN ({', '.join('?' * len(before))})",
                                    (status, by, answer, done, time.time(), message_id, *before)).rowcount == 1

    def message_ack(self, message_id: int, key: str, by: str) -> None:
        """Once per user. changed stays: an acknowledgement makes nothing new and keeps nothing longer."""
        with self._lock:
            row = self._db.execute("SELECT acks FROM messages WHERE id=?", (message_id,)).fetchone()
            acks = json.loads(row[0] or "{}") if row else {}
            if row and key not in acks:
                acks[key] = [by, time.time()]
                self._db.execute("UPDATE messages SET acks=? WHERE id=?", (json.dumps(acks), message_id))

    def messages_ack(self, ids: set[int], key: str, by: str) -> None:
        """Several at once, in one write."""
        now = time.time()
        with self._transaction():
            for message_id in ids:
                row = self._db.execute("SELECT acks FROM messages WHERE id=?", (message_id,)).fetchone()
                acks = json.loads(row[0] or "{}") if row else {}
                if row and key not in acks:
                    acks[key] = [by, now]
                    self._db.execute("UPDATE messages SET acks=? WHERE id=?", (json.dumps(acks), message_id))

    def messages_remove(self, delete: list[int], withdraw: list[int]) -> None:
        """Several at once, in one write. withdraw: kept, unseen, until they expire (as message_status does)."""
        now = time.time()
        with self._transaction():
            self._db.executemany("DELETE FROM messages WHERE id=?", [(i,) for i in delete])
            self._db.executemany("UPDATE messages SET status='withdrawn', decided_by='', answer='', done='', changed=? WHERE id=?",
                                 [(now, i) for i in withdraw])

    def message_delete(self, message_id: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM messages WHERE id=?", (message_id,))

    def messages_prune(self, before: float) -> None:
        """Requests that still wait for something never expire."""
        with self._lock:
            self._db.execute("DELETE FROM messages WHERE changed < ? AND status NOT IN ('open', 'accepted')", (before,))

    def requests_of(self, source: str, username: str, since: float) -> tuple[int, int]:
        """-> (unanswered, written since then)"""
        with self._lock:
            row = self._db.execute("SELECT SUM(status='open'), SUM(at > ?) FROM messages WHERE kind IN ('request', 'report') "
                                   "AND source=? AND username=?", (since, source, username)).fetchone()
        return row[0] or 0, row[1] or 0

    def intercom_prefs(self, source: str, username: str) -> dict[str, Any]:
        with self._lock:
            row = self._db.execute("SELECT seen, system, types, mail FROM intercom_users WHERE source=? AND username=?",
                                   (source, username)).fetchone()
        return {"seen": row[0] if row else 0, "system": bool(row and row[1]),
                "types": json.loads(row[2]) if row and row[2] else None, "mail": json.loads(row[3] or "[]") if row else []}

    def intercom_choose(self, source: str, username: str, column: str, types: list[str]) -> None:
        """column: types (inbox) or mail."""
        column = {"types": "types", "mail": "mail"}[column]
        with self._lock:
            self._db.execute(f"INSERT INTO intercom_users (source, username, {column}) VALUES (?, ?, ?) "
                             f"ON CONFLICT(source, username) DO UPDATE SET {column}=excluded.{column}",
                             (source, username, json.dumps(types)))

    def intercom_seen(self, source: str, username: str) -> None:
        with self._lock:
            self._db.execute("INSERT INTO intercom_users (source, username, seen) VALUES (?, ?, ?) "
                             "ON CONFLICT(source, username) DO UPDATE SET seen=excluded.seen", (source, username, time.time()))

    def intercom_system(self, source: str, username: str, system: bool) -> None:
        with self._lock:
            self._db.execute("INSERT INTO intercom_users (source, username, system) VALUES (?, ?, ?) "
                             "ON CONFLICT(source, username) DO UPDATE SET system=excluded.system", (source, username, int(system)))

    def intercom_mailed(self) -> list[tuple[str, str]]:
        """Users who want messages by mail too."""
        with self._lock:
            return [(r[0], r[1]) for r in self._db.execute("SELECT source, username FROM intercom_users WHERE mail NOT IN ('', '[]')")]

    def message_newest(self) -> tuple[int, float]:
        """-> (highest id, latest change): a cheap look whether anything is new."""
        with self._lock:
            row = self._db.execute("SELECT COALESCE(MAX(id), 0), COALESCE(MAX(changed), 0) FROM messages").fetchone()
        return row[0], row[1]

    def message_last(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]

    def vlan_limit_set(self, source: str, username: str, spec: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO user_vlans VALUES (?, ?, ?)", (source, username, spec))

    def save_error(self, switch_id: str, when: float, error: str, took: float | None = None) -> None:
        # keeps the last good snapshot, only records the failed attempt
        with self._lock:
            self._news(switch_id, when, None)
            self._db.execute(
                "INSERT INTO switch_state (switch_id, last_poll, error, took) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(switch_id) DO UPDATE SET last_poll=excluded.last_poll, "
                "error=excluded.error, took=excluded.took", (switch_id, when, error[:500], took))

    def acks_all(self) -> dict[str, dict[str, dict[str, Any]]]:
        with self._lock:
            rows = self._db.execute("SELECT switch_id, problem, user, at FROM acks").fetchall()
        found: dict[str, dict[str, dict[str, Any]]] = {}
        for switch_id, problem, user, at in rows:
            found.setdefault(switch_id, {})[problem] = {"by": user, "at": at}
        return found

    def ack_set(self, switch_id: str, problem: str, user: str | None, when: float = 0) -> None:
        """user None = not acknowledged any more."""
        with self._lock:
            if user is None:
                self._db.execute("DELETE FROM acks WHERE switch_id=? AND problem=?", (switch_id, problem))
            else:
                self._db.execute("INSERT OR REPLACE INTO acks VALUES (?, ?, ?, ?)", (switch_id, problem, user, when))

    def changes_of(self, switch_id: str) -> list[dict[str, Any]]:
        """Newest first."""
        with self._lock:
            rows = self._db.execute("SELECT at, port, what FROM changes WHERE switch_id=? ORDER BY at DESC, rowid LIMIT ?",
                                    (switch_id, history.SHOWN)).fetchall()
        return [{"at": at, "port": port, "what": what} for at, port, what in rows]

    def poll_times(self) -> dict[str, float | None]:
        """Seconds the last poll of each switch took."""
        with self._lock:
            return dict(self._db.execute("SELECT switch_id, took FROM switch_state"))

    # --- status history ----------------------------------------------------------
    def sample_add(self, when: float, cpu: float | None, memory: float | None, polling: float | None,
                   keep_s: float) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?)", (when, cpu, memory, polling))
            self._db.execute("DELETE FROM samples WHERE at < ?", (when - keep_s,))

    def samples(self, since: float) -> list[tuple]:
        with self._lock:
            return self._db.execute("SELECT at, cpu, memory, polling FROM samples WHERE at >= ? ORDER BY at",
                                    (since,)).fetchall()

    def session_count(self, now: float, idle_s: float) -> int:
        """Logins that are neither over nor idle too long."""
        with self._lock:
            return self._db.execute("SELECT count(*) FROM sessions WHERE expires > ? AND last_seen > ?",
                                    (now, now - idle_s if idle_s else 0)).fetchone()[0]

    def failing(self) -> set[str]:
        """Switches whose last poll failed."""
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT switch_id FROM switch_state WHERE error IS NOT NULL")}

    def networks_all(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT network FROM networks ORDER BY added_at, network")]

    def network_add(self, network: str, username: str, when: float) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO networks VALUES (?, ?, ?)", (network, username, when))

    def network_remove(self, network: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM networks WHERE network = ?", (network,))

    def polled(self) -> set[str]:
        """Switches that have been polled at least once, successfully or not."""
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT switch_id FROM switch_state")}

    # --- device search -------------------------------------------------------------
    def clients_save(self, switch_id: str, seen: dict[str, list], when: float, fresh_s: float = 0) -> None:
        """fresh_s: an unchanged row seen less than this long ago stays as it is (live view, SSD)."""
        peers: dict[int, int] = {}
        for _vlan, _mac, port in seen.get("macs") or []:
            peers[port] = peers.get(port, 0) + 1
        with self._transaction():
            self._db.executemany(
                "INSERT INTO clients VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(mac, switch_id, vlan) DO UPDATE SET "
                "port=excluded.port, peers=excluded.peers, seen=excluded.seen "
                "WHERE port != excluded.port OR peers != excluded.peers OR excluded.seen - seen >= ?",
                [(mac, switch_id, vlan, port, peers[port], when, fresh_s) for vlan, mac, port in seen.get("macs") or []])
            self._addresses(seen.get("arp") or [], when, fresh_s)

    def _addresses(self, pairs: list, when: float, fresh_s: float = 0) -> None:
        self._db.executemany("INSERT INTO client_addresses VALUES (?, ?, NULL, ?) ON CONFLICT(mac, ip) "
                             "DO UPDATE SET seen=excluded.seen WHERE excluded.seen - seen >= ?",
                             [(mac, ip, when, fresh_s) for mac, ip in pairs])

    def addresses_save(self, pairs: list, when: float) -> None:
        with self._transaction():
            self._addresses(pairs, when)

    def clients_all(self) -> tuple[dict[str, list], dict[str, list]]:
        """-> ({mac: [(switch, port, vlan, peers, seen)]}, {mac: [(ip, dns name)] newest first})"""
        with self._lock:
            rows = self._db.execute("SELECT mac, switch_id, port, vlan, peers, seen FROM clients").fetchall()
            known = self._db.execute("SELECT mac, ip, ptr FROM client_addresses ORDER BY seen DESC").fetchall()
        sightings: dict[str, list] = {}
        addresses: dict[str, list] = {}
        for mac, *rest in rows:
            sightings.setdefault(mac, []).append(tuple(rest))
        for mac, ip, ptr in known:
            addresses.setdefault(mac, []).append((ip, ptr or ""))
        return sightings, addresses

    def clients_of(self, switch_id: str) -> tuple[dict[str, list], dict[str, list]]:
        """Like clients_all, for the devices this switch has seen only (with their sightings elsewhere)."""
        mine = "SELECT mac FROM clients WHERE switch_id=?"
        with self._lock:
            rows = self._db.execute(f"SELECT mac, switch_id, port, vlan, peers, seen FROM clients WHERE mac IN ({mine})",
                                    (switch_id,)).fetchall()
            known = self._db.execute(f"SELECT mac, ip, ptr FROM client_addresses WHERE mac IN ({mine}) ORDER BY seen DESC",
                                     (switch_id,)).fetchall()
        sightings: dict[str, list] = {}
        addresses: dict[str, list] = {}
        for mac, *rest in rows:
            sightings.setdefault(mac, []).append(tuple(rest))
        for mac, ip, ptr in known:
            addresses.setdefault(mac, []).append((ip, ptr or ""))
        return sightings, addresses

    def addresses_unnamed(self, limit: int) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT DISTINCT ip FROM client_addresses WHERE ptr IS NULL LIMIT ?", (limit,))]

    def address_named(self, ip: str, ptr: str) -> None:
        with self._lock:
            self._db.execute("UPDATE client_addresses SET ptr=? WHERE ip=?", (ptr, ip))

    def clients_expire(self, before: float) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM clients WHERE seen < ?", (before,))
            self._db.execute("DELETE FROM client_addresses WHERE seen < ?", (before,))
            for table in ("clients", "client_addresses"):       # a flood of made-up addresses stays bounded
                self._db.execute(f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} "
                                 "ORDER BY seen DESC LIMIT -1 OFFSET ?)", (MAX_CLIENT_ROWS,))

    def arp_sources(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT host, snmp_from, last, entries, error FROM arp_sources ORDER BY host").fetchall()
        return [dict(zip(("host", "snmp_from", "last", "entries", "error"), r)) for r in rows]

    def arp_source_set(self, host: str, snmp_from: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO arp_sources (host, snmp_from) VALUES (?, ?)", (host, snmp_from))

    def arp_source_done(self, host: str, when: float, entries: int, error: str | None) -> None:
        with self._lock:
            self._db.execute("UPDATE arp_sources SET last=?, entries=?, error=? WHERE host=?", (when, entries, error, host))

    def arp_source_delete(self, host: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM arp_sources WHERE host=?", (host,))

    def status_all(self) -> dict[str, dict[str, Any]]:
        """Lightweight status of all switches (summary only, no snapshots)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT switch_id, last_poll, last_ok, error, summary FROM switch_state").fetchall()
        found = {r[0]: {"last_poll": r[1], "last_ok": r[2], "error": r[3],
                        "summary": json.loads(r[4]) if r[4] else None} for r in rows}
        for switch_id, acked in self.acks_all().items():            # lists show what still needs a look
            summary = (found.get(switch_id) or {}).get("summary")
            if summary and summary.get("problems"):
                summary["problems"] = [p for p in summary["problems"] if p not in acked]
        return found

    def router_addresses(self) -> dict[str, list[str]]:
        """{router id: its interface addresses}, to recognise it as a neighbour. Never sent to a browser."""
        with self._lock:
            rows = self._db.execute("SELECT switch_id, snapshot FROM switch_state WHERE json_extract(snapshot, '$.kind') = 'router'").fetchall()
        return {sid: neighbors.router_addresses(json.loads(snap)) for sid, snap in rows}

    def inventory_rows(self) -> dict[str, dict[str, Any]]:
        """What the inventory list needs of every switch, without loading the whole snapshots."""
        with self._lock:
            rows = self._db.execute(
                "SELECT switch_id, last_ok, error, json_extract(snapshot, '$.model'), json_extract(snapshot, '$.hw.serial'), "
                "json_extract(snapshot, '$.hw.firmware'), json_extract(snapshot, '$.hw.mac'), "
                "json_extract(snapshot, '$.sys.uptime_s'), json_extract(snapshot, '$.poe_budget.total'), "
                "json_extract(snapshot, '$.poe_budget.used'), json_extract(snapshot, '$.hw.boot'), json_extract(snapshot, '$.kind') FROM switch_state").fetchall()
        keys = ("last_ok", "error", "model", "serial", "firmware", "mac", "uptime_s", "poe_budget", "poe_used", "boot", "kind")
        return {r[0]: dict(zip(keys, r[1:])) for r in rows}

    def get(self, switch_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT last_poll, last_ok, error, snapshot FROM switch_state "
                "WHERE switch_id = ?", (switch_id,)).fetchone()
        if not row:
            return None
        return {"last_poll": row[0], "last_ok": row[1], "error": row[2],
                "snapshot": json.loads(row[3]) if row[3] else None}

    def prune(self, keep_ids: set[str]) -> int:
        """Remove switches that are no longer in the config."""
        with self._lock:
            ids = [r[0] for r in self._db.execute("SELECT switch_id FROM switch_state")]
            gone = [i for i in ids if i not in keep_ids]
            self._db.executemany("DELETE FROM switch_state WHERE switch_id = ?",
                                 [(i,) for i in gone])
            self._db.executemany("DELETE FROM disabled WHERE switch_id = ?",
                                 [(r[0],) for r in self._db.execute("SELECT switch_id FROM disabled").fetchall()
                                  if r[0] not in keep_ids])
        with self._lock:
            self._db.executemany("DELETE FROM clients WHERE switch_id = ?",
                                 [(r[0],) for r in self._db.execute("SELECT DISTINCT switch_id FROM clients").fetchall()
                                  if r[0] not in keep_ids])
            self._db.executemany("DELETE FROM acks WHERE switch_id = ?",
                                 [(r[0],) for r in self._db.execute("SELECT DISTINCT switch_id FROM acks").fetchall()
                                  if r[0] not in keep_ids and r[0] != SERVER_ACKS])
            self._db.executemany("DELETE FROM changes WHERE switch_id = ?",
                                 [(r[0],) for r in self._db.execute("SELECT DISTINCT switch_id FROM changes").fetchall()
                                  if r[0] not in keep_ids])
            for table in ("events", "uplink_ports", "trap_engines"):      # what was learnt, not what was chosen
                self._db.executemany(f"DELETE FROM {table} WHERE switch_id = ?",
                                     [(r[0],) for r in self._db.execute(f"SELECT DISTINCT switch_id FROM {table}").fetchall()
                                      if r[0] not in keep_ids])
        return len(gone)

    # --- imported VLAN colours ('' = for all sites) ------------------------------
    def colors_get(self, site: str = "") -> dict[int, tuple[str, str]]:
        """{vlan: (colour, type)} imported for exactly this scope."""
        with self._lock:
            if site:
                rows = self._db.execute("SELECT vlan, color, type FROM site_vlan_colors WHERE site=?", (site,))
            else:
                rows = self._db.execute("SELECT vlan, color, type FROM vlan_colors WHERE color != ''")
            return {vlan: (color, kind) for vlan, color, kind in rows.fetchall()}

    def colors_types(self, site: str = "") -> dict[int, str]:
        """{vlan: type} imported for this scope. A colour set aside (back to the default) keeps its type."""
        with self._lock:
            if site:
                rows = self._db.execute("SELECT vlan, type FROM site_vlan_colors WHERE site=? AND type != ''", (site,))
            else:
                rows = self._db.execute("SELECT vlan, type FROM vlan_colors WHERE type != ''")
            return dict(rows.fetchall())

    def colors_sites(self) -> set[str]:
        """Sites that have an import of their own."""
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT DISTINCT site FROM site_vlan_colors")}

    def colors_set(self, colors: dict[int, str], types: dict[int, str] | None = None, site: str = "", manual: bool = False) -> None:
        """Adds or updates the given VLANs; others stay. manual: chosen by hand, the colour of the import is kept for
        'back to the imported colour'."""
        rows = [(vid, color, (types or {}).get(vid, "")) for vid, color in colors.items()]
        with self._lock:
            if site:
                self._db.executemany(
                    "INSERT INTO site_vlan_colors (site, vlan, color, type) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(site, vlan) DO UPDATE SET color=excluded.color, type=excluded.type",
                    [(site, *row) for row in rows])
            elif manual:
                self._db.executemany(
                    "INSERT INTO vlan_colors (vlan, color, type) VALUES (?, ?, ?) "
                    "ON CONFLICT(vlan) DO UPDATE SET color=excluded.color, "
                    "type=CASE WHEN excluded.type='' THEN type ELSE excluded.type END", rows)
            else:
                self._db.executemany(
                    "INSERT INTO vlan_colors (vlan, color, type, imported) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(vlan) DO UPDATE SET color=excluded.color, type=excluded.type, imported=excluded.imported",
                    [(*row, row[1]) for row in rows])

    def colors_by_hand(self) -> set[int]:
        """VLANs whose colour for all sites was chosen (or set back) by hand."""
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT vlan FROM vlan_colors WHERE color != COALESCE(imported, '')")}

    def colors_reset(self) -> list[int]:
        """VLANs put back to the default colour whose imported colour is still there."""
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT vlan FROM vlan_colors WHERE imported IS NOT NULL AND color = ''")]

    def colors_restore(self, vlan: int) -> bool:
        """Back to the colour of the import. False when there is none."""
        with self._lock:
            return self._db.execute("UPDATE vlan_colors SET color = imported WHERE vlan=? AND imported IS NOT NULL",
                                    (vlan,)).rowcount > 0

    def colors_clear(self, site: str = "", vlan: int | None = None) -> None:
        with self._lock:
            if vlan is not None:
                if site:
                    self._db.execute("DELETE FROM site_vlan_colors WHERE site=? AND vlan=?", (site, vlan))
                else:       # back to the default: an imported colour is only set aside (color = ''), see colors_restore
                    self._db.execute("DELETE FROM vlan_colors WHERE vlan=? AND imported IS NULL", (vlan,))
                    self._db.execute("UPDATE vlan_colors SET color='' WHERE vlan=?", (vlan,))
            elif site:
                self._db.execute("DELETE FROM site_vlan_colors WHERE site=?", (site,))
            else:
                self._db.execute("DELETE FROM vlan_colors")

    # --- disabled switches -------------------------------------------------------
    def disabled_all(self) -> dict[str, float]:
        with self._lock:
            return dict(self._db.execute("SELECT switch_id, since FROM disabled").fetchall())

    def disabled_set(self, switch_id: str, since: float | None) -> None:
        """since None = enabled again."""
        with self._lock:
            if since is None:
                self._db.execute("DELETE FROM disabled WHERE switch_id=?", (switch_id,))
            else:
                self._db.execute("INSERT OR IGNORE INTO disabled VALUES (?, ?)", (switch_id, since))

    # --- SNMP settings of single switches (snmpown.py), sealed -------------------
    def snmp_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT switch_id, value FROM switch_snmp").fetchall()
        found = {}
        for switch_id, value in rows:
            plain = self._vault().decrypt(value)
            if plain is None:
                log.warning("SNMP settings of %s cannot be decrypted: otp.key does not belong to this database", switch_id)
                continue
            found[switch_id] = json.loads(plain)
        return found

    def snmp_set(self, switch_id: str, value: dict[str, Any] | None) -> None:
        sealed = self._vault().encrypt(json.dumps(value)) if value else ""
        with self._lock:
            if value:
                self._db.execute("INSERT OR REPLACE INTO switch_snmp VALUES (?, ?)", (switch_id, sealed))
            else:
                self._db.execute("DELETE FROM switch_snmp WHERE switch_id=?", (switch_id,))

    # --- SNMP profiles (snmpprofiles.py), sealed ----------------------------------
    def snmp_profiles_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT id, name, value FROM snmp_profiles ORDER BY name COLLATE NOCASE").fetchall()
        found = []
        for pid, name, value in rows:
            plain = self._vault().decrypt(value)
            if plain is None:
                log.warning("SNMP profile %d cannot be decrypted: otp.key does not belong to this database", pid)
                continue
            found.append({"id": pid, "name": name, "snmp": json.loads(plain)})
        return found

    def snmp_profile_save(self, pid: int | None, name: str, value: dict[str, Any]) -> int:
        """-> the id. A name already used raises sqlite3.IntegrityError."""
        sealed = self._vault().encrypt(json.dumps(value))
        with self._lock:
            if pid is None:
                return self._db.execute("INSERT INTO snmp_profiles (name, value) VALUES (?, ?)", (name, sealed)).lastrowid
            self._db.execute("UPDATE snmp_profiles SET name=?, value=? WHERE id=?", (name, sealed, pid))
            return pid

    def snmp_profile_delete(self, pid: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM snmp_profiles WHERE id=?", (pid,))

    # --- settings made in the web UI ---------------------------------------------
    def _vault(self) -> otp.Vault:
        """The key next to the database (made at the first use)."""
        if self._keys is None:
            self._keys = otp.Vault(None if self.path == ":memory:" else
                                   os.path.join(os.path.dirname(os.path.abspath(self.path)), "otp.key"))
        return self._keys

    def settings_get(self) -> dict[str, str]:
        with self._lock:
            values = dict(self._db.execute("SELECT key, value FROM settings").fetchall())
        for key in SEALED:
            value = values.get(key, "")
            if value.startswith(_SEAL):
                plain = self._vault().decrypt(value[len(_SEAL):])
                if plain is None:
                    log.warning("setting %s cannot be decrypted: otp.key does not belong to this database", key)
                    del values[key]
                else:
                    values[key] = plain
        return values

    def seal_secrets(self) -> None:
        """Encrypts what an earlier version stored in plain text, and wipes the old copy from the file."""
        with self._lock:
            found = [(k, v) for k, v in self._db.execute("SELECT key, value FROM settings").fetchall()
                     if k in SEALED and not v.startswith(_SEAL)]
        if not found:
            return
        sealed = [(_SEAL + self._vault().encrypt(value), key) for key, value in found]
        with self._lock:
            self._db.execute("PRAGMA secure_delete=ON")
            self._db.executemany("UPDATE settings SET value=? WHERE key=?", sealed)
            self._db.execute("VACUUM")
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def settings_set(self, values: dict[str, str]) -> None:
        """An empty value removes the setting: the default applies again."""
        with self._lock:
            for key, value in values.items():
                if value and key in SEALED:
                    value = _SEAL + self._vault().encrypt(value)
                if value:
                    self._db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
                else:
                    self._db.execute("DELETE FROM settings WHERE key=?", (key,))

    # --- traps, events, teams (traps.py) -----------------------------------------
    def events_add(self, rows: list[tuple], merge_s: float) -> None:
        """rows: (switch, port, kind, detail, first, last, count). One write for all of them."""
        with self._transaction():
            days = self._history_days()
            for switch_id, port, kind, detail, first, last, count in rows:
                done = self._db.execute(
                    "UPDATE events SET last_at=?, n=n+? WHERE id=(SELECT id FROM events WHERE switch_id=? AND port=? "
                    "AND kind=? AND detail=? AND last_at>=? ORDER BY last_at DESC LIMIT 1)",
                    (last, count, switch_id, port, kind, detail, first - merge_s))
                if not done.rowcount:
                    self._db.execute("INSERT INTO events (switch_id, port, kind, detail, at, last_at, n) "
                                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (switch_id, port, kind, detail, first, last, count))
            for switch_id in {r[0] for r in rows}:
                self._db.execute("DELETE FROM events WHERE switch_id=? AND (last_at < ? OR id NOT IN "
                                 "(SELECT id FROM events WHERE switch_id=? ORDER BY last_at DESC, id DESC LIMIT ?))",
                                 (switch_id, time.time() - days * 86400, switch_id, EVENTS_PER_SWITCH))

    def events_list(self, allowed: dict[str, set[int] | None], limit: int) -> list[dict[str, Any]]:
        """Newest first; allowed: {switch: ports that may be shown, None = everything}."""
        if not allowed:
            return []
        keys = ("switch_id", "port", "kind", "detail", "at", "last_at", "n")
        found: list[dict[str, Any]] = []
        with self._lock:
            since = time.time() - self._history_days() * 86400
            for row in self._db.execute(f"SELECT {', '.join(keys)} FROM events WHERE last_at >= ? "
                                        "ORDER BY last_at DESC, id DESC", (since,)):
                if row[0] in allowed and (allowed[row[0]] is None or row[1] in allowed[row[0]]):
                    found.append(dict(zip(keys, row)))
                    if len(found) >= limit:
                        break
        return found

    def uplink_ports_all(self) -> dict[str, dict[int, bool]]:
        found: dict[str, dict[int, bool]] = {}
        with self._lock:
            for switch_id, port, link in self._db.execute("SELECT switch_id, port, link FROM uplink_ports"):
                found.setdefault(switch_id, {})[port] = bool(link)
        return found

    def uplink_ports_set(self, switch_id: str, ports: dict[int, bool]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM uplink_ports WHERE switch_id=?", (switch_id,))
            self._db.executemany("INSERT INTO uplink_ports VALUES (?, ?, ?)",
                                 [(switch_id, p, int(link)) for p, link in ports.items()])

    def map_views(self, user: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT slot, name, view FROM map_views WHERE user=? ORDER BY slot", (user,)).fetchall()
        return [{"slot": slot, "name": name, "view": json.loads(view)} for slot, name, view in rows]

    def map_view_set(self, user: str, slot: int, name: str, view: dict[str, Any]) -> None:
        with self._lock:
            self._db.execute("INSERT INTO map_views (user, slot, name, view) VALUES (?, ?, ?, ?) "
                             "ON CONFLICT(user, slot) DO UPDATE SET name=excluded.name, view=excluded.view",
                             (user, slot, name, json.dumps(view, separators=(",", ":"))))

    def map_view_delete(self, user: str, slot: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM map_views WHERE user=? AND slot=?", (user, slot))

    def port_marks_all(self) -> dict[str, set[int]]:
        found: dict[str, set[int]] = {}
        with self._lock:
            for switch_id, port in self._db.execute("SELECT switch_id, port FROM port_marks"):
                found.setdefault(switch_id, set()).add(port)
        return found

    def port_marks_set(self, switch_id: str, ports: set[int]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM port_marks WHERE switch_id=?", (switch_id,))
            self._db.executemany("INSERT INTO port_marks VALUES (?, ?)", [(switch_id, p) for p in sorted(ports)])

    def teams_all(self) -> list[dict[str, Any]]:
        with self._lock:
            teams = self._db.execute("SELECT id, name FROM teams ORDER BY name COLLATE NOCASE").fetchall()
            members = self._db.execute("SELECT team_id, source, username FROM team_members "
                                       "ORDER BY source, username").fetchall()
        return [{"id": i, "name": n, "members": [f"{s}:{u}" for t, s, u in members if t == i]} for i, n in teams]

    def teams_of(self, source: str, username: str) -> frozenset[str]:
        with self._lock:
            rows = self._db.execute("SELECT team_id FROM team_members WHERE source=? AND username=?",
                                    (source, username)).fetchall()
        return frozenset(str(r[0]) for r in rows)

    def team_save(self, team_id: int | None, name: str, members: list[tuple[str, str]]) -> None:
        with self._transaction():
            if team_id is None:
                team_id = self._db.execute("INSERT INTO teams (name) VALUES (?)", (name,)).lastrowid
            else:
                self._db.execute("UPDATE teams SET name=? WHERE id=?", (name, team_id))
            self._db.execute("DELETE FROM team_members WHERE team_id=?", (team_id,))
            self._db.executemany("INSERT OR IGNORE INTO team_members VALUES (?, ?, ?)",
                                 [(team_id, s, u) for s, u in members])

    def team_delete(self, team_id: int) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM teams WHERE id=?", (team_id,))
            self._db.execute("DELETE FROM team_members WHERE team_id=?", (team_id,))
            self._db.execute("DELETE FROM port_limits WHERE source='team' AND subject=?", (str(team_id),))
            self._db.execute("DELETE FROM uplink_alerts WHERE kind='team' AND name=?", (str(team_id),))

    def uplink_alerts_all(self) -> list[dict[str, str]]:
        keys = ("scope", "ident", "kind", "source", "name")
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(keys)} FROM uplink_alerts ORDER BY scope, ident, kind, name").fetchall()
        return [dict(zip(keys, row)) for row in rows]

    def uplink_alerts_set(self, scope: str, ident: str, targets: list[tuple[str, str, str]]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM uplink_alerts WHERE scope=? AND ident=?", (scope, ident))
            self._db.executemany("INSERT INTO uplink_alerts VALUES (?, ?, ?, ?, ?)",
                                 [(scope, ident, *t) for t in targets])

    def trap_engines_all(self) -> dict[str, tuple[str, str]]:
        with self._lock:
            return {r[0]: (r[1], r[2]) for r in self._db.execute("SELECT switch_id, host, engine FROM trap_engines")}

    def trap_engine_set(self, switch_id: str, host: str, engine: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO trap_engines VALUES (?, ?, ?)", (switch_id, host, engine))

    def port_limits_all(self) -> list[dict[str, Any]]:
        keys = ("switch_id", "source", "subject", "grp", "ports", "vlans")
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(keys)} FROM port_limits ORDER BY switch_id, grp, subject").fetchall()
        return [dict(zip(keys, row)) for row in rows]

    def port_limit_set(self, switch_id: str, source: str, subject: str, group: bool, ports: str, vlans: str) -> None:
        """No ports: the entry is removed."""
        with self._lock:
            if ports:
                self._db.execute("INSERT OR REPLACE INTO port_limits VALUES (?, ?, ?, ?, ?, ?)",
                                 (switch_id, source, subject, int(group), ports, vlans))
            else:
                self._db.execute("DELETE FROM port_limits WHERE switch_id=? AND source=? AND subject=? AND grp=?",
                                 (switch_id, source, subject, int(group)))

    def config_get(self, name: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM config_store WHERE name=?", (name,)).fetchone()
        return row[0] if row else None

    def config_set(self, name: str, value: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO config_store (name, value) VALUES (?, ?)", (name, value))

    def site_name_forget(self, site_id: str) -> None:
        """The settings carry the site's name again."""
        with self._lock:
            self._db.execute("DELETE FROM site_names WHERE id=?", (site_id,))

    # --- discovered / added switches --------------------------------------------
    _DISCOVERED = ("host", "found_name", "model", "descr", "seen_on", "seen_port", "snmp_from",
                   "found_at", "first_at", "switch_id", "switch_name", "site_id", "site_name", "ptr", "ptr_ok", "via", "via_port")

    def discovered_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(self._DISCOVERED)} FROM discovered "
                                    "ORDER BY found_at, host").fetchall()
        return [dict(zip(self._DISCOVERED, r)) for r in rows]

    def discovered_save(self, host: str, found_name: str, model: str, descr: str,
                        seen_on: str, seen_port: int, snmp_from: str, when: float,
                        ptr: str = "", ptr_ok: bool = False, via: str = "", via_port: int = 0) -> bool:
        """True when this address was not known before."""
        # an added switch keeps the SNMP settings it was added with. Where it was seen only
        # changes with news (not by a check by hand), and a sighting by a switch of the
        # overview is not replaced by one through a device that is not added.
        # A scan says nothing about where a device is, so it replaces no sighting.
        moved = ("(excluded.seen_on!='' OR excluded.via!='') AND "
                 f"(excluded.via='' OR discovered.via!='' OR discovered.seen_on IN ('', '{SCANNED}')) AND "
                 f"NOT (excluded.seen_on='{SCANNED}' AND excluded.via='' AND "
                 "(discovered.seen_on!='' OR discovered.via!=''))")
        where = ", ".join(f"{c}=CASE WHEN {moved} THEN excluded.{c} ELSE discovered.{c} END"
                          for c in ("seen_on", "seen_port", "via", "via_port"))
        with self._lock:
            new = self._db.execute("SELECT 1 FROM discovered WHERE host=?", (host,)).fetchone() is None
            self._db.execute(
                "INSERT INTO discovered (host, found_name, model, descr, seen_on, seen_port, "
                "snmp_from, found_at, first_at, ptr, ptr_ok, via, via_port) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(host) DO UPDATE SET found_name=excluded.found_name, "
                "model=excluded.model, descr=excluded.descr, found_at=excluded.found_at, "
                f"ptr=excluded.ptr, ptr_ok=excluded.ptr_ok, {where}, "
                "snmp_from=CASE WHEN discovered.site_id IS NULL THEN excluded.snmp_from "
                "ELSE discovered.snmp_from END",
                (host, found_name, model, descr, seen_on, seen_port, snmp_from, when, when, ptr, int(ptr_ok),
                 via, via_port))
        return new

    DISCOVERED_NOTES_PER_HOUR = 20           # a scan of a big network must not fill the inbox

    def discovered_note(self, host: str, label: str, when: float) -> None:
        """A line for the administrators' Intercom: a new switch was found."""
        with self._lock:
            recent = self._db.execute("SELECT COUNT(*) FROM messages WHERE kind='system' AND topic='discovered' AND at > ?",
                                      (when - 3600,)).fetchone()[0]
            if recent >= self.DISCOVERED_NOTES_PER_HOUR:
                return
            self._db.execute("INSERT INTO messages (at, changed, kind, topic, switch_id, text) VALUES (?, ?, 'system', 'discovered', '', ?)",
                             (when, when, f"{label[:80]} ({host})"))
            self._db.execute(_CAP_SYSTEM)

    def discovered_dns(self, host: str, ptr: str, ptr_ok: bool) -> None:
        with self._lock:
            self._db.execute("UPDATE discovered SET ptr=?, ptr_ok=? WHERE host=?", (ptr, int(ptr_ok), host))

    def discovered_place(self, host: str, switch_id: str, switch_name: str,
                         site_id: str, site_name: str) -> None:
        with self._lock:
            self._db.execute("UPDATE discovered SET switch_id=?, switch_name=?, site_id=?, "
                             "site_name=? WHERE host=?",
                             (switch_id, switch_name, site_id, site_name, host))

    def discovered_delete(self, host: str, switch_id: str | None) -> None:
        """Forgets the entry and, for a switch that was added, its stored port data."""
        with self._lock:
            self._db.execute("DELETE FROM discovered WHERE host = ?", (host,))
            if switch_id:
                self._db.execute("DELETE FROM switch_state WHERE switch_id = ?", (switch_id,))
                self._db.execute("DELETE FROM clients WHERE switch_id=?", (switch_id,))
                self._db.execute("DELETE FROM acks WHERE switch_id=?", (switch_id,))
                self._db.execute("DELETE FROM changes WHERE switch_id=?", (switch_id,))
                self._db.execute("DELETE FROM switch_also WHERE switch_id=?", (switch_id,))
                self._db.execute("DELETE FROM disabled WHERE switch_id = ?", (switch_id,))

    def discovered_unplace(self, host: str, switch_id: str) -> None:
        """Undo "add to site": the entry stays in the list, its port data is dropped."""
        with self._lock:
            self._db.execute("UPDATE discovered SET switch_id=NULL, switch_name=NULL, site_id=NULL, "
                             "site_name=NULL WHERE host=?", (host,))
            self._db.execute("DELETE FROM switch_state WHERE switch_id=?", (switch_id,))
            self._db.execute("DELETE FROM clients WHERE switch_id=?", (switch_id,))
            self._db.execute("DELETE FROM acks WHERE switch_id=?", (switch_id,))
            self._db.execute("DELETE FROM changes WHERE switch_id=?", (switch_id,))
            self._db.execute("DELETE FROM switch_also WHERE switch_id=?", (switch_id,))
            self._db.execute("DELETE FROM disabled WHERE switch_id=?", (switch_id,))

    # --- sites -----------------------------------------------------------------
    def moves_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT switch_id, site_id, site_name, added FROM switch_sites").fetchall()
        return [{"switch_id": r[0], "site_id": r[1], "site_name": r[2], "added": bool(r[3])} for r in rows]

    def move_set(self, switch_id: str, site_id: str, site_name: str, added: bool) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO switch_sites VALUES (?, ?, ?, ?)",
                             (switch_id, site_id, site_name, int(added)))

    def also_all(self) -> dict[str, list[str]]:
        with self._lock:
            rows = self._db.execute("SELECT switch_id, site_id FROM switch_also").fetchall()
        found: dict[str, list[str]] = {}
        for switch_id, site_id in rows:
            found.setdefault(switch_id, []).append(site_id)
        return found

    def also_set(self, switch_id: str, site_ids: list[str]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM switch_also WHERE switch_id=?", (switch_id,))
            self._db.executemany("INSERT INTO switch_also VALUES (?, ?)", [(switch_id, s) for s in site_ids])

    def move_clear(self, switch_id: str) -> None:
        """Back to the site config.yaml says."""
        with self._lock:
            self._db.execute("DELETE FROM switch_sites WHERE switch_id=?", (switch_id,))
    def removed_all(self) -> dict[tuple[str, str], float]:
        with self._lock:
            return {(k, i): s for k, i, s in self._db.execute("SELECT kind, id, since FROM removed")}

    def dismissed_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {h: {"name": n, "since": s} for h, n, s in
                    self._db.execute("SELECT host, name, since FROM dismissed")}

    def dismissed_add(self, host: str, name: str, since: float) -> None:
        with self._transaction():
            self._db.execute("INSERT OR REPLACE INTO dismissed VALUES (?, ?, ?)", (host, name, since))

    def dismissed_remove(self, host: str) -> bool:
        with self._transaction():
            return self._db.execute("DELETE FROM dismissed WHERE host=?", (host,)).rowcount > 0

    def remove(self, kind: str, ident: str, switch_ids: list[str]) -> None:
        """A config.yaml site or switch. Permissions, colours and map of a site are kept for a
        restore; switches added into it go back to the list, moved-in ones go home."""
        with self._transaction():
            self._db.execute("INSERT OR REPLACE INTO removed VALUES (?, ?, ?)", (kind, ident, time.time()))
            if kind == "site":
                self._db.execute("UPDATE discovered SET switch_id=NULL, switch_name=NULL, site_id=NULL, "
                                 "site_name=NULL WHERE site_id=?", (ident,))
                self._db.execute("DELETE FROM switch_sites WHERE site_id=?", (ident,))
                self._db.execute("DELETE FROM switch_also WHERE site_id=?", (ident,))
            self._db.executemany("DELETE FROM switch_state WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM clients WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM acks WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM changes WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM switch_also WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM disabled WHERE switch_id=?", [(i,) for i in switch_ids])

    def restore(self, kind: str, ident: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM removed WHERE kind=? AND id=?", (kind, ident))

    def site_names(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT id, name FROM site_names"))

    def site_rename(self, site_id: str, name: str, from_config: bool) -> None:
        with self._lock:
            if from_config:
                self._db.execute("INSERT OR REPLACE INTO site_names VALUES (?, ?)", (site_id, name))
            else:                       # created in the web UI: the name lives with its switches
                self._db.execute("UPDATE discovered SET site_name=? WHERE site_id=?", (name, site_id))
                self._db.execute("UPDATE switch_sites SET site_name=? WHERE site_id=?", (name, site_id))
                self._db.execute("UPDATE sites SET name=? WHERE id=?", (name, site_id))

    def racks(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT switch_id, rack FROM switch_racks"))

    RACK_FIELDS = ("id", "name", "site_id", "location", "height", "note")

    def racks_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(self.RACK_FIELDS)} FROM racks").fetchall()
        return sorted((dict(zip(self.RACK_FIELDS, r)) for r in rows), key=lambda r: (r["name"].casefold(), r["id"]))

    def rack_places(self) -> dict[str, dict[str, Any]]:
        """{switch id: {rack_id, position, units}}"""
        with self._lock:
            return {r[0]: {"rack_id": r[1], "position": r[2], "units": r[3]} for r in self._db.execute(
                "SELECT switch_id, rack_id, position, units FROM switch_racks WHERE rack_id IS NOT NULL")}

    def _rack_named(self, name: str) -> str | None:
        row = self._db.execute("SELECT id FROM racks WHERE lower(name)=lower(?)", (name,)).fetchone()
        return row[0] if row else None

    def rack_add(self, name: str, site_id: str, location: str, height: int, note: str) -> str:
        with self._lock:
            if self._rack_named(name):
                raise ValueError("a rack with this name exists")
            rack_id = uuid.uuid4().hex[:12]
            self._db.execute("INSERT INTO racks (id, name, site_id, location, height, note) VALUES (?, ?, ?, ?, ?, ?)",
                             (rack_id, name, site_id, location, height, note))
        return rack_id

    def rack_update(self, rack_id: str, name: str, site_id: str, location: str, height: int, note: str) -> bool:
        with self._lock:
            other = self._rack_named(name)
            if other and other != rack_id:
                raise ValueError("a rack with this name exists")
            done = self._db.execute("UPDATE racks SET name=?, site_id=?, location=?, height=?, note=? WHERE id=?",
                                    (name, site_id, location, height, note, rack_id)).rowcount > 0
            if done:
                self._db.execute("UPDATE switch_racks SET rack=? WHERE rack_id=?", (name, rack_id))
        return done

    def rack_delete(self, rack_id: str) -> bool:
        """The switches stay; they are in no rack afterwards."""
        with self._lock:
            self._db.execute("DELETE FROM switch_racks WHERE rack_id=?", (rack_id,))
            self._db.execute("DELETE FROM rack_devices WHERE rack_id=?", (rack_id,))
            return self._db.execute("DELETE FROM racks WHERE id=?", (rack_id,)).rowcount > 0

    def virtual_addresses(self) -> set[str]:
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT ip FROM virtual_addresses")}

    def addresses_of(self, macs: set[str]) -> dict[str, list[str]]:
        """{MAC as 12 hex digits: its addresses in the ARP tables, newest first}."""
        found: dict[str, list[str]] = {}
        with self._lock:
            for mac in list(macs)[:500]:
                for row in self._db.execute("SELECT ip FROM client_addresses WHERE mac=? ORDER BY seen DESC", (mac,)):
                    found.setdefault(mac, []).append(row[0])
        return found

    def router_pairs(self) -> list[tuple[str, str]]:
        """[(master id, backup id)]."""
        with self._lock:
            return self._db.execute("SELECT master_id, backup_id FROM router_pairs").fetchall()

    def router_pair_set(self, master_id: str, backup_id: str) -> None:
        """A router is in one pair at most; without a backup the pair of this router ends."""
        ids = [master_id, backup_id or master_id]
        with self._lock:
            self._db.execute("DELETE FROM router_pairs WHERE master_id IN (?, ?) OR backup_id IN (?, ?)", ids + ids)
            if backup_id:
                self._db.execute("INSERT INTO router_pairs (backup_id, master_id) VALUES (?, ?)", (backup_id, master_id))

    def links_declared(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT id, router_id, router_port, switch_id, switch_port FROM declared_links").fetchall()
        return [dict(zip(("id", "router_id", "router_port", "switch_id", "switch_port"), r)) for r in rows]

    def link_declare(self, router_id: str, router_port: str, switch_id: str, switch_port: int) -> None:
        """One per router port: a new one replaces it."""
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO declared_links (router_id, router_port, switch_id, switch_port) "
                             "VALUES (?, ?, ?, ?)", (router_id, router_port, switch_id, switch_port))

    def link_forget(self, link_id: int) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM declared_links WHERE id=?", (link_id,)).rowcount > 0

    OTHER_FIELDS = ("id", "rack_id", "name", "kind", "note", "position", "units")

    def rack_others(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(zip(self.OTHER_FIELDS, r)) for r in
                    self._db.execute(f"SELECT {', '.join(self.OTHER_FIELDS)} FROM rack_devices")]

    def rack_apply(self, rack_id: str, rack: tuple | None, items: list[dict[str, Any]]) -> None:
        """A rack and what sits in it, changed together or not at all. rack: (name, site, location, height, note).
        Items are checked by the caller: {switch_id} or {id, new}, position, units, remove."""
        with self._transaction():
            if rack is not None:
                if (other := self._rack_named(rack[0])) and other != rack_id:
                    raise ValueError("a rack with this name exists")
                self._db.execute("UPDATE racks SET name=?, site_id=?, location=?, height=?, note=? WHERE id=?", (*rack, rack_id))
                self._db.execute("UPDATE switch_racks SET rack=? WHERE rack_id=?", (rack[0], rack_id))
            name = self._db.execute("SELECT name FROM racks WHERE id=?", (rack_id,)).fetchone()[0]
            for item in items:
                if sid := item.get("switch_id"):
                    if item["remove"]:
                        self._db.execute("DELETE FROM switch_racks WHERE switch_id=? AND rack_id=?", (sid, rack_id))
                    else:
                        self._db.execute("INSERT OR REPLACE INTO switch_racks (switch_id, rack, rack_id, position, units) "
                                         "VALUES (?, ?, ?, ?, ?)", (sid, name, rack_id, item["position"], item["units"]))
                elif item["remove"]:
                    self._db.execute("DELETE FROM rack_devices WHERE id=? AND rack_id=?", (item["id"], rack_id))
                else:
                    self._db.execute(f"INSERT OR REPLACE INTO rack_devices ({', '.join(self.OTHER_FIELDS)}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                     (item["id"], rack_id, item["name"], item["kind"], item["note"], item["position"], item["units"]))

    def rack_assign(self, switch_id: str, rack_id: str | None, position: int | None = None, units: int = 1) -> bool:
        """None: out of its rack. False: no such rack."""
        with self._lock:
            if not rack_id:
                self._db.execute("DELETE FROM switch_racks WHERE switch_id=?", (switch_id,))
                return True
            row = self._db.execute("SELECT name FROM racks WHERE id=?", (rack_id,)).fetchone()
            if not row:
                return False
            self._db.execute("INSERT OR REPLACE INTO switch_racks (switch_id, rack, rack_id, position, units) VALUES (?, ?, ?, ?, ?)",
                             (switch_id, row[0], rack_id, position, units))
            return True

    def rack_set(self, switch_id: str, rack: str) -> None:
        """By its label: a rack of that name is used, or made (the old way of naming a rack)."""
        with self._lock:
            if not rack:
                self._db.execute("DELETE FROM switch_racks WHERE switch_id=?", (switch_id,))
                return
            rack_id = self._rack_named(rack)
            if not rack_id:
                rack_id = uuid.uuid4().hex[:12]
                self._db.execute("INSERT INTO racks (id, name) VALUES (?, ?)", (rack_id, rack))
            name = self._db.execute("SELECT name FROM racks WHERE id=?", (rack_id,)).fetchone()[0]
            self._db.execute("INSERT OR REPLACE INTO switch_racks (switch_id, rack, rack_id, position, units) VALUES (?, ?, ?, NULL, 1)",
                             (switch_id, name, rack_id))

    def site_floors(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT site_id, floor FROM site_floors"))

    def site_floor_set(self, site_id: str, floor: str) -> None:
        with self._lock:
            if floor:
                self._db.execute("INSERT OR REPLACE INTO site_floors VALUES (?, ?)", (site_id, floor))
            else:
                self._db.execute("DELETE FROM site_floors WHERE site_id=?", (site_id,))

    def sites_created(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._db.execute("SELECT id, name FROM sites ORDER BY rowid"))

    def site_create(self, site_id: str, name: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO sites VALUES (?, ?)", (site_id, name))

    def site_parents(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT site_id, parent_id FROM site_parents"))

    def parent_set(self, site_id: str, parent_id: str) -> None:
        with self._lock:
            if parent_id:
                self._db.execute("INSERT OR REPLACE INTO site_parents VALUES (?, ?)", (site_id, parent_id))
            else:
                self._db.execute("DELETE FROM site_parents WHERE site_id=?", (site_id,))

    def _site_unstructure(self, site_id: str) -> None:
        """Caller holds the lock. Its subsites become top-level sites."""
        self._db.execute("DELETE FROM sites WHERE id=?", (site_id,))
        self._db.execute("DELETE FROM site_floors WHERE site_id=?", (site_id,))
        self._db.execute("DELETE FROM site_parents WHERE site_id=? OR parent_id=?", (site_id, site_id))

    def site_delete(self, site_id: str, switch_ids: list[str]) -> None:
        """Its switches go back to 'not added' in the list; their port data is dropped."""
        with self._transaction():
            self._db.execute("UPDATE discovered SET switch_id=NULL, switch_name=NULL, site_id=NULL, "
                             "site_name=NULL WHERE site_id=?", (site_id,))
            self._db.executemany("DELETE FROM switch_state WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM clients WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM acks WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM changes WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM switch_also WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM disabled WHERE switch_id=?", [(i,) for i in switch_ids])
            for table in ("events", "uplink_ports", "trap_engines", "port_marks"):
                self._db.executemany(f"DELETE FROM {table} WHERE switch_id=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM uplink_alerts WHERE scope='switch' AND ident=?", [(i,) for i in switch_ids])
            self._db.executemany("DELETE FROM declared_links WHERE switch_id=? OR router_id=?", [(i, i) for i in switch_ids])
            self._db.execute("DELETE FROM uplink_alerts WHERE scope='site' AND ident=?", (site_id,))
            self._db.execute("DELETE FROM switch_sites WHERE site_id=?", (site_id,))   # config ones go home
            self._db.execute("DELETE FROM switch_also WHERE site_id=?", (site_id,))
            self._db.execute("DELETE FROM layouts WHERE site=?", (site_id,))
            self._db.execute("DELETE FROM user_layouts WHERE site=?", (site_id,))
            self._db.execute("DELETE FROM site_vlan_colors WHERE site=?", (site_id,))
            self._db.execute("DELETE FROM user_sites WHERE site=?", (site_id,))
            self._db.execute("DELETE FROM grants WHERE site=?", (site_id,))
            self._site_unstructure(site_id)

    # --- users and roles --------------------------------------------------------
    def user_get(self, source: str, username: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT hash, role, email FROM users WHERE source=? AND username=?",
                                   (source, username)).fetchone()
        return {"hash": row[0], "role": row[1], "email": row[2]} if row else None

    def user_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT source, username, role, email FROM users "
                                    "ORDER BY username COLLATE NOCASE").fetchall()
        return [{"source": r[0], "username": r[1], "role": r[2], "email": r[3]} for r in rows]

    def user_put(self, source: str, username: str, role: str, hashed: str | None = None) -> None:
        """Creates or updates; a missing hash keeps the stored one."""
        with self._lock:
            self._db.execute(
                "INSERT INTO users (source, username, hash, role) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(source, username) DO UPDATE SET role=excluded.role, "
                "hash=COALESCE(excluded.hash, users.hash)", (source, username, hashed, role))
            if hashed and source == "local":
                self._db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                                 (f"pw_at:{username}", str(int(time.time()))))

    def user_email(self, username: str, email: str) -> None:
        """Address of a user created here; links sent to the old one stop working."""
        with self._lock:
            self._db.execute("UPDATE users SET email=? WHERE source='local' AND username=?", (email, username))
            self._db.execute("DELETE FROM resets WHERE username=?", (username,))

    # --- password reset links --------------------------------------------------
    def reset_put(self, token_hash: str, username: str, stamp: str, until: float) -> None:
        """One link per user: a new one replaces the old."""
        with self._lock:
            self._db.execute("DELETE FROM resets WHERE username=? OR until < ?", (username, time.time()))
            self._db.execute("INSERT INTO resets (token_hash, username, stamp, until) VALUES (?, ?, ?, ?)",
                             (token_hash, username, stamp, until))

    def reset_get(self, token_hash: str, now: float) -> tuple[str, str] | None:
        with self._lock:
            row = self._db.execute("SELECT username, stamp FROM resets WHERE token_hash=? AND until > ?",
                                   (token_hash, now)).fetchone()
        return (row[0], row[1]) if row else None

    def reset_take(self, token_hash: str) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM resets WHERE token_hash=?", (token_hash,)).rowcount == 1

    def reset_delete(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM resets")

    def user_delete(self, source: str, username: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM users WHERE source=? AND username=?", (source, username))
            if source == "local":
                self._db.execute("DELETE FROM resets WHERE username=?", (username,))
            self._db.execute("DELETE FROM user_sites WHERE source=? AND username=?", (source, username))
            self._db.execute("DELETE FROM team_members WHERE source=? AND username=?", (source, username))
            self._db.execute("DELETE FROM uplink_alerts WHERE kind='user' AND source=? AND name=?", (source, username))
            self._db.execute("DELETE FROM port_limits WHERE source=? AND subject=? AND grp=0", (source, username))
            self._db.execute("DELETE FROM messages WHERE (source=? AND username=? AND kind != 'system') "
                             "OR (to_kind='user' AND to_name=?)", (source, username, f"{source}:{username}"))
            self._db.execute("DELETE FROM intercom_users WHERE source=? AND username=?", (source, username))
            if source == "local":
                self._db.execute("DELETE FROM settings WHERE key=?", (f"pw_at:{username}",))
            self._db.execute("DELETE FROM user_otp WHERE source=? AND username=?", (source, username))
            self._db.execute("DELETE FROM user_ips WHERE source=? AND username=?", (source, username))
            self._db.execute("DELETE FROM user_layouts WHERE source=? AND username=?", (source, username))
            self._db.execute("DELETE FROM settings WHERE key=?", (f"language:{source}:{username}",))
            self._db.execute("DELETE FROM grants WHERE kind='user' AND source=? AND name=?", (source, username))
            if source == "oidc":
                self._db.execute("DELETE FROM sso_ids WHERE username=?", (username,))

    def user_ensure(self, source: str, username: str) -> None:
        """Lists a SSO user after the first login, as viewer; keeps an existing entry."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO users (source, username, role) VALUES (?, ?, 'viewer')",
                             (source, username))

    # --- one-time passwords ------------------------------------------------------
    def otp_get(self, source: str, username: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT secret, enabled, last_step, grace, backup, otp_exempt FROM user_otp WHERE source=? AND username=?",
                                   (source, username)).fetchone()
        return {"secret": row[0], "enabled": bool(row[1]), "last_step": row[2], "grace": row[3], "backup": json.loads(row[4]), "exempt": bool(row[5])} if row else None

    def otp_all(self) -> dict[tuple[str, str], dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT source, username, enabled, grace, backup, otp_exempt FROM user_otp").fetchall()
        return {(r[0], r[1]): {"enabled": bool(r[2]), "grace": r[3], "backup": len(json.loads(r[4])), "exempt": bool(r[5])} for r in rows}

    def otp_set_exempt(self, source: str, username: str, exempt: bool) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO user_otp (source, username, grace) VALUES (?, ?, 0)", (source, username))
            self._db.execute("UPDATE user_otp SET otp_exempt=? WHERE source=? AND username=?", (int(exempt), source, username))

    def otp_take_grace(self, source: str, username: str, start: int) -> int:
        """One login without a one-time password: the logins left after it, or -1 when none was left (set up first)."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO user_otp (source, username, grace) VALUES (?, ?, ?)", (source, username, start))
            left = self._db.execute("SELECT grace FROM user_otp WHERE source=? AND username=?", (source, username)).fetchone()[0]
            if left <= 0:
                return -1
            self._db.execute("UPDATE user_otp SET grace=? WHERE source=? AND username=?", (left - 1, source, username))
            return left - 1

    def otp_enable(self, source: str, username: str, secret: str, backup: list[str], step: int) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO user_otp (source, username, secret, enabled, last_step, grace, backup) VALUES (?, ?, ?, 1, ?, 0, ?) "
                "ON CONFLICT(source, username) DO UPDATE SET secret=excluded.secret, enabled=1, last_step=excluded.last_step, "
                "backup=excluded.backup", (source, username, secret, step, json.dumps(backup)))

    def otp_step(self, source: str, username: str, step: int) -> bool:
        """Records a used step; False if it (or a later one) was used already: the code does not count twice."""
        with self._lock:
            return self._db.execute("UPDATE user_otp SET last_step=? WHERE source=? AND username=? AND enabled=1 AND last_step < ?",
                                    (step, source, username, step)).rowcount == 1

    def otp_use_backup(self, source: str, username: str, hashed: str) -> bool:
        with self._lock:
            row = self._db.execute("SELECT backup FROM user_otp WHERE source=? AND username=? AND enabled=1", (source, username)).fetchone()
            left = json.loads(row[0]) if row else []
            if hashed not in left:
                return False
            left.remove(hashed)
            self._db.execute("UPDATE user_otp SET backup=? WHERE source=? AND username=?", (json.dumps(left), source, username))
            return True

    def otp_set_backup(self, source: str, username: str, backup: list[str]) -> None:
        with self._lock:
            self._db.execute("UPDATE user_otp SET backup=? WHERE source=? AND username=?", (json.dumps(backup), source, username))

    def otp_reset(self, source: str, username: str, grace: int = 0) -> None:
        """Forgets the one-time password; grace 0: it must be set up at the next login."""
        with self._lock:
            self._db.execute("DELETE FROM user_otp WHERE source=? AND username=?", (source, username))
            self._db.execute("INSERT INTO user_otp (source, username, grace) VALUES (?, ?, ?)", (source, username, grace))

    def otp_delete(self, source: str, username: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM user_otp WHERE source=? AND username=?", (source, username))

    def sso_bind(self, username: str, subject: str) -> bool:
        """False if the name belongs to another provider account (e.g. an address given
        to a new person): permissions must not pass on."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO sso_ids VALUES (?, ?)", (username, subject))
            return self._db.execute("SELECT subject FROM sso_ids WHERE username=?",
                                    (username,)).fetchone()[0] == subject

    # --- roles -------------------------------------------------------------------
    def roles_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT name, rights FROM roles ORDER BY name").fetchall()
        return [{"name": n, "rights": r.split(",") if r else []} for n, r in rows]

    def role_put(self, name: str, rights: list[str]) -> None:
        with self._lock:
            self._db.execute("INSERT INTO roles VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET "
                             "rights=excluded.rights", (name, ",".join(rights)))

    def role_delete(self, name: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM roles WHERE name=?", (name,))
            self._db.execute("DELETE FROM grants WHERE role=?", (name,))

    def grants_all(self) -> list[dict[str, Any]]:
        found: dict[tuple, list[str]] = {}
        with self._lock:
            for *key, site in self._db.execute("SELECT kind, source, name, role, site FROM grants "
                                               "ORDER BY name, role, site"):
                found.setdefault(tuple(key), []).append(site)
        return [dict(zip(("kind", "source", "name", "role"), k), sites=v) for k, v in found.items()]

    def grant_set(self, kind: str, source: str, name: str, role: str, sites: list[str]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM grants WHERE kind=? AND source=? AND name=? AND role=?",
                             (kind, source, name, role))
            self._db.executemany("INSERT OR IGNORE INTO grants VALUES (?, ?, ?, ?, ?)",
                                 [(kind, source, name, role, s) for s in sites])

    def grants_of(self, source: str, username: str, groups: list[str]) -> list[tuple[list[str], str]]:
        """[(rights, site)] of a user, directly and through their groups."""
        marks = ",".join("?" * len(groups)) or "NULL"
        with self._lock:
            rows = self._db.execute(
                "SELECT r.rights, g.site FROM grants g JOIN roles r ON r.name = g.role WHERE g.source=? "
                f"AND ((g.kind='user' AND g.name=?) OR (g.kind='group' AND g.name IN ({marks})))",
                (source, username, *groups)).fetchall()
        return [(rights.split(",") if rights else [], site) for rights, site in rows]

    def sites_of(self, source: str, username: str) -> set[str]:
        with self._lock:
            return {r[0] for r in self._db.execute(
                "SELECT site FROM user_sites WHERE source=? AND username=?", (source, username))}

    # --- colour tags ---------------------------------------------------------------
    def tags_all(self) -> tuple[dict[str, str], list[tuple[str, str, str]], list[tuple[str, str, str]]]:
        """-> ({tag: colour}, [(tag, kind, item)], [(source, username, tag)])"""
        with self._lock:
            return (dict(self._db.execute("SELECT name, color FROM tags").fetchall()),
                    [tuple(r) for r in self._db.execute("SELECT tag, kind, item FROM tag_items")],
                    [tuple(r) for r in self._db.execute("SELECT source, username, tag FROM tag_users")])

    def tags_replace(self, tags: dict[str, str], items: list[tuple[str, str, str]], users: list[tuple[str, str, str]],
                     groups: list[tuple[str, str, str]] | None = None,
                     makers: list[tuple[str, str]] | None = None) -> None:
        """groups: [(source, group, tag)]; None leaves the group grants as they are (minus removed tags).
        makers: [(tag, pattern)]; None leaves the maker patterns as they are (minus removed tags)."""
        with self._transaction():
            for table in ("tags", "tag_items", "tag_users"):
                self._db.execute(f"DELETE FROM {table}")
            if groups is not None:
                self._db.execute("DELETE FROM tag_groups")
                self._db.executemany("INSERT OR IGNORE INTO tag_groups VALUES (?, ?, ?)", groups)
            self._db.executemany("DELETE FROM tag_groups WHERE tag=?", [(t,) for t in self._removed(tags)])
            if makers is not None:
                self._db.execute("DELETE FROM tag_makers")
                self._db.executemany("INSERT OR IGNORE INTO tag_makers VALUES (?, ?)", makers)
            self._db.execute("DELETE FROM tag_makers WHERE tag NOT IN (SELECT name FROM tags)" if not tags else
                             f"DELETE FROM tag_makers WHERE tag NOT IN ({','.join('?' * len(tags))})", list(tags))
            self._db.executemany("INSERT INTO tags VALUES (?, ?)", list(tags.items()))
            self._db.executemany("INSERT OR IGNORE INTO tag_items VALUES (?, ?, ?)", items)
            self._db.executemany("INSERT OR IGNORE INTO tag_users VALUES (?, ?, ?)", users)

    def ports_patch(self, switch_id: str, changes: dict[int, dict[str, Any]]) -> None:
        """What was just written to some ports, into the stored state: the page shows it without reading the switch."""
        with self._transaction():
            row = self._db.execute("SELECT snapshot FROM switch_state WHERE switch_id=?", (switch_id,)).fetchone()
            if not row or not row[0]:
                return
            snapshot = json.loads(row[0])
            for port in snapshot.get("ports") or []:
                if port.get("port") in changes:
                    before = port.get("oper")
                    port.update(changes[port["port"]])
                    snmp.settle(port)
                    snmp.link_changed(port, before)
            self._db.execute("UPDATE switch_state SET snapshot=?, summary=? WHERE switch_id=?",
                             (json.dumps(snapshot, separators=(",", ":")),
                              json.dumps(summarize(snapshot), separators=(",", ":")), switch_id))

    def tag_site(self, site_id: str, add: tuple[str, str] | None, remove: str | None) -> bool:
        """Put a tag (name, colour; an existing name keeps its colour) on one site and/or take one off. True: changed."""
        with self._transaction():
            before = self._db.total_changes
            if remove is not None:
                self._db.execute("DELETE FROM tag_items WHERE tag=? AND kind='site' AND item=?", (remove, site_id))
            if add is not None:
                self._db.execute("INSERT OR IGNORE INTO tags VALUES (?, ?)", add)
                self._db.execute("INSERT OR IGNORE INTO tag_items VALUES (?, 'site', ?)", (add[0], site_id))
            return self._db.total_changes != before

    def _removed(self, kept: dict[str, str]) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT DISTINCT tag FROM tag_groups") if r[0] not in kept]

    def tag_makers_all(self) -> list[tuple[str, str]]:
        with self._lock:
            return [tuple(r) for r in self._db.execute("SELECT tag, pattern FROM tag_makers")]

    # --- saved device lists -------------------------------------------------------------
    def lists_for(self, source: str, username: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, name, mode, query, vlan, shared, (source=? AND username=?) FROM saved_lists "
                "WHERE shared=1 OR (source=? AND username=?) ORDER BY shared DESC, name COLLATE NOCASE",
                (source, username, source, username)).fetchall()
        return [{"id": r[0], "name": r[1], "mode": r[2], "query": r[3], "vlan": r[4], "shared": bool(r[5]), "mine": bool(r[6])} for r in rows]

    def list_count(self, source: str, username: str) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM saved_lists WHERE source=? AND username=?", (source, username)).fetchone()[0]

    def list_add(self, source: str, username: str, name: str, mode: str, query: str, vlan: int | None, shared: bool) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM saved_lists WHERE source=? AND username=? AND name=? COLLATE NOCASE", (source, username, name))
            self._db.execute("INSERT INTO saved_lists (source, username, name, mode, query, vlan, shared) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (source, username, name, mode, query, vlan, int(shared)))

    def list_delete(self, list_id: int, source: str, username: str, admin: bool) -> bool:
        """Own lists; an administrator can delete any."""
        with self._transaction():
            cur = self._db.execute("DELETE FROM saved_lists WHERE id=?" + ("" if admin else " AND source=? AND username=?"),
                                   (list_id,) if admin else (list_id, source, username))
            return cur.rowcount > 0

    def tag_groups_all(self) -> list[tuple[str, str, str]]:
        with self._lock:
            return [tuple(r) for r in self._db.execute("SELECT source, grp, tag FROM tag_groups")]

    def tags_of_groups(self, source: str, groups: list[str]) -> set[str]:
        if not groups:
            return set()
        marks = ",".join("?" * len(groups))
        with self._lock:
            return {r[0] for r in self._db.execute(
                f"SELECT tag FROM tag_groups WHERE source=? AND grp IN ({marks})", (source, *groups))}

    def tags_of_user(self, source: str, username: str) -> set[str]:
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT tag FROM tag_users WHERE source=? AND username=?", (source, username))}

    # --- VLAN lists per user, notes on VLANs ------------------------------------------
    def vlan_limit_of(self, source: str, username: str) -> str:
        with self._lock:
            row = self._db.execute("SELECT spec FROM user_vlans WHERE source=? AND username=?", (source, username)).fetchone()
        return row[0] if row else ""

    def vlan_limits_all(self) -> dict[tuple[str, str], str]:
        with self._lock:
            return {(s, u): spec for s, u, spec in self._db.execute("SELECT source, username, spec FROM user_vlans")}

    def vlan_limits_replace(self, found: dict[tuple[str, str], str]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM user_vlans")
            self._db.executemany("INSERT INTO user_vlans VALUES (?, ?, ?)", [(s, u, spec) for (s, u), spec in found.items()])

    def vlan_notes_all(self) -> dict[int, str]:
        with self._lock:
            return dict(self._db.execute("SELECT vlan, text FROM vlan_notes").fetchall())

    def vlan_note_set(self, vlan: int, text: str) -> None:
        with self._lock:
            if text:
                self._db.execute("INSERT OR REPLACE INTO vlan_notes VALUES (?, ?)", (vlan, text))
            else:
                self._db.execute("DELETE FROM vlan_notes WHERE vlan=?", (vlan,))

    def switch_comments(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT switch_id, text FROM switch_comments").fetchall())

    def switch_comment_save(self, switch_ids: list[str], text: str, username: str, when: float) -> None:
        """An empty text removes."""
        with self._transaction():
            for switch_id in switch_ids:
                if text:
                    self._db.execute("INSERT OR REPLACE INTO switch_comments VALUES (?,?,?,?)", (switch_id, text, username, when))
                else:
                    self._db.execute("DELETE FROM switch_comments WHERE switch_id=?", (switch_id,))

    def inventory_hidden(self, source: str, username: str) -> dict[str, list[str]]:
        with self._lock:
            rows = self._db.execute("SELECT kind, item FROM inventory_hidden WHERE source=? AND username=?", (source, username)).fetchall()
        return {kind: sorted(i for k, i in rows if k == kind) for kind in ("switch", "device", "vendor", "neighbour")}

    def inventory_hide(self, source: str, username: str, kind: str, items: list[str], hidden: bool, limit: int = 10_000) -> None:
        with self._transaction():
            if not hidden:
                self._db.executemany("DELETE FROM inventory_hidden WHERE source=? AND username=? AND kind=? AND item=?",
                                     [(source, username, kind, i) for i in items])
                return
            have = self._db.execute("SELECT COUNT(*) FROM inventory_hidden WHERE source=? AND username=?", (source, username)).fetchone()[0]
            self._db.executemany("INSERT OR IGNORE INTO inventory_hidden VALUES (?,?,?,?)",
                                 [(source, username, kind, i) for i in items[:max(0, limit - have)]])

    def device_comments(self) -> dict[str, dict]:
        keys = ("mac", "text", "source", "username", "by_admin", "at", "admin_at", "last")
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(keys)} FROM device_comments").fetchall()
        return {r[0]: {**dict(zip(keys, r)), "last": json.loads(r[7])} for r in rows}

    def device_comment_save(self, rows: list[tuple]) -> None:
        """rows: (mac, text, source, username, by_admin, at, admin_at, last); an empty text removes."""
        with self._lock:
            for row in rows:
                if row[1]:
                    self._db.execute("INSERT OR REPLACE INTO device_comments VALUES (?,?,?,?,?,?,?,?)",
                                     (*row[:7], json.dumps(row[7])))
                else:
                    self._db.execute("DELETE FROM device_comments WHERE mac=?", (row[0],))

    def device_comment_seen(self, mac: str, last: dict) -> None:
        with self._lock:
            self._db.execute("UPDATE device_comments SET last=? WHERE mac=?", (json.dumps(last), mac))

    def vlan_groups_all(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT id, name, vlan_ids, description FROM vlan_groups ORDER BY name COLLATE NOCASE").fetchall()
        return [{"id": r[0], "name": r[1], "vlan_ids": json.loads(r[2]), "description": r[3]} for r in rows]

    def vlan_group_save(self, gid: int | None, name: str, vlan_ids: list[int], description: str = "") -> None:
        ids = json.dumps(sorted({int(v) for v in vlan_ids}))
        with self._lock:
            if gid:
                self._db.execute("UPDATE vlan_groups SET name=?, vlan_ids=?, description=? WHERE id=?", (name, ids, description, gid))
            else:
                self._db.execute("INSERT INTO vlan_groups (name, vlan_ids, description) VALUES (?,?,?)", (name, ids, description))

    def vlan_group_delete(self, gid: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM vlan_groups WHERE id=?", (gid,))

    def vlan_names_known(self) -> dict[int, str]:
        """VLAN names from all stored switch snapshots."""
        result: dict[int, str] = {}
        with self._lock:
            rows = self._db.execute("SELECT snapshot FROM switch_state WHERE snapshot IS NOT NULL").fetchall()
        for (snap_json,) in rows:
            try:
                snap = json.loads(snap_json)
                for vid, name in (snap.get("vlans") or {}).items():
                    # snapshot stores vlans as {str(vid): name_string}
                    if vid.isdigit() and name and isinstance(name, str):
                        result[int(vid)] = name
            except Exception:
                pass
        return result

    def sites_all_users(self) -> dict[tuple[str, str], list[str]]:
        found: dict[tuple[str, str], list[str]] = {}
        with self._lock:
            for source, username, site in self._db.execute("SELECT source, username, site FROM user_sites"):
                found.setdefault((source, username), []).append(site)
        return found

    def sites_set(self, source: str, username: str, sites: list[str]) -> None:
        with self._transaction():
            self._db.execute("DELETE FROM user_sites WHERE source=? AND username=?", (source, username))
            self._db.executemany("INSERT OR IGNORE INTO user_sites VALUES (?, ?, ?)",
                                 [(source, username, s) for s in sites])

    def site_forget_grants(self, site_id: str) -> None:
        """A site id that is gone, or used anew, must not carry old permissions."""
        with self._lock:
            self._db.execute("DELETE FROM user_sites WHERE site=?", (site_id,))
            self._db.execute("DELETE FROM grants WHERE site=?", (site_id,))
            self._db.execute("DELETE FROM site_vlan_colors WHERE site=?", (site_id,))
            self._site_unstructure(site_id)

    # --- order of sites and switches --------------------------------------------
    def order_get(self) -> dict[tuple[str, str], int]:
        with self._lock:
            return {(k, i): p for k, i, p in self._db.execute("SELECT kind, id, pos FROM ordering")}

    def tag_order_set(self, names: list[str]) -> None:
        """The order of the colour tags as shown above the sites; [] = by name."""
        with self._transaction():
            self._db.execute("DELETE FROM ordering WHERE kind = 'tag'")
            self._db.executemany("INSERT OR REPLACE INTO ordering VALUES ('tag', ?, ?)", [(n, i) for i, n in enumerate(names)])

    def order_set(self, rows: list[tuple[str, str, int]]) -> None:
        """Replaces the order of sites and switches; [] = order of the configuration again."""
        with self._transaction():
            self._db.execute("DELETE FROM ordering WHERE kind IN ('site', 'switch')")
            self._db.executemany("INSERT OR REPLACE INTO ordering VALUES (?, ?, ?)", rows)

    # --- topology map -------------------------------------------------------------
    def snapshots_all(self) -> dict[str, dict[str, Any]]:
        """Every stored snapshot, parsed. Many switches make this big (memory!), so at most two run at the same time:
        the others wait, instead of all holding a full copy together."""
        with self._full_reads:
            with self._lock:
                rows = self._db.execute("SELECT switch_id, error, snapshot FROM switch_state").fetchall()
            found = {r[0]: {"error": r[1], "snapshot": json.loads(r[2]) if r[2] else None} for r in rows}
            del rows
            for switch_id, acked in self.acks_all().items():
                box = ((found.get(switch_id) or {}).get("snapshot") or {}).get("health")
                if box and box.get("problems"):
                    box["problems"] = [p for p in box["problems"] if p not in acked]
            return found

    def layout_get(self, site: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM layouts WHERE site = ?", (site,)).fetchone()
        return json.loads(row[0]) if row else None

    def layout_set(self, site: str, data: dict[str, Any] | None) -> None:
        with self._lock:
            if data is None:
                self._db.execute("DELETE FROM layouts WHERE site = ?", (site,))
            else:
                self._db.execute("INSERT OR REPLACE INTO layouts VALUES (?, ?)",
                                 (site, json.dumps(data, separators=(",", ":"))))

    # --- sessions -------------------------------------------------------------
    def session_create(self, token_hash: str, username: str, source: str,
                       now: float, expires: float, groups: list[str] | None = None,
                       confirmed: float = 0, stamp: str = "", ip: str = "") -> None:
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
            self._db.execute("INSERT INTO sessions (token_hash, username, source, created, expires, "
                             "last_seen, groups, confirmed, stamp, ip) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (token_hash, username, source, now, expires, now,
                              json.dumps(groups or []), confirmed, stamp, ip[:64]))

    def session_get(self, token_hash: str, now: float) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT username, source, expires, last_seen, groups, confirmed, stamp FROM sessions "
                "WHERE token_hash = ? AND expires > ?", (token_hash, now)).fetchone()
        return {"username": row[0], "source": row[1], "expires": row[2], "last_seen": row[3],
                "groups": json.loads(row[4]), "confirmed": row[5], "stamp": row[6]} if row else None

    def session_touch(self, token_hash: str, now: float) -> None:
        with self._lock:
            self._db.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, token_hash))

    def session_stamp(self, token_hash: str, stamp: str) -> None:
        with self._lock:
            self._db.execute("UPDATE sessions SET stamp=? WHERE token_hash=?", (stamp, token_hash))

    def session_delete_user(self, source: str, username: str, keep: str = "") -> None:
        """Ends the sessions of one user, optionally except one (token hash)."""
        name = "lower(username)" if source in ("ldap", "oidc") else "username"
        with self._lock:
            self._db.execute(f"DELETE FROM sessions WHERE source=? AND {name}=? AND token_hash != ?",
                             (source, username, keep))

    def session_list(self, now: float) -> list[dict[str, Any]]:
        """Open sessions for the Security page: never the token hash, an id instead."""
        with self._lock:
            rows = self._db.execute("SELECT rowid, username, source, created, last_seen, expires, ip, token_hash "
                                    "FROM sessions WHERE expires > ? ORDER BY last_seen DESC LIMIT 1000", (now,)).fetchall()
        return [{"id": r[0], "username": r[1], "source": r[2], "created": r[3], "last_seen": r[4],
                 "expires": r[5], "ip": r[6], "_hash": r[7]} for r in rows]

    def session_delete_id(self, session_id: int) -> tuple[str, str] | None:
        """Ends one session by its id; (source, username) of it, or None if there was none."""
        with self._lock:
            row = self._db.execute("SELECT source, username FROM sessions WHERE rowid=?", (session_id,)).fetchone()
            if row:
                self._db.execute("DELETE FROM sessions WHERE rowid=?", (session_id,))
        return (row[0], row[1]) if row else None

    def sessions_of(self, source: str, username: str) -> list[tuple[str, str]]:
        """(token hash, ip) of one user's sessions. Directory and SSO names compare casefolded,
        like the rules (SQLite's lower() knows only ASCII)."""
        fold = source in ("ldap", "oidc")
        with self._lock:
            rows = self._db.execute("SELECT token_hash, ip, username FROM sessions WHERE source=?", (source,)).fetchall()
        return [(h, ip) for h, ip, name in rows if (name.casefold() if fold else name) == username]

    # --- own map views ---------------------------------------------------------
    MAX_OWN_VIEWS = 50

    def own_layout_get(self, source: str, username: str, site: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM user_layouts WHERE source=? AND username=? AND site=?",
                                   (source, username, site)).fetchone()
        return json.loads(row[0]) if row else None

    def own_layout_set(self, source: str, username: str, site: str, data: dict[str, Any] | None) -> bool:
        """None removes. False: this user has too many saved views."""
        with self._lock:
            if data is None:
                self._db.execute("DELETE FROM user_layouts WHERE source=? AND username=? AND site=?", (source, username, site))
                return True
            others = self._db.execute("SELECT count(*) FROM user_layouts WHERE source=? AND username=? AND site<>?",
                                      (source, username, site)).fetchone()[0]
            if others >= self.MAX_OWN_VIEWS:
                return False
            self._db.execute("INSERT OR REPLACE INTO user_layouts VALUES (?, ?, ?, ?)", (source, username, site, json.dumps(data)))
        return True

    # --- browser sizes ---------------------------------------------------------
    MAX_SIZE_ROWS = 2000

    def size_add(self, key: tuple, height: int, when: float) -> None:
        """key = (device, browser, screen, view, dpr, standalone, page)"""
        with self._lock:
            self._db.execute("INSERT INTO client_sizes VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?) "
                             "ON CONFLICT DO UPDATE SET height=max(height, excluded.height), count=count+1, last=excluded.last",
                             (*key, height, when))
            self._db.execute("DELETE FROM client_sizes WHERE rowid IN (SELECT rowid FROM client_sizes "
                             "ORDER BY last DESC LIMIT -1 OFFSET ?)", (self.MAX_SIZE_ROWS,))

    def sizes_all(self) -> list[dict[str, Any]]:
        names = ("device", "browser", "screen", "view", "dpr", "standalone", "page", "height", "count", "last")
        with self._lock:
            rows = self._db.execute(f"SELECT {', '.join(names)} FROM client_sizes ORDER BY count DESC, last DESC").fetchall()
        return [dict(zip(names, r)) for r in rows]

    # --- per-user IP rules ----------------------------------------------------
    def user_ips_get(self, source: str, username: str) -> list[str] | None:
        with self._lock:
            row = self._db.execute("SELECT cidrs FROM user_ips WHERE source=? AND username=?",
                                   (source, username)).fetchone()
        return json.loads(row[0]) if row else None

    def user_ips_all(self) -> dict[tuple[str, str], list[str]]:
        with self._lock:
            rows = self._db.execute("SELECT source, username, cidrs FROM user_ips").fetchall()
        return {(r[0], r[1]): json.loads(r[2]) for r in rows}

    def user_ips_set(self, source: str, username: str, cidrs: list[str] | None) -> None:
        """None or an empty list removes the rule."""
        with self._lock:
            if cidrs:
                self._db.execute("INSERT OR REPLACE INTO user_ips VALUES (?, ?, ?)", (source, username, json.dumps(cidrs)))
            else:
                self._db.execute("DELETE FROM user_ips WHERE source=? AND username=?", (source, username))

    def session_delete(self, token_hash: str | None = None, username: str | None = None) -> None:
        with self._lock:
            if token_hash:
                self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            if username:
                self._db.execute("DELETE FROM sessions WHERE username = ?", (username,))

    # --- admin journal -------------------------------------------------------
    def journal_add(self, source: str, admin: str, action: str, target: str = "", detail: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO admin_journal (ts, source, admin, action, target, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), source, admin, action[:80], target[:200], detail[:500]))

    def journal_get(self, limit: int = 100, offset: int = 0, who: str = "", action: str = "") -> list[dict[str, Any]]:
        """Newest first. who: part of the user name, the target or the detail (an address)."""
        where, args = [], []
        if who:
            where.append("(instr(lower(admin), ?) OR instr(lower(target), ?) OR instr(lower(detail), ?))")
            args += [who.lower()] * 3
        if action:
            where.append("action = ?")
            args.append(action)
        sql = "SELECT ts, source, admin, action, target, detail FROM admin_journal "
        if where:
            sql += "WHERE " + " AND ".join(where) + " "
        with self._lock:
            rows = self._db.execute(sql + "ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
        return [{"ts": r[0], "source": r[1], "admin": r[2], "action": r[3], "target": r[4], "detail": r[5]} for r in rows]

    def journal_actions(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT DISTINCT action FROM admin_journal ORDER BY action")]

    def journal_after(self, last_id: int, limit: int) -> list[dict[str, Any]]:
        """Oldest first, for the syslog export."""
        with self._lock:
            rows = self._db.execute("SELECT id, ts, source, admin, action, target, detail FROM admin_journal "
                                    "WHERE id > ? ORDER BY id LIMIT ?", (last_id, limit)).fetchall()
        return [{"id": r[0], "ts": r[1], "source": r[2], "admin": r[3], "action": r[4], "target": r[5], "detail": r[6]}
                for r in rows]

    def journal_last_id(self) -> int:
        with self._lock:
            return self._db.execute("SELECT coalesce(max(id), 0) FROM admin_journal").fetchone()[0]

    def journal_prune(self, before: float) -> None:
        with self._lock:
            self._db.execute("DELETE FROM admin_journal WHERE ts < ?", (before,))

    def journal_cap(self, action: str, keep: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM admin_journal WHERE action = ? AND id NOT IN "
                             "(SELECT id FROM admin_journal WHERE action = ? ORDER BY id DESC LIMIT ?)", (action, action, keep))

    # --- async wrappers ------------------------------------------------------
    async def asave_ok(self, *a) -> None:
        await asyncio.to_thread(self.save_ok, *a)

    async def asave_error(self, *a) -> None:
        await asyncio.to_thread(self.save_error, *a)

    async def aget(self, switch_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get, switch_id)

    async def astatus_all(self) -> dict[str, dict[str, Any]]:
        return await asyncio.to_thread(self.status_all)
