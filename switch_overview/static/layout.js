// Default arrangement of the map, in tiers: the core on top, below it the switches that
// hang off it, and so on; switches with nothing behind them are stacked in columns.
"use strict";

// a column leaves room on its left for the line that runs down it
// wall: switches linked to both cores, side by side; their rows are shifted by half a box, so the lines pass between
const TIER = { gap: 40, level: 150, row: 74, lane: 76, dualLevel: 190, wallGap: 70, wallRow: 120, wallPer: 8 };

function neighbourSets(ids, links) {
  const near = new Map(ids.map((id) => [id, new Set()]));
  for (const l of links) {
    if (l.a !== l.b && near.has(l.a) && near.has(l.b)) { near.get(l.a).add(l.b); near.get(l.b).add(l.a); }
  }
  return near;
}

// steps from the start(s) to everything reachable, nearest first
function stepsFrom(near, starts) {
  const dist = new Map(starts.map((id) => [id, 0])), queue = [...starts];
  for (const id of queue) {
    for (const other of near.get(id)) if (!dist.has(other)) { dist.set(other, dist.get(id) + 1); queue.push(other); }
  }
  return dist;
}

const DEFAULT_PRIORITY = 32768;
let rstpPriority = new Map();       // switch id -> RSTP bridge priority, set by the map

// the core of a connected group. Said by spanning tree where priorities were lowered (the
// lowest, and a second one up to 8192); else guessed from the cabling: the switch nearest to
// all others, and its twin if one linked to it serves at least half of the same switches.
function coreOf(group, near) {
  const set = group.filter((id) => rstpPriority.get(id) < DEFAULT_PRIORITY)
    .sort((a, b) => rstpPriority.get(a) - rstpPriority.get(b) || near.get(b).size - near.get(a).size || a.localeCompare(b));
  if (set.length) return set.slice(0, set.length > 1 && rstpPriority.get(set[1]) <= 8192 ? 2 : 1);
  const far = new Map(group.map((id) => [id, [...stepsFrom(near, [id]).values()].reduce((a, b) => a + b, 0)]));
  const order = (a, b) => far.get(a) - far.get(b) || near.get(b).size - near.get(a).size || a.localeCompare(b);
  const first = [...group].sort(order)[0];
  const shared = (id) => [...near.get(id)].filter((x) => near.get(first).has(x)).length;
  const twin = [...near.get(first)].filter((id) => shared(id) >= Math.max(2, (near.get(first).size - 1) / 2)).sort(order)[0];
  return twin ? [first, twin] : [first];
}

// one connected group as a tree below its core
function treeOf(group, near) {
  const cores = coreOf(group, near), dist = stepsFrom(near, cores);
  const kids = new Map(group.map((id) => [id, []])), parent = new Map(), top = [];
  for (const [id, d] of dist) {
    if (!d) continue;
    if (d === 1) { top.push(id); parent.set(id, cores.find((c) => near.get(c).has(id))); continue; }
    const above = [...near.get(id)].filter((x) => dist.get(x) === d - 1)
      .sort((a, b) => kids.get(a).length - kids.get(b).length || a.localeCompare(b));
    kids.get(above[0]).push(id);
    parent.set(id, above[0]);
  }
  const dual = new Set(cores.length === 2 ? top.filter((id) => cores.every((c) => near.get(c).has(id))) : []);
  return { cores, top, kids, parent, dist, dual };
}

