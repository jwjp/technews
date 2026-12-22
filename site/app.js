import { $, state, topicKeys, topPeriods, STORAGE_KEY, REPOSITORY_URL, PAGE_SIZE } from "./state.js";
import { restoreState, saveState, savedArticles, validSavedArticle } from "./storage.js";
import { make, applyTheme, showToast, formatDate, relativeTime, monogram } from "./ui.js";
import { keywords, hasSource, isNews, isTechBlog, isEconomy, isEconomyBlog,
  filteredArticles, visibleTopics, relatedIndex, groupStories, publisher, topStories } from "./filters.js";
import { bindSync, expireReads, recordChange } from "./sync.js";
import { fetchArchive } from "./archive.js";
import { registerWorker } from "./pwa.js";

import { icon, chooseBrief, setupReader, showPanel } from "./reader.js";

let companions = new Map();
const topSections = [["news", "기술"], ["economy", "경제"]];
// Reading a report renders the list again, which must not close it.
const openReports = new Set();

function subscriptionIssue(title, body) {
  const url = new URL(`${REPOSITORY_URL}/issues/new`);
  url.searchParams.set("title", title);
  url.searchParams.set("body", body);
  return url.href;
}

function renderSources() {
  const list = $("#source-list");
  list.replaceChildren();
  const groups = [...new Set(state.sources.map((source) => source.group))];
  for (const group of groups) {
    list.append(make("div", "source-group-title", group));
    for (const source of state.sources.filter((item) => item.group === group)) {
      const row = make("div", "source-row");
      const label = make("label", "source-option");
      const input = make("input");
      input.type = "checkbox";
      input.checked = !state.disabledSources.includes(source.id);
      input.addEventListener("change", () => {
        state.disabledSources = input.checked ? state.disabledSources.filter((id) => id !== source.id) : [...state.disabledSources, source.id];
        state.visibleCount = PAGE_SIZE;
        saveState();
        render();
      });
      label.append(input, make("span", "custom-check"), make("span", "source-name", source.name));
      const unsubscribe = make("a", "source-unsubscribe", "구독 해지 ↗");
      unsubscribe.href = subscriptionIssue(`[구독 해제] ${source.name}`, `source_id: ${source.id}`);
      unsubscribe.target = "_blank";
      unsubscribe.rel = "noopener noreferrer";
      unsubscribe.title = `${source.name} 구독 해지 요청을 GitHub에서 작성`;
      row.append(label, unsubscribe);
      list.append(row);
    }
  }
}

function toggleId(key, id, notify = true) {
  const before = state.savedArticles.find(item => item.id === id);
  state[key] = state[key].includes(id) ? state[key].filter((item) => item !== id) : [...state[key], id];
  recordChange(state, key, id);
  if (key === "savedIds") state.savedArticles = savedArticles();
  saveState();
  render();
  if (key === "savedIds" && notify) {
    const saved = state.savedIds.includes(id);
    showToast(saved ? "글을 저장했습니다" : "저장을 취소했습니다", () => {
      if (state.savedIds.includes(id) !== saved) return;
      if (!saved && before) state.savedArticles.push(before);
      toggleId(key, id, false);
    });
  }
  const replacement = document.querySelector(`[data-article-id="${CSS.escape(id)}"] .${key === "savedIds" ? "save-action" : "subtle-action"}`);
  (replacement || $("#view-title")).focus({ preventScroll: true });
}

function markRead(articles) {
  const unread = articles.filter((article) => !state.readIds.includes(article.id));
  if (!unread.length) return;
  for (const { id } of unread) {
    state.readIds.push(id);
    recordChange(state, "readIds", id);
  }
  saveState();
  setTimeout(render, 100);
}

function articleLink(article, text, onOpen) {
  const link = make("a", "", text);
  link.href = article.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.addEventListener("click", onOpen);
  return link;
}

