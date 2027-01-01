const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [];
    let failSave = false;
    const panel = page => page.locator("#settingsUserManagementPanel");
    const ready = page => panel(page).locator("[data-directory]:not([inert])").waitFor();
    const open = async width => {
        const page = await browser.newPage({viewport:{width, height:950}, reducedMotion:"reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url:base}]);
        await page.route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (req.method() === "POST" && pathname === "/account/user-management")
                throw Error("A view preference triggered an account action.");
            if (req.method() === "POST" && pathname === "/account/preferences") {
                writes.push(req.postDataJSON().changes);
                if (failSave) return route.fulfill({status:503, json:{error:"Could not save changes."}});
            }
            return route.continue();
        });
        await page.goto(base + "/#settingsUserManagementPanel");
        await ready(page);
        return page;
    };
    const saved = page => panel(page).getByText("Directory preferences saved to your account.", {exact:true}).waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const tab = (page, view) => panel(page).locator("[data-view=" + view + "]").click();
    const field = (page, key) => panel(page).locator("[data-key=" + key + "]");
    const expectValue = (page, selector, value) => page.waitForFunction(({selector, value}) =>
        document.querySelector("#settingsUserManagementPanel " + selector)?.value === value, {selector, value});
    const devices = page => panel(page).locator("[data-devices]");
    const deviceReady = page => panel(page).locator("[data-devices]:not([aria-busy]) [data-device-results]").waitFor();
    try {
        const desktop = await open(1440), phone = await open(390);
        await panel(phone).locator("[data-search]").fill("Taylor");
        await panel(phone).getByRole("button", {name:"View details for Taylor Brooks"}).click();
        const reason = panel(phone).locator("[data-confirm] textarea");
        await reason.fill("Unsubmitted review reason");
        assert.deepEqual(writes, []);
        await panel(desktop).locator("[data-sort]").selectOption("name");
        await saved(desktop);
        await refresh(phone);
        await expectValue(phone, "[data-sort]", "name");
        assert.equal(await reason.inputValue(), "Unsubmitted review reason");
        await panel(phone).getByText("Cancel", {exact:true}).click();
        assert.equal(await panel(phone).locator("[data-search]").inputValue(), "Taylor");

        await panel(desktop).locator("[data-refine]").click();
        await field(desktop, "state").selectOption("active");
        await saved(desktop);
        // A stale, independent edit must preserve the earlier account change.
        await panel(phone).locator("[data-refine]").click();
        await field(phone, "mfa").selectOption("false");
        await saved(phone);
        await expectValue(phone, "[data-key=state]", "active");
        await refresh(desktop);
        await expectValue(desktop, "[data-key=mfa]", "false");
        for (const page of [desktop, phone]) {
            assert.ok(await panel(page).evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            await field(page, "verified").evaluate(el => el.scrollIntoView({block:"center", behavior:"instant"}));
            if (process.env.RECIPE_SCREENSHOTS) await panel(page).locator(".um-filters[data-users]").screenshot({
                path:process.env.RECIPE_SCREENSHOTS + "/directory-sync-" + page.viewportSize().width + ".png",
            });
            await tab(page, "admins");
            assert.equal(await field(page, "state").inputValue(), "");
        }
        await panel(desktop).locator("[data-refine]").click();
        await field(desktop, "sources").selectOption("Granted Admin");
        await saved(desktop);
        await refresh(phone);
        await expectValue(phone, "[data-key=sources]", "Granted Admin");
        await tab(desktop, "events");
        await panel(desktop).locator("[data-refine]").click();
        await field(desktop, "actor").selectOption({index:1});
        await field(desktop, "action").selectOption("Account reviewed");
        await field(desktop, "from").fill("2026-01-01");
        await saved(desktop);
        await tab(phone, "support");
        await panel(phone).locator("[data-refine]").click();
        await field(phone, "through").fill("2026-12-31");
        await saved(phone);
        await tab(phone, "events");
        await expectValue(phone, "[data-key=from]", "2026-01-01");
        assert.equal(await field(phone, "actor").inputValue(), await field(desktop, "actor").inputValue());
        assert.equal(await field(phone, "action").inputValue(), "Account reviewed");
        assert.equal(await field(phone, "through").inputValue(), "");
        await refresh(desktop);
        await tab(desktop, "support");
        await expectValue(desktop, "[data-key=through]", "2026-12-31");

        await tab(desktop, "devices");
        await deviceReady(desktop);
        await devices(desktop).locator("[data-device-size]").selectOption("10");
        await deviceReady(desktop);
        await devices(desktop).locator("[name=sort]").selectOption("first_asc");
        await deviceReady(desktop);
        await devices(desktop).locator("[data-device-refine]").click();
        await devices(desktop).locator("[name=account]").selectOption("account:user-b");
        await deviceReady(desktop);
        await devices(desktop).locator("[name=first_seen_at_from]").fill("2026-02-01");
        await saved(desktop);
        await phone.reload();
        await ready(phone);
        assert.equal(await panel(phone).locator("[data-sort]").inputValue(), "name");
        await tab(phone, "devices");
        await deviceReady(phone);
        await expectValue(phone, "[data-device-size]", "10");
        await expectValue(phone, "[data-devices] [name=sort]", "first_asc");
        await expectValue(phone, "[data-devices] [name=account]", "account:user-b");
        await expectValue(phone, "[name=first_seen_at_from]", "2026-02-01");
        assert.equal(await devices(phone).locator("[data-device-status-row]").count(), 1);
        await devices(phone).locator("[data-reset-devices]").click();
        await saved(phone);
        await refresh(desktop);
        await expectValue(desktop, "[data-devices] [name=account]", "");
        await deviceReady(desktop);
        assert.equal(await devices(desktop).locator("[data-device-status-row]").count(), 2);
        assert.equal(await devices(desktop).locator("[data-device-size]").inputValue(), "10");
        await devices(desktop).locator("[name=type]").selectOption("registered");
        await saved(desktop);
        await devices(phone).locator("[data-device-chip=expired]").click();
        await saved(phone);
        await refresh(desktop);
        await expectValue(desktop, "[data-devices] [name=guest]", "expired");
        await expectValue(desktop, "[data-devices] [name=type]", "");
        await devices(desktop).locator("[data-device-chip=devices]").click();
        await saved(desktop);
        await refresh(phone);
        await devices(phone).locator('[data-device-chip=devices][aria-pressed=true]').waitFor();
        await tab(desktop, "all");
        await panel(desktop).locator("[data-clear]").click();
        await saved(desktop);
        await refresh(phone);
        await tab(phone, "all");
        await expectValue(phone, "[data-sort]", "login");
        await expectValue(phone, "[data-key=mfa]", "");
        await tab(phone, "admins");
        await expectValue(phone, "[data-key=sources]", "Granted Admin");
        assert.doesNotMatch(JSON.stringify(writes), /Taylor|Unsubmitted|user-b|@|device-user/);
        failSave = true;
        await panel(phone).locator("[data-sort]").selectOption("created");
        await panel(phone).locator(".pref-error").waitFor();
        await expectValue(phone, "[data-sort]", "login");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
