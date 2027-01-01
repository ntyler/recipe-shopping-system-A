const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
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
    const createCard = library.getByRole("button", {name:"Create Cookbook", exact:true});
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
    const selectAll = sheet.getByRole("button", {name:"Select all recipes", exact:true});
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
        for (const width of [320, 600, 768, 1024, 1440, 390]) {
            await page.setViewportSize({width, height: 844});
            assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth));
            assert.ok(await createCard.evaluate(el => el.scrollWidth <= el.clientWidth + 1 &&
                el.getBoundingClientRect().right <= innerWidth), "Create Cookbook fits at " + width);
            if (width <= 600) {
                assert.ok(await search.evaluate(el =>
                    el.getBoundingClientRect().width >= el.closest(".cb-tools").getBoundingClientRect().width - 1
                ), "Search uses the full toolbar width at " + width);
            }
            assert.ok(await library.locator(".cb-tools button").evaluateAll(buttons =>
                buttons.every(el => el.offsetHeight >= 44 && el.offsetWidth >= 44)
            ), "Cookbook toolbar touch targets at " + width);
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
        assert.equal(await library.locator(".cb-create-card").count(), 0);
        await page.setViewportSize({width:320, height:844});
        assert.ok(await library.locator(".cb-heading").evaluate(heading => {
            const count = heading.querySelector(".cb-count");
            const create = heading.querySelector("[data-cb=new]");
            return count.scrollHeight <= parseFloat(getComputedStyle(count).lineHeight) + 5 &&
                create.scrollWidth <= create.clientWidth + 1;
        }), "The management count and New Cookbook button fit on a narrow phone");
        await page.setViewportSize({width:390, height:844});
        await library.locator("[data-cb=sort]").tap();
        assert.equal(await display.inputValue(), "all");
        await display.selectOption("100");
        await root.locator(".cb-return").tap();
        await createCard.waitFor();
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
        await detail.getByRole("button", {name:"Restaurant Menu", exact:true}).tap();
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
        await choose("Restore automatic cover");
        await choose("Confirm restore automatic cover");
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
        await detail.getByRole("button", {name:"Restaurant Menu", exact:true}).tap();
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
        await cards.last().getByRole("link").tap();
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
        await detail.getByRole("button", {name:"Restaurant Menu", exact:true}).tap();
        await menuBadge.waitFor();
        assert.deepEqual(await headerBounds(), desktopHeader);
        await region.evaluate(el => { el.scrollTop = 0; });
        const menuHeader = await headerBounds();
        await detail.locator("[data-cb=recipes]").tap();
        assert.deepEqual(await headerBounds(), menuHeader);
        await detail.getByRole("button", {name:"Restaurant Menu", exact:true}).tap();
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
        assert.equal(page.url(), base + "/cookbooks#cookbooksCard/set9/menu");
        assert.match(await page.title(), /Cookbooks/i);
        await info.tap();
        await choose("0 of 7 recipes linked");
        const reviewSearch = sheet.getByRole("searchbox", {name:"Find a recipe to review"});
        const clearFilters = sheet.getByRole("button", {name:"Clear all filters", exact:true});
        const showSelected = sheet.getByRole("switch", {name:"Show selected only"});
        const summary = sheet.locator(".cb-link-summary [aria-live]");
        const hiddenCount = summary.getByRole("button", {name:/^\d+ hidden$/});
        const backToFilters = sheet.getByRole("button", {name:"Back to filters"});
        const selectVisible = sheet.getByRole("button", {name:"Select all visible recipes", exact:true});
        const selectHidden = sheet.getByRole("button", {name:"Select all hidden recipes", exact:true});
        const invertVisible = sheet.getByRole("button", {name:"Invert visible selections", exact:true});
        const invertHidden = sheet.getByRole("button", {name:"Invert hidden selections", exact:true});
        const clearVisible = sheet.getByRole("button", {name:"Clear visible selections", exact:true});
        const clearHidden = sheet.getByRole("button", {name:"Clear hidden selections", exact:true});
        const statuses = sheet.getByRole("group", {name:"Restaurant link statuses"});
        const status = name => statuses.getByRole("button", {name});
        const activeStatuses = () => statuses.getByRole("button", {pressed:true}).allTextContents();
        const categories = sheet.getByRole("group", {name:"Menu categories"});
        const category = name => categories.getByRole("button", {name});
        const activeCategories = () => categories.getByRole("button", {pressed:true}).allTextContents();
        const visibleNames = options => unlinked.getByRole("checkbox", options).evaluateAll(checks =>
            checks.map(check => check.labels[0].querySelector("span").firstChild.textContent));
        assert.ok(await clearFilters.isDisabled());
        assert.ok(await showSelected.isDisabled());
        assert.equal(await showSelected.getAttribute("aria-checked"), "false");
        assert.deepEqual(await categories.getByRole("button").allTextContents(),
            ["All categories (7)", "Appetizers (3)", "Entrées (3)", "Misc (1)"]);
        assert.deepEqual(await activeCategories(), ["All categories (7)"]);
        assert.deepEqual(await activeStatuses(), ["All statuses (7)"]);
        assert.ok(await selectHidden.isDisabled());
        assert.ok(await invertHidden.isDisabled());
        await invertVisible.tap();
        assert.equal((await visibleNames({checked:true})).length, 7);
        await invertVisible.tap();
        assert.equal((await visibleNames({checked:true})).length, 0);
        await status("No restaurant").tap();
        assert.ok(await clearFilters.isEnabled());
        await status("Needs syncing").press("Space");
        assert.deepEqual(await activeStatuses(), ["No restaurant (4)", "Needs syncing (1)"]);
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Salad", "Stew", "Wrap", "Pie"]);
        assert.deepEqual(await categories.getByRole("button").allTextContents(),
            ["All categories (5)", "Appetizers (2)", "Entrées (2)", "Misc (1)"]);
        // Both bulk actions work even when no excluded recipes are checked yet.
        await selectHidden.tap();
        assert.deepEqual(await visibleNames({checked:true}), []);
        assert.equal(await summary.textContent(), "5 of 7 shown · 2 selected · 2 hidden");
        assert.ok(await selectHidden.isDisabled());
        await clearHidden.tap();
        assert.ok(await selectHidden.isEnabled());
        await invertHidden.tap();
        assert.deepEqual(await visibleNames({checked:true}), []);
        assert.equal(await summary.textContent(), "5 of 7 shown · 2 selected · 2 hidden");
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Onion soup", "Tacos"]);
        await invertHidden.tap();
        assert.ok(await backToFilters.isHidden());
        assert.equal(await summary.textContent(), "5 of 7 shown");
        assert.deepEqual(await activeStatuses(), ["No restaurant (4)", "Needs syncing (1)"]);
        assert.ok(await invertHidden.isEnabled());
        await selectVisible.tap();
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 5);
        await sheet.getByRole("button", {name:"Apply to selected (5)"}).scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-statuses-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (5)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 5);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Onion soup|Tacos/);
        await choose("Cancel");
        assert.deepEqual(await activeStatuses(), ["No restaurant (4)", "Needs syncing (1)"]);
        await status("No restaurant").press("Enter");
        assert.deepEqual(await visibleNames(), ["Stew"]);
        assert.equal(await summary.textContent(), "1 of 7 shown · 5 selected · 4 hidden");
        await status("Needs syncing").tap();
        assert.deepEqual(await activeStatuses(), ["All statuses (7)"]);
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 5);
        assert.equal(await summary.textContent(), "7 recipes to review · 5 selected");
        assert.equal(await hiddenCount.count(), 0);
        assert.ok(await clearVisible.isHidden());
        assert.ok(await clearHidden.isHidden());
        // Excluding Entrées hides two checked dishes and one unchecked dish.
        await category("Appetizers").tap();
        await category("Misc").tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        assert.equal(await summary.textContent(), "4 of 7 shown · 5 selected · 2 hidden");
        await summary.evaluate(el => el.scrollIntoView({block:"start"}));
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-hidden-desktop.png", animations: "disabled"
        });
        // One unchecked recipe is visible (Onion soup) and one is hidden (Tacos).
        await selectAll.press("Space");
        assert.ok(await showSelected.evaluate(el => el === document.activeElement));
        assert.equal(await summary.textContent(), "4 of 7 shown · 7 selected · 3 hidden");
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Onion soup", "Salad", "Pie"]);
        assert.ok(await selectAll.isDisabled() && await selectVisible.isDisabled() && await selectHidden.isDisabled());
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-all-recipes-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (7)");
        const allNames = await selectedRecipes.getByRole("listitem").evaluateAll(items =>
            items.map(item => item.querySelector("span").firstChild.textContent));
        assert.deepEqual(allNames, ["Tomato soup", "Onion soup", "Salad", "Tacos", "Stew", "Wrap", "Pie"]);
        await choose("Cancel");
        await unlinked.getByRole("checkbox", {name:/Onion soup/}).uncheck();
        assert.ok(await selectAll.isEnabled());
        await hiddenCount.tap();
        await unlinked.getByRole("checkbox", {name:/Tacos/}).uncheck();
        await backToFilters.tap();
        await selectHidden.press("Space");
        assert.ok(await selectHidden.isDisabled());
        assert.ok(await hiddenCount.evaluate(el => el === document.activeElement));
        assert.equal(await summary.textContent(), "4 of 7 shown · 6 selected · 3 hidden");
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-selected-hidden-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (6)");
        const afterSelectHidden = await selectedRecipes.getByRole("listitem").evaluateAll(items =>
            items.map(item => item.querySelector("span").firstChild.textContent));
        assert.deepEqual(afterSelectHidden, ["Tomato soup", "Salad", "Tacos", "Stew", "Wrap", "Pie"]);
        await choose("Cancel");
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Tacos", "Stew", "Wrap"]);
        assert.ok(await selectHidden.isDisabled());
        await unlinked.getByRole("checkbox", {name:/Tacos/}).uncheck();
        assert.ok(await selectHidden.isEnabled());
        await backToFilters.tap();
        await invertHidden.press("Space");
        assert.ok(await invertHidden.evaluate(el => el === document.activeElement));
        assert.equal(await summary.textContent(), "4 of 7 shown · 4 selected · 1 hidden");
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-inverted-hidden-desktop.png", animations: "disabled"
        });
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Tacos"]);
        await choose("Apply to selected (4)");
        const afterInversion = await selectedRecipes.getByRole("listitem").evaluateAll(items =>
            items.map(item => item.querySelector("span").firstChild.textContent));
        assert.deepEqual(afterInversion, ["Tomato soup", "Salad", "Tacos", "Pie"]);
        await choose("Cancel");
        await invertHidden.press("Enter");
        assert.deepEqual(await visibleNames(), ["Stew", "Wrap"]);
        await backToFilters.tap();
        assert.equal(await summary.textContent(), "4 of 7 shown · 5 selected · 2 hidden");
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        await invertVisible.press("Space");
        assert.deepEqual(await visibleNames({checked:true}), ["Onion soup"]);
        assert.equal(await summary.textContent(), "4 of 7 shown · 3 selected · 2 hidden");
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        assert.ok(await invertVisible.evaluate(el => el === document.activeElement));
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-inverted-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (3)");
        const reviewed = await selectedRecipes.getByRole("listitem").evaluateAll(items =>
            items.map(item => item.querySelector("span").firstChild.textContent));
        assert.deepEqual(reviewed, ["Onion soup", "Stew", "Wrap"]);
        await choose("Cancel");
        await invertVisible.press("Enter");
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        assert.equal(await summary.textContent(), "4 of 7 shown · 5 selected · 2 hidden");
        await clearVisible.press("Enter");
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        assert.deepEqual(await visibleNames({checked:true}), []);
        assert.equal(await summary.textContent(), "4 of 7 shown · 2 selected · 2 hidden");
        assert.ok(await clearVisible.isDisabled() && await clearHidden.isEnabled());
        assert.ok(await selectVisible.evaluate(el => el === document.activeElement));
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-cleared-visible-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (2)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 2);
        assert.match(await selectedRecipes.innerText(), /Stew/);
        assert.match(await selectedRecipes.innerText(), /Wrap/);
        await choose("Cancel");
        await selectVisible.tap();
        await unlinked.getByRole("checkbox", {name:/Onion soup/}).uncheck();
        assert.equal(await summary.textContent(), "4 of 7 shown · 5 selected · 2 hidden");
        await hiddenCount.press("Enter");
        assert.deepEqual(await visibleNames(), ["Stew", "Wrap"]);
        assert.ok(await clearVisible.isHidden());
        assert.equal(await summary.textContent(), "2 hidden · 5 selected in total");
        assert.ok(await invertVisible.isHidden());
        assert.ok(await backToFilters.evaluate(el => el === document.activeElement));
        assert.ok(await reviewSearch.isHidden() && await categories.isHidden() && await statuses.isHidden());
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-review-hidden-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (5)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 5);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Onion soup|Tacos/);
        await choose("Cancel");
        assert.deepEqual(await visibleNames(), ["Stew", "Wrap"]);
        await clearHidden.press("Enter");
        assert.ok(await clearHidden.isHidden() && await backToFilters.isHidden());
        assert.equal(await summary.textContent(), "4 of 7 shown · 3 selected");
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        assert.ok(await showSelected.evaluate(el => el === document.activeElement));
        await sheet.getByRole("button", {name:"Apply to selected (3)"}).scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-cleared-hidden-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (3)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 3);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Stew|Wrap|Tacos|Onion soup/);
        await choose("Cancel");
        // Recreate the hidden subset to check individual removal and keyboard navigation.
        await category("Entrées").tap();
        await unlinked.getByRole("checkbox", {name:/Stew/}).check();
        await unlinked.getByRole("checkbox", {name:/Wrap/}).check();
        await category("Entrées").tap();
        await hiddenCount.tap();
        await backToFilters.press("Space");
        assert.ok(await hiddenCount.evaluate(el => el === document.activeElement));
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Misc (1)"]);
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        await hiddenCount.tap();
        await unlinked.getByRole("checkbox", {name:/Stew/}).press("Space");
        assert.equal(await summary.textContent(), "1 hidden · 4 selected in total");
        assert.deepEqual(await visibleNames(), ["Wrap"]);
        await unlinked.getByRole("checkbox", {name:/Wrap/}).uncheck();
        assert.equal(await summary.textContent(), "4 of 7 shown · 3 selected");
        assert.ok(await backToFilters.isHidden());
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Pie"]);
        await category("All categories").tap();
        await clearSelection.tap();
        await category("Entrées").tap();
        assert.deepEqual(await visibleNames(), ["Tacos", "Stew", "Wrap"]);
        assert.deepEqual(await statuses.getByRole("button").allTextContents(),
            ["All statuses (3)", "No restaurant (1)", "Different restaurant (1)", "Needs syncing (1)"]);
        await category("Appetizers").press("Space");
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Entrées (3)"]);
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Onion soup", "Salad", "Tacos", "Stew", "Wrap"]);
        assert.deepEqual(await statuses.getByRole("button").allTextContents(),
            ["All statuses (6)", "No restaurant (3)", "Different restaurant (2)", "Needs syncing (1)"]);
        await status("Different restaurant").tap();
        assert.deepEqual(await visibleNames(), ["Onion soup", "Tacos"]);
        await reviewSearch.fill("taco");
        assert.deepEqual(await visibleNames(), ["Tacos"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (0)", "Entrées (1)"]);
        await reviewSearch.clear();
        await status("All statuses").tap();
        assert.deepEqual(await activeCategories(), ["Appetizers (3)", "Entrées (3)"]);
        await category("Appetizers").press("Enter");
        await selectVisible.tap();
        await category("Entrées").tap();
        assert.deepEqual(await activeCategories(), ["All categories (7)"]);
        await category("Misc").tap();
        assert.deepEqual(await visibleNames(), ["Pie"]);
        await choose("Apply to selected (3)");
        assert.match(await selectedRecipes.innerText(), /Tacos/);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Pie/);
        await choose("Cancel");
        assert.deepEqual(await activeCategories(), ["Misc (1)"]);
        await clearSelection.tap();
        await category("All categories").tap();
        assert.deepEqual(await statuses.getByRole("button").allTextContents(),
            ["All statuses (7)", "No restaurant (4)", "Different restaurant (2)", "Needs syncing (1)"]);
        await status("No restaurant").tap();
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Salad", "Wrap", "Pie"]);
        await unlinked.getByRole("checkbox", {name:/Salad/}).check();
        await status("Needs syncing").tap();
        await reviewSearch.fill("SOUP");
        await category("Entrées").tap();
        await sheet.getByText("No matching recipes.").waitFor();
        assert.ok(await invertVisible.isDisabled());
        assert.ok(await selectVisible.isDisabled());
        await category("Appetizers").tap();
        assert.deepEqual(await visibleNames(), ["Tomato soup"]);
        assert.deepEqual(await categories.getByRole("button").allTextContents(),
            ["All categories (1)", "Appetizers (1)", "Entrées (0)", "Misc (0)"]);
        assert.deepEqual(await statuses.getByRole("button").allTextContents(),
            ["All statuses (2)", "No restaurant (1)", "Different restaurant (1)", "Needs syncing (0)"]);
        assert.deepEqual(await activeStatuses(), ["No restaurant (1)", "Needs syncing (0)"]);
        await selectVisible.press("Enter");
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 1);
        await status("All statuses").tap();
        await status("Different restaurant").tap();
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 0);
        assert.equal(await summary.textContent(), "1 of 7 shown · 2 selected · 2 hidden");
        assert.ok(await clearVisible.isDisabled());
        await invertVisible.tap();
        assert.equal(await summary.textContent(), "1 of 7 shown · 3 selected · 2 hidden");
        assert.deepEqual(await visibleNames({checked:true}), ["Onion soup"]);
        assert.equal(await reviewSearch.inputValue(), "SOUP");
        assert.deepEqual(await activeStatuses(), ["Different restaurant (1)"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (1)", "Entrées (0)"]);
        await clearVisible.tap();
        assert.equal(await summary.textContent(), "1 of 7 shown · 2 selected · 2 hidden");
        assert.equal(await reviewSearch.inputValue(), "SOUP");
        assert.deepEqual(await activeStatuses(), ["Different restaurant (1)"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (1)", "Entrées (0)"]);
        await selectVisible.tap();
        assert.ok(await selectVisible.isDisabled());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-filtered-selection.png", animations: "disabled"
        });
        await showSelected.press("Space");
        assert.equal(await showSelected.getAttribute("aria-checked"), "true");
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Onion soup", "Salad"]);
        assert.ok(await reviewSearch.isHidden() && await statuses.isHidden() && await categories.isHidden());
        assert.ok(await selectVisible.isHidden() && await selectAll.isEnabled());
        assert.equal(await summary.textContent(), "3 recipes selected · Filters paused");
        assert.ok(await selectHidden.isHidden());
        assert.ok(await invertVisible.isHidden());
        assert.ok(await invertHidden.isHidden());
        assert.ok(await clearVisible.isHidden());
        assert.ok(await clearHidden.isHidden());
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-selected-only-desktop.png", animations: "disabled"
        });
        await choose("Apply to selected (3)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 3);
        assert.match(await selectedRecipes.innerText(), /Salad/);
        await choose("Cancel");
        assert.equal(await showSelected.getAttribute("aria-checked"), "true");
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Onion soup", "Salad"]);
        await showSelected.tap();
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        assert.equal(await summary.textContent(), "1 of 7 shown · 3 selected · 2 hidden");
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Salad"]);
        await backToFilters.tap();
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        assert.deepEqual(await activeStatuses(), ["Different restaurant (1)"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (1)", "Entrées (0)"]);
        assert.equal(await reviewSearch.inputValue(), "SOUP");
        await status("Needs syncing").tap();
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        await clearFilters.press("Enter");
        assert.equal(await summary.textContent(), "7 recipes to review · 3 selected");
        assert.equal(await reviewSearch.inputValue(), "");
        assert.deepEqual(await activeStatuses(), ["All statuses (7)"]);
        assert.deepEqual(await activeCategories(), ["All categories (7)"]);
        assert.equal((await visibleNames()).length, 7);
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Onion soup", "Salad"]);
        assert.ok(await clearFilters.isDisabled());
        assert.ok(await clearSelection.isEnabled());
        assert.ok(await selectVisible.isEnabled());
        await sheet.getByRole("button", {name:"Apply to selected (3)"}).scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-filters-cleared.png", animations: "disabled"
        });
        await reviewSearch.fill("missing");
        await sheet.getByText("No matching recipes.").waitFor();
        assert.equal(await summary.textContent(), "0 of 7 shown · 3 selected · 3 hidden");
        assert.ok(await clearVisible.isDisabled());
        await invertHidden.tap();
        assert.equal(await summary.textContent(), "0 of 7 shown · 4 selected · 4 hidden");
        await invertHidden.tap();
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Onion soup", "Salad"]);
        await backToFilters.tap();
        assert.equal(await reviewSearch.inputValue(), "missing");
        assert.deepEqual(await visibleNames(), []);
        assert.ok(await selectVisible.isDisabled());
        assert.ok(await clearFilters.isEnabled());
        await showSelected.tap();
        await unlinked.getByRole("checkbox", {name:/Salad/}).press("Space");
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Onion soup"]);
        assert.ok(await unlinked.getByRole("checkbox", {name:/Onion soup/}).evaluate(el => el === document.activeElement));
        await choose("Apply to selected (2)");
        assert.doesNotMatch(await selectedRecipes.innerText(), /Salad/);
        await choose("Cancel");
        await selectAll.tap();
        assert.equal(await summary.textContent(), "7 recipes selected · Filters paused");
        assert.deepEqual(await visibleNames({checked:true}), allNames);
        await clearSelection.tap();
        assert.equal(await summary.textContent(), "0 of 7 shown");
        assert.equal(await showSelected.getAttribute("aria-checked"), "false");
        assert.ok(await showSelected.isDisabled());
        await sheet.getByText("No matching recipes.").waitFor();
        assert.ok(await clearSelection.isDisabled());
        assert.equal(await reviewSearch.inputValue(), "missing");
        await selectHidden.tap();
        assert.equal(await summary.textContent(), "0 of 7 shown · 7 selected · 7 hidden");
        assert.equal(await reviewSearch.inputValue(), "missing");
        await clearHidden.tap();
        await reviewSearch.fill("soup");
        await status("No restaurant").tap();
        await category("Appetizers").tap();
        await selectVisible.tap();
        await reviewSearch.fill("missing");
        await clearHidden.tap();
        assert.equal(await summary.textContent(), "0 of 7 shown");
        assert.ok(await clearHidden.isHidden() && await clearSelection.isDisabled());
        assert.deepEqual(await activeStatuses(), ["No restaurant (0)"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (0)"]);
        assert.equal(await reviewSearch.inputValue(), "missing");
        await selectAll.tap();
        assert.equal(await summary.textContent(), "0 of 7 shown · 7 selected · 7 hidden");
        assert.deepEqual(await activeStatuses(), ["No restaurant (0)"]);
        assert.deepEqual(await activeCategories(), ["Appetizers (0)"]);
        assert.equal(await reviewSearch.inputValue(), "missing");
        await clearSelection.tap();
        await clearFilters.tap();
        assert.equal((await visibleNames()).length, 7);
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 0);
        await category("Appetizers").tap();
        await category("Entrées").tap();
        await selectVisible.tap();
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 6);
        if (process.env.RECIPE_SCREENSHOTS) await sheet.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-categories-desktop.png", animations: "disabled"
        });
        await page.setViewportSize({width:320,height:740});
        await category("Entrées").tap();
        assert.equal(await unlinked.getByRole("checkbox", {checked:true}).count(), 3);
        assert.equal(await summary.textContent(), "3 of 7 shown · 6 selected · 3 hidden");
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        await summary.scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-hidden-mobile.png", animations: "disabled"
        });
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Tacos", "Stew", "Wrap"]);
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-review-hidden-mobile.png", animations: "disabled"
        });
        await selectHidden.tap();
        assert.deepEqual(await visibleNames(), ["Tacos", "Stew", "Wrap", "Pie"]);
        assert.equal(await summary.textContent(), "4 hidden · 7 selected in total");
        assert.ok(await selectHidden.isDisabled());
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-selected-hidden-mobile.png", animations: "disabled"
        });
        await unlinked.getByRole("checkbox", {name:/Pie/}).uncheck();
        await invertHidden.tap();
        assert.deepEqual(await visibleNames(), ["Pie"]);
        assert.equal(await summary.textContent(), "1 hidden · 4 selected in total");
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-inverted-hidden-mobile.png", animations: "disabled"
        });
        await backToFilters.tap();
        assert.deepEqual(await activeCategories(), ["Appetizers (3)"]);
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Onion soup", "Salad"]);
        await invertHidden.tap();
        assert.equal(await summary.textContent(), "3 of 7 shown · 6 selected · 3 hidden");
        await unlinked.getByRole("checkbox", {name:/Salad/}).uncheck();
        await invertVisible.tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Salad"]);
        assert.equal(await summary.textContent(), "3 of 7 shown · 4 selected · 3 hidden");
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        await sheet.getByRole("button", {name:"Apply to selected (4)"}).scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-inverted-mobile.png", animations: "disabled"
        });
        await invertVisible.tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Onion soup"]);
        await selectVisible.tap();
        await clearVisible.scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-clear-visible-mobile.png", animations: "disabled"
        });
        await clearVisible.tap();
        assert.equal(await summary.textContent(), "3 of 7 shown · 3 selected · 3 hidden");
        assert.deepEqual(await visibleNames({checked:true}), []);
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Tacos", "Stew", "Wrap"]);
        await backToFilters.tap();
        await selectVisible.tap();
        await clearHidden.tap();
        assert.equal(await summary.textContent(), "3 of 7 shown · 3 selected");
        assert.ok(await clearHidden.isHidden());
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Onion soup", "Salad"]);
        await category("Entrées").tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Onion soup", "Salad"]);
        await clearSelection.tap();
        await status("No restaurant").tap();
        await status("Needs syncing").tap();
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Salad", "Stew", "Wrap"]);
        await selectVisible.tap();
        assert.deepEqual(await activeStatuses(), ["No restaurant (3)", "Needs syncing (1)"]);
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        await sheet.getByRole("button", {name:"Apply to selected (4)"}).scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-link-status-mobile.png", animations: "disabled"
        });
        await reviewSearch.fill("missing");
        await sheet.getByText("No matching recipes.").waitFor();
        await showSelected.tap();
        assert.deepEqual(await visibleNames(), ["Tomato soup", "Salad", "Stew", "Wrap"]);
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        await sheet.getByRole("button", {name:"Apply to selected (4)"}).scrollIntoViewIfNeeded();
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-selected-only-mobile.png", animations: "disabled"
        });
        await clearFilters.tap();
        assert.equal(await showSelected.getAttribute("aria-checked"), "false");
        assert.equal(await reviewSearch.inputValue(), "");
        assert.deepEqual(await visibleNames({checked:true}), ["Tomato soup", "Salad", "Stew", "Wrap"]);
        assert.equal((await visibleNames()).length, 7);
        assert.ok(await clearFilters.isDisabled());
        await choose("Apply to selected (4)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 4);
        assert.doesNotMatch(await selectedRecipes.innerText(), /Onion soup|Tacos|Pie/);
        await choose("Apply to 4 recipes");
        await sheet.getByRole("button", {name:"4 of 7 recipes linked"}).waitFor();
        assert.deepEqual(await visibleNames(), ["Onion soup", "Tacos", "Pie"]);
        assert.deepEqual(await activeStatuses(), ["All statuses (3)"]);
        assert.equal(await reviewSearch.count(), 0);
        await category("Misc").tap();
        assert.deepEqual(await visibleNames(), ["Pie"]);
        await selectVisible.tap();
        await category("Appetizers").tap();
        await category("Misc").tap();
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        await hiddenCount.tap();
        assert.deepEqual(await visibleNames(), ["Pie"]);
        // The four recipes already linked are outside the review list.
        await selectAll.tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Tacos", "Pie"]);
        assert.equal(await summary.textContent(), "2 hidden · 3 selected in total");
        assert.ok(await selectAll.isDisabled());
        assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth));
        await choose("Apply to selected (3)");
        assert.equal(await selectedRecipes.getByRole("listitem").count(), 3);
        await choose("Cancel");
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-all-recipes-mobile.png", animations: "disabled"
        });
        await unlinked.getByRole("checkbox", {name:/Tacos/}).uncheck();
        await backToFilters.tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Onion soup"]);
        await clearVisible.tap();
        await hiddenCount.tap();
        await clearFilters.tap();
        assert.deepEqual(await visibleNames({checked:true}), ["Pie"]);
        assert.equal(await hiddenCount.count(), 0);
        await category("Appetizers").tap();
        await showSelected.tap();
        assert.deepEqual(await visibleNames(), ["Pie"]);
        await unlinked.getByRole("checkbox", {name:/Pie/}).press("Space");
        assert.ok(await showSelected.isDisabled());
        assert.deepEqual(await visibleNames(), ["Onion soup"]);
        await clearFilters.tap();
        assert.deepEqual(await visibleNames(), ["Onion soup", "Tacos", "Pie"]);
        await category("Appetizers").tap();
        await category("Entrées").tap();
        await selectVisible.tap();
        await choose("Apply to selected (2)");
        await choose("Apply to 2 recipes");
        await sheet.getByRole("button", {name:"6 of 7 recipes linked"}).waitFor();
        assert.deepEqual(await visibleNames(), ["Pie"]);
        assert.deepEqual(await categories.getByRole("button").allTextContents(), ["All categories (1)", "Misc (1)"]);
        assert.deepEqual(await statuses.getByRole("button").allTextContents(),
            ["All statuses (1)", "No restaurant (1)", "Different restaurant (0)", "Needs syncing (0)"]);
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
