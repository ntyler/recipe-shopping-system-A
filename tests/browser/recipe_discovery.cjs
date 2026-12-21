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

    const dialog = page.locator("#recipeDiscovery");
    const action = name => dialog.locator('[data-rd="' + name + '"]');
    const cards = dialog.locator(".rd-card");
    const sheet = page.locator("#mobileRecipeSheet");
    const capture = async name => {
        if (process.env.RULES_QA) await page.screenshot({path:process.env.RULES_QA + "/" + name + ".png"});
    };
    const submitted = [];
    page.on("request", req => {
        if (req.method() === "POST" && req.url().includes("recipe-discovery")) submitted.push(req.url());
    });
    try {
        await page.goto(base + "/#recipesPage");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await page.locator("#mobileRecipes .mr-card").first().waitFor();
        await page.locator('#mobileRecipes [data-mr-panel="filters"]').tap();
        await sheet.locator("[name=query]").fill("peruvain food");
        await sheet.getByText("1 match", {exact:true}).waitFor();
        await sheet.locator("[name=query]").fill("Peruvian food");
        await capture("library");
        await sheet.locator("button[type=submit]").tap();
        assert.equal(await page.locator("#mobileRecipes .mr-card:visible").count(), 1);
        await page.locator('#mobileRecipes [data-mr-panel="filters"]').tap();
        await sheet.locator("[data-discover]").tap();
        await dialog.locator("[data-scope]").getByText(/My Profile/).waitFor();
        assert.equal(await dialog.locator("textarea").inputValue(), "Peruvian food");
        for (const width of [320, 375, 390, 430, 768]) {
            await page.setViewportSize({width, height: 844});
            assert.ok(await dialog.locator(".rd-scroll").evaluate(el => el.scrollWidth <= el.clientWidth));
            const bounds = await action("submit").boundingBox();
            assert.ok(bounds && bounds.y + bounds.height <= 844);
            if (width === 390) await capture("phone");
        }
        await page.setViewportSize({width:390, height:844});
        await action("local").tap();
        assert.equal(await sheet.locator("[name=query]").inputValue(), "Peruvian food");
        await sheet.locator("[data-discover]").tap();
        await dialog.getByText("Peruvian food", {exact:true}).tap();
        assert.equal(submitted.length, 0);
        await action("submit").tap();
        await cards.first().waitFor();
        assert.equal(await cards.count(), 2);
        assert.equal(await cards.nth(1).isVisible(), false);
        await dialog.locator("[data-conflicts] summary").tap();
        assert.equal(await cards.nth(1).isVisible(), true);
        await capture("ideas");
        await action("more").tap();
        await dialog.getByText("Green rice", {exact:true}).waitFor();
        await cards.first().getByText("Preview recipe").tap();
        await dialog.getByText("Slice the potatoes.", {exact:true}).waitFor();
        await capture("preview");
        await action("back").tap();
        await cards.first().waitFor();
        await dialog.locator("[name=refinement]").fill("make it vegetarian");
        await dialog.getByText("Refine", {exact:true}).tap();
        await dialog.getByText(/Explore Peruvian food · make it vegetarian/).waitFor();
        await action("close").tap();
        await page.setViewportSize({width:1440,height:900});
        await page.locator('[aria-controls="recipeBrowseFilters"]').click();
        await page.locator("[data-recipe-browse-search]").fill("Recipe 12");
        await page.getByText("1 visible recipe.", {exact:true}).waitFor();
        await page.locator("#recipeBrowseFilters [data-discover]").click();
        await dialog.locator("textarea").waitFor();
        assert.equal(await dialog.locator("textarea").inputValue(), "Recipe 12");
        await capture("desktop");
        await action("close").click();
        const input = page.locator("[data-global-search-form] input:not([type=hidden]):visible").first();
        await input.fill("Peruvian dinner");
        await page.locator(".app-global-search-result").filter({hasText:"Discover more"}).first().click();
        assert.equal(await dialog.locator("textarea").inputValue(), "Peruvian dinner");
        await action("close").click();
        await page.goto(base + "/");
        await page.setViewportSize({width:390,height:844});
        await capture("home");
        await page.setViewportSize({width:1440,height:900});
        await page.locator("#appPageHeader [data-discover]").click();
        await dialog.locator("textarea").fill("Peruvian food");
        assert.equal(await dialog.locator("textarea").inputValue(), "Peruvian food");
        await action("submit").click();
        await cards.first().getByText("Preview recipe").click();
        await action("plan").click();
        await page.waitForURL("**/recipe/edit?**");
        await page.locator("#recipePreviewMealPanel").waitFor();
        await page.goBack();
        await dialog.getByText("Saved Recipe · Papas doradas").waitFor();
        await dialog.locator("[data-conflicts] summary").waitFor();
        await capture("restored");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await capture("failure");
        console.error(errors, await dialog.locator("[role=status]").textContent({timeout:500}).catch(() => ""));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
