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

const RACK_KINDS = ["server", "firewall", "router", "patch panel copper", "patch panel fibre", "UPS", "PDU", "shelf", "other"];
const numberIn = (value = "") => el("input", { type: "number", min: "1", max: "60", value: String(value ?? "") });
const unitsOf = (d) => (d.position ? `unit ${d.position}${d.units > 1 ? ` to ${d.position + d.units - 1}` : ""}` : "no place");
const itemOf = (d) => (d.other ? { device_id: d.id } : { switch_id: d.id });

// the highest free place for so many units, or "" when there is none
function freeSpot(height, taken, units) {
  for (let low = height - units + 1; low >= 1; low--) {
    if (taken.every((t) => low + units - 1 < t.position || low > t.position + t.units - 1)) return low;
  }
  return "";
}

// the lines that stick out or overlap; fixed: what stays where it is. The server checks the same again.
function badLines(height, fixed, lines) {
  const bad = new Set();
  lines.forEach((a, i) => {
    if (!a.position) return;
    const hits = (b) => b.position && a.position <= b.position + b.units - 1 && b.position <= a.position + a.units - 1;
    if (a.position + a.units - 1 > height || fixed.some(hits) || lines.some((b, j) => i !== j && hits(b))) bad.add(i);
  });
  return bad;
}
function markLines(height, fixed, lines, rows) {
  const bad = badLines(height, fixed, lines);
  rows.forEach((row, i) => row.classList.toggle("bad", bad.has(i)));
  if (bad.size) throw new Error("The marked lines overlap or do not fit.");
}

function openRackForm(rack, sites) {
  const name = el("input", { type: "text", maxlength: "64", value: rack?.name || "", required: "" });
  const site = el("select", {}, el("option", { value: "" }, "No site"), ...sites.map((s) => el("option", { value: s.id }, s.name)));
  site.value = rack?.site_id || "";
  const location = el("input", { type: "text", maxlength: "120", value: rack?.location || "" });
  const height = el("input", { type: "number", min: "1", max: "60", value: String(rack?.height || 42) });
  const note = el("input", { type: "text", maxlength: "300", value: rack?.note || "" });
  // a lower rack: what would stick out, each with a new place to type, filled with a free one
  const moves = el("div", {});
  let out = [], fixed = [], places = [], rows = [];
  height.addEventListener("input", () => {
    const h = Number(height.value), placed = (rack?.devices || []).filter((d) => d.position);
    out = h >= 1 ? placed.filter((d) => d.position + d.units - 1 > h) : [];
    fixed = placed.filter((d) => !out.includes(d));
    const taken = [...fixed];
    places = out.map((d) => {
      const spot = freeSpot(h, taken, d.units);
      if (spot) taken.push({ position: spot, units: d.units });
      return numberIn(spot);
    });
    rows = out.map((d, i) => el("div", { class: "rack-line" }, el("span", {}, el("b", { translate: "no" }, d.name), " ", el("small", { class: "muted" }, unitsOf(d))),
      el("label", {}, "Unit", places[i])));
    moves.replaceChildren(...(out.length ? [el("p", { class: "alert" }, out.length === 1 ? "1 device no longer fits. Give it a new unit, or leave it empty (in the rack, without a place)."
      : `${out.length} devices no longer fit. Give each a new unit, or leave it empty (in the rack, without a place).`), ...rows] : []));
  });
  rackDialog(rack ? `Rack ${rack.name}` : "Add rack", [el("label", {}, "Name", name), el("label", {}, "Site", site),
    el("label", {}, "Location (room, row, floor …)", location), el("label", {}, "Height in units (U)", height), moves, el("label", {}, "Note", note)],
  rack ? "Save" : "Add rack", async () => {
    const lines = out.map((d, i) => ({ position: Number(places[i].value) || null, units: d.units }));
    markLines(Number(height.value), fixed, lines, rows);
    const items = out.map((d, i) => ({ ...itemOf(d), ...lines[i] }));
    const body = JSON.stringify({ name: name.value, site_id: site.value, location: location.value, height: Number(height.value), note: note.value,
      ...(items.length ? { items } : {}) });
    const done = await api(rack ? `/api/racks/${encodeURIComponent(rack.id)}` : "/api/racks", { method: rack ? "PUT" : "POST", body });
    if (!rack && done.id) location.hash = `#/racks/${done.id}`;
  });
}

