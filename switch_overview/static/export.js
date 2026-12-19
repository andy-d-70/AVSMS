// Pictures made in the browser: the handout of a switch and a cut-out of the map.
// Nothing is sent anywhere. Colours are SVG attributes: the page's policy allows no inline styles.
"use strict";

const FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
const MAX_PIXELS = 8000;          // longest side of a picture; browsers refuse larger canvases

const fileName = (text) => text.replace(/[^\p{L}\p{N}._-]+/gu, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "switch";
const two = (n) => String(n).padStart(2, "0");
const stampName = (d) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}-${two(d.getHours())}-${two(d.getMinutes())}`;     // 2026-12-09-14-35, for file names
const stampText = (d) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`;      // 2026-12-09 14:35, to read
const today = () => new Date().toLocaleDateString("sv-SE");        // 2026-01-31

function toCanvas(node, width, height, wanted = 2) {
  const scale = Math.min(wanted, MAX_PIXELS / width, MAX_PIXELS / height);
  node.setAttribute("width", Math.round(width * scale));
  node.setAttribute("height", Math.round(height * scale));
  // text of devices may hold characters an XML picture must not contain
  const source = new XMLSerializer().serializeToString(node).replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]|\p{Surrogate}/gu, "");
  return new Promise((resolve, reject) => {
    const picture = new Image();
    picture.onload = () => {
      const canvas = el("canvas", { width: String(Math.round(width * scale)), height: String(Math.round(height * scale)) });
      canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
      resolve(canvas);
    };
    picture.onerror = () => reject(new Error("The browser could not make the picture."));
    picture.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(source)}`;
  });
}

const toPng = async (node, width, height) => {
  const canvas = await toCanvas(node, width, height);
  return new Promise((resolve, reject) => canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("The browser could not make the picture."))), "image/png"));
};

// --- PDF: one page, the sheet as a lossless image. No library: a PDF is a few objects. ---------
const PAPER = { a4: [842, 595], a3: [1191, 842], letter: [792, 612], legal: [1008, 612] };      // landscape, points
// pages: [{ node, width, height }]; each becomes one page with the sheet as an image. They are made one after
// the other, and only the compressed bytes are kept, so that a long list does not need much memory.
async function toPdfPages(pages, paper, scale = 2.5) {
  const [pw, ph] = PAPER[paper] || PAPER.a4;
  const text = new TextEncoder(), parts = [], offsets = [];
  let size = 0;
  const put = (bytes) => { const b = typeof bytes === "string" ? text.encode(bytes) : bytes; parts.push(b); size += b.length; };
  const object = (n, head, body) => { offsets[n] = size; put(`${n} 0 obj\n${head}\n`); if (body) { put("stream\n"); put(body); put("\nendstream\n"); } put("endobj\n"); };
  const kids = pages.map((_, i) => `${3 + 3 * i} 0 R`).join(" ");
  put("%PDF-1.4\n");
  object(1, "<< /Type /Catalog /Pages 2 0 R >>");
  object(2, `<< /Type /Pages /Kids [${kids}] /Count ${pages.length} >>`);
  for (const [i, { node, width, height }] of pages.entries()) {
    const canvas = await toCanvas(node, width, height, scale);
    const { data } = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height);
    const rgb = new Uint8Array(canvas.width * canvas.height * 3);
    for (let k = 0, o = 0; k < data.length; k += 4) { rgb[o++] = data[k]; rgb[o++] = data[k + 1]; rgb[o++] = data[k + 2]; }
    const packed = new Uint8Array(await new Response(new Blob([rgb]).stream().pipeThrough(new CompressionStream("deflate"))).arrayBuffer());
    const fit = Math.min(pw / width, ph / height), w = width * fit, h = height * fit, x = (pw - w) / 2, y = (ph - h) / 2;
    const content = `q ${w.toFixed(2)} 0 0 ${h.toFixed(2)} ${x.toFixed(2)} ${y.toFixed(2)} cm /Im0 Do Q`, n = 3 + 3 * i;
    object(n, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pw} ${ph}] /Resources << /XObject << /Im0 ${n + 1} 0 R >> >> /Contents ${n + 2} 0 R >>`);
    object(n + 1, `<< /Type /XObject /Subtype /Image /Width ${canvas.width} /Height ${canvas.height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length ${packed.length} >>`, packed);
    object(n + 2, `<< /Length ${content.length} >>`, content);
  }
  const total = 3 + 3 * pages.length, xref = size;
  put(`xref\n0 ${total}\n0000000000 65535 f \n${Array.from({ length: total - 1 }, (_, k) => `${String(offsets[k + 1]).padStart(10, "0")} 00000 n \n`).join("")}`);
  put(`trailer\n<< /Size ${total} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
  return new Blob(parts, { type: "application/pdf" });
}
const toPdf = (node, width, height, paper) => toPdfPages([{ node, width, height }], paper);

function download(blob, name) {
  const url = URL.createObjectURL(blob), link = el("a", { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

// --- switch handout ------------------------------------------------------------------
// One white A4 sheet, landscape (297 x 210 mm, 1123 x 794 units): name, front panel, a short VLAN
// legend and one line per port (up to 48 in two columns). No addresses, no neighbours: it is meant
// to be handed to people who plug things in.
const SHEET = { w: 1123, h: 794, m: 28 };
function handoutSheet(sw, mono = false, when = new Date()) {
  const d = sw.data, names = d.vlans || {};
  const { w: W, h: H, m: M } = SHEET;
  const root = svg("svg", { xmlns: "http://www.w3.org/2000/svg", "font-family": FONT, viewBox: `0 0 ${W} ${H}` });
  svg("rect", { x: 0, y: 0, width: W, height: H, fill: "#ffffff" }, root);
  const ruler = el("canvas").getContext("2d");
  const wide = (text, size, bold) => { ruler.font = `${bold ? 700 : 400} ${size}px ${FONT}`; return ruler.measureText(text).width; };
  const fit = (value, max, size, bold = false) => {              // cut with an ellipsis when too wide
    let t = String(value);
    while (t.length > 1 && wide(t, size, bold) > max) t = `${t.slice(0, -2)}…`;
    return t;
  };
  const text = (x, y, value, size = 12, extra = {}) => { svg("text", { x, y, "font-size": size, fill: "#111111", ...extra }, root).textContent = value; };
  const square = (x, y, vid, n = 10) => svg("rect", { x, y, width: n, height: n, rx: 2, fill: color(vid), stroke: "#444", "stroke-width": 0.6 }, root);

  text(M, 38, sw.name, 24, { "font-weight": 700 });
  text(M, 57, [sw.site?.name, d.model].filter(Boolean).join(" · "), 13, { fill: "#444" });
  text(W - M, 57, `data of ${stampText(new Date((sw.last_ok || when.getTime() / 1000) * 1000))} · created ${stampText(when)}`, 12,
    { fill: "#444", "text-anchor": "end" });

  const front = panel(d.model, d.ports.map((p) => ({ port: p.port, fiber: p.media === "fiber" || p.media === "combo", up: true,
    disabled: p.admin === "down", vid: p.untagged.length ? p.untagged[0] : null, tagged: p.tagged }))).node;
  front.removeAttribute("style");
  const [, , pw, ph] = front.getAttribute("viewBox").split(" ").map(Number);
  const scale = Math.min(1.5, (W - 2 * M) / pw, 170 / ph);
  for (const [name, value] of Object.entries({ x: (W - pw * scale) / 2, y: 70, width: pw * scale, height: ph * scale })) front.setAttribute(name, value);
  for (const dot of front.querySelectorAll("circle")) dot.remove();        // link lights are of the moment
  root.append(front);
  let y = 70 + ph * scale + 22;

  // legend: only the VLANs that exist on this switch, by ID, at most three lines
  const used = [...new Set([...(d.own_vlans || []), ...d.ports.flatMap((p) => [...p.untagged, ...p.tagged])])].sort((a, b) => a - b);   // own_vlans: a router's
  const LEGEND_LINES = 3;
  let x = M, row = 0, shown = 0;
  text(M, y, "VLANs", 12, { "font-weight": 700 });
  x = M + 54;
  for (const vid of used) {
    const label = fit(vlanName(vid, names), 170, 11), room = wide(label, 11) + 30;
    if (x + room > W - M) { if (row + 1 >= LEGEND_LINES) break; row++; x = M + 54; }
    square(x, y - 9 + row * 15, vid);
    text(x + 14, y + row * 15, label, 11);
    x += room;
    shown++;
  }
  if (shown < used.length) text(W - M, y + row * 15, `+${used.length - shown} more`, 11, { fill: "#444", "text-anchor": "end" });
  y += row * 15 + 22;

  // ports: neighbours in port order with the same setting become one line ("9-13"); disabled ports stay apart
  // a port with an LLDP neighbour (an uplink to another switch, or any device that announces itself) is never
  // joined with others: it has a line of its own
  const linked = (p) => (p.neighbors || []).length > 0;
  const same = (p) => JSON.stringify([p.admin === "down", [...p.untagged].sort((x, y) => x - y), [...p.tagged].sort((x, y) => x - y),
    linked(p) ? p.port : null]);
  const groups = [];
  for (const p of d.ports) {
    const last = groups[groups.length - 1];
    if (last && same(last.ports[0]) === same(p) && p.port === last.ports[last.ports.length - 1].port + 1) last.ports.push(p);
    else groups.push({ ports: [p] });
  }
  const range = (g) => (g.ports.length === 1 ? String(g.ports[0].port) : `${g.ports[0].port}\u2013${g.ports[g.ports.length - 1].port}`);
  const labels = (g) => [...new Set(g.ports.map((p) => (p.alias || "").trim()).filter(Boolean))].join(", ");

  // two columns, down then across
  const half = Math.ceil(groups.length / 2), gap = 24, cw = (W - 2 * M - gap) / 2;
  const rowH = Math.max(11, Math.min(22, (H - M - y - 16) / Math.max(half, 1))), size = Math.min(14, rowH - 5);
  const cols = { port: 0, desc: 62, untagged: 62 + 150, tagged: 62 + 150 + 74 };
  for (const c of [0, 1]) {
    const x0 = M + c * (cw + gap);
    text(x0, y, "Port", 11, { "font-weight": 700, fill: "#444" });
    text(x0 + cols.desc, y, "Description", 11, { "font-weight": 700, fill: "#444" });
    text(x0 + cols.untagged, y, "Untagged", 11, { "font-weight": 700, fill: "#444" });
    text(x0 + cols.tagged, y, "Tagged", 11, { "font-weight": 700, fill: "#444" });
    svg("line", { x1: x0, y1: y + 4, x2: x0 + cw, y2: y + 4, stroke: "#999" }, root);
  }
  y += 4;
  groups.forEach((g, i) => {
    const p = g.ports[0], c = i < half ? 0 : 1, x0 = M + c * (cw + gap), base = y + ((i % half) + 1) * rowH - (rowH - size) / 2 - 1;
    text(x0 + cols.port, base, fit(range(g), cols.desc - 6, size, true), size, { "font-weight": 700 });
    text(x0 + cols.desc, base, fit(labels(g), cols.untagged - cols.desc - 8, size), size);
    if (p.untagged.length) {
      square(x0 + cols.untagged, base - size + 1, p.untagged[0], size - 1);
      text(x0 + cols.untagged + size + 3, base, fit(p.untagged.join(", "), cols.tagged - cols.untagged - size - 8, size), size);
    } else if (p.admin === "down") text(x0 + cols.untagged, base, "disabled", size, { fill: "#666" });
    if (p.tagged.length) text(x0 + cols.tagged, base, fit(portRanges(p.tagged), cw - cols.tagged, size), size);
    svg("line", { x1: x0, y1: base + (rowH - size) / 2 + 1, x2: x0 + cw, y2: base + (rowH - size) / 2 + 1, stroke: "#ddd", "stroke-width": 0.6 }, root);
  });
  if (mono) greyscale(root, ruler);
  return { node: root, width: W, height: H };
}

// Black and white for the printer: fills become light greys (the VLAN numbers carry the meaning),
// light text becomes black, so the dark chassis does not eat toner.
function greyscale(root, ruler) {
  const lum = (colour) => {
    ruler.fillStyle = "#000000";
    ruler.fillStyle = colour;
    const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(ruler.fillStyle);
    return m ? (0.2126 * parseInt(m[1], 16) + 0.7152 * parseInt(m[2], 16) + 0.0722 * parseInt(m[3], 16)) / 255 : null;
  };
  const hex = (l) => `#${Math.round(l * 255).toString(16).padStart(2, "0").repeat(3)}`;
  for (const node of root.querySelectorAll("*")) {
    const fill = node.getAttribute("fill"), stroke = node.getAttribute("stroke");
    const f = fill && fill !== "none" ? lum(fill) : null, k = stroke && stroke !== "none" ? lum(stroke) : null;
    if (f !== null) {
      if (node.tagName === "text") { if (f > 0.5) node.setAttribute("fill", "#000000"); }
      else if (f < 0.97) node.setAttribute("fill", hex(0.78 + 0.2 * f));
    }
    if (k !== null) node.setAttribute("stroke", k > 0.6 ? "#666666" : hex(Math.min(k, 0.35)));
  }
}

