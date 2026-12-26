"use strict";
// Status page (administrators). Uses el(), svg(), age() and $ of app.js. No innerHTML.

const GIB = 1073741824, MIB = 1048576;
const bytes = (n) => (n === null || n === undefined ? "–" : n >= GIB ? `${(n / GIB).toFixed(1)} GB` : `${(n / MIB).toFixed(n >= 10 * MIB ? 0 : 1)} MB`);
const forHow = (s) => (s === null || s === undefined ? "–" : s >= 172800 ? `${Math.floor(s / 86400)} days` : s >= 7200 ? `${Math.floor(s / 3600)} h` : `${Math.floor(s / 60)} min`);
const secs = (s) => (s === null || s === undefined ? "–" : s < 10 ? `${s.toFixed(1)} s` : `${Math.round(s)} s`);
const percent = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 10) / 10} %`);
const stamp = (t) => new Date(t * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
const dayName = (t) => new Date(t * 1000).toLocaleDateString([], { weekday: "short", day: "numeric", month: "numeric" });

// The page is a row of folders, closed until asked for. A dot on a closed one says that something
// in it needs a look: red = a failure, yellow = a warning.
const statusOpen = new Set(["server"]);        // the server page has little else: open at once
const hintDot = (level, what) => el("span", { class: `warn-dot ${level}`, title: what, role: "img", "aria-label": what });
const warnFirst = (list) => [...list].sort((a, b) => (b.level === "warn") - (a.level === "warn"));

function folder(key, title, ...content) {
  const mark = el("span", { class: "marks" });
  const node = el("details", { class: "folder" }, el("summary", {}, el("h2", {}, title), mark), ...content);
  node.open = statusOpen.has(key);
  node.addEventListener("toggle", () => { if (node.open) statusOpen.add(key); else statusOpen.delete(key); });
  node.hint = (level, what) => mark.replaceChildren(...(level ? [hintDot(level, what)] : []));
  return node;
}

function facts(title, rows) {
  return el("section", { class: "card facts" }, el("div", { class: "card-head" }, el("h2", {}, title)),
    el("dl", {}, ...rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])));
}

// top of the y axis: a round number above the largest value
// seconds: the next round figure above (1, 2, 5, 10, 20, 50 …)
function niceSeconds(max) {
  const step = 10 ** Math.floor(Math.log10(Math.max(max, 0.1)));
  return [1, 2, 5, 10].map((m) => m * step).find((c) => max <= c) || 10 * step;
}
function ceiling(max) {
  return [10, 25, 50, 100].find((c) => max <= c) || Math.ceil(max / 100) * 100;
}

// About 200 points at most: each is the average of its stretch, which also keeps the highest.
function condense(points, step) {
  if (points.length <= 200) return { points: points.map(([t, v]) => [t, v, v]), width: step };
  const width = Math.ceil((points[points.length - 1][0] - points[0][0]) / 200 / step) * step;
  const out = [];
  let key = null, sum = 0, count = 0;
  for (const [t, v] of points) {
    const k = Math.floor(t / width);
    if (k !== key) { key = k; sum = 0; count = 0; out.push([t, v, v]); }
    const bucket = out[out.length - 1];
    sum += v; count++;
    bucket[0] = (bucket[0] * (count - 1) + t) / count;
    bucket[1] = sum / count;
    bucket[2] = Math.max(bucket[2], v);
  }
  return { points: out, width };
}

// One measure over a week: a line, a crosshair with the value, and the days as a table.
function timeChart(title, note, rows, column, history, fmt = percent, nice = ceiling) {
  const W = 520, H = 160, L = 38, R = 10, T = 8, B = 22;
  const points = rows.map((r) => [r[0], r[column]]).filter((p) => p[1] !== null);
  const card = el("section", { class: "card chart" }, el("div", { class: "card-head" }, el("h2", {}, title), el("span", { class: "muted" }, note)));
  if (!points.length) {
    card.append(el("p", { class: "muted empty" }, "No figures yet: the first one is taken half a minute after a start."));
    return card;
  }
  const { points: line, width } = condense(points, history.step);
  const from = history.now - history.span, top = nice(Math.max(...line.map((p) => p[1])));
  const x = (t) => L + ((t - from) / history.span) * (W - L - R);
  const y = (v) => T + (1 - v / top) * (H - T - B);
  const plot = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "plot", role: "img", "aria-label": `${title}, last 7 days` });
  for (const v of [0, top / 2, top]) {
    svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }, plot);
    svg("text", { x: L - 6, y: y(v) + 3.5, class: "axis", "text-anchor": "end" }, plot).textContent = fmt(v);
  }
  const midnight = new Date(from * 1000);
  midnight.setHours(24, 0, 0, 0);
  for (let t = midnight.getTime() / 1000; t < history.now; t += 86400) {
    svg("line", { x1: x(t), x2: x(t), y1: H - B, y2: H - B + 4, class: "grid" }, plot);
    if (x(t) < W - R - 20) svg("text", { x: x(t), y: H - 6, class: "axis" }, plot).textContent = new Date(t * 1000).toLocaleDateString([], { weekday: "short" });
  }
  // a break in the line where the app did not run
  let d = "", last = null;
  for (const [t, v] of line) {
    d += `${last === null || t - last > width * 2.5 ? "M" : "L"}${x(t).toFixed(1)} ${y(v).toFixed(1)}`;
    last = t;
  }
  svg("path", { d, class: "line" }, plot);
  const cross = svg("line", { y1: T, y2: H - B, class: "cross", visibility: "hidden" }, plot);
  const dot = svg("circle", { r: 4, class: "mark", visibility: "hidden" }, plot);
  const newest = points[points.length - 1], end = line[line.length - 1];
  svg("circle", { cx: x(end[0]), cy: y(end[1]), r: 4, class: "mark" }, plot);
  const reading = el("p", { class: "reading" }, el("b", {}, fmt(newest[1])), el("span", { class: "muted" }, " now"));
  const show = (p, word) => reading.replaceChildren(el("b", {}, fmt(p[1])), el("span", { class: "muted" }, ` ${word}`));
  const leave = () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); show(newest, "now"); };
  plot.addEventListener("pointermove", (ev) => {
    const box = plot.getBoundingClientRect();
    const t = from + (((ev.clientX - box.left) / box.width) * W - L) / (W - L - R) * history.span;
    let low = 0, high = line.length - 1;
    while (low < high) { const mid = (low + high) >> 1; if (line[mid][0] < t) low = mid + 1; else high = mid; }
    const p = low && t - line[low - 1][0] < line[low][0] - t ? line[low - 1] : line[low];
    for (const [k, v] of [["x1", x(p[0])], ["x2", x(p[0])], ["visibility", "visible"]]) cross.setAttribute(k, v);
    for (const [k, v] of [["cx", x(p[0])], ["cy", y(p[1])], ["visibility", "visible"]]) dot.setAttribute(k, v);
    show(p, `${stamp(p[0])}${width > history.step ? ` · average, highest ${fmt(p[2])}` : ""}`);
  });
  plot.addEventListener("pointerleave", leave);

  const days = new Map();
  for (const [t, v] of points) {
    const key = dayName(t);
    const day = days.get(key) || days.set(key, []).get(key);
    day.push(v);
  }
  const table = el("table", { class: "ports" }, el("thead", {}, el("tr", {}, ...["Day", "Average", "Highest"].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...[...days].map(([name, v]) => el("tr", {}, el("td", {}, name),
      el("td", {}, fmt(v.reduce((a, b) => a + b, 0) / v.length)), el("td", {}, fmt(Math.max(...v)))))));
  card.append(reading, plot, el("details", {}, el("summary", {}, "As a table"), table));
  return card;
}

// one advice: title, text, then either the switches, or per switch the ports with a link to each.
// Title and lines are text nodes of their own, so that each can be translated.
function adviceBody(a) {
  const to = (w, port) => el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(w.id)}`,
    onclick: () => { if (port !== undefined) wantPort = { id: w.id, port }; } }, port === undefined ? w.name : String(port));
  return [el("b", {}, a.level === "warn" ? "⚠ " : "ℹ ", a.title),
    el("p", {}, ...a.text.split("\n").flatMap((line, i) => [i ? "\n" : "", line])),
    ...(a.ports || []).map((w) => el("p", { class: "stp-switches" }, to(w), " · ",
      el("span", {}, `${w.ports.length} port${w.ports.length === 1 ? "" : "s"}`), ": ",
      ...w.ports.flatMap((port, i) => [i ? ", " : "", to(w, port)]))),
    a.switches.length ? el("p", { class: "stp-switches" }, ...a.switches.flatMap((w, i) => [i ? " · " : "", to(w)])) : null];
}

