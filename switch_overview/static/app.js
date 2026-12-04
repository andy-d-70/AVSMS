// Web UI. Security: device data is only ever inserted via textContent / text nodes
// (never innerHTML); colours are set through the CSSOM or SVG attributes (CSP).
"use strict";
const $ = (s) => document.querySelector(s);
const NS = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined && c !== false) e.append(c);
  return e;
}
function svg(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.append(e);
  return e;
}

class LoginRequired extends Error {}
async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) } });
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new LoginRequired("login required"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

function showLogin() {
  navigation++;                       // drop answers that are still on their way
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  for (const m of document.querySelectorAll(".menu:popover-open")) m.hidePopover();
  $("#app").hidden = true;
  $("#sites").replaceChildren(); $("#switch").replaceChildren(); $("#crumb").replaceChildren();
  $("#login-page").hidden = false;
}

function age(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  return s < 120 ? `${s} s ago` : s < 7200 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
}

// --- VLAN colours -------------------------------------------------------------
let colors = {};
let me = {};                          // /api/me: name and permissions
const isDark = (c) => {               // needs a light outline on the dark chassis
  const m = /^#(..)(..)(..)$/.exec(c);
  return !!m && m.slice(1).reduce((sum, h, i) => sum + parseInt(h, 16) * [0.299, 0.587, 0.114][i], 0) < 60;
};
function color(vid) {
  if (colors[vid]) return colors[vid];
  if (Number(vid) === 1) return "#8d949d";
  return `hsl(${Math.round((Number(vid) * 137.508) % 360)} 55% 42%)`;     // stable fallback
}
function textOn(bg) {                 // dark text on light configured colours
  const m = /^#(..)(..)(..)$/.exec(bg);
  if (!m) return "#fff";
  const [r, g, b] = m.slice(1).map((h) => parseInt(h, 16));
  return 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#1f2328" : "#fff";
}
function vlanName(vid, names) {       // do not repeat an ID the name already starts with: "20 Video", not "20 20 Video"
  const name = (names || {})[vid] || "";
  return name.startsWith(String(vid)) ? name : `${vid} ${name}`.trim();
}
function chip(vid, names, tagged) {
  const e = el("span", { class: tagged ? "chip t" : "chip", title: vlanName(vid, names) },
    tagged ? String(vid) : vlanName(vid, names));
  if (tagged) e.style.setProperty("--c", color(vid));
  else { e.style.background = color(vid); e.style.color = textOn(color(vid)); }
  return e;
}

// --- SVG front panel ------------------------------------------------------------
// ports: [{port, fiber, up, disabled, vid (untagged or null), tagged: []}]
// Models whose front panel has all ports in one row (add only after checking the hardware).
const SINGLE_ROW = new Set(["M4250-10G2XF-PoE+"]);
let panelCount = 0;
function panel(model, ports, { mini = false, onSelect = null } = {}) {
  // consecutive ports of the same media form one block; odd above, even below
  const blocks = [];
  for (const p of ports) {
    const last = blocks[blocks.length - 1];
    if (last && last.fiber === p.fiber) last.ports.push(p);
    else blocks.push({ fiber: p.fiber, ports: [p] });
  }
  const flat = SINGLE_ROW.has(model);
  const left = mini ? 28 : 160, top = mini ? 24 : 38, bot = mini ? 70 : 96;
  const H = flat ? (mini ? 72 : 112) : (mini ? 118 : 168);
  let x = left;
  const places = [];
  for (const b of blocks) {
    const cols = flat ? b.ports.length : Math.ceil(b.ports.length / 2), pitch = b.fiber ? 58 : 46;
    b.ports.forEach((p, i) => {
      const c = flat ? i : Math.floor(i / 2), gap = b.fiber || flat ? 0 : Math.floor(c / 6) * 16;
      const lower = !flat && i % 2 === 1;
      places.push({ p, x: x + c * pitch + gap, y: lower ? bot : top, isTop: !lower });
    });
    x += cols * pitch + (b.fiber || flat ? 0 : Math.floor((cols - 1) / 6) * 16) + 28;
  }
  const W = Math.max(x + (mini ? 8 : 16), mini ? 330 : 520);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  if (!mini) root.style.maxWidth = `${Math.round(W * 1.5)}px`;
  const hatch = `hatch${++panelCount}`;
  const pat = svg("pattern", { id: hatch, width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, svg("defs", {}, root));
  svg("rect", { width: 6, height: 6, fill: "#d9dde3" }, pat); svg("rect", { width: 3, height: 6, fill: "#8d949d" }, pat);
  svg("rect", { x: 1, y: 1, width: W - 2, height: H - 2, rx: 6, fill: "#24272d", stroke: "#3a3e46", "stroke-width": 2 }, root);
  for (const ex of [8, W - 16]) svg("rect", { x: ex, y: 10, width: 8, height: H - 20, rx: 2, fill: "#1a1c20" }, root);
  if (!mini && model) {
    const cut = model.indexOf("-");
    svg("text", { x: 28, y: 46, fill: "#c9ced6", "font-size": 15, "font-weight": 700 }, root).textContent = cut > 0 ? model.slice(0, cut) : model;
    if (cut > 0) svg("text", { x: 28, y: 65, fill: "#8b929c", "font-size": 11 }, root).textContent = model.slice(cut + 1);
  }
  const marks = new Map();
  for (const { p, x: px, y, isTop } of places) {
    const w = p.fiber ? 46 : 36, h = p.fiber ? 24 : 30, py = p.fiber ? y + 3 : y;
    const g = svg("g", { class: "port" }, root);
    const fill = p.vid !== null ? color(p.vid) : p.tagged.length ? `url(#${hatch})` : "#4b5059";
    const body = svg("g", { opacity: p.up ? 1 : 0.4 }, g);
    const edge = isDark(fill) ? "#aeb4bd" : "#0d0e10";
    if (p.fiber) {
      svg("rect", { x: px, y: py, width: w, height: h, rx: 2, fill, stroke: edge, "stroke-width": 2 }, body);
      svg("rect", { x: px + 6, y: py + 6, width: w - 12, height: h - 12, rx: 1, fill: "#000", opacity: 0.3 }, body);
    } else {                          // RJ45 outline with latch notch
      const s = (w - 14) / 2;
      const d = isTop ? `M${px},${y} h${w} v${h} h-${s} v4 h-14 v-4 h-${s} z`
        : `M${px},${y + 4} h${s} v-4 h14 v4 h${s} v${h} h-${w} z`;
      svg("path", { d, fill, stroke: edge, "stroke-width": 2 }, body);
    }
    if (!mini) {
      svg("text", { x: px + w / 2, y: py + h / 2 + 5, "text-anchor": "middle", "font-size": 12, "font-weight": 700,
        fill: p.vid !== null ? textOn(color(p.vid)) : p.tagged.length ? "#222" : "#fff" }, body).textContent = p.port;
    }
    if (p.disabled) svg("path", { d: `M${px + 6},${py + 5} l${w - 12},${h - 10} M${px + w - 6},${py + 5} l-${w - 12},${h - 10}`, stroke: "#fff", "stroke-width": 2.5 }, g);
    if (p.tagged.length) {            // colour strip: above the top row, below the bottom row
      const seg = w / p.tagged.length, sy = isTop ? y - 9 : y + h + (p.fiber ? 6 : 7);
      p.tagged.forEach((v, i) => svg("rect", { x: px + i * seg, y: sy, width: Math.max(seg - 1, 1), height: 5, fill: color(v),
        ...(isDark(color(v)) ? { stroke: "#aeb4bd", "stroke-width": 1 } : {}) }, g));
    }
    if (p.up && !mini) svg("circle", { cx: px + w - 4, cy: isTop ? y + h + 9 : y - 6, r: 2.5, fill: "#3ddc84" }, g);
    if (onSelect) {
      marks.set(p.port, svg("rect", { x: px - 5, y: y - 13, width: w + 10, height: h + 28, rx: 5, fill: "transparent", class: "mark" }, g));
      g.addEventListener("click", () => onSelect(p.port, true));
      g.addEventListener("mouseenter", () => onSelect(p.port, false));
    }
  }
  return { node: root, select: (n) => marks.forEach((m, port) => m.classList.toggle("on", port === n)) };
}

// --- site overview --------------------------------------------------------------
const openSites = new Set();
let sitesInitialised = false, filterText = "";

const state = (sw) => (!sw.last_ok ? (sw.error ? "bad" : "none") : sw.error ? "bad" : "ok");
const dot = (kind) => el("span", { class: `dot ${kind}` });

function tile(sw) {
  const sum = sw.summary || {};
  const ports = (sum.panel || []).map(([port, fiber, s, vid, tagged]) =>
    ({ port, fiber: !!fiber, up: s === 2, disabled: s === 0, vid, tagged }));
  const picture = ports.length ? panel(sum.model, ports, { mini: true }).node
    : el("div", { class: "nopanel" }, "no port data yet");
  const note = sw.error ? (sw.last_ok ? `unreachable · data from ${age(sw.last_ok)}` : `unreachable: ${sw.error}`)
    : sw.last_ok ? `updated ${age(sw.last_ok)}` : "no data yet";
  return el("a", { class: sw.error ? "tile offline" : "tile", href: `#/switch/${encodeURIComponent(sw.id)}` },
    picture,
    el("div", { class: "t1" }, dot(state(sw)), sw.name),
    el("div", { class: "t2" }, el("span", { class: "ip" }, sw.host), el("span", {}, sum.model || "")),
    el("div", { class: "t3" }, el("span", {}, note),
      el("span", {}, sum.ports_total ? `${sum.ports_up}/${sum.ports_total} up` : "")));
}

function renderSites(data, discovered = []) {
  colors = data.vlan_colors || {};
  const all = data.sites.flatMap((s) => s.switches);
  if (!sitesInitialised) { sitesInitialised = true; if (data.sites[0]) openSites.add(data.sites[0].id); }
  const list = el("div");
  const draw = () => {
    const q = filterText.trim().toLowerCase();
    list.replaceChildren(...data.sites.map((site) => {
      const hit = (sw) => !q || [site.name, sw.name, sw.host, (sw.summary || {}).model || ""].join(" ").toLowerCase().includes(q);
      const shown = site.switches.filter(hit);
      if (q && !shown.length) return null;
      const open = q ? true : openSites.has(site.id);
      const bad = site.switches.filter((s) => s.error).length;
      return el("section", { class: open ? "site-row open" : "site-row" },
        el("button", { class: "head", type: "button", "aria-expanded": String(open),
          onclick: () => { if (openSites.has(site.id)) openSites.delete(site.id); else openSites.add(site.id); draw(); } },
          el("span", { class: "chev" }, open ? "▼" : "▶"),
          el("span", { class: "name" }, site.name), el("span", { class: "muted" }, site.description || ""),
          el("span", { class: "stats" }, `${site.switches.length} switch${site.switches.length === 1 ? "" : "es"}`,
            el("span", {}, dot(bad ? "bad" : "ok"), bad ? ` ${bad} unreachable` : " all reachable"))),
        open ? el("div", { class: "tiles" }, ...shown.map(tile)) : null);
    }).filter(Boolean));
  };
  const search = el("input", { class: "search", type: "search", placeholder: "Search site, switch, IP, model", value: filterText,
    oninput: (e) => { filterText = e.target.value; draw(); } });
  draw();
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Sites"),
    el("span", { class: "muted" }, `${data.sites.length} sites · ${all.length} switches · ${all.filter((s) => s.error).length} unreachable`),
    search, me.can_discover ? el("button", { class: "btn light", type: "button", onclick: () => openManual(data.sites) }, "Add switch") : null,
    me.can_edit_colors ? el("button", { class: "btn light", type: "button", onclick: openImport }, "Import VLAN colours") : null), list, discoveredCard(discovered, data.sites) || "");
}

