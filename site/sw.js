// The build replaces both placeholders.
const VERSION = "__VERSION__";
const ASSETS = "__ASSETS__";
const SHELL_CACHE = `moaread-shell-${VERSION}`;
const DATA_CACHE = "moaread-data";
const LISTS = ["./data/articles.json", "./data/archive.json", "./data/candidates.json"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL_CACHE)
    .then((cache) => cache.addAll(ASSETS.map((url) => new Request(url, { cache: "reload" }))))
    // The first visit loads its lists before this worker can see the requests.
    .then(() => Promise.all(LISTS.map((url) => fresh(new Request(url, { cache: "no-cache" }), DATA_CACHE).catch(() => {}))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names
      .filter((name) => name.startsWith("moaread-") && ![SHELL_CACHE, DATA_CACHE].includes(name))
      .map((name) => caches.delete(name))))
    .then(() => self.clients.claim()));
});

// Prefer the network; keep the last good answer for offline reading.
async function fresh(request, cacheName, key = request) {
  let response;
  try {
    response = await fetch(request);
  } catch (error) {
    const saved = await caches.match(key, { cacheName });
    if (saved) return saved;
    throw error;
  }
  if (response.ok) {
    try {
      const copy = response.clone();
      await (await caches.open(cacheName)).put(key, copy);
    } catch (error) {
      // A full disk must not hide an answer that did arrive.
      console.warn(error);
    }
  }
  return response;
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  const root = new URL(self.registration.scope);
  if (request.method !== "GET" || url.origin !== root.origin || !url.pathname.startsWith(root.pathname)) return;
  const path = url.pathname.slice(root.pathname.length);
  if (request.mode === "navigate" && (path === "" || path === "index.html")) {
    event.respondWith(fresh(request, SHELL_CACHE, root.href));
  } else if (/^data\/\w+\.json$/.test(path)) {
    event.respondWith(fresh(request, DATA_CACHE));
  } else if (url.searchParams.has("v")) {
    event.respondWith(caches.match(request).then((saved) => saved || fetch(request)));
  }
});