// "Find a switch": a list of our own, not a native drop-down (that one opened at the top left of the page and could
// not be used). choices: [{id, site, name, note?}], may be filled later; picked(id): "" while somebody types again
function switchPicker(choices, label, picked, chosen = "") {
  const filter = el("input", { class: "search", type: "search", placeholder: "Find a switch", "aria-label": "Find a switch", autocomplete: "off" });
  const list = el("div", { class: "pick-list", role: "listbox", "aria-label": label });
  list.hidden = true;
  let typed = "";                                      // the field shows the chosen switch until somebody types
  const drawList = () => {
    const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
    let site = "";
    list.replaceChildren(...choices.filter((c) => words.every((w) => `${c.site} ${c.name}`.toLowerCase().includes(w))).flatMap((c) => {
      const head = c.site === site ? null : el("h4", { translate: "no" }, site = c.site);
      return [head, el("button", { type: "button", role: "option", class: c.id === chosen ? "pick-item on" : "pick-item", translate: "no",
        "aria-selected": String(c.id === chosen), onclick: () => { chosen = c.id; filter.value = `${c.site} › ${c.name}`; typed = ""; list.hidden = true; picked(c.id); } },
      c.name, c.note ? el("span", { class: "muted" }, ` ${c.note}`) : "")].filter(Boolean);
    }));
  };
  const openList = () => { typed = ""; filter.select(); drawList(); list.hidden = false; };
  filter.addEventListener("focus", openList);
  filter.addEventListener("click", () => { if (list.hidden) openList(); });
  filter.addEventListener("input", () => { typed = filter.value; chosen = ""; picked(""); drawList(); list.hidden = false; });
  const picker = el("div", { class: "picker" }, filter, list);
  list.addEventListener("mousedown", (e) => e.preventDefault());       // the field keeps the focus while picking
  picker.addEventListener("focusout", (e) => { if (!picker.contains(e.relatedTarget)) list.hidden = true; });
  picker.addEventListener("keydown", (e) => { if (e.key === "Escape") list.hidden = true; });
  const now = choices.find((c) => c.id === chosen);
  if (now) filter.value = `${now.site} › ${now.name}`;
  return { picker, filter, list, drawList };
}

