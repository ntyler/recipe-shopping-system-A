const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {cookies, screens} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], posts = [];
    let flashes = 0, failSave = false;
    const page = await browser.newPage({viewport: {width: 1440, height: 1080}, reducedMotion:"reduce"});
    page.setDefaultTimeout(8000);
    page.on("pageerror", e => errors.push(e.message));
    page.on("console", msg => {
        if (["error", "warning"].includes(msg.type())) errors.push(msg.text().slice(0, 200));
    });
    await page.addInitScript(() => {
        window.homeFlashes = 0;
        window.open = url => { window.subscriptionUrl = url; };
        window.prompts = 0;
        window.Notification = {
            permission: "default",
            async requestPermission() { window.prompts++; return this.permission = "granted"; }
        };
        const registration = {pushManager: {
            async getSubscription() { return this.saved; },
            async subscribe() { return this.saved = {endpoint:"https://example.invalid/test"}; },
        }};
        navigator.serviceWorker.getRegistration = async () => registration;
        navigator.serviceWorker.register = async () => registration;
        const observe = () => {
            if (document.querySelector("[data-app-home-dashboard]")?.getClientRects().length) window.homeFlashes++;
            requestAnimationFrame(observe);
        };
        requestAnimationFrame(observe);
    });
    await page.route("**/*", async route => {
        const req = route.request();
        const {origin, pathname} = new URL(req.url());
        if (origin === "https://www.gstatic.com" && pathname.includes("firebasejs/")) {
            const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                "sendEmailVerification", "signInWithPopup", "GoogleAuthProvider", "signOut"];
            return route.fulfill({contentType:"text/javascript", body:names.map(n=>"export function "+n+"(){return {}}").join("\n")});
        }
        if (origin !== base) return route.fulfill({body:""});
        if (pathname === "/api/device-status") return route.fulfill({json: {ok:true}});
        if (req.method() === "POST") {
            posts.push(pathname);
            if (pathname === "/account/notifications/test")
                return route.fulfill({json: {success:true}});
            if (pathname === "/account/notifications/device-subscribe") {
                assert.equal(req.postDataJSON().device_type, "browser");
                return route.fulfill({json: {success:true, deep_link:"ntfy://subscribe/test-only", history_url:"https://example.invalid/subscription"}});
            }
            if (pathname === "/account/notifications" && failSave)
                return route.fulfill({json: {success:false, errors:["Could not save preferences."]}});
            if (!["/account/notifications", "/feedback/submit"].includes(pathname))
                return route.fulfill({json:{success:true}});
        }
        return route.continue();
    });
    const account = async key => page.context().addCookies([{...cookies[key], url:base}]);
    const nav = key => page.locator('[data-settings-nav-button][data-settings-section="'+key+'"]');
    const notifications = page.locator("#settingsNotificationsPanel");
    const feedback = page.locator("#settingsFeedbackPanel");
    const frame = () => page.evaluate(() => new Promise(resolve =>
        requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const verify = async panel => {
        await panel.waitFor();
        await frame();
        assert.equal(await page.locator("[data-settings-panel]:visible").count(), 1);
        assert.equal(await nav(await panel.getAttribute("data-settings-panel")).getAttribute("aria-current"), "page");
        assert.equal(await page.title(), (await panel.locator(".settings-panel-header h3").innerText())+" · AI Pantry");
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay,[data-app-home-dashboard]:visible").count(), 0);
        assert.ok(await page.locator("[data-app-content]").evaluate(e => e.scrollWidth <= e.clientWidth + 1));
        assert.ok(await panel.evaluate(e => e.scrollWidth <= e.clientWidth + 1));
    };
    const visit = async (hash, panel) => {
        flashes += await page.evaluate(() => window.homeFlashes || 0);
        await page.goto(base + "/#" + hash);
        await verify(panel);
    };
    const switchTo = async key => {
        if (page.viewportSize().width <= 900) await page.locator("[data-settings-back]").click();
        await nav(key).click();
        await verify(key === "notifications" ? notifications : feedback);
    };
    const snap = async name => {
        if (!screens) return;
        await page.mouse.move(1,1);
        await page.screenshot({path: screens+"/settings-"+name+".png", animations:"disabled"});
    };
    try {
        await account("user-a");
        await visit("settingsCommunicationsPanel", notifications);
        assert.equal(new URL(page.url()).hash, "#settingsNotificationsPanel");
        await page.locator("[data-notifications-bound]").waitFor();
        assert.equal(await notifications.locator("[data-notification-preference]").count(), 8);
        assert.equal(await notifications.locator("[data-notification-device]").count(), 3);
        assert.ok(await notifications.locator("[data-push-notifications-enable]").isHidden());
        assert.ok(await notifications.locator("[data-push-advanced-settings] code").isHidden());
        await page.locator('[data-app-sidebar] [data-app-nav-action="feedback-support"]').click();
        await verify(feedback);
        assert.equal(new URL(page.url()).hash, "#settingsFeedbackPanel");
        assert.equal(await feedback.locator('[data-feedback-ticket]').count(), 2);
        assert.deepEqual(await feedback.evaluate(el => {
            const ids = Array.from(el.querySelectorAll("[id]"), node => node.id);
            return ids.filter((id, i) => ids.indexOf(id) !== i);
        }), []);
        await page.goBack();
        await verify(notifications);
        await page.goForward();
        await verify(feedback);
        await page.reload();
        await verify(feedback);
        for (const width of [1440, 1920, 1024, 768, 430, 390, 375, 320]) {
            const height = width <= 430 ? 844 : 1080;
            await page.setViewportSize({width, height});
            for (const theme of ["dark","light"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                for (const key of ["notifications","feedback-support"]) {
                    await switchTo(key);
                    if ([390,1440].includes(width)) await snap(key+"-"+width+"-"+theme);
                    const last = key === "notifications" ? notifications.locator("summary") :
                        feedback.locator("[data-feedback-ticket-toggle]").last();
                    await last.evaluate(e => e.scrollIntoView({block:"center",behavior:"instant"}));
                    await frame();
                    const box = await last.boundingBox();
                    const bar = page.locator(".app-mobile-bottom-nav:visible").first();
                    const bottom = await bar.count() ? await bar.boundingBox() : null;
                    if (width === 390 && theme === "dark") await snap(key+"-bottom-390-dark");
                    assert.ok(box.y + box.height <= (bottom?.y || height) + 1, key+" covered at "+width);
                }
            }
        }
        assert.deepEqual(posts, []);
        assert.equal(await page.evaluate(() => window.prompts), 0);
        await visit("admin-feedback-FB-1001", feedback);
        await feedback.locator("#admin-feedback-body-FB-1001").waitFor();
        await verify(feedback);
        await feedback.locator(".admin-feedback-section .feedback-collapse-all-btn").click();
        assert.ok(await feedback.locator("#admin-feedback-body-FB-1001").isHidden());
        await visit("feedback-FB-1001", feedback);
        await feedback.locator("#feedback-body-FB-1001").waitFor();
        await verify(feedback);
        await visit("accountPushNotificationsPanel", notifications);
        await notifications.locator("summary").click();
        assert.ok(await notifications.locator("[data-push-notification-topic]").isVisible());
        await verify(notifications);
        await notifications.locator("summary").click();
        await page.evaluate(() => {
            window.Notification.permission = "denied";
            window.dispatchEvent(new Event("focus"));
        });
        await notifications.getByText(/blocked in this browser/).waitFor();
        assert.ok(await notifications.locator("[data-push-browser-enable]").isHidden());
        await page.evaluate(() => {
            window.Notification.permission = "default";
            window.dispatchEvent(new Event("focus"));
        });
        await notifications.locator("[data-push-device-subscribe]").click();
        await notifications.getByText("Finish subscribing on your device.").waitFor();
        assert.equal(await page.evaluate(() => window.subscriptionUrl), "https://example.invalid/subscription");
        await notifications.locator("[data-push-browser-enable]").click();
        await notifications.getByText("Browser notifications connected.").waitFor();
        assert.equal(await page.evaluate(() => window.prompts), 1);
        assert.ok(await notifications.locator("[data-push-browser-enable]").isHidden());
        assert.equal(await notifications.locator('[data-notification-device="browser"] [data-notification-device-status]').innerText(), "Connected");
        const first = notifications.locator("[data-notification-preference]").first();
        failSave = true;
        await first.uncheck();
        await notifications.getByText("Could not save preferences.").waitFor();
        assert.ok(await first.isChecked());
        failSave = false;
        await first.uncheck();
        await notifications.locator("[data-notification-preference]").nth(1).uncheck();
        await notifications.getByText("Notification settings saved.").waitFor();
        await notifications.locator("[data-push-notifications-test]").click();
        await notifications.getByText("Notification sent successfully").waitFor();
        await verify(notifications);
        await notifications.locator("[data-push-notifications-disable]").click();
        await notifications.locator("[data-push-notifications-enable]").waitFor();
        assert.ok(await notifications.locator("[data-push-notifications-test]").isDisabled());
        await notifications.locator("[data-push-notifications-enable]").click();
        await notifications.locator("[data-push-notifications-disable]").waitFor();
        assert.equal(await page.evaluate(() => window.prompts), 1);
        assert.equal(posts.filter(p => p === "/account/notifications").length, 5);
        await page.reload();
        await verify(notifications);
        assert.ok(!await first.isChecked());

        await account("user-b");
        await page.goto(base + "/?test=member#feedbackSupportSection");
        await verify(feedback);
        assert.equal(await feedback.locator(".admin-feedback-section,[data-feedback-ticket]").count(), 0);
        await feedback.locator(".feedback-empty").waitFor();
        const form = feedback.locator("#feedbackForm");
        await form.locator("button").click();
        assert.equal(await form.evaluate(f => f.checkValidity()), false);
        await form.locator("[name=subject]").fill("A saved draft");
        await form.locator("textarea").fill("Remember the attachments too.");
        await form.locator("[name=attachment]").setInputFiles({name:"example.txt",mimeType:"text/plain",buffer:Buffer.from("Example")});
        await form.locator("[name=screenshot]").setInputFiles({name:"screen.png",mimeType:"image/png",buffer:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=", "base64")});
        await switchTo("notifications");
        await page.goBack();
        await page.goBack();
        await verify(feedback);
        assert.equal(await form.locator("[name=subject]").inputValue(), "A saved draft");
        assert.equal(await form.locator("[name=attachment]").evaluate(input => input.files[0].name), "example.txt");
        flashes += await page.evaluate(() => window.homeFlashes);
        const submitted = page.waitForEvent("load");
        await form.evaluate(f => {f.requestSubmit(f.querySelector("button")); f.requestSubmit();});
        await submitted;
        await verify(feedback);
        await feedback.getByText("A saved draft").waitFor();
        assert.equal(posts.filter(p => p === "/feedback/submit").length, 1);
        flashes += await page.evaluate(() => window.homeFlashes);
        console.log(JSON.stringify({errors,flashes}));
    } catch (e) {
        await snap("failure");
        console.error(e, page.url(), errors, posts);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
