// Topology map. Same rules as app.js: device text only as text nodes, no inline styles.
"use strict";

// a colour no darker than a mid tone: dark blues are mixed with white, other colours stay as they are
function lift(c) {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(c);
  if (!m) return c;
  const [r, g, b] = m.slice(1).map((h) => parseInt(h, 16));
  const dark = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  if (dark >= 0.5) return c;
  const mix = Math.min(0.75, (0.5 - dark) * 1.8 + 0.2);
  return `#${[r, g, b].map((v) => Math.round(v + (255 - v) * mix).toString(16).padStart(2, "0")).join("")}`;
}

const MAP = { w: 180, h: 56 };

const MAX_HOPS = 5;
let mapCentre = null;          // { id, hops }: show only what is this near to one switch
const BARE_NOTE = "Joins your sites. Not part of what you may see: only its name and links are shown.";
let mapKept = null;            // positions and area, so that a redraw does not reshuffle
let mapPick;                   // the VLAN highlighted in this visit (null = none chosen, undefined = not chosen yet): it stays when another site is chosen

let mapPending = null;         // a saved view being recalled: { toggles, vlan, view }
let mapWalk = null;            // arrow keys: { key, id, link, trail }
const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
// where the switches are on screen now, to let them glide to their new place
const mapSpots = () => new Map([...document.querySelectorAll("svg.map [data-node]")].map((g) => [g.dataset.node, g.getBoundingClientRect()]));
function morph(was) {
  if (calm() || !was.size) return;
  for (const g of document.querySelectorAll("svg.map [data-node]")) {
    const from = was.get(g.dataset.node), to = g.getBoundingClientRect(), unit = g.getScreenCTM()?.a;
    if (!from || !to.width || !unit) continue;
    const dx = (from.x + from.width / 2 - to.x - to.width / 2) / unit, dy = (from.y + from.height / 2 - to.y - to.height / 2) / unit;
    const scale = from.width / to.width;
    if (Math.abs(dx) < 2 && Math.abs(dy) < 2 && Math.abs(scale - 1) < 0.02) continue;
    g.animate([{ transform: `translate(${dx}px, ${dy}px) scale(${scale})` }, { transform: "none" }], { duration: 700, easing: "cubic-bezier(.2,.7,.2,1)" });
  }
}

// A switch linked to both cores: the two lines enter it apart, each on the side of its core, and the lines of one core
// leave it side by side. -> [shift at l.a, shift at l.b]
function dualShifts(pos, dual) {
  const sides = new Map();                       // core and side (above it or below) -> what is there, left to right
  const side = (core, child) => `${core} ${(pos[child]?.[1] ?? 0) < (pos[core]?.[1] ?? 0)}`;
  for (const [child, cores] of dual) for (const core of cores) sides.set(side(core, child), [...(sides.get(side(core, child)) || []), child]);
  for (const list of sides.values()) list.sort((a, b) => (pos[a]?.[0] || 0) - (pos[b]?.[0] || 0));
  return (l) => {
    for (const [child, core] of [[l.a, l.b], [l.b, l.a]]) {
      const cores = dual.get(child);
      if (!cores || !cores.includes(core)) continue;
      const other = cores.find((c) => c !== core), list = sides.get(side(core, child));
      // a router above the cores has pointed ends: its two lines meet at the tip
      const entry = pos[child][1] < pos[core][1] ? 0 : Math.sign(pos[core][0] - (pos[other]?.[0] ?? 0)) * 36;
      const exit = (list.indexOf(child) - (list.length - 1) / 2) * Math.min(24, 144 / Math.max(1, list.length - 1));
      return l.a === child ? [entry, exit] : [exit, entry];
    }
    return [0, 0];
  };
}

// a curve from a to b: leaving the upper box at the bottom, entering the lower one at the top
function curve(a, b) {
  if (Math.abs(b[1] - a[1]) > MAP.h + 20) {
    const down = Math.sign(b[1] - a[1]), from = [a[0], a[1] + down * MAP.h / 2], to = [b[0], b[1] - down * MAP.h / 2];
    const mid = (from[1] + to[1]) / 2;
    return [from, [from[0], mid], [to[0], mid], to];
  }
  const side = Math.sign(b[0] - a[0]) || 1, from = [a[0] + side * MAP.w / 2, a[1]], to = [b[0] - side * MAP.w / 2, b[1]];
  // far apart in one row: bow over the boxes between them
  const lift = Math.abs(b[0] - a[0]) > MAP.w * 2 ? 110 : 0;
  const third = (k) => [from[0] + (to[0] - from[0]) * k, from[1] + (to[1] - from[1]) * k - lift];
  return [from, third(1 / 3), third(2 / 3), to];
}
const along = ([p, q, r, t], k) => [0, 1].map((i) => (1 - k) ** 3 * p[i] + 3 * (1 - k) ** 2 * k * q[i] + 3 * (1 - k) * k ** 2 * r[i] + k ** 3 * t[i]);

// links away from the centre, per node
function hopsFrom(data, id) {
  const next = new Map(data.nodes.map((n) => [n.id, []]));
  for (const l of data.links) if (next.has(l.a) && next.has(l.b)) { next.get(l.a).push(l.b); next.get(l.b).push(l.a); }
  const dist = new Map([[id, 0]]), queue = [id];
  for (const at of queue) for (const other of next.get(at)) if (!dist.has(other)) { dist.set(other, dist.get(at) + 1); queue.push(other); }
  return dist;
}

// centred view: one ring per hop, each branch in its own slice, wide enough not to overlap
function ringLayout(data, centre, withDevices) {
  const dist = hopsFrom(data, centre), kids = new Map([...dist.keys()].map((id) => [id, []])), parent = new Set([centre]);
  const order = [...dist.keys()];                       // nearest first
  for (const id of order) {
    for (const l of data.links) {
      const other = l.a === id ? l.b : l.b === id ? l.a : null;
      if (other && !parent.has(other) && dist.get(other) === dist.get(id) + 1) { parent.add(other); kids.get(id).push(other); }
    }
  }
  const leaves = (id) => kids.get(id).reduce((n, k) => n + leaves(k), 0) || 1;
  const angle = new Map();
  const spread = (id, from, to) => {
    angle.set(id, (from + to) / 2);
    let at = from;
    for (const k of kids.get(id)) { const part = (to - from) * leaves(k) / leaves(id); spread(k, at, at + part); at += part; }
  };
  spread(centre, -Math.PI / 2, 3 * Math.PI / 2);
  const pos = { [centre]: [0, 0] };
  let radius = 0;
  for (let hop = 1; hop <= MAX_HOPS; hop++) {
    const ring = order.filter((id) => dist.get(id) === hop && angle.has(id)).sort((a, b) => angle.get(a) - angle.get(b));
    if (!ring.length) break;
    const gap = ring.length < 2 ? Math.PI : Math.min(...ring.map((id, i) => (angle.get(ring[(i + 1) % ring.length]) - angle.get(id) + 2 * Math.PI) % (2 * Math.PI)));
    radius = Math.max(radius + 250, 170 / (gap || 0.01));
    for (const id of ring) pos[id] = [Math.round(Math.cos(angle.get(id)) * radius * 1.35), Math.round(Math.sin(angle.get(id)) * radius)];
  }
  if (withDevices) {
    const count = new Map();
    for (const d of data.devices) {
      const i = count.get(d.switch) || 0, at = pos[d.switch];
      count.set(d.switch, i + 1);
      if (at) pos[d.id] = [at[0] + (i % 2 ? 58 : -58), at[1] + 56 + Math.floor(i / 2) * 36];
    }
  }
  return pos;
}

// the switches of the "Centre on" list, one group per site (sites by name, switches by name inside)
function centreGroups(nodes) {
  const bySite = new Map();
  for (const n of nodes) {
    const key = n.site_name || "";
    if (!bySite.has(key)) bySite.set(key, []);
    bySite.get(key).push(n);
  }
  const option = (n) => el("option", { value: n.id }, n.found ? `${n.name} (not added)` : n.name);
  return [...bySite.keys()].sort((a, b) => (!a) - (!b) || a.localeCompare(b)).map((site) => {
    const members = bySite.get(site).sort((a, b) => a.name.localeCompare(b.name)).map(option);
    return site ? el("optgroup", { label: site }, ...members) : el("optgroup", { label: "Not added" }, ...members);
  });
}

// Up to three saved views of the map per user, each with a name: what the map shows (sites, centre, VLAN, checkboxes, zoom).
// snapshot() gives the view of now, recall(view) shows a saved one.
function viewsControl(snapshot, recall) {
  const menu = el("div", { class: "menu views-menu", popover: "auto" });
  const button = el("button", { class: "btn light", type: "button" }, "Views ▾");
  button.popoverTargetElement = menu;
  placeUnder(menu, button);
  let list = [];
  const draw = () => menu.replaceChildren(...[1, 2, 3].map((slot) => {
    const have = list.find((v) => v.slot === slot);
    const show = el("button", { type: "button", title: have ? "Show this view" : "Nothing saved here yet",
      onclick: () => { menu.hidePopover(); recall(have.view); } }, have ? have.name : `Free place ${slot}`);
    show.disabled = !have;           // a property: el() would set the attribute, and disabled="false" still disables
    return el("div", { class: "view-row" }, show,
      el("button", { type: "button", title: "Save what the map shows now in this place", "aria-label": `Save the view in place ${slot}`, onclick: async () => {
        const name = window.prompt("Name of this view", have ? have.name : "");
        if (!name || !name.trim()) return;
        try { list = (await api(`/api/map-views/${slot}`, { method: "PUT", body: JSON.stringify({ name: name.trim().slice(0, 40), view: snapshot() }) })).views; draw(); }
        catch (e) { window.alert(e.message); }
      } }, "Save here"),
      have ? el("button", { type: "button", title: "Remove this view", "aria-label": `Remove the view in place ${slot}`, onclick: async () => {
        try { list = (await api(`/api/map-views/${slot}`, { method: "DELETE" })).views; draw(); } catch (e) { window.alert(e.message); }
      } }, "✕") : null);
  }));
  api("/api/map-views").then((d) => { list = d.views; draw(); }).catch(() => draw());
  return el("span", {}, button, menu);
}

