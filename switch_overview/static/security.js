"use strict";
// Security page (administrators). Uses el(), $, api(), age(), adminError() and me of app.js. No innerHTML.

const SEC_SOURCE = { local: "created here", htpasswd: "server file", ldap: "directory", oidc: "SSO" };

// A change that would lock you out is answered with
// "SELF: ..." by the server and sent again only after you said yes.
async function securitySend(path, body, out) {
  const go = (extra) => api(path, { method: "POST", body: JSON.stringify({ ...body, ...extra }) });
  try {
    return await go({});
  } catch (e) {
    if (!e.message.startsWith("SELF: ")) { adminError(out, e); return null; }
    if (!window.confirm(`Careful: ${e.message.slice(6)}.\n\nDo it anyway?`)) { out.textContent = "Not saved."; return null; }
    try { return await go({ confirm_self: true }); } catch (e2) { adminError(out, e2); return null; }
  }
}

const secTable = (head, rows, empty) => rows.length
  ? el("table", { class: "ports" }, el("thead", {}, el("tr", {}, ...head.map((t) => el("th", {}, t)))), el("tbody", {}, ...rows))
  : el("p", { class: "muted empty" }, empty);
const secList = (items, none) => (items.length ? items.map((ip, i) => el("code", { class: i ? "ml8" : "" }, ip)) : [el("span", { class: "muted" }, none)]);
const secRow = (label, ...value) => el("div", { class: "card-row" }, el("span", { class: "muted" }, label), el("span", {}, ...value));
const secWhen = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });

function networkCard(d) {
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Network access"),
    el("span", { class: "muted" }, "Networks are set in config.yaml (edit there, then restart): a web form must not be able to lock everybody out.")),
  secRow("Your current address", el("code", { class: "accent" }, d.your_ip || "unknown")),
  secRow("Allowed clients (everybody)", ...secList(d.allowed_clients, "nobody — the list is empty")),
  secRow("Administrators only from", ...secList(d.admin_allowed_ips, "anywhere allowed above")),
  secRow("One-time passwords", d.otp));
}

function lockoutCard(d) {
  const msg = el("p", { class: "muted", role: "status" });
  const l = d.lockout;
  const failures = el("input", { type: "number", min: "1", max: "100", value: l.failures, "aria-label": "Failed logins before lockout" });
  const minutes = el("input", { type: "number", min: "1", max: "1440", value: l.minutes, "aria-label": "Lockout in minutes" });
  const save = async (body) => {
    const r = await securitySend("/api/security/lockout", body, msg);
    if (r) { markSaved(form); msg.textContent = `Saved: ${r.failures} failures, ${r.minutes} min.`; failures.value = r.failures; minutes.value = r.minutes; }
  };
  const form = watchEdits(el("div", { class: "admin-form" }, el("label", {}, "Failed logins", failures), el("label", {}, "Minutes locked", minutes),
    el("button", { class: "btn primary", type: "button", onclick: () => save({ failures: Number(failures.value), minutes: Number(minutes.value) }) }, "Save"),
    l.changed ? el("button", { class: "btn light", type: "button", onclick: () => save({ failures: null, minutes: null }) }, "Back to the default") : null));
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Login lockout"),
    el("span", { class: "muted" }, `After this many wrong passwords from one address or for one user, logins are refused for a while. The default is ${l.config_failures} / ${l.config_minutes} min${l.changed ? "; changed here" : ""}.`)),
  form,
  msg);
}

