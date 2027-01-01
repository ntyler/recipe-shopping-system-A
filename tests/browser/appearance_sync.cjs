const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const open = async (colorScheme, width) => {
        // Each page has an isolated browser context, including storage and session cookies.
        const page = await browser.newPage({colorScheme, viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(12000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            return route.continue();
        });
        await page.goto(base + "/#settingsDisplayPanel");
        await page.locator("#settingsDisplayPanel").waitFor();
        return page;
    };
    const expectTheme = async (page, preference, resolved) => {
        await page.waitForFunction(([choice, color]) =>
            document.querySelector("[data-app-theme-choice]:checked:enabled")?.value === choice &&
            document.documentElement.dataset.appResolvedTheme === color, [preference, resolved]);
    };
    const choose = (page, value) => page.locator(`.settings-appearance-option:has(input[value="${value}"])`).click();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    try {
        const desktop = await open("light", 1440);
        await expectTheme(desktop, "system", "light");
        await choose(desktop, "dark");
        await expectTheme(desktop, "dark", "dark");
        assert.equal(await desktop.evaluate(() => localStorage.getItem("ai-pantry-public-theme")), null);

        const phone = await open("light", 390);
        await expectTheme(phone, "dark", "dark");
        await phone.evaluate(() => localStorage.setItem("ai-pantry-public-theme", "light"));
        await phone.reload();
        await expectTheme(phone, "dark", "dark");
        await phone.emulateMedia({colorScheme: "dark"});
        await choose(phone, "light");
        await expectTheme(phone, "light", "light");
        await refresh(desktop);
        await expectTheme(desktop, "light", "light");

        await desktop.route("**/account/preferences", route =>
            route.fulfill({status: 503, json: {error: "Save failed."}}), {times: 1});
        await choose(desktop, "dark");
        await desktop.locator("[data-appearance-status]").filter({hasText: "Save failed."}).waitFor();
        await expectTheme(desktop, "light", "light");
        await choose(desktop, "system");
        await expectTheme(desktop, "system", "light");
        await refresh(phone);
        await expectTheme(phone, "system", "dark");
        await phone.emulateMedia({colorScheme: "light"});
        await expectTheme(phone, "system", "light");
        await phone.emulateMedia({colorScheme: "dark"});
        await phone.reload();
        await expectTheme(phone, "system", "dark");
        const stored = await phone.request.get(base + "/account/preferences");
        const {preferences} = await stored.json();
        assert.equal(preferences.appearance, "system");
        assert.equal(preferences.revision, 3);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
