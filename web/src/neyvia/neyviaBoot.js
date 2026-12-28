// The startup splash in index.html covers every loading step (bundle, auth,
// workspace snapshot, shell chunk, conversation list) as one screen, so the
// workspace never appears half-empty. Screens report here once they can.

import { clearReconnectState } from "./neyviaReconnect.js";

function boot() {
  return typeof window === "undefined" ? null : window.__neyviaBoot || null;
}

/** App code is running; reveal the workspace within `ms` even if content is slow. */
export function neyviaBootMounted(ms) {
  boot()?.mounted(ms);
}

/** Real content is on screen (conversation list loaded, or a screen that has none). */
export function neyviaBootReady() {
  // Reveal the saved look after the first font layout, while live data refreshes.
  if (typeof document !== 'undefined' && document.fonts && document.querySelector('.nx-root')) {
    requestAnimationFrame(() => { void document.fonts.ready.then(() => boot()?.ready()); });
  } else boot()?.ready();
  clearReconnectState(); // opened: a later failure starts again from a short wait
  const candidate = typeof window === "undefined" ? null : window.location.pathname.match(/^\/api\/neyvia-update\/preview\/(\d{8}-\d{6})\/control$/);
  if (candidate && window.parent !== window && document.querySelector(".nx-root")) {
    window.parent.postMessage({ type: "neyvia-candidate-ready", stamp: candidate[1] }, "*");
  }
}
