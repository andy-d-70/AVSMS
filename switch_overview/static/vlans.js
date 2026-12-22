// VLAN list and tracer. Same rules as app.js: device text only as text nodes, no inline styles.
"use strict";

const vlanSites = new Set();          // chosen sites; empty = all
let vlanFilter = "";
let mapFrom = null;                  // { text, hash }: the list page that opened the map; the map offers a way back
let mapVlan = null;                   // VLAN to highlight when the map opens next
let resetColors = new Set();         // VLANs at the default colour whose imported colour can come back
let mapMark = null;                   // { name, switches: Set, ports: Set("switch:port") }: devices of a maker, highlighted on the map

const vlanSwatch = (vid) => { const b = el("span", { class: "box" }); b.style.background = color(vid); return b; };

// administrators choose the colour of a VLAN for all sites; a site's own colours stay on top
function colorPicker(vid) {
  const ruler = el("canvas").getContext("2d");
  ruler.fillStyle = color(vid);                       // any CSS colour comes back as #rrggbb
  const input = el("input", { type: "color", class: "vlan-color", value: ruler.fillStyle, "aria-label": `Colour of VLAN ${vid}`,
    title: "Click to choose the colour for all sites" });
  const send = async (path, options) => {
    try { await api(path, options); await render(); } catch (e) { window.alert(e.message); }
  };
  input.addEventListener("change", () => send("/api/vlan-colors", { method: "POST",
    body: JSON.stringify({ site: "", manual: true, colors: { [vid]: input.value } }) }));      // the colour only: the type stays
  // one button: back to the default colour; where an imported one was set aside that way, back to the imported one
  const toggle = resetColors.has(vid)
    ? el("button", { type: "button", class: "color-back", title: "Back to the imported colour", "aria-label": `Imported colour for VLAN ${vid}`,
      onclick: () => send(`/api/vlan-colors/restore?vlan=${vid}`, { method: "POST" }) }, "⟲")
    : colors[vid] ? el("button", { type: "button", class: "color-back", title: "Back to the default colour", "aria-label": `Default colour for VLAN ${vid}`,
      onclick: () => send(`/api/vlan-colors?vlan=${vid}`, { method: "DELETE" }) }, "↺") : null;
  const box = el("span", { class: "color-pick" }, input, toggle);
  box.addEventListener("click", (ev) => ev.stopPropagation());       // the row opens the VLAN
  return box;
}

// "1-4, 7, 9-12"
function portRanges(numbers) {
  const out = [];
  for (const n of numbers) {
    const last = out[out.length - 1];
    if (last && n === last[1] + 1) last[1] = n; else out.push([n, n]);
  }
  return out.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(", ");
}

// "All sites" or any selection of them
function siteChips(sites, redraw) {
  const chip = (label, on, onclick) => el("button", { class: on ? "btn primary" : "btn light", type: "button", "aria-pressed": String(on), onclick }, label);
  return el("div", { class: "chips" }, chip("All sites", !vlanSites.size, () => { vlanSites.clear(); redraw(); }),
    ...sites.map((s) => chip(s.name, vlanSites.has(s.id), () => {
      if (!vlanSites.delete(s.id)) vlanSites.add(s.id);
      redraw();
    })));
}
const chosenSites = (sites) => {
  const some = sites.filter((s) => vlanSites.has(s.id));
  return some.length ? some : sites;
};

// a site without switches of its own (empty, or only subsites) has no VLANs to show
const withSwitches = (sites) => sites.filter((s) => (Array.isArray(s.switches) ? s.switches.length : s.switches));

function renderVlans(data) {
  data.sites = withSwitches(data.sites);
  colors = data.vlan_colors || {};
  resetColors = new Set(data.vlan_reset || []);
  const types = data.vlan_types || {}, notes = data.notes || {};
  const body = el("div");
  const cell = (c) => {
    if (!c) return el("td", { class: "faint" }, "–");
    if (!c.switches) return el("td", { class: "faint", title: "Defined on the switch, but on no port" }, "defined only");
    return el("td", {}, el("b", {}, `${c.switches} switch${c.switches === 1 ? "" : "es"}`), ` · ${c.ports} port${c.ports === 1 ? "" : "s"}`);
  };
  const draw = () => {
    const sites = chosenSites(data.sites), q = vlanFilter.trim().toLowerCase();
    const rows = data.vlans.filter((v) => sites.some((s) => v.sites[s.id])
      && (!q || (/^\d+$/.test(q) ? String(v.id).startsWith(q) : [v.name, types[v.id] || "", notes[v.id] || ""].join(" ").toLowerCase().includes(q))));
    const open = (v) => { location.hash = `#/vlans/${v.id}`; };
    body.replaceChildren(siteChips(data.sites, draw),
      el("p", { class: "muted" }, `${rows.length} VLANs. Click one to trace it down to the ports.`
        + (sites.some((s) => s.nodata) ? " Some switches have no data yet and are not counted." : "")),
      el("div", { class: "card scroll" }, el("table", { class: "ports vlan-table" },
        el("thead", {}, el("tr", {}, ...["VLAN", "Name", "Type", "Note", ...sites.map((s) => s.name)].map((t) => el("th", {}, t)))),
        el("tbody", {}, ...rows.map((v) => el("tr", { onclick: () => open(v) },
          el("td", { class: "num" }, me.admin ? colorPicker(v.id) : vlanSwatch(v.id), el("a", { class: "nlink", href: `#/vlans/${v.id}` }, String(v.id))),
          el("td", { title: v.other_names.length ? `Also named: ${v.other_names.join(", ")}` : "" },
            v.name || "–", v.other_names.length ? " ⚠" : ""),
          el("td", { class: "muted" }, types[v.id] || ""),
          el("td", { class: "vlan-note" }, notes[v.id] || ""),
          ...sites.map((s) => cell(v.sites[s.id]))))))));
  };
  const search = el("input", { class: "search", type: "search", placeholder: "VLAN number, name, type or note", value: vlanFilter,
    oninput: (e) => { vlanFilter = e.target.value; draw(); search.focus(); },
    onkeydown: (e) => { if (e.key === "Enter" && /^\d+$/.test(vlanFilter.trim())) location.hash = `#/vlans/${Number(vlanFilter)}`; } });
  draw();
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "VLANs"), el("a", { class: "nlink", href: "#/" }, "← Sites"), search,
    me.features.includes("vendors") ? el("a", { class: "nlink", href: "#/devices" }, "Devices by vendor →") : ""), body);
}

