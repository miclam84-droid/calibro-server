// Matter Lab Service Worker v7 — offline senza copia in cache: risposta 503 valida; /admin/* fuori dal SW
const CACHE = 'matter-lab-v7';
const PRECACHE = ['/static/manifest.json'];

// Rete assente e risorsa non in cache: caches.match dà undefined e respondWith(undefined)
// fa «TypeError: Failed to convert value to 'Response'». Qui diamo sempre una Response valida.
function dallaCacheOOffline(req) {
  return caches.match(req).then(r => r || new Response('Sei offline: questa pagina non è disponibile senza connessione.', {
    status: 503,
    statusText: 'Service Unavailable',
    headers: { 'Content-Type': 'text/plain; charset=utf-8' }
  }));
}

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(PRECACHE)));
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys =>
    Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))
  ));
  self.clients.claim();
});

self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET') return;
  if (e.request.url.includes('/v1/') || e.request.url.includes('/chiedi')) return;
  if (e.request.url.endsWith('/app') || e.request.url.includes('/app?')) return;
  // Pagine di amministrazione: sempre e solo dalla rete, mai dal service worker.
  const path = new URL(e.request.url).pathname;
  if (path === '/admin' || path.startsWith('/admin/')) return;

  // JS e CSS (core + moduli lazy matter-*.js): network-first, MA salva in cache la copia fresca
  // così i moduli sono disponibili OFFLINE dopo il primo caricamento online.
  const url = e.request.url;
  const isAsset = url.includes('/static/') && (url.includes('.js') || url.includes('.css'));
  if (isAsset) {
    e.respondWith(
      fetch(e.request).then(resp => {
        // salvo la copia fresca in cache (per l'offline)
        const copy = resp.clone();
        caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
        return resp;
      }).catch(() => dallaCacheOOffline(e.request))  // offline: servo dalla cache (o 503)
    );
    return;
  }

  e.respondWith(
    fetch(e.request).catch(() => dallaCacheOOffline(e.request))
  );
});
