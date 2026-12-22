"use strict";
// Patching on the switch page: choose ports on the front panel, a VLAN, look at what will happen, patch and save.
// The work runs on the server; this page only asks and shows. Uses el(), api() of app.js. No innerHTML.

const patchPicked = new Map();      // switch id -> Set of ports while selecting; survives the page drawing itself again
const patchSending = new Set();     // switches whose "Patch" click is being checked by the server
const patchVlan = new Map();        // switch id -> the VLAN chosen in the list, for the same reason

const patchConsoleOn = async () => (await api("/api/options").catch(() => ({}))).patch_console !== "off";

// The popup as progress window: what the server is doing, line by line. Closing it stops nothing.
function patchConsole(box, sw, before) {
  const out = el("pre", { class: "patch-log", translate: "no", role: "log" }, "…");
  const copy = el("button", { class: "btn light", type: "button" }, "Copy");
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(out.textContent); }
    catch {                                  // no clipboard API without https
      const range = document.createRange();
      range.selectNodeContents(out);
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
      if (!document.execCommand("copy")) return;
    }
    copy.textContent = "Copied";
    setTimeout(() => { copy.textContent = "Copy"; }, 1500);
  });
  box.replaceChildren(el("h2", {}, "Patch ports"),
    el("p", { class: "muted" }, "You can close this at any time, the switch is patched by the server."), out,
    el("div", { class: "buttons" }, copy, el("span", { class: "spacer" }),
      el("button", { class: "btn light", type: "button", onclick: () => box.close() }, "Close")));
  (async () => {
    while (box.open) {
      const sending = patchSending.has(sw.id);
      let now = null;
      try { now = await api(`/api/patch/switch/${encodeURIComponent(sw.id)}`); } catch { /* try again */ }
      if (now?.log && now.log.id !== before) {
        const atEnd = out.scrollTop + out.clientHeight >= out.scrollHeight - 8;
        out.textContent = now.log.lines.join("\n");
        if (atEnd) out.scrollTop = out.scrollHeight;
      }
      if (now && !sending && now.job?.state !== "running") return;
      await new Promise((r) => setTimeout(r, 700));
    }
  })();
}

