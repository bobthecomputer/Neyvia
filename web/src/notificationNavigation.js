/** A notification was pressed, and its worker asks this window to go there. Neyvia opens the chat in place, so what is
 *  typed or attached stays; any other page loads the address. A PC's worker cannot navigate the private entry's window. */
export function installNotificationNavigation(w) {
  if (w.top !== w || !w.navigator.serviceWorker || w.__TAURI_INTERNALS__) return;
  w.navigator.serviceWorker.addEventListener('message', event => {
    if (event.origin !== w.location.origin || event.data?.type !== 'neyvia:notification-open') return;
    let target;
    try { target = new URL(event.data.url, w.location.origin); } catch { return; }
    if (target.origin !== w.location.origin || !/^https?:$/.test(target.protocol)) return;
    event.ports?.[0]?.postMessage({ ok: true });
    if (target.href === w.location.href) return;
    const taken = target.pathname === w.location.pathname
      && !w.dispatchEvent(new w.CustomEvent('neyvia:open-address', { cancelable: true, detail: target.href })); // nxNotifications.js
    if (!taken) w.location.assign(target.href);
  });
}
