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

  const real = window.fetch.bind(window);
  window.fetch = async (url, opts = {}) => {
    if (!String(url).startsWith("/api/")) return real(url, opts);
    const method = opts.method || "GET";
    if (url === "/api/login") { loggedIn = true; return reply({ ok: true }); }
    if (url === "/api/logout") { loggedIn = false; return reply({ ok: true }); }
    if (url === "/api/login-page" && method === "GET") return reply(answers[url]);
    if (!loggedIn) return reply({ detail: "login required" }, 401);
    if (url === "/api/session") return reply({ ok: true });
    const made = simulate(method, String(url), opts.body ? JSON.parse(opts.body) : {});
    if (made) return reply(made);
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
