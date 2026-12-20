"use strict";
// Intercom: the in-app inbox (intercom.py). Uses el(), api(), me, age(), adminError(), labelOf() of
// app.js and watchEdits() of unsaved.js. No innerHTML; what people typed is never translated.

const TOPICS = { site: "Access to a site", vlan: "A VLAN", ports: "Ports on a switch", right: "A right on a site",
  feature: "Vendors or Inventory", otp: "Reset my one-time password", other: "Something else" };
const STATUSES = { open: "Waiting", accepted: "Accepted, being worked on", approved: "Approved", denied: "Denied", done: "Done" };
const REPORTS = { bug: "Bug", feature: "Missing feature" };
const REPORT_STATUSES = { open: "Received", accepted: "Handled here", sent: "Sent to the project", denied: "Rejected", done: "Done" };
const PROJECT = "https://github.com/andy-d-70/av-switch-management/";
let lastPage = "";
const pickedMessages = new Set();          // ticked for "Acknowledge" and "Delete" together
window.addEventListener("hashchange", (e) => {              // which page a report is about: the kind only, no names
  const from = /^#\/([a-z]+)/.exec(new URL(e.oldURL).hash)?.[1] || "sites";
  if (from !== "intercom") lastPage = from;
});
$("#report").addEventListener("click", () => openReport());
$("#message-settings").addEventListener("click", () => openMessageSettings());

// the inbox opens in a window over the page; #/intercom stays as a page of its own for links to it
const inboxBox = $("#inbox-box"), inboxBody = $("#inbox-body");
async function intercomData() {
  const [data, sites, users, roles] = await Promise.all([api("/api/intercom"), api("/api/sites"),
    me.admin ? api("/api/users") : null, me.admin ? api("/api/roles") : null]);
  return [data, sites.sites, me.admin ? { users: users.users, roles: roles.roles, sites: roles.sites,
    switches: sites.sites.flatMap((s) => s.switches).flatMap((s) => [s.name, s.host]) } : null];
}
async function drawInbox() {
  try {
    const loaded = await intercomData();
    if (inboxBox.open) renderIntercom(...loaded, inboxBody);
  } catch (e) {
    if (!(e instanceof LoginRequired)) inboxBody.replaceChildren(el("p", { class: "alert" }, `Could not load: ${e.message}`));
  }
}
function openInbox() {
  if (!inboxBox.open) { inboxBody.replaceChildren(); inboxBox.showModal(); }
  return drawInbox();
}
function closeInbox() {
  if (hasUnsaved(inboxBox) && !window.confirm("There are unsaved changes on this page. Leave without saving?")) return false;
  forgetUnsavedIn(inboxBox);
  inboxBox.close();
  return true;
}
const forgetUnsavedIn = (box) => { for (const part of box.querySelectorAll("[data-unsaved]")) markSaved(part); };
const redrawInbox = () => (inboxBox.open ? drawInbox() : location.hash === "#/intercom" ? render() : null);

// a form of its own in a small window above the messages
function messageWindow(fill) {
  const dialog = el("dialog", { class: "dialog answer message-window" });
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const body = el("div");
  const shut = () => {
    if (hasUnsaved(dialog) && !window.confirm("There are unsaved changes on this page. Leave without saving?")) return;
    forgetUnsavedIn(dialog);
    dialog.close();
  };
  dialog.append(body, msg, el("div", { class: "buttons" }, el("button", { type: "button", class: "btn light", onclick: shut }, "Close")));
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); shut(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  fill(body, msg, () => { dialog.close(); return redrawInbox(); });
}
const openRequest = (sites) => messageWindow((body, msg, done) => body.append(askCard(sites, msg, done)));
const openAnnounce = (sites, extra) => messageWindow((body, msg, done) => body.append(announceCard(sites, extra, msg, done)));
const openReport = () => messageWindow((body, msg, done) => body.append(reportCard(msg, () => (done(), inboxBox.open || location.hash === "#/intercom" ? null : openInbox()))));
const openMessageSettings = () => messageWindow(async (body, msg) => {
  const draw = async () => {
    try { body.replaceChildren(settingsCard(await api("/api/intercom"), msg, draw)); }
    catch (e) { adminError(msg, e); }
  };
  await draw();
});

