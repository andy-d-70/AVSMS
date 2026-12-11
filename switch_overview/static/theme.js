// Light, dark or automatic. Runs before the page is drawn, so it does not flash. The choice is kept
// in this browser. Automatic (the default) follows the setting of the device or browser, live.
"use strict";
(() => {
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const MODES = ["auto", "light", "dark"], ICONS = { auto: "◐", light: "☀", dark: "☾" };
  const LABELS = { auto: "Colours: automatic", light: "Colours: light", dark: "Colours: dark" };
  let mode = "auto";
  try { const saved = localStorage.getItem("theme"); if (MODES.includes(saved)) mode = saved; } catch { /* storage is blocked */ }
  const dark = () => (mode === "auto" ? system.matches : mode === "dark");
  const apply = () => {
    document.documentElement.dataset.theme = dark() ? "dark" : "light";
    const next = MODES[(MODES.indexOf(mode) + 1) % MODES.length];
    for (const button of document.querySelectorAll("button.theme")) {
      button.textContent = button.classList.contains("labelled") ? LABELS[mode] : ICONS[mode];
      button.title = `Colours: ${mode === "auto" ? "automatic (follows this device)" : mode}. Click for ${next}.`;
      button.setAttribute("aria-label", button.title);
    }
  };
  apply();
  system.addEventListener("change", apply);
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    for (const button of document.querySelectorAll("button.theme")) {
      button.addEventListener("click", () => {
        mode = MODES[(MODES.indexOf(mode) + 1) % MODES.length];
        try { if (mode === "auto") localStorage.removeItem("theme"); else localStorage.setItem("theme", mode); } catch { /* kept until reload */ }
        apply();
      });
    }
  });
})();
