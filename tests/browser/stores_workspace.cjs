const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, badges} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({
        viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true, reducedMotion: "reduce",
    });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(10000);
    await page.context().addCookies([{...cookie, url: base}]);
    const calls = [];
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        calls.push(pathname);
        return route.continue();
    });

    try {
        const stores = page.locator("#storesPage");
        const list = stores.locator(".stores-list");
        const search = stores.getByRole("searchbox");
        const first = stores.locator("[data-store-row=s0]");
        const last = stores.locator("[data-store-row=s999]");
        if (badges === "settings") await page.setViewportSize({width: 1440, height: 900});
        await page.goto(base + (badges === "settings" ? "/#settingsWorkspaceSection" : "/stores"));
        if (badges) {
            const toggle = page.locator("#settingsDisplayPanel [data-recipe-badge-toggle]");
            const links = page.locator("#shopProduct .shop-used a");
            const capture = async name => {
                if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
                    path: process.env.RECIPE_SCREENSHOTS + "/stores-" + name + ".png", animations: "disabled",
                });
            };
            const openProduct = async root => {
                await root.getByText("Browse saved products").tap();
                await page.locator("[data-shop=product]").filter({hasText: "Vegetable broth"}).tap();
                await links.filter({hasText: "Onion soup"}).waitFor();
                assert.equal(await links.count(), 3);
            };
            const closeProduct = async () => {
                await page.locator("#shopProduct [data-shop=back]").tap();
                await page.locator("#shopProduct").waitFor({state: "hidden"});
            };
            const checkRecipeSearch = async (expectedBadges = 2) => {
                await page.locator('[data-global-search-bound="1"] [data-app-global-search]:visible').fill("soup");
                await page.getByText(/Discover more .*soup.* with AI/).tap();
                const discovery = page.locator("#recipeDiscovery");
                await discovery.locator("[data-rd=local]").tap();
                await discovery.locator("[data-rd=submit]").tap();
                await discovery.getByText("Onion soup", {exact: true}).waitFor();
                assert.equal(await discovery.locator(".rd-inferred:visible").count(), expectedBadges);
                await discovery.locator("[data-rd=close]").tap();
            };
            if (badges === "settings") {
                const settings = page.locator("#settingsWorkspaceSection");
                const select = async key => {
                    await settings.locator(`[data-settings-section="${key}"]`).tap();
                    await settings.locator(`[data-settings-panel="${key}"]`).waitFor();
                };
                await select("display");
                assert.ok(await toggle.isChecked());
                assert.equal(await settings.locator("[data-recipe-badge-toggle]").count(), 1);
                await capture("display-default");
                await checkRecipeSearch(0);
                await page.route("**/account/preferences", route =>
                    route.fulfill({status: 503, json: {error: "Unable to save."}}), {times: 1});
                await toggle.click();
                await settings.getByText("Unable to save.").waitFor();
                assert.ok(await toggle.isChecked());
                await toggle.uncheck();
                await settings.locator("[data-recipe-badge-toggle]:enabled").waitFor();
                await page.reload();
                assert.ok(!await toggle.isChecked());
                await checkRecipeSearch(2);
                // A separate mobile browser starts with its own session and empty storage.
                const phone = await browser.newPage({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true});
                phone.on("pageerror", error => errors.push(error.message));
                await phone.context().addCookies([{...cookie, url: base}]);
                await phone.route("**/*", route => {
                    const {origin, pathname} = new URL(route.request().url());
                    if (origin !== base || pathname === "/static/js/firebase-auth.js")
                        return route.fulfill({contentType: "text/javascript", body: ""});
                    return route.continue();
                });
                await phone.goto(base + "/#settingsDisplayPanel");
                const mobileToggle = phone.locator("#settingsDisplayPanel [data-recipe-badge-toggle]");
                await mobileToggle.waitFor();
                assert.ok(!await mobileToggle.isChecked());
                for (const key of ["usage-billing", "feedback-support"]) {
                    await select(key);
                    assert.equal(await settings.locator("[data-recipe-badge-toggle]:visible").count(), 0);
                    await checkRecipeSearch(2);
                }
                await page.locator('.app-sidebar [data-shop=account]').tap();
                const menu = page.locator("#appProfileMenu");
                assert.equal(await menu.getByText("Hide AI-Inferred Recipe badges").count(), 0);
                await menu.getByRole("menuitem", {name:"My Profile", exact:true}).tap();
                await page.locator("#userAccountSection").waitFor();
                await checkRecipeSearch(2);
                await page.locator('.app-sidebar [aria-label="Recipes"]').tap();
                await page.getByRole("button", {name: "Recipe Tools", exact: true}).tap();
                const shortcut = page.locator("#rl-tools [data-recipe-badge-toggle]");
                assert.ok(!await shortcut.isChecked());
                await shortcut.check();
                await page.locator("#rl-tools [data-recipe-badge-toggle]:enabled").waitFor();
                assert.ok(await toggle.isChecked());
                await page.keyboard.press("Escape");
                await phone.evaluate(() => window.dispatchEvent(new Event("online")));
                await phone.locator("#settingsDisplayPanel [data-recipe-badge-toggle]:checked").waitFor();
                await phone.evaluate(() => localStorage.setItem(
                    "ai-pantry.hide-ai-inferred-recipe-badges." + document.body.dataset.userId, "0"));
                await phone.reload();
                assert.ok(await mobileToggle.isChecked());
                await phone.close();
                await page.goto(base + "/#settingsDisplayPanel");
                await page.setViewportSize({width: 390, height: 844});
                await toggle.waitFor();
                assert.ok(await toggle.isChecked());
                await capture("display-mobile");
                console.log(JSON.stringify({errors}));
                return;
            }
            assert.equal(await stores.getByText("Hide AI-Inferred Recipe badges").count(), 0);
            await openProduct(stores);
            assert.equal(await links.locator(".shop-inferred:visible").count(), 0);
            await closeProduct();
            await page.evaluate(() => setRecipeBadgesHidden(false));
            await page.setViewportSize({width: 1440, height: 900});
            await page.goto(base + "/#storesPage");
            assert.ok(!await toggle.isChecked());
            await checkRecipeSearch();
            await openProduct(stores);
            assert.equal(await links.locator(".shop-inferred:visible").count(), 2);
            assert.equal(await links.filter({hasText: "Onion soup"}).locator(".shop-inferred").count(), 0);
            await capture("product");
            await page.locator("#shopProduct [data-shop=scan]").tap();
            const scan = page.getByRole("dialog", {name: "Scan products"});
            await scan.waitFor();
            assert.equal(await scan.getByRole("checkbox").count(), 0);
            const scanBadges = scan.locator("[data-scan-recipe] .shop-inferred:visible");
            await capture("scan");
            assert.equal(await scanBadges.count(), 2);
            await scan.getByRole("searchbox").fill("Lentil");
            assert.equal(await scan.locator("[data-scan-recipe]:visible").count(), 1);
            await page.evaluate(() => setRecipeBadgesHidden(true));
            assert.equal(await scanBadges.count(), 0);
            await page.evaluate(() => setRecipeBadgesHidden(false));
            assert.equal(await scanBadges.count(), 1);
            await scan.getByRole("button", {name: "Close Scan products"}).tap();
            await closeProduct();

            await stores.getByText("Compare prices", {exact: true}).tap();
            const prices = page.locator("#priceComparisonPage");
            await prices.waitFor();
            assert.equal(await prices.getByText("Hide AI-Inferred Recipe badges").count(), 0);
            await capture("compare-prices");
            await page.setViewportSize({width: 390, height: 844});
            await capture("compare-mobile");
            await openProduct(prices);
            assert.equal(await links.locator(".shop-inferred:visible").count(), 2);
            await closeProduct();
            await page.reload();
            assert.ok(!await toggle.isChecked());
            await page.setViewportSize({width: 1440, height: 900});
            await page.locator(".app-sidebar [data-shop=scan]").tap();
            await scan.waitFor();
            assert.equal(await scanBadges.count(), 2);
            await page.setViewportSize({width: 390, height: 844});
            await capture("scan-mobile");
            await page.evaluate(() => setRecipeBadgesHidden(true));
            assert.equal(await scanBadges.count(), 0);
            await scan.getByRole("button", {name: "Close Scan products"}).tap();
            await page.setViewportSize({width: 1440, height: 900});
            await checkRecipeSearch(0);
            await openProduct(prices);
            assert.equal(await links.locator(".shop-inferred:visible").count(), 0);
            console.log(JSON.stringify({errors}));
            return;
        }
        await first.waitFor();
        assert.equal(await list.getAttribute("data-ready"), "1000");
        assert(await list.locator("[data-store-row]").count() < 60);
        assert.equal(await stores.locator("[data-store-count]").textContent(), "1000");
        assert.equal(await stores.locator("[data-store-enabled]").textContent(), "500");
        assert.equal(await stores.locator("[data-store-action=add]").isVisible(), false);
        assert.equal(calls.some(path => path.startsWith("/api/stores/locations/")), false);
        assert.equal(calls.includes("/api/stores/catalog"), false);
        await list.evaluate(el => el.scrollIntoView({block: "end"}));
        await last.waitFor();
        await search.fill("0999");
        assert.equal(await list.getAttribute("data-ready"), "1");
        assert(await last.isVisible());
        await search.fill("");
        await stores.locator("[data-store-filter]").selectOption("disabled");
        assert.equal(await list.getAttribute("data-ready"), "500");
        await stores.locator("[data-store-sort]").selectOption("za");
        assert.equal(await list.locator(".store-entry").first().getAttribute("data-store-row"), "s999");
        await stores.locator("[data-store-action=clear]").click();
        await first.getByRole("switch").click();
        await first.locator("[aria-checked=false]").waitFor();
        assert.equal(await stores.locator("[data-store-enabled]").first().textContent(), "499");
        await first.locator("[data-store-action=locations]").click();
        await first.getByText("No nearby locations saved.").waitFor();
        // Expanding a location adds to the measured row height in the virtual list.
        const details = await first.locator(".store-details").boundingBox();
        const next = await stores.locator("[data-store-row=s1]").boundingBox();
        assert.ok(details.y + details.height <= next.y + 1, "Locations overlap the next store");
        await first.locator("[data-store-action=manage]").click();
        assert(await stores.locator("dialog input[name=store_label]").evaluate(el => el.readOnly));
        await page.keyboard.press("Escape");
        await stores.locator("dialog").waitFor({state: "hidden"});
        assert.equal(await stores.evaluate(el => el.scrollWidth > el.clientWidth), false);

        await page.setViewportSize({width: 1440, height: 900});
        await page.goto(base + "/#storesPage");
        await first.waitFor();
        assert.equal(await stores.locator("[data-store-enabled]").textContent(), "499");
        assert.ok(await stores.evaluate(el => el.scrollWidth <= el.clientWidth + 1), "Desktop store directory overflows");
        await search.fill("0999");
        await last.waitFor();
        await stores.getByText("Compare prices", {exact: true}).click();
        await page.locator("#priceComparisonPage").waitFor();
        await page.goBack();
        await last.waitFor();
        assert.equal(await search.inputValue(), "0999");
        assert.equal(await list.getAttribute("data-ready"), "1");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
