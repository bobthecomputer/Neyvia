// The private entry caches only this neutral offline notice and branding.
// PC HTML, APIs, media, actions and sign-in responses are never cached or queued.
const CACHE = 'neyvia-phone-entry-1';
importScripts('/notification-worker.js');
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(['/offline.html', '/manifest.webmanifest', '/icons/neyvia-192.png', '/icons/neyvia-512.png', '/icons/neyvia-mark.svg'])));
  self.skipWaiting();
});
self.addEventListener('activate', event => { event.waitUntil(self.clients.claim()); });
self.addEventListener('message', event => { if (event.data?.type === 'SKIP_WAITING') self.skipWaiting(); });
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method === 'GET' && url.origin === self.location.origin
      && (url.pathname.startsWith('/icons/') || url.pathname === '/manifest.webmanifest')) {
    event.respondWith(fetch(event.request).catch(() => caches.match(event.request)));
    return;
  }
  if (event.request.mode !== 'navigate' || event.request.method !== 'GET') return;
  // The notice speaks of the entry itself, so an error answer brings it up only for the entry's own page: for a PC's page
  // the entry answers 502 or 503 with the reason.
  const own = url.pathname === '/' || url.pathname === '/phone';
  const notice = () => caches.match('/offline.html');
  event.respondWith(fetch(event.request).then(
    async response => (own && [502, 503, 504].includes(response.status) && await notice()) || response,
    async () => await notice() || Response.error(),
  ));
});