// put a switch into a rack: which one, where, and how many units it takes
async function openPlace(sw) {
  let data;
  try { data = await api("/api/racks"); } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); return; }
  const now = data.racks.map((r) => [r, r.devices.find((d) => !d.other && d.id === sw.id)]).find(([, d]) => d);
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
    const shown = data.racks.filter((r) => words.every((w) => [r.name, r.site_name, r.location, r.note, ...r.devices.map((d) => `${d.name} ${d.host} ${d.kind || ""} ${d.note || ""}`)].join(" ").toLowerCase().includes(w)));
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
    menu.append(item("Edit rack", () => openRackForm(rack, data.sites)), item("Add device", () => openRackAdd(rack)),
      item("Add other device", () => openRackOther(rack)), item("Batch add", () => openRackBatch(rack)));
    if (rack.devices.some((d) => d.other)) menu.append(item("Edit other device", () => openRackOther(rack, rack.devices.find((d) => d.other))));
    if (rack.devices.length) menu.append(item("Copy device", () => openRackCopy(rack)), item("Place device", () => openRackPlace(rack)), item("Remove device", () => openRackRemove(rack)));
  }
  menu.append(item("Export CSV", () => rackCSV(rack)));
  if (data.may_edit) menu.append(el("hr"), item("Delete rack", async () => {
    if (!window.confirm(`Delete the rack ${rack.name}? Its switches stay, in no rack; its other devices are deleted.`)) return;
    try {
      await api(`/api/racks/${encodeURIComponent(rack.id)}`, { method: "DELETE" });
      if (location.hash === "#/racks") await render(); else location.hash = "#/racks";
    } catch (e) { window.alert(e.message); }
  }));
  return burger(menu, rack.name);
}

function rackCSV(rack) {
  const columns = [["Unit", (d) => d.position || ""], ["Units", (d) => d.units], ["Name", (d) => d.name], ["Kind", (d) => (d.other ? d.kind : "switch")],
    ["Address", (d) => d.host], ["Site", (d) => d.site], ["Note", (d) => d.note || ""]];
  try { downloadCSV({ title: `Rack ${rack.name}`, file: "rack", rows: rack.devices, columns: columns.map(([head, get]) => ({ head, get })) }); } catch (e) { window.alert(e.message); }
}

const placeRack = (id, body) => api(`/api/switches/${encodeURIComponent(id)}/rack`, { method: "POST", body: JSON.stringify(body) });
const layoutRack = (rack, items) => api(`/api/racks/${encodeURIComponent(rack.id)}/layout`, { method: "POST", body: JSON.stringify({ items }) });

// A browser's list only offers what matches the text in the field, so a chosen kind would hide all others: a kind from
// the list is taken out of the field while it has the focus, and comes back unless another one is chosen or typed
function kindInput(value = "") {
  const input = el("input", { type: "text", maxlength: "40", value, list: "rack-kinds" });
  let before = "", hint = "";
  const open = () => {
    if (!RACK_KINDS.includes(input.value)) return;
    before = input.value;
    hint = input.placeholder;
    input.placeholder = before;
    input.value = "";
  };
  const close = () => {
    if (!before) return;
    if (!input.value) input.value = before;
    input.placeholder = hint;
    before = "";
  };
  input.addEventListener("focus", open);
  input.addEventListener("click", open);
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") close();                                     // Enter saves before the field is left
    else if ((e.key === "Backspace" || e.key === "Delete") && !input.value) { before = ""; input.placeholder = hint; }  // no kind
  });
  return [input, el("datalist", { id: "rack-kinds" }, ...RACK_KINDS.map((k) => el("option", { value: k })))];
}