// choice: { format: "pdf" | "png", paper, mono }
async function downloadHandout(sw, choice) {
  const when = new Date(), sheet = handoutSheet(sw, choice.mono, when), base = `${fileName(sw.name)}-${stampName(when)}`;
  if (choice.format === "png") download(await toPng(sheet.node, sheet.width, sheet.height), `${base}.png`);
  else download(await toPdf(sheet.node, sheet.width, sheet.height, choice.paper), `${base}.pdf`);
}

// --- list handout -------------------------------------------------------------------------
// A simple list on landscape sheets: heading, what was filtered, one line per row, the column heads on every page.
// spec: { title, subtitle, filters: text, columns: [{ head, width (share), get(row) -> text, bold }], rows }
const LIST_ROWS_MAX = 3000;
function listSheets(spec, mono = false, when = new Date()) {
  const { w: W, h: H, m: M } = SHEET;
  const ruler = el("canvas").getContext("2d");
  const wide = (text, size, bold) => { ruler.font = `${bold ? 700 : 400} ${size}px ${FONT}`; return ruler.measureText(text).width; };
  const fit = (value, max, size, bold = false) => {
    let t = String(value);
    while (t.length > 1 && wide(t, size, bold) > max) t = `${t.slice(0, -2)}…`;
    return t;
  };
  const rows = spec.rows.slice(0, LIST_ROWS_MAX), cut = spec.rows.length - rows.length;
  const rowH = 17, size = 11.5, top = 96, perPage = Math.floor((H - M - 8 - top) / rowH);
  const share = spec.columns.reduce((n, c) => n + c.width, 0), usable = W - 2 * M - 8 * spec.columns.length;
  let x0 = M;
  const cols = spec.columns.map((c) => { const col = { ...c, x: x0, w: (usable * c.width) / share }; x0 += col.w + 8; return col; });
  const pages = Math.max(1, Math.ceil(rows.length / perPage)), out = [];
  for (let page = 0; page < pages; page++) {
    const root = svg("svg", { xmlns: "http://www.w3.org/2000/svg", "font-family": FONT, viewBox: `0 0 ${W} ${H}` });
    svg("rect", { x: 0, y: 0, width: W, height: H, fill: "#ffffff" }, root);
    const text = (x, y, value, sz = 12, extra = {}) => { svg("text", { x, y, "font-size": sz, fill: "#111111", ...extra }, root).textContent = value; };
    text(M, 38, spec.title, 22, { "font-weight": 700 });
    text(M, 56, fit(spec.subtitle || "", W - 2 * M - 220, 12), 12, { fill: "#444" });
    text(W - M, 38, `page ${page + 1} of ${pages}`, 12, { fill: "#444", "text-anchor": "end" });
    text(W - M, 56, `created ${stampText(when)}`, 12, { fill: "#444", "text-anchor": "end" });
    if (spec.filters) text(M, 74, fit(`Shown: ${spec.filters}`, W - 2 * M, 11), 11, { fill: "#444" });
    for (const c of cols) text(c.x, top - 6, fit(c.head, c.w, 11, true), 11, { "font-weight": 700, fill: "#444" });
    svg("line", { x1: M, y1: top - 2, x2: W - M, y2: top - 2, stroke: "#999" }, root);
    rows.slice(page * perPage, (page + 1) * perPage).forEach((row, i) => {
      const base = top + (i + 1) * rowH - 5;
      for (const c of cols) text(c.x, base, fit(c.get(row) || "", c.w, size, !!c.bold), size, c.bold ? { "font-weight": 700 } : {});
      svg("line", { x1: M, y1: base + 4, x2: W - M, y2: base + 4, stroke: "#ddd", "stroke-width": 0.6 }, root);
    });
    if (cut > 0 && page === pages - 1) text(M, H - M + 4, `${cut} more rows are not printed (at most ${LIST_ROWS_MAX}); narrow the filters.`, 11, { fill: "#444" });
    if (mono) greyscale(root, ruler);
    out.push({ node: root, width: W, height: H });
  }
  return out;
}

