import { $, state, topicKeys, STORAGE_KEY, REPOSITORY_URL, PAGE_SIZE, HOME } from "./state.js";
import { followOtherTabs, restoreState, saveState, savedArticles, validSavedArticle } from "./storage.js";
import { make, applyTheme, showToast, formatDate, relativeTime, monogram } from "./ui.js";
import { interests, keywords, hasSource, isNews, isTechBlog, isEconomy, isEconomyBlog,
  filteredArticles, visibleTopics, relatedIndex, groupStories, publisher, reconnect, topStories } from "./filters.js";
import { bindSync, expireReads, recordChange } from "./sync.js";
import { bindCloud } from "./cloud.js";
import { fetchArchive } from "./archive.js";
import { registerWorker } from "./pwa.js";

import { icon, setupReader, showPanel, openSearch, closeSearch } from "./reader.js";
import { openMenu } from "./menu.js";
import { createTopViews } from "./top.js";
import { awaited, enter, followHistory, replaceView, settle, visit } from "./place.js";
import { setupKeeping, renderKeeping, saveFile } from "./keeping.js";

let companions = new Map();
const { renderBrief, renderTop, startLiveWatch } = createTopViews({ articleLink, markRead, itemActions });
let filtersOpen = false;
let dataStatus = null;
let phase = "loading";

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
    const ids = reconnect(state[field], eventMembers);
    if (ids.size !== state[field].length) {
      state[field] = [...ids];
      saveState(true);
    }
  }
}

const eventActions = {
  followedEvents: ["소식을 구독했습니다", "구독을 해제했습니다"],
  hiddenEvents: ["소식을 숨겼습니다", "숨김을 해제했습니다"],
};

function toggleEvent(field, key, id, notify = true) {
  const ids = new Set([key, ...(eventMembers.get(key) || []).map(a => a.id)]);
  const active = state[field].includes(key);
  state[field] = active ? state[field].filter(item => !ids.has(item)) : [...new Set([...state[field], ...ids])];
  saveState();
  render();
  if (notify) showToast(eventActions[field][Number(active)], () => toggleEvent(field, key, id, false));
  focusItem(id);
}

// The list is drawn again after every change. Put the focus back on the same article if it is still there.
function focusItem(id, ...names) {
  const card = document.querySelector(`[data-article-id="${CSS.escape(id)}"]`);
  const target = [...names, ".more-action"].map(name => card?.querySelector(name)).find(node => node?.offsetParent);
  (target || $("#view-title")).focus({ preventScroll: true });
}

/** Save, plus everything that is not reading: those choices wait in a menu, so the list stays about the news. */
function itemActions(article, { key, savable = true, top = false, members = [article] }) {
  const { id, title } = article;
  const bar = make("div", "item-actions");
  const button = (className, symbol, label, run) => {
    const node = make("button", className);
    node.type = "button";
    node.title = label;
    node.setAttribute("aria-label", `${label} · ${title}`);
    node.append(icon(symbol));
    node.onclick = run;
    bar.append(node);
    return node;
  };
  const read = state.readIds.includes(id);
  const saved = state.savedIds.includes(id);
  if (!top) button("read-action", read ? "check" : "circle", read ? "읽지 않음으로 표시" : "읽음으로 표시", () => toggleId("readIds", id));
  if (savable) button(`save-action${saved ? " saved" : ""}`, "saved", saved ? "저장 취소" : "저장", () => toggleId("savedIds", id));
  const more = button("more-action", "more", "더 보기", () => {
    const followed = state.followedEvents.includes(key);
    const hidden = state.hiddenEvents.includes(key);
    const rows = top ? eventMembers.get(key) || members : members;
    const items = [];
    if (!top) items.push({ symbol: read ? "circle" : "check", label: read ? "읽지 않음으로 표시" : "읽음으로 표시", run: () => toggleId("readIds", id) });
    if ((top || rows.length > 1) && rows.some(a => !state.readIds.includes(a.id))) {
      items.push({ symbol: "check", label: rows.length > 1 ? `이 소식 ${rows.length}건 모두 읽음` : "읽음으로 표시",
        run: () => { markRead(rows, true); focusItem(id); } });
    }
    if (state.compact && savable && !top) items.push({ symbol: "saved", label: saved ? "저장 취소" : "저장", run: () => toggleId("savedIds", id) });
    items.push({ symbol: "bell", label: followed ? "구독 해제" : "소식 구독",
      hint: followed ? "" : "후속 보도를 ‘구독한 소식’에 모아요", run: () => toggleEvent("followedEvents", key, id) });
    items.push({ symbol: "hide", label: hidden ? "숨김 해제" : "소식 숨기기",
      hint: hidden ? "" : "‘숨긴 소식’에서 되돌릴 수 있어요", run: () => toggleEvent("hiddenEvents", key, id) });
    openMenu(more, title, items);
  });
  more.setAttribute("aria-haspopup", "dialog");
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
  focusItem(id, key === "savedIds" ? ".save-action" : ".read-action");
}

