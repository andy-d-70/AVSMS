"use strict";
// Settings page: what used to be in config.yaml (administrators). Uses el(), api(), adminError() of
// app.js and watchEdits() of unsaved.js. No innerHTML. Secrets never arrive here: the server sends a
// placeholder ("keep") that is sent back unchanged.

const csv = (list) => (list || []).join(", ");
const uncsv = (text) => text.split(/[,;\n]+/).map((s) => s.trim()).filter(Boolean);
const lines = (list) => (list || []).join("\n");
const unlines = (text) => text.split("\n").map((s) => s.trim()).filter(Boolean);     // LDAP names contain commas

// one input for one setting; value() gives what to send, undefined = leave it at the default
function setField(spec, current, keep) {
  const { key, label, type = "text", choices, placeholder = "", hint, tip } = spec;
  let input, value;
  if (type === "check") {
    input = el("input", { type: "checkbox" });
    input.checked = current ?? spec.fallback ?? false;
    value = () => input.checked;
    return { key, input, value, row: el("label", { class: "check" }, input, ` ${label}`) };
  }
  if (type === "choice") {
    input = el("select", {}, el("option", { value: "" }, "Default"), ...choices.map(([v, text]) => el("option", { value: v }, text)));
    input.value = current === undefined || current === false ? (current === false ? "off" : "") : String(current);
    value = () => input.value || undefined;
  } else if (type === "lines") {
    input = el("textarea", { rows: "3", placeholder });
    input.value = lines(current);
    value = () => unlines(input.value);
  } else if (type === "secret") {
    const kept = current === keep;
    input = el("input", { type: "password", autocomplete: "new-password", maxlength: "500", placeholder: kept ? "stored (empty = keep)" : "" });
    value = () => input.value || (kept ? keep : undefined);
  } else {
    input = el("input", { type: type === "number" ? "number" : "text", step: "any", placeholder, maxlength: "1000", autocomplete: "off", spellcheck: "false" });
    input.value = type === "list" ? csv(current) : current ?? "";
    value = () => (type === "list" ? uncsv(input.value) : input.value.trim() === "" ? undefined : type === "number" ? Number(input.value) : input.value.trim());
  }
  return { key, input, value, row: el("label", {}, tip ? el("span", {}, label, tipMark(tip)) : label, input, hint ? el("small", { class: "muted" }, hint) : null) };
}

// "ⓘ" behind a label: the explanation as a tooltip, and by click or tap (no hover on a phone) as a small bubble that floats
// over what is below it, so that nothing around it moves
function tipMark(text) {
  const note = el("small", { class: "tip-note", hidden: "" }, text);
  const mark = el("span", { class: "tip", tabindex: "0", role: "button", title: text, "aria-label": "Explanation",
    onclick: (e) => { e.preventDefault(); note.hidden = !note.hidden; },
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); note.hidden = !note.hidden; } else if (e.key === "Escape") note.hidden = true; } }, " ⓘ");
  return el("span", { class: "tip-wrap" }, mark, note);
}
const setValues = (fields) => Object.fromEntries(fields.map((f) => [f.key, f.value()]).filter(([, v]) => v !== undefined));

async function setSend(section, values, msg, own_password = "") {
  const post = (confirm_self) => api(`/api/settings/${section}`, { method: "POST", body: JSON.stringify({ values, confirm_self, own_password }) });
  msg.textContent = "…";
  try {
    try { await post(false); } catch (e) {
      if (!e.message.startsWith("SELF: ")) throw e;
      if (!window.confirm(`Careful: ${e.message.slice(6)}.\n\nDo it anyway?`)) { msg.textContent = "Not saved."; return false; }
      await post(true);
    }
  } catch (e) { adminError(msg, e); return false; }
  msg.textContent = "Saved.";
  return true;
}

const setCard = (title, about, ...body) => el("div", { class: "card" },
  el("div", { class: "card-head" }, el("h2", {}, title), el("span", { class: "muted" }, about)), ...body);

// a card with plain fields; 'build' turns what the server has into {specs, current}
function plainCard(title, about, section, specs, current, keep, wrap = (v) => v) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const fields = specs.map((s) => setField(s, current[s.key], keep));
  const password = null;      // no password prompt for administrators (see ASK_AGAIN on the server)
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, ...fields.map((f) => f.row),
    el("button", { class: "btn primary", type: "submit" }, "Save"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!(await setSend(section, wrap(setValues(fields)), msg, password?.value))) return;
    if (password) password.value = "";
    markSaved(form);
    for (const f of fields) if (f.input.type === "password" && f.input.value) { f.input.value = ""; f.input.placeholder = "stored (empty = keep)"; f.value = () => keep; }
  });
  const card = setCard(title, about, form, msg);
  card.dataset.section = section;
  return card;
}

