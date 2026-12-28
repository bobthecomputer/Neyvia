import { useSyncExternalStore } from "react";

import { callNx } from "./nxApi.js";
import { connectionSnapshot, subscribeConnection } from "./nxServiceFetch.js";
import { isOwnerRefusal } from "./nxOwner.js";
import { subscribeSummaryChanges, refreshClock } from "./nxSummaryCadence.js";
import { restoreHistoryObservation } from './nxSidebarModel.js';

// What the PC read in each chat's transcript (plan 15 T7, sidebar.state):
// its lane (Images / Quick / Other), the agents it started, and the hover
// preview. The sidebar never guesses these from titles or folders; a chat
// that hasn't been read yet stays in Other until its observation arrives.
//
// Reads go by id in small batches (about 0.1 s per chat on the PC), most
// important first, and are cached by the chat's last update so a chat is
// read again only after it changed. The cache is a per-browser convenience;
// the PC stays the source of truth.

const BATCH = 10;
const MIN_REREAD_MS = 2000; // coalesce live steps without delaying a new milestone by ten seconds
const CACHE_KEY = "nx.sidebar.observed.v3";
const CACHE_MAX = 1500; // every chat of a long-used PC, about 1.4 KB each: the next start reads only what changed
const PUBLISH_MS = 4000; // the backlog of old chats reaches the list in steps, not ten rows at a time
const RETRY_MS = 60000; // a chat the PC could not read is asked for again after a minute, or when it changes

const stampOf = row => `${row.updated_at || ""}|${row.status || ""}`;

function readCache() {
  try {
    const saved = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
    return saved && typeof saved === "object" ? Object.fromEntries(Object.entries(saved).map(([id, entry]) => [id, restoreHistoryObservation(entry)])) : {};
  } catch { return {}; }
}

let state = { byId: readCache(), liveById: {}, folders: {}, errors: {}, pending: {}, failure: "" };
const listeners = new Set();
function set(patch) {
  state = { ...state, ...(typeof patch === "function" ? patch(state) : patch) };
  for (const listener of listeners) listener();
}

export function useObserved(selector) {
  return useSyncExternalStore(
    listener => { listeners.add(listener); return () => listeners.delete(listener); },
    () => selector(state),
  );
}
export const getObserved = () => state;

// Home already reads these live tails. Share that same observation with the
// sidebar; do not start per-row requests or pretend it is a full transcript.
export function rememberOverview(data) {
  const liveById = Object.fromEntries((data?.nodes || [])
    .filter(row => row.sessionId && !row.parentId).map(row => [row.sessionId, row]));
  set({ liveById });
}

// A Task history refresh has just read these same server facts. Publish them
// immediately, rather than leaving the bell/sidebar on an older observation.
export function rememberTaskHistory(id, facts) {
  if (!facts) return;
  set(current => {
    const entry = current.byId[id] || {};
    const errors = { ...current.errors }; delete errors[id];
    return { errors, byId: { ...current.byId, [id]: { ...entry, sidebar: {
      kind: 'other', agents: [], ...entry.sidebar, readError: false, readErrorReason: null,
      readPending: false, taskHistory: facts,
    } } } };
  });
  saveCache();
}

let cacheTimer = null;
function saveCache() {
  clearTimeout(cacheTimer);
  cacheTimer = setTimeout(() => {
    try {
      const entries = Object.entries(state.byId).sort((a, b) => String(b[1].stamp).localeCompare(String(a[1].stamp))).slice(0, CACHE_MAX);
      localStorage.setItem(CACHE_KEY, JSON.stringify(Object.fromEntries(entries)));
    } catch { /* storage full or blocked: the PC is read again next time */ }
  }, 3000);
}

/** Subject folders the PC knows (sidebar groups, not disk folders): id -> { id, name, path: null }. */
export function rememberFolders(list) {
  const folders = { ...state.folders };
  let changed = false;
  for (const folder of list || []) {
    if (!folder?.id || !folder.name || folders[folder.id]?.name === folder.name) continue;
    folders[folder.id] = { id: folder.id, name: String(folder.name), path: null, subject: true };
    changed = true;
  }
  if (changed) set({ folders });
}

const arrived = new Map(); // id -> { stamp, sidebar } or { error }: read, not shown yet
let published = 0, publishTimer = null;

/** Show what arrived, in one step. A chat that reads the same as before keeps its object, so its row stays as it is. */
function publish() {
  clearTimeout(publishTimer); publishTimer = null;
  if (!arrived.size) return;
  published = Date.now();
  const read = [...arrived]; arrived.clear();
  let byId = null, errors = null;
  for (const [id, entry] of read) {
    if (entry.error) { if (state.errors[id] !== entry.error) (errors ||= { ...state.errors })[id] = entry.error; continue; }
    if (state.errors[id]) delete (errors ||= { ...state.errors })[id];
    const shown = state.byId[id];
    if (shown && JSON.stringify(shown.sidebar) === JSON.stringify(entry.sidebar)) shown.stamp = entry.stamp;
    else (byId ||= { ...state.byId })[id] = entry;
  }
  if (byId || errors) set({ ...(byId ? { byId } : {}), ...(errors ? { errors } : {}) });
  saveCache();
}

const queue = new Map(); // id -> stamp, in priority order
const unread = new Map(); // id -> { stamp, at } of the last failed read
const lastRead = {}; // id -> ms
let running = false;
let laterTimer = null;

const without = (map, ids) => { const rest = { ...map }; for (const id of ids) delete rest[id]; return rest; };

