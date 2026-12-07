// Topology map. Same rules as app.js: device text only as text nodes, no inline styles.
"use strict";

const MAP = { w: 180, h: 56, dx: 240, dy: 150, rx: 340, ry: 190 };

// pack boxes {w, h, pos} left to right, wrapping into rows; returns them merged into one box
function packBoxes(boxes, gapX, gapY) {
  const pos = {};
  let left = 0, top = 0, row = 0, width = 0;
  for (const b of boxes) {
    if (left && left + b.w > 2600) { left = 0; top += row + gapY; row = 0; }
    for (const [id, [x, y]] of Object.entries(b.pos)) pos[id] = [x + left, y + top];
    left += b.w; width = Math.max(width, left); left += gapX; row = Math.max(row, b.h);
  }
  return { w: width, h: top + row, pos };
}

// One connected group of switches. A star (3 or more neighbours at the centre) is spread
// around its centre, further levels outwards; chains, pairs and rings go top down.
// End devices of a switch form one block that gets its own place, clear of the links.
// "ghost:" entries stand for links to other sites and keep a lane free for them; facing =
// { id, angle } turns the group so that this ghost points towards the site it stands for.
function layoutGroup(root, tree, perSwitch, facing) {
  const size = {}, kids = {}, at = {};
  const add = (id) => {
    size[id] = [MAP.w, MAP.h];
    kids[id] = [...(tree.get(id) || [])];
    kids[id].forEach(add);
    const n = (perSwitch.get(id) || []).length;
    if (n) { const b = `block:${id}`; size[b] = [232, 28 + (Math.ceil(n / 2) - 1) * 36]; kids[b] = []; kids[id].push(b); }
  };
  add(root);
  const ids = Object.keys(size);
  if ((tree.get(root) || []).length >= 3) {
    const weight = (id) => kids[id].reduce((s, k) => s + weight(k), 0) || 1;
    const polar = {};
    const spread = (id, from, to, depth) => {
      polar[id] = [depth, (from + to) / 2];
      const total = kids[id].reduce((s, k) => s + weight(k), 0);
      for (const k of kids[id]) { const part = (to - from) * weight(k) / total; spread(k, from, from + part, depth + 1); from += part; }
    };
    const first = Math.PI * weight(kids[root][0]) / weight(root);      // first member straight up
    spread(root, -Math.PI / 2 - first, 1.5 * Math.PI - first, 0);
    if (facing && polar[facing.id]) {
      const turn = facing.angle - polar[facing.id][1];
      for (const id of ids) polar[id][1] += turn;
    }
    // ring by ring, each only as wide as needed; big rings alternate between two radii.
    // The flatter shape suits wide screens.
    const rings = [];
    for (const id of ids) (rings[polar[id][0]] = rings[polar[id][0]] || []).push(id);
    const hits = (a, b) => Math.abs(at[a][0] - at[b][0]) < (size[a][0] + size[b][0]) / 2 + 30 &&
      Math.abs(at[a][1] - at[b][1]) < (size[a][1] + size[b][1]) / 2 + 30;
    at[root] = [0, 0];
    const done = [root];
    let inner = 0;
    for (const ring of rings.slice(1)) {
      ring.sort((a, b) => polar[a][1] - polar[b][1]);
      const stagger = ring.length > 9 ? 1.6 : 1;
      let r = inner ? inner + 0.6 : 1;
      for (let tries = 0; tries < 80; tries++, r *= 1.07) {
        ring.forEach((id, i) => {
          const far = r * (i % 2 ? stagger : 1), angle = polar[id][1];
          at[id] = [Math.cos(angle) * far * MAP.rx, Math.sin(angle) * far * MAP.ry];
        });
        if (!ring.some((a, i) => done.some((b) => hits(a, b)) || ring.slice(i + 1).some((b) => hits(a, b)))) break;
      }
      done.push(...ring);
      inner = r * stagger;
    }
  } else {
    const levels = [];
    const level = (id, depth, side) => {
      (levels[depth] = levels[depth] || []).push([id, side]);
      (tree.get(id) || []).forEach((k, i) => level(k, depth + 1, depth ? side : i ? 1 : -1));
    };
    level(root, 0, 1);
    let y = 0;
    for (const row of levels) {
      let tall = 0;
      row.forEach(([id, side], i) => {
        const x = (i - (row.length - 1) / 2) * MAP.dx * (size[`block:${id}`] ? 2.4 : 1);
        const block = size[`block:${id}`];
        const drop = block ? Math.max(0, block[1] - MAP.h) / 2 : 0;
        at[id] = [x, y + drop];
        if (block) at[`block:${id}`] = [x + (row.length > 1 ? side : 1) * 270, y + drop];     // beside, not on the link
        tall = Math.max(tall, drop * 2);
      });
      y += MAP.dy + tall;
    }
  }
  if ((tree.get(root) || []).length < 3 && facing && Math.sin(facing.angle) > 0.3) {
    for (const id of ids) at[id][1] = -at[id][1];       // the other site is below: grow upwards
  }
  const x0 = Math.min(...ids.map((id) => at[id][0] - size[id][0] / 2)), y0 = Math.min(...ids.map((id) => at[id][1] - size[id][1] / 2));
  const pos = {};
  for (const id of ids) {
    const x = at[id][0] - x0, y = at[id][1] - y0;
    if (!id.startsWith("block:")) { pos[id] = [x, y]; continue; }
    const list = perSwitch.get(id.slice(6)), top = y - (Math.ceil(list.length / 2) - 1) * 18;
    list.forEach((d, i) => { pos[d.id] = [x + (i % 2 ? 58 : -58), top + Math.floor(i / 2) * 36]; });
  }
  return { w: Math.max(...ids.map((id) => at[id][0] + size[id][0] / 2)) - x0,
    h: Math.max(...ids.map((id) => at[id][1] + size[id][1] / 2)) - y0, pos };
}

