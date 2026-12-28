// Observe the mounted shell after React commits, including async app loads.
// Event delivery identifies the requested subject; actual DOM is the witness.
import { useEffect, useRef } from 'react';
import { useOs } from './nxOsStore.js';
import { reportAppState } from './nxBus.js';
import { frameVisibility } from './nxFrameVisibility.js';
import { shellOutcomes } from './nxOutcomeObservation.js';

const deliveries = [];
const ACTIONS = new Set(['view.theme', 'view.arrange', 'view.scene', 'view.float', 'view.place', 'notes.open', 'onboarding.open', 'notify', 'pane.show', 'app.open', 'stage.close', 'mobile.preview']);
const runtimeId = `shell-${crypto.randomUUID()}`;
let readinessProbe = null;
const OBSERVE = 'nx:observe-shell';
export function shellDelivered(message) {
  if (!ACTIONS.has(message.action)) return;
  deliveries.push({ id: String(message.id), action: message.action, payload: message.payload });
  if (deliveries.length > 24) deliveries.shift();
  globalThis.window?.dispatchEvent(new Event(OBSERVE));
}
const visible = element => {
  if (!element) return false;
  const rect = element.getBoundingClientRect(), css = getComputedStyle(element);
  return rect.width > 0 && rect.height > 0 && css.display !== 'none' && css.visibility !== 'hidden';
};
// An agent's readiness probe must be answered by this actual mounted runtime.
export const shellReady = (expected, probeId) => {
  const ready = expected === runtimeId && visible(document.querySelector('.nx-root'));
  if (ready) {
    readinessProbe = String(probeId);
    window.dispatchEvent(new CustomEvent(OBSERVE, { detail: { fresh: true } }));
  }
  return ready;
};
const digest = async text => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))]
  .map(byte => byte.toString(16).padStart(2, '0')).join('');

export function useShellObservation(rootRef) {
  const state = useOs(value => value);
  const latest = useRef(state);
  latest.current = state;
  useEffect(() => { window.dispatchEvent(new Event(OBSERVE)); },
    [state.stage, state.windows, state.layout, state.density, state.theme, state.scenes, state.bubbles, state.bubbleOpen, state.onboarding, state.notices]);
  useEffect(() => {
    let cancelled = false;
    let timer = 0, revision = 0;
    const report = async () => {
      timer = 0;
      const measured = revision;
      const state = latest.current;
      const root = rootRef.current;
      if (!root || !visible(root)) return;
      const editor = root.querySelector('.nx-notes-text');
      const mini = root.querySelector('.nx-mini');
      const miniRect = mini?.getBoundingClientRect();
      const projected = {
        runtimeId, readinessProbe, deliveries: [...deliveries], stage: state.stage, windows: state.windows, layout: state.layout,
        density: state.density, theme: state.theme, scenes: state.scenes,
        bubbles: state.bubbles.map(row => row.id), bubbleOpen: state.bubbleOpen,
        onboarding: state.onboarding,
        dom: { mounted: true, visible: true, theme: root.getAttribute('data-nx-theme'), outcomes: shellOutcomes(root),
          stage: { mounted: visible(root.querySelector('.nx-stage-body')) && !root.querySelector('.nx-stage-loading, .nx-pane-honest'), app: state.stage?.app || null },
          windows: [...root.querySelectorAll('[data-window]')].map(element => ({ id: element.dataset.window, placement: element.dataset.placement, visible: visible(element), width: element.getBoundingClientRect().width, height: element.getBoundingClientRect().height })),
          surfaceBubbles: [...root.querySelectorAll('[data-bubble-for]')].filter(visible).map(element => element.dataset.bubbleFor),
          regions: [...root.querySelectorAll('[data-region], .nx-main')].filter(visible).map(element => ({
            id:element.dataset.region || 'main', side:element.dataset.side, x:element.getBoundingClientRect().x })),
          notes: { mounted:visible(editor), appMounted:visible(root.querySelector('.nx-notes')), textHash:editor ? await digest(editor.value) : null },
          bubbleMini: { mounted:visible(mini), sessionId:mini?.dataset.sessionId || null, winId:mini?.dataset.chatBubbleFor || null,
            x:miniRect?.x || 0, y:miniRect?.y || 0, width:miniRect?.width || 0, height:miniRect?.height || 0 },
          phone: { mounted:visible(root.querySelector('.nx-ms-phone')), frames:[...root.querySelectorAll('.nx-ms-phone iframe')].filter(visible).map(element => ({
            src:element.src, width:element.getBoundingClientRect().width, height:element.getBoundingClientRect().height,
            visibility:frameVisibility(element),
            runtime: { path:element.closest('.nx-ms-phone-box')?.dataset.previewPath || '',
              instance:element.closest('.nx-ms-phone-box')?.dataset.previewInstance || '',
              text:element.closest('.nx-ms-phone-box')?.dataset.previewText || '' },
          })) },
          setup: { mounted:visible(document.querySelector('.nx-onb')), step:document.querySelector('.nx-onb')?.dataset.step || '' },
          storage: { warningVisible:visible(document.querySelector('.neyvia-storage-warning')), text:document.querySelector('.neyvia-storage-warning')?.innerText || '' },
          bubbles: [...root.querySelectorAll('.nx-bubble-float')].filter(visible).map(element=>element.dataset.sessionId).filter(Boolean),
          notices: [...root.querySelectorAll('.nx-toast')].filter(visible).map(element=>({id:element.dataset.noticeId,text:element.querySelector('.nx-toast-text span')?.innerText || ''})),
        },
      };
      if (!cancelled && measured === revision) reportAppState('shell', projected);
    };
    const schedule = event => {
      if (['scroll', 'transitionend', 'animationend'].includes(event?.type)
          && event.target?.closest?.('.nx-thread, .nx-thread-wrap, .neyvia-message-body')) return;
      revision++;
      if (event?.detail?.fresh) { clearTimeout(timer); timer = 0; }
      if (!timer) timer = setTimeout(() => void report(), event?.detail?.fresh ? 0 : 80);
    };
    const root = rootRef.current;
    const observer = new MutationObserver(changes => {
      if (changes.some(change => {
        if (change.target.closest?.('.nx-thread, .nx-thread-wrap, .neyvia-message-body, .nx-sidebar')) return false;
        // Replacing a clock/progress text node is still text, not a new shell
        // surface. Explicit probes always measure the complete current DOM.
        return change.type === 'attributes' || [...change.addedNodes, ...change.removedNodes].some(node => node.nodeType === 1);
      })) schedule();
    });
    if (root) observer.observe(root, { childList: true, subtree: true, attributes: true,
      attributeFilter: ['class', 'style', 'data-nx-theme', 'data-placement', 'data-window'] });
    const events = ['input', 'change', 'scroll', 'transitionend', 'animationend'];
    for (const name of events) root?.addEventListener(name, schedule, true);
    window.addEventListener(OBSERVE, schedule);
    window.addEventListener('resize', schedule);
    schedule();
    return () => {
      cancelled = true; clearTimeout(timer); observer.disconnect();
      for (const name of events) root?.removeEventListener(name, schedule, true);
      window.removeEventListener(OBSERVE, schedule); window.removeEventListener('resize', schedule);
    };
  }, [rootRef]);
}
