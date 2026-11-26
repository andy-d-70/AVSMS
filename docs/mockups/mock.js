// Design mockup: sample data + SVG front panel renderer (basis for the Phase 4 UI).
"use strict";

const VLANS = { 1: ["default", "#9aa1a9"], 10: ["Dante-Primary", "#7c5cff"], 11: ["Dante-Secondary", "#b39dff"],
  20: ["Video-NDI", "#2a9d8f"], 30: ["Control", "#e9a23b"], 40: ["Management", "#3d6fb6"], 50: ["Lighting-sACN", "#e76f51"] };
const color = (v) => (VLANS[v] ? VLANS[v][1] : `hsl(${(v * 137.5) % 360} 55% 45%)`);

function rng(seed) { let s = seed; return () => (s = (s * 16807) % 2147483647) / 2147483647; }

// port layout per model: copper count, sfp count
const MODELS = { "M4250-26G4F-PoE+": [26, 4], "M4250-10G2F-PoE+": [10, 2], "M4350-24X4V": [24, 4], "M4250-40G8F-PoE+": [40, 8] };
const DEVICES = ["Stagebox-A", "DSP-Core", "Wireless-Rx-1", "FOH-Console", "PTZ-Cam-2", "Touch-Panel", "Amp-Rack-3", "NDI-Encoder", "DMX-Node-4", "Monitor-Console"];
const DESCR = ["Stage L", "Stage R", "FOH", "Rack A", "Rack B", "Room 12", "Booth", "Projector", ""];

function makePorts(seed, model) {
  const [cu, sfp] = MODELS[model]; const r = rng(seed); const ports = [];
  for (let i = 1; i <= cu + sfp; i++) {
    const fiber = i > cu, uplink = i > cu + sfp - 2;
    const up = uplink || r() < 0.72;
    const vid = uplink ? 40 : [10, 10, 10, 11, 20, 20, 30, 50, 1][Math.floor(r() * 9)];
    let tagged = uplink ? [10, 11, 20, 30, 50] : (vid === 10 && r() < 0.25 ? [11] : []);
    let untagged = [vid];
    if (!uplink && r() < 0.06) { untagged = []; tagged = [10, 20]; }       // tagged-only port
    ports.push({ n: i, fiber, up, admin: r() < 0.03 ? "down" : "up", untagged, tagged,
      speed: up ? (fiber ? "10G" : (model.startsWith("M4350") ? "10G" : (r() < 0.9 ? "1G" : "100M"))) : "",
      alias: uplink ? `Uplink ${i - cu - sfp + 2}` : DESCR[Math.floor(r() * DESCR.length)],
      poe: !fiber && model.includes("PoE") && up && r() < 0.6 ? `${(r() * 12 + 3).toFixed(1)} W` : "",
      lldp: uplink ? (i % 2 ? "Core-Switch-1" : "Core-Switch-2") : (up && r() < 0.65 ? DEVICES[Math.floor(r() * DEVICES.length)] : "") });
  }
  return ports;
}

// --- SVG front panel ----------------------------------------------------------
const NS = "http://www.w3.org/2000/svg";
function s(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.append(e);
  return e;
}

