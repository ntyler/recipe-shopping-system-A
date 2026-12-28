// Real workspace navigation, 1,000 rows without scrolling and explicit master actions.
const {chromium} = require(process.argv[1]);
const fs = require("fs");
const assert = require("node:assert/strict");
const {cookie} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "msedge"});
    try {
        const context = await browser.newContext({viewport: {width: 1440, height: 900}, reducedMotion: "reduce"});
        await context.addCookies([{...cookie, url: base}]);
        await context.route("**/*", route => {
            const url = new URL(route.request().url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({body: "", contentType: "application/javascript"});
            return route.continue();
        });
        const page = await context.newPage(), errors = [];
        page.setDefaultTimeout(20000);
        page.on("pageerror", e => errors.push(e.message));
        page.on("dialog", d => d.accept());
        const path = base + "/admin/master-data/restaurant-sources";
        const click = action => page.locator('[data-rs="' + action + '"]:visible').first().click();
        const name = page.locator('[data-restaurant-edit-field="restaurant_name"]');
        const rows = page.locator("#sourceRows tr");
        const search = page.getByRole("searchbox", {name: "Search restaurant sources"});
        await page.goto(path);
        await page.waitForFunction(() => document.querySelectorAll("#sourceRows tr").length === 1000);
        assert.equal(await page.evaluate(() => document.querySelector("main").scrollTop), 0);
        await search.fill("0999");
        await page.waitForFunction(() => document.querySelectorAll("#sourceRows tr").length === 1);
        assert.match(await rows.first().innerText(), /Dining Room 0999/);
        await click("edit");
        await name.waitFor();
        assert.equal(await name.inputValue(), "Dining Room 0999");
        await name.fill("Bistro 0999");
        await page.locator("[data-restaurant-edit-save]").click();
        await page.getByText("Bistro 0999", {exact:true}).waitFor();
        assert.equal(await search.inputValue(), "0999");
        await click("more");
        await click("archive");
        await click("restore");
        await rows.locator('[data-rs="edit"]').waitFor();

        await search.fill("");
        await click("add");
        await name.fill("New Cafe");
        await page.locator("[data-restaurant-edit-save]").click();
        await page.waitForFunction(() => document.querySelectorAll("#sourceRows tr").length === 1001);
        await search.fill("New Cafe");
        await page.getByText("New Cafe", {exact:true}).waitFor();
        await page.setViewportSize({width: 375, height: 667});
        await page.evaluate(() => window.aiPantryTheme.setPreference("light", {persist:false}));
        assert.ok(await page.locator(".rs-directory").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await click("duplicates");
        await click("review");
        await click("preview");
        await page.locator("#mergeConfirm").check();
        await click("merge");
        await page.locator(".rs-directory dialog").waitFor({state:"hidden"});
        await page.locator("#sourceFilter").selectOption({label:"Archived"});
        await page.getByText("Merged", {exact:true}).waitFor();
        await page.goto(path + "?edit_restaurant_id=999");
        await name.waitFor();
        assert.equal(await name.inputValue(), "Bistro 0999");
        await page.keyboard.press("Escape");
        await name.waitFor({state:"hidden"});
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
