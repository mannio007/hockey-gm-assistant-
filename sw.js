const CACHE = "hockey-gm-assistant-v2";
const FILES = ["./", "./index.html", "./manifest.json", "./icon.svg"];
self.addEventListener("install", event => event.waitUntil((async () => {
  const cache = await caches.open(CACHE);
  await cache.addAll(FILES);
  await self.skipWaiting();
})()));
self.addEventListener("activate", event => event.waitUntil((async () => {
  const keys = await caches.keys();
  await Promise.all(keys.filter(key => key.startsWith("hockey-gm-assistant-") && key !== CACHE).map(key => caches.delete(key)));
  await self.clients.claim();
})()));
self.addEventListener("fetch", event => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  const isData = url.pathname.endsWith("/data/players.json");
  const isPage = event.request.mode === "navigate" || url.pathname.endsWith("/index.html");
  if (isData || isPage) {
    event.respondWith((async () => {
      try {
        const response = await fetch(event.request, {cache:"no-store"});
        if (response.ok && !isData) {
          const cache = await caches.open(CACHE);
          cache.put(event.request, response.clone());
        }
        return response;
      } catch (error) {
        const cached = await caches.match(event.request);
        if (cached) return cached;
        throw error;
      }
    })());
  }
});