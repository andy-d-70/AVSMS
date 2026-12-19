// Switch baseline (administrators): what should be set, and where the switches differ. Only the differences are
// listed; correcting and saving are offered where writing is switched on for the switch.
const BASELINE_STATES = { differs: "Differs", extra: "Additional", unreadable: "Not readable", accepted: "Accepted" };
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
let baselineScope = "";                         // "" = all sites
function renderBaseline(d) {
  const reload = async () => {
    const data = await api("/api/baseline");
    if (location.hash === "#/baseline") renderBaseline(data);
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
  const own = baselineScope ? (d.baseline.sites || {})[baselineScope] || {} : d.baseline.global || {};
  const inputs = d.fields.map((f) => {
    const value = own[f.name];
    const input = f.choices
      ? el("select", {}, ...["", ...f.choices].map((c) => el("option", { value: c }, c || "–")))
      : f.kind === "list" ? el("textarea", { rows: "2" }) : el("input", { type: "text" });
    input.value = Array.isArray(value) ? value.join("\n") : value ?? "";
    return { f, input };
  });
  const scope = el("select", {}, el("option", { value: "" }, "All sites"),
    ...d.sites.map((s) => el("option", { value: s.id, translate: "no" }, s.name)));
  scope.value = baselineScope;
  scope.addEventListener("change", () => { baselineScope = scope.value; renderBaseline(d); });
  const save = () => post("/api/baseline", { site: baselineScope, values: Object.fromEntries(inputs.map(({ f, input }) =>
    [f.name, f.kind === "list" ? input.value.split(/[\n,]+/).map((v) => v.trim()).filter(Boolean) : input.value.trim()])) });
  const editor = el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Baseline"), scope,
    el("span", { class: "spacer" }), el("button", { type: "button", class: "btn", onclick: save }, "Save")),
    el("p", { class: "muted pad" }, "An empty entry is not checked. A site's entry replaces the one for all sites. Lists take one entry per line."),
    ...inputs.map(({ f, input }) => el("div", { class: "card-row" },
      el("span", { class: "muted" }, el("span", {}, BASELINE_LABELS[f.name] || f.label), ...(f.write ? [] : [" ", el("span", {}, "(compared only)")])), input)));

  // --- the differences -----------------------------------------------------
  const one = (sw) => {
    const open = sw.rows.filter((r) => r.state !== "ok");
    const may = sw.writable && sw.allowed;
    const fixable = open.filter((r) => r.fix && may);
    const allow = (allowed) => {
      if (allowed && !confirm(`Allow configuration changes on ${sw.name} from the baseline?`)) return;
      post("/api/baseline/allow", { switch_id: sw.id, allowed });
    };
    const extra = el("input", { type: "checkbox" }), ssh = el("input", { type: "checkbox" });
    const picks = new Map(fixable.map((r) => [r.item, el("input", { type: "checkbox" })]));
    const correct = async () => {
      const items = [...picks].filter(([, box]) => box.checked).map(([item]) => item);
      if (!items.length || !confirm(`Write ${items.length} setting(s) to ${sw.name}?`)) return;
      const r = await post("/api/baseline/apply", { switch_id: sw.id, items, remove_extra: extra.checked, ssh_login_checked: ssh.checked });
      if (r && (r.failed.length || r.still.length)) alert([...r.failed, ...(r.still.length ? [`Still differs: ${r.still.join(", ")}`] : [])].join("\n"));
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
      el("button", { type: "button", class: "btn ghost", onclick: () => post("/api/baseline/check", { switch_id: sw.id }) }, "Check now")),
      open.length ? el("div", { class: "tables" }, el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["", "Setting", "State", "Baseline", "On the switch", ""].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...open.map((r) => el("tr", {},
          el("td", {}, picks.get(r.item) || ""),
          el("td", {}, BASELINE_LABELS[r.item] || r.label),
          el("td", {}, el("span", {}, BASELINE_STATES[r.state]), ...(r.comment ? [" ", el("span", { class: "muted", translate: "no" }, `${r.comment} (${r.by})`)] : [])),
          el("td", { translate: "no" }, shown(r.want)),
          el("td", { translate: "no" }, shown(r.have)),
          el("td", {}, r.state === "unreadable" ? "" : el("button", { type: "button", class: "btn ghost", onclick: () => accept(r) },
            r.state === "accepted" ? "Check again" : "Accept")))))))
        : null,
      fixable.length ? el("div", { class: "card-row" },
        el("label", {}, extra, " ", el("span", {}, "also remove additional entries")),
        picks.has("telnet") ? el("label", {}, ssh, " ", el("span", {}, "I have logged in by SSH")) : null,
        el("button", { type: "button", class: "btn", onclick: correct }, "Correct the ticked settings")) : null,
      !sw.writable ? null : may ? el("div", { class: "card-row" }, el("button", { type: "button", class: "btn ghost", onclick: keep }, "Save on the switch"),
          el("button", { type: "button", class: "btn ghost", onclick: () => allow(false) }, "Stop allowing corrections"))
        : el("div", { class: "card-row" }, el("button", { type: "button", class: "btn ghost", onclick: () => allow(true) }, "Allow corrections")));
  };
  const checkAll = () => post("/api/baseline/check", { switch_id: "" });
  $("#sites").replaceChildren(el("div", { class: "status" }, el("div", { class: "toolbar" }, el("h1", {}, "Baseline"),
    el("span", { class: "muted" }, d.running ? "Checking…" : "Switches are checked once a day"),
    el("span", { class: "spacer" }),
    el("button", { type: "button", class: "btn ghost", onclick: reload }, "Refresh"),
    el("button", { type: "button", class: "btn", onclick: checkAll }, "Check all now")),
    editor, ...d.switches.map(one)));
}
