const {chromium,webkit} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish" + i;
const endpoint = "/api/menus/membership";

(async () => {
    const channel = process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome";
    const browser = channel==="webkit" ? await webkit.launch() : await chromium.launch({channel});
    const context = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,reducedMotion:"reduce"});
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
        if (pathname===endpoint) batches.push(request.postDataJSON());
        if (["/api/recipe-library/cart/apply","/api/meal-plan/batches","/api/meal-plan/batches/bulk"].includes(pathname))
            writes.push(request.postDataJSON());
        return route.continue();
    });
    const root = page.locator("#menuDishes");
    const dish = n => root.locator('[data-row="i'+n+'"]');
    const title = n => dish(n).locator("h3");
    const cart = n => dish(n).locator(".rl-cart");
    const plan = n => dish(n).locator(".rl-scheduled");
    const box = n => dish(n).locator("[data-recipe-batch-select]");
    const generation = () => page.evaluate(()=>new FormData(document.querySelector("#menuItemRecipeForm")).getAll("menu_item_ids"));
    const center = el => el.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
    const review = page.locator("#menuCart dialog");
    const apply = review.locator("[data-apply]:visible:enabled");
    const dialog = page.locator("#libraryMealPlan");
    const submit = dialog.locator(".lp-apply:enabled");
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+channel+"-menu-selection-"+name+".png",animations:"disabled"
        });
    }
    const hold = await require("./recipe_hold.cjs")(page,channel);
    const select = root.locator(".menu-select");
    const bar = root.locator(".rl-bulk");
    const cancel = bar.locator("[data-action=cancel]");
    const summary = bar.locator("strong");
    const buy = bar.locator("[data-cart=add]");
    const schedule = bar.locator("[data-action=plan]");
    const more = bar.locator(".rl-more");
    const checked = area => area.locator("[data-recipe-batch-select]:checked");
    const region = page.locator("#appContent");
    const scroll = async pos => region.evaluate(async (el,pos)=>{
        if (pos!==undefined) el.scrollTop = pos;
        await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
        return el.scrollTop;
    },pos);
    const option = async action => {
        await more.click();
        await bar.locator("[data-action="+action+"]").click();
    };
    const selected = async n => {
        await bar.locator("strong").filter({hasText:new RegExp("^"+n+" selected")}).waitFor();
    };
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(base+"/menus/lunch",{waitUntil:"domcontentloaded"});
        await cart(0).waitFor();
        assert.match(await page.title(),/Lunch/);
        assert.equal(new URL(page.url()).pathname,"/menus/lunch");
        assert.ok(await title(0).isVisible());
        await root.locator("[data-select=none]").click();
        await dish(5).locator("[data-menu-page-checkbox]").check();
        await center(dish(6));
        await cart(6).waitFor();
        assert.deepEqual(await generation(),["i5"]);
        for (const i of [5,7]) assert.equal(await box(i).count(),0);
        await hold(title(6),true);
        assert.ok(await bar.isHidden());
        await center(dish(7));
        await hold(title(7));
        assert.ok(await bar.isHidden());
        const search=root.getByRole("searchbox");
        await search.fill("Caramel");
        assert.ok(await select.isDisabled());
        await search.fill("");
        await center(dish(0));
        await page.waitForTimeout(240);
        const startY = (await title(0).boundingBox()).y;
        await hold(title(0));
        await selected(1);
        assert.ok(Math.abs(startY-(await title(0).boundingBox()).y)<3,"Dish moved on long press");
        assert.ok(await box(0).isChecked());
        assert.equal(await root.locator("[data-menu-page-checkbox]:visible").count(),0);
        assert.ok(await root.locator(".ml-bulk").isHidden());
        assert.deepEqual(await generation(),["i5"]);
        assert.equal(await dish(0).getByText("Order ↗").getAttribute("href"),"https://example.com/order0");
        assert.ok(await dish(0).getByText("Open recipe").isVisible());
        await center(dish(1));
        await title(1).tap();
        await selected(2);
        await box(0).press("Space");
        await selected(1);
        await box(0).press("Enter");
        await box(0).blur();
        await selected(2);
        for (const width of [320,375,390,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width>1099?940:844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await root.locator("#section-s summary").evaluate(el=>{
                    const tools = document.querySelector("#menuDishes .ml-tools");
                    document.querySelector("#appContent").scrollTop +=
                        el.getBoundingClientRect().top - tools.getBoundingClientRect().bottom;
                });
                await scroll();
                await shot(theme+"-"+width);
                assert.ok(await root.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"overflow at "+width);
                for (const control of [select,buy,schedule,more,cancel,dish(0).locator(".rl-select")]) {
                    assert.ok(await control.evaluate(el=>{
                        const r = el.getBoundingClientRect();
                        return r.width>=40 && r.height>=40 && r.left>=0 && r.right<=innerWidth+1 &&
                            el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                    }),"clipped at "+width+" "+control);
                }
                if (width<1100) {
                    const nav=await page.locator(".app-mobile-bottom-nav").boundingBox();
                    const rect=await bar.boundingBox();
                    const gap=nav.y-rect.y-rect.height;
                    assert.ok(gap>=0 && gap<=30,"gap "+gap+"px at "+width);
                }
            }
        }
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await more.tap();
        await shot("options");
        await page.keyboard.press("Escape");
        await selected(2);
        await option("clear-selection");
        await selected(0);
        assert.ok(await buy.isDisabled() && await schedule.isDisabled());
        await box(3).check();
        await selected(1);
        assert.ok(await box(4).isChecked());
        await title(4).tap();
        await selected(0);
        await search.fill("Garden");
        await option("matches");
        await selected(1);
        assert.equal(await checked(root).count(),2);
        await search.fill("Papas");
        await summary.getByText("1 outside current view").waitFor();
        await option("visible");
        await selected(2);
        await search.fill("");
        await root.locator("[data-collapse]").tap();
        await summary.getByText("2 outside current view").waitFor();
        await root.locator("[data-expand]").tap();
        assert.deepEqual(writes,[]);
        await buy.click();
        await apply.waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        await review.locator("footer [data-close]").click();
        await selected(2);
        await buy.click();
        await apply.waitFor();
        await apply.evaluate(el=>{el.click();el.click();});
        await bar.waitFor({state:"hidden"});
        assert.equal(writes.length,1);
        assert.deepEqual(writes[0].recipes.map(r=>r.url).sort(),[url(0),url(3)]);
        assert.equal(writes[0].recipes.find(r=>r.url===url(3)).quantity,1.5);
        await center(dish(4));
        await cart(4).getByText("In cart").waitFor();
        assert.deepEqual(await generation(),["i5"]);
        await select.tap();
        for (const i of [1,2]) await box(i).check();
        await more.tap();
        await bar.locator("[data-cart=remove]").tap();
        await review.getByText("No direct quantity to remove.").waitFor();
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await cart(2).getByText("Add to cart").waitFor();
        assert.deepEqual(writes.at(-1).recipes.map(r=>r.url),[url(2)]);
        assert.equal(await cart(1).innerText(),"In cart");
        await select.tap();
        await box(2).check();
        await box(3).check();
        await schedule.tap();
        await submit.waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),2);
        await dialog.locator(".lp-back").tap();
        await selected(2);
        await schedule.tap();
        await submit.waitFor();
        await dialog.locator("[data-shop]").uncheck();
        await submit.click();
        await dialog.locator(".lp-review").waitFor();
        await submit.click();
        await bar.waitFor({state:"hidden"});
        await plan(3).getByText("In meal plan").waitFor();
        await plan(2).getByText("In meal plan").waitFor();
        for (const pos of [0,400,99999]) {
            await select.click();
            await option("matches");
            await selected(5);
            const before = await scroll(pos);
            assert.ok(await cancel.evaluate(el=>{const r=el.getBoundingClientRect();return r.top>0 && r.bottom<innerHeight;}));
            await cancel.tap();
            assert.ok(Math.abs(before-await scroll())<3,"Cancel moved from "+before+" to "+await scroll());
            assert.deepEqual(await generation(),["i5"]);
        }
        await select.click();
        await box(0).check();
        await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        assert.deepEqual(await generation(),["i5"]);
        // The test fixture commits the one requested recipe locally, without AI.
        // Wait for each new page's delayed import check before the next navigation.
        const startup = () => page.waitForResponse(base+"/api/extract_progress");
        await Promise.all([startup(),root.locator(".ml-bulk [type=submit]").click()]);
        const completed = root.locator(".menu-progress-card");
        await completed.locator(".rl-cart").waitFor();
        await select.click();
        await completed.locator("h3").tap();
        await selected(1);
        await center(completed.locator("h3"));
        await shot("completed");
        await cancel.tap();
        await Promise.all([startup(),page.goto(base+"/menus/from-cookbook/supper")]);
        await root.locator(".rl-cart").first().waitFor();
        assert.ok(await bar.isHidden());
        await select.click();
        await option("matches");
        await selected(4);
        await option("clear-selection");
        await root.locator("[data-recipe-batch-select]").first().check();
        await option("move-selection");
        await apply.waitFor();
        assert.equal(await review.locator("option[value=supper]").count(),0);
        await review.locator("select").selectOption("soups");
        // The move triggers fresh card and history requests after the initial page load.
        const refresh = page.waitForResponse(r => new URL(r.url()).pathname===endpoint);
        await apply.click();
        await bar.waitFor({state:"hidden"});
        assert.equal(await root.locator(".restaurant-menu-item").count(),4); // Includes the menu-only stub.
        assert.equal(await root.locator("[data-recipe-batch-select]").count(),3);
        assert.equal(await (await refresh).finished(),null);
        const requests = await page.requests();
        await Promise.all(requests.filter(r=>r.url().includes("/api/edit-history?"))
            .map(async r=>(await r.response())?.finished()));
        await page.goto(base+"/menus/greens");
        const ready = root.locator('.ml-dishes[aria-busy="false"]');
        await ready.waitFor();
        await root.locator("[data-open=display]").click();
        await root.locator(".cb-display select").selectOption("50");
        await search.fill("Garden");
        await ready.waitFor();
        await select.click();
        await option("visible");
        await selected(50);
        await root.locator(".cb-pager").getByText("Next").click();
        await ready.waitFor();
        await summary.getByText("50 outside current view").waitFor();
        await option("matches");
        await selected(53);
        assert.equal(await checked(root).count(),3);
        let failed = false;
        await page.route("**"+endpoint+"?*",route=>{
            const body = route.request().postDataJSON();
            if (!failed && body.menu_key) {
                failed = true;
                return route.fulfill({json:{recipes:{[body.urls[0]]:null}}});
            }
            return route.fallback();
        });
        await option("move-selection");
        await bar.getByRole("alert").waitFor();
        assert.match(await bar.innerText(),/Garden salad.*no longer available/);
        assert.ok(await review.isHidden());
        await selected(53);
        const start = batches.length;
        await option("move-selection");
        await apply.waitFor();
        assert.equal(await review.locator("li").count(),53);
        assert.deepEqual(batches.slice(start).filter(b=>b.menu_key==="menu:greens").map(b=>b.urls.length),[24,24,5]);
        await review.locator("footer [data-close]").click();
        await selected(53);
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await bar.waitFor({state:"hidden"});
        assert.ok(await select.isDisabled());
        assert.ok(batches.every(b=>b.urls.length<=24 && new Set(b.urls).size===b.urls.length));
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack,errors.slice(0,3),page.url(),batches.slice(-1),writes.length,
            (await root.innerText({timeout:200}).catch(()=>"")).slice(-350));
        process.exitCode=1;
    } finally {await browser.close();}
})();
