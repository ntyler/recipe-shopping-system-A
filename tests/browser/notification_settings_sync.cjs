const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [], customTests = [];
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
            if (pathname === "/account/notifications/summary-failure-email/history" && req.method() === "GET") return route.continue();
            if (pathname === "/account/notifications/summary-phone-failure-email/history" && req.method() === "GET") return route.continue();
            if (pathname === "/account/notifications/summary-failure-email/push-history" && req.method() === "GET") return route.continue();
            if (pathname === "/account/notifications/summary-failure-email/test-push" && req.method() === "POST") {
                assert.deepEqual(req.postDataJSON(), {});
                return route.continue();
            }
            if (["/account/notifications/summary-failure-email/test", "/account/notifications/summary-phone-failure-email/test"].includes(pathname) && req.method() === "POST") {
                assert.deepEqual(req.postDataJSON(), {});
                return route.continue();
            }
            if (pathname === "/account/notifications/custom-preview" && req.method() === "POST") return route.continue();
            if (pathname === "/account/notifications/custom-test" && req.method() === "POST") {
                customTests.push(req.postDataJSON());
                return route.continue();
            }
            if (pathname === "/account/notifications/custom-history" && req.method() === "GET") return route.continue();
            if (pathname === "/account/notifications/custom-history/resend" && req.method() === "POST") return route.continue();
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
        for (const [cadence, initialHour, newHour] of [
            ["daily", "20", "19"], ["biweekly", "9", "10"], ["quarterly", "11", "14"], ["semiannual", "12", "16"], ["yearly", "10", "13"],
        ]) {
            const control = (page, name) => page.locator("[data-" + cadence + "-" + name + "]");
            const beforePreview = writes.length;
            const toggle = option(desktop, cadence + "_spending");
            assert.equal(await toggle.isChecked(), false);
            await control(desktop, "preview").click();
            await control(desktop, "message").filter({hasText:"No priced purchases recorded"}).waitFor();
            assert.equal(writes.length, beforePreview);
            await control(desktop, "preview").click();
            await toggle.check();
            await saved(desktop);
            assert.equal(await control(desktop, "hour").inputValue(), initialHour);
            if (cadence === "daily") {
                assert.equal(await control(desktop, "day").count(), 0);
                assert.match(await control(desktop, "schedule").innerText(), /Every day/);
            }
            if (cadence === "biweekly") {
                assert.equal(await control(desktop, "day").inputValue(), "0");
                await control(desktop, "day").selectOption("4");
                await saved(desktop);
                assert.match(await control(desktop, "next").innerText(), /^Next on /);
            }
            await control(desktop, "hour").selectOption(newHour);
            await saved(desktop);
            await refresh(phone);
            await control(phone, "local").waitFor();
            await phone.waitForFunction(([key, hour]) =>
                document.querySelector("[data-" + key + "-hour]").value === hour, [cadence, newHour]);
            assert.equal(await control(phone, "zone").innerText(), "America/New York");
            assert.ok(await control(phone, "push").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        }
        assert.equal(await phone.locator("[data-biweekly-day]").inputValue(), "4");
        assert.equal(await phone.locator("[data-biweekly-next]").innerText(),
                     await desktop.locator("[data-biweekly-next]").innerText());
        assert.equal(await option(phone, "monthly_spending").isChecked(), false);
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
        assert.equal(await option(phone, "summary_failure_email").isChecked(), false);
        const pushHistory = phone.locator("#summaryEmailPushHistory");
        const pushToggle = phone.getByRole("button", {name:"Push history", exact:true});
        await pushToggle.click();
        await pushHistory.getByText(/No pushes recorded/).waitFor();
        const phoneTest = phone.getByRole("button", {name:"Send test push", exact:true});
        await phoneTest.evaluate(button => { button.click(); button.click(); });
        const sent = phone.locator("[data-phone-test-result]");
        await sent.getByText(/accepted the test/).waitFor();
        const pushSample = {
            title:await sent.locator("[data-push-test-title]").innerText(),
            message:await sent.locator("[data-push-test-message]").textContent()
        };
        assert.match(pushSample.title, /^\[Test\]/);
        assert.equal(await phone.locator("[data-email-phone-test]").isDisabled(), true);
        assert.equal(await option(phone, "summary_email_failure_push").isChecked(), false);
        await sent.locator("summary").click();
        await pushHistory.locator("[data-mail-result]").filter({hasText:"Accepted"}).waitFor();
        await pushHistory.locator(".mail-history-entry summary").click();
        assert.equal(await pushHistory.locator("[data-mail-subject]").textContent(), pushSample.title);
        assert.equal(await pushHistory.locator("[data-mail-body]").textContent(), pushSample.message);
        assert.equal(await pushHistory.locator("[data-mail-resend]").count(), 0);
        await pushHistory.locator("[data-mail-status]").selectOption("failed");
        await pushHistory.getByText("No pushes match these filters.").waitFor();
        await pushToggle.click();
        await pushHistory.waitFor({state:"hidden"});
        const history = phone.locator("#summaryEmailHistory");
        await phone.getByRole("button", {name:"Email history", exact:true}).click();
        await history.getByText(/No emails recorded/).waitFor();
        const emailTest = phone.getByRole("button", {name:"Send test email", exact:true});
        await emailTest.evaluate(button => { button.click(); button.click(); });
        await phone.locator("[data-summary-test-status]").filter({hasText:"accepted"}).waitFor();
        const preview = phone.getByText("View sent email", {exact:true});
        await preview.click();
        const sample = {
            subject:await phone.locator("[data-summary-test-subject]").textContent(),
            body:await phone.locator("[data-summary-test-body]").textContent()
        };
        assert.match(sample.subject, /^\[Test\]/);
        assert.equal(await option(phone, "summary_failure_email").isChecked(), false);
        await preview.click();
        await history.locator("[data-mail-result]").filter({hasText:"Accepted"}).waitFor();
        await history.locator("summary").click();
        assert.equal(await history.locator("[data-mail-subject]").textContent(), sample.subject);
        assert.equal(await history.locator("[data-mail-body]").textContent(), sample.body);
        await history.locator("[data-mail-status]").selectOption("failed");
        await history.getByText("No emails match these filters.").waitFor();
        await phone.locator("[data-mail-toggle]").click();
        await history.waitFor({state:"hidden"});
        assert.equal(await option(phone, "summary_email_failure_push").isChecked(), false);
        const followup = "summary_phone_failure_email";
        assert.equal(await option(phone, followup).isChecked(), false);
        const followupHistory = phone.locator("#phoneFailureEmailHistory");
        const followupToggle = phone.getByRole("button", {name:"Email history for failed phone alerts"});
        await followupToggle.click();
        await followupHistory.getByText(/No emails recorded/).waitFor();
        const testFollowup = phone.getByRole("button", {name:"Send test email for failed phone alerts"});
        await testFollowup.evaluate(button => { button.click(); button.click(); });
        const sentFollowup = phone.locator("[data-phone-failure-test-result]");
        await sentFollowup.getByRole("status").filter({hasText:"accepted"}).waitFor();
        await sentFollowup.locator("details[open]").waitFor();
        const followupSample = {
            subject:await sentFollowup.locator("[data-phone-failure-test-subject]").textContent(),
            body:await sentFollowup.locator("[data-phone-failure-test-body]").textContent()
        };
        assert.match(followupSample.subject, /^\[Test\].*Phone alert failed/);
        assert.match(followupSample.body, /2 automatic retries/);
        assert.equal(await phone.locator("[data-phone-failure-test]").isDisabled(), true);
        assert.equal(await option(phone, followup).isChecked(), false);
        await sentFollowup.locator("summary").click();
        await followupHistory.locator("[data-mail-result]").filter({hasText:"Accepted"}).waitFor();
        await followupHistory.locator("summary").click();
        assert.equal(await followupHistory.locator("[data-mail-kind]").textContent(), "Test email");
        assert.equal(await followupHistory.locator("[data-mail-subject]").textContent(), followupSample.subject);
        assert.equal(await followupHistory.locator("[data-mail-body]").textContent(), followupSample.body);
        assert.equal(await followupHistory.locator("[data-mail-resend]").count(), 0);
        await followupHistory.locator("[data-mail-status]").selectOption("failed");
        await followupHistory.getByText("No emails match these filters.").waitFor();
        await followupToggle.click();
        await followupHistory.waitFor({state:"hidden"});
        await option(phone, followup).check();
        await phone.locator("[data-phone-failure-status]").filter({hasText:"Saved."}).waitFor();
        await phone.locator("[data-phone-failure-hint]").filter({hasText:"Turn on email alerts"}).waitFor();
        await option(phone, "summary_email_failure_push").check();
        await phone.locator("[data-email-phone-hint]").filter({hasText:"Turn on email alerts"}).waitFor();
        await option(phone, "summary_failure_email").check();
        await phone.locator("[data-email-phone-hint]").waitFor({state:"hidden"});
        await phone.locator("[data-summary-email-status]").filter({hasText:"Saved."}).waitFor();
        await refresh(desktop);
        await desktop.locator('[data-notification-preference="summary_failure_email"]:checked').waitFor();
        await desktop.locator('[data-notification-preference="summary_email_failure_push"]:checked').waitFor();
        await desktop.locator('[data-notification-preference="summary_phone_failure_email"]:checked').waitFor();
        await phone.locator("[data-phone-failure-hint]").waitFor({state:"hidden"});
        assert.ok(await phone.locator(".phone-failure-email").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        assert.ok(await phone.locator(".summary-email-phone").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const retryCount = page => page.locator("[data-email-retry-count]");
        const retryMinutes = page => page.locator("[data-email-retry-minutes]");
        assert.equal(await retryCount(phone).inputValue(), "3");
        assert.equal(await retryMinutes(phone).inputValue(), "increasing");
        assert.match(await phone.locator("#emailRetryPreview").innerText(), /5 min, then 15 min, then 1 hr/);
        await retryCount(phone).selectOption("0");
        await saved(phone);
        assert.equal(await retryMinutes(phone).isDisabled(), true);
        assert.equal(await option(phone, "summary_failure_email").isChecked(), true);
        await refresh(desktop);
        await desktop.waitForFunction(() => document.querySelector("[data-email-retry-count]").value === "0");
        await retryCount(desktop).selectOption("2");
        await saved(desktop);
        await retryMinutes(desktop).selectOption("30");
        await saved(desktop);
        await refresh(phone);
        await phone.waitForFunction(() => document.querySelector("[data-email-retry-minutes]").value === "30");
        assert.equal(await retryCount(phone).inputValue(), "2");
        assert.match(await phone.locator("#emailRetryPreview").innerText(), /30 minutes before each retry/);
        assert.ok(await phone.locator(".email-retries").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const pushCount = page => page.locator("[data-email-push-retry-count]");
        const pushMinutes = page => page.locator("[data-email-push-retry-minutes]");
        assert.equal(await pushCount(phone).inputValue(), "2");
        assert.equal(await pushMinutes(phone).inputValue(), "increasing");
        assert.match(await phone.locator("#emailPushRetryPreview").innerText(), /5 min, then 15 min/);
        await pushCount(phone).selectOption("0");
        await saved(phone);
        assert.equal(await pushMinutes(phone).isDisabled(), true);
        await phone.locator("[data-push-retry-status]").filter({hasText:"Saved."}).waitFor();
        await refresh(desktop);
        await desktop.waitForFunction(() => document.querySelector("[data-email-push-retry-count]").value === "0");
        await pushCount(desktop).selectOption("4");
        await saved(desktop);
        await pushMinutes(desktop).selectOption("15");
        await saved(desktop);
        await refresh(phone);
        await phone.waitForFunction(() => document.querySelector("[data-email-push-retry-minutes]").value === "15");
        assert.equal(await pushCount(phone).inputValue(), "4");
        assert.match(await phone.locator("#emailPushRetryPreview").innerText(), /15 minutes before each retry/);
        assert.equal(await retryMinutes(phone).inputValue(), "30");
        assert.ok(await phone.locator(".email-push-retries").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const followupCount = page => page.locator("[data-phone-failure-email-retry-count]");
        const followupWait = page => page.locator("[data-phone-failure-email-retry-minutes]");
        assert.equal(await followupCount(phone).inputValue(), "0");
        assert.equal(await followupWait(phone).isDisabled(), true);
        await followupCount(phone).selectOption("5");
        await saved(phone);
        await phone.locator("[data-phone-failure-retry-status]").filter({hasText:"Saved."}).waitFor();
        assert.match(await phone.locator("#phoneFailureEmailRetryPreview").innerText(),
            /5 min, then 15 min, then 1 hr, then 2 hr, then 4 hr/);
        await refresh(desktop);
        await desktop.waitForFunction(() => document.querySelector("[data-phone-failure-email-retry-count]").value === "5");
        await followupWait(desktop).selectOption("10");
        await saved(desktop);
        await refresh(phone);
        await phone.waitForFunction(() => document.querySelector("[data-phone-failure-email-retry-minutes]").value === "10");
        assert.match(await phone.locator("#phoneFailureEmailRetryPreview").innerText(), /10 minutes before each retry/);
        assert.equal(await retryMinutes(phone).inputValue(), "30");
        assert.equal(await pushMinutes(phone).inputValue(), "15");
        assert.ok(await phone.locator(".phone-failure-email-retries").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        assert.equal(await desktop.locator(".alerts-on").isVisible(), true);
        assert.equal(await desktop.locator(".alerts-off").isVisible(), false);
        for (const page of [desktop, phone]) {
            await page.locator(page === phone ? "[data-email-phone-setup]" : "[data-open-phone-setup]").click();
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
        await phone.locator("[data-email-phone-hint]").filter({hasText:"Enable push"}).waitFor();
        await phone.locator("[data-phone-failure-hint]").filter({hasText:"Enable push"}).waitFor();
        assert.equal(await option(phone, followup).isChecked(), true);
        assert.equal(await phone.locator("[data-email-phone-test]").isDisabled(), true);
        await phone.locator("[data-email-phone-setup]").click();
        assert.ok(await phone.locator("[data-push-notifications-enable]").evaluate(el => el === document.activeElement));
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
        assert.equal(await option(phone, "daily_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-daily-hour]").inputValue(), "19");
        assert.equal(await phone.locator("[data-daily-zone]").innerText(), "America/New York");
        assert.equal(await option(phone, "weekly_spending").isChecked(), true);
        assert.equal(await option(phone, "biweekly_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-biweekly-day]").inputValue(), "4");
        assert.equal(await phone.locator("[data-biweekly-hour]").inputValue(), "10");
        assert.equal(await phone.locator("[data-biweekly-zone]").innerText(), "America/New York");
        assert.equal(await option(phone, "monthly_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-monthly-hour]").inputValue(), "15");
        assert.equal(await phone.locator("[data-monthly-zone]").innerText(), "America/New York");
        assert.equal(await option(phone, "quarterly_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-quarterly-hour]").inputValue(), "14");
        assert.equal(await phone.locator("[data-quarterly-zone]").innerText(), "America/New York");
        assert.equal(await option(phone, "semiannual_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-semiannual-hour]").inputValue(), "16");
        assert.equal(await phone.locator("[data-semiannual-zone]").innerText(), "America/New York");
        assert.equal(await option(phone, "yearly_spending").isChecked(), true);
        assert.equal(await phone.locator("[data-yearly-hour]").inputValue(), "13");
        assert.equal(await phone.locator("[data-yearly-zone]").innerText(), "America/New York");
        assert.deepEqual(writes, [
            {preferences: {daily_spending: true}, daily_spending_schedule:{hour:20,timezone:"America/New_York"}},
            {daily_spending_schedule:{hour:19,timezone:"America/New_York"}},
            {preferences: {biweekly_spending: true}, biweekly_spending_schedule:{weekday:0,hour:9,timezone:"America/New_York"}},
            {biweekly_spending_schedule:{weekday:4,hour:9,timezone:"America/New_York"}},
            {biweekly_spending_schedule:{weekday:4,hour:10,timezone:"America/New_York"}},
            {preferences: {quarterly_spending: true}, quarterly_spending_schedule:{hour:11,timezone:"America/New_York"}},
            {quarterly_spending_schedule:{hour:14,timezone:"America/New_York"}},
            {preferences: {semiannual_spending: true}, semiannual_spending_schedule:{hour:12,timezone:"America/New_York"}},
            {semiannual_spending_schedule:{hour:16,timezone:"America/New_York"}},
            {preferences: {yearly_spending: true}, yearly_spending_schedule:{hour:10,timezone:"America/New_York"}},
            {yearly_spending_schedule:{hour:13,timezone:"America/New_York"}},
            {preferences: {monthly_spending: true}, monthly_spending_schedule:{hour:9,timezone:"America/New_York"}},
            {monthly_spending_schedule:{hour:15,timezone:"America/New_York"}},
            {preferences: {weekly_spending: true}, weekly_spending_schedule:{weekday:6,hour:18,timezone:"America/New_York"}},
            {weekly_spending_schedule:{weekday:2,hour:18,timezone:"America/New_York"}},
            {weekly_spending_schedule:{weekday:2,hour:9,timezone:"America/New_York"}},
            {weekly_spending_schedule:{weekday:2,hour:9,timezone:"America/Chicago"}},
            {preferences: {budget_alerts: true}}, {preferences: {summary_phone_failure_email: true}},
            {preferences: {summary_email_failure_push: true}},
            {preferences: {summary_failure_email: true}},
            {summary_failure_email_retry:{count:0,minutes:"increasing"}},
            {summary_failure_email_retry:{count:2,minutes:"increasing"}},
            {summary_failure_email_retry:{count:2,minutes:30}},
            {summary_email_failure_push_retry:{count:0,minutes:"increasing"}},
            {summary_email_failure_push_retry:{count:4,minutes:"increasing"}},
            {summary_email_failure_push_retry:{count:4,minutes:15}},
            {summary_phone_failure_email_retry:{count:5,minutes:"increasing"}},
            {summary_phone_failure_email_retry:{count:5,minutes:10}},
            {preferences: {recipe_import_complete: false}}, {preferences: {shopping_list_updated: false}},
            {enabled: false}, {enabled: true},
        ]);
        // Draft previews do not write settings. Each saved change targets only one summary.
        const before = writes.length;
        const custom = page => page.locator("[data-custom-push]");
        const row = (page, title) => custom(page).locator("[data-custom-item]").filter({hasText:title});
        const state = (page, title, value) => row(page,title).locator("[data-state]").filter({hasText:value}).waitFor();
        const ready = page => custom(page).locator("[data-custom-save]:enabled").waitFor();
        const first = "Friday shopping", second = "Monday review";
        await custom(desktop).locator("[data-custom-add]").click();
        await custom(desktop).locator("[data-custom-name]").fill(first);
        assert.equal(await custom(desktop).locator("[data-retry-count]").inputValue(), "3");
        await custom(desktop).locator("[data-retry-count]").selectOption("2");
        await custom(desktop).locator("[data-retry-minutes]").selectOption("30");
        await custom(desktop).locator("[data-interval]").fill("3");
        await custom(desktop).locator("[data-weekday]").selectOption("4");
        await custom(desktop).locator('[data-range="period"] [data-kind]').selectOption("month_to_date");
        await custom(desktop).locator('[data-range="compare"] [data-kind]').selectOption("year_ago");
        await custom(desktop).locator("[data-detail][value=categories]").uncheck();
        await ready(desktop);
        await custom(desktop).locator("[data-draft-test]").click();
        await custom(desktop).locator("[data-draft-status]").filter({hasText:"Test sent"}).waitFor();
        assert.equal(writes.length, before);
        assert.equal(customTests.length, 1);
        assert.equal(customTests[0].name, first);
        assert.match(customTests[0].draft_key, /^[a-f0-9]{32}$/);
        assert.deepEqual(customTests[0].schedule.compare, {kind:"year_ago"});
        assert.equal(customTests[0].schedule.include.includes("categories"), false);
        await custom(desktop).locator("[data-custom-save]").click();
        await state(desktop, first, "On");
        assert.deepEqual(writes.at(-1), {
            custom_summary:{action:"create", name:first, draft_key:customTests[0].draft_key, retry:{count:2,minutes:30}, schedule:{
                interval:3, unit:"weeks", weekday:4, monthday:1, hour:9, timezone:"America/New_York",
                period:{kind:"month_to_date"}, compare:{kind:"year_ago"},
                include:["total", "change", "stores", "budget", "pace"]
            }}
        });
        await refresh(phone);
        await state(phone, first, "On");
        await row(phone, first).locator("[data-custom-history]").click();
        await custom(phone).locator("[data-history-result]").filter({hasText:"Accepted by ntfy"}).waitFor();
        assert.equal(await custom(phone).locator("[data-history-source]").innerText(), "Test");
        assert.equal(await custom(phone).locator("[data-history-title]").innerText(), "AI Pantry | " + first);
        const sentMessage = custom(phone).locator("[data-history-message]");
        assert.ok((await sentMessage.innerText()).length > 0);
        await custom(phone).locator(".history-entry summary").click();
        await sentMessage.waitFor({state:"hidden"});
        assert.equal(await custom(phone).locator("[data-history-name]").innerText(), first);
        await custom(phone).locator("[data-history-kind]").selectOption("scheduled");
        await custom(phone).locator("[data-history-notice]").filter({hasText:"No scheduled sends recorded"}).waitFor();
        await custom(phone).locator("[data-history-kind]").selectOption("test");
        await sentMessage.waitFor();
        assert.equal(writes.length, before + 1);
        await custom(phone).locator("[data-custom-back]").click();
        assert.equal(await row(phone, first).locator("[data-custom-history]").evaluate(el => el === document.activeElement), true);
        assert.match(await row(phone, first).innerText(), /2 retries · 30 min apart/);
        await row(phone, first).locator("[data-custom-copy]").click();
        assert.equal(await custom(phone).locator("[data-retry-count]").inputValue(), "2");
        assert.equal(await custom(phone).locator("[data-retry-minutes]").inputValue(), "30");
        await custom(phone).locator("[data-retry-count]").selectOption("0");
        assert.equal(await custom(phone).locator("[data-retry-minutes]").isDisabled(), true);
        assert.equal(await custom(phone).locator("[data-interval]").inputValue(),"3");
        assert.equal(await custom(phone).locator("[data-detail][value=categories]").isChecked(),false);
        await custom(phone).locator("[data-custom-name]").fill(first);
        assert.equal(await custom(phone).locator("[data-custom-save]").isEnabled(),false);
        await custom(phone).locator("[data-custom-name]").fill(second);
        await custom(phone).locator("[data-interval]").fill("2");
        await custom(phone).locator("[data-weekday]").selectOption("0");
        await ready(phone);
        await custom(phone).locator("[data-custom-save]").click();
        await state(phone, second, "On");
        assert.match(await row(phone, second).innerText(), /Automatic retries off/);
        assert.match(await row(phone, first).innerText(), /2 retries · 30 min apart/);
        assert.match(await row(phone, first).innerText(), /Every 3 weeks on Friday/);
        assert.match(await row(phone, second).innerText(), /Every 2 weeks on Monday/);

        await row(phone, first).locator("[data-custom-edit]").click();
        await custom(phone).locator("[data-interval]").fill("4");
        await ready(phone);
        await row(desktop, first).locator("[data-custom-toggle]").click();
        await state(desktop, first, "Paused");
        const paused = row(desktop, first);
        await paused.locator("[data-custom-test]").click();
        await paused.locator("[data-test-status]").filter({hasText:"Test sent"}).waitFor();
        await state(desktop, first, "Paused");
        assert.equal(customTests.length, 2);
        assert.deepEqual(customTests[1], {id:await paused.getAttribute("data-id"), revision:2});
        // A failed test is retryable, without duplicating the push or resuming its schedule.
        await paused.locator("[data-custom-test]").click();
        await paused.locator('[data-test-status][data-result="error"]').waitFor();
        await paused.locator("[data-custom-history]").click();
        const entries = custom(desktop).locator(".history-entry");
        const retry = entries.first().locator("[data-history-resend]");
        await retry.waitFor();
        const failedMessage = await entries.first().locator("[data-history-message]").innerText();
        await retry.click();
        await custom(desktop).locator("[data-resend-feedback]").filter({hasText:"Resend accepted by ntfy"}).waitFor();
        await entries.first().locator("[data-history-resent]").waitFor();
        assert.equal(await entries.first().locator("[data-history-message]").innerText(), failedMessage);
        assert.equal(await entries.first().locator("[data-history-result]").innerText(), "Accepted by ntfy");
        await entries.nth(1).locator("summary").click();
        assert.match(await entries.nth(1).innerText(), /accepted a later attempt/);
        assert.equal(await entries.nth(1).locator("[data-history-resend]").isVisible(), false);
        await custom(desktop).locator("[data-custom-back]").click();
        await state(desktop, first, "Paused");
        await state(desktop, second, "On");
        await refresh(phone);
        await custom(phone).locator("[data-error]").filter({hasText:"another device"}).waitFor();
        await custom(phone).locator("[data-custom-save]").click();
        assert.equal(await custom(phone).locator("[data-interval]").inputValue(),"4");
        await custom(phone).locator("[data-custom-cancel]").click();
        await row(phone, first).locator("[data-custom-toggle]").click();
        await state(phone, first, "On");
        await row(phone, second).locator("[data-custom-edit]").click();
        assert.equal(await custom(phone).locator("[data-retry-count]").inputValue(), "0");
        await custom(phone).locator("[data-retry-count]").selectOption("1");
        assert.equal(await custom(phone).locator("[data-retry-minutes]").isEnabled(), true);
        await custom(phone).locator("[data-custom-name]").fill("Weekend recap");
        await ready(phone);
        await custom(phone).locator("[data-custom-save]").click();
        await state(phone, "Weekend recap", "On");
        await row(phone, "Weekend recap").locator("[data-custom-delete]").click();
        await row(phone, "Weekend recap").locator("[data-keep]").click();
        await row(phone, "Weekend recap").locator("[data-custom-delete]").click();
        await row(phone, "Weekend recap").locator("[data-remove]").click();
        await row(phone, "Weekend recap").waitFor({state:"detached"});
        await state(phone, first, "On");
        assert.equal(await option(phone,"daily_spending").isChecked(),true);
        assert.deepEqual(writes.slice(before).map(write => write.custom_summary.action),
            ["create","create","pause","resume","update","delete"]);
        console.log(JSON.stringify({errors, sample, pushSample, followupSample}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