// filters of the VLAN page; they stay while moving from VLAN to VLAN
const traceFilter = { how: "", kind: "", link: "", usage: "", poe: "", desc: "", nbr: "", text: "", view: "ports", sort: "port", dir: 1 };
const ROWS_SHOWN = 500;
const wanted = (sw, p) => (!traceFilter.how || p.how === traceFilter.how)
  && (!traceFilter.kind || p.trunk === (traceFilter.kind === "trunk"))
  && (!traceFilter.link || p.up === (traceFilter.link === "up"))
  && (!traceFilter.usage || (traceFilter.usage === "has" ? p.clients > 0 : traceFilter.usage === "none" ? p.clients === 0 : p.empty))
  && (!traceFilter.poe || (p.poe === "delivering") === (traceFilter.poe === "yes"))
  && (!traceFilter.desc || !!p.alias === (traceFilter.desc === "has"))
  && (!traceFilter.nbr || p.has_neighbor === (traceFilter.nbr === "has"))
  && traceFilter.text.toLowerCase().split(/\s+/).every((w) => `${sw.name} ${p.alias} ${shownName(p.neighbor)} ${p.link_to} ${p.device} ${p.device_words} ${p.vendor}`.toLowerCase().includes(w));
const linkText = (p) => (p.up ? (p.speed >= 1000 ? `${p.speed / 1000}G` : p.speed ? `${p.speed}M` : "up") : "down");
// a link to another switch, or any port with several VLANs: "trunk" with how many VLANs it carries
const trunkText = (p) => (p.trunk ? `${p.link_to ? `trunk to ${p.link_to}` : "trunk"} · ${p.vlans} VLAN${p.vlans === 1 ? "" : "s"}` : "");
const poeText = (p) => (p.poe === "delivering" ? "delivers PoE" : p.poe && p.poe !== "disabled" ? p.poe : "");
const TRACE_SORTS = [["port", "Switch and port"], ["alias", "Description"], ["device", "Device"], ["neighbor", "Neighbour"], ["vendor", "Vendor"], ["speed", "Link speed"], ["vlans", "VLANs on the port"]];
const FILTER_CHOICES = [
  ["how", "Tagging", { untagged: "untagged", tagged: "tagged" }], ["kind", "Port kind", { trunk: "trunk", access: "not a trunk" }],
  ["link", "Link", { up: "up", down: "down" }], ["usage", "Ports", { has: "with a client", none: "without a client", empty: "empty (no link, no client)" }],
  ["poe", "PoE", { yes: "delivers PoE", no: "does not deliver PoE" }], ["desc", "Description", { has: "has one", none: "has none" }],
  ["nbr", "Neighbour", { has: "has an LLDP neighbour", none: "has none" }]];
// the filters in words, for the screen and for the sheet
const traceFilterText = (sites) => [
  ...FILTER_CHOICES.filter(([key]) => traceFilter[key]).map(([key, label, names]) => `${label}: ${names[traceFilter[key]]}`),
  traceFilter.text ? `text "${traceFilter.text}"` : "", vlanSites.size ? `sites: ${sites.map((s) => s.name).join(", ")}` : ""].filter(Boolean);
// the order of the list: by site, switch and port as it comes, or by one of the columns (empty ones last)
function sortTrace(rows) {
  if (traceFilter.sort === "port") return traceFilter.dir > 0 ? rows : [...rows].reverse();
  const key = (r) => (traceFilter.sort === "speed" || traceFilter.sort === "vlans" ? r.p[traceFilter.sort] : deviceName(r.p[traceFilter.sort] || "").toLowerCase());
  const empty = (v) => v === "" || v === 0;
  return rows.map((r, i) => [r, i]).sort(([a, i], [b, j]) => {
    const x = key(a), y = key(b);
    if (empty(x) !== empty(y)) return empty(x) ? 1 : -1;
    return (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true }) : x - y) * traceFilter.dir || i - j;
  }).map(([r]) => r);
}

// the map of all sites, with this VLAN highlighted (whatever the map showed before: a part, another VLAN)
function showOnMap(vid) {
  mapFrom = { text: `VLAN ${vid}`, hash: `#/vlans/${vid}` };
  mapVlan = vid; mapMark = null; mapCentre = null; mapWalk = null;
  if (location.hash === "#/map") render(); else location.hash = "#/map";
}