// A box of one group: positions of the centres, relative to its top left corner.
function boxOf(tree, perSwitch, sortKey, columns) {
  const W = MAP.w, H = MAP.h;
  const devicesOf = (id) => (perSwitch.get(id) || []);
  const isLeaf = (id) => !tree.kids.get(id).length && !devicesOf(id).length;
  const rail = new Map();                      // switch in a column -> the switch above it

  const deviceBox = (list) => {
    const pos = {};
    list.forEach((d, i) => { pos[d.id] = [60 + (i % 2) * 116, 20 + Math.floor(i / 2) * 36]; });
    return { w: 236, h: Math.ceil(list.length / 2) * 36 + 8, pos };
  };
  // switches with nothing behind them: filled column by column
  const stack = (ids, above) => {
    const cols = Math.min(columns, ids.length), rows = Math.ceil(ids.length / cols), pos = {};
    ids.forEach((id, i) => {
      pos[id] = [Math.floor(i / rows) * (W + TIER.lane) + TIER.lane + W / 2, (i % rows) * TIER.row + H / 2];
      rail.set(id, above);
    });
    return { w: cols * (W + TIER.lane), h: rows * TIER.row, pos };
  };
  // switches linked to both cores never go into a column: each of their two links is to be seen
  const wall = (ids) => {
    const step = W + TIER.wallGap, per = Math.min(TIER.wallPer, ids.length), rows = Math.ceil(ids.length / per), pos = {};
    ids.forEach((id, i) => { pos[id] = [(i % per) * step + (Math.floor(i / per) % 2) * step / 2 + W / 2, Math.floor(i / per) * TIER.wallRow + H / 2]; });
    return { w: per * step - TIER.wallGap + (rows > 1 ? step / 2 : 0), h: (rows - 1) * TIER.wallRow + H, pos };
  };
  const row = (boxes) => {
    const pos = {};
    let x = 0;
    for (const b of boxes) {
      for (const [id, p] of Object.entries(b.pos)) pos[id] = [p[0] + x, p[1]];
      x += b.w + TIER.gap;
    }
    return { w: Math.max(0, x - TIER.gap), h: Math.max(0, ...boxes.map((b) => b.h)), pos };
  };
  // heads side by side, centred above everything that hangs off them
  const under = (heads, below, level = TIER.level) => {
    const headsWidth = heads.length * W + (heads.length - 1) * 80, w = Math.max(headsWidth, below.w), pos = {};
    heads.forEach((id, i) => { pos[id] = [(w - headsWidth) / 2 + i * (W + 80) + W / 2, H / 2]; });
    for (const [id, p] of Object.entries(below.pos)) pos[id] = [p[0] + (w - below.w) / 2, p[1] + level];
    return { w, h: below.h ? level + below.h : H, pos };
  };
  const childrenOf = (list, above) => {
    const sorted = [...list].sort((a, b) => sortKey(a).localeCompare(sortKey(b), undefined, { numeric: true }));
    const leaves = sorted.filter((id) => isLeaf(id) && !tree.dual.has(id)), both = sorted.filter((id) => isLeaf(id) && tree.dual.has(id)), boxes = sorted.filter((id) => !isLeaf(id)).map(branch);
    // a few leaves beside branches sit in their row; otherwise they are stacked in columns
    if (leaves.length) boxes.splice(Math.ceil(boxes.length / 2), 0, stack(leaves, above));
    if (both.length) boxes.splice(Math.ceil(boxes.length / 2), 0, wall(both));
    return boxes;
  };
  function branch(id) {
    const boxes = childrenOf(tree.kids.get(id), id);
    if (devicesOf(id).length) boxes.push(deviceBox(devicesOf(id)));
    return under([id], row(boxes));
  }
  // a handful directly below the core stays in one row, also if nothing hangs off them
  const boxes = tree.top.length <= 8 && tree.top.every(isLeaf)
    ? [...tree.top].sort((a, b) => sortKey(a).localeCompare(sortKey(b), undefined, { numeric: true }))
      .map((id) => ({ w: W, h: H, pos: { [id]: [W / 2, H / 2] } }))
    : childrenOf(tree.top, tree.cores[0]);
  for (const core of tree.cores) if (devicesOf(core).length) boxes.push(deviceBox(devicesOf(core)));
  return { ...under(tree.cores, row(boxes), tree.dual.size ? TIER.dualLevel : TIER.level), rail };
}

// boxes left to right, a new row when the width is used up
function shelve(boxes, width, air = 0) {
  const pos = {};
  let x = 0, y = 0, tall = 0, wide = 0;
  for (const b of boxes) {
    if (x && x + b.w > width) { x = 0; y += tall + 130 + air; tall = 0; }
    for (const [id, p] of Object.entries(b.pos)) pos[id] = [p[0] + x, p[1] + y];
    x += b.w; wide = Math.max(wide, x); x += 120 + air; tall = Math.max(tall, b.h);
  }
  return { w: wide, h: y + tall, pos };
}

// One row above everything for routers and firewalls, each as near as possible to what it is linked to
// (without a link: above the cores).
function routersOnTop(layout, routers, links) {
  const { pos, tier, dual } = layout, ids = Object.keys(pos);
  const mean = (list) => list.reduce((sum, id) => sum + pos[id][0], 0) / list.length;
  const cores = ids.filter((id) => tier.get(id) === 0), top = Math.min(...ids.map((id) => pos[id][1]));
  const wanted = routers.map((r) => {
    const linked = [...new Set(links.filter((l) => l.a === r.id || l.b === r.id).map((l) => (l.a === r.id ? l.b : l.a)))].filter((id) => pos[id]);
    const both = linked.filter((id) => tier.get(id) === 0);
    if (both.length === 2) dual.set(r.id, both);
    return { id: r.id, name: r.name, x: mean(linked.length ? linked : cores.length ? cores : ids) };
  }).sort((a, b) => a.x - b.x || a.name.localeCompare(b.name, undefined, { numeric: true }));
  const step = MAP.w + 60, centre = wanted.reduce((sum, r) => sum + r.x, 0) / wanted.length;
  wanted.forEach((r, i) => { pos[r.id] = [Math.round(centre + (i - (wanted.length - 1) / 2) * step), Math.round(top - 180)]; });
  return layout;
}

