// Topology map. Same rules as app.js: device text only as text nodes, no inline styles.
"use strict";

const MAP = { w: 180, h: 56, dx: 240, dy: 150 };

// switches level by level from the best connected one, sites side by side
function autoLayout(data, withDevices) {
  const pos = {};
  const links = new Map(data.nodes.map((n) => [n.id, new Set()]));
  for (const l of data.links) { links.get(l.a)?.add(l.b); links.get(l.b)?.add(l.a); }
  const perSwitch = new Map();
  if (withDevices) for (const d of data.devices) perSwitch.set(d.switch, [...(perSwitch.get(d.switch) || []), d]);
  const sites = new Map();
  for (const n of data.nodes) sites.set(n.site_id, [...(sites.get(n.site_id) || []), n.id]);
  let left = 0, top = 0, rowHeight = 0;
  for (const ids of sites.values()) {
    const todo = new Set(ids), levels = [];
    while (todo.size) {
      let level = [[...todo].sort((a, b) => links.get(b).size - links.get(a).size)[0]], depth = 0;
      todo.delete(level[0]);
      while (level.length) {
        (levels[depth] = levels[depth] || []).push(...level);
        const next = [];
        for (const id of level) for (const other of links.get(id)) if (todo.delete(other)) next.push(other);
        level = next; depth++;
      }
    }
    const width = Math.max(...levels.map((l) => l.length)) * MAP.dx;
    if (left && left + width > 2600) { left = 0; top += rowHeight + 140; rowHeight = 0; }
    let y = top;
    for (const level of levels) {
      let x = left + (width - level.length * MAP.dx) / 2 + MAP.dx / 2;
      let extra = 0;
      for (const id of level) {
        pos[id] = [x, y];
        (perSwitch.get(id) || []).forEach((d, i) => { pos[d.id] = [x + (i % 2 ? 58 : -58), y + 66 + Math.floor(i / 2) * 36]; });
        extra = Math.max(extra, Math.ceil((perSwitch.get(id) || []).length / 2) * 36);
        x += MAP.dx;
      }
      y += MAP.dy + extra;
    }
    rowHeight = Math.max(rowHeight, y - top - MAP.dy);
    left += width + 120;
  }
  return pos;
}

