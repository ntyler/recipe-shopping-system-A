const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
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

    const recipes = page.locator("#currentRecipeUrlLogCard.rl");
    const cards = recipes.locator(".rl-card");
    const create = recipes.getByRole("button", {name:"Create Recipe",exact:true});
    const region = page.locator("[data-app-content]");
    const nav = page.locator(".app-mobile-bottom-nav");
    const tap = selector => recipes.locator(selector).tap();
    const count = n => page.waitForFunction(n => document.querySelectorAll("#recipesPage .rl-card").length === n,n);
    const capture = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + "/" + name + ".png"});
    };
    try {
        await page.goto(base + "/#recipesPage");
        await cards.first().waitFor();
        await count(14);
        assert.equal(await recipes.locator("[data-display]").inputValue(), "all");
        assert.equal(await recipes.locator("[data-open-pdfs]").count(),0);
        assert.equal(await page.locator("[data-current-recipe-row]").count(), 14);
        assert.equal(await recipes.locator(".rl-count").innerText(), "14");
        assert.ok(await create.evaluate(el => el === el.parentElement.lastElementChild && !!el.querySelector("svg")));
        for (const width of [320,390,768,1024,1440]) {
            await page.setViewportSize({width, height: 844});
            assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth), "Overflow at " + width);
            assert.equal(await nav.isVisible(), width < 1100);
            if (width < 1100) {
                const tabs = nav.locator(".app-mobile-nav-link:visible");
                assert.deepEqual(await tabs.allInnerTexts(), ["Home","Recipes","Lists","Planner","More"]);
                assert.ok(await tabs.evaluateAll(links => links.every(link =>
                    link.offsetWidth >= 44 && link.offsetHeight >= 44 && link.scrollWidth <= link.clientWidth + 1
                )), "Bottom navigation tap targets and labels fit at " + width);
            }
            assert.ok(await create.evaluate(el => el.scrollWidth <= el.clientWidth + 1 &&
                el.getBoundingClientRect().right <= innerWidth), "Create Recipe fits at " + width);
            if (width <= 390) {
                const toolbar = recipes.locator(".rl-toolbar");
                const sort = await toolbar.locator("[data-order]").boundingBox();
                assert.ok(sort.width >= 140, "Allow room for the active sort label at " + width);
                assert.ok(await toolbar.evaluate(el => [...el.querySelectorAll("button, select, input")].every(control =>
                    control.getBoundingClientRect().height >= 44 && control.scrollWidth <= control.clientWidth + 1
                )), "Recipe controls fit their touch targets at " + width);
            }
            const [first, second] = await cards.evaluateAll(els => els.slice(0, 2).map(el => el.getBoundingClientRect()));
            assert.equal(first.top, second.top);
            assert.ok(first.right < second.left);
        }
        await page.setViewportSize({width:390,height:844});
        for (const mode of ["light","dark"]) {
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode),mode);
            assert.ok(await cards.first().evaluate(el =>
                getComputedStyle(el).backgroundColor !== getComputedStyle(el.querySelector("h3")).color));
            await page.evaluate(() => Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations === 1).map(a => a.finished.catch(() => {}))));
            await capture("recipes-mobile-" + mode);
        }
        await recipes.locator("[name=query]").fill("Huancaina");
        await count(1);
        await tap(".rl-chips [data-remove=query]");
        await tap("[data-action=filters]");
        await recipes.locator("[name=profiles]").selectOption("Example");
        await recipes.locator("[name=minutes]").selectOption("30");
        assert.equal(await cards.count(),1);
        assert.equal(await cards.locator("h3").innerText(),"Recipe 12");
        await tap("[data-view=list]");
        await page.reload();
        await page.locator(".rl-list .rl-card").first().waitFor();
        assert.match(await recipes.locator(".rl-chips").innerText(), /Example/);
        await tap(".rl-chips [data-action=reset]");
        await count(14);
        assert.equal(await create.count(),0);
        await recipes.locator("[data-order]").selectOption("minutes");
        assert.equal(await cards.first().locator("h3").innerText(),"Recipe 12");
        assert.match(await cards.nth(1).locator("h3").innerText(),/Papas/);
        await tap("[data-recipe-tab=favorites]");
        assert.equal(await cards.count(), 1);
        const saved = page.waitForResponse(r => r.url().endsWith("/api/recipe_favorite") && r.request().method() === "POST");
        await tap("[data-recipe-favorite]");
        assert.ok((await saved).ok());
        await recipes.getByText(/No favorites yet/).waitFor();
        assert.equal(await page.locator("#homeRecentRecipes [data-recipe-favorite]").first().getAttribute("aria-pressed"), "false");
        await page.reload();
        await recipes.getByText(/No favorites yet/).waitFor();
        const more = nav.getByRole("button", {name:"Open all navigation"});
        const selected = await nav.locator(".is-active:visible").evaluate(el => getComputedStyle(el).backgroundColor);
        assert.notEqual(await more.evaluate(el => getComputedStyle(el).backgroundColor), selected);
        await more.tap();
        await page.keyboard.press("Escape");
        assert.ok(await more.evaluate(el => document.activeElement === el));
        await more.tap();
        await page.locator('#appMobileNavigationDrawer [data-app-page-target="cookbooksPage"]').tap();
        await page.locator("#mobileCookbooks .cb-open").first().tap();
        assert.equal(await more.getAttribute("aria-expanded"), "false");
        assert.equal(await more.evaluate(el => getComputedStyle(el).backgroundColor), selected);
        const heart = page.locator('#mobileBookRecipes .mr-heart[data-recipe-url="https://example.com/dish0"]');
        await heart.waitFor();
        assert.equal(await heart.getAttribute("aria-pressed"), "false");
        const update = page.waitForResponse(r => r.url().endsWith("/api/recipe_favorite") && r.request().method() === "POST");
        await heart.tap();
        assert.ok((await update).ok());
        await nav.getByText("Recipes", {exact: true}).tap();
        await recipes.locator('[data-recipe-favorite][aria-pressed="true"]').waitFor();
        await tap("[data-recipe-tab=all]");
        await recipes.locator("[name=query]").fill("not a recipe");
        await recipes.getByText("No matching recipes").waitFor();
        await tap(".rl-empty button");
        await count(14);
        await region.evaluate(el => { el.scrollTop = 540; });

        const link = cards.nth(7).locator(".rl-photo");
        const url = await link.getAttribute("data-recipe-url");
        await link.scrollIntoViewIfNeeded();
        const y = await link.evaluate(el => el.getBoundingClientRect().top);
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
        // Rows above the viewport can still use estimated heights. Verify the
        // same recipe stays in place even when the absolute scroll offset changes.
        await count(14);
        assert.equal(await link.getAttribute("data-recipe-url"),url);
        await page.waitForFunction(({url,y}) => {
            const photo = [...document.querySelectorAll("#recipesPage .rl-photo")].find(el => el.dataset.recipeUrl === url);
            return photo && Math.abs(photo.getBoundingClientRect().top - y) <= 3;
        }, {url,y});
        await recipes.locator("[data-collection]").selectOption("viewed");
        assert.equal(await cards.count(),1);
        assert.equal(await cards.first().locator(".rl-photo").getAttribute("data-recipe-url"),url);
        await recipes.locator("[data-collection]").selectOption("all");
        assert.equal(await page.getByText("Manage full collection").count(),0);
        await page.locator("[data-current-recipe-row]").first().waitFor();
        await nav.getByText("Recipes", {exact: true}).tap();
        await tap("[data-view=grid]");
        await create.evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await capture("create-recipe-phone");
        await create.tap();
        await page.waitForURL("**/recipe/edit?**");
        await page.locator("#recipeEditModal").waitFor();
        console.log(JSON.stringify({errors}));
    } catch(error) {
        await capture("recipes-failure");
        console.error(errors,page.url());
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
