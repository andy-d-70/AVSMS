// Default arrangement of the map, in tiers: the core on top, below it the switches that
// hang off it, and so on; switches with nothing behind them are stacked in columns.
"use strict";

// a column leaves room on its left for the line that runs down it
// wall: switches linked to both cores, side by side; their rows are shifted by half a box, so the lines pass between
const TIER = { gap: 40, level: 150, row: 88, lane: 76, dualLevel: 250, near: 24, siteGap: 90, wallRow: 120, wallPer: 8 };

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
let routerIds = new Set();          // routers and firewalls of the arranged map: never taken for the core

// routers that sit between switches: without them, what they link would fall apart. They get their own level
// (core, router, switches behind it); every other router stays in the row on top.
function transitRouters(nodes, links) {
  const routers = new Set(nodes.filter((n) => n.kind === "router").map((n) => n.id));
  const near = neighbourSets(nodes.filter((n) => !routers.has(n.id)).map((n) => n.id), links);
  const part = new Map();
  for (const id of near.keys()) if (!part.has(id)) for (const other of stepsFrom(near, [id]).keys()) part.set(other, id);
  const touches = new Map([...routers].map((r) => [r, new Set()]));
  for (const l of links) {
    for (const [r, other] of [[l.a, l.b], [l.b, l.a]]) if (routers.has(r) && part.has(other)) touches.get(r).add(part.get(other));
  }
  return new Set([...routers].filter((r) => touches.get(r).size > 1));
}

// the core of a connected group. Said by spanning tree where priorities were lowered (the
// lowest, and a second one up to 8192); else guessed from the cabling: the switch nearest to
// all others, and its twin if one linked to it serves at least half of the same switches.
function coreOf(all, near) {
  const switches = all.filter((id) => !routerIds.has(id)), group = switches.length ? switches : all;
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
function boxOf(tree, perSwitch, sortKey, columns, siteOf) {
  const W = MAP.w, H = MAP.h;
  const bySite = (a, b) => sortKey(a).localeCompare(sortKey(b), undefined, { numeric: true });
  const between = (a, b) => (a === b ? TIER.near : TIER.siteGap);        // one site stands together, sites apart
  // sorted ids cut where the site changes
  const sites = (ids) => ids.reduce((groups, id) => {
    const last = groups[groups.length - 1];
    if (last && siteOf(last[0]) === siteOf(id)) last.push(id); else groups.push([id]);
    return groups;
  }, []);
  const ofSite = (box, first, last = first) => ({ ...box, first: siteOf(first), last: siteOf(last), key: sortKey(first) });
  const devicesOf = (id) => (perSwitch.get(id) || []);
  const isLeaf = (id) => !tree.kids.get(id).length && !devicesOf(id).length;
  const rail = new Map();                      // switch in a column -> the switch above it

  const deviceBox = (list) => {
    const pos = {};
    list.forEach((d, i) => { pos[d.id] = [60 + (i % 2) * 116, 20 + Math.floor(i / 2) * 44]; });
    return { w: 236, h: Math.ceil(list.length / 2) * 44 + 8, pos };
  };
  // switches with nothing behind them: filled column by column
  const stack = (ids, above) => {
    const cols = Math.min(columns, ids.length), rows = Math.ceil(ids.length / cols), pos = {};
    ids.forEach((id, i) => {
      pos[id] = [Math.floor(i / rows) * (W + TIER.lane) + TIER.lane + W / 2, (i % rows) * TIER.row + H / 2];
      rail.set(id, above);
    });
    return ofSite({ w: cols * (W + TIER.lane), h: rows * TIER.row, pos }, ids[0], ids[ids.length - 1]);
  };
  // switches linked to both cores never go into a column: each of their two links is to be seen
  const wall = (ids) => {
    const per = TIER.wallPer, lines = [[]];
    for (const group of sites(ids)) {                 // a site is not cut in two where a line can hold it
      if (lines[lines.length - 1].length && group.length <= per && lines[lines.length - 1].length + group.length > per) lines.push([]);
      for (const id of group) {
        if (lines[lines.length - 1].length === per) lines.push([]);
        lines[lines.length - 1].push(id);
      }
    }
    const pos = {};
    let wide = 0;
    lines.forEach((line, row) => {
      let x = (row % 2) * (W + TIER.near) / 2;        // shifted, so the lines to it pass between the ones above
      line.forEach((id, i) => {
        if (i) x += between(siteOf(line[i - 1]), siteOf(id));
        pos[id] = [x + W / 2, row * TIER.wallRow + H / 2];
        x += W;
      });
      wide = Math.max(wide, x);
    });
    return ofSite({ w: wide, h: (lines.length - 1) * TIER.wallRow + H, pos }, ids[0], ids[ids.length - 1]);
  };
  const row = (boxes) => {
    const pos = {};
    let x = 0;
    boxes.forEach((b, i) => {
      if (i) x += b.first === undefined || boxes[i - 1].last === undefined ? TIER.gap : between(boxes[i - 1].last, b.first);
      for (const [id, p] of Object.entries(b.pos)) pos[id] = [p[0] + x, p[1]];
      x += b.w;
    });
    return { w: x, h: Math.max(0, ...boxes.map((b) => b.h)), pos };
  };
  // heads side by side, centred above everything that hangs off them
  const under = (heads, below, level = TIER.level) => {
    const headsWidth = heads.length * W + (heads.length - 1) * 80, w = Math.max(headsWidth, below.w), pos = {};
    heads.forEach((id, i) => { pos[id] = [(w - headsWidth) / 2 + i * (W + 80) + W / 2, H / 2]; });
    for (const [id, p] of Object.entries(below.pos)) pos[id] = [p[0] + (w - below.w) / 2, p[1] + level];
    return { w, h: below.h ? level + below.h : H, pos };
  };
  const childrenOf = (list, above) => {
    const sorted = [...list].sort(bySite);
    const leaves = sorted.filter((id) => isLeaf(id) && !tree.dual.has(id)), both = sorted.filter((id) => isLeaf(id) && tree.dual.has(id));
    const boxes = sorted.filter((id) => !isLeaf(id)).map(branch);
    // few enough: a block per site, so that it stands beside the rest of its site; otherwise one block of all
    const blocks = (ids, make) => (ids.length > TIER.wallPer ? [make(ids)] : sites(ids).map(make));
    const own = [...(leaves.length ? blocks(leaves, (ids) => stack(ids, above)) : []), ...(both.length ? blocks(both, wall) : [])];
    return [...boxes, ...own].sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true }));
  };
  function branch(id) {
    const boxes = childrenOf(tree.kids.get(id), id);
    if (devicesOf(id).length) boxes.push(deviceBox(devicesOf(id)));
    return ofSite(under([id], row(boxes)), id);
  }
  // a handful directly below the core stays in one row, also if nothing hangs off them
  const boxes = tree.top.length <= 8 && tree.top.every(isLeaf)
    ? [...tree.top].sort(bySite).map((id) => ofSite({ w: W, h: H, pos: { [id]: [W / 2, H / 2] } }, id))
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

