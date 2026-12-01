// Pure-logic check for the Graph tab layout. Run: node tests/frontend/graphLayout.test.mjs
import { buildGraph, createSimulation, radiusFor } from '../../snipesbot/web/static/js/graphLayout.js';

let failures = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok ? '' : '  ' + extra}`); if (!ok) failures++; };

const data = {
  users: [{ id: 'A', display: 'Ann' }, { id: 'B', display: 'Bob' }, { id: 'C', display: 'Cy' }, { id: 'D', display: 'Dee' }],
  row_totals: { A: 9, B: 1, C: 0, D: 0 },
  col_totals: { A: 0, B: 8, C: 1, D: 0 },
  cells: { A: { B: 8, C: 1 }, B: { A: 0, C: 0 } , },
};
const g = buildGraph(data);
check('links built from cells', g.links.length === 2);
check('bigger sniper = bigger bubble', g.nodes[0].r > g.nodes[1].r && g.nodes[1].r > g.nodes[2].r);
check('radius monotonic', radiusFor(100) > radiusFor(4) && radiusFor(0) === 5);
check('maxN is strongest link', g.maxN === 8);
check('hide weak links', buildGraph(data, { minLink: 2 }).links.length === 1);
check('orphans can be hidden', buildGraph(data, { showOrphans: false }).nodes.length === 3);

const sim = createSimulation(g.nodes, g.links);
let ticks = 0;
while (!sim.settled && ticks < 5000) { sim.tick(); ticks++; }
check('simulation settles', sim.settled, `ticks=${ticks}`);
const by = Object.fromEntries(g.nodes.map((n) => [n.id, n]));
const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
check('no overlapping bubbles', g.nodes.every((a, i) => g.nodes.every((b, j) => j <= i || dist(a, b) >= a.r + b.r)));
check('heavily-sniped pair sits closer than a lightly-sniped pair', dist(by.A, by.B) < dist(by.A, by.C), `${dist(by.A, by.B)} vs ${dist(by.A, by.C)}`);

const again = buildGraph(data); const sim2 = createSimulation(again.nodes, again.links);
for (let i = 0; i < ticks; i++) sim2.tick();
check('deterministic layout', again.nodes.every((n, i) => Math.abs(n.x - g.nodes[i].x) < 1e-9));

process.exit(failures ? 1 : 0);
