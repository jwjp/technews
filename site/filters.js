import { state, topicKeys, topPeriods } from "./state.js";
import { savedArticles } from "./storage.js";
export function keywords(value) {
  return value.split(",").map((word) => word.trim().toLocaleLowerCase("ko")).filter(Boolean);
}

export function interests() {
  return [...keywords(state.favoriteKeywords), ...keywords(state.companies)];
}

function excludedBy(text, rules) {
  return rules.some(rule => {
    const terms = rule.split(/\s+\+\s+/).filter(Boolean);
    return terms.length && terms.every(term => text.includes(term));
  });
}

export function visibleTopics(article) {
  return article.topicsBySection?.[state.view] ?? article.topics ?? [];
}

export function matchesTopic(article, topic) {
  const topics = visibleTopics(article);
  return topic === "기타" ? topics.length === 0 : topics.includes(topic);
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
  const sourceNames = article.sourceIds.filter(id => !state.disabledSources.includes(id)).map((id) => state.sources.find((source) => source.id === id)?.name || "").join(" ");
  return `${article.title} ${article.summary || ""} ${sourceNames} ${visibleTopics(article).join(" ")}`.toLocaleLowerCase("ko");
}

export function filteredArticles() {
  const selected = state[topicKeys[state.view]];
  const unread = state.view === "unread" ? new Set(state.readIds) : null;
  const excluded = keywords(state.hiddenKeywords);
  const favorites = interests();
  const query = state.query.trim().toLocaleLowerCase("ko");
  const cutoff = state.days ? Date.parse(state.generatedAt) - Number(state.days) * 86400000 : 0;
  const result = (state.view === "saved" ? savedArticles() : state.articles).filter((article) => {
    const muted = state.hiddenEvents.includes(article.story || article.id);
    if (state.view === "muted" ? !muted : muted && state.view !== "saved") return false;
    if (state.view === "following" && !state.followedEvents.includes(article.story || article.id)) return false;
    if (state.company && !searchText(article).includes(state.company)) return false;
    if (state.view === "saved" && state.folder && state.folders[article.id] !== state.folder) return false;
    if (state.view !== "saved" && !hasSource(article)) return false;
    if (state.view === "reading" && !isTechBlog(article)) return false;
    if (state.view === "news" && !isNews(article)) return false;
    if (state.view === "economy-blog" && !isEconomyBlog(article)) return false;
    if (state.view === "economy" && !isEconomy(article)) return false;
    if (selected && !matchesTopic(article, selected)) return false;
    if (state.view === "new" && (!state.previousVisit || (article.firstSeenAt || article.publishedAt) <= state.previousVisit)) return false;
    if (unread?.has(article.id)) return false;
    if (cutoff && Date.parse(article.publishedAt) < cutoff) return false;
    if (state.originFilter && (!article.sourceIds.includes(state.originFilter)
        || (state.view !== "saved" && state.disabledSources.includes(state.originFilter)))) return false;
    if (!query && !excluded.length && !state.interestOnly) return true;
    const searchable = searchText(article);
    if (query && !searchable.includes(query)) return false;
    if (excludedBy(searchable, excluded)) return false;
    if (state.interestOnly && (favorites.length || Object.keys(state.weights).length) && !favorites.some((word) => searchable.includes(word)) && !visibleTopics(article).some(t => state.weights[t])) return false;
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
    const hit = favorites.find(word => text.includes(word));
    a.recommendation = [hit && "관심어 " + hit, visibleTopics(a).some(t => state.weights[t]) && "관심 분야",
      visibleTopics(a).some(t => topics.has(t)) && "저장한 분야", !read.has(a.id) && "미열람"].filter(Boolean).join(" · ");
    return [a, Math.max(0, ...visibleTopics(a).map(t => state.weights[t] || 0)) + (favorites.some(word => text.includes(word)) ? 4 : 0)
      + (visibleTopics(a).some(t => topics.has(t)) ? 2 : 0) + (read.has(a.id) ? 0 : 1)];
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
        if (other.id !== article.id && (!article.story || other.story !== article.story) && Math.abs(Date.parse(other.publishedAt) -
            Date.parse(article.publishedAt)) < 30 * 86400000) {
          scores.set(other, (scores.get(other) || 0) + 1);
        }
      }
    }
    return [...scores].filter(([, score]) => score >= 2)
      .sort((a,b) => b[1] - a[1]).slice(0, 3).map(([a]) => a);
  };
}