// {switch: sort key}: by site; sites that share a switch follow each other, with that switch at the side
// where its other site is.
function siteOrder(nodes) {
  const idOf = new Map(nodes.map((n) => [n.site_name, n.site_id]));
  const share = new Map(nodes.map((n) => [n.site_id, new Set()]));
  for (const n of nodes) {
    for (const other of (n.also || []).map((label) => idOf.get(label)).filter((s) => s && s !== n.site_id)) {
      share.get(n.site_id).add(other);
      share.get(other).add(n.site_id);
    }
  }
  const rank = new Map();
  const visit = (site) => {
    if (rank.has(site)) return;
    rank.set(site, rank.size);
    [...share.get(site)].sort().forEach(visit);
  };
  [...share.keys()].sort().forEach(visit);
  return new Map(nodes.map((n) => {
    const others = (n.also || []).map((label) => rank.get(idOf.get(label))).filter((r) => r !== undefined && r !== rank.get(n.site_id));
    const side = !others.length ? 1 : Math.min(...others) < rank.get(n.site_id) ? 0 : 2;
    return [n.id, `${String(rank.get(n.site_id)).padStart(5, "0")} ${side} ${n.name}`];
  }));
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
  routerIds = new Set(nodes.filter((n) => n.kind === "router").map((n) => n.id));
  const transit = transitRouters(nodes, links);
  const top = new Set([...routerIds].filter((id) => !transit.has(id)));
  if (top.size && top.size < nodes.length) {        // routers with nothing behind them take no part in the tiers
    const rest = tierLayout(nodes.filter((n) => !top.has(n.id)), links.filter((l) => !top.has(l.a) && !top.has(l.b)), devices, aspect);
    return routersOnTop(rest, nodes.filter((n) => top.has(n.id)), links);
  }
  const near = neighbourSets(nodes.map((n) => n.id), links);
  const perSwitch = new Map();
  for (const d of devices) perSwitch.set(d.switch, [...(perSwitch.get(d.switch) || []), d]);
  const siteOf = new Map(nodes.map((n) => [n.id, n.site_id]));
  const about = siteOrder(nodes);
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
    const boxes = island.trees.map((t) => boxOf(t, perSwitch, (id) => about.get(id), columns, (id) => siteOf.get(id)));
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
