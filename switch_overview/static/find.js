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
  findItems = [...devices.items, ...known].map((i) => ({ ...i, text: [i.name, ...i.words, i.mac || ""].join(" ").toLowerCase() }));
  showFind();
}

function openHit(hit) {
  $("#find").value = ""; $("#find").blur(); showFind();
  if (hit.vlanId) { location.hash = `#/vlans/${hit.vlanId}`; return; }
  if (hit.maker) { location.hash = `#/devices/${encodeURIComponent(hit.maker)}`; return; }
  if (!hit.switch) { discFilter = hit.host; location.hash = "#/"; render().then(() => $(".discovered")?.scrollIntoView()); return; }
  wantPort = hit.port === null ? null : { id: hit.switch, port: hit.port };
  const hash = `#/switch/${encodeURIComponent(hit.switch)}`;
  if (location.hash === hash) render(); else location.hash = hash;
}

function showFind() {
  const box = $("#find-results"), words = $("#find").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  box.hidden = !words.length;
  if (!words.length) return;
  // a MAC address may be typed with any separators: 00:1b:..., 00-1B-..., 001b.2c3d.4e5f
  const hex = (w) => (/^[0-9a-f]{2,4}([-.:][0-9a-f]{0,4})+$/.test(w) ? w.replace(/[-.:]/g, "") : "");
  const all = findItems.filter((i) => words.every((w) => i.text.includes(w) || (i.mac && hex(w).length >= 4 && i.mac.includes(hex(w)))));
  // "17" or "vlan 17": straight to the list of its ports
  const vlan = /^(?:vlan ?)?(\d{1,4})$/.exec(words.join(" "));
  const jump = vlan && Number(vlan[1]) >= 1 && Number(vlan[1]) <= 4094
    ? [{ vlanId: Number(vlan[1]), name: `VLAN ${Number(vlan[1])}`, port: null, site: "every switch and port with it", words: [] }] : [];
  // "vendor acme" or "maker:acme": the devices of that vendor, in one list
  const maker = /^(?:vendor|maker)[: ]\s*(.+)$/.exec($("#find").value.trim().toLowerCase());
  if (maker && me.features.includes("vendors")) jump.push({ maker: maker[1], name: `Devices of ${maker[1]}`, port: null, site: "every client device of that vendor (a pattern: acme, axis*, -axis bar), in a list", words: [] });
  // "neighbour core" or "neighbor:core": the devices behind a neighbour of that name
  const near = /^neighbou?r[: ]\s*(.+)$/.exec($("#find").value.trim().toLowerCase());
  if (near && me.features.includes("vendors")) jump.push({ maker: `neighbour:${near[1]}`, name: `Devices behind ${near[1]}`, port: null, site: "every client device on a port with that neighbour, in a list", words: [] });
  // a switch is one result; the ports of other switches where it is seen follow it, set apart
  const own = new Set(all.filter((i) => i.switch && i.port === null && !i.mac).map((i) => i.switch));
  const at = findItems.filter((i) => own.has(i.of)).map((i) => ({ ...i, seenAt: true }));
  const results = [...all.filter((i) => !own.has(i.of)), ...at];
  findHits = [...jump, ...results].slice(0, 12);
  findAt = Math.max(0, Math.min(findAt, findHits.length - 1));
  const first = findHits.findIndex((hit) => hit.seenAt);
  box.replaceChildren(...findHits.flatMap((hit, n) => [n === first ? el("p", { class: "hit-part" }, "Ports where it is seen") : null, el("button", { type: "button", class: n === findAt ? "hit on" : "hit",
    onpointerdown: (e) => { e.preventDefault(); openHit(hit); }, onclick: () => openHit(hit) },
    el("b", {}, deviceName(hit.name)),
    el("span", {}, hit.port !== null ? `${hit.switch_name}, port ${hit.port} · ${hit.site}` : hit.site),
    el("small", {}, [...hit.words.filter((w) => w && w !== hit.name && (readable(w) || HEX_ID.test(w))),
      ...(hit.mac ? [hit.vlan ? `VLAN ${hit.vlan}` : "", hit.uplink ? "behind a link to another switch" : "", `seen ${age(hit.seen)}`] : [])]
      .filter(Boolean).join(" · ")))]).filter(Boolean),
    el("p", {}, !findHits.length ? "Nothing found." : results.length + jump.length > findHits.length ? `${results.length + jump.length - findHits.length} more: keep typing.` : ""));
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
