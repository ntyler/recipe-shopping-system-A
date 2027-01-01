const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    page.setDefaultTimeout(12000);
    await page.context().addCookies([{...cookie,url:base}]);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    let failOnce = true;
    await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (url.pathname === "/api/menu-library" && failOnce) {
            failOnce = false;
            return route.fulfill({status:503,body:"Unavailable"});
        }
        if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("[data-menus]");
    const createCard = root.locator(".ml-books").getByRole("link",{name:"Create Menu",exact:true});
    const dishes = page.locator(".ml-dishes");
    const ready = () => page.locator('.menu-stream[aria-busy="false"]').first().waitFor();
    const selected = () => page.evaluate(() => new FormData(document.getElementById("menuItemRecipeForm")).getAll("menu_item_ids"));
    try {
        await page.goto(base + "/menus");
        await root.getByRole("button", {name:"Try again"}).click();
        await ready();
        assert.equal(await root.locator(".ml-card").count(),2);
        assert.equal(await root.locator(".ml-count").innerText(),"2");
        assert.equal(await createCard.getAttribute("href"),await root.locator("[data-create]").getAttribute("href"));
        assert.ok(await createCard.evaluate(el => el === el.parentElement.lastElementChild && !!el.querySelector("svg")));
        for (const width of [320,390]) {
            await page.setViewportSize({width,height:844});
            assert.ok(await root.evaluate(el => {
                const title = el.querySelector(".ml-heading h2");
                const controls = el.querySelectorAll(".ml-controls button, .ml-more");
                return el.scrollWidth <= el.clientWidth + 1 &&
                    title.offsetHeight <= parseFloat(getComputedStyle(title).lineHeight) + 1 &&
                    [...controls].every(button => button.offsetWidth >= 44 && button.offsetHeight >= 44);
            }), "Menus heading and touch controls fit at " + width);
        }
        await root.locator("[data-layout]").tap();
        await page.reload();
        await page.locator(".ml-list .ml-link").first().waitFor();
        assert.equal(await createCard.count(),0);
        await root.getByRole("searchbox").fill("Dish 119");
        assert.equal(await root.locator(".ml-card").count(),1);
        await root.locator(".ml-link").tap();
        await ready();
        assert.equal(await dishes.locator("article").count(),120);
        await page.locator("[data-open=display]").tap();
        await page.locator(".ml-detail .cb-display select").selectOption("50");
        await ready();
        assert.equal(await dishes.locator("article").count(),50);
        await page.locator("[data-jump]").selectOption("s2");
        await dishes.locator("#section-s2").waitFor();
        await page.locator(".ml-search input").fill("Dish 119");
        await dishes.locator("input").uncheck();
        assert.equal((await selected()).length,119);
        await page.locator("[data-collapse]").click();
        await page.locator("[data-select=none]").click();
        assert.equal((await selected()).length,0);
        await page.locator("[data-select=all]").click();
        assert.deepEqual(await selected(),Array.from({length:120},(_,i)=>"i"+i));
        await page.locator(".ml-more-tools summary").click();
        await page.locator("a[href='#pdf-history']").click();
        await page.locator(".ml-logs article").waitFor();
        await page.goBack();
        await page.goBack();
        await ready();
        assert.equal(await root.getByRole("searchbox").inputValue(),"Dish 119");
        await root.locator("[data-layout]").tap();
        assert.equal(await createCard.count(),0);
        await root.locator("[data-clear]").tap();
        await page.locator("[data-app-content]").evaluate(el => el.scrollTo({top:el.scrollHeight,behavior:"instant"}));
        assert.ok(await createCard.evaluate(el => {
            const rect = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.bottom - 8));
        }),"The bottom navigation clears the Create Menu card");
        if (process.env.RECIPE_SCREENSHOTS) {
            await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + "/menus-create-phone.png",animations:"disabled"});
        }
        await createCard.tap();
        await page.getByRole("heading",{name:"Which cookbook is this menu for?"}).waitFor();
        assert.equal(page.url(),base + "/cookbooks/menu-builder");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
