const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:390,height:844}, hasTouch:true, reducedMotion:"reduce"});
        const errors = [], writes = [];
        page.on("pageerror", error => errors.push(error.message));
        page.setDefaultTimeout(18000);
        await page.context().addCookies([{...cookie,url:base}]);
        await page.context().route("**/*", route => {
            const req = route.request();
            const {origin,pathname} = new URL(req.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js") return route.fulfill({body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname.endsWith("/menu-orders")) writes.push(req.method());
            return route.continue();
        });
        await page.goto(base + "/cookbooks#cookbooksCard/supper/menu");
        const menu = page.locator(".cb-menu"), again = menu.locator("#cb-again"), picks = menu.locator("#cb-picks");
        const sheet = page.locator("#cbSheet");
        const choose = name => sheet.getByRole("button",{name,exact:true}).click();
        await picks.waitFor();
        assert.ok(await again.isHidden());
        assert.equal(await picks.locator("li").count(), 6);
        const first = picks.locator("strong").first();
        const name = await first.innerText();
        await picks.getByText("Why these?").click();
        await sheet.getByText(/Favorites, dishes/).waitFor();
        await page.keyboard.press("Escape");
        await first.click();
        assert.equal(await menu.locator(".cb-dish-title:focus").innerText(), name);
        const dish = menu.locator(".cb-dish").first();
        const [ordering] = await Promise.all([
            page.waitForEvent("popup"), dish.getByText(/Order online/).click(),
        ]);
        await ordering.close();
        assert.deepEqual(writes, []);
        await dish.getByRole("button",{name:/Actions for/}).click();
        await choose("I ordered this");
        await sheet.locator('input[type="date"]').fill("2025-01-03");
        await choose("Save order date");
        await again.waitFor();
        assert.equal(await again.locator("strong").innerText(), name);
        assert.equal(await picks.getByText(name,{exact:true}).count(),0);
        assert.equal(await again.locator("a").getAttribute("href"),"https://example.com/order");
        await page.reload();
        await again.waitFor();
        await picks.waitFor();
        await again.getByText(/2025/).waitFor();
        for (const width of [320,390,1024,1440]) {
            await page.setViewportSize({width,height:844});
            assert.ok(await menu.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
        }
        await picks.getByLabel("Next dishes").click();
        await page.waitForFunction(() => document.querySelector("#cb-picks ul").scrollLeft > 0);
        const search = menu.getByRole("searchbox");
        await search.fill("Papas");
        assert.ok(await again.isHidden() && await picks.isHidden());
        assert.equal(await menu.locator(".cb-dish:visible").count(),1);
        await search.clear();
        await page.locator(".cb-select").click();
        assert.ok(await again.isHidden() && await picks.isHidden());
        await page.locator(".cb-select").click();
        await again.waitFor();
        await again.locator(".cb-quick-actions").click();
        await choose("Edit order date");
        await choose("Remove from Order again");
        await again.waitFor({state:"hidden"});
        await picks.getByText(name,{exact:true}).waitFor();
        await page.locator(".cb-tabs [data-cb=recipes]").click();
        assert.ok(await picks.isHidden());
        assert.deepEqual(writes, ["PUT","DELETE"]);
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})();
