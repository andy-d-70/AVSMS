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

// the reported value with everything unusual written out, e.g. "ÿ"
const rawText = (s) => JSON.stringify(s || "").slice(1, -1)
  .replace(/[^\x20-\x7e]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);

const neighbor = (p) => {
  const n = p.lldp;
  if (!n) return "";
  return readable(n.sys_name) ? n.sys_name : !n.sys_name && readable(n.port_id) ? n.port_id : UNKNOWN;
};

function neighborPort(p) {
  const n = p.lldp;
  if (!n) return "";
  const text = [n.port_desc, n.port_id].find(readable);
  if (text) return text;
  const id = n.port_id || n.port_desc || "";
  return !id ? "" : HEX_ID.test(id) ? `ID ${id}` : "not readable";
}

// hover text, only where something was replaced
function neighborRaw(p) {
  const n = p.lldp;
  if (!n) return "";
  const odd = [n.sys_name, n.port_desc, n.port_id].some((s) => s && !readable(s));
  return odd ? `Reported - name: ${rawText(n.sys_name)} | port ID: ${rawText(n.port_id)} | port description: ${rawText(n.port_desc)}` : "";
}
