// Inventory > Racks: the racks (a list, and a front view of each), and the dialog that puts a switch into one.
// Racks are defined by administrators; everybody with the Inventory feature sees the racks of the sites they may see.

const rackSort = { key: "Name", dir: 1 };
let rackFilter = "";

const usedUnits = (rack) => rack.devices.reduce((n, d) => n + (d.position ? d.units : 0), 0);
const rackWhere = (rack) => [rack.site_name, rack.location].filter(Boolean).join(" · ");

// a small dialog with a form; the buttons are the form's
function rackDialog(title, fields, ok, onSubmit) {
  const msg = el("p", { class: "muted", role: "status" });
  const dialog = el("dialog", { class: "dialog" });
  const form = el("form", {}, el("h2", {}, title), ...fields, msg,
    el("div", { class: "admin-form" }, el("button", { class: "btn primary", type: "submit" }, ok),
      el("button", { class: "btn light", type: "button", onclick: () => dialog.close() }, "Cancel")));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await onSubmit(); dialog.close(); await render(); } catch (e) { if (!(e instanceof LoginRequired)) msg.textContent = e.message; }
  });
  dialog.append(form);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

function openRackForm(rack, sites) {
  const name = el("input", { type: "text", maxlength: "64", value: rack?.name || "", required: "" });
  const site = el("select", {}, el("option", { value: "" }, "No site"), ...sites.map((s) => el("option", { value: s.id }, s.name)));
  site.value = rack?.site_id || "";
  const location = el("input", { type: "text", maxlength: "120", value: rack?.location || "" });
  const height = el("input", { type: "number", min: "1", max: "60", value: String(rack?.height || 42) });
  const note = el("input", { type: "text", maxlength: "300", value: rack?.note || "" });
  rackDialog(rack ? `Rack ${rack.name}` : "Add rack", [el("label", {}, "Name", name), el("label", {}, "Site", site),
    el("label", {}, "Location (room, row, floor …)", location), el("label", {}, "Height in units (U)", height), el("label", {}, "Note", note)],
  rack ? "Save" : "Add rack", async () => {
    const body = JSON.stringify({ name: name.value, site_id: site.value, location: location.value, height: Number(height.value), note: note.value });
    const done = await api(rack ? `/api/racks/${encodeURIComponent(rack.id)}` : "/api/racks", { method: rack ? "PUT" : "POST", body });
    if (!rack && done.id) location.hash = `#/racks/${done.id}`;
  });
}

// put a switch into a rack: which one, where, and how many units it takes
async function openPlace(sw) {
  let data;
  try { data = await api("/api/racks"); } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); return; }
  const now = data.racks.map((r) => [r, r.devices.find((d) => d.id === sw.id)]).find(([, d]) => d);
  const rack = el("select", {}, el("option", { value: "" }, "No rack"), ...data.racks.map((r) => el("option", { value: r.id }, `${r.name} (${r.height} U)`)));
  rack.value = now ? now[0].id : "";
  const position = el("input", { type: "number", min: "1", max: "60", value: now?.[1].position ? String(now[1].position) : "" });
  const units = el("input", { type: "number", min: "1", max: "60", value: String(now?.[1].units || 1) });
  const hint = el("p", { class: "muted" }, data.racks.length ? "The place is the lowest unit the switch uses; units count upwards from 1 at the bottom."
    : data.may_edit ? "There is no rack yet: add one under Inventory, Racks." : "There is no rack yet: an administrator adds them under Inventory, Racks.");
  rackDialog(`Rack of ${sw.name}`, [el("label", {}, "Rack", rack), el("label", {}, "Place (lowest unit, may stay empty)", position),
    el("label", {}, "Units it takes", units), hint], "Save", async () => {
    const body = rack.value ? { rack_id: rack.value, position: position.value ? Number(position.value) : null, units: Number(units.value) || 1 } : { rack: "" };
    await api(`/api/switches/${encodeURIComponent(sw.id)}/rack`, { method: "POST", body: JSON.stringify(body) });
  });
}

