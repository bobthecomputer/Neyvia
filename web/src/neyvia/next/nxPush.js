// The permission request belongs to the Connect tap, including in a Home Screen app.
export function pushEnvironment() {
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1;
  if (!window.isSecureContext) return 'Open Neyvia at its HTTPS address to get messages here.';
  if (ios && !navigator.standalone && !window.matchMedia('(display-mode: standalone)').matches) return 'On iPhone or iPad: Share → Add to Home Screen, then open Neyvia from that icon and tap Connect this device.';
  if (!window.Notification || !navigator.serviceWorker || !window.PushManager) return 'This browser cannot get messages while Neyvia is closed. Open Neyvia in Safari on iPhone or Chrome on Android.';
  if (Notification.permission === 'denied') return 'Notifications are blocked. Allow Neyvia in your phone or browser notification settings, then try again.';
  return '';
}

export function subscriptionRecord(subscription) {
  return { subscription: subscription.toJSON(), userAgent: navigator.userAgent,
    ...(window.__NEYVIA_PHONE_PC__ ? { phonePc: window.__NEYVIA_PHONE_PC__ } : {}) };
}

export async function getPushRegistration(create = false) {
  const pc = window.__NEYVIA_PHONE_PC__;
  const scope = pc ? `/pc/${encodeURIComponent(pc)}/` : '/';
  let registration = await navigator.serviceWorker.getRegistration(scope);
  // A root worker also matches a PC URL; each PC needs its own sender key and subscription.
  if (registration?.scope && new URL(registration.scope).pathname !== scope) registration = null;
  return registration || (create ? navigator.serviceWorker.register('/service-worker.js', { scope }) : null);
}

async function activeRegistration(registration) {
  const worker = registration.installing || registration.waiting || registration.active;
  if (worker?.state === 'activated') return;
  if (!worker) throw new Error('The notification service is not available. Tap Connect this device again.');
  let timer, changed;
  try {
    await new Promise((resolve, reject) => {
      changed = () => { if (worker.state === 'activated') resolve(); else if (worker.state === 'redundant') reject(new Error('The notification service stopped. Tap Connect this device again.')); };
      worker.addEventListener('statechange', changed);
      timer = setTimeout(() => reject(new Error('The notification service is still starting. Tap Connect this device again.')), 8000);
      changed();
    });
  } finally { clearTimeout(timer); worker.removeEventListener('statechange', changed); }
}

export async function connectPush(push, call) {
  const reason = pushEnvironment();
  if (reason) throw new Error(reason);
  if (!push?.senderConfigured || !push.publicKey) throw new Error('Set it up on the PC first, then connect this device.');
  // Keep this before any network or service-worker await: iOS requires a direct user gesture.
  const permission = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
  if (permission !== 'granted') throw new Error('Notifications were not allowed. Tap Connect this device when you are ready to allow them.');
  const registration = await getPushRegistration(true);
  await activeRegistration(registration);
  const raw = atob(push.publicKey.replace(/-/g, '+').replace(/_/g, '/'));
  const existing = await registration.pushManager.getSubscription();
  const subscription = existing || await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: Uint8Array.from(raw, letter => letter.charCodeAt(0)) });
  // Re-saving an existing subscription repairs a lost server record without another permission prompt.
  await call('record_web_push_subscription_command', subscriptionRecord(subscription));
  return subscription;
}
