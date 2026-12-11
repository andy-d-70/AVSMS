"use strict";
// Movable separators: drag the right edge of a column heading; double-click it to go back.
// The widths are kept in this browser, per set of headings.
(() => {
  const key = (heads) => `cols:${heads.map((h) => h.textContent.replace(/[ ↑↓]+$/, "")).join("|")}`;
  const load = (k) => { try { return JSON.parse(localStorage.getItem(k) || "{}"); } catch { return {}; } };
  const keep = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* not kept */ } };
  const set = (th, w) => { th.style.width = th.style.minWidth = th.style.maxWidth = w ? `${w}px` : ""; };
  function fit(table) {
    const heads = [...table.querySelectorAll(":scope > thead > tr > th")];
    if (heads.length < 2 || table.querySelector(":scope > thead .grip")) return;
    const k = key(heads), widths = load(k);
    heads.forEach((th, i) => {
      if (widths[i]) set(th, widths[i]);
      const grip = document.createElement("span");
      grip.className = "grip";
      grip.addEventListener("click", (e) => e.stopPropagation());         // not a click that sorts
      grip.addEventListener("dblclick", (e) => { e.stopPropagation(); delete widths[i]; set(th, 0); keep(k, widths); });
      grip.addEventListener("pointerdown", (e) => {
        e.preventDefault(); e.stopPropagation();
        const x = e.clientX, start = th.getBoundingClientRect().width;
        grip.setPointerCapture(e.pointerId);
        grip.onpointermove = (m) => { widths[i] = Math.max(40, Math.round(start + m.clientX - x)); set(th, widths[i]); };
        grip.onpointerup = grip.onpointercancel = () => { grip.onpointermove = null; keep(k, widths); };
      });
      th.append(grip);
    });
  }
  let due = false;
  new MutationObserver(() => {
    if (due) return;
    due = true;
    requestAnimationFrame(() => { due = false; document.querySelectorAll("table.ports").forEach(fit); });
  }).observe(document.documentElement, { childList: true, subtree: true });
})();
