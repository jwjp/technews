export const STORAGE_KEY = "moaread-state-v1";
export const PAGE_SIZE = 24;
export const REPOSITORY_URL = "https://github.com/jwjp/technews";

export const $ = (selector) => document.querySelector(selector);
export const state = {
  articles: [],
  sources: [],
  generatedAt: null,
  candidates: [],
  candidateWeek: "",
  discoveryError: "",
  discoverySection: "tech",
  view: "reading",
  disabledSources: [],
  favoriteKeywords: "",
  hiddenKeywords: "",
  interestOnly: false,
  changes: new Map(),
  readIds: [],
  savedIds: [],
  savedArticles: [],
  sourceHealth: [],
  previousVisit: null,
  lastVisit: null,
  theme: "light",
  visibleCount: PAGE_SIZE,
  query: "",
  sort: "newest",
  readingTopic: "",
  newsTopic: "",
  economyBlogTopic: "",
  economyTopic: "",
  groupStories: true,
  briefOpen: true,
  mobileBriefOpen: false,
  compact: false,
  collapsed: false,
  fontSize: "normal",
};

export const topicKeys = {
  reading: "readingTopic",
  news: "newsTopic",
  "economy-blog": "economyBlogTopic",
  economy: "economyTopic",
};
