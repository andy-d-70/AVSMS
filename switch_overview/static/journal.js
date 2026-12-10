"use strict";
// Admin journal page. Uses el(), age(), $ of app.js. No innerHTML.

const ACTION_LABELS = {
  user_add: "Added user", user_change: "Changed user", user_delete: "Deleted user",
  otp_reset: "Reset OTP", otp_exempt: "Exempted from OTP", otp_unexempt: "Removed OTP exemption",
  switch_enable: "Enabled switch", switch_disable: "Disabled switch",
  lockout: "Account locked out", lockout_set: "Changed login lockout", ip_refused: "Login refused (network)",
  ip_rule_set: "Set login networks", ip_rule_removed: "Removed login networks", session_end: "Ended a session",
  backup_ok: "Backup made", backup_failed: "Backup FAILED", pre_upgrade_backup_ok: "Backup before update",
  pre_upgrade_backup_failed: "Backup before update FAILED", unlock: "Ended a lockout",
};

function renderJournal(data) {
  const fmt = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
  const rows = (data.rows || []).map((r) =>
    el("tr", {},
      el("td", { class: "num" }, fmt(r.ts)),
      el("td", {}, r.admin, el("span", { class: "muted" }, ` (${r.source})`)),
      el("td", {}, ACTION_LABELS[r.action] || r.action),
      el("td", {}, r.target),
      el("td", { class: "muted" }, r.detail)));
  const body = rows.length
    ? el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Time", "Admin", "Action", "Target", "Detail"].map((t) => el("th", {}, t)))),
        el("tbody", {}, ...rows))
    : el("p", { class: "muted empty" }, "No admin actions recorded yet.");
  $("#sites").replaceChildren(
    el("div", { class: "toolbar" }, el("h1", {}, "Admin journal"), el("a", { class: "nlink", href: "#/" }, "← Sites")),
    el("div", { class: "card discovered" }, body));
}