function articleCard(article, related) {
  const others = companions.get(article) || [];
  const card = make("article", `article-card${state.readIds.includes(article.id) ? " is-read" : ""}`);
  card.dataset.articleId = article.id;

  const body = make("div", "article-body");
  const top = make("div", "article-top");
  const sources = make("div", "article-sources");
  for (const id of article.sourceIds) {
    const source = state.sources.find((item) => item.id === id);
    sources.append(make("span", "source-pill", source?.name || article.sourceNames?.[id] || "이전 구독 소스"));
  }
  for (const topic of visibleTopics(article)) sources.append(make("span", "topic-pill", topic));
  const source = sources.querySelector(".source-pill");
  if (source) source.prepend(monogram(source.textContent));
  const time = make("time", "article-date", relativeTime(article.publishedAt));
  time.dateTime = article.publishedAt;
  time.title = formatDate(article.publishedAt);
  top.append(sources, time);
  const title = make("h3", "article-title");
  title.append(articleLink(article, article.title, () => markRead([article])));
  body.append(top, title);
  if (article.summary) body.append(make("p", "article-summary", article.summary));
  const bottom = make("div", "article-bottom");
  const readButton = make("button", "subtle-action", state.readIds.includes(article.id) ? "읽음" : "읽음 표시");
  readButton.type = "button";
  readButton.setAttribute("aria-label", state.readIds.includes(article.id) ? `${article.title} 읽지 않음으로 표시` : `${article.title} 읽음으로 표시`);
  readButton.addEventListener("click", () => toggleId("readIds", article.id));
  const saveButton = make("button", `save-action${state.savedIds.includes(article.id) ? " saved" : ""}`, state.savedIds.includes(article.id) ? "저장됨" : "저장");
  saveButton.type = "button";
  saveButton.setAttribute("aria-label", state.savedIds.includes(article.id) ? `${article.title} 저장 취소` : `${article.title} 저장`);
  saveButton.addEventListener("click", () => toggleId("savedIds", article.id));
  readButton.prepend(icon(state.readIds.includes(article.id) ? "check" : "circle"));
  saveButton.prepend(icon("saved"));
  bottom.append(readButton, saveButton);
  if (others.length) {
    const group = make("details", "related story");
    group.append(make("summary", "", `같은 소식 ${others.length}개 더 보기`));
    for (const item of others) {
      group.append(articleLink(item, `${publisher(item.sourceIds[0])} · ${item.title}`, () => markRead([item])));
      if (state.readIds.includes(item.id)) group.lastChild.classList.add("is-read");
    }
    if ([article, ...others].some(({ id }) => !state.readIds.includes(id))) {
      const all = make("button", "subtle-action", "모두 읽음으로 표시");
      all.type = "button";
      all.addEventListener("click", () => {
        markRead([article, ...others]);
        $("#view-title").focus({ preventScroll: true });
      });
      group.append(all);
    }
    body.append(group);
  }
  if (related.length) {
    const group = make("details", "related");
    group.append(make("summary", "", "관련 글 " + related.length + "개"));
    for (const item of related) {
      group.append(articleLink(item, item.title, () => markRead([item])));
    }
    body.append(group);
  }
  body.append(bottom);
  card.append(body);
  return card;
}

function candidateInterest(candidate) {
  const words = keywords(state.favoriteKeywords);
  if (!words.length) return 0;
  const text = `${candidate.name} ${(candidate.topics || []).join(" ")} ${(candidate.samples || []).map((item) => item.title).join(" ")}`.toLocaleLowerCase("ko");
  return words.filter((word) => text.includes(word)).length;
}

function candidateCard(candidate) {
  const card = make("article", "candidate-card");
  const meta = make("div", "candidate-meta");
  meta.append(make("span", "candidate-kind", candidate.kind === "blog" ? "블로그" : candidate.kind === "policy" ? "정책 원문" : "뉴스"));
  for (const topic of (candidate.topics || []).slice(0, 4)) meta.append(make("span", "candidate-topic", topic));
  meta.append(make("time", "candidate-date", `최근 발행 ${formatDate(candidate.latestAt)}`));
  const title = make("h3", "candidate-title");
  const siteLink = make("a", "", candidate.name);
  siteLink.href = candidate.siteUrl;
  siteLink.target = "_blank";
  siteLink.rel = "noopener noreferrer";
  title.append(siteLink);
  const detail = make("p", "candidate-detail", `최근 120일 ${candidate.recentCount}개 글 · ${candidate.foundVia}에서 발견`);
  const sampleLabel = make("div", "candidate-sample-label", "최근 글 미리보기");
  const samples = make("ul", "candidate-samples");
  for (const sample of candidate.samples || []) {
    const item = make("li");
    const link = make("a", "", sample.title);
    link.href = sample.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    item.append(link);
    samples.append(item);
  }
  const actions = make("div", "candidate-actions");
  const subscribed = state.sources.find((source) => source.id === `candidate-${candidate.id}` || source.url === candidate.feedUrl);
  const subscribe = make("a", "candidate-action", subscribed ? "구독 해지 ↗" : "구독 신청 ↗");
  subscribe.href = subscribed
    ? subscriptionIssue(`[구독 해제] ${subscribed.name}`, `source_id: ${subscribed.id}`)
    : subscriptionIssue(`[구독] ${candidate.name}`, `candidate_id: ${candidate.id}`);
  subscribe.target = "_blank";
  subscribe.rel = "noopener noreferrer";
  actions.append(subscribe);
  card.append(meta, title, detail, sampleLabel, samples, actions);
  return card;
}

