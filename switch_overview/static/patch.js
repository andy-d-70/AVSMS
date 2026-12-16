"use strict";
// Patching on the switch page: choose ports on the front panel, a VLAN, look at what will happen, patch and save.
// The work runs on the server; this page only asks and shows. Uses el(), api() of app.js. No innerHTML.

const patchPicked = new Map();      // switch id -> Set of ports while selecting; survives the page drawing itself again
const patchVlan = new Map();        // switch id -> the VLAN chosen in the list, for the same reason

function patchUi(sw, d) {
  let data = { enabled: false, available: false, job: null, unsaved: [] }, timer = 0, root = null, ports = [], last = null, shift = false, note = "";
  const base = `/api/switches/${encodeURIComponent(sw.id)}`;
  const tools = el("span", {}), bar = el("div", {});
  const picked = () => patchPicked.get(sw.id);
  const running = () => data.job?.state === "running";
  const vlanText = (v, names = d.vlans || {}) => (v === null ? "–" : names[v] ? `${v} ${names[v]}` : String(v));

  const load = async () => {
    clearTimeout(timer);
    try { data = await api(`/api/patch/switch/${encodeURIComponent(sw.id)}`); } catch (e) { note = e.message; }
    draw();
    if (running() && tools.isConnected) timer = setTimeout(load, 1500);
  };
  const mark = () => {
    if (!root) return;
    root.querySelectorAll("g.port").forEach((g, i) => g.classList.toggle("patch-picked", !!picked()?.has(ports[i]?.port)));
  };
  const toggle = (n) => {
    const set = picked();
    if (shift && last !== null) for (const p of ports) { if (p.port >= Math.min(last, n) && p.port <= Math.max(last, n)) set.add(p.port); }
    else if (set.has(n)) set.delete(n);
    else set.add(n);
    last = n;
    draw();
  };

  const saveNow = async () => {
    note = "Saving, don't unplug the switch …";
    draw();
    try { await api(`${base}/save`, { method: "POST" }); note = "Saved. You can unplug the switch."; }
    catch (e) { note = e.message; }
    load();
  };
  const undo = async () => {
    if (!window.confirm("Put the ports of the last patch back into the VLAN they had?")) return;
    note = "";
    try { await api(`${base}/patch/undo`, { method: "POST" }); } catch (e) { note = e.message; }
    load();
  };

  // what will happen, before it does
  const preview = (found, vlan) => {
    const box = el("dialog", { class: "dialog", "aria-label": "Patch ports" });
    const todo = found.ports.filter((p) => p.ok && p.now !== vlan), refused = found.ports.filter((p) => !p.ok);
    const restart = new Map(todo.filter((p) => p.poe).map((p) => [p.port, el("input", { type: "checkbox", "aria-label": `Restart the device on port ${p.port}` })]));
    for (const c of restart.values()) c.checked = true;
    const later = el("input", { type: "checkbox" }), msg = el("p", { class: "error" });
    const go = el("button", { class: "btn primary", type: "button" }, "Patch and save");
    later.addEventListener("change", () => { go.textContent = later.checked ? "Patch" : "Patch and save"; });
    go.disabled = !todo.length || !!refused.length;
    go.addEventListener("click", async () => {
      go.disabled = true;
      msg.textContent = "";
      try {
        await api(`${base}/patch`, { method: "POST", body: JSON.stringify({ vlan, save: !later.checked,
          ports: todo.map((p) => ({ port: p.port, was: p.now, restart: !!restart.get(p.port)?.checked })) }) });
        patchPicked.delete(sw.id);
        note = "";
        box.close();
        data.job = { state: "running", step: "patching", ports: {} };
        load();
      } catch (e) { msg.textContent = e.message; go.disabled = false; }
    });
    const seen = todo.filter((p) => p.neighbor);
    const others = found.unsaved.filter((e) => !todo.some((p) => p.port === e.port));
    box.append(...[el("h2", {}, "Patch ports"),
      el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Port", "Description", "Now", "After", "Restart device"].map((t) => el("th", {}, t)))),
        el("tbody", {}, ...found.ports.map((p) => el("tr", {},
          el("td", { class: "num" }, String(p.port)),
          el("td", { translate: "no" }, p.alias || p.neighbor || ""),
          el("td", { translate: "no" }, vlanText(p.now, found.names)),
          el("td", {}, !p.ok ? el("b", {}, p.reason) : p.now === vlan ? "no change" : el("b", { translate: "no" }, vlanText(vlan, found.names))),
          el("td", {}, restart.get(p.port) || (p.ok && p.now !== vlan ? "no PoE" : "")))))),
      refused.length ? el("p", { class: "error" }, "Some of the ports cannot be patched. Take them out of the selection.") : null,
      seen.length ? el("p", { class: "patch-unsaved" }, "Something that introduces itself on the network is connected here, check that it is not a switch or a router: ",
        el("span", { translate: "no" }, seen.map((p) => `${p.port}: ${p.neighbor}`).join(", "))) : null,
      found.warning ? el("p", { class: "muted" }, found.warning) : null,
      others.length ? el("p", { class: "muted" }, "Saving also saves what is not saved yet on this switch: ",
        el("span", { translate: "no" }, others.map((e) => `${e.port} (${e.by})`).join(", "))) : null,
      el("p", { class: "muted" }, "Saving stores the whole configuration of the switch, also changes made in Engage or in its web UI."),
      el("label", { class: "pick-row" }, later, " Patch only, I'll save later"), msg,
      el("div", { class: "buttons" }, el("span", { class: "spacer" }),
        el("button", { class: "btn light", type: "button", onclick: () => box.close() }, "Back"), go)].filter(Boolean));
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    box.showModal();
  };

  const select = el("select", { class: "pick", "aria-label": "New VLAN" },
    ...Object.entries(d.vlans || {}).sort((a, b) => a[0] - b[0]).map(([id, name]) => el("option", { value: id, translate: "no" }, name ? `${id} ${name}` : id)));
  if (patchVlan.has(sw.id)) select.value = patchVlan.get(sw.id);
  select.addEventListener("change", () => patchVlan.set(sw.id, select.value));
  const next = async () => {
    note = "Checking the ports …";
    draw();
    const vlan = Number(select.value);
    try {
      const found = await api(`${base}/patch/preview`, { method: "POST", body: JSON.stringify({ ports: [...picked()], vlan }) });
      note = "";
      preview(found, vlan);
    } catch (e) { note = e.message; }
    draw();
  };

  const STEPS = { patching: "Patching …", restarting: "Restarting the devices …", saving: "Saving, don't unplug the switch …" };
  const STATES = { waiting: "waiting", patching: "patching …", ok: "✓", failed: "failed, put back", stuck: "failed, check this port", "not done": "not done" };
  function draw() {
    if (!data.enabled || !data.available) { tools.replaceChildren(); bar.replaceChildren(); return; }
    const start = el("button", { class: "btn light", type: "button", onclick: () => {
      if (picked()) patchPicked.delete(sw.id); else patchPicked.set(sw.id, new Set());
      last = null; note = ""; draw();
    } }, picked() ? "Cancel patching" : "Patch ports");
    start.disabled = running();
    tools.replaceChildren(start);
    const lines_ = [], job = data.job;
    const row = (...parts) => lines_.push(el("div", { class: "card-row" }, ...parts));
    if (picked()) {
      const go = el("button", { class: "btn primary", type: "button", onclick: next }, "Next");
      go.disabled = !picked().size;
      row(el("span", {}, picked().size ? `Ports ${[...picked()].sort((a, b) => a - b).join(", ")}` : "Click the ports to patch. Shift-click takes a range."),
        el("label", {}, "VLAN ", select), go);
    } else if (running()) {
      row(el("b", { role: "status" }, STEPS[job.step] || "…"));
    } else if (job) {
      const each = Object.entries(job.ports || {}).map(([n, p]) => `${n} ${STATES[p.state] || p.state}`).join(" · ");
      if (job.error) row(el("span", { class: "alert", role: "alert" }, job.error));
      else if (job.saved) row(el("b", { class: "patch-ok", role: "status" }, "Saved. You can unplug the switch."));
      if (each) row(el("span", { class: "muted" }, "Last patch, ports: ", el("span", { translate: "no" }, each)),
        job.undo ? el("button", { class: "btn light", type: "button", onclick: undo }, "Undo") : null);
    }
    if (data.unsaved.length && !running()) {
      row(el("span", { class: "patch-unsaved" }, "Not saved: ",
        el("span", { translate: "no" }, data.unsaved.map((e) => `${e.port}: ${vlanText(e.from)} → ${vlanText(e.to)} (${e.by})`).join(" · "))),
        el("button", { class: "btn primary", type: "button", onclick: saveNow }, "Save now"));
    }
    if (note) row(el("span", { class: "muted", role: "status" }, note));
    bar.replaceChildren(...lines_);
    mark();
  }

  draw();
  load();
  return { tools, bar, reload: load,
    selecting: () => !!picked(), toggle,
    attach: (node, list) => {
      root = node; ports = list;
      node.addEventListener("click", (e) => { shift = e.shiftKey; }, true);
      node.addEventListener("mousedown", (e) => { if (picked() && e.shiftKey) e.preventDefault(); });
      mark();
    } };
}