const SNMP_FIELDS = [
  { key: "version", label: "SNMP version", type: "choice", choices: [["2c", "2c"], ["3", "3"]] },
  { key: "community", label: "Community (v2c)", type: "secret" },
  { key: "user", label: "User (v3)" },
  { key: "auth_protocol", label: "Authentication (v3)", type: "choice", choices: ["none", "MD5", "SHA", "SHA224", "SHA256", "SHA384", "SHA512"].map((v) => [v, v]) },
  { key: "auth_key", label: "Authentication key", type: "secret" },
  { key: "priv_protocol", label: "Encryption (v3)", type: "choice", choices: ["none", "DES", "AES", "AES192", "AES256", "AES192C", "AES256C"].map((v) => [v, v]) },
  { key: "priv_key", label: "Encryption key", type: "secret" },
  { key: "port", label: "UDP port", type: "number", placeholder: "161" },
  { key: "timeout", label: "Timeout (seconds)", type: "number", placeholder: "2" },
  { key: "retries", label: "Retries", type: "number", placeholder: "1" },
];

// --- sites and switches ------------------------------------------------------------
function switchEditor(sw, router, added, keep, remove) {
  const input = (label, value, extra = {}) => {
    const field = el("input", { type: "text", maxlength: "253", autocomplete: "off", spellcheck: "false", ...extra });
    field.value = value ?? "";
    return { field, row: el("label", {}, label, field) };
  };
  const name = input("Name", sw.name), host = input("IP address or host name", sw.host, { required: "" });
  const model = input("Model (empty = detected)", sw.model);
  const fiber = input("SFP ports (empty = detected)", Array.isArray(sw.fiber_ports) ? sw.fiber_ports.join(",") : sw.fiber_ports, { placeholder: "25-28" });
  const own = el("input", { type: "checkbox" });
  own.checked = !!sw.snmp;
  const fields = SNMP_FIELDS.map((s) => setField(s, sw.snmp?.[s.key], keep));
  const creds = el("div", { class: "admin-form" }, ...fields.map((f) => f.row));
  creds.hidden = !own.checked;
  own.addEventListener("change", () => { creds.hidden = !own.checked; });
  const box = el("div", { class: "set-switch" },
    el("div", { class: "admin-form" }, name.row, host.row, router ? null : model.row, router ? null : fiber.row,
      el("label", { class: "check" }, own, " Own SNMP settings"),
      el("button", { class: "btn light", type: "button", onclick: () => remove(box) }, router ? "Delete router" : "Delete switch")),
    creds);
  box.router = router;
  box.value = () => {
    const out = { id: sw.id, name: name.field.value.trim(), host: host.field.value.trim() };
    if (!router) { out.model = model.field.value.trim(); out.fiber_ports = fiber.field.value.trim(); }
    if (own.checked) out.snmp = setValues(fields);
    return out;
  };
  return box;
}

function sitesCard(values, keep, redraw) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const form = watchEdits(el("form", {}));
  const sites = el("div", {});
  const siteEditor = (site, open) => {
    const name = el("input", { type: "text", maxlength: "64", required: "", autocomplete: "off" });
    name.value = site.name ?? "";
    const about = el("input", { type: "text", maxlength: "200", autocomplete: "off" });
    about.value = site.description ?? "";
    const list = el("div", {});
    const remove = (child) => { if (window.confirm("Delete this switch and what is stored about it?")) { child.remove(); markUnsaved(form); } };
    const add = (sw, router) => list.append(switchEditor(sw, router, false, keep, remove));
    (site.switches || []).forEach((sw) => add(sw, false));
    (site.routers || []).forEach((sw) => add(sw, true));
    const title = el("b", { translate: "no" }, site.name ?? "");
    name.addEventListener("input", () => { title.textContent = name.value; });
    const box = el("details", { class: "set-site" }, el("summary", {}, title, " ", el("span", { class: "muted" }, `${list.children.length} switches`)),
      el("div", { class: "admin-form" }, el("label", {}, "Site name", name), el("label", {}, "Description", about),
        el("button", { class: "btn light", type: "button", onclick: () => add({}, false) }, "+ Switch"),
        el("button", { class: "btn light", type: "button", onclick: () => add({}, true) }, "+ Router"),
        el("button", { class: "btn light", type: "button", onclick: () => { if (window.confirm("Delete this site with all its switches?")) { box.remove(); markUnsaved(form); } } }, "Delete site")),
      list);
    box.open = open;
    box.value = () => ({ id: site.id, name: name.value.trim(), description: about.value.trim(),
      switches: [...list.children].filter((c) => !c.router).map((c) => c.value()),
      routers: [...list.children].filter((c) => c.router).map((c) => c.value()) });
    return box;
  };
  (values.sites || []).forEach((s) => sites.append(siteEditor(s, false)));
  form.append(sites, el("div", { class: "admin-form" },
    el("button", { class: "btn light", type: "button", onclick: () => { sites.append(siteEditor({}, true)); markUnsaved(form); } }, "+ Site"),
    el("button", { class: "btn primary", type: "submit" }, "Save sites and switches")));
  form.noValidate = true;               // a closed site cannot show the browser's own hint; the server checks
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!(await setSend("sites", { sites: [...sites.children].map((c) => c.value()) }, msg))) return;
    markSaved(form);
    redraw();
  });
  return setCard("Sites and switches", "Added here or found by discovery. Saving polls new switches at once.", form, msg);
}

