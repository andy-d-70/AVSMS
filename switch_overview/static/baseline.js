// Switch baseline (administrators): what should be set, and where the switches differ. Only the differences are
// listed; correcting and saving are offered where writing is switched on for the switch.
const BASELINE_STATES = { differs: "Differs", extra: "Additional", unreadable: "Not readable", accepted: "Accepted", shown: "Shown only" };
// the names of the settings (here so that they are translated)
const BASELINE_LABELS = {
  syslog_on: "Syslog",
  syslog_hosts: "Syslog servers",
  ntp: "NTP servers",
  dns: "DNS servers",
  domain: "DNS domain",
  tz_hours: "Time zone: hours",
  tz_minutes: "Time zone: minutes",
  tz_name: "Time zone: name",
  summer_time: "Summer time",
  location: "Location",
  contact: "Contact",
  netmask: "Management subnet mask",
  gateway: "Management gateway",
  mgmt_vlan: "Management VLAN",
  addressing: "Management address by",
  ssh: "SSH",
  telnet: "Telnet",
  ecdsa_key: "SSH ECDSA key",
  dsa_key: "SSH DSA key",
};
// how each entry is written: [hint, example]
const BASELINE_HINTS = {
  syslog_hosts: ["One per line: address:port udp or tls. Without them: port 514, udp. tls runs over TCP (port 6514); plain TCP is not offered by the switches", "192.0.2.10:514 udp\nlog.example.org:6514 tls"],
  ntp: ["One per line: address or name", "192.0.2.20\nntp.example.org"],
  dns: ["One per line: IP address. Compared only for now", "192.0.2.53"],
  domain: ["A domain name", "av.example.org"],
  tz_hours: ["Hours from UTC, -12 to 13", "1"],
  tz_minutes: ["Minutes, 0 to 59", "0"],
  location: ["Plain letters and digits, up to 64, no umlauts", "Rack 1"],
  contact: ["Plain letters and digits, up to 64, no umlauts", "it@example.org"],
  netmask: ["A subnet mask", "255.255.255.0"],
  gateway: ["An IPv4 address", "192.0.2.1"],
  mgmt_vlan: ["A VLAN ID, 1 to 4094", "10"],
};
// well known time zones: [tzdata name, hours, minutes, summer time rule of the switch]
const BASELINE_ZONES = [
  ["UTC", 0, 0, "none"], ["Europe/London", 0, 0, "EU"], ["Europe/Lisbon", 0, 0, "EU"],
  ["Europe/Berlin", 1, 0, "EU"], ["Europe/Vienna", 1, 0, "EU"], ["Europe/Zurich", 1, 0, "EU"],
  ["Europe/Paris", 1, 0, "EU"], ["Europe/Athens", 2, 0, "EU"], ["Europe/Helsinki", 2, 0, "EU"],
  ["Africa/Johannesburg", 2, 0, "none"], ["Europe/Istanbul", 3, 0, "none"], ["Europe/Moscow", 3, 0, "none"],
  ["Asia/Dubai", 4, 0, "none"], ["Asia/Kolkata", 5, 30, "none"], ["Asia/Bangkok", 7, 0, "none"],
  ["Asia/Singapore", 8, 0, "none"], ["Asia/Shanghai", 8, 0, "none"], ["Asia/Tokyo", 9, 0, "none"],
  ["Australia/Sydney", 10, 0, "Australia"], ["America/Sao_Paulo", -3, 0, "none"],
  ["America/New_York", -5, 0, "USA"], ["America/Chicago", -6, 0, "USA"], ["America/Denver", -7, 0, "USA"],
  ["America/Phoenix", -7, 0, "none"], ["America/Los_Angeles", -8, 0, "USA"],
];
let baselineScope = "";                         // "" = all sites
let baselineSwitch = "";                        // the switch looked at: none until one is searched for
let baselineProfile = "";                       // the named baseline in the editor: "" = the default one
// Copies what a log window shows. Without HTTPS the browser has no clipboard: then the text is selected and copied the old way
function copyButton(box) {
  const button = el("button", { class: "btn light", type: "button" }, "Copy");
  button.onclick = async () => {
    let done = false;
    try { await navigator.clipboard.writeText(box.textContent); done = true; }
    catch {
      getSelection().selectAllChildren(box);           // stays selected, so Ctrl+C works if the copy does not
      done = document.execCommand("copy");
    }
    button.textContent = done ? "Copied" : "Selected: press Ctrl+C";
    setTimeout(() => { button.textContent = "Copy"; }, 2000);
  };
  return button;
}