function renderMap(data, site) {
  colors = data.vlan_colors || {};
  const saved = data.layout || {};
  const st = { devices: !!saved.devices, speed: !!saved.speed, vlan: saved.vlan || null, pos: {}, view: saved.view || null };
  const root = svg("svg", { class: "map", role: "img", "aria-label": "Topology map" });
  const info = el("div", { class: "map-info", hidden: "" });
  const speedText = (s) => (!s ? "" : s >= 1000 ? `${s / 1000}G` : `${s}M`);
  // many VLANs stay folded: only their number, until the list is asked for
  const vlanText = (ids) => (ids.length > VLANS_SHOWN ? `${ids.length} VLANs`
    : `VLANs: ${ids.map((v) => vlanName(v, data.vlan_names)).join(", ") || "none"}`);
  const nameOf = (id) => data.nodes.find((n) => n.id === id)?.name || id;
  const devices = () => (st.devices ? data.devices : []);
  const place = () => {                       // saved positions first, the rest automatically
    const auto = autoLayout(data, st.devices);
    for (const n of [...data.nodes, ...devices()]) st.pos[n.id] = st.pos[n.id] || (saved.positions || {})[n.id] || auto[n.id];
  };
  const applyView = () => root.setAttribute("viewBox", st.view.join(" "));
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

  // drag a node; a click without movement opens it
  const movable = (g, id, onClick) => g.addEventListener("pointerdown", (ev) => {
    if (ev.button) return;
    ev.preventDefault(); ev.stopPropagation();
    const start = point(ev), from = [...st.pos[id]];
    let moved = false;
    const move = (e) => {
      const now = point(e), dx = now.x - start.x, dy = now.y - start.y;
      moved = moved || Math.hypot(e.clientX - ev.clientX, e.clientY - ev.clientY) > 5;
      if (moved) { st.pos[id] = [Math.round(from[0] + dx), Math.round(from[1] + dy)]; draw(); }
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

  function draw() {
    root.replaceChildren();
    const on = (vlans) => !st.vlan || vlans.includes(st.vlan);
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
      svg("rect", { x: x1 - 115, y: y1 - 62, width: x2 - x1 + 230, height: y2 - y1 + 110, rx: 14, class: "frame" }, root);
      const t = svg("text", { x: x1 - 100, y: y1 - 41, class: "frame-name" }, root);
      t.textContent = label;
      t.addEventListener("click", () => { location.hash = `#/map/${encodeURIComponent(id)}`; });
    }
    // links between switches; several between the same two are drawn side by side
    const count = new Map();
    for (const l of data.links) {
      const a = st.pos[l.a], b = st.pos[l.b];
      if (!a || !b) continue;
      const key = `${l.a} ${l.b}`, n = count.get(key) || 0;
      count.set(key, n + 1);
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      const off = (n % 2 ? 1 : -1) * Math.ceil(n / 2) * 12;
      const ox = -(b[1] - a[1]) / len * off, oy = (b[0] - a[0]) / len * off;
      const x1 = a[0] + ox, y1 = a[1] + oy, x2 = b[0] + ox, y2 = b[1] + oy;
      const g = svg("g", { class: `link${on(l.vlans) ? "" : " faded"}${l.up ? "" : " down"}` }, root);
      const width = l.speed >= 10000 ? 6 : l.speed >= 1000 ? 4 : 2.5;
      const line = svg("line", { x1, y1, x2, y2, class: st.vlan && on(l.vlans) ? "wire flow" : "wire", "stroke-width": width }, g);
      if (tint && on(l.vlans)) line.style.stroke = tint;
      svg("line", { x1, y1, x2, y2, class: "grip" }, g);
      // port numbers just outside the two boxes
      const t = Math.min(0.4, Math.min(MAP.w / 2 / Math.abs(x2 - x1 || 1e-9), MAP.h / 2 / Math.abs(y2 - y1 || 1e-9)) + 16 / len);
      for (const [port, k] of [[l.a_port, t], [l.b_port, 1 - t]]) {
        if (port === null) continue;
        const px = x1 + (x2 - x1) * k, py = y1 + (y2 - y1) * k;
        svg("circle", { cx: px, cy: py, r: 10, class: "port-dot" }, g);
        svg("text", { x: px, y: py + 4, class: "port-no" }, g).textContent = port;
      }
      if (st.speed) {                  // label in the middle, beside a warning sign
        const label = l.up ? speedText(l.speed) || "up" : "down";
        const w = label.length * 8 + 12, mx = (x1 + x2) / 2 + (l.mismatch ? 14 + w / 2 : 0), my = (y1 + y2) / 2;
        svg("rect", { x: mx - w / 2, y: my - 10, width: w, height: 20, rx: 10, class: "speed-box" }, g);
        svg("text", { x: mx, y: my + 4, class: "speed-text" }, g).textContent = label;
      }
      if (l.mismatch) svg("text", { x: (x1 + x2) / 2, y: (y1 + y2) / 2 + 6, class: "warn" }, g).textContent = "⚠";
      const about = () => [
        `${nameOf(l.a)}${l.a_port !== null ? ` port ${l.a_port}` : ""} ↔ ${nameOf(l.b)}${l.b_port !== null ? ` port ${l.b_port}` : ""}`,
        `${l.up ? speedText(l.speed) || "up" : "down"}`,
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
      const g = svg("g", { class: `device${on(d.vlans) ? "" : " faded"}${d.up ? "" : " down"}` }, root);
      const line = svg("line", { x1: sw[0], y1: sw[1], x2: x, y2: y, class: "stub" }, g);
      if (tint && on(d.vlans)) line.style.stroke = tint;
      svg("rect", { x: x - 54, y: y - 14, width: 108, height: 28, rx: 14 }, g);
      const first = d.vlans[0];
      if (first) svg("circle", { cx: x - 40, cy: y, r: 5, fill: color(first) }, g);
      svg("text", { x: x + 6, y: y + 4 }, g).textContent = d.name.length > 13 ? `${d.name.slice(0, 12)}…` : d.name;
      g.addEventListener("pointerenter", () => show(d.name, `${nameOf(d.switch)} port ${d.port}`, d.address, vlanText(d.vlans)));
      g.addEventListener("pointerleave", hide);
      movable(g, d.id, null);
    }
    // switches on top
    for (const n of data.nodes) {
      const [x, y] = st.pos[n.id];
      const g = svg("g", { class: `switch-node ${n.state}${n.external ? " external" : ""}${on(n.vlans) ? "" : " faded"}` }, root);
      const box = svg("rect", { x: x - MAP.w / 2, y: y - MAP.h / 2, width: MAP.w, height: MAP.h, rx: 9, class: "body" }, g);
      if (tint && on(n.vlans)) box.style.stroke = tint;
      svg("circle", { cx: x - MAP.w / 2 + 16, cy: y - 8, r: 5, class: "led" }, g);
      svg("text", { x: x - MAP.w / 2 + 28, y: y - 3, class: "title" }, g).textContent = n.name.length > 19 ? `${n.name.slice(0, 18)}…` : n.name;
      svg("text", { x: x - MAP.w / 2 + 14, y: y + 17, class: "sub" }, g).textContent = n.model || n.host;
      g.addEventListener("pointerenter", () => show(n.name, `${n.site_name} · ${n.host}`, n.model || "no data yet", vlanText(n.vlans)));
      g.addEventListener("pointerleave", hide);
      movable(g, n.id, () => { location.hash = `#/switch/${encodeURIComponent(n.id)}`; });
    }
  }

  // pan with the background, zoom with the wheel or the buttons
  root.addEventListener("pointerdown", (ev) => {
    if (ev.button) return;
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
  const scopeSelect = el("select", { class: "pick", "aria-label": "Site", onchange: (e) => { location.hash = e.target.value ? `#/map/${encodeURIComponent(e.target.value)}` : "#/map"; } },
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
  const save = async () => {
    const keep = new Set([...data.nodes, ...data.devices].map((n) => n.id));
    const positions = Object.fromEntries(Object.entries({ ...(saved.positions || {}), ...st.pos }).filter(([id]) => keep.has(id)));
    try {
      await api("/api/layout", { method: "POST", body: JSON.stringify({ site, positions, view: st.view.map(Math.round), devices: st.devices, speed: st.speed, vlan: st.vlan }) });
      saved.positions = positions; msg.textContent = "Saved for all users.";
    } catch (e) { msg.textContent = e.message; }
  };
  const reset = async () => {
    if (!window.confirm("Remove the saved view of this map, for all users?")) return;
    try { await api(`/api/layout?site=${encodeURIComponent(site)}`, { method: "DELETE" }); await render(); }
    catch (e) { msg.textContent = e.message; }
  };

  place();
  if (st.view) applyView(); else fit();
  draw();
  const notes = !data.links.length ? "No links between switches found: they appear when LLDP on one switch names another one here."
    : `${data.nodes.length} switches · ${data.links.length} links${data.links.some((l) => l.mismatch) ? " · ⚠ = VLAN settings differ between the ends" : ""}`;
  $("#sites").replaceChildren(
    el("div", { class: "toolbar" }, el("h1", {}, "Map"), el("a", { class: "nlink", href: "#/" }, "← Sites"), scopeSelect, vlanSelect,
      el("label", { class: "check" }, check, " End devices"), el("label", { class: "check" }, speedCheck, " Link speed"), el("span", { class: "spacer" }), msg,
      button("−", () => zoom(1.25)), button("+", () => zoom(0.8)), button("Fit", fit),
      me.admin ? button("Reset", reset) : null, me.admin ? button("Save view", save, true) : null),
    el("p", { class: "muted" }, `${notes}${notes.endsWith(".") ? "" : "."} Drag switches to arrange, drag the background to move, scroll to zoom, click a switch to open it.`),
    el("div", { class: "map-wrap" }, root, info));
}
