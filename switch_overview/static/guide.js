// The first steps in the portable app, until the first switch is there. A card on the Sites page: every step can be
// done in any order or left, "Skip" puts the card away, "Guide" in the toolbar brings it back.
"use strict";

// per installation: a new one is at the same address, and the browser still has what the one before stored
const guideStore = (name, value) => {
  const key = `${name}.${me.install}`;
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { /* no storage: the card just shows */ }
  return null;
};

const guideOff = () => guideStore("guide.off") === "1";

// typed and not saved yet: every step redraws the card, which must not lose it
const guideDraft = { network: "", community: "" };

function guideShow(on) {
  guideStore("guide.off", on ? "0" : "1");
  render();
}

// without a switch there are no neighbours to follow: the dialog opens on the network scan
async function scanNetwork() {
  await openAuto();
  document.querySelector('input[name="auto-mode"]:not([value="follow"])')?.click();
}

function guideCard(data, discovered) {
  const switches = data.sites.reduce((n, s) => n + s.switches.length, 0);
  if (!me.portable || !me.admin || switches || guideOff()) return null;
  const msg = el("p", { class: "muted pad" });
  const button = (text, onclick, kind = "light") => el("button", { type: "button", class: `btn ${kind}`, onclick }, text);
  const send = (section, values) => api(`/api/settings/${section}`, { method: "POST", body: JSON.stringify({ values }) });
  const attempt = async (work) => {
    try { await work(); me = await api("/api/me"); await render(); } catch (e) { if (!(e instanceof LoginRequired)) msg.textContent = e.message; }
  };

  const field = (key, attrs) => {
    const input = el("input", { autocomplete: "off", ...attrs });
    input.value = guideDraft[key];
    input.addEventListener("input", () => { guideDraft[key] = input.value; });
    return input;
  };
  const network = field("network", { type: "text", placeholder: "192.0.2.0/24" });
  const storeNetwork = async () => {
    const now = (await api("/api/settings")).values.discovery || {};
    await send("discovery", { users: now.users || [], networks: [...new Set([...(now.networks || []), guideDraft.network.trim()])] });
    guideDraft.network = "";
  };
  const addNetwork = () => attempt(storeNetwork);
  const community = field("community", { type: "password", placeholder: "public" });
  const storeCommunity = async () => {
    await send("snmp", { version: "2c", community: guideDraft.community || "public" });
    guideDraft.community = "";
    guideStore("guide.snmp", "1");
  };
  const saveCommunity = () => attempt(storeCommunity);
  const skip = async () => {
    const typed = [guideDraft.network.trim() ? storeNetwork : null, guideDraft.community ? storeCommunity : null].filter(Boolean);
    if (typed.length && window.confirm("Save what you have entered before closing the guide?")) {
      try {
        for (const store of typed) await store();
        me = await api("/api/me");
      } catch (e) { msg.textContent = e.message; return; }          // the guide stays, with what was typed
    }
    guideDraft.network = guideDraft.community = "";
    guideShow(false);
  };

  const done = [me.can_discover, guideStore("guide.snmp") === "1" || discovered.length > 0, discovered.length > 0, data.sites.length > 0, false];
  const next = done.indexOf(false) + 1;                             // its button stands out
  const kind = (n) => (n === next ? "primary" : "light");
  const step = (n, done, title, help, ...controls) => el("div", { class: "card-row" },
    el("span", { class: done ? "muted" : "" }, el("b", {}, done ? "✓" : `${n}.`), " ", el("span", {}, title)),
    el("span", { class: "muted" }, help), ...controls);

  return el("section", { class: "card stp-card" },
    el("div", { class: "card-head" }, el("h2", {}, "First steps to your first switch"), el("span", { class: "spacer" }),
      button("Skip the guide", skip)),
    step(1, done[0], "Add a network to scan", "The network the switches are managed in, for example 192.0.2.0/24.", network, button("Add network", addNetwork, kind(1))),
    step(2, done[1], "Set the SNMP access", "The SNMP v2c community of the switches (read access). SNMP must be on at the switch.", community, button("Save", saveCommunity, kind(2)), el("a", { class: "nlink", href: "#/baseline/snmp" }, "SNMPv3 …")),
    step(3, done[2], "Scan the network", "Every address of the network is asked; switches that answer are listed below.", me.can_discover ? button("Scan …", scanNetwork, kind(3)) : el("span", { class: "muted" }, "after step 1")),
    step(4, done[3], "Add a site", "The place the switches are in, for example a building or a truck.", button("New site …", () => newSite(), kind(4))),
    step(5, false, "Add your first switch", "Take one the scan found, or enter its address.",
      discovered.length && data.sites.length ? button("Choose found switches …", () => openPick(data.sites[0], discovered), kind(5)) : null,
      me.can_discover && data.sites.length ? button("Enter an address …", () => openManual(managed(data.sites)))
        : el("span", { class: "muted" }, me.can_discover ? "after step 4" : "after step 1")),
    msg);
}
