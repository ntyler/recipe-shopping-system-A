const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [];
    let testRequested = false;
    const open = async (permission, width) => {
        const page = await browser.newPage({timezoneId:width > 500 ? "America/New_York" : "America/Chicago", viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.addInitScript(permission => {
            window.Notification = {permission, requestPermission() { throw Error("Unexpected permission prompt"); }};
        }, permission);
        await page.route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin === "https://www.gstatic.com" && pathname.includes("firebasejs/")) {
                const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                    "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                    "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                    "sendEmailVerification", "signInWithPopup", "GoogleAuthProvider", "signOut"];
                return route.fulfill({contentType:"text/javascript", body:names.map(n =>
                    "export function " + n + "(){return {}}").join("\n")});
            }
            if (origin !== base) return route.fulfill({body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/account/notifications/test" && req.method() === "POST" && testRequested) {
                testRequested = false;
                return route.fulfill({json:{success:true}});
            }
            if (pathname.startsWith("/account/notifications/")) {
                errors.push("Unexpected device action " + pathname);
                return route.abort();
            }
            if (pathname === "/account/notifications" && req.method() === "POST") writes.push(req.postDataJSON());
            return route.continue();
        });
        await page.goto(base + "/#settingsNotificationsPanel");
        await page.locator("[data-notifications-bound]").waitFor();
        return page;
    };
    const option = (page, name) => page.locator('[data-notification-preference="' + name + '"]');
    const saved = page => page.locator('[data-notifications-bound][aria-busy="false"]').waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    try {
        const desktop = await open("default", 1440);
        const phone = await open("denied", 390);
        assert.equal(await option(desktop, "weekly_spending").isChecked(), false);
        await desktop.locator('[data-weekly-preview]').click();
        await desktop.locator('[data-weekly-message]').filter({hasText:"No monthly grocery budget"}).waitFor();
        assert.equal(writes.length, 0);
        await desktop.locator('[data-weekly-preview]').click();
        assert.equal(await option(desktop, "monthly_spending").isChecked(), false);
        await desktop.locator('[data-monthly-preview]').click();
        await desktop.locator('[data-monthly-message]').filter({hasText:"No overall grocery budget"}).waitFor();
        assert.equal(writes.length, 0);
        await desktop.locator('[data-monthly-preview]').click();
        await option(desktop, "monthly_spending").check();
        await saved(desktop);
        assert.equal(await desktop.locator('[data-monthly-hour]').inputValue(), "9");
        await desktop.locator('[data-monthly-hour]').selectOption("15");
        await saved(desktop);
        await refresh(phone);
        await phone.locator('[data-monthly-local]').waitFor();
        await phone.waitForFunction(() => document.querySelector("[data-monthly-hour]").value === "15");
        assert.equal(await phone.locator('[data-monthly-zone]').innerText(), "America/New York");
        assert.ok(await phone.locator('.monthly-push').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        assert.equal(await option(phone, "weekly_spending").isChecked(), false);
        await option(desktop, "weekly_spending").check();
        await saved(desktop);
        assert.equal(await desktop.locator('[data-weekly-day]').inputValue(), '6');
        assert.equal(await desktop.locator('[data-weekly-hour]').inputValue(), '18');
        await desktop.locator('[data-weekly-day]').selectOption("2");
        await saved(desktop);
        await desktop.locator('[data-weekly-hour]').selectOption("9");
        await saved(desktop);
        await refresh(phone);
        await phone.locator('[data-weekly-local]').waitFor();
        await phone.waitForFunction(() => document.querySelector('[data-weekly-hour]').value === '9');
        assert.equal(await phone.locator('[data-weekly-day]').inputValue(), '2');
        assert.equal(await phone.locator('[data-weekly-zone]').innerText(), 'America/New York');
        await phone.locator('[data-weekly-local]').click();
        await saved(phone);
        assert.equal(await phone.locator('[data-weekly-zone]').innerText(), 'America/Chicago');
        assert.equal(await phone.locator('[data-weekly-local]').isVisible(), false);
        assert.ok(await phone.locator('.weekly-push').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        assert.equal(await option(desktop, "budget_alerts").isChecked(), false);
        await option(desktop, "budget_alerts").check();
        await saved(desktop);
        await refresh(phone);
        await phone.locator('[data-notification-preference="budget_alerts"]:checked').waitFor();
        for (const page of [desktop, phone]) {
            await page.locator('[data-phone-setup] summary').click();
            await page.locator('[data-phone-code]').waitFor();
            assert.ok(await page.locator('[data-phone-code]').evaluate(img => img.naturalWidth > 0));
            assert.ok(await page.locator('.budget-push').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            const topic = await page.locator('[data-phone-topic]').textContent();
            assert.match(topic, /^shopping-user-/);
            await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {
                value: {writeText: async text => { window.copiedTopic = text; }}
            }));
            await page.locator("[data-phone-copy]").click();
            assert.equal(await page.evaluate(() => window.copiedTopic), topic);
            testRequested = true;
            await page.locator("[data-phone-test]").click();
            await page.getByText("Notification sent successfully").waitFor();
            assert.equal(testRequested, false);
            await page.locator('[data-phone-setup] summary').click();
            await page.locator('[data-phone-code]').waitFor({state:"hidden"});
        }
        await option(desktop, "recipe_import_complete").uncheck();
        await saved(desktop);
        // Save from an older page before it has seen the desktop's change.
        await option(phone, "shopping_list_updated").uncheck();
        await saved(phone);
        assert.equal(await option(phone, "recipe_import_complete").isChecked(), false);
        await refresh(desktop);
        await desktop.locator('[data-notification-preference="shopping_list_updated"]:not(:checked)').waitFor();
        await desktop.locator("[data-push-notifications-disable]").click();
        await saved(desktop);
        await refresh(phone);
        await phone.locator("[data-push-notifications-enable]").click();
        await saved(phone);
        await refresh(desktop);
        await desktop.locator("[data-push-notifications-disable]").waitFor();
        await desktop.locator("[data-push-browser-enable]").waitFor();
        assert.ok(await phone.locator("[data-push-browser-enable]").isHidden());
        assert.match(await phone.locator("[data-browser-permission]").innerText(), /blocked/);
        await phone.reload();
        await phone.locator("[data-notifications-bound]").waitFor();
        assert.equal(await option(phone, "shopping_list_updated").isChecked(), false);
        assert.equal(await option(phone, "recipe_import_complete").isChecked(), false);
        assert.equal(await option(phone, "weekly_spending").isChecked(), true);
        assert.equal(await option(phone, "monthly_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-monthly-hour]").inputValue(), "15");
        assert.equal(await phone.locator("[data-monthly-zone]").innerText(), "America/New York");
        assert.deepEqual(writes, [
            {preferences: {monthly_spending: true}, monthly_spending_schedule:{hour:9,timezone:"America/New_York"}},
            {monthly_spending_schedule:{hour:15,timezone:"America/New_York"}},
            {preferences: {weekly_spending: true}, weekly_spending_schedule:{weekday:6,hour:18,timezone:"America/New_York"}},
            {weekly_spending_schedule:{weekday:2,hour:18,timezone:"America/New_York"}},
            {weekly_spending_schedule:{weekday:2,hour:9,timezone:"America/New_York"}},
            {weekly_spending_schedule:{weekday:2,hour:9,timezone:"America/Chicago"}},
            {preferences: {budget_alerts: true}},
            {preferences: {recipe_import_complete: false}}, {preferences: {shopping_list_updated: false}},
            {enabled: false}, {enabled: true},
        ]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