function rackList(data) {
  const columns = [["Name", (r) => r.name], ["Site", (r) => r.site_name], ["Location", (r) => r.location], ["Height (U)", (r) => r.height],
    ["Devices", (r) => r.devices.length], ["Units used", usedUnits], ["Note", (r) => r.note]];
  const body = el("tbody"), count = el("span", { class: "muted" });
  const draw = () => {
    const words = rackFilter.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = data.racks.filter((r) => words.every((w) => [r.name, r.site_name, r.location, r.note, ...r.devices.map((d) => `${d.name} ${d.host}`)].join(" ").toLowerCase().includes(w)));
    const get = columns.find(([h]) => h === rackSort.key)[1];
    shown.sort((a, b) => (typeof get(a) === "number" ? get(a) - get(b) : String(get(a)).localeCompare(String(get(b)), undefined, { numeric: true })) * rackSort.dir);
    count.textContent = `${shown.length} of ${data.racks.length}`;
    body.replaceChildren(...shown.map((r) => el("tr", {}, el("td", {}, el("a", { class: "nlink", href: `#/racks/${encodeURIComponent(r.id)}`, translate: "no" }, r.name)),
      el("td", { translate: "no" }, r.site_name), el("td", { translate: "no" }, r.location), el("td", { class: "num" }, String(r.height)),
      el("td", { class: "num" }, String(r.devices.length)), el("td", { class: "num" }, String(usedUnits(r))), el("td", { class: "muted", translate: "no" }, r.note), el("td", {}, ...rackMenu(r, data)))));
  };
  const head = el("tr", {}, ...columns.map(([h]) => el("th", { class: "sortable", role: "button", tabindex: "0", onclick: () => {
    rackSort.dir = rackSort.key === h ? -rackSort.dir : 1; rackSort.key = h; draw();
  } }, h)), el("th", {}));
  const search = el("input", { class: "search", type: "search", placeholder: "Rack, site, device", value: rackFilter, "aria-label": "Filter the racks",
    oninput: (e) => { rackFilter = e.target.value; draw(); } });
  const csv = el("button", { class: "btn light", type: "button", onclick: () => {
    try { downloadCSV({ title: "Racks", file: "racks", rows: data.racks, columns: columns.map(([head, get]) => ({ head, get })) }); } catch (e) { window.alert(e.message); }
  } }, "Export CSV");
  draw();
  return el("div", {}, el("div", { class: "toolbar" }, el("h1", {}, "Racks"), count, el("span", { class: "spacer" }), search, csv,
    data.may_edit ? el("button", { class: "btn primary", type: "button", onclick: () => openRackForm(null, data.sites) }, "Add rack") : null),
  el("div", { class: "card discovered" }, data.racks.length ? el("table", { class: "ports" }, el("thead", {}, head), body)
    : el("p", { class: "muted pad" }, data.may_edit ? "No rack yet. Add one, then put switches into it from their menu (Rack …)." : "No rack is defined for your sites.")));
}

// F26: what can be done with one rack, as a menu in the list and on its page
function rackMenu(rack, data) {
  const menu = el("div", { class: "menu", popover: "auto" });
  const item = (label, action) => el("button", { type: "button", onclick: () => { menu.hidePopover(); action(); } }, label);
  if (data.may_edit) {
    menu.append(item("Edit rack", () => openRackForm(rack, data.sites)), item("Add device", () => openRackAdd(rack)));
    if (rack.devices.length) menu.append(item("Place device", () => openRackPlace(rack)), item("Remove device", () => openRackRemove(rack)));
  }
  menu.append(item("Export CSV", () => rackCSV(rack)));
  if (data.may_edit) menu.append(el("hr"), item("Delete rack", async () => {
    if (!window.confirm(`Delete the rack ${rack.name}? Its devices stay, they are in no rack afterwards.`)) return;
    try {
      await api(`/api/racks/${encodeURIComponent(rack.id)}`, { method: "DELETE" });
      if (location.hash === "#/racks") await render(); else location.hash = "#/racks";
    } catch (e) { window.alert(e.message); }
  }));
  return burger(menu, rack.name);
}

function rackCSV(rack) {
  const columns = [["Unit", (d) => d.position || ""], ["Units", (d) => d.units], ["Name", (d) => d.name], ["Address", (d) => d.host], ["Site", (d) => d.site]];
  try { downloadCSV({ title: `Rack ${rack.name}`, file: "rack", rows: rack.devices, columns: columns.map(([head, get]) => ({ head, get })) }); } catch (e) { window.alert(e.message); }
}

const placeRack = (id, body) => api(`/api/switches/${encodeURIComponent(id)}/rack`, { method: "POST", body: JSON.stringify(body) });

async function openRackAdd(rack) {
  let sites, racks;
  try { [sites, racks] = await Promise.all([api("/api/sites"), api("/api/racks")]); } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); return; }
  const inRack = new Map(racks.racks.flatMap((r) => r.devices.map((d) => [d.id, r])));
  const seen = new Set();                                   // a switch shown at two sites is listed once
  const device = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"), ...sites.sites.map((s) => {
    const free = [...s.switches, ...(s.routers || [])].filter((w) => !w.guest && inRack.get(w.id)?.id !== rack.id && !seen.has(w.id) && seen.add(w.id));
    return free.length ? el("optgroup", { label: s.name, translate: "no" }, ...free.map((w) =>
      el("option", { value: w.id }, inRack.has(w.id) ? `${w.name} (now in ${inRack.get(w.id).name})` : w.name))) : null;
  }).filter(Boolean));
  const position = el("input", { type: "number", min: "1", max: String(rack.height), value: "" });
  const units = el("input", { type: "number", min: "1", max: String(rack.height), value: "1" });
  rackDialog(`Add device to ${rack.name}`, [el("label", {}, "Device", device), el("label", {}, "Place (lowest unit, may stay empty)", position),
    el("label", {}, "Units it takes", units)], "Save",
  () => placeRack(device.value, { rack_id: rack.id, position: position.value ? Number(position.value) : null, units: Number(units.value) || 1 }));
}