// --- LLDP neighbours ------------------------------------------------------------
const switchLink = (id, label) => el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(id)}` }, label);

// buttons for one discovered entry (port details and list on the sites page)
function entryActions(e) {
  if (e.switch_id) return [switchLink(e.switch_id, "Open this switch →")];
  return [e.this_site ? el("button", { class: "btn act", type: "button", onclick: () => openAdd(e, "this") }, `Add to ${e.this_site.name}`) : null,
    el("button", { class: "btn act", type: "button", onclick: () => openAdd(e, "new") }, "Add to new site")];
}

function discoveryResult(r) {
  if (!r.ok) return el("div", { class: "found" }, `${r.address} did not answer: ${r.error}`);
  const e = r.entry;
  return el("div", { class: "found" }, el("b", {}, e.name || e.host),
    el("div", {}, `${e.model || "unknown model"} · ${e.host}`), el("div", { class: "faint" }, e.descr || ""),
    el("div", { class: "choices" }, ...entryActions(e)),
    el("div", { class: "faint" }, dnsText(e)),
    el("div", { class: "faint" }, "Also listed under “Discovered switches” on the Sites page."));
}

// --- adding discovered switches ---------------------------------------------------
let adding = null, snmpSources = [];
// where: this | existing | new | choose (then the dialog offers the list of sites)
function openAdd(entry, where, site = null, sites = []) {
  adding = { entry, where, site };
  $("#add-title").textContent = where === "choose" ? "Add switch" : where === "new" ? "Add to new site" : `Add to ${(site || entry.this_site).name}`;
  $("#add-what").textContent = [entry.model || "unknown model", entry.host, entry.ptr].filter(Boolean).join(" · ");
  $("#add-dns").textContent = dnsText(entry);
  $("#add-name").value = (entry.name || entry.ptr.split(".")[0] || entry.host).slice(0, 64);
  $("#add-choice").replaceChildren(...sites.map((s) => el("option", { value: s.id }, s.name)), el("option", { value: "" }, "New site …"));
  $("#add-choice-row").hidden = where !== "choose";
  $("#add-site").value = "";
  siteFields();
  $("#add-msg").textContent = "";
  $("#add").showModal();
}
function siteFields() {
  const isNew = adding.where === "new" || (adding.where === "choose" && !$("#add-choice").value);
  $("#add-site-row").hidden = !isNew;
  $("#add-site").required = isNew;
}
const dnsText = (e) => (!e.ptr ? "DNS: no PTR record for this address."
  : e.ptr_ok ? `DNS: PTR ${e.ptr}, and its A record points back to ${e.host}.`
    : `DNS warning: PTR says ${e.ptr}, but that name does not point back to ${e.host}.`);
$("#add-choice").addEventListener("change", siteFields);
$("#add form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const chosen = $("#add-choice").value;
  const where = adding.where !== "choose" ? adding.where : chosen ? "existing" : "new";
  const siteId = adding.where === "choose" ? chosen : adding.site ? adding.site.id : "";
  try {
    const r = await api(`/api/discovered/${encodeURIComponent(adding.entry.host)}/add`, { method: "POST",
      body: JSON.stringify({ name: $("#add-name").value, site: where, site_id: siteId, site_name: $("#add-site").value }) });
    openSites.add(r.site_id);
    $("#add").close(); await render();
  } catch (e) { $("#add-msg").textContent = e.message; }
});
$("#add-cancel").addEventListener("click", () => $("#add").close());

// --- switch entered by hand ---------------------------------------------------------
let manualSites = [];
function openManual(sites) {
  manualSites = sites;
  $("#manual-address").value = "";
  $("#manual-snmp").replaceChildren(...snmpSources.map((s) => el("option", { value: s.id }, s.name)));
  $("#manual-msg").textContent = "";
  $("#manual").showModal();
}
$("#manual form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const button = $("#manual-check");
  button.disabled = true; $("#manual-msg").textContent = "Looking up and asking the switch …";
  try {
    const r = await api("/api/discovered/check", { method: "POST",
      body: JSON.stringify({ address: $("#manual-address").value.trim(), snmp_from: $("#manual-snmp").value }) });
    if (!$("#manual").open) return;
    if (r.ok) { $("#manual").close(); await render(); openAdd(r.entry, "choose", null, manualSites); }
    else $("#manual-msg").textContent = `${r.address} did not answer: ${r.error}`;
  } catch (e) { $("#manual-msg").textContent = e.message; }
  finally { button.disabled = false; }
});
$("#manual-cancel").addEventListener("click", () => $("#manual").close());

async function forgetEntry(e) {
  const question = e.added ? `Remove ${e.host} from the overview and from this list?` : `Remove ${e.host} from this list?`;
  if (!window.confirm(question)) return;
  try { await api(`/api/discovered/${encodeURIComponent(e.host)}`, { method: "DELETE" }); await render(); }
  catch (err) { window.alert(err.message); }
}

// "☰" menu of one row. A popover lies above the table, so it is never clipped.
function entryMenu(e, sites) {
  const menu = el("div", { class: "menu", popover: "auto" });
  const item = (label, action) => el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label);
  if (e.switch_id) menu.append(item("Open this switch", () => { location.hash = `#/switch/${encodeURIComponent(e.switch_id)}`; }));
  else if (!e.added) {
    menu.append(el("h4", {}, "Add to site"), ...sites.map((s) =>
      item(e.this_site && e.this_site.id === s.id ? `${s.name} (seen here)` : s.name, () => openAdd(e, "existing", s))),
      item("New site …", () => openAdd(e, "new")), el("hr"));
  }
  if (e.added || !e.switch_id) menu.append(item("Remove", () => forgetEntry(e)));
  const button = el("button", { class: "btn light burger", type: "button", "aria-label": `Actions for ${e.name || e.host}` }, "☰");
  button.popoverTargetElement = menu;
  menu.addEventListener("toggle", (ev) => {
    if (ev.newState !== "open") return;
    const b = button.getBoundingClientRect(), h = menu.offsetHeight;
    menu.style.left = `${Math.max(8, b.right - menu.offsetWidth)}px`;
    menu.style.top = `${b.bottom + h + 8 > window.innerHeight ? Math.max(8, b.top - h - 4) : b.bottom + 4}px`;
  });
  return [button, menu];
}