// -> { pos: {id: [x, y]}, rail: Map(switch -> switch above), tier: Map(id -> 0 core, 1 distribution), dual: Map(switch -> its two cores) }
// aspect = width / height of the screen: the number of columns is chosen so that all fits largest.
function tierLayout(nodes, links, devices, aspect) {
  const routers = new Set(nodes.filter((n) => n.kind === "router").map((n) => n.id));
  if (routers.size && routers.size < nodes.length) {        // routers and firewalls take no part in the tiers
    const rest = tierLayout(nodes.filter((n) => !routers.has(n.id)), links.filter((l) => !routers.has(l.a) && !routers.has(l.b)), devices, aspect);
    return routersOnTop(rest, nodes.filter((n) => routers.has(n.id)), links);
  }
  const near = neighbourSets(nodes.map((n) => n.id), links);
  const perSwitch = new Map();
  for (const d of devices) perSwitch.set(d.switch, [...(perSwitch.get(d.switch) || []), d]);
  const about = new Map(nodes.map((n) => [n.id, `${n.site_id} ${n.name}`]));
  const siteOf = new Map(nodes.map((n) => [n.id, n.site_id]));
  const seen = new Set(), trees = [], alone = [], tier = new Map();
  for (const n of nodes) {
    if (seen.has(n.id)) continue;
    const group = [...stepsFrom(near, [n.id]).keys()];
    group.forEach((id) => seen.add(id));
    if (group.length === 1 && !perSwitch.has(n.id)) { alone.push(n.id); continue; }
    const tree = treeOf(group, near);
    if (group.length > 2) {
      for (const id of tree.cores) tier.set(id, 0);
      const row = tree.top.length <= 8 && tree.top.every((id) => !tree.kids.get(id).length);
      for (const id of tree.top) if (row || tree.kids.get(id).length) tier.set(id, 1);
    }
    trees.push(tree);
  }
  trees.sort((a, b) => b.dist.size - a.dist.size);
  // Islands: what is linked together, or shares a site, is kept together, so that the frames
  // of sites with no link between them never run into each other.
  const islands = [];
  for (const part of [...trees.map((tree) => ({ tree, ids: [...tree.dist.keys()] })), ...alone.map((id) => ({ ids: [id] }))]) {
    const sites = new Set(part.ids.map((id) => siteOf.get(id)));
    const island = { sites, trees: part.tree ? [part.tree] : [], alone: part.tree ? [] : part.ids, size: part.ids.length };
    for (let i = islands.length - 1; i >= 0; i--) {
      if (![...islands[i].sites].some((x) => sites.has(x))) continue;
      const [other] = islands.splice(i, 1);
      other.sites.forEach((x) => sites.add(x));
      island.trees.push(...other.trees); island.alone.push(...other.alone); island.size += other.size;
    }
    islands.push(island);
  }
  islands.sort((a, b) => b.size - a.size);
  const area = (boxes) => boxes.reduce((sum, b) => sum + b.w * b.h, 0);
  const islandBox = (island, columns, rail) => {
    const boxes = island.trees.map((t) => boxOf(t, perSwitch, (id) => about.get(id), columns));
    boxes.forEach((b) => b.rail.forEach((above, child) => rail.set(child, above)));
    if (island.alone.length) {                   // without any link: a grid below the rest
      const wide = Math.max(...boxes.map((b) => b.w), 0);
      const per = Math.max(1, Math.ceil(Math.sqrt(island.alone.length * aspect / 2.6)), Math.floor(wide / (MAP.w + 30))), pos = {};
      island.alone.sort((a, b) => about.get(a).localeCompare(about.get(b), undefined, { numeric: true }))
        .forEach((id, i) => { pos[id] = [(i % per) * (MAP.w + 30) + MAP.w / 2, Math.floor(i / per) * TIER.row + MAP.h / 2]; });
      boxes.push({ w: Math.min(per, island.alone.length) * (MAP.w + 30), h: Math.ceil(island.alone.length / per) * TIER.row, pos });
    }
    return shelve(boxes, Math.max(...boxes.map((b) => b.w), Math.sqrt(area(boxes) * aspect)));
  };

  let best = null;
  for (let columns = 1; columns <= 8; columns++) {
    const rail = new Map();
    const boxes = islands.map((island) => islandBox(island, columns, rail));
    const all = shelve(boxes, Math.max(...boxes.map((b) => b.w), Math.sqrt(area(boxes) * aspect * 1.4), 1000), 150);
    const scale = Math.min(aspect / (all.w || 1), 1 / (all.h || 1));
    if (!best || scale > best.scale * 1.02) best = { scale, pos: all.pos, rail };
  }
  const pos = {};
  for (const [id, [x, y]] of Object.entries(best ? best.pos : {})) pos[id] = [Math.round(x), Math.round(y)];
  return { pos, rail: best ? best.rail : new Map(), tier, dual: new Map(trees.flatMap((t) => [...t.dual].map((id) => [id, t.cores]))) };
}
