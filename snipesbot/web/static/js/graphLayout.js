// Graph data + force layout for the Graph tab. Pure: no DOM, no randomness, so it
// can be unit-tested in Node and always settles into the same picture.

/** Bubble radius from total involvement (snipes made + times sniped). sqrt keeps a 100-snipe person from swallowing the page. */
export const radiusFor = (total) => 5 + 1.8 * Math.sqrt(Math.max(0, total));

/** 0 = only ever sniped (blue) ... 1 = only ever sniping (orange). Nobody involved = 0.5. */
export const roleRatio = (snipes, sniped) => (snipes + sniped > 0 ? snipes / (snipes + sniped) : 0.5);

/**
 * Node colour: hue shows the role (blue victim -> purple balanced -> orange sniper),
 * lightness shows how involved the person is (busy = bright, quiet = dim).
 * `a` is alpha. Needs node.ratio / node.total and the graph's maxTotal.
 */
export function nodeColor(n, maxTotal, a = 1, boost = 0) {
  const t = Math.sqrt(n.total / Math.max(1, maxTotal));
  const hue = (210 + n.ratio * 175) % 360;
  return `hsla(${hue.toFixed(0)},${(62 + 22 * t).toFixed(0)}%,${(34 + 30 * t + boost).toFixed(0)}%,${a})`;
}

/**
 * Turn a /matrix/<view> response into nodes and directed links.
 *   node: { id, name, snipes, sniped, total, ratio, rank, r, x, y, vx, vy, fx, fy, out[], in[], neighbors:Set }
 *   link: { source, target, n }   (source sniped target n times)
 * Links below `minLink` are dropped; people left with no links are "orphans" and can be hidden.
 */
export function buildGraph(data, { minLink = 1, showOrphans = true } = {}) {
  const byId = new Map();
  (data.users || []).forEach((u) => {
    const snipes = Math.max(0, Number(data.row_totals?.[u.id]) || 0);
    const sniped = Math.max(0, Number(data.col_totals?.[u.id]) || 0);
    byId.set(u.id, {
      id: u.id, name: u.display || u.id, snipes, sniped, total: snipes + sniped,
      ratio: roleRatio(snipes, sniped), rank: 0, r: radiusFor(snipes + sniped),
      x: 0, y: 0, vx: 0, vy: 0, fx: null, fy: null, out: [], in: [], neighbors: new Set(),
    });
  });

  const links = [];
  for (const [s, row] of Object.entries(data.cells || {})) {
    for (const [t, raw] of Object.entries(row || {})) {
      const n = Number(raw);
      const a = byId.get(s), b = byId.get(t);
      if (!a || !b || a === b || !(n > 0) || n < minLink) continue;
      links.push({ source: a, target: b, n });
      a.out.push({ node: b, n });
      b.in.push({ node: a, n });
      a.neighbors.add(b.id);
      b.neighbors.add(a.id);
    }
  }
  for (const node of byId.values()) {
    node.out.sort((p, q) => q.n - p.n);
    node.in.sort((p, q) => q.n - p.n);
  }

  let nodes = [...byId.values()];
  if (!showOrphans) nodes = nodes.filter((n) => n.neighbors.size > 0);
  const maxN = links.reduce((m, l) => Math.max(m, l.n), 1);
  const maxTotal = nodes.reduce((m, n) => Math.max(m, n.total), 1);
  [...nodes].sort((p, q) => q.total - p.total).forEach((n, i) => { n.rank = i; });

  // Deterministic sunflower spiral: the server sends people biggest-first, so the big
  // bubbles start in the middle and the physics only has to tidy up.
  nodes.forEach((n, i) => {
    const angle = i * 2.399963229728653;
    const dist = 38 * Math.sqrt(i + 0.5);
    n.x = Math.cos(angle) * dist;
    n.y = Math.sin(angle) * dist;
  });
  return { nodes, links, maxN, maxTotal };
}

/**
 * A small force simulation (O(n^2), fine for a friend group):
 *   - every bubble repels every other one
 *   - each connection is a spring; the more snipes between two people, the shorter and
 *     stiffer it is, so frequent sniper/victim pairs end up clustered together
 *   - gravity pulls everyone gently toward the middle
 *   - bubbles can't overlap
 * Call tick() once per frame. It cools down on its own; reheat() wakes it up.
 */
