const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, badges, add_store} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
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
        const gridView = stores.getByRole("button", {name: "Grid view"});
        const listView = stores.getByRole("button", {name: "List view"});
        const disabled = stores.locator("[data-store-tab=disabled]");
        const first = stores.locator("[data-store-row=s0]");
        const last = stores.locator("[data-store-row=s999]");
        if (badges === "settings" || add_store) await page.setViewportSize({width: 1440, height: 900});
        await page.goto(base + (badges === "settings" ? "/#settingsWorkspaceSection" : "/stores"));
        const addCard = list.getByRole("button", {name:"Add Store", exact:true});
        if (add_store) {
            const dialog = stores.getByRole("dialog", {name:"Add Store"});
            const capture = async name => {
                if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
                    path: process.env.RECIPE_SCREENSHOTS + "/stores-add-" + name + ".png", animations:"disabled",
                });
            };
            const checkLayout = async () => {
                await page.waitForFunction(() => {
                    const card = document.querySelector(".store-create-card");
                    const last = card?.previousElementSibling;
                    if (!last) return false;
                    const a = card.getBoundingClientRect(), b = last.getBoundingClientRect();
                    return Math.abs(a.width-b.width)<1 && a.height===b.height &&
                        (a.top>=b.bottom || (a.top===b.top && a.left>=b.right)) &&
                        a.bottom<=card.parentElement.getBoundingClientRect().bottom+1;
                });
            };
            await addCard.waitFor();
            await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
            await checkLayout();
            assert.equal(await list.getAttribute("data-ready"), "3");
            await addCard.click();
            await dialog.getByRole("button", {name:"Cancel"}).click();
            await stores.locator("[data-store-select]").click();
            assert.equal(await addCard.count(), 0);
            await stores.locator("[data-store-select]").click();
            await search.fill("aldi");
            assert.equal(await addCard.count(), 0);
            await search.fill("");
            await listView.click();
            assert.equal(await addCard.count(), 0);
            await gridView.click();
            await addCard.click();
            await dialog.locator("[name=store_label]").fill("Corner Market");
            await dialog.getByRole("button", {name:"Save",exact:true}).click();
            await list.locator("[data-store-row]").filter({hasText:"Corner Market"}).waitFor();
            assert.equal(await stores.locator("[data-store-count]").textContent(), "4");
            await checkLayout();
            await capture("desktop");
            await page.setViewportSize({width:390,height:844});
            await checkLayout();
            await addCard.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
            await capture("mobile");
            await addCard.tap();
            assert.equal(await dialog.locator("[name=store_label]").inputValue(), "");
            await dialog.getByRole("button", {name:"Cancel"}).tap();
            console.log(JSON.stringify({errors}));
            return;
        }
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
            const aldiLogo = stores.locator("[data-store-row=aldi] .app-page-store-logo img");
            await aldiLogo.evaluate(img => img.decode());
            assert.equal(await aldiLogo.getAttribute("alt"), "");
            assert.equal(new URL(await aldiLogo.getAttribute("src"), base).pathname, "/static/images/stores/aldi.svg");
            await aldiLogo.evaluate(img => img.dispatchEvent(new Event("error")));
            assert.ok(await stores.locator("[data-store-row=aldi] .app-page-store-logo svg").isVisible(), "Failed artwork shows the storefront");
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
            await scan.getByRole("searchbox").waitFor();
            assert.equal(await scan.getByRole("checkbox", {name:"Hide AI-Inferred Recipe badges"}).count(), 0);
            assert(await scan.getByRole("checkbox", {name:"Voice commands"}).isVisible());
            assert(await scan.getByRole("button", {name:"Scan Product", exact:true}).isVisible());
            const scanBadges = scan.locator("[data-scan-recipe] .shop-inferred:visible");
            await capture("scan");
            assert.equal(await scanBadges.count(), 2);
            const scanSearch = scan.getByRole("searchbox");
            const scanCount = scan.getByRole("status");
            assert.equal(await scanCount.innerText(), "3 recipes");
            await scanSearch.fill("unmatched recipe");
            assert.equal(await scan.locator("[data-scan-recipe]:visible").count(), 0);
            assert(await scan.getByText(/No matching recipes/).isVisible());
            await scanSearch.fill("Lentil");
            assert.equal(await scanCount.innerText(), "1 recipe");
            assert(await scan.getByText(/No matching recipes/).isHidden());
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
            await scanSearch.waitFor();
            assert.equal(await scanBadges.count(), 2);
            await page.setViewportSize({width:320, height:568});
            assert(await scan.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            await scanSearch.scrollIntoViewIfNeeded();
            await scan.getByRole("button", {name:"Scan Product", exact:true}).scrollIntoViewIfNeeded();
            await page.setViewportSize({width: 390, height: 844});
            await capture("scan-mobile");
            assert.equal(await scanSearch.inputValue(), "");
            assert.equal(await scanCount.innerText(), "3 recipes");
            assert(await scan.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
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
        assert.ok(await first.locator(".app-page-store-logo svg").isVisible(), "Stores without usable artwork keep the storefront icon");
        assert.equal(await gridView.getAttribute("aria-pressed"), "true");
        assert.equal(await list.getAttribute("data-ready"), "1000");
        assert(await list.locator("[data-store-row]").count() < 60);
        assert.equal(await stores.locator("[data-store-count]").textContent(), "1000");
        assert.equal(await stores.locator("[data-store-enabled]").textContent(), "500");
        assert.equal(await stores.locator("[data-store-action=add]").isVisible(), false);
        assert.equal(await addCard.count(), 0);
        assert.equal(calls.some(path => path.startsWith("/api/stores/locations/")), false);
        assert.equal(calls.includes("/api/stores/catalog"), false);
        await list.evaluate(el => el.scrollIntoView({block: "end"}));
        await last.waitFor();
        await search.fill("0999");
        assert.equal(await list.getAttribute("data-ready"), "1");
        assert(await last.isVisible());
        assert.equal(await disabled.locator(".stores-count").textContent(), "1");
        await listView.press("Enter");
        assert.equal(await search.inputValue(), "0999");
        assert(await last.isVisible());
        await gridView.click();
        await search.fill("");
        await disabled.click();
        assert.equal(await list.getAttribute("data-ready"), "500");
        await stores.locator("[data-store-filter]").selectOption("without");
        await stores.locator("[data-store-sort]").selectOption("za");
        await listView.click();
        assert.equal(await listView.getAttribute("aria-pressed"), "true");
        assert.equal(await disabled.getAttribute("aria-pressed"), "true");
        assert.equal(await list.getAttribute("data-ready"), "500");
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
        assert.equal(await listView.getAttribute("aria-pressed"), "true");
        await gridView.click();
        const second = stores.locator("[data-store-row=s1]");
        const fourth = stores.locator("[data-store-row=s3]");
        const left = await first.boundingBox();
        const middle = await second.boundingBox();
        const below = await fourth.boundingBox();
        assert.ok(left.x + left.width < middle.x && left.y === middle.y, "Grid cards must share a row");
        assert.ok(below.x === left.x && below.y > left.y + left.height, "Expected three cards per desktop row");
        await second.locator("[data-store-action=locations]").click();
        const saved = second.locator(".store-details");
        await saved.getByText("No nearby locations saved.").waitFor();
        const panel = await saved.boundingBox();
        assert.ok(panel.y + panel.height <= (await fourth.boundingBox()).y, "Panel overlaps next grid row");
        await listView.click();
        assert.ok(await saved.isVisible());
        const firstLine = await first.boundingBox();
        assert.ok((await second.boundingBox()).y >= firstLine.y + firstLine.height, "List rows must stack");
        await second.locator("[data-store-action=locations]").click();
        await gridView.click();
        await stores.locator("[data-store-select]").click();
        await first.locator("[data-store-pick]").click();
        await listView.click();
        assert.equal(await first.locator("[data-store-pick]").getAttribute("aria-checked"), "true");
        await stores.locator("[data-store-select]").click();
        await gridView.click();
        await list.evaluate(el => el.scrollIntoView({block: "end"}));
        await last.waitFor();
        assert(await list.locator("[data-store-row]").count() < 60);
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
