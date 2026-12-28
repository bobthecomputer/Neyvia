// Injected by the native shell after every navigation. Independent of the app
// bundle and React: missing chunks or an empty root must not remove recovery.
(() => {
  if (window.__neyviaDesktopRecovery) return;
  const service = window.__NEYVIA_RECOVERY_SERVICE__;
  let busy = false, misses = 0, disconnected = false, emptySince = 0, healthySince = 0, reloading = false;
  // What the native shell knows about the service: {phase, message, log} from pc_service.rs. Null before it says so.
  let start = null;
  const key = 'neyvia.desktop.recovery:' + service;
  let saved = {};
  try { saved = JSON.parse(sessionStorage.getItem(key)) || {}; } catch {}
  const save = () => { try { sessionStorage.setItem(key, JSON.stringify(saved)); } catch {} };
  const identity = entry => entry && entry.builtAt + ':' + entry.js;
  const mounted = () => document.documentElement.dataset.neyviaBooted === 'true'
    && Boolean(document.getElementById('root')?.childElementCount)
    && !document.querySelector('.neyvia-recovery-screen');
  let seenModuleFailure;
  const retryDelay = attempts => Math.min(300000, 30000 * 2 ** Math.min(4, Math.max(0, attempts - 1)));
  function keepInput(input) {
    const key = input?.dataset?.neyviaDraftKey;
    if (!key?.startsWith('nx.draft.')) return;
    // The shell supplies its per-window store once mounted. Before that,
    // retain the raw recovery path for a page that failed during startup.
    const storage = window.__neyviaDesktopRecovery?.draftStorage || localStorage;
    if (input.value) storage.setItem(key, JSON.stringify(input.value));
    else storage.removeItem(key);
  }
  function keepDrafts() {
    try {
      for (const input of document.querySelectorAll('textarea[data-neyvia-draft-key]')) keepInput(input);
      return window.dispatchEvent(new Event('neyvia-before-reload', { cancelable: true }));
    } catch { return false; } // Keep the current page if its draft cannot be saved.
  }
  const invoke = (command, args) => window.__TAURI_INTERNALS__?.invoke(command, args).catch(() => {});
  const isLight = () => { try { return JSON.parse(localStorage.getItem('nx.os.theme')) === 'light'; } catch { return false; } };
  function press(text, action) {
    const button = document.createElement('button');
    button.textContent = text;
    button.style.cssText = 'font:inherit;color:inherit;background:transparent;border:1px solid currentColor;border-radius:8px;padding:8px 16px;cursor:pointer';
    button.onclick = action;
    return button;
  }
  const answer = now => {
    start = { phase: 'starting', message: 'Neyvia is starting.' };
    screen(true, start.message);
    invoke('desktop_service_retry', { now });
  };
  const startAgain = () => answer(false);
  // The service is away: say what the shell knows, and offer another try when it gave up.
  function away() {
    if (start?.phase === 'failed') screen(true, start.message, startAgain, start.log && 'Details for support: ' + start.log);
    // An older version went on in its own folder: pc_service.rs waits until the person says whose data to use.
    else if (start?.phase === 'choose') screen(true, start.message, [['Use the ones from the older Neyvia', () => answer(true)], ["Keep this version's", () => answer(false)]]);
    else screen(true, start?.message || undefined);
  }
  // An update waits for work in progress. The page stays usable, so this is a note and not a screen.
  function waiting() {
    let node = document.getElementById('neyvia-desktop-waiting');
    if (start?.phase !== 'waiting' || saved.waitingClosed) { node?.remove(); return; }
    if (node && node.dataset.message === start.message) return;
    node?.remove();
    node = document.createElement('div');
    node.id = 'neyvia-desktop-waiting';
    node.dataset.message = start.message;
    node.setAttribute('role', 'status');
    node.style.cssText = `position:fixed;right:16px;bottom:16px;z-index:2147483646;max-width:min(380px,calc(100vw - 32px));box-sizing:border-box;display:flex;flex-wrap:wrap;gap:12px;padding:16px;border:1px solid ${isLight() ? '#d8cfbd' : '#33443b'};border-radius:12px;background:${isLight() ? '#fffaf0' : '#16211b'};color:${isLight() ? '#1b211c' : '#edf2ea'};font:400 14px/1.5 Geist,Segoe UI,system-ui,sans-serif`;
    const text = document.createElement('div');
    text.textContent = start.message;
    text.style.cssText = 'flex:1 0 100%';
    node.appendChild(text);
    node.appendChild(press('Stop the work and switch now', () => { node.remove(); start = null; invoke('desktop_service_retry', { now: true }); }));
    node.appendChild(press('Keep working', () => { saved.waitingClosed = true; save(); node.remove(); }));
    document.documentElement.appendChild(node);
  }
  function screen(show, message = 'Reconnecting to Neyvia', retry = false, detail = '') {
    let node = document.getElementById('neyvia-desktop-reconnect');
    if (!show) { node?.remove(); return; }
    if (node && node.dataset.message === message) return;
    node?.remove();
    node = document.createElement('div');
    node.id = 'neyvia-desktop-reconnect';
    node.dataset.message = message;
    node.setAttribute('role', 'status');
    node.setAttribute('aria-live', 'polite');
    const light = isLight();
    node.style.cssText = `position:fixed;inset:0;z-index:2147483647;overflow:auto;overflow-wrap:anywhere;display:grid;grid-template-columns:minmax(0,640px);justify-content:center;justify-items:center;align-content:safe center;gap:16px;background:${light ? '#f7f2e8' : '#0d1612'};color:${light ? '#1b211c' : '#edf2ea'};font:500 18px/1.5 Geist,Segoe UI,system-ui,sans-serif;padding:24px;text-align:center`;
    node.textContent = message;
    if (Array.isArray(retry)) for (const [text, action] of retry) node.appendChild(press(text, action));
    else if (retry) node.appendChild(press('Try again', typeof retry === 'function' ? retry : () => { saved = {}; save(); reload(); }));
    if (detail) {
      const small = document.createElement('small');
      small.textContent = detail;
      small.style.cssText = 'font-size:13px;opacity:.75;user-select:text';
      node.appendChild(small);
    }
    document.documentElement.appendChild(node);
  }
  function reload() {
    if (reloading) return false;
    if (!keepDrafts()) { screen(false); return false; }
    reloading = true;
    screen(true);
    // Give the recovery state a paint before returning to the bundled loader.
    setTimeout(() => location.reload(), 250);
    return true;
  }
  async function check() {
    if (busy || reloading) return;
    // First-run's signed download UI does not need a PC service yet.
    if (document.querySelector('.nbp')) return;
    // The loader found somebody else's program on the port and loaded nothing from it.
    if (window.__NEYVIA_SERVICE_TAKEN__) {
      screen(true, 'Another account or program on this computer is using the connection Neyvia needs. Neyvia keeps running there after its window is closed, so sign out of that account, or close that program, then try again.', true);
      return;
    }
    busy = true;
    const controller = new AbortController();
    // A busy PC can take several seconds to answer. A timeout alone does not
    // establish that the service restarted, so it must not force a reload.
    const timer = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(service + '/desktop-entry.json', { cache: 'no-store', credentials: 'omit', signal: controller.signal });
      if (!response.ok) throw new Error('Service unavailable');
      const current = await response.json();
      if (typeof current.js !== 'string' || typeof current.builtAt !== 'string') throw new Error('Build unavailable');
      const loaded = window.__NEYVIA_UI_BUILD__;
      const root = document.getElementById('root');
      const empty = document.documentElement.dataset.neyviaBooted === 'true' && root && !root.childElementCount;
      emptySince = empty ? emptySince || Date.now() : 0;
      const newer = loaded && current.builtAt >= loaded.builtAt && identity(current) !== identity(loaded);
      const build = identity(current), now = Date.now();
      const failed = identity(window.__NEYVIA_UI_FAILED_BUILD__) === build;
      if (saved.buildRetry?.build !== build) saved.buildRetry = { build, attempts: 0, moduleErrors: 0, nextAt: 0 };
      const retry = saved.buildRetry;
      if (failed && seenModuleFailure !== build) {
        seenModuleFailure = build;
        retry.moduleErrors++;
        // Only real module failures count against the build. Entry timeouts
        // and successful bundled boots must remain eligible for later retry.
        retry.nextAt = Math.max(retry.nextAt, now + (retry.moduleErrors >= 2 ? 300000 : 60000));
        save();
      }
      const update = newer && now >= retry.nextAt;
      const reconnect = disconnected && !newer && !failed && now - (saved.reconnectAt || -30000) >= 30000;
      if (update || reconnect) {
        if (reload()) {
          if (update) { retry.attempts++; retry.nextAt = now + (retry.moduleErrors >= 2 ? 300000 : retryDelay(retry.attempts)); }
          if (reconnect) saved.reconnectAt = now;
          save();
        }
      } else if (emptySince && Date.now() - emptySince >= 5000) {
        const attempts = saved.emptyAttempts || 0;
        const delay = attempts === 0 ? 5000 : 30000;
        if (attempts < 2 && Date.now() - (saved.emptyAt || emptySince) >= delay) {
          saved.emptyAttempts = attempts + 1; saved.emptyAt = Date.now(); save(); reload();
        } else screen(true, attempts >= 2 ? "Neyvia couldn't open this screen." : 'Reconnecting to Neyvia', attempts >= 2);
      } else {
        screen(false);
        healthySince = !empty ? healthySince || Date.now() : 0;
        if (healthySince && Date.now() - healthySince >= 30000 && saved.emptyAttempts) {
          delete saved.emptyAttempts; delete saved.emptyAt; save();
        }
        if (!empty && identity(loaded) === build && document.documentElement.dataset.neyviaBooted === 'true') {
          delete saved.buildRetry; save();
        }
      }
      if (empty) healthySince = 0;
      disconnected = false;
      misses = 0;
    } catch {
      if (++misses >= 2 || start?.phase === 'failed' || start?.phase === 'choose') {
        if (!controller.signal.aborted) disconnected = true;
        away();
      }
    } finally { clearTimeout(timer); busy = false; }
  }
  window.__neyviaDesktopRecovery = {
    prepareReload: keepDrafts,
    recover() {
      // A responsive page acknowledges even when an attachment or storage
      // failure defers navigation. Native fallback is only for a dead VM.
      window.__TAURI_INTERNALS__?.invoke('desktop_window_alive', { ready: mounted(), serviceReady: window.__neyviaServiceAnswered === true }).catch(() => {});
      reload();
    },
    pulse(status) {
      // Evaluated by native code, so background JS timer throttling is not a
      // lost heartbeat. A dead renderer cannot answer and is reloaded natively.
      if (status) start = status;
      if (saved.waitingClosed && start && start.phase !== 'waiting') { delete saved.waitingClosed; save(); }
      waiting();
      window.__TAURI_INTERNALS__?.invoke('desktop_window_alive', { ready: mounted(), serviceReady: window.__neyviaServiceAnswered === true }).catch(() => {});
      void check();
    },
  };
  document.addEventListener('input', event => {
    try { keepInput(event.target); } catch {}
  }, true);
  window.addEventListener('online', check);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void check(); });
  window.__neyviaDesktopRecovery.pulse();
})();
