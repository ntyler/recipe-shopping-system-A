// Isolated server uses fixture HTML and a stub for vision only. Never change the OS clipboard.
const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const fs = require("node:fs");
const assert = require("node:assert/strict");
const {cookie, cookbooks} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "msedge"});
    try {
        const page = await browser.newPage({viewport:{width:1440,height:960}, reducedMotion:"reduce"});
        const errors = [], writes = [];
        page.setDefaultTimeout(15000);
        await page.context().addCookies([{...cookie, url:base}]);
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => {
            if (["error", "warning"].includes(msg.type())) errors.push(msg.text());
        });
        page.on("dialog", dialog => dialog.accept());
        await page.route("**/*", route => {
            const request = route.request(), {origin, pathname} = new URL(request.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({body:"", contentType:"text/javascript"});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/api/recipe/restaurants" && request.method() === "POST") writes.push(request.postDataJSON());
            return route.continue();
        });
        const path = base + "/admin/master-data/restaurant-sources";
        const form = page.locator("[data-restaurant-edit-form]");
        const button = key => form.locator("[data-r-" + key + "]");
        const field = key => form.locator('[data-restaurant-edit-field="restaurant_' + key + '"]');
        const save = form.locator("[data-restaurant-edit-save]");
        const cancel = () => form.locator(".recipe-edit-restaurant-modal-close").click();
        const add = async () => {
            await page.locator('[data-rs="add"]:visible').first().click();
            await button("source").waitFor();
            assert.equal(await field("name").inputValue(), "");
        };
        const paste = (target, link) => target.evaluate(async (el, text) => {
            const data = new DataTransfer();
            if (text) data.setData("text/plain", text);
            else {
                const canvas = document.createElement("canvas");
                canvas.getContext("2d").fillText("Basil & Rye", 10, 25);
                const blob = await new Promise(resolve => canvas.toBlob(resolve));
                data.items.add(new File([blob], "screenshot.png", {type: "image/png"}));
            }
            el.dispatchEvent(new ClipboardEvent("paste", {bubbles:true, cancelable:true, clipboardData:data}));
        }, link);
        const screenshot = async name => {
            const dir = process.env.RESTAURANT_QA_DIR;
            if (dir) await page.screenshot({path:dir + "/" + name + ".png"});
        };
        const verifyBounds = async () => {
            for (const el of [form, form.locator(".rs-autofill"), button("source"), button("upload"), save]) {
                const rect = await el.boundingBox();
                assert.ok(rect && rect.x >= -1 && rect.x + rect.width <= page.viewportSize().width + 1, JSON.stringify(rect));
            }
            assert.ok(await form.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        };
        if (cookbooks) {
            await page.goto(base + "/cookbooks#cookbooksCard");
            assert.match(await page.title(), /Cookbooks/);
            await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
            await page.locator(".cb-library").getByRole("button", {name:"New Cookbook"}).click();
            const sheet = page.locator("#cbSheet");
            await sheet.locator(".cb-restaurant-field > button").click();
            await sheet.getByRole("button", {name:"Add new restaurant", exact:true}).click();
            await button("source").waitFor();
            await verifyBounds();
            assert.equal(await field("name").inputValue(), "");
            await button("source").fill("basil.example");
            await form.locator("[data-restaurant-fetch-button]").click();
            await button("review").waitFor();
            assert.equal(await field("city").inputValue(), "Indianapolis");
            assert.equal(await field("public_rating").inputValue(), "4.6");
            await screenshot("restaurant-cookbook");
            await cancel();
            assert.equal(writes.length, 0);
            process.stdout.write(JSON.stringify({errors}));
            return;
        }
        await page.goto(path);
        assert.ok(page.url().includes("restaurant-sources"));
        assert.ok(await page.title());
        await add();
        await verifyBounds();
        await screenshot("restaurant-empty");
        const slow = "**/restaurants/autofill";
        let release;
        const paused = new Promise(resolve => { release = resolve; });
        await page.route(slow, async route => {
            await paused;
            await route.continue().catch(() => {});
        });
        await paste(button("source"), "https://basil.example/");
        await button("stop").waitFor();
        await field("phone").fill("3175551234");
        assert.ok(await save.isDisabled());
        release();
        await button("review").waitFor();
        assert.equal(await field("phone").inputValue(), "3175551234");
        await page.unroute(slow);
        await cancel();
        await add();
        await paste(button("source"), "https://basil.example/branches");
        await button("branches").getByText(/45 Main/).waitFor();
        assert.equal(await field("phone").inputValue(), "");
        await button("branches").getByText(/45 Main/).click();
        assert.equal(await field("phone").inputValue(), "+13175550192");
        await cancel();
        await add();
        await field("name").fill("Test Restaurant");
        await paste(button("source"), "https://basil.example/");
        await button("duplicate").waitFor();
        assert.equal(await field("name").inputValue(), "Test Restaurant");
        assert.equal(await field("city").inputValue(), "Indianapolis");
        assert.equal(await field("rating").inputValue(), "");
        assert.equal(await field("public_rating").inputValue(), "4.6");
        await button("review").locator("summary").click();
        await screenshot("restaurant-review");
        const kept = button("findings").getByText("Kept yours").first();
        assert.ok(await kept.isVisible());
        await cancel();
        await add();
        await paste(field("name"), null);
        await button("review").waitFor();
        assert.equal(await field("name").inputValue(), "Basil & Rye");
        assert.equal(await field("phone").inputValue(), "+13175550141");
        assert.equal(await field("street_address").inputValue(), "25 Market St");
        assert.equal(await field("public_rating").inputValue(), "4.7");
        assert.equal(await field("public_rating_count").inputValue(), "319");
        assert.equal(await field("rating").inputValue(), "");
        assert.equal(await field("rewards_program").inputValue(), "Earn one point per dollar");
        assert.equal(await field("active_promotions").inputValue(), "");
        assert.match(await field("ordering_links").inputValue(), /doordash/);
        assert.match(await field("social_links").inputValue(), /instagram/);
        assert.equal(await form.locator('[data-restaurant-hours-day="Monday"] [data-hours-open]').inputValue(), "11:00");
        await screenshot("restaurant-draft");
        await page.setViewportSize({width:390,height:844});
        await verifyBounds();
        await screenshot("restaurant-mobile");
        await button("review").locator("summary").click();
        await button("findings").locator(".rs-finding").filter({hasText:"Friday lunch special"})
            .getByRole("button", {name:"Use value"}).click();
        assert.equal(await field("active_promotions").inputValue(), "Friday lunch special");
        assert.equal(writes.length, 0);
        await save.click();
        await form.waitFor({state:"hidden"});
        assert.equal(writes.length, 1);
        await page.setViewportSize({width:1440,height:960});
        const row = page.locator("#sourceRows tr").filter({hasText:"Basil & Rye"});
        await row.locator('[data-rs="edit"]').click();
        await form.waitFor({state:"visible"});
        await form.getByText("Refresh info").waitFor();
        assert.equal(await field("public_rating").inputValue(), "4.7");
        await paste(button("source"), "https://basil.example/");
        await button("review").waitFor();
        assert.equal(await field("public_rating").inputValue(), "4.7");
        assert.equal(await field("rating").inputValue(), "");
        await cancel();
        process.stdout.write(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
