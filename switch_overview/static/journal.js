"use strict";
// Journal page (administrators). Uses el(), $, api(), me, adminError() of app.js and downloadCSV() of export.js. No innerHTML.

const ACTION_LABELS = {
  device_comment: "Device comment", features_set: "Features of a user",
  simulate_start: "Started simulating a user", simulate_stop: "Stopped simulating a user",
  freeze: "Configuration frozen", unfreeze: "Configuration unfrozen",
  login: "Signed in", logout: "Signed out", login_failed: "Sign-in FAILED", ip_refused: "Sign-in refused (network)", lockout: "Account locked out",
  user_add: "Added user", user_change: "Changed user", user_delete: "Deleted user",
  otp_reset: "Reset OTP", otp_exempt: "Exempted from OTP", otp_unexempt: "Removed OTP exemption",
  otp_setup: "Set up OTP", otp_backup_codes: "New backup codes", backup_now: "Backup started by hand", backup_download: "Downloaded a backup", backup_upload: "Uploaded a backup", backup_upload_delete: "Deleted the uploaded backup", backup_delete: "Deleted a backup", backup_delete_all: "Deleted old backups", otp_disable: "Removed own OTP",
  password_change: "Changed own password", password_reset: "Reset password by mail",
  switch_enable: "Enabled switch", switch_disable: "Disabled switch", switch_add: "Added switch", switch_unadd: "Took switch out of a site",
  switch_move: "Moved switch", switch_sites: "Changed sites of switch", switch_remove: "Removed switch", discover: "Discovered", discovered_forget: "Forgot discovered device",
  discovery_dismiss: "Stopped discovery offering an address", discovery_restore: "Let discovery offer an address again",
  restore: "Restored removed item", site_add: "Added site", site_change: "Changed site", site_delete: "Deleted site", site_parent: "Moved site",
  order: "Changed order", order_reset: "Reset order", tag_order: "Changed the order of tags", switch_comment: "Commented switches", scan: "Scanned a network", scan_clear: "Cleared scan results", network_forget: "Forgot network",
  arp_add: "Added address source", arp_remove: "Removed address source",
  baseline_save: "Baseline changed", baseline_accept: "Baseline difference accepted", baseline_apply: "Switch corrected to the baseline",
  baseline_store: "Configuration saved on the switch", baseline_allow: "Baseline corrections allowed or not", stp_fix: "Spanning tree issues resolved", stp_ack: "Spanning tree issues acknowledged or taken back", api_user: "API user changed", backup_options: "Backup settings changed", vlan_read: "VLAN colours read from a switch", device_type: "Device type set", syslog_receiver: "Syslog receiver changed", vlan_link_fix: "VLANs added to a link",
  ack_offline: "Acknowledged (no answer)", ack_problem: "Acknowledged (hardware)", ack_server: "Acknowledged (server)", ack_all: "Acknowledged all",
  router_pair: "Set the VRRP backup of a router", switch_snmp: "Changed the SNMP settings of a switch", link_declare: "Declared a link", link_forget: "Removed a declared link", rack_add: "Added rack", rack_change: "Changed rack", rack_layout: "Changed the devices of rack", rack_delete: "Deleted rack", switch_rack: "Set rack of switch",
  colors_set: "Set VLAN colours", colors_reset: "Reset VLAN colours", colors_restore: "Restore the imported VLAN colour", vlan_note: "VLAN note", vlan_limit: "VLAN limit of a user",
  switch_snmp_test: "Tested SNMP settings of a switch", ports_admin: "Enabled or disabled ports", port_description: "Set the description of a port", poe_cycle: "Restarted PoE on ports", cable_test: "Ran a cable test", fan_mode: "Set the fan mode", rediscover: "Rediscovered a switch", writes_off_time: "Set how long PoE stays off", site_snmp: "Tested or applied an SNMP profile on the switches of a site", snmp_profile_save: "Saved an SNMP profile", snmp_profile_copy: "Copied an SNMP profile", snmp_profile_delete: "Deleted an SNMP profile",
  vlan_group_add: "Added VLAN group", vlan_group_change: "Changed VLAN group", vlan_group_delete: "Deleted VLAN group",
  tags_change: "Changed tags", list_save: "Saved a device list", list_delete: "Deleted a device list",
  role_change: "Changed role", role_delete: "Deleted role", grant_change: "Changed rights",
  login_page: "Changed login page", options: "Changed options", mail_change: "Changed mail settings", mail_test: "Sent test mail",
  lockout_set: "Changed login lockout", ip_rule_set: "Set login networks", ip_rule_removed: "Removed login networks", session_end: "Ended a session",
  unlock: "Ended a lockout", syslog_set: "Changed syslog export", journal_days: "Changed journal retention",
  backup_ok: "Backup made", backup_failed: "Backup FAILED", pre_upgrade_backup_ok: "Backup before update",
  pre_upgrade_backup_failed: "Backup before update FAILED",
};

