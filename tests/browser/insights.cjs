const assert = require("node:assert/strict");

// A fresh browser context keeps the smoke test out of the reader's own library.
module.exports = async function checkInsights(browser, url) {
  const context = await browser.newContext({viewport:{width:1440,height:960}});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(url + "#reading");
    const first = page.locator(".article-card").first();
    await first.waitFor();
    await page.waitForSelector("#archive-status", {state:"hidden"});
    await page.click("#brief-more");
    assert.equal(await page.locator("#view-title").innerText(), "주요 소식");
    await page.goBack();
    await first.waitFor();
    await first.locator(".read-action").click();
    await first.locator(".save-action").click();
    await page.locator('[data-panel="settings"]:visible').first().click();
    await page.fill("#companies", "삼성전자, 엔비디아");
    await page.check("#personal");
    await page.locator("#weights").locator("..").locator("summary").click();
    await page.locator("#weights select").first().selectOption("3");
    await page.locator("#read-stats").locator("..").locator("summary").click();
    await page.waitForFunction(() => document.querySelector("#read-stats").textContent.includes("1건"));
    await page.click("#settings .close");
    await page.click('[data-view="saved"]');
    await page.click(".folder-action");
    await page.fill(".menu-field input", "검토");
    await page.press(".menu-field input", "Enter");
    await page.click("#toast button");
    assert.equal(await page.locator(".folder-action").innerText(), "폴더 지정");
    await page.click(".folder-action");
    await page.fill(".menu-field input", "검토");
    await page.click(".menu-field button");
    await page.click(".folder-action");
    assert.equal(await page.locator("#story-menu [aria-current]").innerText(), "검토");
    await page.keyboard.press("Escape");
    await page.selectOption("#folder-filter","검토");
    assert.equal(await page.locator(".article-card").count(),1);
    await page.reload();
    await first.waitFor();
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("moaread-state-v1")));
    assert.ok(saved.personal && saved.companies.includes("삼성전자") && Object.values(saved.weights).includes(3));
    assert.ok(Object.values(saved.folders).includes("검토"));
    await page.click('[data-view="top"]');
    await page.click('[data-top-period="24"]');
    const reports = page.locator(".top-reports");
    const count = await reports.count();
    for (const report of await reports.all()) {
      const n = await report.locator("a").count();
      assert.ok((await report.locator("summary").innerText()).includes("기사 " + n + "건"));
      const lead = await report.locator("..").locator("..").locator(".top-title a").getAttribute("href");
      assert.equal(lead, await report.locator("a").last().getAttribute("href"));
    }
    if (count) {
      await reports.first().locator("summary").click();
      assert.match(await reports.first().innerText(), /시간순/);
    }
    if (count) {
      // Subscribing and hiding wait in the menu; the list itself shows none of it.
      const choose = async (item, name) => {
        await item.locator(".more-action").click();
        await page.locator("#story-menu button").filter({hasText:name}).click();
      };
      assert.equal(await page.getByText("소식 숨기기").count(), 0);
      const story = page.locator(".top-story").first();
      const id = await story.getAttribute("data-article-id");
      const same = page.locator(`.top-story[data-article-id="${id}"]`);
      await choose(story, "소식 숨기기");
      assert.equal(await same.count(), 0);
      await page.click("#toast button");
      assert.equal(await same.count(), 1);
      await choose(same, "소식 구독");
      await page.click('[data-view="following"]');
      await first.waitFor();
      await choose(first, "소식 숨기기");
      await page.reload();
      await page.click('[data-view="muted"]');
      await choose(first, "숨김 해제");
      await page.click('[data-view="following"]');
      await choose(first, "구독 해제");
      assert.equal(await page.locator(".article-card").count(), 0);
      console.log("Event subscription, persistence, hide and restore passed");
    }
    console.log("Personal settings, reading statistics, folder and timeline checks passed", count);
  } finally {
    await context.close();
  }
};
