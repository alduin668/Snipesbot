// Which season the Search / Analysis / Matrix / Graph tabs (and the Recap link) are looking at.
// One shared choice: pick a season on one tab and the others follow. '' means the active season;
// 'all' (Search only) means every season at once.
import { api, query } from './api.js';
import { el } from './dom.js';

let listing = null;            // { active, seasons: [{name, start, end, closed, active}] }
let selected = '';
const listeners = new Set();

export async function loadSeasons(force = false) {
  if (!listing || force) {
    try { listing = await api('/seasons'); } catch { listing = listing || { active: '', seasons: [] }; }
    // A season that has since stopped being offered (or become the active one) can't stay selected.
    if (selected && selected !== 'all' && (!listing.seasons.some((s) => s.name === selected) || selected === listing.active)) selected = '';
  }
  return listing;
}

/** Tell the page which season is active right now (the header polls /status). Reloads the list if it changed. */
export async function noteActive(name) {
  if (listing && name && listing.active !== name) { await loadSeasons(true); notify(); }
}

export const onSeasonChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
const notify = () => listeners.forEach((fn) => { try { fn(selected); } catch { /* one listener must not stop the rest */ } });

export function setSeason(value) {
  selected = value === (listing?.active ?? '') ? '' : value;
  notify();
}

/** The `season` query value for a tab: '' (the active season) unless another is chosen.
 *  A tab that can't show every season at once treats 'all' as the active one. */
export const seasonFor = ({ allowAll = false } = {}) => (selected === 'all' && !allowAll ? '' : selected);

/** '?season=…' (or '') for links and fetches. */
export const seasonQuery = (opts) => query({ season: seasonFor(opts) });

/**
 * A season <select>. Hidden while there is only one season, so a fresh install looks the same as before.
 * `onChange()` fires only when the person changes it here; the other pickers just follow.
 */
export function createSeasonSelect({ allowAll = false, onChange } = {}) {
  const select = el('select', { 'aria-label': 'Season' });
  const wrap = el('label', { class: 'review-mode-label season-picker', hidden: '' }, 'Season: ', select);

  const paint = () => {
    const seasons = listing?.seasons || [];
    wrap.hidden = seasons.length < 2;
    select.replaceChildren(
      ...seasons.map((s) => el('option', { value: s.active ? '' : s.name, text: s.active ? `${s.name} (current)` : s.name })),
      ...(allowAll ? [el('option', { value: 'all', text: 'All seasons' })] : []));
    select.value = seasonFor({ allowAll });
    if (select.value !== seasonFor({ allowAll })) select.value = '';
  };
  select.addEventListener('change', () => { setSeason(select.value); onChange?.(select.value); });
  onSeasonChange(() => paint());
  loadSeasons().then(paint);
  return { el: wrap, refresh: paint };
}

window.addEventListener('snipesbot:season', async () => { await loadSeasons(true); notify(); });   // a new season was just started