function renderTrace(data) {
  data.sites = withSwitches(data.sites);
  colors = data.vlan_colors || {};
  const type = (data.vlan_types || {})[data.id];
  const body = el("div"), open = new Set();
  const linkCell = (p) => el("td", {}, dot(p.up ? "ok" : "none"), linkText(p), p.blocked ? el("span", { class: "stp" }, "blocked (STP)") : null);
  const portCells = (p) => [el("td", { class: "num" }, String(p.port)), el("td", {}, el("span", { class: p.how === "untagged" ? "how u" : "how" }, p.how)),
    el("td", {}, trunkText(p)), linkCell(p), el("td", {}, poeText(p)), el("td", {}, p.alias),
    el("td", { title: readable(p.neighbor) ? "" : rawText(p.neighbor) }, shownName(p.neighbor)),
    el("td", { title: p.device_words || (p.bare_macs?.join(" ") ?? "") },
      p.device ? shownName(p.device)
        : p.bare_macs?.length ? el("span", { class: "bare-macs", title: "MAC seen recently, no current device" }, p.bare_macs.map((m) => m.replace(/(..)(?=.)/g, "$1:")).join(", "))
        : ""), el("td", { class: "muted", title: p.vendor || "" }, (p.vendor || "").split(",")[0].slice(0, 28))];
  const HEAD = ["Port", "VLAN is", "Trunk", "Link", "PoE", "Description", "Neighbor (LLDP)", "Device", "Vendor"];
  const head = (...first) => el("thead", {}, el("tr", {}, ...[...first, ...HEAD].map((t) => el("th", {}, t))));
  const portTable = (sw) => el("table", { class: "ports" }, head(), el("tbody", {}, ...sortTrace(sw.ports.filter((p) => wanted(sw, p)).map((p) => ({ p })))
    .map(({ p }) => el("tr", { class: p.up ? "" : "down" }, ...portCells(p)))));
  // every port in one list; a switch shown in two sites is listed once
  const allRows = (sites) => {
    const done = new Set();
    return sortTrace(sites.flatMap((site) => site.switches.filter((sw) => !done.has(sw.id) && done.add(sw.id))
      .flatMap((sw) => sw.ports.filter((p) => wanted(sw, p)).map((p) => ({ site, sw, p })))));
  };
  let everything = false;
  const flat = (rows) => el("div", { class: "card scroll" },
    el("table", { class: "ports" }, head("Site", "Switch"), el("tbody", {}, ...(everything ? rows : rows.slice(0, ROWS_SHOWN)).map(({ site, sw, p }) =>
      el("tr", { class: p.up ? "" : "down" }, el("td", { class: "muted" }, site.name),
        el("td", {}, el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(sw.id)}`, onclick: () => { wantPort = { id: sw.id, port: p.port }; } }, sw.name)),
        ...portCells(p))))),
    !everything && rows.length > ROWS_SHOWN ? el("button", { class: "btn light", type: "button", onclick: () => { everything = true; draw(); } }, `Show all ${rows.length}`) : null);
  const summary = (rows) => {
    const part = (how) => {
      const found = rows.filter((r) => r.p.how === how), switches = new Set(found.map((r) => r.sw.id)).size;
      return `${how} on ${found.length} port${found.length === 1 ? "" : "s"} of ${switches} switch${switches === 1 ? "" : "es"}`;
    };
    return `VLAN ${data.id} is ${(traceFilter.how ? [traceFilter.how] : ["untagged", "tagged"]).map(part).join(", ")}.`;
  };
  const switchRow = (sw, draw) => {
    const shown = sw.ports.filter((p) => wanted(sw, p));
    const untagged = shown.filter((p) => p.how === "untagged").map((p) => p.port);
    const tagged = shown.filter((p) => p.how === "tagged").map((p) => p.port);
    const summary = [untagged.length ? `untagged: ${portRanges(untagged)}` : "", tagged.length ? `tagged: ${portRanges(tagged)}` : ""]
      .filter(Boolean).join(" · ") || "defined on the switch, but on no port";
    const isOpen = open.has(sw.id);
    const toggle = el("button", { type: "button", class: "trace-toggle", "aria-expanded": String(isOpen),
      onclick: () => { if (!open.delete(sw.id)) open.add(sw.id); draw(); } },
      el("span", { class: "chev" }, sw.ports.length ? (isOpen ? "▼" : "▶") : ""), el("b", {}, sw.name),
      el("span", { class: "muted" }, summary));
    toggle.disabled = !sw.ports.length;
    return el("div", { class: "trace-switch" },
      el("div", { class: "trace-head" }, toggle,
        sw.error ? el("span", { class: "muted" }, "unreachable, older data") : null,
        el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(sw.id)}` }, "Open switch →")),
      isOpen ? portTable(sw) : null);
  };
  const bySwitch = (sites) => sites.map((site) => {
    const have = site.switches.filter((s) => s.state === "ports" || s.state === "defined");
    const narrowed = FILTER_CHOICES.some(([key]) => traceFilter[key]) || traceFilter.text;
    const listed = narrowed ? have.filter((s) => s.ports.some((p) => wanted(s, p))) : have;
    const names = (state) => site.switches.filter((s) => s.state === state).map((s) => s.name).join(", ");
    return el("div", { class: have.length ? "card" : "card not-here" },      // greyed out
      el("div", { class: "card-head" }, el("h2", {}, site.name),
        el("span", { class: "muted" }, have.length ? `on ${have.length} of ${site.switches.length} switches` : "not here")),
      ...listed.map((sw) => switchRow(sw, draw)),
      narrowed && have.length && !listed.length ? el("p", { class: "trace-note" }, "No port matches the filters.") : null,
      names("absent") && have.length ? el("p", { class: "trace-note" }, `Not on: ${names("absent")}`) : null,
      names("disabled") ? el("p", { class: "trace-note" }, `Disabled, not counted: ${names("disabled")}`) : null,
      names("nodata") ? el("p", { class: "trace-note" }, `No data yet: ${names("nodata")}`) : null);
  });
  const choice = (label, key, options) => el("div", { class: "segment", role: "group", "aria-label": label }, ...options.map(([value, text]) =>
    el("button", { type: "button", class: traceFilter[key] === value ? "on" : "", "aria-pressed": String(traceFilter[key] === value),
      onclick: () => { if (value === "map") showOnMap(data.id); else { traceFilter[key] = value; draw(); } } }, text)));
  const filters = el("div", { class: "filters" });
  const search = el("input", { class: "search", type: "search", placeholder: "Switch, description, device, vendor or IP", value: traceFilter.text,
    "aria-label": "Filter the ports", oninput: (e) => { traceFilter.text = e.target.value.trim(); drawList(); } });
  const drawList = () => {
    const sites = chosenSites(data.sites), rows = allRows(sites);
    const notRead = sites.flatMap((s) => s.switches).filter((s) => s.state === "nodata" || s.state === "disabled").length;
    body.replaceChildren(el("p", { class: "trace-summary" }, summary(rows),
      notRead ? el("span", { class: "muted" }, ` ${notRead} switch${notRead === 1 ? " is" : "es are"} without current data.`) : null),
      ...(traceFilter.view === "ports" ? [rows.length ? flat(rows) : el("p", { class: "muted" }, "No port matches.")] : bySwitch(sites)));
  };
  const sortBox = el("select", { "aria-label": "Sort the list by", onchange: (e) => { traceFilter.sort = e.target.value; drawList(); } },
    ...TRACE_SORTS.map(([value, text]) => el("option", { value }, text)));
  sortBox.value = traceFilter.sort;
  const dirButton = el("button", { type: "button", class: "btn light", "aria-label": "Sort order", title: "Ascending or descending",
    onclick: () => { traceFilter.dir = -traceFilter.dir; dirButton.textContent = traceFilter.dir > 0 ? "↑" : "↓"; drawList(); } }, traceFilter.dir > 0 ? "↑" : "↓");
  const reset = el("button", { type: "button", class: "btn light", onclick: () => {
    for (const [key] of FILTER_CHOICES) traceFilter[key] = "";
    traceFilter.text = ""; search.value = ""; draw();
  } }, "Clear filters");
  const traceSpec = () => {
    const sites = chosenSites(data.sites), rows = allRows(sites), usedFilters = traceFilterText(sites);
    return { title: `VLAN ${data.id}${data.name ? ` · ${data.name}` : ""}`, file: `vlan-${data.id}`,
      subtitle: [(data.notes || {})[data.id], `${rows.length} port${rows.length === 1 ? "" : "s"}, sorted by ${TRACE_SORTS.find(([k]) => k === traceFilter.sort)[1].toLowerCase()} ${traceFilter.dir > 0 ? "ascending" : "descending"}`].filter(Boolean).join(" · "),
      filters: usedFilters.join(" · "), rows,
      columns: [{ head: "Site", width: 9, get: (r) => r.site.name }, { head: "Switch", width: 12, bold: true, get: (r) => r.sw.name },
        { head: "Port", width: 4, bold: true, get: (r) => String(r.p.port) }, { head: "VLAN is", width: 6, get: (r) => r.p.how },
        { head: "Trunk", width: 13, get: (r) => trunkText(r.p) }, { head: "Link", width: 5, get: (r) => linkText(r.p) + (r.p.blocked ? " (STP)" : "") },
        { head: "PoE", width: 6, get: (r) => poeText(r.p) }, { head: "Description", width: 14, get: (r) => r.p.alias },
        { head: "Neighbour (LLDP)", width: 12, get: (r) => shownName(r.p.neighbor) }, { head: "Device", width: 14, get: (r) => r.p.device ? shownName(r.p.device) : (r.p.bare_macs?.map((m) => m.replace(/(..)(?=.)/g, "$1:")).join(", ") ?? "") },
        { head: "Vendor", width: 10, get: (r) => (r.p.vendor || "").split(",")[0] }] };
  };
  const printList = el("button", { type: "button", class: "btn light", title: "A sorted list as a PDF, with the filters printed on it",
    onclick: async () => { try { await downloadList(traceSpec(), await handoutChoice()); } catch (e) { window.alert(e.message); } } }, "Handout (PDF)");
  const csvTrace = el("button", { type: "button", class: "btn light", title: "Export the port list as a CSV file",
    onclick: () => { try { downloadCSV(traceSpec()); } catch (e) { window.alert(e.message); } } }, "Export CSV");
  const draw = () => {
    const sites = chosenSites(data.sites);
    reset.hidden = !(traceFilterText(sites).length);
    filters.replaceChildren(siteChips(data.sites, draw),
      el("div", { class: "filter-row" }, ...FILTER_CHOICES.slice(0, 3).map(([key, label, names]) => choice(label, key, [["", `${label}: any`], ...Object.entries(names)]))),
      el("div", { class: "filter-row" }, ...FILTER_CHOICES.slice(3).map(([key, label, names]) => choice(label, key, [["", `${label}: any`], ...Object.entries(names)]))),
      el("div", { class: "filter-row" }, search, el("label", { class: "check" }, "Sort ", sortBox), dirButton, reset, el("span", { class: "spacer" }),
        choice("View", "view", [["ports", "Port list"], ["switches", "By switch"], ["map", "Map"]]), printList, csvTrace));
    drawList();
  };
  draw();
  $("#sites").replaceChildren(el("div", { class: "toolbar" },
    el("h1", {}, vlanSwatch(data.id), `VLAN ${data.id}`),
    el("span", { class: "muted" }, [data.name, type].filter(Boolean).join(" · ")),
    el("a", { class: "nlink", href: "#/vlans" }, "← All VLANs"), el("span", { class: "spacer" }),
    el("button", { class: "btn light", type: "button", onclick: () => showOnMap(data.id) }, "Show on map")), noteBox(data), colorNote(data.id), filters, body);
}

