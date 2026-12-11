"use strict";
// Inventory list (administrators, and users who have the feature). Uses el(), age(), $, api() of app.js and the list handout of export.js. No innerHTML.

const invUptime = (s) => (s === null || s === undefined ? "" : s >= 86400 ? `${Math.floor(s / 86400)} d ${Math.floor((s % 86400) / 3600)} h`
  : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`);
const invSeen = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "");

// [key, head, width on paper, text of a row, sort value (default: the text)]
const INV_COLUMNS = [
  ["site", "Site", 12, (s) => s.site],
  ["name", "Switch", 13, (s) => s.name],
  ["host", "IP address", 11, (s) => s.host],
  ["model", "Model", 15, (s) => s.model],
  ["serial", "Serial number", 12, (s) => s.serial],
  ["firmware", "Firmware", 8, (s) => s.firmware],
  ["mac", "MAC address", 12, (s) => s.mac],
  ["uptime", "Uptime", 7, (s) => invUptime(s.uptime_s), (s) => s.uptime_s ?? -1],
  ["poe_budget", "PoE budget (W)", 7, (s) => (s.poe_budget ? String(s.poe_budget) : ""), (s) => s.poe_budget || 0],
  ["poe_used", "PoE used (W)", 7, (s) => (s.poe_budget ? String(s.poe_used || 0) : ""), (s) => (s.poe_budget ? s.poe_used || 0 : -1)],
  ["poe_free", "PoE free (W)", 7, (s) => (s.poe_budget ? String(s.poe_budget - (s.poe_used || 0)) : ""), (s) => (s.poe_budget ? s.poe_budget - (s.poe_used || 0) : -1)],
  ["state", "Status", 6, (s) => s.state],
  ["seen", "Last seen", 11, (s) => invSeen(s.last_ok), (s) => s.last_ok || 0],
];
const invView = { sort: "site", dir: 1, sites: new Set(), hidden: new Set(), showHidden: false };

function invColumnsOff() {
  try { return new Set(JSON.parse(localStorage.getItem("inventoryOff") || "[]")); } catch { return new Set(); }
}

function renderInventory(data, devices = []) {
  const off = invColumnsOff(), body = el("div"), bar = el("div", { class: "filters" });
  for (const id of invView.sites) if (!data.sites.some((s) => s.id === id)) invView.sites.delete(id);
  const columns = () => INV_COLUMNS.filter(([k]) => !off.has(k));
  const chosen = () => data.switches.filter((s) => !invView.sites.size || s.site_ids.some((i) => invView.sites.has(i)));
  const sorted = (rows) => {
    const col = INV_COLUMNS.find(([k]) => k === invView.sort), value = col[4] || col[3];
    return [...rows].sort((a, b) => {
      const x = value(a), y = value(b);
      return (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true }) : x - y) * invView.dir
        || a.name.localeCompare(b.name, undefined, { numeric: true });
    });
  };
  const shown = () => sorted(chosen().filter((s) => !invView.hidden.has(s.id)));      // what the PDF and CSV hold
  const sortBy = (k) => {
    if (invView.sort === k) invView.dir = -invView.dir; else { invView.sort = k; invView.dir = 1; }
    draw();
  };
  const head = ([k, title]) => el("th", { class: "sortable", tabindex: "0", role: "button", title: "Sort by this column",
    "aria-sort": invView.sort === k ? (invView.dir > 0 ? "ascending" : "descending") : "none", onclick: () => sortBy(k),
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sortBy(k); } } },
    title, invView.sort === k ? (invView.dir > 0 ? " ↑" : " ↓") : "");
  const line = (s) => {
    const hidden = invView.hidden.has(s.id);
    return el("tr", { class: hidden ? "down" : "" }, ...columns().map(([k, , , get]) => el("td", { class: k === "mac" || k === "serial" ? "mono" : "" },
      k === "name" ? el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(s.id)}` }, s.name) : get(s))),
    el("td", {}, el("button", { type: "button", class: "btn light", "aria-label": `${hidden ? "Show" : "Hide"} ${s.name}`,
      onclick: () => { if (hidden) invView.hidden.delete(s.id); else invView.hidden.add(s.id); draw(); } }, hidden ? "Show" : "Hide")));
  };
  const draw = () => {
    const rows = shown(), away = chosen().filter((s) => invView.hidden.has(s.id)).length;
    const listed = invView.showHidden ? sorted(chosen()) : rows;
    const poe = poeSum(rows.filter((s) => s.poe_budget).map((s) => ({ total: s.poe_budget, used: s.poe_used, away: s.state !== "online" })));
    body.replaceChildren(el("p", { class: "trace-summary" }, `${rows.length} switch${rows.length === 1 ? "" : "es"}`,
      away ? el("span", { class: "muted" }, ` · ${away} hidden `) : "",
      away ? el("button", { type: "button", class: "btn light", onclick: () => { invView.showHidden = !invView.showHidden; draw(); } },
        invView.showHidden ? "Leave out hidden" : "List hidden too") : "",
      away ? el("button", { type: "button", class: "btn light", onclick: () => { invView.hidden.clear(); draw(); } }, "Show all") : "",
      poe ? el("span", { class: "muted" }, ` · ${poe}`) : ""),
    listed.length ? el("div", { class: "card scroll" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, ...columns().map(head), el("th", {}, ""))),
      el("tbody", {}, ...listed.map(line)))) : el("p", { class: "muted" }, "No switch to list."));
  };
  const spec = () => {
    const rows = shown(), sites = data.sites.filter((s) => invView.sites.has(s.id)).map((s) => s.name);
    const away = chosen().length - rows.length;
    return { title: "Switch inventory", file: "inventory", rows,
      filters: [sites.length ? `sites ${sites.join(", ")}` : "all sites", away ? `${away} left out` : ""].filter(Boolean).join(" · "),
      subtitle: `${rows.length} switch${rows.length === 1 ? "" : "es"}, sorted by ${INV_COLUMNS.find(([k]) => k === invView.sort)[1].toLowerCase()} ${invView.dir > 0 ? "ascending" : "descending"}`,
      columns: columns().map(([k, title, width, get]) => ({ head: title, width, get, bold: k === "name" })) };
  };
  const pick = (label, on, change) => {
    const box = el("input", { type: "checkbox", onchange: (e) => change(e.target.checked) });
    box.checked = on;
    return el("label", { class: "check" }, box, ` ${label}`);
  };
  const filters = () => bar.replaceChildren(
    el("div", { class: "filter-row" }, el("b", {}, "Sites"),
      el("button", { type: "button", class: "btn light", onclick: () => { invView.sites.clear(); filters(); draw(); } }, "All"),
      ...data.sites.map((site) => pick(site.name, invView.sites.has(site.id), (on) => {
        if (on) invView.sites.add(site.id); else invView.sites.delete(site.id);
        draw();
      }))),
    el("div", { class: "filter-row" }, el("b", {}, "Columns"), ...INV_COLUMNS.map(([k, title]) => pick(title, !off.has(k), (on) => {
      if (on) off.delete(k); else off.add(k);
      try { localStorage.setItem("inventoryOff", JSON.stringify([...off])); } catch { /* not kept */ }
      draw();
    }))),
    el("div", { class: "filter-row" },
      el("button", { type: "button", class: "btn light", title: "The list as shown, as a PDF", onclick: async () => {
        try { await downloadList(spec(), await handoutChoice()); } catch (e) { window.alert(e.message); }
      } }, "Handout (PDF)"),
      el("button", { type: "button", class: "btn light", title: "The list as shown, as a CSV file", onclick: () => {
        try { downloadCSV(spec()); } catch (e) { window.alert(e.message); }
      } }, "Export CSV"),
      me.admin ? el("a", { class: "btn light", href: "/api/export/netbox", download: "netbox-import.zip",
        title: "All sites, switches, VLANs, ports and cables as CSV files for the bulk import of NetBox" }, "NetBox export (ZIP)") : null));
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Inventory"), el("a", { class: "nlink", href: "#/" }, "← Sites")), bar, body);
  filters();
  draw();
  $("#sites").append(deviceInventory(devices));
}

// The same facts on the page of one switch, for everybody who may see it.
function detailsCard(sw) {
  const d = sw.data, hw = d.hw || {};
  const state = sw.disabled ? "disabled" : sw.error ? "offline" : "online";
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Switch details")),
    ...[["Site", sw.preview ? "Not added" : sw.site.name], ["Name", sw.name], ["IP address", sw.host], ["Model", d.model], ["Serial number", hw.serial],
      ["Firmware", hw.firmware], ["MAC address", hw.mac], ["Uptime", invUptime(d.sys?.uptime_s)], ["Status", state],
      ["Last seen", invSeen(sw.last_ok)]].map(([k, v]) => el("div", { class: "card-row" }, el("span", { class: "muted" }, k), el("span", {}, v || "–"))));
}