function failuresCard(d) {
  const msg = el("p", { class: "muted", role: "status" });
  const unlock = async (l) => {
    if (await securitySend("/api/security/unlock", { key: l.key }, msg)) await render();
  };
  const locked = d.locked.map((l) => el("tr", {},
    el("td", {}, l.kind), el("td", {}, el("code", {}, l.name)), el("td", { class: "num" }, String(l.failures)),
    el("td", {}, secWhen(l.until)),
    el("td", { class: "choices" }, el("button", { class: "btn light", type: "button", onclick: () => unlock(l) }, "Unlock"))));
  const recent = d.failures.map((f) => el("tr", {},
    el("td", {}, secWhen(f.at)), el("td", {}, el("code", {}, f.username)), el("td", {}, el("code", {}, f.ip)),
    el("td", { class: f.reason.startsWith("refused") || f.reason.endsWith("locked out") ? "failed" : "" }, f.reason)));
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Failed logins"),
    el("span", { class: "muted" }, "Locked now, and the latest failed or refused logins since the last restart (also in the journal; all of them are in the system log).")),
  secTable(["Locked", "Name or address", "Failures", "Until", ""], locked, "Nothing is locked."),
  secTable(["When", "User name typed", "Address", "What happened"], recent, "No failed logins since the last restart."), msg);
}

function ipRulesCard(d, users) {
  const msg = el("p", { class: "muted", role: "status" });
  const source = el("select", { "aria-label": "Type of user" }, ...Object.entries(SEC_SOURCE).map(([k, v]) => el("option", { value: k }, v)));
  const names = el("datalist", { id: "sec-users" });
  const name = el("input", { type: "text", maxlength: "128", list: "sec-users", placeholder: "user name", "aria-label": "User" });
  const cidrs = el("input", { type: "text", maxlength: "1000", placeholder: "e.g. 192.0.2.10, 198.51.100.0/24", size: "40", "aria-label": "Networks" });
  const fill = () => names.replaceChildren(...users.filter((u) => u.source === source.value).map((u) => el("option", { value: u.username })));
  source.addEventListener("change", fill);
  fill();
  const set = async (src, user, list) => {
    const r = await securitySend(`/api/security/ip-rules/${encodeURIComponent(src)}/${encodeURIComponent(user)}`, { cidrs: list }, msg);
    if (r) { markSaved(form); await render(); }        // own session may be gone: render() then shows the login
  };
  const edit = (r) => { source.value = r.source; fill(); name.value = r.username; cidrs.value = r.cidrs.join(", "); cidrs.focus(); };
  const rows = d.rules.map((r) => el("tr", {},
    el("td", {}, el("b", {}, r.username), r.known ? null : el("span", { class: "muted" }, " (no entry yet)")),
    el("td", {}, SEC_SOURCE[r.source] || r.source), el("td", {}, ...secList(r.cidrs, "")),
    el("td", { class: "choices" }, el("button", { class: "btn light", type: "button", onclick: () => edit(r) }, "Edit"),
      el("button", { class: "btn light", type: "button", onclick: () => window.confirm(`${r.username} may then log in from every allowed client again. Remove the limit?`) && set(r.source, r.username, []) }, "Remove"))));
  const form = watchEdits(el("div", { class: "admin-form" }, el("label", {}, "Type", source), el("label", {}, "User", name, names), el("label", {}, "Networks", cidrs),
    el("button", { class: "btn primary", type: "button", onclick: () => {
      if (!name.value.trim()) { msg.textContent = "Which user?"; return; }
      set(source.value, name.value.trim(), cidrs.value.split(/[\s,]+/).filter(Boolean));
    } }, "Save")));
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Login networks per user"),
    el("span", { class: "muted" }, "A user with a list here may log in only from those addresses or networks; logins from anywhere else are refused (and count as failed). Saving ends their sessions from other addresses. No list: only the allowed clients above apply.")),
  secTable(["User", "Type", "May log in from", ""], rows, "No user is limited to networks yet."),
  form,
  el("p", { class: "muted" }, "Your current address: ", el("code", {}, d.your_ip || "unknown")), msg);
}

