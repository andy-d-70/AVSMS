"use strict";
// Intercom: the in-app inbox (intercom.py). Uses el(), api(), me, age(), adminError(), labelOf() of
// app.js and watchEdits() of unsaved.js. No innerHTML; what people typed is never translated.

const TOPICS = { site: "Access to a site", vlan: "A VLAN", ports: "Ports on a switch", right: "A right on a site",
  feature: "Vendors or Inventory", otp: "Reset my one-time password", other: "Something else" };
const STATUSES = { open: "Waiting", accepted: "Accepted, being worked on", approved: "Approved", denied: "Denied", done: "Done" };
const NEWS = { offline: "Switch stopped answering", online: "Switch answers again", hardware: "Hardware problem" };
const APPLIES = ["site", "vlan", "ports", "right", "feature", "otp"];

// the badge at the envelope in the top bar
function inboxBadge(count) {
  const badge = $("#inbox-count");
  badge.textContent = count > 99 ? "99+" : String(count);
  badge.hidden = !count;
}

const words = (text) => el("span", { class: "words", translate: "no" }, text);
const about = (m) => [m.switch_name, m.site_name].filter(Boolean).join(" · ");
const sendTo = (path, body) => api(`/api/intercom${path}`, { method: "POST", body: JSON.stringify(body || {}) });

