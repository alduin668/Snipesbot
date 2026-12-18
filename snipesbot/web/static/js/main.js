import { api } from './api.js';
import { $, $$ } from './dom.js';
import { initModal } from './modal.js';
import { loadSeasons, noteActive, onSeasonChange, seasonQuery } from './seasons.js';

const TABS = {
  livelog: () => import('./tabs/livelog.js'),
  review: () => import('./tabs/review.js'),
  manual: () => import('./tabs/manual.js'),
  special: () => import('./tabs/special.js'),
  search: () => import('./tabs/search.js'),
  dns: () => import('./tabs/dns.js'),
  analysis: () => import('./tabs/analysis.js'),
  matrix: () => import('./tabs/matrix.js'),
  graph: () => import('./tabs/graph.js'),
  compare: () => import('./tabs/compare.js'),
  adjustments: () => import('./tabs/adjustments.js'),
  maintenance: () => import('./tabs/maintenance.js'),
};

// Which tabs each role gets (the server enforces the same split on every request).
const ALL_TABS = Object.keys(TABS);
const ROLE_TABS = {
  viewer: new Set(['search', 'analysis', 'matrix', 'graph']),
  reviewer: new Set(ALL_TABS.filter((t) => t !== 'maintenance')),
  admin: new Set(ALL_TABS),
};
let allowed = ROLE_TABS.admin;
const mounted = {};

async function show(name) {
  if (!allowed.has(name)) name = allowed.has('livelog') ? 'livelog' : 'search';
  $$('.tab-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  $$('.tab-content').forEach((p) => p.classList.toggle('active', p.id === `tab-${name}`));
  history.replaceState(null, '', `#${name}`);
  try {
    if (!mounted[name]) mounted[name] = (await TABS[name]()).mount($(`#tab-${name}`));
    await mounted[name].activate();
  } catch (err) {
    $(`#tab-${name}`).append(Object.assign(document.createElement('div'), { className: 'empty', textContent: `Something went wrong: ${err.message}` }));
  }
}

const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;

let pillTicker = null;

/** The pill in the header: visible from every tab whenever something is running.
 *  It ticks once a second on its own between server updates. */
function showActivity(activity) {
  const pill = $('#activity');
  const running = activity?.running;
  clearInterval(pillTicker);
  if (!running && !activity?.external_sync) { pill.hidden = true; return; }
  pill.hidden = false;
  const text = pill.querySelector('.activity-text');
  if (!running) { text.textContent = 'Sync running (bot)'; return; }
  const started = Date.now() - running.elapsed * 1000;
  const paint = () => { text.textContent = `${running.label} running · ${clock((Date.now() - started) / 1000)}`; };
  paint();
  pillTicker = setInterval(paint, 1000);
}

async function refreshMeta() {
  try {
    const s = await api('/status');
    const review = s.needs_review ? ` • ${s.needs_review} to review` : '';
    $('#meta').textContent = `${s.season ? s.season + ' • ' : ''}${s.entries} entries${review} • last sync ${s.last_sync ? new Date(s.last_sync).toLocaleString() : 'never'}`;
    showActivity(s.activity);
    noteActive(s.season);                                  // someone started a new season: refresh the season menus
  } catch {
    $('#meta').textContent = '⚠️ couldn’t reach the server, retrying…';
  }
}

/** Which tabs this visitor gets, and the role badge / log out button. */
async function start() {
  let session = { role: 'admin', login_required: false };
  try { session = await api('/session'); } catch { /* the server enforces access anyway */ }
  allowed = ROLE_TABS[session.role] || ROLE_TABS.viewer;
  document.body.dataset.role = session.role;
  $$('.tab-btn').forEach((b) => { if (!allowed.has(b.dataset.tab)) b.style.display = 'none'; });
  if (session.login_required) {
    const pill = $('#role-pill'), logout = $('#logout');
    pill.textContent = session.role;
    pill.hidden = logout.hidden = false;
    logout.addEventListener('click', async () => { await api('/logout', { method: 'POST' }); location.href = '/login'; });
  }
  const wanted = location.hash.slice(1);
  show(wanted in TABS && allowed.has(wanted) ? wanted : (allowed.has('livelog') ? 'livelog' : 'search'));
}

initModal();
// The Recap and Database links follow the season chosen on the Search / Analysis / Matrix / Graph tabs.
const pointLinks = () => {
  $('#recap-link').href = '/api/season-report.html' + seasonQuery();
  $('#db-link').href = '/api/database.sqlite' + seasonQuery();
};
onSeasonChange(pointLinks);
loadSeasons().then(pointLinks);
$$('.tab-btn').forEach((b) => b.addEventListener('click', () => show(b.dataset.tab)));
start();
refreshMeta();
setInterval(() => { if (!document.hidden) refreshMeta(); }, 5000);
window.addEventListener('snipesbot:activity', refreshMeta);          // a task just started or finished
$('#activity').addEventListener('click', () => show('maintenance'));
