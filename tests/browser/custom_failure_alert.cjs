const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {emailId, phoneId, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:390,height:880}, reducedMotion:"reduce"});
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url:base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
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
            return route.continue();
        });
        await page.goto(base + "/#notificationsPage");
        await page.locator("[data-notifications-bound]").waitFor({state:"attached"});
        if (phoneId) {
            const selector = '[data-kind="summary-email-push-failure"]';
            const phone = page.locator("#notificationCenter " + selector);
            assert.match(await phone.innerText(), /Phone alert failed after 2 retries/);
            assert.match(await phone.innerText(), /Saturday market/);
            assert.match(await phone.innerText(), /HTTP 429/);
            const link = phone.locator(".notice-open");
            assert.equal(new URL(await link.getAttribute("href")).searchParams.get("summary_email_push"), String(phoneId));
            await link.click();
            await page.waitForURL(/#settingsNotificationsPanel/);
            const history = page.locator("#summaryEmailPushHistory");
            const selected = history.locator(".mail-history-entry[open]");
            await selected.getByText("Push retry 2").waitFor();
            await selected.getByText(/HTTP 429/).waitFor();
            assert.equal(await page.locator("#summaryEmailHistory").isVisible(), false);
            await page.locator("#notificationBell").click();
            const drawer = page.locator("#notificationPopover " + selector);
            const send = drawer.getByRole("button", {name:"Resend phone alert for Saturday market"});
            await send.waitFor();
            // The drawer can briefly show its previous snapshot while the read update loads.
            await drawer.locator("[data-notice-read]").waitFor({state:"detached"});
            await send.evaluate(button => {
                button.click();
                button.click();
            });
            await drawer.waitFor({state:"detached"});
            await history.locator(".mail-history-entry").first().getByText("Manual resend").waitFor();
            await page.locator("#notificationPopover [data-summary-status]").filter({hasText:"ntfy accepted"}).waitFor();
            console.log(JSON.stringify({errors}));
            return;
        }
        if (emailId) {
            const email = page.locator('#notificationCenter [data-kind="summary-email-failure"]');
            assert.match(await email.innerText(), /Email failed · retries off/);
            assert.match(await email.innerText(), /SMTP 554/);
            const link = email.locator(".notice-open");
            assert.equal(new URL(await link.getAttribute("href")).searchParams.get("summary_email"), String(emailId));
            await link.click();
            const history = page.locator("#summaryEmailHistory");
            await history.locator(".mail-history-entry[open]").getByText(/SMTP 554/).waitFor();
            await page.locator("#notificationBell").click();
            const drawer = page.locator('#notificationPopover [data-kind="summary-email-failure"]');
            await drawer.getByRole("button", {name:"Resend email for Weekly shop"}).evaluate(button => {
                button.click();
                button.click();
            });
            await drawer.waitFor({state:"detached"});
            await history.locator(".mail-history-entry").first().getByText("Manual resend").waitFor();
            await page.locator("#notificationPopover [data-summary-status]").filter({hasText:"Mail server accepted"}).waitFor();
            console.log(JSON.stringify({errors}));
            return;
        }
        const alert = page.locator('#notificationCenter [data-kind="summary-failure"]');
        assert.match(await alert.innerText(), /Failed after 1 retry/);
        assert.match(await alert.innerText(), /HTTP 429/);
        await alert.locator(".notice-open").click();
        await page.waitForURL(/#settingsNotificationsPanel/);
        await page.locator("[data-history-name]").filter({hasText:"Evening check-in"}).waitFor();
        const attempt = page.locator(".history-entry[open]").first();
        await attempt.getByText("Retry 1/1").waitFor();
        await attempt.getByText("Automatic retry limit reached.").waitFor();
        // Email resends leave the failed push available for a separate, explicit resend.
        await page.getByRole("button", {name:"Email history", exact:true}).click();
        const mail = page.locator("#summaryEmailHistory");
        await mail.locator(".mail-history-entry summary").click();
        await mail.getByRole("button", {name:"Resend email"}).evaluate(button => {
            button.click();
            button.click();
        });
        await mail.getByText(/Mail server accepted the resend/).waitFor();
        const latest = mail.locator(".mail-history-entry").first();
        await latest.getByText("Manual resend").waitFor();
        assert.equal(await latest.locator("[data-mail-result]").innerText(), "Accepted");
        await mail.getByText(/Resend accepted/).waitFor();
        assert.equal(await mail.locator("[data-mail-resend]:not([hidden])").count(), 0);
        await page.locator("#notificationBell").click();
        const drawer = page.locator('#notificationPopover [data-kind="summary-failure"]');
        await drawer.getByRole("button",{name:"Resend push for Evening check-in"}).evaluate(button => {
            button.click();
            button.click();
        });
        await drawer.waitFor({state:"detached"});
        await attempt.getByText("Accepted by ntfy", {exact:true}).waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
