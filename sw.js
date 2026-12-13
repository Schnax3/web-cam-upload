// Service Worker der Foto-Seite: Die Seite selbst funktioniert auch bei kurzem Verbindungsabbruch weiter.
// Foto, Logos und Profil werden nur im Browser des Besuchers zwischengespeichert (höchstens 15 Minuten, ein Foto nur bis zum Ablauf der Server-Frist).
const SHELL = "wcu-shell-v1", DATA = "wcu-data-v1", MAX_AGE_MS = 15 * 60 * 1000;
const SHELL_FILES = ["foto.html", "style.css", "config.js"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => Promise.allSettled(SHELL_FILES.map((f) => c.add(f)))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== SHELL && k !== DATA).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});

const isData = (u) => /^\/(img\/[A-Za-z0-9_-]+|logo\/[a-z]+\.svg|profile)$/.test(u.pathname);

async function trim(cache) {
  for (const req of await cache.keys()) {
    const r = await cache.match(req);
    if (!r || Date.now() - Number(r.headers.get("x-cached-at") || 0) > MAX_AGE_MS) await cache.delete(req);
  }
}

async function dataFetch(request, url) {
  const cache = await caches.open(DATA);
  try {
    const res = await fetch(request);
    if (res.ok) {
      const headers = new Headers(res.headers);
      headers.set("x-cached-at", String(Date.now()));
      const copy = new Response(await res.clone().blob(), { status: 200, headers });
      await cache.put(url.href, copy);
      trim(cache);
    }
    if (res.status < 500) return res;
  } catch (err) { /* offline: Cache */ }
  const hit = await cache.match(url.href);
  if (!hit) return Response.error();
  const age = Date.now() - Number(hit.headers.get("x-cached-at") || 0);
  if (age > MAX_AGE_MS) return Response.error();
  const headers = new Headers(hit.headers);
  if (url.pathname.startsWith("/img/")) {
    const left = parseInt(headers.get("X-Expires-In") || "", 10);
    if (left >= 0) {
      const rest = left - Math.floor(age / 1000);
      if (rest <= 0) return new Response("", { status: 404 }); // Frist des Servers ist um
      headers.set("X-Expires-In", String(rest));
    }
  }
  return new Response(await hit.blob(), { status: 200, headers });
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin === self.location.origin) {
    if (!/\/(foto\.html|style\.css|config\.js)?$/.test(url.pathname) && !SHELL_FILES.some((f) => url.pathname.endsWith(f))) return;
    e.respondWith(fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(SHELL).then((c) => c.put(req, copy, {})); }
      return res;
    }).catch(() => caches.match(req, { ignoreSearch: true })));
  } else if (isData(url)) {
    e.respondWith(dataFetch(req, url));
  }
});
