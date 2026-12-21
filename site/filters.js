import { state } from "./state.js";
import { savedArticles } from "./storage.js";
export function keywords(value) {
  return value.split(",").map((word) => word.trim().toLocaleLowerCase("ko")).filter(Boolean);
}

export function matchesTopic(article, topic) {
  return topic === "기타" ? !(article.topics || []).length : (article.topics || []).includes(topic);
}

export function hasSource(article) {
  return article.sourceIds.some((id) => !state.disabledSources.includes(id));
}

export function hasSourceType(article, type) {
  return article.sourceIds.some((id) => !state.disabledSources.includes(id) && state.sources.find((source) => source.id === id)?.type === type);
}

export function isTechBlog(article) {
  if (isEconomy(article) || isEconomyBlog(article)) return false;
  return article.sourceIds.some((id) => !state.disabledSources.includes(id) && !state.sources.find((source) => source.id === id)?.type);
}

export function isNews(article) {
  return hasSourceType(article, "news");
}

export function isEconomy(article) {
  return hasSourceType(article, "economy");
}

export function isEconomyBlog(article) {
  return hasSourceType(article, "economy-blog");
}

export function searchText(article) {
  const sourceNames = article.sourceIds.map((id) => state.sources.find((source) => source.id === id)?.name || "").join(" ");
  return `${article.title} ${article.summary} ${sourceNames} ${(article.topics || []).join(" ")}`.toLocaleLowerCase("ko");
}

export function filteredArticles() {
  const unread = state.view === "unread" ? new Set(state.readIds) : null;
  const excluded = keywords(state.hiddenKeywords);
  const favorites = keywords(state.favoriteKeywords);
  const query = state.query.trim().toLocaleLowerCase("ko");
  const result = (state.view === "saved" ? savedArticles() : state.articles).filter((article) => {
    if (state.view !== "saved" && !hasSource(article)) return false;
    if (state.view === "reading" && !isTechBlog(article)) return false;
    if (state.view === "news" && !isNews(article)) return false;
    if (["news", "reading"].includes(state.view) && state.newsTopic && !matchesTopic(article, state.newsTopic)) return false;
    if (state.view === "economy-blog" && !isEconomyBlog(article)) return false;
    if (state.view === "economy-blog" && state.economyBlogTopic && !matchesTopic(article, state.economyBlogTopic)) return false;
    if (state.view === "economy" && !isEconomy(article)) return false;
    if (state.view === "economy" && state.economyTopic && !matchesTopic(article, state.economyTopic)) return false;
    if (state.view === "new" && (!state.previousVisit || (article.firstSeenAt || article.publishedAt) <= state.previousVisit)) return false;
    if (unread?.has(article.id)) return false;
    const searchable = searchText(article);
    if (query && !searchable.includes(query)) return false;
    if (excluded.some((word) => searchable.includes(word))) return false;
    if (state.interestOnly && favorites.length && !favorites.some((word) => searchable.includes(word))) return false;
    return true;
  }).sort((a, b) => state.sort === "oldest" ? a.publishedAt.localeCompare(b.publishedAt) : b.publishedAt.localeCompare(a.publishedAt));
  if (state.sort === "recommended") return recommend(result, favorites);
  if (state.sort !== "balanced") return result;
  const buckets = new Map();
  for (const article of result) {
    const key = article.sourceIds.find((id) => !state.disabledSources.includes(id));
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(article);
  }
  const balanced = [];
  while (buckets.size) {
    for (const [key, articles] of buckets) {
      balanced.push(articles.shift());
      if (!articles.length) buckets.delete(key);
    }
  }
  return balanced;
}


// Stable sort preserves publication order when scores match.
function recommend(articles, favorites) {
  const topics = new Set(savedArticles().flatMap(a => a.topics || []));
  const read = new Set(state.readIds);
  const scores = new Map(articles.map(a => {
    const text = searchText(a);
    return [a, (favorites.some(word => text.includes(word)) ? 4 : 0)
      + ((a.topics || []).some(t => topics.has(t)) ? 2 : 0) + (read.has(a.id) ? 0 : 1)];
  }));
  return articles.sort((a, b) => scores.get(b) - scores.get(a));
}

// Build an inverted index once for the filtered list. Related results must
// respect the same hidden sources and keywords as the visible articles.
export function relatedIndex(articles) {
  const index = new Map();
  const tokens = new Map();
  for (const article of articles) {
    const words = new Set(article.title.toLowerCase().match(/[가-힣a-z0-9]{2,}/g) || []);
    tokens.set(article, words);
    for (const word of words) {
      if (!index.has(word)) index.set(word, []);
      index.get(word).push(article);
    }
  }
  return article => {
    const scores = new Map();
    for (const word of tokens.get(article) || []) {
      const matches = index.get(word);
      if (matches.length > Math.max(15, articles.length / 10)) continue;
      for (const other of matches) {
        if (other.id !== article.id && Math.abs(Date.parse(other.publishedAt) -
            Date.parse(article.publishedAt)) <= 7 * 86400000) {
          scores.set(other, (scores.get(other) || 0) + 1);
        }
      }
    }
    return [...scores].filter(([, score]) => score >= 2)
      .sort((a,b) => b[1] - a[1]).slice(0, 3).map(([a]) => a);
  };
}