// lists are always PDF (several pages); paper and ink as chosen for the switch handout
async function downloadList(spec, choice) {
  const when = new Date(), sheets = listSheets(spec, choice.mono, when);
  download(await toPdfPages(sheets, choice.paper, 1.7), `${fileName(spec.file || spec.title)}-${stampName(when)}.pdf`);
}

function downloadCSV(spec) {
  const when = new Date();
  const cols = spec.columns || [];
  const esc = (v) => { const s = String(v ?? "").replace(/^(?=[=+\-@\t\r])/, "'"); return s.includes(",") || s.includes('"') || s.includes("\n") ? `"${s.replace(/"/g, '""')}"` : s; };
  const header = cols.map((c) => esc(c.head)).join(",");
  const rows = (spec.rows || []).map((r) => cols.map((c) => esc(c.get(r))).join(","));
  const body = [header, ...rows].join("\r\n");
  const blob = new Blob(["﻿" + body], { type: "text/csv;charset=utf-8" });  // BOM for Excel
  download(blob, `${fileName(spec.file || spec.title)}-${stampName(when)}.csv`);
}

// --- map cut-out -------------------------------------------------------------------------
const MAP_BACKGROUND = "#141b2f";      // the page uses a gradient: one colour from the middle of it
const PAINT = ["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity",
  "fill-opacity", "stroke-opacity", "font-family", "font-size", "font-weight", "text-anchor", "paint-order", "display", "visibility"];

