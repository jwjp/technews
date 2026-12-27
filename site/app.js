import { $, state, topicKeys, STORAGE_KEY, REPOSITORY_URL, PAGE_SIZE } from "./state.js";
import { followOtherTabs, restoreState, saveState, savedArticles, validSavedArticle } from "./storage.js";
import { make, applyTheme, showToast, formatDate, relativeTime, monogram } from "./ui.js";
import { interests, keywords, hasSource, isNews, isTechBlog, isEconomy, isEconomyBlog,
  filteredArticles, visibleTopics, relatedIndex, groupStories, publisher, topStories } from "./filters.js";
import { bindSync, expireReads, recordChange } from "./sync.js";
import { fetchArchive } from "./archive.js";
import { registerWorker } from "./pwa.js";

import { icon, setupReader, showPanel } from "./reader.js";
import { createTopViews } from "./top.js";

let companions = new Map();
const { renderBrief, renderTop, startLiveWatch } = createTopViews({ articleLink, markRead, toggleId, eventActions });

let eventMembers = new Map();

function indexEvents() {
  eventMembers = new Map();
  for (const article of state.articles) {
    const key = article.story || article.id;
    if (!eventMembers.has(key)) eventMembers.set(key, []);
    eventMembers.get(key).push(article);
  }
  // Reconnect after the oldest article expires or the group gets a new lead.
  for (const field of ["followedEvents", "hiddenEvents"]) {
    if (!state[field].length) continue;
    const ids = new Set(state[field]);
    for (const [key, rows] of eventMembers) {
      if (ids.has(key) || rows.some(a => ids.has(a.id))) {
        ids.add(key);
        rows.forEach(a => ids.add(a.id));
      }
    }
    if (ids.size !== state[field].length) {
      state[field] = [...ids];
      saveState();
    }
  }
}

function eventActions(key, top = false) {
  const bar = make("div", "event-actions");
  const rows = eventMembers.get(key) || [];
  const ids = new Set([key, ...rows.map(a => a.id)]);
  for (const [field, on, off] of [["followedEvents", "소식 구독", "구독 해제"], ["hiddenEvents", "소식 숨기기", "숨김 해제"]]) {
    const active = state[field].includes(key);
    const button = make("button", "subtle-action", active ? off : on);
    button.type = "button";
    button.onclick = () => {
      state[field] = active ? state[field].filter(id => !ids.has(id)) : [...new Set([...state[field], ...ids])];
      saveState();
      render();
    };
    bar.append(button);
  }
  if (top && rows.some(a => !state.readIds.includes(a.id))) {
    const read = make("button", "subtle-action", "소식 전체 읽음");
    read.onclick = () => markRead(rows);
    bar.append(read);
  }
  return bar;
}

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
  const replacement = document.querySelector(`[data-article-id="${CSS.escape(id)}"] .${key === "savedIds" ? "save-action" : "read-action"}`);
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
    if (state.view !== "saved" && state.disabledSources.includes(id)) continue;
    const source = state.sources.find((item) => item.id === id);
    sources.append(make("span", "source-pill", source?.name || article.sourceNames?.[id] || "이전 구독 소스"));
  }
  for (const topic of visibleTopics(article)) sources.append(make("span", "topic-pill", topic));
  const source = sources.querySelector(".source-pill");
  if (source) source.prepend(monogram(source.textContent));
  const time = make("time", "article-date", relativeTime(article.publishedAt));
  time.dateTime = article.publishedAt;
  time.title = formatDate(article.publishedAt);
  if (Number.isInteger(article.readMinutes) && article.readMinutes > 0) {
    const duration = make("span", "topic-pill", "약 " + article.readMinutes + "분");
    duration.title = "피드 본문 길이 기준 예상 읽기 시간";
    sources.append(duration);
  }
  top.append(sources, time);
  const title = make("h2", "article-title");
  title.append(articleLink(article, article.title, () => markRead([article])));
  body.append(top, title);
  if (article.summary) body.append(make("p", "article-summary", article.summary));
  const bottom = make("div", "article-bottom");
  const readButton = make("button", "subtle-action read-action", state.readIds.includes(article.id) ? "읽음" : "읽음 표시");
  readButton.type = "button";
  readButton.setAttribute("aria-label", state.readIds.includes(article.id)
    ? `읽음 · ${article.title}, 읽지 않음으로 표시` : `읽음 표시 · ${article.title}`);
  readButton.addEventListener("click", () => toggleId("readIds", article.id));
  const saveButton = make("button", `save-action${state.savedIds.includes(article.id) ? " saved" : ""}`, state.savedIds.includes(article.id) ? "저장됨" : "저장");
  saveButton.type = "button";
  saveButton.setAttribute("aria-label", state.savedIds.includes(article.id) ? `${article.title} 저장 취소` : `${article.title} 저장`);
  saveButton.addEventListener("click", () => toggleId("savedIds", article.id));
  readButton.prepend(icon(state.readIds.includes(article.id) ? "check" : "circle"));
  saveButton.prepend(icon("saved"));
  if (state.view === "saved") {
    const folder = make("button", "text-action folder-action", state.folders[article.id] || "폴더 지정");
    folder.onclick = () => {
      const name = window.prompt("저장 폴더 이름 · 비우면 폴더에서 제외", state.folders[article.id] || "");
      if (name === null) return;
      if (name.trim()) state.folders[article.id] = name.trim().slice(0, 40);
      else delete state.folders[article.id];
      saveState();
      render();
    };
    bottom.append(folder);
  }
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
  if (state.sort === "recommended" && article.recommendation)
    body.append(make("small", "field-help", "추천 이유 · " + article.recommendation));
  body.append(bottom);
  if (article.story || ["muted", "following"].includes(state.view))
    body.append(eventActions(article.story || article.id));
  card.append(body);
  return card;
}