// each user's own choice: what comes to the inbox, and what also comes by mail
function settingsCard(data, msg, redraw) {
  const act = async (body) => {
    try { await sendTo("/prefs", body); await redraw(); await redrawInbox(); }
    catch (e) { adminError(msg, e); }
  };
  const wanted = el("input", { type: "checkbox" });
  wanted.checked = data.system;
  wanted.addEventListener("change", () => act({ system: wanted.checked }));
  const tick = (column, type, label) => {
    const box = el("input", { type: "checkbox", "aria-label": `${label}: ${column === "types" ? "Intercom" : "Email"}` });
    box.checked = data[column].includes(type);
    box.addEventListener("change", () => act({ [column]: box.checked ? [...data[column], type] : data[column].filter((t) => t !== type) }));
    return box;
  };
  const row = (label, inbox, byMail) => el("tr", {}, el("td", {}, label), el("td", {}, inbox),
    data.can_mail ? el("td", {}, byMail) : null);
  const choices = el("table", { class: "ports routing" },
    el("thead", {}, el("tr", {}, el("th", {}, "Message"), el("th", {}, "Intercom"), data.can_mail ? el("th", {}, "Email") : null)),
    el("tbody", {}, ...Object.entries(SYSTEM_TYPES).filter(([type]) => me.admin || !ADMIN_TYPES.includes(type))
      .map(([type, label]) => row(label, tick("types", type, label), data.can_mail ? tick("mail", type, label) : null)),
      row("Announcements", el("span", { class: "muted" }, "always"), data.can_mail ? tick("mail", "announce", "Announcements") : null)));
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "My messages"),
    data.can_mail ? el("span", { class: "muted" }, "Requests and their answers are always mailed to you.") : null), choices,
    me.admin ? el("div", { class: "admin-form" }, el("label", { class: "check" }, wanted, "Show me the warnings assigned to others too")) : null);
}
const inboxIdle = () => inboxBox.open && !hasUnsaved(inboxBox) && document.querySelectorAll("dialog[open]").length === 1
  && !inboxBox.querySelector("input:focus, textarea:focus, select:focus");