function patchUi(sw, d, changed) {
  let data = { enabled: false, available: false, job: null, unsaved: [] }, timer = 0, root = null, ports = [], last = null, shift = false, note = "";
  const base = `/api/switches/${encodeURIComponent(sw.id)}`;
  const tools = el("span", {}), bar = el("div", {});
  const picked = () => patchPicked.get(sw.id);
  const running = () => data.job?.state === "running";
  const vlanText = (v, names = d.vlans || {}) => (v === null ? "–" : names[v] ? `${v} ${names[v]}` : String(v));

  const load = async () => {
    clearTimeout(timer);
    const was = running();
    try { data = await api(`/api/patch/switch/${encodeURIComponent(sw.id)}`); } catch (e) { note = e.message; }
    working(`patch-${sw.id}`, running() && tools.isConnected);
    if (was && !running() && tools.isConnected) { changed(); return; }     // the ports have new colours: the page draws itself again
    draw();
    if (running() && tools.isConnected) timer = setTimeout(load, 1500);
  };
  const mark = () => {
    if (!root) return;
    root.querySelectorAll("g.port").forEach((g, i) => g.classList.toggle("patch-picked", !!picked()?.has(ports[i]?.port)));
  };
  const toggle = (n) => {
    const set = picked();
    const off = (port) => ports.find((p) => p.port === port)?.admin === "down";      // a disabled port is not patched
    if (shift && last !== null) for (const p of ports) { if (p.port >= Math.min(last, n) && p.port <= Math.max(last, n) && !off(p.port)) set.add(p.port); }
    else if (set.has(n)) set.delete(n);
    else if (!off(n)) set.add(n);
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
    const before = data.log?.id, show = await patchConsoleOn();
    patchSending.add(sw.id);
    draw();
    if (show) {
      const box = el("dialog", { class: "dialog patch", "aria-label": "Patch ports" });
      box.addEventListener("close", () => box.remove());
      document.body.append(box);
      box.showModal();
      patchConsole(box, sw, before);
    }
    try { await api(`${base}/patch/undo`, { method: "POST" }); data.job = { state: "running", step: "patching", ports: {} }; }
    catch (e) { note = e.message; }
    patchSending.delete(sw.id);
    load();
  };

  // what will happen, before it does
  const preview = (found, vlan, show) => {
    const box = el("dialog", { class: "dialog patch", "aria-label": "Patch ports" });
    const todo = found.ports.filter((p) => p.ok && p.now !== vlan), refused = found.ports.filter((p) => !p.ok);
    const restart = new Map(todo.filter((p) => p.poe).map((p) => [p.port, el("input", { type: "checkbox", "aria-label": `Restart the device on port ${p.port}` })]));
    for (const c of restart.values()) c.checked = true;
    const later = el("input", { type: "checkbox" });
    const go = el("button", { class: "btn primary", type: "button" }, "Patch and save");
    later.addEventListener("change", () => { go.textContent = later.checked ? "Patch" : "Patch and save"; });
    go.disabled = !todo.length || !!refused.length;
    go.addEventListener("click", async () => {
      patchSending.add(sw.id);            // the check takes seconds: never a popup that just sits there
      note = "";
      draw();
      if (show) patchConsole(box, sw, data.log?.id); else box.close();
      try {
        await api(`${base}/patch`, { method: "POST", body: JSON.stringify({ vlan, save: !later.checked,
          ports: todo.map((p) => ({ port: p.port, was: p.now, restart: !!restart.get(p.port)?.checked })) }) });
        patchPicked.delete(sw.id);
        data.job = { state: "running", step: "patching", ports: {} };
      } catch (e) { note = e.message; }
      patchSending.delete(sw.id);
      load();
    });
    const seen = todo.filter((p) => p.neighbor);
    const others = found.unsaved.filter((e) => !todo.some((p) => p.port === e.port));
    box.append(...[el("h2", {}, "Patch ports"),
      el("table", { class: "ports" },
        el("thead", {}, el("tr", {}, ...["Port", "Restart device", "Now", "After", "Description"].map((t) => el("th", {}, t)))),
        el("tbody", {}, ...found.ports.map((p) => el("tr", {},
          el("td", { class: "num" }, String(p.port)),
          el("td", { class: "restart" }, ...(restart.has(p.port) ? [restart.get(p.port), el("span", { class: "phone" }, " Restart device")]
            : [p.ok && p.now !== vlan ? "no PoE" : ""])),
          el("td", { class: "now", translate: "no" }, vlanText(p.now, found.names)),
          el("td", { class: "after" }, !p.ok ? el("b", {}, p.reason) : p.now === vlan ? "no change" : el("b", { translate: "no" }, vlanText(vlan, found.names))),
          el("td", { class: "what", translate: "no" }, p.alias || p.neighbor || ""))))),
      refused.length ? el("p", { class: "error" }, "Some of the ports cannot be patched. Take them out of the selection.") : null,
      seen.length ? el("p", { class: "patch-unsaved" }, "Something that introduces itself on the network is connected here, check that it is not a switch or a router: ",
        el("span", { translate: "no" }, seen.map((p) => `${p.port}: ${p.neighbor}`).join(", "))) : null,
      found.warning ? el("p", { class: "muted" }, found.warning) : null,
      others.length ? el("p", { class: "muted" }, "Saving also saves what is not saved yet on this switch: ",
        el("span", { translate: "no" }, others.map((e) => `${e.port} (${e.by})`).join(", "))) : null,
      el("p", { class: "muted" }, "Saving stores the whole configuration of the switch, also changes made in Engage or in its web UI."),
      el("label", { class: "pick-row" }, later, " Patch only, I'll save later"),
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
      const [found, show] = await Promise.all([
        api(`${base}/patch/preview`, { method: "POST", body: JSON.stringify({ ports: [...picked()], vlan }) }), patchConsoleOn()]);
      note = "";
      preview(found, vlan, show);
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
    start.disabled = running() || patchSending.has(sw.id);
    tools.replaceChildren(start);
    const lines_ = [], job = data.job;
    const row = (...parts) => lines_.push(el("div", { class: "card-row" }, ...parts));
    if (patchSending.has(sw.id)) {
      row(el("b", { role: "status" }, "Checking the switch, then patching …"));
    } else if (picked()) {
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
