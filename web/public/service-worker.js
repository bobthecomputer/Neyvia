// A new name whenever one of these files changes: the copies under the old name are then dropped (activate).
const CACHE_NAME = "neyvia-pwa-entry-4";
const APP_SHELL = ["/offline.html", "/manifest.webmanifest", "/icons/neyvia-192.png", "/icons/neyvia-512.png"];
// Push display, taps and question replies are shared with the private phone entry.
importScripts("/notification-worker.js");

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key)))),
  );
  self.clients.claim();
});

self.addEventListener("message", event => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

// "The PC can't be reached", also when a forwarder (Tailscale, a proxy) answers in its place because Neyvia is closed there.
const AWAY = [502, 503, 504];
const offline = () => caches.match("/offline.html");

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api") || url.pathname === "/health") return;
  // Asked for fresh, answered fresh: a kept copy of the newest interface's date would hide every update.
  if (url.pathname === "/desktop-entry.json" || request.cache === "no-store") return;

  if (request.mode === "navigate") {
    const own = request.destination !== "iframe"; // a page shown inside Neyvia keeps its own error
    event.respondWith(fetch(request).then(
      async response => (own && AWAY.includes(response.status) && await offline()) || response,
      async () => await offline() || Response.error(),
    ));
    return;
  }

  if (url.pathname.startsWith("/assets/") || /\.(?:js|css|html?)$/i.test(url.pathname)) {
    event.respondWith(fetch(request).catch(() => caches.match(request)));
    return;
  }

  // Everything else (icons, the manifest, the tour's pictures) must refresh after an update too; the kept copy is for
  // when the PC is away.
  event.respondWith(fetch(request, { cache: "no-cache" }).then(response => {
    if (response.status === 200) {
      const copy = response.clone();
      void caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
    }
    return response;
  }).catch(async () => await caches.match(request) || Response.error()));
});
