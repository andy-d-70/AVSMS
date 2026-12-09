// VLAN list and tracer. Same rules as app.js: device text only as text nodes, no inline styles.
"use strict";

const vlanSites = new Set();          // chosen sites; empty = all
let vlanFilter = "";
let mapFrom = null;                  // VLAN whose trace page opened the map: the map offers a way back
let mapVlan = null;                   // VLAN to highlight when the map opens next

const vlanSwatch = (vid) => { const b = el("span", { class: "box" }); b.style.background = color(vid); return b; };

// administrators choose the colour of a VLAN for all sites; a site's own colours stay on top
function colorPicker(vid, type) {
  const ruler = el("canvas").getContext("2d");
  ruler.fillStyle = color(vid);                       // any CSS colour comes back as #rrggbb
  const input = el("input", { type: "color", class: "vlan-color", value: ruler.fillStyle, "aria-label": `Colour of VLAN ${vid}`,
    title: "Click to choose the colour for all sites" });
  const send = async (path, options) => {
    try { await api(path, options); await render(); } catch (e) { window.alert(e.message); }
  };
  input.addEventListener("change", () => send("/api/vlan-colors", { method: "POST",
    body: JSON.stringify({ site: "", colors: { [vid]: input.value }, types: { [vid]: type } }) }));
  const back = colors[vid] ? el("button", { type: "button", class: "color-back", title: "Back to the default colour", "aria-label": `Default colour for VLAN ${vid}`,
    onclick: () => send(`/api/vlan-colors?vlan=${vid}`, { method: "DELETE" }) }, "↺") : null;
  const box = el("span", { class: "color-pick" }, input, back);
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

function renderVlans(data) {
  colors = data.vlan_colors || {};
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
          el("td", { class: "num" }, me.admin ? colorPicker(v.id, types[v.id] || "") : vlanSwatch(v.id), el("a", { class: "nlink", href: `#/vlans/${v.id}` }, String(v.id))),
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
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "VLANs"), el("a", { class: "nlink", href: "#/" }, "← Sites"), search), body);
}

// filters of the VLAN page; they stay while moving from VLAN to VLAN
const traceFilter = { how: "", kind: "", up: false, text: "", view: "ports" };
const ROWS_SHOWN = 500;
const wanted = (sw, p) => (!traceFilter.how || p.how === traceFilter.how)
  && (!traceFilter.kind || p.trunk === (traceFilter.kind === "trunk"))
  && (!traceFilter.up || p.up)
  && traceFilter.text.toLowerCase().split(/\s+/).every((w) => `${sw.name} ${p.alias} ${deviceName(p.neighbor)} ${p.link_to}`.toLowerCase().includes(w));
const linkText = (p) => (p.up ? (p.speed >= 1000 ? `${p.speed / 1000}G` : p.speed ? `${p.speed}M` : "up") : "down");
const trunkText = (p) => (p.link_to ? `trunk to ${p.link_to}` : p.trunk ? "trunk" : "");

// the map of all sites, with this VLAN highlighted (whatever the map showed before: a part, another VLAN)
function showOnMap(vid) {
  mapFrom = vid;
  mapVlan = vid; mapCentre = null; mapWalk = null;
  if (location.hash === "#/map") render(); else location.hash = "#/map";
}

function renderTrace(data) {
  colors = data.vlan_colors || {};
  const type = (data.vlan_types || {})[data.id];
  const body = el("div"), open = new Set();
  const linkCell = (p) => el("td", {}, dot(p.up ? "ok" : "none"), linkText(p), p.blocked ? el("span", { class: "stp" }, "blocked (STP)") : null);
  const portCells = (p) => [el("td", { class: "num" }, String(p.port)), el("td", {}, el("span", { class: p.how === "untagged" ? "how u" : "how" }, p.how)),
    el("td", {}, trunkText(p)), linkCell(p), el("td", {}, p.alias),
    el("td", { title: readable(p.neighbor) ? "" : rawText(p.neighbor) }, deviceName(p.neighbor))];
  const HEAD = ["Port", "VLAN is", "Trunk", "Link", "Description", "Neighbor (LLDP)"];
  const head = (...first) => el("thead", {}, el("tr", {}, ...[...first, ...HEAD].map((t) => el("th", {}, t))));
  const portTable = (sw) => el("table", { class: "ports" }, head(), el("tbody", {}, ...sw.ports.filter((p) => wanted(sw, p)).map((p) =>
    el("tr", { class: p.up ? "" : "down" }, ...portCells(p)))));
  // every port in one list; a switch shown in two sites is listed once
  const allRows = (sites) => {
    const done = new Set();
    return sites.flatMap((site) => site.switches.filter((sw) => !done.has(sw.id) && done.add(sw.id))
      .flatMap((sw) => sw.ports.filter((p) => wanted(sw, p)).map((p) => ({ site, sw, p }))));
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
    const narrowed = traceFilter.how || traceFilter.kind || traceFilter.up || traceFilter.text;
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
  const search = el("input", { class: "search", type: "search", placeholder: "Switch, description or device", value: traceFilter.text,
    "aria-label": "Filter the ports", oninput: (e) => { traceFilter.text = e.target.value.trim(); drawList(); } });
  const upOnly = el("input", { type: "checkbox", onchange: (e) => { traceFilter.up = e.target.checked; drawList(); } });
  upOnly.checked = traceFilter.up;
  const drawList = () => {
    const sites = chosenSites(data.sites), rows = allRows(sites);
    const notRead = sites.flatMap((s) => s.switches).filter((s) => s.state === "nodata" || s.state === "disabled").length;
    body.replaceChildren(el("p", { class: "trace-summary" }, summary(rows),
      notRead ? el("span", { class: "muted" }, ` ${notRead} switch${notRead === 1 ? " is" : "es are"} without current data.`) : null),
      ...(traceFilter.view === "ports" ? [rows.length ? flat(rows) : el("p", { class: "muted" }, "No port matches.")] : bySwitch(sites)));
  };
  const draw = () => {
    filters.replaceChildren(siteChips(data.sites, draw), el("div", { class: "filter-row" },
      choice("Tagging", "how", [["", "Untagged and tagged"], ["untagged", "Untagged only"], ["tagged", "Tagged only"]]),
      choice("Port kind", "kind", [["", "All ports"], ["trunk", "Trunks"], ["access", "Not trunks"]]),
      el("label", { class: "check" }, upOnly, " Link up only"), search, el("span", { class: "spacer" }),
      choice("View", "view", [["ports", "Port list"], ["switches", "By switch"], ["map", "Map"]])));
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
    try { await api("/api/vlan-notes", { method: "POST", body: JSON.stringify({ vlan: data.id, text: input.value }) }); msg.textContent = "Saved."; }
    catch (e) { msg.textContent = e instanceof LoginRequired ? "" : e.message; }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); });
  return el("div", { class: "vlan-note-edit" }, input, el("button", { class: "btn light", type: "button", onclick: save }, "Save note"), msg);
}