function discoveredCard(entries, sites) {
  if (!entries.length) return null;
  const status = (e) => (e.switch_id ? (e.added ? "added here" : "in config.yaml") : e.added ? "added, inactive" : "not added");
  return el("div", { class: "card discovered" },
    el("div", { class: "card-head" }, el("h2", {}, "Discovered switches"), el("span", { class: "muted" }, `${entries.length} found on request or entered by hand`)),
    el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, ...["Name", "Model", "Address", "DNS name", "Seen on", "Found", "Status", ""].map((t) => el("th", {}, t)))),
      el("tbody", {}, ...entries.map((e) => el("tr", {},
        el("td", { class: "num", title: e.descr || "" }, e.name || "–"), el("td", {}, e.model || "–"), el("td", {}, e.host),
        el("td", { title: dnsText(e) }, e.ptr ? `${e.ptr}${e.ptr_ok ? "" : " ⚠"}` : "–"),
        el("td", {}, e.seen_on ? `${e.seen_on.name}, port ${e.seen_on.port}` : "entered by hand"), el("td", {}, age(e.found_at)), el("td", {}, status(e)),
        el("td", { class: "actions-cell" }, ...entryMenu(e, sites)))))));
}


function neighborActions(sw, port, found) {
  const n = port.lldp;
  if (!n) return null;
  if (n.switch_id) return el("div", { class: "actions" }, switchLink(n.switch_id, "Open this switch →"));
  if (!me.can_discover) return el("div", { class: "actions faint" }, "Discovery is not enabled for you (config.yaml: discovery).");
  const out = el("div", {}, found.has(port.port) ? discoveryResult(found.get(port.port)) : null);
  const button = el("button", { class: "btn", type: "button", onclick: async () => {
    button.disabled = true; out.replaceChildren(el("div", { class: "faint" }, "Asking the neighbour …"));
    try {
      const r = await api(`/api/switches/${encodeURIComponent(sw.id)}/ports/${port.port}/discover`, { method: "POST" });
      found.set(port.port, r); out.replaceChildren(discoveryResult(r));
    } catch (e) { out.replaceChildren(el("div", { class: "found" }, e.message)); }
    button.disabled = false;
  } }, "Discover this neighbour");
  return el("div", { class: "actions" }, button, out);
}

