// SNMP baseline (administrators): named SNMP profiles. "Default" is the one of config.yaml (changed under Settings).
// A profile is a template only: nothing is written to a switch. "In use" lists the switches with exactly these settings.
// Uses el(), api() and adminError() of app.js. Secrets are never shown; an empty secret field keeps the stored one.
const SNMP_PROFILE_FIELDS = [
  { key: "version", label: "SNMP version", choices: ["2c", "3"] },
  { key: "community", label: "Community (v2c)", secret: true },
  { key: "user", label: "User (v3, 1 to 30 characters)" },
  { key: "auth_protocol", label: "Authentication (v3)", choice: "auth" },
  { key: "auth_key", label: "Authentication key (8 to 32)", secret: true },
  { key: "priv_protocol", label: "Encryption (v3)", choice: "priv" },
  { key: "priv_key", label: "Encryption key (8 to 32)", secret: true },
  { key: "port", label: "UDP port", number: true, placeholder: "161" },
  { key: "timeout", label: "Timeout (seconds)", number: true, placeholder: "2" },
  { key: "retries", label: "Retries", number: true, placeholder: "1" },
];

function snmpProfileForm(lists, profile, done, saveAs = null) {
  const msg = el("p", { class: "muted", role: "status" });
  const name = el("input", { type: "text", maxlength: "64", autocomplete: "off", spellcheck: "false", placeholder: "Profile name" });
  name.value = profile?.name || "";
  const nameRow = el("label", {}, "Name", name);
  nameRow.hidden = !!saveAs;                      // the default keeps its name
  const fields = SNMP_PROFILE_FIELDS.map((f) => {
    let input;
    const choices = f.choices || (f.choice && lists[f.choice]);
    if (choices) {
      input = el("select", {}, ...choices.map((c) => el("option", { value: c }, c)));
      input.value = profile?.[f.key] ?? choices[0];
    } else {
      input = el("input", { type: f.secret ? "password" : "text", maxlength: "128", autocomplete: "new-password", spellcheck: "false",
                            placeholder: f.secret ? (profile?.has?.[f.key] ? "unchanged" : "") : (f.placeholder || "") });
      if (!f.secret) input.value = profile?.[f.key] ?? "";
    }
    return { f, input, row: el("label", {}, f.label, input) };
  });
  const sync = () => {
    const v3 = fields.find((x) => x.f.key === "version").input.value === "3";
    fields.forEach(({ f, row }) => { row.hidden = f.key === "community" ? v3 : ["user", "auth_protocol", "auth_key", "priv_protocol", "priv_key"].includes(f.key) ? !v3 : false; });
  };
  fields.find((x) => x.f.key === "version").input.addEventListener("change", sync);
  sync();
  const save = el("button", { type: "button", class: "btn primary", onclick: async () => {
    const values = {};
    fields.forEach(({ f, input, row }) => { if (!row.hidden && input.value.trim() !== "") values[f.key] = input.value; });
    try {
      msg.textContent = "";
      if (saveAs) await saveAs(values, fields.filter((x) => !x.row.hidden && x.f.secret && x.input.value === "" && profile?.has?.[x.f.key]).map((x) => x.f.key));
      else await api("/api/snmp-profiles", { method: "POST", body: JSON.stringify({ id: profile?.id ?? null, name: name.value.trim(), values }) });
      done();
    } catch (e) { adminError(msg, e); }
  } }, profile ? "Save" : "Add profile");
  return el("div", { class: "admin-form" }, nameRow, ...fields.map((x) => x.row), save, msg);
}

function snmpProfileCard(lists, profile, done) {
  const msg = el("p", { class: "muted", role: "status" });
  const summary = profile.version === "3"
    ? `SNMP v3, user ${profile.user || "-"}, ${profile.auth_protocol} / ${profile.priv_protocol}, port ${profile.port}`
    : `SNMP v2c, port ${profile.port}`;
  const used = el("details", {}, el("summary", {}, profile.used.length ? `In use: ${profile.used.length} switch${profile.used.length === 1 ? "" : "es"}` : "Not in use"),
    ...(profile.used.length ? [el("ul", {}, ...profile.used.map((s) => el("li", {}, el("a", { href: `#/switch/${encodeURIComponent(s.id)}` }, s.name), s.site ? ` · ${s.site}` : "")))] : []));
  const buttons = [];
  buttons.push(el("button", { type: "button", class: "btn light", onclick: () => {
    const edit = card.querySelector(".settings-form-host");
    edit.hidden = !edit.hidden;
  } }, "Edit"));
  buttons.push(el("button", { type: "button", class: "btn light", onclick: async () => {
    const name = window.prompt("Name of the copy", `${profile.name} copy`);
    if (!name) return;
    try { await api(`/api/snmp-profiles/${profile.id}/copy`, { method: "POST", body: JSON.stringify({ name: name.trim() }) }); done(); }
    catch (e) { adminError(msg, e); }
  } }, "Copy"));
  if (!profile.default) buttons.push(el("button", { type: "button", class: "btn light", onclick: async () => {
    const warn = profile.used.length ? `\n\n${profile.used.length} switch(es) have these settings. They keep them.` : "";
    if (!window.confirm(`Delete the profile “${profile.name}”?${warn}`)) return;
    try { await api(`/api/snmp-profiles/${profile.id}`, { method: "DELETE" }); done(); }
    catch (e) { adminError(msg, e); }
  } }, "Delete"));
  const host = el("div", { class: "settings-form-host", hidden: "" });
  // the default is part of the server settings: saved there, a secret left empty stays as it is
  const saveDefault = async (values, kept) => {
    const server = await api("/api/settings");
    const send = { ...values };
    for (const key of kept) send[key] = server.keep;
    await api("/api/settings/snmp", { method: "POST", body: JSON.stringify({ values: send }) });
  };
  host.append(snmpProfileForm(lists, profile, done, profile.default ? saveDefault : null));
  const card = el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, profile.name, profile.default ? el("span", { class: "muted" }, " · default") : ""), el("span", { class: "muted" }, summary)),
    used, el("div", { class: "card-row" }, ...buttons), msg, host,
    ...(profile.default ? [el("p", { class: "muted" }, "Every switch without settings of its own uses the default.")] : []));
  return card;
}

function renderSnmpProfiles(data) {
  const reload = () => api("/api/snmp-profiles").then((d) => { if (location.hash === "#/baseline/snmp") renderSnmpProfiles(d); }).catch((e) => adminError($("#sites"), e));
  const add = el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "New profile")), snmpProfileForm(data, null, reload));
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "SNMP baseline"), el("a", { class: "nlink", href: "#/" }, "← Sites")),
    el("p", { class: "muted" }, "Named sets of SNMP settings. Nothing is written to a switch here; a profile is used when a switch or a network scan is set up."),
    el("div", { class: "settings" }, ...data.profiles.map((p) => snmpProfileCard(data, p, reload)), add));
}
