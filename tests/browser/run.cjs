// Serve the built site under the same path prefix as Pages, including real worker requests.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const {chromium, webkit} = require("playwright-core");
const AxeBuilder = require("@axe-core/playwright").default;

// BROWSER=webkit runs the same checks in the engine of Safari.
const safari = process.env.BROWSER === "webkit";
const root = path.resolve(process.argv[2] || "_pages");
const read = name => JSON.parse(fs.readFileSync(path.join(root, "data", name + ".json")));
const recent = read("articles");
const total = recent.articles.length + read("archive").articles.length;
const types = {html:"text/html; charset=utf-8", js:"text/javascript", css:"text/css",
  json:"application/json", webmanifest:"application/manifest+json", svg:"image/svg+xml", png:"image/png", woff2:"font/woff2"};
let mode = "normal";
const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://localhost");
  const file = url.pathname.slice("/technews/".length) || "index.html";
  const target = path.resolve(root, file);
  if (!url.pathname.startsWith("/technews/") || !target.startsWith(root + path.sep)
      || !fs.statSync(target, {throwIfNoEntry:false})?.isFile()) return res.writeHead(404).end();
  if (mode === "error" || (mode === "partial" && file === "data/archive.json")) {
    return res.writeHead(503).end();
  }
  res.writeHead(200, {"Content-Type":types[file.split(".").pop()] || "application/octet-stream",
    "Cache-Control":"no-store"});
  if ((mode === "partial" || mode === "newer") && file === "data/articles.json") {
    return res.end(JSON.stringify({...recent, generatedAt:new Date(Date.parse(recent.generatedAt) + 60000).toISOString()}));
  }
  fs.createReadStream(target).pipe(res);
});

