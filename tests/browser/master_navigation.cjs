const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, userB} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context = await browser.newContext({viewport: {width: 1920, height: 1024}, reducedMotion: "reduce"});
    const page = await context.newPage();
    const errors = [];
    page.setDefaultTimeout(7500);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["warning", "error"].includes(message.type())) errors.push(message.text().slice(0, 200));
    });
    await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js") return route.fulfill({body: "", contentType: "text/javascript"});
        if (request.method() !== "GET" || url.pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
        return route.continue();
    });
    const shot = async name => {
        if (screens) await page.screenshot({path: screens + "/nav-" + name + ".png", animations: "disabled"});
    };
    const resize = async width => {
        await page.setViewportSize({width, height: width <= 390 ? 812 : 960});
        await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    };
    const entry = page.locator(".master-settings-entry a");
    const nav = page.locator(".master-data-tabs");
    const more = nav.getByRole("button", {name: "More"});
    const picker = nav.getByRole("combobox", {name: "Master data library"});
    const active = nav.locator("a[aria-current=page]");
    const returnToSettings = async (link, hash, section) => {
        // Inspect the first render even when the main bundle would normally be cached.
        let resume;
        const paused = new Promise(resolve => { resume = resolve; });
        await page.route(/\/static\/js\/app\.js(?:\?|$)/, async route => {
            await paused;
            await route.continue();
        }, {times: 1});
        try {
            await link.click({noWaitAfter: true});
            await page.waitForURL(base + "/#" + hash, {waitUntil: "commit"});
            await page.locator('script[src*="/static/js/app.js"]').waitFor({state: "attached"});
            await shot("return-" + section);
            assert.ok(await page.locator("[data-app-home-header]").isHidden());
            assert.ok(await page.locator("[data-app-home-dashboard]").isHidden());
            assert.ok(await page.locator("#userAccountSection").isHidden());
            assert.equal(await page.locator('[data-app-sidebar] [aria-current="page"]').getAttribute("aria-label"), "Settings");
            assert.ok(await page.locator(`[data-settings-panel="${section}"]`).isVisible());
            assert.equal(await page.locator('[data-settings-nav-button][aria-current="page"]').getAttribute("data-settings-section"), section);
        } finally {
            resume();
        }
        await page.waitForLoadState();
        await page.locator(`[data-settings-panel="${section}"]`).waitFor();
        assert.ok(await page.locator("[data-app-home-dashboard]").isHidden());
        const titles = {"family-members":"Family Members", "keyboard-shortcuts":"Keyboard Shortcuts", language:"Language"};
        assert.equal(await page.title(), titles[section] ? titles[section] + " · AI Pantry" : "Shopping List");
    };
    const testPage = async (path, title) => {
        await page.waitForURL(base + "/admin/master-data/" + path);
        await page.waitForFunction(value => document.title === value &&
            !!document.querySelector("#settingsMasterDataPanel:not([aria-busy])"), title);
        assert.equal(await page.title(), title);
        await page.locator("main h1").first().waitFor();
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(), 0);
        assert.equal(await page.locator(".settings-workspace-nav").count(), 1);
        assert.equal(await entry.getAttribute("aria-current"), "page");
        assert.equal(await page.locator('[data-app-sidebar] [aria-label="Settings"][aria-current="page"]').count(), 1);
        assert.equal(await active.textContent(), await page.locator(".master-breadcrumb [aria-current]").innerText());
    };
    try {
        await page.goto(base + "/test-rules");
        await entry.waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await shot("settings");
        assert.equal(await entry.getAttribute("href"), "/admin/master-data/ingredients");
        const help = page.getByRole("button", {name: "About Master Data Management"});
        await help.focus();
        await page.keyboard.press("Enter");
        await page.locator("#masterDataHelp:popover-open").waitFor();
        await page.waitForSelector(".master-settings-help[aria-expanded=true]");
        await shot("help");
        await page.keyboard.press("Escape");
        await page.locator("#masterDataHelp").waitFor({state: "hidden"});
        assert.equal(await page.title(), "Shopping List");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await page.waitForURL(base + "/#rulesCard");
        await entry.click();
        await testPage("ingredients", "Ingredient");
        assert.equal(await nav.getByRole("link").count(), 9);
        assert.ok(await entry.isVisible());
        await page.evaluate(() => { window.originalSidebar = document.querySelector(".settings-workspace-nav"); });
        await shot("ingredients");
        const loads = [];
        page.on("request", request => {
            const path = new URL(request.url()).pathname;
            if (path.startsWith("/admin/master-data/") && request.resourceType() === "fetch") loads.push(path);
        });
        const switchLibrary = async (path, title) => {
            await nav.locator(`a[href="/admin/master-data/${path}"]`).click();
            await testPage(path, title);
        };
        await switchLibrary("units", "Units");
        const firstLoads = loads.length;
        await switchLibrary("ingredients", "Ingredient");
        await switchLibrary("units", "Units");
        assert.equal(loads.length, firstLoads, "recent registries should not be fetched twice");
        await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", {key: "ingredient-master-data-version"})));
        await switchLibrary("ingredients", "Ingredient");
        assert.equal(loads.filter(path => path.endsWith("/ingredients")).length, 1);
        // A refresh after a single edit must preserve the untouched editor.
        await page.route("**/admin/master-data/ingredients", async route => {
            const response = await route.fetch();
            await route.fulfill({response, body: (await response.text()).replaceAll("Tomato", "Roma tomato")});
        }, {times: 1});
        const preserved = await page.evaluate(async () => {
            const apple = document.querySelector('[data-ingredient-master-row][data-record-name="Apple"]');
            await window.MasterDataRegistryRefresh();
            return apple?.isConnected && !!apple.querySelector("[data-recipe-edit-store-section-trigger]");
        });
        assert.ok(preserved);
        await page.locator('[data-ingredient-master-row][data-record-name="Roma tomato"]').waitFor();
        await switchLibrary("units", "Units");
        await switchLibrary("ingredients", "Ingredient");
        await page.locator('[data-ingredient-master-row][data-record-name="Tomato"]').waitFor();
        assert.equal(loads.filter(path => path.endsWith("/ingredients")).length, 3);
        await page.getByRole("button", {name: "Expand workspace"}).click();
        assert.ok(await entry.isHidden());
        await nav.getByRole("link", {name: "Equipment"}).click();
        await testPage("equipment", "Equipment");
        await page.getByRole("button", {name: "Restore workspace"}).click();
        assert.ok(await entry.isVisible());
        await page.goBack();
        await testPage("ingredients", "Ingredient");
        await page.goForward();
        await testPage("equipment", "Equipment");
        assert.ok(await page.evaluate(() => window.originalSidebar === document.querySelector(".settings-workspace-nav")));
        await returnToSettings(page.locator("[data-master-return]"), "rulesCard", "rules-automation");
        await page.locator('[data-settings-section="rules-automation"][aria-current=page]').waitFor();
        assert.equal(await entry.getAttribute("href"), "/admin/master-data/equipment");
        await entry.click();
        await testPage("equipment", "Equipment");

        const search = page.locator("[data-app-global-search]");
        for (const [query, expected] of [["master data","Master Data Management"],["core tables","Master Data Management"],
            ["ingredient management","Ingredients"],["measurement units","Units"],["health conditions","Health Conditions"]]) {
            await page.keyboard.press("Control+k");
            assert.ok(await search.evaluate(el => el === document.activeElement));
            await search.fill(query);
            const option = page.locator("[data-global-search-result]").filter({hasText: expected}).first();
            await option.waitFor();
            if (query === "core tables") assert.equal(await option.getAttribute("href"), "/admin/master-data/equipment");
            if (query === "health conditions") {
                await shot("search");
                await page.keyboard.press("ArrowDown");
                await page.keyboard.press("Enter");
            } else await page.keyboard.press("Escape");
        }
        await testPage("health-conditions", "Health Conditions Master Library");
        await page.locator(".hc-records tr").first().waitFor();
        await shot("workspace");
        await page.evaluate(() => { window.originalSidebar = document.querySelector(".settings-workspace-nav"); });
        for (const [path, label, title = label] of [
            ["units", "Units"], ["types", "Types"], ["store-sections", "Store Sections"],
            ["cuisine-categories", "Cuisine Categories"], ["restaurant-sources", "Restaurant Sources"], ["dietary-profiles", "Dietary Profiles"],
            ["ingredients", "Ingredients", "Ingredient"], ["equipment", "Equipment"],
            ["health-conditions", "Health Conditions", "Health Conditions Master Library"],
        ]) {
            await nav.getByRole("link", {name: label, exact: true}).click();
            await testPage(path, title);
            assert.ok(await page.evaluate(() => window.originalSidebar === document.querySelector(".settings-workspace-nav")), path);
            if (path === "units") await shot("units");
        }
        await page.locator(".hc-records tr").first().waitFor();
        const checkFit = async width => {
            await page.waitForFunction(
                () => [...document.querySelectorAll(".master-library-bar, .master-data-tabs, .master-data-page")]
                    .every(el => el.scrollWidth <= el.clientWidth + 1 &&
                    el.getBoundingClientRect().right <= document.documentElement.clientWidth + 1)
            );
            assert.equal(await picker.isVisible(), width <= 390);
            assert.equal(await page.locator("[data-master-expand]").isVisible(), await entry.isVisible());
            assert.equal(await active.isVisible(), width > 390);
            if (width <= 390) assert.equal(await picker.locator("option:checked").textContent(), "Health Conditions");
        };
        for (const width of [1920, 1440, 1280, 1024, 768, 390, 360]) {
            await resize(width);
            for (const theme of ["light", "dark"]) {
                await page.evaluate(t => window.aiPantryTheme.setPreference(t), theme);
                await checkFit(width);
                if (width === 1440 && theme === "light") await shot("health-light");
                if (width === 390 && theme === "light") await shot("mobile");
                const collapse = page.locator("[data-app-sidebar-collapse]");
                if (await collapse.isVisible()) {
                    await collapse.click();
                    await resize(width);
                    await checkFit(width);
                    if (width === 1280 && theme === "dark") await shot("collapsed");
                    const closeDrawer = page.locator("[data-app-mobile-nav-close]");
                    if (await closeDrawer.isVisible()) await closeDrawer.click();
                    else await collapse.click();
                    await resize(width);
                    await checkFit(width);
                }
            }
        }
        await resize(768);
        const menu = page.getByRole("button", {name: "Settings menu"});
        await menu.click();
        await page.locator("#masterSettingsNav:popover-open").waitFor();
        assert.ok(await entry.isVisible());
        await page.keyboard.press("Escape");
        await entry.waitFor({state: "hidden"});
        await more.focus();
        await page.keyboard.press("Enter");
        const popup = nav.locator("#masterMore");
        await popup.locator("a:focus").waitFor();
        assert.ok(await popup.evaluate(el => {
            const r = el.getBoundingClientRect();
            return r.right <= innerWidth && r.bottom <= innerHeight && el.contains(document.elementFromPoint(r.x+10,r.y+10));
        }));
        await shot("overflow");
        await page.keyboard.press("Escape");
        await popup.waitFor({state: "hidden"});
        assert.ok(await more.evaluate(el => el === document.activeElement));
        await more.click();
        await popup.getByRole("link",{name:"Store Sections"}).click();
        await testPage("store-sections","Store Sections");
        await resize(360);
        for (const [key, name, add, input, next] of [
            ["store-sections", "Store Sections", "[data-store-section-master-add-shortcut]",
                "#storeSectionMasterInlineCreateName", "Cuisine Categories"],
            ["cuisine-categories", "Cuisine Categories", "[data-cuisine-category-master-add-shortcut]",
                "[data-cuisine-category-master-create-name]", "Types"],
            ["types", "Types", "[data-type-master-add-button]", "[data-type-master-create-name]", "Units"],
        ]) {
            await testPage(key, name);
            await page.locator(add).first().click();
            await page.locator(input).fill("Unsaved name");
            const confirm = page.waitForEvent("dialog").then(async dialog => {
                assert.equal(dialog.type(), "beforeunload");
                await dialog.dismiss();
            });
            await picker.selectOption({label: next});
            await confirm;
            assert.equal(await picker.locator("option:checked").textContent(), name);
            assert.equal(await page.locator(input).inputValue(), "Unsaved name");
            await page.locator(input).fill("");
            await picker.selectOption({label: next});
        }
        await testPage("units","Units");
        await menu.click();
        await returnToSettings(page.locator('[data-settings-section="security"]'), "settingsSecurityPanel", "security");
        await resize(1920);
        await entry.click();
        await testPage("units", "Units");
        await returnToSettings(page.locator('#masterSettingsNav [data-settings-section="rules-automation"]'), "rulesCard", "rules-automation");
        await page.locator("#rulesCard .dp-private").waitFor();
        await entry.click();
        await testPage("units", "Units");
        await returnToSettings(page.locator('[data-settings-section="family-members"]'), "settingsFamilyMembersPanel", "family-members");
        await entry.click();
        await testPage("units", "Units");
        await returnToSettings(page.locator('[data-settings-section="display"]'), "settingsDisplayPanel", "display");
        for (const [key, id] of [["keyboard-shortcuts","settingsKeyboardShortcutsPanel"],["language","settingsLanguagePanel"]]) {
            await entry.click();
            await testPage("units", "Units");
            assert.equal(await page.locator('[data-profile-menu-panel] [href$="#'+id+'"]').first().getAttribute("href"), "/#"+id);
            await returnToSettings(page.locator('[data-settings-section="'+key+'"]'), id, key);
        }
        await page.locator('[data-app-sidebar] [data-app-nav-action="home"]').click();
        await page.locator("[data-app-home-dashboard]").waitFor();
        assert.ok(await page.locator("[data-settings-workspace]").isHidden());
        await resize(360);
        await page.goto(base + "/admin/master-data/ingredients?search=Tomato");
        await testPage("ingredients?search=Tomato","Ingredient");
        await page.reload();
        await testPage("ingredients?search=Tomato","Ingredient");
        await page.goto(base + "/admin/master-data/health-conditions");
        await page.goto(base + "/#settingsWorkspaceSection");
        const owner = () => page.locator("#masterDataShortcuts").getAttribute("data-owner");
        const adminKey = await owner();
        assert.equal(await entry.getAttribute("href"), "/admin/master-data/health-conditions");
        await context.addCookies([userB]);
        await page.reload();
        const userKey = await owner();
        assert.notEqual(adminKey, userKey);
        assert.equal(await entry.getAttribute("href"), "/admin/master-data/ingredients");
        for (const value of ["health_conditions", "https://example.com/"]) {
            await page.evaluate(([key, value]) => localStorage.setItem("aiPantry.masterData." + key, value), [userKey, value]);
            await page.reload();
            assert.equal(await entry.getAttribute("href"), "/admin/master-data/ingredients");
        }
        assert.deepEqual(await page.evaluate(() => window.masterDataPageResults("health conditions")), []);
        await entry.click();
        await testPage("ingredients", "Ingredient");
        assert.equal(await picker.locator("option").count(),8);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("error");
        console.error(errors, error);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
