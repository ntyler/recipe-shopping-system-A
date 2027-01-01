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
    page.on("console", m=>{ if(["warning","error"].includes(m.type())) errors.push(m.text()); });
    page.on("dialog", d=>d.accept());
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/fixture-cover/0")
            return route.fulfill({path:"PushShoppingList/static/images/ai-pantry-home-hero.png"});
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const card = n => root.locator('.rl-card[data-recipe-url="https://example.com/dish' + n + '"]');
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
    const dialog = page.locator("#libraryMealPlan");
    const badge = n => card(n).locator(".rl-scheduled");
    const cart = n => card(n).locator(".rl-cart");
    const view = root.locator("[data-collection]");
    const notice = page.locator(".eh-notice");
    const meals = dialog.locator(".lp-scroll article");
    const apply = dialog.locator(".lp-apply:enabled");
    const checked = root.locator("[data-recipe-batch-select]:checked");
    const open = async n => {
        await badge(n).tap();
        await meals.first().waitFor();
    };
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.context().addCookies([{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
        await page.goto(base + "/recipes#recipesPage", {waitUntil:"domcontentloaded",timeout:30000});
        await view.waitFor();
        assert.equal(new URL(page.url()).pathname,"/recipes");
        assert.match(await page.title(),/Recipes/);
        await shot("first-screen");
        assert.equal(await view.inputValue(), "all");
        assert.equal(await root.locator(".rl-scheduled.in-plan").count(), 2);
        assert.match(await badge(0).innerText(),/Today · Breakfast \+1\smore/);
        assert.equal(await cart(0).innerText(),"Add to cart");
        assert.equal(await cart(1).innerText(),"In cart");
        assert.equal(await badge(2).innerText(),"Add to meal plan");
        assert.equal(await cart(2).innerText(),"In cart");
        assert.equal(await badge(3).innerText(),"Add to meal plan");
        assert.equal(await cart(3).innerText(),"Add to cart");
        assert.match(await view.innerText(),/In Meal Plan \(2\)/);
        for (const [key,n] of [["planned",2],["unplanned",12],["this-week",2],["next-week",0]]) {
            await view.selectOption(key);
            assert.equal(await root.locator(".rl-grid > *").count(),n);
        }
        await root.getByText("No recipes are scheduled for next week.").waitFor();
        await root.getByRole("button",{name:"View All Recipes"}).click();
        assert.equal(await view.inputValue(),"all");
        for (const width of [390,320,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width>1500?1080:width===1366?768:844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                for (const n of [3,2,1,0]) {
                    await card(n).locator(".recipe-membership").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
                    await fits(badge(n));
                    await fits(cart(n));
                    const a = await badge(n).boundingBox(), b = await cart(n).boundingBox();
                    assert.ok(a.height>=44 && b.height>=44 && (a.y+a.height<=b.y || a.x+a.width<=b.x));
                    if (n===0 || n===2) await shot((n?"unscheduled-":"cards-")+theme+"-"+width);
                }
                const position = (await badge(0).boundingBox()).y;
                await open(0);
                await dialog.locator(".lp-thumb img").evaluate(img=>img.decode());
                assert.equal(await meals.count(),2);
                assert.match(await dialog.innerText(),/Alex × 4/);
                assert.match(await dialog.innerText(),/Pack extra sauce/);
                assert.match(await meals.first().locator("a").getAttribute("href"),/meal_week=2035-01-02/);
                await fits(apply);
                assert.ok(await dialog.locator(".lp-scroll").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                await shot("schedule-"+theme+"-"+width);
                await page.keyboard.press("Escape");
                assert.ok(await badge(0).evaluate(el=>document.activeElement === el));
                assert.ok(Math.abs((await badge(0).boundingBox()).y-position) < 3);
            }
        }
        await page.setViewportSize({width:390,height:844});
        await cart(1).tap();
        const review = root.locator(".rl-review");
        await review.getByText(/Meal plan quantities are protected/).waitFor();
        assert.deepEqual(await review.locator("select option").evaluateAll(items=>items.map(o=>o.value)),["add","skip"]);
        await shot("protected-cart");
        await review.locator("[data-open-list]").click();
        await page.locator('[data-shop="list"]:visible').waitFor();
        await page.locator('[data-shop="close"]:visible').first().click();
        await root.locator("[data-view=list]").click();
        await root.locator(".rl-toolbar [data-action=select]").click();
        await card(1).locator("input[type=checkbox]").check();
        await badge(0).evaluate(el=>el.scrollIntoView({block:"center"}));
        await shot("list-selection");
        await open(0);
        await dialog.getByText("Schedule again").click();
        await dialog.locator(".lp-items article").waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),1);
        const againDate = dialog.locator(".lp-shared [data-schedule-field=single-date]");
        await againDate.fill("2035-01-09");
        await againDate.blur();
        await dialog.locator("[data-shop]").uncheck();
        await apply.click();
        await dialog.locator(".lp-review").waitFor();
        await apply.click();
        await badge(0).getByText(/\+2\smore/).waitFor();
        assert.match(await view.innerText(),/Planned Next Week \(1\)/);
        assert.equal(await cart(0).innerText(),"Add to cart");
        await notice.getByText("Undo").click();
        await badge(0).getByText(/\+1\smore/).waitFor();
        assert.equal(await checked.count(),1);
        await open(0);
        await meals.first().getByText("Edit",{exact:true}).click();
        const slot = dialog.locator(".lp-items [data-schedule-field=single-meal]");
        await slot.waitFor();
        assert.equal(await slot.inputValue(),"breakfast");
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("edit-occurrence");
        await slot.selectOption("snack");
        await apply.click();
        await dialog.locator(".lp-review").getByText(/Snack/).waitFor();
        await apply.click();
        await badge(0).getByText(/Snack/).waitFor();
        assert.equal(await checked.count(),1);
        assert.equal(await cart(0).innerText(),"Add to cart");
        await open(1);
        assert.match(await meals.first().innerText(),/Prep batch/);
        await meals.first().getByText("Remove",{exact:true}).click();
        await shot("remove-confirm");
        await dialog.getByText("Cancel").click();
        assert.equal(await meals.count(),1);
        await meals.first().getByText("Remove",{exact:true}).click();
        await dialog.getByText("Remove this meal").click();
        await badge(1).getByText("Add to meal plan").waitFor();
        assert.equal(await cart(1).innerText(),"In cart");
        await notice.getByText("Undo").click();
        await badge(1).getByText("In meal plan").waitFor();
        await notice.getByText("Redo").click();
        await badge(1).getByText("Add to meal plan").waitFor();
        assert.equal(await checked.count(),1);
        await view.selectOption("planned");
        await page.clock.setFixedTime(new Date("2035-01-03T08:00:00"));
        await page.evaluate(()=>{
            const other = new BroadcastChannel("workspace-history");
            other.postMessage("planner");
            other.close();
        });
        await badge(0).getByText(/Today · Lunch/).waitFor();
        await page.clock.setFixedTime(new Date("2035-01-04T08:00:00"));
        await page.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
        await root.getByText("No recipes are scheduled yet.").waitFor();
        assert.match(await root.locator(".rl-bulk strong").innerText(),/1 selected · 1 outside/);
        await view.selectOption("all");
        assert.equal(await checked.count(),1);
        // Card actions must only target their own recipe, even during bulk selection.
        const writes = [];
        page.on("request", r=>{
            if (new URL(r.url()).pathname === "/api/meal-plan/batches/bulk") writes.push(r.postDataJSON().library_action);
        });
        await badge(2).evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
        const position = (await badge(2).boundingBox()).y;
        await badge(2).tap();
        await apply.waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),1);
        assert.match(await dialog.locator(".lp-items").innerText(),/Recipe 2/);
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("add-phone");
        await page.keyboard.press("Escape");
        assert.ok(await badge(2).evaluate(el=>el===document.activeElement));
        assert.deepEqual(writes,[]);
        await badge(2).evaluate(el=>{el.click();el.click();});
        await apply.click();
        await dialog.locator(".lp-review").getByText("Meal plan only").waitFor();
        await apply.evaluate(el=>{el.click();el.click();});
        await badge(2).getByText("In meal plan").waitFor();
        assert.deepEqual(writes,["review","save"]);
        assert.ok(Math.abs((await badge(2).boundingBox()).y-position)<3);
        assert.equal(await cart(2).innerText(),"In cart");
        assert.equal(await checked.count(),1);
        await notice.getByText("Undo").click();
        await badge(2).getByText("Add to meal plan").waitFor();
        await notice.getByText("Redo").click();
        await badge(2).getByText("In meal plan").waitFor();
        // A partial refresh should keep the last known state until a retry succeeds.
        await page.route("**/api/recipe-library/cart*", route=>route.fulfill({json:{ok:true,recipes:{},meal_plans:{}}}),{times:1});
        await page.evaluate(()=>window.dispatchEvent(new Event("recipe-cart-changed")));
        const error = root.locator(".rl-membership-error");
        await error.waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        await error.locator("button").click();
        await error.waitFor({state:"hidden"});
        assert.equal(await checked.count(),1);
        // A past meal doesn't block a new plan. Opting into shopping changes both statuses.
        await view.selectOption("unplanned");
        await badge(0).evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
        const before = (await card(0).boundingBox()).y;
        await badge(0).tap();
        await apply.waitFor();
        assert.doesNotMatch(await dialog.innerText(),/Already planned/);
        await dialog.locator("[data-shop]").check();
        await apply.click();
        await dialog.locator(".lp-review").getByText("Shopping cart",{exact:true}).waitFor();
        await apply.click();
        await card(0).waitFor({state:"detached"});
        assert.equal(await view.inputValue(),"unplanned");
        assert.ok(Math.abs((await card(1).boundingBox()).y-before)<3);
        assert.equal(await checked.count(),1);
        await view.selectOption("planned");
        await badge(0).getByText("In meal plan").waitFor();
        assert.equal(await cart(0).innerText(),"In cart");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch(e) {
        await shot("status-error");
        console.error(errors,e.stack,(await dialog.innerText({timeout:200}).catch(()=>"")).slice(-600));
        process.exitCode=1;
    } finally {await browser.close();}
})();

