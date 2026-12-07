// Short forms: SW = service worker; QUA-4 = offline operation requirement.
// Service worker for the driver screen (QUA-4): keeps the last copy of
// /driver and the static files so the page still opens without signal.
// Writes never go through the cache; they use the IndexedDB outbox.
const CACHE = "ro-driver-v6";  // bump on every release so phones fetch new files
const SHELL = [
  "/driver", "/static/css/app.css", "/static/js/core/app.js", "/static/js/pages/driver.js",
  "/static/css/base/tokens.css", "/static/css/base/elements.css", "/static/css/layout/frame.css",
  "/static/css/components/forms.css", "/static/css/components/status.css", "/static/css/pages/driver.css",
  "/static/css/utilities/responsive.css",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).catch(() => {}));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))));
  self.clients.claim();
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (url.pathname === "/driver") {
    // network first, fall back to the last good copy
    e.respondWith(
      fetch(req).then((res) => {
        if (res.ok && !res.redirected) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put("/driver", copy)); }
        return res;
      }).catch(() => caches.match("/driver"))
    );
    return;
  }
  if (url.pathname.startsWith("/static/")) {
    // network first so updated files arrive; the cache is only the offline fallback
    e.respondWith(fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req, { ignoreSearch: true })));  // ignore ?v= cache-busting
  }
});