// where a device of this rack sits: for one without a place, or to move one
function openRackPlace(rack) {
  const device = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"), ...rack.devices.map((d) => el("option", { value: d.id, translate: "no" }, d.name)));
  const position = el("input", { type: "number", min: "1", max: String(rack.height), value: "" });
  const units = el("input", { type: "number", min: "1", max: String(rack.height), value: "1" });
  const fill = () => { const d = rack.devices.find((x) => x.id === device.value); position.value = d?.position || ""; units.value = d?.units || 1; };
  device.addEventListener("change", fill);
  const loose = rack.devices.find((d) => !d.position);
  if (loose) { device.value = loose.id; fill(); }
  rackDialog(`Place device in ${rack.name}`, [el("label", {}, "Device", device), el("label", {}, "Place (lowest unit, may stay empty)", position),
    el("label", {}, "Units it takes", units)], "Save",
  () => placeRack(device.value, { rack_id: rack.id, position: position.value ? Number(position.value) : null, units: Number(units.value) || 1 }));
}

function openRackRemove(rack) {
  const device = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"), ...rack.devices.map((d) => el("option", { value: d.id, translate: "no" }, d.name)));
  rackDialog(`Remove device from ${rack.name}`, [el("label", {}, "Device", device)], "Remove device", () => placeRack(device.value, { rack: "" }));
}

// the front of one rack: unit 1 at the bottom, every device where it sits.
// Places are set from the script: the content security policy drops style attributes.
function rackFront(rack) {
  const grid = el("div", { class: "rack-front" });
  grid.style.gridTemplateRows = `repeat(${rack.height}, 26px)`;
  const at = (node, row, units = 1) => { node.style.gridRowStart = String(row); node.style.gridRowEnd = String(row + units); return node; };
  for (let u = rack.height; u >= 1; u--) {
    const row = rack.height - u + 1;
    grid.append(at(el("div", { class: "rack-u" }, String(u)), row), at(el("div", { class: "rack-slot" }), row));
  }
  for (const d of rack.devices.filter((x) => x.position)) {
    const row = rack.height - (d.position + d.units - 1) + 1;
    grid.append(at(el("a", { class: "rack-dev", href: `#/switch/${encodeURIComponent(d.id)}`, title: `${d.name} · ${d.host} · unit ${d.position}${d.units > 1 ? ` to ${d.position + d.units - 1}` : ""}`,
      translate: "no" }, el("b", {}, d.name), el("span", { class: "muted" }, d.host)), row, d.units));
  }
  return grid;
}

function rackPage(data, id) {
  const rack = data.racks.find((r) => r.id === id);
  if (!rack) return el("div", {}, el("div", { class: "toolbar" }, el("h1", {}, "Rack"), el("a", { class: "nlink", href: "#/racks" }, "← Racks")), el("p", { class: "muted" }, "No such rack."));
  const loose = rack.devices.filter((d) => !d.position);
  return el("div", {}, el("div", { class: "toolbar" }, el("h1", { translate: "no" }, rack.name), el("a", { class: "nlink", href: "#/racks" }, "← Racks"),
    el("span", { class: "muted", translate: "no" }, rackWhere(rack)), el("span", { class: "spacer" }),
    ...rackMenu(rack, data)),
  el("div", { class: "card" }, el("div", { class: "card-head" }, el("h2", {}, "Front"),
    el("span", { class: "muted" }, `${rack.height} U · ${usedUnits(rack)} used · ${rack.devices.length} device${rack.devices.length === 1 ? "" : "s"}${rack.note ? ` · ${rack.note}` : ""}`)),
  el("div", { class: "rack-wrap" }, rackFront(rack)),
  loose.length ? el("p", { class: "pad" }, "In this rack, without a place: ", ...loose.flatMap((d, i) => [i ? ", " : "",
    el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(d.id)}`, translate: "no" }, d.name)])) : null));
}

function renderRacks(data, id = "") {
  $("#crumb").replaceChildren(); $("#fresh").replaceChildren();
  $("#sites").replaceChildren(id ? rackPage(data, id) : rackList(data));
}
