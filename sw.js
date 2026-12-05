// Netwerk eerst (zodat een nieuw verhaal meteen zichtbaar is), met de cache als terugval voor offline lezen.
const CACHE = "mythen-v5";
const SCHIL = ["./", "index.html", "styles.css?v=3", "app.js?v=4", "verhaal.css?v=5", "luister.js?v=1", "manifest.webmanifest", "data/verhalen.json", "data/figuren.json", "data/pantheons.json"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SCHIL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  // Luisterboeken laat de browser zelf ophalen (in stukjes, zodat doorspoelen werkt); die horen niet in de cache.
  if (url.pathname.includes("/audio/") || e.request.headers.has("range")) return;
  e.respondWith(
    fetch(e.request)
      .then((r) => { const kopie = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, kopie)); return r; })
      .catch(() => caches.match(e.request))
  );
});
