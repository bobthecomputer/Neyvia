// Night Shift reads shared across the home widget, the board, the morning recap and Settings (15 Oct, T12).
// The live service was seen answering nightshift_recap_command nine times in 20 s and the 287 KB summary five
// times, because every mounted panel re-read on every task event: all other calls queued 9–29 s behind them.
// Pure module (no React): one in-flight request per command and payload, a short cache of the last answer, and
// the pacing rule for event-driven reloads. Contract nightshift.reads.shared (proofs_nightshift_loop).

export const READ_CACHE_MS = 5000;      // a second reader within this window gets the same answer, no call
export const MIN_RELOAD_MS = 30000;     // event-driven reloads of one command: no faster than this while visible
export const SETTLE_MS = 250;           // a burst of task events (a tick releases dependents) settles into one read

const inflight = new Map();
const cache = new Map();
const stats = { calls: 0, shared: 0, cached: 0 };

export const readKey = (action, payload) => `${action}:${JSON.stringify(payload || {})}`;

/** Which Night Shift commands are reads: the saved board, one task, the summary, the recap, and the budget policy. */
export function isNightShiftRead(action, payload = {}) {
  if (action === "resources") return !Object.keys(payload || {}).length;
  if (action === "suggestions") return ["list", "queue"].includes(payload?.op);
  return ["tasks", "task", "summary", "recap"].includes(action) && !payload?.op;
}

/**
 * Call `call(action, payload)` at most once at a time per key, and at most once per `maxAge` unless forced.
 * Concurrent readers share the pending promise; a failed call caches nothing, so the next reader retries.
 */
export function sharedRead(call, action, payload = {}, { maxAge = READ_CACHE_MS, force = false, now = Date.now() } = {}) {
  const key = readKey(action, payload);
  const hit = cache.get(key);
  if (!force && hit && now - hit.at <= maxAge) { stats.cached += 1; return Promise.resolve(hit.value); }
  const pending = inflight.get(key);
  if (pending) { stats.shared += 1; return pending; }
  stats.calls += 1;
  const promise = Promise.resolve().then(() => call(action, payload)).then(value => {
    cache.set(key, { at: Date.now(), value });
    inflight.delete(key);
    return value;
  }, error => { inflight.delete(key); throw error; });
  inflight.set(key, promise);
  return promise;
}

/** After a write, every cached read is stale: the next reader calls again. `action` limits it to one command. */
export function forgetReads(action = "") {
  for (const key of [...cache.keys()]) if (!action || key.startsWith(action + ":")) cache.delete(key);
}

/** How long to wait before reloading after an event: a short settle, and never sooner than MIN_RELOAD_MS after the last load. */
export function reloadDelay(lastLoadedAt, now = Date.now(), min = MIN_RELOAD_MS, settle = SETTLE_MS) {
  if (!lastLoadedAt) return settle;
  return Math.max(settle, lastLoadedAt + min - now);
}

export const readStats = () => ({ ...stats });
export function resetReads() { inflight.clear(); cache.clear(); stats.calls = 0; stats.shared = 0; stats.cached = 0; }