// --- the page ----------------------------------------------------------------------
function serverSettingsCards(data) {
  if (!data || !data.managed) return [];
  const keep = data.keep, v = data.values, login = v.auth || {};
  const redraw = async () => {
    const fresh = await api("/api/settings");
    const old = document.getElementById("set-sites");
    const card = sitesCard(fresh.values, keep, redraw);
    card.id = "set-sites";
    card.querySelector(".trace-note").textContent = "Saved.";
    old.replaceWith(card);
  };
  const sites = sitesCard(v, keep, redraw);
  sites.id = "set-sites";
  const cards = [
    plainCard("General and polling", "How often switches are read and what the app is called.", "general", [
      { key: "title", label: "Title" },
      { key: "poll_interval_minutes", label: "Poll every (minutes)", type: "number", placeholder: "15" },
      { key: "refresh_on_view_seconds", label: "Read again on opening, if older than (seconds)", type: "number", placeholder: "60" },
      { key: "live_min_seconds", label: "Live view: shortest interval (seconds)", type: "number", placeholder: "10" },
      { key: "max_parallel_polls", label: "Switches read at the same time", type: "number", placeholder: "8" },
      { key: "client_search_days", label: "Keep seen devices (days, 0 = off)", type: "number", placeholder: "7" },
      { key: "color_editors", label: "Users who may import VLAN colours", type: "list" },
    ], v, keep),
    setCard("SNMP defaults", "Every switch without settings of its own uses these.", el("p", { class: "muted" }, "They are set under Admin > Baseline > SNMP, as the default profile.", " ", el("a", { class: "nlink", href: "#/baseline/snmp" }, "Open"))),
    sites,
    plainCard("Discovery", "Who may look up LLDP neighbours, and where they may be. Both empty = off.", "discovery", [
      { key: "users", label: "Users", type: "list" },
      { key: "networks", label: "Networks", type: "list", placeholder: "192.0.2.0/24" },
    ], v.discovery || {}, keep),
    plainCard("Login and one-time passwords", "Lockout is set on the Security page.", "login", [
      { key: "otp", label: "One-time password", type: "choice", choices: [["required", "required"], ["optional", "optional"], ["off", "off"]] },
      { key: "otp_grace_logins", label: "Logins without one before it must be set up", type: "number", placeholder: "5" },
      { key: "otp_issuer", label: "Name the authenticator app shows" },
      { key: "session_hours", label: "Longest session (hours)", type: "number", placeholder: "12" },
      { key: "idle_minutes", label: "Log out when idle (minutes, 0 = never)", type: "number", placeholder: "30" },
      { key: "idle_exempt", label: "Users who stay logged in", type: "list" },
      { key: "password_min", label: "Shortest new password (12 or more)", type: "number", placeholder: "14" },
      { key: "password_days", label: "Change passwords after (days, 0 = never)", type: "number", placeholder: "0" },
    ], login, keep),
    plainCard("Directory (LDAP / Active Directory)", "Empty the server address to switch it off.", "ldap", [
      { key: "url", label: "Server", placeholder: "ldaps://dc1.example.org" },
      { key: "start_tls", label: "StartTLS (for ldap://)", type: "check" },
      { key: "ca_file", label: "CA certificate file on the server" },
      { key: "bind_dn", label: "Service account (DN)" },
      { key: "bind_password", label: "Service account password", type: "secret" },
      { key: "user_base", label: "Search users below" },
      { key: "user_filter", label: "User filter" },
      { key: "user_template", label: "Or: direct bind as", placeholder: "{username}@example.org" },
      { key: "required_group", label: "Only members of this group (DN)" },
    ], login.ldap || {}, keep, (values) => (values.url ? { ...values, enabled: login.ldap?.enabled ?? true } : {})),
    plainCard("Single sign-on (OpenID Connect)", "Empty the issuer to switch it off.", "sso", [
      { key: "issuer", label: "Issuer", placeholder: "https://login.microsoftonline.com/TENANT-ID/v2.0", tip: "The sign-in address of your identity provider. For Microsoft Entra ID: https://login.microsoftonline.com/<directory (tenant) ID>/v2.0. The ID is on the Overview page of the app registration." },
      { key: "client_id", label: "Application (client) ID", tip: "Identifies this app at the provider. In Entra ID it is the Application (client) ID on the Overview page of the app registration." },
      { key: "client_secret", label: "Client secret", type: "secret", tip: "Created under Certificates & secrets in the app registration. Copy the Value (not the Secret ID) at once, it is shown only once. It expires: note the date." },
      { key: "redirect_uri", label: "Redirect address", placeholder: `${location.origin}/api/sso/callback`, tip: "Must match exactly the Redirect URI registered at the provider (type: Web). The default is the address of this server plus /api/sso/callback." },
      { key: "button", label: "Button text", tip: "The text on the sign-in button of the login page, for example: Sign in with Microsoft." },
      { key: "username_claim", label: "User name claim", placeholder: "preferred_username", tip: "Which field of the sign-in token is used as the user name. In Entra ID: preferred_username (the sign-in name) or email." },
      { key: "groups_claim", label: "Groups claim", placeholder: "groups", tip: "The field that lists the groups of a user. Entra ID sends group object IDs (not names), and only if the groups claim is added under Token configuration in the app registration." },
      { key: "scopes", label: "Scopes", placeholder: "openid profile", tip: "What this app asks the provider for. openid profile is enough; add email if you use the email as user name." },
      { key: "allowed_groups", label: "Allowed groups (one per line, empty = all)", type: "lines", tip: "Only members of these groups may sign in. One group ID per line, as the token lists them. Empty: everybody who may use the app at the provider." },
      { key: "admin_groups", label: "Administrator groups (one per line)", type: "lines", tip: "Members of these groups become administrators here. One group ID per line. Keep this list short." },
    ], login.oidc || {}, keep, (values) => (values.issuer ? { ...values, enabled: login.oidc?.enabled ?? true } : {})),
  ];
  // the portable app has no directory, single sign-on or login rules of its own
  return me.portable ? cards.filter((c) => !["login", "ldap", "sso"].includes(c.dataset.section)) : cards;
}

