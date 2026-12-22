"use strict";
// SNMP traps: their settings, teams, who hears about uplinks, important ports and the event log. Uses el(),
// api(), adminError() of app.js, setCard() of serversettings.js and watchEdits() of unsaved.js. No innerHTML.

const EVENT_KINDS = { down: "Link down", up: "Link up", unstable: "Unstable", poe_on: "PoE on", poe_off: "PoE off",
  poe_fault: "PoE fault", restart: "Switch restarted" };

const TRAP_RESULTS = { "accepted": "Accepted", "unknown sender": "Unknown sender", "not encrypted": "Not encrypted",
  "wrong user or passwords": "Wrong user or passwords", "outside the allowed addresses": "Outside the allowed addresses", "too many": "Too many at once" };
const TRAP_WHAT = { "link up": "Link up", "link down": "Link down", "PoE": "PoE", "other": "Other" };

const trapNote = () => el("p", { class: "muted trace-note", role: "status" });
const userKey = (u) => `${u.source}:${u.username}`;

// what the receiver is doing, and why nothing arrives
function trapStatus(data) {
  const s = data.status, c = s.counters;
  if (!data.enabled) return el("p", { class: "muted" }, "Off: changes are seen at the next poll.");
  const lines_ = [s.listening ? `Listening on UDP ${data.port}. Switches ready: ${s.switches}.` : `Not listening: ${s.error}`,
    `Traps: ${c.received}. Refused: ${c.weak} not encrypted, ${c.rejected} with a wrong login, ${c.unknown_source} from unknown addresses, ${c.limited} too many.`];
  if (s.missing.length) lines_.push(`Not ready, the switch does not answer: ${s.missing.join(", ")}`);
  if (s.shut_out.length) lines_.push(`Outside the allowed addresses, their traps are refused: ${s.shut_out.join(", ")}`);
  if (c.outside) lines_.push(`Refused from switches outside the allowed addresses: ${c.outside}`);
  if (s.unknown) lines_.push(`Last unknown address: ${s.unknown}`);
  const seen = (s.seen || []).length ? el("details", {}, el("summary", {}, "Last traps"),
    secTable(["When", "From", "What", "Port", "Times", "Result"], s.seen.map((x) => el("tr", {}, el("td", {}, secWhen(x.at)),
      el("td", { translate: "no" }, x.from), el("td", {}, TRAP_WHAT[x.kind] || "–"), el("td", {}, x.port ?? "–"), el("td", {}, String(x.count)),
      el("td", { class: x.result === "accepted" ? "" : "failed" }, TRAP_RESULTS[x.result] || x.result))), "")) : el("p", { class: "muted" }, "No trap has arrived since the program started.");
  return el("div", {}, ...lines_.map((t) => el("p", { class: "muted" }, t)), seen);
}

