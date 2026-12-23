import { $, state, topPeriods } from "./state.js";
import { make, formatDate, relativeTime, monogram } from "./ui.js";
import { topStories, publisher } from "./filters.js";
import { chooseBrief, icon } from "./reader.js";

export function createTopViews({ articleLink, markRead, toggleId, eventActions }) {
  const topSections = [["news", "기술"], ["economy", "경제"]];
  const openReports = new Set();
  const CHECK_INTERVAL = 5 * 60 * 1000;
  let lastCheck = 0;
  let checking = false;
  let availableAt = null;

  function collectionTime(iso) {
    const date = new Date(iso);
    return Number.isNaN(date.valueOf()) ? "확인 시각 미상" : new Intl.DateTimeFormat("ko-KR", {
      month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Seoul",
    }).format(date);
  }

  function renderLiveStatus() {
    const offline = navigator.onLine === false;
    const dot = $(".top-live-dot");
    dot.classList.toggle("is-offline", offline);
    dot.classList.toggle("has-update", !!availableAt && !offline);
    $("#top-live-text").textContent = availableAt && !offline
      ? `${collectionTime(availableAt)} 새 목록이 준비됐어요`
      : `${offline ? "오프라인 저장본" : "마지막 수집"} ${collectionTime(state.generatedAt)} · 약 3시간마다 갱신`;
    $("#top-refresh").hidden = !availableAt || offline;
  }

  async function checkLiveUpdates() {
    if (state.view !== "top" || document.hidden || navigator.onLine === false || !state.generatedAt
        || checking || Date.now() - lastCheck < CHECK_INTERVAL) return;
    checking = true;
    lastCheck = Date.now();
    try {
      const response = await fetch("./data/articles.json", { cache: "no-cache" });
      if (!response.ok) return;
      const data = await response.json();
      if (Array.isArray(data.articles) && Array.isArray(data.highlights)
          && Date.parse(data.generatedAt) > Date.parse(state.generatedAt)) {
        availableAt = data.generatedAt;
        renderLiveStatus();
      }
    } catch (error) {
      console.warn("주요 소식 갱신 확인 실패", error);
    } finally {
      checking = false;
    }
  }

  function startLiveWatch() {
    $("#top-refresh").addEventListener("click", () => {
      try { sessionStorage.setItem("moaread-refresh-top", "1"); } catch { /* Storage may be unavailable. */ }
      window.location.reload();
    });
    document.addEventListener("visibilitychange", checkLiveUpdates);
    window.addEventListener("online", () => { renderLiveStatus(); checkLiveUpdates(); });
    window.addEventListener("offline", renderLiveStatus);
    setInterval(() => { if (state.view === "top") { renderLiveStatus(); checkLiveUpdates(); } }, 60_000);
  }

  function renderBrief() {
    const panel = $("#brief");
    const stories = ["saved", "discover", "top", "following", "muted"].includes(state.view) || state.query.trim() ? { news: [], economy: [] } : topStories(5, "", 24, state.personal);
    panel.hidden = !stories.news.length && !stories.economy.length;
    if (panel.hidden) return;
    panel.open = matchMedia("(max-width: 1080px)").matches ? state.mobileBriefOpen : state.briefOpen;
    $("#brief-period").textContent = state.personal ? "관심순 · 24시간" : "최근 24시간";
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
      column.append(make("h2", "", label));
      const list = make("ol");
      for (const { articles, publishers, seen, follow, rising } of stories[key]) {
        const item = make("li", seen ? "is-read" : "");
        const count = make("small", "", follow ? "후속 보도" : rising && !seen ? "보도 급증" : `매체 ${publishers.length}곳`);
        count.title = publishers.join(", ");
        item.append(articleLink(articles[0], articles[0].title, () => markRead([articles[0]])), count);
        list.append(item);
      }
      column.append(list);
      columns.append(column);
    }
  }

  function renderTop() {
    renderLiveStatus();
    checkLiveUpdates();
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
    empty.append(make("div", "empty-symbol", "✳"), make("h2", "", "조건에 맞는 주요 소식이 없어요."),
      make("p", "", state.query.trim() ? "검색어를 바꾸거나 기간을 늘려 보세요." : "기간을 늘리거나 숨긴 소스와 키워드를 확인해 보세요."));
    columns.append(empty);
  }

  function topStory({ event, articles, publishers, topic, latestAt, coverage, seen, follow, rising }, index, known) {
    const lead = articles[0];
    const full = known.get(lead.id);
    const item = make("li", `top-story${index ? "" : " is-lead"}${seen ? " is-read" : ""}`);
    item.dataset.articleId = lead.id;
    const rank = make("span", "top-rank", String(index + 1));
    const body = make("div", "top-body");
    const meta = make("div", "top-meta");
    const time = make("time", "", relativeTime(latestAt));
    time.dateTime = latestAt;
    time.title = `최근 보도 ${formatDate(latestAt)}`;
    const age = Date.now() - Date.parse(latestAt);
    if (follow) meta.append(make("span", "top-topic", "후속 보도"));
    if (rising && !seen) meta.append(make("span", "top-topic", "보도 급증"));
    if (!seen && age >= 0 && age <= 3 * 60 * 60 * 1000) meta.append(make("span", "top-fresh", "최근 3시간"));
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
    const labeled = articles.map(a => known.get(a.id)).filter(a => a?.topics);
    const support = labeled.filter(a => a.topics.includes(topic)).length;
    const evidence = topic && labeled.length && "분야 일치 " + support + "/" + labeled.length;
    const reason = publishers.length === 1 ? "이전 복수 매체 보도의 후속" : topic === "보안" ? "보안 이슈" : topic === "정책" ? "정책 동향" : "복수 매체 보도";
    reports.append(make("p", "field-help", reason + " · " + publishers.length + "개 매체" +
      (rising ? " · 최근 3시간 보도량 급증" : "") + (evidence ? " · " + evidence : "") + " · 시간순"));
    for (const article of [...articles].reverse()) {
      const link = articleLink(article, "", () => markRead([article]));
      link.append(make("b", "", new Intl.DateTimeFormat("ko-KR", {
        timeZone: "Asia/Seoul", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false
      }).format(new Date(article.publishedAt)) + " · " + (known.get(article.id)?.stage || "보도") + " · " + publisher(article.sourceIds.find((id) => !state.disabledSources.includes(id)))), article.title);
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
    if (event) body.append(eventActions(event, true));
    item.append(rank, body);
    return item;
  }

  return { renderBrief, renderTop, startLiveWatch };
}