// Debug help, administrators only, off until ticked (kept in this browser): which colour is defined
// for this VLAN and where from, so that a surprising colour can be explained.
function colorNote(vid) {
  if (!me.admin) return null;
  const note = el("p", { class: "muted color-note", role: "status" });
  const box = el("input", { type: "checkbox", "aria-label": "Debug: where does the colour come from" });
  try { box.checked = localStorage.getItem("debugColors") === "1"; } catch { /* storage blocked */ }
  const show = () => {
    note.replaceChildren();
    if (!box.checked) return;
    note.textContent = "Colour: looking …";
    api(`/api/vlan-colors/${vid}`).then((c) => {
      const parts = c.scopes.map((s) => `${s.scope}: ${s.color}`);
      note.replaceChildren("Colour: ", vlanSwatch(vid), ` ${c.all_sites || "automatic (none defined)"} on this page. `,
        parts.length ? `Defined: ${parts.join("; ")}. A site's own colour wins on that site's pages.`
          : "Nothing defined for this VLAN: the colour is generated from its number.");
    }).catch((e) => { note.textContent = e instanceof LoginRequired ? "" : e.message; });
  };
  box.addEventListener("change", () => {
    try { localStorage.setItem("debugColors", box.checked ? "1" : "0"); } catch { /* not kept */ }
    show();
  });
  show();
  return el("div", { class: "color-debug" }, el("label", { class: "check", title: "For administrators: show where the colour of this VLAN is defined" }, box, " Debug: colour source"), note);
}

// A short note on the VLAN (what it is for). Everybody who sees the VLAN reads it; administrators write it.
function noteBox(data) {
  const text = (data.notes || {})[data.id] || "";
  if (!me.admin) return text ? el("p", { class: "vlan-note-line" }, text) : null;
  const msg = el("span", { class: "muted", role: "status" });
  const input = el("input", { type: "text", maxlength: "200", value: text, class: "vlan-note-input", "aria-label": `Note on VLAN ${data.id}`,
    placeholder: "Note: what is this VLAN for?" });
  const save = async () => {
    try { await api("/api/vlan-notes", { method: "POST", body: JSON.stringify({ vlan: data.id, text: input.value }) }); markSaved(input); msg.textContent = "Saved."; }
    catch (e) { msg.textContent = e instanceof LoginRequired ? "" : e.message; }
  };
  input.addEventListener("input", () => markUnsaved(input));
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); });
  return el("div", { class: "vlan-note-edit" }, input, el("button", { class: "btn light", type: "button", onclick: save }, "Save note"), msg);
}

