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
    page.on("requestfailed", req => {
        if (!req.failure()?.errorText.includes("ERR_ABORTED")) console.error(new URL(req.url()).pathname, req.failure());
    });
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
    const sheet = page.locator("#currentRecipeUrlLogCard");
    const capture = async name => {
        if (process.env.RULES_QA) await page.screenshot({path:process.env.RULES_QA + "/" + name + ".png"});
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/discover-" + name + ".png", animations:"disabled"
        });
    };
    const submitted = [];
    page.on("request", req => {
        if (req.method() === "POST" && req.url().includes("recipe-discovery") &&
            !["local", "shopping_saved"].includes(req.postDataJSON().action)) submitted.push(req.url());
    });
    try {
        await page.goto(base + "/#recipesPage");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await sheet.locator(".rl-card").first().waitFor();
        await sheet.locator("[name=query]").fill("peruvain food");
        await sheet.locator(".rl-results").getByText("Showing 1 matching recipe",{exact:true}).waitFor();
        await sheet.locator("[name=query]").fill("Peruvian food");
        await capture("library");
        assert.equal(await sheet.locator(".rl-card:visible").count(), 1);
        await sheet.locator("[data-action=discover]").tap();
        await dialog.locator("[data-scope]").getByText(/My Profile/).waitFor();
        assert.equal(await dialog.locator("textarea[name=query]").inputValue(), "Peruvian food");
        for (const width of [320, 375, 390, 430, 768]) {
            await page.setViewportSize({width, height: 844});
            assert.ok(await dialog.locator(".rd-scroll").evaluate(el => el.scrollWidth <= el.clientWidth));
            const bounds = await action("submit").boundingBox();
            assert.ok(bounds && bounds.y + bounds.height <= 844);
            if (width === 390) await capture("phone");
        }
        await page.setViewportSize({width:390, height:844});
        await action("local").tap();
        assert.equal(await dialog.locator("textarea[name=query]").inputValue(), "Peruvian food");
        await action("submit").tap();
        await cards.first().waitFor();
        assert.equal(await cards.count(), 1);
        await cards.first().getByText("Ingredient breakdown", {exact:true}).tap();
        await cards.first().getByText(/parsley/).waitFor();
        await capture("local");
        assert.equal(await action("extend").isVisible(), false);
        await action("edit").tap();
        await action("both").tap();
        await dialog.locator('[data-idea="pantry"]').tap();
        await action("submit").tap();
        await action("extend").waitFor();
        await capture("both");
        const addMissing = cards.first().getByRole("button", {name:/Add to cart/});
        const buttonBox = await addMissing.boundingBox();
        assert.ok(buttonBox.width >= 125 && buttonBox.height >= 44);
        await action("edit").tap();
        await dialog.locator("[name=only]").check();
        await action("submit").tap();
        await dialog.getByText("No saved recipes match", {exact:true}).waitFor();
        await action("edit").tap();
        await action("reset").tap();
        await dialog.locator("textarea[name=query]").fill("What can I make with what I have under 30 minutes?");
        await action("submit").tap();
        await cards.first().waitFor();
        assert.equal(await cards.count(), 1);
        await action("edit").tap();
        await action("focus").tap();
        await action("reset").tap();
        await dialog.getByRole("button", {name:"Peruvian food", exact:true}).tap();
        assert.equal(submitted.length, 0);
        await action("submit").tap();
        await cards.first().waitFor();
        assert.equal(await cards.count(), 2);
        assert.equal(await cards.nth(1).isVisible(), false);
        await dialog.locator("[data-conflicts] > summary").tap();
        assert.equal(await cards.nth(1).isVisible(), true);
        await capture("ideas");
        await action("more").tap();
        await dialog.getByText("Green rice", {exact:true}).waitFor();
        await cards.first().getByText("Preview recipe").tap();
        await dialog.getByText("Slice the potatoes.", {exact:true}).waitFor();
        await capture("preview");
        // Existing pages and the preview must be checked again without regenerating ideas.
        const submissions = submitted.length;
        const projected = page.waitForResponse(r => r.request().method() === "GET" &&
            r.url().includes("/api/recipe-discovery/") && r.ok());
        await page.evaluate(() => window.dispatchEvent(new Event("pantry-food-rules")));
        await projected;
        await dialog.locator('[data-review] .rd-tags span:last-child').filter({hasText:/No conflicts found/}).waitFor();
        assert.equal(submitted.length, submissions);
        await action("back").tap();
        await cards.first().waitFor();
        await dialog.locator("[name=refinement]").fill("make it vegetarian");
        await dialog.getByText("Refine", {exact:true}).tap();
        await dialog.getByText(/Explore Peruvian food · make it vegetarian/).waitFor();
        await action("close").tap();
        await page.setViewportSize({width:1440,height:900});
        await page.locator('[aria-controls="recipeBrowseFilters"]').click();
        await page.locator("[data-recipe-browse-search]").fill("Recipe 12");
        await sheet.getByText("Showing 1 matching recipe", {exact:true}).waitFor();
        await page.locator("#currentRecipeUrlLogCard [data-action=discover]").click();
        await dialog.locator("textarea[name=query]").waitFor();
        assert.equal(await dialog.locator("textarea[name=query]").inputValue(), "Recipe 12");
        await capture("desktop");
        await action("close").click();
        const input = page.locator("[data-global-search-form] input:not([type=hidden]):visible").first();
        await input.fill("Peruvian dinner");
        await page.locator(".app-global-search-result").filter({hasText:"Discover more"}).first().click();
        assert.equal(await dialog.locator("textarea[name=query]").inputValue(), "Peruvian dinner");
        await action("close").click();
        await page.goto(base + "/#appPageHeader");
        await page.setViewportSize({width:390,height:844});
        await capture("home");
        await page.setViewportSize({width:1440,height:900});
        const home = page.getByRole("button", {name: /Discover recipes with AI/});
        const openHomeDiscovery = async () => {
            const before = submitted.length;
            await home.click();
            await dialog.getByRole("heading", {name:"Discover recipes"}).waitFor();
            await dialog.getByText("Shopping for My Profile").waitFor();
            assert.equal(await action("focus").getAttribute("aria-pressed"), "true");
            assert.ok(await dialog.locator("textarea[name=query]").evaluate(el => el === document.activeElement));
            assert.equal(submitted.length, before);
        };
        await openHomeDiscovery();
        assert.ok(await action("both").isVisible());
        await capture("home-discovery");
        await dialog.locator("textarea[name=query]").fill("Peruvian food");
        assert.equal(await dialog.locator("textarea[name=query]").inputValue(), "Peruvian food");
        await action("submit").click();
        await cards.first().locator('[data-intent="plan"]').waitFor();
        await capture("desktop-ideas");
        await cards.first().getByText("Preview recipe").click();
        await action("plan").click();
        const plan = page.locator("#libraryMealPlan");
        await plan.locator(".lp-apply:enabled").waitFor();
        await capture("saved-plan");
        await page.keyboard.press("Escape");
        await plan.waitFor({state:"hidden"});
        assert.ok(page.url().includes("#appPageHeader"));
        await cards.first().getByText("Saved Recipe",{exact:true}).waitFor();
        await cards.first().getByText("Add to cart").waitFor();
        await dialog.locator("[data-conflicts] > summary").waitFor();
        await capture("restored");
        await action("close").click();
        const beforePantry = submitted.length;
        await page.goto(base + "/#aiPantrySection");
        const pantry = page.locator("#aiPantrySection.pw");
        await pantry.locator(".pw-cook [data-pw=cook]").click();
        await dialog.getByText("From your pantry").waitFor();
        await action("moreSaved").click();
        assert.equal(await dialog.locator("[data-saved] .rd-card:visible").count(), 12);
        await cards.filter({hasText:"Papas a la Huancaína"}).getByText("Add to cart").click();
        const review = page.locator("#discoveryCart dialog");
        await review.locator(".rl-ingredient-picker select:enabled").waitFor();
        await review.locator(".rl-ingredient-picker select").selectOption("missing");
        await review.locator("[data-apply]:enabled").click();
        await cards.filter({hasText:"Papas a la Huancaína"}).getByText("In cart").waitFor();
        await action("close").click();
        await pantry.locator(".pw-choices [data-pw=feeling]").click();
        assert.equal(await dialog.locator("[name=pantry]").isChecked(), true);
        assert.equal(await action("focus").getAttribute("aria-pressed"), "true");
        await dialog.locator("textarea[name=query]").fill("Lemon soup");
        await dialog.locator("[data-prompt] summary").click();
        await action("build").click();
        await action("copy").waitFor();
        assert.match(await dialog.locator("[data-prompt] textarea").inputValue(), /Lemon soup/);
        await action("close").click();
        await pantry.locator(".pw-choices [data-pw=missing]").click();
        await dialog.getByText("Fewest missing ingredients", {exact:true}).waitFor();
        await capture("missing");
        await action("close").click();
        await pantry.locator(".pw-choices [data-pw=suggestions]").click();
        await dialog.getByText("Nothing needs using soon").waitFor();
        await action("general").click();
        await dialog.getByText("From your pantry").waitFor();
        assert.equal(submitted.length, beforePantry);
        await action("extend").click();
        await dialog.getByText("AI Generated", {exact:true}).first().waitFor({state:"attached"});
        assert.ok(submitted.length > beforePantry);
        assert.ok(await dialog.locator("[data-saved] .rd-card").count());
        await action("close").click();
        await page.goto(base + "/#aiPantryMissingIngredients");
        await dialog.getByText("Fewest missing ingredients", {exact:true}).waitFor();
        await cards.first().getByText("View recipe", {exact:true}).click();
        await page.waitForURL("**/recipe/edit?**");
        await page.goBack();
        await dialog.getByText("Fewest missing ingredients", {exact:true}).waitFor();
        await cards.first().waitFor();
        // Recreate the previous two-mode include served by a long-running
        // server. Bind a fresh dialog with no handlers from the current one.
        await action("close").click();
        await page.goto(base + "/#appPageHeader");
        await page.reload();
        await page.setViewportSize({width:1440,height:900});
        await dialog.evaluate(original => {
            const cached = original.cloneNode(true);
            cached.querySelectorAll('[data-rd="both"],[data-prompt],[data-notice],[data-empty],[data-extend],' +
                '[data-rd="moreSaved"],[data-ai-empty],[name=soon_only],[name=missing_only]').forEach(el => el.remove());
            cached.querySelector("[data-saved]").removeAttribute("class");
            cached.querySelector("[data-generated]").removeAttribute("data-generated");
            cached.querySelector('[data-idea="peruvian"]').dataset.idea = "Explore Peruvian food";
            original.replaceWith(cached);
            initRecipeDiscovery(cached);
        });
        await openHomeDiscovery();
        await dialog.getByRole("button", {name:"Peruvian food",exact:true}).click();
        assert.equal(await dialog.locator("[name=query]").inputValue(), "Explore Peruvian food");
        await action("submit").click();
        // The non-conflicting idea was already saved earlier in this flow.
        await dialog.locator("[data-conflicts] > summary").click();
        await cards.first().getByText("Preview recipe").click();
        await action("save").waitFor();
        await action("close").click();
        await openHomeDiscovery();
        assert.equal(await dialog.locator("[name=query]").inputValue(), "");
        await action("close").click();
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await capture("failure");
        console.error(await page.evaluate(() => [location.hash, history.state, performance.getEntriesByType("navigation")[0]?.type]));
        console.error(errors, await page.locator("dialog[open]").allInnerTexts().then(t=>t.join(" ").slice(-600)));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