export function createSimulation(nodes, links, { gravity = 0.03, spread = 180 } = {}) {
  const ALPHA_MIN = 0.004, ALPHA_DECAY = 0.99, VELOCITY_DECAY = 0.62;
    let alpha = 1;
  let g = gravity;
  let repel = spread;              // how hard bubbles push each other apart (the "Spread" slider)

  // One spring per pair of people, weighted by snipes in both directions.
  const pairs = new Map();
  for (const l of links) {
    const [a, b] = l.source.id < l.target.id ? [l.source, l.target] : [l.target, l.source];
    const key = `${a.id}\u0000${b.id}`;
    const p = pairs.get(key) || { a, b, w: 0 };
    p.w += l.n;
    pairs.set(key, p);
  }
  const springs = [...pairs.values()];
  // Links worth keeping visible: bubbles that land on top of one get nudged off it.
  const lanes = links.filter((l) => l.n >= 2);

  function tick() {
    const n = nodes.length;
    const range = 160 + 2.2 * repel;
    // repulsion
    for (let i = 0; i < n; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < n; j++) {
        const b = nodes[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) { dx = (i - j) * 0.5 || 0.5; dy = 0.5; d2 = dx * dx + dy * dy; }
        const d = Math.sqrt(d2);
        if (d > range) continue;                       // finite reach: far-off bubbles stop pushing, so gravity can hold them
        const f = (alpha * repel * (1 + 0.012 * a.r * b.r) * (1 - d / range)) / Math.max(d, 30);
        const fx = (dx / d) * f, fy = (dy / d) * f;
        a.vx -= fx; a.vy -= fy;
        b.vx += fx; b.vy += fy;
      }
    }
    // springs
    for (const { a, b, w } of springs) {
      const dx = b.x - a.x, dy = b.y - a.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const rest = a.r + b.r + 70 + 150 / (1 + Math.log2(1 + w));
      const k = 0.03 + 0.12 * (Math.min(w, 12) / 12);
      const f = ((d - rest) / d) * k * alpha;
      a.vx += dx * f; a.vy += dy * f;
      b.vx -= dx * f; b.vy -= dy * f;
    }
    // keep strong paths clear: push other bubbles off the line between two people
    for (const l of lanes) {
      const ax = l.source.x, ay = l.source.y, dx = l.target.x - ax, dy = l.target.y - ay;
      const L2 = dx * dx + dy * dy;
      if (L2 < 1) continue;
      for (const c of nodes) {
        if (c === l.source || c === l.target) continue;
        const u = Math.max(0, Math.min(1, ((c.x - ax) * dx + (c.y - ay) * dy) / L2));
        let ox = c.x - (ax + u * dx), oy = c.y - (ay + u * dy);
        let od = Math.sqrt(ox * ox + oy * oy);
        const clear = c.r + 14;
        if (od >= clear) continue;
        if (od < 0.01) { const L = Math.sqrt(L2); ox = -dy / L; oy = dx / L; od = 1; }   // dead centre: step sideways
        const push = ((clear - od) / od) * 0.5 * alpha;
        c.vx += ox * push; c.vy += oy * push;
      }
    }
    // gravity
    let core = 0;                                      // how far the linked cluster reaches from the middle
    for (const a of nodes) {
      if (!a.neighbors.size) continue;
      a.vx -= a.x * g * alpha; a.vy -= a.y * g * alpha;
      core = Math.max(core, Math.hypot(a.x, a.y) + a.r);
    }
    const ring = core + 70;                            // people with no links settle on a halo around it
    for (const a of nodes) {
      if (a.neighbors.size) continue;
      const d = Math.hypot(a.x, a.y) || 1;
      const pull = ((ring - d) / d) * 0.12 * alpha;
      a.vx += a.x * pull; a.vy += a.y * pull;
    }
    // integrate
    for (const a of nodes) {
      if (a.fx != null) { a.x = a.fx; a.y = a.fy; a.vx = a.vy = 0; continue; }
      a.vx *= VELOCITY_DECAY; a.vy *= VELOCITY_DECAY;
      a.x += a.vx; a.y += a.vy;
    }
    // no overlapping bubbles (hard constraint, not scaled by alpha)
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const a = nodes[i], b = nodes[j];
        const dx = b.x - a.x, dy = b.y - a.y;
        const d = Math.sqrt(dx * dx + dy * dy) || 0.01;
        const min = a.r + b.r + 18;
        if (d >= min) continue;
        const push = ((min - d) / d) * 0.5;
        const aFixed = a.fx != null, bFixed = b.fx != null;
        if (!aFixed) { a.x -= dx * push * (bFixed ? 2 : 1); a.y -= dy * push * (bFixed ? 2 : 1); }
        if (!bFixed) { b.x += dx * push * (aFixed ? 2 : 1); b.y += dy * push * (aFixed ? 2 : 1); }
      }
    }
    alpha *= ALPHA_DECAY;
  }

  return {
    tick,
    reheat(to = 0.4) { alpha = Math.max(alpha, to); },
    setGravity(v) { g = v; },
    setSpread(v) { repel = v; },
    get alpha() { return alpha; },
    get settled() { return alpha < ALPHA_MIN; },
  };
}