// --- devices by maker ---------------------------------------------------------------------
// Every client device whose MAC address belongs to a maker (the vendor icon), in one VLAN or in all: a list like
// the VLAN trace, on the map and as a handout.
const vendorView = { vlan: "", text: "", sort: "site", dir: 1, view: "list", _q: null };
const VENDOR_SORTS = [["site", "Site and switch"], ["name", "Device"], ["ip", "IP address"], ["mac", "MAC address"], ["vlan", "VLAN"], ["seen", "Last seen"]];
const ipKey = (ips) => (ips[0] || "").split(".").map((n) => n.padStart(3, "0")).join(".");

// The overview of all vendors (or neighbours): a list with the look and options of the Switches list.
const makerView = { by: "", sort: "name", dir: 1, sites: new Set(), showHidden: false, picked: new Set() };
// [key, head, width on paper, text of a row, sort value (default: the text)]
const MAKER_COLUMNS = [
  ["name", "Vendor", 22, (r) => r.name],
  ["count", "Devices", 8, (r) => String(r.count), (r) => r.count],
  ["switches", "Switches", 8, (r) => String(r.switches), (r) => r.switches],
  ["sites", "Sites", 24, (r) => r.sites.join(", ")],
  ["vlans", "VLANs", 18, (r) => r.vlans.join(", "), (r) => r.vlans[0] ?? 99999],
  ["seen", "Last seen", 12, (r) => (r.seen ? new Date(r.seen * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "now"), (r) => r.seen || Infinity],
];

function makerList(data, by, here) {
  const all = by === "neighbour" ? data.neighbours : data.vendors;
  if (makerView.by !== by) { makerView.by = by; makerView.picked.clear(); }
  const hidden = new Set(data.hidden?.[by === "neighbour" ? "neighbour" : "vendor"] || []);
  const sites = [...new Set(all.flatMap((r) => Object.keys(r.sites)))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  for (const s of makerView.sites) if (!sites.includes(s)) makerView.sites.delete(s);
  let off;
  try { off = new Set(JSON.parse(localStorage.getItem("makersOff") || "[]")); } catch { off = new Set(); }
  const titleOf = (k, title) => (k === "name" && by === "neighbour" ? "Neighbour" : title);
  const columns = () => MAKER_COLUMNS.filter(([k]) => k === "name" || !off.has(k));
  // the figures of the chosen sites only
  const chosen = () => all.map((r) => {
    const at = Object.entries(r.sites).filter(([s]) => !makerView.sites.size || makerView.sites.has(s));
    return { name: r.name, seen: r.seen, sites: at.map(([s]) => s).sort(), count: at.reduce((n, [, a]) => n + a.count, 0),
      switches: new Set(at.flatMap(([, a]) => a.switches)).size, vlans: [...new Set(at.flatMap(([, a]) => a.vlans))].sort((a, b) => a - b) };
  }).filter((r) => r.count);
  const sorted = (rows) => {
    const col = MAKER_COLUMNS.find(([k]) => k === makerView.sort), value = col[4] || col[3];
    return [...rows].sort((a, b) => {
      const x = value(a), y = value(b);
      return (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true }) : x - y) * makerView.dir
        || a.name.localeCompare(b.name, undefined, { numeric: true });
    });
  };
  const shown = () => sorted(chosen().filter((r) => !hidden.has(r.name)));
  const box = el("div"), bar = el("div", { class: "filters" });
  const sortBy = (k) => {
    if (makerView.sort === k) makerView.dir = -makerView.dir; else { makerView.sort = k; makerView.dir = 1; }
    draw();
  };
  const head = ([k, title]) => el("th", { class: "sortable", tabindex: "0", role: "button", title: "Sort by this column",
    "aria-sort": makerView.sort === k ? (makerView.dir > 0 ? "ascending" : "descending") : "none", onclick: () => sortBy(k),
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sortBy(k); } } },
    titleOf(k, title), makerView.sort === k ? (makerView.dir > 0 ? " ↑" : " ↓") : "");
  const setHidden = async (names, hide) => {
    try {
      await keepHidden(by === "neighbour" ? "neighbour" : "vendor", names, hide);
      for (const n of names) { if (hide) hidden.add(n); else hidden.delete(n); makerView.picked.delete(n); }
      (data.hidden ||= {})[by === "neighbour" ? "neighbour" : "vendor"] = [...hidden];
      draw();
    } catch (e) { window.alert(e.message); }
  };
  const tick = (label, on, change) => {
    const b = el("input", { type: "checkbox", "aria-label": label, onchange: () => { change(b.checked); draw(); } });
    b.checked = on;
    return b;
  };
  const line = (r) => {
    const away = hidden.has(r.name);
    return el("tr", { class: away ? "down" : "" },
      el("td", {}, tick(`Select ${r.name}`, makerView.picked.has(r.name), (on) => { if (on) makerView.picked.add(r.name); else makerView.picked.delete(r.name); })),
      ...columns().map(([k, , , get]) => el("td", { class: k === "count" || k === "switches" ? "num" : "", translate: "no" },
        k === "name" ? el("a", { class: "nlink", href: here("=" + r.name, by) }, by === "neighbour" ? "" : vendorIcon(r.name), r.name) : get(r))),
      el("td", {}, el("button", { type: "button", class: "btn light", "aria-label": `${away ? "Show" : "Hide"} ${r.name}`,
        onclick: () => setHidden([r.name], !away) }, away ? "Show" : "Hide")));
  };
  const draw = () => {
    const rows = shown(), away = chosen().filter((r) => hidden.has(r.name)).length;
    const listed = makerView.showHidden ? sorted(chosen()) : rows;
    const picks = listed.filter((r) => makerView.picked.has(r.name)).map((r) => r.name);
    box.replaceChildren(el("p", { class: "trace-summary" }, `${rows.length} ${by === "neighbour" ? "neighbour" : "vendor"}${rows.length === 1 ? "" : "s"}`,
      away ? el("span", { class: "muted" }, ` · ${away} hidden `) : "",
      away ? el("button", { type: "button", class: "btn light", onclick: () => { makerView.showHidden = !makerView.showHidden; draw(); } },
        makerView.showHidden ? "Leave out hidden" : "List hidden too") : "",
      away ? el("button", { type: "button", class: "btn light", onclick: () => setHidden([...hidden], false) }, "Show all") : ""),
    picks.length ? el("div", { class: "filter-row bulk" }, el("b", {}, `${picks.length} selected`),
      el("button", { type: "button", class: "btn light", onclick: () => setHidden(picks, true) }, "Hide"),
      picks.some((n) => hidden.has(n)) ? el("button", { type: "button", class: "btn light", onclick: () => setHidden(picks, false) }, "Show") : null) : "",
    listed.length ? el("div", { class: "card scroll" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, el("th", {}, tick("Select all listed", listed.every((r) => makerView.picked.has(r.name)),
        (on) => { for (const r of listed) if (on) makerView.picked.add(r.name); else makerView.picked.delete(r.name); })), ...columns().map(head), el("th", {}, ""))),
      el("tbody", {}, ...listed.map(line)))) : el("p", { class: "muted" }, "Nothing to list."));
  };
  const spec = () => {
    const rows = shown(), title = by === "neighbour" ? "Neighbours" : "Vendors";
    return { title, file: title.toLowerCase(), rows,
      filters: makerView.sites.size ? `sites ${[...makerView.sites].join(", ")}` : "all sites",
      subtitle: `${rows.length} ${title.toLowerCase()}`,
      columns: columns().map(([k, t, width, get]) => ({ head: titleOf(k, t), width, get, bold: k === "name" })) };
  };
  const pick = (label, on, change) => {
    const b = el("input", { type: "checkbox", onchange: (e) => change(e.target.checked) });
    b.checked = on;
    return el("label", { class: "check" }, b, ` ${label}`);
  };
  const filters = () => bar.replaceChildren(
    el("div", { class: "filter-row" }, el("b", {}, "Sites"),
      el("button", { type: "button", class: "btn light", onclick: () => { makerView.sites.clear(); filters(); draw(); } }, "All"),
      ...sites.map((s) => pick(s, makerView.sites.has(s), (on) => { if (on) makerView.sites.add(s); else makerView.sites.delete(s); draw(); }))),
    el("div", { class: "filter-row" }, el("b", {}, "Columns"), ...MAKER_COLUMNS.slice(1).map(([k, title]) => pick(title, !off.has(k), (on) => {
      if (on) off.delete(k); else off.add(k);
      try { localStorage.setItem("makersOff", JSON.stringify([...off])); } catch { /* not kept */ }
      draw();
    }))),
    el("div", { class: "filter-row" },
      el("button", { type: "button", class: "btn light", title: "The list as shown, as a PDF", onclick: async () => {
        try { await downloadList(spec(), await handoutChoice()); } catch (e) { window.alert(e.message); }
      } }, "Handout (PDF)"),
      el("button", { type: "button", class: "btn light", title: "The list as shown, as a CSV file", onclick: () => {
        try { downloadCSV(spec()); } catch (e) { window.alert(e.message); }
      } }, "Export CSV")));
  filters();
  draw();
  return el("div", {}, bar, box);
}

