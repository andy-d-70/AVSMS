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

  const real = window.fetch.bind(window);
  window.fetch = async (url, opts = {}) => {
    if (!String(url).startsWith("/api/")) return real(url, opts);
    const method = opts.method || "GET";
    if (url === "/api/login") { loggedIn = true; return reply({ ok: true }); }
    if (url === "/api/logout") { loggedIn = false; return reply({ ok: true }); }
    if (url === "/api/login-page" && method === "GET") return reply(answers[url]);
    if (!loggedIn) return reply({ detail: "login required" }, 401);
    if (url === "/api/session") return reply({ ok: true });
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
  banner.textContent = "Demo with made-up data - nothing is saved. Any user name and password work.";
  Object.assign(banner.style, { position: "fixed", right: "12px", bottom: "12px", zIndex: 1000, padding: "6px 12px",
    borderRadius: "6px", background: "#f4c542", color: "#1a2033", font: "600 13px sans-serif", pointerEvents: "none" });
  document.body.append(banner);
})();
