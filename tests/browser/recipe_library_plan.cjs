const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(6000);
    page.on("pageerror", e=>errors.push(e.stack));
    page.on("console", m=>{ if(m.type()==="error") errors.push(m.text()); });
    page.on("dialog", d=>d.accept());
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const card = n => root.locator('.rl-card[data-recipe-url="https://example.com/dish' + n + '"]');
    const plan = root.locator(".rl-bulk [data-action=plan]");
    const dialog = page.locator("#libraryMealPlan");
    const apply = dialog.locator(".lp-apply:enabled");
    const item = n => dialog.locator(".lp-items article").nth(n);
    const notice = page.locator(".eh-notice");
    const checked = root.locator("[data-recipe-batch-select]:checked");
    async function choose() {
        await root.locator('.rl-toolbar [data-action="select"]').click();
        assert.ok(await plan.isDisabled());
        for (const n of [0,1]) await card(n).locator("input[type=checkbox]").check();
    }
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    async function fits(locator) {
        assert.ok(await locator.evaluate(el=>{
            const rect=el.getBoundingClientRect();
            return rect.x>=-1 && rect.right <= innerWidth+1 && rect.bottom<=innerHeight+1 &&
                rect.top >= -1 && el.scrollWidth<=el.clientWidth+1 && el.contains(document.elementFromPoint(
                    rect.x+rect.width/2, rect.y+rect.height/2));
        }),"Control must fit and be reachable: "+locator);
    }
    try {
        await page.goto(base + "/recipes#recipesPage");
        await root.locator("[data-collection]").waitFor();
        assert.match(await page.title(),/Recipes|AI Pantry/);
        await choose();
        for(const width of [390,320,430,768,1366,1920]){
            await page.setViewportSize({width,height:width>1500?1080:width===1366?768:844});
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),[320,768,1366].includes(width)?"light":"dark");
            await plan.scrollIntoViewIfNeeded();
            await shot("selection-"+width);
            await fits(plan);
            await plan.click();
            await apply.waitFor();
            await shot("meal-"+width);
            await fits(apply);
            assert.ok(await dialog.locator(".lp-scroll").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            assert.ok(await dialog.locator("[data-shop]").isChecked());
            assert.ok(await dialog.locator("[data-pantry]").isChecked());
            assert.equal(await dialog.locator(".lp-items article").count(),2);
            await dialog.locator(".lp-back").click();
            assert.equal(await checked.count(),2);
        }
        await page.setViewportSize({width:390,height:844});
        await plan.click();
        await apply.waitFor();
        const shared=dialog.locator(".lp-shared");
        await shared.locator('[data-schedule-mode="days"]').click();
        await shared.locator('[data-schedule-action="date"][aria-pressed="false"]').last().click();
        assert.match(await dialog.locator(".lp-total").innerText(),/2 days/);
        await item(1).locator(".lp-remove").click();
        assert.equal(await dialog.locator(".lp-items article").count(),1);
        await page.keyboard.press("Escape");
        assert.equal(await checked.count(),2);
        await plan.click();
        await apply.waitFor();
        await shared.locator('[data-schedule-portion-mode="family"]').click();
        await shared.locator('[data-schedule-mode="range"]').click();
        await shared.locator('[data-schedule-field="start-date"]').fill("2035-01-05");
        await shared.locator('[data-schedule-field="end-date"]').fill("2035-01-06");
        await shared.locator('[data-schedule-field="end-date"]').blur();
        await apply.click();
        await dialog.locator(".lp-review").waitFor();
        assert.match(await dialog.locator(".lp-review").innerText(),/Alex × 1.*Sam × 1/);
        assert.match(await dialog.locator(".lp-total").innerText(),/2 recipes · 2 days · 2 meals/);
        await dialog.locator(".lp-back").click();
        await page.keyboard.press("Escape");
        await plan.click();
        await apply.waitFor();
        const amount=item(0).locator(".lp-stepper input");
        const before = Number(await amount.inputValue());
        await item(0).locator(".lp-stepper button").last().click();
        assert.equal(Number(await amount.inputValue()),before+1);
        await dialog.locator("[data-mode=separate]").click();
        const date = item(0).locator('[data-schedule-field=single-date]');
        await date.fill("2035-01-05");
        await date.blur();
        await shot("meal-separate");
        await dialog.locator("[data-mode=together]").click();
        assert.equal(Number(await amount.inputValue()),before+1);
        await dialog.locator("[data-mode=separate]").click();
        assert.equal(await date.inputValue(),"2035-01-05");
        await item(0).locator(".lp-copy").click();
        await item(1).getByText("Edit schedule").click();
        assert.equal(await item(1).locator('[data-schedule-field=single-date]').inputValue(),"2035-01-05");
        await dialog.locator("[data-mode=together]").click();
        await dialog.locator("[data-shop]").uncheck();
        assert.ok(await dialog.locator("[data-pantry]").isDisabled());
        await dialog.locator("[data-shop]").check();
        await apply.click();
        await dialog.locator(".lp-review .lp-line").first().waitFor();
        assert.equal(await dialog.locator(".lp-line").count(),3);
        await shot("meal-review");
        await dialog.locator(".lp-back").click();
        assert.equal(Number(await amount.inputValue()),before+1);
        await apply.click();
        await dialog.locator(".lp-review").waitFor();
        await apply.click();
        await notice.getByText("View Meal Planner").waitFor();
        assert.equal(await checked.count(),0);
        await card(0).locator(".in-cart").waitFor();
        for (const n of [0,1]) await card(n).locator(".rl-scheduled.in-plan").waitFor();
        await shot("meal-saved");
        await notice.getByText("Undo").click();
        await notice.getByText("Redo").waitFor();
        await card(0).locator(".rl-cart:not(.in-cart)").waitFor();
        for (const n of [0,1]) assert.equal(await card(n).locator(".rl-scheduled").innerText(),"Add to meal plan");
        await notice.getByText("Redo").click();
        await card(1).locator(".in-cart").waitFor();
        await card(1).locator(".rl-scheduled.in-plan").waitFor();
        await choose();
        // The Redo notice can still be visible when the user re-enters selection.
        await fits(root.locator(".rl-bulk [data-action=cancel]"));
        await fits(plan);
        await plan.click();
        await apply.waitFor();
        await item(1).locator(":scope > select").selectOption("skip");
        await apply.click();
        await dialog.getByText(/is already scheduled/).waitFor();
        await item(0).locator(":scope > select").selectOption("adjust");
        await item(0).locator("[data-schedule-field=single-meal]").selectOption("lunch");
        await dialog.locator("[data-shop]").uncheck();
        await apply.click();
        await dialog.locator(".lp-review").getByText(/Lunch/).waitFor();
        await apply.click();
        await dialog.waitFor({state:"detached"});
        await card(0).locator(".rl-scheduled").getByText(/Lunch/).waitFor();
        await root.locator("[data-view=list]").click();
        await choose();
        await plan.click();
        await apply.waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),2);
        await dialog.locator(".lp-close").click();
        assert.equal(await checked.count(),2);
        console.log(JSON.stringify({errors}));
    } catch(e) {
        await shot("meal-error");
        console.error(errors,e.stack,(await dialog.innerText({timeout:200}).catch(()=>"")).slice(-800));
        process.exitCode=1;
    } finally {await browser.close();}
})();
