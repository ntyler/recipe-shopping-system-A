const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:1000}, reducedMotion:"reduce", locale:"es-ES"});
    const errors = [];
    page.setDefaultTimeout(6000);
    const shot = async name => {
        if (screens) await page.screenshot({path:screens+"/"+name+".png", animations:"disabled"});
    };
    try {
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url:base}]);
        let fail = false;
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (fail && pathname === "/account/preferences") return route.fulfill({status:503, json:{error:"Try again."}});
            return route.continue();
        });
        const panel = id => page.locator("#settings" + id + "Panel");
        const side = id => page.locator('[data-settings-nav-button][aria-controls="settings' + id + 'Panel"]');
        const profile = async id => {
            await page.locator("[data-profile-menu-trigger]:visible").first().click();
            await page.locator('[data-profile-menu-panel] [href="#settings' + id + 'Panel"]:visible').first().click();
            await panel(id).waitFor();
            assert.equal(await side(id).getAttribute("aria-current"), "page");
            assert.equal(new URL(page.url()).hash, "#settings" + id + "Panel");
            assert.equal(await page.title(), await panel(id).locator("h3").first().textContent() + " · AI Pantry");
        };
        const language = panel("Language");
        const keys = panel("KeyboardShortcuts");
        await page.goto(base + "/#settingsDisplayPanel");
        await panel("Display").waitFor();
        assert.equal(await panel("Display").locator('[data-app-theme-choice]').count(), 3);
        const badgeToggle = panel("Display").locator("[data-recipe-badge-toggle]");
        assert.ok(await badgeToggle.isChecked());
        await page.evaluate(() => {
            localStorage.setItem("ai-pantry.hide-ai-inferred-recipe-badges." + document.body.dataset.userId, "0");
            localStorage.setItem("ai-pantry-public-theme", "dark");
        });
        await page.reload();
        await panel("Display").locator("[data-recipe-badge-toggle]:enabled").waitFor();
        assert.ok(!await badgeToggle.isChecked());
        const stored = await page.request.get(base + "/account/preferences");
        const imported = (await stored.json()).preferences;
        assert.equal(imported.hide_ai_inferred_recipe_badges, false);
        assert.equal(imported.appearance, "dark");
        assert.equal(imported.revision, 1);
        await profile("KeyboardShortcuts");
        await page.mouse.move(10,200);
        await shot("shortcuts");
        await profile("Language");
        await page.mouse.move(10,200);
        await page.goBack();
        await keys.waitFor();
        await page.goForward();
        await language.waitFor();
        await page.reload();
        await language.waitFor();
        assert.equal(await page.locator("html").getAttribute("lang"),"en-US");
        const select = name => language.locator("select[name="+name+"]");
        const sample = name => language.locator("[data-sample="+name+"]");
        const save = language.getByRole("button", {name:"Save changes"});
        assert.equal(await sample("number").textContent(),"12.345,67");
        await select("date").selectOption("YYYY-MM-DD");
        await select("language").selectOption("en-US");
        await select("time").selectOption("24");
        await select("numbers").selectOption("language");
        assert.match(await sample("date").textContent(), /^\d{4}-\d{2}-\d{2}$/);
        assert.match(await sample("time").textContent(), /^\d\d:\d\d$/);
        assert.equal(await sample("number").textContent(),"12,345.67");
        await shot("language");
        fail = true;
        await save.click();
        await language.getByText("Try again.").waitFor();
        fail = false;
        await save.click();
        await language.getByText("Changes saved.").waitFor();
        await page.reload();
        await language.waitFor();
        assert.equal(await select("date").inputValue(), "YYYY-MM-DD");
        assert.match(await page.evaluate(() => formatJobActivityDateTime("2026-07-21T18:35:00Z")), /^2026-07-\d\d, \d\d:\d\d$/);
        await page.click("#restoreLanguage");
        assert.equal(await select("date").inputValue(),"system");
        await save.click();
        await language.getByText("Changes saved.").waitFor();
        await side("ScreenPreview").click();
        await page.click("#openScreenPreview");
        await page.locator("#screenSettingsCard").waitFor();
        await page.click("#screenSettingsCard .screen-settings-close");
        await panel("ScreenPreview").waitFor();
        await page.keyboard.press("Shift+/");
        await keys.waitFor();
        const filter = keys.locator("#filterShortcuts");
        await filter.fill("pantry item");
        assert.equal(await keys.locator(".pref-row:visible").count(), 1);
        await page.keyboard.press("Control+k");
        assert(await filter.evaluate(el => el === document.activeElement));
        await filter.fill("");
        await page.click('[data-edit="home"]');
        const dialog = page.locator("#shortcutDialog");
        await page.keyboard.press("Control+k");
        await dialog.getByText(/Already used/).waitFor();
        await page.keyboard.press("Control+s");
        await dialog.getByText(/reserved/).waitFor();
        await page.keyboard.press("a");
        assert(await page.isDisabled("#saveShortcut"));
        await page.keyboard.press("Alt+h");
        await shot("edit-shortcut");
        await page.click("#saveShortcut");
        await dialog.waitFor({state:"hidden"});
        await page.reload();
        await keys.waitFor();
        await page.keyboard.press("Alt+h");
        await page.locator("[data-app-home-dashboard]:visible").waitFor();
        await page.keyboard.press("Shift+/");
        await keys.waitFor();
        await page.keyboard.press("Control+k");
        assert(await page.evaluate(() => document.activeElement.matches("[data-app-global-search]")));
        await page.getByRole("button", {name:"Reset shortcut for Home"}).click();
        await page.click("#saveShortcut");
        await dialog.waitFor({state:"hidden"});
        await page.click('[data-edit="search"]');
        await page.click("#removeShortcut");
        await page.click("#saveShortcut");
        await dialog.waitFor({state:"hidden"});
        assert.equal(await page.locator(".app-global-search-shortcut:visible").count(),0);
        await page.click('[data-edit="search"]');
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        await page.getByRole("button", {name:"Reset shortcut for Search AI Pantry"}).click();
        await page.click("#saveShortcut");
        await dialog.waitFor({state:"hidden"});
        await page.click("#shortcutsEnabled");
        await keys.getByRole("status").filter({hasText:"Changes saved."}).waitFor();
        await page.keyboard.press("Control+k");
        assert(!await page.evaluate(() => document.activeElement.matches("[data-app-global-search]")));
        await page.click("#restoreShortcuts");
        await page.click("#saveShortcut");
        await dialog.waitFor({state:"hidden"});
        assert(await page.isChecked("#shortcutsEnabled"));
        await page.keyboard.press("Meta+k");
        assert(await page.evaluate(() => document.activeElement.matches("[data-app-global-search]")));
        await page.reload();
        await keys.waitFor();
        assert.equal(await keys.locator("h4").first().textContent(), "General");

        for (const width of [1920,1440,1024,768,430,390,375,320]) {
            await page.setViewportSize({width,height:width > 800 ? 1080 : 844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                for (const id of ["KeyboardShortcuts","Language"]) {
                    await page.evaluate(id => location.hash = "settings"+id+"Panel",id);
                    await panel(id).waitFor();
                    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
                    const overflow = await panel(id).evaluate(el => [el, ...el.querySelectorAll(".pref-row, .pref-fields, .pref-actions, .pref-sample")]
                        .filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.className));
                    assert.deepEqual(overflow,[], id+" "+theme+" "+width+" "+overflow);
                    assert(await panel(id).evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1));
                    if (id === "KeyboardShortcuts") {
                        const toggle = await page.locator("#shortcutsEnabled").boundingBox();
                        assert(toggle.width > toggle.height);
                        assert(await page.locator("#shortcutsEnabled").evaluate(el => {
                            const on = getComputedStyle(el).backgroundColor;
                            if (!el.checked) return false;
                            el.checked = false;
                            const off = getComputedStyle(el).backgroundColor;
                            el.checked = true;
                            return on !== off;
                        }));
                    }
                    if ([320,390,768,1024,1440,1920].includes(width)) await shot(id+"-"+theme+"-"+width);
                }
            }
        }
        await page.click("[data-settings-back]");
        await side("KeyboardShortcuts").click();
        await keys.waitFor();
        await page.click('[data-edit="search"]');
        assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth));
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        await page.click("[data-settings-back]");
        await side("Language").click();
        await language.waitFor();
        await select("time").selectOption("12");
        await save.scrollIntoViewIfNeeded();
        await save.click();
        await language.getByText("Changes saved.").waitFor();
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        console.error(errors, page.url(), error);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
