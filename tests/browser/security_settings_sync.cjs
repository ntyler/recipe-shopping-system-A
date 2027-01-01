const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const open = async width => {
        const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(30000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            return route.continue();
        });
        await page.goto(base + "/#settingsSecurityPanel");
        await page.locator("#settingsSecurityPanel").waitFor();
        return page;
    };
    const state = (page, value) => page.locator('[data-two-factor-state="' + value + '"]').waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    try {
        const desktop = await open(1440);
        const phone = await open(390);
        await desktop.getByRole("button", {name:"Set Up Authenticator App"}).click();
        await state(desktop, "setup");
        await refresh(phone);
        await state(phone, "pending");
        assert.equal(await phone.locator(".user-two-factor-setup-box").count(), 0);
        assert.equal(await phone.locator("[data-two-factor-status]").innerText(), "Setup in progress");
        await phone.getByRole("button", {name:"Cancel Setup", exact:true}).click();
        await state(phone, "disabled");
        await refresh(desktop);
        await state(desktop, "disabled");
        assert.equal(await desktop.locator(".user-two-factor-setup-box").count(), 0);

        await desktop.getByRole("button", {name:"Set Up Authenticator App"}).click();
        await state(desktop, "setup");
        await desktop.locator("#accountTwoFactorPanel input[name=code]").fill("123456");
        await desktop.getByRole("button", {name:"Enable Two-Factor Authentication", exact:true}).click();
        await state(desktop, "enabled");
        await refresh(phone);
        await state(phone, "enabled");
        assert.equal(await phone.locator("[data-backup-count]").innerText(), "2");
        assert.equal(await phone.locator(".user-two-factor-backup-panel").count(), 0);
        const disable = phone.locator('form[action="/account/2fa/disable"]');
        await disable.locator("[name=password]").fill("test-password");
        await disable.locator("[name=code]").fill("123456");
        // Refresh while the second session is editing. The form should stay mounted.
        const read = phone.waitForResponse(r => r.url().includes("/api/account/security?") && r.ok());
        await refresh(phone);
        await read;
        assert.equal(await disable.locator("[name=code]").inputValue(), "123456");
        await disable.locator("button").click();
        await state(phone, "disabled");
        await refresh(desktop);
        await state(desktop, "disabled");
        assert.equal(await desktop.locator(".user-two-factor-backup-panel").count(), 0);
        await desktop.reload();
        await state(desktop, "disabled");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
