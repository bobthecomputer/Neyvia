// Recorded changes wake summary readers, including changes in chats not open here.
// Deltas alone are not milestones. Active readers also reconcile on a bounded clock.
export const SUMMARY_INTERVAL_MS = 45000;
export const SUMMARY_BURST_MS = 800;
const listeners = new Set();
export const subscribeSummaryChanges = listener => { listeners.add(listener); return () => listeners.delete(listener); };
export function summaryChanged(event) {
  const id = event.sessionId || event.session?.id;
  if (!id || !['item.added', 'item.updated', 'item.removed', 'run.state', 'session.updated', 'digest.updated', 'sidebar.refreshed'].includes(event.type)) return;
  if (event.item?.kind === 'reasoning') return;
  for (const listener of listeners) listener(id, event);
}

/** Leading bounded debounce: a continuous burst cannot postpone a read forever. */
export function refreshClock(read, { every = SUMMARY_INTERVAL_MS, burst = SUMMARY_BURST_MS,
  visible = () => !globalThis.document?.hidden, timer = globalThis } = {}) {
  let active = false, stopped = false, pending = null, periodic = null, busy = false, again = false;
  const clear = () => { timer.clearTimeout(periodic); periodic = null; };
  const schedule = () => { clear(); if (active && !stopped) periodic = timer.setTimeout(run, every); };
  async function run() {
    timer.clearTimeout(pending); pending = null;
    if (stopped) return;
    if (!visible()) { schedule(); return; }
    if (busy) { again = true; return; }
    clear(); busy = true;
    try { await read(); } catch {
      // Readers own their error state. A rejected read must not escape a timer
      // or trigger an immediate retry; the next event or active tick can retry.
    } finally {
      busy = false;
      if (again && !stopped) { again = false; nudge(); }
      schedule();
    }
  }
  function nudge() { if (!stopped && pending == null) pending = timer.setTimeout(run, burst); }
  return {
    nudge,
    setActive(value) { if (active === Boolean(value)) return; active = Boolean(value); schedule(); },
    stop() { stopped = true; clear(); timer.clearTimeout(pending); pending = null; },
  };
}