// One site: its connected groups, each around its best connected switch. out = links leaving
// the site as [switch, ghost id]; back = { id, angle } for the link to the site it hangs off.
function layoutSite(ids, links, perSwitch, out, back) {
  const mine = new Set(ids), todo = new Set(ids), groups = [];
  const degree = (id) => links.get(id).size;
  for (const root of [...ids].sort((a, b) => degree(b) - degree(a))) {
    if (!todo.delete(root)) continue;
    const tree = new Map(), queue = [root];
    const child = (id, other) => tree.set(id, [...(tree.get(id) || []), other]);
    for (const id of queue) {
      for (const other of links.get(id)) if (mine.has(other) && todo.delete(other)) { child(id, other); queue.push(other); }
      for (const [from, ghost] of out) if (from === id) child(id, ghost);
    }
    groups.push(layoutGroup(root, tree, perSwitch, back));
  }
  return packBoxes(groups, 90, 100);
}

// does the line a-b run behind the switch box at p?
function behind(a, b, p) {
  const dx = b[0] - a[0], dy = b[1] - a[1];
  let from = 0, to = 1;
  for (const [start, d, mid, half] of [[a[0], dx, p[0], MAP.w / 2 + 8], [a[1], dy, p[1], MAP.h / 2 + 8]]) {
    if (!d) { if (Math.abs(start - mid) > half) return false; continue; }
    const t1 = (mid - half - start) / d, t2 = (mid + half - start) / d;
    from = Math.max(from, Math.min(t1, t2)); to = Math.min(to, Math.max(t1, t2));
  }
  return from < to;
}