// STP advisor (administrators only, read only): per linked network the switches as a tree with their place and
// priority, then the spanning tree advice
const STP_ROLES = { core: "Core (root)", backup: "Backup root", distribution: "Distribution", access: "Access switch" };
const stpOpen = (p) => p.issues.length && !p.ack;         // an acknowledged port does not count

function renderStpAdvisor(d) {
  const setIgnored = async (kind, id, ignore) => {
    const note = ignore ? prompt("Why is this intended? (may stay empty)") : "";
    if (note === null) return;
    try {
      await api("/api/stp/ignore", { method: "POST", body: JSON.stringify({ kind, switch_id: id, ignore, note: note.trim() }) });
      stpKnown.at = 0;
      await render();
    } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); }
  };
  const act = (text, onclick) => el("button", { type: "button", class: "btn light", onclick }, text);
  const recommended = (s) => (s.recommended === null ? ["✓"] : s.ignored
    ? [el("span", { class: "muted", title: [s.ignored.by, s.ignored.note].filter(Boolean).join(": ") }, `→ ${s.recommended} ignored`), " ",
      act("Undo", () => setIgnored("priority", s.id, false))]
    : [`→ ${s.recommended}`, " ", act("Ignore", () => setIgnored("priority", s.id, true))]);
  const changing = (s) => s.recommended !== null && !s.ignored;
  const num = (v) => (v === null ? "–" : String(v));
  const network = (n) => el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", { translate: "no" }, n.name),
    el("span", { class: "muted" }, `${n.switches.length} switches`)),
    el("div", { class: "tables" }, el("table", { class: "ports stp-tree" },
      el("thead", {}, el("tr", {}, ...["Switch", "Role", "Priority", "Recommended"].map((h) => el("th", {}, h)))),
      el("tbody", {}, ...n.switches.map((s) => el("tr", {},
        el("td", { class: `stp-d${Math.min(s.depth, 8)}` }, el("a", { href: `#/switch/${encodeURIComponent(s.id)}`, translate: "no" }, s.name)),
        el("td", {}, el("span", {}, STP_ROLES[s.role]), ...(s.suggested ? [" ", el("span", { class: "muted" }, "(suggested)")] : [])),
        el("td", { class: "num" }, num(s.priority)),
        el("td", { class: changing(s) ? "num stp-change" : "num" }, ...recommended(s))))))));
  const aside = (d.ignored || []).length ? el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Ignored warnings")),
    el("div", { class: "tables" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, ...["Switch", "Warning", "Note", "By", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, ...d.ignored.map((i) => el("tr", {}, el("td", { translate: "no" }, i.name), el("td", {}, "STP priority of the switch"),
        el("td", { translate: "no" }, i.note || "–"), el("td", { translate: "no" }, i.by),
        el("td", {}, act("Undo", () => setIgnored(i.kind, i.switch_id, false))))))))) : null;
  // the issues once more, per switch: a click opens that switch
  const stpIssues = el("section", { class: "card stp-card" });
  const choices = [];
  const search = switchPicker(choices, "Switch to look at", (id) => { if (id) location.hash = `#/stp/${encodeURIComponent(id)}`; });
  const finder = el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Switches")), el("div", { class: "pick-row" }, search.picker));
  api("/api/stp/switches").then((found) => {
    choices.push(...found.switches.map((s) => ({ id: s.id, site: s.site, name: s.name, note: s.ports.some(stpOpen) ? `(${s.ports.filter(stpOpen).length})` : "" }))
      .sort((a, b) => a.site.localeCompare(b.site)));
    search.drawList();
    const open = found.switches.filter((s) => s.priority || s.ports.some(stpOpen));
    if (!open.length) return;
    stpIssues.replaceChildren(el("div", { class: "card-head" }, el("h2", {}, "Issues per switch"),
      el("span", { class: "muted" }, "Click a switch to see and resolve them")),
      el("div", { class: "tables" }, el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Switch", "Site", "Ports with issues", "Can be resolved", "Priority"].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...open.map((s) => el("tr", { onclick: () => { location.hash = `#/stp/${encodeURIComponent(s.id)}`; } },
          el("td", {}, el("a", { href: `#/stp/${encodeURIComponent(s.id)}`, translate: "no" }, s.name)), el("td", { translate: "no" }, s.site),
          el("td", { class: "num" }, String(s.ports.filter(stpOpen).length)), el("td", { class: "num" }, String(s.ports.filter((p) => p.fix.length).length)),
          el("td", { class: "num" }, s.priority ? `${s.priority.have ?? "–"} → ${s.priority.want}` : "✓")))))));
  }).catch(() => {});
  $("#sites").replaceChildren(el("div", { class: "status" }, ...[
    el("div", { class: "toolbar" }, el("h1", {}, "STP advisor"),
      el("span", { class: "muted" }, `${d.checked} switches read, ${d.networks} linked network${d.networks === 1 ? "" : "s"}`)),
    finder,
    ...d.plan.map(network),
    stpIssues,
    aside,
    // "nothing to improve" must not stand under a tree that recommends a change
    !d.advice.length && d.plan.some((n) => n.switches.some(changing)) ? null : el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Spanning tree advice")),
      el("div", { class: "stp-list" }, ...(d.advice.length ? warnFirst(d.advice).map((a) => el("div", { class: `stp-item ${a.level}` }, ...adviceBody(a)))
        : [el("p", { class: "pad" }, d.networks === 0 ? "No linked switches found (links come from LLDP), so there is no spanning tree to judge." : "Nothing to improve in what is read: the root is the best connected switch, there is a backup, and no faster link is blocked.")])),
      el("p", { class: "muted pad" }, d.note))].filter(Boolean)));
}

