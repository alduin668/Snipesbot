import { api } from '../api.js';
import { el, empty, render } from '../dom.js';
import { buildGraph, createSimulation, nodeColor } from '../graphLayout.js';
import { createSeasonSelect, seasonQuery } from '../seasons.js';

const SOURCES = [['true', 'True'], ['coded', 'Coded']];
const LABELS_ALWAYS = 12;   // this many busiest people keep their name visible at any zoom
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

export function mount(panel) {
  let source = 'true', data = null, graph = { nodes: [], links: [], maxN: 1, maxTotal: 1 };
  let sim = createSimulation([], []);
  let minLink = 1, showOrphans = true, gravity = 0.03, spread = 180;
  let view = { x: 0, y: 0, k: 1 }, userMoved = false;
  let hover = null, hoverEdge = null, selected = null, drag = null, pan = null;
  let raf = null, dirty = true, size = { w: 800, h: 500, dpr: 1 };

  // ---------- controls ----------
  const subtabs = SOURCES.map(([v, label]) => el('button', {
    type: 'button', class: 'matrix-subtab-btn' + (v === source ? ' active' : ''), text: label,
    onclick: () => { source = v; subtabs.forEach((t, i) => t.classList.toggle('active', SOURCES[i][0] === v)); load(); },
  }));
  const minOut = el('span', { text: '1' });
  const minSlider = el('input', { type: 'range', min: '1', max: '1', value: '1', step: '1' });
  const gravSlider = el('input', { type: 'range', min: '0', max: '100', value: String(gravity * 1000), step: '5' });
  const spreadSlider = el('input', { type: 'range', min: '30', max: '400', value: String(spread), step: '10' });
  const orphanBox = el('input', { type: 'checkbox' });
  orphanBox.checked = true;
  const summary = el('div', { class: 'review-mode-label', style: 'margin-top:8px' });
  const picker = createSeasonSelect({ onChange: () => { userMoved = false; load(); } });
  panel.append(
    el('div', { class: 'review-controls' },
      picker.el,
      el('div', { class: 'matrix-subtabs' }, ...subtabs),
      el('label', { class: 'review-mode-label' }, 'Hide links under ', minOut, ' ', minSlider),
      el('label', { class: 'review-mode-label' }, 'Gravity ', gravSlider),
      el('label', { class: 'review-mode-label' }, 'Spread ', spreadSlider),
      el('label', { class: 'review-mode-label' }, orphanBox, ' Show people with no links'),
      el('button', { type: 'button', class: 'btn', text: 'Fit', onclick: () => { fit(); userMoved = false; requestDraw(); } }),
      el('button', { type: 'button', class: 'btn', text: 'Re-shuffle', onclick: () => rebuild(true) }),
      el('button', { type: 'button', class: 'btn', text: 'Refresh', onclick: () => load() })),
    summary);

  // ---------- stage ----------
  const canvas = el('canvas', { class: 'graph-canvas', role: 'img', 'aria-label': 'Network of who sniped whom' });
  const tip = el('div', { class: 'graph-tip', hidden: '' });
  const legend = el('div', { class: 'graph-legend', text: 'Bigger, brighter bubble = more involved (snipes made + times sniped) · orange = mostly sniper, blue = mostly victim, purple = both · thicker line = more snipes · arrow points at the victim · drag, scroll to zoom, click a bubble to isolate it' });
  const stage = el('div', { class: 'graph-stage' }, canvas, tip, legend);
  panel.append(stage);
  let ctx = null;
  try { ctx = canvas.getContext('2d'); } catch { ctx = null; }

  minSlider.addEventListener('input', () => { minLink = Number(minSlider.value); minOut.textContent = String(minLink); rebuild(false); });
  gravSlider.addEventListener('input', () => { gravity = Number(gravSlider.value) / 1000; sim.setGravity(gravity); sim.reheat(0.3); requestDraw(); });
  spreadSlider.addEventListener('input', () => { spread = Number(spreadSlider.value); sim.setSpread(spread); sim.reheat(0.5); userMoved = false; requestDraw(); });
  orphanBox.addEventListener('change', () => { showOrphans = orphanBox.checked; rebuild(false); });

  // ---------- geometry ----------
  const toWorld = (sx, sy) => ({ x: (sx - size.w / 2 - view.x) / view.k, y: (sy - size.h / 2 - view.y) / view.k });
  const pointer = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };

  function nodeAt(sx, sy) {
    const p = toWorld(sx, sy);
    for (let i = graph.nodes.length - 1; i >= 0; i--) {
      const n = graph.nodes[i], pad = 3 / view.k;
      if ((n.x - p.x) ** 2 + (n.y - p.y) ** 2 <= (n.r + pad) ** 2) return n;
    }
    return null;
  }

  /** Control point for a link's curve; opposite directions bow to opposite sides. */
  function control(l) {
    const dx = l.target.x - l.source.x, dy = l.target.y - l.source.y;
    const d = Math.hypot(dx, dy) || 1;
    return { x: (l.source.x + l.target.x) / 2 - (dy / d) * d * 0.14, y: (l.source.y + l.target.y) / 2 + (dx / d) * d * 0.14 };
  }

  function edgeAt(sx, sy) {
    const p = toWorld(sx, sy), tol = 6 / view.k;
    let best = null, bestD = tol;
    for (const l of graph.links) {
      const c = control(l);
      for (let i = 0; i <= 16; i++) {
        const t = i / 16, u = 1 - t;
        const x = u * u * l.source.x + 2 * u * t * c.x + t * t * l.target.x;
        const y = u * u * l.source.y + 2 * u * t * c.y + t * t * l.target.y;
        const d = Math.hypot(x - p.x, y - p.y);
        if (d < bestD) { bestD = d; best = l; }
      }
    }
    return best;
  }

  function fit() {
    if (!graph.nodes.length) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of graph.nodes) {
      x0 = Math.min(x0, n.x - n.r); x1 = Math.max(x1, n.x + n.r);
      y0 = Math.min(y0, n.y - n.r - 14); y1 = Math.max(y1, n.y + n.r + 14);
    }
    const k = clamp(Math.min((size.w - 90) / Math.max(x1 - x0, 1), (size.h - 90) / Math.max(y1 - y0, 1)), 0.15, 2);
    view = { k, x: -((x0 + x1) / 2) * k, y: -((y0 + y1) / 2) * k };
  }

  // ---------- drawing ----------
  function draw() {
    if (!ctx) return;
    const { w, h, dpr } = size;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const bg = ctx.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, Math.max(w, h) * 0.7);
    bg.addColorStop(0, '#171a22'); bg.addColorStop(1, '#0b0c10');
    ctx.fillStyle = bg; ctx.fillRect(0, 0, w, h);
    ctx.save();
    ctx.translate(w / 2 + view.x, h / 2 + view.y);
    ctx.scale(view.k, view.k);

    const focus = selected || hover;
    const lit = (n) => !focus || n === focus || focus.neighbors.has(n.id);

    for (const l of graph.links) {
      const on = !focus || l.source === focus || l.target === focus || l === hoverEdge;
      const t = Math.pow(l.n / graph.maxN, 0.6);
      const a = focus ? (on ? 0.3 + 0.65 * t : 0.03) : 0.08 + 0.6 * t;
      const width = 0.5 + 2.8 * t;
      const c = control(l);
      const sd = Math.hypot(c.x - l.source.x, c.y - l.source.y) || 1;
      const ed = Math.hypot(l.target.x - c.x, l.target.y - c.y) || 1;
      const x0 = l.source.x + ((c.x - l.source.x) / sd) * l.source.r, y0 = l.source.y + ((c.y - l.source.y) / sd) * l.source.r;
      const ux = (l.target.x - c.x) / ed, uy = (l.target.y - c.y) / ed;
      const x1 = l.target.x - ux * (l.target.r + 2), y1 = l.target.y - uy * (l.target.r + 2);
      const grad = ctx.createLinearGradient(x0, y0, x1, y1);   // edge fades from the sniper's colour to the victim's
      grad.addColorStop(0, nodeColor(l.source, graph.maxTotal, a, 8));
      grad.addColorStop(1, nodeColor(l.target, graph.maxTotal, a, 8));
      ctx.strokeStyle = grad;
      ctx.fillStyle = nodeColor(l.target, graph.maxTotal, Math.min(1, a + 0.15), 8);
      ctx.lineWidth = width;
      ctx.shadowColor = nodeColor(l.source, graph.maxTotal, 0.8, 8);
      ctx.shadowBlur = on && focus && t > 0.3 ? 8 * t : 0;
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.quadraticCurveTo(c.x, c.y, x1, y1); ctx.stroke();
      const s = 4 + width * 1.5;                                   // arrowhead
      ctx.beginPath();
      ctx.moveTo(x1 + ux * 1, y1 + uy * 1);
      ctx.lineTo(x1 - ux * s - uy * s * 0.5, y1 - uy * s + ux * s * 0.5);
      ctx.lineTo(x1 - ux * s + uy * s * 0.5, y1 - uy * s - ux * s * 0.5);
      ctx.closePath(); ctx.fill();
    }
    ctx.shadowBlur = 0;

    for (const n of graph.nodes) {
      const on = lit(n);
      ctx.globalAlpha = on ? 1 : 0.22;
      ctx.fillStyle = nodeColor(n, graph.maxTotal, 1, n === focus ? 14 : 0);
      ctx.shadowColor = nodeColor(n, graph.maxTotal, 0.9, 10); ctx.shadowBlur = on ? 6 + n.r * 0.5 : 0;
      ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2); ctx.fill();
    }
    ctx.shadowBlur = 0;

    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    const fs = 12 / view.k;
    ctx.font = `${fs}px system-ui, sans-serif`;
    ctx.lineJoin = 'round';
    for (const n of graph.nodes) {
      const on = lit(n);
      const fade = n === focus || (focus && on) ? 1 : (n.rank < LABELS_ALWAYS ? 1 : clamp((view.k - 0.9) / 0.6, 0, 1));
      if (fade <= 0.02) continue;
      ctx.globalAlpha = (on ? 1 : 0.2) * fade;
      ctx.lineWidth = 3 / view.k; ctx.strokeStyle = 'rgba(8,9,12,0.9)';
      ctx.strokeText(n.name, n.x, n.y + n.r + 4 / view.k);
      ctx.fillStyle = '#e6e6f0';
      ctx.fillText(n.name, n.x, n.y + n.r + 4 / view.k);
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  // ---------- animation loop ----------
  function requestDraw() { dirty = true; schedule(); }
  function schedule() { if (raf == null) raf = window.requestAnimationFrame(frame); }
  function frame() {
    raf = null;
    if (!panel.classList.contains('active')) return;             // hidden tab: sleep until activate()
    const running = !sim.settled || drag;
    if (running) {
      sim.tick(); if (sim.alpha > 0.25) sim.tick();
      if (!userMoved) fit();                                     // keep the whole web framed until the user takes over
      dirty = true;
    }
    if (dirty) { draw(); dirty = false; }
    if (running) schedule();
  }

  function resize() {
    const dpr = window.devicePixelRatio || 1;
    const w = stage.clientWidth || 800, h = stage.clientHeight || 500;
    if (w === size.w && h === size.h && dpr === size.dpr && canvas.width) return;
    size = { w, h, dpr };
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    requestDraw();
  }
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(() => resize()).observe(stage);
  else window.addEventListener('resize', resize);

  // ---------- tooltip ----------
  const list = (rows) => rows.slice(0, 3).map((r) => `${r.node.name} (${r.n})`).join(', ');
  function showTip(sx, sy, lines) {
    tip.replaceChildren(...lines.map((t, i) => el('div', { class: i === 0 ? 'graph-tip-title' : '', text: t })));
    tip.hidden = false;
    tip.style.left = `${Math.min(sx + 14, size.w - tip.offsetWidth - 8)}px`;
    tip.style.top = `${Math.min(sy + 14, size.h - tip.offsetHeight - 8)}px`;
  }
  function updateHover(sx, sy) {
    const n = nodeAt(sx, sy);
    const e = n ? null : edgeAt(sx, sy);
    if (n !== hover || e !== hoverEdge) { hover = n; hoverEdge = e; requestDraw(); }
    canvas.style.cursor = n ? 'pointer' : 'grab';
    if (n) {
      const lines = [n.name, `${n.snipes} snipe${n.snipes === 1 ? '' : 's'} made · sniped ${n.sniped} time${n.sniped === 1 ? '' : 's'}`];
      if (n.out.length) lines.push(`Sniped most: ${list(n.out)}`);
      if (n.in.length) lines.push(`Sniped most by: ${list(n.in)}`);
      showTip(sx, sy, lines);
    } else if (e) {
      showTip(sx, sy, [`${e.source.name} → ${e.target.name}`, `${e.n} snipe${e.n === 1 ? '' : 's'}`]);
    } else tip.hidden = true;
  }

  // ---------- pointer interaction ----------
  canvas.addEventListener('pointerdown', (e) => {
    const p = pointer(e), n = nodeAt(p.x, p.y);
    canvas.setPointerCapture?.(e.pointerId);
    tip.hidden = true;
    if (n) { drag = { node: n, moved: false, sx: p.x, sy: p.y }; const w = toWorld(p.x, p.y); n.fx = w.x; n.fy = w.y; sim.reheat(0.3); }
    else pan = { sx: p.x, sy: p.y, vx: view.x, vy: view.y, moved: false };
    requestDraw();
  });
  canvas.addEventListener('pointermove', (e) => {
    const p = pointer(e);
    if (drag) {
      if (Math.hypot(p.x - drag.sx, p.y - drag.sy) > 3) drag.moved = true;
      const w = toWorld(p.x, p.y); drag.node.fx = w.x; drag.node.fy = w.y; sim.reheat(0.3);
    } else if (pan) {
      if (Math.hypot(p.x - pan.sx, p.y - pan.sy) > 3) { pan.moved = true; userMoved = true; }
      view.x = pan.vx + (p.x - pan.sx); view.y = pan.vy + (p.y - pan.sy);
      requestDraw();
    } else updateHover(p.x, p.y);
  });
  const release = () => {
    if (drag) {
      if (!drag.moved) selected = selected === drag.node ? null : drag.node;
      drag.node.fx = drag.node.fy = null; drag = null;
    } else if (pan) {
      if (!pan.moved) selected = null;
      pan = null;
    }
    requestDraw();
  };
  canvas.addEventListener('pointerup', release);
  canvas.addEventListener('pointercancel', release);
  canvas.addEventListener('pointerleave', () => { if (!drag && !pan) { hover = null; hoverEdge = null; tip.hidden = true; requestDraw(); } });
  canvas.addEventListener('dblclick', () => { fit(); userMoved = false; requestDraw(); });
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const p = pointer(e), k = clamp(view.k * Math.exp(-e.deltaY * 0.0015), 0.15, 5);
    const w = toWorld(p.x, p.y);
    view = { k, x: p.x - size.w / 2 - w.x * k, y: p.y - size.h / 2 - w.y * k };
    userMoved = true; requestDraw();
  }, { passive: false });

  // ---------- data ----------
  /** Build nodes/links from the loaded matrix. Existing bubbles keep their spot unless `shuffle`. */
  function rebuild(shuffle) {
    if (!data) return;
    const old = new Map(graph.nodes.map((n) => [n.id, n]));
    graph = buildGraph(data, { minLink, showOrphans });
    if (!shuffle) for (const n of graph.nodes) { const o = old.get(n.id); if (o) { n.x = o.x; n.y = o.y; } }
    sim = createSimulation(graph.nodes, graph.links, { gravity, spread });
    sim.reheat(shuffle ? 1 : 0.5);
    if (selected) selected = graph.nodes.find((n) => n.id === selected.id) || null;
    hover = null; hoverEdge = null;
    if (shuffle) userMoved = false;
    const snipes = graph.links.reduce((s, l) => s + l.n, 0);
    summary.textContent = `${graph.nodes.length} people · ${graph.links.length} connections · ${snipes} snipes shown. ` +
      (source === 'true' ? 'Coded + manual corrections.' : 'Exactly what the bot classified.');
    requestDraw();
  }

  async function load() {
    summary.textContent = 'Loading…';
    data = await api(`/graph/${source}` + seasonQuery());
    if (!data.users.length) { graph = { nodes: [], links: [], maxN: 1, maxTotal: 1 }; render(summary, empty('No one on the roster yet.')); requestDraw(); return; }
    const top = Object.values(data.cells || {}).reduce((m, row) => Math.max(m, ...Object.values(row || {}), 0), 1);
    minSlider.max = String(Math.max(1, top));
    minLink = Math.min(minLink, Number(minSlider.max)); minSlider.value = String(minLink); minOut.textContent = String(minLink);
    rebuild(false);
    userMoved = false;
  }

  return {
    activate: async () => { resize(); await load(); schedule(); },
  };
}