// the switches that could go into this rack, by site; a switch shown at two sites is listed once
async function rackCandidates(rack) {
  const [sites, racks] = await Promise.all([api("/api/sites"), api("/api/racks")]);
  const inRack = new Map(racks.racks.flatMap((r) => r.devices.filter((d) => !d.other).map((d) => [d.id, r])));
  const seen = new Set();
  return sites.sites.map((s) => ({ name: s.name, free: [...s.switches, ...(s.routers || [])]
    .filter((w) => !w.guest && inRack.get(w.id)?.id !== rack.id && !seen.has(w.id) && seen.add(w.id))
    .map((w) => ({ id: w.id, name: w.name, label: inRack.has(w.id) ? `${w.name} (now in ${inRack.get(w.id).name})` : w.name })) }))
    .filter((s) => s.free.length);
}

async function openRackAdd(rack) {
  let sites;
  try { sites = await rackCandidates(rack); } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); return; }
  const device = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"),
    ...sites.map((s) => el("optgroup", { label: s.name, translate: "no" }, ...s.free.map((w) => el("option", { value: w.id }, w.label)))));
  const position = numberIn(), units = numberIn(1);
  rackDialog(`Add device to ${rack.name}`, [el("label", {}, "Device", device), el("label", {}, "Place (lowest unit, may stay empty)", position),
    el("label", {}, "Units it takes", units)], "Save",
  () => placeRack(device.value, { rack_id: rack.id, position: position.value ? Number(position.value) : null, units: Number(units.value) || 1 }));
}

// a device that is not polled (server, patch panel …): new, or one of the rack to change
function openRackOther(rack, now) {
  const which = now ? el("select", {}, ...rack.devices.filter((d) => d.other).map((d) => el("option", { value: d.id, translate: "no" }, d.name))) : null;
  const name = el("input", { type: "text", maxlength: "64", required: "" });
  const [kind, kinds] = kindInput();
  const note = el("input", { type: "text", maxlength: "120" });
  const position = numberIn(), units = numberIn(1);
  const fill = () => {
    const d = rack.devices.find((x) => x.id === which.value);
    name.value = d.name; kind.value = d.kind; note.value = d.note; position.value = d.position || ""; units.value = d.units;
  };
  if (which) { which.value = now.id; which.addEventListener("change", fill); fill(); }
  rackDialog(now ? `Other device in ${rack.name}` : `Add other device to ${rack.name}`, [which ? el("label", {}, "Device", which) : null,
    el("label", {}, "Name", name), el("label", {}, "Kind", kind, kinds), el("label", {}, "Note", note),
    el("label", {}, "Place (lowest unit, may stay empty)", position), el("label", {}, "Units it takes", units)].filter(Boolean), "Save",
  () => layoutRack(rack, [{ ...(which ? { device_id: which.value } : {}), name: name.value, kind: kind.value, note: note.value,
    position: Number(position.value) || null, units: Number(units.value) || 1 }]));
}