// one switch of the STP advisor: its ports with issues, and resolving them where the switch may be written
function renderStpSwitch(found, id) {
  const sw = found.switches.find((s) => s.id === id);
  const reload = async () => {
    stpKnown.at = 0;                                      // the mark on the switch page asks again
    const data = await api("/api/stp/switches");
    if (location.hash === `#/stp/${encodeURIComponent(id)}`) renderStpSwitch(data, id);
  };
  const head = el("div", { class: "toolbar" }, el("h1", { translate: "no" }, sw ? sw.name : id),
    el("span", { class: "muted" }, el("a", { href: "#/stp" }, "← STP advisor")), el("span", { class: "spacer" }),
    el("button", { class: "btn light refresh", type: "button", title: "Read the switch again", onclick: async () => {
      try { await api("/api/stp/refresh", { method: "POST", body: JSON.stringify({ switch_id: id }) }); await reload(); } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); }
    } }, "↻ Refresh"),
    el("a", { class: "btn light", href: `#/switch/${encodeURIComponent(id)}` }, "Open the switch page"));
  if (!sw) {
    $("#sites").replaceChildren(el("div", { class: "status" }, head, el("p", { class: "pad" }, "No spanning tree issues on this switch.")));
    return;
  }
  const may = sw.writable && sw.allowed;
  const picks = new Map(sw.ports.filter((p) => p.can_ack || (may && p.fix.length)).map((p) => [p.port, el("input", { type: "checkbox", "aria-label": `Port ${p.port}` })]));
  const picked = () => [...picks].filter(([, box]) => box.checked).map(([port]) => port);
  const spare = sw.ports.filter((p) => p.can_ack && !p.ack).map((p) => p.port), acked = sw.ports.filter((p) => p.ack).map((p) => p.port);
  const acknowledge = async (ports, ack) => {
    if (!ports.length) { alert(ack ? "Tick a port without a link first." : "Tick an acknowledged port first."); return; }
    const reason = ack ? (prompt("Why can this wait? (for example: spare)") || "").trim() : "";
    if (ack && !reason) return;
    try {
      await api("/api/stp/ack", { method: "POST", body: JSON.stringify({ switch_id: sw.id, ports, reason, ack }) });
      await reload();
    } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); }
  };
  const all = el("input", { type: "checkbox", "aria-label": "Select all ports", onchange: (e) => { for (const box of picks.values()) box.checked = e.target.checked; } });
  const acks = spare.length || acked.length ? el("div", { class: "card-row" },
    spare.length ? el("button", { type: "button", class: "btn light", onclick: () => acknowledge(picked().filter((n) => spare.includes(n)), true) }, "Acknowledge selected ports") : null,
    spare.length ? el("button", { type: "button", class: "btn light", onclick: () => acknowledge(spare, true) }, "Acknowledge all ports without a link") : null,
    acked.length ? el("button", { type: "button", class: "btn light", onclick: () => acknowledge(picked().filter((n) => acked.includes(n)), false) }, "Undo acknowledgement") : null) : null;
  const priority = el("input", { type: "checkbox" }), guard = el("input", { type: "checkbox" });
  const resolve = async (ports) => {
    if (ports && !ports.length && !priority.checked && !guard.checked) return;
    if (!confirm(`Change the spanning tree settings of ${sw.name}? Links between switches are not touched.`)) return;
    const log = debugLog(`Resolving on ${sw.name}`, sw.id);
    try {
      const r = await api("/api/stp/fix", { method: "POST", body: JSON.stringify({ switch_id: sw.id, ports, priority: priority.checked, bpdu_guard: guard.checked }) });
      await log.finish(r.unconfirmed ? `${r.written} change(s). Unconfirmed: the switch did not answer the last read, press Refresh.` : r.failed ? `Stopped: ${r.failed}` : r.left.length ? `${r.written} change(s). Still open: ${r.left.join(", ")}` : `${r.written} change(s), read back. Nothing was saved on the switch.`);
    } catch (e) { if (!(e instanceof LoginRequired)) await log.finish(e.message); }
    await reload();
  };
  const post = async (path, body) => {
    try { await api(path, { method: "POST", body: JSON.stringify(body) }); await reload(); } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); }
  };
  const table = el("div", { class: "tables" }, el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, el("th", {}, picks.size ? all : ""), ...["Port", "Name", "Neighbour", "Spanning tree", "Issues"].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...sw.ports.map((p) => el("tr", {},
      el("td", {}, picks.get(p.port) || ""), el("td", { class: "num" }, String(p.port)), el("td", { translate: "no" }, p.name),
      el("td", {}, el("span", { translate: "no" }, p.neighbor), ...(p.types || []).map((t) => el("div", {}, typeMark(t)))), el("td", {}, p.stp || "–"),
      el("td", {}, ...p.issues.map((i) => el("div", {}, i.title)), p.uplink ? el("div", { class: "muted" }, "Link to a switch: advice only") : p.issues.length ? null : "–",
        p.ack ? el("div", { class: "muted" }, el("span", {}, "✓ acknowledged"), " ", el("span", { translate: "no" }, `${p.ack.by}: ${p.ack.reason}`)) : null))))));
  const actions = !sw.writable ? el("p", { class: "muted pad" }, "No write access to this switch: advice only.")
    : !may ? el("div", { class: "card-row" }, el("button", { type: "button", class: "btn light", onclick: () => {
      if (confirm(`Allow configuration changes on ${sw.name}?`)) post("/api/baseline/allow", { switch_id: sw.id, allowed: true });
    } }, "Allow corrections"))
      : el("div", {},
        sw.priority ? el("div", { class: "card-row" }, el("label", {}, priority, " ", el("span", {}, `also set the bridge priority to ${sw.priority.want} (the network recalculates)`))) : null,
        sw.bpdu_guard ? el("div", { class: "card-row" }, el("label", {}, guard, " ", el("span", {}, "also switch BPDU Guard on (whole switch)"))) : null,
        el("div", { class: "card-row" },
          el("button", { type: "button", class: "btn primary", onclick: () => resolve(null) }, "Resolve all but uplinks"),
          el("button", { type: "button", class: "btn light", onclick: () => resolve([...picks].filter(([, box]) => box.checked).map(([port]) => port)) }, "Resolve selected ports"),
          el("button", { type: "button", class: "btn light", onclick: () => {
            if (confirm(`Save the configuration on ${sw.name}? This keeps every unsaved change on the switch.`)) post("/api/baseline/save", { switch_id: sw.id });
          } }, "Save on the switch")));
  $("#sites").replaceChildren(el("div", { class: "status" }, head,
    el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "Spanning tree issues"),
      el("span", { class: "muted", translate: "no" }, sw.site),
      el("span", { class: "muted" }, sw.priority ? `Priority ${sw.priority.have ?? "–"}, recommended ${sw.priority.want}` : "Priority as recommended")),
      sw.ports.some((p) => p.issues.length) ? null : el("p", { class: "pad muted" }, "No port issues."), sw.ports.length ? table : null, acks, actions,
      el("p", { class: "muted pad" }, "Ports are written one at a time and read back; the first failure stops. Writing is not verified on hardware yet."))));
}

