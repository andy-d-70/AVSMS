"use strict";
// Devices as assets: comments (one or many at once) and the FreeRADIUS export. Uses el(), api(), me of app.js. No innerHTML.

const DEVICE_TYPES = { AP: "📶", switch: "🔀", router: "🌐", phone: "☎", camera: "📷", "AV device": "🔊", printer: "🖨", server: "🖥", other: "●" };   // devicetypes.py
const typeMark = (type) => (type ? el("span", { class: "dtype" }, `${DEVICE_TYPES[type] || "●"} `, el("span", {}, type)) : null);

const picked = new Set();                      // MAC addresses ticked in the list on screen
const colonMac = (m) => m.replace(/(..)(?=.)/g, "$1:");
const randomMac = (m) => "26ae".includes(m[1]);      // a private address: it may change
const canComment = () => (me.features || []).length > 0;

function pickBox(mac, changed) {
  const box = el("input", { type: "checkbox", "aria-label": `Select ${colonMac(mac)}`, onchange: () => { if (box.checked) picked.add(mac); else picked.delete(mac); changed(); } });
  box.checked = picked.has(mac);
  return box;
}
function pickAll(rows, changed) {
  const box = el("input", { type: "checkbox", "aria-label": "Select all listed", onchange: () => { for (const r of rows) if (box.checked) picked.add(r.mac); else picked.delete(r.mac); changed(); } });
  box.checked = rows.length > 0 && rows.every((r) => picked.has(r.mac));
  return box;
}

async function saveComment(macs, text) {
  const r = await api("/api/device-comments", { method: "POST", body: JSON.stringify({ macs, text }) });
  if (r.skipped) window.alert(`${r.saved} saved · ${r.skipped} skipped (not yours to change)`);
  return r;
}

const commentHint = (i) => (i.comment_admin_at ? `changed by admin on ${new Date(i.comment_admin_at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}` : "");
function commentCell(i) {
  const hint = commentHint(i);
  const note = hint ? el("small", { class: "muted comment-hint" }, hint) : null;
  if (i.comment_locked || !canComment()) return el("td", { title: i.comment_by ? `Written by ${i.comment_by}` : "" }, el("span", { translate: "no" }, i.comment || ""), note);
  const input = el("input", { class: "comment", maxlength: "300", value: i.comment || "", "aria-label": `Comment for ${colonMac(i.mac)}`, title: i.comment_by ? `Written by ${i.comment_by}` : "",
    onchange: async () => {          // saved in place: the next field keeps the cursor
      try { const r = await saveComment([i.mac], input.value); if (r.skipped) await render(); else i.comment = input.value.trim(); }
      catch (e) { window.alert(e.message); }
    } });
  return el("td", {}, input, note);
}

// the same comment for everything ticked (only what is listed counts)
function bulkBar(rows, hidden = null, setHidden = null) {
  const chosen = rows.filter((r) => picked.has(r.mac));
  if (!chosen.length || !(canComment() || setHidden)) return null;
  const input = el("input", { class: "comment", maxlength: "300", placeholder: "Comment for all selected", "aria-label": "Comment for all selected" });
  const apply = async () => {
    if (chosen.length > 500) { window.alert("Select at most 500 at once."); return; }
    if (!input.value.trim() && !window.confirm(`Remove the comment of ${chosen.length} devices?`)) return;
    try { await saveComment(chosen.map((r) => r.mac), input.value); await render(); } catch (e) { window.alert(e.message); }
  };
  const macs = chosen.map((r) => r.mac);
  return el("div", { class: "filter-row bulk" }, el("b", {}, `${chosen.length} selected`), canComment() ? input : null,
    canComment() ? el("button", { type: "button", class: "btn light", onclick: apply }, "Set comment") : null,
    me.admin ? typeControls(chosen) : null,
    setHidden ? el("button", { type: "button", class: "btn light", onclick: () => setHidden(macs, true) }, "Hide") : null,
    setHidden && macs.some((m) => hidden.has(m)) ? el("button", { type: "button", class: "btn light", onclick: () => setHidden(macs, false) }, "Show") : null,
    me.admin ? radiusControls(chosen) : null);
}

// the type of everything ticked; an access point that says it is a switch is asked about
function typeControls(chosen) {
  const select = el("select", { class: "pick", "aria-label": "Device type" }, el("option", { value: "" }, "no type"), ...Object.keys(DEVICE_TYPES).map((t) => el("option", { value: t }, t)));
  const set = async (anyway) => {
    try { await api("/api/device-types", { method: "POST", body: JSON.stringify({ macs: chosen.map((r) => r.mac), type: select.value, anyway }) }); await render(); }
    catch (e) {
      if (!anyway && /over LLDP that they are a switch/.test(e.message)) { if (window.confirm(`${e.message}. Set the type anyway?`)) await set(true); }
      else window.alert(e.message);
    }
  };
  return el("span", { class: "radius" }, select, el("button", { type: "button", class: "btn light", onclick: () => {
    if (chosen.length > 500) { window.alert("Select at most 500 at once."); return; }
    if (window.confirm(`Set the type of ${chosen.length} device(s)?`)) set(false);
  } }, "Set type"));
}

