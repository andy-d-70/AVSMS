"use strict";
// The one write to a switch: restart PoE on a port. Settings card for the write user, card on the switch
// page to allow it there, and the button in the port details. Uses el(), api(), adminError() of app.js and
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
    status.textContent = !data.has_keys ? "Off: there is no write user." : data.switches.length
      ? `Switched on for: ${data.switches.join(", ")}` : "Not switched on for any switch yet: that is done on the page of the switch.";
  };
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" },
    el("label", {}, "Write user (SNMPv3)", user),
    el("label", {}, "Authentication (v3)", auth), el("label", {}, "Authentication password", authKey),
    el("label", {}, "Encryption (v3)", priv), el("label", {}, "Encryption password", privKey),
    me.sso ? null : el("label", {}, "Your own password", own),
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
  return setCard("Restart PoE", "Lets administrators switch PoE off and on at a port, to restart the device on it. Nothing else is written to a switch.", status, form, msg,
    el("p", { class: "muted" }, "On each switch, under System > SNMP: create an SNMPv3 user of its own with access mode \"read/write\", this name, both protocols and passwords. Then switch it on at the page of the switch."));
}

// -> { card: for the switch page, line(port): for the port details }
function poeRestart(sw, redraw) {
  let data = { enabled: false, ready: false, jobs: {} }, timer = 0, note = {};
  const path = `/api/writes/switch/${encodeURIComponent(sw.id)}`;
  const msg = el("p", { class: "muted trace-note", role: "status" }), body = el("div", {});
  const running = () => Object.values(data.jobs).some((j) => j.state === "running");
  const load = async () => {
    clearTimeout(timer);
    const before = JSON.stringify(data);
    try { data = await api(path); } catch (e) { msg.textContent = e.message; return; }
    if (JSON.stringify(data) !== before) { draw(); redraw(); }
    if (running() && body.isConnected) timer = setTimeout(load, 2000);
  };
  const set = async (enabled, password) => {
    msg.textContent = "…";
    try {
      data = { ...data, ...(await api("/api/writes/switch", { method: "POST", body: JSON.stringify({ switch_id: sw.id, enabled, own_password: password }) })) };
      msg.textContent = "Saved.";
      draw(); redraw();
    } catch (e) { adminError(msg, e); }
  };
  const draw = () => {
    if (data.enabled) {
      body.replaceChildren(el("p", {}, "Switched on for this switch. The button is in the details of a PoE port. "),
        el("button", { class: "btn light", type: "button", onclick: () => set(false, "") }, "Switch off"));
    } else if (!data.ready) {
      body.replaceChildren(el("p", { class: "muted" }, "Off. First enter the write user under Settings > Switches."));
    } else {
      const own = el("input", { type: "password", autocomplete: "current-password" });
      const form = el("form", {}, el("div", { class: "admin-form" },
        me.sso ? null : el("label", {}, "Your own password", own),
        el("button", { class: "btn primary", type: "submit" }, "Switch on for this switch")));
      form.addEventListener("submit", (e) => { e.preventDefault(); set(true, own.value); });
      body.replaceChildren(form);
    }
  };
  const restart = async (p) => {
    let question = `Restart PoE on port ${p.port}${p.alias ? ` (${p.alias})` : ""}? Power is off for 5 seconds and the device on it restarts.`;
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
    card: setCard("Restart PoE", "Administrators can switch PoE off and on at a port of this switch.", body, msg),
    line: (p) => {
      if (!data.enabled || !p.poe) return "";
      const job = data.jobs[p.port], text = note[p.port] || (job && job.text);
      const button = el("button", { class: "btn light", type: "button", onclick: () => restart(p) }, "Restart PoE");
      button.disabled = running() || note[p.port] === "Checking the port …";
      return el("div", {}, button, text ? el("p", { class: job && job.state === "stuck" ? "alert" : "muted", role: "status" }, text) : null);
    },
  };
}
