// "Find as you type" in the top bar. Device text only as text nodes.
"use strict";

let wantPort = null;                  // { id, port } to select when that switch page opens
let findItems = [], findLoaded = 0, findHits = [], findAt = 0;

async function loadFind() {
  if (Date.now() - findLoaded < 30000) return;
  findLoaded = Date.now();
  const [devices, found] = await Promise.all([api("/api/devices"),
    me.can_discover ? api("/api/discovered") : null]).catch(() => [null, null]);
  if (!devices) { findLoaded = 0; return; }
  const known = (found ? found.entries : []).filter((e) => !e.switch_id).map((e) => ({
    host: e.host, switch: null, port: null, name: e.name || e.host, site: "discovered, not added", words: [e.host, e.model, e.ptr] }));
  findItems = [...devices.items, ...known].map((i) => ({ ...i, text: [i.name, ...i.words].join(" ").toLowerCase() }));
  showFind();
}

function openHit(hit) {
  $("#find").value = ""; $("#find").blur(); showFind();
  if (!hit.switch) { discFilter = hit.host; location.hash = "#/"; render().then(() => $(".discovered")?.scrollIntoView()); return; }
  wantPort = hit.port === null ? null : { id: hit.switch, port: hit.port };
  const hash = `#/switch/${encodeURIComponent(hit.switch)}`;
  if (location.hash === hash) render(); else location.hash = hash;
}

function showFind() {
  const box = $("#find-results"), words = $("#find").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  box.hidden = !words.length;
  if (!words.length) return;
  const all = findItems.filter((i) => words.every((w) => i.text.includes(w)));
  findHits = all.slice(0, 12);
  findAt = Math.max(0, Math.min(findAt, findHits.length - 1));
  box.replaceChildren(...findHits.map((hit, n) => el("button", { type: "button", class: n === findAt ? "hit on" : "hit",
    onpointerdown: (e) => { e.preventDefault(); openHit(hit); }, onclick: () => openHit(hit) },
    el("b", {}, deviceName(hit.name)),
    el("span", {}, hit.port !== null ? `${hit.switch_name}, port ${hit.port} · ${hit.site}` : hit.site),
    el("small", {}, hit.words.filter((w) => w && w !== hit.name && (readable(w) || HEX_ID.test(w))).join(" · ")))),
    el("p", {}, !all.length ? "Nothing found." : all.length > findHits.length ? `${all.length - findHits.length} more: keep typing.` : ""));
}

$("#find").addEventListener("focus", loadFind);
$("#find").addEventListener("input", () => { findAt = 0; loadFind(); showFind(); });
$("#find").addEventListener("blur", () => { $("#find-results").hidden = true; });
$("#find").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); findAt += e.key === "ArrowDown" ? 1 : -1; showFind(); }
  else if (e.key === "Enter" && findHits[findAt] && !$("#find-results").hidden) openHit(findHits[findAt]);
  else if (e.key === "Escape") { $("#find").value = ""; showFind(); }
});
document.addEventListener("keydown", (e) => {         // "/" jumps to the search
  if (e.key !== "/" || e.target.closest("input, textarea, select, dialog") || $("#app").hidden) return;
  e.preventDefault(); $("#find").focus();
});