function sessionsCard(d) {
  const msg = el("p", { class: "muted", role: "status" });
  const end = async (s) => {
    if (!window.confirm(`End the session of ${s.username} (${s.ip || "address unknown"})? They have to log in again.`)) return;
    if (await securitySend(`/api/security/sessions/${s.id}/end`, {}, msg)) await render();
  };
  const rows = d.sessions.map((s) => el("tr", {},
    el("td", {}, el("b", {}, s.username), s.me ? el("span", { class: "muted" }, " (this one)") : null),
    el("td", {}, SEC_SOURCE[s.source] || s.source), el("td", {}, s.ip ? el("code", {}, s.ip) : el("span", { class: "muted" }, "unknown")),
    el("td", {}, secWhen(s.created)), el("td", {}, age(s.last_seen)),
    el("td", { class: "choices" }, s.me ? null : el("button", { class: "btn light", type: "button", onclick: () => end(s) }, "End"))));
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Open sessions"),
    el("span", { class: "muted" }, `${d.sessions.length} logged in (sessions without activity end by themselves).`)),
  secTable(["User", "Type", "Address", "Since", "Last active", ""], rows, "Nobody is logged in."), msg);
}

function syslogCard(d) {
  const msg = el("p", { class: "muted", role: "status" });
  const s = d.syslog || {};
  const host = el("input", { type: "text", maxlength: "253", value: s.host || "", placeholder: "host name or address, empty = off", size: "32", "aria-label": "Syslog server" });
  const port = el("input", { type: "number", min: "1", max: "65535", value: s.port || 514, "aria-label": "Port" });
  const proto = el("select", { "aria-label": "Transport" }, el("option", { value: "udp" }, "UDP"), el("option", { value: "tcp" }, "TCP"), el("option", { value: "tls" }, "TLS (certificate checked)"));
  proto.value = s.proto || "udp";
  proto.addEventListener("change", () => { if (["514", "6514"].includes(port.value)) port.value = proto.value === "tls" ? "6514" : "514"; });
  const body = () => ({ host: host.value.trim(), port: Number(port.value), proto: proto.value });
  const save = async () => { if (await securitySend("/api/security/syslog", body(), msg)) { markSaved(form); msg.textContent = host.value.trim() ? "Saved." : "Saved: export is off."; } };
  const test = async () => {
    msg.textContent = "Sending …";
    const r = await securitySend("/api/security/syslog/test", body(), msg);
    if (r) msg.textContent = r.confirmed ? "Test message delivered." : "Test message sent. UDP cannot tell whether it arrived: look at the server.";
  };
  const form = watchEdits(el("div", { class: "admin-form" }, el("label", {}, "Server", host), el("label", {}, "Port", port), el("label", {}, "Transport", proto),
    el("button", { class: "btn primary", type: "button", onclick: save }, "Save"),
    el("button", { class: "btn light", type: "button", onclick: test }, "Send test message")));
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Syslog export"),
    el("span", { class: "muted" }, "Sends the journal (sign-ins, failed sign-ins, changes) and the app's warnings and errors. UDP and TCP are not encrypted.")),
  s.error ? el("p", { class: "failed" }, `⚠ ${s.error}`) : s.sent_at ? el("p", { class: "muted" }, `Last sent ${secWhen(s.sent_at)}.`) : null,
  form,
  msg);
}