function renderDiscovery() {
  document.querySelectorAll(".discover-tab").forEach((button) => {
    const active = button.dataset.discoverSection === state.discoverySection;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  const week = state.candidateWeek.match(/^(\d{4})-W(\d{2})$/);
  $("#discover-week").textContent = week ? `${week[1]}년 ${Number(week[2])}주차 추천` : "주간 후보";
  const list = $("#discover-list");
  list.replaceChildren();
  if (state.discoveryError) {
    list.append(make("p", "discover-empty", state.discoveryError));
    $("#result-count").textContent = "—";
    return;
  }
  const candidates = state.candidates.filter((candidate) => candidate.section === state.discoverySection);
  candidates.sort((a, b) => {
    return candidateInterest(b) - candidateInterest(a) || b.score - a.score;
  });
  $("#result-count").textContent = `${candidates.length}개 소스`;
  if (!candidates.length) {
    list.append(make("p", "discover-empty", "이번 주에 조건을 통과한 새 후보가 없습니다."));
    return;
  }
  candidates.forEach((candidate) => list.append(candidateCard(candidate)));
}

function render() {
  const titles = {
    top: ["주요 소식", "여러 매체가 함께 다룬 소식을 중요한 순서로 모았어요."],
    reading: ["기술 글", "새로 올라온 기술 블로그와 커뮤니티 글을 둘러보세요."],
    news: ["기술 뉴스", "AI·반도체·로봇·자동차·보안 등 분야별 뉴스를 골라 보세요."],
    "economy-blog": ["경제 글", "주식·경제·부동산을 다루는 블로그 글을 모았어요."],
    economy: ["경제 뉴스", "주식·부동산·금융·환율·정책 등 분야별 소식을 골라 보세요."],
    all: ["전체 글", "기술·경제 블로그와 뉴스를 시간순으로 모았어요."],
    unread: ["읽지 않은 글", "아직 만나지 않은 글을 모았어요."],
    new: ["새로 들어온 글", state.previousVisit ? "지난 방문 이후 수집된 글입니다." : "첫 방문입니다. 다음 방문부터 새 글을 모아 보여드려요."],
    saved: ["저장한 글", "다시 읽고 싶은 글을 모았어요."],
    discover: ["새 소스 발견", "기술·경제 RSS를 매주 살펴보고 새 구독 후보를 추천해요."],
  };
  $("#view-title").textContent = titles[state.view][0];
  $("#view-description").textContent = titles[state.view][1];
  document.querySelectorAll(".nav-item").forEach((item) => { item.classList.toggle("active", item.dataset.view === state.view); item.setAttribute("aria-current", item.dataset.view === state.view ? "page" : "false"); });
  const discovering = state.view === "discover";
  const ranking = state.view === "top";
  $("#main-content").classList.toggle("is-top", ranking);
  $("#density").hidden = discovering || ranking;
  $("#view-description").hidden = !["new","discover","top"].includes(state.view);
  for (const btn of document.querySelectorAll(".mobile-bar button")) {
    const current = btn.dataset.go === "reading" ? ranking || !!topicKeys[state.view]
      : btn.dataset.panel === "library" ? ["all","new","unread"].includes(state.view) : btn.dataset.go === state.view;
    btn.classList.toggle("current", current);
  }
  $("#article-toolbar").hidden = discovering || ranking;
  $("#top-panel").hidden = !ranking;
  $("#discover-panel").hidden = !discovering;
  $("#articles").hidden = discovering || ranking;
  for (const group of $("#section-topics").children) {
    group.hidden = group.dataset.section !== state.view;
    if (group.hidden) continue;
    for (const button of group.querySelectorAll(".topic-button")) {
      const active = button.dataset.topic === state[topicKeys[state.view]];
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    }
    const feed = group.querySelector(".topic-feed");
    const slug = state.feedSlugs?.[state[topicKeys[state.view]]];
    feed.hidden = !state.feedSlugs || state[topicKeys[state.view]] === "기타";
    feed.href = `./feeds/${state.view}${slug ? `-${slug}` : ""}.xml`;
  }
  const available = state.articles.filter(hasSource);
  const read = new Set(state.readIds);
  $("#count-reading").textContent = available.filter(isTechBlog).length.toLocaleString("ko-KR");
  $("#count-news").textContent = available.filter(isNews).length.toLocaleString("ko-KR");
  $("#count-economy-blog").textContent = available.filter(isEconomyBlog).length.toLocaleString("ko-KR");
  $("#count-economy").textContent = available.filter(isEconomy).length.toLocaleString("ko-KR");
  $("#count-all").textContent = available.length.toLocaleString("ko-KR");
  $("#count-unread").textContent = available.filter((item) => !read.has(item.id)).length.toLocaleString("ko-KR");
  $("#count-saved").textContent = savedArticles().length.toLocaleString("ko-KR");
  $("#count-new").textContent = available.filter((article) => state.previousVisit && (article.firstSeenAt || article.publishedAt) > state.previousVisit).length.toLocaleString("ko-KR");
  const top = topStories();
  $("#count-top").textContent = (top.news.length + top.economy.length).toLocaleString("ko-KR");
  for (const button of document.querySelectorAll('[data-view="top"],#library [data-go="top"]')) button.hidden = !state.highlights.length;
  $("#count-discover").textContent = state.candidates.length.toLocaleString("ko-KR");
  renderBrief();
  if (discovering || ranking) {
    $("#filter-summary").hidden = true;
    $("#load-more").hidden = true;
    if (ranking) renderTop();
    else renderDiscovery();
    return;
  }
  const matches = filteredArticles();
  const articles = visibleStories(matches);
  $("#result-count").textContent = `${matches.length.toLocaleString("ko-KR")}개의 글${articles.length < matches.length ? ` · 소식 ${articles.length.toLocaleString("ko-KR")}건` : ""}`;
  const summary = $("#filter-summary");
  const filters = [];
  if (state.sort === "recommended") filters.push("관심 키워드, 저장한 분야, 읽지 않은 글 순으로 우선 표시");
  if (state.query.trim()) filters.push(`검색: ${state.query.trim()}`);
  const selected = state[topicKeys[state.view]];
  if (selected) filters.push(`분야: ${selected}`);
  if (state.interestOnly && keywords(state.favoriteKeywords).length) filters.push("관심 키워드");
  if (keywords(state.hiddenKeywords).length) filters.push("숨길 키워드 적용 중");
  summary.hidden = !filters.length;
  summary.textContent = filters.join(" · ");
  const container = $("#articles");
  container.replaceChildren();
  if (!articles.length) {
    const empty = make("div", "empty-state");
    empty.append(make("div", "empty-symbol", "✳"), make("h3", "", "여기엔 아직 글이 없어요."), make("p", "", "검색어나 구독 소스, 키워드 설정을 바꿔보세요."));
    if (state.query) {
      const clear = make("button", "", "검색 지우기");
      clear.onclick = () => { $("#search-input").value = ""; state.query = ""; render(); };
      empty.append(clear);
    }
    container.append(empty);
  } else {
    appendArticleBatch(articles, 0, state.visibleCount);
  }
  $("#load-more").hidden = articles.length <= state.visibleCount;
}

// Saved articles were chosen one by one, so they stay separate.
function visibleStories(articles) {
  if (!state.groupStories || state.view === "saved") {
    companions = new Map();
    return articles;
  }
  const stories = groupStories(articles);
  companions = stories.companions;
  return stories.leads;
}

function renderBrief() {
  const panel = $("#brief");
  const stories = ["saved", "discover", "top"].includes(state.view) || state.query.trim() ? { news: [], economy: [] } : topStories(5);
  panel.hidden = !stories.news.length && !stories.economy.length;
  if (panel.hidden) return;
  panel.open = matchMedia("(max-width: 1080px)").matches ? state.mobileBriefOpen : state.briefOpen;
  $("#brief-period").textContent = `최근 ${topPeriods[state.topPeriod].label}`;
  const section = state.view.startsWith("economy") ? "economy" : "news";
  if (panel.dataset.briefView !== state.view || !stories[panel.dataset.tab]?.length) {
    chooseBrief(stories[section].length ? section : section === "news" ? "economy" : "news");
    panel.dataset.briefView = state.view;
  }
  for (const tab of panel.querySelectorAll("[data-brief]")) tab.hidden = !stories[tab.dataset.brief].length;
  const columns = $("#brief-columns");
  columns.replaceChildren();
  for (const [key, label] of topSections) {
    if (!stories[key].length) continue;
    const column = make("div");
    column.dataset.column = key;
    column.append(make("h3", "", label));
    const list = make("ol");
    for (const { articles, publishers } of stories[key]) {
      const item = make("li", state.readIds.includes(articles[0].id) ? "is-read" : "");
      const count = make("small", "", `매체 ${publishers.length}곳`);
      count.title = publishers.join(", ");
      item.append(articleLink(articles[0], articles[0].title, () => markRead([articles[0]])), count);
      list.append(item);
    }
    column.append(list);
    columns.append(column);
  }
}

function renderTop() {
  const period = topPeriods[state.topPeriod];
  for (const button of document.querySelectorAll("[data-top-period],[data-top-section]")) {
    const { topPeriod, topSection } = button.dataset;
    button.setAttribute("aria-pressed", String(topPeriod === undefined ? topSection === state.topSection : topPeriod === state.topPeriod));
  }
  const stories = topStories(period.limit, state.query);
  const shown = topSections.filter(([key]) => (!state.topSection || state.topSection === key) && stories[key].length);
  $("#result-count").textContent = `소식 ${shown.reduce((sum, [key]) => sum + stories[key].length, 0)}건`;
  const columns = $("#top-columns");
  columns.dataset.count = shown.length;
  // The archive can bring summaries and save buttons later, so look the articles up each time.
  const known = new Map(state.articles.map((article) => [article.id, article]));
  columns.replaceChildren(...shown.map(([key, label]) => {
    const column = make("section", "top-column");
    column.dataset.column = key;
    const heading = make("h2", "", label);
    heading.append(make("small", "", `최근 ${period.label}`));
    const list = make("ol", "top-list");
    list.setAttribute("role", "list");
    stories[key].forEach((story, index) => list.append(topStory(story, index, known)));
    column.append(heading, list);
    return column;
  }));
  if (shown.length) return;
  const empty = make("div", "empty-state");
  empty.append(make("div", "empty-symbol", "✳"), make("h3", "", "조건에 맞는 주요 소식이 없어요."),
    make("p", "", state.query.trim() ? "검색어를 바꾸거나 기간을 늘려 보세요." : "기간을 늘리거나 숨긴 소스와 키워드를 확인해 보세요."));
  columns.append(empty);
}

function topStory({ articles, publishers, topic, latestAt, coverage }, index, known) {
  const lead = articles[0];
  const full = known.get(lead.id);
  const item = make("li", `top-story${index ? "" : " is-lead"}${state.readIds.includes(lead.id) ? " is-read" : ""}`);
  item.dataset.articleId = lead.id;
  const rank = make("span", "top-rank", String(index + 1));
  const body = make("div", "top-body");
  const meta = make("div", "top-meta");
  const time = make("time", "", relativeTime(latestAt));
  time.dateTime = latestAt;
  time.title = `최근 보도 ${formatDate(latestAt)}`;
  if (topic) meta.append(make("span", "top-topic", topic));
  meta.append(time);
  const title = make("h3", "top-title");
  title.append(articleLink(lead, lead.title, () => markRead([lead])));
  body.append(meta, title);
  const excerpt = index ? "" : articles.map((article) => known.get(article.id)?.summary).find((text) => text && text !== lead.title);
  if (excerpt) body.append(make("p", "top-summary", excerpt));
  const reports = make("details", "top-reports");
  reports.open = openReports.has(lead.id);
  reports.addEventListener("toggle", () => openReports[reports.open ? "add" : "delete"](lead.id));
  const summary = make("summary");
  const stack = make("span", "top-stack");
  for (const name of publishers.slice(0, 4)) stack.append(monogram(name));
  summary.append(stack, make("span", "", `매체 ${publishers.length}곳 · 기사 ${coverage}건`), icon("down"));
  summary.title = publishers.join(", ");
  reports.append(summary);
  for (const article of articles) {
    const link = articleLink(article, "", () => markRead([article]));
    link.append(make("b", "", publisher(article.sourceIds.find((id) => !state.disabledSources.includes(id)))), article.title);
    if (state.readIds.includes(article.id)) link.classList.add("is-read");
    reports.append(link);
  }
  const foot = make("div", "top-foot");
  foot.append(reports);
  if (full) {
    const saved = state.savedIds.includes(lead.id);
    const save = make("button", `save-action${saved ? " saved" : ""}`);
    save.type = "button";
    save.title = saved ? "저장 취소" : "저장";
    save.setAttribute("aria-label", `${lead.title} ${save.title}`);
    save.append(icon("saved"));
    save.addEventListener("click", () => toggleId("savedIds", lead.id));
    foot.append(save);
  }
  body.append(foot);
  item.append(rank, body);
  return item;
}

function appendArticleBatch(articles, start, end) {
  const container = $("#articles");
  const related = relatedIndex(articles);
  for (let index = start; index < Math.min(end, articles.length); index++) {
    if (index > 0 && index % PAGE_SIZE === 0) {
      const marker = make("p", "article-batch-marker", `이어서 보기 · ${index + 1}~${Math.min(index + PAGE_SIZE, articles.length)}번째 글`);
      marker.dataset.batchStart = String(index);
      marker.tabIndex = -1;
      container.append(marker);
    }
    container.append(articleCard(articles[index], related(articles[index])));
  }
}

function loadMoreArticles(event) {
  const articles = visibleStories(filteredArticles());
  const start = state.visibleCount;
  if (start >= articles.length) return;
  const top = window.scrollY;
  const left = window.scrollX;
  state.visibleCount = Math.min(start + PAGE_SIZE, articles.length);
  appendArticleBatch(articles, start, state.visibleCount);
  $("#load-more").hidden = state.visibleCount >= articles.length;
  // Move keyboard focus into the new batch without moving the viewport.
  if (event.detail === 0 || $("#load-more").hidden) {
    $("#articles").querySelector(`[data-batch-start="${start}"]`)?.focus({ preventScroll: true });
  }
  window.scrollTo({ top, left, behavior: "instant" });
  requestAnimationFrame(() => window.scrollTo({ top, left, behavior: "instant" }));
}

function setupTopics(options) {
  const container = $("#section-topics");
  container.replaceChildren();
  for (const [section, key] of Object.entries(topicKeys)) {
    const choices = ["", ...options[section], "기타"];
    if (!choices.includes(state[key])) state[key] = "";
    const group = make("div", "news-topics");
    group.dataset.section = section;
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "분야별 보기");
    const strip = make("div", "topic-strip");
    group.append(strip);
    for (const topic of choices) {
      const button = make("button", "topic-button", topic || "전체");
      button.type = "button";
      button.dataset.topic = topic;
      button.addEventListener("click", () => {
        state[key] = topic;
        state.visibleCount = PAGE_SIZE;
        saveState();
        render();
      });
      strip.append(button);
    }
    const more = make("button", "topics-more");
    more.append(icon("down"));
    more.setAttribute("aria-label", "전체 분야 펼치기");
    more.setAttribute("aria-expanded", "false");
    more.onclick = () => more.setAttribute("aria-expanded", String(group.classList.toggle("expanded")));
    group.append(more);
    const feed = make("a", "topic-feed", "RSS ↗");
    feed.title = "선택한 분야를 다른 RSS 리더에서 구독";
    feed.target = "_blank";
    feed.rel = "noopener";
    group.append(feed);
    container.append(group);
  }
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((item) => item.addEventListener("click", () => {
    state.view = item.dataset.view;
    state.visibleCount = PAGE_SIZE;
    render();
    window.scrollTo(0, 0);
  }));
  document.querySelectorAll(".discover-tab").forEach((button) => button.addEventListener("click", () => {
    state.discoverySection = button.dataset.discoverSection;
    renderDiscovery();
  }));
  for (const button of document.querySelectorAll("[data-top-period],[data-top-section]")) button.addEventListener("click", () => {
    if (button.dataset.topPeriod) state.topPeriod = button.dataset.topPeriod;
    else state.topSection = button.dataset.topSection;
    saveState();
    render();
  });
  let searchTimer;
  $("#search-input").addEventListener("input", (event) => {
    state.query = event.target.value;
    state.visibleCount = PAGE_SIZE;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(render, 150);
  });
  $("#sort-order").addEventListener("change", (event) => { state.sort = event.target.value; state.visibleCount = PAGE_SIZE; saveState(); render(); });
  $("#group-stories").addEventListener("change", (event) => { state.groupStories = event.target.checked; state.visibleCount = PAGE_SIZE; saveState(); render(); });
  $("#brief").addEventListener("toggle", (event) => {
    const key = matchMedia("(max-width: 1080px)").matches ? "mobileBriefOpen" : "briefOpen";
    if (state[key] === event.target.open) return;
    state[key] = event.target.open;
    saveState();
  });
  $("#interest-only").addEventListener("change", (event) => {
    if (event.target.checked && !keywords(state.favoriteKeywords).length) {
      event.target.checked = false;
      showPanel("settings");
      $("#favorite-keywords").focus();
      showToast("먼저 관심 키워드를 입력해 주세요.");
      return;
    }
    state.interestOnly = event.target.checked;
    render();
  });
  for (const [selector, key] of [["#favorite-keywords", "favoriteKeywords"], ["#hidden-keywords", "hiddenKeywords"]]) {
    $(selector).addEventListener("input", (event) => {
      state[key] = event.target.value;
      state.visibleCount = PAGE_SIZE;
      if (key === "favoriteKeywords" && !keywords(state.favoriteKeywords).length) {
        state.interestOnly = false;
        $("#interest-only").checked = false;
      }
      saveState();
      render();
    });
  }
  $("#theme-toggle").addEventListener("click", () => { state.theme = state.theme === "dark" ? "light" : "dark"; applyTheme(); saveState(); });
  $("#load-more").addEventListener("click", loadMoreArticles);
  $("#export-settings").addEventListener("click", () => {
    const data = localStorage.getItem(STORAGE_KEY) || "{}";
    const url = URL.createObjectURL(new Blob([data], { type: "application/json" }));
    const link = make("a");
    link.href = url;
    link.download = "moaread-settings.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("#import-settings").addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      if (file.size > 20_000_000) throw new Error("파일이 너무 큽니다.");
      const imported = JSON.parse(await file.text());
      if (!imported || typeof imported !== "object" || Array.isArray(imported)) throw new Error("설정 파일 형식이 올바르지 않습니다.");
      localStorage.setItem(STORAGE_KEY, JSON.stringify(imported));
      window.location.reload();
    } catch (error) { showToast(error.message || "설정 파일을 읽지 못했습니다."); }
    event.target.value = "";
  });
}