// Keep the first article of each story in the current order; the rest follow it.
export function groupStories(articles) {
  const leads = [];
  const companions = new Map();
  const leadOf = new Map();
  for (const article of articles) {
    const lead = typeof article.story === "string" ? leadOf.get(article.story) : undefined;
    if (lead) {
      companions.get(lead).push(article);
      continue;
    }
    if (typeof article.story === "string") {
      leadOf.set(article.story, article);
      companions.set(article, []);
    }
    leads.push(article);
  }
  return { leads, companions };
}

export function publisher(id) {
  return (state.sources.find((source) => source.id === id)?.name || id).split(" · ")[0];
}

// Derive every displayed metric from the same visible reports.
export function topStories(limit = topPeriods[state.topPeriod].limit, query = "", hours = state.topPeriod, personal = false) {
  const end = Date.parse(state.generatedAt);
  const since = end - Number(hours) * 3600000;
  const excluded = keywords(state.hiddenKeywords);
  const wanted = query.trim().toLocaleLowerCase("ko");
  const result = { news: [], economy: [] };
  const favorites = interests();
  const read = new Set(state.readIds);
  const collected = new Map(state.previousVisit ? state.articles.map(a => [a.id, a.firstSeenAt]) : []);
  // A story enters the list with its second outlet.
  const enteredAt = rows => {
    const outlets = new Set();
    for (const [time, a] of rows.map(a => [collected.get(a.id) || a.publishedAt, a]).sort(([x], [y]) => x < y ? -1 : 1)) {
      for (const id of a.sourceIds) if (!state.disabledSources.includes(id)) outlets.add(publisher(id));
      if (outlets.size > 1) return time;
    }
    return "";
  };
  for (const story of state.highlights) {
    const list = result[story.section];
    if (!list) continue;
    if (story.event && state.hiddenEvents.includes(story.event)) continue;
    const history = story.articles.filter(a => hasSource(a)
      && Date.parse(a.publishedAt) <= end && !excludedBy(searchText(a), excluded))
      .sort((a,b) => Date.parse(b.publishedAt) - Date.parse(a.publishedAt));
    const outlets = rows => [...new Set(rows.flatMap(a => a.sourceIds).filter(id => !state.disabledSources.includes(id)).map(publisher))];
    const articles = history.filter(a => Date.parse(a.publishedAt) >= since);
    const publishers = outlets(articles);
    if (!articles.length || (publishers.length < 2 && !(story.event && outlets(history).length >= 2))) continue;
    const text = [story.topic, ...articles.map(searchText)].join(" ").toLocaleLowerCase("ko");
    if (wanted && !text.includes(wanted)) continue;
    const recent = articles.filter(a => end - Date.parse(a.publishedAt) <= 3 * 3600000);
    const prior = articles.filter(a => end - Date.parse(a.publishedAt) > 3 * 3600000 && end - Date.parse(a.publishedAt) <= 6 * 3600000);
    const rising = outlets(recent).length >= 3 && recent.length >= 2 * Math.max(1, prior.length);
    const lastRead = history.find(a => read.has(a.id));
    const follow = publishers.length === 1 || (!!lastRead && Date.parse(articles[0].publishedAt) > Date.parse(lastRead.publishedAt));
    const score = (state.weights[story.topic] || 0) + (favorites.some(w => text.includes(w)) ? 4 : 0);
    list.push({ event: story.event, articles, publishers, topic: story.topic, latestAt: articles[0].publishedAt,
      coverage: articles.length, rising, follow, seen: read.has(articles[0].id), score,
      fresh: !!state.previousVisit && !read.has(articles[0].id) && enteredAt(history) > state.previousVisit });
  }
  for (const list of Object.values(result)) {
    if (personal) list.sort((a,b) => b.score - a.score || Number(a.seen) - Number(b.seen));
    list.splice(limit);
  }
  return result;
}

/** The followed or hidden IDs with every article and story they touch now. Story IDs change when an article expires,
    a group is split or two are joined, so the articles themselves carry the subscription on. */
export function reconnect(stored, members) {
  const ids = new Set(stored);
  for (const [key, rows] of members) {
    if (ids.has(key) || rows.some(a => ids.has(a.id))) {
      ids.add(key);
      rows.forEach(a => ids.add(a.id));
    }
  }
  return ids;
}