// --- switch view ----------------------------------------------------------------
// what stays when the same switch is drawn again: clicked port and discovery results
let viewed = { id: null, pinned: null, found: new Map() };
function speed(p) {
  if (p.admin === "down") return "disabled";
  if (p.oper !== "up") return p.oper;
  return !p.speed ? "up" : p.speed >= 1000 ? `${p.speed / 1000}G` : `${p.speed}M`;
}
const neighbor = (p) => (p.lldp ? p.lldp.sys_name || p.lldp.port_id || "" : "");

function sidebar(data, activeId) {
  return el("aside", { class: "sidebar" }, el("h3", {}, "Sites"), ...data.sites.flatMap((site) => [
    el("div", { class: "sside" }, site.name, el("small", {}, String(site.switches.length))),
    ...site.switches.map((sw) => el("a", { class: sw.id === activeId ? "sw active" : "sw", href: `#/switch/${encodeURIComponent(sw.id)}` },
      dot(state(sw)), el("span", { class: "swname" }, sw.name), el("span", { class: "ip" }, sw.host)))]));
}

function renderSwitch(sites, sw) {
  colors = sw.vlan_colors || {};
  const d = sw.data;
  $("#crumb").replaceChildren(el("a", { href: "#/" }, sw.site.name), el("span", { class: "sep" }, "›"),
    el("b", {}, sw.name), el("span", { class: "ip" }, sw.host), el("span", { class: "model" }, d ? d.model || "" : ""));
  $("#fresh").replaceChildren(dot(sw.error ? "bad" : "ok"),
    sw.error ? (sw.last_ok ? `last poll failed · data from ${age(sw.last_ok)}` : "last poll failed · no data yet") : `updated ${age(sw.last_ok)}`,
    sw.refreshing ? " · updating …" : "");
  const content = el("main", { class: "content" });
  $("#switch").replaceChildren(sidebar(sites, sw.id), content);
  if (sw.error) content.append(el("p", { class: "alert" }, `Switch did not answer: ${sw.error}`));
  if (!d) { content.append(el("p", {}, "No data from this switch yet.")); return; }

  const names = d.vlans || {};
  const detail = el("div", { class: "detail" });
  const rows = new Map();
  let front;
  if (viewed.id !== sw.id) viewed = { id: sw.id, pinned: null, found: new Map() };
  const found = viewed.found;         // discovery results by port
  const select = (n, click) => {
    const p = d.ports.find((q) => q.port === n);
    if (!p || (viewed.pinned !== null && !click)) return;   // hovering must not replace a clicked port
    if (click) viewed.pinned = n;
    front.select(n);
    rows.forEach((tr, port) => tr.classList.toggle("selected", port === n));
    const line = (k, v) => el("div", { class: "row" }, el("span", {}, k), el("span", {}, v || "–"));
    detail.replaceChildren(el("h4", {}, `Port ${p.port}`),
      el("div", { class: "nbr" }, line("Neighbor", neighbor(p)),
        line("Neighbor address", p.lldp ? p.lldp.address : ""),
        line("Neighbor port", p.lldp ? p.lldp.port_desc || p.lldp.port_id || "" : "")),
      line("Link", `${speed(p)}${p.media === "fiber" ? " · SFP" : ""}`),
      line("Description", p.alias),
      line("Untagged", p.untagged.map((v) => vlanName(v, names)).join(", ") || (p.pvid ? `PVID ${p.pvid}` : "")),
      line("Tagged", p.tagged.map((v) => vlanName(v, names)).join(", ")),
      line("PoE", p.poe), line("ifName", p.name), neighborActions(sw, p, found) || "");
  };
  front = panel(d.model, d.ports.map((p) => ({ port: p.port, fiber: p.media === "fiber", up: p.oper === "up",
    disabled: p.admin === "down", vid: p.untagged.length ? p.untagged[0] : null, tagged: p.tagged })), { onSelect: select });

  const used = [...new Set(d.ports.flatMap((p) => [...p.untagged, ...p.tagged]))].sort((a, b) => a - b);
  const legend = el("div", { class: "legend" }, ...used.map((v) => {
    const u = d.ports.filter((p) => p.untagged.includes(v)).length, t = d.ports.filter((p) => p.tagged.includes(v)).length;
    const box = el("span", { class: "box" }); box.style.background = color(v);
    return el("span", { class: "item" }, box, el("b", {}, vlanName(v, names)),
      el("span", { class: "muted" }, [u ? `${u} untagged` : "", t ? `${t} tagged` : ""].filter(Boolean).join(" · ")));
  }), el("span", { class: "hint" }, "strip = tagged VLANs · hatched = tagged only · faded = no link · ✕ = disabled"));

  content.append(el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, "Front panel"), el("span", { class: "muted" }, "port colour = untagged VLAN")),
    el("div", { class: "panel-grid" }, el("div", { class: "panel-wrap" }, front.node), detail), legend));

  const row = (p) => {
    const tr = el("tr", { class: p.oper === "up" ? "" : "down", onclick: () => select(p.port, true) },
      el("td", { class: "num" }, String(p.port)),
      el("td", {}, dot(p.oper === "up" ? "ok" : "none"), ` ${speed(p)}`),
      el("td", { class: "descr", title: p.alias || "" }, p.alias || ""),
      el("td", {}, ...(p.untagged.length ? p.untagged.map((v) => chip(v, names)) : [p.pvid && !p.tagged.length ? `PVID ${p.pvid}` : "–"])),
      el("td", {}, ...p.tagged.map((v) => chip(v, names, true))),
      el("td", { class: p.poe === "delivering" ? "poe" : "muted" }, p.poe === "delivering" ? "on" : p.poe === "fault" ? "fault" : ""),
      el("td", {}, p.lldp && p.lldp.switch_id ? switchLink(p.lldp.switch_id, neighbor(p) || "known switch") : neighbor(p)));
    rows.set(p.port, tr);
    return tr;
  };
  const table = (part) => el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Port", "Link", "Description", "Untagged", "Tagged", "PoE", "Neighbor (LLDP)"].map((t) => el("th", {}, t)))),
    el("tbody", {}, ...part.map(row)));
  // two tables side by side only where they fit; otherwise one table, one header
  const half = d.ports.length > 16 && window.matchMedia("(min-width:2200px)").matches ? Math.ceil(d.ports.length / 2) : d.ports.length;
  content.append(el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, "Ports"), el("span", { class: "muted" },
      `${d.ports.length} ports · ${d.ports.filter((p) => p.oper === "up").length} up · ${d.ports.filter((p) => p.tagged.length).length} with tagged VLANs`)),
    el("div", { class: half < d.ports.length ? "tables split" : "tables" },
      table(d.ports.slice(0, half)), half < d.ports.length ? table(d.ports.slice(half)) : null)));
  const first = d.ports.find((p) => p.port === viewed.pinned) || d.ports.find((p) => p.oper === "up") || d.ports[0];
  if (first) select(first.port, first.port === viewed.pinned);
}

