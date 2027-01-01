const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookies = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const open = async (cookie, width, userAgent) => {
        const page = await browser.newPage({userAgent, viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await page.goto(base + "/#settingsSessionsPanel");
        await page.locator("#settingsSessionsPanel [data-session-first][datetime]").first().waitFor();
        return page;
    };
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const empty = page => page.locator("[data-sessions-message]").getByText("No other browsers are signed in.");
    try {
        const desktop = await open(cookies[0], 1440, "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0");
        await empty(desktop).waitFor();
        const phone = await open(cookies[1], 390, "Mozilla/5.0 (iPhone) Version/17.0 Mobile Safari/604.1");
        await refresh(desktop);
        for (const [page, current, other] of [
            [desktop, "Chrome on Windows", "Safari on iPhone"],
            [phone, "Safari on iPhone", "Chrome on Windows"],
        ]) {
            const panel = page.locator("#settingsSessionsPanel");
            await panel.locator("[data-session-device]").waitFor();
            assert.ok(await panel.locator("[data-account-stale]").isHidden());
            assert.equal(await panel.locator("[data-settings-browser]").innerText(), current);
            assert.equal(await panel.locator("[data-session-device]").innerText(), other);
            assert.ok(await panel.locator("[data-session-last]").innerText());
            assert.equal(await panel.locator("form").count(), 1);
            assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            const last = await panel.locator("[data-session-last]").boundingBox();
            const bar = await page.locator(".app-mobile-bottom-nav:visible").first().boundingBox({timeout:500}).catch(() => null);
            assert.ok(last.y + last.height <= (bar?.y || page.viewportSize().height));
            if (process.env.RECIPE_SCREENSHOTS) {
                await panel.screenshot({path: process.env.RECIPE_SCREENSHOTS + "/sessions-" + page.viewportSize().width + ".png"});
            }
        }
        await desktop.reload();
        await desktop.locator("[data-session-device]").waitFor();
        const logout = phone.waitForResponse(response => response.url() === base + "/auth/logout" && response.ok());
        await phone.locator("#settingsSessionsPanel").getByRole("button", {name:"Sign Out", exact:true}).click();
        await logout;
        await refresh(desktop);
        await empty(desktop).waitFor();
        assert.equal(await desktop.locator("[data-session-device]").count(), 0);
        assert.equal((await (await desktop.request.get(base + "/auth/session")).json()).authenticated, true);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
