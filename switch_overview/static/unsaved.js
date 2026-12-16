// Warns before typed or dragged changes that need a "Save" button are lost. Loaded before the pages:
// its listeners have to run first, to hold a change of page back.
"use strict";

// Typing or ticking inside 'box' counts as unsaved; search fields that only help to fill another one do not.
function watchEdits(box) {
  const note = (e) => { if (!e.target.classList?.contains("vlan-picker")) box.dataset.unsaved = "1"; };
  box.addEventListener("input", note);
  box.addEventListener("change", note);
  return box;
}
const markUnsaved = (box) => { box.dataset.unsaved = "1"; };
const markSaved = (box) => { delete box.dataset.unsaved; };
const hasUnsaved = (within = document) => !!within.querySelector("[data-unsaved]");
const forgetUnsaved = () => { for (const box of document.querySelectorAll("[data-unsaved]")) markSaved(box); };
let mapMoved = false;                    // dragged switches are kept while the page lives: asked on closing only

// true = go on (nothing unsaved, or the user gives it up)
function mayLeave() {
  if (!hasUnsaved()) return true;
  if (!window.confirm("There are unsaved changes on this page. Leave without saving?")) return false;
  forgetUnsaved();
  return true;
}

window.addEventListener("hashchange", (e) => {
  if (mayLeave()) return;
  e.stopImmediatePropagation();
  history.replaceState(null, "", e.oldURL);
});
window.addEventListener("beforeunload", (e) => {
  if (!hasUnsaved() && !mapMoved) return;
  e.preventDefault();
  e.returnValue = "";
});
// these act without a change of address
document.addEventListener("click", (e) => {
  if (!e.target.closest?.("#logout, #refresh, .panel-refresh, #language, .topbar .brand") || mayLeave()) return;
  e.preventDefault();
  e.stopImmediatePropagation();
}, true);
