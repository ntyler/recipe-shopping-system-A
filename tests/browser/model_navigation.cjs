const { chromium } = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { screens } = JSON.parse(fs.readFileSync(0, "utf8"));
(async () => {
    const base = process.argv[2], errors = [], writes = [];
    const browser = await chromium.launch({ channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome" });
    try {
        const page = await browser.newPage({
            viewport: {width:1920, height:1050}, hasTouch:true, colorScheme:"dark", reducedMotion:"reduce",
        });
        page.setDefaultTimeout(6000);
        page.on("pageerror", e => errors.push(e.message));
        page.on("console", m => { if (["warning","error"].includes(m.type())) errors.push(m.location().url + " " + m.text().slice(0,160)); });
        await page.route("**/*", route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            if (pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (origin !== base) return route.fulfill({status:200,body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (request.method() !== "GET" && pathname !== "/account/preferences") {
                if (pathname.includes("model") || pathname.includes("openai") || pathname.includes("admin-support") || pathname.includes("cloudflare_unlinked") || pathname.includes("test-local")) writes.push(pathname);
                return route.fulfill({json:{ok:true}});
            }
            return route.continue();
        });
        const shot = async name => {
            if (!screens) return;
            fs.mkdirSync(screens, {recursive:true});
            await page.screenshot({path:screens+"/model-nav-"+name+".png", animations:"disabled"});
        };
        const modelUrl = base + "/?account_panel=chatgpt_models#chatGptModelsSection";
        const panel = page.locator("#chatGptModelsSection");
        const settings = page.locator(".settings-category-button[data-model-nav]");
        const menu = page.locator("[data-profile-menu-panel]");
        const trigger = page.locator("[data-profile-menu-trigger]");
        const item = menu.locator("[data-model-nav]");
        const badges = page.locator("[data-model-badge]");
        const tip = page.locator("#modelNavigationHealth");
        const pauseForMenu = async () => {
            await page.mouse.move(0,0);
            await trigger.focus();
            await page.keyboard.press("ArrowDown");
            await menu.waitFor();
            const admin = menu.locator("[data-profile-admin]");
            assert.equal(await admin.getAttribute("aria-expanded"), "false");
            assert.ok(await item.isHidden());
            await page.keyboard.press("End");
            await page.keyboard.press("ArrowUp");
            assert.ok(await admin.evaluate(el => el === document.activeElement));
            await page.keyboard.press("Enter");
            await item.waitFor();
            assert.equal(await admin.getAttribute("aria-expanded"), "true");
        };
        const confirmPanel = async () => {
            await panel.waitFor();
            assert.equal(page.url(), modelUrl);
            assert.equal(await panel.count(), 1);
            assert.equal(await settings.getAttribute("aria-current"), "page");
            assert.equal(await item.getAttribute("aria-current"), "page");
            assert.equal(await menu.isVisible(), false);
            assert.equal(await page.locator("#settingsProfilePanel").isVisible(), false);
            assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        };

        await page.goto(base + "/start-nav-test");
        await settings.waitFor();
        assert.equal(await badges.count(), 2);
        const issues = await panel.locator("[data-filter=Issues] b").textContent();
        assert.ok(Number(issues) > 0);
        assert.deepEqual(await badges.allTextContents(), [issues, issues]);
        assert.equal(await badges.first().getAttribute("data-severity"), "critical");
        await shot("settings");
        await settings.locator("[data-model-badge]").hover();
        await tip.waitFor();
        assert.match(await tip.innerText(), /retired/i);
        await shot("health");
        await settings.click();
        await confirmPanel();
        await page.mouse.move(0,0);
        await shot("from-settings");
        await settings.click();
        await confirmPanel();
        await page.reload();
        await confirmPanel();
        await page.goBack();
        await page.locator("#settingsProfilePanel").waitFor();
        assert.ok(!page.url().includes("account_panel="));
        await page.goForward();
        await confirmPanel();
        await panel.locator("[data-chatgpt-models-close]").click();
        await page.locator("#settingsProfilePanel").waitFor();
        assert.ok(!page.url().includes("account_panel="));
        await pauseForMenu();
        await shot("profile");
        await page.keyboard.press("End");
        await page.keyboard.press("ArrowUp");
        await page.keyboard.press("ArrowUp");
        assert.ok(await item.evaluate(el => document.activeElement === el));
        await tip.waitFor();
        await page.keyboard.press("Enter");
        await confirmPanel();
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await shot("from-profile-light");
        await pauseForMenu();
        await item.click();
        await confirmPanel();

        const choice = panel.locator("[data-key=OPENAI_STEP_IMAGE_MODEL]");
        await choice.selectOption("gpt-image-2.6-flare");
        assert.notEqual(await panel.locator("[data-filter=Issues] b").textContent(), issues);
        assert.deepEqual(await badges.allTextContents(), [issues, issues]);
        await page.locator('[data-settings-section="security"]').click();
        await page.locator("#settingsSecurityPanel").waitFor();
        assert.equal(await panel.isVisible(),false);
        assert.ok(!page.url().includes("account_panel="));
        await page.goBack();
        await confirmPanel();
        assert.equal(await choice.inputValue(), "gpt-image-2.6-flare");
        await page.goForward();
        await page.locator("#settingsSecurityPanel").waitFor();
        await pauseForMenu();
        await menu.getByText("My Profile", {exact:true}).click();
        await page.locator(".user-account-menu summary").click();
        await page.locator(".user-account-menu [data-model-nav]").click();
        await confirmPanel();
        assert.equal(await choice.inputValue(), "gpt-image-2.6-flare");
        await panel.locator("[data-undo]").first().click();

        await page.goto(base + "/?account_panel=chatgpt_models#settingsDisplayPanel");
        await page.locator("#settingsDisplayPanel").waitFor();
        assert.ok(!page.url().includes("account_panel="));
        await page.goto(base + "/?account_panel=chatgpt_models");
        await confirmPanel();
        await page.goto(base + "/#chatGptModelsSection");
        await confirmPanel();
        assert.equal(await page.locator("#adminSupportContent[data-lazy-loaded='1']").count(), 0);
        await pauseForMenu();
        await menu.getByText("System Maintenance", {exact:true}).click();
        const support = page.locator('[data-settings-panel="admin-support"]');
        const supportEntry = page.locator('[data-settings-nav-button][data-settings-section="admin-support"]');
        const record = support.locator('[data-tool="overview"]');
        await record.waitFor();
        assert.equal(await supportEntry.getAttribute("aria-current"), "page");
        assert.equal(await page.locator("#userAccountSection #adminSupportSection").count(), 0);
        assert.equal(new URL(page.url()).hash, "#adminSupportSection");
        assert.ok(!page.url().includes("account_panel="));
        assert.equal(await page.title(), "System Maintenance · AI Pantry");
        assert.equal(await support.locator("[data-device-status-filter], [name=target_user_id]").count(), 0);
        await support.getByRole("button", {name:"User Management"}).click();
        const directory = page.locator("#settingsUserManagementPanel");
        await directory.locator("[data-view=devices]").click();
        await directory.locator("[data-device-refine]").click();
        await directory.locator("[data-device-status-activity-filter]").selectOption("inactive");
        await directory.locator("[data-device-status-empty]").waitFor();
        await directory.locator("[data-reset-devices]").click();
        await directory.locator("[data-device-status-row]").waitFor();
        await directory.locator("[data-device-expand]").click();
        await directory.locator(".um-device-details").waitFor();
        await shot("devices");
        await supportEntry.click();
        await record.waitFor();
        await page.goto(base + "/#userAccountSection");
        await page.locator("[data-account-menu] summary").click();
        await page.locator('[data-account-menu] [aria-controls="adminSupportSection"]').click();
        await record.waitFor();
        assert.ok(await page.locator("#userAccountSection").isHidden());
        await page.reload();
        await record.waitFor();
        for (const [width,theme] of [[1920,"dark"],[1440,"dark"],[1024,"light"],[390,"dark"],[320,"light"]]) {
            await page.setViewportSize({width,height:900});
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode),theme);
            await record.waitFor();
            await shot("maintenance-" + width);
            for (const key of ["pdf","images","guests","log","overview"]) {
                await support.locator(".um-tabs [data-open-tool=" + key + "]").click();
                await support.locator("[data-tool=" + key + "]").waitFor();
                assert.ok(await support.evaluate(el => el.scrollWidth <= el.clientWidth+1), key + " width " + width);
                if (key === "guests") {
                    assert.equal(await support.locator(".um-summary [data-open-tool=guests] strong").innerText(), "Blocked");
                    const guestPanel = await support.locator("[data-tool=guests]").innerText();
                    assert.match(guestPanel, /Expired guests\s+1/);
                    assert.match(guestPanel, /guest database tables/);
                    assert.equal(await support.locator("form[action*=delete-expired-guest-demos]").count(), 0);
                }
                if (width === 390 || width === 1440) await shot(key + "-" + width);
            }
        }
        await page.locator("[data-settings-back]").tap();
        await supportEntry.tap();
        await record.waitFor();
        const refresh = support.locator("[data-refresh]");
        await refresh.tap();
        await support.locator("[data-refresh]:enabled").waitFor();
        await record.waitFor();
        await support.locator(".um-summary [data-open-tool=pdf]").tap();
        await support.getByRole("button", {name:"Check Unlinked PDFs",exact:true}).tap();
        await support.getByText("fixture.pdf", {exact:true}).waitFor();
        await support.locator("[data-cloudflare-unlinked-pdf-select-all]").check();
        const remove = support.getByRole("button", {name:"Delete Selected Unlinked PDFs"});
        assert.ok(await remove.isEnabled());
        page.once("dialog", dialog => dialog.dismiss());
        await remove.tap();
        assert.ok(await support.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await support.locator(".um-tabs [data-open-tool=log]").tap();
        await support.getByText("Unlinked PDF scan", {exact:true}).waitFor();
        await support.locator(".um-tabs [data-open-tool=pdf]").tap();
        assert.ok(await remove.isEnabled());
        await support.locator(".pdf-orphan-table").scrollIntoViewIfNeeded();
        await shot("pdf-results-mobile");
        await page.locator("[data-settings-back]").tap();
        await page.locator("[data-settings-nav-button][data-settings-section=user-management]").tap();
        await directory.locator("[data-view=devices]").tap();
        await directory.locator("[data-device-expand]").tap();
        assert.ok(await directory.evaluate(el => el.scrollWidth <= el.clientWidth+1), "Device status width");
        await shot("devices-mobile");

        await page.setViewportSize({width:390,height:844});
        await page.goto(base + "/#settingsWorkspaceSection");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await settings.evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("mobile-settings");
        await settings.locator("[data-model-badge]").tap();
        await tip.waitFor();
        assert.ok(!await panel.isVisible());
        await settings.tap();
        await confirmPanel();
        await shot("mobile-dashboard");
        await panel.locator("[data-chatgpt-models-close]").tap();
        await settings.waitFor();
        assert.ok(await settings.evaluate(el => {
            const rect = el.getBoundingClientRect();
            return document.activeElement === el && el.contains(document.elementFromPoint(
                rect.left + rect.width / 2, rect.top + rect.height / 2));
        }));
        await settings.tap();
        await confirmPanel();
        await trigger.tap();
        await menu.locator("[data-profile-admin]").tap();
        await menu.evaluate(el => { el.scrollTop = el.scrollHeight; });
        const bounds = await menu.boundingBox();
        assert.ok(bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= 390 &&
            bounds.y + bounds.height <= 844, JSON.stringify(bounds));
        await shot("mobile-profile");
        await item.locator("[data-model-badge]").tap();
        await tip.waitFor();
        const box = await tip.boundingBox();
        assert.ok(box.x >= 0 && box.x+box.width <= 390 && box.y >= 0 && box.y+box.height <= 844);
        await item.tap();
        await confirmPanel();

        for (const [width,height] of [[320,700],[820,1024],[1366,768]]) {
            await page.setViewportSize({width,height});
            await confirmPanel();
            if (width === 820) await shot("tablet");
            await trigger.tap();
            await menu.locator("[data-profile-admin]").tap();
            await menu.evaluate(el => { el.scrollTop = el.scrollHeight; });
            assert.ok(await menu.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert.ok(await menu.getByRole("menuitem").evaluateAll(items =>
                items.every(el => el.getBoundingClientRect().height >= 44)
            ), "Profile menu touch targets at " + width);
            assert.ok(await menu.getByRole("menuitem", {name:"Sign Out"}).evaluate(el => {
                const {left, top, width, height} = el.getBoundingClientRect();
                return el.contains(document.elementFromPoint(left + width / 2, top + height / 2));
            }), "Sign Out reachable below Administration at " + width);
            await item.tap();
            await confirmPanel();
        }
        const publish = counts => page.evaluate(data => window.modelNavigation.update(
            data, new Date(Date.now()+60000).toISOString()), counts);
        await publish({Issues:1, Deprecated:1});
        assert.equal(await badges.first().getAttribute("data-severity"), "warning");
        await publish({Issues:0});
        assert.ok(await badges.evaluateAll(nodes => nodes.every(el => el.hidden)));
        await publish(null);
        assert.deepEqual(await badges.allTextContents(), ["?", "?"]);
        console.log(JSON.stringify({errors,writes}));
    } finally { await browser.close(); }
})().catch(error => {console.error(error);process.exitCode=1;});