// Sites linked to each other spread around the best connected one; unrelated ones side by side.
function autoLayout(data, withDevices) {
  const links = new Map(data.nodes.map((n) => [n.id, new Set()]));
  for (const l of data.links) if (links.has(l.a) && links.has(l.b)) { links.get(l.a).add(l.b); links.get(l.b).add(l.a); }
  const perSwitch = new Map();
  if (withDevices) for (const d of data.devices) perSwitch.set(d.switch, [...(perSwitch.get(d.switch) || []), d]);
  const sites = new Map(), siteOf = new Map(data.nodes.map((n) => [n.id, n.site_id]));
  for (const n of data.nodes) sites.set(n.site_id, [...(sites.get(n.site_id) || []), n.id]);
  const busiest = (ids) => Math.max(...ids.map((id) => links.get(id).size));
  const placed = new Set(), clusters = [];
  for (const first of [...sites.keys()].sort((a, b) => busiest(sites.get(b)) - busiest(sites.get(a)))) {
    if (placed.has(first)) continue;
    placed.add(first);
    // which site hangs off which, through which two switches
    const queue = [{ site: first }];
    for (const entry of queue) {
      entry.out = [];
      for (const id of sites.get(entry.site)) for (const other of links.get(id)) {
        const site = siteOf.get(other);
        if (site === entry.site || placed.has(site)) continue;
        placed.add(site);
        const next = { site, parent: entry, from: id, to: other };
        entry.out.push([id, `ghost:${site}`]);
        queue.push(next);
      }
    }
    const pos = {}, frames = [];
    const frame = (p) => {                    // as drawn around a site, plus some air
      const real = Object.keys(p).filter((id) => !id.startsWith("ghost:"));
      const xs = real.map((id) => p[id][0]), ys = real.map((id) => p[id][1]);
      return [Math.min(...xs) - 145, Math.min(...ys) - 92, Math.max(...xs) + 145, Math.max(...ys) + 78];
    };
    for (const entry of queue) {
      const out = [...entry.out];
      let back = null, dir = null;
      if (entry.parent) {
        const a = entry.parent.pos[entry.from], g = entry.parent.pos[`ghost:${entry.site}`];
        const len = Math.hypot(g[0] - a[0], g[1] - a[1]) || 1;
        dir = [(g[0] - a[0]) / len, (g[1] - a[1]) / len];
        back = { id: "ghost:back", angle: Math.atan2(-dir[1], -dir[0]) };
        out.push([entry.to, back.id]);
      }
      const box = layoutSite(sites.get(entry.site), links, perSwitch, out, back);
      let shift = [0, 0];
      if (entry.parent) {
        // away from the parent until the frame is free; turned a little if the link would run behind a box
        const a = entry.parent.pos[entry.from], aim = Math.atan2(dir[1], dir[0]);
        let free = null;
        search: for (let d = 300; d < 6000; d += 60) {
          for (const turn of [0, 0.12, -0.12, 0.25, -0.25, 0.4, -0.4]) {
            const to = [a[0] + Math.cos(aim + turn) * d, a[1] + Math.sin(aim + turn) * d];
            shift = [to[0] - box.pos[entry.to][0], to[1] - box.pos[entry.to][1]];
            const f = frame(box.pos).map((v, i) => v + shift[i % 2]);
            if (frames.some((o) => f[0] < o[2] && o[0] < f[2] && f[1] < o[3] && o[1] < f[3])) continue;
            free = free || shift;
            const own = Object.entries(box.pos).filter(([id]) => id !== entry.to && !id.startsWith("ghost:"))
              .map(([, [x, y]]) => [x + shift[0], y + shift[1]]);
            const others = Object.entries(pos).filter(([id]) => id !== entry.from).map(([, p]) => p);
            if (![...own, ...others].some((p) => behind(a, to, p))) { free = shift; break search; }
          }
          if (free && d > 3000) break;
        }
        shift = free || shift;
      }
      entry.pos = Object.fromEntries(Object.entries(box.pos).map(([id, [x, y]]) => [id, [x + shift[0], y + shift[1]]]));
      frames.push(frame(entry.pos));
      for (const [id, p] of Object.entries(entry.pos)) if (!id.startsWith("ghost:")) pos[id] = p;
    }
    const x0 = Math.min(...Object.values(pos).map((p) => p[0])), y0 = Math.min(...Object.values(pos).map((p) => p[1]));
    for (const id of Object.keys(pos)) pos[id] = [Math.round(pos[id][0] - x0), Math.round(pos[id][1] - y0)];
    clusters.push({ w: Math.max(...Object.values(pos).map((p) => p[0])), h: Math.max(...Object.values(pos).map((p) => p[1])), pos });
  }
  return packBoxes(clusters, 260, 200).pos;
}

const MAX_HOPS = 5;
let mapCentre = null;          // { id, hops }: show only what is this near to one switch
let mapKept = null;            // positions and area, so that a redraw does not reshuffle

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