function trapsCard(initial) {
  let data = initial;
  const msg = trapNote(), status = el("div", { class: "card-row" });
  const on = el("input", { type: "checkbox" });
  const allowed = el("input", { type: "text", maxlength: "2000", placeholder: "192.0.2.0/24, 198.51.100.7", autocomplete: "off", spellcheck: "false" });
  const number = (min, max) => el("input", { type: "number", min: String(min), max: String(max), required: "" });
  const port = number(1, 65535), down = number(0, 3600), flaps = number(2, 50), minutes = number(1, 1440);
  const user = el("input", { type: "text", maxlength: "32", autocomplete: "off", spellcheck: "false" });
  const pick = (values) => el("select", {}, ...values.map((v) => el("option", { value: v, translate: "no" }, v)));
  const auth = pick(data.choices.auth), priv = pick(data.choices.priv);
  const secret = () => el("input", { type: "password", maxlength: "128", autocomplete: "new-password" });
  const authKey = secret(), privKey = secret(), own = el("input", { type: "password", autocomplete: "current-password" });
  const show = () => {
    on.checked = data.enabled;
    port.value = data.port; user.value = data.user; auth.value = data.auth; priv.value = data.priv;
    down.value = data.down_seconds; flaps.value = data.flap_count; minutes.value = data.flap_minutes;
    allowed.value = data.allowed.join(", ");
    for (const i of [authKey, privKey, own]) i.value = "";
    for (const i of [authKey, privKey]) i.placeholder = data.has_keys ? "stored (empty = keep)" : "";
    status.replaceChildren(trapStatus(data));
  };
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" },
    el("label", { class: "check" }, on, " Receive traps"),
    el("label", {}, "UDP port", port), el("label", {}, "Trap user (SNMPv3)", user),
    el("label", {}, "Authentication (v3)", auth), el("label", {}, "Authentication password", authKey),
    el("label", {}, "Encryption (v3)", priv), el("label", {}, "Encryption password", privKey),
    el("label", {}, "Alert after a port is down (seconds)", down),
    el("label", {}, "Unstable after this many drops", flaps), el("label", {}, "within (minutes)", minutes),
    el("label", { class: "wide-field" }, "Only from these addresses or networks (empty = every configured switch)", allowed),
    el("button", { class: "btn primary", type: "submit" }, "Save"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    msg.textContent = "…";
    try {
      data = await api("/api/traps", { method: "POST", body: JSON.stringify({ enabled: on.checked, port: Number(port.value),
        user: user.value, auth: auth.value, priv: priv.value, auth_key: authKey.value, priv_key: privKey.value,
        down_seconds: Number(down.value), flap_count: Number(flaps.value), flap_minutes: Number(minutes.value),
        allowed: allowed.value.split(/[,;\s]+/).filter(Boolean), own_password: own.value }) });
      markSaved(form);
      show();
      msg.textContent = "Saved.";
    } catch (err) { adminError(msg, err); }
  });
  show();
  const again = el("button", { class: "btn light", type: "button", onclick: async () => {
    try { data = await api("/api/traps"); status.replaceChildren(trapStatus(data)); const list = status.querySelector("details"); if (list) list.open = true; }
    catch (err) { adminError(msg, err); }
  } }, "Read again");
  return setCard("SNMP traps", "Switches report changes at once. Encrypted SNMPv3 only; nothing is written to a switch.", status, again, form, msg,
    el("p", { class: "muted" }, "On each switch, under System > SNMP: create an SNMPv3 user with this name, both protocols and passwords, then a trap receiver with this server's address and the security level \"auth priv\". The switch sends to UDP port 162. Save the switch configuration."));
}

// teams: named sets of users
function teamsCard(users, initial) {
  let teams = initial, editing = null;
  const msg = trapNote(), body = el("div", {});
  const name = el("input", { type: "text", maxlength: "64", required: "", autocomplete: "off" });
  const accounts = users.filter((u) => u.role !== "admin" && !u.from_config);
  const boxes = accounts.map((u) => [userKey(u), el("input", { type: "checkbox" }), u.username]);
  const edit = (team) => {
    editing = team?.id ?? null;
    name.value = team?.name ?? "";
    for (const [key, box] of boxes) box.checked = !!team?.members.includes(key);
  };
  const send = async (path, entry) => {
    try {
      teams = (await api(path, { method: "POST", ...(entry ? { body: JSON.stringify(entry) } : {}) })).teams;
      draw();
      msg.textContent = "Saved.";
      return true;
    } catch (e) { adminError(msg, e); return false; }
  };
  const draw = () => body.replaceChildren(teams.length ? el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Team", "Members", ""].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...teams.map((t) => el("tr", {},
      el("td", { translate: "no" }, t.name),
      el("td", { translate: "no" }, t.members.map((m) => m.slice(m.indexOf(":") + 1)).join(", ") || "–"),
      el("td", {}, el("button", { class: "btn light", type: "button", onclick: () => edit(t) }, "Edit"),
        el("button", { class: "btn light ml8", type: "button", onclick: () => {
          if (window.confirm("Delete this team? Port restrictions and alerts given to it go with it. Members restricted only through the team then see all ports."))
            send(`/api/teams/${t.id}/delete`);
        } }, "Delete"))))))
    : el("p", { class: "muted empty" }, "No teams yet."));
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, el("label", {}, "Name", name),
    ...boxes.map(([, box, who]) => el("label", { class: "check" }, box, " ", el("span", { translate: "no" }, who))),
    el("button", { class: "btn primary", type: "submit" }, "Save team"),
    el("button", { class: "btn light", type: "button", onclick: () => { edit(null); markSaved(form); } }, "Clear"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (await send("/api/teams", { id: editing, name: name.value, members: boxes.filter(([, box]) => box.checked).map(([key]) => key) })) {
      markSaved(form);
      edit(null);
    }
  });
  draw();
  return setCard("Teams", "For example audio and media: used for uplink alerts and port restrictions. A team gives no access to sites.", body, form, msg);
}