function renderVendors(data) {
  colors = data.vlan_colors || {};
  const q = data.q, body = el("div"), mode = data.by === "neighbour" ? "neighbour" : "maker";
  const here = (word, by = mode) => `#/devices/${encodeURIComponent(by === "neighbour" ? `neighbour:${word}` : word)}`;
  const asked = (data.exact ? "=" : "") + q;
  const hash = here(asked);
  const what = mode === "neighbour" ? "behind" : "of";
  // reset client-side filters when the maker query changes (prevents stale text filter from hiding devices)
  if (vendorView._q !== q) { picked.clear(); vendorView.text = ""; vendorView.vlan = ""; vendorView._q = q; }
  const vlanIds = [...new Set(data.items.map((i) => i.vlan).filter((v) => v !== null))].sort((a, b) => a - b);
  if (vendorView.vlan && !vlanIds.includes(Number(vendorView.vlan))) vendorView.vlan = "";
  const shown = () => {
    const words = vendorView.text.toLowerCase().split(/\s+/).filter(Boolean);
    const found = data.items.filter((i) => (!vendorView.vlan || i.vlan === Number(vendorView.vlan))
      && words.every((w) => `${i.site} ${i.switch_name} ${i.name} ${i.dns} ${i.vendor} ${i.lldp} ${i.mac} ${i.ips.join(" ")}`.toLowerCase().includes(w)));
    const key = { site: (i) => `${i.site}\u0000${i.switch_name}\u0000${String(i.port).padStart(4, "0")}`, name: (i) => clientName(i).toLowerCase(),
      ip: (i) => ipKey(i.ips), mac: (i) => i.mac, vlan: (i) => i.vlan ?? 99999, seen: (i) => i.seen || 0 }[vendorView.sort];
    return found.map((r, n) => [r, n]).sort(([a, i], [b, j]) => {
      const x = key(a), y = key(b);
      return (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true }) : x - y) * vendorView.dir || i - j;
    }).map(([r]) => r);
  };
  const macText = (m) => m.replace(/(..)(?=.)/g, "$1:");
  const filterWords = () => [vendorView.vlan ? `VLAN ${vendorView.vlan}` : "", vendorView.text ? `text "${vendorView.text}"` : ""].filter(Boolean);
  const toMap = () => {
    const rows = shown();
    mapMark = { name: q, switches: new Set(rows.map((i) => i.switch)), ports: new Set(rows.map((i) => `${i.switch}:${i.port}`)) };
    mapFrom = { text: `Devices ${what}: ${q}`, hash };
    mapVlan = vendorView.vlan ? Number(vendorView.vlan) : null; mapCentre = null; mapWalk = null;
    if (location.hash === "#/map") render(); else location.hash = "#/map";
  };
  // the device the vendor was clicked on: by its MAC address, else every row of its port
  const from = cameFrom && cameFrom.hash === location.hash ? cameFrom : null;
  const byMac = from && data.items.some((i) => hexOnly(i.mac) === from.mac);
  const isFrom = (i) => !!from && i.switch === from.switch && (byMac ? hexOnly(i.mac) === from.mac : i.port === from.port);
  let pointed = false;
  const table = () => {
    const rows = shown();
    return [el("p", { class: "trace-summary" }, `${rows.length} device${rows.length === 1 ? "" : "s"} ${what} ${q}`,
      el("span", { class: "muted" }, `${filterWords().length ? ` · ${filterWords().join(" · ")}` : ""}${data.more ? ` · ${data.more} more are not listed` : ""}`)),
      bulkBar(rows.slice(0, ROWS_SHOWN)) || "",
      rows.length ? el("div", { class: "card scroll" }, el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, el("th", {}, pickAll(rows.slice(0, ROWS_SHOWN), draw)), ...[["Site", "site"], ["Switch", "site"], ["Port", ""], ["VLAN", "vlan"], ["Device", "name"], ["Neighbour", ""], ["IP address", "ip"], ["MAC address", "mac"], ["DNS name", ""], ["Seen", "seen"], ["Comment", ""]].map(([t, k]) => k
          ? el("th", { class: "sortable", tabindex: "0", role: "button", title: "Sort by this column", "aria-sort": vendorView.sort === k ? (vendorView.dir > 0 ? "ascending" : "descending") : "none",
              onclick: () => sortBy(k), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sortBy(k); } } }, t, vendorView.sort === k ? (vendorView.dir > 0 ? " ↑" : " ↓") : "")
          : el("th", {}, t)))),
        el("tbody", {}, ...rows.slice(0, ROWS_SHOWN).map((i) => el("tr", {}, el("td", { class: "pick-cell" }, pickBox(i.mac, draw), isFrom(i) ? el("span", { class: "came-arrow", role: "img", "aria-label": "You came from this device", title: "You came from this device" }, "➜") : null), el("td", { class: "muted" }, i.site),
          el("td", {}, el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(i.switch)}`, onclick: () => { wantPort = { id: i.switch, port: i.port }; } }, i.switch_name)),
          el("td", { class: "num" }, String(i.port), i.uplink ? el("small", { class: "muted", title: "Only seen behind a link to another switch" }, " via link") : null),
          el("td", {}, i.vlan === null ? "" : el("span", {}, vlanSwatch(i.vlan), ` ${i.vlan}`)),
          el("td", {}, vendorIcon(i.vendor), tagDots(i), clientName(i)),
          el("td", {}, i.lldp ? el("a", { class: "nlink", href: here(i.lldp, "neighbour"), title: "All devices behind this neighbour" }, i.lldp) : ""),
          el("td", {}, i.ips.join(", ")), el("td", { class: "mono" }, macText(i.mac)),
          el("td", {}, i.dns), el("td", { class: "muted" }, i.seen ? age(i.seen) : "now"), commentCell(i)))))) : el("p", { class: "muted" }, "No device matches."),
      rows.length > ROWS_SHOWN ? el("p", { class: "muted" }, `The first ${ROWS_SHOWN} are shown; the handout has up to ${LIST_ROWS_MAX}.`) : null];
  };
  const sortBy = (k) => {
    if (vendorView.sort === k) vendorView.dir = -vendorView.dir; else { vendorView.sort = k; vendorView.dir = 1; }
    sortBox.value = vendorView.sort; dirButton.textContent = vendorView.dir > 0 ? "↑" : "↓"; draw();
  };
  const draw = () => {
    body.replaceChildren(...table().filter(Boolean));
    const arrow = !pointed && body.querySelector(".came-arrow");
    if (arrow) { pointed = true; requestAnimationFrame(() => arrow.scrollIntoView({ block: "center" })); }
  };
  const choose = (label, key, options) => el("div", { class: "segment", role: "group", "aria-label": label }, ...options.map(([value, text]) =>
    el("button", { type: "button", class: vendorView[key] === value ? "on" : "", "aria-pressed": String(vendorView[key] === value),
      onclick: () => { if (value === "map") toMap(); else { vendorView[key] = value; filters(); } } }, text)));
  const vlanBox = el("select", { "aria-label": "Only this VLAN", onchange: (e) => { vendorView.vlan = e.target.value; draw(); } },
    el("option", { value: "" }, "All VLANs"), ...vlanIds.map((v) => el("option", { value: String(v) }, `VLAN ${v}`)));
  vlanBox.value = vendorView.vlan;
  const search = el("input", { class: "search", type: "search", placeholder: "Name, IP, MAC or switch", value: vendorView.text, "aria-label": "Filter the devices",
    oninput: (e) => { vendorView.text = e.target.value.trim(); draw(); } });
  const sortBox = el("select", { "aria-label": "Sort the list by", onchange: (e) => { vendorView.sort = e.target.value; draw(); } },
    ...VENDOR_SORTS.map(([value, text]) => el("option", { value }, text)));
  sortBox.value = vendorView.sort;
  const dirButton = el("button", { type: "button", class: "btn light", "aria-label": "Sort order", title: "Ascending or descending",
    onclick: () => { vendorView.dir = -vendorView.dir; dirButton.textContent = vendorView.dir > 0 ? "↑" : "↓"; draw(); } }, vendorView.dir > 0 ? "↑" : "↓");
  const listSpec = () => ({
    title: `Devices ${what}: ${q}`, file: `devices-${q}`, filters: filterWords().join(" · "), rows: shown(),
    subtitle: `${shown().length} device${shown().length === 1 ? "" : "s"}, sorted by ${VENDOR_SORTS.find(([k]) => k === vendorView.sort)[1].toLowerCase()} ${vendorView.dir > 0 ? "ascending" : "descending"}`,
    columns: [{ head: "Site", width: 10, get: (i) => i.site }, { head: "Switch", width: 12, bold: true, get: (i) => i.switch_name },
      { head: "Port", width: 4, bold: true, get: (i) => String(i.port) + (i.uplink ? " (via link)" : "") }, { head: "VLAN", width: 4, get: (i) => (i.vlan === null ? "" : String(i.vlan)) },
      { head: "Device", width: 16, get: (i) => clientName(i) }, { head: "Neighbour", width: 12, get: (i) => i.lldp || "" }, { head: "IP address", width: 10, get: (i) => i.ips.join(", ") },
      { head: "MAC address", width: 10, get: (i) => macText(i.mac) }, { head: "Vendor", width: 14, get: (i) => i.vendor }, { head: "DNS name", width: 14, get: (i) => i.dns },
      { head: "Comment", width: 18, get: (i) => [i.comment, commentHint(i)].filter(Boolean).join(" · ") }] });
  const printList = el("button", { type: "button", class: "btn light", title: "A sorted list as a PDF", onclick: async () => {
    try { await downloadList(listSpec(), await handoutChoice()); } catch (e) { window.alert(e.message); }
  } }, "Handout (PDF)");
  const csvList = el("button", { type: "button", class: "btn light", title: "Export the list as a CSV file", onclick: () => {
    try { downloadCSV(listSpec()); } catch (e) { window.alert(e.message); }
  } }, "Export CSV");
  const bar = el("div", { class: "filters" });
  const filters = () => { bar.replaceChildren(el("div", { class: "filter-row" }, el("label", { class: "check" }, "Show ", vlanBox), search,
    el("label", { class: "check" }, "Sort ", sortBox), dirButton, el("span", { class: "spacer" }), choose("View", "view", [["list", "List"], ["map", "Map"]]), printList, csvList)); draw(); };
  // pick a maker or a neighbour: a pattern (see the hint), or one of the names seen with how many devices each
  const modeBox = el("select", { "aria-label": "Search by", onchange: () => { makerBox.value = ""; makerBox.placeholder = hint(); offer(); } },
    el("option", { value: "maker" }, "Vendor"), el("option", { value: "neighbour" }, "Neighbour"));
  modeBox.value = mode;
  const hint = () => (modeBox.value === "neighbour" ? "Neighbour name, for example core*" : "Vendor, for example Acme, Axis*, -Axis bar");
  const go = () => { if (makerBox.value.trim()) location.hash = here(makerBox.value.trim(), modeBox.value); };
  const makerBox = el("input", { class: "search", type: "search", list: "makers", placeholder: hint(), value: data.exact ? "" : q, "aria-label": "Pattern",
    title: "Several terms with , or |. * and ? are wildcards (then the whole name must match). A leading - leaves out. Without a wildcard a term is found anywhere in the name.",
    onkeydown: (e) => { if (e.key === "Enter") go(); },
    oninput: (e) => { const v = e.target.value.trim(); if (v && namesOf(modeBox.value).some((n) => n.name === v)) location.hash = here("=" + v, modeBox.value); } });
  const namesOf = (by) => (by === "neighbour" ? data.neighbours : data.vendors);
  const list = el("datalist", { id: "makers" });
  // saved lists: the search is kept (with the VLAN), the result is read again when it is recalled
  const saved = el("div", { class: "card" });
  const drawSaved = () => {
    const mine = data.saved || [];
    const msg = el("span", { class: "muted", role: "status" });
    const name = el("input", { maxlength: "40", placeholder: "Name of this list", "aria-label": "Name of this list" });
    const share = me.admin ? el("label", { class: "check" }, el("input", { type: "checkbox" }), " for everybody") : null;
    const keep = async () => {
      try {
        const r = await api("/api/lists", { method: "POST", body: JSON.stringify({ name: name.value.trim(), mode, query: asked,
          vlan: vendorView.vlan ? Number(vendorView.vlan) : null, shared: !!share?.querySelector("input").checked }) });
        data.saved = r.lists; drawSaved();
      } catch (e) { msg.textContent = e instanceof LoginRequired ? "" : e.message; }
    };
    const recall = (l) => { vendorView.vlan = l.vlan ? String(l.vlan) : ""; vendorView.text = ""; const h = here(l.query, l.mode); if (location.hash === h) render(); else location.hash = h; };
    const drop = async (l) => { try { data.saved = (await api(`/api/lists/${l.id}`, { method: "DELETE" })).lists; drawSaved(); } catch (e) { msg.textContent = e.message; } };
    saved.replaceChildren(el("div", { class: "card-head" }, el("h2", {}, "Saved lists"), el("span", { class: "muted" }, "Recall runs the search again.")),
      mine.length ? el("div", { class: "saved" }, ...mine.map((l) => el("div", { class: "saved-row" },
        el("button", { type: "button", class: "btn light", title: `${l.mode === "neighbour" ? "Neighbour" : "Vendor"}: ${l.query.replace(/^=/, "")}${l.vlan ? ` · VLAN ${l.vlan}` : ""}`, onclick: () => recall(l) }, l.name),
        el("small", { class: "muted" }, `${l.mode === "neighbour" ? "neighbour" : "vendor"} ${l.query.replace(/^=/, "")}${l.vlan ? ` · VLAN ${l.vlan}` : ""}${l.shared ? " · everybody" : ""}`),
        l.mine || me.admin ? el("button", { type: "button", class: "btn light", "aria-label": `Delete ${l.name}`, onclick: () => drop(l) }, "Delete") : null)))
        : el("p", { class: "muted" }, "None yet."),
      q ? el("div", { class: "saved-new" }, name, share, el("button", { type: "button", class: "btn light", onclick: keep }, "Save this search"), msg) : "");
  };
  drawSaved();
  const makers = el("div");
  // suggestions and overview follow the Vendor / Neighbour choice
  const offer = () => {
    const by = modeBox.value, names = namesOf(by);
    list.replaceChildren(...names.map((v) => el("option", { value: v.name }, `${v.count} device${v.count === 1 ? "" : "s"}`)));
    makers.replaceChildren(names.length ? makerList(data, by, here)
      : el("p", { class: "trace-note" }, data.days ? "No device with a known vendor or neighbour has been seen yet." : "Client devices are not collected (client_search_days: 0)."));
  };
  offer();
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, ...(q ? [mode === "neighbour" ? "" : vendorIcon(q), `Devices ${what}: ${q}`] : ["Devices by vendor or neighbour"])),
    el("a", { class: "nlink", href: "#/" }, "← Sites"), q ? el("a", { class: "nlink", href: "#/devices" }, "All vendors") : "", modeBox, makerBox, list), ...(q ? [bar, body] : [makers]), saved);
  if (q) filters();
}
