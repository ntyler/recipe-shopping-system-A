const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({
        viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true, reducedMotion: "reduce"
    });
    const errors = [];
    page.setDefaultTimeout(12000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["error", "warning"].includes(message.type())) errors.push(message.text());
    });
    await page.context().addCookies([{...cookie, url: base}]);
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
        return route.continue();
    });

    const recipes = page.locator("#mobileRecipes");
    const cards = recipes.locator(".mr-card");
    const sheet = recipes.locator("dialog");
    const region = page.locator("[data-app-content]");
    const tap = selector => recipes.locator(selector).tap();
    try {
        await page.goto(base + "/#recipesPage");
        await cards.first().waitFor();
        assert.equal(await cards.count(), 14);
        assert.equal(await page.locator("[data-current-recipe-row]").count(), 0);
        for (const width of [320, 390, 768, 1024]) {
            await page.setViewportSize({width, height: 844});
            assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth));
            const [first, second] = await cards.evaluateAll(els => els.slice(0, 2).map(el => el.getBoundingClientRect()));
            assert.equal(first.top, second.top);
            assert.ok(first.right < second.left);
            assert.equal((await cards.first().locator(".mr-heart").boundingBox()).width, 44);
        }
        await page.setViewportSize({width: 390, height: 844});
        for (const mode of ["light", "dark"]) {
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode), mode);
            assert.ok(await cards.first().evaluate(el =>
                getComputedStyle(el).backgroundColor !== getComputedStyle(el.querySelector("h3")).color));
        }
        await tap("[data-mr-panel=filters]");
        await sheet.locator("[name=query]").fill("Huancaina");
        await tap("[type=submit]");
        assert.equal(await cards.count(), 1);
        await tap(".mr-chips button");
        await tap("[data-mr-panel=filters]");
        await sheet.locator("[name=profiles]").selectOption("Example");
        await sheet.locator("[name=minutes]").selectOption("30");
        await tap("[type=submit]");
        assert.equal(await cards.count(), 1);
        assert.equal(await cards.locator("h3").innerText(), "Recipe 12");
        await tap("[data-mr-view]");
        await page.reload();
        await page.locator("#mobileRecipes.mr-list .mr-card").first().waitFor();
        assert.match(await recipes.locator(".mr-chips").innerText(), /Example/);
        await recipes.locator(".mr-chips button").first().tap();
        await tap(".mr-chips button");
        assert.equal(await cards.count(), 14);

        await tap("[data-mr-panel=sort]");
        assert.ok(await sheet.locator("[data-mr-order=added]").isHidden());
        await tap("[data-mr-order=minutes]");
        assert.equal(await cards.first().locator("h3").innerText(), "Recipe 12");
        assert.match(await cards.nth(1).locator("h3").innerText(), /Papas/);
        await tap("[data-mr-tab=favorites]");
        assert.equal(await cards.count(), 1);
        const saved = page.waitForResponse(r => r.url().endsWith("/api/recipe_favorite") && r.request().method() === "POST");
        await tap(".mr-heart");
        assert.ok((await saved).ok());
        await recipes.getByText(/No favorites yet/).waitFor();
        assert.equal(await page.locator(".app-home-recipe-favorite").first().getAttribute("aria-pressed"), "false");
        await page.reload();
        await recipes.getByText(/No favorites yet/).waitFor();
        const nav = page.locator(".app-mobile-bottom-nav");
        await nav.getByText("Cookbooks", {exact: true}).tap();
        await page.locator("#mobileCookbooks .cb-open").first().tap();
        const heart = page.locator('#mobileBookRecipes .mr-heart[data-recipe-url="https://example.com/dish0"]');
        await heart.waitFor();
        assert.equal(await heart.getAttribute("aria-pressed"), "false");
        const update = page.waitForResponse(r => r.url().endsWith("/api/recipe_favorite") && r.request().method() === "POST");
        await heart.tap();
        assert.ok((await update).ok());
        await nav.getByText("Recipes", {exact: true}).tap();
        await recipes.locator('.mr-heart[aria-pressed="true"]').waitFor();
        await tap("[data-mr-tab=all]");
        await tap("[data-mr-panel=filters]");
        await sheet.locator("[name=query]").fill("not a recipe");
        await tap("[type=submit]");
        await recipes.getByText("No matching recipes").waitFor();
        await tap(".mr-message button");

        await region.evaluate(el => { el.scrollTop = 540; });
        const y = await region.evaluate(el => el.scrollTop);
        const link = cards.nth(7).locator(".mr-open");
        const url = await link.getAttribute("data-recipe-url");
        await link.tap();
        const preview = page.locator("#recipePreviewPage");
        const pencil = preview.getByRole("button", {name: "Quick Edit", exact: true});
        await pencil.waitFor();
        await preview.locator("h1").waitFor();
        assert.equal(new URL(page.url()).searchParams.get("url"), url);
        assert.equal(await page.locator("#recipeEditModal").isVisible(), false);
        assert.equal(await preview.locator(".quick-banner").count(), 0);
        // No ingredients in this fixture. A hidden ingredient dialog must not intercept taps.
        await pencil.tap();
        await preview.locator(".quick-banner").waitFor();
        await preview.getByRole("button", {name: "Cancel", exact: true}).tap();
        await pencil.waitFor();
        await page.goBack();
        await cards.first().waitFor();
        await page.waitForFunction(y => document.querySelector("[data-app-content]").scrollTop === y, y);
        await tap(".mr-manage");
        await page.locator("[data-current-recipe-row]").first().waitFor();
        await nav.getByText("Recipes", {exact: true}).tap();
        await tap("[data-mr-add]");
        await page.waitForURL("**/recipe/edit?**");
        await page.locator("#recipeEditModal").waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