// who besides the administrators hears about uplinks; 'fixed' = [scope, id] on a switch page
function uplinkAlertsCard(users, sites, fixed) {
  const msg = trapNote(), body = el("div", {});
  let targets = [], teams = [];
  const places = sites.flatMap((s) => [["site", s.id, s.name], ...(s.switches || []).map((w) => ["switch", w.id, `${s.name} › ${w.name}`])]);
  const where = el("select", {}, ...places.map(([scope, id, text]) => el("option", { value: `${scope}:${id}`, translate: "no" }, text)));
  const who = el("select", {});
  const accounts = users.filter((u) => u.role !== "admin" && !u.from_config);
  const label = (t) => t.kind === "all" ? "All users who see it" : t.kind === "team" ? `Team: ${teams.find((x) => String(x.id) === t.name)?.name ?? t.name}` : t.name;
  const placeName = (t) => places.find(([scope, id]) => scope === t.scope && id === t.ident)?.[2] ?? t.ident;
  const save = async (scope, ident, list) => {
    try {
      targets = (await api("/api/uplink-alerts", { method: "POST", body: JSON.stringify({ scope, ident,
        targets: list.map(({ kind, source, name }) => ({ kind, source, name })) }) })).targets;
      draw();
      msg.textContent = "Saved.";
    } catch (e) { adminError(msg, e); }
  };
  const at = (scope, ident) => targets.filter((t) => t.scope === scope && t.ident === ident);
  const draw = () => {
    const shown = fixed ? at(...fixed) : targets;
    body.replaceChildren(shown.length ? el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, ...[...(fixed ? [] : ["Where"]), "Who", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, ...shown.map((t) => el("tr", {},
        fixed ? null : el("td", { translate: "no" }, placeName(t)),
        el("td", {}, label(t)),
        el("td", {}, el("button", { class: "btn light", type: "button", onclick: () => save(t.scope, t.ident, at(t.scope, t.ident).filter((x) => x !== t)) }, "Remove"))))))
      : el("p", { class: "muted empty" }, "Only the administrators are told."));
  };
  const form = el("form", {}, el("div", { class: "admin-form" },
    fixed ? null : el("label", {}, "Site or switch", where),
    el("label", {}, "Also alert", who), el("button", { class: "btn primary", type: "submit" }, "Add")));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const [scope, ident] = fixed || [where.value.slice(0, where.value.indexOf(":")), where.value.slice(where.value.indexOf(":") + 1)];
    const [kind, source, ...rest] = who.value.split(":");
    save(scope, ident, [...at(scope, ident), { kind, source, name: rest.join(":") }]);
  });
  Promise.all([api("/api/uplink-alerts"), api("/api/teams")]).then(([found, t]) => {
    targets = found.targets; teams = t.teams;
    who.append(el("option", { value: "all::" }, "All users who see it"),
      ...teams.map((x) => el("option", { value: `team::${x.id}` }, `Team: ${x.name}`)),
      ...accounts.map((u) => el("option", { value: `user:${u.source}:${u.username}`, translate: "no" }, u.username)));
    draw();
  }).catch((e) => { msg.textContent = e.message; });
  return setCard("Uplink alerts", fixed ? "For this switch, in addition to its site's." : "A site's choice covers all its switches.", body, form, msg);
}

