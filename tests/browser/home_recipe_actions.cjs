const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const page = await context.newPage();
    page.setDefaultTimeout(9000);
    page.on("dialog",d=>d.accept());
    const errors = [], writes = [], details = [];
    page.on("pageerror", e=>errors.push(e.stack));
    page.on("console", m=>{if (["warning","error"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    page.on("request", r=>{
        const url = new URL(r.url());
        if (url.pathname === "/api/recipe-library/cart" && url.searchParams.has("recipe_url")) details.push("cart");
        if (url.pathname === "/api/meal-plan/batches/bulk") writes.push(r.postDataJSON().library_action);
        if (url.pathname === "/api/recipe-library/cart/apply") writes.push("cart");
    });
    await context.addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    await context.route("**/*", route=>{
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/fixture-cover/0")
            return route.fulfill({path:"PushShoppingList/static/images/ai-pantry-home-hero.png"});
        return route.continue();
    });
    const home = page.locator("[data-app-home-dashboard]");
    const grid = home.locator(".app-home-recipe-grid");
    const card = n => grid.locator("[data-recent-recipe-row]").nth(n);
    const plan = n => card(n).locator(".rl-scheduled");
    const cart = n => card(n).locator(".rl-cart");
    const review = home.locator(".rl-review");
    const dialog = page.locator("#libraryMealPlan");
    const apply = dialog.locator(".lp-apply:enabled");
    const notice = page.locator(".eh-notice");
    const count = home.locator("[data-shopping-count]");
    const library = page.locator("#currentRecipeUrlLogCard.rl");
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    async function center(locator) {
        await locator.evaluate(el=>el.scrollIntoView({block:"center",inline:"start",behavior:"instant"}));
    }
    const position = async locator => locator.evaluate(el=>{
        const {x,y} = el.getBoundingClientRect();
        return [x,y,el.closest(".app-home-recipe-grid").scrollLeft];
    });
    async function stayed(locator, before) {
        const after = await position(locator);
        assert.ok(after.every((x,i)=>Math.abs(x-before[i])<=3),"Moved from "+before+" to "+after);
        assert.ok(await home.isVisible());
        assert.equal(new URL(page.url()).pathname,"/");
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(base, {waitUntil:"domcontentloaded",timeout:30000});
        await plan(0).waitFor();
        assert.equal(new URL(page.url()).pathname,"/");
        assert.match(await page.title(),/Shopping List|AI Pantry/);
        assert.equal(await grid.locator(".rl-card").count(),4);
        assert.equal(await library.count(),0);
        assert.match(await plan(0).innerText(),/Today · Breakfast \+1\smore/);
        assert.deepEqual(await grid.locator(".rl-cart").allInnerTexts(),["Add to cart","In cart","In cart","Add to cart"]);
        assert.deepEqual(await grid.locator(".rl-scheduled").evaluateAll(els=>els.map(e=>e.classList.contains("in-plan"))),
            [true,true,false,false]);
        await shot("home-initial");
        for (const width of [1366,1920,768,320,430,390]) {
            await page.setViewportSize({width,height:width>1099?960:844});
            for (const theme of ["light","dark"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await center(card(0));
                await shot("home-"+theme+"-"+width);
                assert.ok(await home.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                for (const n of [0,1,2,3]) {
                    await center(card(n).locator(".recipe-membership"));
                    for (const b of [plan(n),cart(n)]) {
                        assert.ok(await b.evaluate(el=>{
                            const r=el.getBoundingClientRect();
                            const strip=el.closest(".app-home-recipe-grid").getBoundingClientRect();
                            return r.height>=44 && r.left>=strip.left-1 && r.right<=strip.right+1 &&
                                el.scrollWidth<=el.clientWidth+1 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                        }),"Button inaccessible at "+width+" on card "+n+" "+b);
                    }
                }
            }
        }
        assert.deepEqual(details,[]);
        // Neither action may depend on visiting Recipes first.
        await center(plan(2));
        await card(2).locator("[data-action=details]").tap();
        await center(plan(2));
        const before = await position(plan(2));
        assert.ok(before[2]>0);
        await plan(2).tap();
        await apply.waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),1);
        assert.match(await dialog.locator(".lp-items").innerText(),/Recipe 2/);
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("home-plan");
        await page.keyboard.press("Escape");
        await stayed(plan(2),before);
        assert.ok(await plan(2).evaluate(el=>el===document.activeElement));
        assert.deepEqual(writes,[]);
        await plan(2).evaluate(el=>{el.click();el.click();});
        await apply.click();
        await dialog.locator(".lp-review").getByText("Meal plan only").waitFor();
        await apply.evaluate(el=>{el.click();el.click();});
        await plan(2).getByText("In meal plan").waitFor();
        await notice.getByText("Undo").waitFor();
        assert.deepEqual(writes,["review","save"]);
        assert.ok(await card(2).locator(".rl-details").isVisible());
        await stayed(plan(2),before);
        await notice.getByText("Undo").click();
        await plan(2).getByText("Add to meal plan").waitFor();
        await notice.getByText("Redo").click();
        await plan(2).getByText("In meal plan").waitFor();
        await plan(2).tap();
        await dialog.getByText("Schedule again").click();
        await apply.waitFor();
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await page.keyboard.press("Escape");
        await plan(2).tap();
        await dialog.locator("article").first().getByText("Edit",{exact:true}).click();
        await dialog.locator(".lp-items [data-schedule-field=single-meal]").selectOption("snack");
        await apply.click();
        await dialog.locator(".lp-review").getByText(/Snack/).waitFor();
        await apply.click();
        await plan(2).getByText(/Snack/).waitFor();
        await plan(2).tap();
        await dialog.locator("article .lp-delete").first().click();
        await dialog.getByText("Remove this meal").click();
        await plan(2).getByText("Add to meal plan").waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        await center(cart(1));
        await cart(1).tap();
        await review.getByText(/Meal plan quantities are protected/).waitFor();
        assert.equal(await review.locator('option[value="remove"]').count(),0);
        await review.locator("[data-open-list]").click();
        await page.locator('[data-shop="list"]:visible').waitFor();
        await page.locator('[data-shop="close"]:visible').first().click();
        await center(cart(0));
        const cartPosition = await position(cart(0));
        await cart(0).tap();
        const update = review.locator("[data-apply]:enabled:visible");
        await update.waitFor();
        await review.locator("input").fill("8");
        await update.waitFor();
        await shot("home-cart");
        await update.evaluate(el=>{el.click();el.click();});
        await cart(0).getByText("In cart").waitFor();
        await count.filter({hasText:"3"}).waitFor({state:"attached"});
        assert.equal(writes.filter(w=>w==="cart").length,1);
        await stayed(cart(0),cartPosition);
        await notice.getByText("Undo").click();
        await cart(0).getByText("Add to cart").waitFor();
        await notice.getByText("Redo").click();
        await cart(0).getByText("In cart").waitFor();
        await cart(0).tap();
        await review.getByText(/Direct · 2× · 8 servings/).waitFor();
        await review.locator("select").selectOption("adjust");
        await review.locator("input").fill("4");
        await update.click();
        await review.waitFor({state:"hidden"});
        await cart(0).tap();
        await review.getByText(/Direct · 1× · 4 servings/).waitFor();
        await review.locator("select").selectOption("remove");
        await update.click();
        await cart(0).getByText("Add to cart").waitFor();
        assert.equal(await library.count(),0);
        await count.filter({hasText:"2"}).waitFor({state:"attached"});
        // Incomplete responses must preserve all four verified statuses and provide a retry.
        const failure = home.locator(".rl-membership-error");
        await page.route("**/api/recipe-library/cart?*view=recent*",r=>r.fulfill({
            json:{ok:true,recipes:{},meal_plans:{}}
        }),{times:1});
        await page.evaluate(()=>window.dispatchEvent(new Event("recipe-cart-changed")));
        await failure.waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        assert.match(await plan(0).innerText(),/Breakfast/);
        const retry = page.waitForRequest(request=>{
            const url = new URL(request.url());
            return url.pathname==="/api/recipe-library/cart" && !url.searchParams.has("view");
        });
        await failure.locator("button").tap();
        await retry;
        await failure.waitFor({state:"hidden"});
        // Commit a real cart update on Recipes in a separate tab. The Home document
        // should receive the history notification while its own library is still lazy.
        const other = await context.newPage();
        other.setDefaultTimeout(10000);
        other.on("pageerror", e=>errors.push(e.stack));
        await other.goto(base+"/recipes#recipesPage",{waitUntil:"domcontentloaded"});
        const otherCard = other.locator("#currentRecipeUrlLogCard.rl .rl-card").first();
        await otherCard.locator(".rl-cart").click();
        await other.locator(".rl-review [data-apply]:enabled").click();
        await otherCard.locator(".in-cart").waitFor();
        await cart(0).getByText("In cart").waitFor();
        await count.filter({hasText:"3"}).waitFor({state:"attached"});
        await other.close();
        await page.bringToFront();
        await home.locator('a[data-app-page-target="recipesPage"]').filter({hasText:"View all"}).first().click();
        await library.locator(".rl-card").first().locator(".in-cart").waitFor();
        await page.locator('[data-app-nav-action="home"]:visible').first().click();
        await home.waitFor();
        assert.equal(await page.locator("#rl-review-title").count(),1);
        assert.equal(await page.locator("#home-review-title").count(),1);
        // Scheduling with shopping enabled refreshes both mounted copies.
        await center(plan(3));
        await plan(3).tap();
        await apply.waitFor();
        await dialog.locator("[data-shop]").check();
        await apply.click();
        await dialog.locator(".lp-review").getByText("Shopping cart",{exact:true}).waitFor();
        await apply.click();
        await plan(3).getByText("In meal plan").waitFor();
        await cart(3).getByText("In cart").waitFor();
        const fourth = library.locator(".rl-card").nth(3);
        assert.equal(await fourth.locator(".in-cart,.in-plan").count(),2);
        await page.clock.setFixedTime(new Date("2035-01-04T11:00:00"));
        await page.evaluate(()=>window.dispatchEvent(new Event("app-calendar-changed")));
        await plan(0).getByText("Add to meal plan").waitFor();
        assert.equal(await grid.locator(".in-plan").count(),0);
        assert.equal(await library.locator(".in-plan").count(),0);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("home-failure");
        console.error(errors,e.stack,page.url(),(await page.locator("dialog[open]").first().innerText({timeout:150}).catch(()=>"")).slice(-500));
        process.exitCode=1;
    } finally {await browser.close();}
})();
