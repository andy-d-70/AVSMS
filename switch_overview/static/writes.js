"use strict";
// The writes to a switch: restart PoE on a port, locate (blink the LEDs) and dark mode. Settings card for the write
// user, card on the switch page to allow them there, and the buttons. Uses el(), api(), adminError() of app.js and
// setCard() of serversettings.js. No innerHTML.

function writesCard(initial) {
  let data = initial;
  const msg = el("p", { class: "muted trace-note", role: "status" }), status = el("p", { class: "muted" });
  const user = el("input", { type: "text", maxlength: "32", autocomplete: "off", spellcheck: "false" });
  const pick = (values) => el("select", {}, ...values.map((v) => el("option", { value: v, translate: "no" }, v)));
  const auth = pick(data.choices.auth), priv = pick(data.choices.priv);
  const secret = () => el("input", { type: "password", maxlength: "128", autocomplete: "new-password" });
  const authKey = secret(), privKey = secret(), own = el("input", { type: "password", autocomplete: "current-password" });
  const show = () => {
    user.value = data.user; auth.value = data.auth; priv.value = data.priv;
    for (const i of [authKey, privKey, own]) i.value = "";
    for (const i of [authKey, privKey]) i.placeholder = data.has_keys ? "stored (empty = keep)" : "";
    status.textContent = !data.has_keys ? "No write user (switches on SNMPv3 with encryption write with their own user)." : data.switches.length
      ? `Switched on for: ${data.switches.join(", ")}` : "Not switched on for any switch yet: that is done on the page of the switch.";
  };
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" },
    el("label", {}, "Write user (SNMPv3)", user),
    el("label", {}, "Authentication (v3)", auth), el("label", {}, "Authentication password", authKey),
    el("label", {}, "Encryption (v3)", priv), el("label", {}, "Encryption password", privKey),
    el("button", { class: "btn primary", type: "submit" }, "Save"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    msg.textContent = "…";
    try {
      data = await api("/api/writes", { method: "POST", body: JSON.stringify({ user: user.value, auth: auth.value, priv: priv.value,
        auth_key: authKey.value, priv_key: privKey.value, own_password: own.value }) });
      markSaved(form);
      show();
      msg.textContent = "Saved.";
    } catch (err) { adminError(msg, err); }
  });
  show();
  const offS = el("input", { type: "number", min: "2", max: "60", value: String(data.off_s), onchange: async () => {
    try { data = await api("/api/writes/off-time", { method: "POST", body: JSON.stringify({ seconds: Number(offS.value) }) }); msg.textContent = "Saved."; }
    catch (err) { adminError(msg, err); }
  } });
  const offRow = el("div", { class: "admin-form" }, el("label", {}, "PoE restart: seconds without power", offS));
  return setCard("Switch actions", "Lets administrators restart a device by its PoE port, blink the LEDs of a switch to find it (Locate) and turn its LEDs off (Dark mode). Also allows enabling and disabling ports, port descriptions, the cable test and the fan mode. Off by default.", status, form, offRow, msg,
    el("p", { class: "muted" }, "A switch that is set to SNMPv3 with authentication and encryption writes with its own user (Admin > Baseline > SNMP): this write user is only for switches that are still on v2c. On each such switch, under System > SNMP: create an SNMPv3 user of its own with access mode \"read/write\", this name, both protocols and passwords. Then enable the actions at the page of the switch."));
}

