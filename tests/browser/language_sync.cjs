const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const open = async (locale, width) => {
        const page = await browser.newPage({locale, viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(15000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            return route.continue();
        });
        await page.goto(base + "/#settingsLanguagePanel");
        await page.locator("#languagePreferences").waitFor();
        return page;
    };
    const field = (page, name) => page.locator(`#languagePreferences select[name="${name}"]`);
    const save = async page => {
        await page.click('#languagePreferences [type="submit"]');
        await page.locator("#languagePreferences").getByText("Changes saved.").waitFor();
    };
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const expectDate = (page, expected) => page.waitForFunction(value =>
        window.interfaceFormats.date(new Date(2035, 10, 24)) === value, expected);
    try {
        const desktop = await open("fr-FR", 1440);
        const phone = await open("de-DE", 390);
        const sample = phone.locator('[data-sample="number"]');
        assert.equal(await sample.innerText(), "12.345,67");
        const choices = {language: "en-US", date: "YYYY-MM-DD", time: "24", numbers: "language"};
        for (const [key, value] of Object.entries(choices)) await field(desktop, key).selectOption(value);
        await save(desktop);
        await refresh(phone);
        await expectDate(phone, "2035-11-24");
        for (const [key, value] of Object.entries(choices)) assert.equal(await field(phone, key).inputValue(), value);
        assert.equal(await sample.innerText(), "12,345.67");
        assert.equal(await phone.evaluate(() => window.interfaceFormats.time(new Date(2035, 10, 24, 17, 6))), "17:06");

        // Keep an unsaved date while accepting a time change from the other browser.
        await field(phone, "date").selectOption("DD/MM/YYYY");
        await field(desktop, "time").selectOption("12");
        await save(desktop);
        await refresh(phone);
        await phone.waitForFunction(() => document.querySelector('#languagePreferences select[name="time"]').value === "12");
        assert.equal(await field(phone, "date").inputValue(), "DD/MM/YYYY");
        await expectDate(phone, "2035-11-24");
        await save(phone);
        await refresh(desktop);
        await expectDate(desktop, "24/11/2035");

        // A conflict keeps the preview editable and lets the user accept the account value.
        await field(phone, "date").selectOption("YYYY-MM-DD");
        await field(phone, "time").selectOption("24");
        await field(desktop, "date").selectOption("MM/DD/YYYY");
        await save(desktop);
        await refresh(phone);
        await phone.locator("#useSavedLanguage").waitFor();
        assert.match(await phone.locator("#languagePreferences .pref-status").innerText(), /MM\/DD\/YYYY/);
        assert.equal(await field(phone, "date").inputValue(), "YYYY-MM-DD");
        await expectDate(phone, "11/24/2035");
        if (process.env.RECIPE_SCREENSHOTS) await phone.screenshot({
            path: process.env.RECIPE_SCREENSHOTS + "/language-conflict.png", animations: "disabled", fullPage: true,
        });
        await phone.click("#useSavedLanguage");
        assert.equal(await field(phone, "date").inputValue(), "MM/DD/YYYY");
        assert.equal(await field(phone, "time").inputValue(), "24");
        assert.ok(await phone.locator('#languagePreferences [type="submit"]').isEnabled());
        await save(phone);
        assert.ok(await phone.locator('#languagePreferences [type="submit"]').isDisabled());

        // A page without Settings also updates, and each device resolves System Default locally.
        await desktop.goto(base + "/search?q=soup");
        assert.equal(await desktop.locator("#languagePreferences").count(), 0);
        await expectDate(desktop, "11/24/2035");
        await phone.click("#restoreLanguage");
        await save(phone);
        await refresh(desktop);
        await desktop.waitForFunction(() => window.interfaceFormats.number(12345.67) ===
            new Intl.NumberFormat("fr-FR").format(12345.67));
        await phone.reload();
        assert.equal(await sample.innerText(), "12.345,67");
        for (const key of Object.keys(choices)) assert.equal(await field(phone, key).inputValue(), "system");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
