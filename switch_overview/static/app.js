// Web UI. Security: device data is only ever inserted via textContent / text nodes
// (never innerHTML); colours are set through the CSSOM or SVG attributes (CSP).
"use strict";
const $ = (s) => document.querySelector(s);
const NS = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) {
      e.addEventListener(k.slice(2), v);
      if (k === "onclick" && tag === "tr") e.style.cursor = "pointer";      // a row looks clickable only when it is
    }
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
let seenChanges = null, background = false;     // see heartbeat()
for (const kind of ["pointerdown", "keydown"]) document.addEventListener(kind, () => { background = false; }, { capture: true });
let pointerHeld = false;                         // never redraw under a drag
for (const kind of ["pointerdown", "pointerup", "pointercancel"]) document.addEventListener(kind, () => { pointerHeld = kind === "pointerdown"; }, { capture: true });
// After an update an open tab still runs the old program. The server says which one it has; when that is another one,
// the next change of page loads everything anew (unsaved.js runs first, so typed entries are asked about).
const UI_BUILD = new URL(document.currentScript.src).searchParams.get("v");
let uiStale = false;
window.addEventListener("hashchange", (e) => { if (uiStale) { e.stopImmediatePropagation(); location.reload(); } });

// Something runs: a bar at the top, for every request of somebody's doing that takes noticeably long
let pending = 0, busyTimer = 0;
function busy(step) {
  pending += step;
  clearTimeout(busyTimer);
  if (pending > 0) busyTimer = setTimeout(() => document.documentElement.classList.add("working"), 350);
  else { document.documentElement.classList.remove("working"); settle(); }
}

// A job that goes on after its request has been answered: the bar stays until the job is done
const jobs = new Set();
function working(key, on) {
  if (!!on === jobs.has(key)) return;
  if (on) jobs.add(key); else jobs.delete(key);
  busy(on ? 1 : -1);
}

// Every refresh by hand turns at its own button until the answer is there
let settleTimer = 0;
function settle() {
  clearTimeout(settleTimer);
  settleTimer = setTimeout(() => { if (pending <= 0) for (const b of document.querySelectorAll(".turning")) b.classList.remove("turning"); }, 500);   // a page asks several times in a row
}
document.addEventListener("click", (e) => {
  const button = e.target.closest?.(".refresh, .panel-refresh, #refresh");
  if (button) { button.classList.add("turning"); settle(); }
}, true);

async function api(path, opts = {}) {
  const shown = !background;
  if (shown) busy(1);
  try {
    return await request(path, opts);
  } finally {
    if (shown) busy(-1);
  }
}

async function request(path, opts) {
  if (opts.method && opts.method !== "GET" && path !== "/api/session") seenChanges = null;     // what I change myself is drawn already
  const r = await fetch(path, { credentials: "same-origin", ...opts,
    headers: { "Content-Type": "application/json", ...(background ? { "x-background": "1" } : {}), ...(opts.headers || {}) } });
  const build = r.headers.get("x-ui-build");
  if (UI_BUILD && build && build !== UI_BUILD) uiStale = true;
  if (r.status === 401 && path !== "/api/login") {
    try { sessionStorage.setItem("lostSession", "1"); } catch { /* not kept */ }       // not a log out by the user: no map window at the next login
    showLogin();
    throw new LoginRequired("login required");
  }
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === "string" ? detail : Array.isArray(detail) ? "Please check the entries." : r.statusText);
  }
  return r.json();
}

// Logout without activity. The server decides; this page reports real activity and
// looks every few seconds whether it is still logged in, so nothing stays on screen.
let idleTimer = 0, idleEvery = 0, idleSent = 0;
function watchIdle(minutes) {
  clearInterval(idleTimer);
  idleEvery = minutes ? Math.min(30, minutes * 15) * 1000 : 0;
  if (idleEvery) idleTimer = setInterval(stillLoggedIn, idleEvery);
}
async function stillLoggedIn() {
  if (!idleEvery) return;
  const minutes = me.idle_minutes;
  try { await api("/api/session"); }
  catch (e) {
    if (e instanceof LoginRequired) $("#login-error").textContent = `Logged out after ${minutes} minutes without activity.`;
  }
}
function activity() {
  if (!idleEvery || Date.now() - idleSent < idleEvery) return;
  idleSent = Date.now();
  api("/api/session", { method: "POST" }).catch(() => {});
}
for (const kind of ["pointerdown", "pointermove", "keydown", "wheel", "touchstart"]) {
  document.addEventListener(kind, activity, { passive: true, capture: true });
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) stillLoggedIn(); });

let resetToken = null;           // from a link in a reset mail
function loginForm(id) {
  for (const form of ["login", "forgot", "reset", "otp-code", "otp-enroll", "otp-backup"]) $(`#${form}`).hidden = form !== id;
}