function candidateInterest(candidate) {
  const words = interests();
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
  const title = make("h2", "candidate-title");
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
  indexEvents();
  const titles = {
    following: ["구독한 소식", "이 브라우저에서 구독한 사건과 후속 보도를 모았어요."],
    muted: ["숨긴 소식", "숨김을 해제하면 목록에 다시 나타나요."],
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
  $("#folder-bar").hidden = state.view !== "saved";
  if (state.view === "saved") {
    const names = [...new Set(state.savedIds.map(id => state.folders[id]).filter(Boolean))].sort();
    if (!names.includes(state.folder)) state.folder = "";
    $("#folder-filter").replaceChildren(new Option("전체", ""), ...names.map(n => new Option(n, n)));
    $("#folder-filter").value = state.folder;
  }
  $("#advanced").hidden = discovering || ranking;
  $("#advanced summary").textContent = state.days || state.originFilter || state.company ? "상세 검색 · 필터 적용 중" : "상세 검색";
  renderBrief();
  if (discovering || ranking) {
    $("#filter-summary").hidden = true;
    $("#load-more").hidden = true;
    if (ranking) renderTop();
    else renderDiscovery();
    return;
  }
  const company = $("#company-filter");
  const names = keywords(state.companies);
  if (!names.includes(state.company)) state.company = "";
  company.replaceChildren(new Option("전체 기업", ""), ...names.map(name => new Option(name, name)));
  company.value = state.company;
  const matches = filteredArticles();
  const articles = visibleStories(matches);
  $("#result-count").textContent = `${matches.length.toLocaleString("ko-KR")}개의 글${articles.length < matches.length ? ` · 소식 ${articles.length.toLocaleString("ko-KR")}건` : ""}`;
  const summary = $("#filter-summary");
  const filters = [];
  if (state.company) filters.push("관심 기업 · " + state.company);
  if (state.view === "new" && state.previousVisit) {
    const events = new Set(matches.map(a => a.story || a.id));
    const updated = [...events].filter(key => eventMembers.get(key)?.some(a => (a.firstSeenAt || a.publishedAt) <= state.previousVisit));
    filters.push("신규 소식 " + (events.size - updated.length) + "건 · 기존 소식 업데이트 " + updated.length + "건");
  }
  if (state.days) filters.push($("#days").selectedOptions[0].textContent);
  if (state.originFilter) filters.push($("#origin-filter").selectedOptions[0].textContent);
  if (state.sort === "recommended") filters.push("관심 키워드, 저장한 분야, 읽지 않은 글 순으로 우선 표시");
  if (state.query.trim()) filters.push(`검색: ${state.query.trim()}`);
  const selected = state[topicKeys[state.view]];
  if (selected) filters.push(`분야: ${selected}`);
  if (state.interestOnly) filters.push("관심 키워드");
  if (keywords(state.hiddenKeywords).length) filters.push("숨길 키워드 적용 중");
  summary.hidden = !filters.length;
  summary.textContent = filters.join(" · ");
  const container = $("#articles");
  container.replaceChildren();
  if (!articles.length) {
    const empty = make("div", "empty-state");
    empty.append(make("div", "empty-symbol", "✳"), make("h2", "", "여기엔 아직 글이 없어요."), make("p", "", "검색어나 구독 소스, 키워드 설정을 바꿔보세요."));
    if (state.query || state.days || state.originFilter || state.company || state.interestOnly) {
      const clear = make("button", "", "검색 지우기");
      clear.onclick = () => $("#reset-search").click();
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
  for (const name of new Set(Object.values(options).flat())) {
    const label = make("label", "", name);
    const select = make("select", "sort-select");
    ["기본", "관심", "높음", "최우선"].forEach((text, i) => select.add(new Option(text, String(i))));
    select.value = String(state.weights[name] || 0);
    select.onchange = () => {
      if (+select.value) state.weights[name] = +select.value;
      else delete state.weights[name];
      saveState();
      render();
    };
    label.append(select);
    $("#weights").append(label);
  }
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
  for (const [id, key] of [["#company-filter", "company"], ["#days", "days"], ["#origin-filter", "originFilter"]]) {
    $(id).onchange = event => {
      state[key] = event.target.value;
      state.visibleCount = PAGE_SIZE;
      render();
    };
  }
  $("#reset-search").onclick = () => {
    $("#days").value = state.days = "";
    state.company = "";
    $("#origin-filter").value = state.originFilter = "";
    $("#search-input").value = state.query = "";
    if (topicKeys[state.view]) state[topicKeys[state.view]] = "";
    $("#interest-only").checked = state.interestOnly = false;
    state.visibleCount = PAGE_SIZE;
    saveState();
    render();
  };
  $("#follow-query").onclick = () => {
    const words = keywords(state.query);
    if (!words.length) { $("#search-input").focus(); return showToast("먼저 검색어를 입력해 주세요."); }
    const field = $("#favorite-keywords");
    field.value = [...new Set([...keywords(field.value), ...words])].join(", ");
    field.dispatchEvent(new Event("input"));
    showToast("관심 키워드에 저장했습니다.");
  };
  $("#folder-filter").onchange = event => { state.folder = event.target.value; state.visibleCount = PAGE_SIZE; render(); };
  $("#personal").checked = state.personal;
  $("#personal").onchange = event => { state.personal = event.target.checked; saveState(); render(); };
  $("#companies").value = state.companies;
  $("#read-stats").parentElement.ontoggle = () => {
    const ids = new Set(state.readIds);
    const rows = state.articles.filter(a => ids.has(a.id));
    const most = values => {
      const counts = new Map();
      for (const value of values) counts.set(value, (counts.get(value) || 0) + 1);
      return [...counts].sort((a,b) => b[1]-a[1]).slice(0,3).map(([k,n]) => k + " " + n + "건").join(", ") || "없음";
    };
    $("#read-stats").textContent = "현재 목록에서 읽은 글 " + rows.length + "건 · 분야 " +
      most(rows.flatMap(a => a.topics || [])) + " · 출처 " + most(rows.flatMap(a => [...new Set(a.sourceIds.map(publisher))]));
  };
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
    if (event.target.checked && !interests().length && !Object.keys(state.weights).length) {
      event.target.checked = false;
      showPanel("settings");
      $("#favorite-keywords").focus();
      showToast("먼저 관심 키워드를 입력해 주세요.");
      return;
    }
    state.interestOnly = event.target.checked;
    render();
  });
  for (const [selector, key] of [["#favorite-keywords", "favoriteKeywords"], ["#hidden-keywords", "hiddenKeywords"], ["#companies", "companies"]]) {
    $(selector).addEventListener("input", (event) => {
      state[key] = event.target.value;
      state.visibleCount = PAGE_SIZE;
      if (!interests().length && !Object.keys(state.weights).length) {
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
  status.hidden = false;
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
  try {
    if (sessionStorage.getItem("moaread-refresh-top") === "1") {
      sessionStorage.removeItem("moaread-refresh-top");
      state.view = "top";
    }
  } catch { /* Storage may be unavailable. */ }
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
    for (const source of state.sources) $("#origin-filter").add(new Option(source.name, source.id));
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
    const failed = state.sourceHealth.filter((source) => !source.ok && !source.quiet);
    const quiet = state.sourceHealth.filter((source) => source.quiet);
    for (const health of quiet) {
      const name = state.sources.find((source) => source.id === health.id)?.name || health.id;
      status.append(make("p", "field-help", `${name}: 새 글 없음 · 피드가 비어 있어 언론사 목록에서 새 글이 없음을 확인했습니다 · 마지막 수집 ${health.lastSuccessAt ? formatDate(health.lastSuccessAt) : "기록 없음"}`));
    }
    for (const health of failed) {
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
    $("#health").classList.toggle("warning", failed.length > 0);
    $("#updated-at").textContent = `확인 ${new Intl.DateTimeFormat("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Seoul" }).format(new Date(state.generatedAt))} · ${data.sourceHealth ? `${data.sourceHealth.filter((source) => source.ok).length}/${data.sources.length}개 소스 정상${quiet.length ? ` · ${quiet.length}개 새 글 없음` : ""}` : "수집 상태 확인 중"}${navigator.onLine === false ? " · 오프라인" : response.headers?.get("X-Moaread-Cache") ? " · 저장된 목록" : ""}`;
    bindSync(state, validSavedArticle, saveState, render);
    startLiveWatch();
    followOtherTabs(() => { renderSources(); render(); });
    renderSources();
    render();
    if (data.hasArchive) {
      $("#archive-retry").addEventListener("click", loadArchive);
      if (window.requestIdleCallback) window.requestIdleCallback(() => loadArchive(), {timeout: 500});
      else setTimeout(loadArchive, 0);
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
