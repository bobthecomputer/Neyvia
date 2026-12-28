// The last page of each chat this browser showed, kept in IndexedDB so opening it again (after a reload, a
// desktop restart, or while the PC is busy answering other requests) shows its newest messages at once while
// the real read catches up. Only what this screen already displayed is kept; the PC stays the source of truth
// and a fresh read always replaces it.

import { hideMemoryIds } from "./nxMemoryCitations.js";
import { cardWords } from "./nxSummarySignals.js";

const DB_NAME = "neyvia-chat-pages";
const STORE = "pages";
const KEEP_ITEMS = 60;
const KEEP_CHATS = 40;
const MAX_BYTES = 400 * 1024; // one chat's saved page: the newest rows that fit, the rest is read again as earlier messages
const BOOT_KEY = 'nx.boot.chat';
const EPOCH_KEY = 'nx.cache.epoch';
export function cacheEpoch(storage) {
  try { const target = storage || globalThis.localStorage; return target ? target.getItem(EPOCH_KEY) || '' : null; } catch { return null; }
}
const openedEpoch = cacheEpoch();
let accepting = true;
export const cacheActive = () => accepting && openedEpoch !== null && openedEpoch === cacheEpoch();

/** An answer as plain words for the opening screen, which draws text only: its tables and code are left out, and the marks. */
export function savedWords(text) {
  return cardWords(hideMemoryIds(text)).replace(/\r\n?/g, "\n")
    .replace(/(`{3,}|~{3,})[\s\S]*?(?:\1|$)/g, "")
    .replace(/^[ \t]*\|.*$/gm, "") // a table's rows
    .replace(/\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\begin\{([a-z]+\*?)\}[\s\S]*?\\end\{\1\}/g, "").replace(/\\\(([\s\S]*?)\\\)/g, "$$$1$$") // a formula on lines of its own, then one inside a sentence
    .replace(/\$(?=\S)([^$\n]*[^\s$])\$(?!\d)/g, (_, formula) => (/[\\^_{}]/.test(formula) ? "(formula)" : formula))
    .replace(/^[ \t]*(?:[-*_][ \t]*){3,}$/gm, "") // a line across the page
    .replace(/^[ \t]{0,3}(?:#{1,6}[ \t]+|>[ \t]?)/gm, "")
    .replace(/^([ \t]*)[-*+][ \t]+(?:\[[ xX]\][ \t]+)?/gm, "$1• ")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, "$2")
    .replace(/(^|[^\w*])\*(?=\S)([^*\n]*\S)\*(?![\w*])/gm, "$1$2")
    .replace(/[ \t]+$/gm, "").replace(/\n{3,}/g, "\n\n").trim();
}
const BOOT_CHARS = 3000;
const lastPart = words => (words.length <= BOOT_CHARS ? words : `… ${words.slice(-BOOT_CHARS).replace(/^\S*\s+/, "")}`);
/** The last messages and who wrote them, ready for the opening screen (index.html). `agent` is the chat's app, by name. */
export function bootPage(items, agent = "") {
  return { agent, items: items.filter(item => ["user", "assistant"].includes(item.kind) && typeof item.data?.text === "string" && !item.data.modelPolicy)
    .slice(-4).map(item => ({ kind: item.kind, text: lastPart(savedWords(item.data.text)) })).filter(item => item.text) };
}

function rememberBootPage(row) {
  // One small projection of the visible chat makes first paint independent of
  // IndexedDB opening under disk pressure. It is not another history store.
  const current = new URLSearchParams(globalThis.location?.search || '').get('chat');
  if (current !== row.id) return;
  try { localStorage.setItem(BOOT_KEY, JSON.stringify({ id: row.id, boot: row.boot, savedAt: row.savedAt, epoch: row.epoch })); } catch { /* the IDB cache still works */ }
}

let opening = null;
function db() {
  if (opening) return opening;
  opening = new Promise(resolve => {
    try {
      const request = globalThis.indexedDB?.open(DB_NAME, 1);
      if (!request) { resolve(null); return; }
      request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: "id" });
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => resolve(null);
      request.onblocked = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  return opening;
}

function run(mode, work) {
  return db().then(handle => new Promise(resolve => {
    if (!handle) { resolve(null); return; }
    try {
      const tx = handle.transaction(STORE, mode);
      const result = work(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(result?.result ?? null);
      tx.onerror = () => resolve(null);
      tx.onabort = () => resolve(null);
    } catch {
      resolve(null);
    }
  }));
}

/** The saved page of a chat, or null. Fast (a few ms); never throws. */
export async function readCachedPage(id) {
  if (!id || !cacheActive()) return null;
  const row = await run("readonly", store => store.get(id));
  return row && (row.epoch || '') === cacheEpoch() && Array.isArray(row.items) && row.items.length ? row : null;
}

const pending = new Map();
let timer = null;

/** Remember a chat's newest rows (debounced; the newest call per chat wins). `agent` is the name of the app that answers in it. */
export function saveCachedPage(id, thread, agent = "") {
  if (!cacheActive() || !id || !thread || thread.status !== "ready" || !Array.isArray(thread.items) || !thread.items.length) return;
  pending.set(id, { thread, agent });
  if (!timer) timer = setTimeout(flush, 1500);
}

// Whole rows from the newest back, never a gap. One huge output among the older rows used to leave the chat with no
// saved page at all, so the chats slowest to read never opened at once.
function newestThatFit(all) {
  const items = [];
  let size = 0;
  for (let index = all.length - 1; index >= 0 && items.length < KEEP_ITEMS; index -= 1) {
    const item = all[index];
    if (item.optimistic || item.streaming) continue;
    try { size += JSON.stringify(item).length; } catch { break; }
    if (size > MAX_BYTES) break;
    items.push(item);
  }
  return items.reverse();
}

function flush() {
  timer = null;
  if (!cacheActive()) { pending.clear(); return; }
  const rows = [];
  for (const [id, { thread, agent }] of pending) {
    const items = newestThatFit(thread.items);
    if (!items.length) continue;
    const row = { id, items, hasEarlier: Boolean(thread.hasEarlier) || thread.items.length > items.length, context: thread.context || null, savedAt: Date.now(), epoch: cacheEpoch(), boot: bootPage(items, agent) };
    rows.push(row);
    rememberBootPage(row);
  }
  pending.clear();
  if (!rows.length) return;
  void run("readwrite", store => {
    for (const row of rows) store.put(row);
    // Keep the most recently shown chats only.
    const all = store.getAll();
    all.onsuccess = () => {
      const old = (all.result || []).sort((a, b) => b.savedAt - a.savedAt).slice(KEEP_CHATS);
      for (const row of old) store.delete(row.id);
    };
    return null;
  });
}

/** Forget a chat's saved page (it was deleted or could not be read any more). */
export function dropCachedPage(id) {
  pending.delete(id);
  if (!cacheActive()) return;
  try { if (JSON.parse(localStorage.getItem(BOOT_KEY) || 'null')?.id === id) localStorage.removeItem(BOOT_KEY); } catch { /* disabled storage */ }
  void run("readwrite", store => store.delete(id));
}

/** Sign-out removes message previews as well as sidebar titles. */
export function clearCachedPages() {
  accepting = false;
  pending.clear();
  clearTimeout(timer);
  timer = null;
  try { localStorage.removeItem(BOOT_KEY); } catch { /* disabled storage */ }
  // Even a blocked IDB clear cannot resurrect an older sign-in's page.
  try { localStorage.setItem(EPOCH_KEY, globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`); } catch { /* disabled storage */ }
  return run("readwrite", store => store.clear());
}
