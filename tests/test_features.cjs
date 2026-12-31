const test = require("node:test");
const assert = require("node:assert/strict");

const article = { id:"a", title:"클라우드 서버 배포", publishedAt:"2026-10-01T00:00:00Z",
  sourceIds:["one"], topics:["기술"], url:"https://example.org/", summary:"" };

test("archive retries temporary errors and rejects mixed snapshots", async () => {
  const {fetchArchive} = await import("../site/archive.js");
  const delays = [];
  const response = generatedAt => ({ok:true, json:async () => ({generatedAt, articles:[article]})});
  const attempts = [{ok:false, status:503}, response("old"), response("new")];
  const loaded = await fetchArchive("new", async () => attempts.shift(), async ms => delays.push(ms));
  assert.deepEqual(delays, [1000, 3000]);
  assert.deepEqual(loaded, [article]);
  let calls = 0;
  await assert.rejects(fetchArchive("new", async () => {
    calls++;
    throw Error("offline");
  }, async () => {}), /offline/);
  assert.equal(calls, 3);
});

test("four independent filters respect the displayed section on a shared article", async () => {
  const {state} = await import("../site/state.js");
  const {filteredArticles, visibleTopics} = await import("../site/filters.js");
  const shared = {...article, sourceIds:["n", "e"], topics:["보안", "정책"],
    topicsBySection:{news:["보안"], economy:["정책"]}};
  const previous = {...state};
  try {
    Object.assign(state, {articles:[shared], sources:[{id:"n",type:"news"},{id:"e",type:"economy"}],
      view:"news", readingTopic:"모바일", newsTopic:"보안", economyTopic:"정책", economyBlogTopic:"부동산"});
    assert.deepEqual(filteredArticles(), [shared]);
    assert.deepEqual(visibleTopics(shared), ["보안"]);
    state.view = "economy";
    assert.deepEqual(filteredArticles(), [shared]);
    assert.deepEqual(visibleTopics(shared), ["정책"]);
    state.economyTopic = "보안";
    assert.deepEqual(filteredArticles(), []);
  } finally {
    Object.assign(state, previous);
  }
});

test("recommendations and nearby articles respect filtering", async () => {
  const {state} = await import("../site/state.js");
  const {filteredArticles, relatedIndex} = await import("../site/filters.js");
  const other = {...article, id:"b", title:"클라우드 서버 운영"};
  const old = {...other, id:"c", publishedAt:"2026-09-01T00:00:00Z"};
  const hidden = {...other, id:"d", sourceIds:["hidden"]};
  Object.assign(state, {articles:[other, article, old, hidden], view:"all", disabledSources:["hidden"],
    favoriteKeywords:"배포", sort:"recommended"});
  const result = filteredArticles();
  assert.equal(result[0].id, "a");
  assert.deepEqual(relatedIndex(result)(article), [other]);
});

test("sync retains offline edits, handles removal and rejects malformed links", async () => {
  const {mergeSnapshots, snapshot, applySnapshot, recordChange} = await import("../site/sync.js");
  const {validSavedArticle} = await import("../site/storage.js");
  const device = () => ({changes:new Map(), readIds:[], savedIds:["a"], savedArticles:[article]});
  const left = device(), right = device();
  left.savedIds = [];
  left.savedArticles = [];
  recordChange(left, "savedIds", "a");
  right.readIds.push("b");
  recordChange(right, "readIds", "b");
  const merged = mergeSnapshots(snapshot(left), snapshot(right), validSavedArticle);
  applySnapshot(right, merged);
  assert.deepEqual(right.readIds, ["b"]);
  assert.deepEqual(right.savedArticles, []);
  assert.deepEqual(right.savedIds, []);
  assert.deepEqual(mergeSnapshots(merged, snapshot(device()), validSavedArticle), merged);
  assert.throws(() => mergeSnapshots(merged, {...merged, savedArticles:[{...article,url:"javascript:x"}]}, validSavedArticle));
});

test("old read marks expire and other devices cannot restore them", async () => {
  const {expireReads, mergeSnapshots, snapshot} = await import("../site/sync.js");
  const {validSavedArticle} = await import("../site/storage.js");
  const day = 86400000, old = Date.now() - 200 * day, recent = Date.now() - 100 * day;
  const device = () => ({readIds:["old", "recent", "legacy", "plain"], savedIds:["kept"], savedArticles:[{...article, id:"kept"}],
    changes:new Map([["readIds/old", old], ["readIds/undone", -old], ["readIds/recent", recent],
      ["readIds/legacy", 1], ["savedIds/kept", old], ["savedIds/removed", -old]])});
  const left = device(), right = snapshot(device());
  expireReads(left);
  assert.deepEqual(left.readIds, ["recent", "legacy", "plain"]);
  assert.deepEqual([...left.changes.keys()], ["readIds/recent", "readIds/legacy", "savedIds/kept", "savedIds/removed"]);
  const merged = new Map(mergeSnapshots(snapshot(left), right, validSavedArticle).changes);
  assert.equal(merged.has("readIds/old"), false);
  assert.equal(merged.get("savedIds/removed"), -old);
  assert.equal(merged.get("savedIds/kept"), old);
});

