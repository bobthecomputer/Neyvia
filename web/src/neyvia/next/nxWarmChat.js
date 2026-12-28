import { openThread } from './nxStore.js';

// A chat starts loading when someone reaches for it, not when the click lands: a mouse resting on its row, the keyboard
// on it, or the press itself on a touch screen. By the time the click opens it, its messages are usually here.
const REST_MS = 110;
const AT_ONCE = 2;
const TARGET = '.nx-leaf[data-session-id] > .nx-leaf-head, [data-home-agent], [role="option"][data-chat]';
const idOf = element => element.dataset.homeAgent || element.dataset.chat || element.parentElement?.dataset.sessionId;

let timer = 0, wanted = '';
const loading = new Set();

function start() {
  const id = wanted;
  if (!id || loading.has(id) || loading.size >= AT_ONCE) return; // the one asked for last starts when a place is free
  wanted = '';
  loading.add(id);
  void openThread(id, { hovered: true }).catch(() => {}).finally(() => { loading.delete(id); start(); });
}

/** Load a chat because the pointer, the focus or the keyboard's selection is on it. Call it on every move: only a chat
 *  it rests on is loaded, two at once at most, and the last one asked for goes first. `preloadChat('')` forgets it. */
export function preloadChat(id) {
  clearTimeout(timer);
  wanted = id || '';
  if (wanted) timer = setTimeout(start, REST_MS);
}

export function warmChats(root) {
  if (!root) return () => {};
  let over = null;
  const rest = event => {
    const row = event.target.closest?.(TARGET) || null;
    if (row === over) return;
    over = row;
    preloadChat(row && (event.type === 'focusin' ? event.target.matches(':focus-visible') : event.pointerType === 'mouse') ? idOf(row) : '');
  };
  const press = event => {
    const row = event.target.closest?.(TARGET);
    if (!row || event.button) return;
    preloadChat('');
    void openThread(idOf(row));
  };
  root.addEventListener('pointerover', rest, { passive: true });
  root.addEventListener('focusin', rest, { passive: true });
  root.addEventListener('pointerdown', press, { passive: true });
  return () => { preloadChat(''); root.removeEventListener('pointerover', rest); root.removeEventListener('focusin', rest); root.removeEventListener('pointerdown', press); };
}