// FreeRADIUS "users" file for MAC authentication
const RADIUS_FORMATS = [["aabbccddeeff", ""], ["AABBCCDDEEFF", ""], ["aa-bb-cc-dd-ee-ff", "-"], ["AA-BB-CC-DD-EE-FF", "-"], ["aa:bb:cc:dd:ee:ff", ":"], ["AA:BB:CC:DD:EE:FF", ":"]];
function radiusFile(rows, format, vlan) {
  const [sample, sep] = RADIUS_FORMATS.find(([f]) => f === format) || RADIUS_FORMATS[0];
  const written = (mac) => { const m = mac.match(/../g).join(sep); return sample[0] === "A" ? m.toUpperCase() : m; };
  const clean = (s) => String(s || "").replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, " ").slice(0, 300).replace(/[\\\s]+$/, "");      // no line continuation
  return rows.map((r) => {
    const name = written(r.mac), note = [r.comment, r.vendor, r.name].map(clean).filter(Boolean).join(" · ");
    return `${note ? `# ${note}\n` : ""}${name} Cleartext-Password := "${name}"\n`
      + (vlan ? `\tTunnel-Type = VLAN,\n\tTunnel-Medium-Type = IEEE-802,\n\tTunnel-Private-Group-Id = "${vlan}"\n` : "");
  }).join("\n");
}
function radiusControls(chosen) {      // the rows, or a function that gives them when the button is pressed
  const format = el("select", { class: "pick", "aria-label": "MAC address format", title: "As your switches send it" }, ...RADIUS_FORMATS.map(([f]) => el("option", { value: f }, f)));
  const vlan = el("input", { type: "number", min: "1", max: "4094", class: "tracer-vlan", placeholder: "VLAN", "aria-label": "VLAN to assign (optional)" });
  const random = el("input", { type: "checkbox" });
  return el("span", { class: "radius" }, format, vlan, el("label", { class: "check" }, random, " with private addresses"),
    el("button", { type: "button", class: "btn light", onclick: () => {
      const rows = (typeof chosen === "function" ? chosen() : chosen).filter((r) => random.checked || !randomMac(r.mac)), n = Number(vlan.value);
      if (vlan.value && !(Number.isInteger(n) && n >= 1 && n <= 4094)) { window.alert("VLAN: 1 to 4094"); return; }
      if (!rows.length) { window.alert("Only private addresses are selected."); return; }
      download(new Blob([radiusFile(rows, format.value, vlan.value ? n : 0)], { type: "text/plain" }), "freeradius-users.txt");
    } }, "Export to FreeRADIUS"));
}

