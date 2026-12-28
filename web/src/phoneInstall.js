// Capture Chrome's one-use install event before the deferred workspace loads.
// Safari has no equivalent prompt; its Home Screen action stays in Share.
let state = { prompt: null, installed: false };
const listeners = new Set();
const emit = patch => { state = { ...state, ...patch }; for (const listener of listeners) listener(); };
export const installSnapshot = () => state;
export const subscribeInstall = listener => { listeners.add(listener); return () => listeners.delete(listener); };

export function phoneInstallPlatform(navigator, standalone = false) {
  if (standalone || navigator.standalone) return 'installed';
  const ua = navigator.userAgent || '';
  if (/iPhone|iPad|iPod/i.test(ua) || /Macintosh/i.test(ua) && navigator.maxTouchPoints > 1) return 'ios';
  if (/Android/i.test(ua)) return 'android';
  return 'other';
}

export function captureInstall(window) {
  if (!window?.addEventListener) return;
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    emit({ prompt: event });
  });
  window.addEventListener('appinstalled', () => emit({ prompt: null, installed: true }));
}

export async function requestPhoneInstall() {
  const prompt = state.prompt;
  if (!prompt) return 'unavailable';
  // Each browser event can be consumed once, including a cancelled prompt.
  emit({ prompt: null });
  await prompt.prompt();
  return (await prompt.userChoice)?.outcome || 'dismissed';
}
