// Neighbors may report binary or garbled data as their name or port. Show something
// readable instead; the reported value stays available on hover, for debugging.
"use strict";

const HEX_ID = /^([0-9a-f]{2}:){3,}[0-9a-f]{2}$/i;     // MAC address or hex dump
const UNKNOWN = "Unknown device";

// mostly letters and digits of any script, and no replacement characters
function readable(s) {
  if (!s || s.includes("�") || HEX_ID.test(s)) return false;
  return (s.match(/[\p{L}\p{N}]/gu) || []).length * 2 >= [...s].length;
}

// "" stays "": nothing was reported
const deviceName = (s) => (!s ? "" : readable(s) ? s : UNKNOWN);

// like deviceName, but an address the server gave because there is no name stays as it is
const shownName = (s) => (/^([0-9a-f]{2}:){5}[0-9a-f]{2}( \+\d+)?$/i.test(s || "") ? s : deviceName(s));

// a client device in a list: its name, else "<maker> device", else its address
const clientName = (i) => readable(i.name) ? i.name : i.vendor ? `${i.vendor.split(",")[0].slice(0, 28)} device` : shownName(i.name) || UNKNOWN;

// the reported value with everything unusual written out, e.g. "ÿ"
const rawText = (s) => JSON.stringify(s || "").slice(1, -1)
  .replace(/[^\x20-\x7e]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);

// n: one neighbor of a port (a port may have several)
const neighbor = (n) => {
  if (!n) return "";
  return readable(n.sys_name) ? n.sys_name : !n.sys_name && readable(n.port_id) ? n.port_id : UNKNOWN;
};

function neighborPort(n) {
  if (!n) return "";
  // a port number ("1/0/12") beats the description, which holds whatever somebody typed on that port
  if (/^(\d+\/)+\d+$/.test(n.port_id || "")) return n.port_id;
  const text = [n.port_desc, n.port_id].find(readable);
  if (text) return text;
  const id = n.port_id || n.port_desc || "";
  return !id ? "" : HEX_ID.test(id) ? `ID ${id}` : "not readable";
}

// hover text, only where something was replaced
function neighborRaw(n) {
  if (!n) return "";
  const odd = [n.sys_name, n.port_desc, n.port_id].some((s) => s && !readable(s));
  return odd ? `Reported - name: ${rawText(n.sys_name)} | port ID: ${rawText(n.port_id)} | port description: ${rawText(n.port_desc)}` : "";
}
