import { api, query } from './api.js';

const caches = new Map();

/** [{id, name, display}] for every user with a cached name (in the chosen season, or '' for the active one). */
export async function loadUsers(force = false, season = '') {
  if (!caches.has(season) || force) caches.set(season, (await api('/users' + query({ season }))).users || []);
  return caches.get(season);
}
