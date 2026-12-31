import { $, state } from "./state.js";
import { saveState } from "./storage.js";

const paths = {
  panel:"M3 4H21V20H3ZM9 4V20", search:"M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6",
  moon:"M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z",
  sun:"M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6 19 19M19 5l-1.4 1.4M6.4 17.6 5 19",
  more:"M5 12h.01M12 12h.01M19 12h.01",
  bell:"M6 9a6 6 0 0 1 12 0c0 6 2 7 2 7H4s2-1 2-7M10 20a2 2 0 0 0 4 0",
  hide:"M3 3l18 18M10 5.2A10 10 0 0 1 22 12a14 14 0 0 1-2.6 3.6M6.5 6.6A14 14 0 0 0 2 12a10.5 10.5 0 0 0 15 5.5M10 10a3 3 0 0 0 4 4",
  settings:"M4 7h5m4 0h7M4 17h10m4 0h2M13 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  new:"M10 3Q10 12 2 12Q10 12 10 21Q10 12 18 12Q10 12 10 3ZM19 2v6m-3-3h6",
  all:"M4 4v16M9 4v16M14 5l5 15", unread:"M21 12a9 9 0 1 1-9-9M21 5a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  saved:"M5 4Q5 3 6 3H18Q19 3 19 4V21L12 16L5 21Z",
  reading:"M8 6l-6 6 6 6M16 6l6 6-6 6M14 4l-4 16",
  news:"M3 4h15v14a2 2 0 0 0 4 0V8h-4M3 4v14q0 2 2 2h15M7 9h7m-7 5h7",
  "economy-blog":"M3 4v16h18M7 15l4-5 4 2 6-7M17 5h4v4",
  economy:"M2 9l10-6 10 6ZM5 12v6m7-6v6m7-6v6M3 21h18",
  discover:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M16 8l-3 5-5 3 3-5Z",
  home:"M3 10l9-7 9 7v11h-6v-7H9v7H3Z", rss:"M4 4a16 16 0 0 1 16 16M4 11a9 9 0 0 1 9 9M5 19h.1",
  down:"M6 9l6 6 6-6", up:"M5 11l7-7 7 7M12 4v16",
  close:"M5 5l14 14M5 19L19 5", pulse:"M2 12h5l4-9 3 18 4-9h4",
  check:"M4 12l5 5L20 6", circle:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0"
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}

export function showPanel(id) {
  $("dialog[open]")?.close();
  const panel = document.getElementById(id);
  panel.showModal();
  panel.scrollTop = 0;
}

export function chooseBrief(section) {
  $("#brief").dataset.tab = section;
  for (const tab of document.querySelectorAll("[data-brief]")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.brief === section));
  }
}

function appearance() {
  document.body.classList.toggle("compact", state.compact);
  document.body.classList.toggle("collapsed", state.collapsed);
  document.body.dataset.size = state.fontSize;
  $("#font-size").value = state.fontSize;
  $("#density").checked = state.compact;
  $("#collapse").setAttribute("aria-expanded", String(!state.collapsed));
  $("#collapse").setAttribute("aria-label", state.collapsed ? "사이드바 펼치기" : "사이드바 접기");
}

/** Phones hide the search field behind a button; other screens always show it. */
export function openSearch() {
  $(".site-header").classList.add("searching");
  // iOS opens the keyboard only when focus moves inside the tap itself.
  $("#search-input").focus({preventScroll:true});
}

export function closeSearch() {
  $(".site-header").classList.remove("searching");
}

function outside(event) {
  const box = event.currentTarget.getBoundingClientRect();
  return event.target === event.currentTarget && (event.clientX < box.left || event.clientX > box.right
    || event.clientY < box.top || event.clientY > box.bottom);
}

export function setupReader() {
  appearance();
  for (const node of document.querySelectorAll("[data-icon]")) node.prepend(icon(node.dataset.icon));
  for (const btn of document.querySelectorAll("[data-panel]")) btn.onclick = () => {
    if (btn.id === "health") $(".collection-details#health-details").open = true;
    showPanel(btn.dataset.panel);
  };
  for (const btn of document.querySelectorAll("dialog .close")) btn.onclick = () => btn.closest("dialog").close();
  for (const panel of document.querySelectorAll("dialog")) panel.addEventListener("click", event => {
    if (outside(event)) panel.close();
  });
  $("#search-open").onclick = openSearch;
  for (const btn of document.querySelectorAll("[data-go]")) btn.onclick = () => {
    $("dialog[open]")?.close();
    $('[data-view="' + btn.dataset.go + '"]').click();
  };
  for (const btn of document.querySelectorAll("[data-brief]")) btn.onclick = () => chooseBrief(btn.dataset.brief);
  $("#density").onchange = event => { state.compact = event.target.checked; appearance(); saveState(); };
  $("#collapse").onclick = () => { state.collapsed = !state.collapsed; appearance(); saveState(); };
  $("#font-size").onchange = event => { state.fontSize = event.target.value; appearance(); saveState(); };
  $("#to-top").onclick = () => { window.scrollTo(0,0); $("#view-title").focus({preventScroll:true}); };
  // It covers the actions at the right edge, so it only appears on the way back up.
  let lastY = scrollY;
  window.addEventListener("scroll", () => {
    if (scrollY < 450 || scrollY > lastY + 4) $("#to-top").hidden = true;
    else if (scrollY < lastY - 4) $("#to-top").hidden = false;
    lastY = scrollY;
  }, {passive:true});
  document.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.isComposing || $("dialog[open]") ||
        event.target.matches("input,textarea,select,[contenteditable]")) return;
    if (event.key === "/") { event.preventDefault(); openSearch(); }
    if (event.key === "t") $("#to-top").click();
    if (["j","k"].includes(event.key)) {
      const links = [...document.querySelectorAll(".article-title a,.top-title a")].filter(link => link.offsetParent);
      const index = links.indexOf(document.activeElement);
      const next = links[index < 0 ? 0 : index + (event.key === "j" ? 1 : -1)];
      if (next) { next.focus({preventScroll:true}); next.scrollIntoView({block:"center"}); }
    }
  });
}