// VLANs that the two ends of a link carry differently; what is missing can be added where the switch may be written
function renderVlanLinks(d) {
  const reload = async () => {
    const data = await api("/api/vlan-links");
    if (location.hash === "#/vlan-links") renderVlanLinks(data);
  };
  const name = (id) => d.switches[id]?.name || id;
  const resolve = async (switchId, port, vlans) => {
    if (!vlans.length || !confirm(`Add ${vlans.length} VLAN(s) tagged to port ${port} of ${name(switchId)}?`)) return;
    const log = debugLog(`Adding VLANs on ${name(switchId)}`, switchId);
    try {
      const r = await api("/api/vlan-links/fix", { method: "POST", body: JSON.stringify({ switch_id: switchId, port, vlans }) });
      await log.finish(r.failed ? `Stopped: ${r.failed}` : r.left.length ? `Still missing: ${r.left.join(", ")}` : "Added and read back. Nothing was saved on the switch.");
    } catch (e) { if (!(e instanceof LoginRequired)) await log.finish(e.message); }
    await reload();
  };
  const post = async (path, body) => {
    try { await api(path, { method: "POST", body: JSON.stringify(body) }); await reload(); } catch (e) { if (!(e instanceof LoginRequired)) alert(e.message); }
  };
  const WAY = { untagged: "untagged", tagged: "tagged", none: "not there" };
  const card = (l) => {
    const ends = new Map();                                        // the end that lacks something -> what
    for (const a of l.add) ends.set(a.switch_id, [...(ends.get(a.switch_id) || []), a]);
    const fixes = [...ends].map(([id, list]) => {
      const sw = d.switches[id], ok = list.filter((a) => !a.why_not);
      const picks = ok.map((a) => ({ vlan: a.vlan, box: el("input", { type: "checkbox" }) }));
      for (const p of picks) p.box.checked = true;
      return el("div", {}, el("div", { class: "card-row" }, el("span", { class: "muted" }, "Missing, tagged on the other end"),
        el("a", { href: `#/switch/${encodeURIComponent(id)}`, translate: "no" }, `${sw.name} · ${list[0].port}`),
        ...picks.map((p) => el("label", {}, sw.writable && sw.allowed ? p.box : "", " ", el("span", {}, `VLAN ${p.vlan}`)))),
        ...list.filter((a) => a.why_not).map((a) => el("p", { class: "muted pad" }, `VLAN ${a.vlan}: ${a.why_not}`)),
        !ok.length || !sw.writable ? null : el("div", { class: "card-row" }, sw.allowed
          ? el("button", { type: "button", class: "btn primary", onclick: () => resolve(id, list[0].port, picks.filter((p) => p.box.checked).map((p) => p.vlan)) }, "Add the ticked VLANs")
          : el("button", { type: "button", class: "btn light", onclick: () => {
            if (confirm(`Allow configuration changes on ${sw.name}?`)) post("/api/baseline/allow", { switch_id: id, allowed: true });
          } }, "Allow corrections")));
    });
    return el("section", { class: "card stp-card" }, el("div", { class: "card-head" },
      el("h2", { translate: "no" }, `${name(l.a)} · ${l.a_port ?? "?"} ↔ ${name(l.b)} · ${l.b_port ?? "?"}`)), ...fixes,
      ...l.advice.map((v) => el("p", { class: "muted pad" }, `VLAN ${v.vlan}: ${WAY[v.a]} / ${WAY[v.b]} (advice only)`)));
  };
  $("#sites").replaceChildren(el("div", { class: "status" }, el("div", { class: "toolbar" }, el("h1", {}, "VLAN links"),
    el("span", { class: "muted" }, "Links whose two ends do not carry the same VLANs")),
    el("p", { class: "muted pad" }, "Only missing tagged VLANs are added, on ports in general mode; nothing is removed, so the management VLAN stays. Trunk ports (also Auto-Trunks) are advice only. Writing is not verified on hardware yet."),
    ...(d.links.length ? d.links.map(card) : [el("p", { class: "pad" }, "Both ends of every link carry the same VLANs.")])));
}

