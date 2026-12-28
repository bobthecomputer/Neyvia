import { draftStorage } from './nxWindowDrafts.js';

// Per-profile recovery state. Explicit navigation (including Home) replaces it.
export const routeKey = 'nx.recovery.route.v1';
function reloadBlocker(window, document, storage = draftStorage) {
  try {
    for (const input of document.querySelectorAll('textarea[data-neyvia-draft-key]')) {
      const key = input.dataset.neyviaDraftKey;
      if (!key?.startsWith('nx.draft.')) continue;
      if (input.value) storage.setItem(key, JSON.stringify(input.value)); else storage.removeItem(key);
    }
    return window.dispatchEvent(new Event('neyvia-before-reload', { cancelable: true })) ? null : 'files';
  } catch { return 'storage'; }
}
export function saveDraftsForReload(window, document, storage) {
  return !reloadBlocker(window, document, storage);
}
/** A reload Neyvia does by itself. Typed words are saved first; files waiting in a message box live in memory only, so then the page
 *  stays as it is and NxUpdateLanded offers the reload. `why`: "update", or "part" when code for a part of the window did not arrive. */
export function reloadByItself(why, window, document, storage) {
  // Without the workspace on screen there is nothing to stay on, only an empty window.
  const blocker = reloadBlocker(window, document, storage);
  if (!blocker || (!document.querySelector('.nx-root') && !document.querySelector('textarea[data-neyvia-draft-key]'))) {
    window.location.reload();
    return true;
  }
  window.dispatchEvent(new CustomEvent('neyvia-reload-held', { detail: blocker === 'storage' ? blocker : why }));
  return false;
}
export function readRoute(location, storage, history, desktop = false) {
  const params = new URLSearchParams(location.search);
  let route = { chat: params.get('chat') || '', view: params.get('view') || '' };
  if (desktop && !params.has('chat') && !params.has('view')) {
    try {
      const saved = JSON.parse(storage.getItem(routeKey));
      if (saved && typeof saved.chat === 'string' && typeof saved.view === 'string') {
        route = { chat: saved.chat.slice(0, 500), view: saved.view.slice(0, 100) };
        for (const [key, value] of Object.entries(route)) if (value) params.set(key, value);
        history.replaceState(null, '', location.pathname + (params.size ? '?' + params : ''));
      }
    } catch { /* Storage may be unavailable; the explicit URL remains usable. */ }
  }
  return route;
}
export function saveRoute(route, storage) {
  try { storage.setItem(routeKey, JSON.stringify(route)); } catch {}
}
// Reading a skipped block's child rect forces its entire subtree to lay out.
// New thread wrappers have their own box; keep the old display:contents path.
const blockRect = node => node?.classList.contains('nx-thread-block')
  ? node.getBoundingClientRect() : node?.firstElementChild?.getBoundingClientRect();

export function scrollSnapshot(element, pinned) {
  const top = element.getBoundingClientRect().top;
  const block = [...element.querySelectorAll('[data-thread-block]')].find(node => blockRect(node)?.bottom > top);
  return { top: element.scrollTop, pinned, block: block?.dataset.threadBlock,
    offset: block ? blockRect(block).top - top : 0 };
}
export function restoreScroll(element, saved) {
  if (!saved) return true;
  if (saved.pinned) { element.scrollTop = element.scrollHeight; return true; }
  // A page boundary can split a collapsed group. Its first id changes when
  // earlier members arrive; the saved item still belongs to that same row.
  const member = saved.block ? JSON.stringify(saved.block.replace(/^agents:/, '')) : null;
  const block = [...element.querySelectorAll('[data-thread-block]')].find(node => node.dataset.threadBlock === saved.block
    || (member && node.dataset.threadMembers?.includes(member)));
  if (saved.block && !block?.firstElementChild) return false;
  element.scrollTop = block ? element.scrollTop + blockRect(block).top
    - element.getBoundingClientRect().top - saved.offset : saved.top;
  return true;
}

// Snapshot work includes layout reads and synchronous storage. Coalesce scroll
// events, but always flush the last position before a planned navigation.
export function scrollRecorder(save, delay = 150, timers = globalThis) {
  let timer = null;
  const flush = () => {
    if (timer !== null) timers.clearTimeout(timer);
    timer = null;
    save();
  };
  return {
    schedule() { if (timer === null) timer = timers.setTimeout(flush, delay); },
    flush,
    cancel() { if (timer !== null) timers.clearTimeout(timer); timer = null; },
  };
}
