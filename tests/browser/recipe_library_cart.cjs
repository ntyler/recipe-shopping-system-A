const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(10000);
    page.on("pageerror", error => errors.push(error.stack));
    page.on("console", message => {
        if (message.type() === "error") errors.push(message.text());
    });
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const view = root.locator("[data-collection]");
    const card = n => root.locator('.rl-card[data-recipe-url="https://example.com/dish' + n + '"]');
    const review = root.locator(".rl-review");
    const apply = review.locator("[data-apply]:enabled");
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png", animations:"disabled"
        });
    }
    try {
        await page.goto(base + "/recipes#recipesPage", {waitUntil:"domcontentloaded",timeout:30000});
        await view.waitFor();
        assert.match(await page.title(),/Recipes|AI Pantry/);
        assert.equal(await view.inputValue(),"all");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await shot("recipes-phone");
        await view.selectOption("imported");
        assert.equal(await root.locator(".rl-card").count(),1);
        assert.equal(await card(1).count(),1);
        await view.selectOption("all");
        await card(0).locator(".rl-cart").tap();
        await apply.waitFor();
        await review.locator("input").fill("8");
        await apply.waitFor();
        await shot("review-phone");
        assert.ok(await review.evaluate(el=>el.scrollWidth <= el.clientWidth));
        await apply.tap();
        await card(0).locator(".in-cart").waitFor();
        await page.locator(".eh-notice").getByText("Undo").tap();
        await card(0).locator(".rl-cart:not(.in-cart)").waitFor();
        await page.locator(".eh-notice").getByText("Redo").tap();
        await card(0).locator(".in-cart").waitFor();
        await view.selectOption("cart");
        assert.equal(await root.locator(".rl-card").count(),1);
        await card(0).locator(".rl-cart").tap();
        await review.getByText(/Direct · 2× · 8 servings/).waitFor();
        await review.locator("select").selectOption("adjust");
        assert.equal(await review.locator("input").inputValue(),"8");
        await review.getByText("Cancel").tap();
        await view.selectOption("outside");
        assert.equal(await card(0).count(),0);
        await view.selectOption("all");
        await page.setViewportSize({width:1440,height:960});
        await root.locator('.rl-toolbar [data-action="select"]').click();
        for (const n of [0,1]) await card(n).locator("input[type=checkbox]").check();
        await root.locator(".rl-bulk [data-cart=add]").click();
        await apply.waitFor();
        assert.equal(await review.locator("select").first().inputValue(),"skip");
        await shot("review-desktop");
        await apply.click();
        await card(1).locator(".in-cart").waitFor();
        assert.ok(await root.locator(".rl-bulk").isHidden());
        assert.equal(await root.locator("[data-recipe-batch-select]:checked").count(),0);
        await view.selectOption("used");
        assert.equal(await root.locator(".rl-card").count(),2);
        await card(0).locator("[data-menu=actions]").click();
        await card(0).locator("[data-cart=remove]").click();
        await apply.click();
        await card(0).locator(".rl-cart:not(.in-cart)").waitFor();
        await view.selectOption("cart");
        assert.equal(await root.locator(".rl-card").count(),1);
        await view.selectOption("all");
        await page.reload();
        await card(1).locator(".in-cart").waitFor();
        assert.equal(await view.inputValue(),"all");
        await shot("recipes-desktop");
        await page.evaluate(() => window.recipeLibrary.queueImport({recipe_urls:["https://example.com/dish2"]}));
        await apply.waitFor();
        assert.match(await review.innerText(), /Recipe 2/);
        await review.getByText("Cancel").click();
        await card(2).locator(".rl-cart:not(.in-cart)").waitFor();
        // Only direct contributions can be removed from a mixed selection.
        await root.locator('.rl-toolbar [data-action="select"]').click();
        for (const n of [1,2]) await card(n).locator("h3 a").click();
        const remove = root.locator(".rl-bulk [data-cart=remove]");
        await remove.click();
        await apply.waitFor();
        assert.match(await review.innerText(), /No direct quantity to remove/);
        await page.keyboard.press("Escape");
        assert.equal(await root.locator("[data-recipe-batch-select]:checked").count(),2);
        await remove.click();
        await apply.click();
        await card(1).locator(".rl-cart:not(.in-cart)").waitFor();
        assert.ok(await root.locator(".rl-bulk").isHidden());
        await page.locator(".eh-notice").getByText("Undo").click();
        await card(1).locator(".in-cart").waitFor();
        await card(2).locator(".rl-cart:not(.in-cart)").waitFor();
        await card(1).locator(".rl-cart").click();
        await review.locator("select").selectOption("remove");
        await apply.click();
        await card(1).locator(".rl-cart:not(.in-cart)").waitFor();
        // Reuse the same dialog after a bulk action. The serving control must
        // preview the new totals without committing until the shopper applies.
        await card(5).locator(".rl-cart").click();
        await apply.click();
        await card(5).locator(".in-cart").click();
        await review.locator(".rl-check").waitFor();
        assert.equal(await review.locator("h3").innerText(),"Vuelve a la Vida");
        assert.equal(await review.locator(".rl-check details").count(),3);
        assert.equal(await review.locator(".rl-buy details").count(),2);
        assert.equal(await review.locator(".rl-covered details").count(),1);
        const qty = review.locator("footer input");
        assert.equal(await qty.inputValue(),"8");
        const increment = review.locator("[data-step='1']");
        const decrement = review.locator("[data-step='-1']");
        for (const [width,height] of [[1440,960],[390,844],[320,568],[667,375]]) {
            await page.setViewportSize({width,height});
            assert.ok(await review.evaluate(el=>[el,...el.querySelectorAll("header,.rl-review-body,footer")].every(
                node=>node.scrollWidth<=node.clientWidth+1 && node.getBoundingClientRect().bottom<=innerHeight+1)));
            if (process.env.RECIPE_SCREENSHOTS) await review.screenshot({
                path:process.env.RECIPE_SCREENSHOTS+"/cart-"+width+".png", animations:"disabled"
            });
        }
        const first = review.locator(".rl-check details").first();
        await first.locator("summary").click();
        assert.match(await first.innerText(),/Whole list needs[\s\S]*In pantry/);
        const body = review.locator(".rl-review-body");
        await body.evaluate(el=>el.scrollTop=el.scrollHeight);
        await increment.tap();
        await apply.waitFor();
        assert.equal(await qty.inputValue(),"9");
        assert.equal(await review.locator("select").inputValue(),"adjust");
        assert.ok(await review.locator("[data-open-list]").isHidden());
        await decrement.tap();
        await review.locator("[data-open-list]").waitFor();
        assert.ok(await apply.isHidden());
        await qty.fill("0");
        await review.getByRole("status").filter({hasText:"positive amount"}).waitFor();
        assert.ok(await apply.isHidden());
        await qty.fill("4");
        await apply.click();
        await review.waitFor({state:"hidden"});
        await card(5).locator(".in-cart").click();
        await review.getByText(/Direct · 0.5× · 4 servings/).waitFor();
        assert.equal(await qty.inputValue(),"4");
        await page.keyboard.press("Escape");
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("error");
        console.error(errors, e.message, await review.textContent({timeout:500}).catch(()=>""));
        process.exitCode=1;
    } finally { await browser.close(); }
})();