function showLogin() {
  watchIdle(0);
  navigation++;                       // drop answers that are still on their way
  forgetUnsaved(); shownHash = null; mapMoved = false; pageDevice = null;
  viewed = newView(null);
  findItems = []; findLoaded = 0; wantPort = null; wantSite = null; discFilter = ""; discChosen.clear(); vlanSites.clear();
  mapCentre = null; mapKept = null;
  openSites.clear(); sitesInitialised = false; filterText = ""; tagFilter.clear();
  $("#find").value = ""; $("#find-results").replaceChildren(); $("#pick-list").replaceChildren(); $("#several-list").replaceChildren();
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  for (const m of document.querySelectorAll(".menu:popover-open")) m.hidePopover();
  $("#app").hidden = true;
  $("#sites").replaceChildren(); $("#switch").replaceChildren(); $("#crumb").replaceChildren();
  $("#login-page").hidden = false;
  loginForm(resetToken ? "reset" : "login");
  loginText();
  const result = new URLSearchParams(location.search).get("sso");      // back from the provider
  if (result) {
    $("#login-error").textContent = result === "denied" ? "Signed in, but you may not use this application."
      : "Single sign-on did not work. Try again, or ask an administrator.";
    history.replaceState(null, "", location.pathname + location.hash);
  }
}
// set by administrators; the built-in wording stays if it cannot be read
async function loginText() {
  const text = await api("/api/login-page").catch(() => null);
  if (!text) return;
  $("#login-heading").textContent = text.heading; if (text.heading) document.title = text.heading; $("#login-sub").textContent = text.subtitle;
  $("#sso").textContent = text.sso || ""; $("#sso").hidden = !text.sso;
  $("#forgot-link").hidden = !text.reset;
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
const SINGLE_ROW = new Set(["M4250-8G2XF-PoE+", "M4250-10G2F-PoE+", "M4250-10G2XF-PoE+"]);
const VLANS_SHOWN = 5;                // more tagged VLANs than this: "T" on the panel, folded list
// The ports that lead towards the network's root: spanning tree's root port (the root switch has none). A link
// aggregation counts with all its members.
function uplinkPorts(ports) {
  const found = ports.filter((p) => p.stpx?.root_port);
  const lags = new Set(found.map((p) => p.lag).filter(Boolean));
  return new Set([...found, ...ports.filter((p) => lags.has(p.lag))].filter((p) => p.oper === "up").map((p) => p.port));
}

// ports towards other switches, only where spanning tree says which way is up (there is a root port, or this is the root);
// a router is not below the switch
function downlinkPorts(d, up) {
  if (!up.size && !d.rstp?.root) return new Set();
  const live = d.ports.filter((p) => p.oper === "up" && p.stp !== "blocked" && !up.has(p.port));
  const found = live.filter((p) => p.neighbors.some((n) => !n.router && !n.ap && (n.switch_id || n.bridge)));
  const lags = new Set(found.map((p) => p.lag).filter(Boolean));
  return new Set([...found, ...live.filter((p) => lags.has(p.lag))].map((p) => p.port));
}

let panelCount = 0;
// PoE load: green below 70 %, amber up to 90 %, red above
const poePercent = (used, total) => Math.round((100 * used) / total);
const poeColor = (pct) => (pct > 90 ? "#e5484d" : pct >= 70 ? "#e5a000" : "#2fbf71");
function panel(model, ports, { mini = false, onSelect = null, poe = null, oneRow = false } = {}) {
  // consecutive ports of the same media form one block; odd above, even below
  const blocks = [];
  for (const p of ports) {
    const last = blocks[blocks.length - 1];
    if (last && last.fiber === p.fiber) last.ports.push(p);
    else blocks.push({ fiber: p.fiber, ports: [p] });
  }
  const flat = oneRow || SINGLE_ROW.has(model);      // a router's interfaces sit in one row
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
  if (!mini && poe?.total) {       // vertical PoE bar beside the model name, filled from the bottom
    const pct = poePercent(poe.used, poe.total), bx = 132, by = 24, bh = H - 44;
    const bar = svg("g", { class: "poe-bar" }, root), fill = Math.round((bh * Math.min(Math.max(pct, 0), 100)) / 100);
    svg("title", {}, bar).textContent = `PoE ${pct} % · ${poe.used} of ${poe.total} W · ${poe.total - poe.used} W free`;
    svg("rect", { x: bx - 7, y: by - 4, width: 28, height: bh + 8, fill: "transparent" }, bar);     // easier to hit than the bar
    svg("rect", { x: bx, y: by, width: 14, height: bh, rx: 3, fill: "#14161a", stroke: "#5a606b", "stroke-width": 1 }, bar);
    if (fill) svg("rect", { x: bx + 2, y: by + bh - fill, width: 10, height: fill, rx: 1, fill: poeColor(pct) }, bar);
  }
  const marks = new Map();
  for (const { p, x: px, y, isTop } of places) {
    const w = p.fiber ? 46 : 36, h = p.fiber ? 24 : 30, py = p.fiber ? y + 3 : y;
    const g = svg("g", { class: "port" }, root);
    const fill = p.fill || (p.vid !== null ? color(p.vid) : p.tagged.length ? `url(#${hatch})` : "#4b5059");
    const body = svg("g", { opacity: p.locked === "outside" ? 0.18 : p.locked ? 0.45 : p.up ? 1 : 0.4 }, g);
    if (p.locked) svg("title", {}, g).textContent = LOCKED[p.locked];
    else if (p.hint) svg("title", {}, g).append(...p.hint.flatMap((t, i) => (i ? ["\n", t] : [t])));    // a text each: translated one by one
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
    if (p.ap && !mini) {     // access point: on the side that faces the other row, the colour strip has the other one
      const badge = svg("g", { class: "ap-mark", transform: `translate(${px - 6} ${isTop ? py + h - 9 : py - 7})`, color: "#fff" }, g);
      svg("circle", { cx: 8, cy: 8, r: 8.5, fill: "#1f6feb", stroke: "#fff", "stroke-width": 1 }, badge);
      const icon = svg("g", { transform: "translate(2 2) scale(0.5)", fill: "none", stroke: "#fff", "stroke-width": 2.4, "stroke-linecap": "round", "stroke-linejoin": "round" }, badge);
      for (const [tag, attrs] of ICONS.ap) svg(tag, attrs, icon);
    }
    const strip = p.tagged.length > 0 && p.tagged.length <= VLANS_SHOWN;
    if (strip) {     // colour strip: above the top row, below the bottom row
      const seg = w / p.tagged.length, sy = isTop ? y - 9 : y + h + (p.fiber ? 6 : 7);
      p.tagged.forEach((v, i) => svg("rect", { x: px + i * seg, y: sy, width: Math.max(seg - 1, 1), height: 5, fill: color(v),
        ...(isDark(color(v)) ? { stroke: "#aeb4bd", "stroke-width": 1 } : {}) }, g));
    }
    // signs of a port in one centred line above (top row) or below it, beyond the colour strip; new signs join the list
    const signs = [];
    if (p.tagged.length > VLANS_SHOWN) signs.push((cx, base) => {          // trunk: one letter instead of many colours
      svg("text", { x: cx, y: base, "text-anchor": "middle", "font-size": 11, "font-weight": 700, fill: "#e6eaf2" }, g).textContent = "T";
    });
    if (p.blocked && p.up && !mini) signs.push((cx, base) => {             // the prohibition sign, drawn: it needs no font
      const cy = base - 4, sign = svg("g", {}, g);
      svg("circle", { cx, cy, r: 4.2, fill: "none", stroke: "#ffd54a", "stroke-width": 1.6 }, sign);
      svg("line", { x1: cx - 3, y1: cy + 3, x2: cx + 3, y2: cy - 3, stroke: "#ffd54a", "stroke-width": 1.6, "stroke-linecap": "round" }, sign);
      svg("title", {}, sign).textContent = BLOCKED_NOTE;
    });
    if (p.uplink && !mini) signs.push((cx, base) => {                     // an arrow up: the way to the network
      const sign = svg("g", {}, g);
      svg("path", { d: `M${cx},${base - 10} l-5,6 h3 v4 h4 v-4 h3 z`, fill: UPLINK_FILL }, sign);
      svg("title", {}, sign).textContent = "Current uplink";
    });
    if (p.downlink && !mini) signs.push((cx, base) => {                   // an arrow down: another switch hangs here
      const sign = svg("g", {}, g);
      svg("path", { d: `M${cx},${base} l-5,-6 h3 v-4 h4 v4 h3 z`, fill: UPLINK_FILL }, sign);
      svg("title", {}, sign).textContent = "Downlink";
    });
    const base = isTop ? y - (strip ? 11 : 3) : y + h + (p.fiber ? 12 : 13) + (strip ? 8 : 0);
    signs.forEach((draw, i) => draw(px + w / 2 + (i - (signs.length - 1) / 2) * 12, base));
    if (p.up && !mini) svg("circle", { cx: px + w - 4, cy: isTop ? y + h + 9 : y - 6, r: 2.5, fill: "#3ddc84" }, g);     // the green light
    if (onSelect) {
      const out = strip && p.blocked && !mini ? 8 : 0;        // the frame goes around the sign beyond the strip
      marks.set(p.port, svg("rect", { x: px - 5, y: y - 13 - (isTop ? out : 0), width: w + 10, height: h + 28 + out, rx: 5, fill: "transparent", class: "mark" }, g));
      g.addEventListener("click", () => onSelect(p.port, true));
      g.addEventListener("mouseenter", () => onSelect(p.port, false));
    }
  }
  let arrow = null;
  // a bouncing arrow at one port: from above at the upper row, from below at the lower one
  const point = (n) => {
    arrow?.remove();
    arrow = null;
    const at = places.find((q) => q.p.port === n);
    if (!at) return;
    const mid = at.x + (at.p.fiber ? 46 : 36) / 2, down = at.isTop, tip = down ? at.y - 3 : at.y + (at.p.fiber ? 30 : 37);
    const s = down ? -1 : 1;
    arrow = svg("g", { class: down ? "pointer-arrow down" : "pointer-arrow up" }, root);
    svg("path", { d: `M${mid},${tip} l-11,${s * 13} h7 v${s * 14} h8 v${-s * 14} h7 z`, fill: "#ffd54a", stroke: "#1a1c20", "stroke-width": 2 }, arrow);
  };
  return { node: root, point, select: (n) => marks.forEach((m, port) => m.classList.toggle("on", port === n)),
    flash: (n) => marks.get(n)?.classList.add("flash") };
}

// ports of a switch this user is restricted on (the server sends nothing else about them)
const LOCKED = { outside: "Not one of your ports", others: "Used by others" };
const lockedKind = (p) => (p.access === "outside" || p.access === "others" ? p.access : null);

// --- site overview --------------------------------------------------------------
const openSites = new Set();
// sites with subsites (one level). A user may see a subsite without its parent: then it stands alone.
const labelOf = (s) => s.label || s.name;
const family = (sites, site) => [site, ...sites.filter((c) => c.parent === site.id)];
// a switch can be listed in several sites: once for counting
const distinct = (switches) => [...new Map(switches.map((s) => [s.id, s])).values()];
const otherSites = (sw, here) => (sw.in_sites || []).filter((s) => s.id !== here).map((s) => s.name);
const alsoMark = (sw, here, short = false) => {
  const others = otherSites(sw, here);
  return others.length ? el("span", { class: "also", title: `Also in ${others.join(", ")}` }, short ? "⇄" : `⇄ also in ${others.join(", ")}`) : null;
};
const hardware = (problems) => (problems?.length ? el("span", { class: "hw", title: problems.join("\n") }, "⚠ hardware") : null);
let sortingSide = false;          // administrators: the sites in the left pane are being sorted
// basements, ground floor, upper floors, attic; then other labels, then sites without one
function floorRank(floor = "") {
  const f = floor.trim().toLowerCase(), n = Number((f.match(/\d+/) || [])[0]);
  if (!f) return 2000;
  if (/^-\s*\d/.test(f)) return -n;
  if (/(^|[\d. ])(ug|kg|u|b)($|[\d. ])|untergeschoss|keller|basement/.test(f)) return -(n || 1);
  if (/(^|[\d. ])eg($|[\d. ])|erdgeschoss|ground/.test(f)) return 0;
  if (/(^|[\d. ])dg($|[\d. ])|dachgeschoss|attic|roof/.test(f)) return 500;
  if (/^\d+\.?$|(^|[\d. ])(og|stock|floor|level|etage|l)($|[\d. ])|obergeschoss/.test(f)) return Number.isNaN(n) ? 1 : n;
  return 1000;
}
const asTree = (sites) => sites.filter((s) => !s.parent).flatMap((s) => family(sites, s));
// an open subsite means its parent is open too
const reveal = (sites) => { for (const s of sites) if (s.parent && openSites.has(s.id)) openSites.add(s.parent); };
function toggleSite(sites, site) {
  if (openSites.has(site.id)) for (const s of family(sites, site)) openSites.delete(s.id);
  else openSites.add(site.id);
}
let sitesInitialised = false, filterText = "";
let tagFilter = new Set();            // tag names chosen on the Sites page: only what carries one of them is shown

const state = (sw) => (sw.disabled ? "none" : !sw.last_ok ? (sw.error ? "bad" : "none") : sw.error ? "bad" : "ok");
const canOn = (site, right) => !!site && (site.can || []).includes(right);      // the server checks again
const managed = (sites) => sites.filter((s) => canOn(s, "discover"));
const unreachable = (switches) => switches.filter((s) => s.error && !s.disabled).length;
const dot = (kind) => el("span", { class: `dot ${kind}` });
// colour tags of a site or switch: small dots, the name on hover
const tagDots = (item) => (item.tags || []).length ? el("span", { class: "tagdots" }, ...item.tags.map((t) => {
  const d = el("span", { class: "tagdot", title: t.name, role: "img", "aria-label": `Tag ${t.name}` });
  d.style.background = t.color;
  return d;
})) : null;

// a link that is up but blocked by spanning tree: normal in a ring, a notice and not an error
const BLOCKED_NOTE = "Blocked by spanning tree: the link is up, but this port does not forward. Normal in a ring; not an error.";
const blockedMark = (sum) => (sum.stp_blocked ? el("span", { class: "stp-note", title: BLOCKED_NOTE }, `🚫 ${sum.stp_blocked} blocked (STP)`) : null);
const rackMark = (sw) => (sw.rack ? el("span", { class: "muted", title: "Rack", translate: "no" }, sw.rack) : null);

function tile(sw, here, mayAck = false) {
  const sum = sw.summary || {};
  const ports = (sum.panel || []).map(([port, fiber, s, vid, tagged]) =>
    ({ port, fiber: !!fiber, up: s === 2, disabled: s === 0, vid, tagged }));
  const router = sw.kind === "router";
  const picture = ports.length ? panel(sum.model, ports, { mini: true }).node
    : router && sum.ifaces?.length ? panel(sum.model, sum.ifaces.map((up, i) => {
      const link = sw.links?.[i];             // 1 uplink, 2 standby link: the colours of the router's own page
      return { port: i + 1, fiber: false, up: !!up || !!link, vid: null, tagged: [], fill: link === 1 ? UPLINK_FILL : link === 2 ? STANDBY_FILL : up ? "#3ddc84" : null };
    }), { mini: true, oneRow: true }).node
    : el("div", { class: "nopanel" }, router ? "⬡" : sum.missing ? `no port data: the switch did not deliver ${sum.missing.join(", ")}` : "no port data yet");
  const note = sw.disabled ? `disabled ${age(sw.disabled)}`
    : sw.error ? (sw.last_ok ? `unreachable · data from ${age(sw.last_ok)}` : `unreachable: ${sw.error}`) + (sw.last_poll ? ` · checked ${age(sw.last_poll)}` : "")
    : sw.last_ok ? `updated ${age(sw.last_ok)}` : "no data yet";
  return el("a", { class: sw.disabled ? "tile disabled" : sw.error ? `tile offline${sw.offline_ack ? " acked" : " alarm"}` : "tile", href: `#/switch/${encodeURIComponent(sw.id)}` },
    picture,
    el("div", { class: "t1", title: sw.name }, dot(state(sw)), el("span", { class: "tname", translate: "no" }, sw.name),
      sw.older ? el("span", { class: "older mark", title: "Older firmware or boot code than another switch of this series" }, "!") : null, vrrpMark(sw.vrrp), tagDots(sw), spinner(`w:${sw.id}`)),
    el("div", { class: "t2" }, el("span", { class: "ip" }, sw.host), el("span", {}, [sum.model, router && sum.firmware].filter(Boolean).join(" · "))),
    otherSites(sw, here).length || sum.problems?.length || sw.rack || sum.stp_blocked ? el("div", { class: "t4" }, rackMark(sw), hardware(sum.problems), blockedMark(sum), alsoMark(sw, here)) : null,
    sw.error && !sw.disabled ? (sw.offline_ack ? el("div", { class: "t4 ackline" }, `✓ acknowledged by ${sw.offline_ack.by}`)
      : mayAck ? el("button", { type: "button", class: "ack tile-ack", title: "Known, for example planned: stop the red pulse until it answers again",
        onclick: (e) => { e.preventDefault(); e.stopPropagation(); acknowledgeOffline(sw.id).then(render); } }, "Acknowledge until it answers") : null) : null,
    el("div", { class: "t3" }, el("span", {}, note),
      el("span", {}, sum.ports_total ? `${sum.ports_up}/${sum.ports_total} up`
        : sum.ifaces?.length ? `${sum.ifaces.filter(Boolean).length}/${sum.ifaces.length} up` : "")));
}

// switches and routers of a site in one order: as arranged, else switches first
const devicesOf = (site) => [...site.switches, ...(site.routers || [])].sort((x, y) => (x.pos ?? 1e6) - (y.pos ?? 1e6));

// the physical interfaces of a router drawn like the ports of a switch: a port's facts on mouse-over or click, the
// uplinks coloured. "sw" and "menu" are given to administrators looking at an added router
const UPLINK_FILL = "#4c8dff", STANDBY_FILL = "#e8a33d";
// Refresh by an administrator also reads the VLAN colours over the switch's web API, where an API user is set
async function readColours(sw) {
  render();                                        // at once; the web interface of a switch may take long or not answer
  if (!me.admin) return;
  const r = await api(`/api/vlan-read/${encodeURIComponent(sw.id)}`, { method: "POST" }).catch(() => null);
  if (r?.result?.ok) render();
}

function routerPanel(d, sw, menu, tools = []) {
  const list = (d.interfaces || []).filter((i) => /^(ether|wlan|wifi)/.test(i.type || ""));
  if (!list.length) return null;
  const box = el("div", {}), vlans = (d.interfaces || []).filter((i) => i.type === "vlan" && i.vlan).sort((x, y) => x.vlan - y.vlan);
  // the router's VLANs: the interface it has in each, with its address
  const legend = () => (vlans.length ? el("div", { class: "legend" }, ...vlans.map((i) => {
    const mark = el("span", { class: "box" }); mark.style.background = color(i.vlan);
    return el("span", { class: "item" }, mark, el("b", { translate: "no" }, `${i.vlan} ${i.comment || i.name}`), el("span", { class: "muted", translate: "no" }, (i.ips || []).join(", ")));
  })) : null);
  const inUse = (u) => !u.declared || u.active;           // seen over LLDP; a declared link alone is a standby one
  const draw = (uplinks) => {
    const of = (i) => uplinks.filter((u) => u.interface === i.name);
    const where = (u) => `${u.switch}, port ${u.port}`;
    const detail = el("div", { class: "detail router" });
    const row = (label, value) => (value ? el("div", { class: "row" }, el("span", {}, label), el("span", {}, value)) : null);
    let front = null, pinned = null;
    const show = (number, keep) => {
      if (keep) pinned = number;
      const i = list[number - 1];
      detail.replaceChildren(...[el("h4", { translate: "no" }, i.name), row("Link", i.oper === "up" && i.speed ? speed(i) : i.oper || "–"),
        row("Type", i.type), row("VLAN", i.vlan ? String(i.vlan) : ""), row("IP address", (i.ips || []).join(", ")), row("MAC address", i.mac),
        row("MTU", i.mtu ? String(i.mtu) : ""), row("Comment", i.comment),
        row("Neighbour", (i.neighbors || []).map((n) => n.name || n.address || n.mac).join(" · ") || "–"),
        row("Uplink", of(i).filter(inUse).map(where).join(" · ") || "–"),       // always both: the view must not jump
        row("Standby link", of(i).filter((u) => !inUse(u)).map(where).join(" · ") || "–")].filter(Boolean));
    };
    const ports = list.map((i, n) => {
      const mine = of(i), up = i.oper === "up";
      const fill = mine.some(inUse) ? UPLINK_FILL : mine.length ? STANDBY_FILL : up ? "#3ddc84" : null;
      return { port: n + 1, fiber: false, up: up || mine.length > 0, vid: null, tagged: [], fill, hint: [i.name, i.oper || "–", ...mine.map((u) => `→ ${where(u)}`)] };
    });
    front = panel(d.model, ports, { oneRow: true, onSelect: show });
    front.node.addEventListener("mouseleave", () => { if (pinned) show(pinned); else detail.replaceChildren(); });
    show(Math.max(1, list.findIndex((i) => i.oper === "up") + 1), true);
    const kind = (u) => (u.active ? "detected (LLDP), port declared" : u.declared ? "declared standby link" : "detected (LLDP)");
    const remove = (u) => el("button", { type: "button", class: "btn light", onclick: async () => {
      if (!window.confirm("Remove this declared link?")) return;
      try { await api(`/api/declared-links/${u.declared}`, { method: "DELETE" }); await render(); } catch (e) { window.alert(e.message); }
    } }, "Remove");
    box.replaceChildren(el("div", { class: "card" },
      el("div", { class: "card-head" }, el("h2", {}, "Front panel"), el("span", { class: "muted" }, "blue: uplink · amber: standby"),
        el("span", { class: "spacer" }), ...tools, ...(menu ? burger(menu, sw.name) : [])),
      el("div", { class: "panel-grid" }, el("div", { class: "panel-wrap" }, front.node), detail), ...[legend()].filter(Boolean)),
    ...(sw ? [el("div", { class: "card discovered" }, el("div", { class: "card-head" }, el("h2", {}, "Uplinks")),
      uplinks.length ? el("table", { class: "ports" }, el("thead", {}, el("tr", {}, ...["Interface", "Switch", "Port", "How it is known", "Link", ""].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...uplinks.map((u) => el("tr", {}, el("td", { translate: "no" }, u.interface || "–"),
          el("td", {}, el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(u.switch_id)}`, translate: "no" }, u.switch)),
          el("td", { class: "num" }, String(u.port)), el("td", {}, kind(u)),
          el("td", {}, dot(u.up ? "ok" : "none"), ` ${u.up ? (u.blocked ? "blocked (STP)" : "up") : "down"}`),
          el("td", {}, u.declared ? remove(u) : "")))))
        : el("p", { class: "muted empty" }, "No uplink detected or declared."))] : []));
  };
  draw([]);
  if (sw) api(`/api/routers/${encodeURIComponent(sw.id)}/uplinks`).then((found) => draw(found.uplinks)).catch(() => {});
  return box;
}

// a router in the shape of a switch's data, for the handout
function asSwitch(d) {
  const vlans = Object.fromEntries((d.interfaces || []).filter((i) => i.type === "vlan" && i.vlan).map((i) => [i.vlan, i.comment || i.name]));
  const ports = (d.interfaces || []).filter((i) => /^(ether|wlan|wifi)/.test(i.type || "")).map((i, n) => ({ port: n + 1, name: i.name,
    alias: [i.name, i.comment, ...(i.ips || [])].filter(Boolean).join(" · "), media: "copper", oper: i.oper || "down", admin: "up", speed: i.speed || 0,
    untagged: [], tagged: [], neighbors: [] }));
  return { ...d, ports, vlans, own_vlans: Object.keys(vlans).map(Number) };
}

// a router: its front panel and what its interface tables say, for administrators
function routerCard(d, sw = null, menu = null, tools = []) {
  const head = el("div", { class: "card-head" }, el("h2", {}, "Interfaces"), me.admin ? el("span", { class: "muted" }, d.sys?.descr || "") : null);
  if (!me.admin) return el("div", { class: "card discovered" }, head, el("p", { class: "muted empty" }, "Intentionally left blank."));
  const row = (i) => el("tr", { class: i.oper && i.oper !== "up" ? "down" : "" },
    el("td", { class: "num" }, i.name), el("td", {}, i.type), el("td", {}, i.vlan ? String(i.vlan) : "–"),
    el("td", {}, ...(i.oper ? [dot(i.oper === "up" ? "ok" : "none"), ` ${i.oper === "up" && i.speed ? speed(i) : i.oper}`] : ["–"])),
    el("td", { class: "mono" }, (i.ips || []).join(", ")), el("td", { class: "mono" }, i.mac || ""), el("td", {}, i.mtu ? String(i.mtu) : ""),
    el("td", { class: "muted" }, i.comment));
  const rows = (d.interfaces || []).map(row);
  const table = el("div", { class: "card discovered" }, head,
    rows.length ? el("table", { class: "ports" }, el("thead", {}, el("tr", {}, ...["Name", "Type", "VLAN", "Link", "IP address", "MAC address", "MTU", "Comment"].map((h) => el("th", {}, h)))), el("tbody", {}, ...rows))
      : el("p", { class: "muted empty" }, "No interfaces to show."));
  return el("div", {}, routerPanel(d, sw, menu, tools), table);
}

// --- arranging (admins): drag with mouse or finger ---------------------------------
let arranging = false;          // true: sites and tiles; a site id: the tiles of that site only
let sortingTags = false;
let dragSw = null;             // {sw, fromSite} during a cross-site tile drag

// makes 'handle' drag 'node' among the children of its parent that match 'selector'
function draggable(node, handle, selector, done) {
  handle.addEventListener("pointerdown", (ev) => {
    if (ev.button) return;
    ev.preventDefault();
    const box = node.parentNode;
    node.classList.add("dragging");
    const move = (e) => {
      if (e.clientY < 70) window.scrollBy(0, -14);
      else if (e.clientY > window.innerHeight - 50) window.scrollBy(0, 14);
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest(selector);
      if (!over || over === node || over.parentNode !== box) return;
      const all = [...box.children];
      box.insertBefore(node, all.indexOf(over) > all.indexOf(node) ? over.nextSibling : over);
    };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      node.classList.remove("dragging");
      done([...box.children].map((c) => c.dataset.id));
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });
}
const sortLike = (items, ids) => items.sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id));

async function saveOrder(sites) {
  try {
    await api("/api/order", { method: "POST", body: JSON.stringify({ sites: sites.map((s) => s.id),
      switches: [...new Set(sites.flatMap((s) => s.devices.map((w) => w.id)))] }) });
    forgetUnsaved(); arranging = sortingSide = false; await render();
  } catch (e) { window.alert(e.message); }
}
async function resetOrder() {
  if (!window.confirm("Go back to the order of the configuration, for all users?")) return;
  try { await api("/api/order", { method: "DELETE" }); forgetUnsaved(); arranging = false; await render(); }
  catch (e) { window.alert(e.message); }
}

function tagMenu(data, discovered) {
  const menu = el("div", { class: "menu", popover: "auto" });
  menu.append(el("button", { type: "button", onclick: () => { menu.hidePopover(); sortingTags = true; renderSites(data, discovered); } }, "Change the order …"));
  return burger(menu, "Tags");
}
async function saveTagOrder(bar, data, discovered) {
  const order = [...bar.querySelectorAll(".tagchip")].map((c) => c.dataset.id);
  try {
    await api("/api/order/tags", { method: "POST", body: JSON.stringify({ tags: order }) });
    forgetUnsaved(); sortingTags = false; await render();
  } catch (e) { window.alert(e.message); }
}

function renderSites(data, discovered = []) {
  noteRoles(data.sites);
  colors = data.vlan_colors || {};
  knownTypes = data.vlan_types || {};
  const all = distinct(data.sites.flatMap((s) => s.switches));
  sitesInitialised = true;                                     // every site starts collapsed
  for (const s of data.sites) s.devices ||= devicesOf(s);
  const list = el("div");
  // the figures of the site lines stand in columns; one that no site fills is left out
  const column = {
    sub: data.sites.some((s) => s.parent),
    routers: data.sites.some((s) => (s.routers || []).length),
    off: data.sites.some((s) => s.switches.some((w) => w.disabled)),
    poe: !!poeOf(all),
    away: data.sites.some((s) => poeAway(distinct(family(data.sites, s).flatMap((x) => x.switches)))),
  };
  const col = (name, ...content) => (column[name] === false ? null : el("span", { class: `col-${name}` }, ...content));
  const draw = () => {
    const q = arranging ? "" : filterText.trim().toLowerCase();
    const one = typeof arranging === "string" ? arranging : null;
    list.replaceChildren(...asTree(data.sites).filter((s) => !one || s.id === one).map((site) => {
      const chosen = (item) => (item.tags || []).some((t) => tagFilter.has(t.name));
      const covered = (s) => s && (chosen(s) || covered(data.sites.find((x) => x.id === s.parent)));   // a site tag covers its switches and subsites
      const marked = (s, sw) => arranging || !tagFilter.size || covered(s) || chosen(sw);
      const hits = (s) => s.devices.filter((sw) => marked(s, sw) && (!q || [labelOf(s), sw.name, sw.host, (sw.summary || {}).model || ""].join(" ").toLowerCase().includes(q)));
      const shown = hits(site), members = family(data.sites, site), below = members.length - 1;
      if ((q || tagFilter.size) && !members.some((s) => hits(s).length)) return null;
      if (site.parent && !q && !tagFilter.size && !arranging && !openSites.has(site.parent)) return null;
      const open = q || tagFilter.size || one ? true : openSites.has(site.id);
      const inside = distinct(members.flatMap((s) => s.switches));        // a parent sums up its subsites
      const allRouters = members.flatMap((s) => s.routers || []);
      const reachable = inside.filter((s) => !s.disabled && !s.error), away = poeAway(inside);     // one line: the rest is a short mark
      const bad = unreachable([...inside, ...allRouters]), off = inside.filter((s) => s.disabled).length;
      colors = site.vlan_colors || data.vlan_colors || {};     // the panels of this site
      const tiles = open ? el("div", { class: "tiles" }, ...shown.map((sw) => {
        const node = tile(sw, site.id, canOn(site, "switches") && (me.admin || !sw.guest));
        node.dataset.id = sw.id;
        if (arranging) {
          node.setAttribute("draggable", "false");        // no native link drag
          node.addEventListener("click", (e) => e.preventDefault());
          draggable(node, node, ".tile", (ids) => { markUnsaved(list); sortLike(site.devices, ids); });
        }
        if (arranging || (sw.guest && !me.admin) || !(canOn(site, "switches") || (me.can_discover && canOn(site, "discover")))) return node;
        // a button cannot sit inside the tile's link, so it lies on top of it
        const wrap = el("div", { class: "tile-wrap" }, node,
          ...burger(switchMenu(sw, site, data.sites), sw.name, "btn light burger tile-menu"));
        if (me.can_discover && canOn(site, "discover")) {
          wrap.setAttribute("draggable", "true");
          wrap.addEventListener("dragstart", (e) => { dragSw = { sw, fromSite: site }; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", sw.id); });
          wrap.addEventListener("dragend", () => { dragSw = null; document.querySelectorAll(".drag-over").forEach((d) => d.classList.remove("drag-over")); });
        }
        return wrap;
      })) : null;
      const handle = arranging === true ? el("span", { class: "handle", title: "Drag to move this site" }, "⠿") : null;
      const toggle = () => { toggleSite(data.sites, site); draw(); };
      const head = (cls, ...content) => el("button", { class: `head ${cls}`, type: "button", "aria-expanded": String(open), onclick: toggle }, ...content);
      const section = el("section", { class: `site-row${open ? " open" : ""}${site.parent ? " sub" : ""}`, "data-id": site.id },
        handle, el("div", { class: "headline" },
          ...(arranging ? [] : siteMenu(site, data.sites, discovered,        // first: at the same place on every site
            site.devices.length > 1 ? () => { arranging = site.id; renderSites(data, discovered); } : null)),
          head("title", el("span", { class: "chev" }, open ? "▼" : "▶"),
            el("span", { class: "site-lead" }, el("span", { class: "name", translate: "no" }, site.name), tagDots(site), spinner(`s:${site.id}`)),
            olderMark(inside.filter((s) => s.older).length)),
          head("rest", el("span", { class: "muted desc", title: site.description || "" }, site.description || ""),
            el("span", { class: "stats columns" }, col("sub", below ? `${below} subsite${below === 1 ? "" : "s"}` : ""),
              col("switches", `${inside.length} switch${inside.length === 1 ? "" : "es"}`),
              col("routers", allRouters.length ? `${allRouters.length} router${allRouters.length === 1 ? "" : "s"}` : ""),
              col("off", off ? `${off} disabled` : ""),
              col("poe", ...(poeOf(reachable) ? [poeLoad(inside), el("span", { class: "poe-text" }, poeOf(reachable))] : [])),
              col("away", away ? el("span", { title: `${away} W on offline or disabled switches` }, `⚠ ${away} W off`) : ""),
              // nothing to reach: no dot and no "all reachable"
              col("state", ...(inside.length || allRouters.length ? [dot(bad ? "bad" : "ok"), bad ? ` ${bad} unreachable` : " all reachable"] : []))))),
        tiles && !shown.length ? (below ? null : el("p", { class: "muted empty" }, "No switches yet. Move some here with the ☰ on a switch.")) : tiles);
      if (handle) draggable(section, handle, ".site-row", (ids) => { markUnsaved(list); sortLike(data.sites, ids); });
      if (!arranging) {
        section.addEventListener("dragover", (e) => {
          if (!dragSw || dragSw.fromSite.id === site.id || !canOn(site, "discover")) return;
          e.preventDefault(); section.classList.add("drag-over");
        });
        section.addEventListener("dragleave", (e) => { if (!section.contains(e.relatedTarget)) section.classList.remove("drag-over"); });
        section.addEventListener("drop", async (e) => {
          e.preventDefault(); section.classList.remove("drag-over");
          if (!dragSw || dragSw.fromSite.id === site.id) return;
          const { sw: dsw } = dragSw; dragSw = null;
          if (!window.confirm(`Move ${dsw.name} to ${site.name}?`)) return;
          try { const r = await api(`/api/switches/${encodeURIComponent(dsw.id)}/move`, { method: "POST", body: JSON.stringify({ site: "existing", site_id: site.id }) }); openSites.add(r.site_id); await render(); }
          catch (err) { window.alert(err.message); }
        });
        if ((me.admin || (me.can_discover && canOn(site, "discover")))) {
          section.addEventListener("contextmenu", (e) => {
            e.preventDefault();
            const items = [{ label: "View on map", action: () => siteOnMap(site) }, "hr"];
            if (me.admin && site.devices.length > 1) items.push({ label: "Arrange", action: () => { arranging = site.id; renderSites(data, discovered); } });
            if (me.admin) items.push({ label: "New site …", action: () => newSite() });
            if (me.admin && !site.parent) items.push({ label: `New subsite of “${site.name}” …`, action: () => newSite(site) });
            if (me.admin && site.parent) items.push({ label: "Make top-level site", action: () => putUnder(site, null) });
            if (me.admin) {
              const sib = data.sites.filter((s) => !s.parent && s.id !== site.id && s.id !== site.parent);
              const below = family(data.sites, site).length - 1;
              if (!below && sib.length) { items.push("hr", { heading: "Move under" }); for (const p of sib) items.push({ label: p.name, action: () => putUnder(site, p) }); }
            }
            items.push("hr", { label: "Rename site …", action: () => openRename(site) });
            if (me.can_discover) items.push({ label: "Add switches from list …", action: () => openPick(site, discovered) });
            if (me.can_discover && canOn(site, "discover")) items.push({ label: "Discover all neighbours …", action: () => explore(`Discover neighbours: ${site.name}`, { site: site.id }) });
            items.push("hr");
            if (site.added) items.push({ label: "Delete site", action: () => deleteSite(site, family(data.sites, site).length - 1) });
            else if (me.admin) items.push({ label: "Remove site from overview", action: () => removeSite(site) });
            showCtxMenu(e.clientX, e.clientY, items);
          });
        }
      }
      return section;
    }).filter(Boolean));
    colors = data.vlan_colors || {};
    list.className = arranging ? "arranging" : "";
    side.draw();
  };
  const side = sidebar(data, null, {
    toggled: () => draw(),
    site: (id) => { openSites.add(id); reveal(data.sites); filterText = ""; search.value = ""; draw(); showSite(id); },
  });
  const search = el("input", { class: "search", type: "search", placeholder: "Search site, switch, IP, model", value: filterText,
    oninput: (e) => { filterText = e.target.value; draw(); } });
  const names = new Map(data.sites.flatMap((s) => [...(s.tags || []), ...s.switches.flatMap((w) => w.tags || [])]).map((t) => [t.name, t]));
  const tags = [...names.values()].sort((a, b) => (a.pos ?? 1e6) - (b.pos ?? 1e6) || a.name.localeCompare(b.name));
  for (const n of [...tagFilter]) if (!names.has(n)) tagFilter.delete(n);                      // a tag that is gone
  let clear = null;
  const tagBar = names.size && !arranging ? el("div", { class: "tagfilter", role: "group", "aria-label": "Show only what carries a tag" },
    el("span", { class: "muted" }, "Tags"), ...(me.admin && !sortingTags && tags.length > 1 ? tagMenu(data, discovered) : []), ...tags.map((t) => {
      if (sortingTags) {
        const chip = el("span", { class: "tagchip sorting", "data-id": t.name }, tagDots({ tags: [t] }), ` ${t.name}`);
        draggable(chip, chip, ".tagchip", () => markUnsaved(chip.parentNode));
        return chip;
      }
      const b = el("button", { type: "button", class: tagFilter.has(t.name) ? "tagchip on" : "tagchip", "aria-pressed": String(tagFilter.has(t.name)),
        onclick: () => { if (tagFilter.has(t.name)) tagFilter.delete(t.name); else tagFilter.add(t.name); b.classList.toggle("on", tagFilter.has(t.name));
          b.setAttribute("aria-pressed", String(tagFilter.has(t.name))); clear.hidden = !tagFilter.size; draw(); } },
        tagDots({ tags: [t] }), ` ${t.name}`);
      return b;
    }), (clear = el("button", { type: "button", class: "btn light", hidden: sortingTags || !tagFilter.size, onclick: () => { tagFilter.clear(); renderSites(data, discovered); } }, "Show all")),
    ...(sortingTags ? [el("button", { type: "button", class: "btn primary", onclick: (e) => saveTagOrder(e.target.parentNode, data, discovered) }, "Save order"),
      el("button", { type: "button", class: "btn light", onclick: () => { forgetUnsaved(); sortingTags = false; renderSites(data, discovered); } }, "Cancel"),
      el("span", { class: "muted" }, "Drag a tag to its place. Applies to all users.")] : [])) : null;
  draw();
  const button = (label, onclick, primary) => el("button", { class: primary ? "btn primary" : "btn light", type: "button", onclick }, label);
  if (arranging) {
    const one = typeof arranging === "string";
    $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Arrange"),
      el("span", { class: "muted" }, one ? "Drag a tile to move a switch or router. Applies to all users."
        : "Drag ⠿ to move a site, drag a tile to move a switch inside its site. Applies to all users."),
      el("span", { class: "spacer" }), one ? null : button("Reset order", resetOrder),
      button("Cancel", () => { forgetUnsaved(); arranging = false; render(); }),
      button("Save order", () => saveOrder(data.sites), true)), list);
    return;
  }
  const main = el("div", { class: "dash-main" }, el("div", { class: "toolbar" }, el("h1", {}, "Sites"),
    el("span", { class: "muted" }, `${data.sites.length} sites · ${all.length} switches · ${unreachable(all)} unreachable`),
    poeOf(all) ? el("span", { class: "muted" }, poeOf(all)) : null,
    search, me.can_discover ? el("button", { class: "btn light", type: "button", onclick: () => openManual(managed(data.sites)) }, "Add switch") : null,
    me.admin && me.can_discover ? button("Autodiscover", openAuto) : null,
    me.admin ? button("New site", () => newSite()) : null,
    me.portable && me.admin && !all.length && guideOff() ? button("Guide", () => guideShow(true)) : null,
    me.admin ? button("Arrange", () => { arranging = true; renderSites(data, discovered); }) : null,
    me.can_edit_colors && (me.admin || data.sites.some((s) => canOn(s, "colors"))) ? el("button", { class: "btn light", type: "button", onclick: () => openImport(data) }, "Import VLAN colours") : null),
    !me.admin && !data.sites.length ? el("p", { class: "alert" }, "No sites are selected for you yet. Ask an administrator.") : "", guideCard(data, discovered) || "", tagBar || "", list, discoveredFolder(discovered, managed(data.sites)) || "",
    removedCard(data.removed) || "", dismissedCard(data.dismissed) || "");
  $("#sites").replaceChildren(el("div", { class: "layout dash" }, side.node, main));
  followRefresh();               // a refresh that was started before this page was drawn goes on showing its circle
  if (wantSite) { showSite(wantSite); wantSite = null; }
}
// top bar: type a VLAN number, Enter traces it (the same page as VLANs -> VLAN)
function wireTracer() {
  const box = $("#tracer");
  if (!box) return;

  let vlanData = null;    // {vlans:[{id,name}], groups:[{name,vlan_ids,description}]}
  let pickerEl = null;

  const loadData = async () => {
    if (vlanData) return;
    try { vlanData = await api("/api/vlan-names"); } catch { vlanData = { vlans: [], groups: [] }; }
  };

  const closePicker = () => { pickerEl?.remove(); pickerEl = null; };

  const navigate = (n) => { box.setCustomValidity(""); box.value = ""; box.blur(); closePicker(); location.hash = `#/vlans/${n}`; };

  const showPicker = (q) => {
    closePicker();
    if (!q || !vlanData) return;
    const low = q.toLowerCase();
    const rows = [];
    const usedIds = new Set();
    // groups: show as a single entry (not all individual VLANs)
    for (const g of vlanData.groups) {
      if (g.name.toLowerCase().includes(low) || g.description.toLowerCase().includes(low)) {
        const firstId = g.vlan_ids[0];
        if (firstId != null) {
          rows.push({ id: firstId, isGroup: true, label: g.name, count: g.vlan_ids.length, note: g.description, type: "" });
          g.vlan_ids.forEach((id) => usedIds.add(id));
        }
      }
    }
    // individual VLANs: match on id, name, note (description), or type; skip VLANs already in a matched group
    for (const v of vlanData.vlans) {
      if (!usedIds.has(v.id) &&
          (String(v.id).startsWith(low) || v.name.toLowerCase().includes(low) ||
           v.note.toLowerCase().includes(low) || v.type.toLowerCase().includes(low)))
        rows.push({ id: v.id, label: `${v.id}${v.name ? " · " + v.name : ""}`, type: v.type, note: v.note, isGroup: false });
    }
    if (!rows.length) return;
    const ul = el("ul", { class: "vlan-suggest" });
    rows.slice(0, 20).forEach((r) => {
      let content;
      if (r.isGroup) {
        content = [el("strong", {}, r.label), el("small", { class: "muted" }, ` · group · ${r.count} VLAN${r.count === 1 ? "" : "s"}${r.note ? " · " + r.note : ""}`)];
      } else {
        const hint = [r.type, r.note].filter(Boolean).join(" · ");
        content = [r.label, hint ? el("small", { class: "muted" }, " · " + hint) : null];
      }
      const li = el("li", { tabindex: "-1" }, ...content.filter(Boolean));
      li.addEventListener("mousedown", (e) => { e.preventDefault(); navigate(r.id); });
      ul.append(li);
    });
    const wrap = el("div", { class: "vlan-suggest-wrap" }, ul);
    box.parentElement.append(wrap);
    pickerEl = wrap;
    ul.addEventListener("keydown", (e) => {
      const items = [...ul.querySelectorAll("li")];
      const i = items.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); items[Math.min(i + 1, items.length - 1)]?.focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); if (i <= 0) box.focus(); else items[i - 1]?.focus(); }
      else if (e.key === "Enter" && i >= 0) { e.preventDefault(); navigate(rows[i].id); }
      else if (e.key === "Escape") { closePicker(); box.focus(); }
    });
  };

  box.addEventListener("focus", loadData);
  box.addEventListener("input", async () => {
    box.setCustomValidity("");
    await loadData();
    showPicker(box.value.trim());
  });
  box.addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" && pickerEl) { e.preventDefault(); pickerEl.querySelector("li")?.focus(); return; }
    if (e.key === "Escape") { closePicker(); return; }
    if (e.key !== "Enter") return;
    const q = box.value.trim();
    const n = Number(q);
    if (Number.isInteger(n) && n >= 1 && n <= 4094) { navigate(n); return; }
    await loadData();
    if (vlanData) {
      const low = q.toLowerCase();
      const match = vlanData.vlans.find((v) => v.name.toLowerCase() === low || v.type.toLowerCase() === low || v.note.toLowerCase() === low)
        || vlanData.vlans.find((v) => v.name.toLowerCase().includes(low) || v.note.toLowerCase().includes(low) || v.type.toLowerCase().includes(low));
      if (match) { navigate(match.id); return; }
      const grp = vlanData.groups.find((g) => g.name.toLowerCase() === low || g.name.toLowerCase().includes(low) || g.description.toLowerCase().includes(low));
      if (grp?.vlan_ids.length) { navigate(grp.vlan_ids[0]); return; }
    }
    box.setCustomValidity("Type a VLAN number (1–4094), name, or group name"); box.reportValidity();
  });
  box.addEventListener("blur", () => setTimeout(closePicker, 150));
}
const showSite = (id) => $(`#sites section[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "start" });

// --- LLDP neighbours ------------------------------------------------------------
const switchLink = (id, label) => {
  const link = el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(id)}` }, label);
  return vrrpRoles[id] ? el("span", {}, link, " ", vrrpMark(vrrpRoles[id])) : link;
};

// failover pairs, as an administrator set them: shown wherever the router is
let vrrpRoles = {};
function noteRoles(sites) {
  if (sites?.length) vrrpRoles = Object.fromEntries(sites.flatMap((s) => s.routers || []).filter((r) => r.vrrp).map((r) => [r.id, r.vrrp]));
}
const vrrpMark = (v) => (v ? el("span", { class: `vrrp ${v.role}`, title: v.role === "master" ? "VRRP: the router in charge; set by an administrator"
  : "VRRP: takes over when the master fails; set by an administrator" }, v.role === "master" ? "VRRP master" : "VRRP backup") : null);

function setBackup(router, sites) {
  const others = [...new Map(sites.flatMap((s) => s.routers || []).map((r) => [r.id, r])).values()].filter((r) => r.id !== router.id);
  const pick = el("select", {}, el("option", { value: "" }, "none"), ...others.map((r) => el("option", { value: r.id, translate: "no" }, r.name)));
  if (router.vrrp?.role === "master") pick.value = others.find((r) => r.name === router.vrrp.with)?.id || "";
  rackDialog(`VRRP of ${router.name}`, [el("p", { class: "muted" }, "This router is the master. The router chosen here takes over when it fails."),
    el("label", {}, "Backup router", pick)], "Save",
  () => api("/api/router-pairs", { method: "POST", body: JSON.stringify({ router_id: router.id, backup_id: pick.value }) }));
}

// buttons for one discovered entry (port details and list on the sites page)
// undo "add to site" for a wrong device
async function removeFromSite(host, site) {
  if (!window.confirm(`Remove this switch from ${site}? It stays in the list of discovered switches.`)) return;
  try {
    await api(`/api/discovered/${encodeURIComponent(host)}/unadd`, { method: "POST" });
    if (location.hash.startsWith("#/switch/") && pageDevice?.host === host) backToSite();
    else await render();
  } catch (err) { window.alert(err.message); }
}
const removeButton = (host, site) => el("button", { class: "btn act", type: "button", onclick: () => removeFromSite(host, site) }, `Remove from ${site}`);

// discovery results shown on a switch page must follow adding and removing
async function refreshFound() {
  const results = [...viewed.found.values(), ...(viewed.bulk ? viewed.bulk.results : [])].filter((r) => r.ok);
  if (!results.length || !me.can_discover) return;
  const found = await api("/api/discovered").catch(() => null);
  if (!found) return;
  for (const r of results) r.entry = found.entries.find((e) => e.host === r.entry.host) || r.entry;
}

function entryActions(e) {
  if (e.switch_id) return [switchLink(e.switch_id, "Open this switch →"), e.added ? removeButton(e.host, e.site.name) : null];
  return [e.this_site ? el("button", { class: "btn act", type: "button", onclick: () => openAdd(e, "this") }, `Add to ${e.this_site.name}`) : null,
    me.admin ? el("button", { class: "btn act", type: "button", onclick: () => openAdd(e, "new") }, "Add to new site") : null,
    el("button", { class: "btn act", type: "button", onclick: () => lookAt(e.host) }, "Look at it")];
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
// where: this | existing | new | choose (the dialog offers the list of sites)
//        | move (an added switch to a new site; only the site name is asked)
function openAdd(entry, where, site = null, sites = []) {
  adding = { entry, where, site };
  $("#add-title").textContent = where === "move" ? "Move to new site" : where === "choose" ? "Add switch"
    : where === "new" ? "Add to new site" : `Add to ${(site || entry.this_site).name}`;
  const moving = where === "move";
  $("#add-name-row").hidden = $("#add-dns").hidden = $("#add-snmp-note").hidden = moving;
  $("#add-name").required = !moving;
  $("#add-ok").textContent = moving ? "Move" : "Add";
  $("#add-what").textContent = [entry.model || "unknown model", entry.host, entry.ptr].filter(Boolean).join(" · ");
  $("#add-dns").textContent = dnsText(entry);
  $("#add-name").value = defaultName(entry);
  $("#add-choice").replaceChildren(...sites.map((s) => el("option", { value: s.id }, labelOf(s))),
    ...(me.admin ? [el("option", { value: "" }, "New site …")] : []));
  $("#add-choice-row").hidden = where !== "choose";
  $("#add-look").hidden = moving || location.hash.startsWith("#/look/");
  $("#add-site").value = "";
  siteFields();
  $("#add-msg").textContent = "";
  $("#add").showModal();
}
function siteFields() {
  const isNew = adding.where === "new" || adding.where === "move" || (adding.where === "choose" && !$("#add-choice").value);
  $("#add-site-row").hidden = !isNew;
  $("#add-site").required = isNew;
}
const dnsText = (e) => (!e.ptr ? "DNS: no PTR name found for this address."
  : e.ptr_ok ? `DNS: PTR ${e.ptr}, and its A record points back to ${e.host}.`
    : `DNS warning: PTR says ${e.ptr}, but that name does not point back to ${e.host}.`);
$("#add-choice").addEventListener("change", siteFields);
$("#add form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const chosen = $("#add-choice").value;
  const where = adding.where !== "choose" ? adding.where : chosen ? "existing" : "new";
  const siteId = adding.where === "choose" ? chosen : adding.site ? adding.site.id : "";
  try {
    const base = `/api/discovered/${encodeURIComponent(adding.entry.host)}`, siteName = $("#add-site").value;
    const r = where === "move"
      ? await api(`${base}/move`, { method: "POST", body: JSON.stringify({ site: "new", site_name: siteName }) })
      : await api(`${base}/add`, { method: "POST",
        body: JSON.stringify({ name: $("#add-name").value, site: where, site_id: siteId, site_name: siteName }) });
    openSites.add(r.site_id);
    $("#add").close();
    if (location.hash.startsWith("#/look/")) location.hash = `#/switch/${encodeURIComponent(r.switch_id)}`;
    else await render();
  } catch (e) { $("#add-msg").textContent = e.message; }
});
const lookAt = (host) => { location.hash = `#/look/${encodeURIComponent(host)}`; };
$("#add-look").addEventListener("click", () => { $("#add").close(); lookAt(adding.entry.host); });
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

async function moveTo(e, site) {
  if (!window.confirm(`Move this switch from ${e.site.name} to ${site.name}?`)) return;
  try {
    await api(`/api/discovered/${encodeURIComponent(e.host)}/move`, { method: "POST",
      body: JSON.stringify({ site: "existing", site_id: site.id }) });
    openSites.add(site.id); await render();
  } catch (err) { window.alert(err.message); }
}

async function forgetEntry(e) {
  const question = e.added ? `Remove ${e.host} from the overview and from this list?` : `Remove ${e.host} from this list?`;
  if (!window.confirm(question)) return;
  try { await api(`/api/discovered/${encodeURIComponent(e.host)}`, { method: "DELETE" }); await render(); }
  catch (err) { window.alert(err.message); }
}

async function dismissEntry(e) {
  if (!window.confirm(`Stop offering ${e.host} for discovery? An administrator can restore it on the Sites page, under "Not asked again".`)) return;
  try { await api("/api/explore/dismiss", { method: "POST", body: JSON.stringify({ address: e.host, name: e.name || "" }) }); await render(); }
  catch (err) { window.alert(err.message); }
}

async function setEnabled(sw, enabled) {
  if (!enabled && !window.confirm(`Disable ${sw.name}? It is not polled again until somebody enables it.`)) return;
  try {
    await api(`/api/switches/${encodeURIComponent(sw.id)}/enabled`, { method: "POST", body: JSON.stringify({ enabled }) });
    await render();
  } catch (err) { window.alert(err.message); }
}

async function readAgain(sw) {
  lookAgain = sw.host;
  await render();
}

// "☰" of a switch, on its tile and on its page: only what is possible for this one
// a link SNMP cannot see (a standby uplink), or the router's physical interface of one the switch sees
async function declareLink(n, switches) {
  let d;
  try { d = (await api(`/api/switches/${encodeURIComponent(n.id)}`)).data; } catch (e) { window.alert(e.message); return; }
  const port = el("select", { required: "" }, el("option", { value: "" }, "–"),
    ...(d?.interfaces || []).filter((i) => i.type !== "vlan").map((i) => el("option", { value: i.name, translate: "no" }, i.name)));
  const sw = el("select", { required: "" }, el("option", { value: "" }, "–"),
    ...switches.map((x) => el("option", { value: x.id, translate: "no" }, x.name)));
  const number = el("input", { type: "number", min: "1", max: "10000", required: "" });
  rackDialog(`Link of ${n.name}`, [el("label", {}, "Router interface", port), el("label", {}, "Switch", sw),
    el("label", {}, "Switch port", number)], "Save", () => api("/api/declared-links", { method: "POST",
    body: JSON.stringify({ router_id: n.id, router_port: port.value, switch_id: sw.value, switch_port: Number(number.value) }) }));
}

// the SNMP settings of one switch; stored secrets are never sent here
async function openSnmp(sw) {
  const url = `/api/switches/${encodeURIComponent(sw.id)}/snmp`;
  let now;
  try { now = await api(url); } catch (e) { window.alert(e.message); return; }
  const dialog = el("dialog", { class: "dialog snmp-own" });
  const msg = el("p", { class: "error", role: "alert" });
  const fields = SNMP_FIELDS.map((s) => {
    const secret = s.type === "secret";
    const input = s.choices ? el("select", {}, ...s.choices.map(([v, t]) => el("option", { value: v }, t)))
      : el("input", { type: secret ? "password" : s.type || "text", maxlength: "512", autocomplete: secret ? "new-password" : "off",
        placeholder: secret ? (now.has[s.key] ? "stored (empty = keep)" : "") : s.placeholder || "" });
    if (!secret) input.value = now[s.key] ?? (s.choices ? "none" : "");
    return { key: s.key, input, row: el("label", {}, s.label, input) };
  });
  let from = "", profile = null;                   // from: by site, found as you type; profile: an SNMP profile (Baseline: SNMP)
  const shown = () => { typed.hidden = !!from || profile !== null; };
  const chooser = el("select", {}, el("option", { value: "" }, "–"), ...(now.profiles || []).map((p) => el("option", { value: String(p.id), translate: "no" }, p.name)));
  chooser.addEventListener("change", () => { profile = chooser.value === "" ? null : Number(chooser.value); shown(); });
  const picker = switchPicker(now.others, "Copy from switch", (id) => { from = id; shown(); });
  picker.filter.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });
  const typed = el("div", {}, ...fields.map((f) => f.row));
  const version = fields.find((f) => f.key === "version").input;      // only the fields of that version
  const fit = () => { for (const f of fields) f.row.hidden = f.key === "community" ? version.value !== "2c" : /^(user|auth_|priv_)/.test(f.key) && version.value !== "3"; };
  version.addEventListener("change", fit);
  fit();
  const save = async (more) => {
    msg.textContent = "Testing the settings on the switch …";
    try {
      await api(url, { method: "POST", body: JSON.stringify({ values: from || profile !== null ? {} : Object.fromEntries(fields.map((f) => [f.key, f.input.value])),
        copy_from: from, profile, ...more }) });
      dialog.close();
      await render();
      window.alert(more.reset ? `✔ ${sw.name}: back to the default SNMP settings.` : more.anyway ? `✘ ${sw.name}: SNMP settings saved, but the switch did not answer with them.`
        : `✔ ${sw.name}: SNMP settings saved, the switch answered.`);
    } catch (e) {
      msg.textContent = "";
      if (e.message.startsWith("NOANSWER: ")) {
        if (window.confirm(`${e.message.slice(10)}\n\nSave them anyway?`)) await save({ ...more, anyway: true });
      } else msg.textContent = e.message.replace(/^TESTFAILED: /, "");
    }
  };
  const result = el("div", { role: "status" });                  // the test: one line per step, ok or not ok, never a secret
  const test = async () => {
    msg.textContent = ""; result.replaceChildren(el("p", { class: "muted" }, "Testing …"));
    try {
      const r = await api(`${url}/test`, { method: "POST", body: JSON.stringify({ values: from || profile !== null ? {} : Object.fromEntries(fields.map((f) => [f.key, f.input.value])), copy_from: from, profile }) });
      const ok = r.steps.every((s) => s.ok);
      result.replaceChildren(el("p", {}, el("b", {}, ok ? "✔ OK" : "✘ Not OK")),
        ...r.steps.map((s) => el("p", { class: s.ok ? "" : "error" }, `${s.ok ? "✔" : "✘"} ${s.step}: `, el("span", { translate: "no" }, s.detail))));
    } catch (e) { result.replaceChildren(); msg.textContent = e.message; }
  };
  const form = el("form", {}, el("p", {}, el("b", {}, "Use an SNMP profile")), el("label", {}, "Profile (Admin > Baseline > SNMP)", chooser),
    typed, el("details", { class: "copy-from" }, el("summary", {}, "Copy from another switch"), picker.picker), result,
    el("div", { class: "buttons" }, el("button", { type: "submit", class: "btn approve" }, "Save"),
      el("button", { type: "button", class: "btn light", onclick: test }, "Test"),
      now.own ? el("button", { type: "button", class: "btn light", onclick: () => save({ reset: true }) }, "Back to the default") : null,
      el("button", { type: "button", class: "btn light", onclick: () => dialog.close() }, "Cancel")));
  form.addEventListener("submit", (e) => { e.preventDefault(); save({}); });
  dialog.append(el("h3", {}, "SNMP settings"), el("p", { translate: "no" }, sw.name),
    ...(now.write_user ? [el("p", { class: "muted" }, "This switch is read with v2c. Changes to it use the system-wide SNMPv3 write user.")] : []), form, msg);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

function switchMenu(sw, site, sites, { onPage = false, into = null } = {}) {
  const menu = into || el("div", { class: "menu", popover: "auto" });
  const item = (label, action) => el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label);
  // opened where the switch is only a guest: managing is about its home site
  site = (me.admin && sites.find((s) => s.id === sw.in_sites?.[0]?.id)) || site;
  const showIn = () => {                      // further sites, ticked ones can be taken away
    const also = (sw.in_sites || []).slice(1).map((s) => s.id), others = sites.filter((s) => s.id !== site.id);
    if (!me.admin || !others.length) return;
    menu.append(el("hr"), el("h4", {}, "Also show in"), ...others.map((s) => item(`${also.includes(s.id) ? "✓ " : ""}${labelOf(s)}`, async () => {
      const next = also.includes(s.id) ? also.filter((id) => id !== s.id) : [...also, s.id];
      try { await api(`/api/switches/${encodeURIComponent(sw.id)}/sites`, { method: "POST", body: JSON.stringify({ sites: next }) }); await render(); }
      catch (e) { window.alert(e.message); }
    })));
  };
  const url = `/api/switches/${encodeURIComponent(sw.id)}/move`;
  const move = async (body) => {
    const r = await api(url, { method: "POST", body: JSON.stringify(body) });
    openSites.add(r.site_id);
    await render();
  };
  if (!onPage) menu.append(item("Open this switch", () => { location.hash = `#/switch/${encodeURIComponent(sw.id)}`; }), el("hr"));
  if (canOn(site, "switches")) {
    menu.append(item(sw.disabled ? "Enable (poll again)" : "Disable (stop polling)", () => setEnabled(sw, !!sw.disabled)));
  }
  if (me.admin || canOn(site, "discover")) menu.append(item("Rack …", () => openPlace(sw)));
  if (me.admin) menu.append(item("SNMP settings …", () => openSnmp(sw)));
  if (me.admin && sw.kind !== "router") menu.append(item("Enable or disable ports …", () => openPortAdmin(sw)), item("Restart PoE on ports …", () => openPoeCycle(sw)),
    item("Fan mode …", () => openFan(sw)), item("Event log …", () => openEvents(sw)),
    item("Rediscover switch", () => rediscover(sw)), item("SNMP debug …", () => openSnmpDebug(sw)));
  if (sw.kind === "router" && me.admin) {
    const switches = [...new Map(sites.flatMap((s) => s.switches).map((x) => [x.id, x])).values()];
    menu.append(item("Declare link …", () => declareLink(sw, switches)));
    menu.append(item("VRRP backup router …", () => setBackup(sw, sites)));
  }
  const removing = me.admin && !sw.added ? [item("Remove from overview", () => removeSwitch(sw))] : [];
  if (!me.can_discover || !canOn(site, "discover")) {
    showIn();
    if (removing.length) menu.append(el("hr"), ...removing);
    return menu;
  }
  if (canOn(site, "switches")) menu.append(el("hr"));
  const others = managed(sites).filter((s) => s.id !== site.id);
  menu.append(el("h4", {}, "Move to site"), ...others.map((s) =>
    item(sw.home && sw.home.id === s.id ? `${labelOf(s)} (Settings)` : labelOf(s), () => {
      if (window.confirm(`Move ${sw.name} from ${site.name} to ${s.name}?`)) {
        move({ site: "existing", site_id: s.id }).catch((e) => window.alert(e.message));
      }
    })));
  if (me.admin) {
    menu.append(item("New site …", () => askName("Move to new site", "Move", "", async (name) => {
      await move({ site: "new", site_name: name });
      $("#rename").close();
    })));
  } else if (!others.length) menu.append(el("p", {}, "No other site to move to."));
  showIn();
  if (sw.added) menu.append(el("hr"), item(`Remove from ${site.name}`, () => removeFromSite(sw.host, site.name)));
  else if (removing.length) menu.append(el("hr"), ...removing);
  return menu;
}

// a switch listed on the Settings page: kept out of the overview until restored (administrators)
async function removeSwitch(sw) {
  if (!window.confirm(`Remove ${sw.name} from the overview? It is not polled any more and its port data is deleted. The Settings page stays as it is; you can restore it at the bottom of the Sites page.`)) return;
  try {
    await api(`/api/switches/${encodeURIComponent(sw.id)}/remove`, { method: "POST" });
    if (location.hash.startsWith("#/switch/")) backToSite();
    else await render();
  } catch (err) { window.alert(err.message); }
}

function removedCard(removed) {
  if (!removed || !removed.length) return null;
  const restore = async (r) => {
    try { await api("/api/removed/restore", { method: "POST", body: JSON.stringify({ kind: r.kind, id: r.id }) }); await render(); }
    catch (e) { window.alert(e.message); }
  };
  return el("div", { class: "card discovered" },
    el("div", { class: "card-head" }, el("h2", {}, "Removed"), el("span", { class: "muted" }, "Listed on the Settings page, but taken out of the overview")),
    el("table", { class: "ports" }, el("tbody", {}, ...removed.map((r) => el("tr", {}, el("td", { class: "num" }, r.name),
      el("td", { class: "muted" }, r.detail),
      el("td", { class: "choices" }, el("button", { class: "btn light", type: "button", onclick: () => restore(r) }, "Restore")))))));
}

function dismissedCard(dismissed) {
  if (!dismissed || !dismissed.length) return null;
  const restore = async (d) => {
    try { await api(`/api/explore/dismissed/${encodeURIComponent(d.host)}/restore`, { method: "POST" }); await render(); }
    catch (e) { window.alert(e.message); }
  };
  return el("div", { class: "card discovered" },
    el("div", { class: "card-head" }, el("h2", {}, "Not asked again"), el("span", { class: "muted" }, "Addresses discovery stopped offering")),
    el("table", { class: "ports" }, el("tbody", {}, ...dismissed.map((d) => el("tr", {}, el("td", { class: "num" }, d.host),
      el("td", { class: "muted" }, d.name || ""),
      el("td", { class: "choices" }, el("button", { class: "btn light", type: "button", onclick: () => restore(d) }, "Restore")))))));
}

// "☰" menu of one row. A popover lies above the table, so it is never clipped.
function entryMenu(e, sites, selection) {
  const menu = el("div", { class: "menu", popover: "auto" });
  menu.addEventListener("beforetoggle", (ev) => {
    if (ev.newState !== "open") return;
    menu.replaceChildren();
    if (discChosen.has(e.host) && discChosen.size > 1) {        // a ticked row stands for all ticked ones
      menu.append(el("p", {}, `For all ${discChosen.size} selected switches:`));
      bulkItems(menu, selection, sites);
    } else entryItems(menu, e, sites);
  });
  return burger(menu, e.name || e.host);
}

function entryItems(menu, e, sites) {
  const item = (label, action) => el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label);
  if (e.switch_id) {
    menu.append(item("Open this switch", () => { location.hash = `#/switch/${encodeURIComponent(e.switch_id)}`; }), el("hr"));
    if (e.added) {
      menu.append(item(`Remove from ${e.site.name}`, () => removeFromSite(e.host, e.site.name)), el("hr"),
        el("h4", {}, "Move to site"), ...sites.filter((s) => s.id !== e.site.id).map((s) => item(labelOf(s), () => moveTo(e, s))),
        ...(me.admin ? [item("New site …", () => openAdd(e, "move"))] : []), el("hr"));
    } else menu.append(el("p", {}, `In ${e.site.name}, listed on the Settings page: move it with the ☰ on its tile or page.`));
  } else if (!e.added) {
    menu.append(item("Look at it (without adding)", () => lookAt(e.host)), el("hr"),
      el("h4", {}, "Add to site"), ...sites.map((s) =>
      item(e.this_site && e.this_site.id === s.id ? `${labelOf(s)} (seen here)` : labelOf(s), () => openAdd(e, "existing", s))),
      ...(me.admin ? [item("New site …", () => openAdd(e, "new"))] : []), el("hr"));
  }
  menu.append(item("Look up DNS again", () => lookUp(e).then(render, (err) => window.alert(err.message))));
  if (!e.switch_id) menu.append(item("Don't ask about this again", () => dismissEntry(e)));
  if (e.added || !e.switch_id) menu.append(item("Remove", () => forgetEntry(e)));
}

function burger(menu, what, look = "btn light burger") {
  const button = el("button", { class: look, type: "button", "aria-label": `Actions for ${what}` }, "☰");
  button.popoverTargetElement = menu;
  placeUnder(menu, button);
  return [button, menu];
}
// a popover menu opens next to its button
function placeUnder(menu, button) {
  menu.addEventListener("toggle", (ev) => {
    if (ev.newState !== "open") return;
    const b = button.getBoundingClientRect(), h = menu.offsetHeight;
    const w = menu.offsetWidth;          // opens to the right where there is room
    menu.style.left = `${b.left + w + 8 <= window.innerWidth ? b.left : Math.max(8, b.right - w)}px`;
    menu.style.top = `${b.bottom + h + 8 > window.innerHeight ? Math.max(8, b.top - h - 4) : b.bottom + 4}px`;
  });
}

// a group of pages in the top bar: [[label, address] or "hr"]; one page alone is a plain button
function navGroup(host, label, items) {
  const wanted = JSON.stringify(items);
  host.hidden = !items.length;
  if (host.dataset.items === wanted) return;
  host.dataset.items = wanted;
  const pages = items.filter((i) => i !== "hr").flatMap((i) => (Array.isArray(i[1]) ? i[1] : [i]));
  if (pages.length < 2) { host.replaceChildren(...pages.map(([text, href]) => el("a", { class: "btn", href }, text))); return; }
  const link = (i) => el("a", { href: i[1], onclick: () => menu.hidePopover() }, i[0]);
  const menu = el("div", { class: "menu", popover: "auto" }, ...items.map((i) => (i === "hr" ? el("hr")
    : Array.isArray(i[1]) ? el("details", {}, el("summary", {}, i[0]), ...i[1].map(link)) : link(i))));       // [label, [pages]] = a submenu
  const button = el("button", { class: "btn", type: "button" }, label, " ▾");
  button.popoverTargetElement = menu;
  placeUnder(menu, button);
  host.replaceChildren(button, menu);
}
// the portable app: one person on one computer, so what a server has for its users and its network is left out
const SERVER_ONLY = ["#/syslog", "#/users", "#/alerting", "#/security", "#/setup", "#/intercom"];
const portablePage = (i) => !me.portable || !Array.isArray(i) || !SERVER_ONLY.includes(i[1]);
function topNav() {
  if (me.portable) for (const id of ["#report", "#message-settings", "#inbox", "#update"]) $(id).hidden = true;
  $("#events-nav").hidden = !me.events;
  navGroup($("#assets-nav"), "Inventory", [["inventory", "Switches", "#/inventory"], ["vendors", "Vendors", "#/devices"], ["inventory", "Devices", "#/clients"], ["inventory", "Racks", "#/racks"]]
    .filter(([feature]) => me.features.includes(feature)).map(([, text, href]) => [text, href]));
  navGroup($("#admin-nav"), "Admin", me.admin ? [["Server status", "#/status"], ["Network", "#/network"], ["STP advisor", "#/stp"], ["VLAN links", "#/vlan-links"], ["Baseline", [["Switches", "#/baseline/switches"], ["SNMP", "#/baseline/snmp"], ["STP", "#/baseline/stp"]]], ["Syslog", "#/syslog"], "hr", ["Users", "#/users"],
    ["Alerting", "#/alerting"], ["Security", "#/security"], ["Settings", "#/settings"], ["Journal", "#/journal"], ["Setup check", "#/setup"]].filter(portablePage).concat(me.portable ? [["Backup and import", "#/portable"]] : []) : []);
}
placeUnder($("#account-menu"), $("#account"));
$("#account-menu").addEventListener("click", (e) => { if (e.target.closest("button:not(.theme)")) $("#account-menu").hidePopover(); });

// --- context menu (right-click) ---------------------------------------------------
let ctxMenuEl = null;
function showCtxMenu(x, y, items) {
  ctxMenuEl?.remove();
  const m = el("div", { class: "menu" });
  m.style.cssText = `position:fixed;left:${x}px;top:${y}px;z-index:9999`;
  for (const it of items) {
    if (it === "hr") { m.append(el("hr")); continue; }
    if (it.heading) { m.append(el("h4", {}, it.heading)); continue; }
    m.append(el("button", { type: "button", onclick: () => { m.remove(); ctxMenuEl = null; it.action(); } }, it.label));
  }
  document.body.append(m);
  ctxMenuEl = m;
  const rect = m.getBoundingClientRect();
  if (rect.right > window.innerWidth) m.style.left = `${Math.max(0, x - rect.width)}px`;
  if (rect.bottom > window.innerHeight) m.style.top = `${Math.max(0, y - rect.height)}px`;
  const close = (e) => { if (!m.contains(e.target)) { m.remove(); ctxMenuEl = null; document.removeEventListener("pointerdown", close, true); } };
  setTimeout(() => document.addEventListener("pointerdown", close, true), 0);
}

// --- site menu --------------------------------------------------------------------
const siteOnMap = (site) => { location.hash = `#/map/${encodeURIComponent(site.id)}`; };
// "Refresh site": the switches of the site and its subsites are read now; a small circle runs after the name until they are done
const refreshing = new Set();
let refreshLoop = false;
function spinner(id) {
  const node = el("span", { class: "spin", role: "img", "aria-label": "Reading the switches", title: "Reading the switches of this site …" });
  node.dataset.spin = id;
  node.hidden = !refreshing.has(id);
  return node;
}
const paintSpinners = () => document.querySelectorAll(".spin[data-spin]").forEach((n) => { n.hidden = !refreshing.has(n.dataset.spin); });
async function followRefresh(started = false) {
  if (refreshLoop) return;
  refreshLoop = true;
  try {
    for (let round = 0; round < 300; round++) {                 // ten minutes at most
      const was = refreshing.size || (started && round === 0 ? 1 : 0);
      const found = await api("/api/site-refresh");
      const now = new Set([...found.sites.map((id) => `s:${id}`), ...found.switches.map((id) => `w:${id}`)]);
      refreshing.clear();
      for (const id of now) refreshing.add(id);
      paintSpinners();
      working("site-refresh", refreshing.size);
      if (!refreshing.size) { if ((was || started) && !arranging) await render(); return; }
      await new Promise((r) => setTimeout(r, 2000));
    }
  } catch { /* signed out, or the server is away: the circles stop */ } finally {
    refreshing.clear();
    paintSpinners();
    working("site-refresh", false);
    refreshLoop = false;
  }
}
async function refreshSite(site) {
  try {
    const r = await api(`/api/site-refresh/${encodeURIComponent(site.id)}`, { method: "POST" });
    if (!r.started && !r.running) { window.alert(`${site.name} was read a moment ago. Again in ${r.wait} seconds.`); return; }
    refreshing.add(`s:${site.id}`);
    paintSpinners();
    followRefresh(true);
  } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); }
}