function markRead(articles, now = false) {
  const unread = articles.filter((article) => !state.readIds.includes(article.id));
  if (!unread.length) return;
  for (const { id } of unread) {
    state.readIds.push(id);
    recordChange(state, "readIds", id);
  }
  saveState();
  if (now) render();
  else setTimeout(render, 100);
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
  if (state.view === "saved") {
    const folder = make("button", "text-action folder-action", state.folders[article.id] || "폴더 지정");
    folder.type = "button";
    folder.setAttribute("aria-haspopup", "dialog");
    folder.setAttribute("aria-label", `${state.folders[article.id] ? `폴더 ${state.folders[article.id]}` : "폴더 지정"} · ${article.title}`);
    folder.prepend(icon("folder"));
    folder.onclick = () => chooseFolder(folder, article);
    bottom.append(folder);
  }
  if (others.length || related.length) {
    const group = make("details", "more-articles");
    const label = [others.length && `같은 소식 ${others.length}개`, related.length && `관련 글 ${related.length}개`].filter(Boolean).join(" · ");
    const summary = make("summary", "", label);
    summary.append(icon("down"));
    group.append(summary);
    if (others.length) {
      const story = make("div", "story");
      if (related.length) story.append(make("h3", "", "같은 소식"));
      for (const item of others) {
        const link = articleLink(item, `${publisher(item.sourceIds[0])} · ${item.title}`, () => markRead([item]));
        if (state.readIds.includes(item.id)) link.classList.add("is-read");
        story.append(link);
      }
      group.append(story);
    }
    if (related.length) {
      const list = make("div", "related");
      if (others.length) list.append(make("h3", "", "관련 글"));
      for (const item of related) list.append(articleLink(item, item.title, () => markRead([item])));
      group.append(list);
    }
    bottom.append(group);
  }
  if (state.sort === "recommended" && article.recommendation)
    body.append(make("small", "field-help", "추천 이유 · " + article.recommendation));
  const key = article.story || article.id;
  if (state.followedEvents.includes(key) && state.view !== "following") sources.prepend(make("span", "top-fresh", "구독 중"));
  bottom.append(itemActions(article, { key, members: [article, ...others] }));
  body.append(bottom);
  card.append(body);
  return card;
}