const journalFilter = { who: "", action: "" };
const journalQuery = (limit = 500) => `/api/journal?${new URLSearchParams({ limit, ...journalFilter })}`;

function renderJournal(data) {
  const fmt = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "medium" });
  const label = (a) => ACTION_LABELS[a] || a;
  const msg = el("p", { class: "muted", role: "status" });
  const who = el("input", { type: "search", maxlength: "100", value: journalFilter.who, placeholder: "user, target or address", "aria-label": "Search the journal" });
  const action = el("select", { "aria-label": "Action" }, el("option", { value: "" }, "every action"),
    ...data.actions.map((a) => el("option", { value: a }, label(a))));
  action.value = journalFilter.action;
  const apply = () => { journalFilter.who = who.value.trim(); journalFilter.action = action.value; render(); };
  who.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(); });
  action.addEventListener("change", apply);
  const csv = async () => {
    try {
      const all = await api(journalQuery(50000));
      downloadCSV({ title: "Journal", file: "journal", rows: all.rows, columns: [
        { head: "Time", get: (r) => new Date(r.ts * 1000).toISOString() }, { head: "User", get: (r) => r.admin },
        { head: "Type", get: (r) => r.source }, { head: "Action", get: (r) => label(r.action) },
        { head: "Target", get: (r) => r.target }, { head: "Detail", get: (r) => r.detail }] });
    } catch (e) { adminError(msg, e); }
  };

  const days = el("input", { type: "number", min: "1", max: "3650", value: data.days, "aria-label": "Days to keep" });
  days.addEventListener("input", () => markUnsaved(days));
  const keep = async () => {
    if (Number(days.value) < data.days && !window.confirm(`Entries older than ${days.value} days are deleted now. Go on?`)) return;
    try {
      await api("/api/journal/retention", { method: "POST", body: JSON.stringify({ days: Number(days.value) }) });
      markSaved(days);
      await render();
    } catch (e) { adminError(msg, e); }
  };

  const rows = (data.rows || []).map((r) =>
    el("tr", {},
      el("td", { class: "num" }, fmt(r.ts)),
      el("td", {}, r.admin, r.source === "-" ? null : el("span", { class: "muted" }, ` (${r.source})`)),
      el("td", { class: r.action === "login_failed" || r.action === "ip_refused" ? "failed" : "" }, label(r.action)),
      el("td", {}, r.target),
      el("td", { class: "muted" }, r.detail)));
  const body = rows.length
    ? el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Time", "User", "Action", "Target", "Detail"].map((t) => el("th", {}, t)))),
        el("tbody", {}, ...rows))
    : el("p", { class: "muted empty" }, journalFilter.who || journalFilter.action ? "Nothing matches." : "Nothing recorded yet.");
  $("#sites").replaceChildren(
    el("div", { class: "toolbar" }, el("h1", {}, "Journal"), el("a", { class: "nlink", href: "#/" }, "← Sites")),
    el("div", { class: "card" }, el("div", { class: "admin-form" }, el("label", {}, "Search", who), el("label", {}, "Action", action),
      el("button", { class: "btn light", type: "button", onclick: apply }, "Show"),
      el("button", { class: "btn light", type: "button", onclick: csv }, "CSV")),
    el("div", { class: "admin-form" }, el("label", {}, "Keep for days", days),
      el("button", { class: "btn light", type: "button", onclick: keep }, "Save")), msg),
    el("div", { class: "card discovered journal" }, body),
    data.rows.length === 500 ? el("p", { class: "muted" }, "The newest 500 are shown; the CSV has all of them.") : "");
}
