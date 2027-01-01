const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1440,height:920}, reducedMotion:"reduce"});
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [];
        page.on("pageerror", e => errors.push(e.message));
        let fail = true;
        await page.route("**/*", route => {
            const request = route.request();
            const url = new URL(request.url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js") {
                return route.fulfill({body:"",contentType:"text/javascript"});
            }
            if (fail && request.headers()["x-master-row-ids"]) {
                fail = false;
                return route.fulfill({status:503, body:"Unavailable"});
            }
            return route.continue();
        });
        const rows = page.locator("[data-master-record-id], .has-library-preview");
        const display = page.locator("[data-library-display]");
        const done = () => page.locator('[data-library-status][data-state="done"]').waitFor({state:"attached"});
        const ingredients = base + "/admin/master-data/ingredients";
        await page.goto(ingredients);
        const retry = page.locator("[data-library-status] button");
        await retry.waitFor();
        const name = page.locator("[data-ingredient-row-name]").first();
        await name.fill("Unsaved test name");
        await retry.click();
        await done();
        assert.equal(await name.inputValue(), "Unsaved test name");
        assert.equal(await rows.count(), 113);
        assert.equal(await rows.evaluateAll(list => new Set(list.map(r => r.dataset.masterRecordId || r.dataset.masterSlot)).size), 113);
        await page.locator("[data-ingredient-row-cancel]").first().click();
        const last = await rows.last().evaluate(row => {
            row.scrollIntoView({block:"center"});
            return row.dataset.masterRecordId || row.dataset.masterSlot;
        });
        await page.locator('[data-master-record-id="' + last + '"] [data-ingredient-row-name]').waitFor();
        await page.locator(".library-back-top").click();
        await display.selectOption("50");
        await page.waitForURL(/limit=50/);
        await done();
        assert.equal(await rows.count(), 50);
        await page.goto(ingredients);
        await done();
        assert.equal(await display.inputValue(), "50");
        await page.evaluate(() => { window.originalPanel = document.getElementById("settingsMasterDataPanel"); });
        await page.locator('.master-data-tabs a[href$="/equipment"]').click();
        await page.waitForURL("**/admin/master-data/equipment");
        await done();
        assert.equal(await display.inputValue(), "all");
        assert.equal(await rows.count(), 113);
        assert.ok(await page.evaluate(() => window.originalPanel === document.getElementById("settingsMasterDataPanel")));
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode=1;});
