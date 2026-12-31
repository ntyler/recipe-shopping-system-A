const {chromium,webkit} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish" + i;
const endpoint = "/api/cookbooks/membership";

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
    const root = page.locator("#cookbooksPage");
    const grid = root.locator("#mobileBookRecipes");
    const menu = root.locator(".cb-menu");
    const slot = (i,area=grid) => area.locator('[data-cookbook-membership="'+url(i)+'"]');
    const cart = (i,area) => slot(i,area).locator(".rl-cart");
    const plan = (i,area) => slot(i,area).locator(".rl-scheduled");
    const review = page.locator("#cookbookCart dialog");
    const apply = review.locator("[data-apply]:visible:enabled");
    const dialog = page.locator("#libraryMealPlan");
    const submit = dialog.locator(".lp-apply:enabled");
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+channel+"-cookbook-selection-"+name+".png",animations:"disabled"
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
    const detail = root.locator(".cb-detail");
    const card = (n, area=grid) => area.locator('[data-selectable-url="'+url(n)+'"]');
    const select = detail.locator(".cb-select");
    const bar = detail.locator(".rl-bulk");
    const cancel = bar.locator("[data-action=cancel]");
    const summary = bar.locator("strong");
    const buy = bar.locator("[data-cart=add]");
    const schedule = bar.locator("[data-action=plan]");
    const more = bar.locator(".rl-more");
    const checked = area => area.locator("[data-recipe-batch-select]:checked");
    const link = n => card(n).locator(".mr-open");
    const step = n => detail.locator("[data-cb="+n+"]");
    const region = page.locator("#appContent");
    const openBook = name => root.locator(".cb-open").filter({hasText:name}).tap();
    const scroll = async pos => region.evaluate(async (el,pos)=>{
        if (pos!==undefined) el.scrollTop = pos;
        await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
        return el.scrollTop;
    },pos);
    const option = async action => {
        await more.click();
        await bar.locator("[data-action="+action+"]").click();
    };
    async function held(target, swipe) {
        await target.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
        await page.waitForTimeout(220);
        const top = await scroll();
        await hold(target,swipe);
        if (!swipe) assert.ok(Math.abs(await scroll()-top)<3,"Moved during hold");
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(base+"/cookbooks#cookbooksCard",{waitUntil:"domcontentloaded"});
        await openBook("Supper Club");
        await cart(3).waitFor();
        assert.match(await page.title(),/Cookbooks/);
        assert.match(page.url(),/#cookbooksCard\/supper$/);
        assert.equal(await grid.locator(".mr-card").count(),5);
        assert.equal(await grid.locator("[data-selectable-url]").count(),4);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        const photo = card(0).locator(".mr-photo");
        await held(photo,true);
        assert.ok(await bar.isHidden());
        const sheet = root.locator("#cbSheet");
        await held(card(0).locator(".mr-more"));
        if (await sheet.isVisible()) await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        await held(photo);
        await bar.waitFor();
        assert.equal(await checked(grid).count(),1);
        await link(1).tap();
        assert.equal(await checked(grid).count(),2);
        await card(1).locator(".mr-more").tap();
        await sheet.waitFor();
        await page.keyboard.press("Escape");
        assert.equal(await checked(grid).count(),2);
        for (const width of [320,375,390,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width>1099?940:844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await scroll(0);
                await shot(theme+"-"+width);
                assert.ok(await detail.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"Overflow at "+width);
                for (const control of [buy,schedule,more,cancel,card(0).locator(".rl-select"),
                        card(0).locator(".mr-heart"),card(0).locator(".mr-more")]) {
                    assert.ok(await control.evaluate(el=>{
                        const r = el.getBoundingClientRect();
                        return r.width>=40 && r.height>=40 && r.left>=0 && r.right<=innerWidth+1 &&
                            el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                    }),"Clipped at "+width+" "+control);
                }
                if (width<1100) {
                    const nav=await page.locator(".app-mobile-bottom-nav").boundingBox();
                    const box=await bar.boundingBox();
                    const gap = nav.y-box.y-box.height;
                    assert.ok(gap>=0 && gap<=26, "Unexpected gap above navigation at "+width+": "+gap);
                }
            }
        }
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await grid.locator("[data-mr-view]").click();
        await shot("list");
        assert.equal(await checked(grid).count(),2);
        await card(0).locator(".rl-select").click();
        await link(2).press("Space");
        assert.equal(await checked(grid).count(),2);
        await grid.locator("[data-mr-panel=filters]").click();
        await grid.locator("input[name=query]").fill("Garden");
        await grid.getByText("Apply filters").click();
        assert.match(await summary.textContent(),/2 selected.*2 outside current view/);
        await option("visible");
        assert.match(await summary.textContent(),/3 selected.*2 outside current view/);
        await grid.locator(".mr-chips button").click();
        await step("menu").click();
        assert.equal(await checked(menu).count(),3);
        const firstSection = menu.locator("summary").first();
        await firstSection.click();
        await summary.getByText("3 outside current view").waitFor();
        await firstSection.click();
        assert.equal(await checked(menu).count(),3);
        await more.tap();
        await shot("menu");
        await bar.locator("[data-action=clear-selection]").tap();
        assert.equal(await checked(menu).count(),0);
        assert.ok(await buy.isDisabled() && await schedule.isDisabled());
        await cancel.tap();
        await held(card(3,menu).locator("a[data-recipe-url]"));
        assert.equal(await checked(menu).count(),1);
        await step("recipes").tap();
        assert.equal(await checked(grid).count(),1);
        await grid.locator("[data-mr-view]").click();
        await link(0).press("Enter");
        for (const pos of [0,260,99999]) {
            const top = await scroll(pos);
            await cancel.tap();
            assert.ok(await bar.isHidden());
            assert.ok(Math.abs(await scroll()-top)<3,"Cancel moved the page from "+top+" to "+await scroll());
            assert.equal(await checked(grid).count(),0);
            await select.tap();
            await link(0).press("Space");
            await link(3).press("Enter");
        }
        assert.deepEqual(writes,[]);
        await buy.click();
        await apply.waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        await review.locator("footer [data-close]").click();
        assert.equal(await checked(grid).count(),2);
        await buy.click();
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await cart(3).getByText("In cart").waitFor();
        assert.deepEqual(writes[0].recipes.map(r=>r.url).sort(),[url(0),url(3)]);
        assert.equal(writes[0].recipes.find(r=>r.url===url(3)).quantity,1.5);
        await select.tap();
        await link(1).press("Space");
        await link(2).press("Space");
        await more.tap();
        await bar.locator("[data-cart=remove]").tap();
        await review.getByText("No direct quantity to remove.").waitFor();
        await apply.click();
        await cart(2).getByText("Add to cart").waitFor();
        assert.equal(await cart(1).innerText(),"In cart");
        assert.deepEqual(writes.at(-1).recipes.map(r=>r.url),[url(2)]);
        await select.tap();
        await link(2).press("Space");
        await link(3).press("Space");
        await schedule.tap();
        await submit.waitFor();
        assert.equal(await dialog.locator(".lp-items article").count(),2);
        await dialog.locator(".lp-back").tap();
        assert.equal(await checked(grid).count(),2);
        await schedule.tap();
        await submit.waitFor();
        await dialog.locator("[data-shop]").uncheck();
        await submit.click();
        await dialog.locator(".lp-review").waitFor();
        await submit.click();
        await bar.waitFor({state:"hidden"});
        await plan(3).getByText("In meal plan").waitFor();
        await plan(2).getByText("In meal plan").waitFor();
        await select.tap();
        await link(0).press("Space");
        await link(2).press("Space");
        await option("move-selection");
        await apply.waitFor();
        await review.getByText(/Current cookbook.*Supper Club/).waitFor();
        assert.equal(await review.locator("option[value=supper]").count(),0);
        await review.locator("select").selectOption("soups");
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await grid.locator('.mr-card').nth(3).waitFor({state:"detached"});
        assert.equal(await grid.locator(".mr-card").count(),3);
        await select.tap();
        await link(1).press("Space");
        await detail.locator(".cb-back").tap();
        await openBook("Soups");
        await cart(4).waitFor();
        assert.equal(await grid.locator(".mr-card").count(),3);
        assert.ok(await bar.isHidden());
        assert.equal(await checked(grid).count(),0);
        await select.tap();
        await option("matches");
        assert.equal(await checked(grid).count(),3);
        await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        await select.tap();
        await link(4).press("Space");
        await buy.click();
        await apply.waitFor();
        await page.evaluate(()=>location.hash="cookbooksCard");
        await review.waitFor({state:"hidden"});
        await openBook("Seasonal");
        // The first batch can finish mounting before the next chunk arrives.
        const results = root.locator('.cb-detail:not([aria-busy=true]) .mr-results[aria-busy=false]');
        await grid.locator(".mr-card").nth(55).waitFor({state:"attached"});
        await results.waitFor();
        assert.equal(await grid.locator(".mr-card").count(),56);
        await grid.locator("[data-mr-panel=sort]").click();
        await grid.locator(".cb-display select").selectOption("50");
        await results.waitFor();
        await select.tap();
        await option("visible");
        assert.equal(await checked(grid).count(),50);
        await grid.locator(".cb-pager").getByText("Next").click();
        await results.waitFor();
        assert.equal(await checked(grid).count(),0);
        assert.match(await summary.textContent(),/50 selected.*50 outside/);
        await grid.locator("[data-mr-panel=filters]").click();
        await grid.locator("input[name=query]").fill("Vegetable");
        await grid.getByText("Apply filters").click();
        await results.waitFor();
        await option("matches");
        assert.match(await summary.textContent(),/53 selected.*3 outside/);
        await grid.locator("[data-mr-panel=sort]").click();
        await grid.locator("[data-mr-order=desc]").click();
        await results.waitFor();
        assert.equal(await checked(grid).count(),50);
        await grid.locator(".cb-pager").getByText("Next").click();
        await results.waitFor();
        assert.equal(await checked(grid).count(),3);
        // A missing recipe on another page must prevent a partial review.
        let failed = false;
        await page.route("**"+endpoint+"?*",route=>{
            const body = route.request().postDataJSON();
            if (!failed && body.cookbook_id) {
                failed = true;
                return route.fulfill({json:{recipes:{[body.urls[0]]:null}}});
            }
            return route.fallback();
        });
        await option("move-selection");
        await bar.getByRole("alert").waitFor();
        assert.ok(await review.isHidden());
        assert.match(await summary.textContent(),/53 selected/);
        const start = batches.length;
        await option("move-selection");
        await apply.waitFor();
        assert.equal(await review.locator("li").count(),53);
        assert.deepEqual(batches.slice(start).filter(b=>b.cookbook_id==="seasonal").map(b=>b.urls.length),[24,24,5]);
        await review.locator("footer [data-close]").click();
        await cancel.tap();
        assert.equal(await grid.locator(".mr-card").count(),3);
        await select.tap();
        await option("visible");
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await bar.waitFor({state:"hidden"});
        assert.ok(await select.isDisabled());
        assert.ok(batches.every(b=>b.urls.length<=24));
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack, errors.slice(0,2), batches.slice(-2), writes.length,
            (await page.locator("dialog[open]").first().innerText({timeout:150}).catch(()=>"")).slice(-300));
        process.exitCode=1;
    } finally {await browser.close();}
})();
