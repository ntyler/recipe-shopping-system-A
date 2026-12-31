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

    const root = page.locator("#mobileCookbooks");
    const region = page.locator("[data-app-content]");
    const library = root.locator(".cb-library");
    const cards = library.locator(".cb-open");
    const search = library.getByRole("searchbox");
    const detail = root.locator(".cb-detail");
    const sheet = root.locator("#cbSheet");
    const choose = name => sheet.getByRole("button", {name, exact: true}).tap();
    const requests = [];
    page.on("request", req => {
        const url = new URL(req.url());
        if (url.pathname === "/sections/cookbooks") requests.push(url.searchParams.get("view"));
    });
    try {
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
        assert.equal(await detail.locator(".mr-card").count(), 2);
        const cardBadge = detail.locator(".mr-card").getByText("AI inferred");
        assert.ok(await cardBadge.isHidden());
        await detail.locator("[data-mr-tab=favorites]").tap();
        assert.equal(await detail.locator(".mr-card").count(), 1);
        await detail.getByText("Restaurant Menu").tap();
        const menu = detail.locator(".cb-menu");
        await menu.getByText("$12.50").waitFor();
        const banner = detail.locator(".cb-banner");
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
        await detail.locator("[data-cb=recipes]").tap();
        assert.ok(await banner.isHidden());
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
        assert.ok(await hideBadges.isChecked());
        assert.equal(await badge.count(), 1);
        assert.ok(await badge.isHidden());
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/cookbook-badges.png", animations: "disabled"
        });
        await hideBadges.uncheck();
        assert.ok(await badge.isVisible());
        await page.reload();
        await badge.waitFor();
        assert.ok(!await hideBadges.isChecked());
        await root.locator(".cb-return").tap();
        await cardBadge.waitFor();
        await detail.getByText("Restaurant Menu").tap();
        await menuBadge.waitFor();
        const dish = menu.locator("article").first();
        await dish.getByRole("button", {name:/Actions for/}).tap();
        await sheet.getByText("View or edit recipe").waitFor();
        await page.keyboard.press("Escape");
        // The photo area opens the recipe, while the order link and action buttons remain independent.
        const photo = await dish.locator(".cb-no-photo").boundingBox();
        await page.mouse.click(photo.x+photo.width/2, photo.y+photo.height/2);
        await page.waitForURL(url => url.pathname === "/recipe/edit" &&
            url.searchParams.get("url") === "https://example.com/dish0");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