subscribeConnection(() => {
  if (!connectionSnapshot() && queue.size) void drain();
});

async function drain() {
  if (running) return;
  running = true;
  try {
    while (queue.size && !connectionSnapshot()) {
      const now = Date.now();
      const batch = [];
      // A phone's live rows must not wait for a large quiet chat in the same read.
      // Keep archive reads batched; publish active observations two at a time.
      const active = stamp => /\|(?:working|waiting_input|waiting_approval|waiting|blocked)$/.test(stamp);
      const phoneActive = globalThis.window?.innerWidth <= 760 && active(queue.values().next().value || '');
      const batchLimit = phoneActive ? 2 : BATCH;
      for (const [id, stamp] of queue) {
        if (now - (lastRead[id] || 0) < MIN_REREAD_MS) continue;
        if (phoneActive && batch.length && !active(stamp)) break;
        batch.push([id, stamp]);
        if (batch.length >= batchLimit) break;
      }
      if (!batch.length) {
        // Only chats read moments ago are left: come back for them.
        clearTimeout(laterTimer);
        const remaining = Math.min(...[...queue.keys()].map(id => Math.max(1, MIN_REREAD_MS - (now - (lastRead[id] || 0)))));
        laterTimer = setTimeout(() => void drain(), remaining);
        break;
      }
      for (const [id] of batch) { queue.delete(id); lastRead[id] = now; }
      const ids = batch.map(([id]) => id);
      set(current => ({ pending: { ...current.pending, ...Object.fromEntries(ids.map(id => [id, true])) } }));
      try {
        const result = await callNx("sidebar_state_command", { ids });
        rememberFolders(result?.subjectFolders);
        const stamps = Object.fromEntries(batch);
        const failed = new Map((result?.errors || []).filter(failure => failure?.id).map(failure => [failure.id, failure.error || "Couldn't read this chat"]));
        for (const row of result?.sessions || []) {
          if (!row?.id || !row.sidebar) continue;
          const asked = stamps[row.id];
          arrived.set(row.id, { stamp: asked && !asked.startsWith("refresh:") ? asked : stampOf(row), sidebar: row.sidebar });
          unread.delete(row.id);
        }
        for (const id of ids) if (!arrived.has(id)) {
          unread.set(id, { stamp: stamps[id], at: now });
          if (failed.has(id)) arrived.set(id, { error: failed.get(id) });
        }
        set(current => ({ pending: without(current.pending, ids), ...(current.failure ? { failure: "" } : {}) }));
        // What a person is waiting for shows at once; the backlog waits for the next step.
        const soon = batch.some(([, stamp]) => active(stamp) || stamp.startsWith("refresh:"));
        if (soon || Date.now() - published >= PUBLISH_MS) publish();
        else publishTimer ||= setTimeout(publish, PUBLISH_MS - (Date.now() - published));
      } catch (error) {
        // Another person's account reads the chats, not what they wait for: that says nothing about the chats themselves.
        if (isOwnerRefusal(error)) { queue.clear(); set(current => ({ pending: without(current.pending, ids) })); break; }
        // Only a per-chat result above can say that a chat was unreadable.
        // An interrupted request says nothing about any of them. Resume the
        // read when the PC answers, keeping any newer stamps already queued.
        if (error?.code === "network" && connectionSnapshot()) {
          for (const [id, stamp] of batch) if (!queue.has(id)) queue.set(id, stamp);
        } else {
          for (const [id, stamp] of batch) unread.set(id, { stamp, at: now });
        }
        publish();
        set(current => ({ pending: without(current.pending, ids), failure: error?.message || "The PC didn't answer" }));
        if (error?.code === "network" || error?.status === 401) break; // the shell already says the PC is unreachable
      }
    }
  } finally {
    running = false;
    if (!queue.size) publish();
  }
}

/**
 * Ask the PC to read these chats (in this order) when they're new or changed
 * since the last read. Safe to call on every render: unchanged chats are skipped.
 */
export function observeRows(rows) {
  const wanted = [];
  for (const row of rows) {
    if (!row?.id || row.archived || /^fixture:/.test(row.id)) continue;
    const stamp = stampOf(row);
    if ((arrived.get(row.id) || state.byId[row.id])?.stamp === stamp) continue;
    const miss = unread.get(row.id);
    if (miss?.stamp === stamp && Date.now() - miss.at < RETRY_MS) continue;
    wanted.push([row.id, stamp]);
  }
  if (!wanted.length) return;
  // The caller's order is the priority (the open chat first, then newest): a chat that just
  // changed must not wait behind a backlog of hundreds of older chats still being read.
  jumpQueue(wanted);
  void drain();
}

function jumpQueue(entries) {
  const ids = new Set(entries.map(([id]) => id));
  const rest = [...queue].filter(([id]) => !ids.has(id));
  queue.clear();
  for (const [id, stamp] of entries) queue.set(id, stamp);
  for (const [id, stamp] of rest) queue.set(id, stamp);
}

/** Read these chats again now (after a move, an undo or a finished run), ahead of the backlog. */
export function refreshObserved(ids) {
  jumpQueue((ids || []).map(id => [id, `refresh:${Date.now()}`]));
  void drain();
}

const changed = new Set();
const changes = refreshClock(() => {
  const ids = [...changed]; changed.clear();
  refreshObserved(ids);
});
subscribeSummaryChanges(id => {
  // Only refresh rows already requested by this surface, not every archived chat.
  if (!state.byId[id] && !state.pending[id] && !queue.has(id)) return;
  changed.add(id); changes.nudge();
});
