// Garde la dernière version de l'appli pour l'ouvrir sans réseau.
const CACHE = "mwsj-1";
const FILES = ["./", "news.json", "icon.png"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

// Réseau d'abord ; au bout de 4 secondes ou sans réseau, la copie gardée.
self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const network = fetch(event.request).then(response => {
      if (response.ok) cache.put(event.request, response.clone());
      return response;
    });
    const saved = await cache.match(event.request, {ignoreSearch: true});
    if (!saved) return network;
    network.catch(() => {});
    const slow = new Promise(resolve => setTimeout(resolve, 4000, saved));
    return Promise.race([network, slow]).catch(() => saved);
  })());
});
