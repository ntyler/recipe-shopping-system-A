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
        await page.goto(base + "/stores");
        if (badges) {
            const hide = stores.getByRole("checkbox", {name: "Hide AI-Inferred Recipe badges"});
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
                await page.locator("[data-app-global-search]:visible").fill("soup");
                await page.getByText(/Discover more .*soup.* with AI/).tap();
                const discovery = page.locator("#recipeDiscovery");
                await discovery.locator("[data-rd=local]").tap();
                await discovery.locator("[data-rd=submit]").tap();
                await discovery.getByText("Onion soup", {exact: true}).waitFor();
                assert.equal(await discovery.getByText("AI-inferred", {exact: true}).count(), expectedBadges);
                await discovery.locator("[data-rd=close]").tap();
            };
            if (badges === "usage-billing" || badges === "help-support") {
                const support = badges === "help-support";
                await hide.uncheck();
                await page.setViewportSize({width: 1440, height: 900});
                await page.locator(".app-sidebar").getByRole("link", {name: support ? "Help and Support" : "Usage and Billing"}).tap();
                const panel = page.locator(support ? "#settingsFeedbackPanel" : "#settingsUsageBillingPanel");
                const option = panel.getByRole("checkbox", {name: "Hide AI-Inferred Recipe badges"});
                await panel.locator(support ? "#feedbackSupportSection" : "#accountUsageDashboardPanel").waitFor();
                assert.ok(await option.isChecked());
                await capture(support ? "support-default" : "billing-default");
                await checkRecipeSearch(0);
                await option.uncheck();
                await page.reload();
                assert.ok(!await option.isChecked());
                await checkRecipeSearch(2);
                assert.ok(await page.locator("[data-account-recipe-badges]").isChecked());
                if (support) {
                    assert.ok(await page.locator('[data-recipe-badge-scope="usage-billing"]').isChecked());
                    assert.ok(await option.evaluate(input => !input.form));
                } else {
                    await panel.locator("[data-usage-dashboard-close]").tap();
                    await panel.getByRole("button", {name: "Open Details"}).waitFor();
                }
                await page.setViewportSize({width: 390, height: 844});
                assert.ok(!await option.isChecked());
                await option.check();
                await capture(support ? "support-mobile" : "billing-summary");
                assert.ok(!await stores.locator("[data-recipe-badge-scope]").isChecked());
                console.log(JSON.stringify({errors}));
                return;
            }
            if (badges === "account") {
                await hide.uncheck();
                await page.setViewportSize({width: 1440, height: 900});
                const menu = page.locator("#appProfileMenu");
                const account = page.locator(".app-sidebar [data-shop=account]");
                const accountBadges = menu.getByRole("menuitemcheckbox", {name: "Hide AI-Inferred Recipe badges"});
                await account.tap();
                await capture("account-default");
                assert.ok(await accountBadges.isChecked());
                await menu.getByRole("menuitem", {name: "My Profile", exact: true}).tap();
                await page.locator("#userAccountSection").waitFor();
                await checkRecipeSearch(0);
                await account.tap();
                await menu.getByRole("menuitem", {name: "Appearance"}).press("ArrowDown");
                assert.ok(await accountBadges.evaluate(el => el === document.activeElement));
                await accountBadges.press("Space");
                assert.ok(!await accountBadges.isChecked());
                await page.reload();
                await page.locator("#userAccountSection").waitFor();
                await checkRecipeSearch(2);
                await page.setViewportSize({width: 390, height: 844});
                await page.locator("#appProfileMenuTrigger").tap();
                assert.ok(!await accountBadges.isChecked());
                await menu.getByText("Hide AI-Inferred Recipe badges", {exact: true}).tap();
                assert.ok(await accountBadges.isChecked());
                assert.ok(!await stores.locator('[data-recipe-badge-scope]').isChecked());
                await capture("account-mobile");
                console.log(JSON.stringify({errors}));
                return;
            }
            assert.ok(await hide.isChecked());
            await hide.scrollIntoViewIfNeeded();
            await capture("tools");
            await openProduct(stores);
            assert.equal(await links.locator(".shop-inferred").count(), 0);
            await closeProduct();
            await hide.uncheck();
            await page.setViewportSize({width: 1440, height: 900});
            await page.goto(base + "/#storesPage");
            assert.ok(!await hide.isChecked());
            await checkRecipeSearch();
            await openProduct(stores);
            assert.equal(await links.locator(".shop-inferred:visible").count(), 2);
            assert.equal(await links.filter({hasText: "Onion soup"}).locator(".shop-inferred").count(), 0);
            await capture("product");
            await page.locator("#shopProduct [data-shop=scan]").tap();
            const scan = page.getByRole("dialog", {name: "Scan products"});
            const hideScan = scan.getByRole("checkbox", {name: "Hide AI-Inferred Recipe badges"});
            const scanBadges = scan.locator("[data-scan-recipe] .shop-inferred:visible");
            assert.ok(await hideScan.isChecked());
            assert.equal(await scanBadges.count(), 0);
            await capture("scan");
            await hideScan.uncheck();
            assert.equal(await scanBadges.count(), 2);
            await scan.getByRole("searchbox").fill("Lentil");
            assert.equal(await scan.locator("[data-scan-recipe]:visible").count(), 1);
            await hideScan.check();
            assert.equal(await scanBadges.count(), 0);
            await hideScan.uncheck();
            assert.equal(await scanBadges.count(), 1);
            await page.keyboard.press("Escape");
            await closeProduct();

            await stores.getByText("Compare prices", {exact: true}).tap();
            const prices = page.locator("#priceComparisonPage");
            const hidePrices = prices.getByRole("checkbox", {name: "Hide AI-Inferred Recipe badges"});
            assert.ok(await hidePrices.isChecked());
            await capture("compare-prices");
            await page.setViewportSize({width: 390, height: 844});
            await capture("compare-mobile");
            await openProduct(prices);
            assert.equal(await links.locator(".shop-inferred").count(), 0);
            await closeProduct();
            await hidePrices.uncheck();
            await page.reload();
            assert.ok(!await hidePrices.isChecked());
            await page.setViewportSize({width: 1440, height: 900});
            await page.locator(".app-sidebar [data-shop=scan]").tap();
            assert.ok(!await hideScan.isChecked());
            assert.equal(await scanBadges.count(), 2);
            await page.setViewportSize({width: 390, height: 844});
            await capture("scan-mobile");
            await hideScan.check();
            assert.equal(await scanBadges.count(), 0);
            await page.keyboard.press("Escape");
            await page.setViewportSize({width: 1440, height: 900});
            await checkRecipeSearch();
            await openProduct(prices);
            assert.equal(await links.locator(".shop-inferred:visible").count(), 2);
            console.log(JSON.stringify({errors}));
            return;
        }
        await first.waitFor();
        assert.equal(await list.getAttribute("data-ready"), "1000");
        assert(await list.locator("[data-store-row]").count() < 60);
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
        await first.locator("[data-store-action=manage]").click();
        assert(await stores.locator("dialog input[name=store_label]").evaluate(el => el.readOnly));
        await page.keyboard.press("Escape");
        await stores.locator("dialog").waitFor({state: "hidden"});
        assert.equal(await stores.evaluate(el => el.scrollWidth > el.clientWidth), false);

        await page.setViewportSize({width: 1440, height: 900});
        await page.goto(base + "/#storesPage");
        await first.waitFor();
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
