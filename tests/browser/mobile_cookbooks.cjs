const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {selectionOnly, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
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

    const root = page.locator("#mobileCookbooks");
    const region = page.locator("[data-app-content]");
    const library = root.locator(".cb-library");
    const cards = library.locator(".cb-open");
    const search = library.getByRole("searchbox");
    const detail = root.locator(".cb-detail");
    const banner = detail.locator(".cb-banner");
    const headerBounds = () => detail.locator(".cb-back, .cb-heading button, .cb-detail-bar, .cb-banner, .cb-tabs button")
        .evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().toJSON()));
    const sheet = root.locator("#cbSheet");
    const choose = name => sheet.getByRole("button", {name, exact: true}).tap();
    const info = banner.getByRole("button", {name:"Restaurant info"});
    const unlinked = sheet.getByRole("list", {name:"Recipes to review"});
    const selectedRecipes = sheet.getByRole("list", {name:"Selected recipes"});
    const selectAll = sheet.getByRole("button", {name:"Select all", exact:true});
    const clearSelection = sheet.getByRole("button", {name:"Clear selection", exact:true});
    const requests = [];
    page.on("request", req => {
        const url = new URL(req.url());
        if (url.pathname === "/sections/cookbooks") requests.push(url.searchParams.get("view"));
    });
    try {
        if (selectionOnly) await checkFilteredSelection();
        else await checkCookbookFlows();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }

    async function checkCookbookFlows() {
        await page.goto(base + "/#cookbooksCard");
        await cards.first().waitFor();
        assert.deepEqual(requests, ["library"]);
        for (const width of [320, 768, 1024, 1440, 390]) {
            await page.setViewportSize({width, height: 844});
            assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth));
            const [a, b] = await cards.evaluateAll(els => els.slice(0, 2).map(el => el.getBoundingClientRect()));
            assert.equal(a.top, b.top);
            assert.ok(b.left > a.left);
        }
        await library.locator(".cb-insights summary").tap();
        assert.match(await library.locator(".cb-insights dl").innerText(), /Total recipes/);
        const display = sheet.locator(".cb-display select");
        await library.locator("[data-cb=sort]").tap();
        assert.equal(await display.inputValue(), "all");
        assert.deepEqual(await display.locator("option").evaluateAll(opts => opts.map(o => o.value)),
            ["all", "50", "100", "250", "500"]);
        await display.selectOption("50");
        await library.locator("[data-cb=manage]").tap();
        await library.locator(".cb-manager-tools").waitFor();
        await library.locator("[data-cb=sort]").tap();
        assert.equal(await display.inputValue(), "all");
        await display.selectOption("100");
        await root.locator(".cb-return").tap();
        await library.locator("[data-cb=sort]").tap();
        assert.equal(await display.inputValue(), "50");
        await display.selectOption("all");
        assert.deepEqual(requests, ["library"]);
        await search.fill("missing");
        await library.getByText("Clear search").tap();
        await search.fill("huancaina");
        assert.equal(await cards.count(), 1);
        await cards.first().tap();
        await detail.locator(".mr-card").first().waitFor();
        await banner.getByRole("heading", {name:"Supper Club"}).waitFor();
        assert.equal(await detail.locator(".cb-menu .cb-dish").count(), 0);
        assert.equal(await detail.locator(".mr-card").count(), 2);
        const cardBadge = detail.locator(".mr-card").getByText("AI inferred");
        assert.ok(await cardBadge.isHidden());
        await detail.locator("[data-mr-tab=favorites]").tap();
        assert.equal(await detail.locator(".mr-card").count(), 1);
        assert.match(await banner.innerText(), /2 recipes · 2 categories/);
        const mobileHeader = await headerBounds();
        await detail.getByText("Restaurant Menu").tap();
        const menu = detail.locator(".cb-menu");
        await menu.getByText("$12.50").waitFor();
        assert.deepEqual(await headerBounds(), mobileHeader);
        await banner.getByRole("heading", {name:"Supper Club"}).waitFor();
        assert.match(await banner.innerText(), /2 recipes · 2 categories/);
        for (const width of [320, 768, 1440, 390]) {
            await page.setViewportSize({width, height:844});
            assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth));
        }
        await banner.getByRole("button", {name:"Favorite restaurant"}).tap();
        await banner.locator(".cb-favorite[aria-pressed=true]").waitFor();
        const changeCover = banner.getByRole("button", {name:"Change cover"});
        await changeCover.tap();
        await choose("Generate AI cover");
        await sheet.locator(".cb-cover-preview").waitFor();
        assert.equal(await banner.locator("img:visible").count(), 0);
        await choose("Use cover");
        await banner.locator(".cb-banner-art img").waitFor();
        await changeCover.tap();
        await choose("Restore default cover");
        await choose("Confirm restore default");
        await banner.locator(".cb-banner-art img").waitFor({state:"detached"});
        const menuBadge = menu.getByText("AI inferred");
        assert.ok(await menuBadge.isHidden());
        assert.equal(await menu.getByText("Order online", {exact: false}).getAttribute("href"), "https://example.com/order");
        const filter = menu.getByRole("searchbox", {name:"Search menu"});
        const starters = menu.locator("details").first();
        await starters.locator("summary").tap();
        await starters.locator("article").waitFor({state:"hidden"});
        await filter.fill("huancaina");
        assert.equal(await menu.locator("article:visible").count(), 1);
        assert.equal(await menu.locator("nav button:visible").innerText(), "Starters");
        await filter.fill("missing dish");
        await menu.getByText(/No matching dishes/).waitFor();
        await filter.clear();
        assert.ok(!await starters.evaluate(el => el.open));
        await menu.getByRole("button", {name:"Starters", exact:true}).tap();
        await starters.locator("article").waitFor();
        await filter.fill("mains");
        assert.equal(await menu.locator("article:visible .cb-dish-title").innerText(), "Roast chicken");
        const editor = page.locator("[data-restaurant-master]:visible");
        const field = key => editor.locator(`[data-restaurant-edit-field="${key}"]`);
        const autoAssign = sheet.getByRole("switch", {name:"Auto-assign restaurant"});
        const linkedCount = count => sheet.getByRole("button", {name:count + " of 2 recipes linked"}).waitFor();
        const review = sheet.getByRole("button", {name:/of 2 recipes linked/});
        const chicken = unlinked.getByRole("checkbox", {name:/Roast chicken/});
        await info.tap();
        assert.equal(await autoAssign.count(), 0);
        assert.equal(await sheet.locator(".cb-recipe-links").count(), 0);
        await choose("Link restaurant");
        await choose("Add new restaurant");
        await field("restaurant_name").fill("Harbor Cafe");
        await field("restaurant_city").fill("Indianapolis");
        await editor.getByRole("button", {name:"Create and link"}).tap();
        await banner.getByText("Harbor Cafe", {exact:true}).waitFor();
        await info.tap();
        assert.equal(await autoAssign.getAttribute("aria-checked"), "true");
        // The menu filter matches one dish, but Restaurant info covers the whole cookbook.
        await linkedCount(0);
        assert.equal(await review.getAttribute("aria-expanded"), "false");
        await review.tap();
        assert.equal(await review.getAttribute("aria-expanded"), "true");
        assert.equal(await unlinked.getByRole("listitem").count(), 2);
        assert.match(await unlinked.innerText(), /Papas a la Huancaína/);
        assert.match(await unlinked.innerText(), /Roast chicken/);
        assert.equal(await unlinked.getByText(/No restaurant linked/).count(), 2);
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-unlinked-mobile.png", animations: "disabled"
        });
        assert.ok(await clearSelection.isDisabled());
        await selectAll.tap();
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 2);
        assert.ok(await selectAll.isDisabled());
        await clearSelection.tap();
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 0);
        await review.tap();
        assert.ok(await unlinked.isHidden());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-restaurant-info.png", animations: "disabled"
        });
        await autoAssign.tap();
        await sheet.getByText("New recipes keep their own source.").waitFor();
        assert.equal(await autoAssign.getAttribute("aria-checked"), "false");
        await choose("Edit restaurant");
        assert.equal(await field("restaurant_city").inputValue(), "Indianapolis");
        await field("restaurant_name").fill("Unsaved name");
        page.once("dialog", dialog => dialog.accept());
        await editor.getByRole("button", {name:"Close Edit Restaurant Source"}).tap();
        await choose("Edit restaurant");
        assert.equal(await field("restaurant_name").inputValue(), "Harbor Cafe");
        await field("restaurant_name").fill("Harbor Bistro");
        await editor.getByRole("button", {name:"Save Changes"}).tap();
        await banner.getByText("Harbor Bistro", {exact:true}).waitFor();
        await info.tap();
        assert.equal(await autoAssign.getAttribute("aria-checked"), "false");
        await review.tap();
        await chicken.check();
        assert.ok(await sheet.getByRole("button", {name:"Apply to all recipes"}).isHidden());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-selected-mobile.png", animations: "disabled"
        });
        await choose("Apply to selected (1)");
        assert.match(await selectedRecipes.innerText(), /Roast chicken/);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Papas/);
        await choose("Cancel");
        assert.ok(await chicken.isChecked());
        await choose("Apply to selected (1)");
        await choose("Apply to 1 recipe");
        await sheet.getByText("Linked 1 recipe to Harbor Bistro.").waitFor();
        await linkedCount(1);
        assert.equal(await unlinked.getByRole("checkbox").count(), 1);
        assert.match(await unlinked.innerText(), /Papas a la Huancaína/);
        assert.equal(await autoAssign.getAttribute("aria-checked"), "false");
        await choose("Apply to all recipes");
        await sheet.getByText("New restaurant links").waitFor();
        await choose("Cancel");
        await choose("Apply to all recipes");
        await choose("Apply to 2 recipes");
        await sheet.getByText("Harbor Bistro is linked to 2 recipes.").waitFor();
        await choose("Done");
        await info.tap();
        await linkedCount(2);
        await review.tap();
        await sheet.getByText("All recipes are linked to Harbor Bistro.").waitFor();
        assert.ok(await unlinked.isHidden());
        await choose("Apply to all recipes");
        await sheet.getByText(/already use this restaurant/).waitFor();
        await choose("Done");
        assert.equal(await filter.inputValue(), "mains");
        assert.ok(await banner.locator(".cb-favorite[aria-pressed=true]").isVisible());
        await detail.locator("[data-cb=recipes]").tap();
        await banner.getByRole("heading", {name:"Harbor Bistro"}).waitFor();
        assert.ok(await banner.locator(".cb-favorite[aria-pressed=true]").isVisible());
        assert.equal(await detail.locator(".mr-card:visible").count(), 1);
        assert.ok(await filter.isHidden());
        await detail.getByText("Restaurant Menu").tap();
        assert.equal(await filter.inputValue(), "mains");
        await filter.clear();
        await page.goBack();
        await library.waitFor();
        assert.equal(await search.inputValue(), "huancaina");
        await search.fill("");
        await library.locator("[data-cb=sort]").tap();
        await choose("Name A–Z");
        assert.equal(await cards.first().locator("h3").textContent(), "Breads");
        await library.locator("[data-cb=view]").tap();
        await page.reload();
        await root.locator(".cb-list .cb-open").first().waitFor();
        await cards.last().scrollIntoViewIfNeeded();
        const scroll = await region.evaluate(el => el.scrollTop);
        assert.ok(scroll > 0);
        await cards.last().tap();
        await detail.waitFor();
        await detail.locator(".cb-back").tap();
        await page.waitForFunction(y => document.querySelector("[data-app-content]").scrollTop === y, scroll);

        await library.locator("[data-cb=new]").tap();
        await sheet.locator("input").fill("Quick meals");
        await choose("Create cookbook");
        await library.getByRole("button", {name: "Actions for Quick meals"}).tap();
        await choose("Rename cookbook");
        await sheet.locator("input").fill("Quick dinners");
        await choose("Save name");
        await library.getByText("Quick dinners", {exact: true}).tap();
        await detail.getByText("This cookbook is empty.").waitFor();
        assert.ok(await banner.isHidden());
        assert.ok(await detail.locator(".cb-tabs").isHidden());
        await detail.locator("[data-cb=add]").tap();
        await sheet.locator(".cb-choices label").filter({hasText: "Challah"}).tap();
        await choose("Move 1 recipe");
        await detail.getByText("Challah").waitFor();
        await detail.locator("[data-cb=actions]").tap();
        await choose("Delete cookbook");
        await choose("Delete cookbook");
        await library.getByText("Unclassified", {exact: true}).tap();
        await detail.getByText("Challah").waitFor();
        assert.equal(requests.includes(null), false);
        await detail.locator("[data-cb=advanced]").tap();
        await page.locator("#cookbookFilterSelect").waitFor();
        assert.equal(await page.locator("#cookbookFilterSelect").inputValue(), "unclassified");

        await page.setViewportSize({width: 1366, height: 900});
        await page.goto(base + "/cookbooks#cookbooksCard/supper/manage");
        const book = page.locator('[data-cookbook-card][data-cookbook-id="supper"]');
        const badge = book.locator(".menu-recipe-status-generated");
        const hideBadges = page.getByLabel("Hide AI-inferred recipe badges in Supper Club");
        await book.locator(".cookbook-card-menu-btn").click();
        assert.equal(await hideBadges.count(), 0);
        assert.equal(await badge.count(), 1);
        assert.ok(await badge.isHidden());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-badges.png", animations: "disabled"
        });
        await page.evaluate(() => setRecipeBadgesHidden(false));
        assert.ok(await badge.isVisible());
        await page.reload();
        await badge.waitFor();
        await root.locator(".cb-return").tap();
        await cardBadge.waitFor();
        await banner.getByRole("heading", {name:"Harbor Bistro"}).waitFor();
        // Switching to a shorter menu should not move a partially scrolled header.
        await region.evaluate(el => { el.scrollTop = 68; });
        const desktopHeader = await headerBounds();
        await detail.getByText("Restaurant Menu").tap();
        await menuBadge.waitFor();
        assert.deepEqual(await headerBounds(), desktopHeader);
        await region.evaluate(el => { el.scrollTop = 0; });
        const menuHeader = await headerBounds();
        await detail.locator("[data-cb=recipes]").tap();
        assert.deepEqual(await headerBounds(), menuHeader);
        await detail.getByText("Restaurant Menu").tap();
        const dish = menu.locator("article").first();
        await dish.getByRole("button", {name:/Actions for/}).tap();
        await sheet.getByText("View or edit recipe").waitFor();
        await page.keyboard.press("Escape");
        // The photo area opens the recipe, while the order link and action buttons remain independent.
        const photo = await dish.locator(".cb-no-photo").boundingBox();
        await page.mouse.click(photo.x+photo.width/2, photo.y+photo.height/2);
        await page.waitForURL(url => url.pathname === "/recipe/edit" &&
            url.searchParams.get("url") === "https://example.com/dish0");
        await page.setViewportSize({width:1440,height:900});
        await page.emulateMedia({colorScheme:"dark"});
        await page.goto(base + "/cookbooks#cookbooksCard/supper/menu");
        await banner.getByText("Harbor Bistro", {exact:true}).waitFor();
        await info.tap();
        assert.equal(await autoAssign.getAttribute("aria-checked"), "false");
        await linkedCount(2);
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-auto-assign-off.png", animations: "disabled"
        });
        await autoAssign.press("Space");
        await sheet.getByText("New recipes in this cookbook use this restaurant.").waitFor();
        assert.equal(await autoAssign.getAttribute("aria-checked"), "true");
        await choose("Change restaurant");
        await choose("Add new restaurant");
        await field("restaurant_name").fill("Second Cafe");
        await editor.getByRole("button", {name:"Create and link"}).tap();
        await banner.getByText("Second Cafe", {exact:true}).waitFor();
        await info.tap();
        await linkedCount(0);
        await review.press("Enter");
        assert.equal(await unlinked.getByText(/Linked to Harbor Bistro/).count(), 2);
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-unlinked-desktop.png", animations: "disabled"
        });
        const potatoes = unlinked.getByRole("checkbox", {name:/Papas/});
        await potatoes.press("Space");
        await chicken.press("Space");
        await choose("Apply to selected (2)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 2);
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-selected-desktop.png", animations: "disabled"
        });
        await choose("Cancel");
        await potatoes.uncheck();
        await chicken.uncheck();
        await choose("Apply to all recipes");
        await sheet.getByText("Recipes switching restaurants").waitFor();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-apply-restaurant.png", animations: "disabled"
        });
        await choose("Cancel");
        await choose("Change restaurant");
        await sheet.getByRole("searchbox").waitFor();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-restaurant-picker.png", animations: "disabled"
        });
        await sheet.getByRole("searchbox").fill("indiana");
        await sheet.getByRole("radio", {name:/Harbor Bistro/}).check();
        await choose("Link to cookbook");
        await banner.getByText("Harbor Bistro", {exact:true}).waitFor();
        await info.tap();
        await linkedCount(2);
        await choose("Change restaurant");
        await sheet.getByRole("radio", {name:/Use menu source/}).check();
        await choose("Use menu source");
        await sheet.waitFor({state:"hidden"});
        // The cookbook now matches automatically through the two explicitly linked dishes.
        await banner.getByText("Harbor Bistro", {exact:true}).waitFor();
    }

    async function checkFilteredSelection() {
        await page.setViewportSize({width:1440,height:900});
        await page.emulateMedia({colorScheme:"dark"});
        await page.goto(base + "/cookbooks#cookbooksCard/set9/menu");
        await banner.getByText("Garden Cafe", {exact:true}).waitFor();
        await info.tap();
        await choose("0 of 7 recipes linked");
        const reviewSearch = sheet.getByRole("searchbox", {name:"Find a recipe to review"});
        const status = sheet.getByRole("combobox", {name:"Restaurant link status"});
        const category = sheet.getByRole("combobox", {name:"Menu category"});
        const visibleNames = () => unlinked.getByRole("checkbox").evaluateAll(checks =>
            checks.map(check => check.labels[0].querySelector("span").firstChild.textContent));
        assert.deepEqual(await category.locator("option").allTextContents(),
            ["All categories (7)", "Appetizers (3)", "Entrées (3)", "Misc (1)"]);
        await category.selectOption("Entrées");
        assert.deepEqual(await visibleNames(), ["Tacos", "Stew", "Wrap"]);
        assert.deepEqual(await status.locator("option").allTextContents(),
            ["All statuses (3)", "No restaurant (1)", "Different restaurant (1)", "Needs syncing (1)"]);
        await selectAll.tap();
        await category.selectOption("Misc");
        assert.deepEqual(await visibleNames(), ["Pie"]);
        await choose("Apply to selected (3)");
        assert.match(await selectedRecipes.innerText(), /Tacos/);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Pie/);
        await choose("Cancel");
        assert.equal(await category.inputValue(), "Misc");
        await clearSelection.tap();
        await category.selectOption("");
        assert.deepEqual(await status.locator("option").allTextContents(),
            ["All statuses (7)", "No restaurant (4)", "Different restaurant (2)", "Needs syncing (1)"]);
        await status.selectOption("sync");
        assert.deepEqual(await visibleNames(), ["Stew"]);
        await status.selectOption("replace");
        assert.deepEqual(await visibleNames(), ["Onion soup", "Tacos"]);
        await status.selectOption("assign");
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Salad", "Wrap", "Pie"]);
        await unlinked.getByRole("checkbox", {name:/Salad/}).check();
        await reviewSearch.fill("SOUP");
        await category.selectOption("Entrées");
        await sheet.getByText("No matching recipes.").waitFor();
        assert.ok(await selectAll.isDisabled());
        await category.selectOption("Appetizers");
        assert.deepEqual(await visibleNames(), ["Tomato soup"]);
        assert.deepEqual(await category.locator("option").allTextContents(),
            ["All categories (1)", "Appetizers (1)", "Entrées (0)", "Misc (0)"]);
        assert.deepEqual(await status.locator("option").allTextContents(),
            ["All statuses (2)", "No restaurant (1)", "Different restaurant (1)", "Needs syncing (0)"]);
        await selectAll.press("Enter");
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 1);
        await status.selectOption("replace");
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 0);
        await selectAll.tap();
        assert.ok(await selectAll.isDisabled());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-filtered-selection.png", animations: "disabled"
        });
        await choose("Apply to selected (3)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 3);
        assert.match(await selectedRecipes.innerText(), /Salad/);
        await choose("Cancel");
        assert.equal(await status.inputValue(), "replace");
        assert.equal(await category.inputValue(), "Appetizers");
        assert.equal(await reviewSearch.inputValue(), "SOUP");
        await status.selectOption("sync");
        await sheet.getByText("No matching recipes.").waitFor();
        assert.ok(await selectAll.isDisabled());
        await reviewSearch.fill("missing");
        assert.ok(await selectAll.isDisabled());
        await clearSelection.tap();
        assert.ok(await clearSelection.isDisabled());
        assert.equal(await reviewSearch.inputValue(), "missing");
        await reviewSearch.clear();
        await status.selectOption("");
        await category.selectOption("");
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 0);
        await category.selectOption("Appetizers");
        await selectAll.tap();
        await choose("Apply to selected (3)");
        await choose("Apply to 3 recipes");
        await sheet.getByRole("button", {name:"3 of 7 recipes linked"}).waitFor();
        assert.deepEqual(await visibleNames(), ["Tacos", "Stew", "Wrap", "Pie"]);
        assert.deepEqual(await category.locator("option").allTextContents(),
            ["All categories (4)", "Entrées (3)", "Misc (1)"]);
        assert.deepEqual(await status.locator("option").allTextContents(),
            ["All statuses (4)", "No restaurant (2)", "Different restaurant (1)", "Needs syncing (1)"]);
        await page.setViewportSize({width:320,height:740});
        await category.selectOption("Entrées");
        await status.selectOption("replace");
        assert.deepEqual(await visibleNames(), ["Tacos"]);
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-link-status-mobile.png", animations: "disabled"
        });
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
