import { api, query } from '../api.js';
import { createChipInput } from '../chipInput.js';
import { createEntryCard } from '../entryCard.js';
import { el } from '../dom.js';
import { createPagedList } from '../pagedList.js';
import { loadUsers } from '../users.js';

const NEEDS_SNIPED = new Set(['snipe', 'snope']);
const SPECIAL_KINDS = [['snipe', 'Snipe'], ['snope', 'Snope'], ['not_a_snipe', 'NAS'], ['incorrect_snipe', 'Missnipe']];

/** What the Special card shows where the Review card has its state buttons: the records
 *  already made from this photo, a form to make another, and Dismiss. */
function specialControls(entry, users, reload) {
  const wrap = el('div', { class: 'special-controls' });

  const derived = el('div', { class: 'derived' });
  if (!entry.derived_entries.length) derived.append(el('div', { class: 'review-mode-label', text: 'Nothing created from this one yet.' }));
  else {
    derived.className = 'special-derived';
    entry.derived_entries.forEach((d) => derived.append(el('div', { class: 'special-derived-row' },
      el('span', { class: `badge ${d.kind}`, text: d.kind_label }), el('strong', { text: d.sniper }),
      d.sniped_display.length ? el('span', { text: '→ ' + d.sniped_display.join(', ') }) : '')));
  }

  const kind = el('select', { class: 'special-kind' }, ...SPECIAL_KINDS.map(([v, l]) => el('option', { value: v, text: l })));
  const sniper = createChipInput({ users: () => users, single: true, allowCustom: true, placeholder: 'Sniper — pick, or type + Enter for custom…' });
  const sniped = createChipInput({ users: () => users, allowCustom: true, placeholder: 'Sniped name(s) — pick, or type + Enter for custom…' });
  const create = el('button', { type: 'button', class: 'btn primary', text: 'Create' });
  const done = el('button', { type: 'button', class: 'btn primary', text: '✓ Done' });
  const dim = () => { sniped.el.style.opacity = NEEDS_SNIPED.has(kind.value) ? '1' : '0.45'; };
  kind.addEventListener('change', dim);
  dim();

  create.addEventListener('click', async () => {
    const [who] = sniper.ids();
    if (!who) { alert('Add a sniper first.'); return; }
    if (NEEDS_SNIPED.has(kind.value) && !sniped.ids().length) { alert('Add at least one sniped name for a snipe or snope.'); return; }
    create.disabled = true;
    try {
      await api(`/special/${entry.id}/create`, { method: 'POST', body: { kind: kind.value, sniper: who, sniped: sniped.ids() } });
      reload();
    } catch (err) { alert(`Couldn't create that: ${err.message}`); create.disabled = false; }
  });
  done.addEventListener('click', async () => {
    if (!entry.derived_entries.length && !confirm('Nothing has been created from this photo. Mark it done anyway?')) return;
    done.disabled = true;
    try { await api(`/special/${entry.id}/done`, { method: 'POST' }); reload(); }
    catch (err) { alert(`Couldn't mark that done: ${err.message}`); done.disabled = false; }
  });

  wrap.append(derived, el('div', { class: 'special-form' }, kind, sniper.el, sniped.el, create), el('div', { class: 'resolve-row' }, done, el('span', { class: 'review-mode-label', text: 'Finished with this photo? It leaves the queue; records you made from it stay.' })));
  return wrap;
}

export function mount(panel) {
  const refreshBtn = el('button', { type: 'button', class: 'btn', text: 'Refresh' });
  const list = createPagedList({
    emptyText: 'Nothing flagged special right now.',
    storageKey: 'special',
    header: [refreshBtn, el('span', { class: 'review-mode-label',
      text: 'Photos flagged :fingerprint: — too niche for the detector. Build whatever snipe/snope/NAS/missnipe records fit, with any sniper/sniped name (a real person or anything else).' })],
    fetchPage: (page) => api('/special' + query(page)),
    renderItem: async (entry, ctx) => {
      const users = await loadUsers();
      return createEntryCard(entry, {
        layout: ctx.focus ? 'focus' : 'stack',
        controls: () => specialControls(entry, users, () => ctx.reload()),
      });
    },
  });
  refreshBtn.addEventListener('click', () => list.reload());
  panel.append(list.el);
  return { activate: () => list.reset() };
}
