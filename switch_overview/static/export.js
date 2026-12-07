// Pictures made in the browser: the handout of a switch and a cut-out of the map.
// Nothing is sent anywhere. Colours are SVG attributes: the page's policy allows no inline styles.
"use strict";

const FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
const MAX_PIXELS = 8000;          // longest side of a picture; browsers refuse larger canvases

const fileName = (text) => text.replace(/[^\p{L}\p{N}._-]+/gu, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "switch";
const today = () => new Date().toLocaleDateString("sv-SE");        // 2026-01-31

function toPng(node, width, height) {
  const scale = Math.min(2, MAX_PIXELS / width, MAX_PIXELS / height);
  node.setAttribute("width", Math.round(width * scale));
  node.setAttribute("height", Math.round(height * scale));
  // text of devices may hold characters an XML picture must not contain
  const source = new XMLSerializer().serializeToString(node).replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]|\p{Surrogate}/gu, "");
  return new Promise((resolve, reject) => {
    const picture = new Image();
    picture.onload = () => {
      const canvas = el("canvas", { width: String(Math.round(width * scale)), height: String(Math.round(height * scale)) });
      canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("The browser could not make the picture."))), "image/png");
    };
    picture.onerror = () => reject(new Error("The browser could not make the picture."));
    picture.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(source)}`;
  });
}

function download(blob, name) {
  const url = URL.createObjectURL(blob), link = el("a", { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

// --- switch handout ------------------------------------------------------------------
// A white sheet: name, front panel, VLAN legend and one line per port. No addresses and no
// neighbours: it is meant to be handed to people who plug things in.
function handoutSheet(sw) {
  const d = sw.data, names = d.vlans || {};
  const W = 1000, M = 32;
  const root = svg("svg", { xmlns: "http://www.w3.org/2000/svg", "font-family": FONT });
  const ruler = el("canvas").getContext("2d");
  const wide = (text, size, bold) => { ruler.font = `${bold ? 700 : 400} ${size}px ${FONT}`; return ruler.measureText(text).width; };
  // lines no wider than max; words that are too long are cut
  const wrap = (parts, max, size, sep) => {
    const lines = [""];
    for (let part of parts) {
      while (part.length > 1 && wide(part, size) > max) part = `${part.slice(0, -2)}…`;
      const joined = lines[lines.length - 1] ? `${lines[lines.length - 1]}${sep}${part}` : part;
      if (wide(joined, size) <= max) lines[lines.length - 1] = joined; else lines.push(part);
    }
    return lines;
  };
  const text = (x, y, value, size = 13, extra = {}) => { svg("text", { x, y, "font-size": size, fill: "#1f2328", ...extra }, root).textContent = value; };
  const square = (x, y, vid) => svg("rect", { x, y, width: 11, height: 11, rx: 2, fill: color(vid), stroke: "#555b66", "stroke-width": 0.5 }, root);
  const background = svg("rect", { x: 0, y: 0, width: W, fill: "#ffffff" }, root);

  text(M, 46, sw.name, 26, { "font-weight": 700 });
  text(M, 68, [sw.site?.name, d.model].filter(Boolean).join(" · "), 14, { fill: "#555b66" });
  text(W - M, 68, `as of ${new Date((sw.last_ok || Date.now() / 1000) * 1000).toLocaleDateString("sv-SE")}`, 13,
    { fill: "#555b66", "text-anchor": "end" });

  const front = panel(d.model, d.ports.map((p) => ({ port: p.port, fiber: p.media === "fiber" || p.media === "combo", up: true,
    disabled: p.admin === "down", vid: p.untagged.length ? p.untagged[0] : null, tagged: p.tagged }))).node;
  front.removeAttribute("style");
  const [, , pw, ph] = front.getAttribute("viewBox").split(" ").map(Number);
  const scale = Math.min(1.5, (W - 2 * M) / pw);
  for (const [name, value] of Object.entries({ x: M, y: 86, width: pw * scale, height: ph * scale })) front.setAttribute(name, value);
  for (const dot of front.querySelectorAll("circle")) dot.remove();        // link lights are of the moment
  root.append(front);
  let y = 86 + ph * scale + 30;

  const used = [...new Set(d.ports.flatMap((p) => [...p.untagged, ...p.tagged]))].sort((a, b) => a - b);
  text(M, y, "VLANs", 15, { "font-weight": 700 });
  y += 22;
  let x = M;
  for (const vid of used) {
    let label = vlanName(vid, names);
    while (label.length > 1 && wide(label, 13) > 280) label = `${label.slice(0, -2)}…`;
    const room = wide(label, 13) + 36;
    if (x + room > W - M) { x = M; y += 20; }
    square(x, y - 10, vid);
    text(x + 17, y, label);
    x += room;
  }
  y += 36;

  const columns = [M, M + 44, M + 344, M + 524];                    // port, description, untagged, tagged
  const head = ["Port", "Description", "Untagged", "Tagged"];
  head.forEach((title, i) => text(columns[i], y, title, 12, { "font-weight": 700, fill: "#555b66" }));
  y += 8;
  const rule = () => svg("line", { x1: M, y1: y, x2: W - M, y2: y, stroke: "#d0d4da" }, root);
  rule();
  for (const p of d.ports) {
    const description = wrap((p.alias || "").split(" "), 286, 13, " ");
    const untagged = p.untagged.map((v) => wrap([vlanName(v, names)], 156, 13, " ")[0]);
    const tagged = !p.tagged.length ? [""] : p.tagged.length > VLANS_SHOWN
      ? wrap(portRanges(p.tagged).split(", "), W - M - columns[3], 13, ", ")
      : wrap(p.tagged.map((v) => vlanName(v, names)), W - M - columns[3], 13, ", ");
    const lines = Math.max(description.length, untagged.length, tagged.length, 1);
    const base = y + 17;
    text(columns[0], base, String(p.port), 13, { "font-weight": 700 });
    description.forEach((line, i) => text(columns[1], base + i * 16, line));
    untagged.forEach((line, i) => { square(columns[2], base + i * 16 - 10, p.untagged[i]); text(columns[2] + 16, base + i * 16, line); });
    if (p.admin === "down") text(columns[2], base + untagged.length * 16, "port disabled", 12, { fill: "#8d949d" });
    tagged.forEach((line, i) => text(columns[3], base + i * 16, line));
    y += Math.max(lines, untagged.length + (p.admin === "down" ? 1 : 0)) * 16 + 9;
    rule();
  }
  y += 24;
  root.setAttribute("viewBox", `0 0 ${W} ${y}`);
  background.setAttribute("height", y);
  return { node: root, width: W, height: y };
}

async function downloadHandout(sw) {
  const sheet = handoutSheet(sw);
  download(await toPng(sheet.node, sheet.width, sheet.height), `${fileName(sw.name)}-${today()}.png`);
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
