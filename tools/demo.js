// Static demo: answers the UI's API requests from recorded data. Nothing is sent
// anywhere and nothing is saved. Loaded before the UI scripts.
"use strict";

(() => {
  const NOTE = "This is a demo: changes are not saved.";
  const { built, answers } = window.DEMO;
  const shift = Date.now() / 1000 - built;
  let loggedIn = true;

  // keep "updated 2 min ago" believable: move recorded times to now
  const now = (v) => {
    if (typeof v === "number") return v > built - 86400 && v < built + 86400 ? v + shift : v;
    if (Array.isArray(v)) return v.map(now);
    if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, now(x)]));
    return v;
  };
  const reply = (body, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

  // --- switch actions, simulated in this page only: patching, PoE restart, Locate, Dark mode ---------
  const sim = {};
  const state = (id) => (sim[id] ||= { job: null, unsaved: [], log: null, poe: {}, leds: [1, 1, 1], led: null, last: [] });
  const data = (id) => answers[`/api/switches/${id}`].data;
  const later = (ms, what) => setTimeout(what, ms);
  const setVlan = (port, vlan) => { port.pvid = vlan; port.untagged = [vlan]; };
  const lines = (s, ...more) => { s.log = { id: Date.now(), lines: more }; };

  function check(id, wanted, vlan) {
    const found = data(id).ports.filter((p) => wanted.includes(p.port)).map((p) => {
      const names = (p.neighbors || []).map((n) => n.sys_name || n.address).filter(Boolean);
      const reason = (p.tagged || []).length ? "has tagged VLANs" : p.alias === "Uplink" ? "a link to another switch" : "";
      return { port: p.port, alias: p.alias || "", now: p.pvid, ok: !reason, reason, poe: p.poe === "delivering", neighbor: names.join(", ") };
    });
    return { ports: found, warning: "", names: data(id).vlans || {}, unsaved: state(id).unsaved };
  }

  function patch(id, moves, save, step) {
    const s = state(id);
    s.job = { state: "running", step: "patching", ports: Object.fromEntries(moves.map((m) => [m.port, { state: "patching" }])) };
    s.last = moves;
    lines(s, "Demo: nothing is sent to any switch.", "Checking the ports and the uplink …",
      ...moves.map((m) => `Port ${m.port}: VLAN ${m.from} → ${m.to}`));
    later(1800, () => {
      for (const m of moves) {
        setVlan(data(id).ports.find((p) => p.port === m.port), m.to);
        s.unsaved = s.unsaved.filter((e) => e.port !== m.port);
        if (!save) s.unsaved.push({ port: m.port, from: m.from, to: m.to, by: "demo" });
      }
      if (save) s.unsaved = [];
      s.log.lines.push("Read back: ok", save ? "Configuration saved." : "Not saved.");
      s.job = { state: "done", saved: save, undo: step !== "undo", ports: Object.fromEntries(moves.map((m) => [m.port, { state: "ok" }])) };
    });
  }

  function simulate(method, url, body) {
    const unsaved = url === "/api/patch/unsaved";
    if (unsaved) return { switches: [] };
    let m = /^\/api\/patch\/switch\/([^/?]+)$/.exec(url);
    if (m) { const s = state(m[1]); return { enabled: true, available: true, job: s.job, unsaved: s.unsaved, log: s.log }; }
    m = /^\/api\/writes\/switch\/([^/?]+)$/.exec(url);
    if (m) { const s = state(m[1]); return { enabled: true, ready: true, leds: s.leds, jobs: { ...s.poe, ...(s.led ? { leds: s.led } : {}) } }; }
    m = /^\/api\/switches\/([^/]+)\/(patch\/preview|patch\/undo|patch|save|locate|dark-mode|ports\/(\d+)\/poe-restart)$/.exec(url);
    if (!m || method !== "POST") return null;
    const [, id, what, port] = m, s = state(id);
    if (what === "patch/preview") return check(id, body.ports, body.vlan);
    if (what === "patch") patch(id, body.ports.map((p) => ({ port: p.port, from: p.was, to: body.vlan })), body.save, "patch");
    else if (what === "patch/undo") patch(id, s.last.map((x) => ({ port: x.port, from: x.to, to: x.from })), true, "undo");
    else if (what === "save") { s.unsaved = []; s.job = { state: "done", saved: true, ports: {} }; }
    else if (what === "dark-mode") s.leds = body.on ? [0, 0, 0] : [1, 1, 1];
    else if (what === "locate") {
      s.led = { state: "running", text: "The LEDs are blinking (demo) …" };
      later(10000, () => { s.led = { state: "done", text: "Done: the LEDs are as before." }; });
    } else {
      s.poe[port] = { state: "running", text: "PoE is off …" };
      later(5000, () => { s.poe[port] = { state: "done", text: "PoE is on again (demo)." }; });
    }
    return { ok: true };
  }

  // --- alarms, messages and adding a found switch ---------------------------------------------------
  const copy = (v) => JSON.parse(JSON.stringify(v));

  function alarms(url, body) {
    const h = answers["/api/health"], by = body.ack === false ? null : "demo";
    let m;
    if ((m = /^\/api\/switches\/([^/]+)\/offline$/.exec(url))) h.silent.filter((s) => s.id === m[1]).forEach((s) => { s.acked = by; });
    else if ((m = /^\/api\/switches\/([^/]+)\/problems$/.exec(url))) {
      h.attention.filter((s) => s.id === m[1]).forEach((s) => { s.problems = s.problems.filter((p) => p !== body.problem); });
    } else if (url === "/api/health/server") h.server.filter((w) => w.key === body.key).forEach((w) => { w.by = by; });
    else if (url === "/api/health/ack-all") {
      h.silent.forEach((s) => { s.acked = "demo"; });
      h.attention = [];
      h.server.forEach((w) => { w.by = "demo"; });
    } else return null;
    h.attention = h.attention.filter((s) => s.problems.length);
    h.hardware = h.attention.length;
    h.offline = h.silent.filter((s) => !s.acked).length;
    h.warnings = h.server.filter((w) => !w.by).map((w) => w.text);
    return { ok: true, acknowledged: 1 };
  }

  function messages(url, body) {
    const box = answers["/api/intercom"], time = Date.now() / 1000 - shift;
    let m;
    const ack = (item) => { if (!item.acked) Object.assign(item, { acked: true, new: false, acks: [...item.acks, { by: "demo", at: time }] }); };
    if ((m = /^\/api\/intercom\/(\d+)\/(ack|delete)$/.exec(url))) {
      if (m[2] === "ack") box.items.filter((i) => i.id === Number(m[1])).forEach(ack);
      else box.items = box.items.filter((i) => i.id !== Number(m[1]));
    } else if (url === "/api/intercom/bulk/ack") box.items.filter((i) => body.ids.includes(i.id)).forEach(ack);
    else if (url === "/api/intercom/bulk/delete") box.items = box.items.filter((i) => !body.ids.includes(i.id));
    else if (url === "/api/intercom/announce") {
      box.items.unshift({ ...copy(box.items[0] || { meta: {} }), id: Math.round(time), at: time, changed: time, kind: "announce", username: "demo",
        to_kind: "all", text: String(body.text).slice(0, 1000), mine: true, new: false, acked: false, acks: [] });
    } else if (url === "/api/intercom/prefs") Object.assign(box, body);
    else if (url !== "/api/intercom/read") return null;
    return box;
  }

  // a found switch joins a site: made from a demo switch, and linked to the one that saw it
  function addFound(url, body) {
    const m = /^\/api\/discovered\/([^/]+)\/add$/.exec(url);
    if (!m) return null;
    const host = decodeURIComponent(m[1]), entry = answers["/api/discovered"].entries.find((e) => e.host === host);
    if (!entry || entry.switch_id || !entry.switch) return null;
    const sites = answers["/api/sites"].sites, model = sites.flatMap((s) => s.switches).find((s) => s.id === "foh-rack");
    let site = body.site === "new" ? null : sites.find((s) => s.id === (body.site === "this" ? entry.this_site?.id : body.site_id));
    const id = `added-${host.replace(/\W/g, "-")}`, name = String(body.name || entry.name).slice(0, 64);
    if (!site) {
      const title = String(body.site_name || "New site").slice(0, 64);
      site = { ...copy(sites[0]), id: `site-${id}`, name: title, plain: title, label: title, description: "", parent: "", added: true, switches: [], routers: [] };
      sites.push(site);
    }
    const where = { id: site.id, name: site.name };
    site.switches.push({ ...copy(model), id, name, host, added: true, in_sites: [where], rack: "" });
    const page = copy(answers["/api/switches/foh-rack"]);
    Object.assign(page, { id, name, host, added: true, rack: null, site: where, in_sites: [where], changes: [] });
    page.data.ports.forEach((p) => { p.neighbors = []; });
    answers[`/api/switches/${id}`] = page;
    answers[`/api/switches/${id}/devices`] = { days: 30, items: [] };
    answers[`/api/port-limits/${id}`] = copy(answers["/api/port-limits/foh-rack"]);
    answers[`/api/switches/${id}/snmp`] = copy(answers["/api/switches/foh-rack/snmp"]);
    const map = answers["/api/topology?site="], like = map.nodes.find((n) => n.id === "foh-rack");
    map.nodes.push({ ...copy(like), id, name, host, site_id: site.id, site_name: site.name, problems: [] });
    Object.assign(entry, { switch_id: id, site: where, added: true });
    const h = answers["/api/health"];
    h.switches += 1;
    h.changes += 1;
    return { switch_id: id, site_id: site.id };
  }

  const real = window.fetch.bind(window);
  window.fetch = async (url, opts = {}) => {
    if (!String(url).startsWith("/api/")) return real(url, opts);
    const method = opts.method || "GET";
    if (url === "/api/login") { loggedIn = true; return reply({ ok: true }); }
    if (url === "/api/logout") { loggedIn = false; return reply({ ok: true }); }
    if (url === "/api/login-page" && method === "GET") return reply(answers[url]);
    if (!loggedIn) return reply({ detail: "login required" }, 401);
    if (url === "/api/session") return reply({ ok: true });
    const sent = opts.body ? JSON.parse(opts.body) : {};
    const made = simulate(method, String(url), sent)
      || (method === "POST" ? alarms(String(url), sent) || messages(String(url), sent) || addFound(String(url), sent) : null);
    if (made) return reply(url.startsWith("/api/intercom") ? now(made) : made);
    if (method !== "GET") return reply({ detail: NOTE }, 403);
    let path = String(url).replace(/\?live=true$/, "");
    const several = /^\/api\/topology\?site=[^&]*&/.test(path);
    if (several) {                  // several sites together: derived from the recorded map of all
      const chosen = new URLSearchParams(path.split("?")[1]).getAll("site"), all = answers["/api/topology?site="];
      const nodes = all.nodes.map((n) => ({ ...n, external: !chosen.includes(n.site_id) }));
      const inside = new Set(nodes.filter((n) => !n.external).map((n) => n.id));
      return reply(now({ ...all, layout: null, nodes, devices: all.devices.filter((d) => inside.has(d.switch)) }));
    }
    return path in answers ? reply(now(answers[path])) : reply({ detail: "not part of the demo" }, 404);
  };

  const banner = document.createElement("div");
  banner.textContent = "Demo with made-up data - switch actions are simulated, nothing is saved.";
  Object.assign(banner.style, { position: "fixed", right: "12px", bottom: "12px", zIndex: 1000, padding: "6px 12px",
    borderRadius: "6px", background: "#f4c542", color: "#1a2033", font: "600 13px sans-serif", pointerEvents: "none" });
  document.body.append(banner);
})();