function renderMap(full, chosen, extra) {
  const site = chosen.join("\n");               // "" = all sites; also the key of the saved view
  const was = mapSpots();
  if (mapCentre && !full.nodes.some((n) => n.id === mapCentre.id)) mapCentre = null;
  let data = full;
  if (mapCentre) {
    const dist = hopsFrom(full, mapCentre.id), near = (id, max) => dist.has(id) && dist.get(id) <= max;
    data = { ...full, layout: null,
      nodes: full.nodes.filter((n) => near(n.id, mapCentre.hops)).map((n) => ({ ...n, external: false })),
      links: full.links.filter((l) => near(l.a, mapCentre.hops) && near(l.b, mapCentre.hops)),
      devices: full.devices.filter((d) => near(d.switch, mapCentre.hops - 1)) };
  }
  colors = data.vlan_colors || {};
  rstpPriority = new Map(full.nodes.filter((n) => Number.isInteger(n.priority)).map((n) => [n.id, n.priority]));
  const saved = data.layout || {};
  const st = { core: saved.core !== false, routers: saved.routers !== false, virtual: false, devices: !!saved.devices, speed: !!saved.speed, warn: !!saved.warn, vlan: mapVlan || (mapPick !== undefined ? mapPick : saved.vlan) || null, pos: {}, view: saved.view || null };
  const wantVlan = mapVlan;                  // asked for by the VLAN page: wins over what was kept
  mapVlan = null;
  if (wantVlan) mapPick = wantVlan;
  const key = `${site}|${mapCentre ? `${mapCentre.id}|${mapCentre.hops}` : ""}`;
  const shownIds = data.nodes.map((n) => n.id).sort().join(" ");
  const kept = mapKept && mapKept.key === key ? mapKept : null;
  if (kept) {
    for (const id of Object.keys(kept.pos)) st.pos[id] = [...kept.pos[id]];
    Object.assign(st, kept.toggles);
    if (mapPick !== undefined) st.vlan = mapPick;           // what was chosen in this visit, also on another site
    st.view = kept.nodes === shownIds ? kept.view : null;      // something new: fit it all in
  }
  if (mapPending) {          // a saved view: its checkboxes, VLAN and zoom win over what was kept
    Object.assign(st, mapPending.toggles);
    st.vlan = mapPending.vlan;
    st.view = mapPending.view;
    mapPending = null;
  }
  const root = svg("svg", { class: "map", role: "img", "aria-label": "Topology map" });
  const info = el("div", { class: "map-info", hidden: "" });
  const speedText = (s) => (!s ? "" : s >= 1000 ? `${s / 1000}G` : `${s}M`);
  // many VLANs stay folded: only their number, until the list is asked for
  const vlanText = (ids) => (ids.length > VLANS_SHOWN ? `${ids.length} VLANs`
    : `VLANs: ${ids.map((v) => vlanName(v, data.vlan_names)).join(", ") || "none"}`);
  const nameOf = (id) => data.nodes.find((n) => n.id === id)?.name || id;
  const devices = () => (st.devices ? data.devices : []);
  // a site's map: the core and the switches on the way to it come forward too
  const spine = new Set();
  if (data.nodes.some((n) => n.external)) {
    const near = neighbourSets(data.nodes.map((n) => n.id), data.links), done = new Set();
    for (const n of data.nodes) {
      if (n.external || done.has(n.id)) continue;
      const group = [...stepsFrom(near, [n.id]).keys()], tree = treeOf(group, near);
      group.forEach((id) => done.add(id));
      if (group.length < 3) continue;
      tree.cores.forEach((id) => spine.add(id));
      for (const own of group.filter((id) => !data.nodes.find((x) => x.id === id).external)) {
        for (let at = tree.parent.get(own); at; at = tree.parent.get(at)) spine.add(at);
      }
    }
  }
  for (const n of data.nodes) if (n.spine) spine.add(n.id);     // the server names the ones that join the shown switches
  const shown = (n) => !n.external || (st.core && spine.has(n.id));
  const hiddenRouter = (n) => n.kind === "router" && (!st.routers || (n.virtual && !st.virtual));
  const front = () => data.nodes.filter((n) => shown(n) && !hiddenRouter(n));
  const behind = () => data.nodes.filter((n) => !shown(n) && !hiddenRouter(n));
  const screen = () => Math.max(1, Math.min(3, window.innerWidth / Math.max(400, window.innerHeight - 220)));
  let auto = null, back = {};                 // the default arrangement, and the places behind
  const place = () => {                       // saved positions first, the rest automatically
    if (mapCentre) auto = { pos: ringLayout(data, mapCentre.id, st.devices), rail: new Map(), tier: new Map(), dual: new Map() };
    else auto = tierLayout(front(), data.links, devices(), screen());
    const spots = auto.pos;
    for (const n of front()) st.pos[n.id] = st.pos[n.id] || (saved.positions || {})[n.id];
    for (const n of front()) {                 // new ones: beside the neighbour that has its place
      if (st.pos[n.id]) continue;
      const link = data.links.find((l) => (l.a === n.id && st.pos[l.b] && spots[l.b]) || (l.b === n.id && st.pos[l.a] && spots[l.a]));
      const by = link && (link.a === n.id ? link.b : link.a);
      st.pos[n.id] = by ? [spots[n.id][0] + st.pos[by][0] - spots[by][0], spots[n.id][1] + st.pos[by][1] - spots[by][1]] : [...spots[n.id]];
    }
    for (const d of devices()) {              // devices follow their switch, also if it was moved
      const sw = st.pos[d.switch], then = spots[d.switch];
      if (sw && then) st.pos[d.id] = st.pos[d.id] || (saved.positions || {})[d.id]
        || [spots[d.id][0] + sw[0] - then[0], spots[d.id][1] + sw[1] - then[1]];
    }
    // behind: the others in their own tiers, shrunk to a wall around what is in front
    back = {};
    if (!behind().length) return;
    const far = tierLayout(behind(), data.links, [], screen()).pos;
    const span = (points) => {
      const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
      const x = Math.min(...xs), y = Math.min(...ys);
      return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
    };
    const near = span(front().length ? front().map((n) => st.pos[n.id]) : [[0, 0]]), all = span(Object.values(far));
    const scale = Math.min(1, Math.max(near.w * 1.3, 1300) / (all.w || 1), Math.max(near.h * 1.3, 640) / (all.h || 1));
    for (const [id, [x, y]] of Object.entries(far)) {
      back[id] = [near.x + near.w / 2 + (x - all.x - all.w / 2) * scale, near.y + near.h / 2 + (y - all.y - all.h / 2) * scale];
    }
  };
  // at most one redraw per frame however many pointer events arrive, and while the map moves the costly effects
  // (blur, shadows, endless animations) rest: they are what made big maps lag
  let frame = 0, resting = 0;
  const later = (job) => {
    busy();
    if (frame) return;
    frame = requestAnimationFrame(() => { frame = 0; job(); });
  };
  const busy = () => {
    root.classList.add("moving");
    clearTimeout(resting);
    resting = setTimeout(() => root.classList.remove("moving"), 160);
  };
  const applyView = () => {
    root.setAttribute("viewBox", st.view.join(" "));
    mapKept = { key, nodes: shownIds, pos: st.pos, view: st.view,
      get toggles() { return { core: st.core, routers: st.routers, devices: st.devices, speed: st.speed, warn: st.warn, vlan: st.vlan }; } };
  };
  const fit = () => {
    const all = [...front(), ...devices()].map((n) => st.pos[n.id]).concat(Object.values(back), empty().map((e) => [e.x, e.y]));
    if (!all.length) { st.view = [0, 0, 800, 500]; return applyView(); }
    const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
    const x = Math.min(...xs) - 160, y = Math.min(...ys) - 110;
    st.view = [x, y, Math.max(Math.max(...xs) + 160 - x, 900), Math.max(Math.max(...ys) + 100 - y, 520)];
    applyView();
  };
  const point = (ev) => new DOMPoint(ev.clientX, ev.clientY).matrixTransform(root.getScreenCTM().inverse());
  let pinned = false;                 // a clicked link keeps its box open
  const fill = (lines) => info.replaceChildren(...lines.map((l, i) => el(i ? "div" : "b", {}, l)));
  const home = () => { info.style.left = ""; info.style.top = ""; info.style.bottom = ""; };
  const show = (...lines) => { if (pinned) return; fill(lines); home(); info.className = "map-info"; info.hidden = false; };
  const hide = () => { if (!pinned) info.hidden = true; };
  const unpin = () => { pinned = false; info.hidden = true; home(); };
  // the box of a clicked link stands next to the click (inside the map, never cut off)
  const near = (at) => {
    const r = info.parentElement.getBoundingClientRect(), w = info.offsetWidth, h = info.offsetHeight;
    const x = Math.min(Math.max(8, at.clientX - r.left + 16), Math.max(8, r.width - w - 8));
    const y = Math.min(Math.max(8, at.clientY - r.top + 16), Math.max(8, r.height - h - 8));
    info.style.left = `${x}px`; info.style.top = `${y}px`; info.style.bottom = "auto";
  };
  // where spanning tree holds the link back, and the VLANs the two ends carry differently (each one opens its list)
  const linkNotes = (l) => {
    const out = [];
    if (l.declared && me.admin) {
      out.push(el("button", { type: "button", class: "plain", onclick: async () => {
        if (!window.confirm("Remove this declared link?")) return;
        try { await api(`/api/declared-links/${l.declared}`, { method: "DELETE" }); await render(); } catch (e) { window.alert(e.message); }
      } }, "Remove this declared link"));
    }
    if (l.blocked && (l.blocked_at || []).length) {
      out.push(el("div", { class: "map-where" }, "Blocked at ", ...l.blocked_at.flatMap((e, i) => [i ? " and " : "",
        el("button", { type: "button", class: "plain", title: "Open the switch at this port", onclick: () => { wantPort = { id: e.switch, port: e.port }; location.hash = `#/switch/${encodeURIComponent(e.switch)}`; } },
          `${nameOf(e.switch)} port ${e.port}`)])));
    }
    const diff = l.diff || [];
    if (l.mismatch) {
      const way = { untagged: "untagged", tagged: "tagged", none: "not on this port" };
      out.push(diff.length ? el("div", { class: "map-diff" }, el("div", { class: "muted" }, `${diff.length} VLAN${diff.length === 1 ? "" : "s"} differ between the ends:`),
        el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "VLAN"), el("th", {}, `${nameOf(l.a)}${l.a_port !== null ? ` ${l.a_port}` : ""}`), el("th", {}, `${nameOf(l.b)}${l.b_port !== null ? ` ${l.b_port}` : ""}`))),
          el("tbody", {}, ...diff.map((d) => {
            const box = el("span", { class: "box" });
            box.style.background = color(d.vlan);
            return el("tr", {}, el("td", {}, el("button", { type: "button", class: "plain", title: "Trace this VLAN", onclick: () => { location.hash = `#/vlans/${d.vlan}`; } },
              box, vlanName(d.vlan, data.vlan_names))), el("td", {}, way[d.a]), el("td", {}, way[d.b]));
          }))))
        : el("div", { class: "muted" }, "The ends differ in VLANs that are not shown to you."));
    }
    return out;
  };
  const pin = (lines, vlans, at, notes = []) => {     // box of a clicked link: the VLAN list can be opened
    pinned = true;
    const folded = vlans.length > VLANS_SHOWN;
    fill([...lines, vlanText(vlans)]);
    const list = el("div", { class: "map-vlans" }, ...[...vlans].sort((a, b) => a - b).map((v) => {
      const box = el("span", { class: "box" });
      box.style.background = color(v);
      return el("div", {}, box, vlanName(v, data.vlan_names));
    }));
    list.hidden = true;
    const toggle = el("button", { type: "button", onclick: () => {
      list.hidden = !list.hidden;
      toggle.textContent = list.hidden ? "Show list ▾" : "Hide list ▴";
    } }, "Show list ▾");
    if (folded) info.append(toggle, " ", list);
    info.append(...notes);
    info.append(el("button", { type: "button", class: "close", "aria-label": "Close", onclick: unpin }, "×"));
    info.className = `map-info pinned${at ? " near" : ""}`;
    info.hidden = false;
    if (at) near(at); else home();
  };

  // drag one node or several together; a click without movement runs onClick.
  // Shift or the middle button is left to the background, which moves the whole map.
  // several chosen with the lasso (or Ctrl/Cmd-click) move together
  const sel = new Set();
  let selectMode = false;
  const group = (id) => {
    if (!sel.has(id)) return [id];
    const out = new Set();
    for (const picked of sel) { out.add(picked); for (const d of devices()) if (d.switch === picked) out.add(d.id); }
    return [...out].filter((i) => st.pos[i]);
  };
  const movable = (g, ids, onClick, pick) => g.addEventListener("pointerdown", (ev) => {
    if (ev.button || ev.shiftKey) return;
    ev.preventDefault(); ev.stopPropagation();
    unpin();
    if (pick && (ev.ctrlKey || ev.metaKey)) { if (sel.has(pick)) sel.delete(pick); else sel.add(pick); later(draw); return; }
    const list = ids(), start = point(ev), from = list.map((id) => [...st.pos[id]]);
    let moved = false;
    const move = (e) => {
      const now = point(e), dx = now.x - start.x, dy = now.y - start.y;
      moved = moved || Math.hypot(e.clientX - ev.clientX, e.clientY - ev.clientY) > 5;
      if (!moved) return;
      list.forEach((id, i) => { st.pos[id] = [Math.round(from[i][0] + dx), Math.round(from[i][1] + dy)]; });
      later(draw);
    };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      if (moved && !mapCentre && !document.body.classList.contains("welcome")) mapMoved = true;     // not saved yet
      if (!moved && onClick) onClick();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });

  // a whole site: its switches and their end devices, also devices that are hidden just now
  const siteMembers = (siteId) => {
    const own = front().filter((n) => n.site_id === siteId).map((n) => n.id);
    const theirs = data.devices.filter((d) => own.includes(d.switch)).map((d) => d.id);
    for (const id of theirs) if (!st.pos[id] && (saved.positions || {})[id]) st.pos[id] = [...saved.positions[id]];
    return [...own, ...theirs.filter((id) => st.pos[id])];
  };

  const canDiscover = (siteId) => me.can_discover && canOn(extra.sites.find((s) => s.id === siteId), "discover");
  const centreOn = (id) => {
    mapCentre = id ? { id, hops: mapCentre ? mapCentre.hops : 1 } : null;
    if (site) location.hash = "#/map"; else renderMap(full, chosen, extra);
  };
  // "+": show one hop more, and offer to ask what lies there and is not known yet
  const setHops = (hops) => {
    const further = hops > mapCentre.hops;
    mapCentre.hops = hops;
    renderMap(full, chosen, extra);
    if (!further || !me.can_discover) return;
    const edge = [...hopsFrom(full, mapCentre.id)].filter(([, d]) => d === hops - 1).map(([id]) => id);
    if (edge.length) explore(`Discover hop ${hops}`, { nodes: edge.slice(0, 200) }, !edge.some((id) => id.startsWith("found:")));
  };
  const openMenu = (ev, name, fillMenu) => {
    unpin();
    document.querySelector(".map-menu")?.remove();
    const menu = el("div", { class: "menu map-menu", popover: "auto" }, el("h4", {}, name));
    const item = (label, action) => menu.append(el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label));
    fillMenu(menu, item);
    $("#sites").append(menu);
    menu.showPopover();
    menu.style.left = `${Math.max(8, Math.min(ev.clientX, window.innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(ev.clientY, window.innerHeight - menu.offsetHeight - 8))}px`;
  };
  // "☰" inside a box: it must not start a drag or count as a click on the box
  const burgerAt = (g, x, y, name, fillMenu) => {
    const b = svg("g", { class: "node-menu", role: "button", tabindex: "0", "aria-label": `Actions for ${name}` }, g);
    svg("rect", { x: x - 11, y: y - 10, width: 22, height: 20, rx: 5 }, b);
    svg("text", { x, y: y + 5 }, b).textContent = "☰";
    b.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); });
    b.addEventListener("click", (ev) => { ev.stopPropagation(); openMenu(ev, name, fillMenu); });
    b.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" && ev.key !== " ") return;
      ev.preventDefault();
      const r = b.getBoundingClientRect();
      openMenu({ clientX: r.left, clientY: r.bottom }, name, fillMenu);
    });
  };
  const switchItems = (n) => (menu, item) => {
    item(mapCentre && mapCentre.id === n.id ? "Show the whole map again" : "Centre here", () => centreOn(mapCentre && mapCentre.id === n.id ? null : n.id));
    const siteData = extra.sites.find((s) => s.id === n.site_id), sw = siteData && [...siteData.switches, ...(siteData.routers || [])].find((s) => s.id === n.id);
    if (canDiscover(n.site_id) && n.state !== "disabled") item("Discover from here …", () => explore(`Discover from ${n.name}`, { nodes: [n.id] }));
    if (n.kind === "router" && me.admin) item("Declare standby link …", () => declareLink(n));
    if (n.kind === "router") item("Open this router", () => { location.hash = `#/switch/${encodeURIComponent(n.id)}`; }); else item("Look at this switch", () => peek(n.id));
    if (sw && (canOn(siteData, "switches") || canDiscover(n.site_id) || me.admin)) {
      menu.append(el("hr"));
      switchMenu(sw, siteData, extra.sites, { onPage: true, into: menu });
    }
  };
  // a link SNMP cannot see (a standby uplink): router interface to switch port
  const declareLink = async (n) => {
    let d;
    try { d = (await api(`/api/switches/${encodeURIComponent(n.id)}`)).data; } catch (e) { window.alert(e.message); return; }
    const port = el("select", { required: "" }, el("option", { value: "" }, "–"),
      ...(d?.interfaces || []).filter((i) => i.type !== "vlan").map((i) => el("option", { value: i.name, translate: "no" }, i.name)));
    const sw = el("select", { required: "" }, el("option", { value: "" }, "–"),
      ...data.nodes.filter((x) => x.kind !== "router" && !x.found && !x.bare).map((x) => el("option", { value: x.id, translate: "no" }, x.name)));
    const number = el("input", { type: "number", min: "1", max: "10000", required: "" });
    rackDialog(`Standby link of ${n.name}`, [el("label", {}, "Router interface", port), el("label", {}, "Switch", sw),
      el("label", {}, "Switch port", number)], "Save", () => api("/api/declared-links", { method: "POST",
      body: JSON.stringify({ router_id: n.id, router_port: port.value, switch_id: sw.value, switch_port: Number(number.value) }) }));
  };
  const foundItems = (n) => (menu, item) => {
    const entry = extra.entries.find((e) => e.host === n.host);
    item(mapCentre && mapCentre.id === n.id ? "Show the whole map again" : "Centre here", () => centreOn(mapCentre && mapCentre.id === n.id ? null : n.id));
    if (!entry) return;
    item("Discover from here …", () => explore(`Discover from ${n.name}`, { nodes: [n.id] }));
    item("Look at it", () => peek(null, { host: n.host }));
    menu.append(el("hr"));
    item("Add to site …", () => openAdd(entry, "choose", null, managed(extra.sites)));
    item("Remove from the list", () => forgetEntry(entry));
  };
  const deviceItems = (d) => (menu, item) => {
    const owner = data.nodes.find((n) => n.id === d.switch);
    if (d.address && canDiscover(owner?.site_id) && !d.off) {
      item("Discover this device …", () => explore("Discover a device", { targets: [{ from: d.switch, from_name: nameOf(d.switch), port: d.port, address: d.address, name: d.name }] }));
    }
    if (!d.address) menu.append(el("p", {}, "It reports no address, so it cannot be asked."));
    item(`Look at ${nameOf(d.switch)}`, () => peek(d.switch, { port: d.port }));
  };

  // the room behind: small, dim, blurred, floating
  function drawBehind() {
    const layer = svg("g", { class: "depth" }, root);
    const spot = (id) => back[id] || st.pos[id];
    for (const l of data.links) {
      if (!back[l.a] && !back[l.b]) continue;
      const a = spot(l.a), b = spot(l.b);
      if (a && b) svg("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], class: "far-wire" }, layer);
    }
    for (const n of behind()) {
      const [x, y] = back[n.id];
      const g = svg("g", { class: `far ${n.state}`, "data-node": n.id }, layer);
            svg("rect", { x: x - 66, y: y - 20, width: 132, height: 40, rx: 8, class: "body" }, g);
      svg("circle", { cx: x - 52, cy: y, r: 4, class: "led" }, g);
      svg("text", { x: x - 42, y: y + 4 }, g).textContent = n.name.length > 12 ? `${n.name.slice(0, 11)}…` : n.name;
      if (n.bare) {                                  // a core or aggregate of sites this user does not see: name and links only
        g.addEventListener("pointerenter", () => show(n.name, BARE_NOTE));
        g.addEventListener("pointerleave", hide);
        g.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); });
        continue;
      }
      burgerAt(g, x + 52, y, n.name, switchItems(n));
      g.addEventListener("pointerenter", () => show(n.name, `${n.site_name} · ${n.host}`, "Click to look at it."));
      g.addEventListener("pointerleave", hide);
      g.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); peek(n.id); });
    }
  }

  // a switch still in its column is reached by a line down the side of the column
  const column = (l) => [[l.a, l.b], [l.b, l.a]].find(([child, above]) => {
    if (auto.rail.get(child) !== above || back[child] || back[above]) return false;
    const c = auto.pos[child], p = auto.pos[above];
    return Math.abs((st.pos[child][0] - st.pos[above][0]) - (c[0] - p[0])) < 3 && Math.abs((st.pos[child][1] - st.pos[above][1]) - (c[1] - p[1])) < 3;
  });
  const columnPath = ([child, above], off = 0) => {
    const c = st.pos[child], p = st.pos[above];
    const edge = c[0] - MAP.w / 2, lane = edge - 46 + off / 3, top = p[1] + MAP.h / 2;
    return { d: `M ${p[0]} ${top} V ${top + 40} H ${lane} V ${c[1]} H ${edge}`, edge, lane };
  };

  // --- arrow keys: walk along the cables -------------------------------------
  // One switch is in the centre, its neighbours around it: towards the core above, away from
  // it below. Left/right choose a link (in port order), up follows it, down goes back.
  let depth = null;
  const depthOf = (id) => {
    if (!depth) {
      depth = new Map();
      const transit = transitRouters(data.nodes, data.links);
      const plain = data.nodes.filter((n) => n.kind !== "router" || transit.has(n.id)), near = neighbourSets(plain.map((n) => n.id), data.links);
      for (const n of data.nodes) if (n.kind === "router" && !transit.has(n.id)) depth.set(n.id, -1);      // above the core, as on the map
      for (const n of plain) {
        if (depth.has(n.id)) continue;
        const group = [...stepsFrom(near, [n.id]).keys()];
        for (const [other, d] of stepsFrom(near, coreOf(group, near))) depth.set(other, d);
      }
    }
    return depth.get(id) || 0;
  };
  const nodeOf = (id) => data.nodes.find((n) => n.id === id);
  const walking = () => (mapWalk && mapWalk.key === key && nodeOf(mapWalk.id) ? mapWalk : null);
  const cables = (id) => data.links.flatMap((l) => (l.a === id ? [{ other: l.b, port: l.a_port, far: l.b_port, blocked: l.blocked, up: l.up }]
    : l.b === id ? [{ other: l.a, port: l.b_port, far: l.a_port, blocked: l.blocked, up: l.up }] : []))
    .filter((c) => c.other !== id && nodeOf(c.other))
    .sort((a, b) => (a.port ?? 1e9) - (b.port ?? 1e9) || nameOf(a.other).localeCompare(nameOf(b.other), undefined, { numeric: true }));

  const redraw = (change) => { const then = mapSpots(); change(); draw(); morph(then); };
  const leave = () => redraw(() => { mapWalk = null; hide(); });
  // from: where we come from; back: select the cable that leads there again
  const enter = (id, from, trail, back) => redraw(() => {
    const list = cables(id);
    // otherwise pre-select a cable that leads further out
    let at = list.findIndex((c) => (back ? c.other === from : c.other !== from && !c.blocked && depthOf(c.other) > depthOf(id)));
    if (at < 0) at = list.findIndex((c) => c.other !== from);
    unpin();
    mapWalk = { key, id, link: Math.max(0, at), trail };
  });

  function drawWalk(walk) {
    // the map itself steps back, as it is
    const [vx, vy, vw, vh] = st.view, list = cables(walk.id);
    const ids = [...new Set(list.map((c) => c.other))], own = depthOf(walk.id);
    const pos = { [walk.id]: [0, 0] }, step = MAP.w + 34, PER = 6;
    const rows = (items, y, way) => items.forEach((id, i) => {
      const row = Math.floor(i / PER), n = Math.min(PER, items.length - row * PER);
      pos[id] = [(i % PER - (n - 1) / 2) * step, y + way * row * 100];
    });
    rows(ids.filter((id) => depthOf(id) < own), -190, -1);
    ids.filter((id) => depthOf(id) === own).forEach((id, i) => { pos[id] = [(i % 2 ? -1 : 1) * (MAP.w + 170 + Math.floor(i / 2) * step), 0]; });
    rows(ids.filter((id) => depthOf(id) > own), 190, 1);
    const wide = Math.max(660, ...Object.values(pos).map((p) => Math.abs(p[0]) + 150));
    const high = Math.max(340, ...Object.values(pos).map((p) => Math.abs(p[1]) + 90));
    const behindIt = svg("g", { class: "backdrop" });
    behindIt.append(...root.childNodes);
    const scale = Math.min(2 * wide / vw, 2 * high / vh);
    behindIt.setAttribute("transform", `scale(${scale}) translate(${-(vx + vw / 2)} ${-(vy + vh / 2)})`);
    for (const g of behindIt.querySelectorAll("[data-node]")) g.removeAttribute("data-node");
    root.append(behindIt);
    root.setAttribute("viewBox", `${-wide} ${-high} ${2 * wide} ${2 * high}`);

    // lighter the higher the spanning tree priority (the lower the number) of the far switch
    const level = (id) => {
      if (!rstpPriority.size) return "lv1";
      const p = rstpPriority.get(id) ?? DEFAULT_PRIORITY;
      return p === 0 ? "lv0" : p <= 8192 ? "lv1" : p < DEFAULT_PRIORITY ? "lv2" : "lv3";
    };
    const layer = svg("g", { class: "walk" }, root), chosen = list[walk.link], seen = new Map(), tags = [];
    list.forEach((c, i) => {
      const [x, y] = pos[c.other], n = seen.get(c.other) || 0;
      seen.set(c.other, n + 1);
      const off = (n % 2 ? 1 : -1) * Math.ceil(n / 2) * 40;
      const points = curve([0, 0], [x, y]).map(([px, py]) => (Math.abs(y) > MAP.h + 20 ? [px + off / 2, py] : [px, py + off / 3]));
      const path = svg("path", { d: `M ${points[0]} C ${points[1]} ${points[2]} ${points[3]}`,
        class: `wire ${level(c.other)}${c.blocked ? " stp-blocked" : ""}${c.up ? "" : " gone"}${i === walk.link ? " lit" : ""}` }, layer);
      const tag = y ? [x + off, y - Math.sign(y) * (MAP.h / 2 + (y < 0 ? 11 : 0))] : [x - Math.sign(x) * MAP.w / 2, y + off / 2];
      tags.push([tag, c.port, i === walk.link]);
      if (i === walk.link) layer.append(path);
    });
    const box = (n, [x, y], cls, size) => {
      const g = svg("g", { class: `switch-node ${n.state} ${cls}`, "data-node": n.id }, layer);
      const w = MAP.w * size, h = MAP.h * size;
      svg("rect", { x: x - w / 2, y: y - h / 2, width: w, height: h, rx: 9 * size, class: "body" }, g);
      svg("circle", { cx: x - w / 2 + 16 * size, cy: y - 8 * size, r: 5 * size, class: "led" }, g);
      const title = svg("text", { x: x - w / 2 + 28 * size, y: y - 3 * size, class: "title" }, g);
      title.textContent = n.name.length > 17 ? `${n.name.slice(0, 16)}…` : n.name;
      const sub = svg("text", { x: x - w / 2 + 14 * size, y: y + 17 * size, class: "sub" }, g);
      const where = n.priority < DEFAULT_PRIORITY ? `${n.site_name.slice(0, 17)} · STP ${n.priority}` : n.site_name;
      sub.textContent = where.length > 29 ? `${where.slice(0, 28)}…` : where;
      title.style.fontSize = `${14 * size}px`;
      sub.style.fontSize = `${11 * size}px`;
      g.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); openSwitch(n); });
      if (!n.bare) burgerAt(g, x + w / 2 - 16, y - h / 2 + 16, n.name, n.found ? foundItems(n) : switchItems(n));
    };
    for (const id of ids) box(nodeOf(id), pos[id], chosen && chosen.other === id ? "near chosen" : "near", 1);
    box(nodeOf(walk.id), [0, 0], "cursor-node", 1.4);
    for (const [[x, y], port, on] of tags) {
      if (port === null) continue;
      svg("circle", { cx: x, cy: y, r: 13, class: on ? "port-dot on" : "port-dot" }, layer);
      svg("text", { x, y: y + 4, class: "port-no" }, layer).textContent = port;
    }
    pinned = false;
    show(nameOf(walk.id), chosen ? `${chosen.port === null ? "Link" : `Port ${chosen.port}`} → ${nameOf(chosen.other)}`
      + `${chosen.far === null ? "" : ` port ${chosen.far}`} (${walk.link + 1} of ${list.length})`
      + `${chosen.blocked ? " · blocked by spanning tree" : chosen.up ? "" : " · down"}` : "No links to other switches.",
    "← → choose a link · ↑ go there · ↓ back · Enter look · Esc leave");
  }

  const openSwitch = (n) => { if (!n.bare) (n.found ? peek(null, { host: n.host }) : peek(n.id)); };
  const keys = (ev) => {
    if (!root.isConnected) { window.removeEventListener("keydown", keys); return; }
    if (!location.hash.startsWith("#/map") || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey
      || ev.target.closest("input, select, textarea, dialog, [popover]") || document.querySelector("dialog[open], .snap")) return;
    const walk = walking();
    if (ev.key === "Escape" && walk) { leave(); return; }
    if (ev.key === "Enter" && walk && !ev.target.closest("button, a")) { openSwitch(nodeOf(walk.id)); return; }
    if (!ev.key.startsWith("Arrow")) return;
    ev.preventDefault();
    if (!walk) {               // the first press goes to the primary core, or to the top of what is shown
      const rank = (n) => rstpPriority.get(n.id) ?? DEFAULT_PRIORITY;
      const top = [...front()].sort((a, b) => (auto.tier.get(a.id) ?? 9) - (auto.tier.get(b.id) ?? 9) || rank(a) - rank(b) || st.pos[a.id][1] - st.pos[b.id][1])[0];
      if (top) enter(top.id, null, [], false);
      return;
    }
    const list = cables(walk.id);
    if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
      if (list.length) redraw(() => { walk.link = (walk.link + (ev.key === "ArrowLeft" ? -1 : 1) + list.length) % list.length; });
    } else if (ev.key === "ArrowUp") {
      if (list.length) enter(list[walk.link].other, walk.id, [...walk.trail, walk.id].slice(-200), false);
    } else {
      const previous = walk.trail[walk.trail.length - 1] ?? list.find((c) => depthOf(c.other) < depthOf(walk.id))?.other;
      if (previous && nodeOf(previous)) enter(previous, walk.id, walk.trail.slice(0, -1), true);
    }
  };
  window.addEventListener("keydown", keys);

  // sites without any switch, in a row below the rest (all sites only)
  const empty = () => {
    if (site || mapCentre) return [];
    const bare = extra.sites.filter((s) => !s.switches.length && !(s.routers || []).length && !extra.sites.some((c) => c.parent === s.id));
    const all = front().map((n) => st.pos[n.id]);
    const left = all.length ? Math.min(...all.map((p) => p[0])) : 0, below = all.length ? Math.max(...all.map((p) => p[1])) + 150 : 0;
    return bare.map((s, i) => ({ id: s.id, name: data.sites.find((x) => x.id === s.id)?.name || s.name,
      x: left + (i % 6) * 270, y: below + Math.floor(i / 6) * 90 }));
  };

  // every site is framed; where its switches are spread, each group gets a frame of its own
  const frameGroups = () => {
    const sites = new Map();
    for (const n of [...front(), ...devices()]) {
      const node = n.switch ? nodeOf(n.switch) : n;
      if (!node || node.bare || !shown(node) || !st.pos[n.id]) continue;
      if (!sites.has(node.site_id)) sites.set(node.site_id, { name: node.site_name, points: [] });
      sites.get(node.site_id).points.push([...st.pos[n.id], n.id]);
    }
    const others = front().map((n) => [...st.pos[n.id], n.site_id]);
    return [...sites].flatMap(([id, { name, points }]) => {
      const groups = [];
      for (const [x, y, member] of points.sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
        const grown = (g) => [Math.min(g.box[0], x), Math.min(g.box[1], y), Math.max(g.box[2], x), Math.max(g.box[3], y)];
        const clean = ([x1, y1, x2, y2]) => !others.some(([ox, oy, os]) => os !== id && ox > x1 - 100 && ox < x2 + 100 && oy > y1 - 50 && oy < y2 + 40);
        const home = groups.find((g) => clean(grown(g)));
        if (home) { home.box = grown(home); home.ids.push(member); }
        else groups.push({ box: [x, y, x, y], ids: [member] });
      }
      return groups.map((g) => ({ ...g, id, name, whole: groups.length === 1 }));
    });
  };

  function draw() {
    root.replaceChildren();
    if (behind().length) drawBehind();
    // a blocked link carries no VLAN, whatever is set on its ports
    const on = (vlans, silent) => !st.vlan || (!silent && vlans.includes(st.vlan));
    // devices of a maker (asked for by a device list): their switches glow, the others step back
    const markTint = mapMark ? "#7ee787" : null;
    const marked = (n) => !mapMark || mapMark.switches.has(n.id);
    const tint = st.vlan ? lift(color(st.vlan)) : null;      // dark colours are lightened, or they would vanish on the dark map
    const glowing = (tint && `drop-shadow(0 0 5px ${tint}) drop-shadow(0 0 13px ${tint})`) || "";
    const framed = new Set();
    for (const { box: [x1, y1, x2, y2], ids, id, name, whole } of frameGroups()) {
      framed.add(id);
      // a group of a spread site gets a tight frame, so that it does not run into its neighbours
      const [side, head, foot] = whole ? [115, 62, 48] : [MAP.w / 2 + 12, MAP.h / 2 + 24, MAP.h / 2 + 10];
      const box = svg("rect", { x: x1 - side, y: y1 - head, width: x2 - x1 + 2 * side, height: y2 - y1 + head + foot, rx: 14, class: "frame" }, root);
      const members = () => (whole ? siteMembers(id) : ids);
      movable(box, members, null);
      const t = svg("text", { x: x1 - side + (whole ? 15 : 10), y: y1 - head + (whole ? 21 : 16), class: whole ? "frame-name" : "frame-name small" }, root);
      t.textContent = name;
      movable(t, members, () => { location.hash = `#/map/${encodeURIComponent(id)}`; });
    }
    for (const e of empty()) {
      svg("rect", { x: e.x - 115, y: e.y - 36, width: 250, height: 72, rx: 14, class: "frame bare" }, root);
      svg("text", { x: e.x - 100, y: e.y - 10, class: "frame-name" }, root).textContent = e.name.length > 28 ? `${e.name.slice(0, 27)}…` : e.name;
      svg("text", { x: e.x - 100, y: e.y + 16, class: "frame-note" }, root).textContent = "no switches";
    }
    // links between switches; several between the same two are drawn side by side
    const count = new Map(), shifts = dualShifts(st.pos, auto.dual);
    for (const l of data.links) {
      const a = st.pos[l.a], b = st.pos[l.b];
      if (!a || !b || back[l.a] || back[l.b]) continue;
      const key = `${l.a} ${l.b}`, n = count.get(key) || 0;
      count.set(key, n + 1);
      const off = (n % 2 ? 1 : -1) * Math.ceil(n / 2) * 24;
      const lit = on(l.vlans, l.blocked || l.off);
      const g = svg("g", { class: `link${lit && !l.off ? "" : " faded"}${l.up ? "" : " down"}${l.blocked ? " blocked" : ""}${l.declared ? " declared" : ""}` }, root);
      const width = l.speed >= 10000 ? 5 : l.speed >= 1000 ? 3.5 : 2.5;
      let path, ends, middle;
      const run = column(l);
      if (run) {
        const child = run[0], c = st.pos[child];
        const { d, edge, lane } = columnPath(run, off);
        path = d;
        const own = [edge - 11, c[1]], theirs = [lane + 11, c[1]];
        ends = [[l.a_port, l.a === child ? own : theirs], [l.b_port, l.b === child ? own : theirs]];
        middle = [lane, c[1] - 30];
      } else {
        const upright = Math.abs(b[1] - a[1]) > MAP.h + 20, [atA, atB] = upright ? shifts(l) : [0, 0];
        const points = curve(a, b).map(([x, y], i) => (upright ? [x + off + (i < 2 ? atA : atB), y] : [x, y + off]));
        path = `M ${points[0]} C ${points[1]} ${points[2]} ${points[3]}`;
        ends = [[l.a_port, along(points, 0.14)], [l.b_port, along(points, 0.86)]];
        middle = along(points, 0.5 + Math.sign(off) * 0.1);
      }
      if (tint && lit) {
        for (const [more, strength] of [[16, 0.14], [7, 0.32]]) {
          const halo = svg("path", { d: path, class: "glow", "stroke-width": width + more, "stroke-opacity": strength }, g);
          halo.style.stroke = tint;
        }
      }
      const line = svg("path", { d: path, class: st.vlan && lit ? "wire flow" : "wire", "stroke-width": width }, g);
      if (tint && lit) line.style.stroke = tint;
      svg("path", { d: path, class: "grip" }, g);
      for (const [port, [px, py]] of ends) {
        if (port === null) continue;
        svg("circle", { cx: px, cy: py, r: 10, class: "port-dot" }, g);
        svg("text", { x: px, y: py + 4, class: "port-no" }, g).textContent = port;
      }
      const [cx, cy] = middle;
      if (st.speed) {                  // label in the middle, beside a warning sign
        const label = l.up ? speedText(l.speed) || "up" : "down";
        const w = label.length * 8 + 12, mx = cx + (l.mismatch ? 14 + w / 2 : 0), my = cy;
        svg("rect", { x: mx - w / 2, y: my - 10, width: w, height: 20, rx: 10, class: "speed-box" }, g);
        svg("text", { x: mx, y: my + 4, class: "speed-text" }, g).textContent = label;
      }
      if (l.mismatch && st.warn) svg("text", { x: cx, y: cy + 6, class: "warn" }, g).textContent = "⚠";
      const about = () => [
        ...(l.declared ? ["Declared link, set by an administrator: red when one of its two ports has no link."] : []),
        `${nameOf(l.a)}${l.a_port !== null ? ` port ${l.a_port}` : l.a_name ? ` ${l.a_name}` : ""} ↔ ${nameOf(l.b)}${l.b_port !== null ? ` port ${l.b_port}` : ""}`,
        `${l.up ? speedText(l.speed) || "up" : "down"}`,
        ...(l.off ? ["One end is disabled: as last seen."] : []),
        ...(l.blocked ? ["Blocked by spanning tree: no traffic on this link."] : []),
        ...(l.mismatch ? ["⚠ The two ends do not have the same VLAN settings."] : [])];
      g.addEventListener("pointerenter", () => show(...about(), vlanText(l.vlans),
        ...(l.vlans.length > VLANS_SHOWN ? ["Click the link for the list."] : [])));
      g.addEventListener("pointerleave", hide);
      g.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); pin(about(), l.vlans, ev, linkNotes(l)); });
    }
    // end devices
    for (const d of devices()) {
      const [x, y] = st.pos[d.id], sw = st.pos[d.switch];
      if (!sw) continue;
      const lit = on(d.vlans, d.blocked || d.off) && (!mapMark || mapMark.ports.has(`${d.switch}:${d.port}`));
      const g = svg("g", { class: `device${lit && !d.off ? "" : " faded"}${d.up ? "" : " down"}${d.blocked ? " blocked" : ""}` }, root);
      const line = svg("line", { x1: sw[0], y1: sw[1], x2: x, y2: y, class: "stub" }, g);
      if (tint && lit) { line.style.stroke = tint; line.style.filter = `drop-shadow(0 0 4px ${tint})`; }
      svg("rect", { x: x - 54, y: y - 14, width: 108, height: 28, rx: 14 }, g);
      const label = deviceName(d.name);
      const first = d.vlans[0];
      if (first) svg("circle", { cx: x - 40, cy: y, r: 5, fill: color(first) }, g);
      svg("text", { x: x - 2, y: y + 4 }, g).textContent = label.length > 11 ? `${label.slice(0, 10)}…` : label;
      burgerAt(g, x + 40, y, deviceName(d.name), deviceItems(d));
      g.addEventListener("pointerenter", () => show(deviceName(d.name), `${nameOf(d.switch)} port ${d.port}${d.blocked ? " · blocked (STP)" : ""}`, d.address, vlanText(d.vlans)));
      g.addEventListener("pointerleave", hide);
      movable(g, () => [d.id], null);
    }
    // switches on top
    for (const n of front()) {
      const [x, y] = st.pos[n.id];
      const lit = on(n.vlans, n.state === "disabled") && marked(n);
      const away = !lit || n.state === "disabled";
      const tier = auto.tier.get(n.id);
      if (n.kind === "router") {
        const rw = MAP.w / 2, rh = 32;
        const outer = svg("g", { class: `switch-node router-node ${n.state}${away ? " away" : ""}`, "data-node": n.id }, root);
        const g = svg("g", {}, svg("g", { class: "recede" }, outer));
        const box = svg("polygon", { points: `${x},${y - rh} ${x + rw},${y} ${x},${y + rh} ${x - rw},${y}`, class: "body" }, g);
        if (tint && lit) { box.style.stroke = tint; box.style.strokeWidth = "4"; box.style.filter = glowing; }
        else if (markTint && lit) { box.style.stroke = markTint; box.style.strokeWidth = "4"; box.style.filter = `drop-shadow(0 0 5px ${markTint}) drop-shadow(0 0 13px ${markTint})`; }
        if (mapCentre && mapCentre.id === n.id) outer.classList.add("centre");
        const label = n.name.length > 17 ? `${n.name.slice(0, 16)}…` : n.name;
        svg("text", { x, y: y + 5, class: "title", "text-anchor": "middle" }, g).textContent = label;
        const about = n.virtual ? "VRRP/CARP address" : n.state === "disabled" ? "disabled" : framed.has(n.site_id) ? n.model || n.host : n.site_name;
        svg("text", { x, y: y + rh + 16, class: "sub", "text-anchor": "middle" }, g).textContent = about.length > 27 ? `${about.slice(0, 26)}…` : about;
        g.addEventListener("pointerenter", () => show(n.name, `${n.site_name} · ${n.host}`,
          n.state === "disabled" ? "disabled: not polled" : n.model || "no data yet"));
        g.addEventListener("pointerleave", hide);
        if (sel.has(n.id)) g.classList.add("picked");
        movable(g, () => group(n.id), () => { location.hash = `#/switch/${encodeURIComponent(n.id)}`; }, n.id);
        if (!n.bare) burgerAt(g, x + rw - 26, y - rh + 14, n.name, n.found ? foundItems(n) : switchItems(n));
        continue;
      }
      const outer = svg("g", { class: `switch-node ${n.state}${n.bare ? " bare" : ""}${away ? " away" : ""}${tier === 0 ? " core" : tier === 1 ? " agg" : ""}`, "data-node": n.id }, root);
      const g = svg("g", {}, svg("g", { class: "recede" }, outer));
      const box = svg("rect", { x: x - MAP.w / 2, y: y - MAP.h / 2, width: MAP.w, height: MAP.h, rx: 9, class: "body" }, g);
      if (tint && lit) { box.style.stroke = tint; box.style.strokeWidth = "4"; box.style.filter = glowing; }       // the VLAN glows
      else if (markTint && lit) { box.style.stroke = markTint; box.style.strokeWidth = "4"; box.style.filter = `drop-shadow(0 0 5px ${markTint}) drop-shadow(0 0 13px ${markTint})`; }
      svg("circle", { cx: x - MAP.w / 2 + 16, cy: y - 8, r: 5, class: "led" }, g);
      svg("text", { x: x - MAP.w / 2 + 28, y: y - 3, class: "title" }, g).textContent = n.name.length > 17 ? `${n.name.slice(0, 16)}…` : n.name;
      if (n.other) outer.classList.add("other");
      if (n.found) outer.classList.add("found");
      const about = n.bare ? "" : n.found ? `${n.other ? "not a switch" : "not added"} · ${n.host}` : n.state === "disabled" ? "disabled"
        : framed.has(n.site_id) ? n.model || n.host : n.site_name;
      svg("text", { x: x - MAP.w / 2 + 14, y: y + 17, class: "sub" }, g).textContent = about.length > 27 ? `${about.slice(0, 26)}…` : about;
      if (mapCentre && mapCentre.id === n.id) outer.classList.add("centre");
      if (n.problems?.length) svg("text", { x: x + MAP.w / 2 - 16, y: y + 19, class: "node-hw" }, g).textContent = "⚠";
      if (n.also?.length) svg("text", { x: x + MAP.w / 2 - (n.problems?.length ? 36 : 16), y: y + 19, class: "node-also" }, g).textContent = "⇄";
      if (n.bare) {
        g.addEventListener("pointerenter", () => show(n.name, BARE_NOTE));
        g.addEventListener("pointerleave", hide);
        movable(g, () => group(n.id), null, n.id);
        continue;
      }
      g.addEventListener("pointerenter", () => show(n.name, `${n.site_name} · ${n.host}`, n.found ? (n.other ? "discovered, not a switch" : "discovered, not added to a site")
        : n.state === "disabled" ? "disabled: not polled" : n.model || "no data yet", ...(n.found ? [] : [vlanText(n.vlans)]),
        ...(n.also?.length ? [`⇄ also in ${n.also.join(", ")}`] : []), ...(n.problems || []).map((p) => `⚠ ${p}`)));
      g.addEventListener("pointerleave", hide);
      if (sel.has(n.id)) outer.classList.add("picked");
      movable(g, () => group(n.id), () => openSwitch(n), n.id);
      burgerAt(g, x + MAP.w / 2 - 16, y - 9, n.name, n.found ? foundItems(n) : switchItems(n));
    }
    const walk = walking();
    if (walk) drawWalk(walk); else if (st.view) root.setAttribute("viewBox", st.view.join(" "));
  }

  // pan with the background (one finger or the mouse), pinch with two fingers, zoom with the wheel or the buttons
  root.style.touchAction = "none";
  const touches = new Map();
  let pinch = null;
  // a rectangle on the background chooses the devices inside it
  const lasso = (ev) => {
    const from = point(ev), box = svg("rect", { class: "lasso", x: from.x, y: from.y, width: 0, height: 0 }, root);
    const move = (e) => {
      const now = point(e);
      box.setAttribute("x", Math.min(from.x, now.x)); box.setAttribute("y", Math.min(from.y, now.y));
      box.setAttribute("width", Math.abs(now.x - from.x)); box.setAttribute("height", Math.abs(now.y - from.y));
    };
    const end = (e) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      const now = point(e), lo = [Math.min(from.x, now.x), Math.min(from.y, now.y)], hi = [Math.max(from.x, now.x), Math.max(from.y, now.y)];
      box.remove();
      sel.clear();
      for (const n of front()) {
        const at = st.pos[n.id];
        if (at && at[0] >= lo[0] && at[0] <= hi[0] && at[1] >= lo[1] && at[1] <= hi[1]) sel.add(n.id);
      }
      msg.textContent = sel.size ? `${sel.size} chosen: drag one of them to move all. Esc clears.` : "";
      draw();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  };
  const clearChoice = (e) => {
    if (!wrap.isConnected) { window.removeEventListener("keydown", clearChoice); return; }
    if (e.key === "Escape" && sel.size) { sel.clear(); msg.textContent = ""; draw(); }
  };
  window.addEventListener("keydown", clearChoice);
  root.addEventListener("pointerdown", (ev) => {
    if (ev.button > 1) return;
    ev.preventDefault();
    if (walking()) { leave(); return; }
    unpin();
    if ((ev.altKey || selectMode)) { lasso(ev); return; }
    if (sel.size) { sel.clear(); later(draw); }
    touches.set(ev.pointerId, [ev.clientX, ev.clientY]);
    if (touches.size > 1) return;                            // the first finger already pans: the second turns it into a pinch
    const scale = 1 / root.getScreenCTM().a, from = [...st.view];
    const move = (e) => {
      if (touches.has(e.pointerId)) touches.set(e.pointerId, [e.clientX, e.clientY]);
      if (touches.size >= 2) { pinching(); return; }
      pinch = null;
      st.view = [from[0] - (e.clientX - ev.clientX) * scale, from[1] - (e.clientY - ev.clientY) * scale, from[2], from[3]]; later(applyView);
    };
    const end = (e) => {
      touches.delete(e.pointerId);
      if (e.pointerId !== ev.pointerId && touches.size) return;     // the other finger left: keep going with the first
      touches.clear(); pinch = null;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });
  const pinching = () => {
    const [p, q] = [...touches.values()];
    const dist = Math.hypot(p[0] - q[0], p[1] - q[1]) || 1, mid = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
    if (!pinch) {
      const m = root.getScreenCTM(), v = [...st.view], edge = [m.e + m.a * v[0], m.f + m.d * v[1]];
      pinch = { dist, v, unit: 1 / m.a, edge, at: [v[0] + (mid[0] - edge[0]) / m.a, v[1] + (mid[1] - edge[1]) / m.d] };
      return;
    }
    const factor = Math.min(Math.max(pinch.dist / dist, 0.05), 20), [x, y, w, h] = pinch.v;
    if (w * factor < 300 || w * factor > 80000) return;
    const unit = pinch.unit * factor;
    st.view = [pinch.at[0] - (mid[0] - pinch.edge[0]) * unit, pinch.at[1] - (mid[1] - pinch.edge[1]) * unit, w * factor, h * factor];
    later(applyView);
  };
  const zoom = (factor, at) => {
    if (walking()) { leave(); return; }
    const [x, y, w, h] = st.view;
    if ((factor < 1 && w < 300) || (factor > 1 && w > 80000)) return;
    const cx = at ? at.x : x + w / 2, cy = at ? at.y : y + h / 2;
    st.view = [cx - (cx - x) * factor, cy - (cy - y) * factor, w * factor, h * factor];
    busy();
    applyView();
  };
  root.addEventListener("wheel", (ev) => { ev.preventDefault(); zoom(ev.deltaY > 0 ? 1.12 : 1 / 1.12, point(ev)); }, { passive: false });

  const msg = el("span", { class: "muted" });
  const button = (label, onclick, primary, title) => el("button", { class: primary ? "btn primary" : "btn light", type: "button", onclick, ...(title ? { title } : {}) }, label);
  // centred on a switch only a part is shown: the list says so, and "All sites" leads back
  const toSites = (ids) => {
    mapCentre = null; mapWalk = null;
    const hash = ids.length ? `#/map/${ids.map(encodeURIComponent).join(",")}` : "#/map";
    if (location.hash === hash) renderMap(full, chosen, extra); else location.hash = hash;
  };
  const siteName = (id) => data.sites.find((s) => s.id === id)?.name || id;
  const shownNames = chosen.map(siteName).join(" + ");
  const scopeText = mapCentre ? `Around ${nameOf(mapCentre.id)}` : chosen.length > 2 ? `${chosen.length} sites` : shownNames || "All sites";
  const chooseSites = (ev) => openMenu(ev, "Show on the map", (menu) => {
    const boxes = data.sites.map((s) => {
      const box = el("input", { type: "checkbox", value: s.id });
      box.checked = !mapCentre && chosen.includes(s.id);
      return box;
    });
    menu.append(el("button", { type: "button", onclick: () => { menu.hidePopover(); toSites([]); } }, "All sites"), el("hr"),
      el("div", { class: "site-choice" }, ...boxes.map((box, i) => el("label", {}, box, ` ${data.sites[i].name}`))),
      el("hr"), el("button", { type: "button", class: "apply", onclick: () => { menu.hidePopover(); toSites(boxes.filter((b) => b.checked).map((b) => b.value)); } }, "Show the chosen"));
  });
  const scopeButton = el("button", { type: "button", class: "pick scope", "aria-label": "Sites on the map", title: shownNames || "All sites",
    onclick: (ev) => chooseSites({ clientX: ev.currentTarget.getBoundingClientRect().left, clientY: ev.currentTarget.getBoundingClientRect().bottom + 4 }) }, `${scopeText} ▾`);
  const used = [...new Set([...data.nodes.flatMap((n) => n.vlans), ...(st.vlan ? [st.vlan] : [])])].sort((a, b) => a - b);   // the chosen one stays listed, also where no switch has it
  const vlanSelect = el("select", { class: "pick", "aria-label": "Highlight VLAN", onchange: (e) => { const then = mapSpots(); st.vlan = Number(e.target.value) || null; mapPick = st.vlan; draw(); morph(then); } },
    el("option", { value: "" }, "Highlight a VLAN …"), ...used.map((v) => el("option", { value: String(v) }, vlanName(v, data.vlan_names))));
  vlanSelect.value = used.includes(st.vlan) ? String(st.vlan) : "";
  const check = el("input", { type: "checkbox", onchange: (e) => { st.devices = e.target.checked; st.pos = {}; place(); fit(); draw(); } });
  check.checked = st.devices;
  const coreCheck = el("input", { type: "checkbox", onchange: (e) => { redraw(() => { mapWalk = null; st.core = e.target.checked; st.pos = {}; saved.positions = {}; place(); fit(); }); } });
  coreCheck.checked = st.core;
  const routerCheck = el("input", { type: "checkbox", onchange: (e) => redraw(() => {
    mapWalk = null; st.routers = e.target.checked;
    for (const n of data.nodes) if (hiddenRouter(n)) delete st.pos[n.id];      // their cables go with them; saved places stay
    place(); fit();
  }) });
  routerCheck.checked = st.routers;
  const virtualCheck = el("input", { type: "checkbox", onchange: (e) => redraw(() => { mapWalk = null; st.virtual = e.target.checked; }) });
  const speedCheck = el("input", { type: "checkbox", onchange: (e) => { st.speed = e.target.checked; draw(); } });
  speedCheck.checked = st.speed;
  const mismatches = data.links.filter((l) => l.mismatch).length;
  const warnCheck = el("input", { type: "checkbox", onchange: (e) => { st.warn = e.target.checked; summary(); draw(); } });
  warnCheck.checked = st.warn;
  const save = async () => {
    const keep = new Set([...data.nodes, ...data.devices].map((n) => n.id));
    const positions = Object.fromEntries(Object.entries({ ...(saved.positions || {}), ...st.pos }).filter(([id]) => keep.has(id)));
    try {
      await api("/api/layout", { method: "POST", body: JSON.stringify({ site: chosen[0] || "", more: chosen.slice(1), positions, view: st.view.map(Math.round), core: st.core, routers: st.routers, devices: st.devices, speed: st.speed, warn: st.warn, vlan: st.vlan }) });
      saved.positions = positions; full.layout_own = true; mapMoved = false; msg.textContent = "Saved for you.";
    } catch (e) { msg.textContent = e.message; }
  };
  // back to the default: fresh arrangement, everything shown, nothing selected or highlighted
  const tidy = () => {
    mapWalk = null; unpin(); mapMoved = false;
    if (mapCentre) {
      mapCentre = null; mapKept = null;
      renderMap({ ...full, layout: null }, chosen, extra);
      return;
    }
    const then = mapSpots();
    st.pos = {}; st.vlan = null; mapPick = null; saved.positions = {}; vlanSelect.value = "";
    place(); fit(); draw(); morph(then);
    msg.textContent = "Default arrangement.";
  };
  const wrap = el("div", { class: "map-wrap" }, root, info);
  const fill_window = () => {                    // the map takes the rest of the window
    if (!wrap.isConnected) { window.removeEventListener("resize", fill_window); return; }
    const top = wrap.getBoundingClientRect().top + window.scrollY;
    const inWindow = document.body.classList.contains("welcome");        // the window after signing in
    const rest = inWindow ? Math.max(260, $("#sites").getBoundingClientRect().bottom - wrap.getBoundingClientRect().top - 16)
      : Math.max(460, window.innerHeight - top - 26);
    root.style.height = document.fullscreenElement === wrap ? "100vh" : `${rest}px`;
  };
  const fullScreen = () => (document.fullscreenElement ? document.exitFullscreen() : wrap.requestFullscreen());
  wrap.addEventListener("fullscreenchange", () => { fill_window(); fit(); draw(); });
  let look = 0, lookAt = null;
  wrap.addEventListener("pointermove", (ev) => {      // looking around: the room behind shifts a little (once per frame)
    if (ev.buttons || ev.pointerType === "touch" || calm()) return;
    lookAt = ev;
    if (look) return;
    look = requestAnimationFrame(() => {
      look = 0;
      const layer = root.querySelector(".depth");
      if (!layer || !lookAt) return;
      const r = wrap.getBoundingClientRect();
      layer.style.transform = `translate(${((lookAt.clientX - r.x) / r.width - 0.5) * -46}px, ${((lookAt.clientY - r.y) / r.height - 0.5) * -30}px)`;
    });
  });
  const reset = async () => {
    if (!full.layout_own && !(me.admin && full.layout)) { msg.textContent = "You have no saved view of this map."; return; }
    if (!window.confirm(full.layout_own ? "Remove your saved view of this map?" : "Remove the view of this map that was saved for everyone?")) return;
    try { await api(`/api/layout?${siteQuery(chosen)}`, { method: "DELETE" }); mapKept = null; mapMoved = false; await render(); }
    catch (e) { msg.textContent = e.message; }
  };

  place();
  if (st.view) applyView(); else fit();
  draw();
  const notes = el("span", {});
  const summary = () => {
    const waiting = data.nodes.filter((n) => n.found).length;
    const bare = data.nodes.filter((n) => n.bare).length;
    const switchCount = data.nodes.filter((n) => !n.bare && !n.found && n.kind !== "router").length - waiting;
    const routerCount = data.nodes.filter((n) => n.kind === "router").length;
    const parts = [`${switchCount} switch${switchCount === 1 ? "" : "es"}`,
      ...(routerCount ? [`${routerCount} router${routerCount === 1 ? "" : "s"}`] : []),
      ...(bare ? [`${bare} joining switch${bare === 1 ? "" : "es"} of other sites (name only)`] : []),
      `${data.links.length} links`, ...(waiting ? [`${waiting} found, not added (dashed)`] : [])];
    const blocked = data.links.filter((l) => l.blocked).length;
    if (blocked) parts.push(`${blocked} blocked by spanning tree (dashed)`);
    if (mismatches) parts.push(st.warn ? "⚠ = VLAN settings differ between the ends" : `${mismatches} with differing VLAN settings`);
    notes.textContent = data.links.length ? parts.join(" · ") : "No links between switches found: they appear when LLDP on one switch names another one here.";
  };
  summary();
  const centreSelect = el("select", { class: "pick", "aria-label": "Centre switch", onchange: (e) => centreOn(e.target.value || null) },
    el("option", { value: "" }, "Centre on …"), ...centreGroups([...full.nodes].filter((n) => !n.bare)));
  centreSelect.value = mapCentre ? mapCentre.id : "";
  const hopButton = (label, text, hops, off) => {
    const b = el("button", { class: "btn light", type: "button", "aria-label": label, onclick: () => setHops(hops) }, text);
    b.disabled = off;
    return b;
  };
  const hops = mapCentre ? el("span", { class: "hops" }, "Hops", hopButton("One hop less", "−", mapCentre.hops - 1, mapCentre.hops <= 0),
    el("b", {}, String(mapCentre.hops)), hopButton("One hop more", "+", mapCentre.hops + 1, mapCentre.hops >= MAX_HOPS)) : null;
  const discoverShown = () => (mapCentre ? explore("Discover neighbours of what is shown", { nodes: data.nodes.map((n) => n.id).slice(0, 200) })
    : chosen.length > 1 ? explore(`Discover neighbours: ${shownNames}`, { nodes: front().map((n) => n.id).slice(0, 200) })
    : explore(`Discover neighbours: ${shownNames || "all sites"}`, { site }));
  // Two rows that never rearrange: what does not apply is greyed out, not taken away
  coreCheck.disabled = !(site && spine.size);
  const selectButton = button("Select", () => {
    selectMode = !selectMode;
    selectButton.classList.toggle("primary", selectMode); selectButton.classList.toggle("light", !selectMode);
    root.style.cursor = selectMode ? "crosshair" : "";
  }, false, "Draw a rectangle round several devices to move them together (also: hold Alt, on a Mac Option, and drag; Ctrl-click adds one)");
  const saving = [button("Forget layout", reset, false, "Delete your saved layout of this map (asks first); the map then shows the default arrangement"),
    button("Save view", save, true, "Keep the current positions and zoom as your layout of this map")];
  for (const b of saving) b.disabled = !!mapCentre;
  const help = `${data.links.length ? "." : ""} Drag to arrange, drag the background to move, scroll to zoom, click a switch to open it. Alt/Option-drag selects several.`;
  const about = el("p", { class: "muted map-about" }, notes, help);
  about.title = `${notes.textContent}${help}`;
  $("#sites").replaceChildren(
    el("div", { class: "toolbar map-bar" }, el("h1", {}, "Map"), el("a", { class: "nlink", href: "#/" }, "← Sites"),
      mapFrom ? el("a", { class: "nlink", href: mapFrom.hash, title: "Back to the list, with its filters" }, `← ${mapFrom.text}`) : null,
      mapMark ? el("span", { class: "mark-note", title: "Switches with devices of this vendor glow; the others step back" }, `Highlighted: ${mapMark.name}`,
        el("button", { type: "button", class: "btn light", "aria-label": "Remove the highlight", onclick: () => { mapMark = null; renderMap(full, chosen, extra); } }, "✕")) : null, scopeButton, centreSelect, vlanSelect,
      el("label", { class: coreCheck.disabled ? "check off" : "check", title: "In the map of a site: show the core switches and the way to them" }, coreCheck, " Show core"),
      data.nodes.some((n) => n.kind === "router") ? el("label", { class: "check", title: "Routers and firewalls" }, routerCheck, " Routers") : null,
      data.nodes.some((n) => n.virtual) ? el("label", { class: "check", title: "Entries added at a shared VRRP or CARP address: not a device of their own" }, virtualCheck, " VRRP/CARP addresses") : null,
      el("label", { class: "check" }, check, " End devices"), me.admin ? fadeOthersCheck() : null, el("label", { class: "check" }, speedCheck, " Link speed"),
      el("label", { class: "check", title: "Mark links whose two ends have different VLAN settings" }, warnCheck, " ⚠ VLAN mismatches")),
    el("div", { class: "toolbar map-bar" }, me.can_discover ? button("Discover neighbours", discoverShown) : null,
      button("−", () => zoom(1.25), false, "Zoom out"), button("+", () => zoom(0.8), false, "Zoom in"),
      button("Fit", () => redraw(() => { mapWalk = null; hide(); fit(); }), false, "Zoom so that everything is in the window; nothing moves"),
      button("All sites", () => { if (mapCentre || chosen.length) toSites([]); else tidy(); }, false, "Back to the map of all sites you may see, in the default arrangement, fitted to the window"),
      selectButton,
      button("Tidy up", tidy, false, "Back to the default arrangement: devices you moved and the chosen centre are dropped; saved layouts stay"),
      button("Snapshot", () => snapMap(wrap, root, `map-${mapCentre ? nameOf(mapCentre.id) : shownNames || "all sites"}`), false, "Save the map as a picture"),
      button("Full screen", fullScreen, false, "Show the map on the whole screen"), ...saving, viewsControl(
        () => ({ hash: /^#\/map(\/|$)/.test(location.hash) ? location.hash : "#/map", centre: mapCentre ? { id: mapCentre.id, hops: mapCentre.hops } : null,
          vlan: st.vlan ? Number(st.vlan) : null, core: !!st.core, routers: !!st.routers, devices: !!st.devices, speed: !!st.speed, warn: !!st.warn,
          box: st.view ? st.view.map(Number) : null }),
        (v) => {
          mapCentre = v.centre ? { id: v.centre.id, hops: v.centre.hops } : null;
          mapPick = v.vlan || null;
          mapPending = { toggles: { core: v.core, routers: v.routers, devices: v.devices, speed: v.speed, warn: v.warn }, vlan: v.vlan || null, view: v.box || null };
          mapKept = null;
          if (location.hash === v.hash) renderMap(full, chosen, extra); else location.hash = v.hash;
        }), hops, msg),
    about, wrap);
  fill_window();
  window.addEventListener("resize", fill_window);
  morph(was);
}