function renderMap(full, site, extra) {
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
  const saved = data.layout || {};
  const st = { devices: !!saved.devices, speed: !!saved.speed, warn: !!saved.warn, vlan: mapVlan || saved.vlan || null, pos: {}, view: saved.view || null };
  mapVlan = null;
  const key = `${site}|${mapCentre ? `${mapCentre.id}|${mapCentre.hops}` : ""}`;
  const shownIds = data.nodes.map((n) => n.id).sort().join(" ");
  const kept = mapKept && mapKept.key === key ? mapKept : null;
  if (kept) {
    for (const id of Object.keys(kept.pos)) st.pos[id] = [...kept.pos[id]];
    Object.assign(st, kept.toggles);
    st.view = kept.nodes === shownIds ? kept.view : null;      // something new: fit it all in
  }
  const root = svg("svg", { class: "map", role: "img", "aria-label": "Topology map" });
  const info = el("div", { class: "map-info", hidden: "" });
  const speedText = (s) => (!s ? "" : s >= 1000 ? `${s / 1000}G` : `${s}M`);
  // many VLANs stay folded: only their number, until the list is asked for
  const vlanText = (ids) => (ids.length > VLANS_SHOWN ? `${ids.length} VLANs`
    : `VLANs: ${ids.map((v) => vlanName(v, data.vlan_names)).join(", ") || "none"}`);
  const nameOf = (id) => data.nodes.find((n) => n.id === id)?.name || id;
  const devices = () => (st.devices ? data.devices : []);
  const place = () => {                       // saved positions first, the rest automatically
    const auto = mapCentre ? ringLayout(data, mapCentre.id, st.devices) : autoLayout(data, st.devices);
    for (const n of data.nodes) st.pos[n.id] = st.pos[n.id] || (saved.positions || {})[n.id];
    for (const n of data.nodes) {              // new ones: beside the neighbour that has its place
      if (st.pos[n.id]) continue;
      const link = data.links.find((l) => (l.a === n.id && st.pos[l.b] && auto[l.b]) || (l.b === n.id && st.pos[l.a] && auto[l.a]));
      const by = link && (link.a === n.id ? link.b : link.a);
      st.pos[n.id] = by ? [auto[n.id][0] + st.pos[by][0] - auto[by][0], auto[n.id][1] + st.pos[by][1] - auto[by][1]] : [...auto[n.id]];
    }
    for (const d of devices()) {              // devices follow their switch, also if it was moved
      const sw = st.pos[d.switch], was = auto[d.switch];
      if (sw && was) st.pos[d.id] = st.pos[d.id] || (saved.positions || {})[d.id]
        || [auto[d.id][0] + sw[0] - was[0], auto[d.id][1] + sw[1] - was[1]];
    }
  };
  const applyView = () => {
    root.setAttribute("viewBox", st.view.join(" "));
    mapKept = { key, nodes: shownIds, pos: st.pos, view: st.view,
      get toggles() { return { devices: st.devices, speed: st.speed, warn: st.warn, vlan: st.vlan }; } };
  };
  const fit = () => {
    const all = [...data.nodes, ...devices()].map((n) => st.pos[n.id]);
    if (!all.length) { st.view = [0, 0, 800, 500]; return applyView(); }
    const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
    const x = Math.min(...xs) - 160, y = Math.min(...ys) - 110;
    st.view = [x, y, Math.max(Math.max(...xs) + 160 - x, 900), Math.max(Math.max(...ys) + 100 - y, 520)];
    applyView();
  };
  const point = (ev) => new DOMPoint(ev.clientX, ev.clientY).matrixTransform(root.getScreenCTM().inverse());
  let pinned = false;                 // a clicked link keeps its box open
  const fill = (lines) => info.replaceChildren(...lines.map((l, i) => el(i ? "div" : "b", {}, l)));
  const show = (...lines) => { if (pinned) return; fill(lines); info.className = "map-info"; info.hidden = false; };
  const hide = () => { if (!pinned) info.hidden = true; };
  const unpin = () => { pinned = false; info.hidden = true; };
  const pin = (lines, vlans) => {     // box of a clicked link: the VLAN list can be opened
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
    info.append(el("button", { type: "button", class: "close", "aria-label": "Close", onclick: unpin }, "×"));
    info.className = "map-info pinned";
    info.hidden = false;
  };

  // drag one node or several together; a click without movement runs onClick.
  // Shift or the middle button is left to the background, which moves the whole map.
  const movable = (g, ids, onClick) => g.addEventListener("pointerdown", (ev) => {
    if (ev.button || ev.shiftKey) return;
    ev.preventDefault(); ev.stopPropagation();
    unpin();
    const list = ids(), start = point(ev), from = list.map((id) => [...st.pos[id]]);
    let moved = false;
    const move = (e) => {
      const now = point(e), dx = now.x - start.x, dy = now.y - start.y;
      moved = moved || Math.hypot(e.clientX - ev.clientX, e.clientY - ev.clientY) > 5;
      if (!moved) return;
      list.forEach((id, i) => { st.pos[id] = [Math.round(from[i][0] + dx), Math.round(from[i][1] + dy)]; });
      draw();
    };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      if (!moved && onClick) onClick();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });

  // a whole site: its switches and their end devices, also devices that are hidden just now
  const siteMembers = (siteId) => {
    const own = data.nodes.filter((n) => n.site_id === siteId).map((n) => n.id);
    const theirs = data.devices.filter((d) => own.includes(d.switch)).map((d) => d.id);
    for (const id of theirs) if (!st.pos[id] && (saved.positions || {})[id]) st.pos[id] = [...saved.positions[id]];
    return [...own, ...theirs.filter((id) => st.pos[id])];
  };

  const canDiscover = (siteId) => me.can_discover && canOn(extra.sites.find((s) => s.id === siteId), "discover");
  const centreOn = (id) => {
    mapCentre = id ? { id, hops: mapCentre ? mapCentre.hops : 1 } : null;
    if (site) location.hash = "#/map"; else renderMap(full, site, extra);
  };
  // "+": show one hop more, and offer to ask what lies there and is not known yet
  const setHops = (hops) => {
    const further = hops > mapCentre.hops;
    mapCentre.hops = hops;
    renderMap(full, site, extra);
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
    const siteData = extra.sites.find((s) => s.id === n.site_id), sw = siteData?.switches.find((s) => s.id === n.id);
    if (canDiscover(n.site_id) && n.state !== "disabled") item("Discover from here …", () => explore(`Discover from ${n.name}`, { nodes: [n.id] }));
    item("Open this switch", () => { location.hash = `#/switch/${encodeURIComponent(n.id)}`; });
    if (sw && (canOn(siteData, "switches") || canDiscover(n.site_id) || me.admin)) {
      menu.append(el("hr"));
      switchMenu(sw, siteData, extra.sites, { onPage: true, into: menu });
    }
  };
  const foundItems = (n) => (menu, item) => {
    const entry = extra.entries.find((e) => e.host === n.host);
    item(mapCentre && mapCentre.id === n.id ? "Show the whole map again" : "Centre here", () => centreOn(mapCentre && mapCentre.id === n.id ? null : n.id));
    if (!entry) return;
    item("Discover from here …", () => explore(`Discover from ${n.name}`, { nodes: [n.id] }));
    item("Look at it", () => lookAt(n.host));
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
    item(`Open ${nameOf(d.switch)}`, () => { wantPort = { id: d.switch, port: d.port }; location.hash = `#/switch/${encodeURIComponent(d.switch)}`; });
  };

  function draw() {
    root.replaceChildren();
    // a blocked link carries no VLAN, whatever is set on its ports
    const on = (vlans, silent) => !st.vlan || (!silent && vlans.includes(st.vlan));
    const tint = st.vlan ? color(st.vlan) : null;
    // site frames
    const frames = new Map();
    for (const n of [...data.nodes, ...devices()]) {
      const node = n.switch ? data.nodes.find((x) => x.id === n.switch) : n;
      if (!node) continue;
      const [x, y] = st.pos[n.id], f = frames.get(node.site_id) || [x, y, x, y, node.site_name, node.site_id];
      frames.set(node.site_id, [Math.min(f[0], x), Math.min(f[1], y), Math.max(f[2], x), Math.max(f[3], y), f[4], f[5]]);
    }
    for (const [x1, y1, x2, y2, label, id] of frames.values()) {
      const box = svg("rect", { x: x1 - 115, y: y1 - 62, width: x2 - x1 + 230, height: y2 - y1 + 110, rx: 14, class: "frame" }, root);
      movable(box, () => siteMembers(id), null);
      const t = svg("text", { x: x1 - 100, y: y1 - 41, class: "frame-name" }, root);
      t.textContent = label;
      movable(t, () => siteMembers(id), () => { location.hash = `#/map/${encodeURIComponent(id)}`; });
    }
    // links between switches; several between the same two are drawn side by side
    const count = new Map();
    for (const l of data.links) {
      const a = st.pos[l.a], b = st.pos[l.b];
      if (!a || !b) continue;
      const key = `${l.a} ${l.b}`, n = count.get(key) || 0;
      count.set(key, n + 1);
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      const off = (n % 2 ? 1 : -1) * Math.ceil(n / 2) * 24;
      const ox = -(b[1] - a[1]) / len * off, oy = (b[0] - a[0]) / len * off;
      const x1 = a[0] + ox, y1 = a[1] + oy, x2 = b[0] + ox, y2 = b[1] + oy;
      const lit = on(l.vlans, l.blocked || l.off);
      const g = svg("g", { class: `link${lit && !l.off ? "" : " faded"}${l.up ? "" : " down"}${l.blocked ? " blocked" : ""}` }, root);
      const width = l.speed >= 10000 ? 6 : l.speed >= 1000 ? 4 : 2.5;
      const line = svg("line", { x1, y1, x2, y2, class: st.vlan && lit ? "wire flow" : "wire", "stroke-width": width }, g);
      if (tint && lit) line.style.stroke = tint;
      svg("line", { x1, y1, x2, y2, class: "grip" }, g);
      // port numbers just outside the two boxes
      const t = Math.min(0.4, Math.min(MAP.w / 2 / Math.abs(x2 - x1 || 1e-9), MAP.h / 2 / Math.abs(y2 - y1 || 1e-9)) + 16 / len);
      for (const [port, k] of [[l.a_port, t], [l.b_port, 1 - t]]) {
        if (port === null) continue;
        const px = x1 + (x2 - x1) * k, py = y1 + (y2 - y1) * k;
        svg("circle", { cx: px, cy: py, r: 10, class: "port-dot" }, g);
        svg("text", { x: px, y: py + 4, class: "port-no" }, g).textContent = port;
      }
      const k = 0.5 + Math.sign(off) * 0.1;       // staggered for parallel links
      const cx = x1 + (x2 - x1) * k, cy = y1 + (y2 - y1) * k;
      if (st.speed) {                  // label in the middle, beside a warning sign
        const label = l.up ? speedText(l.speed) || "up" : "down";
        const w = label.length * 8 + 12, mx = cx + (l.mismatch ? 14 + w / 2 : 0), my = cy;
        svg("rect", { x: mx - w / 2, y: my - 10, width: w, height: 20, rx: 10, class: "speed-box" }, g);
        svg("text", { x: mx, y: my + 4, class: "speed-text" }, g).textContent = label;
      }
      if (l.mismatch && st.warn) svg("text", { x: cx, y: cy + 6, class: "warn" }, g).textContent = "⚠";
      const about = () => [
        `${nameOf(l.a)}${l.a_port !== null ? ` port ${l.a_port}` : ""} ↔ ${nameOf(l.b)}${l.b_port !== null ? ` port ${l.b_port}` : ""}`,
        `${l.up ? speedText(l.speed) || "up" : "down"}`,
        ...(l.off ? ["One end is disabled: as last seen."] : []),
        ...(l.blocked ? ["Blocked by spanning tree: no traffic on this link."] : []),
        ...(l.mismatch ? ["⚠ The two ends do not have the same VLAN settings."] : [])];
      g.addEventListener("pointerenter", () => show(...about(), vlanText(l.vlans),
        ...(l.vlans.length > VLANS_SHOWN ? ["Click the link for the list."] : [])));
      g.addEventListener("pointerleave", hide);
      g.addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); pin(about(), l.vlans); });
    }
    // end devices
    for (const d of devices()) {
      const [x, y] = st.pos[d.id], sw = st.pos[d.switch];
      if (!sw) continue;
      const lit = on(d.vlans, d.blocked || d.off);
      const g = svg("g", { class: `device${lit && !d.off ? "" : " faded"}${d.up ? "" : " down"}${d.blocked ? " blocked" : ""}` }, root);
      const line = svg("line", { x1: sw[0], y1: sw[1], x2: x, y2: y, class: "stub" }, g);
      if (tint && lit) line.style.stroke = tint;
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
    for (const n of data.nodes) {
      const [x, y] = st.pos[n.id];
      const lit = on(n.vlans, n.state === "disabled");
      const g = svg("g", { class: `switch-node ${n.state}${n.external ? " external" : ""}${lit ? "" : " faded"}` }, root);
      const box = svg("rect", { x: x - MAP.w / 2, y: y - MAP.h / 2, width: MAP.w, height: MAP.h, rx: 9, class: "body" }, g);
      if (tint && lit) box.style.stroke = tint;
      svg("circle", { cx: x - MAP.w / 2 + 16, cy: y - 8, r: 5, class: "led" }, g);
      svg("text", { x: x - MAP.w / 2 + 28, y: y - 3, class: "title" }, g).textContent = n.name.length > 17 ? `${n.name.slice(0, 16)}…` : n.name;
      if (n.other) g.classList.add("other");
      svg("text", { x: x - MAP.w / 2 + 14, y: y + 17, class: "sub" }, g).textContent = n.found ? `${n.other ? "not a switch" : "not added"} · ${n.host}`
        : n.state === "disabled" ? "disabled" : n.model || n.host;
      if (mapCentre && mapCentre.id === n.id) g.classList.add("centre");
      g.addEventListener("pointerenter", () => show(n.name, `${n.site_name} · ${n.host}`, n.found ? (n.other ? "discovered, not a switch" : "discovered, not added to a site")
        : n.state === "disabled" ? "disabled: not polled" : n.model || "no data yet", ...(n.found ? [] : [vlanText(n.vlans)])));
      g.addEventListener("pointerleave", hide);
      movable(g, () => [n.id], () => { if (n.found) lookAt(n.host); else location.hash = `#/switch/${encodeURIComponent(n.id)}`; });
      burgerAt(g, x + MAP.w / 2 - 16, y - 9, n.name, n.found ? foundItems(n) : switchItems(n));
    }
  }

  // pan with the background, zoom with the wheel or the buttons
  root.addEventListener("pointerdown", (ev) => {
    if (ev.button > 1) return;
    ev.preventDefault();
    unpin();
    const scale = 1 / root.getScreenCTM().a, from = [...st.view];
    const move = (e) => { st.view = [from[0] - (e.clientX - ev.clientX) * scale, from[1] - (e.clientY - ev.clientY) * scale, from[2], from[3]]; applyView(); };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });
  const zoom = (factor, at) => {
    const [x, y, w, h] = st.view;
    if ((factor < 1 && w < 300) || (factor > 1 && w > 20000)) return;
    const cx = at ? at.x : x + w / 2, cy = at ? at.y : y + h / 2;
    st.view = [cx - (cx - x) * factor, cy - (cy - y) * factor, w * factor, h * factor];
    applyView();
  };
  root.addEventListener("wheel", (ev) => { ev.preventDefault(); zoom(ev.deltaY > 0 ? 1.12 : 1 / 1.12, point(ev)); }, { passive: false });

  const msg = el("span", { class: "muted" });
  const button = (label, onclick, primary) => el("button", { class: primary ? "btn primary" : "btn light", type: "button", onclick }, label);
  const scopeSelect = el("select", { class: "pick", "aria-label": "Site", onchange: (e) => { mapCentre = null; location.hash = e.target.value ? `#/map/${encodeURIComponent(e.target.value)}` : "#/map"; } },
    el("option", { value: "" }, "All sites"), ...data.sites.map((s) => el("option", { value: s.id }, s.name)));
  scopeSelect.value = site;
  const used = [...new Set(data.nodes.flatMap((n) => n.vlans))].sort((a, b) => a - b);
  const vlanSelect = el("select", { class: "pick", "aria-label": "Highlight VLAN", onchange: (e) => { st.vlan = Number(e.target.value) || null; draw(); } },
    el("option", { value: "" }, "Highlight a VLAN …"), ...used.map((v) => el("option", { value: String(v) }, vlanName(v, data.vlan_names))));
  vlanSelect.value = used.includes(st.vlan) ? String(st.vlan) : "";
  const check = el("input", { type: "checkbox", onchange: (e) => { st.devices = e.target.checked; st.pos = {}; place(); fit(); draw(); } });
  check.checked = st.devices;
  const speedCheck = el("input", { type: "checkbox", onchange: (e) => { st.speed = e.target.checked; draw(); } });
  speedCheck.checked = st.speed;
  const mismatches = data.links.filter((l) => l.mismatch).length;
  const warnCheck = el("input", { type: "checkbox", onchange: (e) => { st.warn = e.target.checked; summary(); draw(); } });
  warnCheck.checked = st.warn;
  const save = async () => {
    const keep = new Set([...data.nodes, ...data.devices].map((n) => n.id));
    const positions = Object.fromEntries(Object.entries({ ...(saved.positions || {}), ...st.pos }).filter(([id]) => keep.has(id)));
    try {
      await api("/api/layout", { method: "POST", body: JSON.stringify({ site, positions, view: st.view.map(Math.round), devices: st.devices, speed: st.speed, warn: st.warn, vlan: st.vlan }) });
      saved.positions = positions; msg.textContent = "Saved for all users.";
    } catch (e) { msg.textContent = e.message; }
  };
  const reset = async () => {
    if (!window.confirm("Remove the saved view of this map, for all users?")) return;
    try { await api(`/api/layout?site=${encodeURIComponent(site)}`, { method: "DELETE" }); mapKept = null; await render(); }
    catch (e) { msg.textContent = e.message; }
  };

  place();
  if (st.view) applyView(); else fit();
  draw();
  const notes = el("span", {});
  const summary = () => {
    const waiting = data.nodes.filter((n) => n.found).length;
    const parts = [`${data.nodes.length - waiting} switches`, `${data.links.length} links`, ...(waiting ? [`${waiting} found, not added (dashed)`] : [])];
    const blocked = data.links.filter((l) => l.blocked).length;
    if (blocked) parts.push(`${blocked} blocked by spanning tree (dashed)`);
    if (mismatches) parts.push(st.warn ? "⚠ = VLAN settings differ between the ends" : `${mismatches} with differing VLAN settings`);
    notes.textContent = data.links.length ? parts.join(" · ") : "No links between switches found: they appear when LLDP on one switch names another one here.";
  };
  summary();
  const centreSelect = el("select", { class: "pick", "aria-label": "Centre switch", onchange: (e) => centreOn(e.target.value || null) },
    el("option", { value: "" }, "Centre on …"), ...[...full.nodes].sort((a, b) => a.name.localeCompare(b.name))
      .map((n) => el("option", { value: n.id }, n.found ? `${n.name} (not added)` : n.name)));
  centreSelect.value = mapCentre ? mapCentre.id : "";
  const hopButton = (label, text, hops, off) => {
    const b = el("button", { class: "btn light", type: "button", "aria-label": label, onclick: () => setHops(hops) }, text);
    b.disabled = off;
    return b;
  };
  const hops = mapCentre ? el("span", { class: "hops" }, "Hops", hopButton("One hop less", "−", mapCentre.hops - 1, mapCentre.hops <= 0),
    el("b", {}, String(mapCentre.hops)), hopButton("One hop more", "+", mapCentre.hops + 1, mapCentre.hops >= MAX_HOPS)) : null;
  const discoverShown = () => (mapCentre ? explore("Discover neighbours of what is shown", { nodes: data.nodes.map((n) => n.id).slice(0, 200) })
    : explore(`Discover neighbours: ${site ? data.sites.find((s) => s.id === site)?.name : "all sites"}`, { site }));
  $("#sites").replaceChildren(
    el("div", { class: "toolbar" }, el("h1", {}, "Map"), el("a", { class: "nlink", href: "#/" }, "← Sites"), scopeSelect, centreSelect, hops, vlanSelect,
      el("label", { class: "check" }, check, " End devices"), el("label", { class: "check" }, speedCheck, " Link speed"),
      el("label", { class: "check", title: "Mark links whose two ends have different VLAN settings" }, warnCheck, " ⚠ VLAN mismatches"), el("span", { class: "spacer" }), msg,
      me.can_discover ? button("Discover neighbours", discoverShown) : null,
      button("−", () => zoom(1.25)), button("+", () => zoom(0.8)), button("Fit", fit),
      me.admin && !mapCentre ? button("Reset", reset) : null, me.admin && !mapCentre ? button("Save view", save, true) : null),
    el("p", { class: "muted" }, notes, `${data.links.length ? "." : ""} Drag a switch, or a site by its frame, to arrange. Drag outside the sites (or with Shift) to move the map, scroll to zoom, click a switch to open it.`),
    el("div", { class: "map-wrap" }, root, info));
}