function siteMenu(site, sites, discovered, arrange) {
  const menu = el("div", { class: "menu", popover: "auto" });
  const item = (label, action) => el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label);
  menu.append(item("View on map", () => siteOnMap(site)), item("Refresh site", () => refreshSite(site)));
  if (me.admin && arrange) menu.append(item("Arrange", arrange));
  if (!(me.admin || (me.can_discover && canOn(site, "discover")))) return burger(menu, site.name);
  menu.append(el("hr"), item("Rename site …", () => openRename(site)));
  if (me.can_discover) menu.append(item("Add switches from the discovered list …", () => openPick(site, discovered)));
  if (me.can_discover && canOn(site, "discover")) menu.append(item("Discover all neighbours of this site …", () => explore(`Discover neighbours: ${site.name}`, { site: site.id })));
  const below = family(sites, site).length - 1;
  if (me.admin) {
    menu.append(el("hr"));
    menu.append(item("Add tag …", () => openSiteTag(site, "add")));
    if (site.tags?.length) menu.append(item("Replace tag …", () => openSiteTag(site, "replace")), item("Remove tag …", () => openSiteTag(site, "remove")));
    if (site.switches?.length) menu.append(item("SNMP access of the switches …", () => openSiteSnmp(site)));
    if (!site.parent) menu.append(item("New subsite …", () => newSite(site)));
    else menu.append(item("Make it a top-level site", () => putUnder(site, null)));
    const others = sites.filter((s) => !s.parent && s.id !== site.id && s.id !== site.parent);
    if (!below && others.length) menu.append(el("h4", {}, "Move under"), ...others.map((p) => item(p.name, () => putUnder(site, p))));
  }
  menu.append(el("hr"), site.added ? item("Delete site", () => deleteSite(site, below))
    : me.admin ? item("Remove site from overview", () => removeSite(site))
      : el("p", {}, "Set on the Settings page: only an administrator can remove it."));
  return burger(menu, site.name);
}

// add, replace or remove a colour tag of one site; the tag itself and who may see it stay as they are
async function openSiteTag(site, what) {
  let all;
  try { all = (await api("/api/tags")).tags; } catch (e) { window.alert(e.message); return; }
  const here = new Set((site.tags || []).map((t) => t.name));
  const old = el("select", { required: "" }, ...[...here].map((n) => el("option", { value: n, translate: "no" }, n)));
  const pick = el("select", {}, el("option", { value: "" }, "New tag"), ...all.filter((t) => !here.has(t.name)).map((t) => el("option", { value: t.name, translate: "no" }, t.name)));
  const name = el("input", { maxlength: "24" }), color = el("input", { type: "color", value: "#3e63dd" });
  const fresh = el("div", {}, el("label", {}, "Name", name), el("label", {}, "Colour", color));
  pick.addEventListener("change", () => { fresh.hidden = !!pick.value; });
  rackDialog(`${what === "add" ? "Add tag" : what === "remove" ? "Remove tag" : "Replace tag"}: ${site.name}`, [
    what === "add" ? "" : el("label", {}, "Tag of this site", old),
    what === "remove" ? "" : el("div", {}, el("label", {}, what === "add" ? "Tag" : "New tag instead", pick), fresh),
  ], "Save", () => api(`/api/sites/${encodeURIComponent(site.id)}/tags`, { method: "POST", body: JSON.stringify({
    remove: what === "add" ? "" : old.value, add: what === "remove" ? "" : pick.value || name.value, color: color.value }) }));
}

// link, PoE and neighbour follow a port change only after a while: ask for those ports for about a minute
let portFollow = 0;
async function followPorts(sw, ports) {
  const where = location.hash, mine = ++portFollow;
  for (const wait of [1000, 3000, 4000, 6000, 10000, 15000, 20000]) {
    await new Promise((r) => setTimeout(r, wait));
    if (location.hash !== where || mine !== portFollow) return;
    let r;
    try { r = await api(`/api/switches/${encodeURIComponent(sw.id)}/ports-admin/state`, { method: "POST", body: JSON.stringify({ ports }) }); } catch { return; }
    if (r.changed && location.hash === where) await render();
  }
}

// enable or disable ports of one switch: a preview first, uplinks are never touched (the server refuses the whole request)
async function openPortAdmin(sw) {
  let d;
  try { d = await api(`/api/switches/${encodeURIComponent(sw.id)}`); } catch (e) { window.alert(e.message); return; }
  const ports = (d.data?.ports || []).filter((p) => p.type !== "vlan" && p.ifindex);
  const dialog = el("dialog", { class: "dialog snmp-own" });
  const msg = el("p", { class: "error", role: "alert" }), result = el("div", { role: "status" });
  const action = el("select", {}, el("option", { value: "down" }, "Disable"), el("option", { value: "up" }, "Enable"));
  const boxes = ports.map((p) => {
    const box = el("input", { type: "checkbox", value: String(p.port) });
    return { box, row: el("label", { class: "check" }, box, " ", el("span", { translate: "no" }, `${p.name || p.port}`), el("span", { class: "muted" }, ` · ${p.admin === "down" ? "disabled" : "enabled"}`)) };
  });
  const confirm = el("button", { type: "button", class: "btn approve", hidden: "" }, "Confirm");
  const body = () => ({ ports: boxes.filter((b) => b.box.checked).map((b) => Number(b.box.value)), up: action.value === "up" });
  const call = async (path) => api(`/api/switches/${encodeURIComponent(sw.id)}/ports-admin${path}`, { method: "POST", body: JSON.stringify(body()) });
  const preview = async () => {
    msg.textContent = ""; confirm.hidden = true;
    if (!body().ports.length) { msg.textContent = "Choose at least one port."; return; }
    result.replaceChildren(el("p", { class: "muted" }, "Asking the switch …"));
    try {
      const r = await call("/preview");
      result.replaceChildren(...r.rows.map((x) => el("p", { class: x.refused ? "error" : "" },
        `${x.refused ? "✘" : x.change ? "→" : "="} `, el("span", { translate: "no" }, x.name), `: ${x.refused ? `not allowed, ${x.refused}` : x.change ? `${x.now} → ${x.to}` : `already ${x.now}`}`, x.unknown && !x.refused && x.to === "down" ? el("span", { class: "muted" }, " · ", "No neighbour data: check that it is not an uplink") : null)),
        ...(r.blocked ? [el("p", { class: "error" }, "Nothing is changed: an uplink must stay enabled. Take it out of the choice.")] : []));
      confirm.hidden = r.blocked;
    } catch (e) { result.replaceChildren(); msg.textContent = e.message; }
  };
  confirm.addEventListener("click", async () => {
    confirm.hidden = true; msg.textContent = "";
    try {
      const r = await call("");
      const good = r.results.every((x) => x.ok);
      result.replaceChildren(el("p", {}, el("b", {}, good ? "✔ OK" : "✘ Not OK")),
        ...r.results.map((x) => el("p", { class: x.ok ? "" : "error" }, `${x.ok ? "✔" : "✘"} `, el("span", { translate: "no" }, x.name), `: ${x.now}`)));
      await render();
      if (good) followPorts(sw, body().ports);
    } catch (e) { result.replaceChildren(); msg.textContent = e.message; }
  });
  const form = el("form", {}, el("label", {}, "Action", action), el("p", {}, el("b", {}, "Ports")),
    el("div", { class: "ports-pick" }, ...boxes.map((b) => b.row)), result,
    el("div", { class: "buttons" }, el("button", { type: "button", class: "btn light", onclick: preview }, "Preview"), confirm,
      el("button", { type: "button", class: "btn light", onclick: () => dialog.close() }, "Close")));
  form.addEventListener("submit", (e) => e.preventDefault());
  action.addEventListener("change", () => { result.replaceChildren(); confirm.hidden = true; });
  dialog.append(el("h3", {}, "Enable or disable ports"), el("p", { translate: "no" }, sw.name), form, msg);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  sheet(dialog);
}

// an SNMP profile for all or chosen switches of a site: tested first, applied only to the ones where the test worked
async function openSiteSnmp(site) {
  let data;
  try { data = await api("/api/snmp-profiles"); } catch (e) { window.alert(e.message); return; }
  const dialog = el("dialog", { class: "dialog snmp-own" });
  const msg = el("p", { class: "error", role: "alert" }), result = el("div", { role: "status" });
  const profile = el("select", {}, ...data.profiles.map((p) => el("option", { value: String(p.id), translate: "no" }, p.name)));
  const boxes = site.switches.filter((s) => s.kind !== "router").map((s) => {
    const box = el("input", { type: "checkbox", value: s.id }); box.checked = true;
    return { box, row: el("label", { class: "check" }, box, " ", el("span", { translate: "no" }, s.name)) };
  });
  const all = el("input", { type: "checkbox" }); all.checked = true;
  all.addEventListener("change", () => boxes.forEach((b) => { b.box.checked = all.checked; }));
  const run = async (apply) => {
    const picked = boxes.filter((b) => b.box.checked).map((b) => b.box.value);
    if (!picked.length) { msg.textContent = "Choose at least one switch."; return; }
    if (apply && !window.confirm(`Apply this profile to ${picked.length} switch${picked.length === 1 ? "" : "es"}? Only those where the test works are changed.`)) return;
    msg.textContent = ""; result.replaceChildren(el("p", { class: "muted" }, "Testing …"));
    try {
      const r = await api(`/api/sites/${encodeURIComponent(site.id)}/snmp`, { method: "POST", body: JSON.stringify({ profile: Number(profile.value), switches: picked, apply }) });
      const good = r.results.filter((x) => x.ok).length;
      result.replaceChildren(el("p", {}, el("b", {}, good === r.results.length ? "✔ OK" : "✘ Not OK"), ` ${good} of ${r.results.length}${apply ? " applied" : " work"}`),
        ...r.results.map((x) => el("p", { class: x.ok ? "" : "error" }, `${x.ok ? "✔" : "✘"} `, el("span", { translate: "no" }, x.name), ": ", el("span", { translate: "no" }, x.applied ? "applied" : x.detail))));
      if (apply) await render();
    } catch (e) { result.replaceChildren(); msg.textContent = e.message; }
  };
  const form = el("form", {}, el("label", {}, "Profile (Admin > Baseline > SNMP)", profile),
    el("p", {}, el("b", {}, "Switches")), el("label", { class: "check" }, all, " All"), ...boxes.map((b) => b.row), result,
    el("div", { class: "buttons" }, el("button", { type: "button", class: "btn approve", onclick: () => run(true) }, "Test and apply"),
      el("button", { type: "button", class: "btn light", onclick: () => run(false) }, "Test only"),
      el("button", { type: "button", class: "btn light", onclick: () => dialog.close() }, "Close")));
  form.addEventListener("submit", (e) => e.preventDefault());
  dialog.append(el("h3", {}, "SNMP access of the switches"), el("p", { translate: "no" }, site.name), form, msg);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

// sites and subsites (administrators)
function newSite(parent = null) {
  askName(parent ? `New subsite of ${parent.name}` : "New site", "Create", "", async (name, floor) => {
    const r = await api("/api/sites", { method: "POST", body: JSON.stringify({ name, floor, parent: parent ? parent.id : "" }) });
    openSites.add(r.site_id);
    if (parent) openSites.add(parent.id);
    $("#rename").close(); await render();
  }, parent ? parent.floor : "");
}
async function putUnder(site, parent) {
  if (!window.confirm(parent ? `Move ${site.name} under ${parent.name}? Everyone with access to ${parent.name} then sees ${site.name} too.`
    : `Make ${site.name} a top-level site? Access given for its parent no longer includes it.`)) return;
  try {
    await api(`/api/sites/${encodeURIComponent(site.id)}/parent`, { method: "POST", body: JSON.stringify({ parent: parent ? parent.id : "" }) });
    if (parent) { openSites.add(parent.id); openSites.add(site.id); }
    await render();
  } catch (e) { window.alert(e.message); }
}

// one dialog for a site name: renaming, or naming a new site
let naming = null;
function askName(title, ok, value, action, floor, { label = "Name", max = 64, empty = false } = {}) {       // floor: undefined = no such field
  naming = action;
  $("#rename-label").textContent = label;
  $("#rename-name").maxLength = max;
  $("#rename-name").required = !empty;
  $("#rename-floor-row").hidden = floor === undefined;
  $("#rename-floor").value = floor || "";
  $("#rename h2").textContent = title;
  $("#rename-ok").textContent = ok;
  $("#rename-name").value = value;
  $("#rename-msg").textContent = "";
  $("#rename").showModal();
}
const openRename = (site) => askName("Rename site", "Rename", site.plain, async (name, floor) => {
  await api(`/api/sites/${encodeURIComponent(site.id)}`, { method: "POST", body: JSON.stringify({ name, floor }) });
  $("#rename").close(); await render();
}, site.floor);
$("#rename form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try { await naming($("#rename-name").value, $("#rename-floor").value); }
  catch (e) { $("#rename-msg").textContent = e.message; }
});
$("#rename-cancel").addEventListener("click", () => $("#rename").close());

async function removeSite(site) {
  if (!window.confirm(`Remove the site ${site.name} from the overview? Its switches from the Settings page are not polled any more and their port data is deleted. Switches added here go back to the discovered list, moved-in ones to their own site. You can restore the site at the bottom of this page.`)) return;
  try { await api(`/api/sites/${encodeURIComponent(site.id)}`, { method: "DELETE" }); await render(); }
  catch (err) { window.alert(err.message); }
}
async function deleteSite(site, below) {
  const n = site.switches.length + (site.routers || []).length;
  if (!window.confirm(`Delete the site ${site.name}? ${n === 1 ? "Its switch stays" : `Its ${n} switches stay`} in the discovered list, as "not added". Switches from the Settings page go back to their own site.${below ? " Its subsites stay, as top-level sites." : ""}`)) return;
  try { await api(`/api/sites/${encodeURIComponent(site.id)}`, { method: "DELETE" }); await render(); }
  catch (err) { window.alert(err.message); }
}

// several entries of the discovered list at once, into one site
let picking = null;
function openPick(site, discovered) {
  const entries = discovered.filter((e) => !(e.switch_id && (!e.added || e.site.id === site.id)));
  picking = { site, rows: entries.map((e) => {
    const check = el("input", { type: "checkbox" });
    const name = defaultName(e);
    const note = el("span", { class: "muted" }, e.switch_id ? `moves from ${e.site.name}` : "not added");
    return { e, check, name, note, row: el("label", { class: "pick-row" }, check, el("span", {}, el("b", {}, name), ` ${e.host} · ${e.model || "unknown model"}`), note) };
  }) };
  $("#pick-title").textContent = `Add switches to ${site.name}`;
  for (const r of picking.rows) {
    r.row.classList.toggle("onboarded", dimAdded && onboarded(r.e));
    r.row.classList.toggle("other", otherDevice(r.e));
    if (otherDevice(r.e)) r.note.textContent = "not a switch";
  }
  $("#pick-list").replaceChildren(...newFirst(picking.rows, (r) => r.e).map((r) => r.row));
  $("#pick-msg").textContent = entries.length ? ""
    : "Nothing to add: the discovered list has no other switches. Use “Add switch” or discover neighbours first.";
  $("#pick-ok").disabled = !entries.length;
  $("#pick").showModal();
}
$("#pick form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const chosen = picking.rows.filter((r) => r.check.checked).map((r) => r.e);
  if (!chosen.length) { $("#pick-msg").textContent = "Tick at least one switch."; return; }
  $("#pick").close();
  openSeveral(chosen, picking.site);
});
$("#pick-cancel").addEventListener("click", () => $("#pick").close());

// --- discovered switches: filter, sort, several at once -----------------------------
// Administrators can fade out devices that are not switches (kept in this browser). Others never get them.
const othersFaded = () => { try { return localStorage.getItem("fadeOthers") === "1"; } catch { return false; } };
document.documentElement.dataset.others = othersFaded() ? "faded" : "";
function fadeOthersCheck() {
  const box = el("input", { type: "checkbox", "aria-label": "Fade out devices that are not switches" });
  box.checked = othersFaded();
  document.documentElement.dataset.others = box.checked ? "faded" : "";
  box.addEventListener("change", () => {
    try { localStorage.setItem("fadeOthers", box.checked ? "1" : "0"); } catch { /* not kept */ }
    document.documentElement.dataset.others = box.checked ? "faded" : "";
    for (const other of document.querySelectorAll("input[aria-label='Fade out devices that are not switches']")) other.checked = box.checked;
  });
  return el("label", { class: "check", title: "Grey out and shrink routers, servers and other devices that are not switches" }, box, " Fade other devices");
}
let discFilter = "", discSort = { key: "found", dir: 1 };
const discChosen = new Set();         // hosts

const defaultName = (e) => (e.name || e.ptr.split(".")[0] || e.host).slice(0, 64);
const fixedEntry = (e) => e.switch_id && !e.added;      // set in config.yaml: cannot be moved or removed
const entryStatus = (e) => (e.switch_id ? (e.added ? "added here" : "on the Settings page") : e.added ? "added, inactive" : e.switch ? "not added" : "not a switch");

// Switches that already have a site step back: greyed and below the others. On by default.
let dimAdded = true;
const onboarded = (e) => !!(e.switch_id || e.added);
// Routers, servers and other devices that answered are always greyed and come last.
const otherDevice = (e) => !e.switch && !onboarded(e);
const newFirst = (list, entry = (x) => x) => [...list].sort((a, b) => otherDevice(entry(a)) - otherDevice(entry(b))
  || (dimAdded ? onboarded(entry(a)) - onboarded(entry(b)) : 0));

// add or move one entry to a site; target = { site_id } or { site_name } for a new one
async function placeEntry(e, target, name) {
  const base = `/api/discovered/${encodeURIComponent(e.host)}`;
  const body = target.site_id ? { site: "existing", site_id: target.site_id } : { site: "new", site_name: target.site_name };
  if (!e.switch_id) body.name = name || defaultName(e);
  return api(e.switch_id ? `${base}/move` : `${base}/add`, { method: "POST", body: JSON.stringify(body) });
}

// Several into one site: a name for every new switch (already added ones keep theirs),
// and what happened is shown beside each. site = null: a new site, named here.
let several = null;
function openSeveral(list, site) {
  const rows = list.map((e) => {
    const name = e.switch_id ? null : el("input", { type: "text", maxlength: "64", autocomplete: "off", required: "", "aria-label": `Name for ${e.host}` });
    if (name) name.value = defaultName(e);
    const note = el("span", { class: "note muted" }, e.switch_id ? `moves from ${e.site.name}` : "");
    return { e, name, note, done: false, row: el("div", { class: "name-row" },
      name || el("b", {}, e.name || e.host), el("span", { class: "muted" }, `${e.host} · ${e.model || "unknown model"}`), note) };
  });
  several = { rows, site, siteId: site ? site.id : "" };
  $("#several-title").textContent = `Add or move ${list.length} switch${list.length === 1 ? "" : "es"} to ${site ? site.name : "a new site"}`;
  $("#several-site-row").hidden = !!site;
  $("#several-site").required = !site;
  $("#several-site").value = "";
  $("#several-list").replaceChildren(...rows.map((r) => r.row));
  $("#several-msg").textContent = "";
  $("#several-ok").disabled = false;
  $("#several").showModal();
}
$("#several form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const job = several;
  $("#several-ok").disabled = true; $("#several-msg").textContent = "";
  let failed = 0;
  for (const r of job.rows.filter((x) => !x.done)) {          // one after the other
    try {
      const result = await placeEntry(r.e, job.siteId ? { site_id: job.siteId } : { site_name: $("#several-site").value },
        r.name ? r.name.value : null);
      job.siteId = result.site_id; openSites.add(job.siteId);
      r.done = true; discChosen.delete(r.e.host);
      if (r.name) r.name.disabled = true;
      r.note.textContent = "done ✓";
    } catch (e) {
      if (e instanceof LoginRequired) return;
      failed++; r.note.textContent = e.message;
    }
  }
  $("#several-ok").disabled = false;
  if (!failed) $("#several").close(); else $("#several-msg").textContent = `${failed} did not work, see the list. Press Add to try those again.`;
  await render();
});
$("#several-cancel").addEventListener("click", () => $("#several").close());

const lookUp = (e) => api(`/api/discovered/${encodeURIComponent(e.host)}/dns`, { method: "POST" });

// the same operation on all chosen entries, one after the other
async function forChosen(entries, action) {
  const errors = [];
  for (const e of entries) {
    try { await action(e); discChosen.delete(e.host); } catch (err) { errors.push(`${e.host}: ${err.message}`); }
  }
  await render();
  if (errors.length) window.alert(errors.join("\n"));
}

// the items for several entries at once; entries() gives the ticked ones
function bulkItems(menu, entries, sites) {
  const item = (label, action) => el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label);
  const into = (site) => {
    const list = entries().filter((e) => !(e.switch_id && site && e.site.id === site.id));
    if (!list.length) { window.alert(`The selected switches are already in ${site.name}.`); return; }
    openSeveral(list, site);
  };
  const remove = () => {
    const list = entries();
    if (!window.confirm(`Remove ${list.length} entr${list.length === 1 ? "y" : "ies"} from the list? Added switches among them also leave the overview.`)) return;
    forChosen(list, (e) => api(`/api/discovered/${encodeURIComponent(e.host)}`, { method: "DELETE" }));
  };
  menu.append(el("h4", {}, "Add or move to site"), ...sites.map((s) => item(labelOf(s), () => into(s))),
    ...(me.admin ? [item("New site …", () => into(null))] : []), el("hr"), item("Look up DNS again", () => forChosen(entries(), lookUp)), item("Remove", remove));
}

function bulkMenu(entries, sites) {
  const menu = el("div", { class: "menu", popover: "auto" });
  bulkItems(menu, entries, sites);
  return burger(menu, "the selected switches");
}

// "Discovered switches" on the Sites page: closed until opened; a tag says how many were found since this browser last had it open
function discoveredFolder(entries, sites) {
  const card = discoveredCard(entries, sites);
  if (!card) return null;
  const fresh = entries.filter((e) => !fixedEntry(e) && !e.switch_id);
  const newest = () => Math.max(0, ...fresh.map((e) => e.first_at || 0));
  let mark = null;
  try { mark = Number(localStorage.getItem("discoveredSeen:" + me.user)); } catch { /* not kept */ }
  const remember = () => { try { localStorage.setItem("discoveredSeen:" + me.user, String(newest())); } catch { /* not kept */ } };      // the server's clock, not this browser's
  if (!mark) { remember(); mark = newest(); }                           // the first visit: what is there counts as seen
  const added = fresh.filter((e) => e.first_at > mark).length;
  const title = el("span", {}, "Discovered switches", el("span", { class: "muted" }, ` (${entries.length})`),
    added ? el("span", { class: "new-tag" }, ` ${added} new`) : null);
  const box = switchFolder("discovered", title, false, card);
  if (box.open) remember();
  box.querySelector("summary").addEventListener("click", () => setTimeout(() => { if (box.open) remember(); }));
  return box;
}

