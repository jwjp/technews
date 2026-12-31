import { $, state, topicKeys, HOME, PAGE_SIZE } from "./state.js";

// The address names the list, and each history entry remembers where the reader was in it.
// Phones drop a background tab while an article is open, so this has to survive a reload.
const RETURN_TIME = 6 * 60 * 60 * 1000;
const filters = ["query", "days", "originFilter", "company", "folder", "discoverySection"];
let pending = null;
let leaving = false;
let ready = false;
let timer;

const known = view => typeof view === "string" && !!document.querySelector(`.nav-item[data-view="${CSS.escape(view)}"]`);
const address = view => location.pathname + location.search + (view === HOME ? "" : `#${view}`);

function write(method, entry, url) {
  try {
    history[method](entry, "", url);
  } catch (error) {
    // Safari refuses too many changes in a short time. The list itself still works.
    console.warn(error);
  }
}

function firstVisible() {
  const edge = $(".site-header").getBoundingClientRect().bottom;
  for (const node of document.querySelectorAll("#main-content [data-article-id]")) {
    if (!node.offsetParent) continue;
    const box = node.getBoundingClientRect();
    if (box.bottom > edge) return { id: node.dataset.articleId, offset: box.top };
  }
  return null;
}

/** Until the reader moves, an entry still waiting to be restored is the better record. */
function remember() {
  clearTimeout(timer);
  if (!ready || pending || leaving) return;
  const topic = topicKeys[state.view];
  write("replaceState", {
    view: state.view, at: Date.now(), y: scrollY, count: state.visibleCount,
    anchor: scrollY > 0 ? firstVisible() : null,
    interestOnly: state.interestOnly, topic: topic ? state[topic] : "",
    filters: Object.fromEntries(filters.map(key => [key, state[key] || ""])),
  });
}

/** Open a list the reader chose, as a step that the back button can undo. */
export function visit(view) {
  if (view !== state.view) {
    remember();
    write("pushState", { view }, address(view));
  }
  pending = null;
  state.view = view;
  state.visibleCount = PAGE_SIZE;
}

/** Show another list without adding a step. */
export function replaceView(view) {
  pending = null;
  state.view = view;
  write("replaceState", { view }, address(view));
}

/** Take the list, filters and position from the current history entry, or the list from the address. */
export function enter(entry = history.state) {
  clearTimeout(timer);
  const named = location.hash.slice(1);
  state.view = [entry?.view, named, HOME].find(known);
  state.visibleCount = PAGE_SIZE;
  pending = null;
  if (!entry?.filters) return;
  for (const key of filters) if (typeof entry.filters[key] === "string") state[key] = entry.filters[key];
  if (!["tech", "economy"].includes(state.discoverySection)) state.discoverySection = "tech";
  state.interestOnly = entry.interestOnly === true;
  const topic = topicKeys[state.view];
  if (topic && typeof entry.topic === "string") state[topic] = entry.topic;
  // Much later the reader is back for what is new, not for the old place.
  if (!(entry.y > 0) || !(Date.now() - entry.at < RETURN_TIME)) return;
  pending = entry;
  if (Number.isSafeInteger(entry.count)) state.visibleCount = Math.max(PAGE_SIZE, entry.count);
}

/** The article the list has to reach before the position can be restored. */
export const awaited = () => pending?.anchor?.id;

/** Go back to the remembered article. New items may have pushed it down, so its height alone is not enough. */
export function settle(last = false) {
  ready = true;
  if (!pending) return;
  const { anchor, y } = pending;
  const node = anchor && [...document.querySelectorAll(`#main-content [data-article-id="${CSS.escape(anchor.id)}"]`)]
    .find(item => item.offsetParent);
  if (node) window.scrollTo({ top: scrollY + node.getBoundingClientRect().top - anchor.offset, behavior: "instant" });
  else if (last) window.scrollTo({ top: y, behavior: "instant" });
  if (last) pending = null;
}

/** Reload the same list from its top. */
export function restart() {
  write("replaceState", { view: state.view });
  leaving = true;
  location.reload();
}

export function followHistory(show) {
  history.scrollRestoration = "manual";
  window.addEventListener("popstate", event => { enter(event.state); show(); });
  window.addEventListener("scroll", () => { clearTimeout(timer); timer = setTimeout(remember, 250); }, { passive: true });
  window.addEventListener("pagehide", remember);
  document.addEventListener("visibilitychange", () => { if (document.hidden) remember(); });
  // Late content must not pull the page away from a reader who has started to move.
  for (const type of ["wheel", "touchstart", "pointerdown", "keydown"]) {
    window.addEventListener(type, () => { if (ready) pending = null; }, { passive: true, capture: true });
  }
}