// -> { card: for the switch page, tools: for the head of the front panel, line(port): for the port details }
function switchActions(sw, redraw) {
  let data = { enabled: false, ready: false, jobs: {}, leds: null }, timer = 0, note = {}, consoleOn = false;
  if (typeof patchConsoleOn === "function") patchConsoleOn().then((on) => { consoleOn = on; }).catch(() => {});      // the same switch as the patch console
  const tools = el("span", {});
  const path = `/api/writes/switch/${encodeURIComponent(sw.id)}`;
  const msg = el("p", { class: "muted trace-note", role: "status" }), body = el("div", {});
  const running = () => Object.values(data.jobs).some((j) => j.state === "running");
  const load = async () => {
    clearTimeout(timer);
    const before = JSON.stringify(data);
    try { data = await api(path); } catch (e) { working(path, false); msg.textContent = e.message; return; }
    if (JSON.stringify(data) !== before) { draw(); redraw(); }
    working(path, running() && body.isConnected);
    if (running() && body.isConnected) timer = setTimeout(load, 1000);
  };
  const set = async (enabled, password) => {
    msg.textContent = "…";
    try {
      data = { ...data, ...(await api("/api/writes/switch", { method: "POST", body: JSON.stringify({ switch_id: sw.id, enabled, own_password: password }) })) };
      msg.textContent = "Saved.";
      draw(); redraw();
    } catch (e) { adminError(msg, e); }
  };
  let locateBox = null;            // redraws the Locate popup while it is open
  const showLocate = () => {
    const box = el("dialog", { class: "dialog narrow", "aria-label": "Locate" });
    const line = el("p", { role: "status" }), trace = el("pre", { class: "muted trace-note" });
    box.append(el("h2", {}, `Locate: ${sw.name}`),
      el("p", { class: "muted" }, "The LEDs of this switch blink for 10 seconds, then go back to what they were. You can close this window, it continues."),
      line, trace, el("p", {}, el("button", { class: "btn light", type: "button", onclick: () => box.close() }, "Close")));
    box.addEventListener("close", () => { locateBox = null; box.remove(); });
    locateBox = () => {
      const job = data.jobs.leds;
      line.textContent = note.leds && note.leds !== "…" ? note.leds : (job && job.text) || "Starting …";
      trace.textContent = consoleOn && job && job.trace ? job.trace.join("\n") : "";      // the timing: only with the console switched on
      trace.hidden = !trace.textContent;
    };
    document.body.append(box);
    box.showModal();
    locateBox();
  };
  const act = async (what, payload) => {
    note = { leds: "…" };
    if (what === "locate") showLocate();
    drawTools();
    try {
      await api(`/api/switches/${encodeURIComponent(sw.id)}/${what}`, { method: "POST", body: JSON.stringify(payload) });
      note = {};
    } catch (e) {
      note = { leds: e.message };
      if (what !== "locate") window.alert(e.message);       // Locate says it in its popup
    }
    await load();
    drawTools();
    if (locateBox) locateBox();
  };
  const drawTools = () => {
    if (!data.enabled || !data.leds) { tools.replaceChildren(); return; }
    // no status text here: it would push the buttons around. The Locate button blinks while the switch does.
    const dark = !data.leds.some((v) => v), blinking = data.jobs.leds?.state === "running";
    const locate = el("button", { class: blinking ? "btn light blinking" : "btn light", type: "button", title: "Blink the LEDs of this switch for 10 seconds",
      onclick: () => act("locate", {}) }, "Locate");
    const toggle = el("button", { class: "btn light ml8", type: "button", onclick: () => {
      if (dark || window.confirm("Turn off the LEDs (system, port and PoE) of this switch?")) act("dark-mode", { on: !dark });
    } }, dark ? "LEDs on" : "Dark mode");
    locate.disabled = toggle.disabled = running() || note.leds === "…";
    tools.className = "led-tools";
    tools.replaceChildren(locate, toggle);
  };
  const draw = () => {
    drawTools();
    if (locateBox) locateBox();
    if (data.enabled) {
      body.replaceChildren(el("p", {}, data.leds ? "Switch actions are enabled for this switch. Restart PoE is in the details of a PoE port, Locate and Dark mode are above the front panel. "
        : "Switch actions are enabled for this switch. Restart PoE is in the details of a PoE port. Locate and Dark mode need a newer firmware on this switch. "),
        el("button", { class: "btn light", type: "button", onclick: () => set(false, "") }, "Disable switch actions"),
        el("p", { class: "muted" }, "Disabling only stops this app from sending changes to this switch. The switch itself is not changed."));
    } else if (!data.ready) {
      body.replaceChildren(el("p", { class: "muted" }, "Switch actions are disabled. First enter the write user under Settings > Switches."));
    } else {
      const own = el("input", { type: "password", autocomplete: "current-password" });
      const form = el("form", {}, el("div", { class: "admin-form" },
        el("button", { class: "btn primary", type: "submit" }, "Enable switch actions")));
      form.addEventListener("submit", (e) => { e.preventDefault(); set(true, own.value); });
      body.replaceChildren(form);
    }
  };
  const restart = async (p) => {
    let question = `Restart PoE on port ${p.port}${p.alias ? ` (${p.alias})` : ""}? Power is off for ${data.off_s || 5} seconds and the device on it restarts.`;
    if (p.tagged.length > 1) question += "\n\nThis port carries several tagged VLANs. Make sure that it does not feed a switch.";
    if (!window.confirm(question)) return;
    note = { [p.port]: "Checking the port …" };
    redraw();
    try {
      await api(`/api/switches/${encodeURIComponent(sw.id)}/ports/${p.port}/poe-restart`, { method: "POST" });
      note = {};
      data.jobs = { ...data.jobs, [p.port]: { state: "running", text: "PoE is off …" } };
      redraw();
      load();
    } catch (e) { note = { [p.port]: e.message }; redraw(); }
  };
  draw();
  load();
  return {
    tools,
    card: setCard("Switch actions", "Restart PoE, Locate and Dark mode for administrators.", body, msg),
    line: (p) => {
      if (!data.enabled) return "";
      if (!p.poe) return portButtons(sw, p);
      const job = data.jobs[p.port], text = note[p.port] || (job && job.text);
      const button = el("button", { class: "btn light", type: "button", onclick: () => restart(p) }, "Restart PoE");
      button.disabled = running() || note[p.port] === "Checking the port …";
      const can = p.poe === "delivering" && p.admin !== "down";          // nothing to restart otherwise
      return el("div", {}, can ? button : null, text ? el("p", { class: job && job.state === "stuck" ? "alert" : "muted", role: "status" }, text) : null, portButtons(sw, p));
    },
  };
}