function discoveredCard(entries, sites) {
  if (!entries.length) return null;
  for (const host of [...discChosen]) if (!entries.some((e) => e.host === host && !fixedEntry(e))) discChosen.delete(host);
  const chosen = () => entries.filter((e) => discChosen.has(e.host));
  const ip = (a) => a.split(".").reduce((n, part) => n * 256 + Number(part), 0);
  const columns = [["name", "Name", (e) => e.name], ["model", "Model", (e) => e.model], ["host", "Address", (e) => ip(e.host)],
    ["ptr", "DNS name", (e) => e.ptr], ["seen", "Seen on", (e) => (e.seen_on ? `${e.seen_on.name} ${String(e.seen_on.ports[0].port).padStart(3, "0")}` : "")],
    ["found", "Found", (e) => e.found_at], ["status", "Status", entryStatus]];
  const tbody = el("tbody"), thead = el("thead"), bar = el("span", { class: "bulk-bar" });
  const [button, menu] = bulkMenu(chosen, sites);
  let shown = entries;
  const count = el("span", {});
  const all = el("input", { type: "checkbox", "aria-label": "Select all shown", onchange: () => {
    for (const e of selectable()) if (all.checked) discChosen.add(e.host); else discChosen.delete(e.host);
    draw();
  } });
  // "all" leaves out other devices, unless the list shows nothing else
  const selectable = () => {
    const free = shown.filter((e) => !fixedEntry(e)), switches = free.filter((e) => !otherDevice(e));
    return switches.length ? switches : free;
  };
  const tick = () => {
    const n = discChosen.size, can = selectable();
    count.textContent = n ? `${n} selected` : "";
    bar.hidden = !n;
    all.checked = can.length > 0 && can.every((e) => discChosen.has(e.host));
  };
  const draw = () => {
    const words = discFilter.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const value = columns.find((c) => c[0] === discSort.key)[2];
    shown = entries.filter((e) => {
      const text = [e.name, e.model, e.host, e.ptr, e.seen_on ? e.seen_on.name : "entered by hand", entryStatus(e)].join(" ").toLowerCase();
      return words.every((w) => text.includes(w));
    }).sort((a, b) => {
      const x = value(a), y = value(b);
      return discSort.dir * (typeof x === "number" ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true }));
    });
    shown = newFirst(shown);                 // the chosen sorting stays within both groups
    thead.replaceChildren(el("tr", {}, el("th", {}, all), ...columns.map(([key, label]) =>
      el("th", { "aria-sort": discSort.key !== key ? "none" : discSort.dir > 0 ? "ascending" : "descending" },
        el("button", { type: "button", class: "sort", onclick: () => { discSort = { key, dir: discSort.key === key ? -discSort.dir : 1 }; draw(); } },
          label, discSort.key !== key ? "" : discSort.dir > 0 ? " ▲" : " ▼"))), el("th", {})));
    tbody.replaceChildren(...shown.map((e) => {
      const check = el("input", { type: "checkbox", "aria-label": `Select ${e.name || e.host}`,
        title: fixedEntry(e) ? "Set on the Settings page" : "", onchange: () => { if (check.checked) discChosen.add(e.host); else discChosen.delete(e.host); tick(); } });
      check.checked = discChosen.has(e.host);
      check.disabled = !!fixedEntry(e);
      return el("tr", { class: otherDevice(e) ? "other" : dimAdded && onboarded(e) ? "onboarded" : "" }, el("td", {}, check),
        el("td", { class: "num", title: e.descr || "" }, e.name || "–"), el("td", {}, e.model || "–"), el("td", {}, e.host),
        el("td", { title: dnsText(e) }, e.ptr ? `${e.ptr}${e.ptr_ok ? "" : " ⚠"}` : "–"),
        el("td", {}, seenText(e)), el("td", {}, age(e.found_at)), el("td", {}, entryStatus(e)),
        el("td", { class: "actions-cell" }, ...entryMenu(e, sites, chosen)));
    }));
    tick();
  };
  const search = el("input", { class: "search", type: "search", placeholder: "Filter this list", value: discFilter,
    oninput: (e) => { discFilter = e.target.value; draw(); } });
  bar.append(count, button, menu);
  const dim = el("button", { type: "button", class: "btn light toggle", title: "Grey out switches that already have a site, and list them last",
    onclick: () => { dimAdded = !dimAdded; press(); draw(); } });
  const press = () => { dim.setAttribute("aria-pressed", String(dimAdded)); dim.textContent = `${dimAdded ? "☑" : "☐"} Added ones last`; };
  press();
  draw();
  return el("div", { class: "card discovered" },
    el("div", { class: "card-head" }, el("h2", {}, "Discovered switches"), el("span", { class: "muted" }, `${entries.length} found on request or entered by hand`), bar, dim, me.admin ? fadeOthersCheck() : null, search),
    el("div", { class: "scroll" }, el("table", { class: "ports" }, thead, tbody)));
}

// "Core, ports 31, 32 (blocked)": forwarding ports come first
function seenText(e) {
  if (e.via) return `via ${e.via.host}, port ${e.via.port}`;
  if (e.scanned) return "network scan";
  if (!e.seen_on) return "entered by hand";
  const ports = e.seen_on.ports;
  return `${e.seen_on.name}, port${ports.length > 1 ? "s" : ""} ${ports.map((p) => `${p.port}${p.blocked ? " (blocked)" : ""}`).join(", ")}`;
}

// Neighbours of many switches or of one device: list them, ask for a yes, then one by one.
// request: {site} or {nodes: [...]} for the server to work out, or {targets} that are known.
// quiet: no window when there is nothing to ask.
let exploring = null;
const exploreRow = (cls, ...content) => $("#explore-list").append(el("div", { class: cls }, ...content));
const exploreLine = (...content) => exploreRow("found-row", ...content);
const deviceRow = (isSwitch, name, details, ...more) => exploreRow(isSwitch ? "found-row" : "found-row other",
  el("b", {}, name), el("span", {}, details), ...(isSwitch ? [] : [el("span", {}, "not a switch")]), ...more);
// a button to stop discovery from ever offering this address again, until restored on the Sites page
function dismissBtn(address, name, done) {
  const btn = el("button", { class: "btn act", type: "button" }, "Don't ask again");
  btn.onclick = async () => {
    btn.disabled = true;
    try { await api("/api/explore/dismiss", { method: "POST", body: JSON.stringify({ address, name: name || "" }) }); done?.(); btn.replaceWith(el("span", { class: "muted" }, "won't ask again")); }
    catch (e) { btn.disabled = false; window.alert(e.message); }
  };
  return btn;
}

// -> the answer; {ok: false} if refused; null if the login ended
async function askOne(t) {
  try {
    const r = t.from.startsWith("found:")
      ? await api("/api/explore/probe", { method: "POST", body: JSON.stringify({ host: t.from.slice(6), port: t.port, address: t.address }) })
      : await api(discoverPath({ id: t.from }, t.port, t.address), { method: "POST" });
    if (r.ok) {
      deviceRow(r.entry.switch, r.entry.name || r.address, `${r.entry.model || "unknown model"} · ${r.address}`,
        el("span", { class: "muted" }, `${t.from_name} port ${t.port}`));
    } else exploreLine(el("span", { class: "muted" }, `${t.address} did not answer`), dismissBtn(t.address, t.name));
    return r;
  } catch (e) {
    if (e instanceof LoginRequired) { $("#explore").close(); return null; }
    exploreLine(el("span", { class: "muted" }, `${t.address}: ${e.message}`), dismissBtn(t.address, t.name));
    return { ok: false };
  }
}

// why neighbours are not asked: "3 already in the overview, 2 outside discovery.networks (…)"
function skipped(plan) {
  const outside = [...new Set(plan.outside_addresses || [])].slice(0, 5);
  return [plan.in_overview ? `${plan.in_overview} already in the overview` : "",
    plan.known ? `${plan.known} already discovered` : "",
    plan.no_address ? `${plan.no_address} announce no IPv4 management address` : "",
    plan.outside ? `${plan.outside} outside discovery.networks (${outside.join(", ")}${plan.outside > outside.length ? ", …" : ""})` : "",
    plan.dismissed ? `${plan.dismissed} not asked again` : ""]
    .filter(Boolean).join(", ");
}

// The server reads at most 20 not-added devices per request, so long lists go in parts.
async function neighbourPlan(request, progress) {
  const parts = [];
  for (let i = 0; request.nodes && i < request.nodes.length; i += 20) parts.push({ ...request, nodes: request.nodes.slice(i, i + 20) });
  const plan = { targets: [], known: 0, outside: 0, in_overview: 0, no_address: 0, dismissed: 0, outside_addresses: [], failed: [], listed: [] };
  const asked = new Set();
  for (const [i, part] of (parts.length ? parts : [request]).entries()) {
    if (exploring.stop) break;
    if (parts.length > 1) progress(`${i * 20} of ${request.nodes.length}`);
    const p = await api("/api/explore/targets", { method: "POST", body: JSON.stringify(part) });
    for (const t of p.targets) if (!asked.has(t.address)) { asked.add(t.address); plan.targets.push(t); }
    for (const key of ["known", "outside", "in_overview", "no_address", "dismissed"]) plan[key] += p[key];
    plan.outside_addresses.push(...p.outside_addresses);
    plan.failed.push(...p.failed); plan.listed.push(...p.listed);
  }
  return plan;
}

async function explore(title, request, quiet = false) {
  if (exploring) return;
  const run = exploring = { stop: false, asked: 0 };
  const head = $("#explore-head"), list = $("#explore-list"), stop = $("#explore-stop");
  const open = () => { if (!$("#explore").open) $("#explore").showModal(); };
  $("#explore-title").textContent = title;
  list.replaceChildren(); stop.hidden = true;
  head.textContent = "Looking for neighbours …";
  if (!quiet) open();
  try {
    const plan = request.targets ? { targets: request.targets, known: 0, outside: 0, failed: [] }
      : await neighbourPlan(request, (done) => { stop.hidden = false; head.textContent = `Looking for neighbours … (${done})`; open(); });
    stop.hidden = true;
    if (run.stop) return;
    const aside = skipped(plan);
    for (const f of plan.failed) exploreLine(el("span", { class: "muted" }, `${f.name} could not be read: ${f.reason}`), dismissBtn(f.host, f.name));
    const n = plan.targets.length;
    if (!n) {
      head.textContent = `No new neighbour to ask.${aside ? ` (${aside})` : ""}`;
      if (plan.failed.length) open();
      return;
    }
    const names = plan.targets.slice(0, 20).map((t) => `${t.address}  (${t.from_name} port ${t.port}${t.name ? `, calls itself ${deviceName(t.name)}` : ""})`);
    if (!window.confirm(`Ask ${n} neighbour(s)?\n\nSNMP credentials are sent to each of these addresses, whatever kind of device it is:\n\n${names.join("\n")}${n > 20 ? `\n… and ${n - 20} more` : ""}`)) {
      $("#explore").close();
      return;
    }
    open(); stop.hidden = false;
    let answered = 0;
    for (const t of plan.targets) {
      if (run.stop) break;
      head.textContent = `Asking ${run.asked + 1} of ${n}: ${t.address} …`;
      run.asked++;
      const r = await askOne(t);
      if (r === null) return;
      if (r.ok) answered++;
    }
    head.textContent = `${run.stop ? "Stopped" : "Done"}: ${run.asked} of ${n} asked, ${answered} answered.${aside ? ` (${aside})` : ""}`
      + (answered ? " They are listed under “Discovered switches” and drawn on the map." : "");
  } catch (e) {
    head.textContent = e.message;
    open();
  } finally {
    stop.hidden = true;
    exploring = null;
    if (!$("#explore").open && run.asked) render();
  }
}
// --- autodiscover -------------------------------------------------------------------
const CRAWL_MAX = 300;             // addresses asked in one run

// from all switches along the neighbours, going on through everything that is a switch
async function crawl(depth) {
  if (exploring) return;
  if (!window.confirm(`Follow the neighbours of all switches, up to ${depth} hop(s)?\n\nEvery address a switch reports inside discovery.networks receives SNMP credentials, whatever kind of device it is. At most ${CRAWL_MAX} addresses; you can stop at any time. Nothing is added to a site.`)) return;
  const run = exploring = { stop: false, asked: 0 };
  const head = $("#explore-head"), stop = $("#explore-stop");
  $("#explore-title").textContent = "Autodiscover: following neighbours";
  $("#explore-list").replaceChildren(); stop.hidden = false;
  $("#explore").showModal();
  const visited = new Set();
  let first = null;                                      // what your own switches report
  let answered = 0, hop = 0, frontier = null;            // null: all switches of the overview
  try {
    while (hop < depth && !run.stop && run.asked < CRAWL_MAX) {
      hop++;
      const next = [];
      const walk = (host) => { if (!visited.has(host)) { visited.add(host); next.push(`found:${host}`); } };
      const requests = frontier ? [] : [{ site: "" }];
      for (let i = 0; frontier && i < frontier.length; i += 20) requests.push({ nodes: frontier.slice(i, i + 20) });
      for (const request of requests) {
        if (run.stop) break;
        head.textContent = `Hop ${hop}: reading neighbours … (${run.asked} asked, ${answered} answered)`;
        const plan = await api("/api/explore/targets", { method: "POST", body: JSON.stringify(request) });
        for (const f of plan.failed) exploreLine(el("span", { class: "muted" }, `${f.name} could not be read: ${f.reason}`), dismissBtn(f.host, f.name));
        first = first || plan;
        for (const d of plan.listed) if (d.switch) walk(d.host);
        for (const t of plan.targets) {
          if (run.stop || run.asked >= CRAWL_MAX) break;
          head.textContent = `Hop ${hop}: asking ${t.address} … (${run.asked} asked, ${answered} answered)`;
          run.asked++;
          const r = await askOne(t);
          if (r === null) return;
          if (r.ok) { answered++; if (r.entry.switch) walk(r.address); }
        }
      }
      if (!next.length) break;
      frontier = next;
    }
    head.textContent = `${run.stop ? "Stopped" : run.asked >= CRAWL_MAX ? `Limit of ${CRAWL_MAX} reached` : "Done"}: `
      + `${run.asked} asked, ${answered} answered, ${hop} hop(s).`;
    if (first) {
      const why = skipped(first);
      exploreLine(el("span", {}, why ? `Neighbours of your switches that were not asked: ${why}.`
        : first.targets.length ? "" : "Your switches report no neighbours (LLDP)."));
      if (!run.asked && (first.no_address || !why)) exploreLine(el("span", {}, "“Scan a network” finds devices without LLDP information."));
      if (first.outside) exploreLine(el("span", {}, "To ask another private network, add it under “Scan a network”."));
    }
  } catch (e) {
    if (!(e instanceof LoginRequired)) head.textContent = e.message;
  } finally {
    stop.hidden = true;
    exploring = null;
    if (!$("#explore").open && run.asked) render();
  }
}

// the scan runs on the server; closing the window does not stop it
async function followScan() {
  if (exploring) return;
  const run = exploring = { stop: false, closed: false, scan: true };
  const head = $("#explore-head"), stop = $("#explore-stop");
  $("#explore-title").textContent = "Autodiscover: scanning";
  $("#explore-list").replaceChildren(); stop.hidden = false; head.textContent = "…";
  $("#explore").showModal();
  let shown = 0, job = null;
  try {
    for (;;) {
      if (run.stop) { run.stop = false; await api("/api/scan", { method: "DELETE" }); }
      ({ job } = await api("/api/scan"));
      if (!job || run.closed) break;
      for (const f of job.found.slice(shown)) deviceRow(f.switch, f.name || f.host, `${f.model || "unknown model"} · ${f.host}`);
      shown = job.found.length;
      head.textContent = `${job.running ? "Scanning" : job.done < job.total ? "Stopped" : "Done"} ${job.network}: ${job.done} of ${job.total} asked, ${shown} answered.`;
      working("scan", job.running);
      if (!job.running) break;
      await new Promise((r) => setTimeout(r, 1000));
    }
  } catch (e) {
    if (!(e instanceof LoginRequired)) head.textContent = e.message;
  } finally {
    working("scan", false);
    stop.hidden = true;
    exploring = null;
    if (!$("#explore").open) render();
  }
}

const autoMode = () => document.querySelector('input[name="auto-mode"]:checked').value;
function autoFields() {
  const scan = autoMode() === "scan";
  $("#auto-depth-row").hidden = scan;
  $("#auto-net-row").hidden = $("#auto-snmp-row").hidden = !scan;
  $("#auto-added").hidden = !scan || !$("#auto-added").childElementCount;
  $("#auto-net").required = scan;
  $("#auto-note").textContent = scan ? "Sends the SNMP credentials to every address of the range, at most a /22. A new private subnet is remembered and can be removed here."
    : "Asks what your switches report as neighbours. Results go to the discovered list; nothing is added.";
}
let autoNets = [];                 // where credentials may go now
const ipv4 = (a) => a.split(".").reduce((n, part) => n * 256 + Number(part), 0);
// is the network typed inside one of the allowed ones? The server decides; this is for the question asked
function allowedAlready(text) {
  const read = (s) => { const [a, bits = "32"] = s.split("/"); return { ip: ipv4(a), bits: Number(bits) }; };
  const net = read(text);
  return autoNets.map(read).some((n) => net.bits >= n.bits
    && Math.floor(net.ip / 2 ** (32 - n.bits)) === Math.floor(n.ip / 2 ** (32 - n.bits)));
}
function showNetworks({ networks, added }) {
  autoNets = networks;
  $("#auto-nets").replaceChildren(...networks.map((n) => el("option", { value: n })));
  $("#auto-added").replaceChildren(...(added.length ? [el("span", { class: "muted" }, "Added here:")] : []),
    ...added.map((n) => el("button", { type: "button", class: "btn light", title: `Remove ${n}`, onclick: () => forgetNetwork(n) }, `${n} ✕`)));
  autoFields();
}
async function forgetNetwork(network) {
  if (!window.confirm(`Remove ${network}? Nothing in it is asked by discovery any more. Switches already added to a site stay and are polled.`)) return;
  try { showNetworks(await api("/api/scan/forget", { method: "POST", body: JSON.stringify({ network }) })); }
  catch (e) { $("#auto-msg").textContent = e.message; }
}
async function openAuto() {
  try {
    const state = await api("/api/scan");
    if (state.job && state.job.running) { await followScan(); return; }
    $("#auto form").reset();
    $("#auto-net").value = state.networks[0] || "";
    $("#auto-snmp").replaceChildren(...snmpSources.map((s) => el("option", { value: s.id }, s.name)));
    $("#auto-msg").textContent = "";
    showNetworks(state);
    $("#auto").showModal();
  } catch (e) { window.alert(e.message); }
}
for (const radio of document.querySelectorAll('input[name="auto-mode"]')) radio.addEventListener("change", autoFields);
$("#auto-cancel").addEventListener("click", () => $("#auto").close());
$("#auto form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (autoMode() === "follow") {
    $("#auto").close();
    await crawl(Number($("#auto-depth").value));
    return;
  }
  const network = $("#auto-net").value.trim();
  const add = !allowedAlready(network);
  if (!window.confirm(`Send the SNMP credentials to every address of ${network}, whatever sits there?${add
    ? "\n\nThis subnet is new: it is remembered, and discovery may ask devices in it from now on." : ""}`)) return;
  try {
    await api("/api/scan", { method: "POST", body: JSON.stringify({ network, snmp_from: $("#auto-snmp").value, add }) });
    $("#auto").close();
    await followScan();
  } catch (e) { $("#auto-msg").textContent = e.message; }
});

$("#explore-stop").addEventListener("click", () => { if (exploring) exploring.stop = true; });
$("#explore-close").addEventListener("click", () => $("#explore").close());
$("#explore").addEventListener("close", () => {
  if (exploring && exploring.scan) exploring.closed = true;
  else if (exploring) exploring.stop = true;     // it redraws when its last question is answered
  else if ($("#explore-list").childElementCount) render();
});

const foundKey = (port, n) => `${port} ${n.address || ""}`;

function neighborActions(sw, port, n, found, allowed) {
  if (n.switch_id) {
    return el("div", { class: "actions" }, switchLink(n.switch_id, "Open this switch →"),
      n.added && allowed ? el("div", {}, removeButton(n.added.host, n.added.site)) : null);
  }
  if (!allowed) return el("div", { class: "actions faint" }, sw.preview ? "Add the switch to a site to discover its neighbours."
    : sw.disabled ? "Disabled: nothing is asked." : "You may not discover here.");
  const key = foundKey(port.port, n);
  const out = el("div", {}, found.has(key) ? discoveryResult(found.get(key)) : null);
  const button = el("button", { class: "btn", type: "button", onclick: async () => {
    button.disabled = true; out.replaceChildren(el("div", { class: "faint" }, "Asking the neighbour …"));
    try {
      const r = await api(discoverPath(sw, port.port, n.address), { method: "POST" });
      found.set(key, r); out.replaceChildren(discoveryResult(r));
    } catch (e) { out.replaceChildren(el("div", { class: "found" }, e.message)); }
    button.disabled = false;
  } }, "Discover this neighbour");
  return el("div", { class: "actions" }, button, out);
}

const discoverPath = (sw, port, address) =>
  `/api/switches/${encodeURIComponent(sw.id)}/ports/${port}/discover${address ? `?address=${encodeURIComponent(address)}` : ""}`;

// --- switch view ----------------------------------------------------------------
// what stays when the same switch is drawn again: clicked port and discovery results
const newView = (id) => ({ id, pinned: null, found: new Map(), page: { port: null, n: 0 }, npage: { port: null, n: 0 }, bulk: null, legend: false, history: false, changed: [], arrow: null, devices: null, allDevices: false, deviceFilter: "", openPorts: new Set() });
let viewed = newView(null);
let vlanPageSize = 10;                // VLAN list in the port details: 10, 25, 50 or 0 = all


// --- discover all neighbours of one switch ----------------------------------------
// One probe after the other through the same endpoint as a single one, so the server
// applies the same permission and address checks to each.
async function discoverAll(sw) {
  const mine = viewed;
  const targets = new Map();                       // address -> port (each address once)
  for (const p of sw.data.ports) {
    for (const n of p.neighbors) if (!n.switch_id && n.address && !targets.has(n.address)) targets.set(n.address, p.port);
  }
  try {                                            // addresses not to be asked again
    for (const d of (await api("/api/sites")).dismissed || []) targets.delete(d.host);
  } catch (e) { if (e instanceof LoginRequired) return; }
  if (!targets.size) { mine.bulk = { done: true, total: 0, results: [], skipped: [] }; drawBulk(); return; }
  const list = [...targets.keys()];
  if (!window.confirm(`Ask ${list.length} neighbour(s)?\n\nThe SNMP credentials of this switch are sent to each of these addresses that is inside discovery.networks, whatever kind of device it is:\n\n${list.slice(0, 20).join("\n")}${list.length > 20 ? "\n…" : ""}`)) return;
  const bulk = mine.bulk = { done: false, stop: false, total: list.length, results: [], skipped: [], dismissed: new Set() };
  const here = () => viewed === mine && !bulk.stop && location.hash === `#/switch/${encodeURIComponent(sw.id)}`;
  drawBulk();
  for (const [address, port] of targets) {
    if (!here()) break;
    try {
      const r = await api(discoverPath(sw, port, address), { method: "POST" });
      mine.found.set(foundKey(port, { address }), r); bulk.results.push({ port, ...r });
    } catch (e) {
      if (e instanceof LoginRequired) return;
      bulk.skipped.push({ port, address, reason: e.message });
    }
    drawBulk();
  }
  bulk.done = true; drawBulk();
}

function drawBulk() {
  const box = $("#bulk"), b = viewed.bulk;
  if (!box) return;
  if (!b) { box.replaceChildren(); return; }
  const answered = b.results.filter((r) => r.ok), silent = b.results.filter((r) => !r.ok);
  const asked = b.results.length + b.skipped.length;
  const head = !b.total ? "No neighbour with an address to ask (known switches are left out)."
    : `${b.done ? (asked < b.total ? "Stopped" : "Done") : "Asking"}: ${asked} of ${b.total} · ${answered.length} answered · ${silent.length} silent · ${b.skipped.length} not asked`;
  const line = (port, ...rest) => el("div", { class: "found-row" }, el("span", { class: "num" }, `Port ${port}`), ...rest);
  const forget = (address) => (b.dismissed.has(address) ? el("span", { class: "muted" }, "won't ask again") : dismissBtn(address, "", () => b.dismissed.add(address)));
  box.replaceChildren(el("div", { class: "bulk" },
    el("div", { class: "bulk-head" }, el("b", {}, head),
      b.done ? null : el("button", { class: "btn light", type: "button", onclick: () => { b.stop = true; } }, "Stop")),
    ...answered.map((r) => line(r.port, el("b", {}, r.entry.name || r.address), el("span", {}, `${r.entry.model || "unknown model"} · ${r.address}`),
      el("span", { class: "choices" }, ...entryActions(r.entry)))),
    ...silent.map((r) => line(r.port, el("span", { class: "muted" }, `${r.address} did not answer`), forget(r.address))),
    ...b.skipped.map((r) => line(r.port, el("span", { class: "muted" }, `${r.address}: ${r.reason}`), forget(r.address))),
    answered.length ? el("p", { class: "muted" }, "Also listed under “Discovered switches” on the Sites page.") : null));
}
// the mouseover of a port on the front panel: the main facts, without clicking
function portHint(p) {
  return [`Port ${p.port}`, p.alias, p.neighbors?.length > 1 ? `${p.neighbors.length} neighbours` : p.neighbors?.[0] ? neighbor(p.neighbors[0]) : "",
    speed(p), p.untagged.length ? `VLAN ${p.untagged[0]}` : "", p.tagged.length ? `${p.tagged.length} tagged VLANs` : "",
    p.poe ? `PoE: ${p.poe}${p.poe_class === undefined ? "" : ` · class ${p.poe_class}`}` : ""].filter(Boolean);
}
function speed(p) {
  if (p.admin === "down") return "disabled";
  if (p.oper !== "up") return p.oper;
  return !p.speed ? "up" : p.speed >= 1000 ? `${p.speed / 1000}G` : `${p.speed}M`;
}

// Sites and switches on the left. Switches are listed for unfolded sites only; the
// folding is the same as on the Sites page.
let wantSite = null;                  // site to scroll to once the Sites page is drawn
let pageDevice = null;                // the switch or router whose page was drawn last
// the page of a device that is gone: back to its site in the list
function backToSite() {
  if (pageDevice) { openSites.add(pageDevice.site); wantSite = pageDevice.site; }
  sitesInitialised = true; filterText = ""; pageDevice = null;
  location.hash = "#/";
}
// the top bar wraps on narrower windows: what sticks below it needs its real height
new ResizeObserver(() => {
  const height = $(".topbar").offsetHeight;
  if (height) document.documentElement.style.setProperty("--top", `${height}px`);
}).observe($(".topbar"));
// a dot on a site in the left list: red = something does not answer, yellow = a switch reports a problem
function siteHint(sites, site) {
  const inside = family(sites, site).flatMap((s) => [...s.switches, ...(s.routers || [])]).filter((s) => !s.disabled);
  const down = new Set(inside.filter((s) => s.error && !s.offline_ack).map((s) => s.id)).size;
  const ill = new Set(inside.filter((s) => s.summary?.problems?.length).map((s) => s.id)).size;
  if (!down && !ill) return null;
  const what = [down ? `${down} not answering` : "", ill ? `${ill} with problems` : ""].filter(Boolean).join(", ");
  return el("span", { class: down ? "warn-dot bad" : "warn-dot warn", title: what, role: "img", "aria-label": what });
}

function sidebar(data, activeId, on) {
  const list = el("div", { class: "side-list" });
  reveal(data.sites);
  const expandAll = () => { for (const s of data.sites) openSites.add(s.id); on.toggled(); };
  const collapseAll = () => { openSites.clear(); on.toggled(); };
  const head = (...actions) => el("div", { class: "side-head" }, el("h3", {}, "Sites"), ...actions);
  const sorter = () => {
    const changed = () => {
      markUnsaved(list);
      sortLike(data.sites, [...list.querySelectorAll("[data-id]")].map((n) => n.dataset.id));
    };
    const item = (site, cls) => {
      const handle = el("span", { class: "handle", title: "Drag to move this site" }, "⠿");
      const node = el("div", { class: cls, "data-id": site.id },
        el("div", { class: site.parent ? "sside sub" : "sside" }, handle, el("span", { class: "goto", translate: "no" }, site.name)));
      draggable(node, handle, `.${cls}`, changed);
      return node;
    };
    const groups = data.sites.filter((s) => !s.parent).map((site) => {
      const node = item(site, "sgroup");
      node.append(el("div", {}, ...family(data.sites, site).slice(1).map((s) => item(s, "ssub"))));
      return node;
    });
    const button = (label, onclick, primary) => el("button", { type: "button", class: primary ? "btn primary" : "btn light", onclick }, label);
    const byFloor = () => {
      data.sites.sort((a, b) => floorRank(a.floor) - floorRank(b.floor));
      markUnsaved(list);
      draw();
    };
    return [head(),
      el("div", { class: "side-sort" }, button("Sort by floor", byFloor), button("Save order", () => saveOrder(data.sites), true),
        button("Cancel", () => { forgetUnsaved(); sortingSide = false; render(); })),
      el("div", {}, ...groups)];
  };
  const draw = () => list.replaceChildren(...(sortingSide ? sorter() : [
    head(...(me.admin && !arranging && data.sites.length > 1
      ? [el("button", { type: "button", class: "side-action", title: "Sort sites", "aria-label": "Sort sites", onclick: () => { sortingSide = true; draw(); } }, "⇅")] : []),
      el("button", { type: "button", class: "side-action", title: "Expand all", onclick: expandAll }, "▼▼"),
      el("button", { type: "button", class: "side-action", title: "Collapse all", onclick: collapseAll }, "▶▶")),
    ...asTree(data.sites).flatMap((site) => {
    if (site.parent && !openSites.has(site.parent)) return [];
    const open = openSites.has(site.id);
    const toggle = () => { toggleSite(data.sites, site); on.toggled(); };
    return [el("div", { class: site.parent ? "sside sub" : "sside" },
      el("button", { type: "button", class: "fold", "aria-expanded": String(open), "aria-label": `${open ? "Fold" : "Unfold"} ${site.name}`, onclick: toggle }, open ? "▼" : "▶"),
      el("button", { type: "button", class: "goto", translate: "no", title: site.name, onclick: () => on.site(site.id) }, site.name), spinner(`s:${site.id}`), tagDots(site), siteHint(data.sites, site),
      el("small", {}, String(family(data.sites, site).reduce((n, s) => n + s.switches.length, 0)))),
    ...(open ? devicesOf(site) : []).map((sw) => el("a", { class: `sw${site.parent ? " sub" : ""}${sw.id === activeId ? " active" : ""}`, href: `#/switch/${encodeURIComponent(sw.id)}` },
      dot(state(sw)), el("span", { translate: "no", class: sw.disabled ? "swname off" : "swname", title: sw.disabled ? "disabled" : "" }, sw.name), tagDots(sw), spinner(`w:${sw.id}`),
      alsoMark(sw, site.id, true), sw.summary?.problems?.length ? el("span", { class: "hw", title: sw.summary.problems.join("\n") }, "⚠") : null,
      el("span", { class: "ip" }, sw.host)))];
  })]));
  draw();
  return { node: el("aside", { class: "sidebar" }, list), draw };
}

// PoE of several switches, [{total, used, away}]; offline and disabled ones are counted apart
function poeSum(list) {
  const sum = (items, key) => Math.round(items.reduce((n, p) => n + (p[key] || 0), 0));
  const here = list.filter((p) => !p.away), away = sum(list.filter((p) => p.away), "total");
  const total = sum(here, "total"), used = sum(here, "used");
  return [total ? `PoE ${used} of ${total} W · ${total - used} W free` : "", away ? `${away} W on offline or disabled switches` : ""].filter(Boolean).join(" · ");
}
const poeOf = (switches) => poeSum(switches.filter((s) => s.summary?.poe).map((s) => ({ ...s.summary.poe, away: !!(s.disabled || s.error) })));
// PoE budget of the offline and disabled switches, in watts
const poeAway = (switches) => Math.round(switches.filter((s) => s.disabled || s.error).reduce((n, s) => n + (s.summary?.poe?.total || 0), 0));
// at the same place on every site row; no version numbers
const olderMark = (n) => (n ? el("span", { class: "older", title: `${n} switch(es) have an older firmware or boot code` }, "! Firmware") : null);
// the load of a site as a bar; offline and disabled switches are not counted
function poeLoad(switches) {
  const here = switches.filter((s) => s.summary?.poe && !s.disabled && !s.error).map((s) => s.summary.poe);
  const total = here.reduce((n, p) => n + (p.total || 0), 0), used = here.reduce((n, p) => n + (p.used || 0), 0);
  if (!total) return null;
  const pct = poePercent(used, total), bar = svg("svg", { viewBox: "0 0 100 10", preserveAspectRatio: "none", "aria-hidden": "true" });
  svg("rect", { width: 100, height: 10, class: "track" }, bar);
  svg("rect", { width: Math.min(Math.max(pct, 0), 100), height: 10, fill: poeColor(pct) }, bar);
  return el("span", { class: "poe-load" }, bar, el("b", {}, `${pct} %`));
}
const POE_CLASS = ["up to 15.4 W", "up to 4 W", "up to 7 W", "up to 15.4 W", "up to 30 W"];     // IEEE 802.3af/at, power at the switch

