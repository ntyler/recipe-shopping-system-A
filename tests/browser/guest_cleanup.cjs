const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {screens, fileMode} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({hasTouch:true, reducedMotion:"reduce"});
        const errors = [];
        page.setDefaultTimeout(10000);
        page.on("pageerror", e => errors.push(e.message));
        page.on("console", m => {if (["error","warning"].includes(m.type())) errors.push(m.text().slice(0,140));});
        await page.route("**/*", route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            if (pathname === "/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
            if (origin !== base) return route.fulfill({body:""});
            if (request.method() !== "GET" && pathname !== "/account/preferences" && !pathname.startsWith("/account/admin-support/"))
                return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await page.goto(base + "/start-guests");
        const area = page.locator("[data-tool=guests]");
        const expired = area.locator("[data-guest-group=expired]");
        const orphan = area.locator("[data-guest-group=orphaned]");
        await page.locator(".um-tabs [data-open-tool=guests]").click();
        await area.waitFor();
        assert.equal(page.url(), base + "/#adminSupportSection");
        assert.match(await page.title(), /System Maintenance/);
        assert.match(await area.innerText(), /Verified/);
        const shot = async name => {
            if (screens) await page.screenshot({path:screens+(fileMode ? "/json-cleanup-" : "/cleanup-")+name+".png",animations:"disabled"});
        };
        for (const [width, theme] of [[1440,"dark"],[1920,"light"],[390,"dark"],[320,"light"]]) {
            await page.setViewportSize({width,height:980});
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode),theme);
            await area.scrollIntoViewIfNeeded();
            await shot("ready-"+width);
            await expired.locator("[data-guest-preview]").click();
            await expired.locator("form").waitFor();
            assert.match(await expired.locator("[data-guest-impact]").innerText(), /1 guest.*4 files/);
            assert.ok(await expired.locator("[type=submit]").isDisabled());
            assert.ok(await area.evaluate(e => e.scrollWidth <= e.clientWidth + 1));
            await expired.locator("form").scrollIntoViewIfNeeded();
            await shot("review-"+width);
            await expired.locator("[data-guest-cancel]").click();
            await expired.locator("form").waitFor({state:"hidden"});
        }
        await orphan.locator("[data-guest-scan]").tap();
        await orphan.getByText(/1 unmatched guest/).waitFor();
        if (fileMode) {
            assert.equal(await orphan.locator("[data-guest-preview]").count(), 0);
            await expired.locator("[data-guest-preview]").tap();
            await expired.locator("[name=approval]").fill("PURGE ALL EXPIRED GUEST DATA");
            const remove = expired.locator("[type=submit]");
            page.once("dialog", dialog => dialog.dismiss());
            await remove.tap();
            assert.ok(await remove.isEnabled());
            page.once("dialog", dialog => dialog.accept());
            await remove.tap();
            await area.getByText(/Cleanup complete/).waitFor();
            assert.equal(await expired.locator("[data-guest-preview]").count(), 0);
            await page.locator(".um-tabs [data-open-tool=log]").tap();
            await page.getByText("Expired guest cleanup", {exact:true}).waitFor();
            console.log(JSON.stringify({errors}));
            return;
        }
        await orphan.locator("[data-guest-preview]").tap();
        await orphan.locator("[name=approval]").fill("PURGE ALL EXPIRED GUEST DATA");
        const submit = orphan.locator("[type=submit]");
        assert.ok(await submit.isDisabled());
        await orphan.locator("[name=approval]").fill("PURGE ORPHANED GUEST DATA");
        assert.ok(await submit.isEnabled());
        page.once("dialog", dialog => dialog.dismiss());
        await submit.tap();
        assert.ok(await submit.isEnabled());
        page.once("dialog", dialog => dialog.accept());
        await submit.tap();
        await area.getByText(/Cleanup complete/).waitFor();
        assert.equal(await orphan.locator("[data-guest-preview]").count(),0);
        assert.ok(await expired.locator("[data-guest-preview]").isVisible());
        await page.locator(".um-tabs [data-open-tool=log]").tap();
        await page.getByText("Orphaned guest cleanup",{exact:true}).waitFor();
        console.log(JSON.stringify({errors}));
    } finally {await browser.close();}
})().catch(e => {console.error(e);process.exitCode=1;});