test("preferences follow the later change and settle on one value on every device", async () => {
  const {mergeSnapshots, snapshot, applySnapshot, canonical} = await import("../site/sync.js");
  const {validSavedArticle} = await import("../site/storage.js");
  const device = more => ({changes:new Map(), readIds:[], savedIds:[], savedArticles:[], stamps:{}, folders:{}, companies:"",
    personal:false, hiddenEvents:[], ...more});
  const both = (a, b) => {
    const one = mergeSnapshots(snapshot(a), JSON.parse(JSON.stringify(snapshot(b))), validSavedArticle);
    const two = mergeSnapshots(snapshot(b), JSON.parse(JSON.stringify(snapshot(a))), validSavedArticle);
    assert.equal(canonical(one), canonical(two));
    return one;
  };
  const phone = device({companies:"삼성전자", stamps:{companies:2000, folders:1000}, folders:{a:"업무"}});
  const computer = device({companies:"", stamps:{companies:1000, folders:3000}, folders:{a:"읽을 것", b:"업무"}, personal:true});
  applySnapshot(computer, both(phone, computer));
  assert.equal(computer.companies, "삼성전자");
  assert.deepEqual(computer.folders, {a:"읽을 것", b:"업무"});
  assert.equal(computer.personal, true, "A value without a time beats an empty one");
  assert.equal(computer.stamps.companies, 2000);
  // Values from before there were times differ on both sides and still settle.
  both(device({hiddenEvents:["x", "y"]}), device({hiddenEvents:["z", "w"]}));
  // Emptying a list later is a change like any other.
  assert.deepEqual(both(device({hiddenEvents:[], stamps:{hiddenEvents:9}}), device({hiddenEvents:["x"], stamps:{hiddenEvents:8}}))
    .preferences.hiddenEvents, [9, []]);
  for (const broken of [{folders:[1, "x"]}, {weights:[1, {AI:9}]}, {companies:["now", ""]}, {hiddenEvents:[-1, []]}]) {
    assert.throws(() => mergeSnapshots(snapshot(phone), {...snapshot(computer), preferences:broken}, validSavedArticle));
  }
});

test("a story is new when its second outlet arrived after the last visit", async () => {
  const {state} = await import("../site/state.js");
  const {topStories} = await import("../site/filters.js");
  const previous = {...state};
  const row = (id, source, hour, seen) => ({...article, id, title:id, sourceIds:[source], publishedAt:`2026-10-05T${hour}:00:00Z`, firstSeenAt:seen});
  const story = (...articles) => ({section:"news", topic:"AI", articles});
  const late = row("b", "m", "04", "2026-10-05T09:00:00Z"), first = row("a", "k", "03"), old = [row("c", "k", "02"), row("d", "m", "03")];
  try {
    Object.assign(state, {generatedAt:"2026-10-05T10:00:00Z", disabledSources:[], hiddenKeywords:"", hiddenEvents:[], readIds:[],
      sources:[{id:"k",name:"한국"}, {id:"m",name:"매일"}], articles:[late], highlights:[story(first, late), story(...old)]});
    const fresh = () => topStories(5, "", 24).news.map(item => item.fresh);
    state.previousVisit = "2026-10-05T06:00:00Z";
    assert.deepEqual(fresh(), [true, false], "Collection time counts, not only the time of publication");
    state.readIds = ["b"];
    assert.deepEqual(fresh(), [false, false]);
    state.readIds = [];
    state.previousVisit = null;
    assert.deepEqual(fresh(), [false, false]);
  } finally {
    Object.assign(state, previous);
  }
});

test("stories group visible articles in the current order", async () => {
  const {groupStories} = await import("../site/filters.js");
  const item = (id, source, story, hour) => ({...article, id, story, sourceIds:[source],
    publishedAt:`2026-10-02T${hour}:00:00Z`});
  const list = [item("a", "k1", "s", "09"), item("b", "k2", "s", "08"), item("c", "m", "s", "07"),
    item("d", "k1", "t", "06"), item("e", "k2", "t", "05"), {...item("f", "m", undefined, "04")}];
  const {leads, companions} = groupStories(list);
  assert.deepEqual(leads.map(a => a.id), ["a", "d", "f"]);
  assert.deepEqual(companions.get(list[0]).map(a => a.id), ["b", "c"]);
});