// temperature, fans and power supplies, as the switch reports them
function healthCard(h, poe, acks = {}, onAck = null, snmp = null, hw = null) {
  const count = (list) => [...list.reduce((m, s) => m.set(s, (m.get(s) || 0) + 1), new Map())].map(([s, n]) => `${n} ${s}`).join(", ");
  const fact = (name, value, bad) => (value ? el("span", { class: bad ? "fact bad" : "fact" }, el("b", {}, `${name} `), value) : null);
  const open = h.problems.filter((p) => !acks[p]);
  const failed = (what) => open.some((p) => p.startsWith(what));
  const problem = (p) => el("span", { class: acks[p] ? "problem acked" : "problem" }, acks[p] ? `✓ ${p} · acknowledged by ${acks[p].by}` : `⚠ ${p}`,
    onAck ? el("button", { type: "button", class: "btn light", onclick: () => onAck(p, !acks[p]) }, acks[p] ? "Undo" : "Acknowledge") : null);
  const rpm = h.fans.map((f) => Number(f.rpm)).filter((n) => n > 0);
  return el("div", { class: open.length ? "card health failing" : "card health" },
    dot(open.length ? "bad" : "ok"),
    fact("Temperature", h.temp === null ? "" : `${h.temp} °C`, failed("Temperature")),
    fact("Fans", h.fans.length ? `${count(h.fans.map((f) => f.state))}${rpm.length ? ` · ${[...new Set([Math.min(...rpm), Math.max(...rpm)])].join("–")} rpm` : ""}` : "", failed("Fan")),
    fact("Power", count(h.psus), failed("Power")),
    fact("PoE", poe ? `${poe.used} of ${poe.total} W` : "", false),
    fact("CPU", h.cpu === undefined ? "" : `${h.cpu} %`, false),
    fact("Memory", h.mem === undefined ? "" : `${h.mem} %`, false),
    fact("Firmware", hw?.firmware || "", false),
    fact("Boot code", hw?.boot || "", false),
    fact("SNMP", snmp ? `v${snmp}` : "", false),
    ...h.problems.map(problem));
}
// the SFP module of a port, if the switch reports on it
// always three lines; a port without a module or without readings shows "–"
function opticLines(o) {
  const row = (k, v, bad) => el("div", { class: bad ? "row bad" : "row", title: v }, el("span", {}, k), el("span", {}, v));
  if (!o) return ["SFP receive", "SFP transmit", "SFP module"].map((k) => row(k, "–"));
  const power = (v) => (v === null ? "no light" : v === undefined ? "–" : `${v.toFixed(1)} dBm`);
  return [row("SFP receive", o.los ? "signal lost" : power(o.rx), o.los), row("SFP transmit", power(o.tx)),
    row("SFP module", [o.temp !== undefined ? `${o.temp} °C` : "", o.volt !== undefined ? `${o.volt.toFixed(2)} V` : "",
      o.fault && o.fault !== "No Fault" ? o.fault : ""].filter(Boolean).join(" · ") || "–")];
}

// peek: only the front panel and port details, into the window over the map
// A folder on the switch page: closed or open as the default says, until this browser has been told otherwise
function switchFolder(key, title, open, ...nodes) {
  const read = () => { try { const v = JSON.parse(localStorage.getItem("folders") || "{}"); return v && typeof v === "object" ? v : {}; } catch { return {}; } };
  const summary = el("summary", {}, el("h2", {}, title));
  const box = el("details", { class: "fold" }, summary, ...nodes);
  box.open = key in read() ? read()[key] === true : open;
  summary.addEventListener("click", () => setTimeout(() => {            // after the browser has toggled it
    try { localStorage.setItem("folders", JSON.stringify({ ...read(), [key]: box.open })); } catch { /* not kept */ }
  }));
  return box;
}

// Administrators: something to change in spanning tree on this switch, and the way there. Asked once a minute at most:
// the switch page is drawn again often, and the advice is worked out over all switches.
let stpKnown = { at: 0, asked: null };
function stpMark(sw) {
  const mark = el("a", { class: "stp-mark", href: `#/stp/${encodeURIComponent(sw.id)}`, hidden: "" });
  if (Date.now() - stpKnown.at > 60000) stpKnown = { at: Date.now(), asked: api("/api/stp/switches").catch(() => null) };
  stpKnown.asked.then((found) => {
    const entry = found?.switches.find((s) => s.id === sw.id);
    if (!entry) return;
    const ports = entry.ports.filter((p) => p.fix.length && !p.ack).length;
    if (!ports && !entry.priority && !entry.bpdu_guard) return;
    mark.textContent = ports ? `STP: ${ports} port(s) to change` : "STP: settings to change";
    mark.hidden = false;
  });
  return mark;
}

// handout button with its format and colour choices, and the live view choice: the same for switches and routers
function handoutControls(sw) {
  const handout = el("button", { class: "btn light", type: "button", title: "Print sheet of this switch: front panel, VLANs and port lines",
    onclick: async () => {
      try { await downloadHandout(sw, await handoutChoice()); } catch (e) { window.alert(e.message); }
    } }, "⤓ Handout");
  const handoutPick = el("select", { class: "pick", "aria-label": "Handout format", title: "Format of the handout, for this browser",
    onchange: (e) => { try { if (e.target.value) localStorage.setItem("handout", e.target.value); else localStorage.removeItem("handout"); } catch { /* not kept */ } } },
    el("option", { value: "" }, "Handout: default"),
    ...Object.entries(HANDOUT_FORMATS).map(([value, label]) => el("option", { value }, label)));
  const inkPick = el("select", { class: "pick", "aria-label": "Handout colours", title: "Colour or black and white, for this browser",
    onchange: (e) => { try { if (e.target.value) localStorage.setItem("handoutInk", e.target.value); else localStorage.removeItem("handoutInk"); } catch { /* not kept */ } } },
    el("option", { value: "" }, "Ink: default"), el("option", { value: "colour" }, "Colour"), el("option", { value: "mono" }, "Black and white"));
  try { inkPick.value = ["colour", "mono"].includes(localStorage.getItem("handoutInk")) ? localStorage.getItem("handoutInk") : ""; } catch { /* storage blocked */ }
  try { handoutPick.value = HANDOUT_FORMATS[localStorage.getItem("handout")] ? localStorage.getItem("handout") : ""; } catch { /* storage blocked */ }
  return [handoutPick, inkPick, handout];
}

function liveControl(sites, sw, peek = null) {
  if (peek || sw.preview || sw.disabled) return null;
  const choice = el("select", { class: "pick", "aria-label": "Live view", title: "Read the switch again and again",
    onchange: (e) => { liveSeconds = Number(e.target.value); e.target.blur(); live(sites, sw); } },
    ...[0, 10, 30, 60].map((s) => el("option", { value: String(s) }, s ? `Live: every ${s} s` : "Live: off")));
  choice.value = String(liveSeconds);
  return choice;
}

function renderSwitch(sites, sw, peek = null, shown = null) {
  noteRoles(shown || sites.sites);
  colors = sw.vlan_colors || {};
  const d = sw.data;
  const content = peek || el("main", { class: "content" });
  if (!peek) {
  $("#crumb").replaceChildren(el("a", { href: "#/" }, sw.preview ? "Not added" : sw.site.name), el("span", { class: "sep" }, "›"),
    el("b", { translate: "no" }, sw.name), el("span", { class: "ip" }, sw.host), el("span", { class: "model" }, d ? d.model || "" : ""));
  if (sw.rack) $("#crumb").append(rackMark(sw));
  if (sw.vrrp) $("#crumb").append(vrrpMark(sw.vrrp));
  if (me.admin && !sw.preview) $("#crumb").append(stpMark(sw));
  $("#fresh").replaceChildren(dot(sw.disabled ? "none" : sw.error ? "bad" : "ok"),
    sw.preview ? (sw.error ? "no answer" : `read ${age(sw.last_ok)}`) : sw.disabled ? "disabled" : sw.error ? (sw.last_ok ? `last poll failed ${age(sw.last_poll || sw.last_ok)} · data from ${age(sw.last_ok)}` : "last poll failed · no data yet") : `updated ${age(sw.last_ok)}`,
    sw.refreshing ? " · updating …" : "");
  if (viewed.id !== sw.id && !sw.preview) openSites.add(sw.site.id);             // the shown switch is visible in the list
  if (!sw.preview && sites.sites?.length) pageDevice = { id: sw.id, host: sw.host, site: sw.site.id };      // not the look from the map
  const side = sidebar(sites, sw.preview ? null : sw.id, {
    toggled: () => side.draw(),
    site: (id) => { openSites.add(id); wantSite = id; sitesInitialised = true; filterText = ""; location.hash = "#/"; },
  });
  $("#switch").replaceChildren(side.node, content);
  const own = sw.preview ? null : sites.sites.find((s) => s.id === sw.site.id), listed = own && [...own.switches, ...(own.routers || [])].find((s) => s.id === sw.id);
  if (listed && (me.admin || !listed.guest) && (canOn(own, "switches") || (me.can_discover && canOn(own, "discover")))) {
    $("#crumb").querySelector(".ip").before(...burger(switchMenu(listed, own, sites.sites, { onPage: true }), sw.name, "btn burger"));
  }
  if (listed && me.can_discover && canOn(own, "discover") && !sw.preview) {
    const mvSites = sites.sites.filter((s) => canOn(s, "discover") && s.id !== sw.site.id);
    if (mvSites.length) {
      const sel = el("select", { class: "move-sel", "aria-label": "Move this switch to another site",
        onchange: async (e) => {
          const tid = e.target.value; if (!tid) return;
          const tname = mvSites.find((s) => s.id === tid)?.name || tid;
          if (!window.confirm(`Move ${sw.name} to ${tname}?`)) { sel.value = ""; return; }
          try { const r = await api(`/api/switches/${encodeURIComponent(sw.id)}/move`, { method: "POST", body: JSON.stringify({ site: "existing", site_id: tid }) }); openSites.add(r.site_id); await render(); }
          catch (err) { window.alert(err.message); sel.value = ""; }
        } },
        el("option", { value: "" }, "Move to …"),
        ...mvSites.map((s) => el("option", { value: s.id }, labelOf(s))));
      $("#crumb").append(sel);
    }
  }
  }
  if (!peek && !sw.preview && otherSites(sw, sw.site.id).length) $("#crumb").append(alsoMark(sw, sw.site.id));
  // the ☰ of the front panel card: the same on the page and in the window over the map
  const panelMenu = () => {
    const all = (peek ? shown : sites.sites) || [];
    const home = sw.preview ? null : all.find((s) => s.id === sw.site.id);
    const entry = home && [...home.switches, ...(home.routers || [])].find((s) => s.id === sw.id);
    if (!entry || !(me.admin || !entry.guest) || !(canOn(home, "switches") || (me.can_discover && canOn(home, "discover")))) return null;
    const menu = switchMenu(entry, home, all, { onPage: !peek });
    if (peek) menu.addEventListener("click", (e) => { if (e.target.closest("button")) $("#peek").close(); });   // what it shows is old then
    return menu;
  };
  const site = peek || sw.preview ? null : sites.sites.find((s) => s.id === sw.site.id);
  const discover = !peek && me.can_discover && canOn(site, "discover") && !sw.disabled;
  if (sw.preview && !peek) {
    content.append(el("p", { class: "alert off" }, "Not added to a site: read on request, nothing is saved or polled.",
      el("button", { class: "btn light refresh", type: "button", onclick: () => readAgain(sw) }, "Read again"),
      el("button", { class: "btn light", type: "button", onclick: () => openAdd(sw.entry, "choose", null, managed(sites.sites)) }, "Add to site …")));
  }
  if (sw.disabled) {
    content.append(el("p", { class: "alert off" }, `Disabled ${age(sw.disabled)}: not polled.`,
      sw.last_ok ? ` The data below is from ${age(sw.last_ok)}.` : "",
      canOn(site, "switches") ? el("button", { class: "btn light", type: "button", onclick: () => setEnabled(sw, true) }, "Enable") : null));
  } else if (sw.error) {
    const quiet = (sw.acked || {}).offline;
    content.append(el("p", { class: "alert" }, `Switch did not answer: ${sw.error}`,
      !peek && !sw.preview && canOn(sites.sites.find((s) => s.id === sw.site.id), "switches")
        ? el("button", { class: "btn light", type: "button", onclick: () => acknowledgeOffline(sw.id, !quiet).then(render) }, quiet ? `✓ Acknowledged by ${quiet.by} · undo` : "Acknowledge until it answers")
        : quiet ? ` ✓ acknowledged by ${quiet.by}` : ""));
  }
  if (!d) { content.append(el("p", {}, "No data from this switch yet.")); return; }
  if (peek && !sw.preview && otherSites(sw, sw.site.id).length) content.append(el("p", {}, alsoMark(sw, sw.site.id)));
  if (d.kind === "router") {
    const at = !peek && !sw.preview && me.admin ? sites.sites.find((s) => s.id === sw.site.id) : null;
    const listed = at && [...at.switches, ...(at.routers || [])].find((s) => s.id === sw.id);
    const tools = !listed ? [] : [
      liveControl(sites, sw, peek) && el("button", { class: "btn light panel-refresh", type: "button", title: "Refresh", onclick: () => readColours(sw) }, "↻ Refresh"),
      liveControl(sites, sw, peek), ...handoutControls({ ...sw, data: asSwitch(d) })].filter(Boolean);
    if (d.hw?.firmware) content.append(el("p", { class: "muted" }, el("b", {}, "Firmware "), d.hw.firmware));
    content.append(routerCard(d, listed ? sw : null, panelMenu(), tools));
    return;
  }
  const mayAck = !peek && !sw.preview && canOn(sites.sites.find((s) => s.id === sw.site.id), "switches");
  if (d.missing) content.append(el("p", { class: "alert" }, `The switch did not deliver: ${d.missing.join(", ")}. A restart of the switch may help.`));
  if (sw.older) content.append(el("p", { class: "older" }, "⚠ Older firmware or boot code than another switch of this series"));
  if (d.health || d.poe_budget || sw.snmp_version || d.hw?.firmware) content.append(healthCard(d.health || { temp: null, fans: [], psus: [], problems: [] }, d.poe_budget, sw.acked || {},
    mayAck ? (problem, ack) => acknowledge(sw.id, problem, ack).then(render) : null, sw.snmp_version, d.hw));

  const names = d.vlans || {}, types = sw.vlan_types || {};
  const detail = el("div", { class: "detail" });
  const rows = new Map();
  let front;
  const poe = me.admin && !peek && !sw.preview && !me.simulated_by && !sw.disabled ? switchActions(sw, () => { viewed.redetail(); patch?.reload(); }) : null;
  const patch = poe ? patchUi(sw, d, async () => {
    const nav = navigation, next = await api(`/api/switches/${encodeURIComponent(sw.id)}`).catch(() => null);
    if (!next || nav !== navigation) return;
    const before = new Map(d.ports.map((p) => [p.port, portState(p)]));
    viewed.changed = (next.data?.ports || []).filter((p) => before.has(p.port) && before.get(p.port) !== portState(p)).map((p) => p.port);
    const y = window.scrollY;
    renderSwitch(sites, { ...next, refreshing: false });
    window.scrollTo(0, y);
  }) : null;
  const hasSfp = !!d && d.ports.some((p) => p.optic || p.media === "fiber" || p.media === "combo");
  if (viewed.id !== sw.id) viewed = newView(sw.id);
  viewed.host = sw.host;
  if (wantPort && wantPort.id === sw.id) { viewed.pinned = viewed.arrow = wantPort.port; wantPort = null; }     // chosen in the search
  const found = viewed.found;         // discovery results by port
  const actions = (...args) => (peek ? "" : neighborActions(...args));     // the window only shows
  const select = (n, click, again) => {
    const p = d.ports.find((q) => q.port === n);
    if (!p || (viewed.pinned !== null && !click && !again)) return;   // hovering must not replace a clicked port
    if (click && patch?.selecting()) patch.toggle(n);
    if (click) { viewed.pinned = n; viewed.redevices?.(); }
    if (viewed.arrow !== null && viewed.arrow !== viewed.pinned) viewed.arrow = null;
    front.select(n);
    front.point(viewed.arrow);
    rows.forEach((tr, port) => tr.classList.toggle("selected", port === n));
    viewed.shown = n;
    paint(p);
  };
  const paint = (p) => {
    if (lockedKind(p)) { detail.replaceChildren(el("h4", {}, `Port ${p.port}`), el("p", { class: "muted" }, LOCKED[p.access])); return; }
    const several = p.neighbors.length > 1, only = several ? null : p.neighbors[0];
    detail.replaceChildren(el("h4", {}, `Port ${p.port}`), neighborBlock(p, several, only),
      el("div", { class: "facts" },
        line("Link", `${speed(p)}${p.media === "fiber" ? " · SFP" : p.media === "combo" ? " · combo port (copper or SFP+)" : ""}`),
        line("Spanning tree", p.oper !== "up" ? "no link" : p.stp === "blocked" ? "blocked (STP)" : p.stp),
        line("Link aggregation", p.lag),
        line("Errors", p.errors ? `${p.errors[0]} in · ${p.errors[1]} out` : "", "Counted by the switch since it started"),
        line("Description", p.alias),
        line("PoE", p.poe_class === undefined ? p.poe : `${p.poe} · class ${p.poe_class} (${POE_CLASS[p.poe_class]})`),
        ...(p.poe_mw ? [line("PoE power", `${(p.poe_mw / 1000).toFixed(1)} W`)] : []), ...(p.poe_fault ? [line("PoE fault", p.poe_fault)] : []), line("ifName", p.name), ...(hasSfp ? opticLines(p.optic) : [])), poe ? poe.line(p) : "", vlanList(p),
      several ? neighborList(p) : (only && actions(sw, p, only, found, discover)) || "");
  };

  const line = (k, v, hover) => el("div", { class: "row", title: hover || v || "" }, el("span", {}, k), el("span", {}, v || "–"));
  // The neighbour of the port: always the same eight lines, so that the panel does not jump from port to port.
  // An LLDP neighbour is first; else the one device the address table has seen there; what is unknown stays blank.
  viewed.shown = null;
  const clientsOn = (p) => seenDevices([p], viewed.devices?.items).filter((c) => c.port === p.port && !c.uplink);
  const neighborBlock = (p, several, only) => {
    const devs = clientsOn(p);
    const same = only && devs.find((c) => neighbourMacs(only).includes(c.mac.toLowerCase()) || (c.lldp && c.lldp === only.sys_name) || (only.address && c.ips.includes(only.address)));
    const one = !only && !several && devs.length === 1 ? devs[0] : null;
    const hand = !only && !several ? p.declared?.[0] : null;      // declared by hand: the port itself says nothing
    const c = hand ? null : same || one;
    let name = "", theirs = "", address = "", desc = "", hover = "";
    if (hand) { name = hand.router; theirs = hand.interface; }
    else if (several) name = `${p.neighbors.length} neighbours, listed below`;
    else if (only) { name = neighbor(only); theirs = p.declared?.find((x) => x.router_id === only.switch_id)?.interface || neighborPort(only) || ""; address = only.address || ""; desc = only.port_desc || ""; hover = neighborRaw(only); }
    else if (devs.length > 1) name = `${devs.length} devices, listed below the ports`;
    else if (one) name = one.dns || one.lldp || one.ips[0] || (one.vendor ? `${one.vendor.split(",")[0].slice(0, 28)} device` : "");
    if (c) address = address || c.ips.join(", ");
    const chassis = only && /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(only.chassis || "") ? only.chassis : "";
    const mac = c ? c.mac.replace(/(..)(?=.)/g, "$1:") : chassis;
    const maker = (c && c.vendor) || (only && only.vendor) || "";
    const vlans = new Set([...p.untagged, ...p.tagged]).size;
    const trunk = p.neighbors.some((x) => x.switch_id) || p.tagged.length > 1 ? `Trunk · ${vlans} VLAN${vlans === 1 ? "" : "s"}` : "";
    const cell = (k, v, title) => el("div", { class: "row", title: title || v || "" }, el("span", {}, k), el("span", {}, v || ""));
    const who = el("div", { class: "row", title: hover || name }, el("span", {}, "Neighbour"), el("span", {}, apMark(p), hand ? switchLink(hand.router_id, name) : name || ""));
    return el("div", { class: "nbr fixed" }, who, cell("Its port", theirs, hover), cell("Address", address),
      cell("MAC address", mac), el("div", { class: "row" }, el("span", {}, "Vendor"), el("span", {}, maker ? vendorLink(maker, "All devices of this vendor", { switch: sw.id, port: p.port, mac }) : "")),
      cell("DNS name", (c && c.dns) || (only && only.dns) || ""), cell("Its description", desc), cell("Connection", hand ? "declared standby link" : trunk, hand ? DECLARED_NOTE : trunk));
  };
  // the devices of the address table arrive after the panel: draw the shown port again, without making it the chosen one
  viewed.redetail = () => { if (viewed.shown !== null && d.ports.some((q) => q.port === viewed.shown)) select(viewed.shown, false, true); };
  const neighborLines = (n) => [line("Neighbor", n ? neighbor(n) : "", n ? neighborRaw(n) : ""),
    line("Neighbor address", n ? n.address : ""), line("Neighbor port", n ? neighborPort(n) : "", n ? neighborRaw(n) : ""),
    ...(n && n.entries ? [line("LLDP entries", `${n.entries} (one device)`)] : [])];
  // several devices on one port, a few at a time
  const NEIGHBORS_SHOWN = 4;
  const neighborList = (p) => {
    if (viewed.npage.port !== p.port) viewed.npage = { port: p.port, n: 0 };
    const pages = Math.ceil(p.neighbors.length / NEIGHBORS_SHOWN);
    const at = Math.min(viewed.npage.n, pages - 1), from = at * NEIGHBORS_SHOWN, part = p.neighbors.slice(from, from + NEIGHBORS_SHOWN);
    const arrow = (label, text, to, off) => {
      const b = el("button", { type: "button", class: "pg", "aria-label": label, onclick: () => { viewed.npage = { port: p.port, n: to }; select(p.port, true); } }, text);
      b.disabled = off;
      return b;
    };
    return el("div", { class: "neighbors" },
      el("div", { class: "pager" }, el("b", {}, `Neighbours (${p.neighbors.length})`), el("span", { class: "spacer" }),
        arrow("Previous neighbours", "<", at - 1, at === 0), el("span", { class: "range" }, `${from + 1}–${from + part.length}`),
        arrow("Next neighbours", ">", at + 1, at >= pages - 1)),
      ...part.map((n) => el("div", { class: "nbr" }, ...neighborLines(n), actions(sw, p, n, found, discover))));
  };
  // all VLANs of a port, by ID, paged; using the controls also keeps this port selected
  const vlanList = (p) => {
    const all = [...p.untagged.map((v) => [v, "untagged"]), ...p.tagged.map((v) => [v, "tagged"])].sort((a, b) => a[0] - b[0]);
    if (!all.length) return el("div", { class: "vlans" }, el("div", { class: "row" }, el("span", {}, "VLANs"), el("span", {}, p.pvid ? `PVID ${p.pvid}` : "–")));
    if (viewed.page.port !== p.port) viewed.page = { port: p.port, n: 0 };
    const size = vlanPageSize || all.length, pages = Math.ceil(all.length / size);
    const n = Math.min(viewed.page.n, pages - 1), from = n * size, part = all.slice(from, from + size);
    const go = (to) => { viewed.page = { port: p.port, n: to }; select(p.port, true); };
    const arrow = (label, text, to, off) => {
      const b = el("button", { type: "button", class: "pg", "aria-label": label, onclick: () => go(to) }, text);
      b.disabled = off;
      return b;
    };
    const sizes = el("select", { "aria-label": "VLANs per page", onchange: (e) => { vlanPageSize = Number(e.target.value); go(0); } },
      ...[10, 25, 50, 0].map((s) => el("option", { value: String(s) }, s ? String(s) : "All")));
    sizes.value = String(vlanPageSize);
    return el("div", { class: "vlans" },
      el("div", { class: "pager" }, el("b", {}, `VLANs (${all.length})`), el("span", { class: "spacer" }),
        arrow("Previous VLANs", "<", n - 1, n === 0),
        el("span", { class: "range" }, `${from + 1}–${from + part.length}`),
        arrow("Next VLANs", ">", n + 1, n >= pages - 1), sizes),
      el("div", { class: all.length > 10 ? "vlan-box full" : "vlan-box" }, ...part.map(([vid, how]) => {
        const box = el("span", { class: "box" });
        box.style.background = color(vid);
        const name = (names[vid] || "").replace(new RegExp(`^${vid}\\s+`), "");   // the ID has its own column
        return el("div", { class: "vlan", title: [vid, name, types[vid]].filter(Boolean).join(" · ") }, box, el("span", { class: "vid" }, String(vid)),
          el("span", { class: "vname" }, el("span", {}, name || "–"), types[vid] ? el("small", {}, types[vid]) : null),
          el("span", { class: how === "untagged" ? "how u" : "how", title: how }, how === "untagged" ? "U" : "T"));
      })));
  };
  const up = uplinkPorts(d.ports), down = downlinkPorts(d, up);
  front = panel(d.model, d.ports.map((p) => ({ port: p.port, fiber: p.media === "fiber" || p.media === "combo", up: p.oper === "up",
    disabled: p.admin === "down", vid: p.untagged.length ? p.untagged[0] : null, tagged: p.tagged, locked: lockedKind(p),
    blocked: p.oper === "up" && p.stp === "blocked", uplink: up.has(p.port), downlink: down.has(p.port), ap: isAp(p), hint: portHint(p) })), { onSelect: select, poe: d.poe_budget });

  const used = [...new Set(d.ports.flatMap((p) => [...p.untagged, ...p.tagged]))].sort((a, b) => a - b);
  const LEGEND_SHOWN = 12;
  const items = used.map((v) => {
    const u = d.ports.filter((p) => p.untagged.includes(v)).length, t = d.ports.filter((p) => p.tagged.includes(v)).length;
    const box = el("span", { class: "box" }); box.style.background = color(v);
    return el("span", { class: "item" }, box, el("b", {}, vlanName(v, names)),
      el("span", { class: "muted" }, [u ? `${u} untagged` : "", t ? `${t} tagged` : ""].filter(Boolean).join(" · ")));
  });
  // many VLANs: only the first ones until asked for the rest
  const legend = el("div", { class: "legend" });
  const drawLegend = () => {
    const folds = items.length > LEGEND_SHOWN;
    legend.replaceChildren(...(folds && !viewed.legend ? items.slice(0, LEGEND_SHOWN) : items),
      folds ? el("button", { type: "button", class: "btn light", "aria-expanded": String(viewed.legend),
        onclick: () => { viewed.legend = !viewed.legend; drawLegend(); } },
        viewed.legend ? "Show fewer VLANs ▴" : `+${items.length - LEGEND_SHOWN} more VLANs ▾`) : "",
      el("span", { class: "hint" }, "strip = tagged VLANs · T = trunk (more than 5) · hatched = tagged only · faded = no link · ✕ = disabled"));
  };
  drawLegend();

  const [handoutPick, inkPick, handout] = handoutControls(sw);
  const liveChoice = liveControl(sites, sw, peek);
  const menu = panelMenu();
  content.append(el("div", { class: "card frontcard" },
    el("div", { class: "card-head" }, el("h2", {}, "Front panel"), el("span", { class: "muted" }, "port colour = untagged VLAN"),
      el("span", { class: "spacer" }), patch ? patch.tools : null, poe ? poe.tools : null,
      liveChoice ? el("button", { class: "btn light panel-refresh", type: "button", title: "Refresh", onclick: () => readColours(sw) }, "↻ Refresh") : null, liveChoice, handoutPick, inkPick, handout,
      ...(menu ? burger(menu, sw.name) : [])),
    patch ? patch.bar : null,
    el("div", { class: "panel-grid" }, el("div", { class: "panel-wrap" }, front.node), detail), legend));
  patch?.attach(front.node, d.ports);
  // as high as the fullest port needs: no scrolling inside, and nothing below jumps from port to port
  const fit = () => {
    detail.style.height = "auto";
    const most = Math.max(0, ...d.ports.map((p) => { paint(p); return detail.offsetHeight; }));
    detail.style.height = most ? `${Math.min(most, 900)}px` : "";
    detail.replaceChildren();
  };
  fit();

  const firstPort = () => {
    const p = d.ports.find((q) => q.port === viewed.pinned) || d.ports.find((q) => q.oper === "up") || d.ports[0];
    if (p) select(p.port, p.port === viewed.pinned);
  };
  if (peek) { firstPort(); return; }
  const showPort = (n) => {
    viewed.arrow = n;
    select(n, true);
    front.node.scrollIntoView({ block: "center", behavior: "smooth" });
  };
  const devs = devicesCard(sw, showPort, rows);

  const neighborCell = (p) => {
    if (p.neighbors.length > 1) {
      return el("td", { title: p.neighbors.map((n) => neighbor(n)).join(", ") }, apMark(p), `${p.neighbors.length} neighbours`);
    }
    const n = p.neighbors[0], hand = p.declared?.[0];
    if (!n && hand) return el("td", { title: DECLARED_NOTE }, switchLink(hand.router_id, hand.router), el("span", { class: "muted" }, " · ", "declared standby link"));
    if (!n) return el("td", {});
    return el("td", { title: neighborRaw(n) }, apMark(p), n.switch_id ? switchLink(n.switch_id, neighbor(n) || "known switch") : neighbor(n));
  };
  const row = (p) => {
    if (lockedKind(p)) {
      const tr = el("tr", { class: "down", onclick: () => select(p.port, true) }, el("td", { class: "num" }, String(p.port)),
        el("td", { colspan: "7" }, LOCKED[p.access]));
      rows.set(p.port, tr);
      return tr;
    }
    const tr = el("tr", { class: p.oper === "up" ? "" : "down", onclick: () => select(p.port, true) },
      el("td", { class: "num" }, String(p.port)),
      el("td", {}, dot(p.oper === "up" ? "ok" : "none"), ` ${speed(p)}`,
        p.stp === "blocked" && p.oper === "up" ? el("span", { class: "stp", title: BLOCKED_NOTE }, "🚫 blocked (STP)") : null,
        p.lag ? el("span", { class: "lag", title: "Link aggregation" }, p.lag) : null,
        p.access === "uplink" ? el("span", { class: "lag", title: "A link to another switch: to look at, not to change" }, "uplink") : null),
      el("td", { class: "descr", title: p.alias || "" }, p.alias || ""),
      el("td", {}, ...(p.untagged.length ? p.untagged.map((v) => chip(v, names)) : [p.pvid && !p.tagged.length ? `PVID ${p.pvid}` : "–"])),
      el("td", {}, ...p.tagged.slice(0, VLANS_SHOWN).map((v) => chip(v, names, true)),
        p.tagged.length > VLANS_SHOWN ? el("span", { class: "chip rest", title: "Click the row: all VLANs are listed in the port details" },
          `+${p.tagged.length - VLANS_SHOWN}`) : null,
        p.vlans_hidden ? el("span", { class: "chip rest", title: "Other VLANs on this port are not shown to you" }, `+${p.vlans_hidden} hidden`) : null),
      el("td", { class: p.poe === "delivering" ? "poe" : "muted" }, p.poe === "delivering" ? "on" : p.poe === "fault" ? "fault" : ""),
      neighborCell(p), devs.cell(p));
    rows.set(p.port, tr);
    return tr;
  };
  const table = (part) => el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Port", "Link", "Description", "Untagged", "Tagged", "PoE", "Neighbor (LLDP)", "Devices"].map((t) => el("th", {}, t)))),
    el("tbody", {}, ...part.map(row)));
  // two tables side by side only where they fit; otherwise one table, one header
  const half = d.ports.length > 16 && window.matchMedia("(min-width:2200px)").matches ? Math.ceil(d.ports.length / 2) : d.ports.length;
  content.append(switchFolder("ports", "Ports and devices", true, el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, "Ports"), el("span", { class: "muted" },
      `${d.ports.length} ports · ${d.ports.filter((p) => p.oper === "up").length} up · ${d.ports.filter((p) => p.tagged.length).length} with tagged VLANs`),
      el("span", { class: "spacer" }), devs.search,
      discover ? el("button", { class: "btn light", type: "button", onclick: () => { if (!viewed.bulk || viewed.bulk.done) discoverAll(sw); } }, "Discover all neighbours") : null),
    el("div", { id: "bulk" }),
    el("div", { class: half < d.ports.length ? "tables split" : "tables" },
      table(d.ports.slice(0, half)), half < d.ports.length ? table(d.ports.slice(half)) : null),
    devs.node)));
  if (me.events && !sw.preview && !peek) {
    const box = switchFolder("events", "Events of this switch", false);        // shown when there is something in the last 24 hours
    box.hidden = true;
    box.append(switchEventsCard(sw, (port, text) => {
      const row = rows.get(port);
      if (row) { row.classList.add("had-event"); row.title = text; }
    }, () => { box.hidden = false; }));
    content.append(box);
  }
  if (sw.changes?.length) content.append(switchFolder("changes", "Changes", false, changesCard(sw.changes)));
  content.append(switchFolder("details", "Switch details", false, detailsCard(sw)));
  if (me.admin && !sw.preview && !me.simulated_by) {
    const admin = switchFolder("admin", "Port restrictions, switch actions and alerts", false, portLimitsCard(sw), importantPortsCard(sw), ...(poe ? [poe.card] : []));
    admin.classList.add("multi");
    content.append(admin);
    api("/api/users").then((u) => admin.append(uplinkAlertsCard(u.users, [{ id: sw.id, name: sw.name, switches: [] }], ["switch", sw.id])))
      .catch(() => {});
  }
  drawBulk();
  firstPort();
  // ports that differ from what was shown a moment ago light up
  for (const port of viewed.changed) { rows.get(port)?.classList.add("flash"); front.flash(port); }
  viewed.changed = [];
}