$("#inbox").addEventListener("click", (e) => {
  if (location.hash === "#/intercom" || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  openInbox();
});
inboxBox.addEventListener("cancel", (e) => { e.preventDefault(); closeInbox(); });
inboxBox.addEventListener("close", () => inboxBody.replaceChildren());
inboxBox.addEventListener("click", (e) => {
  const link = e.target.closest("a");
  if (e.target === inboxBox) closeInbox();                                  // outside
  else if (link?.getAttribute("href")?.startsWith("#") && !closeInbox()) e.preventDefault();
});
window.addEventListener("hashchange", () => { if (inboxBox.open) inboxBox.close(); });
const NEWS = { offline: "Switch stopped answering", online: "Switch answers again", hardware: "Hardware problem", port: "Port", restart: "Switch restarted" };
const SYSTEM_TYPES = { offline: "Switch stopped answering", online: "Switch answers again", hardware: "Hardware problem",
  port: "Port events", restart: "Switch restarted", discovered: "New switch found", server: "Server warnings", baseline: "Differs from the baseline" };
const ADMIN_TYPES = ["restart", "discovered", "server", "baseline"];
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

function renderIntercom(data, sites, extra, host = $("#sites")) {
  const msg = el("p", { class: "muted trace-note", role: "status" });
  const act = async (path, body) => {
    try { await sendTo(path, body); await redrawInbox(); }
    catch (e) { adminError(msg, e); }
  };
  const requests = data.items.filter((m) => m.kind === "request");
  const reports = data.items.filter((m) => m.kind === "report");
  const notes = data.items.filter((m) => m.kind === "announce");
  const system = data.items.filter((m) => m.kind === "system");
  const card = (title, hint, ...content) => el("div", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, title), hint ? el("span", { class: "muted" }, hint) : null), ...content);
  const none = (text) => el("p", { class: "muted empty" }, text);

  // the bar for several at once: only what is still listed counts
  for (const id of pickedMessages) if (!data.items.some((m) => m.id === id)) pickedMessages.delete(id);
  const boxes = new Map();
  const bar = el("div", { class: "filter-row bulk-messages" });
  const many = async (what) => {
    const ids = [...pickedMessages].slice(0, 500);
    if (what === "delete" && !window.confirm(`Delete ${ids.length} message${ids.length === 1 ? "" : "s"}?`)) return;
    pickedMessages.clear();
    await act(`/bulk/${what}`, { ids });
  };
  const drawBar = () => {
    const all = el("input", { type: "checkbox", onchange: () => {
      for (const [id, box] of boxes) { box.checked = all.checked; if (all.checked) pickedMessages.add(id); else pickedMessages.delete(id); }
      drawBar();
    } });
    all.checked = boxes.size > 0 && pickedMessages.size === boxes.size;
    const some = pickedMessages.size;
    bar.replaceChildren(el("label", { class: "check" }, all, "Select all"), ...(some ? [el("b", {}, `${some} selected`),
      me.simulated_by ? "" : button("Acknowledge", "light", () => many("ack")), button("Delete", "light", () => many("delete"))] : []));
  };
  const pick = (m) => {
    const box = el("input", { type: "checkbox", "aria-label": "Select this message", onchange: () => {
      if (box.checked) pickedMessages.add(m.id); else pickedMessages.delete(m.id);
      drawBar();
    } });
    box.checked = pickedMessages.has(m.id);
    boxes.set(m.id, box);
    return box;
  };

  const entry = (m, head, body, buttons) => el("div", { class: `message${m.new ? " new" : ""}` },
    el("div", { class: "message-head" }, pick(m), ...head, el("span", { class: "spacer" }), el("span", { class: "muted", title: new Date(m.at * 1000).toLocaleString() }, age(m.at))),
    ...body, ...m.acks.map((a) => el("p", { class: "muted", title: new Date(a.at * 1000).toLocaleString() }, `✓ acknowledged by ${a.by}`)),
    el("div", { class: "choices" }, m.acked || me.simulated_by ? null : button("Acknowledge", "light", () => act(`/${m.id}/ack`)), ...buttons));
  const button = (text, kind, onclick) => el("button", { type: "button", class: `btn ${kind}`, onclick }, text);
  const remove = (m, text) => button(text, "light", () => (text !== "Delete" || window.confirm("Delete this message for everyone?")) && act(`/${m.id}/delete`));

  const request = (m) => entry(m, [el("b", {}, TOPICS[m.topic] || m.topic),
    me.admin ? el("span", { translate: "no" }, m.username) : null, about(m) ? el("span", { class: "muted", translate: "no" }, about(m)) : null,
    el("span", { class: `chip state ${m.status}` }, STATUSES[m.status])], [
    el("p", {}, words(m.text)),
    m.done ? el("p", { class: "muted" }, el("span", {}, "Given: "), words(m.done)) : null,
    m.answer || m.decided_by ? el("p", { class: "muted" }, el("span", { translate: "no" }, m.decided_by), m.answer ? ": " : "", words(m.answer)) : null],
  me.admin && (m.status === "open" || m.status === "accepted") ? [button("Answer…", "primary", () => answerDialog(m, sites, extra)), remove(m, "Delete")]
    : me.admin || (m.mine && m.status !== "open") ? [remove(m, "Delete")] : m.mine ? [remove(m, "Withdraw")] : []);
  const report = (m) => entry(m, [el("b", {}, REPORTS[m.topic]), el("span", { translate: "no" }, m.meta.title),
    me.admin ? el("span", { class: "muted", translate: "no" }, m.username) : null, m.meta.security ? el("span", { class: "chip state denied" }, "Security") : null,
    el("span", { class: `chip state ${m.status}` }, REPORT_STATUSES[m.status])], [
    el("p", {}, words(m.text)),
    m.answer || m.decided_by ? el("p", { class: "muted" }, el("span", { translate: "no" }, m.decided_by), m.answer ? ": " : "", words(m.answer)) : null,
    m.done ? el("p", {}, el("a", { class: "nlink", href: m.done, target: "_blank", rel: "noopener noreferrer" }, "See it at the project")) : null],
  me.admin && (m.status === "open" || m.status === "accepted") ? [button("Handle…", "primary", () => reportDialog(m, extra)), remove(m, "Delete")]
    : me.admin || (m.mine && m.status !== "open") ? [remove(m, "Delete")] : m.mine ? [remove(m, "Withdraw")] : []);
  const note = (m) => entry(m, [el("b", { translate: "no" }, m.username),
    el("span", { class: "muted" }, m.to_kind === "all" ? "to everyone" : m.to_kind === "site" ? "to a site" : m.to_kind === "group" ? "to a group" : "to one user"),
    me.admin && m.to_kind !== "all" ? el("span", { class: "muted", translate: "no" }, m.to_kind === "site" ? m.site_name : m.to_name) : null],
  [el("p", {}, words(m.text))], me.admin || m.mine ? [remove(m, "Delete")] : []);
  const news = (m) => entry(m, m.topic === "server" ? [el("b", {}, "This server")] : m.topic === "discovered" ? [el("b", {}, "New switch found"),
    el("a", { class: "nlink", href: "#/" }, "Sites")] : [el("b", {}, NEWS[m.topic] || m.topic),
    el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(m.switch_id)}`, translate: "no" }, m.switch_name),
    el("span", { class: "muted", translate: "no" }, m.site_name)], [m.text ? el("p", {}, words(m.text)) : null], me.admin ? [remove(m, "Delete")] : []);

  host.replaceChildren(el("div", { class: "toolbar" }, el("h1", {}, "Intercom"), host === inboxBody
    ? el("button", { type: "button", class: "btn light inbox-close", onclick: closeInbox }, "Close ✕") : el("a", { class: "nlink", href: "#/" }, "← Sites")),
    me.simulated_by ? "" : el("div", { class: "filter-row message-new" },
      me.admin ? null : button("New request", "primary", () => openRequest(sites)),
      button("Report", "light", openReport),
      me.admin ? button("Announce", "light", () => openAnnounce(sites, extra)) : null),
    msg, data.items.length ? bar : "",
    card("Requests", me.admin ? "One list for all administrators: the first answer counts." : null,
      requests.length ? el("div", {}, ...requests.map(request)) : none("No requests.")),
    card("Bugs and ideas", me.admin ? "Sent by your users: you decide what goes to the project." : null,
      reports.length ? el("div", {}, ...reports.map(report)) : none("Nothing reported.")),
    card("Messages", null, notes.length ? el("div", {}, ...notes.map(note)) : none("No messages.")),
    card("System messages", "Switches you can see that stop answering, answer again or report a hardware problem.",
      system.length ? el("div", {}, ...system.map(news)) : none("Nothing has happened.")));
  drawBar();
  inboxBadge(me.admin ? [...requests, ...reports, ...system].filter((m) => m.new).length : 0);
  if (!me.simulated_by) sendTo("/read").catch(() => {});
}

// --- what users and administrators write ------------------------------------------
const textBox = (label) => {
  const box = el("textarea", { rows: "3", maxlength: "1000", required: "", "aria-label": label });
  return [box, el("label", { class: "wide-field" }, label, box)];
};

function askCard(sites, msg, done) {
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
      await done();
    } catch (err) { adminError(msg, err); }
  });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Ask the administrators"),
    el("span", { class: "muted" }, "All of them see it. You are told here when one of them answers.")), form);
}

function announceCard(sites, extra, msg, done) {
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
      await done();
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
  const send = async (path, body) => {
    try { await sendTo(`/${m.id}/${path}`, body); dialog.close(); await redrawInbox(); }
    catch (e) { adminError(msg, e); }
  };
  const button = (label, kind, onclick) => el("button", { type: "button", class: `btn ${kind}`, onclick }, label);
  const reply = (action) => () => send("answer", { action, answer: answer.value });
  dialog.append(el("h3", {}, TOPICS[m.topic]),
    el("p", {}, el("b", { translate: "no" }, m.username), " ", el("span", { class: "muted", translate: "no" }, about(m))),
    el("p", {}, words(m.text)),
    el("div", { class: "answer-fields" }, ...give, field("Answer (the user reads it)", answer)),
    msg,
    el("div", { class: "buttons" },
      applies ? button("Approve", "approve", () => send("approve", { give: collect(), answer: answer.value })) : null,
      !applies && m.status === "open" ? button("Accept", "approve", reply("accept")) : null,
      m.status === "accepted" ? button("Mark as done", applies ? "light" : "approve", reply("done")) : null,
      applies && m.status === "open" ? button("Accept, work first", "light", reply("accept")) : null,
      button("Deny", "deny", reply("deny")),
      button("Cancel", "light", () => dialog.close())));
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

// --- bugs and ideas ------------------------------------------------------------------
function reportCard(msg, done) {
  const topic = el("select", {}, ...Object.entries(REPORTS).map(([v, t]) => el("option", { value: v }, t)));
  const title = el("input", { type: "text", maxlength: "120", required: "", autocomplete: "off" });
  const text = el("textarea", { rows: "4", maxlength: "4000", required: "" });
  const security = el("input", { type: "checkbox" });
  const form = watchEdits(el("form", {}, el("div", { class: "admin-form" }, el("label", {}, "Kind", topic), el("label", {}, "In one line", title),
    el("label", { class: "wide-field" }, "What happened, or what is missing?", text), el("label", { class: "check" }, security, "This may be a security problem"),
    el("button", { class: "btn primary", type: "submit" }, "Send"))));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await sendTo("/reports", { topic: topic.value, title: title.value, text: text.value, page: lastPage,
        browser: navigator.userAgent.slice(0, 200), security: security.checked });
      markSaved(form);
      await done();
    } catch (err) { adminError(msg, err); }
  });
  return el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Report a bug or a missing feature"),
    el("span", { class: "muted" }, "Goes to your administrators. Sent along: the app version, the page you came from and your browser.")), form);
}

// What in a text should not be public. A help for the eye, not a guarantee.
function privateBits(text, names) {
  const found = new Set();
  for (const re of [/\b(?:\d{1,3}\.){3}\d{1,3}(?:\/\d{1,2})?\b/g, /\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b/gi, /\b(?:[0-9a-f]{4}\.){2}[0-9a-f]{4}\b/gi,
    /[^\s@<>]+@[^\s@<>]+\.[a-z]{2,}/gi, /\b[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){3,7}\b/gi]) {
    for (const m of text.match(re) || []) found.add(m);
  }
  const low = text.toLowerCase();
  for (const n of names) if (n.length > 2 && low.includes(n.toLowerCase())) found.add(n);
  return [...found];
}

function reportDialog(m, extra) {
  const dialog = el("dialog", { class: "dialog answer" });
  const msg = el("p", { class: "error", role: "alert" });
  const button = (label, kind, onclick) => el("button", { type: "button", class: `btn ${kind}`, onclick }, label);
  const answer = el("textarea", { rows: "2", maxlength: "1000" });
  const send = async (action, more = {}) => {
    try { await sendTo(`/${m.id}/answer`, { action, answer: answer.value, ...more }); dialog.close(); await redrawInbox(); }
    catch (e) { adminError(msg, e); }
  };
  const prepare = el("div", { class: "answer-fields" });
  const security = m.meta.security;
  const title = el("input", { type: "text", value: m.meta.title, maxlength: "120" });
  const text = el("textarea", { rows: "6", maxlength: "4000" });
  text.value = m.text;
  const names = [...extra.users.map((u) => u.username), ...extra.sites.map((s) => s.plain || s.name), ...extra.switches];
  const warn = el("p", { class: "alert" });
  const checked = el("input", { type: "checkbox" });
  const link = el("input", { type: "text", maxlength: "300", placeholder: `${PROJECT}issues/…`, autocomplete: "off" });
  const whole = () => `${title.value}\n\n${text.value}\n\nVersion ${m.meta.version} · page: ${m.meta.page || "–"} · ${m.meta.browser}`;
  const open = el("a", { class: "btn approve", target: "_blank", rel: "noopener noreferrer" }, security ? "Open a private report on GitHub" : "Open the form on GitHub");
  const update = () => {
    const bits = privateBits(`${title.value}\n${text.value}`, names);
    warn.hidden = !bits.length;
    warn.replaceChildren(el("span", {}, "Check these before sending:"), " ", el("span", { translate: "no" }, bits.join(", ")));
    const q = new URLSearchParams(m.topic === "bug" ? { template: "bug_report.yml", title: title.value, what: text.value, version: m.meta.version }
      : { template: "feature_request.yml", title: title.value, what: text.value });
    let url = `${PROJECT}issues/new?${q}`;
    if (url.length > 6000) url = `${PROJECT}issues/new?${new URLSearchParams({ template: q.get("template"), title: title.value })}`;
    if (checked.checked) open.setAttribute("href", security ? `${PROJECT}security/advisories/new` : url);
    else open.removeAttribute("href");
    open.classList.toggle("off", !checked.checked);
  };
  for (const i of [title, text]) i.addEventListener("input", () => { checked.checked = false; update(); });      // look again
  checked.addEventListener("input", update);
  const copy = button("Copy text", "light", async () => {
    try { await navigator.clipboard.writeText(whole()); msg.textContent = "Copied."; }
    catch { text.select(); msg.textContent = "Copy the marked text by hand."; }
  });
  prepare.append(el("p", { class: "muted" }, security ? "A security problem goes in privately: copy the text, then fill in the form."
    : "You submit it yourself with your GitHub account. Public for everyone: remove names and addresses."),
    el("label", {}, "Title", title), el("label", {}, "Text", text), warn,
    el("label", { class: "check" }, checked, "I have checked: no private data in it"), el("div", { class: "buttons" }, open, copy),
    el("label", {}, "Link to it, once it is there (optional)", link), el("div", { class: "buttons" }, button("Mark as sent", "primary", () => send("sent", { link: link.value }))));
  prepare.hidden = true;
  dialog.append(el("h3", {}, REPORTS[m.topic]), el("p", {}, el("b", { translate: "no" }, m.meta.title)),
    el("p", { class: "muted", translate: "no" }, `${m.username} · ${m.meta.version} · ${m.meta.page || "–"}`), el("p", {}, words(m.text)),
    el("div", { class: "answer-fields" }, el("label", {}, "Answer (the user reads it)", answer)), prepare, msg,
    el("div", { class: "buttons" },
      button("Prepare for the project", "approve", () => { prepare.hidden = false; update(); }),
      m.status === "open" ? button("Handle here", "light", () => send("accept")) : button("Mark as done", "light", () => send("done")),
      button("Reject", "deny", () => (answer.value.trim() ? send("deny") : (msg.textContent = "Say why, in a few words."))),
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
    el("label", {}, "Switch change history (days)", changes),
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
