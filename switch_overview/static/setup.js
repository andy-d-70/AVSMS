"use strict";
// Who is alerted (routing.py) and the setup check (wizard.py), for administrators. Uses el(), api(),
// me, adminError(), mailCard() of app.js, the cards of serversettings.js and watchEdits() of unsaved.js.

function routingCard(data) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const label = (c) => (c.id === "requests" ? "Requests and reports" : c.id === "server" ? "This server" : c.id === "rest" ? "Everything unticked" : null);
  const head = el("tr", {}, el("th", {}, "Alert"), ...data.columns.map((c) => el("th", label(c) ? {} : { translate: "no" }, label(c) || c.label)),
    el("th", {}, "By mail"), el("th", {}, "Mail address"));
  const boxes = (cols) => data.columns.map((c) => {
    const box = el("input", { type: "checkbox", "aria-label": label(c) || c.label });
    box.checked = cols.includes(c.id);
    return { id: c.id, box };
  });
  const rows = data.rows.map((r) => {
    const ticks = boxes(r.cols), byMail = el("input", { type: "checkbox", "aria-label": "By mail" });
    byMail.checked = r.mail;
    const address = el("input", { type: "email", value: r.address, maxlength: "254", autocomplete: "off", "aria-label": "Mail address" });
    return { key: r.key, ticks, byMail, address, tr: el("tr", {}, el("td", { translate: "no", title: r.key }, r.name),
      ...ticks.map((t) => el("td", {}, t.box)), el("td", {}, byMail), el("td", {}, address)) };
  });
  const teams = boxes(data.teams.cols);
  const sent = data.types.map((type) => {                 // what goes to Teams and alert mails at all
    const box = el("input", { type: "checkbox" });
    box.checked = data.shared.includes(type);
    return { type, box };
  });
  const hook = el("input", { type: "password", autocomplete: "new-password", maxlength: "2000", placeholder: data.teams.set ? "stored (empty = keep)" : "https://…" });
  const forget = el("input", { type: "checkbox" });
  const password = el("input", { type: "password", autocomplete: "current-password" });
  const test = el("button", { class: "btn light", type: "button", onclick: async () => {
    msg.textContent = "…";
    try {
      const out = await api("/api/routing/test", { method: "POST", body: "{}" });
      msg.replaceChildren(...out.results.flatMap((r) => [el("span", {}, r.kind === "teams" ? "Teams" : "Mail"), ": ",
        r.ok ? el("span", {}, "sent") : el("span", { translate: "no" }, r.error), " "]));
    } catch (e) { adminError(msg, e); }
  } }, "Send a test");
  const form = watchEdits(el("form", {}, el("div", { class: "scroll" }, el("table", { class: "ports tagmatrix routing" }, el("thead", {}, head),
    el("tbody", {}, ...rows.map((r) => r.tr), el("tr", {}, el("td", {}, "Microsoft Teams"), ...teams.map((t) => el("td", {}, t.box)), el("td", {}), el("td", {}))))),
    el("div", { class: "admin-form" }, el("b", {}, "Sent by mail and to Teams:"),
      ...sent.map((t) => el("label", { class: "check" }, t.box, SYSTEM_TYPES[t.type]))),
    el("div", { class: "admin-form" }, el("label", {}, "Teams webhook (a Power Automate workflow)", hook),
      data.teams.set ? el("label", { class: "check" }, forget, "Forget the webhook") : null,
      el("button", { class: "btn primary", type: "submit" }, "Save"), test)));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const ticked = (list) => list.filter((t) => t.box.checked).map((t) => t.id);
    const body = { rows: [...rows.map((r) => ({ key: r.key, cols: ticked(r.ticks), mail: r.byMail.checked, address: r.address.value })),
      { key: "teams", cols: ticked(teams) }],
    teams_url: forget.checked ? "" : hook.value.trim() || (data.teams.set ? data.keep : ""), own_password: password.value,
      types: sent.filter((t) => t.box.checked).map((t) => t.type) };
    try {
      await api("/api/routing", { method: "POST", body: JSON.stringify(body) });
      markSaved(form);
      password.value = hook.value = "";
      if (data.teams.set || body.teams_url) hook.placeholder = "stored (empty = keep)";
      msg.textContent = "Saved.";
    } catch (err) { adminError(msg, err); }
  });
  return el("div", { class: "card", id: "routing" }, el("div", { class: "card-head" }, el("h2", {}, "Who is alerted"),
    el("span", { class: "muted" }, "A column nobody ticks goes to “Everything unticked”, else to all administrators in Intercom. Everyone still sees every request.")),
    form, data.mail_ready ? null : el("p", { class: "muted trace-note" }, "Mail is off: set it up under Mail to alert by mail."), msg);
}

const CHECKS = {
  dns: { ok: "Names are resolved (DNS)", warn: "Names cannot be resolved: check the DNS server" },
  internet: { ok: "The internet can be reached", info: "No internet from here: fine for a closed network; update checks and Teams will not work" },
  time: { ok: "The clock is synchronised", warn: "The clock is not synchronised: one-time passwords depend on it", info: "Time synchronisation could not be read" },
  certificate: { ok: "The certificate is valid until", warn: "The certificate expires on" },
  allowlist: { ok: "Only listed networks may reach the app", info: "Any address that reaches the app may try to sign in (web.allowed_clients)" },
  community: { ok: "No switch uses the factory SNMP community", warn: "Switches using the factory SNMP community:" },
  switches: { ok: "Switches set up:", warn: "No switch yet: add them under Settings" },
  otp: { ok: "One-time passwords are on and yours is set up", warn: "One-time passwords are off, or yours is not set up" },
  backup: { ok: "Scheduled backups run", warn: "Scheduled backups need a look", off: "Scheduled backups are off",
    password: "Backups are scheduled, but there is no usable backup password (install.sh --setup backup)", failed: "The last backup failed" },
  mail: { ok: "Mail is set up", info: "Mail is off: no password reset links, no alerts by mail" },
  routing: { ok: "Who is alerted is set", info: "Nobody is chosen: all administrators get every warning in Intercom" },
};

function renderSetup(setup, server, routing) {
  const check = (c) => {
    const texts = CHECKS[c.name] || {};
    const special = c.name === "backup" && texts[c.detail];
    return el("li", {}, el("span", { class: `dot ${c.state === "ok" ? "ok" : c.state === "warn" ? "bad" : "none"}` }), " ",
      el("span", {}, special || texts[c.state] || c.name), !special && c.detail ? el("span", { translate: "no" }, ` ${c.detail}`) : null);
  };
  const cards = serverSettingsCards(server).filter((c) => c.dataset.section === "login");
  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Setup check"), el("a", { class: "nlink", href: "#/" }, "Finish → Sites")),
    el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "How things stand"), el("span", { class: "spacer" }),
      el("button", { class: "btn light", type: "button", onclick: () => render() }, "Check again")),
      el("ul", { class: "checks" }, ...setup.checks.map(check))),
    ...cards,
    ...(server.managed ? [backupSettingsCard(server.values)] : []),
    mailCard(), routingCard(routing),
    el("p", { class: "muted" }, "More: ", el("a", { class: "nlink", href: "#/users" }, "exempt users from one-time passwords"), " · ",
      el("a", { class: "nlink", href: "#/security" }, "where administrators may sign in from"), " · ",
      el("a", { class: "nlink", href: "#/settings" }, "all settings")));
}
