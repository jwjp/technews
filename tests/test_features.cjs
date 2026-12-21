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