// The popup with everything read and written, filled while the server works. finish(text) shows the outcome.
function debugLog(title, sid) {
  const lines = el("pre", { class: "livelog", translate: "no", tabindex: "0" });
  const busy = el("span", { class: "spin", role: "img", "aria-label": "Working" });
  const said = el("p", { class: "muted", role: "status" }, "Working …");
  const dialog = el("dialog", { class: "dialog wide" });
  let open = true, timer = 0;
  const fetchLog = async () => {
    try {
      const log = await api(`/api/baseline/log?switch_id=${encodeURIComponent(sid)}`);
      const atEnd = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40;
      lines.textContent = log.lines.join("\n");
      if (atEnd) lines.scrollTop = lines.scrollHeight;
    } catch { /* the outcome is shown anyway */ }
  };
  const tick = async () => { await fetchLog(); if (open) timer = setTimeout(tick, 700); };
  dialog.append(el("h2", {}, title, " ", busy), lines, said,
    el("div", { class: "admin-form" }, copyButton(lines), el("button", { class: "btn light", type: "button", onclick: () => dialog.close() }, "Close")));
  dialog.addEventListener("close", () => { open = false; clearTimeout(timer); dialog.remove(); });
  document.body.append(dialog);
  dialog.showModal();
  timer = setTimeout(tick, 200);
  return { finish: async (text) => { open = false; clearTimeout(timer); await fetchLog(); busy.hidden = true; said.textContent = text; } };
}

// what the switch reported to the app's syslog receiver in the last hours
async function switchMessages(sw) {
  let found;
  try { found = await api(`/api/syslog/lines?switch_id=${encodeURIComponent(sw.id)}`); } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); return; }
  const dialog = el("dialog", { class: "dialog wide" });
  const lines = el("pre", { class: "livelog", translate: "no", tabindex: "0" });
  lines.textContent = found.lines.join("\n");
  dialog.append(el("h2", {}, `Messages of ${sw.name}`), found.lines.length ? lines : el("p", { class: "muted" }, "Nothing received yet."),
    el("div", { class: "admin-form" }, found.lines.length ? copyButton(lines) : null, el("button", { class: "btn light", type: "button", onclick: () => dialog.close() }, "Close")));
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  lines.scrollTop = lines.scrollHeight;
}

// the app as syslog host: on or off, the address the switches send to, how long lines are kept
function receiverCard() {
  const card = el("section", { class: "card stp-card" });
  const draw = (r) => {
    const on = el("input", { type: "checkbox" });
    on.checked = r.enabled;
    const address = el("input", { type: "text", value: r.address || r.proposed, maxlength: "64" });
    const port = el("input", { type: "number", min: "1024", max: "65535", value: String(r.port) });
    const hours = el("input", { type: "number", min: "1", max: "48", value: String(r.hours) });
    const save = async () => {
      try {
        await api("/api/syslog", { method: "POST", body: JSON.stringify({ enabled: on.checked, address: address.value.trim(), port: Number(port.value), hours: Number(hours.value) }) });
        await render();
      } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); }
    };
    card.replaceChildren(el("div", { class: "card-head" }, el("h2", {}, "Syslog receiver"),
      el("span", { class: "muted" }, r.error ? `Not listening: ${r.error}` : r.listening ? `Listening, ${r.received} lines received, ${r.rejected} refused` : "Off"),
      el("span", { class: "spacer" }), el("button", { type: "button", class: "btn primary", onclick: save }, "Save")),
      el("p", { class: "muted pad" }, "For debugging: the app takes the messages of your switches (UDP, known switches only) and keeps them for a few hours. While it is on, its address is part of the baseline's syslog servers. Open the port in the firewall of this server."),
      el("div", { class: "card-row" }, el("label", {}, on, " ", el("span", {}, "Receive syslog"))),
      el("div", { class: "card-row" }, el("span", { class: "muted" }, "Address the switches send to"), address),
      el("div", { class: "card-row" }, el("span", { class: "muted" }, "UDP port"), port),
      el("div", { class: "card-row" }, el("span", { class: "muted" }, "Keep lines for (hours)"), hours));
  };
  api("/api/syslog").then(draw).catch(() => {});
  return card;
}