// several at once: tick switches, add lines for other devices, give each its height and unit
async function openRackBatch(rack) {
  let sites;
  try { sites = await rackCandidates(rack); } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); return; }
  const lines = [];                                        // {node, units, position, item()}
  const chosen = el("div", {});
  const draw = () => chosen.replaceChildren(...lines.map((l) => l.node));
  const addLine = (first, item) => {
    const units = numberIn(1), position = numberIn();
    const line = { units, position, item, node: el("div", { class: "rack-line" }, ...first,
      el("label", {}, "Units", units), el("label", {}, "Unit", position)) };
    lines.push(line);
    draw();
    return line;
  };
  const drop = (line) => { lines.splice(lines.indexOf(line), 1); draw(); };
  const ticks = sites.map((s) => el("fieldset", {}, el("legend", { translate: "no" }, s.name), ...s.free.map((w) => {
    let line = null;
    const box = el("input", { type: "checkbox" });
    box.addEventListener("change", () => {
      if (box.checked) line = addLine([el("b", { translate: "no" }, w.name)], () => ({ switch_id: w.id }));
      else drop(line);
    });
    return el("label", { class: "rack-tick" }, box, el("span", { translate: "no" }, w.label));
  })));
  const more = el("button", { class: "btn light", type: "button", onclick: () => {
    const name = el("input", { type: "text", maxlength: "64", placeholder: "Name", "aria-label": "Name", required: "" });
    const [kind, kinds] = kindInput();
    kind.placeholder = "Kind"; kind.setAttribute("aria-label", "Kind");
    const remove = el("button", { class: "btn light", type: "button", "aria-label": "Remove this line" }, "✕");
    const line = addLine([name, kind, kinds, remove], () => ({ name: name.value, kind: kind.value }));
    remove.addEventListener("click", () => drop(line));
    name.focus();
  } }, "New other device");
  rackDialog(`Batch add to ${rack.name}`, [el("div", { class: "rack-picks" }, ...ticks), el("div", {}, more), chosen], "Save", async () => {
    if (!lines.length) throw new Error("Choose at least one device.");
    const places = lines.map((l) => ({ position: Number(l.position.value) || null, units: Number(l.units.value) || 1 }));
    markLines(rack.height, rack.devices.filter((d) => d.position), places, lines.map((l) => l.node));
    await layoutRack(rack, lines.map((l, i) => ({ ...l.item(), ...places[i] })));
  });
}

// where a device of this rack sits: for one without a place, or to move one
function openRackPlace(rack) {
  const device = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"), ...rack.devices.map((d) => el("option", { value: d.id, translate: "no" }, d.name)));
  const position = numberIn(), units = numberIn(1);
  const fill = () => { const d = rack.devices.find((x) => x.id === device.value); position.value = d?.position || ""; units.value = d?.units || 1; };
  device.addEventListener("change", fill);
  const loose = rack.devices.find((d) => !d.position);
  if (loose) { device.value = loose.id; fill(); }
  rackDialog(`Place device in ${rack.name}`, [el("label", {}, "Device", device), el("label", {}, "Place (lowest unit, may stay empty)", position),
    el("label", {}, "Units it takes", units)], "Save",
  () => layoutRack(rack, [{ ...itemOf(rack.devices.find((d) => d.id === device.value)), position: Number(position.value) || null, units: Number(units.value) || 1 }]));
}

// What copying writes. to: "new" (name, position), "switch" (id, position) or "device" (target of this rack).
// A polled switch has a height only; kind and note go from one other device to another. A switch is in one place.
function copyItem(source, to, { name, id, position, target }) {
  if (to === "switch") return { switch_id: id, position, units: source.units };
  if (to === "new") return { name, kind: source.other ? source.kind : "", note: source.other ? source.note : "", position, units: source.units };
  const item = { ...itemOf(target), position: target.position || null, units: source.units };
  if (!target.other) return item;
  return { ...item, name: target.name, kind: source.other ? source.kind : target.kind, note: source.other ? source.note : target.note };
}

