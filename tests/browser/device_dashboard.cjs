const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const errors = [], writes = [];
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1920,height:1080}, hasTouch:true, reducedMotion:"reduce"});
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
        value:{writeText:async value => { window.testCopiedId = value; }}
    }));
    page.setDefaultTimeout(8000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["warning","error"].includes(message.type())) errors.push(message.text());
    });
    await page.route("**/*", route => {
        const request = route.request();
        const {origin, pathname} = new URL(request.url());
        if (pathname === "/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin !== base) return route.fulfill({body:""});
        if (request.method() !== "GET" && pathname !== "/account/preferences") {
            if (/admin-support|guest-cleanup|user-management/.test(pathname)) writes.push(pathname);
            return route.fulfill({json:{ok:true}});
        }
        return route.continue();
    });
    const panel = page.locator("#settingsUserManagementPanel");
    const list = panel.locator("[data-devices]");
    const row = list.locator("[data-device-status-row]");
    const chip = key => list.locator('[data-device-chip="' + key + '"]');
    const count = list.locator("[data-device-status-filter-count]");
    const snap = async name => {
        if (screens) await page.screenshot({path:screens + "/" + name + ".png", animations:"disabled"});
    };
    const done = async () => page.locator("[data-devices][aria-busy]").waitFor({state:"hidden"});
    const expectCount = async n => {
        await count.filter({hasText:"of " + n + " devices"}).waitFor();
        await done();
        assert.equal(await row.count(), Math.min(n, Number(await list.locator("[data-device-size]").inputValue())));
    };
    try {
        await page.goto(base + "/start-nav-test");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await page.locator('[data-settings-nav-button][data-settings-section=user-management]').click();
        await panel.locator("[data-view=devices]").click();
        await expectCount(33);
        assert.equal(await page.title(), "User Management · AI Pantry");
        assert.equal(new URL(page.url()).hash, "#settingsUserManagementPanel");
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(),0);
        assert.match(await row.first().innerText(), /Taylor Brooks/);
        assert.match(await chip("devices").innerText(), /32/);
        assert.match(await chip("guest").innerText(), /2/);
        assert.match(await chip("unlinked").innerText(), /30/);
        assert.doesNotMatch(await list.innerHTML(), /private-token|firebase-customer-secret/);
        await page.mouse.move(0,0);
        await snap("devices-desktop");
        const expand = row.first().getByRole("button");
        await expand.focus();
        await page.keyboard.press("Enter");
        const details = list.locator(".um-device-details:visible");
        assert.match(await details.innerText(), /Account created on/);
        await details.getByRole("button",{name:"Copy Device ID"}).click();
        assert.equal(await page.evaluate(() => window.testCopiedId), "desktop-qa-200011");
        await details.locator("summary").click();
        assert.match(await details.innerText(), /active-heartbeat/);
        await details.scrollIntoViewIfNeeded();
        await snap("devices-details");
        await expand.click();
        await list.locator("[data-device-size]").selectOption("10");
        await done();
        assert.equal(await row.count(), 10);
        await list.locator('[data-device-page="2"]').click();
        await done();
        assert.match(await count.innerText(), /11–20/);
        await list.locator("[name=q]").fill("browser-000029");
        await expectCount(1);
        assert.match(await row.first().innerText(), /000029/);
        await chip("registered").click();
        await done();
        assert.match(await row.first().innerText(), /Taylor Brooks/);
        await chip("guest").click();
        await expectCount(2);
        await row.first().getByRole("button").click();
        await details.locator("[data-guest-countdown]").waitFor();
        assert.match(await details.innerText(), /Session created on/);
        await chip("expired").click();
        await expectCount(1);
        assert.match(await row.first().innerText(), /Expired/);
        await list.locator("[data-reset-devices]").click();
        await expectCount(33);
        await list.locator("[name=sort]").selectOption("active_asc");
        await done();
        assert.match(await row.first().innerText(), /000029/);
        await list.locator("[data-device-refine]").click();
        await list.locator("[name=type]").selectOption("unlinked");
        await expectCount(30);
        await list.locator("[name=type]").selectOption("");
        await expectCount(33);
        await list.locator("[name=activity]").selectOption("unknown");
        await expectCount(1);
        await list.locator("[name=first_seen_at_from]").fill("2099-01-01");
        await list.locator("[data-device-status-empty]").waitFor();
        await list.locator("[data-reset-devices]").click();
        await expectCount(33);
        await list.locator("[data-device-refine]").click();
        await list.locator("[data-manage-guests]").click();
        const guests = page.locator('#adminSupportContent [data-tool=guests]');
        await guests.waitFor();
        assert.equal(new URL(page.url()).hash, "#adminSupportSection");
        await guests.locator("[data-view-devices]").click();
        await expectCount(33);
        assert.equal(await panel.locator("[data-view=devices]").getAttribute("aria-pressed"), "true");
        await list.locator("[name=sort]").selectOption("active_desc");
        await done();
        for (const width of [1440,1024,768,390,320]) {
            await page.setViewportSize({width, height:width > 800 ? 1000 : 860});
            for (const theme of ["light","dark"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                await list.locator("[data-device-refine]").tap();
                assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth+1), "Filter overflow at " + width);
                await list.locator("[data-device-refine]").tap();
                await row.first().evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
                if (width === 390 && theme === "dark") await snap("devices-mobile");
                if (width === 1440 && theme === "light") await snap("devices-light");
                await expand.tap();
                await details.waitFor();
                assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth+1), "Details overflow at "+width);
                assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth+1));
                await expand.tap();
            }
        }
        await panel.locator("[data-view=all]").tap();
        await panel.locator("[data-search]").waitFor();
        assert.ok(await list.isHidden());
        console.log(JSON.stringify({errors,writes}));
    } catch (error) {
        await snap("device-failure");
        console.error(error, errors, page.url());
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