function panel(model, ports, { mini = false, highlight = null } = {}) {
  const [cu, sfp] = MODELS[model];
  const cols = Math.ceil(cu / 2), sfpCols = Math.ceil(sfp / 2);
  const P = 46, G = 16, SP = 58;                 // copper pitch, group gap, sfp pitch
  const left = mini ? 40 : 190;
  const groups = Math.floor((cols - 1) / 6);
  const cuW = cols * P + groups * G;
  const W = left + cuW + 40 + sfpCols * SP + 40, H = mini ? 132 : 168;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  const defs = s("defs", {}, svg);
  const pat = s("pattern", { id: "hatch" + (mini ? "m" : ""), width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
  s("rect", { width: 6, height: 6, fill: "#d9dde3" }, pat); s("rect", { width: 3, height: 6, fill: "#9aa1a9" }, pat);

  s("rect", { x: 1, y: 1, width: W - 2, height: H - 2, rx: 6, fill: "var(--chassis)", stroke: "var(--chassis-edge)", "stroke-width": 2 }, svg);
  s("rect", { x: 10, y: 10, width: 8, height: H - 20, rx: 2, fill: "#1a1c20" }, svg);               // rack ear
  s("rect", { x: W - 18, y: 10, width: 8, height: H - 20, rx: 2, fill: "#1a1c20" }, svg);
  if (!mini) {
    const t = s("text", { x: 34, y: 44, fill: "#c9ced6", "font-size": 15, "font-weight": 700, "font-family": "Liberation Sans" }, svg);
    t.textContent = model.split("-")[0];
    const t2 = s("text", { x: 34, y: 63, fill: "#8b929c", "font-size": 11, "font-family": "Liberation Sans" }, svg);
    t2.textContent = model.slice(model.indexOf("-") + 1);
    for (const [i, c] of ["#3ddc84", "#3ddc84", "#e9c46a"].entries()) {
      s("circle", { cx: 40 + i * 18, cy: 100, r: 4, fill: c }, svg);
    }
    const t3 = s("text", { x: 34, y: 128, fill: "#6b7280", "font-size": 9, "font-family": "Liberation Sans" }, svg);
    t3.textContent = "PWR   FAN   POE";
  }

  const top = mini ? 30 : 38, bot = mini ? 78 : 96, pw = 36, ph = 30;
  const drawPort = (p, x, y, fiber, isTop) => {
    const g = s("g", { opacity: p.up ? 1 : 0.38 }, svg);
    const fill = p.untagged.length ? color(p.untagged[0]) : `url(#hatch${mini ? "m" : ""})`;
    const w = fiber ? 46 : pw, h = fiber ? 24 : ph;
    if (fiber) {
      s("rect", { x, y: y + 3, width: w, height: h, rx: 2, fill, stroke: "#0d0e10", "stroke-width": 2 }, g);
      s("rect", { x: x + 6, y: y + 9, width: w - 12, height: h - 12, rx: 1, fill: "rgba(0,0,0,.35)" }, g);
    } else {   // RJ45 shape with latch notch
      const notch = isTop ? `M${x},${y} h${w} v${h} h-${(w - 14) / 2} v4 h-14 v-4 h-${(w - 14) / 2} z`
                          : `M${x},${y + 4} h${(w - 14) / 2} v-4 h14 v4 h${(w - 14) / 2} v${h} h-${w} z`;
      s("path", { d: notch, fill, stroke: "#0d0e10", "stroke-width": 2 }, g);
    }
    if (!mini) {
      const t = s("text", { x: x + w / 2, y: y + (fiber ? 19 : 20), "text-anchor": "middle", "font-size": 12, "font-weight": 700,
        fill: p.untagged.length ? "#fff" : "#333", "font-family": "Liberation Sans" }, g);
      t.textContent = p.n;
    }
    if (p.admin === "down") {
      s("path", { d: `M${x + 6},${y + 6} l${w - 12},${h - 12} M${x + w - 6},${y + 6} l-${w - 12},${h - 12}`, stroke: "#fff", "stroke-width": 2.5 }, svg);
    }
    // tagged VLANs: colour strip outside the port (above top row, below bottom row)
    if (p.tagged.length) {
      const seg = w / p.tagged.length, sy = isTop ? y - (mini ? 7 : 9) : y + h + (fiber ? 6 : 3);
      p.tagged.forEach((v, i) => s("rect", { x: x + i * seg, y: sy, width: seg - 1, height: mini ? 4 : 5, rx: 1, fill: color(v) }, svg));
    }
    if (p.up && !mini) s("circle", { cx: x + w - 5, cy: isTop ? y + h + 8 : y - 6, r: 2.5, fill: "#3ddc84" }, svg);  // link LED
    if (highlight === p.n) s("rect", { x: x - 5, y: y - 13, width: w + 10, height: h + 26, rx: 5, fill: "none", stroke: "#fff", "stroke-width": 2.5, "stroke-dasharray": "5 3" }, svg);
  };
  for (let c = 0; c < cols; c++) {
    const x = left + c * P + Math.floor(c / 6) * G;
    const odd = ports[c * 2], even = ports[c * 2 + 1];
    if (odd) drawPort(odd, x, top, false, true);
    if (even && even.n <= cu) drawPort(even, x, bot, false, false);
  }
  const sx = left + cuW + 40;
  for (let c = 0; c < sfpCols; c++) {
    const a = ports[cu + c * 2], b = ports[cu + c * 2 + 1];
    if (a) drawPort(a, sx + c * SP, top, true, true);
    if (b) drawPort(b, sx + c * SP, bot, true, false);
  }
  return svg;
}

function chip(v, tagged) {
  const e = document.createElement("span");
  e.className = "chip" + (tagged ? " t" : "");
  e.style.setProperty("--c", color(v));
  if (!tagged) e.style.background = color(v);
  e.textContent = tagged ? String(v) : `${v} ${VLANS[v] ? VLANS[v][0] : ""}`;
  return e;
}
