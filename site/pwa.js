// Only published builds carry a content version, so local files are never cached.
export function registerWorker() {
  const version = new URL(import.meta.url).searchParams.get("v");
  if (!version || !("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("./sw.js").catch((error) => console.warn(error));
}