// --- handout format: the administrators' default, a personal choice in this browser wins ----------
const HANDOUT_FORMATS = { "pdf-a4": "PDF A4", "pdf-a3": "PDF A3", "pdf-letter": "PDF Letter", "pdf-legal": "PDF Legal", png: "PNG picture" };
async function handoutChoice() {
  let own = "";
  try { own = localStorage.getItem("handout") || ""; } catch { /* storage blocked */ }
  let ink = "";
  try { ink = localStorage.getItem("handoutInk") || ""; } catch { /* storage blocked */ }
  const general = await api("/api/options").catch(() => ({}));
  const mono = ink ? ink === "mono" : general.handout_colors === "mono";
  if (HANDOUT_FORMATS[own]) { const [format, paper] = own.split("-"); return { format, paper, mono }; }
  return { format: general.handout_format === "png" ? "png" : "pdf", paper: general.handout_paper || "a4", mono };
}

// --- vendor icons: our own simple drawings by kind of maker, a letter badge for the rest --------
const VENDOR_KINDS = [
  ["network", /netgear|cisco|ubiquiti|juniper|aruba|hewlett|hpe\b|d-link|tp-link|mikrotik|extreme|arista|brocade|zyxel|fortinet|avaya|allied telesis|cambium|ruckus/i],
  ["audio", /shure|audinate|yamaha|sennheiser|biamp|qsc|allen & heath|behringer|midas|focusrite|lawo|clear-com|bose|harman|crown|rane|symetrix|powersoft|l-acoustics|meyer|digico|studer|neutrik|dbx|lab\.gruppen|martin audio|d&b/i],
  ["video", /sony|panasonic|blackmagic|newtek|barco|ross video|grass valley|canon|jvc|epson|aja video|axis comm|hikvision|vivotek|lg elec|samsung|christie|crestron|extron|atlona|datavideo/i],
  ["computer", /apple|intel|dell|lenovo|microsoft|asustek|gigabyte|realtek|liteon|azurewave|hon hai|foxconn|raspberry|vmware|super micro|msi|acer|toshiba/i],
  ["printer", /brother|xerox|lexmark|kyocera|ricoh|konica|canon inc|hp inc/i],
];
const ICONS = {
  network: [["rect", { x: 2, y: 9, width: 20, height: 7, rx: 1.5 }], ["path", { d: "M6 12.5h.01M9.5 12.5h.01M13 12.5h.01" }]],
  audio: [["path", { d: "M4 10v4h4l5 4V6L8 10z" }], ["path", { d: "M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11" }]],
  video: [["rect", { x: 2, y: 6, width: 14, height: 12, rx: 2 }], ["path", { d: "M16 10l6-3v10l-6-3z" }]],
  computer: [["rect", { x: 4, y: 5, width: 16, height: 10, rx: 1.5 }], ["path", { d: "M2 19h20" }]],
  printer: [["rect", { x: 3, y: 9, width: 18, height: 8, rx: 1.5 }], ["path", { d: "M7 9V4h10v5M7 14h10v6H7z" }]],
  ap: [["rect", { x: 7, y: 15, width: 10, height: 3.5, rx: 1.3 }], ["path", { d: "M12 15v-3" }], ["path", { d: "M8.3 8.3a5.2 5.2 0 0 1 7.4 0M5.8 5.8a8.8 8.8 0 0 1 12.4 0" }]],
};
// a link for those who have the vendor lists, else the name
// from = { switch, port, mac } of the device it was clicked on: the list points at it
let cameFrom = null;
const hexOnly = (mac) => String(mac || "").replace(/[^0-9a-f]/gi, "").toLowerCase();
const vendorLink = (name, title, from) => {
  if (!me.features.includes("vendors")) return name;
  const hash = `#/devices/${encodeURIComponent("=" + name)}`;
  return el("a", { class: "nlink", href: hash, title, onclick: () => { cameFrom = from ? { ...from, mac: hexOnly(from.mac), hash } : null; } }, name);
};
function vendorIcon(vendor, isAp) {
  if (!vendor && !isAp) return "";
  const kind = isAp ? "ap" : (VENDOR_KINDS.find(([, re]) => re.test(vendor)) || [])[0];
  const node = svg("svg", { class: "vicon", viewBox: "0 0 24 24", "aria-hidden": "true" });
  if (kind) {
    node.setAttribute("fill", "none"); node.setAttribute("stroke", "currentColor");
    node.setAttribute("stroke-width", "1.8"); node.setAttribute("stroke-linecap", "round"); node.setAttribute("stroke-linejoin", "round");
    for (const [tag, attrs] of ICONS[kind]) svg(tag, attrs, node);
  } else {
    let hue = 0;
    for (const ch of vendor) hue = (hue * 31 + ch.charCodeAt(0)) % 360;
    svg("circle", { cx: 12, cy: 12, r: 11, fill: `hsl(${hue} 45% 42%)` }, node);
    svg("text", { x: 12, y: 16.5, "text-anchor": "middle", "font-size": 13, "font-weight": 700, fill: "#fff" }, node).textContent = (vendor.match(/\p{L}|\p{N}/u) || ["?"])[0].toUpperCase();
  }
  node.setAttribute("title", vendor ? (isAp ? `${vendor} (access point)` : vendor) : "access point");
  return node;
}

// What hangs off this switch: the LLDP neighbours, and the client devices seen in its MAC table
const DEVICES_SHOWN = 25;
// the address table remembers a device for a while: on a port without a link it is not shown, like the neighbour
const seenDevices = (ports, items) => {
  const off = new Set(ports.filter((p) => p.admin === "down" || p.oper === "down").map((p) => p.port));
  return (items || []).filter((c) => !off.has(c.port));
};

const DECLARED_NOTE = "Declared by hand: the router sends nothing on this port while it is on standby";
// the access point symbol for a port whose neighbour says it is one
const isAp = (p) => !!p.ap || p.neighbors.some((n) => n.ap);          // p.ap: a device there was given the type AP
const apMark = (p) => (isAp(p) ? vendorIcon("", true) : "");

// the MACs an LLDP neighbour names itself with, as the address table writes them
const neighbourMacs = (n) => [n.chassis, n.port_id].map((v) => String(v || "").toLowerCase().replace(/[:-]/g, "")).filter((v) => /^[0-9a-f]{12}$/.test(v));

function devicesCard(sw, showPort, portRows) {
  const d = sw.data, body = el("tbody"), count = el("span", { class: "muted" }), more = el("button", { class: "btn light", type: "button" });
  const here = viewed, cells = new Map();
  const rows = () => {
    const list = d.ports.flatMap((p) => p.neighbors.map((n) => ({ port: p.port, name: neighbor(n) || n.address || "unknown", ips: n.address ? [n.address] : [],
      mac: n.vendor === undefined ? "" : n.chassis, vendor: n.vendor || "", dns: "", vlan: null, seen: null, switch_id: n.switch_id, trunk: p.tagged?.length ? p.tagged.length + (p.untagged ? 1 : 0) : 0, lldp: n.sys_name || "", raw: neighborRaw(n), theirs: neighborPort(n) || "", ap: !!n.ap, macs: neighbourMacs(n) })));
    for (const c of seenDevices(d.ports, here.devices?.items)) {
      // the same device as an LLDP neighbour of that port: one line
      const same = list.find((r) => r.port === c.port && !r.seen && (r.macs.includes(c.mac.toLowerCase()) || (c.lldp && r.lldp === c.lldp) || r.ips.some((ip) => c.ips.includes(ip))));
      const extra = { mac: c.mac.replace(/(..)(?=.)/g, "$1:"), vendor: c.vendor, dns: c.dns || "", vlan: c.vlan, seen: c.seen, tags: c.tags };
      if (same) Object.assign(same, extra, { ips: [...new Set([...same.ips, ...c.ips])] });
      else list.push({ port: c.port, name: c.dns || c.lldp || c.ips[0] || (c.vendor ? `${c.vendor.split(",")[0].slice(0, 28)} device` : deviceName(extra.mac)),
        ips: c.ips, uplink: c.uplink, ...extra });
    }
    // what a link to another switch has learned is not connected to this switch: one line per link, opened on request
    const filtering = here.deviceFilter.trim() !== "";
    const out = [], folds = new Map();
    for (const r of list) {
      if (!r.uplink) { out.push(r); continue; }
      let fold = folds.get(r.port);
      if (!fold) {
        const via = list.find((o) => o.port === r.port && o.switch_id);
        out.push(fold = { port: r.port, fold: true, via: via ? via.name : "another switch", items: [], name: "", ips: [], dns: "", mac: "", vendor: "", vlan: null, seen: null, theirs: "" });
        folds.set(r.port, fold);
      }
      fold.items.push(r);
    }
    for (const f of folds.values()) {
      f.name = `${f.items.length} device${f.items.length === 1 ? "" : "s"} behind ${f.via}`;
      f.open = filtering || here.openPorts.has(f.port);
    }
    return out.flatMap((o) => (!o.fold ? [o] : !o.open ? [o] : filtering ? o.items : [o, ...o.items])).sort((a, b) => a.port - b.port || (b.fold ? 1 : 0) - (a.fold ? 1 : 0) || a.name.localeCompare(b.name));
  };
  const draw = () => {
    const all = rows(), words = here.deviceFilter.toLowerCase().split(/\s+/).filter(Boolean);
    const hay = (r) => `port ${r.port} ${r.name} ${r.theirs || ""} ${r.ips.join(" ")} ${r.dns} ${r.mac} ${r.vendor} ${r.vlan ?? ""}`.toLowerCase();
    // searching: every match on the switch; else the devices of the port that was clicked
    const found = words.length ? all.filter((r) => r.fold || words.every((w) => hay(r).includes(w)))
      : here.pinned === null ? [] : all.filter((r) => r.port === here.pinned);
    const byPort = new Map();                 // one pass over the devices, not one per port
    if (words.length) for (const r of all) byPort.set(r.port, `${byPort.get(r.port) || ""} ${hay(r)}`);
    for (const p of sw.data.ports) {          // the ports table follows the search
      const tr = portRows.get(p.port);
      if (!tr) continue;
      const own = !words.length ? "" : `${p.port} ${p.alias || ""} ${p.neighbors.map((n) => `${neighbor(n)} ${n.address || ""} ${n.vendor || ""}`).join(" ")} ${byPort.get(p.port) || ""}`.toLowerCase();
      tr.hidden = words.length > 0 && !words.every((w) => own.includes(w));
    }
    for (const [port, td] of cells) {         // what the address table saw there, except the neighbour that has its own column
      const known = new Set(sw.data.ports.find((p) => p.port === port)?.neighbors.map((n) => neighbor(n)));
      const mine = seenDevices(sw.data.ports, here.devices?.items).filter((c) => c.port === port && !c.uplink && !(c.lldp && known.has(c.lldp)))
        .map((c) => c.dns || c.lldp || c.ips[0] || (c.vendor || "").split(",")[0].slice(0, 28) || c.mac);
      td.textContent = mine.length ? mine[0] + (mine.length > 1 ? ` +${mine.length - 1}` : "") : "";
      td.title = mine.join("\n");
    }
    body.replaceChildren(...(here.allDevices ? found : found.slice(0, DEVICES_SHOWN)).map((r) => r.fold
      ? el("tr", { class: "fold-row" }, el("td", { class: "num" }, String(r.port)),
        el("td", { colspan: "7" }, r.name, " ", el("button", { class: "btn light", type: "button", "aria-expanded": String(r.open),
          onclick: () => { if (!here.openPorts.delete(r.port)) here.openPorts.add(r.port); draw(); } }, r.open ? "Hide" : "Show")), el("td", {}))
      : el("tr", { onclick: (ev) => { if (!ev.target.closest("a")) showPort(r.port); }, title: "Show the port" },
        el("td", { class: "num" }, String(r.port)),
        el("td", { title: r.raw || "" }, r.switch_id ? switchLink(r.switch_id, r.name) : r.name, r.type ? " " : null, typeMark(r.type),
          r.uplink ? el("small", { class: "muted" }, " behind a link to another switch") : null),
        el("td", {}, r.theirs || ""), el("td", {}, r.ips.join(", ")), el("td", {}, r.dns), el("td", { class: "mono" }, r.mac), el("td", {}, vendorIcon(r.vendor, r.ap || r.type === "AP"), tagDots(r), r.vendor ? vendorLink(r.vendor, "All devices of this vendor", { switch: sw.id, port: r.port, mac: r.mac }) : ""),
        el("td", {}, r.vlan !== null ? String(r.vlan) : r.trunk ? `trunk (${r.trunk} VLANs)` : ""), el("td", { class: "muted" }, r.seen ? age(r.seen) : "now"))));
    count.textContent = !here.devices ? "looking …" : words.length ? `${found.filter((r) => !r.fold).length} match`
      : here.pinned === null ? "click a port, or search above" : `port ${here.pinned}: ${found.filter((r) => !r.fold).length} seen`;
    if (here.devices && !here.devices.days) count.textContent += " · client devices are not collected (client_search_days: 0)";
    more.hidden = here.allDevices || found.length <= DEVICES_SHOWN;
    more.textContent = `Show all ${found.length}`;
  };
  more.onclick = () => { here.allDevices = true; draw(); };
  const search = el("input", { class: "search", type: "search", placeholder: "Name, IP, MAC, vendor", value: here.deviceFilter, "aria-label": "Filter the ports and devices",
    oninput: (e) => { here.deviceFilter = e.target.value; draw(); } });
  here.redevices = draw;
  draw();
  if (!sw.preview && here.devices?.at !== sw.last_poll) {
    api(`/api/switches/${encodeURIComponent(sw.id)}/devices`).then((found) => { here.devices = { ...found, at: sw.last_poll }; draw(); here.redetail?.(); })
      .catch((e) => { if (!(e instanceof LoginRequired)) count.textContent = e.message; });
  } else if (sw.preview) { here.devices = { days: 1, items: [] }; draw(); }
  const cell = (p) => { const td = el("td", { class: "descr" }); cells.set(p.port, td); return td; };
  return { search, cell, node: el("div", { class: "devices-block" }, el("div", { class: "card-head" }, el("h2", {}, "Connected devices"), count),
    el("div", { class: "scroll" }, el("table", { class: "ports devices" },
      el("thead", {}, el("tr", {}, ...["Port", "Device", "Its port", "IP address", "DNS name", "MAC address", "Vendor", "VLAN", "Seen"].map((t) => el("th", {}, t)))), body)), more) };
}

// settings that differ from the poll before, newest first
const CHANGES_SHOWN = 8;
function changesCard(list) {
  const body = el("tbody"), more = el("button", { class: "btn light", type: "button" });
  const when = (at) => new Date(at * 1000).toLocaleString("sv-SE").slice(0, 16);
  const draw = () => {
    body.replaceChildren(...(viewed.history ? list : list.slice(0, CHANGES_SHOWN)).map((c) =>
      el("tr", {}, el("td", { class: "muted" }, when(c.at)), el("td", { class: "num" }, c.port === null ? "" : `Port ${c.port}`), el("td", {}, c.what))));
    more.textContent = viewed.history ? "Show fewer ▴" : `+${list.length - CHANGES_SHOWN} more ▾`;
  };
  more.onclick = () => { viewed.history = !viewed.history; draw(); };
  draw();
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Changes"),
    el("span", { class: "muted" }, "VLAN and port settings, noted at each poll")),
    el("table", { class: "ports changes" }, body), list.length > CHANGES_SHOWN ? more : null);
}

// --- live view ------------------------------------------------------------------------
// The server polls a switch at most every few seconds however many watch it.
const LIVE_STOP_MS = 2 * 3600 * 1000;     // nobody touched anything: stop
let liveSeconds = 0, liveRun = 0, touched = Date.now();
for (const type of ["pointerdown", "keydown"]) window.addEventListener(type, () => { touched = Date.now(); }, true);
const portState = (p) => JSON.stringify([p.oper, p.admin, p.speed, p.untagged, p.tagged, p.alias, p.stp, p.lag]);
async function live(sites, sw) {
  const run = ++liveRun, nav = navigation;
  const alive = () => run === liveRun && nav === navigation && liveSeconds > 0 && !$("#app").hidden;
  let shown = sw;
  while (alive()) {
    await new Promise((r) => setTimeout(r, liveSeconds * 1000));
    if (!alive()) return;
    if (Date.now() - touched > LIVE_STOP_MS) { liveSeconds = 0; $("select[aria-label='Live view']").value = "0"; return; }
    // not while hidden, and not under an open menu or a list that is being used
    if (document.hidden || document.querySelector("dialog[open], [popover]:popover-open") || document.activeElement?.matches("select")) continue;
    const next = await api(`/api/switches/${encodeURIComponent(sw.id)}?live=true`).catch(() => null);
    if (!next || !alive()) continue;
    if (next.last_poll === shown.last_poll) continue;
    const before = new Map((shown.data?.ports || []).map((p) => [p.port, portState(p)]));
    viewed.changed = (next.data?.ports || []).filter((p) => before.has(p.port) && before.get(p.port) !== portState(p)).map((p) => p.port);
    shown = next;
    const y = window.scrollY;
    renderSwitch(sites, { ...next, refreshing: false });
    window.scrollTo(0, y);
  }
}

// --- a switch seen from the map: a window over it, the map stays as it is ------------
let peeked = 0, peekColors = null;
async function peek(id, { host = null, port = null } = {}) {
  const box = $("#peek"), body = $("#peek-body"), mine = ++peeked;
  if (!box.open) { peekColors = colors; box.showModal(); }
  $("#peek-title").textContent = "Reading the switch …";
  $("#peek-open").href = host ? `#/look/${encodeURIComponent(host)}` : `#/switch/${encodeURIComponent(id)}`;
  body.replaceChildren();
  const read = async (again) => {
    try {
      const sw = await (host ? api(`/api/discovered/${encodeURIComponent(host)}/look`, { method: "POST" })
        : api(`/api/switches/${encodeURIComponent(id)}`));
      if (mine !== peeked || !box.open) return;
      $("#peek-title").textContent = [sw.name, sw.host, sw.data?.model].filter(Boolean).join(" · ");
      body.replaceChildren(el("p", { class: "muted" }, dot(sw.disabled ? "none" : sw.error ? "bad" : "ok"),
        ` ${sw.disabled ? "disabled" : sw.preview ? "not added" : sw.site.name} · ${sw.last_ok ? `data from ${age(sw.last_ok)}` : "no data yet"}`));
      if (port !== null) wantPort = { id: sw.id, port };
      const all = sw.preview ? null : await api("/api/sites").catch(() => null);
      if (mine !== peeked || !box.open) return;
      renderSwitch({ sites: [] }, sw, body, all?.sites);
      if (sw.refreshing && !again) setTimeout(() => { if (mine === peeked && box.open) read(true); }, 5000);
    } catch (e) {
      if (mine === peeked && !(e instanceof LoginRequired)) body.replaceChildren(el("p", { class: "alert" }, `Could not load: ${e.message}`));
    }
  };
  await read(false);
}
$("#peek").addEventListener("close", () => { peeked++; if (peekColors) colors = peekColors; $("#peek-body").replaceChildren(); });
$("#peek").addEventListener("click", (ev) => {
  const link = ev.target.closest("a");
  if (ev.target === ev.currentTarget || ev.target.id === "peek-close") ev.currentTarget.close();      // outside or ✕
  else if (link?.id === "peek-open") ev.currentTarget.close();
  else if (link?.getAttribute("href")?.startsWith("#/switch/")) {          // a neighbour: same window
    ev.preventDefault();
    peek(decodeURIComponent(link.getAttribute("href").slice("#/switch/".length)));
  }
});

// --- VLAN colour import ------------------------------------------------------------
// The switch export is read HERE, in the browser. It can contain passwords, so it is
// never uploaded: only VLAN IDs, colours and types from the "!vlan:<id>{json}" lines are sent.
function parseExport(text) {
  const out = new Map();
  for (const raw of text.split(/\r?\n/)) {
    const m = /^\s*!?vlan:(\d{1,4})\s*(\{.*\})\s*$/.exec(raw);
    if (!m) continue;
    let o;
    try { o = JSON.parse(m[2]); } catch { continue; }
    const vid = Number(m[1]);
    if (vid < 1 || vid > 4094 || typeof o.color !== "string" || !/^#[0-9a-fA-F]{6}$/.test(o.color)) continue;
    out.set(vid, { color: o.color.toLowerCase(), name: typeof o.profileName === "string" ? o.profileName.slice(0, 64) : "",
      type: typeof o.profileType === "string" ? o.profileType.slice(0, 64) : "" });
  }
  return out;
}

let imported = new Map(), knownTypes = {}, importData = { sites: [] };
const swatch = (c) => { const s = el("span", { class: "box" }); if (c) s.style.background = c; return s; };
const importSite = () => importData.sites.find((s) => s.id === $("#import-scope").value);
const scopeName = () => (importSite() ? `the site ${importSite().name}` : "all sites");

// data: /api/sites. Only administrators may choose "All sites".
function openImport(data) {
  importData = data;
  imported = new Map();
  $("#import-file").value = "";
  $("#import-scope").replaceChildren(...(me.admin ? [el("option", { value: "" }, "All sites")] : []),
    ...data.sites.filter((s) => canOn(s, "colors")).map((s) => el("option", { value: s.id }, `Only ${labelOf(s)}${s.own_colors ? " (has its own)" : ""}`)));
  previewImport();
  $("#import").showModal();
}

// what the chosen scope shows now, next to what the file would set
function previewImport() {
  $("#import-preview").replaceChildren(); $("#import-msg").textContent = ""; $("#import-apply").disabled = true;
  if (!imported.size) return;
  const site = importSite(), source = site && site.own_colors ? site : importData;
  const now = source.vlan_colors || {}, types = source.vlan_types || {};
  let changes = 0;
  const rows = [...imported].sort((a, b) => a[0] - b[0]).map(([vid, v]) => {
    const old = now[vid], changed = old !== v.color || (types[vid] || "") !== v.type;
    changes += changed ? 1 : 0;
    const was = swatch(old);
    return el("tr", {}, el("td", { class: "num" }, String(vid)), el("td", {}, v.name), el("td", {}, v.type),
      el("td", {}, was, old ? ` ${old}` : " automatic"),
      el("td", {}, swatch(v.color), ` ${v.color}`), el("td", {}, changed ? "new" : "same"));
  });
  $("#import-preview").replaceChildren(el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["VLAN", "Name in export", "Type", "Now", "Import", ""].map((t) => el("th", {}, t)))),
    el("tbody", {}, ...rows)));
  const own = importData.sites.filter((s) => s.own_colors).map((s) => s.name);
  $("#import-msg").textContent = `${imported.size} VLANs found, ${changes} change(s) for ${scopeName()}.`
    + (!site && own.length ? ` ${own.join(", ")}: own colours stay on top.` : "");
  $("#import-apply").disabled = !changes;
}
$("#import-scope").addEventListener("change", previewImport);

$("#import-file").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  imported = new Map();
  previewImport();
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) { $("#import-msg").textContent = "File is larger than 5 MB."; return; }
  imported = parseExport(await file.text());
  if (!imported.size) { $("#import-msg").textContent = "No VLAN colour lines found. Is this the text export of the switch?"; return; }
  previewImport();
});

async function sendColors(path, options) {
  try {
    await api(path, options);
    $("#import").close(); await render();
  } catch (e) { $("#import-msg").textContent = e.message; }
}
$("#import-apply").addEventListener("click", () => sendColors("/api/vlan-colors", { method: "POST",
  body: JSON.stringify({ site: $("#import-scope").value,
    colors: Object.fromEntries([...imported].map(([vid, v]) => [vid, v.color])),
    types: Object.fromEntries([...imported].map(([vid, v]) => [vid, v.type])) }) }));
$("#import-reset").addEventListener("click", () => {
  if (window.confirm(`Remove the imported colours of ${scopeName()}, for all users?`)) {
    sendColors(`/api/vlan-colors?site=${encodeURIComponent($("#import-scope").value)}`, { method: "DELETE" });
  }
});
$("#import-cancel").addEventListener("click", () => $("#import").close());

// --- users (admins) and own password ------------------------------------------------
const SOURCE = { local: "created here", htpasswd: "server file (htpasswd)", ldap: "directory (LDAP)", oidc: "single sign-on" };
let userTask = null;

// mode: add | edit | delete | mine
function openUser(mode, user = null, directories = {}, sites = []) {
  userTask = { mode, user };
  $("#user form").reset();
  $("#user-sites").replaceChildren(...sites.map((s) => {
    const check = el("input", { type: "checkbox", value: s.id });
    check.checked = !!user && user.sites.includes(s.id);
    return el("label", { class: "pick-row" }, check, el("span", {}, s.name));
  }));
  $("#user-title").textContent = mode === "add" ? "Add user" : mode === "mine" ? "Change my password"
    : mode === "email" ? "My mail address"
    : mode === "delete" ? `Delete ${user.username}` : mode === "otp-reset" ? `Reset the one-time password of ${user.username}`
    : mode === "otp-exempt" ? (user.otp_exempt ? `Remove OTP exemption from ${user.username}` : `Exempt ${user.username} from one-time passwords`)
    : `Edit ${user.username}`;
  const local = mode === "add" || mode === "mine" || (user && user.source === "local");
  $("#user-name-row").hidden = mode !== "add";
  $("#user-type-row").hidden = mode !== "add" || !(directories.ldap || directories.sso);
  $('#user-type option[value="ldap"]').hidden = !directories.ldap;
  $('#user-type option[value="oidc"]').hidden = !directories.sso;
  const asks = mode === "mine" && !me.sso;          // only your own password change asks for it
  $("#user-own-row").hidden = !asks;
  $("#user-own").required = asks;
  $("#user-own").value = "";
  $("#user-role-row").hidden = ["delete", "mine", "email", "otp-reset", "otp-exempt"].includes(mode);
  $("#user-email").value = (user && user.email) || "";
  $("#user-role").value = user ? user.role : "viewer";
  $("#user-role").disabled = !!(user && user.from_config);
  if (user && user.from_config) $("#user-role").value = "admin";
  $("#user-pass-rows").hidden = mode === "delete" || mode === "email" || mode === "otp-reset" || mode === "otp-exempt" || !local;
  $("#user-pass-label").textContent = mode === "edit" ? `New password, ${me.password_min}+ characters (empty = keep)` : `New password, ${me.password_min}+ characters`;
  $("#user-msg").textContent = "";
  userFields();
  $("#user").showModal();
}
function siteChoice() {          // only viewers are limited to sites
  $("#user-sites-row").hidden = ["delete", "mine", "email", "otp-reset", "otp-exempt"].includes(userTask.mode) || $("#user-role").value !== "viewer";
}
$("#user-role").addEventListener("change", siteChoice);
function userFields() {
  siteChoice();
  const { mode, user } = userTask;
  $("#user-email-row").hidden = !(mode === "email" || (mode === "edit" && user.source === "local")
    || (mode === "add" && $("#user-type").value === "local"));
  const external = userTask.mode === "add" && $("#user-type").value !== "local";
  if (userTask.mode === "add") $("#user-pass-rows").hidden = external;
  $("#user-name").required = userTask.mode === "add";
  $("#user-pass").required = (userTask.mode === "add" && !external) || userTask.mode === "mine";
}
$("#user-type").addEventListener("change", userFields);
$("#user form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const { mode, user } = userTask;
  const password = $("#user-pass-rows").hidden ? "" : $("#user-pass").value;
  if (password !== ($("#user-pass-rows").hidden ? "" : $("#user-pass2").value)) { $("#user-msg").textContent = "The two new passwords differ."; return; }
  const own = $("#user-own").value, role = $("#user-role").value;
  const sites = [...document.querySelectorAll("#user-sites input:checked")].map((i) => i.value);
  const path = user ? `/api/users/${user.source}/${encodeURIComponent(user.username)}` : "/api/users";
  const email = $("#user-email-row").hidden ? null : $("#user-email").value.trim();
  const [url, body] = mode === "add" ? [path, { username: $("#user-name").value.trim(), source: $("#user-type").value, role, password, sites, email: email || "" }]
    : mode === "edit" ? [path, { role, password, sites: role === "viewer" ? sites : null, email }]
      : mode === "email" ? [path, { role: user.role, email }]
      : mode === "delete" ? [`${path}/delete`, {}]
      : mode === "otp-reset" ? [`${path}/otp-reset`, {}]
      : mode === "otp-exempt" ? [`${path}/otp-exempt`, { exempt: !user.otp_exempt }]
        : ["/api/me/password", { password, own_password: own }];
  try {
    await api(url, { method: "POST", body: JSON.stringify(body) });
    $("#user").close(); await render();
  } catch (e) { adminError($("#user-msg"), e); }
});
$("#user-cancel").addEventListener("click", () => $("#user").close());
$("#my-password").addEventListener("click", () => openUser("mine"));

// mail for password resets; administrators only
function mailCard() {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const input = (type, extra = {}) => el("input", { type, maxlength: "500", autocomplete: type === "password" ? "new-password" : "off", ...extra });
  const choice = (options) => el("select", {}, ...options.map(([value, label]) => el("option", { value }, label)));
  const f = {
    method: choice([["off", "Off"], ["smtp", "SMTP server"], ["m365", "Microsoft 365"]]),
    base_url: input("url", { placeholder: location.origin }),
    sender: input("email", { placeholder: "overview@example.org" }),
    smtp_host: input("text", { placeholder: "mail.example.org" }),
    smtp_port: input("number", { min: "1", max: "65535" }),
    smtp_security: choice([["starttls", "STARTTLS"], ["tls", "TLS"]]),
    smtp_user: input("text"), smtp_password: input("password"),
    tenant: input("text"), client_id: input("text"), client_secret: input("password"),
  };
  const label = (text, field) => el("label", {}, text, field);
  const smtp = el("div", { class: "admin-form" }, label("Server", f.smtp_host), label("Port", f.smtp_port),
    label("Encryption", f.smtp_security), label("User (empty = no login)", f.smtp_user), label("Password", f.smtp_password));
  const m365 = el("div", { class: "admin-form" }, label("Directory (tenant) ID", f.tenant),
    label("Application (client) ID", f.client_id), label("Client secret", f.client_secret));
  const common = el("div", { class: "admin-form" }, label("Base URL of this app (or reverse proxy)", f.base_url), label("Sender address", f.sender));
  const toggle = () => {
    smtp.hidden = f.method.value !== "smtp"; m365.hidden = f.method.value !== "m365"; common.hidden = f.method.value === "off";
  };
  f.method.addEventListener("change", toggle);
  const show = (values) => {
    for (const [key, field] of Object.entries(f)) if (key in values) field.value = values[key];
    for (const key of ["smtp_password", "client_secret"]) {
      f[key].value = "";
      f[key].placeholder = values[`has_${key}`] ? "stored (empty = keep)" : "";
    }
    toggle();
  };
  api("/api/mail").then(show).catch((e) => { msg.textContent = e.message; });
  const form = el("form", {}, el("div", { class: "admin-form" }, label("Send mail by", f.method)), common, smtp, m365,
    el("div", { class: "admin-form" },
      el("button", { class: "btn primary", type: "submit" }, "Save mail settings")));
  const send = async (path, body, done) => {
    msg.textContent = "…";
    try {
      const reply = await api(path, { method: "POST", body: JSON.stringify(body) });
      msg.textContent = done;
      return reply;
    } catch (e) { adminError(msg, e); return null; }
  };
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const values = Object.fromEntries(Object.entries(f).map(([key, field]) => [key, field.value]));
    values.smtp_port = Number(values.smtp_port) || 587;
    const saved = await send("/api/mail", values, "Saved.");
    if (saved) { show(saved); markSaved(form); }
  });
  watchEdits(form);
  const to = input("email", { placeholder: "you@example.org" });
  const test = el("div", { class: "admin-form" }, label("Test: send to", to),
    el("button", { class: "btn light", type: "button", onclick: () => send("/api/mail/test", { to: to.value.trim() }, "Test mail sent.") }, "Send test mail"));
  return el("div", { class: "card roles" }, el("div", { class: "card-head" }, el("h2", {}, "Mail"),
    el("span", { class: "muted" }, "Lets users created here reset their password. Save before testing.")), form, test, msg);
}

// device search: gateways whose ARP table gives the IP addresses
function sourcesCard() {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const host = el("input", { type: "text", maxlength: "64", placeholder: "192.0.2.1", autocomplete: "off", required: "" });
  const snmp = el("select", {}, el("option", { value: "@defaults" }, "Default SNMP settings"));
  const list = el("div"), note = el("span", { class: "muted" });
  const show = (data) => {
    note.textContent = data.days ? `Search finds devices by MAC, IP, name or vendor; kept ${data.days} days.${data.vendors ? "" : " Vendor names need the package ieee-data."}`
      : "Switched off (client_search_days: 0).";
    list.replaceChildren(el("table", { class: "ports" }, el("tbody", {}, ...data.sources.map((s) => el("tr", {},
      el("td", { class: "num" }, s.host), el("td", { class: "muted" }, s.error || (s.last ? `${s.entries} addresses, ${age(s.last)}` : "not read yet")),
      el("td", { class: "choices" }, el("button", { class: "btn light", type: "button", onclick: () => send("/api/arp-sources/remove", { host: s.host }) }, "Remove")))))));
  };
  const send = async (path, body) => {
    msg.textContent = "…";
    try { show(await api(path, { method: "POST", body: JSON.stringify(body) })); msg.textContent = ""; if (path === "/api/arp-sources") markSaved(form); }
    catch (e) { msg.textContent = e.message; }
  };
  const form = el("form", { class: "admin-form" }, el("label", {}, "Gateway address", host), el("label", {}, "SNMP settings", snmp),
    el("button", { class: "btn primary", type: "submit" }, "Add address source"));
  watchEdits(form);
  form.addEventListener("submit", async (ev) => { ev.preventDefault(); await send("/api/arp-sources", { host: host.value.trim(), snmp_from: snmp.value }); });
  api("/api/arp-sources").then(show).catch((e) => { msg.textContent = e.message; });
  api("/api/discovered").then((d) => snmp.replaceChildren(...d.snmp_sources.map((s) => el("option", { value: s.id }, s.name)))).catch(() => {});
  return el("div", { class: "card roles" }, el("div", { class: "card-head" }, el("h2", {}, "Device search"), note), list, form, msg);
}

