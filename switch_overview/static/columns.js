"use strict";
// Columns of the large tables: drag the right edge of a heading, also narrower than the text (it is then cut, the
// whole text on hover); double-click the edge to go back. Double-click a heading to fold the column away, again to
// open it as wide as its text, but not wider than about 20 characters. "Restore default view" undoes all of it.
// The widths are kept in this browser, per set of headings.
(() => {
  const FOLDED = 26, WIDEST = 180;
  const key = (heads) => `cols:${heads.map((h) => h.textContent.replace(/[ ↑↓]+$/, "")).join("|")}`;
  const load = (k) => { try { return JSON.parse(localStorage.getItem(k) || "{}"); } catch { return {}; } };
  const keep = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* not kept */ } };
  const headsOf = (table) => [...table.querySelectorAll(":scope > thead > tr > th")];

  const cut = (cell, w) => {
    cell.style.width = cell.style.minWidth = cell.style.maxWidth = w ? `${w}px` : "";
    cell.classList.toggle("col-cut", !!w);
  };
  function apply(table, i, w) {
    const th = headsOf(table)[i];
    if (th) cut(th, w);
    for (const row of table.querySelectorAll(":scope > tbody > tr")) {
      const cell = row.children[i];
      if (cell && cell.colSpan === 1) cut(cell, w);
    }
  }
  // how wide the column would be for its longest text
  const textWidth = (table, i) => {
    const ruler = document.createElement("canvas").getContext("2d");
    let widest = 0;
    for (const row of table.querySelectorAll(":scope > thead > tr, :scope > tbody > tr")) {
      const cell = row.children[i];
      if (!cell) continue;
      ruler.font = getComputedStyle(cell).font;
      widest = Math.max(widest, ruler.measureText(cell.textContent).width);
    }
    return Math.ceil(widest) + 26;
  };

  function fit(table) {
    const heads = headsOf(table);
    if (heads.length < 2) return;
    const k = key(heads), widths = load(k);
    for (const i of Object.keys(widths)) apply(table, Number(i), widths[i]);
    if (table.querySelector(":scope > thead .grip")) return;
    heads.forEach((th, i) => {
      const put = (w) => {
        const now = load(k);
        if (w) now[i] = w; else delete now[i];
        keep(k, now);
        apply(table, i, w);
        restoreButton();
      };
      const grip = document.createElement("span");
      grip.className = "grip";
      grip.addEventListener("click", (e) => e.stopPropagation());         // not a click that sorts
      grip.addEventListener("dblclick", (e) => { e.stopPropagation(); put(0); });
      grip.addEventListener("pointerdown", (e) => {
        e.preventDefault(); e.stopPropagation();
        const x = e.clientX, start = th.getBoundingClientRect().width;
        let w = 0;
        grip.setPointerCapture(e.pointerId);
        grip.onpointermove = (m) => { w = Math.max(FOLDED, Math.round(start + m.clientX - x)); apply(table, i, w); };
        grip.onpointerup = grip.onpointercancel = () => { grip.onpointermove = null; if (w) put(w); };
      });
      if (th.textContent.trim()) {
        th.addEventListener("dblclick", (e) => {
          if (e.target.closest("input, button, a, .grip")) return;
          const folded = load(k)[i] <= FOLDED;
          put(folded ? Math.min(WIDEST, textWidth(table, i)) : FOLDED);
        });
      }
      th.append(grip);
    });
  }

  // a single click on a heading sorts, which redraws the table: wait a moment, so a double click is seen as one
  let pending = null;
  document.addEventListener("click", (e) => {
    const th = e.target.closest("table.ports th.sortable");
    if (!th || !e.isTrusted || !e.detail || e.target.closest("input, button, a, .grip")) return;
    e.stopPropagation();
    clearTimeout(pending);
    if (e.detail === 1) pending = setTimeout(() => th.click(), 250);
  }, true);
  document.addEventListener("mouseover", (e) => {                         // the whole text of a cut cell
    const cell = e.target.closest(".col-cut");
    if (cell && !cell.title) cell.title = cell.textContent.trim();
  });

  function restoreButton() {
    const bar = document.querySelector("#sites .toolbar");
    if (!bar) return;
    const changed = [...document.querySelectorAll("table.ports")].filter((t) => Object.keys(load(key(headsOf(t)))).length);
    const have = bar.querySelector(".col-restore");
    if (!changed.length) { have?.remove(); return; }
    if (have) return;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn light col-restore";
    b.textContent = "Restore default view";
    b.addEventListener("click", () => {
      for (const table of document.querySelectorAll("table.ports")) {
        const heads = headsOf(table);
        keep(key(heads), {});
        heads.forEach((_, i) => apply(table, i, 0));
      }
      b.remove();
    });
    bar.append(b);
  }

  let due = false;
  new MutationObserver(() => {
    if (due) return;
    due = true;
    requestAnimationFrame(() => { due = false; document.querySelectorAll("table.ports").forEach(fit); restoreButton(); });
  }).observe(document.documentElement, { childList: true, subtree: true });
})();
