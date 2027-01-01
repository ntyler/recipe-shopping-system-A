const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {cookies, screens} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1920,height:1230}, reducedMotion:"reduce"});
    const errors = [];
    let flashes = 0;
    page.setDefaultTimeout(7000);
    page.on("pageerror", e => errors.push(e.message));
    page.on("response", r => { if (r.status() >= 400) errors.push(r.status()+" "+r.url()); });
    await page.addInitScript(() => {
        window.homeFlashes = 0;
        const observe = () => {
            if (document.querySelector("[data-app-home-dashboard]")?.getClientRects().length) window.homeFlashes++;
            requestAnimationFrame(observe);
        };
        requestAnimationFrame(observe);
    });
    await page.route("**/*", route => {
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
        if (pathname === "/api/device-status" || (req.method() === "POST" &&
                !["/account/user-management", "/account/preferences"].includes(pathname)))
            return route.fulfill({json:{success:true}});
        return route.continue();
    });
    const snap = async name => { if (screens) await page.screenshot({path:screens + "/" + name + ".png"}); };
    const panel = page.locator("#settingsUserManagementPanel");
    const dir = panel.locator("[data-directory]:not([inert])");
    const open = async uid => {
        await page.goto("about:blank");
        await page.context().clearCookies();
        await page.context().addCookies([{...cookies[uid],url:base}]);
        await page.goto(base + "/#settingsUserManagementPanel");
        await dir.waitFor();
    };
    const frame = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const search = panel.locator("[data-search]");
    const rows = panel.locator("tbody tr");
    const menu = panel.locator("[popover]");
    const modal = panel.locator("[data-confirm]");
    const trigger = panel.getByRole("button",{name:"Actions for Taylor Brooks"});
    const doAction = async (name, reason) => {
        await trigger.click();
        await menu.getByText(name).click();
        const submit = modal.locator("[type=submit]");
        assert.ok(await submit.isDisabled());
        await modal.locator("textarea").fill(reason);
        await submit.click();
        await modal.waitFor({state:"hidden"});
        await dir.waitFor();
    };
    try {
        await open("user-a");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await frame();
        await snap("desktop");
        assert.equal(await page.title(), "User Management · AI Pantry");
        assert.equal(await rows.count(), 10);
        assert.match(await rows.first().innerText(), /Morgan Reed/);
        await panel.locator('[data-page="1"]').click();
        assert.equal(await rows.count(), 1);
        await panel.locator("[data-summary=inactive]").click();
        assert.equal(await rows.count(), 1);
        await panel.locator("[data-summary=pending]").click();
        assert.equal(await rows.count(), 1);
        assert.match(await rows.first().innerText(), /Pending verification/);
        await panel.locator("[data-summary=admins]").click();
        assert.equal(await rows.count(), 6);
        await snap("administrators");
        await panel.getByRole("button",{name:"1 open tickets assigned to Avery Wells"}).click();
        const queue = page.locator('[data-desk-list=admin]');
        await queue.waitFor();
        assert.equal(await queue.locator("[data-feedback-ticket]:visible").count(),1);
        assert.match(await queue.innerText(), /Import issue/);
        await page.goBack();
        await dir.waitFor();
        await panel.locator("[data-refine]").click();
        await panel.locator("[data-key=sources]").selectOption("Granted Admin");
        assert.equal(await rows.count(), 3);
        await panel.locator("[data-key=mfa]").selectOption("true");
        assert.equal(await rows.count(), 1);
        await panel.locator("[data-clear]").click();
        await panel.locator("[data-view=all]").click();
        assert.equal(await panel.locator("[data-key=state]").inputValue(), "pending");
        await panel.locator("[data-clear]").click();
        await search.fill("user-b@");
        assert.equal(await rows.count(), 1);
        await doAction("Grant admin access", "Support rotation");
        assert.match(await rows.innerText(), /Granted Admin/);
        const option = queue.locator('[data-filter=agent] option[value="user-b"]');
        assert.equal(await option.count(),1);
        await doAction("View details", "Check verification");
        const drawer = panel.locator("[data-drawer]");
        await drawer.waitFor();
        const history = drawer.locator(".um-history");
        assert.equal(await history.getAttribute("open"), null);
        assert.match(await history.innerText(), /Administrative Activity \(2\)/);
        await history.locator(":scope > summary").click();
        assert.match(await drawer.innerText(), /Admin granted/);
        assert.match(await drawer.innerText(), /Plus Plan/);
        assert.match(await drawer.innerText(), /Edge on Windows/);
        assert.doesNotMatch(await drawer.innerText(), /private-/);
        await snap("details");
        await drawer.getByText("Open submitted", {exact:false}).click();
        await queue.waitFor();
        assert.equal(await queue.locator("[data-feedback-ticket]:visible").count(),1);
        assert.match(await queue.innerText(), /Import issue/);
        await queue.locator("[data-reset]").click();
        assert.equal(await queue.locator("[data-scope=open]").getAttribute("aria-pressed"),"true");
        assert.equal(await queue.locator("[data-feedback-ticket]:visible").count(),2);
        await queue.locator("[data-scope=closed]").click();
        assert.equal(await queue.locator("[data-feedback-ticket]:visible").count(),1);
        assert.match(await queue.innerText(), /Shopping list/);
        await page.goBack();
        await dir.waitFor();
        await page.goForward();
        await queue.waitFor();
        await page.goBack();
        await dir.waitFor();
        await doAction("Revoke admin access", "Shift ended");
        assert.doesNotMatch(await rows.innerText(), /Granted Admin/);
        assert.equal(await option.count(),0);
        await panel.locator("[data-view=events]").click();
        const events = panel.locator("[data-results] details");
        assert.equal(await events.count(), 3);
        assert.match(await events.first().innerText(), /Admin revoked/);
        await events.first().locator("summary").click();
        await snap("activity");
        await search.fill("shift ended");
        assert.equal(await events.count(), 1);
        await search.fill("");
        await panel.locator("[data-refine]").click();
        await panel.locator("[data-key=action]").selectOption("Account reviewed");
        assert.equal(await events.count(),1);
        await panel.locator("[data-key=through]").fill("2020-01-01");
        assert.equal(await events.count(),0);
        await panel.locator("[data-view=support]").click();
        assert.equal(await events.count(), 1);
        await events.first().locator("summary").click();
        await snap("support-records");
        const account = dir.locator("select[name=target_user_id]");
        const lookup = dir.locator("[data-account-search]");
        await lookup.fill("no such name");
        assert.ok(await dir.getByRole("button", {name:"Open Support Record"}).isDisabled());
        await lookup.fill("brooks");
        assert.equal(await account.inputValue(), "user-b");
        await dir.getByRole("button", {name:"Open Support Record"}).click();
        assert.match(await modal.innerText(), /Taylor Brooks/);
        await modal.locator("textarea").fill("  ");
        assert.ok(await modal.locator("[type=submit]").isDisabled());
        await modal.locator("textarea").fill("Support ticket follow-up");
        await modal.locator("[type=submit]").click();
        await drawer.waitFor();
        assert.match(await drawer.innerText(), /Support record/);
        await drawer.getByRole("button",{name:"Membership & usage", exact:true}).click();
        await snap("support-usage");
        await page.keyboard.press("Escape");
        assert.equal(await events.count(), 2);
        await panel.locator("[data-view=all]").click();
        await doAction("View devices", "Investigating reported device");
        await drawer.waitFor();
        assert.equal(await page.evaluate(() => document.activeElement.textContent), "Device status");
        await drawer.locator("[data-close]").click();
        for (const width of [1920,1440,1024,768,430,390,375,320]) {
            await page.setViewportSize({width,height:width > 760 ? 1080 : 860});
            for (const theme of ["light","dark"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                await frame();
                await dir.waitFor();
                assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth+1), "panel overflow at "+width);
                assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth+1), "shell overflow at "+width);
                if ([1440,1024,390,320].includes(width)) await snap(theme + "-" + width);
            }
        }
        await panel.locator("[data-view=support]").click();
        await snap("support-mobile");
        assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth+1));
        await panel.locator("[data-view=all]").click();
        await trigger.click();
        await menu.getByText("View details").click();
        await snap("mobile-confirm");
        await modal.getByText("Cancel").click();
        await page.locator("[data-settings-back]").click();
        await page.locator("[data-settings-nav-button][data-settings-section=user-management]").click();
        await dir.waitFor();
        flashes += await page.evaluate(() => window.homeFlashes);
        await open("configured");
        await trigger.click();
        assert.doesNotMatch(await menu.innerText(), /Grant admin access|Revoke admin access/);
        flashes += await page.evaluate(() => window.homeFlashes);
        await page.context().clearCookies();
        await page.context().addCookies([{...cookies["user-b"],url:base}]);
        await page.goto("about:blank");
        await page.goto(base + "/#settingsProfilePanel");
        assert.equal(await panel.count(),0);
        assert.equal(await page.locator("[data-settings-section=user-management]").count(),0);
        console.log(JSON.stringify({errors,flashes}));
    } catch (e) {
        await snap("failure");
        console.error(e, page.url(), errors);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