// --- backups: when and where (the password and the keys stay on the server) ----------------
// one backup to the saved destinations; the result in a popup
async function backupNow(msg) {
  try {
    const { asked } = await api("/api/backup/now", { method: "POST", body: "{}" });
    msg.textContent = "Making the backup …";
    for (let n = 0; n < 150; n++) {
      await new Promise((done) => setTimeout(done, 2000));
      const { pending, last } = await api("/api/backup/now");
      if (pending || !last || last.at < asked - 1) continue;
      msg.textContent = "";
      const failed = last.destinations.filter((d) => !d.ok).map((d) => `${d.name}: ${d.error || "failed"}`);
      window.alert(last.ok ? `Backup OK: ${last.file}` : ["Backup NOT OK", last.error, ...failed].filter(Boolean).join("\n"));
      return;
    }
    msg.textContent = "No result yet: see Admin > Security.";
  } catch (err) { adminError(msg, err); }
}

const DAYS = [["Mon", "Monday"], ["Tue", "Tuesday"], ["Wed", "Wednesday"], ["Thu", "Thursday"], ["Fri", "Friday"], ["Sat", "Saturday"], ["Sun", "Sunday"]];
const DESTINATIONS = { local: ["Folder on this server", ["path"]], nfs: ["NFS share (mounted)", ["path"]],
  scp: ["SSH server (scp)", ["host", "user", "port", "path"]], smb: ["SMB share", ["share", "path"]] };
const FIELD_NAMES = { path: "Folder", host: "Server", user: "User", port: "Port", share: "Share (//server/name)" };