// --- VLAN colour import ------------------------------------------------------------
// The switch export is read HERE, in the browser. It can contain passwords, so it is
// never uploaded: only VLAN IDs and colours from the "!vlan:<id>{json}" lines are sent.
function parseExport(text) {
  const out = new Map();
  for (const raw of text.split(/\r?\n/)) {
    const m = /^\s*!?vlan:(\d{1,4})\s*(\{.*\})\s*$/.exec(raw);
    if (!m) continue;
    let o;
    try { o = JSON.parse(m[2]); } catch { continue; }
    const vid = Number(m[1]);
    if (vid < 1 || vid > 4094 || typeof o.color !== "string" || !/^#[0-9a-fA-F]{6}$/.test(o.color)) continue;
    out.set(vid, { color: o.color.toLowerCase(), name: typeof o.profileName === "string" ? o.profileName.slice(0, 64) : "" });
  }
  return out;
}

let imported = new Map();
const swatch = (c) => { const s = el("span", { class: "box" }); if (c) s.style.background = c; return s; };

function openImport() {
  imported = new Map();
  $("#import-file").value = ""; $("#import-preview").replaceChildren(); $("#import-msg").textContent = "";
  $("#import-apply").disabled = true;
  $("#import").showModal();
}

$("#import-file").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  imported = new Map();
  $("#import-preview").replaceChildren(); $("#import-apply").disabled = true;
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) { $("#import-msg").textContent = "File is larger than 5 MB."; return; }
  imported = parseExport(await file.text());
  if (!imported.size) { $("#import-msg").textContent = "No VLAN colour lines found. Is this the text export of the switch?"; return; }
  let changes = 0;
  const rows = [...imported].sort((a, b) => a[0] - b[0]).map(([vid, v]) => {
    const old = colors[vid], changed = old !== v.color;
    changes += changed ? 1 : 0;
    return el("tr", {}, el("td", { class: "num" }, String(vid)), el("td", {}, v.name),
      el("td", {}, swatch(color(vid)), old ? ` ${old}` : " automatic"),
      el("td", {}, swatch(v.color), ` ${v.color}`), el("td", {}, changed ? "new" : "same"));
  });
  $("#import-preview").replaceChildren(el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["VLAN", "Name in export", "Now", "Import", ""].map((t) => el("th", {}, t)))),
    el("tbody", {}, ...rows)));
  $("#import-msg").textContent = `${imported.size} VLANs found, ${changes} change(s).`;
  $("#import-apply").disabled = !changes;
});

