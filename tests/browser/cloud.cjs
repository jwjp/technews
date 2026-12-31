const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");

/** The part of GitHub that the sync uses, with its rules for versions. */
function github() {
  const store = {content:null, writes:0, race:null, status:0, isPrivate:true, keys:new Set()};
  const sha = body => createHash("sha1").update(`blob ${body.length}\0`).update(body).digest("hex");
  store.handle = async route => {
    const request = route.request();
    const headers = {"access-control-allow-origin":"*", "access-control-allow-headers":"*, authorization", "access-control-allow-methods":"*"};
    const reply = (status, body = {}) => route.fulfill({status, headers, contentType:"application/json",
      body:Buffer.isBuffer(body) ? body : JSON.stringify(body)});
    if (request.method() === "OPTIONS") return reply(204);
    store.keys.add(await request.headerValue("authorization"));
    if (store.status) return reply(store.status);
    if (request.url().endsWith("/repos/me/reading")) return reply(200, {private:store.isPrivate});
    if (!request.url().endsWith("/repos/me/reading/contents/moaread.json")) return reply(404);
    if (request.method() === "GET") return store.content ? reply(200, store.content) : reply(404);
    if (store.race) { store.content = store.race(store.content); store.race = null; }
    const {content, sha:base} = JSON.parse(request.postData());
    if (store.content && !base) return reply(422);
    if (store.content && base !== sha(store.content)) return reply(409);
    store.content = Buffer.from(content, "base64");
    store.writes++;
    return reply(store.writes === 1 ? 201 : 200);
  };
  return store;
}

module.exports = async function checkCloud(browser, url) {
  const store = github();
  const contexts = [];
  const device = async viewport => {
    const context = await browser.newContext({viewport, serviceWorkers:"block"});
    contexts.push(context);
    await context.route("https://api.github.com/**", store.handle);
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", error => { throw error; });
    await page.goto(url + "#reading");
    await page.locator(".article-card").first().waitFor();
    const state = () => page.evaluate(() => JSON.parse(localStorage.getItem("moaread-state-v1")));
    const open = async () => {
      await page.locator('[data-panel="settings"]:visible').first().click();
      await page.locator("#cloud-form,#cloud-linked").first().evaluate(node => { node.closest("details").open = true; });
    };
    const done = () => page.waitForFunction(() => /동기화 완료/.test(document.querySelector("#cloud-status").textContent));
    const link = async () => {
      await open();
      await page.fill("#cloud-repository", "https://github.com/me/reading");
      await page.fill("#cloud-token", "test-key");
      await page.click("#cloud-form button");
    };
    const sync = async () => {
      await page.evaluate(() => { document.querySelector("#cloud-status").textContent = ""; });
      await page.click("#cloud-now");
      await done();
    };
    const close = () => page.locator("#settings .close").click();
    return {page, state, open, done, link, sync, close};
  };
  try {
    const phone = await device({width:390, height:760});
    const computer = await device({width:1440, height:900});
    await phone.page.locator(".article-card .save-action").first().click();
    await phone.page.locator(".article-card .save-action").nth(1).click();
    await phone.page.evaluate(() => document.querySelector('.nav-item[data-view="saved"]').click());
    await phone.page.locator(".folder-action").first().click();
    await phone.page.fill(".menu-field input", "업무");
    await phone.page.click(".menu-field button");
    const [first, second] = (await phone.state()).savedIds;

    // A public place is refused before anything is sent.
    store.isPrivate = false;
    await phone.link();
    await phone.page.waitForFunction(() => /공개 저장소/.test(document.querySelector("#cloud-status").textContent));
    assert.equal(store.writes, 0);
    assert.equal(await phone.page.evaluate(() => localStorage.getItem("moaread-cloud")), null);
    store.isPrivate = true;
    await phone.page.fill("#cloud-token", "test-key");
    await phone.page.click("#cloud-form button");
    await phone.done();
    assert.equal(store.writes, 1);

    await computer.page.locator('[data-panel="settings"]:visible').first().click();
    await computer.page.fill("#companies", "삼성전자");
    await computer.close();
    await computer.link();
    await computer.done();
    let there = await computer.state();
    assert.deepEqual([...there.savedIds].sort(), [first, second].sort());
    assert.ok(Object.values(there.folders).includes("업무"));
    await phone.sync();
    assert.equal((await phone.state()).companies, "삼성전자");
    assert.equal(await phone.page.inputValue("#companies"), "삼성전자");

    // Nothing changed, so nothing is written.
    const writes = store.writes;
    await computer.sync();
    await phone.sync();
    assert.equal(store.writes, writes);

    // Another device saves between reading and writing: both changes stay.
    await computer.close();
    await computer.page.evaluate(() => document.querySelector('.nav-item[data-view="saved"]').click());
    await computer.page.locator(`[data-article-id="${second}"] .save-action`).click();
    await computer.open();
    store.race = content => {
      const data = JSON.parse(content);
      data.changes.push(["readIds/from-a-third-device", Date.now()]);
      return Buffer.from(JSON.stringify(data));
    };
    await computer.sync();
    await phone.sync();
    there = await phone.state();
    assert.deepEqual(there.savedIds, [first]);
    assert.ok(there.readIds.includes("from-a-third-device"));

    // An expired key is reported, and the key never leaves with the settings.
    store.status = 401;
    await phone.page.click("#cloud-now");
    await phone.page.waitForFunction(() => /토큰이 만료/.test(document.querySelector("#cloud-status").textContent));
    assert.ok(!JSON.stringify(there).includes("test-key") && !store.content.includes("test-key"));
    assert.deepEqual([...store.keys], ["Bearer test-key"]);
    await phone.page.click("#cloud-leave");
    assert.equal(await phone.page.evaluate(() => localStorage.getItem("moaread-cloud")), null);
    assert.deepEqual((await phone.state()).savedIds, [first]);
    console.log("Cloud sync passed: two devices, preferences, a race, a public repository and an expired key");
  } finally {
    for (const context of contexts) await context.close();
  }
};
