const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = vm.createContext({ console });
for (const file of ["state", "ui", "storage", "filters", "sync", "top", "app"]) {
  const code = fs.readFileSync(`site/${file}.js`, "utf8")
    .replace(/^import [^;]+;/gm, "").replace(/^export /gm, "").replace(/init\(\);\s*$/, "");
  vm.runInContext(code, context, {filename:file});
}
vm.runInContext(`
const sample = {id:"saved", title:"보존할 글", url:"https://example.com/a", publishedAt:"2026-10-20T00:00:00Z", summary:"", sourceIds:["removed"]};
state.savedIds = [sample.id];
state.savedArticles = [sample];
state.articles = [];
state.view = "saved";
if (savedArticles().length !== 1 || filteredArticles().length !== 1) throw Error("Archived bookmark lost");
state.disabledSources = ["removed"];
if (filteredArticles().length !== 1) throw Error("Hidden source hid bookmark");
if (validSavedArticle({...sample,url:"javascript:alert(1)"})) throw Error("Unsafe bookmark accepted");
if (!matchesTopic(sample,"기타")) throw Error("Unclassified topic missing");
state.view = "new";
state.disabledSources = [];
state.previousVisit = "2026-10-21T00:00:00Z";
state.articles = [{...sample, firstSeenAt:"2026-10-22T00:00:00Z"}];
if (filteredArticles().length !== 1) throw Error("Late arriving article missing");
state.previousVisit = null;
if (filteredArticles().length !== 0) throw Error("First visit showed backlog as new");
`, context);
console.log("Reader checks passed: bookmark retention, hidden sources, safe imports, other topic, new arrivals, first visit.");

vm.runInContext(`
let appended, restored, focused = false;
const button = {hidden:false};
const marker = {focus(options) { if (!options.preventScroll) throw Error("Focus moved viewport"); focused=true; }};
const document = {querySelector(selector) { return selector === "#load-more" ? button : {querySelector() {return marker;}}; }};
const window = {scrollY:1234, scrollX:0, scrollTo(value) {restored=value;}};
const requestAnimationFrame = (callback) => callback();
filteredArticles = () => Array.from({length:50}, (_,id) => ({id}));
appendArticleBatch = (articles,start,end) => {appended={start,end};};
render = () => {throw Error("Load more rebuilt the list");};
state.visibleCount=24;
loadMoreArticles({detail:1});
if (appended.start !==24 || appended.end!==48 || restored.top!==1234 || focused) throw Error("Pointer pagination failed");
loadMoreArticles({detail:0});
if (state.visibleCount!==50 || !button.hidden || !focused || restored.top!==1234) throw Error("Final keyboard batch failed");
`, context);
console.log("Pagination checks passed: append only, viewport preservation, final batch and keyboard focus.");
