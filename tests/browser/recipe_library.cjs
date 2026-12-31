const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const base = process.argv[2];
const cookie = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1600,height:960},reducedMotion:"reduce"});
    page.setDefaultTimeout(9000);
    const errors = [], purged = [], messages = [], requestedCovers = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["error","warning"].includes(message.type())) errors.push([message.text(), message.location().url]);
    });
    let confirm = false;
    page.on("dialog", async dialog => {
        messages.push(dialog.message());
        if (confirm) await dialog.accept();
        else await dialog.dismiss();
    });
    await page.context().addCookies([{...cookie,url:base}]);
    const covers = JSON.parse(process.env.RECIPE_TEST_COVERS || "[]");
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname.startsWith("/fixture-cover/")) {
            requestedCovers.push(pathname);
            const cover = covers[Number(pathname.split("/").at(-1))];
            return cover ? route.fulfill({path:cover}) : route.fulfill({path:"PushShoppingList/static/images/ai-pantry-home-hero.png"});
        }
        if (pathname === "/purge_recipe") {
            purged.push(route.request().postDataJSON().url);
            return route.fulfill({json:{ok:true}});
        }
        if (pathname === "/remove_recipe" || pathname === "/api/recipe_urls/clear" || pathname.startsWith("/api/jobs/create")) {
            errors.push("Unexpected write " + pathname);
            return route.abort();
        }
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const cards = root.locator(".rl-card");
    const display = root.locator("[data-display]");
    const count = n => page.waitForFunction(n => document.querySelectorAll(".rl-grid > .rl-card").length === n, n);
    const first = cards.first();
    const click = selector => root.locator(selector).click();
    const action = name => click('[data-action="' + name + '"]:visible');
    const shot = async name => {
        if (!process.env.RECIPE_SCREENSHOTS) return;
        await page.evaluate(() => Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations === 1).map(a => a.finished.catch(() => {}))));
        await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + "/rl-" + name + ".png"});
    };
    try {
        await page.goto(base + "/#currentRecipeUrlLogCard");
        await first.waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        // No scroll or user action should be necessary to finish the collection.
        assert.equal(await display.inputValue(),"all");
        await count(27);
        await page.waitForFunction(() => {
            const images = [...document.querySelectorAll("#recipesPage .rl-photo img")];
            return images.length === 12 && images.every(img => img.complete && img.naturalWidth);
        });
        assert.equal(await root.locator(".rl-results").innerText(),"Showing all 27 recipes");
        assert.ok(await root.locator(".rl-pagination").isHidden());
        assert.equal(await cards.last().locator(".rl-photo img").count(),0);
        assert.equal(new Set(requestedCovers).size,12);
        await root.locator("[data-order]").selectOption("desc");
        await count(27);
        await root.locator("[name=query]").fill("tarragon");
        await count(1);
        assert.equal(await first.locator("h3").innerText(),"Recipe 26");
        await root.locator("[name=query]").fill("");
        await count(27);
        await root.locator("[data-order]").selectOption("manual");
        await count(27);
        assert.equal(requestedCovers.length,12, "Sorting and filtering should reuse loaded covers");
        await click(".rl-toolbar [data-action=select]");
        await action("visible");
        const visible = await page.evaluate(() => selectedRecipeBatchUrls({}).length);
        assert.ok(visible > 0 && visible < 27);
        await action("matches");
        assert.equal(await page.evaluate(() => selectedRecipeBatchUrls({}).length),27);
        await action("cancel");
        await cards.last().scrollIntoViewIfNeeded();
        await action("top");
        await page.waitForFunction(() => document.querySelector("[data-app-content]").scrollTop < 20);
        for (const size of ["48","96","24"]) {
            await display.selectOption(size);
            await count(Math.min(Number(size),27));
        }
        assert.equal(await page.locator("#recipeEditModal").count(),0);
        assert.equal(await root.locator(".rl-ingredients button").first().locator("span").innerText(),"27");
        assert.ok(await first.locator("img").evaluate(img => img.complete && img.naturalWidth > 0));
        await shot("desktop");
        await click("[data-quick=added]");
        assert.equal(await first.locator("h3").innerText(),"Recipe 26");
        await root.locator("[data-order]").selectOption("manual");
        await click(".rl-toolbar [popovertarget]");
        const hideBadges = root.locator("[data-current-recipes-ai-inferred-toggle]");
        assert.ok(await hideBadges.isChecked());
        assert.ok(await cards.nth(1).locator("[data-inferred]").isHidden());
        await shot("recipe-tools");
        await hideBadges.uncheck();
        assert.ok(await cards.nth(1).locator("[data-inferred]").isVisible());
        await page.keyboard.press("Escape");
        await page.mouse.click(700,115);
        await page.setViewportSize({width:390,height:844});
        await shot("phone");
        await first.locator("[data-menu=actions]").click();
        const menu = first.locator("[data-popup=actions]");
        await menu.waitFor();
        const rect = await menu.boundingBox();
        assert.ok(rect.x >= 0 && rect.x + rect.width <= 390 && rect.y >= 0 && rect.y + rect.height <= 844,JSON.stringify(rect));
        await page.keyboard.press("Escape");
        await menu.waitFor({state:"hidden"});
        await page.setViewportSize({width:1600,height:960});
        await first.locator("[data-action=details]").click();
        assert.ok(await first.locator("select").isVisible());
        assert.match(await first.locator("[data-edit]:visible").getAttribute("href"),/#recipe-editor$/);
        await first.locator("[data-menu=book]").click();
        await first.locator("[data-popup=book]").waitFor();
        await page.keyboard.press("Escape");
        await first.locator("[data-menu=actions]").click();
        assert.equal(await menu.locator("form[action='/remove_recipe']").count(),0);
        assert.ok(await menu.locator("[data-cart=add]").isVisible());
        await page.keyboard.press("Escape");
        await first.locator("[data-menu=actions]").click();
        await menu.locator("form[action='/purge_recipe'] button").click();
        assert.match(messages.pop(),/Permanently purge .*Papas.*every cookbook/);
        await page.keyboard.press("Escape");
        await click("[data-view=list]");
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await shot("list");
        const savedScale = page.waitForResponse(r => r.url().endsWith("/api/recipe_quantity"));
        await first.locator("select").selectOption({label:"2x"});
        assert.ok((await savedScale).ok());
        await first.locator("select[data-last-saved-value='2']").waitFor();
        await first.locator("[data-menu=book]").click();
        const moved = page.waitForResponse(r => r.url().endsWith("/api/cookbooks/move_recipes"));
        await first.getByText("Remove cookbook assignment",{exact:true}).click();
        assert.ok((await moved).ok());
        await first.locator("[data-menu=book]").filter({hasText:"Unclassified"}).waitFor();
        assert.equal(await first.locator("select option:checked").innerText(),"2x");
        const rating = page.waitForResponse(r => r.url().endsWith("/api/recipe_preview/rating"));
        await first.locator("[data-star='4']").click();
        assert.ok((await rating).ok());
        await first.locator('[data-star="4"][aria-pressed=true]').waitFor();
        await click(".rl-toolbar [data-action=select]");
        await first.locator("input[type=checkbox]").check();
        await action("next");
        await count(3);
        await cards.nth(1).locator("input[type=checkbox]").check();
        assert.match(await root.locator(".rl-bulk strong").innerText(),/2 selected.*1 outside/);
        assert.deepEqual(await page.evaluate(() => selectedRecipeBatchUrls({stubsOnly:true})),[baseUrl(25)]);
        assert.deepEqual(await page.evaluate(() => menuStubRecipeUrlsForSection("Specials")),[baseUrl(25)]);
        await click("[data-view=grid]");
        await root.locator("[name=query]").fill("tarragon");
        await page.waitForFunction(() => document.querySelectorAll("#recipesPage .rl-card").length === 1);
        assert.equal(await first.locator("h3").innerText(),"Recipe 26");
        await action("matches");
        assert.match(await root.locator(".rl-bulk strong").innerText(),/3 selected.*2 outside/);
        assert.ok(await root.locator(".rl-bulk [data-cart=remove]").isDisabled());
        await click(".rl-bulk [data-cart=add]");
        assert.equal(await root.locator(".rl-review-recipes section").count(),3);
        await page.keyboard.press("Escape");
        await action("reset");
        await root.locator("[data-order]").selectOption("desc");
        await first.locator("[data-menu=actions]").click();
        assert.ok(await menu.locator('[data-move="1"]').isDisabled());
        await page.keyboard.press("Escape");
        await click(".rl-toolbar [popovertarget]");
        await click("#rl-tools [data-action=reorder]");
        const order = page.waitForResponse(r => r.url().endsWith("/api/recipe_urls/reorder"));
        await first.locator('.rl-move [data-move="1"]').click();
        const saved = await order;
        assert.ok(saved.ok());
        assert.equal(saved.request().postDataJSON().urls.length,27);
        assert.equal(saved.request().postDataJSON().urls[1],baseUrl(0));
        await first.locator("h3").filter({hasText:"Yuca"}).waitFor();
        await cards.nth(2).evaluate(node => node.scrollIntoView({block:"center"}));
        await shot("reorder");
        const dragged = page.waitForResponse(r => r.url().endsWith("/api/recipe_urls/reorder"));
        await cards.nth(2).locator("[draggable=true]").dragTo(cards.nth(3));
        assert.equal((await dragged).request().postDataJSON().urls[3],baseUrl(2));
        await cards.nth(2).locator("h3").filter({hasText:"Anticucho"}).waitFor();
        await page.reload();
        await first.waitFor();
        assert.equal(await display.inputValue(),"24");
        assert.match(await first.locator("h3").innerText(),/Yuca/);
        assert.ok(!await hideBadges.isChecked());
        assert.ok(await first.locator("[data-inferred]").isVisible());
        assert.equal(await cards.nth(1).locator("[data-star='4']").getAttribute("aria-pressed"),"true");
        await click(".rl-toolbar [data-action=select]");
        await first.locator("input[type=checkbox]").check();
        await action("next");
        await first.locator("input[type=checkbox]").check();
        await click(".rl-bulk [popovertarget=rl-tools]");
        await action("purge");
        assert.match(messages.pop(),/Permanently purge 2.*1 outside/);
        assert.equal(purged.length,0);
        confirm = true;
        await click(".rl-bulk [popovertarget=rl-tools]");
        await Promise.all([page.waitForEvent("load"),action("purge")]);
        assert.deepEqual(purged,[baseUrl(1),baseUrl(24)]);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        console.error(errors,messages,await page.title(),page.url());
        throw error;
    } finally { await browser.close(); }
    function baseUrl(i) { return "https://example.com/dish" + i; }
})().catch(error => { console.error(error); process.exitCode=1; });