function backupCard(d) {
  const b = d.backup;
  if (b.error) return el("div", { class: "card" }, el("h2", {}, "Backups"), el("p", { class: "failed" }, `⚠ ${b.error}`));
  const last = b.last;
  const result = !last ? el("span", { class: "muted" }, "none yet")
    : el("span", { class: last.ok ? "" : "failed" }, `${secWhen(last.at)} — ${last.ok ? "OK" : "FAILED"}`,
      last.file ? el("span", { class: "muted" }, ` · ${last.file} · ${(last.size / 1e6).toFixed(1)} MB, opened and checked`) : null);
  const dests = last && last.destinations.length
    ? secTable(["Destination", "Last result"], last.destinations.map((x) => el("tr", {}, el("td", {}, x.name),
      el("td", { class: x.ok ? "" : "failed" }, x.ok ? "copied" : `⚠ ${x.error || "failed"}`))), "")
    : null;
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Backups"),
    el("span", { class: "muted" }, "Encrypted with the operator's password: without it no backup can be opened. Every backup is opened and checked before it is copied.")),
  secRow("Schedule", b.schedule === "off" ? el("span", { class: "muted" }, "off") : el("code", {}, b.schedule), b.schedule === "off" ? null : ` · keeps ${b.keep}`),
  secRow("Destinations", ...secList(b.destinations, "none")),
  secRow("Password file", b.password === "set" ? "set" : el("span", { class: "failed" }, `⚠ ${b.password}`)),
  secRow("Last scheduled backup", result), last && last.error ? el("p", { class: "failed" }, `⚠ ${last.error}`) : null, dests,
  el("p", { class: "muted" }, "On the server: set up with ", el("code", {}, "sudo ./install.sh --setup backup"), ", restore with ",
    el("code", {}, "sudo ./install.sh --restore FILE"), ". Every update makes a backup first."),
  ...backupFiles());
}