const folderNames = () => [...new Set(state.savedIds.map(id => state.folders[id]).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ko"));

function moveToFolder(id, name, notify = true) {
  const before = state.folders[id] || "";
  if (name === before) return;
  if (name) state.folders[id] = name;
  else delete state.folders[id];
  saveState();
  render();
  if (notify) showToast(name ? `‘${name}’ 폴더에 넣었습니다` : "폴더에서 뺐습니다", () => moveToFolder(id, before, false));
  focusItem(id, ".folder-action");
}

function chooseFolder(anchor, { id, title }) {
  const current = state.folders[id] || "";
  const items = folderNames().map(name => ({ symbol: "folder", label: name, checked: name === current, run: () => moveToFolder(id, name) }));
  if (current) items.push({ symbol: "close", label: "폴더에서 빼기", run: () => moveToFolder(id, "") });
  openMenu(anchor, title, items, { label: "새 폴더 이름", action: "만들기", run: name => moveToFolder(id, name) });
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
  if (phase === "ready") indexEvents();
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
  document.title = state.view === HOME ? "모아읽기 — 기술·경제 글과 뉴스" : `${titles[state.view][0]} — 모아읽기`;
  $("#view-title").textContent = titles[state.view][0];
  $("#view-description").textContent = titles[state.view][1];
  document.querySelectorAll(".nav-item").forEach((item) => { item.classList.toggle("active", item.dataset.view === state.view); item.setAttribute("aria-current", item.dataset.view === state.view ? "page" : "false"); });
  const discovering = state.view === "discover";
  const ranking = state.view === "top";
  $("#main-content").classList.toggle("is-top", ranking);
  // The tabs already name these lists, so phones do not repeat the title.
  $("#main-content").classList.toggle("has-tab", ranking || !!topicKeys[state.view]);
  $("#sort-order").hidden = $("#filters-toggle").hidden = discovering || ranking;
  $("#view-description").hidden = !["new","discover","top"].includes(state.view);
  for (const btn of document.querySelectorAll(".mobile-bar button")) {
    const current = btn.dataset.go === HOME ? ranking || !!topicKeys[state.view]
      : btn.dataset.panel === "library" ? ["all","new","unread","following","muted"].includes(state.view) : btn.dataset.go === state.view;
    btn.classList.toggle("current", current);
  }
  // Saved articles live in this browser, so they show even when the lists do not arrive.
  const waiting = phase === "loading" || (phase === "failed" && !discovering && state.view !== "saved");
  $("#top-panel").hidden = !ranking || waiting;
  $("#discover-panel").hidden = !discovering || waiting;
  $("#articles").hidden = (discovering || ranking) && !waiting;
  for (const group of $("#section-topics").children) {
    group.hidden = group.dataset.section !== state.view;
    if (group.hidden) continue;
    for (const button of group.querySelectorAll(".topic-button")) {
      const active = button.dataset.topic === state[topicKeys[state.view]];
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    }
    reveal(group.querySelector(".topic-button.active"));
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
  for (const button of document.querySelectorAll('[data-view="top"],#library [data-go="top"]')) button.hidden = phase === "ready" && !state.highlights.length;
  $("#count-discover").textContent = state.candidates.length.toLocaleString("ko-KR");
  for (const node of document.querySelectorAll("#library [data-count]")) node.textContent = $(`#count-${node.dataset.count}`)?.textContent || "";
  $("#folder-bar").hidden = state.view !== "saved";
  if (state.view === "saved") {
    const names = folderNames();
    if (!names.includes(state.folder)) state.folder = "";
    $("#folder-filter").replaceChildren(new Option("전체", ""), ...names.map(n => new Option(n, n)));
    $("#folder-filter").value = state.folder;
  }
  renderKeeping();
  $("#advanced").hidden = discovering || ranking || !filtersOpen;
  $("#filters-toggle").setAttribute("aria-expanded", String(filtersOpen));
  const filtering = !!(state.days || state.originFilter || state.company || state.interestOnly);
  $("#filters-toggle").classList.toggle("has-filters", filtering);
  $("#filters-toggle").setAttribute("aria-label", `보기 설정과 필터${filtering ? " · 적용 중" : ""}`);
  renderBrief();
  if (waiting) {
    $("#filter-summary").hidden = $("#load-more").hidden = true;
    $("#result-count").textContent = "—";
    if (phase === "failed") $("#articles").replaceChildren(loadError());
    return;
  }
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
  company.parentElement.hidden = !names.length;
  const matches = filteredArticles();
  const articles = visibleStories(matches);
  const target = awaited() ? articles.findIndex(article => article.id === awaited()) : -1;
  if (target >= state.visibleCount) state.visibleCount = Math.ceil((target + 1) / PAGE_SIZE) * PAGE_SIZE;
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
    empty.append(make("div", "empty-symbol", "✻"), make("h2", "", "여기엔 아직 글이 없어요."), make("p", "", "검색어나 구독 소스, 키워드 설정을 바꿔보세요."));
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

function loadError() {
  const error = make("div", "empty-state");
  const retry = make("button", "", "다시 불러오기");
  retry.onclick = () => window.location.reload();
  error.append(make("h2", "", "글을 불러오지 못했습니다."), make("p", "", "연결을 확인한 뒤 다시 시도해 주세요. 저장한 글은 계속 볼 수 있어요."), retry);
  return error;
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

// Scroll a horizontal strip just enough to show its active button.
function reveal(button) {
  const strip = button?.parentElement;
  if (!strip || strip.scrollWidth <= strip.clientWidth) return;
  const outer = strip.getBoundingClientRect();
  const inner = button.getBoundingClientRect();
  if (inner.left < outer.left || inner.right > outer.right) {
    strip.scrollTo({ left: strip.scrollLeft + inner.left - outer.left - (outer.width - inner.width) / 2, behavior: "instant" });
  }
}

/** The full status sits in the header or the library; phones get a line above the list only when something is off. */
function renderStatus() {
  if (!dataStatus) return;
  const offline = navigator.onLine === false;
  $("#updated-at").textContent = dataStatus.text + (offline ? " · 오프라인" : dataStatus.cached ? " · 저장된 목록" : "");
  $("#library-status").textContent = $("#updated-at").textContent;
  $("#notice").hidden = !offline && !dataStatus.cached;
  $("#notice").textContent = offline ? "오프라인입니다. 마지막으로 받은 목록을 보여드려요." : "새 목록을 받지 못해 저장된 목록을 보여드려요.";
}

function setupTopics(options) {
  for (const name of new Set(Object.values(options).flat())) {
    const label = make("label", "", name);
    const select = make("select", "sort-select");
    ["기본", "관심", "높음", "최우선"].forEach((text, i) => select.add(new Option(text, String(i))));
    select.dataset.topic = name;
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

/** Fields that mirror the filters of the list, after those came from the history. */
function syncFields() {
  $("#days").value = state.days || "";
  $("#origin-filter").value = state.originFilter || "";
  // The sources arrive with the lists. One that left since then must not hide everything.
  if (phase === "ready") state.originFilter = $("#origin-filter").value;
  $("#interest-only").checked = state.interestOnly;
  $("#search-input").value = state.query;
  $(".site-header").classList.toggle("searching", !!state.query);
}

/** Show what another tab or device changed. A field being typed in stays as it is. */
function refresh() {
  for (const [id, key] of [["#favorite-keywords", "favoriteKeywords"], ["#hidden-keywords", "hiddenKeywords"], ["#companies", "companies"]]) {
    if (document.activeElement !== $(id)) $(id).value = state[key];
  }
  $("#personal").checked = state.personal;
  for (const select of document.querySelectorAll("#weights select")) select.value = String(state.weights[select.dataset.topic] || 0);
  renderSources();
  render();
}

function showPlace() {
  $("dialog[open]")?.close();
  syncFields();
  if (!awaited()) window.scrollTo({ top: 0, behavior: "instant" });
  render();
  reveal($(".nav-item.active"));
  if (phase === "ready") settle(true);
}

function bindEvents() {
  followHistory(showPlace);
  document.querySelectorAll(".nav-item").forEach((item) => item.addEventListener("click", () => {
    const { view } = item.dataset;
    visit(view === HOME && phase === "ready" && !state.highlights.length ? "reading" : view);
    render();
    reveal($(".nav-item.active"));
    window.scrollTo({ top: 0, behavior: "instant" });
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
  $("#filters-toggle").onclick = () => { filtersOpen = !filtersOpen; render(); };
  $("#reset-search").onclick = () => {
    closeSearch();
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
    if (!words.length) { openSearch(); return showToast("먼저 검색어를 입력해 주세요."); }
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
  $("#search-cancel").onclick = () => {
    clearTimeout(searchTimer);
    $("#search-input").value = "";
    closeSearch();
    if (!state.query) return;
    state.query = "";
    state.visibleCount = PAGE_SIZE;
    render();
  };
  $("#search-input").addEventListener("keydown", event => {
    if (event.isComposing) return;
    // Enter puts the phone keyboard away, so the results are visible.
    if (event.key === "Enter") event.target.blur();
    if (event.key === "Escape") { $("#search-cancel").click(); event.target.blur(); }
  });
  // An empty field left open would only hide the title and the theme button.
  $("#search-input").addEventListener("blur", () => setTimeout(() => {
    if (!state.query && document.activeElement !== $("#search-input")) closeSearch();
  }, 150));
  $("#search-input").addEventListener("input", (event) => {
    state.query = event.target.value;
    state.visibleCount = PAGE_SIZE;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      // Candidates are not searchable; look through the articles instead.
      if (state.view === "discover" && state.query.trim()) visit("all");
      render();
      window.scrollTo({ top: 0, behavior: "instant" });
    }, 150);
  });
  $("#sort-order").addEventListener("change", (event) => { state.sort = event.target.value; state.visibleCount = PAGE_SIZE; saveState(); render(); });
  $("#group-stories").addEventListener("change", (event) => { state.groupStories = event.target.checked; state.visibleCount = PAGE_SIZE; saveState(); render(); });
  $("#brief").addEventListener("toggle", (event) => {
    if (state.briefOpen === event.target.open) return;
    state.briefOpen = event.target.open;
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
    saveFile("moaread-settings.json", data);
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
    settle(true);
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
  settle(true);
}

function showArticleCount() {
  $("#article-count").textContent = `${state.articles.length.toLocaleString("ko-KR")}개의 글 · ${state.sources.length}개 소스`;
}

async function init() {
  registerWorker();
  restoreState();
  enter();
  expireReads(state);
  setupReader();
  setupKeeping();
  bindEvents();
  syncFields();
  render();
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
    dataStatus = {
      text: `확인 ${new Intl.DateTimeFormat("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Seoul" }).format(new Date(state.generatedAt))} · ${data.sourceHealth ? `${data.sourceHealth.filter((source) => source.ok).length}/${data.sources.length}개 소스 정상${quiet.length ? ` · ${quiet.length}개 새 글 없음` : ""}` : "수집 상태 확인 중"}`,
      cached: !!response.headers?.get("X-Moaread-Cache"),
    };
    renderStatus();
    for (const type of ["online", "offline"]) window.addEventListener(type, renderStatus);
    startLiveWatch();
    followOtherTabs(refresh);
    renderSources();
    phase = "ready";
    if (state.view === HOME && !state.highlights.length) replaceView("reading");
    syncFields();
    render();
    reveal($(".nav-item.active"));
    settle(!data.hasArchive);
    bindSync(state, validSavedArticle, saveState, refresh);
    bindCloud(validSavedArticle, saveState, refresh);
    // Text changes height once the web font replaces the system one.
    document.fonts?.ready.then(() => settle());
    if (data.hasArchive) {
      $("#archive-retry").addEventListener("click", loadArchive);
      if (window.requestIdleCallback) window.requestIdleCallback(() => loadArchive(), {timeout: 500});
      else setTimeout(loadArchive, 0);
    }
  } catch (error) {
    phase = "failed";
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
  if (phase === "ready") settle();
}

init();
