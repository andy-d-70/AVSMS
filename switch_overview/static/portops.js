"use strict";
// Daily actions on a switch (administrators): PoE restart on several ports, port description, cable test, fan mode and the
// switch's event log. Uses el(), api(), render() of app.js, rackDialog() of racks.js and setCard(). No innerHTML.

const swPath = (sw, rest) => `/api/switches/${encodeURIComponent(sw.id)}${rest}`;

function opsDialog(title, ...nodes) {
  const dialog = el("dialog", { class: "dialog snmp-own" });
  dialog.append(el("h3", {}, title), ...nodes, el("div", { class: "buttons" }, el("button", { type: "button", class: "btn light", onclick: () => dialog.close() }, "Close")));
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

async function openPoeCycle(sw) {
  let d;
  try { d = await api(swPath(sw, "")); } catch (e) { window.alert(e.message); return; }
  const boxes = (d.data?.ports || []).filter((p) => p.poe).map((p) => {
    const box = el("input", { type: "checkbox", value: String(p.port) });
    return { box, row: el("label", { class: "check" }, box, " ", el("span", { translate: "no" }, `${p.name || p.port}${p.alias ? ` (${p.alias})` : ""}`), el("span", { class: "muted" }, ` · ${p.poe}`)) };
  });
  const msg = el("p", { class: "error", role: "alert" }), result = el("div", { role: "status" });
  const chosen = () => JSON.stringify({ ports: boxes.filter((b) => b.box.checked).map((b) => Number(b.box.value)) });
  const go = el("button", { type: "button", class: "btn approve", hidden: "" }, "Confirm");
  const preview = async () => {
    msg.textContent = ""; go.hidden = true;
    if (!boxes.some((b) => b.box.checked)) { msg.textContent = "Choose at least one port."; return; }
    try {
      const r = await api(swPath(sw, "/poe-cycle/preview"), { method: "POST", body: chosen() });
      result.replaceChildren(...r.rows.map((x) => el("p", {}, `${x.skip ? "=" : "→"} `, el("span", { translate: "no" }, x.name),
        ": ", x.skip ? `left out, ${x.skip}` : "will restart")));
      go.hidden = r.rows.every((x) => x.skip);
    } catch (e) { result.replaceChildren(); msg.textContent = e.message; }
  };
  let dialog = null;
  const follow = async (names) => {
    try {
      const r = await api(swPath(sw, "/poe-cycle"));
      result.replaceChildren(...Object.entries(r.jobs).map(([port, job]) => el("p", { class: job.state === "stuck" || job.state === "failed" ? "error" : "" },
        el("span", { translate: "no" }, names[port] || port), ": ", job.text)));
      working(`poe-${sw.id}`, r.running);
      if (r.running) setTimeout(() => follow(names), 1500);        // also with the window closed: the restart goes on
    } catch (e) { working(`poe-${sw.id}`, false); msg.textContent = e.message; }
  };
  go.addEventListener("click", async () => {
    go.hidden = true; msg.textContent = "";
    try {
      const r = await api(swPath(sw, "/poe-cycle"), { method: "POST", body: chosen() });
      follow(Object.fromEntries(r.rows.map((x) => [x.port, x.name])));
    } catch (e) { msg.textContent = e.message; }
  });
  dialog = opsDialog(`Restart PoE: ${sw.name}`, el("p", { class: "muted" }, "Power goes off and on again, one port after the other. The devices on these ports restart."),
    ...(boxes.length ? boxes.map((b) => b.row) : [el("p", { class: "muted" }, "This switch reports no PoE port.")]),
    el("p", {}, el("button", { type: "button", class: "btn light", onclick: preview }, "Preview"), go), result, msg);
}

async function openFan(sw) {
  let now;
  try { now = (await api(swPath(sw, "/fan"))).mode; } catch (e) { window.alert(e.message); return; }
  const mode = el("select", {}, ...[["auto", "Automatic"], ["quiet", "Quiet"], ["cool", "Cool"]].map(([v, t]) => el("option", { value: v }, t)));
  mode.value = now === "off" ? "auto" : now;
  rackDialog(`Fan mode: ${sw.name}`, [el("label", {}, "Mode", mode)], "Save", () => api(swPath(sw, "/fan"), { method: "POST", body: JSON.stringify({ mode: mode.value }) }));
}

async function openEvents(sw) {
  let found;
  try { found = (await api(swPath(sw, "/events"))).events; } catch (e) { window.alert(e.message); return; }
  opsDialog(`Event log: ${sw.name}`, el("p", { class: "muted" }, "Read from the switch now. The time is the switch's uptime at the event."),
    found.length ? el("table", { class: "ports" }, el("tbody", {}, ...found.map((x) => el("tr", {}, el("td", { translate: "no" }, x.at), el("td", { translate: "no", class: "wraps" }, x.text)))))
      : el("p", { class: "muted" }, "The switch lists no events."));
}

// buttons in the details of one port, shown where switch actions are enabled
function portButtons(sw, p) {
  const out = el("p", { class: "muted", role: "status" });
  const describe = () => {
    const text = el("input", { maxlength: "64", value: p.alias || "" });
    rackDialog(`Description of port ${p.port}`, [el("label", {}, "Description", text)], "Save",
      () => api(swPath(sw, `/ports/${p.port}/description`), { method: "POST", body: JSON.stringify({ text: text.value }) }));
  };
  const cable = async (e) => {
    if (!window.confirm(`Test the cable of port ${p.port}? The link is down during the test (up to 30 seconds).`)) return;
    const button = e.target;
    button.disabled = true;
    out.textContent = "Testing …";
    try {
      const r = await api(swPath(sw, `/ports/${p.port}/cable-test`), { method: "POST" });
      out.textContent = [`Cable: ${r.result}`, r.max_m ? `length ${r.min_m} to ${r.max_m} m` : "", r.fault_m ? `fault at ${r.fault_m} m` : ""].filter(Boolean).join(" · ");
    } catch (err) { out.textContent = err.message; }
    button.disabled = false;
  };
  return el("div", { class: "mt8" }, el("button", { type: "button", class: "btn light", onclick: describe }, "Description …"),
    p.media === "fiber" ? "" : el("button", { type: "button", class: "btn light ml8", onclick: cable }, "Cable test"), out);
}
