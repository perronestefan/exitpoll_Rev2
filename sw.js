// Real Time — Service Worker
// Strategy:
//   • API calls  → network-first (fresh data), fallback to cache if offline
//   • Shell/HTML → cache-first (instant load), update in background
//   • Training pages → cache-first

const CACHE = 'realtime-v1';
const SHELL = [
  '/',
  '/manifest.json',
  '/Training_Osservatore.html',
  '/Training_Rappresentante.html',
  '/Training_Supervisore.html',
  'https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.2/socket.io.min.js',
];

// ── INSTALL: pre-cache shell ───────────────────────────────
self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

// ── ACTIVATE: clean old caches ────────────────────────────
self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

// ── FETCH ─────────────────────────────────────────────────
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);

  // Skip non-GET and WebSocket upgrade requests
  if (e.request.method !== 'GET') return;
  if (e.request.headers.get('upgrade') === 'websocket') return;

  // API calls: network-first, fall back to cache (read-only GETs like /api/config)
  if (url.pathname.startsWith('/api/') || url.pathname === '/ping') {
    e.respondWith(
      fetch(e.request)
        .then(resp => {
          // Cache successful GET API responses (config, voti, seggi)
          if (resp.ok) {
            const clone = resp.clone();
            caches.open(CACHE).then(c => c.put(e.request, clone));
          }
          return resp;
        })
        .catch(() => caches.match(e.request))
    );
    return;
  }

  // Shell / Training pages: cache-first, network fallback + background update
  e.respondWith(
    caches.match(e.request).then(cached => {
      const networkFetch = fetch(e.request).then(resp => {
        if (resp.ok) {
          const clone = resp.clone();
          caches.open(CACHE).then(c => c.put(e.request, clone));
        }
        return resp;
      });
      return cached || networkFetch;
    })
  );
});
