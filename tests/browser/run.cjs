// Serve the built site under the same path prefix as Pages, including real worker requests.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const {chromium} = require("playwright-core");

const root = path.resolve(process.argv[2] || "_pages");
const read = name => JSON.parse(fs.readFileSync(path.join(root, "data", name + ".json")));
const recent = read("articles");
const total = recent.articles.length + read("archive").articles.length;
const types = {html:"text/html; charset=utf-8", js:"text/javascript", css:"text/css",
  json:"application/json", webmanifest:"application/manifest+json", svg:"image/svg+xml", png:"image/png"};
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
  if (mode === "partial" && file === "data/articles.json") {
    return res.end(JSON.stringify({...recent, generatedAt:new Date(Date.parse(recent.generatedAt) + 60000).toISOString()}));
  }
  fs.createReadStream(target).pipe(res);
});

async function check(browser) {
  const context = await browser.newContext({viewport:{width:375, height:812}});
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(15000);
  const ready = (count = total) => page.waitForFunction(n =>
    document.querySelector("#article-count")?.textContent.startsWith(n + "개의 글"), count.toLocaleString("ko-KR"));
  const reads = () => page.evaluate(() => JSON.parse(localStorage.getItem("moaread-state-v1")).readIds.length);
  await page.goto("http://127.0.0.1:" + server.address().port + "/technews/");
  await ready();
  await page.waitForFunction(() => !!navigator.serviceWorker.controller);
  await context.setOffline(true);
  await page.reload();
  await ready();
  assert.match(await page.locator("#updated-at").innerText(), /오프라인/);
  await context.setOffline(false);
  for (const section of ["reading", "economy-blog", "economy", "news"]) {
    await page.locator('[data-view="' + section + '"]').click();
    await page.locator(".article-card").first().waitFor();
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), section);
  }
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
  await card.locator(".article-bottom .subtle-action").click();
  assert.equal(await reads(), 1);
  await card.locator("summary").first().click();
  await card.locator(".story button").click();
  assert.equal(await reads(), size);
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
  assert.match(await page.locator("#updated-at").innerText(), /저장된 목록/);
  mode = "normal";
  await page.reload();
  await ready();
  assert.doesNotMatch(await page.locator("#updated-at").innerText(), /저장된 목록/);
  assert.deepEqual(errors, []);
  console.log("Browser passed:", total, "articles, 4 sections, grouped reads, preferences, offline, partial refresh, HTTP 503, recovery");
}

server.listen(0, "127.0.0.1", async () => {
  let browser;
  try {
    browser = await chromium.launch({channel:process.platform === "win32" ? "msedge" : "chrome"});
    await check(browser);
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  } finally {
    await browser?.close();
    server.close();
  }
});