// Backup now, the backups on this server for download, and a backup sent to the server for a restore
function backupFiles() {
  const msg = el("p", { class: "muted trace-note", role: "status" }), list = el("div", {});
  const own = el("input", { type: "password", autocomplete: "current-password" });
  const theirs = el("input", { type: "password", autocomplete: "off" });
  const file = el("input", { type: "file", accept: ".enc" });
  const refused = async (r) => (await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`;
  const download = async (name) => {
    msg.textContent = "";
    const r = await fetch(`/api/backup/files/${encodeURIComponent(name)}`, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ own_password: own.value }) });
    seenChanges = null;                                  // journaled: the page must not redraw over what is shown
    if (!r.ok) { msg.textContent = await refused(r); return; }
    const url = URL.createObjectURL(await r.blob()), a = el("a", { href: url, download: name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  };
  const upload = async () => {
    const chosen = file.files[0];
    if (!chosen) { msg.textContent = "Choose a backup file first."; return; }
    msg.textContent = "Checking the backup …";
    const r = await fetch(`/api/backup/upload?name=${encodeURIComponent(chosen.name)}`, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/octet-stream" },
      body: new Blob([JSON.stringify({ own_password: own.value, backup_password: theirs.value }), "\n", chosen]) });
    seenChanges = null;
    if (!r.ok) { msg.textContent = await refused(r); return; }
    theirs.value = "";
    msg.textContent = "The backup opens and is complete.";
    await load();
  };
  const remove = async () => {
    const r = await fetch("/api/backup/upload", { method: "DELETE", credentials: "same-origin" });
    seenChanges = null;
    msg.textContent = r.ok ? "" : await refused(r);
    await load();
  };
  // under systemd the backup service deletes: wait until the files are gone
  const deleted = async (r) => {
    seenChanges = null;
    if (!r.ok) { msg.textContent = await refused(r); return; }
    const { names } = await r.json();
    msg.textContent = "Deleting …";
    for (let i = 0; i < 20; i++) {
      const d = await api("/api/backup/files");
      if (!d.files.some((f) => f.deletable && names.includes(f.name))) { msg.textContent = "Deleted."; await load(); return; }
      await new Promise((done) => setTimeout(done, 1000));
    }
    msg.textContent = "Not deleted yet: see the log of the backup service.";
    await load();
  };
  const removeFile = async (name) => {
    if (!window.confirm(`Delete the backup ${name} from this server?`)) return;
    await deleted(await fetch(`/api/backup/files/${encodeURIComponent(name)}`, { method: "DELETE", credentials: "same-origin" }));
  };
  const removeAll = async () => {
    if (!window.confirm("Delete all backups on this server except the newest one?")) return;
    await deleted(await fetch("/api/backup/delete-all", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ own_password: own.value }) }));
  };
  const waiting = el("div", {});
  const load = () => api("/api/backup/files").then((d) => {
    waiting.replaceChildren(...d.uploaded.map((u) => el("div", { class: "card-row" },
      el("span", {}, "Uploaded. To restore it, run on the server:"), " ", el("code", { translate: "no" }, u.command), " ",
      el("button", { class: "btn light", type: "button", onclick: remove }, "Delete upload"))));
    list.replaceChildren(secTable(["Backup on this server", "Size", ""], d.files.slice(0, 20).map((f) => el("tr", {},
      el("td", { translate: "no" }, f.name), el("td", {}, `${(f.size / 1e6).toFixed(1)} MB`),
      el("td", {}, el("button", { class: "btn light", type: "button", onclick: () => download(f.name) }, "Download"), " ",
        f.deletable ? el("button", { class: "btn light", type: "button", onclick: () => removeFile(f.name) }, "Delete") : null))), "No backup on this server yet."),
      ...(d.files.filter((f) => f.deletable).length > 1
        ? [el("div", { class: "card-row" }, el("button", { class: "btn light", type: "button", onclick: removeAll }, "Delete all but the newest"))] : []));
  }).catch((e) => { list.replaceChildren(el("p", { class: "muted" }, e.message)); });
  load();
  return [el("div", { class: "card-row" }, el("button", { class: "btn light", type: "button", onclick: () => backupNow(msg).then(load) }, "Backup now")),
    el("div", { class: "admin-form" }, el("label", {}, "Your own password (for download, upload and Delete all)", own)),
    list,
    el("div", { class: "admin-form" }, el("label", {}, "Restore: backup file", file), el("label", {}, "Its backup password (empty = the current one)", theirs),
      el("button", { class: "btn light", type: "button", onclick: upload }, "Upload and check")),
    msg, waiting];
}

// what a user who is not an administrator may open; the server applies sites and VLAN lists to it
function featuresCard(users) {
  const body = el("div", { class: "muted" }, "…");
  const draw = (data) => {
    const others = users.filter((u) => u.role !== "admin" && !u.from_config);
    const box = (u, name, label) => {
      const key = `${u.source}:${u.username}`, mine = data.users[key] || data.users[key.toLowerCase()] || [];
      const input = el("input", { type: "checkbox", onchange: async () => {
        const next = data.names.filter((n) => (n === name ? input.checked : mine.includes(n)));
        try { draw(await api(`/api/security/features/${u.source}/${encodeURIComponent(u.username)}`, { method: "POST", body: JSON.stringify({ features: next }) })); }
        catch (e) { window.alert(e.message); draw(data); }
      } });
      input.checked = mine.includes(name);
      return el("label", { class: "check" }, input, ` ${label}`);
    };
    body.className = "";
    body.replaceChildren(others.length ? el("table", { class: "ports" }, el("tbody", {}, ...others.map((u) => el("tr", {},
      el("td", { class: "num", translate: "no" }, u.username), el("td", {}, box(u, "vendors", "Vendors")), el("td", {}, box(u, "inventory", "Inventory"))))))
      : el("p", { class: "muted empty" }, "No users besides administrators."));
  };
  api("/api/security/features").then(draw).catch((e) => { body.textContent = e.message; });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Features for users"),
    el("span", { class: "muted" }, "Off unless ticked. Limited to the user's sites and VLANs.")), body);
}

function renderSecurity(d) {
  $("#sites").replaceChildren(
    el("div", { class: "toolbar" }, el("h1", {}, "Security"), el("a", { class: "nlink", href: "#/" }, "← Sites"),
      el("a", { class: "nlink", href: "#/journal" }, "Journal")),
    el("div", { class: "security" },
      networkCard(d), lockoutCard(d), failuresCard(d), sessionsCard(d), syslogCard(d), backupCard(d)));
}
