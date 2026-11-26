// Minimal UI (Phase 3). Security: device data is only ever inserted via textContent.
"use strict";
const $ = (s) => document.querySelector(s);

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k === "onclick") e.addEventListener("click", v);
    else e.setAttribute(k, v);
  }
  for (const c of children) e.append(c instanceof Node ? c : document.createTextNode(c ?? ""));
  return e;
}

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) } });
  if (r.status === 401) { showLogin(); throw new Error("login required"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

function show(id) {
  for (const s of ["#login", "#sites", "#switch"]) $(s).hidden = s !== id;
}

function showLogin() { show("#login"); $("#logout").hidden = true; $("#who").textContent = ""; }

function age(ts) {
  if (!ts) return "never";
  const s = Math.round(Date.now() / 1000 - ts);
  return s < 120 ? `${s} s ago` : s < 7200 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
}

function vlanColor(vid, colors) {
  if (colors[vid]) return colors[vid];
  return `hsl(${(Number(vid) * 137.508) % 360} 55% 42%)`;  // stable fallback color
}

async function loadSites() {
  const me = await api("/api/me");
  $("#who").textContent = me.user; $("#logout").hidden = false;
  document.title = me.title; $("#title").textContent = me.title;
  const data = await api("/api/sites");
  const root = $("#sites"); root.replaceChildren();
  for (const site of data.sites) {
    const list = el("div", { class: "switches" });
    list.hidden = true;
    for (const sw of site.switches) {
      const ok = sw.last_ok && !sw.error;
      list.append(el("div", { class: "sw", onclick: () => loadSwitch(sw.id) },
        el("strong", {}, sw.name), el("div", { class: "muted" }, sw.host),
        el("div", {}, sw.summary ? `${sw.summary.model || "?"} · ${sw.summary.ports_up}/${sw.summary.ports_total} up` : ""),
        el("div", { class: "state " + (ok ? "ok" : "bad") }, ok ? `updated ${age(sw.last_ok)}` : (sw.error || "no data yet"))));
    }
    const h = el("h2", { onclick: () => { list.hidden = !list.hidden; } },
      `${site.name} `, el("span", { class: "muted" }, `${site.description} (${site.switches.length})`));
    root.append(el("div", { class: "site" }, h, list));
  }
  show("#sites");
}

async function loadSwitch(id) {
  const root = $("#switch");
  root.replaceChildren(el("p", {}, "Loading ...")); show("#switch");
  const sw = await api(`/api/switches/${encodeURIComponent(id)}`);
  const d = sw.data;
  root.replaceChildren(
    el("p", {}, el("button", { onclick: loadSites }, "← Sites")),
    el("h2", {}, `${sw.site.name} / ${sw.name} (${sw.host})`),
    el("p", { class: "muted" }, `${d ? d.model : ""} · data ${age(sw.last_ok)}${sw.error ? " · last poll failed: " + sw.error : ""}`));
  if (!d) return;
  const vlanTag = (v) => {
    const s = el("span", { class: "vlan" }, `${v} ${d.vlans[v] || ""}`.trim());
    s.style.background = vlanColor(v, sw.vlan_colors);  // CSSOM: allowed by CSP
    return s;
  };
  const rows = d.ports.map((p) => el("tr", {},
    el("td", {}, String(p.port)), el("td", {}, p.oper), el("td", {}, p.alias),
    el("td", {}, ...(p.untagged.length ? p.untagged.map(vlanTag) : [p.pvid ? `PVID ${p.pvid}` : "-"])),
    el("td", {}, ...(p.tagged.length ? p.tagged.map(vlanTag) : ["-"])),
    el("td", {}, p.lldp ? (p.lldp.sys_name || p.lldp.port_id || "") : "")));
  root.append(el("table", {}, el("thead", {}, el("tr", {}, ...["Port", "Link", "Description", "Untagged", "Tagged", "Neighbor"].map((t) => el("th", {}, t)))),
    el("tbody", {}, ...rows)));
}

$("#login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  $("#login-error").textContent = "";
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify({ username: f.get("username"), password: f.get("password") }) });
    ev.target.reset(); await loadSites();
  } catch (e) { $("#login-error").textContent = e.message; }
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }).catch(() => {}); showLogin(); });
loadSites().catch(() => {});