function loginTextCard() {
  const input = (max) => el("input", { maxlength: String(max), autocomplete: "off" });
  const heading = input(64), subtitle = input(160), msg = el("span", { class: "muted", role: "status" });
  const show = (text) => { heading.value = text.heading; subtitle.value = text.subtitle; };
  api("/api/login-page").then(show).catch((e) => { msg.textContent = e.message; });
  const form = el("form", { class: "login-text" }, el("label", {}, "Heading", heading), el("label", {}, "Subtitle", subtitle),
    el("button", { class: "btn primary", type: "submit" }, "Save"), msg);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      show(await api("/api/login-page", { method: "POST", body: JSON.stringify({ heading: heading.value, subtitle: subtitle.value }) }));
      markSaved(form); msg.textContent = "Saved.";
    } catch (e) { msg.textContent = e.message; }
  });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Login page"),
    el("span", { class: "muted" }, "Visible before logging in. Empty = default text.")), watchEdits(form));
}

function optionsCard() {
  const format = el("select", { "aria-label": "Handout format" }, el("option", { value: "pdf" }, "PDF"), el("option", { value: "png" }, "PNG picture"));
  const paper = el("select", { "aria-label": "Paper size of the PDF" }, ...[["a4", "A4"], ["a3", "A3"], ["letter", "Letter"], ["legal", "Legal"]].map(([v, t]) => el("option", { value: v }, t)));
  const ink = el("select", { "aria-label": "Handout colours" }, el("option", { value: "colour" }, "Colour"), el("option", { value: "mono" }, "Black and white"));
  const dns = el("select", { "aria-label": "DNS names of client devices" }, el("option", { value: "on" }, "Look up and show"), el("option", { value: "off" }, "Off"));
  const debug = el("select", { "aria-label": "Debug console when patching" }, el("option", { value: "on" }, "Show"), el("option", { value: "off" }, "Hide"));
  const msg = el("span", { class: "muted", role: "status" });
  const show = (o) => { format.value = o.handout_format; paper.value = o.handout_paper; ink.value = o.handout_colors; dns.value = o.client_dns; debug.value = o.patch_console; };
  api("/api/options").then(show).catch((e) => { msg.textContent = e.message; });
  const form = el("form", { class: "login-text" }, el("label", {}, "Handout format", format), el("label", {}, "Paper size (PDF)", paper),
    el("label", {}, "Handout colours", ink), el("label", {}, "DNS names of client devices", dns), el("label", {}, "Debug console when patching", debug),
    el("button", { class: "btn primary", type: "submit" }, "Save"), msg);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      show(await api("/api/options", { method: "POST", body: JSON.stringify({ handout_format: format.value, handout_paper: paper.value, handout_colors: ink.value, client_dns: dns.value, patch_console: debug.value }) }));
      markSaved(form); msg.textContent = "Saved.";
    } catch (e) { msg.textContent = e.message; }
  });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "General options"),
    el("span", { class: "muted" }, "Defaults for everybody. Everyone can choose differently next to the Handout button.")), watchEdits(form));
}

// a SSO admin without a recent sign-in gets a link to confirm
function adminError(out, e) {
  out.textContent = e.message;
  if (me.sso && /sign in again/.test(e.message)) out.append(" ", el("a", { class: "nlink", href: "/api/sso/login?confirm=1" }, "Sign in again"));
}

const RIGHT = { switches: "disable and enable switches", discover: "discover, add and move switches", colors: "set VLAN colours of the site" };

// roles = /api/roles, users = /api/users
// Colour tags: names with a colour on sites and switches; users with a tag see what carries it, to look only.
function tagsCard(users) {
  const body = el("div", {}), msg = el("p", { class: "muted", role: "status" });
  let model = null;                                  // tags: [{ name, color, items: Set("kind|id"), users: Set("source|name") }]
  const load = (d) => {
    model = { sites: d.sites, sources: d.group_sources || [], groupKeys: [...new Set(d.groups.map((g) => `${g.source}|${g.group}`))],
      tags: d.tags.map((t) => ({ name: t.name, color: t.color, items: new Set(d.items.filter((i) => i.tag === t.name).map((i) => `${i.kind}|${i.item}`)),
        users: new Set(d.users.filter((u) => u.tag === t.name).map((u) => `${u.source}|${u.username}`)),
        groups: new Set(d.groups.filter((g) => g.tag === t.name).map((g) => `${g.source}|${g.group}`)),
        makers: d.makers.filter((m) => m.tag === t.name).map((m) => m.pattern).join(", ") })) };
    draw();
  };
  const tick = (tag, set, key, label) => {
    const box = el("input", { type: "checkbox", "aria-label": label, onchange: () => { if (box.checked) tag[set].add(key); else tag[set].delete(key); if (set !== "items") draw(); } });
    box.checked = tag[set].has(key);
    return el("td", { class: "tagcell" }, box);
  };
  // ticks every tag of the row at once; tags made later are not included
  const allTags = (set, key, who) => {
    const box = el("input", { type: "checkbox", "aria-label": `All tags for ${who}`, onchange: () => {
      for (const t of model.tags) { if (box.checked) t[set].add(key); else t[set].delete(key); }
      draw();
    } });
    box.checked = model.tags.every((t) => t[set].has(key));
    box.indeterminate = !box.checked && model.tags.some((t) => t[set].has(key));
    return el("td", { class: "tagcell" }, box);
  };
  const matrix = (heading, rows, all = false) => el("div", { class: "scroll" }, el("table", { class: "ports tagmatrix" },
    el("thead", {}, el("tr", {}, el("th", {}, heading), all ? el("th", {}, "All tags") : null, ...model.tags.map((t) => { const th = el("th", {}, tagDots({ tags: [t] }), ` ${t.name}`); return th; }))),
    el("tbody", {}, ...rows)));
  const draw = () => {
    const list = model.tags.map((t) => {
      const color = el("input", { type: "color", value: t.color, "aria-label": `Colour of ${t.name}`, onchange: () => { t.color = color.value; draw(); } });
      const name = el("input", { maxlength: "24", value: t.name, "aria-label": "Tag name", onchange: () => { t.name = name.value.trim(); draw(); } });
      const maker = el("input", { maxlength: "320", value: t.makers || "", placeholder: "Vendor pattern, e.g. acme, axis*, -axis bar", "aria-label": `Vendors that carry ${t.name}`,
        title: "Devices whose vendor matches get this tag (colour only). Terms with , or |; * and ? are wildcards; a leading - leaves out.",
        onchange: () => { t.makers = maker.value.trim(); } });
      return el("div", { class: "tagrow" }, color, name, maker, el("button", { class: "btn light", type: "button", onclick: () => { model.tags.splice(model.tags.indexOf(t), 1); markUnsaved(body); draw(); } }, "Remove"));
    });
    const add = el("button", { class: "btn light", type: "button", onclick: () => {
      const used = new Set(model.tags.map((t) => t.name.toLowerCase()));
      let n = 1; while (used.has(`tag ${n}`)) n++;
      model.tags.push({ name: `Tag ${n}`, color: ["#e5484d", "#f5a524", "#30a46c", "#3e63dd", "#8e4ec6", "#12a594"][model.tags.length % 6], items: new Set(), users: new Set(), groups: new Set(), makers: "" });
      markUnsaved(body); draw();
    } }, "Add tag");
    const siteRows = model.sites.flatMap((s) => [
      el("tr", { class: "tagsite" }, el("td", {}, s.name), ...model.tags.map((t) => tick(t, "items", `site|${s.id}`, `${t.name} on site ${s.name}`))),
      ...s.switches.map((w) => el("tr", {}, el("td", { class: "tagswitch" }, w.name), ...model.tags.map((t) => tick(t, "items", `switch|${w.id}`, `${t.name} on switch ${w.name}`))))]);
    const userRows = users.users.filter((u) => u.role !== "admin").map((u) =>
      el("tr", {}, el("td", {}, `${u.username} `, el("small", { class: "muted" }, u.source)),
        allTags("users", `${u.source}|${u.username}`, u.username), ...model.tags.map((t) => tick(t, "users", `${u.source}|${u.username}`, `${t.name} for ${u.username}`))));
    const groupRows = model.groupKeys.map((k) => el("tr", {}, el("td", {}, `${k.split("|").slice(1).join("|")} `, el("small", { class: "muted" }, SOURCE[k.split("|")[0]] || k.split("|")[0])),
      allTags("groups", k, `group ${k}`), ...model.tags.map((t) => tick(t, "groups", k, `${t.name} for group ${k}`))));
    const gSource = el("select", { "aria-label": "Directory" }, ...model.sources.map((x) => el("option", { value: x }, SOURCE[x] || x)));
    const gName = el("input", { maxlength: "512", placeholder: "Group name or DN", "aria-label": "Group name or DN", autocomplete: "off" });
    const gAdd = el("button", { class: "btn light", type: "button", onclick: () => {
      const n = gName.value.trim().toLowerCase();
      if (n && !model.groupKeys.includes(`${gSource.value}|${n}`)) { model.groupKeys.push(`${gSource.value}|${n}`); markUnsaved(body); }
      draw();
    } }, "Add group");
    const groupForm = model.sources.length ? el("div", { class: "tagrow" }, gSource, gName, gAdd) : null;
    body.replaceChildren(...[...list, add,
      model.tags.length ? el("h4", {}, "On sites and switches (a tag on a site covers its switches and subsites)") : null,
      model.tags.length ? matrix("Site / switch", siteRows) : null,
      model.tags.length && userRows.length ? el("h4", {}, "Who sees what carries a tag (in addition to their sites; looking only)") : null,
      model.tags.length && userRows.length ? matrix("User", userRows, true) : null,
      model.tags.length && groupForm ? el("h4", {}, "Members of a directory group (LDAP or SSO) see what carries a tag, in addition to their sites") : null,
      model.tags.length && groupRows.length ? matrix("Group", groupRows, true) : null,
      model.tags.length ? groupForm : null].filter(Boolean));      // replaceChildren would print "null"
  };
  const save = el("button", { class: "btn primary", type: "button", onclick: async () => {
    try {
      const flat = (tag, set, make) => [...tag[set]].map((k) => make(tag.name, k.split("|")));
      load(await api("/api/tags", { method: "POST", body: JSON.stringify({
        tags: model.tags.map((t) => ({ name: t.name, color: t.color })),
        items: model.tags.flatMap((t) => flat(t, "items", (tag, [kind, ...id]) => ({ tag, kind, item: id.join("|") }))),
        users: model.tags.flatMap((t) => flat(t, "users", (tag, [source, ...name]) => ({ tag, source, username: name.join("|") }))),
        groups: model.tags.flatMap((t) => flat(t, "groups", (tag, [source, ...name]) => ({ tag, source, group: name.join("|") }))),
        makers: model.tags.filter((t) => (t.makers || "").trim()).map((t) => ({ tag: t.name, pattern: t.makers.trim() })) }) }));
      markSaved(body); msg.textContent = "Saved.";
    } catch (e) { adminError(msg, e); }
  } }, "Save tags");
  watchEdits(body);
  api("/api/tags").then(load).catch((e) => { msg.textContent = e.message; });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Colour tags"),
    el("span", { class: "muted" }, "Coloured dots for sites and switches; a user or directory group with a tag sees what carries it.")),
    el("div", { class: "tags-form" }, body, save, msg));
}

// VLAN groups: named sets used as shortcuts in per-user VLAN limits
// Parse "1, 10-20, 100" → sorted unique valid VLAN ID array
function parseVlanIds(s) {
  const ids = new Set();
  for (const part of s.split(/[\s,]+/).filter(Boolean)) {
    const range = /^(\d{1,4})-(\d{1,4})$/.exec(part);
    if (range) {
      const lo = Number(range[1]), hi = Number(range[2]);
      if (lo >= 1 && hi <= 4094 && lo <= hi) for (let i = lo; i <= hi; i++) ids.add(i);
    } else {
      const n = Number(part);
      if (Number.isInteger(n) && n >= 1 && n <= 4094) ids.add(n);
    }
  }
  return [...ids].sort((a, b) => a - b);
}

function vlanGroupsCard(vg) {
  const { groups } = vg;
  const msg = el("p", { class: "muted", role: "status" });
  const tbody = el("tbody");
  const draw = (list) => tbody.replaceChildren(...list.map((g) => {
    const nameIn = el("input", { type: "text", maxlength: "100", value: g.name, class: "vlan-limit" });
    const idsIn  = el("input", { type: "text", maxlength: "400", value: g.vlan_ids.join(", "), class: "vlan-limit", placeholder: "e.g. 1, 10-20, 100", title: "Single IDs or ranges, separated by commas: 1, 10-20, 100" });
    const descIn = el("input", { type: "text", maxlength: "400", value: g.description, class: "vlan-limit", placeholder: "description" });
    const save = el("button", { type: "button", class: "btn light", onclick: async () => {
      try {
        const ids = parseVlanIds(idsIn.value);
        await api(`/api/vlan-groups/${g.id}`, { method: "PUT", body: JSON.stringify({ name: nameIn.value.trim(), vlan_ids: ids, description: descIn.value.trim() }) });
        markSaved(row); msg.textContent = "Saved.";
        if (!hasUnsaved(tbody)) reload();           // a redraw would drop what is typed in other rows
      } catch (e) { adminError(msg, e); }
    } }, "Save");
    const del = el("button", { type: "button", class: "btn light", onclick: async () => {
      if (!window.confirm(`Delete group “${g.name}”?`)) return;
      try { await api(`/api/vlan-groups/${g.id}`, { method: "DELETE" }); reload(); }
      catch (e) { adminError(msg, e); }
    } }, "Delete");
    const row = watchEdits(el("tr", {}, el("td", {}, nameIn), el("td", {}, idsIn), el("td", {}, descIn), el("td", { style: "white-space:nowrap" }, save, " ", del)));
    return row;
  }));
  // add-new row
  const newName = el("input", { type: "text", maxlength: "100", class: "vlan-limit", placeholder: "Group name" });
  const newIds  = el("input", { type: "text", maxlength: "400", class: "vlan-limit", placeholder: "e.g. 1, 10-20, 100", title: "Single IDs or ranges, separated by commas: 1, 10-20, 100" });
  const newDesc = el("input", { type: "text", maxlength: "400", class: "vlan-limit", placeholder: "description" });
  const add = el("button", { type: "button", class: "btn primary", onclick: async () => {
    const name = newName.value.trim(); if (!name) return;
    const ids = parseVlanIds(newIds.value);
    try {
      await api("/api/vlan-groups", { method: "POST", body: JSON.stringify({ name, vlan_ids: ids, description: newDesc.value.trim() }) });
      newName.value = ""; newIds.value = ""; newDesc.value = ""; msg.textContent = ""; markSaved(newRow);
      if (!hasUnsaved(tbody)) reload();
    } catch (e) { adminError(msg, e); }
  } }, "Add group");
  const reload = () => api("/api/vlan-groups").then((d) => { vg.groups = d.groups; vg.vlan_names = d.vlan_names; draw(d.groups); }).catch((e) => { msg.textContent = e.message; });
  draw(groups);
  const newRow = watchEdits(el("tr", {}, el("td", {}, newName), el("td", {}, newIds), el("td", {}, newDesc), el("td", {}, add)));
  return el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, "VLAN groups"), el("span", { class: "muted" }, "Named sets of VLANs — use a group name in the VLAN limits on the Users page instead of typing individual IDs.")),
    el("div", { class: "tags-form" },
      el("div", { class: "scroll" }, el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, el("th", {}, "Name"), el("th", {}, "VLANs", el("br"), el("small", { class: "muted", style: "font-weight:normal" }, "single or range: 1, 10-20")), el("th", {}, "Description"), el("th", {}))),
        tbody,
        el("tfoot", {}, newRow))),
      msg));
}

// Viewers who may see only some VLANs: "1, 10-20, 100-120". Empty = all. Enforced by the server.
function vlanLimitsCard(users, vg = { groups: [], vlan_names: {} }) {
  const msg = el("p", { class: "muted", role: "status" }), table = el("tbody");
  const inputs = new Map();

  function makePicker(target) {
    const wrap = el("div", { class: "vlan-picker-wrap" });
    const inp  = el("input", { type: "text", class: "vlan-picker", placeholder: "Add group or VLAN…", autocomplete: "off", spellcheck: "false" });
    const list = el("ul", { class: "vlan-picker-list" });
    const append = (spec) => {
      const cur = target.value.trim();
      target.value = cur ? cur + ", " + spec : spec;
      inp.value = ""; list.hidden = true;
      markUnsaved(table);
    };
    inp.addEventListener("input", () => {
      const q = inp.value.trim().toLowerCase(); if (!q) { list.hidden = true; return; }
      const hits = [];
      for (const g of (vg.groups || [])) {
        if (g.name.toLowerCase().includes(q) || (g.description || "").toLowerCase().includes(q))
          hits.push({ label: g.name, sub: g.vlan_ids.slice(0, 6).join(", ") + (g.vlan_ids.length > 6 ? "…" : ""), spec: g.name });
      }
      for (const [vid, name] of Object.entries(vg.vlan_names || {})) {
        if (vid.includes(q) || name.toLowerCase().includes(q))
          hits.push({ label: `VLAN ${vid}${name ? " – " + name : ""}`, sub: "", spec: vid });
      }
      if (!hits.length) { list.hidden = true; return; }
      list.replaceChildren(...hits.slice(0, 10).map((h) => {
        const li = el("li", {}, el("b", {}, h.label), h.sub ? el("small", {}, " → " + h.sub) : null);
        li.addEventListener("mousedown", (e) => { e.preventDefault(); append(h.spec); });
        return li;
      }));
      list.hidden = false;
    });
    inp.addEventListener("blur", () => setTimeout(() => { list.hidden = true; }, 150));
    wrap.append(inp, list);
    return wrap;
  }

  const load = (d) => {
    const given = new Map(d.users.map((u) => [`${u.source}|${u.username}`, u.spec]));
    inputs.clear();
    table.replaceChildren(...users.users.filter((u) => u.role !== "admin" && !u.from_config).map((u) => {
      const key = `${u.source}|${u.username}`;
      const input = el("input", { type: "text", maxlength: "400", value: given.get(key) || "", placeholder: "all VLANs", class: "vlan-limit", "aria-label": `VLANs of ${u.username}` });
      inputs.set(key, input);
      return el("tr", {}, el("td", {}, `${u.username} `, el("small", { class: "muted" }, u.source)), el("td", {}, input, makePicker(input)));
    }));
  };
  const save = el("button", { class: "btn primary", type: "button", onclick: async () => {
    try {
      load(await api("/api/vlan-limits", { method: "POST", body: JSON.stringify({
        users: [...inputs].filter(([, i]) => i.value.trim()).map(([k, i]) => { const [source, ...name] = k.split("|"); return { source, username: name.join("|"), spec: i.value }; }) }) }));
      markSaved(table); msg.textContent = "Saved.";
    } catch (e) { adminError(msg, e); }
  } }, "Save VLAN lists");
  watchEdits(table);
  api("/api/vlan-limits").then(load).catch((e) => { msg.textContent = e.message; });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "VLANs per user"),
    el("span", { class: "muted" }, "Limit a viewer to specific VLANs. Type IDs (1, 10-20), ranges, or group names; or use the picker. Group names stay live — adding a VLAN to the group extends the limit automatically. Empty: all. Administrators always see all.")),
    el("div", { class: "tags-form" }, el("div", { class: "scroll" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, el("th", {}, "User"), el("th", {}, "May see these VLANs"))), table)),
      save, msg));
}

function rolesCard(roles, users) {
  const msg = el("p", { class: "muted", role: "status" });
  const send = async (path, body, from) => {
    try {
      await api(path, { method: "POST", body: JSON.stringify(body) });
      if (from) markSaved(from);
      await render();
    } catch (e) { adminError(msg, e); }
  };
  const act = (label, onclick) => el("button", { class: "btn light", type: "button", onclick }, label);
  const check = (value, label) => {
    const box = el("input", { type: "checkbox", value });
    return el("label", { class: "check" }, box, ` ${label}`);
  };
  const ticked = (form) => [...form.querySelectorAll("input:checked")].map((i) => i.value);
  const table = (head, rows) => el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...head.map((t) => el("th", {}, t)))), el("tbody", {}, ...rows));

  const name = el("input", { maxlength: "64", required: "", autocomplete: "off" });
  const rights = el("div", { class: "checks" }, ...roles.rights.map((r) => check(r, RIGHT[r])));
  const roleForm = el("form", { class: "admin-form" }, el("label", {}, "Role name", name), rights,
    el("button", { class: "btn primary", type: "submit" }, "Save role"));
  roleForm.addEventListener("submit", (ev) => { ev.preventDefault(); send("/api/roles", { name: name.value, rights: ticked(rights) }, roleForm); });
  watchEdits(roleForm);

  const kinds = [...Object.keys(SOURCE).filter((s) => users.users.some((u) => u.source === s)).map((s) => [`user ${s}`, `User, ${SOURCE[s]}`]),
    ...roles.group_sources.map((s) => [`group ${s}`, `Group, ${SOURCE[s]}`])];
  const kind = el("select", {}, ...kinds.map(([value, label]) => el("option", { value }, label)));
  const names = el("datalist", { id: "grant-names" });
  const who = el("input", { maxlength: "512", required: "", autocomplete: "off", list: "grant-names" });
  const suggest = () => {
    const [what, source] = kind.value.split(" ");
    names.replaceChildren(...(what === "user" ? users.users.filter((u) => u.source === source) : []).map((u) => el("option", { value: u.username })));
    who.placeholder = what === "user" ? "user name" : source === "ldap" ? "CN=…,DC=… of the group" : "group ID or role as in the token";
  };
  kind.addEventListener("change", suggest);
  suggest();
  const role = el("select", {}, ...roles.roles.map((r) => el("option", { value: r.name }, r.name)));
  const sites = el("div", { class: "checks" }, ...roles.sites.map((s) => check(s.id, s.name)));
  const grantForm = el("form", { class: "admin-form" }, el("label", {}, "Who", kind), el("label", {}, "Name", who, names),
    el("label", {}, "Role", role), sites, el("button", { class: "btn primary", type: "submit" }, "Assign"));
  grantForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const [what, source] = kind.value.split(" "), chosen = ticked(sites);
    if (!chosen.length) { msg.textContent = "Tick at least one site."; return; }
    send("/api/grants", { kind: what, source, name: who.value, role: role.value, sites: chosen }, grantForm);
  });
  watchEdits(grantForm);

  const siteName = (id) => roles.sites.find((s) => s.id === id)?.name || id;
  return el("div", { class: "card roles" },
    el("div", { class: "card-head" }, el("h2", {}, "Roles"),
      el("span", { class: "muted" }, "Everybody else only looks. A role also lets its holder see the site.")),
    msg,
    table(["Role", "May", ""], roles.roles.map((r) => el("tr", {}, el("td", { class: "num" }, r.name),
      el("td", {}, r.rights.map((x) => RIGHT[x]).join(", ") || "look only"),
      el("td", { class: "choices" }, act("Delete", () => {
        if (window.confirm(`Delete the role ${r.name} and all its assignments?`)) send("/api/roles/delete", { name: r.name });
      }))))),
    roleForm,
    table(["Who", "Role", "Sites", ""], roles.grants.map((g) => el("tr", {},
      el("td", {}, el("b", {}, g.name), el("span", { class: "muted" }, ` · ${g.kind}, ${SOURCE[g.source]}`)),
      el("td", {}, g.role), el("td", {}, g.sites.map(siteName).join(", ")),
      el("td", { class: "choices" }, act("Remove", () => send("/api/grants", { kind: g.kind, source: g.source, name: g.name, role: g.role, sites: [] })))))),
    roles.roles.length ? grantForm : el("p", { class: "trace-note" }, "Create a role first, then assign it."));
}

// look only, as another user; the bar at the bottom says so until it is stopped
async function simulate(u) {
  try { await api("/api/simulate", { method: "POST", body: JSON.stringify({ source: u.source, username: u.username }) }); }
  catch (e) { window.alert(e.message); return; }
  location.hash = "#/";
  location.reload();
}
function simulationBar() {
  $("#simbar").hidden = !me.simulated_by;
  document.body.classList.toggle("simulating", !!me.simulated_by);
  if (!me.simulated_by) return;
  $("#sim-user").textContent = me.user;
  $("#sim-admin").textContent = me.simulated_by;
}
$("#sim-stop").addEventListener("click", async () => {
  try { await api("/api/simulate", { method: "DELETE" }); } catch (e) { window.alert(e.message); return; }
  location.hash = "#/users";
  location.reload();
});

function userMenu(u, data, features) {
  const menu = el("div", { class: "menu", popover: "auto" });
  const item = (label, action) => menu.append(el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label));
  const limited = u.role !== "admin" && !u.from_config;
  if (!u.me && !(u.from_config && u.source !== "local")) item("Edit", () => openUser("edit", u, {}, data.sites));
  if (u.me && u.source === "local") item("Mail address", () => openUser("email", u));
  if (!u.me && limited && ["local", "htpasswd"].includes(u.source)) item("Simulate", () => simulate(u));
  if (!u.me && u.otp && u.otp !== "off") {
    item("Reset OTP", () => openUser("otp-reset", u));
    if (u.source !== "oidc") item(u.otp_exempt ? "Un-exempt OTP" : "Exempt OTP", () => openUser("otp-exempt", u));
  }
  if (limited && features.names.length) {
    const key = `${u.source}:${u.username}`, mine = features.users[key] || features.users[key.toLowerCase()] || [];
    menu.append(el("hr"), el("h4", {}, "Features"));
    for (const name of features.names) item(`${mine.includes(name) ? "✓ " : ""}${name === "vendors" ? "Vendors" : "Inventory"}`, async () => {
      const next = features.names.filter((n) => (n === name ? !mine.includes(n) : mine.includes(n)));
      try { await api(`/api/security/features/${u.source}/${encodeURIComponent(u.username)}`, { method: "POST", body: JSON.stringify({ features: next }) }); await render(); }
      catch (e) { window.alert(e.message); }
    });
  }
  if (!u.me && u.source !== "htpasswd") { menu.append(el("hr")); item("Delete", () => openUser("delete", u)); }
  return menu.childElementCount ? burger(menu, u.username) : [];
}

function renderUsers(data, roles, vgroups = { groups: [], vlan_names: {} }, features = { names: [], users: {} }, more = null) {
  const may = (u) => {
    if (u.role === "admin" || u.from_config) return "all";
    const names = data.sites.filter((s) => u.sites.includes(s.id)).map((s) => s.name);
    return names.join(", ") || "none ⚠";
  };
  const row = (u) => el("tr", {}, el("td", { class: "num" }, u.username, u.me ? " (you)" : "",
    u.email ? el("div", { class: "muted mail" }, u.email) : null), el("td", {}, SOURCE[u.source]),
    el("td", {}, u.from_config ? "admin (config.yaml)" : u.role), el("td", { class: "wraps" }, may(u)), el("td", {}, u.otp ? u.otp + (u.otp_exempt ? " (exempt)" : "") : u.source === "oidc" ? "provider" : "–"),
    el("td", { class: "choices" }, ...userMenu(u, data, features)));
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Users"),
    el("a", { class: "nlink", href: "#/" }, "← Sites"), el("span", { class: "spacer" }),
    el("button", { class: "btn primary", type: "button", onclick: () => openUser("add", null, data, data.sites) }, "Add user")),
    el("div", { class: "settings" },            // the users and their roles are open; everything else is a folder, closed
      settingsGroup("users", "Users and roles", [
        el("div", { class: "card discovered" }, el("table", { class: "ports" },
          el("thead", {}, el("tr", {}, ...["User", "Type", "Role", "Sites", "One-time password", ""].map((t) => el("th", {}, t)))),
          el("tbody", {}, ...data.users.map(row)))),
        el("p", { class: "muted" }, "Admins see and change everything; viewers can only look, at the sites selected for them. Users from the server file are added and removed on the server. Directory and SSO users can log in without an entry here; they see no site until you select some or assign them a role."),
        rolesCard(roles, data)]),
      settingsGroup("uservlans", "VLANs per user and VLAN groups", [vlanLimitsCard(data, vgroups), vlanGroupsCard(vgroups)]),
      ...(more ? [settingsGroup("signin", "Sign-in", [...serverPart(more.server)("login", "ldap", "sso"), loginTextCard()]),
        settingsGroup("userfeatures", "Features for users", [featuresCard(data.users)]),
        settingsGroup("usernets", "Login networks per user", [ipRulesCard(more.security, data.users)])] : [])));
}

// the lock in the top bar: while it is closed, nobody changes the configuration
function showFreeze() {
  const b = $("#freeze"), f = me.frozen;
  b.hidden = !me.admin && !f;
  b.disabled = !me.admin;
  const lock = svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" });        // drawn: not every system has the emoji
  svg("rect", { x: 3, y: 7, width: 10, height: 7, rx: 1 }, lock);
  svg("path", { d: f ? "M5 7V5a3 3 0 0 1 6 0v2" : "M5 7V5a3 3 0 0 1 5.8-1" }, lock);
  b.replaceChildren(lock);
  b.classList.toggle("armed", !!f);
  b.title = f ? `Configuration frozen by ${f.by}${f.since ? `, ${age(f.since)}` : ""}: nothing can be changed${me.admin ? ". Click to unfreeze." : ""}` : "Freeze the configuration: nothing can be changed until it is unfrozen";
  b.setAttribute("aria-label", b.title);
}
$("#freeze").addEventListener("click", () => {
  const arm = !me.frozen, how = me.freeze_with;
  const secret = el("input", { type: how === "otp" ? "text" : "password", maxlength: "256", autocomplete: how === "otp" ? "one-time-code" : "current-password", inputmode: how === "otp" ? "numeric" : "text" });
  if (how !== "otp") secret.removeAttribute("inputmode");
  const msg = el("p", { class: "muted", role: "status" });
  const dialog = el("dialog", { class: "dialog freeze" });
  const form = el("form", {}, el("h2", {}, arm ? "Freeze the configuration" : "Unfreeze the configuration"),
    el("p", { class: "muted" }, arm ? "Until it is unfrozen nobody can add, move or change anything. Looking and acknowledging keep working." : "Changes are possible again afterwards."),
    how === "sso" ? null : el("label", {}, how === "otp" ? "One-time password" : "Your password", secret), msg,
    el("div", { class: "admin-form" }, el("button", { class: "btn primary", type: "submit" }, arm ? "Freeze" : "Unfreeze"),
      el("button", { class: "btn light", type: "button", onclick: () => dialog.close() }, "Cancel")));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      me.frozen = (await api("/api/freeze", { method: "POST", body: JSON.stringify({ frozen: arm, secret: secret.value }) })).frozen;
      dialog.close(); showFreeze();
    } catch (e) { adminError(msg, e); }
  });
  dialog.append(form);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
});

// the language button: English, German, ... one after the other; remembered here and for the user
function keepLanguage(lang) {
  try { localStorage.setItem("lang", lang); return localStorage.getItem("lang") === lang; } catch { return false; }
}
$("#language").textContent = LANG === "de" ? "Sprache: DE" : "Language: EN";
$("#language").addEventListener("click", async () => {
  const next = LANGUAGES[(LANGUAGES.indexOf(LANG) + 1) % LANGUAGES.length];
  try { await api("/api/me/language", { method: "POST", body: JSON.stringify({ language: next }) }); } catch { return; }
  if (keepLanguage(next)) location.reload();
});

// How big the windows are that people use, and how tall the pages get: for the layout on phones.
const sizesSent = new Set();
let sizeTimer = 0;
function noteSize() {
  clearTimeout(sizeTimer);
  sizeTimer = setTimeout(() => {              // after the page has filled
    if (document.hidden || $("#app").hidden) return;
    const page = /^#\/([a-z]+)/.exec(location.hash)?.[1] || "sites";
    const body = { screen_w: screen.width, screen_h: screen.height, view_w: window.innerWidth, view_h: window.innerHeight, dpr: window.devicePixelRatio || 1,
      standalone: window.matchMedia("(display-mode: standalone)").matches, page, height: document.documentElement.scrollHeight };
    const key = `${page} ${body.view_w}x${body.view_h} ${body.screen_w}`;
    if (sizesSent.has(key)) return;
    sizesSent.add(key);
    api("/api/client-size", { method: "POST", body: JSON.stringify(body) }).catch(() => {});
  }, 4000);
}
window.addEventListener("hashchange", noteSize);
window.addEventListener("resize", noteSize);

