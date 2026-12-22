const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({
            viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, reducedMotion: "reduce",
        });
        const errors = [];
        const documents = [];
        page.setDefaultTimeout(8000);
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
            if (["/terms", "/privacy"].includes(pathname)) documents.push(pathname);
            return route.continue();
        });
        const workspace = page.locator("#settingsWorkspaceSection");
        const menu = workspace.locator(".settings-workspace-nav");
        const back = workspace.locator("[data-settings-back]");
        const region = page.locator("[data-app-content]");
        const entry = key => menu.locator('[data-settings-section="' + key + '"]');
        const panel = key => workspace.locator('[data-settings-panel="' + key + '"]');
        const frames = () => page.evaluate(() => new Promise(resolve =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
        const expectSection = async key => {
            await panel(key).waitFor();
            await frames();
            assert.equal(await workspace.locator("[data-settings-panel]:visible").count(), 1);
            assert.equal(await entry(key).getAttribute("aria-current"), "page");
            assert.equal(await page.locator("#userAccountSection:visible,[data-app-home-dashboard]:visible").count(), 0);
            const phone = page.viewportSize().width <= 900;
            assert.equal(await menu.isVisible(), !phone);
            assert.equal(await back.isVisible(), phone);
            assert.ok(await region.evaluate(e => e.scrollWidth <= e.clientWidth + 1), key + " overflow");
        };
        const open = async key => {
            await entry(key).click();
            await expectSection(key);
        };
        const returnToMenu = async () => {
            await back.tap();
            await menu.waitFor();
            await frames();
            assert.equal(await workspace.locator("[data-settings-panel]:visible").count(), 0);
        };

        await page.goto(base + "/#settingsWorkspaceSection");
        await menu.waitFor();
        assert.equal(await entry("chatgpt_models").count(), 0);
        assert.equal(await panel("profile").isVisible(), false);
        await open("security");
        assert.ok(await panel("security").locator("#accountTwoFactorPanel [data-two-factor-return-form]").isVisible());
        await page.goBack();
        await menu.waitFor();
        await page.goForward();
        await expectSection("security");
        await panel("security").locator("[data-settings-password]").tap();
        await expectSection("profile");
        const form = panel("profile").locator("#userProfileEditForm");
        assert.ok(await form.locator("input[name=password]").evaluate(e => document.activeElement === e));
        await form.locator("input[name=first_name]").fill("Draft");
        await returnToMenu();
        await open("communications");
        assert.ok(await panel("communications").locator("#accountPushNotificationsPanel").isVisible());
        await panel("communications").locator('[aria-controls="feedbackSupportSection"]').click();
        await panel("communications").locator("#feedbackSupportSection").waitFor();
        assert.ok(await panel("communications").locator("#accountPushNotificationsPanel").isHidden());
        await panel("communications").locator("[data-feedback-support-close]").click();
        await panel("communications").locator("#accountPushNotificationsPanel").waitFor();
        await returnToMenu();
        await open("profile");
        await panel("profile").locator(".settings-panel-action").tap();
        assert.equal(await form.locator("input[name=first_name]").inputValue(), "Draft");
        page.once("dialog", dialog => dialog.accept());
        await form.locator("[data-user-profile-close]").tap();
        await form.waitFor({state: "hidden"});
        assert.notEqual(await form.locator("input[name=first_name]").inputValue(), "Draft");
        await returnToMenu();

        await region.evaluate(e => { e.scrollTop = e.scrollHeight; });
        await frames();
        const position = await region.evaluate(e => e.scrollTop);
        assert.ok(position > 0);
        const row = await entry("danger-zone").boundingBox();
        assert.ok(row.y + row.height < (await page.locator(".app-mobile-bottom-nav").boundingBox()).y);
        await open("danger-zone");
        assert.ok(await panel("danger-zone").locator("#accountDeletePanel form").isVisible());
        assert.equal(await workspace.locator("[data-firebase-account-delete-confirm-form]").count(), 0);
        await returnToMenu();
        assert.ok(Math.abs(await region.evaluate(e => e.scrollTop) - position) <= 1);
        assert.deepEqual(documents, []);
        for (const key of ["terms", "privacy-policy", "terms"]) {
            await open(key);
            const toc = panel(key).locator(".public-legal-toc a").first();
            await toc.click();
            assert.ok(await page.evaluate(() => document.activeElement.matches(".public-legal-article [id]")));
            await returnToMenu();
        }
        assert.deepEqual(documents, ["/terms", "/privacy"]);
        await open("family-members");
        assert.equal(new URL(page.url()).pathname, "/settings/family-members");
        await page.reload();
        await expectSection("family-members");
        await returnToMenu();

        for (const width of [320, 375, 390, 393, 414, 430, 768, 1024, 1440, 1920]) {
            await page.setViewportSize({width, height: 800});
            for (const theme of ["dark", "light"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                await open("security");
                if (width <= 900) await returnToMenu();
                await open("sessions");
                assert.ok(await panel("sessions").locator("[data-firebase-sign-out-form]").isVisible());
                if (width <= 900) await returnToMenu();
                else assert.ok((await menu.boundingBox()).x < (await panel("sessions").boundingBox()).x);
            }
        }
        await page.goto(base + "/?account_panel=two_factor#accountTwoFactorPanel");
        await expectSection("security");
        await open("communications");
        assert.equal(new URL(page.url()).search, "");
        await page.reload();
        await expectSection("communications");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
