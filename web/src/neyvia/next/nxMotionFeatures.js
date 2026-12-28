// Motion's animation features (layout animations included), loaded after the
// shell's first paint so they don't weigh on startup (LazyMotion in NxShell).
export { domMax as default } from "motion/react";

// Observe only row state changes, never streamed text or the whole document.
// Seed on mount: loading a finished chat is not a fresh completion. Identity
// survives a row moving between Home groups; each observed finish plays once.
export function observeRowMotion(root) {
  if (!root) return () => {};
  const selector = '.nx-leaf[data-session-id], [data-home-agent]';
  const states = new Map();
  let frame = 0;
  const scan = () => {
    frame = 0;
    for (const element of root.querySelectorAll(selector)) {
      const home = element.hasAttribute('data-home-agent');
      const key = `${home ? 'home' : 'side'}:${element.dataset.homeAgent || element.dataset.sessionId}`;
      const state = home ? element.dataset.nxState : element.classList.contains('is-running') ? 'working' : element.classList.contains('is-ok') ? 'done' : 'other';
      const previous = states.get(key);
      if (state === 'working' && previous !== 'working') element.removeAttribute('data-nx-settled');
      if (previous === 'working' && ['idle', 'done', 'completed'].includes(state)) element.classList.add('nx-effect-finish');
      states.set(key, state);
    }
  };
  scan();
  const relevant = node => node.nodeType === 1 && (node.matches(selector) || node.querySelector(selector));
  const observer = new MutationObserver(records => {
    if (!frame && records.some(record => record.type === 'attributes' ? record.target.matches(selector) : [...record.addedNodes].some(relevant))) frame = requestAnimationFrame(scan);
  });
  observer.observe(root, { subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'data-nx-state'] });
  const finished = event => {
    if (event.animationName !== 'nx-finish') return;
    // Do not expose the theme's entrance animation again when finish ends.
    event.target.setAttribute('data-nx-settled', '');
    event.target.classList.remove('nx-effect-finish');
  };
  root.addEventListener('animationend', finished);
  return () => { observer.disconnect(); cancelAnimationFrame(frame); root.removeEventListener('animationend', finished); };
}