async function openRackCopy(rack) {
  let sites;
  try { sites = await rackCandidates(rack); } catch (e) { if (!(e instanceof LoginRequired)) window.alert(e.message); return; }
  const inRack = () => rack.devices.map((d) => el("option", { value: d.id, translate: "no" }, d.name));
  const source = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"), ...inRack());
  const to = el("select", {}, el("option", { value: "new" }, "A new device"), el("option", { value: "switch" }, "A detected switch"),
    el("option", { value: "device" }, "A device of this rack"));
  const name = el("input", { type: "text", maxlength: "64" });
  const found = el("select", {}, el("option", { value: "" }, "Choose a device"),
    ...sites.map((s) => el("optgroup", { label: s.name, translate: "no" }, ...s.free.map((w) => el("option", { value: w.id }, w.label)))));
  const target = el("select", {}, el("option", { value: "" }, "Choose a device"), ...inRack());
  const position = numberIn();
  const rows = [[el("label", {}, "Name", name), name, ["new"]], [el("label", {}, "Switch", found), found, ["switch"]],
    [el("label", {}, "Device to overwrite", target), target, ["device"]],
    [el("label", {}, "Place (lowest unit, may stay empty)", position), position, ["new", "switch"]]];
  const show = () => rows.forEach(([row, field, when]) => {
    row.hidden = !when.includes(to.value);
    if (field !== position) field.required = !row.hidden;
  });
  to.addEventListener("change", show);
  show();
  rackDialog(`Copy device in ${rack.name}`, [el("label", {}, "Copy from", source), el("label", {}, "Copy to", to), ...rows.map(([row]) => row),
    el("p", { class: "muted" }, "Copied are the units, and between other devices also kind and note.")], "Save", async () => {
    const from = rack.devices.find((d) => d.id === source.value);
    const onto = rack.devices.find((d) => d.id === target.value);
    if (to.value === "device" && onto.id === from.id) throw new Error("Choose another device.");
    await layoutRack(rack, [copyItem(from, to.value, { name: name.value, id: found.value, position: Number(position.value) || null, target: onto })]);
  });
}

function openRackRemove(rack) {
  const device = el("select", { required: "" }, el("option", { value: "" }, "Choose a device"), ...rack.devices.map((d) => el("option", { value: d.id, translate: "no" }, d.name)));
  rackDialog(`Remove device from ${rack.name}`, [el("label", {}, "Device", device)], "Remove device",
    () => layoutRack(rack, [{ ...itemOf(rack.devices.find((d) => d.id === device.value)), remove: true }]));
}

// the front of one rack: unit 1 at the bottom, every device where it sits.
// Places are set from the script: the content security policy drops style attributes.
function rackFront(rack, mayEdit) {
  const grid = el("div", { class: "rack-front" });
  grid.style.gridTemplateRows = `repeat(${rack.height}, 26px)`;
  const at = (node, row, units = 1) => { node.style.gridRowStart = String(row); node.style.gridRowEnd = String(row + units); return node; };
  for (let u = rack.height; u >= 1; u--) {
    const row = rack.height - u + 1;
    grid.append(at(el("div", { class: "rack-u" }, String(u)), row), at(el("div", { class: "rack-slot" }), row));
  }
  for (const d of rack.devices.filter((x) => x.position)) {
    const row = rack.height - (d.position + d.units - 1) + 1;
    const title = `${d.name} · ${d.other ? d.kind || "other" : d.host} · ${unitsOf(d)}${d.note ? ` · ${d.note}` : ""}`;
    const inside = [el("b", {}, d.name), el("span", { class: "muted" }, d.other ? d.kind : d.host)];
    const node = !d.other ? el("a", { class: "rack-dev", href: `#/switch/${encodeURIComponent(d.id)}`, title, translate: "no" }, ...inside)
      : mayEdit ? el("button", { class: "rack-dev other", type: "button", title, translate: "no", onclick: () => openRackOther(rack, d) }, ...inside)
      : el("div", { class: "rack-dev other", title, translate: "no" }, ...inside);
    grid.append(at(node, row, d.units));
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
  el("div", { class: "rack-wrap" }, rackFront(rack, data.may_edit)),
  loose.length ? el("p", { class: "pad" }, "In this rack, without a place: ", ...loose.flatMap((d, i) => [i ? ", " : "",
    d.other ? el("span", { translate: "no" }, d.name) : el("a", { class: "nlink", href: `#/switch/${encodeURIComponent(d.id)}`, translate: "no" }, d.name)])) : null));
}

function renderRacks(data, id = "") {
  $("#crumb").replaceChildren(); $("#fresh").replaceChildren();
  $("#sites").replaceChildren(id ? rackPage(data, id) : rackList(data));
}
