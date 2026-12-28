// Tabs on the same origin share a small connection pool. A hidden tab
// must give up its long-lived connections, including while in Safari's
// back/forward cache. The caller retains the last delivered event cursor.
export function whileVisible(start) {
  if (!globalThis.document?.addEventListener || !globalThis.window?.addEventListener) return start();
  let stop = null, away = false;
  const pause = () => { stop?.(); stop = null; };
  const sync = () => {
    if (away || document.hidden) pause();
    else if (!stop) stop = start();
  };
  const leave = () => { away = true; pause(); };
  const enter = () => { away = false; sync(); };
  document.addEventListener("visibilitychange", sync);
  window.addEventListener("pagehide", leave);
  window.addEventListener("pageshow", enter);
  sync();
  return () => {
    document.removeEventListener("visibilitychange", sync);
    window.removeEventListener("pagehide", leave);
    window.removeEventListener("pageshow", enter);
    pause();
  };
}
