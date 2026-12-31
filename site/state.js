export const STORAGE_KEY = "moaread-state-v1";
export const PAGE_SIZE = 24;
export const HOME = "top";
export const REPOSITORY_URL = "https://github.com/jwjp/technews";

export const $ = (selector) => document.querySelector(selector);
export const state = {
  articles: [],
  sources: [],
  generatedAt: null,
  highlights: [],
  candidates: [],
  candidateWeek: "",
  discoveryError: "",
  discoverySection: "tech",
  view: HOME,
  disabledSources: [],
  favoriteKeywords: "",
  hiddenKeywords: "",
  companies: "", weights: {}, folders: {}, folder: "", personal: false,
  interestOnly: false,
  changes: new Map(),
  stamps: {},
  followedEvents: [], hiddenEvents: [], company: "",
  readIds: [],
  savedIds: [],
  savedArticles: [],
  sourceHealth: [],
  previousVisit: null,
  lastVisit: null,
  theme: globalThis.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light",
  visibleCount: PAGE_SIZE,
  query: "",
  sort: "newest",
  readingTopic: "",
  newsTopic: "",
  economyBlogTopic: "",
  economyTopic: "",
  groupStories: true,
  topPeriod: "72",
  topSection: "",
  briefOpen: true,
  compact: false,
  collapsed: false,
  fontSize: "normal",
};

// Hours covered by the top stories, and how many of them each section shows.
export const topPeriods = {
  "24": { label: "24시간", limit: 10 },
  "72": { label: "3일", limit: 15 },
  "168": { label: "1주일", limit: 20 },
};

export const topicKeys = {
  reading: "readingTopic",
  news: "newsTopic",
  "economy-blog": "economyBlogTopic",
  economy: "economyTopic",
};