// the device part of the Inventory page
const DEV_COLUMNS = [
  ["mac", "MAC address", 11, (i) => colonMac(i.mac)], ["vendor", "Vendor", 14, (i) => i.vendor || ""], ["name", "Device", 14, (i) => clientName(i)], ["type", "Type", 8, (i) => i.type || ""],
  ["ip", "IP address", 10, (i) => (i.ips || []).join(", ")], ["site", "Site", 10, (i) => i.site || ""], ["switch", "Switch", 11, (i) => i.switch_name || ""],
  ["port", "Port", 4, (i) => String(i.port ?? ""), (i) => i.port || 0], ["vlan", "VLAN", 4, (i) => String(i.vlan ?? ""), (i) => i.vlan ?? 99999],
  ["seen", "Last seen", 9, (i) => invSeen(i.seen), (i) => i.seen || 0], ["comment", "Comment", 18, (i) => [i.comment, commentHint(i)].filter(Boolean).join(" · ")],
];
const devView = { sort: "vendor", dir: 1, text: "", vendor: "", size: 50, page: 1 };
const DEV_SIZES = [10, 25, 50, 100];
function deviceInventory(devices, hiddenMacs = []) {
  picked.clear();
  const body = el("div"), hidden = new Set(hiddenMacs);
  let showHidden = false;
  const setHidden = async (macs, hide) => {
    try {
      await keepHidden("device", macs, hide);
      for (const m of macs) { if (hide) hidden.add(m); else hidden.delete(m); picked.delete(m); }
      draw();
    } catch (e) { window.alert(e.message); }
  };
  const shown = () => {
    const words = devView.text.toLowerCase().split(/\s+/).filter(Boolean), col = DEV_COLUMNS.find(([k]) => k === devView.sort), value = col[4] || col[3];
    const vendor = devView.vendor.toLowerCase();
    return devices.filter((i) => showHidden || !hidden.has(i.mac)).filter((i) => (i.vendor || "").toLowerCase().includes(vendor)).filter((i) => { const text = DEV_COLUMNS.map((c) => c[3](i)).join(" ").toLowerCase(); return words.every((w) => text.includes(w)); })
      .sort((a, b) => { const x = value(a), y = value(b); return (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true }) : x - y) * devView.dir || a.mac.localeCompare(b.mac); });
  };
  const draw = () => {
    const rows = shown(), pages = Math.max(1, Math.ceil(rows.length / devView.size));
    devView.page = Math.min(devView.page, pages);
    const listed = rows.slice((devView.page - 1) * devView.size, devView.page * devView.size);
    const turn = (step, text) => el("button", { type: "button", class: "btn light", ...(devView.page + step < 1 || devView.page + step > pages ? { disabled: "" } : {}),
      onclick: () => { devView.page += step; draw(); } }, text);
    const size = el("select", { class: "pick", "aria-label": "Devices per page", onchange: () => { devView.size = Number(size.value); devView.page = 1; draw(); } },
      ...DEV_SIZES.map((n) => el("option", { value: String(n) }, String(n))));
    size.value = String(devView.size);
    const pager = el("div", { class: "filter-row" }, turn(-1, "← Previous"), el("span", {}, `${devView.page} / ${pages}`), turn(1, "Next →"),
      el("span", { class: "muted" }, "Devices per page"), size);
    const head = ([k, title]) => el("th", { class: "sortable", tabindex: "0", role: "button", title: "Sort by this column",
      onclick: () => { if (devView.sort === k) devView.dir = -devView.dir; else { devView.sort = k; devView.dir = 1; } devView.page = 1; draw(); } },
      title, devView.sort === k ? (devView.dir > 0 ? " ↑" : " ↓") : "");
    body.replaceChildren(el("p", { class: "trace-summary" }, `${rows.length} device${rows.length === 1 ? "" : "s"}`,
      ...(devices.some((i) => hidden.has(i.mac)) ? [el("span", { class: "muted" }, ` · ${devices.filter((i) => hidden.has(i.mac)).length} hidden `),
        el("button", { type: "button", class: "btn light", onclick: () => { showHidden = !showHidden; draw(); } }, showHidden ? "Leave out hidden" : "List hidden too"),
        el("button", { type: "button", class: "btn light", onclick: () => setHidden([...hidden], false) }, "Show all")] : [])), bulkBar(rows, hidden, setHidden) || "",
    listed.length ? el("div", { class: "card scroll" }, el("table", { class: "ports" },
      el("thead", {}, el("tr", {}, el("th", {}, pickAll(listed, draw)), ...DEV_COLUMNS.map(head))),
      el("tbody", {}, ...listed.map((i) => el("tr", { class: hidden.has(i.mac) ? "down" : "" }, el("td", {}, pickBox(i.mac, draw)),
        ...DEV_COLUMNS.map(([k, , , get]) => (k === "comment" ? commentCell(i) : k === "type" ? el("td", {}, typeMark(i.type))
          : el("td", { class: k === "mac" ? "mono" : "", title: k === "mac" && randomMac(i.mac) ? "Private address: it may change" : "" },
            get(i), k === "mac" && randomMac(i.mac) ? el("small", { class: "muted" }, " private") : null)))))))) : el("p", { class: "muted" }, "No device to list."), rows.length > DEV_SIZES[0] ? pager : "");
  };
  const spec = () => ({ title: "Device inventory", file: "devices", rows: shown(), filters: [devView.vendor ? `vendor "${devView.vendor}"` : "", devView.text ? `text "${devView.text}"` : ""].filter(Boolean).join(", "),
    subtitle: `${shown().length} devices`, columns: DEV_COLUMNS.map(([, title, width, get]) => ({ head: title, width, get })) });
  const search = el("input", { class: "search", type: "search", placeholder: "Filter the devices", value: devView.text, "aria-label": "Filter the devices",
    oninput: (e) => { devView.text = e.target.value.trim(); devView.page = 1; draw(); } });
  const vendors = [...new Set(devices.map((i) => i.vendor).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const vendorBox = el("input", { class: "search", type: "search", list: "device-vendors", placeholder: "Vendor", value: devView.vendor, "aria-label": "Vendor",
    oninput: (e) => { devView.vendor = e.target.value.trim(); devView.page = 1; draw(); } });
  draw();
  // FreeRADIUS: the ticked devices, or all that are listed when none is ticked
  const radius = me.admin ? radiusControls(() => { const rows = shown(), ticked = rows.filter((r) => picked.has(r.mac)); return ticked.length ? ticked : rows; }) : null;
  return el("div", {}, el("div", { class: "toolbar" }, el("h1", {}, "Devices"), el("a", { class: "nlink", href: "#/" }, "← Sites"), el("span", { class: "spacer" }),
    el("button", { type: "button", class: "btn light", onclick: async () => { try { await downloadList(spec(), await handoutChoice()); } catch (e) { window.alert(e.message); } } }, "Handout (PDF)"),
    el("button", { type: "button", class: "btn light", onclick: () => { try { downloadCSV(spec()); } catch (e) { window.alert(e.message); } } }, "Export CSV")),
    radius ? el("div", { class: "filter-row" }, el("b", {}, "FreeRADIUS"), radius, el("span", { class: "muted" }, " ticked devices, or all listed")) : "",
    el("div", { class: "filter-row find-row" }, vendorBox, el("datalist", { id: "device-vendors" }, ...vendors.map((v) => el("option", { value: v }))), search), body);      // right above the count and the list it filters
}
