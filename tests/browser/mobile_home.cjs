const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({isMobile: true, hasTouch: true, reducedMotion: "reduce"});
    const errors = [];
    page.setDefaultTimeout(10000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["error", "warning"].includes(message.type()))
            errors.push(message.location().url + " " + message.text());
    });
    await page.context().addCookies([{...cookie, url: base}]);
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
        return route.continue();
    });

    const home = page.locator("[data-app-home-dashboard]");
    const nav = page.locator(".app-mobile-bottom-nav");
    const meals = home.locator("[data-home-section=meals]");
    const cards = home.locator(".app-home-recipe-grid");
    const collapse = page.locator("[data-home-fold-all]");
    try {
        await page.setViewportSize({width: 320, height: 680});
        await page.goto(base);
        await home.waitFor();
        for (const width of [320, 390, 430]) {
            await page.setViewportSize({width, height: 844});
            const tiles = await home.locator(".app-home-summary-card").evaluateAll(els =>
                els.map(el => el.getBoundingClientRect()));
            assert.equal(tiles.length, 4);
            assert.equal(tiles[0].top, tiles[1].top);
            assert.equal(tiles[2].top, tiles[3].top);
            assert.ok(tiles[2].top > tiles[0].bottom);
            assert.ok(await nav.evaluate(el => el.scrollWidth <= el.clientWidth &&
                [...el.children].filter(link => link.offsetWidth).every(link => link.offsetTop === el.firstElementChild.offsetTop)));
            assert.ok(await home.evaluate(el => el.scrollWidth <= el.clientWidth));
            assert.ok((await meals.boundingBox()).y < (await cards.boundingBox()).y);
        }
        assert.equal(await meals.locator("h2").innerText(), "Today's Meal Plan");
        assert.equal(await meals.locator(".app-home-meal-slot:visible").count(), 1);
        assert.match(await meals.innerText(), /2 servings/);
        const recent = cards.locator(".rl-card");
        const first = recent.first();
        assert.ok(await home.getByText("No recipes yet.").isHidden());
        assert.equal(await recent.count(), 4);
        assert.equal(await first.locator("h3").innerText(), "Papas a la Huancaína");
        assert.equal(await first.locator(".rl-stars .filled").count(), 2);
        assert.equal(await first.locator("[data-time]").innerText(), "30 min");
        assert.equal(await first.locator("[data-energy-serving]").innerText(), "659 kcal / serving");
        assert.equal(await first.locator("[data-energy-total]").innerText(), "5,272 kcal total");
        assert.equal(await first.locator("[data-category]").innerText(), "Appetizer");
        assert.equal(await home.getByRole("button", {name: "Recent Recipes display options"}).count(), 0);
        assert.equal(await cards.locator("[data-inferred]:visible").count(), 0);
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/home-recipe-display.png", animations: "disabled"
        });
        await page.evaluate(() => setRecipeBadgesHidden(false));
        assert.equal(await cards.locator("[data-inferred]:visible").count(), 4);
        const book = first.locator("[data-menu=book]");
        assert.equal(await book.innerText(), "pisco-mar");
        await book.tap();
        await first.locator("[data-popup=book]:popover-open").waitFor();
        await page.keyboard.press("Escape");
        await first.locator("[data-menu=actions]").tap();
        await first.locator("[data-popup=actions]:popover-open").waitFor();
        await page.keyboard.press("Escape");
        await first.locator('[data-star="4"]').tap();
        await first.locator('[data-star="4"][aria-pressed="true"]').waitFor();
        await first.locator("[data-recipe-favorite]").tap();
        await cards.locator('[data-recipe-favorite][aria-pressed="true"]').waitFor();
        for (const state of ["false","true"]) {
            await page.locator('[data-history-toggle]').tap();
            const panel=page.locator('#editHistoryPanel');
            await panel.getByText('Home · Recent recipes').waitFor();
            await panel.locator('.eh-list button').filter({hasText:/Favorite Papas/}).tap();
            await first.locator('[data-recipe-favorite][aria-pressed="'+state+'"]').waitFor();
        }
        await first.locator("[data-action=details]").tap();
        await first.locator(".rl-details").waitFor();
        await first.locator('[data-step="1"]').tap();
        await page.evaluate(() => window.recipeLibrary.pendingScale("https://example.com/dish0"));
        assert.equal(await first.locator("[data-energy-total]").innerText(), "5,931 kcal total");
        await first.locator("[data-action=details]").tap();
        assert.ok(await home.isVisible());
        await cards.press("ArrowRight");
        await page.waitForFunction(() => document.querySelector(".app-home-recipe-grid").scrollLeft > 0);
        await collapse.tap();
        assert.equal(await collapse.getAttribute("aria-expanded"), "false");
        assert.ok(await cards.isHidden());
        await meals.locator(".home-fold-section").tap();
        await page.reload();
        await meals.locator(".home-plan-action").waitFor();
        assert.ok(await cards.isHidden());
        await page.setViewportSize({width: 1440, height: 900});
        await cards.waitFor();
        assert.ok(await collapse.isHidden());
        assert.ok(await first.locator("[data-inferred]").isVisible());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/home-recipe-display-desktop.png", animations: "disabled"
        });
        assert.equal(await meals.locator(".app-home-meal-slot:visible").count(), 2);
        // The narrow desktop side column must leave room for both the title and thumbnail.
        await page.setViewportSize({width: 1100, height: 844});
        const mealList = meals.locator(".app-home-meal-list");
        assert.ok(await mealList.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const mealName = await mealList.locator(".app-home-meal-name").first().boundingBox();
        const thumbnail = await mealList.locator(".app-home-meal-thumb").first().boundingBox();
        assert.ok(mealName.width > 0 && mealName.x + mealName.width <= thumbnail.x);
        await page.setViewportSize({width: 1920, height: 1080});
        const positions = await recent.evaluateAll(items => items.map(item => item.offsetTop));
        assert.equal(new Set(positions).size, 1);
        assert.equal(await first.locator("[data-energy-total]").innerText(), "5,931 kcal total");
        await home.locator('a[data-app-page-target="recipesPage"]').filter({hasText:"View all"}).first().click();
        const library = page.locator("#recipesPage .rl-card").first();
        await library.locator("h3 a").waitFor();
        await library.scrollIntoViewIfNeeded();
        assert.equal(await library.locator("h3").innerText(), "Papas a la Huancaína");
        assert.ok(await library.locator("[data-inferred]").isVisible());
        assert.equal(await library.locator(".rl-stars .filled").count(), 4);
        assert.equal(await library.locator("[data-recipe-favorite]").getAttribute("aria-pressed"), "true");
        assert.equal(await library.locator("[data-energy-total]").innerText(), "5,931 kcal total");
        await page.locator('[data-app-nav-action="home"]:visible').first().click();
        await home.waitFor();
        await page.setViewportSize({width: 390, height: 844});
        await collapse.waitFor();
        // The calendar and the Home summary now have independent refreshes.
        await meals.evaluate(el => {
            el.dataset.calendarDate = "2000-01-01";
            window.dispatchEvent(new Event("online"));
        });
        await meals.getByText(/No meals planned for today/).waitFor();
        assert.equal(await meals.locator(".app-home-meal-slot:visible").count(), 0);
        assert.match(await meals.innerText(), /No meals planned for today/);
        assert.ok(await cards.isHidden());

        // Force the inventory response to arrive after the user has left Pantry.
        const inventory = page.locator('[data-lazy-section="pantry"]');
        const url = new URL(await inventory.getAttribute("data-lazy-url"), base);
        let release;
        const delay = new Promise(resolve => { release = resolve; });
        const requested = page.waitForRequest(req => new URL(req.url()).pathname === url.pathname);
        await page.route(url.href + "*", async route => {
            await delay;
            await route.continue();
        });
        await home.locator('[data-app-page-target="pantryPage"]').first().tap();
        await requested;
        await nav.locator('[data-app-nav-action="home"]').tap();
        await home.waitFor();
        release();
        await page.locator('[data-lazy-section="pantry"][data-lazy-loaded="1"]').waitFor({state: "attached"});
        assert.ok(await home.isVisible());
        assert.ok(await page.locator("#pantryPage").isHidden());
        assert.equal(new URL(page.url()).hash, "#appPageHeader");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
