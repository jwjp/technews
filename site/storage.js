import { $, state, topPeriods, STORAGE_KEY } from "./state.js";
import { applyTheme, showToast } from "./ui.js";
export function restoreState() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    if (["normal", "small", "large"].includes(saved.fontSize)) state.fontSize = saved.fontSize;
    if (Array.isArray(saved.changes)) {
      state.changes = new Map(saved.changes.filter(pair => Array.isArray(pair) &&
        typeof pair[0] === "string" && Number.isSafeInteger(pair[1])));
    }
    if (Array.isArray(saved.savedArticles)) state.savedArticles = saved.savedArticles.filter(validSavedArticle);
    if (typeof saved.lastVisit === "string" && Number.isFinite(Date.parse(saved.lastVisit))) state.previousVisit = saved.lastVisit;
    for (const key of ["disabledSources", "readIds", "savedIds", "followedEvents", "hiddenEvents"]) {
      if (Array.isArray(saved[key])) state[key] = saved[key].filter((value) => typeof value === "string");
    }
    for (const key of ["favoriteKeywords", "hiddenKeywords", "theme", "readingTopic", "newsTopic", "economyBlogTopic", "economyTopic", "sort"]) {
      if (typeof saved[key] === "string") state[key] = saved[key];
    }
    if (typeof saved.companies === "string") state.companies = saved.companies;
    state.personal = saved.personal === true;
    for (const key of ["weights", "folders"]) {
      state[key] = Object.fromEntries(Object.entries(saved[key] || {}).filter(([id, value]) =>
        key === "weights" ? [1, 2, 3].includes(value) : typeof value === "string" && value.length <= 40));
    }
    if (Object.hasOwn(topPeriods, saved.topPeriod)) state.topPeriod = saved.topPeriod;
    if (["", "news", "economy"].includes(saved.topSection)) state.topSection = saved.topSection;
    for (const key of ["groupStories", "briefOpen", "mobileBriefOpen", "compact", "collapsed"]) {
      if (typeof saved[key] === "boolean") state[key] = saved[key];
    }
  } catch {
    // A damaged browser setting should not prevent the feed from opening.
  }
  $("#sort-order").value = ["newest", "oldest", "balanced", "recommended"].includes(state.sort) ? state.sort : "newest";
  applyTheme();
  $("#group-stories").checked = state.groupStories;
  $("#favorite-keywords").value = state.favoriteKeywords;
  $("#hidden-keywords").value = state.hiddenKeywords;
}

// Another tab wrote the same key. Take over its reading state, or the next save here would undo it.
export function followOtherTabs(render) {
  const refresh = () => {
    if (localStorage.getItem(STORAGE_KEY) === lastWritten) return;
    const { previousVisit } = state;
    restoreState();
    // This tab still shows what was new when it opened.
    state.previousVisit = previousVisit;
    render();
  };
  window.addEventListener("storage", event => {
    if (event.key === STORAGE_KEY && event.newValue) refresh();
  });
  // A frozen tab misses the event.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && localStorage.getItem(STORAGE_KEY)) refresh();
  });
}

let lastWritten = null;
export function saveState() {
  try {
    lastWritten = JSON.stringify({
      companies: state.companies, weights: state.weights, folders: state.folders, personal: state.personal,
      disabledSources: state.disabledSources,
      favoriteKeywords: state.favoriteKeywords,
      hiddenKeywords: state.hiddenKeywords,
      changes: [...state.changes],
      followedEvents: state.followedEvents, hiddenEvents: state.hiddenEvents,
      readIds: state.readIds,
      savedIds: state.savedIds,
      savedArticles: state.savedArticles,
      lastVisit: state.lastVisit || state.previousVisit,
      compact: state.compact, collapsed: state.collapsed, fontSize: state.fontSize,
      theme: state.theme,
      mobileBriefOpen: state.mobileBriefOpen,
      sort: state.sort,
      readingTopic: state.readingTopic,
      newsTopic: state.newsTopic,
      economyBlogTopic: state.economyBlogTopic,
      economyTopic: state.economyTopic,
      groupStories: state.groupStories,
      briefOpen: state.briefOpen,
      topPeriod: state.topPeriod,
      topSection: state.topSection,
    });
    localStorage.setItem(STORAGE_KEY, lastWritten);
  } catch {
    showToast("브라우저 저장 공간을 사용할 수 없습니다.");
  }
}

export function validSavedArticle(article) {
  return article && typeof article.id === "string" && typeof article.title === "string"
    && typeof article.url === "string" && /^https?:\/\//i.test(article.url)
    && typeof article.publishedAt === "string" && Number.isFinite(Date.parse(article.publishedAt))
    && typeof article.summary === "string"
    && (article.topics === undefined || (Array.isArray(article.topics) && article.topics.every((topic) => typeof topic === "string")))
    && Array.isArray(article.sourceIds)
    && article.sourceIds.every((id) => typeof id === "string");
}

export function savedArticles() {
  const saved = new Set(state.savedIds);
  const articles = new Map(state.savedArticles.map((article) => [article.id, article]));
  for (const article of state.articles) if (saved.has(article.id)) articles.set(article.id, article);
  return [...articles.values()].filter((article) => saved.has(article.id)).map((article) => ({
    ...article,
    sourceNames: Object.fromEntries(article.sourceIds.map((id) => [id, state.sources.find((source) => source.id === id)?.name || article.sourceNames?.[id] || "이전 구독 소스"]))
  }));
}
