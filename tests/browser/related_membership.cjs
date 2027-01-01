const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish"+i;
const address = base+"/recipe/edit?viewer_user_id=user-a&url="+encodeURIComponent(url(4))+"#recipe-preview";

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const page = await context.newPage();
    page.setDefaultTimeout(8500);
    const errors = [], batches = [], writes = [];
    page.on("dialog", d=>d.accept());
    page.on("pageerror", e=>errors.push(e.stack));
    page.on("console", m=>{if (["error","warning"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    await context.addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    await context.route("**/*",route=>{
        const request = route.request();
        const {origin,pathname} = new URL(request.url());
        if (origin!==base || pathname==="/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname==="/api/recipe_preview/related/membership") batches.push(request.postDataJSON().urls);
        if (["/api/recipe-library/cart/apply","/api/recipe_preview/shopping-list","/api/meal-plan/batches",
             "/api/meal-plan/batches/bulk"].includes(pathname)) writes.push(request.postDataJSON());
        return route.continue();
    });
    const root = page.locator("#recipePreviewPage");
    const parent = root.locator("[data-preview-membership]");
    const related = root.locator(".reading-related");
    const tab = n => related.getByRole("tab").nth(n);
    const group = n => related.locator('[data-related-membership="'+url(n)+'"]');
    const cart = n => group(n).locator(".rl-cart");
    const plan = n => group(n).locator(".rl-scheduled");
    const review = page.locator("#recipePreviewCart dialog");
    const apply = review.locator("[data-apply]:visible:enabled");
    const dialog = page.locator("#libraryMealPlan");
    const submit = dialog.locator(".lp-apply:enabled");
    const notice = page.locator(".eh-notice");
    const target = group(3).locator("xpath=ancestor::article[1]");
    const center = locator => locator.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    const position = () => group(3).evaluate(el=>[el.getBoundingClientRect().top,el.closest(".related-panel").scrollLeft]);
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    async function unchanged(button, before, active) {
        assert.equal(page.url(),address);
        assert.equal(await tab(active).getAttribute("aria-selected"),"true");
        assert.ok(await button.evaluate(el=>el===document.activeElement),"Lost focus on "+button);
        const after = await position();
        assert.ok(before.every((x,i)=>Math.abs(x-after[i])<3),"Related actions moved from "+before+" to "+after);
        assert.equal(await parent.locator(".in-cart,.in-plan").count(),0);
        assert.equal(await root.locator('[data-preview-scale="2"][aria-pressed=true]').count(),1);
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(address,{waitUntil:"domcontentloaded",timeout:30000});
        await parent.locator(".rl-cart").waitFor();
        assert.match(await page.title(), /Potato soup|Recipe Preview/);
        assert.equal(page.url(),address);
        await root.locator('[data-preview-scale="2"]:visible').click();
        await root.locator('[data-preview-scale="2"][aria-pressed=true]').first().waitFor({state:"attached"});
        await center(related);
        await cart(3).waitFor();
        assert.equal(await related.locator(".related-card").count(),4);
        assert.ok(batches.some(row=>row.length===4));
        assert.ok(batches.every(batch=>new Set(batch).size===batch.length && !batch.includes(url(4))));
        for (const n of [0,1,2,3]) {
            assert.equal(await plan(n).getAttribute("aria-label").then(t=>t.startsWith("In meal plan")),n<2);
            assert.equal(await cart(n).innerText(),[1,2].includes(n)?"In cart":"Add to cart");
        }
        assert.match(await plan(0).innerText(),/Today · Breakfast \+1\smore/);
        for (const width of [1366,1920,768,320,430,390]) {
            await page.setViewportSize({width,height:width>1099?960:844});
            for (const theme of ["light","dark"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await related.evaluate(el=>{
                    const content = document.getElementById("appContent");
                    window.scrollTo(0,0);
                    const top = Math.max(0,content.getBoundingClientRect().top) + document.querySelector(".reading-nav").offsetHeight+15;
                    content.scrollTop += el.getBoundingClientRect().top-top;
                });
                await shot("related-"+theme+"-"+width);
                assert.ok(await related.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                const slots = await related.locator("[data-related-membership]").evaluateAll(groups=>groups.map(group=>{
                    const plan = group.querySelector(".rl-scheduled").getBoundingClientRect();
                    const cart = group.querySelector(".rl-cart").getBoundingClientRect();
                    return {top:plan.top,stacked:cart.top>=plan.bottom,width:group.clientWidth};
                }));
                for (const slot of slots) {
                    assert.equal(slot.stacked,slot.width<292,JSON.stringify(slots));
                    if (width>=1366) assert.ok(Math.abs(slot.top-slots[0].top)<2,JSON.stringify(slots));
                }
                for (const n of [0,1,2,3]) {
                    await center(group(n));
                    for (const b of [plan(n),cart(n)]) {
                        assert.ok(await b.evaluate(el=>{
                            const r=el.getBoundingClientRect();
                            return r.width>=44 && r.height>=44 && r.left>=-1 && r.right<=innerWidth+1 &&
                                el.scrollWidth<=el.clientWidth+1 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                        }),"Clipped or hidden at "+width+" "+b);
                    }
                }
            }
        }
        for (const i of [1,2,3,0]) {
            await tab(i).click();
            await cart(3).waitFor();
            assert.equal(await related.locator(".related-card").count(),await related.locator(".recipe-membership").count());
            assert.equal(await plan(3).innerText(),"Add to meal plan");
        }
        await target.locator("summary").click();
        await center(cart(3));
        const before = await position();
        await cart(3).tap();
        await apply.waitFor();
        assert.match(await review.innerText(),/Garden salad/);
        assert.equal(await review.locator("input").inputValue(),"6");
        await shot("related-cart");
        await page.keyboard.press("Escape");
        await review.waitFor({state:"hidden"});
        await unchanged(cart(3),before,0);
        assert.deepEqual(writes,[]);
        await cart(3).evaluate(el=>{el.click();el.click();});
        await apply.evaluate(el=>{el.click();el.click();});
        await cart(3).getByText("In cart").waitFor();
        await unchanged(cart(3),before,0);
        assert.equal(writes.length,1);
        assert.deepEqual(writes[0].recipes,[{url:url(3),quantity:1.5,action:"add"}]);
        assert.ok(await target.locator("details[open]").isVisible());
        await notice.getByText("Undo").click();
        await cart(3).getByText("Add to cart").waitFor();
        await notice.getByText("Redo").click();
        await cart(3).getByText("In cart").waitFor();
        await tab(1).click();
        await cart(3).getByText("In cart").waitFor();
        await cart(3).tap();
        await review.getByText(/Direct · 1.5× · 6 servings|Direct · 1½× · 6 servings/).waitFor();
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
        await tab(3).click();
        await target.getByText("Read more").click();
        await center(plan(3));
        const linkedPosition = await position();
        await plan(3).tap();
        await submit.waitFor();
        assert.match(await dialog.locator(".lp-items").innerText(),/Garden salad/);
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("related-planner");
        await submit.click();
        await dialog.locator(".lp-review").getByText("Meal plan only").waitFor();
        await submit.evaluate(el=>{el.click();el.click();});
        await plan(3).getByText("In meal plan").waitFor();
        await unchanged(plan(3),linkedPosition,3);
        assert.ok(await target.getByText("Show less").isVisible());
        assert.equal(writes.filter(w=>w.library_action==="save").length,1);
        assert.equal(writes.at(-1).batches[0].recipe_url,url(3));
        await notice.getByText("Undo").click();
        await plan(3).getByText("Add to meal plan").waitFor();
        await notice.getByText("Redo").click();
        await plan(3).getByText("In meal plan").waitFor();
        await tab(2).click();
        await plan(3).tap();
        await dialog.getByText("Schedule again").click();
        await submit.waitFor();
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await page.keyboard.press("Escape");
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
        assert.equal(await cart(2).innerText(),"In cart");
        await page.route("**/api/recipe_preview/related/membership?*",r=>r.fulfill({json:{recipes:{}}}),{times:1});
        await page.evaluate(()=>window.dispatchEvent(new Event("recipe-cart-changed")));
        await group(2).getByText("Retry").waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        await group(2).getByText("Retry").click();
        await group(2).getByText("Retry").waitFor({state:"hidden"});
        assert.equal(await cart(2).innerText(),"In cart");
        // A second tab changes the recipe with the same title as the protected one.
        const other = await context.newPage();
        other.setDefaultTimeout(10000);
        other.on("pageerror",e=>errors.push(e.stack));
        await other.goto(base+"/recipes#recipesPage",{waitUntil:"domcontentloaded"});
        const otherCard = other.locator('#currentRecipeUrlLogCard .rl-card[data-recipe-url="'+url(2)+'"]');
        await otherCard.locator(".rl-cart").click();
        const otherDialog = other.locator("#currentRecipeUrlLogCard .rl-review");
        await otherDialog.locator("select").selectOption("remove");
        await otherDialog.locator("[data-apply]:enabled").click();
        await otherDialog.waitFor({state:"hidden"});
        await cart(2).getByText("Add to cart").waitFor();
        assert.equal(await cart(1).innerText(),"In cart");
        await other.close();
        await page.bringToFront();
        await Promise.all([
            page.waitForResponse(r=>new URL(r.url()).pathname==="/api/recipe_preview"),
            root.getByRole("button",{name:"Quick Edit",exact:true}).click()
        ]);
        await root.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
        await root.getByRole("button",{name:"Edit Recipe title",exact:true}).click();
        const title = root.locator(".quick-inline");
        await title.fill("Unsaved soup title");
        await title.press("Enter");
        assert.equal(await page.locator("#recipeEditDisplayName").inputValue(),"Unsaved soup title");
        assert.match(await root.locator("h1").innerText(),/Unsaved soup title/);
        await tab(0).click();
        const select = related.locator(".related-select");
        const bar = related.locator(".rl-bulk");
        await select.click();
        await target.locator(".related-link").press("Space");
        await bar.locator("[data-cart=add]").click();
        await apply.waitFor();
        await review.locator("footer [data-close]").click();
        assert.equal(await related.locator("[data-recipe-batch-select]:checked").count(),1);
        await bar.locator("[data-action=cancel]").click();
        assert.equal(await page.locator("#recipeEditDisplayName").inputValue(),"Unsaved soup title");
        await cart(3).click();
        await apply.click();
        await cart(3).getByText("In cart").waitFor();
        assert.equal(await page.locator("#recipeEditDisplayName").inputValue(),"Unsaved soup title");
        assert.match(await root.locator("h1").innerText(),/Unsaved soup title/);
        assert.ok(await root.evaluate(el=>el.classList.contains("is-quick-editing")));
        assert.equal(writes.at(-1).recipes[0].url,url(3));
        await page.clock.setFixedTime(new Date("2035-01-04T11:00:00"));
        await page.evaluate(()=>window.dispatchEvent(new Event("app-calendar-changed")));
        await plan(0).getByText("Add to meal plan").waitFor();
        assert.equal(await related.locator(".in-plan").count(),0);
        assert.equal(await parent.locator(".in-cart,.in-plan").count(),0);
        await select.click();
        await target.locator(".related-link").press("Space");
        await page.evaluate(()=>{
            document.body.dataset.viewerUserId="user-b";
            window.dispatchEvent(new Event("recipe-cart-changed"));
        });
        await group(3).getByText("Account changed. Reload this recipe.").waitFor();
        assert.ok(await bar.isHidden() && await select.isHidden());
        assert.equal(await related.locator("[data-recipe-batch-select]:checked").count(),0);
        assert.equal(await related.locator(".rl-cart:visible,.rl-scheduled:visible").count(),0);
        assert.equal(await parent.locator(".rl-cart:visible,.rl-scheduled:visible").count(),0);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack, errors.slice(0,3), batches.slice(-2), writes.length,
            (await page.locator("dialog[open]").first().innerText({timeout:150}).catch(()=>"")).slice(-500));
        process.exitCode=1;
    } finally {await browser.close();}
})();
