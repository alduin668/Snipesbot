// Maintenance > Seasons: the current season, and the form that closes it and starts a fresh one.
import { api } from '../api.js';
import { el, fromHtml, html } from '../dom.js';

export function createSeasonsSection({ registerButton, onStarted, showError }) {
  const root = el('details', { class: 'seasons-section' });
  const body = el('div');
  root.append(el('summary', {}, el('strong', { text: 'Seasons' }), ' — start a fresh, all-zero season'), body);

  let card = null;
  let previewTimer = null;
  let seq = 0;                                         // ignore a preview that arrives after a newer one

  const name = el('input', { type: 'text', placeholder: '2027-spring', maxlength: '40', 'aria-label': 'New season name' });
  const start = el('input', { type: 'date', 'aria-label': 'New season start date' });
  const keepDns = el('input', { type: 'checkbox' });
  keepDns.checked = true;
  const skipSync = el('input', { type: 'checkbox' });
  const planBox = el('div', { class: 'season-plan' });
  const confirm = el('input', { type: 'text', placeholder: 'type the new name to confirm', autocomplete: 'off', 'aria-label': 'Type the new season name to confirm' });
  const apply = el('button', { type: 'button', class: 'btn danger', text: 'Start new season' });
  apply.dataset.label = 'Start new season';
  registerButton(apply);
  apply.disabled = true;
  let plan = { ok: false };

  const refreshApply = () => {
    apply.disabled = !(plan.ok && confirm.value.trim() === name.value.trim() && name.value.trim());
  };

  async function runPreview() {
    const mine = ++seq;
    if (!name.value.trim() || !start.value) { planBox.replaceChildren(el('div', { class: 'caption', text: 'Choose a name and a start date to see what will happen.' })); plan = { ok: false }; refreshApply(); return; }
    let data;
    try {
      data = await api('/maintenance/seasons/preview', { method: 'POST', body: { name: name.value.trim(), start: start.value, keep_dns: keepDns.checked, skip_sync: skipSync.checked } });
    } catch (err) { data = { ok: false, errors: [err.message], warnings: [], steps: [] }; }
    if (mine !== seq) return;
    plan = data;
    planBox.replaceChildren(
      ...data.errors.map((t) => el('div', { class: 'season-error', text: `✗ ${t}` })),
      ...data.warnings.map((t) => el('div', { class: 'season-warning', text: `⚠ ${t}` })),
      ...(data.steps.length ? [el('div', { class: 'caption', text: 'Apply will, in order:' }), el('ol', { class: 'season-steps' }, ...data.steps.map((t) => el('li', { text: t })))] : []));
    refreshApply();
  }
  const schedule = () => { clearTimeout(previewTimer); plan = { ok: false }; refreshApply(); previewTimer = setTimeout(runPreview, 250); };
  [name, start].forEach((i) => i.addEventListener('input', schedule));
  [keepDns, skipSync].forEach((i) => i.addEventListener('change', schedule));
  confirm.addEventListener('input', refreshApply);

  apply.addEventListener('click', async () => {
    apply.disabled = true;
    try {
      const { run_id: runId } = await api('/maintenance/seasons/apply', {
        method: 'POST', body: { name: name.value.trim(), start: start.value, keep_dns: keepDns.checked, skip_sync: skipSync.checked, confirm: confirm.value.trim() } });
      confirm.value = '';
      onStarted(runId);
    } catch (err) { showError(err.message); refreshApply(); }
  });

  function paintCard() {
    const review = card.needs_review
      ? html`<div class="season-warning">⚠ ${card.needs_review} photo(s) still need a decision. Closed seasons can't be edited, so
          <a href="#review" class="to-review">open the Review Queue</a> first.</div>` : '';
    const view = fromHtml(html`<div class="season-current">
      <div><strong>${card.name}</strong> · started ${card.start} · ${card.entries} entries${card.last_sync ? html` · last sync ${new Date(card.last_sync).toLocaleString()}` : ''}</div>
      <div class="caption">Folder: ${card.folder}</div>${review}</div>`);
    view.querySelector('.to-review')?.addEventListener('click', (e) => {
      e.preventDefault();
      document.querySelector('.tab-btn[data-tab="review"]')?.click();
    });
    return view;
  }

  const form = el('div', { class: 'season-form' },
    el('div', { class: 'resolve-row' },
      el('label', { class: 'review-mode-label' }, 'New season name ', name),
      el('label', { class: 'review-mode-label' }, 'Starts on ', start),
      el('label', { class: 'review-mode-label' }, keepDns, ' Keep the Do Not Snipe list'),
      el('label', { class: 'review-mode-label', title: 'Only if a sync is stuck or Slack is unreachable.' }, skipSync, ' Skip the final sync')),
    planBox,
    el('div', { class: 'resolve-row' }, confirm, apply),
    el('div', { class: 'caption', text: 'Nothing is deleted: the old season stays on this server and can be browsed from the Season menus. Its photos are then the only copy once Slack’s retention window passes, so zip its folder and keep a copy elsewhere.' }));

  async function reload() {
    try { card = await api('/maintenance/seasons/current'); } catch { return; }
    if (!name.value) name.value = card.suggested_name;
    if (!start.value) start.value = card.suggested_start;
    body.replaceChildren(paintCard(), form);
    runPreview();
  }

  return { el: root, reload };
}
