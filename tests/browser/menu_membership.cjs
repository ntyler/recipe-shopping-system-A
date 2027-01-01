const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish" + i;
const endpoint = "/api/menus/membership";

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context = await browser.newContext({viewport:{width:1366,height:920},hasTouch:true,reducedMotion:"reduce"});
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [], batches = [], writes = [];
    page.on("pageerror",e=>errors.push(e.stack));
    page.on("console",m=>{if (["error","warning"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    await context.addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    await context.route("**/*",route=>{
        const request = route.request();
        const {origin,pathname} = new URL(request.url());
        if (origin!==base || pathname==="/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname===endpoint) batches.push(request.postDataJSON().urls);
        if (["/api/recipe-library/cart/apply","/api/meal-plan/batches/bulk"].includes(pathname))
            writes.push(request.postDataJSON());
        return route.continue();
    });
    const root = page.locator("#menuDishes");
    const dish = i => root.locator('[data-row="i'+i+'"]');
    const cart = i => dish(i).locator(".rl-cart");
    const plan = i => dish(i).locator(".rl-scheduled");
    const review = page.locator("#menuCart dialog");
    const apply = review.locator("[data-apply]:visible:enabled");
    const dialog = page.locator("#libraryMealPlan");
    const submit = dialog.locator(".lp-apply:enabled");
    const notice = page.locator(".eh-notice");
    const center = el => el.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
    const top = el => el.evaluate(node=>node.getBoundingClientRect().top);
    const selected = () => page.evaluate(()=>new FormData(document.querySelector("#menuItemRecipeForm")).getAll("menu_item_ids"));
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    async function returned(button,y) {
        assert.ok(await button.evaluate(el=>el===document.activeElement));
        assert.ok(Math.abs(await top(button)-y)<3,"Scroll position changed");
        assert.equal(new URL(page.url()).pathname,"/menus/lunch");
        assert.deepEqual(await selected(),["i5"]);
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(base+"/menus");
        await page.locator(".ml-card").first().waitFor();
        assert.equal(await page.locator(".recipe-membership").count(),0);
        assert.deepEqual(batches,[]);
        await page.locator('.ml-link[href="/menus/lunch"]').click();
        await cart(3).waitFor();
        assert.match(await page.title(),/Lunch/);
        assert.equal(await page.locator("#recipeMembershipTemplate").count(),1);
        assert.equal(await review.count(),1);
        assert.equal(await dish(5).locator("[data-menu-membership]").count(),0);
        assert.equal(await dish(0).getByText("Order ↗").getAttribute("href"),"https://example.com/order0");
        await dish(0).getByText("Spicy").waitFor();
        await dish(0).getByText("$10.50").waitFor();
        await dish(0).getByText("Open recipe").waitFor();
        await cart(6).waitFor();
        assert.equal(await dish(7).locator(".recipe-membership:visible").count(),0);
        assert.equal(batches.flat().filter(link=>link===url(3)).length,1);
        const hideBadges = root.getByLabel("Hide AI-Inferred Recipe badges");
        const badge = dish(0).getByText("AI-inferred", {exact:true});
        await root.locator("[data-open=display]").click();
        assert.equal(await hideBadges.count(), 0);
        assert.ok(await badge.isHidden());
        await shot("menu-display");
        await page.evaluate(() => setRecipeBadgesHidden(false));
        await page.keyboard.press("Escape");
        await badge.waitFor();
        assert.ok(await dish(0).getByText("Spicy").isVisible());
        assert.ok(await dish(1).locator(".ml-inferred").isHidden());
        assert.ok(await dish(7).locator(".ml-inferred").isHidden());
        await page.reload();
        await badge.waitFor();
        await cart(3).waitFor();
        assert.match(await plan(0).innerText(),/Today · Breakfast \+1\smore/);
        for (const i of [0,1,2,3]) {
            assert.equal((await plan(i).getAttribute("aria-label")).startsWith("In meal plan"),i<2);
            assert.equal(await cart(i).innerText(),[1,2].includes(i)?"In cart":"Add to cart");
        }
        for (const width of [1366,1920,768,320,375,430,390]) {
            await page.setViewportSize({width,height:width>1099?920:844});
            for (const theme of ["light","dark"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await center(dish(0));
                if (width < 600) await root.locator("#section-s summary").evaluate(el=>{
                    const tools = document.querySelector("#menuDishes .ml-tools");
                    document.querySelector("#appContent").scrollTop +=
                        el.getBoundingClientRect().top - tools.getBoundingClientRect().bottom;
                });
                await shot("menu-"+theme+"-"+width);
                assert.ok(await root.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                for (const i of [0,1,2,3]) {
                    await center(dish(i));
                    await cart(i).waitFor();
                    assert.ok(await dish(i).evaluate(el=>{
                        const p=el.querySelector(".rl-scheduled"), c=el.querySelector(".rl-cart");
                        const stacked=c.getBoundingClientRect().top>=p.getBoundingClientRect().bottom;
                        if (stacked!==(c.parentElement.clientWidth<292)) return false;
                        return [p,c].every(b=>{
                            const r=b.getBoundingClientRect();
                            return r.width>=44 && r.height>=44 && r.left>=-1 && r.right<=innerWidth+1 &&
                                b.scrollWidth<=b.clientWidth+1 && b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                        });
                    }),"Clipped or hidden at "+width+" on dish "+i);
                }
            }
        }
        await root.locator('[data-select="none"]').tap();
        await dish(5).locator("input").check();
        await center(cart(3));
        const y = await top(cart(3));
        await cart(3).tap();
        await apply.waitFor();
        assert.equal(await review.locator("input").inputValue(),"6");
        await shot("menu-cart");
        await page.keyboard.press("Escape");
        await review.waitFor({state:"hidden"});
        await returned(cart(3),y);
        assert.deepEqual(writes,[]);
        await cart(3).evaluate(el=>{el.click();el.click();});
        await apply.evaluate(el=>{el.click();el.click();});
        await cart(3).getByText("In cart").waitFor();
        await cart(4).getByText("In cart").waitFor();
        assert.equal(writes.length,1);
        assert.deepEqual(writes[0].recipes,[{url:url(3),quantity:1.5,action:"add"}]);
        await returned(cart(3),y);
        await notice.getByText("Undo").click();
        await cart(3).getByText("Add to cart").waitFor();
        await notice.getByText("Redo").click();
        await cart(4).getByText("In cart").waitFor();
        await cart(3).tap();
        await review.locator("select").selectOption("adjust");
        await review.locator("input").fill("4");
        await apply.click();
        await review.waitFor({state:"hidden"});
        await cart(3).tap();
        await review.getByText(/Direct · 1× · 4 servings/).waitFor();
        await review.locator("select").selectOption("remove");
        await apply.click();
        await cart(3).getByText("Add to cart").waitFor();
        await cart(1).tap();
        await review.getByText(/Meal plan quantities are protected/).waitFor();
        assert.equal(await review.locator('option[value="remove"]').count(),0);
        await page.keyboard.press("Escape");
        await center(dish(6));
        await cart(6).tap();
        await apply.waitFor();
        assert.match(await review.innerText(),/lemon juice/i);
        assert.doesNotMatch(await review.innerText(),/buttermilk/i);
        await page.keyboard.press("Escape");
        await review.waitFor({state:"hidden"});
        await center(plan(3));
        const pos = await top(plan(3));
        await plan(3).tap();
        await submit.waitFor();
        assert.match(await dialog.locator(".lp-items").innerText(),/Garden salad/);
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("menu-planner");
        await submit.click();
        await dialog.locator(".lp-review").getByText("Meal plan only").waitFor();
        await submit.evaluate(el=>{el.click();el.click();});
        await plan(4).getByText("In meal plan").waitFor();
        await returned(plan(3),pos);
        assert.equal(writes.at(-1).batches[0].recipe_url,url(3));
        assert.equal(await cart(3).innerText(),"Add to cart");
        assert.equal(writes.filter(w=>w.library_action==="save").length,1);
        await plan(3).tap();
        await dialog.locator("article").first().getByText("Edit",{exact:true}).click();
        await dialog.locator(".lp-items [data-schedule-field=single-meal]").selectOption("snack");
        await submit.click();
        await dialog.locator(".lp-review").getByText(/Snack/).waitFor();
        await submit.click();
        await plan(3).getByText(/Snack/).waitFor();
        await plan(3).tap();
        await dialog.locator("article .lp-delete").first().click();
        await dialog.getByText("Remove this meal").click();
        await plan(3).getByText("Add to meal plan").waitFor();
        await center(dish(2));
        await page.route("**"+endpoint+"?*",r=>r.fulfill({json:{recipes:{}}}),{times:1});
        await page.evaluate(()=>window.dispatchEvent(new Event("recipe-cart-changed")));
        await dish(2).getByText("Retry").waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        assert.ok(await cart(2).isDisabled());
        await dish(2).getByText("Retry").click();
        await dish(2).getByText("Retry").waitFor({state:"hidden"});
        assert.ok(await cart(2).isEnabled());
        // A change to the other Potato salad must not affect the scheduled one.
        const other = await context.newPage();
        other.setDefaultTimeout(10000);
        await other.goto(base+"/recipes#recipesPage",{waitUntil:"domcontentloaded"});
        await other.locator('#currentRecipeUrlLogCard .rl-card[data-recipe-url="'+url(2)+'"] .rl-cart').click();
        const otherDialog = other.locator("#currentRecipeUrlLogCard .rl-review");
        await otherDialog.locator("select").selectOption("remove");
        await otherDialog.locator("[data-apply]:enabled").click();
        await otherDialog.waitFor({state:"hidden"});
        await other.close();
        await page.bringToFront();
        await cart(2).getByText("Add to cart").waitFor();
        assert.equal(await cart(1).innerText(),"In cart");
        const search = root.getByRole("searchbox");
        await search.fill("Garden");
        await root.locator("#section-dessert summary").click();
        await plan(3).focus();
        await page.keyboard.press("Enter");
        await submit.waitFor();
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        assert.equal(await search.inputValue(),"Garden");
        assert.ok(!await dish(4).isVisible());
        assert.deepEqual(await selected(),["i5"]);
        await search.fill("");
        await page.clock.setFixedTime(new Date("2035-01-04T11:00:00"));
        await page.evaluate(()=>window.dispatchEvent(new Event("app-calendar-changed")));
        await plan(0).getByText("Add to meal plan").waitFor();
        const waitingMenu = await context.newPage();
        waitingMenu.setDefaultTimeout(8000);
        waitingMenu.on("pageerror",e=>errors.push(e.stack));
        await waitingMenu.goto(base+"/menus/lunch");
        const awaiting = waitingMenu.locator('[data-row="i5"]');
        await awaiting.getByText("Create recipe").waitFor({state:"attached"});
        assert.equal(await awaiting.locator("[data-menu-membership]").count(),0);
        assert.equal(await awaiting.locator("[data-recipe-batch-select]").count(),0);
        await page.bringToFront();
        await root.locator(".ml-bulk [type=submit]").click();
        await page.locator(".menu-progress-card .rl-cart").waitFor();
        await center(root.locator(".rl-cart"));
        await shot("menu-generated");
        const linked = waitingMenu.waitForResponse(r=>r.url().includes("view=recipe-links"));
        await waitingMenu.bringToFront();
        await waitingMenu.evaluate(()=>window.dispatchEvent(new Event("focus")));
        const updated = await linked;
        assert.equal(updated.status(),200);
        assert.ok((await updated.json()).links.i5);
        await awaiting.getByText("Open recipe").waitFor({state:"attached"});
        await waitingMenu.locator("#menuDishes [data-expand]").click();
        await center(awaiting);
        await awaiting.locator(".rl-cart").waitFor();
        await awaiting.locator("[data-recipe-batch-select]").waitFor({state:"attached"});
        assert.equal(await awaiting.getByText("Open recipe").count(),1);
        await waitingMenu.close();
        await page.bringToFront();
        await page.getByText("Back to Menu").click();
        await cart(0).waitFor();
        await root.locator("[data-expand]").click();
        await dish(5).waitFor();
        await center(dish(5));
        await cart(5).waitFor();
        await dish(5).getByText("Open recipe").waitFor();
        await page.goto(base+"/menus/from-cookbook/supper");
        await root.locator(".rl-scheduled").first().waitFor();
        assert.equal(await root.locator("#menuItemRecipeForm").count(),0);
        const bookBadge = root.locator(".ml-inferred:visible").first();
        await bookBadge.waitFor();
        await root.locator("[data-open=display]").click();
        assert.equal(await hideBadges.count(), 0);
        await shot("menu-display-phone");
        await page.evaluate(() => setRecipeBadgesHidden(true));
        await page.keyboard.press("Escape");
        assert.ok(await bookBadge.isHidden());
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await root.getByText("Account changed. Reload Menus.").first().waitFor();
        assert.equal(await root.locator(".rl-cart:visible,.rl-scheduled:visible").count(),0);
        // Keep this stress case in Chrome. No need to create 550 recipe files.
        const items = Array.from({length:550}, (_,i)=>({
            id:"i"+i, name:"Soup "+i, recipe:url(i), tags:[], price:"$4"
        }));
        await page.route("**/menus/from-cookbook/supper", async route=>{
            const response = await route.fetch();
            const html = (await response.text()).replace(/(data-sections>).*?(<\/script>)/s,
                (_,head,tail)=>head+JSON.stringify([{id:"test",name:"Soups",items}])+tail);
            await route.fulfill({response,body:html});
        });
        const start = batches.length;
        await page.route("**"+endpoint+"?*",route=>{
            const links = route.request().postDataJSON().urls;
            batches.push(links);
            return route.fulfill({json:{recipes:Object.fromEntries(links.map(url=>[url,{
                url,cart:{direct:false,planned:false,quantity:1},meal_plan:null,has_ingredients:true
            }]))}});
        });
        await page.reload();
        await cart(0).waitFor();
        await root.locator('.ml-dishes[aria-busy="false"]').waitFor();
        assert.equal(await root.locator(".restaurant-menu-item").count(),items.length);
        assert.ok(await root.locator(".recipe-membership").count()<50);
        await center(dish(549));
        await plan(549).waitFor();
        assert.ok(batches.slice(start).flat().length<60);
        assert.ok(batches.every(b=>b.length<=24 && new Set(b).size===b.length));
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack,errors.slice(0,3),page.url(),batches.slice(-1),writes.length,
            (await page.locator("body").innerText({timeout:200}).catch(()=>"")).slice(-300));
        process.exitCode=1;
    } finally {await browser.close();}
})();