// Admin > Syslog: switching the receiver on, and the messages of one switch
function renderSyslog(sites) {
  const all = new Map(sites.sites.flatMap((s) => s.switches.map((sw) => [sw.id, { id: sw.id, site: s.name, name: sw.name }])));
  const choices = [...all.values()];
  const search = switchPicker(choices, "Switch to look at", (id) => { if (id) switchMessages(all.get(id)); });
  $("#sites").replaceChildren(el("div", { class: "status" }, el("div", { class: "toolbar" }, el("h1", {}, "Syslog")), receiverCard(),
    el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Switch messages"), el("span", { class: "muted" }, "what a switch sent to the app")),
      el("div", { class: "pick-row" }, search.picker))));
}

function renderBaseline(d) {
  const reload = async () => {
    const data = await api("/api/baseline");
    if (location.hash === "#/baseline/switches") renderBaseline(data);
  };
  const post = async (path, body) => {
    try {
      const r = await api(path, { method: "POST", body: JSON.stringify(body) });
      await reload();
      return r;
    } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); return null; }
  };
  const shown = (v) => (Array.isArray(v) ? v.join(", ") || "–" : v ?? "–");

  // --- the editor ----------------------------------------------------------
  const names = Object.keys(d.baseline.profiles);
  const current = names.includes(baselineProfile) ? baselineProfile : d.baseline.default;
  const own = baselineScope ? d.baseline.sites[baselineScope] || {} : d.baseline.profiles[current];
  const inputs = d.fields.map((f) => {
    const value = own[f.name];
    const input = f.choices
      ? el("select", {}, ...["", ...f.choices].map((c) => el("option", { value: c }, c || "–")))
      : f.kind === "list" ? el("textarea", { rows: "2" }) : el("input", { type: "text" });
    input.value = Array.isArray(value) ? value.join("\n") : value ?? "";
    const [hint, example] = BASELINE_HINTS[f.name] || [];
    if (hint) { input.setAttribute("title", hint); input.setAttribute("placeholder", example); }
    const wrong = el("span", { class: "warn-text" });
    const typed = () => (f.kind === "list" ? input.value.split(/[\n,]+/).map((v) => v.trim()).filter(Boolean) : input.value.trim());
    let wait = 0;
    if (hint) input.addEventListener("input", () => {
      clearTimeout(wait);
      wait = setTimeout(async () => {
        const text = input.value;
        try {
          const { error } = await api("/api/baseline/syntax", { method: "POST", body: JSON.stringify({ values: { [f.name]: typed() } }) });
          if (text !== input.value) return;               // typed on since: the next answer counts
          wrong.textContent = error ? "Not valid" : "";
          wrong.setAttribute("title", error);
          input.setAttribute("aria-invalid", error ? "true" : "false");
        } catch { /* Save checks again */ }
      }, 400);
    });
    const help = hint ? el("span", { class: "muted" }, hint) : null;
    const mine = f.name === "syslog_hosts" && d.receiver
      ? el("span", { class: "muted" }, `The app adds ${d.receiver} by itself: its syslog receiver is on. Other servers stay.`) : null;
    return { f, input, typed, help: mine ? el("span", {}, help, " ", mine) : help, wrong };
  });
  // choosing a time zone fills the four entries it stands for
  const byName = Object.fromEntries(inputs.map(({ f, input }) => [f.name, input]));
  const zoneFields = ["tz_hours", "tz_minutes", "summer_time"];
  const zone = el("select", {}, el("option", { value: "" }, "–"),
    ...BASELINE_ZONES.map(([name]) => el("option", { value: name, translate: "no" }, name)));
  const match = BASELINE_ZONES.find(([, h, m, summer]) => [h, m, summer].every((v, i) => byName[zoneFields[i]]?.value === String(v)));
  zone.value = match ? match[0] : "";
  zone.addEventListener("change", () => {
    const [, ...values] = BASELINE_ZONES.find(([name]) => name === zone.value) || [null, "", "", ""];
    zoneFields.forEach((name, i) => { if (byName[name]) byName[name].value = String(values[i]); });
  });
  const zoneRow = el("div", { class: "card-row" }, el("span", { class: "muted" }, "Time zone"), zone,
    el("span", { class: "muted" }, "Fills the three entries below"));
  const scope = el("select", {}, el("option", { value: "" }, "All sites"),
    ...d.sites.map((s) => el("option", { value: s.id, translate: "no" }, s.name)));
  scope.value = baselineScope;
  scope.addEventListener("change", () => { baselineScope = scope.value; renderBaseline(d); });
  // --- the named baselines, and which one a site uses -----------------------
  const named = (choice, first) => {
    const select = el("select", {}, ...(first ? [el("option", { value: "" }, first)] : []), ...names.map((n) => el("option", { value: n, translate: "no" }, n)));
    select.value = choice;
    return select;
  };
  const which = named(current);
  which.addEventListener("change", () => { baselineProfile = which.value; renderBaseline(d); });
  const act = (action, to = "", name = current) => post("/api/baseline/profiles", { action, name, to });
  const ask = async (question, then) => {
    const name = (prompt(question) || "").trim();
    if (name) { const before = baselineProfile; baselineProfile = name; if (!await then(name)) baselineProfile = before; }
  };
  const small = (text, onclick) => el("button", { type: "button", class: "btn light", onclick }, text);
  const assigned = named(d.baseline.assign[`site:${baselineScope}`] || "", "As above it (default)");
  assigned.addEventListener("change", () => post("/api/baseline/assign", { kind: "site", id: baselineScope, name: assigned.value }));
  const profileRow = baselineScope
    ? el("div", { class: "card-row" }, el("span", { class: "muted" }, "Baseline of this site"), assigned)
    : [el("div", { class: "card-row" }, el("span", { class: "muted" }, "Named baseline"), which,
      el("span", { class: "muted" }, current === d.baseline.default ? "the default" : "")),
    el("div", { class: "card-row" },
      small("New …", () => ask("Name of the new baseline", (n) => act("add", "", n))),
      small("Copy …", () => ask("Name of the new baseline", (n) => act("copy", n))),
      small("Rename …", () => ask("New name", (n) => act("rename", n))),
      current === d.baseline.default ? null : small("Make default", () => act("default")),
      current === d.baseline.default ? null : small("Delete", () => { if (confirm(`Delete the baseline ${current}?`)) act("delete"); }))];
  const save = () => post("/api/baseline", { site: baselineScope, profile: current, values: Object.fromEntries(inputs.map(({ f, typed }) => [f.name, typed()])) });
  const editor = el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Baseline"), scope,
    el("span", { class: "spacer" }), el("button", { type: "button", class: "btn primary", onclick: save }, "Save")),
    el("p", { class: "muted pad" }, "An empty entry is not checked. A site's entry replaces the one of its named baseline. Lists take one entry per line."),
    ...[profileRow].flat(),
    ...inputs.flatMap(({ f, input, help, wrong }) => [f.name === "tz_hours" ? zoneRow : null, el("div", { class: "card-row" },
      el("span", { class: "muted" }, el("span", {}, BASELINE_LABELS[f.name] || f.label), ...(f.write ? [] : [" ", el("span", {}, "(compared only)")])), input, help, wrong)]));

  // --- the differences -----------------------------------------------------
  const one = (sw) => {
    const mine = named(sw.own_profile, "As the site says");
    mine.addEventListener("change", () => post("/api/baseline/assign", { kind: "switch", id: sw.id, name: mine.value }));
    const open = sw.rows.filter((r) => r.state !== "ok" && r.state !== "shown");
    const may = sw.writable && sw.allowed;
    const fixable = open.filter((r) => r.fix && may);
    const allow = (allowed) => {
      if (allowed && !confirm(`Allow configuration changes on ${sw.name} from the baseline?`)) return;
      post("/api/baseline/allow", { switch_id: sw.id, allowed });
    };
    const extra = el("input", { type: "checkbox" }), ssh = el("input", { type: "checkbox" }), others = el("input", { type: "checkbox" });
    const picks = new Map(fixable.map((r) => [r.item, el("input", { type: "checkbox" })]));
    const correct = async () => {
      const items = [...picks].filter(([, box]) => box.checked).map(([item]) => item);
      if (!items.length || !confirm(`Write ${items.length} setting(s) to ${sw.name}?`)) return;
      const log = debugLog(`Correcting ${sw.name}`, sw.id);
      try {
        const r = await api("/api/baseline/apply", { method: "POST", body: JSON.stringify({ switch_id: sw.id, items, remove_extra: extra.checked, remove_syslog: others.checked, ssh_login_checked: ssh.checked }) });
        await log.finish([...r.failed, ...(r.still.length ? [`Still differs: ${r.still.join(", ")}`] : [])].join(" · ") || "Written and read back.");
      } catch (e) { if (!(e instanceof LoginRequired)) await log.finish(e.message); }
      await reload();
    };
    const checkOne = async () => {
      const log = debugLog(`Reading ${sw.name}`, sw.id);
      try {
        await api("/api/baseline/check", { method: "POST", body: JSON.stringify({ switch_id: sw.id }) });
        await log.finish("Read.");
      } catch (e) { if (!(e instanceof LoginRequired)) await log.finish(e.message); }
      await reload();
    };
    const acceptAll = () => {
      const comment = prompt("Why is this intended?");
      if (comment !== null) post("/api/baseline/accept-all", { switch_id: sw.id, comment });
    };
    const keep = () => { if (confirm(`Save the configuration on ${sw.name}? This keeps every unsaved change on the switch.`)) post("/api/baseline/save", { switch_id: sw.id }); };
    const accept = (r) => {
      if (r.state === "accepted") return post("/api/baseline/accept", { switch_id: sw.id, item: r.item, accept: false });
      const comment = prompt("Why is this intended?");
      if (comment !== null) post("/api/baseline/accept", { switch_id: sw.id, item: r.item, comment });
    };
    return el("section", { class: "card stp-card" }, el("div", { class: "card-head" },
      el("h2", { translate: "no" }, el("a", { href: `#/switch/${encodeURIComponent(sw.id)}` }, sw.name)),
      el("span", { class: "muted", translate: "no" }, sw.site),
      el("span", { class: "muted" }, sw.error ? `Not reached: ${sw.error}` : !sw.rows.length ? "Not checked yet"
        : open.length ? `${open.length} to look at` : "As in the baseline"),
      el("span", { class: "spacer" }),
      names.length > 1 ? el("span", { class: "muted", translate: "no" }, sw.profile) : null, names.length > 1 ? mine : null,
      sw.rows.filter((r) => r.state === "differs" || r.state === "extra").length > 1
        ? el("button", { type: "button", class: "btn light", onclick: acceptAll }, "Accept all") : null,
      el("button", { type: "button", class: "btn light", onclick: checkOne }, "Check now"),
      d.receiver ? el("button", { type: "button", class: "btn light", onclick: () => switchMessages(sw) }, "Switch messages") : null),
      sw.rows.length ? el("div", { class: "tables" }, el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["", "Setting", "State", "Baseline", "On the switch", ""].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...sw.rows.map((r) => el("tr", {},
          el("td", {}, picks.get(r.item) || ""),
          el("td", {}, BASELINE_LABELS[r.item] || r.label),
          el("td", {}, r.state === "ok" ? el("span", { class: "fits", title: "As in the baseline", "aria-label": "As in the baseline" }, "✔") : el("span", {}, BASELINE_STATES[r.state]), ...(r.comment ? [" ", el("span", { class: "muted", translate: "no" }, `${r.comment} (${r.by})`)] : [])),
          el("td", { translate: "no" }, r.state === "shown" ? "" : shown(r.want)),
          el("td", { translate: "no" }, shown(r.have)),
          el("td", {}, ["unreadable", "ok", "shown"].includes(r.state) ? "" : el("button", { type: "button", class: "btn light", onclick: () => accept(r) },
            r.state === "accepted" ? "Check again" : "Accept")))))))
        : null,
      fixable.length ? el("div", { class: "card-row" },
        el("label", {}, extra, " ", el("span", {}, "also remove additional entries")),
        picks.has("syslog_hosts") ? el("label", {}, others, " ", el("span", {}, "also remove other syslog servers")) : null,
        picks.has("telnet") ? el("label", {}, ssh, " ", el("span", {}, "I have logged in by SSH")) : null,
        el("button", { type: "button", class: "btn primary", onclick: correct }, "Correct the ticked settings")) : null,
      !sw.writable ? null : may ? el("div", { class: "card-row" }, el("button", { type: "button", class: "btn light", onclick: keep }, "Save on the switch"),
          el("button", { type: "button", class: "btn light", onclick: () => allow(false) }, "Stop allowing corrections"))
        : el("div", { class: "card-row" }, el("button", { type: "button", class: "btn light", onclick: () => allow(true) }, "Allow corrections")));
  };
  const checkAll = () => post("/api/baseline/check", { switch_id: "" });
  // no switch is opened by itself: it is searched for, as for "Measure one switch"
  const toLook = (sw) => sw.rows.filter((r) => r.state === "differs" || r.state === "unreadable" || r.state === "extra").length;
  const choices = d.switches.map((sw) => ({ id: sw.id, site: sw.site, name: sw.name, note: toLook(sw) ? `(${toLook(sw)})` : "" }))
    .sort((a, b) => a.site.localeCompare(b.site));
  const chosen = el("div", {});
  const show = (id) => {
    baselineSwitch = id;
    const sw = d.switches.find((s) => s.id === id);
    chosen.replaceChildren(...(sw ? [one(sw)] : []));
  };
  const finder = el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Switches"),
    el("span", { class: "muted" }, `${d.switches.filter(toLook).length} of ${d.switches.length} to look at`)),
    el("div", { class: "pick-row" }, switchPicker(choices, "Switch to look at", show, baselineSwitch).picker));
  show(baselineSwitch);
  $("#sites").replaceChildren(el("div", { class: "status" }, el("div", { class: "toolbar" }, el("h1", {}, "Baseline"),
    el("span", { class: "muted" }, d.running ? "Checking…" : "Switches are checked once a day"),
    d.running ? el("span", { class: "spin", role: "img", "aria-label": "Reading the switches" }) : null,
    el("span", { class: "spacer" }),
    el("button", { type: "button", class: "btn light refresh", onclick: reload }, "Refresh"),
    el("button", { type: "button", class: "btn primary", onclick: checkAll }, "Check all now")),
    editor, finder, chosen));
  // "Check all now" runs on the server: look again until it is done, without redrawing under somebody typing
  working("baseline", d.running);                       // the page is drawn again when the check is done
  if (d.running) setTimeout(async function follow() {
    if (location.hash !== "#/baseline/switches") { working("baseline", false); return; }
    try {
      const data = await api("/api/baseline");
      if (data.running || editor.contains(document.activeElement)) setTimeout(follow, 3000);
      else if (location.hash === "#/baseline/switches") renderBaseline(data);
      if (!data.running) working("baseline", false);
    } catch { working("baseline", false); /* signed out or the server is away */ }
  }, 3000);
}

