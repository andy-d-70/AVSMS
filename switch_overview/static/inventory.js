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
  ["vendor", "Vendor", 9, (s) => s.vendor || "Other"],
  ["model", "Model", 15, (s) => s.model],
  ["serial", "Serial number", 12, (s) => s.serial],
  ["firmware", "Firmware", 8, (s) => s.firmware],
  ["boot", "Boot code", 7, (s) => s.boot],
  ["mac", "MAC address", 12, (s) => s.mac],
  ["uptime", "Uptime", 7, (s) => invUptime(s.uptime_s), (s) => s.uptime_s ?? -1],
  ["poe_budget", "PoE budget (W)", 7, (s) => (s.poe_budget ? String(s.poe_budget) : ""), (s) => s.poe_budget || 0],
  ["poe_used", "PoE used (W)", 7, (s) => (s.poe_budget ? String(s.poe_used || 0) : ""), (s) => (s.poe_budget ? s.poe_used || 0 : -1)],
  ["poe_free", "PoE free (W)", 7, (s) => (s.poe_budget ? String(s.poe_budget - (s.poe_used || 0)) : ""), (s) => (s.poe_budget ? s.poe_budget - (s.poe_used || 0) : -1)],
  ["state", "Status", 6, (s) => s.state],
  ["seen", "Last seen", 11, (s) => invSeen(s.last_ok), (s) => s.last_ok || 0],
  ["comment", "Comment", 18, (s) => s.comment || ""],
];
const invView = { sort: "site", dir: 1, vendor: "", sites: new Set(), hidden: new Set(), showHidden: false, picked: new Set(), refreshing: false };

