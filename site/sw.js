// The build replaces both placeholders.
const VERSION = "__VERSION__";
const ASSETS = "__ASSETS__";
const SHELL_CACHE = `moaread-shell-${VERSION}`;
const DATA_CACHE = "moaread-data";
// Font files keep their names between releases. Raise the number when they are replaced.
const FONT_CACHE = "moaread-fonts-1";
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
      .filter((name) => name.startsWith("moaread-") && ![SHELL_CACHE, DATA_CACHE, FONT_CACHE].includes(name))
      .map((name) => caches.delete(name))))
    .then(() => self.clients.claim()));
});

// Cache each collection separately so an interrupted refresh keeps a complete pair.
const GENERATION = "X-Moaread-Generation";
async function collections(cache) {
  const groups = new Map();
  for (const key of await cache.keys()) {
    const url = new URL(key.url);
    const date = url.searchParams.get("generation");
    if (!date) continue;
    if (!groups.has(date)) groups.set(date, {date});
    const group = groups.get(date);
    if (url.pathname.endsWith("/archive.json")) group.archive = key;
    else {
      group.recent = key;
      group.single = url.searchParams.has("single");
    }
  }
  return [...groups.values()].sort((a, b) => Date.parse(b.date) - Date.parse(a.date));
}

const complete = group => group.recent && (group.single || group.archive);

async function prune(cache) {
  // Keep the two newest generations plus the latest complete one, even after repeated failures.
  const groups = await collections(cache);
  const backup = groups.find(complete);
  for (const group of groups.slice(2)) {
    if (group !== backup) {
      for (const key of [group.recent, group.archive]) if (key) await cache.delete(key);
    }
  }
}

async function fallback(request, cacheName, key) {
  const cache = await caches.open(cacheName);
  if (cacheName === SHELL_CACHE) return cache.match(key);
  if (!request.url.endsWith("/candidates.json")) {
    const groups = await collections(cache);
    const expected = request.headers.get(GENERATION);
    const group = expected ? groups.find(g => g.date === expected) : groups.find(complete);
    const match = request.url.endsWith("/archive.json")
      ? group?.archive : group?.recent || groups.find(g => g.recent)?.recent;
    if (match) key = match;
  }
  const saved = await cache.match(key);
  if (saved) return new Response(saved.body, {headers: {
    "Content-Type": "application/json", "X-Moaread-Cache": "hit",
  }});
}

function dataKey(request, data) {
  const url = new URL(request.url);
  if (url.pathname.endsWith("/candidates.json")) {
    if (!Array.isArray(data.candidates)) throw new Error("Invalid candidates");
    return request;
  }
  const archive = url.pathname.endsWith("/archive.json");
  const expected = request.headers.get(GENERATION);
  if (typeof data.generatedAt !== "string" || !Number.isFinite(Date.parse(data.generatedAt))
      || (expected && expected !== data.generatedAt)
      || !Array.isArray(data.articles) || !data.articles.length
      || !data.articles.every(a => a && typeof a.id === "string" && typeof a.title === "string"
        && typeof a.url === "string" && /^https?:\/\//i.test(a.url)
        && Array.isArray(a.sourceIds) && a.sourceIds.every(id => typeof id === "string")
        && (a.topics === undefined || (Array.isArray(a.topics) && a.topics.every(t => typeof t === "string")))
        && typeof a.publishedAt === "string" && Number.isFinite(Date.parse(a.publishedAt))
        && typeof a.summary === "string")
      || (!archive && (typeof data.hasArchive !== "boolean" || !Array.isArray(data.sources)
        || !data.sources.every(s => s && typeof s.id === "string" && typeof s.name === "string")))) {
    throw new Error("Invalid collection");
  }
  url.searchParams.set("generation", data.generatedAt);
  if (!archive && !data.hasArchive) url.searchParams.set("single", "1");
  return url.href;
}

async function fresh(request, cacheName, key = request) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  let response;
  try {
    response = await fetch(request, {signal: controller.signal});
    if (!response.ok) throw new Error("HTTP " + response.status);
    if (cacheName === DATA_CACHE) key = dataKey(request, await response.clone().json());
    else await response.clone().arrayBuffer();
  } catch (error) {
    const saved = await fallback(request, cacheName, key);
    if (saved) return saved;
    if (response && !response.ok) return response;
    throw error;
  } finally {
    clearTimeout(timer);
  }
  try {
    const cache = await caches.open(cacheName);
    await cache.put(key, response.clone());
    if (cacheName === DATA_CACHE) await prune(cache);
  } catch (error) {
    // A full disk must not hide an answer that did arrive.
    console.warn(error);
  }
  return response;
}

// Pages use a few of the many font files, so keep only the ones that were read.
async function font(request) {
  const saved = await caches.match(request);
  if (saved) return saved;
  const response = await fetch(request);
  if (response.ok) {
    const copy = response.clone();
    await caches.open(FONT_CACHE).then((cache) => cache.put(request, copy)).catch((error) => console.warn(error));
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
  } else if (LISTS.includes("./" + path) && !url.search) {
    // The generation in an archive request uniquely identifies immutable content.
    if (path.endsWith("/archive.json") && request.headers.get(GENERATION)) {
      event.respondWith(fallback(request, DATA_CACHE, request).catch(() => null)
        .then(saved => saved || fresh(request, DATA_CACHE)));
    } else event.respondWith(fresh(request, DATA_CACHE));
  } else if (path.startsWith("fonts/") && path.endsWith(".woff2")) {
    event.respondWith(font(request));
  } else if (url.searchParams.has("v")) {
    event.respondWith(caches.match(request).then((saved) => saved || fetch(request)));
  }
});