// what concerns the switches: their warnings, IGMP and how each answers
function renderNetwork(data) {
  const { polling, switch_warnings: warnings = [] } = data;
  const failed = polling.switches.filter((s) => s.error).length;

  const switches = el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Switch", "Site", "Last poll took", "Last poll", "Result"].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...polling.switches.map((s) => el("tr", { onclick: () => { location.hash = `#/switch/${encodeURIComponent(s.id)}`; } },
      el("td", {}, el("a", { href: `#/switch/${encodeURIComponent(s.id)}` }, s.name)), el("td", {}, s.site), el("td", { class: "num" }, secs(s.seconds)),
      el("td", {}, age(s.last_poll)),
      el("td", { class: s.error ? "failed" : "" }, s.error ? `⚠ ${s.error}` : s.last_poll ? "answered" : "not polled yet")))));

  const igmpFolder = folder("igmp", "IGMP snooping");
  const flag = (node, list) => { const n = list.filter((a) => a.level === "warn").length; node.hint(n ? "warn" : null, `${n} warning${n === 1 ? "" : "s"}`); };

  // IGMP snooping: overview per switch + advice, read only, administrators only
  const igmp = el("section", { class: "card stp-card" }, el("div", { class: "card-head" }, el("h2", {}, "IGMP snooping")), el("p", { class: "muted pad" }, "Reading …"));
  igmpFolder.append(igmp);
  api("/api/igmp").then((d) => {
    flag(igmpFolder, d.advice);
    const yes = (v) => (v === null ? "unknown" : v ? "on" : "off");
    const ports = (n) => (n.length ? n.slice(0, 8).join(", ") + (n.length > 8 ? ` +${n.length - 8}` : "") : "–");
    igmp.replaceChildren(el("div", { class: "card-head" }, el("h2", {}, "IGMP snooping"), el("span", { class: "muted" }, `${d.switches.length} switches read`)),
      el("div", { class: "stp-list" }, ...warnFirst(d.advice).map((a) => el("div", { class: `stp-item ${a.level}` },
        ...adviceBody(a)))),
      el("div", { class: "tables" }, d.switches.length ? el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Switch", "IGMP", "MLD", "VLANs on / off", "Querier VLANs", "Router ports", "Groups"].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...d.switches.map((s) => el("tr", {}, el("td", {}, el("a", { href: `#/switch/${encodeURIComponent(s.id)}` }, s.name)),
          el("td", {}, yes(s.on)), el("td", {}, s.mld ? `${yes(s.mld.on)}, ${s.mld.vlans_on} VLAN${s.mld.vlans_on === 1 ? "" : "s"}` : "–"), el("td", { class: "num" }, `${s.vlans_on} / ${s.vlans_off.length}`), el("td", {}, ports(s.queriers)),
          el("td", {}, ports([...s.router_ports, ...s.router_ports_seen])), el("td", { class: "num" }, String(s.groups)))))) : el("p", { class: "pad" }, "No switch has given IGMP snooping data yet.")),
      el("p", { class: "muted pad" }, d.note));
  }).catch((e) => { igmp.replaceChildren(el("div", { class: "card-head" }, el("h2", {}, "IGMP snooping")), el("p", { class: "muted pad" }, e instanceof LoginRequired ? "" : e.message)); });

  const perSwitch = folder("switches", "Per switch", el("section", { class: "card per-switch" }, el("div", { class: "card-head" }, el("h2", {}, "Per switch"),
    el("span", { class: "muted" }, "not answering first, then the slowest")), switches));
  if (failed) perSwitch.hint("bad", `${failed} not answering`);

  const switchWarnings = warnings.length ? folder("warnings", "Switch warnings", el("div", { class: "card warnings", role: "alert" }, ...warnings.map((w) => el("p", {}, "⚠ ", w)))) : null;
  if (switchWarnings) switchWarnings.hint("warn", `${warnings.length} warning${warnings.length === 1 ? "" : "s"}`);

  $("#sites").replaceChildren(el("div", { class: "status" },
    el("div", { class: "toolbar" }, el("h1", {}, "Network"), el("span", { class: "muted" }, "what the switches report; read only")),
    ...[switchWarnings, igmpFolder, perSwitch].filter(Boolean)));
}