test("top stories follow the period, hidden sources and keywords", async () => {
  const {state} = await import("../site/state.js");
  const {topStories} = await import("../site/filters.js");
  const story = (id, section, latestAt, sources, title = id) => ({section, topic:"보안", coverage:sources.length + 2, latestAt,
    articles:sources.map((source, index) => ({id:id + index, title, url:"https://example.com/" + id + index, publishedAt:latestAt, sourceIds:[source]}))});
  const previous = {...state};
  try {
    Object.assign(state, {generatedAt:"2026-10-05T10:00:00Z", topPeriod:"72", disabledSources:[], hiddenKeywords:"", view:"top",
      sources:[{id:"k1",name:"한국 · 증권",type:"economy"},{id:"k2",name:"한국 · 경제",type:"economy"},{id:"m",name:"매일 · 경제",type:"economy"}],
      highlights:[story("old", "economy", "2026-10-01T10:00:00Z", ["k1", "m"]), story("a", "economy", "2026-10-05T09:00:00Z", ["k1", "k2", "m"]),
        story("b", "news", "2026-10-03T10:00:00Z", ["k1", "m"], "채용 소식"), story("same", "economy", "2026-10-05T09:00:00Z", ["k1", "k2"])]});
    const ids = (...args) => Object.values(topStories(...args)).map(list => list.map(item => item.articles[0].id));
    assert.deepEqual(ids(), [["b0"], ["a0"]]);
    assert.deepEqual(topStories().economy[0].publishers, ["한국", "매일"]);
    assert.equal(topStories().economy[0].coverage, 3);
    assert.deepEqual(ids(5, "채용"), [["b0"], []]);
    state.topPeriod = "24";
    assert.deepEqual(ids(), [[], ["a0"]]);
    state.topPeriod = "168";
    assert.deepEqual(ids(), [["b0"], ["old0", "a0"]]);
    assert.deepEqual(ids(1), [["b0"], ["old0"]]);
    state.hiddenKeywords = "채용";
    assert.deepEqual(ids(), [[], ["old0", "a0"]]);
    state.disabledSources = ["m"];
    assert.deepEqual(ids(), [[], []]);
    Object.assign(state, {highlights:[], disabledSources:[]});
    assert.deepEqual(ids(), [[], []]);
  } finally {
    Object.assign(state, previous);
  }
});

test("lists follow the section rule shared with the topic feeds", async () => {
  const {state} = await import("../site/state.js");
  const {isTechBlog, isNews, isEconomy, isEconomyBlog} = await import("../site/filters.js");
  const previous = {...state};
  try {
    Object.assign(state, {disabledSources:[], sources:["reading", "news", "economy-blog", "economy"]
      .map(type => ({id:type, type:type === "reading" ? undefined : type}))});
    for (const {name, types, sections} of require("./section_cases.json")) {
      const item = {...article, sourceIds:types};
      const shown = Object.entries({reading:isTechBlog, news:isNews, "economy-blog":isEconomyBlog, economy:isEconomy})
        .filter(([, matches]) => matches(item)).map(([section]) => section);
      assert.deepEqual(shown.sort(), [...sections].sort(), name);
    }
  } finally {
    Object.assign(state, previous);
  }
});

// Run the worker with a fake network and cache.
function loadWorker({fetch, put}) {
  const vm = require("node:vm");
  const handlers = {}, stored = new Map();
  const id = key => key.url || key;
  const cache = {
    addAll: async () => {},
    put: put || (async (key, value) => stored.set(id(key), value)),
    match: async key => stored.get(id(key))?.clone(),
    keys: async () => [...stored.keys()].map(url => new LocalRequest(url)),
    delete: async key => stored.delete(id(key)),
  };
  const caches = {open: async () => cache, keys: async () => [], match: cache.match};
  class LocalRequest extends Request {
    constructor(url, init) { super(new URL(url, "https://example.org/"), init); }
  }
  const self = {addEventListener:(name, handler) => { handlers[name] = handler; }, skipWaiting() {},
    clients:{claim() {}}, registration:{scope:"https://example.org/"}};
  const code = require("node:fs").readFileSync("site/sw.js", "utf8").replace('"__ASSETS__"', "[]");
  vm.runInNewContext(code, {self, caches, fetch, Request:LocalRequest, URL, Response, AbortController, clearTimeout,
    setTimeout:fn => setTimeout(fn, 100), console:{warn() {}}});
  return {
    install: () => new Promise((resolve, reject) => handlers.install({waitUntil:work => work.then(resolve, reject)})),
    stored,
    request: (url, headers) => new Promise((resolve, reject) => handlers.fetch({request:new LocalRequest(url, {headers}), respondWith:work => work.then(resolve, reject)})),
  };
}

