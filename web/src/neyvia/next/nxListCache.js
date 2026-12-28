// Small synchronous snapshot for the very first render. Search results never replace it.
import { cacheActive, cacheEpoch, clearCachedPages } from './nxThreadCache.js';
import { WORK_FRESH_MS } from './nxLiveWorkModel.js';
import { chatMatches } from './nxChatNames.js';
const PREFIX = 'nx.overview.v1.';
const storageActive = storage => { try { return storage !== globalThis.localStorage || cacheActive(); } catch { return false; } };
export const listCacheKey = (base, fixture = false) => PREFIX + (fixture ? 'fixtures' : base || 'local');
// A saved sidebar may belong to another home that used the same local
// address. Its titles can render while the PC is starting. Only ask for
// transcripts after this PC has reported the row, including a partial
// page. providerObservedAt is assigned by reconciliation and never saved.
export function canObserveHistory(row) {
  return Boolean(row?.id && !row.archived && !row.pc &&
    (!row.inventory_stale || Number.isFinite(row.providerObservedAt)));
}

export function readListCache(key, storage) {
  try {
    storage ||= globalThis.localStorage;
    if (!storageActive(storage)) return null;
    const saved = JSON.parse(storage.getItem(key) || 'null');
    if (!saved || (saved.epoch || '') !== cacheEpoch(storage) || !Array.isArray(saved.rows) || !Number.isFinite(saved.at) || Date.now() - saved.at > 7 * 86400000) return null;
    return { ...saved, rows: saved.rows.filter(row => typeof row?.id === 'string').map(row => ({ ...row, inventory_stale: true })) };
  } catch { return null; }
}
export function saveListCache(key, rows, storage, at = Date.now()) {
  try { storage ||= globalThis.localStorage; } catch { return; }
  if (!storage || !storageActive(storage)) return;
  const fields = ['id','app','category','runtime','title','project','project_name','project_root','project_known','cwd','git_branch','status','status_since','updated_at','created_at','pinned','archived','background','origin','role','agent_role','waiting_on','inventory_stale'];
  const visible = rows.filter(row => row.origin !== 'neyvia-harness');
  const active = visible.filter(row => ['working','waiting_input','waiting_approval','failed'].includes(row.status));
  const keep = new Set([...active, ...visible.filter(row => !row.archived), ...visible].slice(0, 600).map(row => row.id));
  try { storage.setItem(key, JSON.stringify({ at, epoch: cacheEpoch(storage), rows: visible.filter(row => keep.has(row.id)).map(row => Object.fromEntries(fields.filter(field => row[field] !== undefined).map(field => [field, row[field]]))) })); } catch { /* A full or disabled cache never blocks the live list. */ }
}
export function clearListCache(storage) {
  try { storage ||= globalThis.localStorage; for (let i = storage.length - 1; i >= 0; i--) if (storage.key(i)?.startsWith(PREFIX)) storage.removeItem(storage.key(i)); } catch {}
}

/** Signed out: everything this browser kept of the chats goes. Never `nx.draft.*`: those are words nobody else has. */
export function forgetSavedChats() {
  // Both cache lifetimes end at once. A blocked IndexedDB clear must never delay an actual logout; older epochs
  // cannot be shown or rewritten.
  void clearCachedPages();
  clearListCache();
  try {
    // The open chat, the rows' last lines, and the bell's notices with what they say.
    for (const key of Object.keys(localStorage)) if (['nx.recovery.route.v1', 'nx.sidebar.observed.v3'].includes(key) || key.startsWith('nx.attention.')) localStorage.removeItem(key);
  } catch { /* disabled storage */ }
}

/** Missing rows are authoritative only for a provider whose complete inventory succeeded. */
export function reconcileListSnapshot(existing, incoming, sources = [], complete = true, host = null) {
  // A provider still answering, whose rows come from a reading taken moments ago, is not "Updates delayed" on every row;
  // only a reading older than a few minutes (or of unknown age) is.
  const recent = source => Number.isFinite(source.readSecondsAgo) && source.readSecondsAgo * 1000 < WORK_FRESH_MS;
  const unavailable = new Set(sources.filter(source => source.available === false && !recent(source)).map(source => source.app));
  const rows = {};
  for (const row of incoming) {
    const source = sources.find(item => item.app === row.app);
    rows[row.id] = { ...row, inventory_stale: unavailable.has(row.app),
      providerObservedAt: source?.available === false && Number.isFinite(source.readSecondsAgo) ? Date.now() - source.readSecondsAgo * 1000 : Date.now() };
  }
  for (const [id, row] of Object.entries(existing)) {
    // The local provider snapshot says nothing about availability or search
    // matches on a linked computer. Only its network read can replace them.
    if (row.pc) {
      if (!rows[id] && row.pc.id !== host?.deviceId) rows[id] = row;
      continue;
    }
    if (!rows[id] && row.origin !== 'neyvia-harness' && (!complete || unavailable.has(row.app))) {
      rows[id] = { ...row, inventory_stale: true };
    }
  }
  return rows;
}

export function snapshotMatches(snapshot, incoming, query) {
  const known = new Set(incoming.map(row => row.id));
  const needle = String(query || '').trim().toLocaleLowerCase();
  return Object.values(snapshot).filter(row => known.has(row.id) || (row.pc && chatMatches(row, needle)) || row.inventory_stale &&
    `${row.title || ''} ${row.brief || ''} ${row.cwd || ''} ${row.project || ''}`.toLocaleLowerCase().includes(needle)).map(row => row.id);
}