// The published site splits older articles off so the first screen opens sooner.
async function loadArchive() {
  const status = $("#archive-status");
  const retry = $("#archive-retry");
  if (retry.disabled) return;
  retry.disabled = true;
  $("#archive-message").textContent = "지난 글을 불러오는 중입니다.";
  let articles;
  try {
    articles = await fetchArchive(state.generatedAt);
  } catch (error) {
    status.hidden = false;
    $("#archive-message").textContent = "최근 글만 표시 중입니다. 다시 시도해도 지난 글이 보이지 않으면 페이지를 새로고침하세요.";
    console.warn(error);
    return;
  } finally {
    retry.disabled = false;
  }
  status.hidden = true;
  const known = new Set(state.articles.map(article => article.id));
  for (const article of articles) {
    if (known.has(article.id)) continue;
    known.add(article.id);
    state.articles.push(article);
  }
  state.savedArticles = savedArticles();
  saveState();
  showArticleCount();
  render();
}

function showArticleCount() {
  $("#article-count").textContent = `${state.articles.length.toLocaleString("ko-KR")}개의 글 · ${state.sources.length}개 소스`;
}

async function init() {
  registerWorker();
  restoreState();
  expireReads(state);
  setupReader();
  bindEvents();
  $("#today-date").textContent = new Intl.DateTimeFormat("ko-KR", { year: "numeric", month: "short", day: "numeric", timeZone: "Asia/Seoul" }).format(new Date());
  try {
    const response = await fetch("./data/articles.json", { cache: "no-cache" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (!Array.isArray(data.articles) || !Array.isArray(data.sources)) throw new Error("피드 형식이 올바르지 않습니다.");
    state.articles = data.articles;
    state.sources = data.sources;
    state.feedSlugs = data.feedSlugs;
    // A cached index from before the ranking has none.
    state.highlights = Array.isArray(data.highlights) ? data.highlights : [];
    // A cached index from before the migration may still use the old fields.
    const tech = ["기술", "개발", "소프트웨어", "보안", "AI", "자동차"];
    const economy = ["주식", "금융", "부동산", "경제", "정책"];
    setupTopics(data.topicOptions || {reading: tech, news: tech, "economy-blog": economy, economy});
    state.sourceHealth = data.sourceHealth || [];
    state.lastVisit = new Date().toISOString();
    state.savedArticles = savedArticles();
    saveState();
    const status = $("#collection-status");
    status.replaceChildren();
    for (const health of state.sourceHealth.filter((source) => !source.ok)) {
      const name = state.sources.find((source) => source.id === health.id)?.name || health.id;
      status.append(make("p", "field-help", `${name}: ${health.error || "수집 실패"} · 연속 실패 ${health.consecutiveFailures || 1}회${health.recentChecks ? ` · 최근 ${health.recentChecks.length}회 중 ${health.recentFailures}회 실패` : ""} · 마지막 성공 ${health.lastSuccessAt ? formatDate(health.lastSuccessAt) : "기록 없음"}`));
    }
    if (!status.children.length) status.append(make("p", "field-help", "모든 소스를 정상적으로 확인했습니다."));
    for (const metric of data.retentionStats || []) {
      const name = state.sources.find((source) => source.id === metric.id)?.name || metric.id;
      status.append(make("p", "field-help", `${name}: ${metric.kept}개 보관 · 이번 수집에서 ${metric.excluded}개 제외${metric.oldestAt ? ` · 가장 오래된 글 ${formatDate(metric.oldestAt)}` : ""}`));
    }
    state.generatedAt = data.generatedAt;
    showArticleCount();
    $("#health").classList.toggle("warning", state.sourceHealth.some(item => !item.ok));
    $("#updated-at").textContent = `확인 ${new Intl.DateTimeFormat("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Seoul" }).format(new Date(state.generatedAt))} · ${data.sourceHealth ? `${data.sourceHealth.filter((source) => source.ok).length}/${data.sources.length}개 소스 정상` : "수집 상태 확인 중"}${navigator.onLine === false ? " · 오프라인" : response.headers?.get("X-Moaread-Cache") ? " · 저장된 목록" : ""}`;
    bindSync(state, validSavedArticle, saveState, render);
    renderSources();
    render();
    if (data.hasArchive) {
      $("#archive-retry").addEventListener("click", loadArchive);
      loadArchive();
    }
  } catch (error) {
    $("#articles").replaceChildren(make("p", "load-error", "글을 불러오지 못했습니다. 잠시 후 다시 열어 주세요."));
    $("#article-count").textContent = "피드를 불러오지 못했습니다";
    $("#updated-at").textContent = "";
    console.error(error);
  }
  try {
    const response = await fetch("./data/candidates.json", { cache: "no-cache" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (!Array.isArray(data.candidates)) throw new Error("후보 형식이 올바르지 않습니다.");
    state.candidates = data.candidates;
    state.candidateWeek = data.week || "";
  } catch (error) {
    state.discoveryError = "추천 후보를 불러오지 못했습니다. 잠시 후 다시 열어 주세요.";
    console.error(error);
  }
  render();
}

init();
