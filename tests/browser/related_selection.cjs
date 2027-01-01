const {chromium,webkit} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish"+i;
const address = base+"/recipe/edit?viewer_user_id=user-a&url="+encodeURIComponent(url(4))+"#recipe-preview";

(async () => {
    const channel = process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome";
    const browser = channel==="webkit" ? await webkit.launch() : await chromium.launch({channel});
    const context = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,reducedMotion:"reduce"});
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
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+channel+"-selection-"+name+".png",animations:"disabled"
        });
    }
    const client = channel === "webkit" ? null : await page.context().newCDPSession(page);
    async function hold(locator, swipe = false) {
        const box = await locator.boundingBox();
        const x = Math.round(box.x+box.width/2), y = Math.round(box.y+box.height/2);
        const pointer = {pointerId:1, pointerType:"touch", button:0, isPrimary:true, clientX:x, clientY:y};
        if (client) {
            const touch = (type,...touchPoints)=>client.send("Input.dispatchTouchEvent",{type,touchPoints});
            await touch("touchStart",{x,y,id:1});
            if (swipe) for (let i=1;i<=5;i++) await touch("touchMove",{x:x-i*16,y,id:1});
            await page.waitForTimeout(600);
            await touch("touchEnd");
        } else {
            await locator.dispatchEvent("pointerdown",pointer);
            if (swipe) await locator.dispatchEvent("pointermove",{...pointer,clientX:x-100});
            await page.waitForTimeout(600);
            await locator.dispatchEvent("pointerup",pointer);
            if (!swipe) await locator.dispatchEvent("click",{detail:1});
        }
        await page.waitForTimeout(350);
    }
    const card = n => related.locator('[data-selectable-url="'+url(n)+'"]');
    const link = n => card(n).locator(".related-link");
    const bar = related.locator(".rl-bulk");
    const select = related.locator(".related-select");
    const checked = related.locator("[data-recipe-batch-select]:checked");
    const more = bar.locator(".rl-more");
    const summary = bar.locator("strong");
    const cancel = bar.locator("[data-action=cancel]");
    const buy = bar.locator("[data-cart=add]");
    const schedule = bar.locator("[data-action=plan]");
    const center = locator => locator.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    const reading = page.locator("#appContent");
    const position = async () => reading.evaluate(async el=>{
        await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
        return [el.scrollTop,el.querySelector(".related-tabs").getBoundingClientRect().top];
    });
    async function stayed(before) {
        const after=await position();
        assert.ok(after.every((v,i)=>Math.abs(v-before[i])<=2),"Moved from "+before+" to "+after);
        assert.equal(page.url(),address);
        assert.equal(await root.locator('[data-preview-scale="2"][aria-pressed=true]').count(),1);
    }
    async function align() {
        await related.evaluate(el=>{
            window.scrollTo(0,0);
            const content = document.getElementById("appContent");
            const top = content.getBoundingClientRect().top + document.querySelector(".reading-nav").offsetHeight+12;
            content.scrollTop += el.getBoundingClientRect().top-top;
        });
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(address,{waitUntil:"domcontentloaded",timeout:30000});
        await parent.locator(".rl-cart").waitFor();
        assert.match(await page.title(), /Potato soup|Recipe Preview/);
        assert.equal(page.url(),address);
        await root.locator('[data-preview-scale="2"]:visible').click();
        await root.locator('[data-preview-scale="2"][aria-pressed=true]').first().waitFor({state:"attached"});
        const ingredient = root.locator(".recipe-task-check:visible").first();
        await ingredient.check();
        await center(related);
        await cart(3).waitFor();
        assert.equal(await related.locator(".related-card").count(),4);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await page.evaluate(()=>document.fonts.ready);
        await align();
        const first = related.locator(".related-card").first();
        const photo = first.locator(".reading-thumb");
        await hold(photo,true);
        assert.ok(await bar.isHidden());
        await center(photo);
        const start = await position();
        await page.waitForTimeout(180);
        await hold(photo);
        await bar.waitFor();
        await stayed(start);
        assert.equal(await checked.count(),1);
        await align();
        await shot("hold");
        await first.locator("[aria-haspopup=menu]").tap();
        await first.locator(".related-menu").waitFor();
        await page.keyboard.press("Escape");
        assert.equal(await checked.count(),1);
        await first.locator("summary").click();
        assert.ok(await first.locator("details[open]").isVisible());
        await first.locator("summary").click();
        await first.locator(".rl-select").tap();
        assert.equal(await checked.count(),0);
        assert.ok(await buy.isDisabled() && await schedule.isDisabled());
        await link(0).press("Space");
        await link(1).press("Enter");
        assert.equal(await checked.count(),2);
        await align();
        await page.waitForTimeout(200);
        const before = await position();
        for (const i of [1,2,3]) {
            const t = await tab(i).boundingBox();
            await page.touchscreen.tap(t.x+t.width/2,t.y+t.height/2);
            assert.equal(await tab(i).getAttribute("aria-selected"),"true");
            await stayed(before);
            assert.equal(await checked.count(), i===3 ? 0 : 2);
        }
        assert.match(await summary.textContent(), /2 selected.*2 in other tabs/);
        await more.tap();
        await shot("more");
        assert.ok(await bar.locator("[data-action=visible]").evaluate(el =>
            el.offsetWidth >= el.parentElement.clientWidth - 16));
        await bar.locator("[data-action=visible]").tap();
        assert.equal(await checked.count(),1);
        assert.match(await summary.innerText(),/3 selected/);
        await tab(0).tap();
        assert.equal(await checked.count(),3);
        await more.tap();
        await bar.locator("[data-action=clear-selection]").tap();
        assert.equal(await checked.count(),0);
        await link(0).press("Enter");
        await tab(3).click();
        await link(3).press("Space");
        assert.match(await summary.textContent(),/2 selected.*1 in other tabs/);
        for (const width of [320,390,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width>1100?960:844});
            await align();
            await position();
            await shot(width);
            assert.ok(await related.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"Overflow at "+width);
            const box=await bar.boundingBox();
            assert.ok(box.x>=-1 && box.x+box.width<=width+1);
            if (width<=1099) {
                const nav=await page.locator(".app-mobile-bottom-nav").boundingBox();
                assert.ok(box.y+box.height<=nav.y+1,"Overlaps nav at "+width);
            }
            for (const action of [buy,schedule,more,cancel]) {
                assert.ok(await action.evaluate(el=>{
                    const r=el.getBoundingClientRect();
                    return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                }),"Action covered at "+width+" "+action);
            }
        }
        await tab(0).click();
        await align();
        await shot("desktop");
        await tab(3).click();
        await page.setViewportSize({width:390,height:844});
        await reading.evaluate(el=>el.scrollTop=el.scrollHeight);
        const bottom = await position();
        await cancel.tap();
        await stayed(bottom);
        assert.ok(await bar.isHidden());
        assert.equal(await checked.count(),0);
        assert.equal(await tab(3).getAttribute("aria-selected"),"true");
        assert.deepEqual(writes,[]);
        assert.ok(await ingredient.isChecked());

        await select.tap();
        await link(3).press("Space");
        await tab(0).click();
        await link(0).press("Enter");
        await tab(3).click();
        await align();
        await page.route("**/api/recipe_preview/related/membership?*",r=>r.fulfill({json:{recipes:{}}}),{times:1});
        await buy.tap();
        await bar.locator("[role=alert]").waitFor();
        assert.ok(await review.isHidden());
        assert.match(await summary.innerText(),/2 selected/);
        await buy.tap();
        await apply.waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        assert.match(await review.innerText(),/Garden salad/);
        assert.match(await review.innerText(),/Papas/);
        await shot("cart-review");
        await review.locator("footer [data-close]").tap();
        assert.match(await summary.innerText(),/2 selected/);
        await buy.tap();
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await cart(3).getByText("In cart").waitFor();
        assert.deepEqual(writes[0].recipes.map(r=>r.url).sort(),[url(0),url(3)]);
        assert.equal(writes[0].recipes.find(r=>r.url===url(3)).quantity,1.5);
        await tab(0).click();
        await cart(0).getByText("In cart").waitFor();
        assert.equal(await checked.count(),0);
        await select.tap();
        await link(2).press("Space");
        await tab(3).click();
        await link(3).press("Space");
        await more.click();
        await bar.locator("[data-action=move-selection]").click();
        await review.getByText("Destination for 2 selected").waitFor();
        assert.equal(await review.locator("li").count(),2);
        await review.locator("footer [data-close]").click();
        await more.click();
        await bar.locator("[data-cart=remove]").click();
        await apply.waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        await review.locator("footer [data-close]").click();
        await schedule.tap();
        await submit.waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),2);
        await shot("plan-review");
        await dialog.locator(".lp-back").tap();
        assert.match(await summary.innerText(),/2 selected/);
        await schedule.tap();
        await submit.waitFor();
        await dialog.locator("[data-shop]").uncheck();
        await submit.click();
        await dialog.locator(".lp-review").waitFor();
        await submit.click();
        await bar.waitFor({state:"hidden"});
        await plan(3).getByText("In meal plan").waitFor();
        await tab(0).click();
        await plan(2).getByText("In meal plan").waitFor();
        assert.equal(await parent.locator(".in-cart,.in-plan").count(),0);
        assert.ok(await ingredient.isChecked());
        assert.equal(await root.locator('[data-preview-scale="2"][aria-pressed=true]').count(),1);
        // Both potato salads share a title. Only dish2 has a direct cart entry.
        await select.tap();
        await link(1).press("Space");
        await link(2).press("Space");
        await more.click();
        await bar.locator("[data-cart=remove]").click();
        await apply.waitFor();
        await review.getByText("No direct quantity to remove.").waitFor();
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await cart(2).getByText("Add to cart").waitFor();
        assert.equal(await cart(1).innerText(),"In cart");
        assert.deepEqual(writes.at(-1).recipes.map(r=>[r.url,r.action]),[[url(2),"remove"]]);

        await select.tap();
        await link(1).press("Space");
        await tab(3).click();
        await link(3).press("Space");
        await more.click();
        await bar.locator("[data-action=move-selection]").click();
        await apply.waitFor();
        const destination = await review.locator("select").inputValue();
        const [move] = await Promise.all([
            page.waitForRequest("**/api/cookbooks/move_recipes"),
            apply.click()
        ]);
        const data = await new Response(move.postDataBuffer(), {headers:move.headers()}).formData();
        assert.equal(data.get("cookbook_id"),destination);
        assert.deepEqual(data.getAll("recipe_urls").sort(),[url(1),url(3)]);
        await bar.waitFor({state:"hidden"});
        assert.equal(page.url(),address);
        await tab(0).click();
        await select.tap();
        await link(2).press("Enter");
        await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        await link(2).tap();
        await page.waitForURL(dest=>dest.searchParams.get("url")===url(2));
        await root.locator("h1").waitFor();
        assert.equal(await checked.count(),0);
        assert.ok(await bar.isHidden());
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack, errors.slice(0,3), batches.slice(-2), writes.length,
            (await page.locator("dialog[open]").first().innerText({timeout:150}).catch(()=>"")).slice(-500));
        process.exitCode=1;
    } finally {await browser.close();}
})();
