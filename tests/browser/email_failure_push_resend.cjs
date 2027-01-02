const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {attemptId, emailId, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:390,height:880}, reducedMotion:"reduce"});
        const errors = [], posts = [];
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
            if (route.request().method() === "POST" && pathname.startsWith("/account/notifications")) {
                posts.push([pathname, route.request().postDataJSON()]);
            }
            return route.continue();
        });
        await page.goto(base + "/#settingsNotificationsPanel");
        await page.locator("[data-notifications-bound]").waitFor();
        const name = emailId ? "Email history for failed phone alerts" : "Push history";
        await page.getByRole("button", {name, exact:true}).click();
        const pane = page.locator(emailId ? "#phoneFailureEmailHistory" : "#summaryEmailPushHistory");
        const status = pane.locator("[data-mail-status]");
        const rows = pane.locator(".mail-history-entry");
        await status.selectOption("failed");
        await rows.first().locator("summary").click();
        await pane.getByText(emailId ? /SMTP 554/ : /Next push retry due/).waitFor();
        const message = await rows.first().locator("[data-mail-body]").textContent();
        const button = pane.getByRole("button", {name:emailId ? "Resend email" : "Resend push", exact:true});
        await button.waitFor();
        await button.evaluate(el => { el.click(); el.click(); });
        await pane.locator("[data-mail-feedback]").filter({hasText:"accepted the resend"}).waitFor();
        await pane.getByText(/Resend accepted/).waitFor();
        assert.equal(await status.inputValue(), "failed");
        assert.equal(await button.count(), 0);
        await status.selectOption("all");
        await rows.first().getByText("Manual resend").waitFor();
        await rows.first().locator("summary").click();
        assert.equal(await rows.first().locator("[data-mail-body]").textContent(), message);
        assert.equal(await rows.first().locator("[data-mail-result]").innerText(), "Accepted");
        assert.equal(await pane.locator("[data-push-resend]:visible, [data-mail-resend]:visible").count(), 0);
        assert.deepEqual(posts, [emailId
            ? ["/account/notifications/summary-phone-failure-email/resend", {email_id:emailId}]
            : ["/account/notifications/summary-failure-email/push-history/resend", {attempt_id:attemptId}]]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
