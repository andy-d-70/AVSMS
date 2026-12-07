// Light or dark. Runs before the page is drawn, so it does not flash. The choice is kept
// in this browser; until one is made, the device's setting counts.
"use strict";
(() => {
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let chosen = null;
  try { chosen = localStorage.getItem("theme"); } catch { /* storage is blocked */ }
  const dark = () => (chosen ? chosen === "dark" : system.matches);
  const apply = () => {
    document.documentElement.dataset.theme = dark() ? "dark" : "light";
    for (const button of document.querySelectorAll("button.theme")) {
      button.textContent = dark() ? "\u2600" : "\u263e";
      button.title = dark() ? "Light mode" : "Dark mode";
      button.setAttribute("aria-label", button.title);
    }
  };
  apply();
  system.addEventListener("change", apply);
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    for (const button of document.querySelectorAll("button.theme")) {
      button.addEventListener("click", () => {
        chosen = dark() ? "light" : "dark";
        try { localStorage.setItem("theme", chosen); } catch { /* kept until reload */ }
        apply();
      });
    }
  });
})();