test("worker keeps the fonts that were read", async () => {
  let online = true, calls = 0;
  const worker = loadWorker({fetch: async () => {
    calls++;
    if (!online) throw new TypeError("offline");
    return new Response("font");
  }});
  assert.equal(await (await worker.request("./fonts/a.woff2")).text(), "font");
  online = false;
  assert.equal(await (await worker.request("./fonts/a.woff2")).text(), "font");
  assert.equal(calls, 1);
  await assert.rejects(worker.request("./fonts/b.woff2"));
});

test("worker keeps complete offline collections through failed refreshes", async () => {
  const recent = "./data/articles.json", archive = "./data/archive.json";
  const first = "2026-12-01", next = "2026-12-02";
  let date = first, failure;
  const fetch = async (request, {signal}) => {
    if (failure === "offline") throw new TypeError("offline");
    if (failure === "timeout") return new Promise((_, reject) =>
      signal.addEventListener("abort", () => reject(signal.reason)));
    if (failure === "invalid") return Response.json({generatedAt:date, articles:[{}], sources:[]});
    if (failure === "http") return new Response("", {status:503});
    return Response.json({generatedAt:date, articles:[article], hasArchive:true, sources:[], candidates:[]});
  };
  const worker = loadWorker({fetch});
  await worker.install();
  const generation = async (url, expected) => (await (await worker.request(url,
    expected && {"X-Moaread-Generation":expected})).json()).generatedAt;
  date = next;
  for (failure of ["offline", "http", "invalid", "timeout"]) {
    assert.equal(await generation(recent), first);
    assert.equal(await generation(archive, first), first);
  }
  failure = null;
  assert.equal(await generation(recent), next);
  assert.equal(await generation(archive, first), first);
  failure = "offline";
  assert.equal(await generation(recent), first);
  await assert.rejects(generation(archive, next));
  failure = null;
  assert.equal(await generation(archive, next), next);
  date = "2026-12-03";
  await generation(recent);
  failure = "offline";
  assert.equal(await generation(recent), next);
  assert.equal(worker.stored.size, 4);
  failure = null;
  const full = loadWorker({fetch, put:async () => { throw new Error("QuotaExceededError"); }});
  await full.install();
  assert.equal((await full.request(recent)).ok, true);
});

test("timeline respects time, source and compound exclusions before ranking", async () => {
  const {state} = await import("../site/state.js");
  const {topStories} = await import("../site/filters.js");
  const previous = {...state};
  try {
    const article = (id, hour, title) => ({id, title, sourceIds:[id], publishedAt:"2026-01-02T"+hour+":00:00Z"});
    const reports = [article("a","08","행사"),article("b","09","행사"),article("c","10","후속"),
      article("d","11","무료 행사"), article("e","12","숨김"),article("f","01","과거")];
    Object.assign(state,{generatedAt:"2026-01-02T12:00:00Z",sources:reports.map(a=>({id:a.id,name:a.id})),
      disabledSources:["e"],hiddenKeywords:"무료 + 행사",readIds:["a"],highlights:[{section:"news",articles:reports,topic:"AI"}]});
    const [story] = topStories(3,"",5).news;
    assert.deepEqual(story.articles.map(a=>a.id),["c","b","a"]);
    assert.equal(story.latestAt,reports[2].publishedAt);
    assert.equal(story.coverage,3);
    assert.ok(story.follow && !story.seen);
    state.readIds.push("c");
    assert.ok(topStories(3,"",5).news[0].seen);
  } finally { Object.assign(state,previous); }
});

test("a subscription follows its story through a new ID, a split and a join", async () => {
  const {reconnect} = await import("../site/filters.js");
  const members = groups => new Map(Object.entries(groups).map(([key, ids]) => [key, [...ids].map(id => ({id}))]));
  let ids = [...reconnect(["s1", "a", "b"], members({s1:"abc", other:"xy"}))];
  assert.deepEqual(ids.sort(), ["a", "b", "c", "s1"]);
  // The oldest article expired, which gave the story another ID.
  ids = [...reconnect(ids, members({s2:"bcd", other:"xy"}))];
  assert.ok(ids.includes("s2") && ids.includes("d") && !ids.includes("x"));
  // A split leaves both parts in the subscription, and the next build may join them again.
  ids = [...reconnect(ids, members({s2:"bc", d:"d", other:"xy"}))];
  assert.ok(ids.includes("d") && ids.includes("b") && !ids.includes("other"));
  ids = [...reconnect(ids, members({s3:"bcde", other:"xy"}))];
  assert.ok(ids.includes("s3") && ids.includes("e") && !ids.includes("y"));
});
