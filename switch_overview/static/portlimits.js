"use strict";
// Switch page, administrators: who works with which ports of this switch only. Uses el(), api(),
// adminError() of app.js and watchEdits() of unsaved.js. No innerHTML.

function portLimitsCard(sw) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const body = el("div", {}), teamNames = new Map();
  const who = el("select", {}), group = el("input", { type: "text", maxlength: "512", autocomplete: "off", spellcheck: "false" });
  const source = el("select", {}, el("option", { value: "ldap" }, "Directory group"), el("option", { value: "oidc" }, "Single sign-on group"));
  const ports = el("input", { type: "text", maxlength: "200", required: "", placeholder: "1-12, 14", autocomplete: "off" });
  const vlans = el("input", { type: "text", maxlength: "500", placeholder: "15-18, group name", autocomplete: "off" });
  const whoRow = el("label", {}, "User", who), sourceRow = el("label", {}, "Group from", source), groupRow = el("label", {}, "Group", group);
  const toggle = () => { const g = who.value === ""; sourceRow.hidden = !g; groupRow.hidden = !g; };
  who.addEventListener("change", toggle);
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, whoRow, sourceRow, groupRow,
    el("label", {}, "Ports", ports), el("label", {}, "VLANs or group names (empty = their VLAN list)", vlans),
    el("button", { class: "btn primary", type: "submit" }, "Save restriction"))));
  const send = async (entry) => {
    try {
      const data = await api("/api/port-limits", { method: "POST", body: JSON.stringify({ switch_id: sw.id, ...entry }) });
      draw(data.limits);
      msg.textContent = "Saved.";
      return true;
    } catch (e) { adminError(msg, e); return false; }
  };
  const draw = (limits) => body.replaceChildren(limits.length ? el("table", { class: "ports" },
    el("thead", {}, el("tr", {}, ...["Who", "Ports", "VLANs", ""].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...limits.map((l) => el("tr", {},
      el("td", {}, el("span", { translate: "no" }, l.source === "team" ? teamNames.get(l.subject) ?? l.subject : l.subject),
        l.group ? el("span", { class: "muted" }, l.source === "team" ? " (team)" : " (group)") : null),
      el("td", {}, l.ports), el("td", {}, l.vlans || "–"),
      el("td", {}, el("button", { class: "btn light", type: "button", onclick: () => send({ source: l.source, subject: l.subject, group: l.group, ports: "" }) }, "Remove"))))))
    : el("p", { class: "muted empty" }, "Nobody is restricted here: whoever may see this switch sees all its ports."));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const typed = who.value === "";
    const [from, ...name] = who.value.split(":");
    if (await send({ source: typed ? source.value : from, subject: typed ? group.value : name.join(":"), group: typed || from === "team",
      ports: ports.value, vlans: vlans.value })) { markSaved(form); ports.value = ""; vlans.value = ""; }
  });
  Promise.all([api("/api/users"), api(`/api/port-limits/${encodeURIComponent(sw.id)}`), api("/api/teams")]).then(([users, data, found]) => {
    for (const t of found.teams) teamNames.set(String(t.id), t.name);
    who.append(...users.users.filter((u) => u.role !== "admin" && !u.from_config)
      .map((u) => el("option", { value: `${u.source}:${u.username}`, translate: "no" }, u.username)),
    ...found.teams.map((t) => el("option", { value: `team:${t.id}` }, `Team: ${t.name}`)),
    el("option", { value: "" }, "A group…"));
    toggle();
    draw(data.limits);
  }).catch((e) => { msg.textContent = e.message; });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Port restrictions"),
    el("span", { class: "muted" }, "A restricted user works with these ports only. Uplinks stay readable.")), body, form, msg);
}