// Reads the ticked sites now (all listed ones when none is ticked), then draws the page with what came back.
async function invRefresh(ids, button) {
  invView.refreshing = true;
  working("inventory", true);
  button.disabled = true;
  button.textContent = "Refreshing …";
  try {
    let waiting = 0;
    for (const id of ids) {
      const r = await api(`/api/site-refresh/${encodeURIComponent(id)}`, { method: "POST" });
      if (r.wait) waiting += 1;
    }
    for (let i = 0; i < 90; i += 1) {                       // at most three minutes
      const found = await api("/api/site-refresh");
      if (!found.sites.some((id) => ids.includes(id))) break;
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
    if (waiting === ids.length) window.alert("Just refreshed: wait a minute before the next refresh.");
  } catch (e) {
    window.alert(e.message);
  } finally {
    invView.refreshing = false;
    working("inventory", false);
    if (location.hash === "#/inventory") await render();
  }
}

function invGrouped() {
  try { return localStorage.getItem("inventoryBySite") === "1"; } catch { return false; }
}

// rows a user takes out of their own list: kept on the server, so they stay out
async function keepHidden(kind, items, hidden) {
  for (let at = 0; at < items.length; at += 5000) await api("/api/inventory/hidden", { method: "POST", body: JSON.stringify({ kind, items: items.slice(at, at + 5000), hidden }) });
}
async function saveSwitchComment(ids, text) {
  await api("/api/switch-comments", { method: "POST", body: JSON.stringify({ ids, text }) });
}

function invColumnsOff() {
  try { return new Set(JSON.parse(localStorage.getItem("inventoryOff") || "[]")); } catch { return new Set(); }
}

function renderInventory(data) {
  const off = invColumnsOff(), body = el("div"), bar = el("div", { class: "filters" });
  invView.hidden = new Set(data.hidden?.switch || []);
  invView.picked.clear();
  for (const id of invView.sites) if (!data.sites.some((s) => s.id === id)) invView.sites.delete(id);
  const columns = () => INV_COLUMNS.filter(([k]) => !off.has(k));
  const vendorOf = (s) => s.vendor || "Other";
  const chosen = () => data.switches.filter((s) => (!invView.sites.size || s.site_ids.some((i) => invView.sites.has(i)))
    && (!invView.vendor || vendorOf(s) === invView.vendor));
  const sorted = (rows) => {
    const col = INV_COLUMNS.find(([k]) => k === invView.sort), value = col[4] || col[3];
    return [...rows].sort((a, b) => {
      if (invGrouped() && a.site !== b.site) return a.site.localeCompare(b.site, undefined, { numeric: true });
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
  const setHidden = async (ids, hidden) => {
    try {
      await keepHidden("switch", ids, hidden);
      for (const id of ids) { if (hidden) invView.hidden.add(id); else invView.hidden.delete(id); invView.picked.delete(id); }
      draw();
    } catch (e) { window.alert(e.message); }
  };
  const commentOf = (s) => {
    if (!me.admin) return el("td", { class: "wraps", translate: "no" }, s.comment || "");
    const input = el("input", { class: "comment", maxlength: "300", value: s.comment || "", "aria-label": `Comment for ${s.name}`,
      onchange: async () => { try { await saveSwitchComment([s.id], input.value); s.comment = input.value.trim(); } catch (e) { window.alert(e.message); } } });
    return el("td", {}, input);
  };
  const tick = (label, on, change) => {
    const box = el("input", { type: "checkbox", "aria-label": label, onchange: () => { change(box.checked); draw(); } });
    box.checked = on;
    return box;
  };
  // for everything ticked (only what is listed counts)
  const bulk = (listed) => {
    const chosenRows = listed.filter((s) => invView.picked.has(s.id)), ids = chosenRows.map((s) => s.id);
    if (!ids.length) return "";
    const input = me.admin ? el("input", { class: "comment", maxlength: "300", placeholder: "Comment for all selected", "aria-label": "Comment for all selected" }) : null;
    const apply = async () => {
      if (!input.value.trim() && !window.confirm(`Remove the comment of ${ids.length} switches?`)) return;
      try { await saveSwitchComment(ids.slice(0, 500), input.value); for (const s of chosenRows.slice(0, 500)) s.comment = input.value.trim(); draw(); }
      catch (e) { window.alert(e.message); }
    };
    return el("div", { class: "filter-row bulk" }, el("b", {}, `${ids.length} selected`), input,
      me.admin ? el("button", { type: "button", class: "btn light", onclick: apply }, "Set comment") : null,
      el("button", { type: "button", class: "btn light", onclick: () => setHidden(ids, true) }, "Hide"),
      ids.some((i) => invView.hidden.has(i)) ? el("button", { type: "button", class: "btn light", onclick: () => setHidden(ids, false) }, "Show") : null);
  };
  const line = (s) => {
    const hidden = invView.hidden.has(s.id);
    return el("tr", { class: hidden ? "down" : "" },
      el("td", {}, tick(`Select ${s.name}`, invView.picked.has(s.id), (on) => { if (on) invView.picked.add(s.id); else invView.picked.delete(s.id); })),
      ...columns().map(([k, , , get]) => (k === "comment" ? commentOf(s) : el("td", { class: k === "mac" || k === "serial" ? "mono" : "" },
        k === "name" ? el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(s.id)}` }, s.name) : get(s)))),
    el("td", {}, el("button", { type: "button", class: "btn light", "aria-label": `${hidden ? "Show" : "Hide"} ${s.name}`,
      onclick: () => setHidden([s.id], !hidden) }, hidden ? "Show" : "Hide")));
  };
  const draw = () => {
    const rows = shown(), away = chosen().filter((s) => invView.hidden.has(s.id)).length;
    const listed = invView.showHidden ? sorted(chosen()) : rows;
    const poe = poeSum(rows.filter((s) => s.poe_budget).map((s) => ({ total: s.poe_budget, used: s.poe_used, away: s.state !== "online" })));
    body.replaceChildren(el("p", { class: "trace-summary" }, `${rows.length} switch${rows.length === 1 ? "" : "es"}`,
      away ? el("span", { class: "muted" }, ` · ${away} hidden `) : "",
      away ? el("button", { type: "button", class: "btn light", onclick: () => { invView.showHidden = !invView.showHidden; draw(); } },
        invView.showHidden ? "Leave out hidden" : "List hidden too") : "",
      away ? el("button", { type: "button", class: "btn light", onclick: () => setHidden([...invView.hidden], false) }, "Show all") : "",
      poe ? el("span", { class: "muted" }, ` · ${poe}`) : ""), bulk(listed),
    listed.length ? el("div", { class: "card scroll" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, el("th", {}, tick("Select all listed", listed.every((s) => invView.picked.has(s.id)),
        (on) => { for (const s of listed) if (on) invView.picked.add(s.id); else invView.picked.delete(s.id); })), ...columns().map(head), el("th", {}, ""))),
      el("tbody", {}, ...listed.flatMap((s, i) => (invGrouped() && s.site !== listed[i - 1]?.site
        ? [el("tr", { class: "group" }, el("th", { colspan: String(columns().length + 2), translate: "no" }, s.site)), line(s)] : [line(s)]))))) : el("p", { class: "muted" }, "No switch to list."));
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
  // one button per vendor that exists in the list, with its count; "Other" for what never told; All is the start
  const vendorRow = () => {
    const counts = new Map();
    for (const s of data.switches) counts.set(vendorOf(s), (counts.get(vendorOf(s)) || 0) + 1);
    if (invView.vendor && !counts.has(invView.vendor)) invView.vendor = "";
    const names = [...counts.keys()].sort((a, b) => (a === "Other") - (b === "Other") || a.localeCompare(b));
    const choose = (name) => el("button", { type: "button", class: "btn light toggle", "aria-pressed": String(invView.vendor === name),
      onclick: () => { invView.vendor = name; filters(); draw(); } }, name || "All", name ? ` (${counts.get(name)})` : ` (${data.switches.length})`);
    return names.length > 1 ? el("div", { class: "filter-row" }, el("b", {}, "Vendor"), choose(""), ...names.map(choose)) : "";
  };
  const filters = () => bar.replaceChildren(
    el("div", { class: "filter-row" }, el("b", {}, "Sites"),
      el("button", { type: "button", class: "btn light", onclick: () => { invView.sites.clear(); filters(); draw(); } }, "All"),
      ...data.sites.map((site) => pick(site.name, invView.sites.has(site.id), (on) => {
        if (on) invView.sites.add(site.id); else invView.sites.delete(site.id);
        draw();
      }))),
    vendorRow(),
    el("div", { class: "filter-row" }, el("b", {}, "Columns"), ...INV_COLUMNS.map(([k, title]) => pick(title, !off.has(k), (on) => {
      if (on) off.delete(k); else off.add(k);
      try { localStorage.setItem("inventoryOff", JSON.stringify([...off])); } catch { /* not kept */ }
      draw();
    }))),
    el("div", { class: "filter-row" },
      pick("Group by site", invGrouped(), (on) => {
        try { localStorage.setItem("inventoryBySite", on ? "1" : "0"); } catch { /* not kept */ }
        draw();
      }),
      el("button", { type: "button", class: "btn light", title: "Read the switches of the ticked sites now (all sites when none is ticked)",
        ...(invView.refreshing ? { disabled: "" } : {}),
        onclick: (e) => invRefresh(data.sites.filter((s) => !invView.sites.size || invView.sites.has(s.id)).map((s) => s.id), e.target) }, "Refresh"),
      el("button", { type: "button", class: "btn light", title: "The list as shown, as a PDF", onclick: async () => {
        try { await downloadList(spec(), await handoutChoice()); } catch (e) { window.alert(e.message); }
      } }, "Handout (PDF)"),
      el("button", { type: "button", class: "btn light", title: "The list as shown, as a CSV file", onclick: () => {
        try { downloadCSV(spec()); } catch (e) { window.alert(e.message); }
      } }, "Export CSV"),
      me.admin ? el("a", { class: "btn light", href: "/api/export/netbox", download: "netbox-import.zip",
        title: "All sites, switches, VLANs, ports and cables as CSV files for the bulk import of NetBox" }, "NetBox export (ZIP)") : null));
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Switches"), el("a", { class: "nlink", href: "#/" }, "← Sites")), bar, body);
  filters();
  draw();
}

// The same facts on the page of one switch, for everybody who may see it.
function detailsCard(sw) {
  const d = sw.data, hw = d.hw || {};
  const state = sw.disabled ? "disabled" : sw.error ? "offline" : "online";
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Switch details")),
    ...[["Site", sw.preview ? "Not added" : sw.site.name], ["Name", sw.name], ["IP address", sw.host], ["Model", d.model], ["Serial number", hw.serial],
      ["Firmware", hw.firmware], ["Boot code", hw.boot], ["MAC address", hw.mac], ["Uptime", invUptime(d.sys?.uptime_s)], ["Status", state],
      ["Last seen", invSeen(sw.last_ok)]].map(([k, v]) => el("div", { class: "card-row" }, el("span", { class: "muted" }, k), el("span", {}, v || "–"))));
}