function renderIntercom(data, sites, extra) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const act = async (path, body) => {
    try { await sendTo(path, body); await render(); }
    catch (e) { adminError(msg, e); }
  };
  const requests = data.items.filter((m) => m.kind === "request");
  const notes = data.items.filter((m) => m.kind === "announce");
  const system = data.items.filter((m) => m.kind === "system");
  const card = (title, hint, ...content) => el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, title), hint ? el("span", { class: "muted" }, hint) : null), ...content);
  const none = (text) => el("p", { class: "muted empty" }, text);

  const entry = (m, head, body, buttons) => el("div", { class: `message${m.new ? " new" : ""}` },
    el("div", { class: "message-head" }, ...head, el("span", { class: "spacer" }), el("span", { class: "muted", title: new Date(m.at * 1000).toLocaleString() }, age(m.at))),
    ...body, buttons.length ? el("div", { class: "choices" }, ...buttons) : null);
  const button = (text, kind, onclick) => el("button", { type: "button", class: `btn ${kind}`, onclick }, text);
  const remove = (m, text) => button(text, "light", () => act(`/${m.id}/delete`));

  const request = (m) => entry(m, [el("b", {}, TOPICS[m.topic] || m.topic),
    me.admin ? el("span", { translate: "no" }, m.username) : null, about(m) ? el("span", { class: "muted", translate: "no" }, about(m)) : null,
    el("span", { class: `chip state ${m.status}` }, STATUSES[m.status])], [
    el("p", {}, words(m.text)),
    m.done ? el("p", { class: "muted" }, el("span", {}, "Given: "), words(m.done)) : null,
    m.answer || m.decided_by ? el("p", { class: "muted" }, el("span", { translate: "no" }, m.decided_by), m.answer ? ": " : "", words(m.answer)) : null],
  me.admin && (m.status === "open" || m.status === "accepted") ? [button("Answer…", "primary", () => answerDialog(m, sites, extra))]
    : me.admin ? [remove(m, "Delete")] : m.status === "open" ? [remove(m, "Withdraw")] : []);
  const note = (m) => entry(m, [el("b", { translate: "no" }, m.username),
    el("span", { class: "muted" }, m.to_kind === "all" ? "to everyone" : m.to_kind === "site" ? "to a site" : m.to_kind === "group" ? "to a group" : "to one user"),
    me.admin && m.to_kind !== "all" ? el("span", { class: "muted", translate: "no" }, m.to_kind === "site" ? m.site_name : m.to_name) : null],
  [el("p", {}, words(m.text))], me.admin ? [remove(m, "Delete")] : []);
  const news = (m) => entry(m, [el("b", {}, NEWS[m.topic] || m.topic),
    el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(m.switch_id)}`, translate: "no" }, m.switch_name),
    el("span", { class: "muted", translate: "no" }, m.site_name)], [m.text ? el("p", {}, words(m.text)) : null], []);

  const wanted = el("input", { type: "checkbox" });
  wanted.checked = data.system;
  wanted.addEventListener("change", () => act("/prefs", { system: wanted.checked }));

  $("#sites").replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Intercom"), el("a", { class: "nlink", href: "#/" }, "← Sites")),
    msg,
    me.admin || me.simulated_by ? "" : askCard(sites, msg),
    card("Requests", me.admin ? "One list for all administrators: the first answer counts." : null,
      requests.length ? el("div", {}, ...requests.map(request)) : none("No requests.")),
    card("Messages", null, notes.length ? el("div", {}, ...notes.map(note)) : none("No messages.")),
    me.admin && !me.simulated_by ? announceCard(sites, extra, msg) : "",
    card("System messages", "Switches you can see that stop answering, answer again or report a hardware problem.",
      el("div", { class: "admin-form" }, el("label", { class: "check" }, wanted, "Show them in my Intercom")),
      data.system ? (system.length ? el("div", {}, ...system.map(news)) : none("Nothing has happened.")) : ""));
  inboxBadge(me.admin ? requests.filter((m) => m.status === "open").length : 0);
  if (!me.simulated_by) sendTo("/read").catch(() => {});
}

// --- what users and administrators write ------------------------------------------
const textBox = (label) => {
  const box = el("textarea", { rows: "3", maxlength: "1000", required: "", "aria-label": label });
  return [box, el("label", { class: "wide-field" }, label, box)];
};

function askCard(sites, msg) {
  const topic = el("select", {}, ...Object.entries(TOPICS).map(([v, t]) => el("option", { value: v }, t)));
  const site = el("select", {}, el("option", { value: "" }, "–"),
    ...sites.map((s) => el("option", { value: s.id, translate: "no" }, labelOf(s))));
  const sw = el("select", {});
  const fill = () => sw.replaceChildren(el("option", { value: "" }, "–"), ...sites.filter((s) => !site.value || s.id === site.value)
    .flatMap((s) => s.switches).map((s) => el("option", { value: s.id, translate: "no" }, s.name)));
  site.addEventListener("change", fill);
  fill();
  const [text, textRow] = textBox("What do you need?");
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, el("label", {}, "About", topic),
    el("label", {}, "Site", site), el("label", {}, "Switch", sw), textRow, el("button", { class: "btn primary", type: "submit" }, "Send"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await sendTo("/requests", { topic: topic.value, site: site.value, switch_id: sw.value, text: text.value });
      markSaved(form);
      await render();
    } catch (err) { adminError(msg, err); }
  });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Ask the administrators"),
    el("span", { class: "muted" }, "All of them see it. You are told here when one of them answers.")), form);
}

function announceCard(sites, extra, msg) {
  const to = el("select", {}, el("option", { value: "all" }, "Everyone"),
    el("optgroup", { label: "A site" }, ...sites.map((s) => el("option", { value: `site:${s.id}`, translate: "no" }, labelOf(s)))),
    el("optgroup", { label: "A user" }, ...extra.users.map((u) => el("option", { value: `user:${u.source}:${u.username}`, translate: "no" }, u.username))),
    el("option", { value: "group:" }, "A directory group…"));
  const group = el("input", { type: "text", maxlength: "512", autocomplete: "off" });
  const groupRow = el("label", {}, "Group", group);
  groupRow.hidden = true;
  to.addEventListener("change", () => { groupRow.hidden = to.value !== "group:"; });
  const [text, textRow] = textBox("Message");
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, el("label", {}, "To", to), groupRow, textRow,
    el("button", { class: "btn primary", type: "submit" }, "Send"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const [kind, ...rest] = to.value.split(":");
    try {
      await sendTo("/announce", { to: kind, name: kind === "group" ? group.value : rest.join(":"), text: text.value });
      markSaved(form);
      await render();
    } catch (err) { adminError(msg, err); }
  });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Announce"),
    el("span", { class: "muted" }, "One way: there is no reply.")), form);
}

// the popup of a request: set what is to be given, then approve or deny
function answerDialog(m, sites, extra) {
  const dialog = el("dialog", { class: "dialog answer" });
  const msg = el("p", { class: "error", role: "alert" });
  const tick = (value, label, on) => {
    const box = el("input", { type: "checkbox", value });
    box.checked = !!on;
    return [box, el("label", { class: "check" }, box, label)];
  };
  const field = (label, input) => el("label", {}, label, input);
  const text = (value = "", placeholder = "") => el("input", { type: "text", value, placeholder, maxlength: "200", autocomplete: "off" });
  const applies = APPLIES.includes(m.topic);
  const give = [];
  let collect = () => ({});
  const siteTicks = () => extra.sites.map((s) => {
    const [box, row] = tick(s.id, el("span", { translate: "no" }, s.name), s.id === m.site);
    return { box, row };
  });
  const chosen = (list) => list.filter((t) => t.box.checked).map((t) => t.box.value);
  if (m.topic === "site") {
    const list = siteTicks();
    give.push(el("div", { class: "ticks" }, ...list.map((t) => t.row)));
    collect = () => ({ sites: chosen(list) });
  } else if (m.topic === "right") {
    const role = el("select", {}, ...extra.roles.map((r) => el("option", { value: r.name, translate: "no" }, r.name)));
    const list = siteTicks();
    give.push(field("Role", role), el("div", { class: "ticks" }, ...list.map((t) => t.row)));
    if (!extra.roles.length) give.push(el("p", { class: "muted" }, "There is no role yet: create one on the Users page."));
    collect = () => ({ role: role.value, sites: chosen(list) });
  } else if (m.topic === "vlan") {
    const vlans = text("", "15-18");
    give.push(field("VLANs to add to their list", vlans));
    collect = () => ({ vlans: vlans.value });
  } else if (m.topic === "ports") {
    const sw = el("select", {}, ...sites.flatMap((s) => s.switches).map((s) => el("option", { value: s.id, translate: "no" }, s.name)));
    if (m.switch_id) sw.value = m.switch_id;
    const ports = text("", "1-12, 14"), vlans = text("", "15-18");
    give.push(field("Switch", sw), field("Ports to add", ports), field("VLANs there (empty = all theirs)", vlans));
    collect = () => ({ switch_id: sw.value, ports: ports.value, vlans: vlans.value });
  } else if (m.topic === "feature") {
    const list = [["vendors", "Vendors"], ["inventory", "Inventory"]].map(([v, t]) => { const [box, row] = tick(v, t); return { box, row }; });
    give.push(el("div", { class: "ticks" }, ...list.map((t) => t.row)));
    collect = () => ({ features: chosen(list) });
  } else if (m.topic === "otp") {
    give.push(el("p", {}, "Approving resets their one-time password; they set up a new one at the next sign-in."));
  } else {
    give.push(el("p", { class: "muted" }, "Nothing to set here: accept it, do the work, then mark it done."));
  }
  const answer = el("textarea", { rows: "2", maxlength: "1000" });
  const password = el("input", { type: "password", autocomplete: "current-password" });
  const send = async (path, body) => {
    try { await sendTo(`/${m.id}/${path}`, body); dialog.close(); await render(); }
    catch (e) { adminError(msg, e); }
  };
  const button = (label, kind, onclick) => el("button", { type: "button", class: `btn ${kind}`, onclick }, label);
  const reply = (action) => () => send("answer", { action, answer: answer.value });
  dialog.append(el("h3", {}, TOPICS[m.topic]),
    el("p", {}, el("b", { translate: "no" }, m.username), " ", el("span", { class: "muted", translate: "no" }, about(m))),
    el("p", {}, words(m.text)),
    el("div", { class: "answer-fields" }, ...give, field("Answer (the user reads it)", answer),
      applies && !me.sso ? field("Your own password, to approve", password) : null),
    msg,
    el("div", { class: "buttons" },
      applies ? button("Approve", "approve", () => send("approve", { give: collect(), answer: answer.value, own_password: password.value })) : null,
      !applies && m.status === "open" ? button("Accept", "approve", reply("accept")) : null,
      m.status === "accepted" ? button("Mark as done", applies ? "light" : "approve", reply("done")) : null,
      applies && m.status === "open" ? button("Accept, work first", "light", reply("accept")) : null,
      button("Deny", "deny", reply("deny")),
      button("Cancel", "light", () => dialog.close())));
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

// Settings page: how long the records are kept
function retentionCard(data) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const number = (value) => el("input", { type: "number", min: "1", max: "3650", value: String(value), required: "" });
  const messages = number(data.message_days), journalDays = number(data.journal_days), changes = number(data.history_days);
  const password = el("input", { type: "password", autocomplete: "current-password" });
  const warn = el("p", { class: "alert" }, "Kept for a long time: these records name people. Keep only what you need.");
  const check = () => { warn.hidden = ![messages, journalDays, changes].some((i) => Number(i.value) > data.warn_days); };
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" },
    el("label", {}, "Intercom messages (days)", messages), el("label", {}, "Journal (days)", journalDays),
    el("label", {}, "Switch change history (days)", changes), me.sso ? null : el("label", {}, "Your own password", password),
    el("button", { class: "btn primary", type: "submit" }, "Save"))));
  form.addEventListener("input", check);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/retention", { method: "POST", body: JSON.stringify({ message_days: Number(messages.value),
        journal_days: Number(journalDays.value), history_days: Number(changes.value), own_password: password.value }) });
      markSaved(form);
      password.value = "";
      msg.textContent = "Saved.";
    } catch (err) { adminError(msg, err); }
  });
  check();
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "How long data is kept"),
    el("span", { class: "muted" }, "Older entries are deleted. Requests still waiting for an answer stay.")),
    form, warn, el("p", { class: "muted trace-note" }, "Seen devices: set under discovery settings above. Server figures: 7 days."), msg);
}