function importantPortsCard(sw) {
  const msg = trapNote();
  const ports = el("input", { type: "text", maxlength: "200", placeholder: "1-12, 14", autocomplete: "off" });
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, el("label", {}, "Ports", ports),
    el("button", { class: "btn primary", type: "submit" }, "Save"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const data = await api("/api/port-marks", { method: "POST", body: JSON.stringify({ switch_id: sw.id, ports: ports.value }) });
      ports.value = data.ports.join(", ");
      markSaved(form);
      msg.textContent = "Saved.";
    } catch (err) { adminError(msg, err); }
  });
  api(`/api/port-marks/${encodeURIComponent(sw.id)}`).then((data) => { ports.value = data.ports.join(", "); })
    .catch((e) => { msg.textContent = e.message; });
  return setCard("Important ports", "When one goes down, the administrators and the users of the port are told.", form, msg);
}

// On the page of a switch: what happened to it in the last 24 hours (20 at most; the Events page has the rest), and a mark
// on the ports that had an event in the last 10 minutes (mark(port, text)). Nothing at all when nothing happened.
function switchEventsCard(sw, mark, shown = () => {}) {
  const card = el("div", { class: "card", hidden: "" });
  api(`/api/events?switch_id=${encodeURIComponent(sw.id)}&limit=100`).then((data) => {
    const now = Date.now() / 1000, day = data.events.filter((e) => now - e.last_at < 86400);
    for (const e of day) if (e.port && now - e.last_at < 600) mark(e.port, EVENT_KINDS[e.kind] || e.kind);
    if (!day.length) return;
    const when = (t) => new Date(t * 1000).toLocaleString(document.documentElement.lang || undefined);
    card.append(el("div", { class: "card-head" }, el("h2", {}, "Events of this switch"), el("span", { class: "muted" }, "last 24 hours")),
      el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Time", "Port", "What", "Times"].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...day.slice(0, 20).map((e) => el("tr", {},
          el("td", { translate: "no" }, when(e.last_at)),
          el("td", {}, e.port ? el("span", { translate: "no" }, e.alias ? `${e.port} (${e.alias})` : String(e.port)) : "–"),
          el("td", {}, EVENT_KINDS[e.kind] || e.kind),
          el("td", {}, e.n > 1 ? `${e.n} ×` : ""))))),
      el("p", {}, el("a", { class: "nlink", href: `#/events/${encodeURIComponent(sw.id)}` }, day.length > 20 ? `Show all events of this switch (${day.length} today) →` : "All events of this switch →")));
    card.hidden = false;
    shown();
  }).catch(() => {});
  return card;
}

function renderEvents(data, switchName = "") {
  const when = (t) => new Date(t * 1000).toLocaleString(document.documentElement.lang || undefined);
  const table = data.events.length ? el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Time", "Switch", "Port", "What", "Times"].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...data.events.map((e) => el("tr", {},
      el("td", { translate: "no" }, when(e.last_at)),
      el("td", {}, el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(e.switch_id)}`, translate: "no" }, e.switch_name)),
      el("td", {}, e.port ? el("span", { translate: "no" }, e.alias ? `${e.port} (${e.alias})` : String(e.port)) : "–"),
      el("td", {}, EVENT_KINDS[e.kind] || e.kind, e.detail === "disabled" ? el("span", { class: "muted" }, " (switched off)") : null),
      el("td", {}, e.n > 1 ? `${e.n} ×` : "")))))
    : el("p", { class: "muted empty" }, "Nothing has happened.");
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, switchName ? `Events: ${switchName}` : "Events"),
    switchName ? el("a", { class: "nlink", href: "#/events" }, "All events") : null, el("a", { class: "nlink", href: "#/" }, "← Sites")),
    el("div", { class: "card discovered" }, table));
}