async function check(browser) {
  const context = await browser.newContext({viewport:{width:375, height:812}});
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (/Content Security Policy/i.test(message.text())) errors.push(message.text());
  });
  page.on("request", request => {
    if (!/^(http:\/\/127\.0\.0\.1:|data:)/.test(request.url())) errors.push("External request " + request.url());
  });
  page.setDefaultTimeout(15000);
  const ready = (count = total) => page.waitForFunction(n =>
    document.querySelector("#article-count")?.textContent.startsWith(n + "개의 글"), count.toLocaleString("ko-KR"));
  const reads = () => page.evaluate(() => JSON.parse(localStorage.getItem("moaread-state-v1")).readIds.length);
  const accessible = async view => {
    const {violations} = await new AxeBuilder({page}).analyze();
    assert.deepEqual(violations.map(item => ({
      id:item.id, count:item.nodes.length, targets:item.nodes.slice(0, 3).map(node => node.target),
    })), [], view + " accessibility violations");
  };
  const home = "http://127.0.0.1:" + server.address().port + "/technews/";
  await page.goto(home);
  await ready();
  assert.equal(await page.locator("#view-title").textContent(), "주요 소식");
  assert.ok(await page.locator(".top-story").first().evaluate(
    element => element.getBoundingClientRect().top < 340), "The first story should appear on the first mobile screen");
  await accessible("home");
  await page.goto(home + "#reading");
  await page.locator(".article-card").first().waitFor();
  await accessible("reading");
  const bytes = require("node:zlib").gzipSync(JSON.stringify(recent)).length;
  const fonts = await page.evaluate(() => performance.getEntriesByType("resource")
    .filter(entry => entry.name.endsWith(".woff2")).reduce((sum, entry) => sum + entry.encodedBodySize, 0));
  console.log("Initial JSON gzip bytes", bytes, "font bytes", fonts);
  assert.ok(bytes < 400000 && fonts < 600000, "Initial transfer budget exceeded");
  // Safari zooms into smaller fields and leaves the page off to one side.
  assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll("input:not([type=checkbox],[type=file]),select,textarea")]
    .filter(field => parseFloat(getComputedStyle(field).fontSize) < 16).map(field => field.id)), [], "Fields under 16px");
  // The pinned bar is one solid block across the screen, so no headline shows through or beside it.
  await page.evaluate(() => window.scrollTo({top:900, behavior:"instant"}));
  assert.deepEqual(await page.evaluate(() => {
    const bar = document.querySelector(".site-header");
    const {left, right, top, bottom} = bar.getBoundingClientRect();
    const outside = [...bar.querySelectorAll("*")].filter(node => {
      const box = node.getBoundingClientRect();
      return box.height > 1 && (box.bottom > bottom || box.top < top);
    }).length;
    return [left, innerWidth - right, top, outside];
  }), [0, 0, 0, 0], "The pinned header should have no gap");
  await page.evaluate(() => window.scrollTo({top:0, behavior:"instant"}));
  await page.locator("#filters-toggle").click();
  await page.locator("#days").selectOption("7");
  await page.locator("#origin-filter").selectOption({index:1});
  await accessible("advanced search");
  await page.locator("#reset-search").click();
  await page.locator("#filters-toggle").click();
  assert.ok(await page.evaluate(async () => {
    await document.fonts.ready;
    return ["DM Sans Variable", "Noto Sans KR Variable"].every(name =>
      [...document.fonts].some(font => font.family.replaceAll('"', "") === name && font.status === "loaded"));
  }), "Self-hosted fonts should load");
  assert.ok(await page.locator(".article-card").first().evaluate(
    element => element.getBoundingClientRect().top < 300), "First article should appear on the first mobile screen");
  assert.equal(await page.locator("#brief").isVisible(), false, "Phones already start with the top stories");
  await page.locator(".article-card .save-action").first().click();
  assert.equal(await page.locator("#count-saved").innerText(), "1");
  await page.locator("#toast button").click();
  assert.equal(await page.locator("#count-saved").innerText(), "0");
  await page.locator("#search-open").click();
  assert.equal(await page.evaluate(() => document.activeElement.id), "search-input");
  await page.locator("#search-input").fill("a");
  await page.locator("#search-cancel").click();
  assert.equal(await page.locator("#search-input").inputValue(), "");
  await page.locator("#search-open").click();
  await page.locator("#search-input").fill("zzzz-no-matching-article");
  await page.waitForFunction(() => document.querySelector("#result-count").textContent.startsWith("0개"));
  await page.locator(".empty-state button").click();
  await page.locator(".mobile-bar [data-panel='settings']").click();
  assert.equal(await page.locator("#settings").evaluate(element => element.open), true);
  await accessible("settings");
  await page.locator("#font-size").selectOption("large");
  await page.locator("#settings .close").click();
  await page.locator("#filters-toggle").click();
  await page.locator("#density").check();
  await page.locator("#theme-toggle").click();
  await page.reload();
  await ready();
  assert.deepEqual(await page.evaluate(() => [
    document.body.dataset.size, document.body.classList.contains("compact"),
    document.documentElement.dataset.theme]), ["large", true, "dark"]);
  await page.locator("#filters-toggle").click();
  await page.locator("#density").uncheck();
  await accessible("dark");
  assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor), "rgb(23, 27, 24)");
  await page.locator("#filters-toggle").click();
  await page.locator("#theme-toggle").click();
  await page.locator(".mobile-bar [data-panel='library']").click();
  await page.locator("#library [data-go='saved']").click();
  assert.equal(await page.locator("#view-title").innerText(), "저장한 글");
  await page.locator("[data-view='reading']").click();
  await page.locator(".mobile-bar [data-panel='library']").click();
  await accessible("library");
  await page.locator("#library [data-panel='sources']").click();
  assert.equal(await page.locator("#sources").evaluate(element => element.open), true);
  assert.ok(await page.locator("#source-list .source-row").count() > 0);
  await accessible("sources");
  await page.locator("#sources .close").click();
  await page.waitForFunction(() => !!navigator.serviceWorker.controller);
  await context.setOffline(true);
  await page.reload();
  await ready();
  assert.match(await page.locator("#updated-at").textContent(), /오프라인/);
  assert.match(await page.locator("#notice").innerText(), /오프라인/);
  await context.setOffline(false);
  for (const section of ["reading", "economy-blog", "economy", "news"]) {
    await page.locator('[data-view="' + section + '"]').click();
    await page.locator(".article-card").first().waitFor();
    await accessible(section);
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), section);
  }
  assert.ok(recent.highlights.length > 0, "The sample should contain top stories");
  mode = "newer";
  await page.locator('.nav-item[data-view="top"]').click();
  await page.locator("#top-refresh").waitFor({state:"visible"});
  assert.match(await page.locator("#top-live-text").innerText(), /새 목록이 준비됐어요/);
  mode = "normal";
  await page.locator("#top-refresh").click();
  await ready();
  assert.equal(await page.locator("#view-title").innerText(), "주요 소식");
  await page.locator('[data-top-period="168"]').click();
  await page.locator(".top-story").first().waitFor();
  await accessible("top");
  assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), "top");
  const reports = page.locator(".top-reports").first();
  await reports.locator("summary").click();
  assert.ok(await reports.locator("a").count() >= 2);
  await page.reload();
  await ready();
  assert.equal(await page.locator("#view-title").innerText(), "주요 소식");
  assert.equal(await page.locator('[data-top-period="168"]').getAttribute("aria-pressed"), "true");
  await page.locator('[data-top-section="economy"]').click();
  assert.equal(await page.locator('.top-column[data-column="news"]').count(), 0);
  await page.locator('[data-view="news"]').click();
  const grouped = page.locator("article:has(.story)").first();
  const more = page.locator("#load-more");
  while (!await grouped.count() && await more.isVisible()) {
    const before = await page.locator(".article-card").count();
    await more.click();
    await page.waitForFunction(n => document.querySelectorAll(".article-card").length > n, before);
  }
  const id = await grouped.getAttribute("data-article-id");
  const card = page.locator('[data-article-id="' + id + '"]');
  const size = await card.locator(".story a").count() + 1;
  await card.locator(".more-action").click();
  await accessible("story menu");
  await page.locator("#story-menu").getByText("읽음으로 표시", {exact:true}).click();
  assert.equal(await reads(), 1);
  await card.locator(".more-action").click();
  await page.locator("#story-menu").getByText(/모두 읽음/).click();
  assert.equal(await reads(), size);
  await page.locator("#filters-toggle").click();
  await page.locator("#group-stories").uncheck();
  mode = "partial";
  await page.reload();
  await ready(recent.articles.length);
  await page.locator("#archive-retry").waitFor();
  assert.equal(await reads(), size);
  assert.equal(await page.locator("#group-stories").isChecked(), false);
  mode = "error";
  await page.reload();
  await ready();
  assert.match(await page.locator("#notice").innerText(), /저장된 목록/);
  mode = "normal";
  await page.reload();
  await ready();
  assert.equal(await page.locator("#notice").isVisible(), false);
  // Two open tabs must keep each other's changes.
  const other = await context.newPage();
  await other.goto(page.url());
  await other.waitForFunction(() => document.querySelectorAll("[data-article-id] .save-action").length > 1);
  const saves = tab => tab.locator("[data-article-id] .save-action");
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("moaread-state-v1")).savedIds.length);
  const before = await saved();
  await saves(other).nth(0).click();
  await page.waitForTimeout(300);
  await saves(page).nth(1).click();
  assert.equal(await saved(), before + 2);
  assert.equal(await reads(), size);
  await other.close();
  assert.deepEqual(errors, []);
  console.log("Browser passed:", total, "articles, 4 sections, top stories, grouped reads, preferences, offline, partial refresh, HTTP 503, recovery");
}

server.listen(0, "127.0.0.1", async () => {
  let browser;
  try {
    browser = safari ? await webkit.launch()
      : await chromium.launch({channel:process.platform === "win32" ? "msedge" : "chrome"});
    const home = "http://127.0.0.1:" + server.address().port + "/technews/";
    const parts = {
      reader: () => check(browser),
      insights: () => require("./insights.cjs")(browser, home),
      place: () => require("./place.cjs")(browser, home, total),
      cloud: () => require("./cloud.cjs")(browser, home),
    };
    // PART=cloud runs one of them. Each starts from nothing, so separate processes can run at the same time.
    for (const name of process.env.PART ? [process.env.PART] : Object.keys(parts)) {
      mode = "normal";
      await parts[name]();
    }
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  } finally {
    await browser?.close();
    server.close();
  }
});
