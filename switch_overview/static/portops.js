"use strict";
// Daily actions on a switch (administrators): PoE restart on several ports, port description, cable test, fan mode and the
// switch's event log. Uses el(), api(), render() of app.js, rackDialog() of racks.js and setCard(). No innerHTML.

const swPath = (sw, rest) => `/api/switches/${encodeURIComponent(sw.id)}${rest}`;

// a popup about a switch sits centred right below the picture of that switch
function sheet(dialog) {
  dialog.classList.add("sheet");
  const picture = document.querySelector(".frontcard svg"), head = document.querySelector(".topbar")?.offsetHeight || 0;
  if (!picture) return;
  // the page may be drawn again while the popup is open: then take the new picture
  const box = () => (picture.isConnected ? picture : document.querySelector(".frontcard svg") || picture).getBoundingClientRect();
  // move the page only if the switch is out of sight or leaves no room below it
  if (box().top < head || box().bottom > window.innerHeight - 280) window.scrollTo(0, box().top + window.scrollY - head - 12);
  const place = () => {
    const r = box(), top = Math.min(Math.max(r.bottom + 12, head + 8), window.innerHeight - 220);
    const left = Math.min(Math.max(r.left + r.width / 2 - dialog.offsetWidth / 2, 8), document.documentElement.clientWidth - dialog.offsetWidth - 8);
    Object.assign(dialog.style, { margin: "0", top: `${top}px`, bottom: "auto", left: `${left}px`, right: "auto",
      maxHeight: `${window.innerHeight - top - 8}px` });
  };
  place();
  window.addEventListener("scroll", place, { passive: true });
  window.addEventListener("resize", place);
  dialog.addEventListener("close", () => { window.removeEventListener("scroll", place); window.removeEventListener("resize", place); });
  // what the switch answered must not stay below the edge of the popup
  new MutationObserver(() => dialog.querySelector('[role="status"]')?.lastElementChild?.scrollIntoView({ block: "nearest" }))
    .observe(dialog, { childList: true, subtree: true });
}

function opsDialog(title, ...nodes) {
  const dialog = el("dialog", { class: "dialog snmp-own" });
  dialog.append(el("h3", {}, title), ...nodes, el("div", { class: "buttons" }, el("button", { type: "button", class: "btn light", onclick: () => dialog.close() }, "Close")));
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  sheet(dialog);
  return dialog;
}

async function rediscover(sw) {
  const said = el("p", { role: "status" }, "Asking the switch …");
  opsDialog(`Rediscover switch: ${sw.name}`, el("p", { class: "muted" }, "Reads the switch from scratch. History, comments, tags and settings stay."), said);
  try {
    const r = await api(swPath(sw, "/rediscover"), { method: "POST" });
    said.textContent = !r.ok ? `✘ The switch did not answer: ${r.error}` : r.missing.length ? `✘ The switch did not deliver: ${r.missing.join(", ")}. A restart of the switch may help.`
      : `✔ Read: ${r.model}, ${r.ports} ports`;
    await render();
  } catch (e) { said.textContent = e.message; }
}

async function openSnmpDebug(sw) {
  const said = el("p", { role: "status" }, "Reading the tables one after the other … this takes about as long as a poll of that switch."), out = el("div", {});
  opsDialog(`SNMP debug: ${sw.name}`, said, out);
  try {
    const m = await api("/api/status/measure", { method: "POST", body: JSON.stringify({ switch_id: sw.id }) });
    said.textContent = `${m.tables.length} tables in ${(m.total_ms / 1000).toFixed(1)} s. Tables without an answer are listed first. Nothing is stored.`;
    const sorted = [...m.tables].sort((a, b) => (b.error ? 1 : 0) - (a.error ? 1 : 0) || (a.rows ? 1 : 0) - (b.rows ? 1 : 0));
    out.replaceChildren(el("table", { class: "ports" }, el("thead", {}, el("tr", {}, ...["Table", "Rows", "Time (ms)", "Error"].map((h) => el("th", {}, h)))),
      el("tbody", {}, ...sorted.map((t) => el("tr", { class: t.rows ? "" : "down" }, el("td", { translate: "no" }, t.table), el("td", {}, String(t.rows)),
        el("td", {}, String(t.ms)), el("td", { class: "wraps", translate: "no" }, t.error))))));
  } catch (e) { said.textContent = e.message; }
}

async function openPoeCycle(sw) {
  let d;
  try { d = await api(swPath(sw, "")); } catch (e) { window.alert(e.message); return; }
  const boxes = (d.data?.ports || []).filter((p) => p.poe).map((p) => {
    const box = el("input", { type: "checkbox", value: String(p.port) });
    box.disabled = p.poe !== "delivering" || p.admin === "down";          // nothing to restart
    return { box, row: el("label", { class: "check" }, box, " ", el("span", { translate: "no" }, `${p.name || p.port}${p.alias ? ` (${p.alias})` : ""}`), el("span", { class: "muted" }, ` · ${p.admin === "down" ? "disabled" : p.poe}`)) };
  });
  const msg = el("p", { class: "error", role: "alert" }), result = el("div", { role: "status" });
  const chosen = () => JSON.stringify({ ports: boxes.filter((b) => b.box.checked).map((b) => Number(b.box.value)) });
  const go = el("button", { type: "button", class: "btn approve", hidden: "" }, "Confirm");
  const preview = async () => {
    msg.textContent = ""; go.hidden = true;
    if (!boxes.some((b) => b.box.checked)) { msg.textContent = "Choose at least one port."; return; }
    result.replaceChildren(el("p", { class: "muted" }, "Asking the switch …"));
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
  sheet([...document.querySelectorAll("dialog[open]")].pop());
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
    sheet([...document.querySelectorAll("dialog[open]")].pop());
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
  const off = p.admin === "down";
  const power = async (e) => {
    const which = `${p.port}${p.alias ? ` (${p.alias})` : ""}`;
    let question = off ? `Enable port ${which}?` : `Disable port ${which}? The link goes down and the device on it is cut off.`;
    if (!off && p.tagged.length > 1) question += "\n\nThis port carries several tagged VLANs. Make sure that it does not feed a switch.";
    if (!window.confirm(question)) return;
    const button = e.target;
    button.disabled = true;
    out.textContent = "Asking the switch …";
    try {
      const r = await api(swPath(sw, "/ports-admin"), { method: "POST", body: JSON.stringify({ ports: [p.port], up: off }) });
      if (r.results.every((x) => x.ok)) { await render(); followPorts(sw, [p.port]); return; }
      out.textContent = "The switch did not take the change.";
    } catch (err) { out.textContent = err.message; }
    button.disabled = false;
  };
  return el("div", { class: "mt8" }, el("div", { class: "portbtns" }, el("button", { type: "button", class: "btn light", onclick: describe }, "Description …"),
    p.media === "fiber" || off ? "" : el("button", { type: "button", class: "btn light", onclick: cable }, "Cable test"),
    el("button", { type: "button", class: "btn light", onclick: power }, off ? "Enable port" : "Disable port")), out);
}
