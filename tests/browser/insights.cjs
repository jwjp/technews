const assert = require("node:assert/strict");

// A fresh browser context keeps the smoke test out of the reader's own library.
module.exports = async function checkInsights(browser, url) {
  const context = await browser.newContext({viewport:{width:1440,height:960}});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(url);
    const first = page.locator(".article-card").first();
    await first.waitFor();
    await page.waitForSelector("#archive-status", {state:"hidden"});
    await first.locator(".subtle-action").first().click();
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
    page.once("dialog", dialog => dialog.accept("검토"));
    await page.click(".folder-action");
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
      const actions = page.locator(".top-story .event-actions").first();
      await actions.getByText("소식 구독", {exact:true}).click();
      await page.click('[data-view="following"]');
      await first.waitFor();
      await first.getByText("소식 숨기기", {exact:true}).click();
      await page.reload();
      await page.click('[data-view="muted"]');
      await first.getByText("숨김 해제", {exact:true}).click();
      await page.click('[data-view="following"]');
      await first.getByText("구독 해제", {exact:true}).click();
      assert.equal(await page.locator(".article-card").count(), 0);
      console.log("Event subscription, persistence, hide and restore passed");
    }
    console.log("Personal settings, reading statistics, folder and timeline checks passed", count);
  } finally {
    await context.close();
  }
};