// what the app itself made the disk write; a day's figure needs an hour to mean something
function writtenText(written, ran) {
  if (written === null) return "–";
  const day = ran >= 3600 ? [" · ", el("span", {}, `about ${bytes((written / ran) * 86400)} per day`)] : [];
  return el("span", {}, el("span", {}, `${bytes(written)} since the start`), ...day);
}

function renderStatus(data) {
  const { polling, host, app, access, history, warnings } = data;
  const cert = access.certificate;
  const certText = cert.expires ? `${new Date(cert.expires * 1000).toLocaleDateString()} (${cert.mode})`
    : cert.mode === "off" ? "none here: the reverse proxy has it" : "cannot be read";
  const failed = polling.switches.filter((s) => s.error).length;
  const serverWarnings = warnings.length ? el("div", { class: "card warnings", role: "alert" }, ...warnings.map((w) => el("p", {}, "⚠ ", w))) : null;
  const server = folder("server", "Server", ...[serverWarnings,
    el("div", { class: "grid-cards" },
      facts("Polling", [
        ["Interval", forHow(polling.interval)],
        ["Reading all switches takes", polling.round === null ? "–" : `${secs(polling.round)}; the next round starts ${forHow(polling.interval)} after the last one began`],
        ["Switches polled", `${polling.switches.length}, ${polling.parallel} at a time`],
        ["Do not answer", String(failed)], ["Disabled", String(polling.disabled)]]),
      facts("Host", [
        ["System", `${host.system}, Python ${host.python}`],
        ["CPU", `${host.cpus} core${host.cpus === 1 ? "" : "s"}${host.load.length ? `, load ${host.load.join(" / ")}` : ""}`],
        ["Memory", `${percent(host.memory)} used of ${bytes(host.memory_total)}`],
        ["we", bytes(host.app_memory)],
        ["Disk (data)", `${bytes(host.disk_free)} free of ${bytes(host.disk_total)}`],
        ["we", bytes(host.app_disk)],
        ["Up for", forHow(host.uptime)]]),
      facts("App", [
        ["Version", app.version], ["Running for", forHow(history.now - app.started)],
        ["Database", bytes(app.database)], ["Log files", app.log === null ? "no log file" : bytes(app.log)],
        ["Written to disk", writtenText(app.written, history.now - app.started)],
        ["Errors, last 24 h", String(app.errors.length)]]),
      facts("Access", [
        ["Logged in now", String(access.sessions)], ["Failed logins, 24 h", String(access.failed)],
        ["Refused as too many", String(access.blocked)], ["Certificate until", certText]])),
    el("div", { class: "grid-charts" },
      timeChart("CPU load", "of all cores, 5-minute average", history.rows, 1, history),
      timeChart("Memory used", "of the whole host", history.rows, 2, history),
      timeChart("Time for one polling round", `reading all switches; the next round starts ${forHow(polling.interval)} after the last one began`,
        history.rows.map((r) => r.map((v, i) => (i === 3 && v !== null ? v * polling.interval / 100 : v))), 3, history, secs, niceSeconds))].filter(Boolean));
  api("/api/health").then((d) => { const n = (d.server || []).filter((w) => !w.by && !w.key.startsWith("community:")).length; server.hint(n ? "warn" : null, `${n} new warning${n === 1 ? "" : "s"}`); }).catch(() => {});
  const errors = app.errors.length ? folder("errors", `Errors of the last 24 hours (${app.errors.length})`, el("div", { class: "card errors" },
    ...app.errors.slice().reverse().map((e) => el("p", {}, el("span", { class: "muted" }, `${stamp(e.when)} · ${e.source} · `), e.text)))) : null;
  if (errors) errors.hint("bad", "errors since the start of the last 24 hours");
  const tableBody = el("tbody"), tableNote = el("p", { class: "muted pad" }, "looking …");
  const overview = el("section", { class: "card titled" }, el("div", { class: "card-head" }, el("h2", {}, "Time per table"),
    el("span", { class: "muted" }, "last poll of each switch, average over the switches; the tables are read four at a time, so the shares add up to more than the round")),
    tableNote, el("div", { class: "scroll" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, ...["Table", "Switches", "Rows (average)", "Time, average (ms)", "Time, slowest (ms)", "Share of all"].map((h) => el("th", {}, h)))), tableBody)));
  // one switch, its tables one after the other: tells a slow switch from a slow program
  let chosen = "";
  const choices = [];
  const run = el("button", { class: "btn light", type: "button" }, "Measure");
  const result = el("div", {}), said = el("p", { class: "muted pad", role: "status" });
  const { picker, filter, list, drawList } = switchPicker(choices, "Switch to measure", (id) => { chosen = id; if (id) said.textContent = ""; });
  api("/api/sites").then((d) => {
    for (const site of d.sites) for (const sw of [...site.switches, ...(site.routers || [])]) if (!sw.disabled) choices.push({ id: sw.id, site: site.name, name: sw.name });
    drawList();
  }).catch(() => {});
  run.onclick = async () => {
    if (!chosen) { said.textContent = "Choose a switch first."; return; }
    run.disabled = filter.disabled = true; list.hidden = true;
    said.textContent = "Reading the tables one after the other … this takes about as long as a poll of that switch.";
    result.replaceChildren();
    try {
      const m = await api("/api/status/measure", { method: "POST", body: JSON.stringify({ switch_id: chosen }) });
      said.textContent = `One single request: ${m.request_ms} ms (best of 3). All ${m.tables.length} tables one after the other: ${(m.total_ms / 1000).toFixed(1)} s.`;
      result.replaceChildren(el("div", { class: "scroll" }, el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Table", "Time (ms)", "Rows", "Answers", "ms per answer"].map((h) => el("th", {}, h)))),
        el("tbody", {}, ...m.tables.map((t) => el("tr", {}, el("td", {}, t.table, t.error ? el("small", { class: "muted" }, ` ${t.error}`) : null),
          el("td", { class: "num" }, String(t.ms)), el("td", { class: "num" }, String(t.rows)), el("td", { class: "num" }, String(t.requests)),
          el("td", { class: "num" }, t.requests ? String(Math.round(t.ms / t.requests)) : "–")))))));
    } catch (e) { said.textContent = e instanceof LoginRequired ? "" : e.message; }
    run.disabled = filter.disabled = false;
  };
  const one = el("section", { class: "card titled" }, el("div", { class: "card-head" }, el("h2", {}, "Measure one switch"),
    el("span", { class: "muted" }, "reads every table of a poll one at a time and times it; nothing is stored")), el("div", { class: "pick-row" }, picker, run), said, result);
  const perTable = folder("tables", "Polling: time per table", one, overview);
  api("/api/status/tables").then((d) => {
    tableNote.textContent = d.rows.length ? `${d.switches} switch${d.switches === 1 ? "" : "es"} polled since the program started` : "Nothing yet: it fills with the first poll.";
    tableBody.replaceChildren(...d.rows.map((r) => el("tr", {}, el("td", {}, r.table), el("td", { class: "num" }, String(r.switches)), el("td", { class: "num" }, String(r.rows_avg)),
      el("td", { class: "num" }, String(r.ms_avg)), el("td", { class: "num" }, String(r.ms_max)), el("td", { class: "num" }, `${r.share} %`))));
  }).catch((e) => { tableNote.textContent = e instanceof LoginRequired ? "" : e.message; });
  $("#sites").replaceChildren(el("div", { class: "status" },
    el("div", { class: "toolbar" }, el("h1", {}, "Server status"), el("span", { class: "muted" }, "of this server and its polling; the figures stay here")),
    ...[server, perTable, databaseCard(), errors].filter(Boolean)));
}