// box: [x, y, width, height] in map units; width and height of the picture in screen pixels
function mapPicture(map, box, width, height) {
  const copy = map.cloneNode(true);
  const from = [map, ...map.querySelectorAll("*")], to = [copy, ...copy.querySelectorAll("*")];
  from.forEach((node, i) => {
    const look = getComputedStyle(node), target = to[i];
    target.removeAttribute("style");
    target.removeAttribute("class");
    target.removeAttribute("transform");
    if (node.hasAttribute("transform")) target.setAttribute("transform", node.getAttribute("transform"));
    for (const name of PAINT) {
      const value = look.getPropertyValue(name);
      if (value) target.setAttribute(name, value.replaceAll("px", ""));
    }
  });
  from.forEach((node, i) => { if (node.matches(".node-menu, .grip")) to[i].remove(); });
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  copy.setAttribute("viewBox", box.join(" "));
  const behind = svg("rect", { x: box[0], y: box[1], width: box[2], height: box[3], fill: MAP_BACKGROUND });
  copy.prepend(behind);
  return toPng(copy, width, height);
}

// Lets the user drag a box over the map, then copy or download what is in it.
function snapMap(wrap, map, name) {
  if (wrap.querySelector(".snap")) return;
  const shade = el("div", { class: "snap" }), mark = el("div", { class: "snap-mark", hidden: "" });
  const note = el("span", {}, "Drag a box over the part you want.");
  const bar = el("div", { class: "snap-bar" }, note);
  let area = null;                 // in pixels of the map element
  const stop = () => { shade.remove(); bar.remove(); window.removeEventListener("keydown", keys, true); };
  const keys = (ev) => {
    if (!shade.isConnected) { stop(); return; }
    if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); stop(); }
    else if (ev.key.startsWith("Arrow")) ev.stopPropagation();      // not the arrow-key walk meanwhile
  };
  const take = async () => {
    const r = map.getBoundingClientRect(), a = area || { x: 0, y: 0, w: r.width, h: r.height };
    const toMap = map.getScreenCTM().inverse();
    const p = new DOMPoint(r.left + a.x, r.top + a.y).matrixTransform(toMap);
    const q = new DOMPoint(r.left + a.x + a.w, r.top + a.y + a.h).matrixTransform(toMap);
    return mapPicture(map, [p.x, p.y, q.x - p.x, q.y - p.y], a.w, a.h);
  };
  const act = (label, run, primary) => el("button", { type: "button", class: primary ? "btn primary" : "btn light", onclick: async () => {
    try { await run(); stop(); } catch (e) { note.textContent = e.message; }
  } }, label);
  // writing pictures to the clipboard needs HTTPS (or localhost)
  const copy = window.ClipboardItem && navigator.clipboard?.write
    ? act("Copy", () => navigator.clipboard.write([new ClipboardItem({ "image/png": take() })])) : null;
  const save = act("Download", async () => download(await take(), `${fileName(name)}-${today()}.png`), true);
  bar.append(...[copy, save, el("button", { type: "button", class: "btn light", onclick: stop }, "Cancel")].filter(Boolean));
  const label = () => { note.textContent = area ? "Selected part:" : "Drag a box over the part you want, or take all that is shown:"; };
  label();
  shade.append(mark);
  shade.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    const r = shade.getBoundingClientRect(), x0 = ev.clientX - r.left, y0 = ev.clientY - r.top;
    const move = (e) => {
      const x = Math.min(Math.max(e.clientX - r.left, 0), r.width), y = Math.min(Math.max(e.clientY - r.top, 0), r.height);
      area = { x: Math.min(x, x0), y: Math.min(y, y0), w: Math.abs(x - x0), h: Math.abs(y - y0) };
      Object.assign(mark.style, { left: `${area.x}px`, top: `${area.y}px`, width: `${area.w}px`, height: `${area.h}px` });
      mark.hidden = false;
    };
    const end = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      if (area && (area.w < 20 || area.h < 20)) { area = null; mark.hidden = true; }
      label();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
  });
  window.addEventListener("keydown", keys, true);
  wrap.append(shade, bar);
}