// the STP baseline for client ports (administrators): what the STP advisor checks; empty: nothing
const STP_PROFILE = [["admin_edge", "Admin edge is on"], ["auto_edge", "Auto Edge is on"], ["bpdu_guard", "BPDU Guard is in effect on edge ports"],
  ["root_guard", "Root Guard is on"], ["loop_guard", "Loop Guard is off"], ["tcn_guard", "TCN Guard is on"], ["unused_shut", "Unused ports are shut down"]];

function renderStpProfile(d) {
  const boxes = new Map(STP_PROFILE.map(([name]) => [name, el("input", { type: "checkbox" })]));
  for (const name of d.checked) if (boxes.has(name)) boxes.get(name).checked = true;
  const said = el("span", { class: "muted" });
  const changed = () => { said.textContent = "Not saved yet"; };
  for (const box of boxes.values()) box.addEventListener("change", changed);
  const fill = () => { for (const [name, box] of boxes) box.checked = d.recommended.includes(name); changed(); };
  const clear = () => { for (const box of boxes.values()) box.checked = false; changed(); };
  const save = async () => {
    try {
      await api("/api/stp/profile", { method: "POST", body: JSON.stringify({ checked: [...boxes].filter(([, box]) => box.checked).map(([name]) => name) }) });
      stpKnown.at = 0;
      said.textContent = "Saved";
    } catch (e) { if (!(e instanceof LoginRequired)) said.textContent = e.message; }
  };
  $("#sites").replaceChildren(el("div", { class: "status" }, el("div", { class: "toolbar" }, el("h1", {}, "STP baseline")),
    el("section", { class: "card stp-card" },
      el("div", { class: "card-head" }, el("h2", {}, "Client ports"), el("span", { class: "spacer" }),
        el("button", { type: "button", class: "btn primary", onclick: save }, "Save")),
      el("p", { class: "muted pad" }, "Only ticked settings are checked by the STP advisor. Nothing is written to a switch here."),
      ...STP_PROFILE.map(([name, label]) => el("div", { class: "card-row" }, el("label", {}, boxes.get(name), " ", el("span", {}, label)))),
      el("div", { class: "card-row" },
        el("button", { type: "button", class: "btn light", onclick: fill }, "Fill with recommended values"),
        el("button", { type: "button", class: "btn light", onclick: clear }, "Empty"), said))));
}