function backupSettingsCard(values) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const b = values.backup || {};
  const written = String(b.schedule || "off");
  const daily = /^\*-\*-\* (\d\d:\d\d):00$/.exec(written), weekly = /^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \*-\*-\* (\d\d:\d\d):00$/.exec(written);
  const mode = el("select", {}, el("option", { value: "off" }, "Off"), el("option", { value: "daily" }, "Every day"),
    el("option", { value: "weekly" }, "Every week"), el("option", { value: "other" }, "Other (systemd calendar time)"));
  mode.value = written === "off" ? "off" : daily ? "daily" : weekly ? "weekly" : "other";
  const time = el("input", { type: "time", value: (daily && daily[1]) || (weekly && weekly[2]) || "02:00" });
  const day = el("select", {}, ...DAYS.map(([v, t]) => el("option", { value: v }, t)));
  if (weekly) day.value = weekly[1];
  const other = el("input", { type: "text", value: mode.value === "other" ? written : "", maxlength: "100", autocomplete: "off" });
  const keep = el("input", { type: "number", min: "1", max: "365", value: String(b.keep || 7) });
  const timeRow = el("label", {}, "Time", time), dayRow = el("label", {}, "Day", day), otherRow = el("label", {}, "When", other);
  const toggle = () => { timeRow.hidden = !["daily", "weekly"].includes(mode.value); dayRow.hidden = mode.value !== "weekly"; otherRow.hidden = mode.value !== "other"; };
  mode.addEventListener("change", toggle);
  toggle();
  const list = el("div", {});
  const entries = [];
  const add = (d) => {
    const type = el("select", {}, ...Object.entries(DESTINATIONS).map(([v, [t]]) => el("option", { value: v }, t)));
    type.value = d.type || "local";
    const inputs = Object.fromEntries(Object.entries(FIELD_NAMES).map(([key, label]) => {
      const input = el("input", { type: key === "port" ? "number" : "text", value: d[key] === undefined ? "" : String(d[key]), maxlength: "300", autocomplete: "off", spellcheck: "false" });
      return [key, { input, row: el("label", {}, label, input) }];
    }));
    const entry = { d, type, inputs };
    const row = el("div", { class: "admin-form" }, el("label", {}, "Destination", type), ...Object.values(inputs).map((i) => i.row),
      el("button", { class: "btn light", type: "button", onclick: () => { entries.splice(entries.indexOf(entry), 1); row.remove(); markUnsaved(form); } }, "Remove"));
    const shape = () => Object.entries(inputs).forEach(([key, i]) => { i.row.hidden = !DESTINATIONS[type.value][1].includes(key); });
    // a folder on this server: the folder install.sh made is filled in
    const folder = () => { if (type.value === "local" && !inputs.path.input.value) api("/api/backup/now").then((r) => { inputs.path.input.value ||= r.folder; }).catch(() => {}); };
    type.addEventListener("change", () => { shape(); folder(); });
    shape();
    if (!d.type) folder();
    entries.push(entry);
    list.append(row);
  };
  const password = el("input", { type: "password", autocomplete: "current-password" });
  const code = el("input", { type: "text", inputmode: "numeric", maxlength: "64", autocomplete: "one-time-code" });
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, el("label", {}, "How often", mode), dayRow, timeRow, otherRow,
    el("label", {}, "Backups to keep per destination", keep)), list,
    el("div", { class: "admin-form" }, el("button", { class: "btn light", type: "button", onclick: () => { add({}); markUnsaved(form); } }, "Add a destination"),
      el("button", { class: "btn primary", type: "submit" }, "Save"),
      el("button", { class: "btn light", type: "button", onclick: () => backupNow(msg) }, "Backup now"))));
  (b.destinations || []).forEach(add);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const schedule = mode.value === "off" ? "off" : mode.value === "daily" ? `*-*-* ${time.value}:00`
      : mode.value === "weekly" ? `${day.value} *-*-* ${time.value}:00` : other.value.trim();
    const destinations = entries.map(({ d, type, inputs }) => {
      const out = d.type === type.value ? { ...d } : {};      // keys and credential files stay as they were
      out.type = type.value;
      for (const [key, i] of Object.entries(inputs)) {
        delete out[key];
        const v = i.input.value.trim();
        if (v && DESTINATIONS[type.value][1].includes(key)) out[key] = key === "port" ? Number(v) : v;
      }
      return out;
    });
    try {
      await api("/api/settings/backup", { method: "POST", body: JSON.stringify({ values: { schedule, keep: Number(keep.value), destinations },
        own_password: password.value, code: code.value }) });
      markSaved(form);
      password.value = code.value = "";
      msg.textContent = "Saved.";
    } catch (err) { adminError(msg, err); }
  });
  return setCard("Scheduled backups", "Encrypted. The backup password, SSH keys and SMB credentials are set up on the server: sudo ./install.sh --setup backup", form, msg);
}
