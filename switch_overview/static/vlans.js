// VLAN list and tracer. Same rules as app.js: device text only as text nodes, no inline styles.
"use strict";

const vlanSites = new Set();          // chosen sites; empty = all
let vlanFilter = "";
let mapVlan = null;                   // VLAN to highlight when the map opens next

const vlanSwatch = (vid) => { const b = el("span", { class: "box" }); b.style.background = color(vid); return b; };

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
  const types = data.vlan_types || {};
  const body = el("div");
  const cell = (c) => {
    if (!c) return el("td", { class: "faint" }, "–");
    if (!c.switches) return el("td", { class: "faint", title: "Defined on the switch, but on no port" }, "defined only");
    return el("td", {}, el("b", {}, `${c.switches} switch${c.switches === 1 ? "" : "es"}`), ` · ${c.ports} port${c.ports === 1 ? "" : "s"}`);
  };
  const draw = () => {
    const sites = chosenSites(data.sites), q = vlanFilter.trim().toLowerCase();
    const rows = data.vlans.filter((v) => sites.some((s) => v.sites[s.id])
      && (!q || (/^\d+$/.test(q) ? String(v.id).startsWith(q) : [v.name, types[v.id] || ""].join(" ").toLowerCase().includes(q))));
    const open = (v) => { location.hash = `#/vlans/${v.id}`; };
    body.replaceChildren(siteChips(data.sites, draw),
      el("p", { class: "muted" }, `${rows.length} VLANs. Click one to trace it down to the ports.`
        + (sites.some((s) => s.nodata) ? " Some switches have no data yet and are not counted." : "")),
      el("div", { class: "card scroll" }, el("table", { class: "ports vlan-table" },
        el("thead", {}, el("tr", {}, ...["VLAN", "Name", "Type", ...sites.map((s) => s.name)].map((t) => el("th", {}, t)))),
        el("tbody", {}, ...rows.map((v) => el("tr", { onclick: () => open(v) },
          el("td", { class: "num" }, vlanSwatch(v.id), el("a", { class: "nlink", href: `#/vlans/${v.id}` }, String(v.id))),
          el("td", { title: v.other_names.length ? `Also named: ${v.other_names.join(", ")}` : "" },
            v.name || "–", v.other_names.length ? " ⚠" : ""),
          el("td", { class: "muted" }, types[v.id] || ""),
          ...sites.map((s) => cell(v.sites[s.id]))))))));
  };
  const search = el("input", { class: "search", type: "search", placeholder: "VLAN number, name or type", value: vlanFilter,
    oninput: (e) => { vlanFilter = e.target.value; draw(); search.focus(); },
    onkeydown: (e) => { if (e.key === "Enter" && /^\d+$/.test(vlanFilter.trim())) location.hash = `#/vlans/${Number(vlanFilter)}`; } });
  draw();
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "VLANs"), el("a", { class: "nlink", href: "#/" }, "← Sites"), search), body);
}

function renderTrace(data) {
  colors = data.vlan_colors || {};
  const type = (data.vlan_types || {})[data.id];
  const body = el("div"), open = new Set();
  const portTable = (sw) => el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Port", "VLAN is", "Link", "Description", "Neighbor (LLDP)"].map((t) => el("th", {}, t)))),
    el("tbody", {}, ...sw.ports.map((p) => el("tr", { class: p.up ? "" : "down" },
      el("td", { class: "num" }, String(p.port)), el("td", {}, p.how),
      el("td", {}, dot(p.up ? "ok" : "none"), p.up ? (p.speed >= 1000 ? `${p.speed / 1000}G` : p.speed ? `${p.speed}M` : "up") : "down",
        p.blocked ? el("span", { class: "stp" }, "blocked (STP)") : null),
      el("td", {}, p.alias), el("td", { title: readable(p.neighbor) ? "" : rawText(p.neighbor) }, deviceName(p.neighbor))))));
  const switchRow = (sw, draw) => {
    const untagged = sw.ports.filter((p) => p.how === "untagged").map((p) => p.port);
    const tagged = sw.ports.filter((p) => p.how === "tagged").map((p) => p.port);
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
  const draw = () => {
    body.replaceChildren(siteChips(data.sites, draw), ...chosenSites(data.sites).map((site) => {
      const have = site.switches.filter((s) => s.state === "ports" || s.state === "defined");
      const names = (state) => site.switches.filter((s) => s.state === state).map((s) => s.name).join(", ");
      return el("div", { class: have.length ? "card" : "card not-here" },      // greyed out
        el("div", { class: "card-head" }, el("h2", {}, site.name),
          el("span", { class: "muted" }, have.length ? `on ${have.length} of ${site.switches.length} switches` : "not here")),
        ...have.map((sw) => switchRow(sw, draw)),
        names("absent") && have.length ? el("p", { class: "trace-note" }, `Not on: ${names("absent")}`) : null,
        names("disabled") ? el("p", { class: "trace-note" }, `Disabled, not counted: ${names("disabled")}`) : null,
        names("nodata") ? el("p", { class: "trace-note" }, `No data yet: ${names("nodata")}`) : null);
    }));
  };
  draw();
  $("#sites").replaceChildren(el("div", { class: "toolbar" },
    el("h1", {}, vlanSwatch(data.id), `VLAN ${data.id}`),
    el("span", { class: "muted" }, [data.name, type].filter(Boolean).join(" · ")),
    el("a", { class: "nlink", href: "#/vlans" }, "← All VLANs"), el("span", { class: "spacer" }),
    el("a", { class: "btn light", href: "#/map", onclick: () => { mapVlan = data.id; } }, "Show on map")), body);
}
