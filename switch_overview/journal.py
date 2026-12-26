"""The journal: sign-ins, failed sign-ins and every change made in the web UI (never raises).

Changes are recorded by one middleware in web.py from the table ACTIONS, so an endpoint
cannot forget it; tests require every writing route to be in ACTIONS, OWN or NOT_A_CHANGE.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

log = logging.getLogger("switch_overview.journal")

KEEP_DAYS = 90                     # default; changeable on the Journal page
MAX_FAILED_ROWS = 20_000           # failed sign-ins alone never push out anything else
FAILED_PER_MINUTE = 60
FAILED = "login_failed"

ACTIONS: dict[tuple[str, str], str] = {
    ("POST", "/api/login-page"): "login_page",
    ("POST", "/api/port-limits"): "port_limit",
    ("POST", "/api/traps"): "trap_settings",
    ("POST", "/api/teams"): "team_save",
    ("POST", "/api/teams/{team_id}/delete"): "team_delete",
    ("POST", "/api/uplink-alerts"): "uplink_alerts",
    ("POST", "/api/port-marks"): "port_marks",
    ("POST", "/api/writes"): "write_user",
    ("POST", "/api/writes/switch"): "switch_writes",
    ("POST", "/api/baseline"): "baseline_save",
    ("POST", "/api/baseline/profiles"): "baseline_save",
    ("POST", "/api/baseline/assign"): "baseline_save",
    ("POST", "/api/baseline/accept"): "baseline_accept",
    ("POST", "/api/baseline/accept-all"): "baseline_accept",
    ("POST", "/api/baseline/apply"): "baseline_apply",
    ("POST", "/api/baseline/save"): "baseline_store",
    ("POST", "/api/baseline/allow"): "baseline_allow",
    ("POST", "/api/stp/fix"): "stp_fix",
    ("POST", "/api/stp/ack"): "stp_ack",
    ("POST", "/api/stp/ignore"): "stp_ack",
    ("POST", "/api/stp/profile"): "baseline_save",
    ("POST", "/api/api-user"): "api_user",
    ("POST", "/api/portable/options"): "backup_options",
    ("POST", "/api/portable/now"): "backup_now",
    ("POST", "/api/portable/export"): "backup_download",
    ("POST", "/api/portable/import"): "backup_upload",
    ("POST", "/api/device-types"): "device_type",
    ("POST", "/api/syslog"): "syslog_receiver",
    ("POST", "/api/vlan-links/fix"): "vlan_link_fix",
    ("POST", "/api/intercom/requests"): "request",
    ("POST", "/api/intercom/announce"): "announcement",
    ("POST", "/api/intercom/{message_id}/approve"): "request_approved",
    ("POST", "/api/intercom/{message_id}/answer"): "request_answered",
    ("POST", "/api/intercom/{message_id}/delete"): "message_delete",
    ("POST", "/api/intercom/bulk/delete"): "message_delete",
    ("POST", "/api/retention"): "retention",
    ("POST", "/api/intercom/reports"): "report",
    ("POST", "/api/routing"): "routing",
    ("POST", "/api/routing/test"): "routing_test",
    ("POST", "/api/settings/{section}"): "settings_set",
    ("POST", "/api/device-comments"): "device_comment",
    ("POST", "/api/security/features/{source}/{username}"): "features_set",
    ("POST", "/api/simulate"): "simulate_start",
    ("DELETE", "/api/simulate"): "simulate_stop",
    ("POST", "/api/options"): "options",
    ("POST", "/api/vlan-colors"): "colors_set",
    ("DELETE", "/api/vlan-colors"): "colors_reset",
    ("POST", "/api/vlan-colors/restore"): "colors_restore",
    ("POST", "/api/vlan-notes"): "vlan_note",
    ("POST", "/api/vlan-limits"): "vlan_limit",
    ("POST", "/api/vlan-groups"): "vlan_group_add",
    ("PUT", "/api/vlan-groups/{gid}"): "vlan_group_change",
    ("DELETE", "/api/vlan-groups/{gid}"): "vlan_group_delete",
    ("POST", "/api/switches/{switch_id}/snmp/test"): "switch_snmp_test",
    ("POST", "/api/sites/{site_id}/snmp"): "site_snmp",
    ("POST", "/api/switches/{switch_id}/ports-admin"): "ports_admin",
    ("POST", "/api/snmp-profiles"): "snmp_profile_save",
    ("POST", "/api/snmp-profiles/{pid}/copy"): "snmp_profile_copy",
    ("DELETE", "/api/snmp-profiles/{pid}"): "snmp_profile_delete",
    ("POST", "/api/discovered/check"): "discover",
    ("POST", "/api/discovered/{host}/add"): "switch_add",
    ("POST", "/api/discovered/{host}/move"): "switch_move",
    ("POST", "/api/discovered/{host}/unadd"): "switch_unadd",
    ("DELETE", "/api/discovered/{host}"): "discovered_forget",
    ("POST", "/api/explore/dismiss"): "discovery_dismiss",
    ("POST", "/api/explore/dismissed/{host}/restore"): "discovery_restore",
    ("POST", "/api/switches/{switch_id}/ports/{port}/discover"): "discover",
    ("POST", "/api/switches/{switch_id}/move"): "switch_move",
    ("POST", "/api/switches/{switch_id}/sites"): "switch_sites",
    ("POST", "/api/switches/{switch_id}/enabled"): "switch_enabled",
    ("POST", "/api/switches/{switch_id}/offline"): "ack_offline",
    ("POST", "/api/switches/{switch_id}/rack"): "switch_rack",
    ("POST", "/api/router-pairs"): "router_pair",
    ("POST", "/api/switches/{switch_id}/snmp"): "switch_snmp",
    ("POST", "/api/declared-links"): "link_declare",
    ("DELETE", "/api/declared-links/{link_id}"): "link_forget",
    ("POST", "/api/racks"): "rack_add",
    ("PUT", "/api/racks/{rack_id}"): "rack_change",
    ("POST", "/api/racks/{rack_id}/layout"): "rack_layout",
    ("DELETE", "/api/racks/{rack_id}"): "rack_delete",
    ("POST", "/api/switches/{switch_id}/problems"): "ack_problem",
    ("POST", "/api/switches/{switch_id}/remove"): "switch_remove",
    ("POST", "/api/health/server"): "ack_server",
    ("POST", "/api/health/ack-all"): "ack_all",
    ("POST", "/api/removed/restore"): "restore",
    ("POST", "/api/sites"): "site_add",
    ("POST", "/api/sites/{site_id}"): "site_change",
    ("DELETE", "/api/sites/{site_id}"): "site_delete",
    ("POST", "/api/sites/{site_id}/parent"): "site_parent",
    ("POST", "/api/order"): "order",
    ("DELETE", "/api/order"): "order_reset",
    ("POST", "/api/order/tags"): "tag_order",
    ("POST", "/api/switch-comments"): "switch_comment",
    ("POST", "/api/scan"): "scan",
    ("POST", "/api/scan/forget"): "network_forget",
    ("DELETE", "/api/scan"): "scan_clear",
    ("POST", "/api/arp-sources"): "arp_add",
    ("POST", "/api/arp-sources/remove"): "arp_remove",
    ("POST", "/api/tags"): "tags_change",
    ("POST", "/api/sites/{site_id}/tags"): "tags_change",
    ("POST", "/api/switches/{switch_id}/ports/{port}/description"): "port_description",
    ("POST", "/api/switches/{switch_id}/poe-cycle"): "poe_cycle",
    ("POST", "/api/switches/{switch_id}/ports/{port}/cable-test"): "cable_test",
    ("POST", "/api/switches/{switch_id}/fan"): "fan_mode",
    ("POST", "/api/switches/{switch_id}/rediscover"): "rediscover",
    ("POST", "/api/writes/off-time"): "writes_off_time",
    ("POST", "/api/lists"): "list_save",
    ("DELETE", "/api/lists/{list_id}"): "list_delete",
    ("POST", "/api/roles"): "role_change",
    ("POST", "/api/roles/delete"): "role_delete",
    ("POST", "/api/grants"): "grant_change",
    ("POST", "/api/mail"): "mail_change",
    ("POST", "/api/mail/test"): "mail_test",
    ("POST", "/api/reset"): "password_reset",
    ("POST", "/api/me/password"): "password_change",
    ("POST", "/api/me/otp/confirm"): "otp_setup",
    ("POST", "/api/me/otp/backup"): "otp_backup_codes",
    ("POST", "/api/me/otp/disable"): "otp_disable",
    ("POST", "/api/backup/now"): "backup_now",
    ("POST", "/api/backup/files/{name}"): "backup_download",
    ("POST", "/api/backup/upload"): "backup_upload",
    ("DELETE", "/api/backup/upload"): "backup_upload_delete",
    ("DELETE", "/api/backup/files/{name}"): "backup_delete",
    ("POST", "/api/backup/delete-all"): "backup_delete_all",
}
# these write their own, more exact entry
OWN = {
    ("POST", "/api/logout"), ("POST", "/api/freeze"),
    ("POST", "/api/users"), ("POST", "/api/users/{source}/{username}"),
    ("POST", "/api/users/{source}/{username}/delete"), ("POST", "/api/users/{source}/{username}/otp-reset"),
    ("POST", "/api/users/{source}/{username}/otp-exempt"),
    ("POST", "/api/security/lockout"), ("POST", "/api/security/ip-rules/{source}/{username}"),
    ("POST", "/api/security/unlock"), ("POST", "/api/security/sessions/{session_id}/end"),
    ("POST", "/api/security/syslog"), ("POST", "/api/security/syslog/test"),
    ("POST", "/api/journal/retention"),
    ("POST", "/api/switches/{switch_id}/ports/{port}/poe-restart"),
    ("POST", "/api/switches/{switch_id}/locate"), ("POST", "/api/switches/{switch_id}/dark-mode"),
    ("POST", "/api/switches/{switch_id}/patch"), ("POST", "/api/switches/{switch_id}/patch/undo"),
    ("POST", "/api/switches/{switch_id}/save"),
}
# looking, signing in (recorded in auth.py) and view settings
NOT_A_CHANGE = {
    ("POST", "/api/api-user/test"),                    # signs in to one switch and reads, saves nothing
    ("POST", "/api/vlan-read/{switch_id}"),          # journals itself, only when a colour changed
    ("POST", "/api/baseline/check"),           # reads the switches again
    ("POST", "/api/baseline/syntax"),
    ("POST", "/api/switches/{switch_id}/ports-admin/preview"),      # only looks
    ("POST", "/api/switches/{switch_id}/ports-admin/state"),        # only looks
    ("POST", "/api/switches/{switch_id}/poe-cycle/preview"),      # only looks
    ("POST", "/api/stp/refresh"),
    ("POST", "/api/login"), ("POST", "/api/login/otp"), ("POST", "/api/session"),
    ("POST", "/api/me/otp/setup"), ("POST", "/api/reset/request"), ("POST", "/api/update-check"),
    ("POST", "/api/layout"), ("DELETE", "/api/layout"), ("POST", "/api/discovered/{host}/dns"),
    ("POST", "/api/discovered/{host}/look"), ("POST", "/api/explore/targets"), ("POST", "/api/explore/probe"),
    ("POST", "/api/switches/{switch_id}/patch/preview"),
    ("POST", "/api/client-size"), ("POST", "/api/me/language"), ("POST", "/api/inventory/hidden"),
    ("POST", "/api/intercom/read"), ("POST", "/api/intercom/{message_id}/ack"), ("POST", "/api/intercom/bulk/ack"), ("POST", "/api/intercom/prefs"), ("POST", "/api/setup/done"),
    ("PUT", "/api/map-views/{slot}"), ("DELETE", "/api/map-views/{slot}"),         # personal, like the layout
    ("POST", "/api/site-refresh/{site_id}"),                                       # only reads
    ("POST", "/api/status/measure"),                                               # only reads
    ("POST", "/api/status/database"),                                              # only reads
}
# fields of a request that may be written down; nothing else of a body ever is
SHOWN = ("enabled", "ack", "problem", "name", "site", "site_id", "switch_id", "parent", "role", "vlan",
         "vid", "color", "network", "address", "key")


def describe(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    return ", ".join(f"{k}={str(body[k])[:60]}" for k in SHOWN
                     if k in body and isinstance(body[k], (str, int, float, bool)) and body[k] != "")


def record(store, user: dict, action: str, target: str = "", detail: str = "") -> None:
    try:
        store.journal_add(user["source"], user["username"], action, target, detail)
    except Exception:
        log.warning("journal write failed", exc_info=True)


class FailedLogins:
    """Writes failed sign-ins without letting somebody who hammers the login fill the disk."""

    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._seen: dict[tuple[str, str, str], float] = {}
        self._minute: list[float] = []
        self._written = 0

    def add(self, username: str, client_ip: str, reason: str) -> None:
        now = time.time()
        key = (username[:64], client_ip[:64], reason[:100])
        with self._lock:
            if now - self._seen.get(key, 0) < 60:            # the same again: one line a minute
                return
            self._minute = [t for t in self._minute if now - t < 60]
            if len(self._minute) > FAILED_PER_MINUTE:
                return
            self._minute.append(now)
            if len(self._seen) > 1000:
                self._seen.clear()
            self._seen[key] = now
            if len(self._minute) > FAILED_PER_MINUTE:
                key = ("(many)", "", "more failed sign-ins in this minute are not recorded; see the system log")
            self._written += 1
            trim = self._written % 100 == 0
        try:
            self.store.journal_add("-", key[0], FAILED, "", f"from {key[1]}: {key[2]}" if key[1] else key[2])
            if trim:
                self.store.journal_cap(FAILED, MAX_FAILED_ROWS)
        except Exception:
            log.warning("journal write failed", exc_info=True)


def keep_days(store) -> int:
    try:
        return int(store.settings_get().get("journal_days") or KEEP_DAYS)
    except ValueError:
        return KEEP_DAYS


def prune(store) -> None:
    store.journal_prune(time.time() - keep_days(store) * 86400)