function sizesCard() {
  const body = el("div", {}), msg = el("p", { class: "muted trace-note", role: "status" });
  const columns = [["Device", (r) => r.device], ["Browser", (r) => r.standalone ? `${r.browser} (home screen)` : r.browser], ["Screen", (r) => r.screen],
    ["Window", (r) => r.view], ["Pixel ratio", (r) => r.dpr], ["Page", (r) => r.page], ["Tallest page", (r) => r.height],
    ["Screens to scroll", (r) => (r.height / Number(r.view.split("x")[1])).toFixed(1)], ["Seen", (r) => r.count],
    ["Last seen", (r) => new Date(r.last * 1000).toLocaleString("sv-SE").slice(0, 16)]];
  const csv = el("button", { class: "btn light", type: "button", title: "As sorted here, widths and heights in columns of their own" }, "Export CSV");
  api("/api/client-size").then((d) => {
    let sort = "Seen", dir = -1;
    const sorted = () => {
      const get = columns.find(([h]) => h === sort)[1];
      return [...d.rows].sort((a, b) => String(get(a)).localeCompare(String(get(b)), undefined, { numeric: true }) * dir);
    };
    const side = (key, n) => (r) => String(r[key]).split("x")[n] || "";          // numbers a spreadsheet can use
    csv.onclick = () => {
      try {
        downloadCSV({ title: "Screen sizes", file: "screen-sizes", rows: sorted(), columns: [...columns.map(([head, get]) => ({ head, get })),
          { head: "Screen width", get: side("screen", 0) }, { head: "Screen height", get: side("screen", 1) },
          { head: "Window width", get: side("view", 0) }, { head: "Window height", get: side("view", 1) }] });
      } catch (e) { window.alert(e.message); }
    };
    const head = (h) => el("th", { class: "sortable", tabindex: "0", role: "button", title: "Sort by this column",
      onclick: () => { if (sort === h) dir = -dir; else { sort = h; dir = 1; } draw(); },
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.target.click(); } } }, h, sort === h ? (dir > 0 ? " ↑" : " ↓") : "");
    const draw = () => body.replaceChildren(d.rows.length ? el("table", { class: "ports" }, el("thead", {}, el("tr", {}, ...columns.map(([h]) => head(h)))),
      el("tbody", {}, ...sorted().slice(0, 100).map((r) => el("tr", {}, ...columns.map(([, get]) => el("td", {}, String(get(r))))))))
      : el("p", { class: "muted empty" }, "Nothing recorded yet."));
    draw();
  }).catch((e) => { msg.textContent = e.message; });
  return el("div", { class: "card discovered" }, el("div", { class: "card-head" }, el("h2", {}, "Screen sizes"),
    el("span", { class: "muted" }, "The browsers used here and how tall the pages get, without names or addresses."), csv), body, msg);
}

// what is set for the whole installation and is neither about users nor about security
const openGroups = new Set(["switches", "alerts", "traps", "users"]);      // stays as left while the page lives, also when drawn again

function settingsGroup(key, title, cards) {
  const node = el("details", { class: "folder" }, el("summary", {}, el("h2", {}, title)), ...cards);
  node.open = openGroups.has(key);
  node.addEventListener("toggle", () => { if (node.open) openGroups.add(key); else openGroups.delete(key); });
  return node;
}

// the cards that config.yaml does not hold, picked by name
function serverPart(server) {
  const managed = serverSettingsCards(server);          // empty while config.yaml still holds these
  return (...names) => names.map((name) => managed.find((c) => (c.dataset.section || c.id) === name)).filter(Boolean);
}

function renderSettings(users, server, retention, writes) {
  const part = serverPart(server);
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Settings"), el("a", { class: "nlink", href: "#/" }, "← Sites")),
    el("div", { class: "settings" },
      settingsGroup("switches", "Switches", [...part("set-sites", "general", "snmp"), writesCard(writes), ...part("discovery"), sourcesCard()]),
      settingsGroup("looks", "Appearance", [optionsCard(), tagsCard(users)]),
      settingsGroup("data", "Server and data", [...(server.managed && !me.portable ? [backupSettingsCard(server.values)] : []), retentionCard(retention)]),
      settingsGroup("debug", "Debug options", [sizesCard()])));
}

// what is announced, and to whom: the alerts, the messages and the SNMP traps that cause them
function renderAlerting(users, routing, traps, teams, sites) {
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Alerting"), el("a", { class: "nlink", href: "#/" }, "← Sites")),
    el("div", { class: "settings" },
      settingsGroup("alerts", "Alerts and messages", [routingCard(routing), uplinkAlertsCard(users.users, sites.sites),
        teamsCard(users.users, teams.teams), mailCard()]),
      settingsGroup("traps", "SNMP traps", [trapsCard(traps)])));
}

// --- navigation ------------------------------------------------------------------
const siteQuery = (ids) => (ids.length ? ids : [""]).map((id) => `site=${encodeURIComponent(id)}`).join("&");
let navigation = 0, lookAgain = "";
let shownHash = null;
async function render() {
  const reset = /^#\/reset\/([A-Za-z0-9_-]+)$/.exec(location.hash);
  if (reset) {                   // out of the address bar and history at once
    resetToken = reset[1];
    history.replaceState(null, "", "#/");
  }
  if (resetToken) { showLogin(); return; }
  if (location.hash === shownHash && !mayLeave()) return;     // the shown page drawn again would drop what is typed
  shownHash = location.hash;
  const nav = ++navigation;
  const match = /^#\/switch\/(.+)$/.exec(location.hash);
  const look = /^#\/look\/([^/?]+)$/.exec(location.hash);
  const page = match || look;                     // both use the switch page
  let lost = false;
  try { lost = sessionStorage.getItem("lostSession") === "1"; sessionStorage.removeItem("lostSession"); } catch { /* not kept */ }
  if (location.hash === "#/welcome" && (!roomForWelcome() || lost)) history.replaceState(null, "", "#/");
  const welcome = location.hash === "#/welcome";           // the map in a window, after signing in
  const map = welcome ? [location.hash] : /^#\/map(?:\/(.+))?$/.exec(location.hash);
  document.body.classList.toggle("welcome", welcome);
  $("#welcome-shade").hidden = $("#welcome-close").hidden = $("#welcome-keep").hidden = !welcome;
  const vlan = /^#\/vlans(?:\/(\d+))?$/.exec(location.hash);
  const makers = /^#\/devices(?:\/(.*))?$/.exec(location.hash);
  if (!map) { mapWalk = null; mapFrom = null; mapMark = null; mapPick = undefined; $("#peek").close(); }
  try {
    me = await api("/api/me");
    if (nav !== navigation) return;
    watchIdle(me.idle_minutes);
    if (welcome) {             // "Show this map at the next login": per browser and user, on unless switched off
      let off = false;
      try { off = localStorage.getItem("welcomeOff:" + me.user) === "1"; } catch { /* not kept */ }
      if (off) { history.replaceState(null, "", "#/"); await render(); return; }
      const box = $("#welcome-keep input");
      box.checked = true;
      box.onchange = () => { try { if (box.checked) localStorage.removeItem("welcomeOff:" + me.user); else localStorage.setItem("welcomeOff:" + me.user, "1"); } catch { /* not kept */ } };
    }
    if (me.setup_pending && !me.simulated_by && ["", "#/"].includes(location.hash)) {     // the first installation, once
      await api("/api/setup/done", { method: "POST" }).catch(() => {});
      location.hash = "#/setup";
      return;
    }
    document.title = me.title; $("#title").textContent = me.title; $("#title").classList.toggle("product", me.title === "AV Switch Management System"); const version = $("#version");
    queueMicrotask(heartbeat);                     // once the page is shown
    noteSize();
    version.textContent = me.version; version.disabled = !me.admin;
    $("#pulse-button").disabled = false;
    version.title = me.admin ? "Check for updates (asks github.com)" : ""; $("#who").textContent = me.user;
    $("#login-page").hidden = true; $("#app").hidden = false;
    simulationBar();
    $("#sites").hidden = !!page; $("#switch").hidden = !page;
    topNav(); $("#my-password").hidden = !me.can_change_password; $("#message-settings").hidden = !!me.simulated_by || me.portable; otpBanner(); showFreeze();
    if (me.language && me.language !== LANG && keepLanguage(me.language)) { location.reload(); return; }
    if (me.password_expired) {                          // the server answers nothing else until it is changed
      $("#sites").hidden = false; $("#switch").hidden = true;
      $("#crumb").replaceChildren(); $("#fresh").replaceChildren();
      $("#sites").replaceChildren(el("p", { class: "alert" }, "Your password has expired. Change it to go on."),
        el("button", { class: "btn primary", type: "button", onclick: () => openUser("mine") }, "Change my password"));
      openUser("mine");
      return;
    }
    if (map) {
      const chosen = map[1] ? [...new Set(map[1].split(",").map(decodeURIComponent).filter(Boolean))] : [];
      if (chosen.length) mapCentre = null;            // hops are counted across all sites
      const [data, sites, found] = await Promise.all([api(`/api/topology?${siteQuery(chosen)}`),
        api("/api/sites"), me.can_discover ? api("/api/discovered") : null]);
      if (welcome && !data.nodes.some((n) => !n.found && !n.bare)) { closeWelcome(); return; }          // no switch or router added yet: the map would be empty
      if (nav === navigation) {
        $("#crumb").replaceChildren(); $("#fresh").replaceChildren();
        renderMap(data, chosen, { sites: sites.sites, entries: found ? found.entries : [] });
      }
      return;
    }
    if (vlan) {
      const data = await api(vlan[1] ? `/api/vlans/${vlan[1]}` : "/api/vlans");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); (vlan[1] ? renderTrace : renderVlans)(data); }
      return;
    }
    if (makers) {
      let q = "";
      try { q = decodeURIComponent(makers[1] || ""); } catch { /* a broken address: the list of makers */ }
      const near = /^neighbou?r:(.*)$/i.exec(q);                 // "neighbour:name": the devices behind a neighbour
      const asked = near ? near[1].trim() : q;
      const isExact = asked.startsWith("=");                     // "=name": this name, not a pattern
      const [by, word] = [near ? "neighbour" : "maker", isExact ? asked.slice(1) : asked];
      const data = await api(`/api/vendors?by=${by}&q=${encodeURIComponent(word)}${isExact ? "&exact=1" : ""}`);
      const [lists] = await Promise.all([api("/api/lists").catch(() => ({ lists: [] }))]);
      data.saved = lists.lists;
      data.exact = isExact;
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderVendors(data); }
      return;
    }
    if (location.hash === "#/inventory" && me.features.includes("inventory")) {
      const data = await api("/api/inventory");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderInventory(data); }
      return;
    }
    if (/^#\/racks(\/|$)/.test(location.hash) && me.features.includes("inventory")) {
      const data = await api("/api/racks");
      if (nav === navigation) renderRacks(data, decodeURIComponent(location.hash.slice(8)));
      return;
    }
    if (location.hash === "#/clients" && me.features.includes("inventory")) {
      const [data, found] = await Promise.all([api("/api/inventory"), api("/api/inventory/devices")]);
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); $("#sites").replaceChildren(deviceInventory(found.devices, data.hidden?.device || [])); }
      return;
    }
    if (location.hash === "#/journal" && me.admin) {
      const data = await api(journalQuery());
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderJournal(data); }
      return;
    }
    if ((location.hash === "#/status" || location.hash === "#/network") && me.admin) {
      const data = await api("/api/status");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); (location.hash === "#/network" ? renderNetwork : renderStatus)(data); }
      return;
    }
    if (location.hash === "#/stp" && me.admin) {
      const data = await api("/api/stp");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderStpAdvisor(data); }
      return;
    }
    if (location.hash.startsWith("#/stp/") && me.admin) {
      const data = await api("/api/stp/switches");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderStpSwitch(data, decodeURIComponent(location.hash.slice(6))); }
      return;
    }
    if (location.hash === "#/vlan-links" && me.admin) {
      const data = await api("/api/vlan-links");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderVlanLinks(data); }
      return;
    }
    if (location.hash === "#/syslog" && me.admin) {
      const data = await api("/api/sites");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderSyslog(data); }
      return;
    }
    if (location.hash === "#/baseline" && me.admin) { location.replace("#/baseline/switches"); return; }       // the old address
    if (location.hash === "#/baseline/switches" && me.admin) {
      const data = await api("/api/baseline");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderBaseline(data); }
      return;
    }
    if (location.hash === "#/baseline/snmp" && me.admin) {
      const data = await api("/api/snmp-profiles");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderSnmpProfiles(data); }
      return;
    }
    if (location.hash === "#/baseline/stp" && me.admin) {
      const data = await api("/api/stp/profile");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderStpProfile(data); }
      return;
    }
    if (me.portable && SERVER_ONLY.includes(location.hash)) { location.replace("#/"); return; }
    if (location.hash === "#/portable" && me.admin && me.portable) {
      const data = await api("/api/portable");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderPortable(data); }
      return;
    }
    if (location.hash === "#/setup" && me.admin) {
      const [setup, server, routing] = await Promise.all([api("/api/setup"), api("/api/settings"), api("/api/routing")]);
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderSetup(setup, server, routing); }
      return;
    }
    const eventsOf = /^#\/events(?:\/([^/]+))?$/.exec(location.hash);
    if (eventsOf && me.events) {
      const id = eventsOf[1] ? decodeURIComponent(eventsOf[1]) : "";
      const data = await api(id ? `/api/events?switch_id=${encodeURIComponent(id)}` : "/api/events");
      const name = id ? data.events[0]?.switch_name || id : "";
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderEvents(data, name); }
      return;
    }
    if (location.hash === "#/intercom") {
      const loaded = await intercomData();
      if (nav === navigation) {
        $("#crumb").replaceChildren(); $("#fresh").replaceChildren();
        renderIntercom(...loaded);
      }
      return;
    }
    if (location.hash === "#/settings" && me.admin) {
      const [users, server, retention, writes] = await Promise.all([api("/api/users"), api("/api/settings"), api("/api/retention"), api("/api/writes")]);
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderSettings(users, server, retention, writes); }
      return;
    }
    if (location.hash === "#/alerting" && me.admin) {
      const [users, routing, traps, teams, sites] = await Promise.all([api("/api/users"), api("/api/routing"), api("/api/traps"), api("/api/teams"), api("/api/sites")]);
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderAlerting(users, routing, traps, teams, sites); }
      return;
    }
    if (location.hash === "#/users" && me.admin) {
      const [users, roles, vgroups, features, server, security] = await Promise.all([
        api("/api/users"), api("/api/roles"),
        api("/api/vlan-groups").catch(() => ({ groups: [], vlan_names: {} })),
        api("/api/security/features").catch(() => ({ names: [], users: {} })),
        api("/api/settings"), api("/api/security"),
      ]);
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderUsers(users, roles, vgroups, features, { server, security }); }
      return;
    }
    if (location.hash === "#/security" && me.admin) {
      const data = await api("/api/security");
      if (nav === navigation) { $("#crumb").replaceChildren(); $("#fresh").replaceChildren(); renderSecurity(data); }
      return;
    }
    if (look) {
      $("#switch").replaceChildren(el("p", { class: "content" }, "Reading the switch ..."));
      const host = decodeURIComponent(look[1]), again = lookAgain === host;
      lookAgain = "";
      const [sites, sw] = await Promise.all([api("/api/sites"),
        api(`/api/discovered/${look[1]}/look${again ? "?again=true" : ""}`, { method: "POST" })]);
      if (nav === navigation) renderSwitch(sites, sw);
      return;
    }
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
    await refreshFound();
    if (nav !== navigation) return;
    renderSwitch(sites, second);
    if (second.refreshing) await follow(nav, match[1], sites, second.last_poll);
    if (nav === navigation && liveSeconds) live(sites, second);
  } catch (e) {
    if (e instanceof LoginRequired || nav !== navigation) return;
    if (match && e.message === "unknown switch" && pageDevice && encodeURIComponent(pageDevice.id) === match[1]) { backToSite(); return; }    // removed meanwhile
    const target = page ? $("#switch") : $("#sites");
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

const roomForWelcome = () => window.matchMedia("(min-width:900px) and (min-height:500px)").matches && !window.matchMedia("(pointer:coarse)").matches;
async function signedIn() {
  seenChanges = null;
  if (/^(#\/?)?$/.test(location.hash) && roomForWelcome()) history.replaceState(null, "", "#/welcome");
  await render();
}
const closeWelcome = () => { location.hash = "#/"; };
$("#welcome-shade").addEventListener("click", closeWelcome);
$("#welcome-close").addEventListener("click", closeWelcome);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && location.hash === "#/welcome" && !document.querySelector("dialog[open], :popover-open")) closeWelcome();
});

$("#login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target, f = new FormData(form);
  $("#login-error").textContent = "";
  try {
    const r = await api("/api/login", { method: "POST", body: JSON.stringify({ username: f.get("username"), password: f.get("password") }) });
    form.reset();
    if (r.otp === "code" || r.otp === "enroll") {          // a one-time password comes next
      otpTicket = r.ticket;
      const next = r.otp === "code" ? "otp-code" : "otp-enroll";
      $(`#${next}`).reset(); $(`#${next}-error`).textContent = "";
      if (r.otp === "enroll") { $("#otp-enroll-qr").src = r.qr; $("#otp-enroll-key").textContent = r.secret.replace(/(.{4})/g, "$1 ").trim(); }
      loginForm(next); $(`#${next} input[name=code]`).focus();
      return;
    }
    await signedIn();
  } catch (e) { $("#login-error").textContent = e.message; }
});
// second step of the login: the code; when set up just now, the backup codes are shown once
let otpTicket = null;
async function sendCode(ev, out) {
  ev.preventDefault();
  out.textContent = "";
  try {
    const r = await api("/api/login/otp", { method: "POST", body: JSON.stringify({ ticket: otpTicket, code: new FormData(ev.target).get("code") }) });
    otpTicket = null; ev.target.reset(); $("#otp-enroll-qr").removeAttribute("src"); $("#otp-enroll-key").textContent = "";
    if (r.backup) { $("#otp-backup-list").replaceChildren(...r.backup.map((c) => el("li", {}, c))); loginForm("otp-backup"); return; }
    await signedIn();
  } catch (e) {
    out.textContent = e.message;
    if (/expired|start again/.test(e.message)) { otpTicket = null; loginForm("login"); $("#login-error").textContent = e.message; }
  }
}
$("#otp-code").addEventListener("submit", (ev) => sendCode(ev, $("#otp-code-error")));
$("#otp-enroll").addEventListener("submit", (ev) => sendCode(ev, $("#otp-enroll-error")));
$("#otp-backup").addEventListener("submit", async (ev) => { ev.preventDefault(); $("#otp-backup-list").replaceChildren(); await signedIn(); });
for (const b of document.querySelectorAll(".otp-back")) b.addEventListener("click", () => { otpTicket = null; $("#otp-enroll-qr").removeAttribute("src"); loginForm("login"); });

// the own one-time password: set up (from the banner or the top bar), new backup codes, turn off where optional
let otpSetup = null;
function otpBanner() {
  const o = me.otp || {}, banner = $("#otp-banner");
  const due = o.mode === "required" && !o.enrolled && typeof o.left === "number";
  banner.hidden = !due;
  $("#my-otp").hidden = !(o.mode === "required" || o.mode === "optional");
  if (!due) return;
  banner.classList.toggle("last", o.left === 0);
  $("#otp-banner-text").textContent = o.left === 0
    ? "One-time passwords are required. This was your last login without one: set it up now, or you will be asked to at the next login."
    : `One-time passwords are required. Set yours up: ${o.left} login${o.left === 1 ? "" : "s"} left without one.`;
}
function otpDialog() {
  const o = me.otp || {};
  otpSetup = null;
  $("#otp-dialog form").reset(); $("#otp-msg").textContent = "";
  $("#otp-setup").hidden = true; $("#otp-codes-box").hidden = true; $("#otp-codes").replaceChildren();
  $("#otp-own-row").hidden = false;
  $("#otp-state").textContent = o.enrolled ? `Set up. ${o.backup_left} backup code${o.backup_left === 1 ? "" : "s"} left.`
    : o.exempt ? "Not set up. You are exempt from one-time passwords."
    : o.mode === "required" ? "Not set up yet. It is required for your account." : "Not set up. You can add it for more safety.";
  $("#otp-go").hidden = !!o.enrolled; $("#otp-go").textContent = "Set up";
  $("#otp-renew").hidden = !o.enrolled; $("#otp-off").hidden = !(o.enrolled && o.mode === "optional");
  $("#otp-dialog").showModal();
}
async function otpRefresh() { me.otp = await api("/api/me/otp").catch(() => me.otp); otpBanner(); }
$("#my-otp").addEventListener("click", otpDialog);
$("#otp-banner-go").addEventListener("click", otpDialog);
$("#otp-close").addEventListener("click", () => { $("#otp-dialog").close(); $("#otp-qr").removeAttribute("src"); otpRefresh(); });
$("#otp-dialog form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const msg = $("#otp-msg");
  msg.textContent = "";
  try {
    if (!otpSetup) {                                   // step 1: password, then the secret to scan
      otpSetup = await api("/api/me/otp/setup", { method: "POST", body: JSON.stringify({ own_password: $("#otp-own").value }) });
      $("#otp-own").value = ""; $("#otp-own-row").hidden = true;
      $("#otp-qr").src = otpSetup.qr; $("#otp-key").textContent = otpSetup.secret.replace(/(.{4})/g, "$1 ").trim();
      $("#otp-setup").hidden = false; $("#otp-go").textContent = "Confirm"; $("#otp-first").focus();
      return;
    }
    const r = await api("/api/me/otp/confirm", { method: "POST", body: JSON.stringify({ ticket: otpSetup.ticket, code: $("#otp-first").value }) });
    otpSetup = null; $("#otp-setup").hidden = true; $("#otp-qr").removeAttribute("src"); $("#otp-go").hidden = true;
    $("#otp-state").textContent = "Set up. From the next login on, you are asked for a code.";
    $("#otp-codes").replaceChildren(...r.backup.map((c) => el("li", {}, c))); $("#otp-codes-box").hidden = false;
    await otpRefresh();
  } catch (e) {
    msg.textContent = e.message;
    if (/expired|start again/.test(e.message)) otpDialog();
  }
});
$("#otp-renew").addEventListener("click", async () => {
  const msg = $("#otp-msg");
  if (!$("#otp-own").value) { msg.textContent = "Enter your own password first."; return; }
  try {
    const r = await api("/api/me/otp/backup", { method: "POST", body: JSON.stringify({ own_password: $("#otp-own").value }) });
    $("#otp-own").value = ""; msg.textContent = "";
    $("#otp-state").textContent = "New backup codes made; the old ones no longer work.";
    $("#otp-codes").replaceChildren(...r.backup.map((c) => el("li", {}, c))); $("#otp-codes-box").hidden = false;
    await otpRefresh();
  } catch (e) { msg.textContent = e.message; }
});
$("#otp-off").addEventListener("click", async () => {
  const msg = $("#otp-msg");
  if (!$("#otp-own").value) { msg.textContent = "Enter your own password first."; return; }
  try {
    await api("/api/me/otp/disable", { method: "POST", body: JSON.stringify({ own_password: $("#otp-own").value }) });
    $("#otp-dialog").close(); await otpRefresh();
  } catch (e) { msg.textContent = e.message; }
});
$("#forgot-link").addEventListener("click", () => { $("#forgot").reset(); $("#forgot-msg").textContent = ""; loginForm("forgot"); });
$("#forgot-back").addEventListener("click", () => loginForm("login"));
$("#forgot").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/reset/request", { method: "POST", body: JSON.stringify({ username: new FormData(ev.target).get("username") }) });
    $("#forgot-msg").textContent = "If this user has a mail address here, a link is on its way. It is valid for 30 minutes.";
  } catch (e) { $("#forgot-msg").textContent = e.message; }
});
$("#reset-back").addEventListener("click", () => { resetToken = null; $("#reset").reset(); render(); });
$("#reset").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target), msg = $("#reset-msg");
  if (f.get("password") !== f.get("again")) { msg.textContent = "The two passwords differ."; return; }
  try {
    await api("/api/reset", { method: "POST", body: JSON.stringify({ token: resetToken, password: f.get("password") }) });
    resetToken = null; ev.target.reset(); msg.textContent = "";
    showLogin();
    $("#login-error").textContent = "Password changed. Log in with the new one.";
  } catch (e) { msg.textContent = e.message; }
});
wireTracer();
$("#logout").addEventListener("click", async () => {
  if (me?.admin) {
    const open_ = await api("/api/patch/unsaved").catch(() => null);
    if (open_?.switches.length && !window.confirm(`Not saved yet: ${open_.switches.map((s) => s.name).join(", ")}. The patches are gone if the switch loses power. Log out anyway?`)) return;
  }
  await api("/api/logout", { method: "POST" }).catch(() => {});
  try { sessionStorage.removeItem("lostSession"); } catch { /* not kept */ }      // a log out by the user: the map window comes at the next login
  openSites.clear(); sitesInitialised = false; filterText = ""; arranging = sortingSide = false;
  history.replaceState(null, "", "#/");
  showLogin();
});
$("#refresh").addEventListener("click", render);
// only on this click does the server ask GitHub
// --- heartbeat -----------------------------------------------------------------------
const HEARTBEAT_MS = 30000;
let pulseState = null;                // last answer of /api/health
const acknowledge = async (id, problem, ack = true) => {
  try {
    await api(`/api/switches/${encodeURIComponent(id)}/problems`, { method: "POST", body: JSON.stringify({ problem, ack }) });
    await heartbeat();
  } catch (e) { window.alert(e.message); }
};
const acknowledgeOffline = async (id, ack = true) => {
  try {
    await api(`/api/switches/${encodeURIComponent(id)}/offline`, { method: "POST", body: JSON.stringify({ ack }) });
    await heartbeat();
  } catch (e) { window.alert(e.message); }
};
const acknowledgeServer = async (key, ack) => {
  try {
    await api("/api/health/server", { method: "POST", body: JSON.stringify({ key, ack }) });
    await heartbeat();
  } catch (e) { window.alert(e.message); }
};
const acknowledgeAll = async () => {
  try {
    await api("/api/health/ack-all", { method: "POST" });
    await heartbeat();
    await render();
  } catch (e) { window.alert(e.message); }
};
// "Core A, Stage Left and 4 more"
const someNames = (list) => `${list.slice(0, 4).map((s) => s.name).join(", ")}${list.length > 4 ? ` and ${list.length - 4} more` : ""}`;

// which switches are behind the colour of the heartbeat
async function showTroubles() {
  await heartbeat();
  const h = pulseState;
  if (!h) return;
  const sites = await api("/api/sites").catch(() => null);
  document.querySelector(".troubles")?.remove();
  const box = el("div", { class: "menu troubles", popover: "auto" });
  const link = (s) => el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(s.id)}`, onclick: () => box.hidePopover() }, s.name);
  const mayAck = (id) => sites?.sites.some((site) => canOn(site, "switches") && [...site.switches, ...(site.routers || [])].some((sw) => sw.id === id && (me.admin || !sw.guest)));
  const row = (s, ...rest) => el("div", { class: "trouble" }, link(s), el("small", {}, s.site), ...rest);
  const server = h.server || [];
  const ofSwitches = (w) => w.key.startsWith("community:");       // about the switches: shown on the Network page
  const warning = (w) => el("div", { class: "trouble" }, el("div", { class: "what" }, el("span", { class: w.by ? "muted" : "" }, w.text),
    el("button", { type: "button", class: "ack", title: w.by ? `Acknowledged by ${w.by}` : "Known: no amber light for this one",
      onclick: async () => { await acknowledgeServer(w.key, !w.by); await showTroubles(); } }, w.by ? "✓ undo" : "Acknowledge")));
  const page = (text, href) => (me.admin ? el("a", { class: "nlink status-link", href, onclick: () => box.hidePopover() }, text) : null);
  const open = h.silent.some((s) => !s.acked && mayAck(s.id)) || h.attention.some((s) => mayAck(s.id)) || server.some((w) => !w.by);
  box.append(...[
    open ? el("div", { class: "trouble" }, el("button", { type: "button", class: "ack", title: "Everything listed here: it stays quiet until something new turns up",
      onclick: async () => { await acknowledgeAll(); await showTroubles(); } }, "Acknowledge all")) : null,
    h.silent.length ? el("h4", {}, `Do not answer (${h.offline}${h.silent.length > h.offline ? ` of ${h.silent.length}` : ""})`) : null,
    ...h.silent.map((s) => row(s, mayAck(s.id) ? el("button", { type: "button", class: "ack", title: s.acked ? `Acknowledged by ${s.acked}` : "Known, for example planned: stop the red pulse until it answers again",
      onclick: async () => { await acknowledgeOffline(s.id, !s.acked); await showTroubles(); } }, s.acked ? "✓ Acknowledged · undo" : "Acknowledge until it answers") : s.acked ? el("small", {}, `✓ acknowledged by ${s.acked}`) : null)),
    h.attention.length ? el("h4", {}, `Hardware problems (${h.hardware})`) : null,
    ...h.attention.map((s) => row(s, ...s.problems.map((p) => el("div", { class: "what" }, el("span", {}, `⚠ ${p}`),
      mayAck(s.id) ? el("button", { type: "button", class: "ack", onclick: async () => { await acknowledge(s.id, p); await showTroubles(); } }, "Acknowledge") : null)))),
    server.some(ofSwitches) ? el("h4", {}, "Network") : null, ...server.filter(ofSwitches).map(warning),
    server.some((w) => !ofSwitches(w)) ? el("h4", {}, "Server") : null, ...server.filter((w) => !ofSwitches(w)).map(warning),
    !h.silent.length && !h.attention.length && !server.length ? el("p", {}, "Nothing needs a look.") : null,
    page("Network →", "#/network"), page("Server status →", "#/status")].filter(Boolean));
  document.body.append(box);
  box.showPopover();
  const at = $("#pulse-button").getBoundingClientRect();
  box.style.left = `${Math.max(8, Math.min(at.left, window.innerWidth - box.offsetWidth - 8))}px`;
  box.style.top = `${at.bottom + 8}px`;
}
// not on pages where settings are edited, and never under the hands of the user
function mayRedraw() {
  if (/^#\/(users|settings|setup|security|journal|status|network|reset|welcome|look|syslog)/.test(location.hash)) return false;
  if (pointerHeld || arranging || sortingSide || sortingTags || hasUnsaved() || dragSw || discChosen.size || (liveSeconds && location.hash.startsWith("#/switch/"))) return false;
  if (document.querySelector("dialog[open], :popover-open, body > .menu, .snap")) return false;
  return !document.activeElement?.matches("input, select, textarea");
}
async function heartbeat() {
  if (document.hidden || $("#app").hidden || me.password_expired) return;
  const pulse = $("#pulse");
  let state = "", text = "";
  try {
    const h = pulseState = await api("/api/health");
    if (seenChanges === null) seenChanges = h.changes;
    else if (h.changes !== seenChanges && mayRedraw()) {
      seenChanges = h.changes;
      background = true;
      render().finally(() => { background = false; });
    }
    const more = h.inbox > Number($("#inbox-count").textContent || 0);
    inboxBadge(h.inbox);
    if (more && location.hash === "#/intercom" && mayRedraw()) render();
    if (more && inboxIdle()) drawInbox();
    state = h.offline ? "warn" : h.warnings.length || h.hardware ? "amber" : "";
    const switches = !h.switches ? "Running: no switches to poll yet"
      : h.offline ? `${h.offline} of ${h.switches} switches do not answer: ${someNames(h.silent)}`
      : h.waiting ? `Running: ${h.waiting} of ${h.switches} switches not polled yet`
      : h.switches === 1 ? "Running: the switch answers" : `Running: all ${h.switches} switches answer`;
    text = [switches, ...(h.hardware ? [`${h.hardware} with a hardware problem: ${someNames(h.attention)}`] : []), ...h.warnings].join(" · ");
  } catch (e) {
    if (e instanceof LoginRequired) return;
    state = "dead";
    text = "No answer from the server";
  }
  pulse.setAttribute("class", `pulse ${state}`);
  pulse.querySelector("title").textContent = `${text} (click for the list)`;
  pulse.setAttribute("aria-label", text);
}
setInterval(heartbeat, HEARTBEAT_MS);
$("#pulse-button").addEventListener("click", showTroubles);
document.addEventListener("visibilitychange", heartbeat);

$("#version").addEventListener("click", async () => {
  const out = $("#update");
  out.textContent = "checking …";
  try {
    const r = await api("/api/update-check", { method: "POST" });
    if (r.newer && r.url.startsWith("https://github.com/")) {
      out.replaceChildren(el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer",
        title: "To update, on the server: sudo /opt/switch-overview/install.sh" },
        `${r.latest} is available ↗`));
    } else out.textContent = r.latest ? "up to date" : "no release found";
  } catch (e) { out.textContent = e.message; }
});
// What's new: the notes of the running release, older ones folded (docs/WHATS-NEW.md)
$("#news").addEventListener("click", async () => {
  const body = $("#news-body");
  body.replaceChildren(el("p", { class: "muted" }, "Loading …"));
  $("#news-box").showModal();
  try {
    const n = await api("/api/whats-new");
    const topics = (r) => r.topics.map((t) => el("div", { class: "news-topic" }, el("h3", {}, t.title), ...t.text.map((p) => el("p", {}, p))));
    const parts = [], dated = (r) => (r.date ? `${r.version} · ${r.date}` : r.version);
    if (n.unreleased) parts.push(el("h2", { class: "news-version" }, "Not yet released"), ...topics(n.unreleased));
    if (n.running) parts.push(el("h2", { class: "news-version" }, `Release ${dated(n.running)}`), ...topics(n.running));
    else parts.push(el("p", { class: "muted" }, "No notes for this release."));
    if (n.older.length) parts.push(el("h2", { class: "news-version" }, "Earlier releases"),
      ...n.older.map((r) => el("details", {}, el("summary", {}, dated(r)), ...topics(r))));
    body.replaceChildren(...parts);
  } catch (e) { body.replaceChildren(el("p", { class: "error" }, e.message)); }
});
for (const id of ["#news-close", "#news-close-top"]) $(id).addEventListener("click", () => $("#news-box").close());
$(".brand").addEventListener("dblclick", () => {     // back to the default view: all sites folded
  openSites.clear(); sitesInitialised = true; filterText = ""; tagFilter.clear(); discFilter = ""; discChosen.clear(); arranging = sortingSide = false;
  if (location.hash === "#/" || !location.hash) render(); else location.hash = "#/";
});
window.addEventListener("hashchange", () => { arranging = sortingSide = sortingTags = false; window.scrollTo(0, 0); render(); });
render();
