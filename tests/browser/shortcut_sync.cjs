const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const open = async panel => {
        const page = await browser.newPage({viewport: {width: 1440, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(12000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            return route.continue();
        });
        await page.goto(base + "/#" + panel);
        await page.locator("#" + panel).waitFor();
        return page;
    };
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const expectHint = (page, value) => page.waitForFunction(text => {
        const hint = document.querySelector(".app-global-search-shortcut");
        return hint && hint.hidden === !text && hint.textContent === text;
    }, value);
    const confirm = async page => {
        await page.click("#saveShortcut");
        await page.locator("#shortcutDialog").waitFor({state: "hidden"});
    };
    const expectSearch = async (page, active) => {
        await page.keyboard.press("Alt+j");
        assert.equal(await page.evaluate(() => document.activeElement.matches("[data-app-global-search]")), active);
    };
    try {
        const first = await open("settingsKeyboardShortcutsPanel");
        const second = await open("settingsLanguagePanel");
        const draft = second.locator('#languagePreferences select[name="date"]');
        await draft.selectOption("YYYY-MM-DD");
        await first.click('[data-edit="search"]');
        await first.keyboard.press("Alt+j");
        await confirm(first);
        await refresh(second);
        await expectHint(second, "Alt + J");
        assert.equal(await draft.inputValue(), "YYYY-MM-DD");
        assert.ok(await second.locator('#languagePreferences [type="submit"]').isEnabled());
        await second.click('[data-settings-section="keyboard-shortcuts"]');
        await second.locator("#shortcutsEnabled").waitFor();
        await expectSearch(second, true);
        await second.keyboard.press("Escape");

        // Don't replace an in-progress shortcut recording on the other device.
        await second.click('[data-edit="home"]');
        await second.keyboard.press("Alt+h");
        await first.click("#shortcutsEnabled");
        await expectHint(first, "");
        const fetched = second.waitForResponse(base + "/account/preferences");
        await refresh(second);
        await fetched;
        assert.match(await second.locator("#shortcutPreview").innerText(), /Alt.*H/s);
        await second.click("#cancelShortcut");
        await expectHint(second, "");
        assert.ok(!await second.isChecked("#shortcutsEnabled"));
        await expectSearch(second, false);

        await second.click("#shortcutsEnabled");
        await expectHint(second, "Alt + J");
        await first.goto(base + "/search?q=soup");
        assert.equal(await first.locator("#settingsKeyboardShortcutsPanel").count(), 0);
        await expectHint(first, "Alt + J");
        await second.click('[data-edit="search"]');
        await second.click("#removeShortcut");
        await confirm(second);
        await refresh(first);
        await expectHint(first, "");
        await second.click("#restoreShortcuts");
        await confirm(second);
        await refresh(first);
        await expectHint(first, "Ctrl + K");
        await first.keyboard.press("Control+k");
        assert.ok(await first.evaluate(() => document.activeElement.matches("[data-app-global-search]")));
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
