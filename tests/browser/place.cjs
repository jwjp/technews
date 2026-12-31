const assert = require("node:assert/strict");

// The list, the position and the filters must survive a reload and the back button.
module.exports = async function checkPlace(browser, url, total) {
  const context = await browser.newContext({viewport:{width:390, height:760}});
  try {
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(15000);
    const ready = async () => {
      await page.locator(".top-story:visible,.article-card:visible").first().waitFor();
      await page.waitForFunction(count => document.querySelector("#article-count").textContent.startsWith(count + "개의 글"),
        total.toLocaleString("ko-KR"));
    };
    const title = () => page.locator("#view-title").textContent();
    const place = () => page.evaluate(() => {
      const card = [...document.querySelectorAll("[data-article-id]")]
        .find(node => node.offsetParent && node.getBoundingClientRect().bottom > 54);
      return [location.hash, card.dataset.articleId, Math.round(card.getBoundingClientRect().top)];
    });
    const same = async expected => {
      // Fonts and late articles may still move the page for a moment.
      await page.waitForFunction(([id, top]) => {
        const card = [...document.querySelectorAll(`[data-article-id="${CSS.escape(id)}"]`)].find(node => node.offsetParent);
        return card && Math.abs(card.getBoundingClientRect().top - top) <= 2;
      }, expected.slice(1));
      assert.equal((await place())[0], expected[0]);
    };
    // Playwright would scroll to the button first; the reader's position is what is tested here.
    const open = view => page.evaluate(name => document.querySelector(`.nav-item[data-view="${name}"]`).click(), view);
    const scroll = async y => {
      await page.evaluate(top => window.scrollTo({top, behavior:"instant"}), y);
      await page.waitForFunction(() => history.state?.y > 0 && Math.abs(history.state.y - scrollY) < 2);
    };
    await page.goto(url);
    await ready();
    assert.equal(await title(), "주요 소식");
    await scroll(900);
    const home = await place();
    await open("all");
    assert.equal(await page.evaluate(() => scrollY), 0);
    await page.locator("#load-more").click();
    await scroll(5200);
    const list = await place();
    await page.reload();
    await ready();
    assert.equal(await title(), "전체 글");
    await same(list);
    await page.goBack();
    assert.equal(await title(), "주요 소식");
    await same(home);
    await page.goForward();
    await same(list);

    // An address opens its list, and an unknown one opens the first screen.
    await page.goto(url + "#economy");
    assert.equal(await title(), "경제 뉴스");
    assert.match(await page.title(), /^경제 뉴스/);
    await page.goto(url + "#nowhere");
    assert.equal(await title(), "주요 소식");

    // A search with its results is a place too.
    await open("all");
    await page.locator("#search-open").click();
    await page.locator("#search-input").fill("AI");
    await page.waitForFunction(() => !document.querySelector("#result-count").textContent
      .startsWith(document.querySelector("#count-all").textContent + "개"));
    await scroll(300);
    const found = await page.locator("#result-count").textContent();
    await page.reload();
    await ready();
    assert.equal(await page.locator("#search-input").inputValue(), "AI");
    assert.equal(await page.locator("#result-count").textContent(), found);

    // After a long break the list opens at the top, where the new articles are.
    await page.evaluate(() => {
      window.addEventListener("pagehide", event => event.stopImmediatePropagation(), {capture:true});
      history.replaceState({...history.state, at:Date.now() - 7 * 3600000}, "");
      const keep = history.replaceState;
      history.replaceState = function () { if (arguments[0].at < Date.now() - 3600000) keep.apply(this, arguments); };
    });
    await page.reload();
    await ready();
    assert.equal(await page.evaluate(() => scrollY), 0);
    assert.deepEqual(errors, []);
    console.log("Place passed: reload, back, forward, addresses, search and a long break");
  } finally {
    await context.close();
  }
};