async function sendColors(options) {
  try {
    await api("/api/vlan-colors", options);
    $("#import").close(); await render();
  } catch (e) { $("#import-msg").textContent = e.message; }
}
$("#import-apply").addEventListener("click", () => sendColors({ method: "POST",
  body: JSON.stringify({ colors: Object.fromEntries([...imported].map(([vid, v]) => [vid, v.color])) }) }));
$("#import-reset").addEventListener("click", () => {
  if (window.confirm("Remove all imported colours for all users?")) sendColors({ method: "DELETE" });
});
$("#import-cancel").addEventListener("click", () => $("#import").close());

// --- navigation ------------------------------------------------------------------
let navigation = 0;
async function render() {
  const nav = ++navigation;
  const match = /^#\/switch\/(.+)$/.exec(location.hash);
  try {
    me = await api("/api/me");
    if (nav !== navigation) return;
    document.title = me.title; $("#title").textContent = me.title; $("#who").textContent = me.user;
    $("#login-page").hidden = true; $("#app").hidden = false;
    $("#sites").hidden = !!match; $("#switch").hidden = !match;
    if (match && !$("#switch").childElementCount) $("#switch").replaceChildren(el("p", { class: "content" }, "Loading ..."));
    // fetched side by side: each waits for the network only once
    const [sites, second] = await Promise.all([api("/api/sites"),
      match ? api(`/api/switches/${match[1]}`)                 // already URL-encoded
        : me.can_discover ? api("/api/discovered") : null]);
    if (nav !== navigation) return;
    if (!match) {
      const found = second || { entries: [], snmp_sources: [] };
      snmpSources = found.snmp_sources;
      const discovered = found.entries;
      if (nav !== navigation) return;
      $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderSites(sites, discovered); return;
    }
    renderSwitch(sites, second);
    if (second.refreshing) follow(nav, match[1], sites, second.last_poll);
  } catch (e) {
    if (e instanceof LoginRequired || nav !== navigation) return;
    const target = match ? $("#switch") : $("#sites");
    target.replaceChildren(el("p", { class: "alert content" }, `Could not load: ${e.message}`));
  }
}

// the page shows stored data at once; fetch again until the running poll is done
async function follow(nav, id, sites, before) {
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    if (nav !== navigation) return;
    const sw = await api(`/api/switches/${id}`).catch(() => null);
    if (nav !== navigation || !sw) return;
    if (sw.last_poll !== before) { renderSwitch(sites, { ...sw, refreshing: false }); return; }
  }
}

$("#login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target, f = new FormData(form);
  $("#login-error").textContent = "";
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify({ username: f.get("username"), password: f.get("password") }) });
    form.reset(); await render();
  } catch (e) { $("#login-error").textContent = e.message; }
});
$("#logout").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  openSites.clear(); sitesInitialised = false; filterText = "";
  history.replaceState(null, "", "#/");
  showLogin();
});
$("#refresh").addEventListener("click", render);
window.addEventListener("hashchange", () => { window.scrollTo(0, 0); render(); });
render();
