// Pure-logic check for the Graph tab layout. Run: node tests/frontend/graphLayout.test.mjs
import { buildGraph, createSimulation, radiusFor, nodeColor } from '../../snipesbot/web/static/js/graphLayout.js';

let failures = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok ? '' : '  ' + extra}`); if (!ok) failures++; };

const data = {
  users: [{ id: 'A', display: 'Ann' }, { id: 'B', display: 'Bob' }, { id: 'C', display: 'Cy' }, { id: 'D', display: 'Dee' }],
  row_totals: { A: 12, B: 1, C: 0, D: 0 },
  col_totals: { A: 0, B: 8, C: 1, D: 0 },
  cells: { A: { B: 8, C: 1 }, B: { A: 0, C: 0 } , },
};
const by0 = (gr, id) => gr.nodes.find((n) => n.id === id);
const g = buildGraph(data);
check('links built from cells', g.links.length === 2);
check('more involved = bigger bubble (snipes + times sniped)', g.nodes[0].r > g.nodes[1].r && g.nodes[1].r > g.nodes[2].r);
check('radius monotonic', radiusFor(100) > radiusFor(4) && radiusFor(0) === 5);
check('maxN is strongest link', g.maxN === 8);
check('a pure victim outsizes a one-snipe person', g.nodes[1].sniped === 8 && g.nodes[1].r > radiusFor(1));
check('role ratio: sniper 1, victim 0, idle 0.5', g.nodes[0].ratio === 1 && by0(g, 'C').ratio === 0 && by0(g, 'D').ratio === 0.5);
check('rank 0 is the busiest person', g.nodes.find((n) => n.rank === 0).id === 'A' && g.maxTotal === 12);
check('colour varies with role', nodeColor(g.nodes[0], g.maxTotal) !== nodeColor(by0(g, 'C'), g.maxTotal));
check('hide weak links', buildGraph(data, { minLink: 2 }).links.length === 1);
check('orphans can be hidden', buildGraph(data, { showOrphans: false }).nodes.length === 3);

const sim = createSimulation(g.nodes, g.links);
let ticks = 0;
while (!sim.settled && ticks < 5000) { sim.tick(); ticks++; }
check('simulation settles', sim.settled, `ticks=${ticks}`);
const by = Object.fromEntries(g.nodes.map((n) => [n.id, n]));
const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
check('no overlapping bubbles', g.nodes.every((a, i) => g.nodes.every((b, j) => j <= i || dist(a, b) >= a.r + b.r)));
const gap = (a, b) => dist(a, b) - a.r - b.r;   // edge-to-edge, since bubble size now depends on involvement
check('heavily-sniped pair sits closer than a lightly-sniped pair', gap(by.A, by.B) < gap(by.A, by.C), `${gap(by.A, by.B)} vs ${gap(by.A, by.C)}`);

const spreadOf = (sp) => { const gg = buildGraph(data); const ss = createSimulation(gg.nodes, gg.links, { spread: sp }); let t = 0; while (!ss.settled && t < 5000) { ss.tick(); t++; }
  const cx = gg.nodes.reduce((a, n) => a + n.x, 0) / gg.nodes.length, cy = gg.nodes.reduce((a, n) => a + n.y, 0) / gg.nodes.length;
  return Math.sqrt(gg.nodes.reduce((a, n) => a + (n.x - cx) ** 2 + (n.y - cy) ** 2, 0) / gg.nodes.length); };
check('Spread setting opens the layout up', spreadOf(300) > spreadOf(60));

const again = buildGraph(data); const sim2 = createSimulation(again.nodes, again.links);
for (let i = 0; i < ticks; i++) sim2.tick();
check('deterministic layout', again.nodes.every((n, i) => Math.abs(n.x - g.nodes[i].x) < 1e-9));

process.exit(failures ? 1 : 0);
