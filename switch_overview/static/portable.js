// the portable app: backups into a folder, export and import (administrators)
function renderPortable(d) {
  const said = el("p", { class: "muted pad", role: "status" });
  const field = (type, attrs = {}) => el("input", { type, autocomplete: type === "password" ? "new-password" : "off", ...attrs });
  const row = (label, input) => el("div", { class: "card-row" }, el("span", { class: "muted" }, label), input);
  const button = (text, onclick, kind = "light") => el("button", { type: "button", class: `btn ${kind}`, onclick }, text);
  const card = (title, about, ...content) => el("section", { class: "card stp-card" },
    el("div", { class: "card-head" }, el("h2", {}, title)), el("p", { class: "muted pad" }, about), ...content);
  const post = (path, body) => fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const attempt = async (work) => {
    try { await work(); } catch (e) { if (!(e instanceof LoginRequired)) said.textContent = e.message; }
  };
  const failed = async (r) => { const body = await r.json().catch(() => ({})); throw new Error(typeof body.detail === "string" ? body.detail : `the password needs at least ${d.min_password} characters`); };
  const send = async (path, body) => {
    const r = await post(path, body);
    if (!r.ok) await failed(r);
    return r;
  };

  const exportWord = field("password");
  const doExport = () => attempt(async () => {
    said.textContent = "Exporting …";
    const r = await send("/api/portable/export", { password: exportWord.value });
    const name = /filename="?([^";]+)/.exec(r.headers.get("content-disposition") || "")?.[1] || "backup.tar.gz.enc";
    const link = el("a", { href: URL.createObjectURL(await r.blob()), download: name });
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    exportWord.value = ""; said.textContent = "Exported. Keep the file and its password safe: it holds the switch credentials.";
  });

  const file = field("file", { accept: ".enc" }), importWord = field("password");
  const doImport = () => attempt(async () => {
    const chosen = file.files[0];
    if (!chosen) { said.textContent = "Choose a backup file first"; return; }
    if (!window.confirm("Replace the sites, switches and settings of this app with the ones of the file?")) return;
    said.textContent = "Checking the file …";
    const r = await fetch("/api/portable/import", { method: "POST", credentials: "same-origin",
      body: new Blob([JSON.stringify({ password: importWord.value }) + "\n", chosen]) });
    if (!r.ok) await failed(r);
    renderPortable(await r.json());
  });

  const folder = field("text", { value: d.folder, size: "50" }), daily = el("input", { type: "checkbox" }), word = field("password", { placeholder: d.password_set ? "saved" : "" });
  daily.checked = d.daily;
  const save = () => send("/api/portable/options", { folder: folder.value, daily: daily.checked, password: word.value }).then((r) => r.json());
  const doSave = () => attempt(async () => { renderPortable(await save()); });
  const doNow = () => attempt(async () => {
    await save();
    said.textContent = "Backing up …";
    renderPortable(await (await send("/api/portable/now", {})).json());
  });

  $("#sites").replaceChildren(el("div", { class: "status" }, el("div", { class: "toolbar" }, el("h1", {}, "Backup, export and import")), said,
    d.pending ? el("p", { class: "alert" }, "An import is waiting: restart the app from its icon next to the clock (right click, Restart).") : null,
    card("Export", "All sites, switches and settings in one encrypted file, for the next installation.",
      row("Password for the file", exportWord), el("div", { class: "card-row" }, button("Export", doExport, "primary"))),
    card("Import", "A file exported here, or a backup of a Linux server. Your password for this app stays. It takes effect after a restart of the app.",
      row("File", file), row("Password of the file", importWord), el("div", { class: "card-row" }, button("Import", doImport))),
    card("Backups", "Copies kept in a folder, the newest 7. A daily one is made only while the app runs.",
      row("Folder", folder), row("Password", word), el("div", { class: "card-row" }, el("label", {}, daily, " ", el("span", {}, "Back up every day"))),
      el("div", { class: "card-row" }, button("Save", doSave, "primary"), button("Back up now", doNow)),
      d.files.length ? el("ul", { class: "pad" }, ...d.files.map((n) => el("li", { translate: "no" }, n))) : el("p", { class: "muted pad" }, "No backup yet"))));
}