// A reminder for patches of one's own that are not saved: when leaving a switch page and when the app is opened.
let patchReminding = false;
async function patchReminder() {
  if (patchReminding || typeof me === "undefined" || !me?.admin || me.simulated_by || document.querySelector("dialog[open]")) return;
  patchReminding = true;
  let found = [];
  try { found = (await api("/api/patch/unsaved", { headers: { "x-background": "1" } })).switches; } catch { /* signed out, or no connection */ }
  if (!found.length || document.querySelector("dialog[open]")) { patchReminding = false; return; }
  const msg = el("p", { class: "error" });
  const box = el("dialog", { class: "dialog narrow", "aria-label": "Not saved" });
  const save = el("button", { class: "btn primary", type: "button" }, "Save now");
  save.addEventListener("click", async () => {
    save.disabled = true;
    msg.textContent = "";
    for (const s of found) {
      try { await api(`/api/switches/${encodeURIComponent(s.id)}/save`, { method: "POST" }); }
      catch (e) { msg.textContent = `${s.name}: ${e.message}`; save.disabled = false; return; }
    }
    box.close();
  });
  box.append(el("h2", {}, "Not saved yet"),
    ...found.map((s) => el("p", {}, el("b", { translate: "no" }, s.name), `: you patched ${s.ports} port${s.ports === 1 ? "" : "s"}.`)),
    el("p", {}, "The patches are gone if the switch loses power."), msg,
    el("div", { class: "buttons" }, el("span", { class: "spacer" }),
      el("button", { class: "btn light", type: "button", onclick: () => box.close() }, "Later"), save));
  box.addEventListener("close", () => { box.remove(); patchReminding = false; });
  document.body.append(box);
  box.showModal();
}

window.addEventListener("hashchange", (e) => {
  const before = new URL(e.oldURL).hash, now = location.hash;
  if (before.startsWith("#/switch/") && before !== now) patchReminder();
});
window.addEventListener("load", () => setTimeout(patchReminder, 2500));