// F27: looks at the database only when asked; the last result is kept by the server until it restarts
function databaseCard() {
  const said = el("p", { class: "muted pad", role: "status" }), result = el("div", {});
  const run = el("button", { class: "btn light refresh", type: "button" }, "Check now");
  const node = folder("database", "Database check", el("section", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Database check"),
    el("span", { class: "muted" }, "reads the whole database and looks for damage; nothing is changed"), el("span", { class: "spacer" }), run), said, result));
  const size = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.ceil(n / 1024)} kB`);
  const show = (d) => {
    if (!d.when) { said.textContent = "Not checked since the program started."; return; }
    const good = !d.problems.length;
    node.hint(good ? null : "bad", "the database check found problems");
    said.textContent = `Checked ${stamp(d.when)} in ${d.took_ms} ms.`;
    result.replaceChildren(el("p", { class: good ? "pad" : "pad alert" }, good ? "No damage found." : `Problems found: ${d.problems.join("; ")}`),
      el("p", { class: "pad muted" }, `File ${size(d.file_bytes)} · write-ahead log ${size(d.wal_bytes)} · ${d.pages} pages of ${d.page_bytes} bytes, ${d.free_pages} free`),
      el("div", { class: "scroll" }, el("table", { class: "ports" }, el("thead", {}, el("tr", {}, el("th", {}, "Table"), el("th", {}, "Rows"))),
        el("tbody", {}, ...d.tables.map((t) => el("tr", {}, el("td", { translate: "no" }, t.name), el("td", { class: "num" }, String(t.rows))))))));
  };
  run.onclick = async () => {
    run.disabled = true; said.textContent = "Checking …";
    try { show(await api("/api/status/database", { method: "POST", body: "{}" })); } catch (e) { said.textContent = e instanceof LoginRequired ? "" : e.message; }
    run.disabled = false;
  };
  api("/api/status/database").then(show).catch(() => {});
  return node;
}
