const {chromium,webkit} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish"+i;
const endpoint = "/api/search/membership";
const results = base+"/search?viewer_user_id=user-a&q=supper";

(async () => {
    const channel = process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome";
    const browser = channel==="webkit" ? await webkit.launch() : await chromium.launch({channel});
    const context = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,reducedMotion:"reduce"});
    await context.addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    const errors=[], batches=[], writes=[];
    page.on("pageerror",e=>errors.push(e.stack));
    page.on("console",m=>{if (["error","warning"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    await context.route("**/*", route=>{
        const req=route.request();
        const {origin,pathname}=new URL(req.url());
        if (origin!==base || pathname==="/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname===endpoint) batches.push(req.postDataJSON().urls);
        if (["/api/recipe-library/cart/apply","/api/meal-plan/batches/bulk"].includes(pathname))
            writes.push(req.postDataJSON());
        return route.continue();
    });
    const root=page.locator("#searchResultsPage");
    const query=root.getByRole("searchbox");
    const form=root.locator(".global-search-results-form");
    const select=root.locator(".search-select");
    const card=i=>root.locator(".global-search-recipe").filter({has:page.locator('[data-search-membership="'+url(i)+'"]')});
    const title=i=>card(i).locator(".global-search-result-copy strong");
    const cart=i=>card(i).locator(".rl-cart");
    const box=i=>card(i).locator("[data-recipe-batch-select]");
    const bar=root.locator(".rl-bulk");
    const cancel=bar.locator("[data-action=cancel]");
    const summary=bar.locator("strong");
    const buy=bar.locator("[data-cart=add]");
    const schedule=bar.locator("[data-action=plan]");
    const more=bar.locator(".rl-more");
    const review=page.locator("#searchCart dialog");
    const apply=review.locator("[data-apply]:visible:enabled");
    const plan=page.locator("#libraryMealPlan");
    const submit=plan.locator(".lp-apply:enabled");
    const center=el=>el.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
    const hold=await require("./recipe_hold.cjs")(page,channel);
    const scroll=pos=>page.locator("#appContent").evaluate(async(el,pos)=>{
        if (pos!==undefined) el.scrollTop=pos;
        await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
        return el.scrollTop;
    },pos);
    const shot=async name=>{
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+channel+"-selection-"+name+".png",animations:"disabled"
        });
    };
    const selected=async (n,outside=0)=>{
        const text=n+" selected"+(outside?" "+outside+" outside current results":"");
        await summary.filter({hasText:text}).waitFor();
        assert.equal((await summary.textContent()).trim(),text);
    };
    const option=async action=>{
        await more.click();
        await bar.locator("[data-action="+action+"],[data-cart="+action+"]").click();
    };
    // WebKit reports canceled startup fetches as access errors on rapid navigation.
    let startup;
    page.on("request",request=>{
        if (request.isNavigationRequest()) startup=null;
        if (request.url()===base+"/api/extract_progress") startup=request;
    });
    const settle=async()=>{
        if (channel!=="webkit") return;
        if (!startup) await page.waitForResponse(base+"/api/extract_progress");
        const pending=await page.requests();
        await Promise.all(pending.filter(r=>r.resourceType()==="fetch").map(async r=>(await r.response())?.finished()));
    };
    const navigate=async action=>{
        await settle();
        await Promise.all([page.waitForEvent("domcontentloaded"),action()]);
        await root.waitFor();
    };
    const search=async value=>{
        await query.fill(value);
        await navigate(()=>form.getByRole("button",{name:"Search"}).click());
    };
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(results);
        await cart(3).waitFor();
        assert.equal(page.url(),results);
        assert.match(await page.title(),/Search AI Pantry/);
        await root.getByRole("heading",{name:"Search results"}).waitFor();
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        assert.equal(await root.locator(".global-search-recipe").count(),5);
        assert.equal(await root.locator("[data-search-membership$='/stub'] ~ .rl-select").count(),0);
        assert.equal(await root.locator(".global-search-result-group").last().locator(".rl-select").count(),0);
        await center(title(3));
        await shot("normal");
        await hold(title(3),true);
        assert.ok(await bar.isHidden());
        await center(title(3));
        await page.waitForTimeout(200);
        const y=await scroll();
        await hold(title(3));
        await selected(1);
        assert.equal(await scroll(),y);
        assert.equal(page.url(),results);
        await center(title(0));
        await title(0).tap();
        await selected(2);
        assert.ok(await box(3).isChecked() && await box(0).isChecked());
        await box(0).press("Enter");
        await selected(1);
        await title(0).press("Space");
        await title(0).blur();
        await selected(2);
        for (const width of [320,375,390,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width>1099?940:844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await root.locator(".global-search-result-group").first().evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
                await scroll();
                await shot(theme+"-"+width);
                assert.ok(await root.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"overflow at "+width);
                for (const control of [select,buy,schedule,more,cancel,card(3).locator(".rl-select")]) {
                    assert.ok(await control.evaluate(el=>{
                        const r=el.getBoundingClientRect();
                        return r.width>=40 && r.height>=40 && r.left>=0 && r.right<=innerWidth+1 &&
                            el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                    }),"clipped at "+width+" "+control);
                }
                if (width<1100) {
                    const nav=await page.locator(".app-mobile-bottom-nav").boundingBox();
                    const rect=await bar.boundingBox();
                    assert.ok(nav.y>=rect.y+rect.height);
                }
            }
        }
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await more.tap();
        await shot("more");
        await page.keyboard.press("Escape");
        await selected(2);
        await navigate(()=>root.locator(".global-search-result-filters a[href$='type=cookbooks']").click());
        await selected(2,2);
        assert.equal(await root.locator(".global-search-recipe").count(),0);
        assert.equal(await root.locator(".global-search-result-row").count(),1);
        await search("no-match-example");
        await selected(2,2);
        await root.getByText("No results",{exact:true}).waitFor();
        await shot("empty");
        await search("lemon tart");
        await cart(5).waitFor();
        await selected(2,2);
        await center(title(5));
        await title(5).tap();
        await selected(3,2);
        await shot("cross-search");
        await summary.click();
        await review.getByText("Selected recipes").waitFor();
        assert.equal(await review.locator("li").count(),3);
        await shot("review");
        await review.getByRole("button",{name:/Remove Papas/}).click();
        await review.getByRole("button",{name:"Done"}).click();
        await selected(2,1);
        await root.locator("#globalSearchResultsFavorites").check();
        await search("supper");
        await cart(0).waitFor();
        await selected(2,1);
        assert.ok(await box(3).isChecked());
        assert.ok(!(await box(0).isChecked()));
        await navigate(()=>form.getByText("Clear filter").click());
        await selected(2,1);
        await navigate(()=>page.goBack());
        await selected(2,1);
        await navigate(()=>page.goForward());
        await selected(2,1);
        await navigate(()=>page.reload());
        await selected(2,1);
        assert.equal(writes.length,0);
        await buy.click();
        await apply.waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        await review.locator("footer [data-close]").click();
        await selected(2,1);
        await buy.click();
        await apply.waitFor();
        await apply.evaluate(el=>{el.click();el.click();});
        await bar.waitFor({state:"hidden"});
        assert.equal(writes.length,1);
        assert.deepEqual(writes[0].recipes.map(row=>row.url).sort(),[url(3),url(5)]);
        assert.equal(writes[0].recipes.find(row=>row.url===url(3)).quantity,1.5);
        await cart(3).getByText("In cart").waitFor();
        await select.click();
        for (const i of [1,2]) await box(i).check();
        await selected(2);
        await option("remove");
        await review.getByText("No direct quantity to remove.").waitFor();
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await cart(2).getByText("Add to cart").waitFor();
        assert.deepEqual(writes.at(-1).recipes.map(r=>r.url),[url(2)]);
        assert.equal(await cart(1).innerText(),"In cart");
        await select.click();
        await box(2).check();
        await search("lemon tart");
        await option("visible");
        await selected(2,1);
        await schedule.tap();
        await submit.waitFor();
        assert.equal(await plan.locator(".lp-items article").count(),2);
        await plan.locator(".lp-back").tap();
        await selected(2,1);
        await schedule.tap();
        await submit.waitFor();
        await plan.locator("[data-shop]").uncheck();
        await submit.click();
        await plan.locator(".lp-review").waitFor();
        await submit.click();
        await bar.waitFor({state:"hidden"});
        await card(5).getByText("In meal plan").waitFor();
        assert.deepEqual(writes.at(-1).batches.map(b=>b.recipe_url).sort(),[url(2),url(5)]);
        await search("supper");
        await cart(0).waitFor();
        await select.click();
        await option("matches");
        await selected(4);
        await option("clear-selection");
        await selected(0);
        assert.ok(await buy.isDisabled() && await schedule.isDisabled());
        await box(0).check();
        await box(1).check();
        await page.route("**"+endpoint+"?*",route=>{
            const data=route.request().postDataJSON();
            return route.fulfill({json:{recipes:{[data.urls[0]]:null}}});
        },{times:1});
        await option("move-selection");
        await bar.getByRole("alert").waitFor();
        assert.match(await bar.innerText(),/no longer available/);
        await selected(2);
        assert.ok(await review.isHidden());
        await option("move-selection");
        await apply.waitFor();
        await review.locator("select").first().selectOption("supper");
        await apply.click();
        await review.getByRole("status").filter({hasText:/already/i}).waitFor();
        await review.locator("footer [data-close]").click();
        await selected(2);
        await option("move-selection");
        await apply.waitFor();
        await review.locator("select").first().selectOption("soups");
        const refreshed=page.waitForResponse(r=>new URL(r.url()).pathname===endpoint);
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await (await refreshed).finished();
        for (const pos of [0,250,99999]) {
            await select.click();
            await box(3).check();
            const before=await scroll(pos);
            await cancel.tap();
            await bar.waitFor({state:"hidden"});
            assert.ok(Math.abs(before-await scroll())<3,"Scroll changed on cancel at "+pos);
            assert.equal(await query.inputValue(),"supper");
            assert.equal(page.url(),results);
        }
        await select.click();
        await box(3).check();
        await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        await select.click();
        await box(3).check();
        const tab=await context.newPage();
        await tab.goto(results);
        assert.ok(await tab.locator("#searchResultsPage .rl-bulk").isHidden());
        await tab.close();
        await page.bringToFront();
        await selected(1);
        await search("orchard");
        await selected(1,1);
        assert.equal(await root.locator(".global-search-recipe").count(),50);
        await option("visible");
        await selected(51,1);
        await option("matches");
        await selected(55,5);
        await option("matches");
        await selected(55,5);
        await summary.click();
        await review.getByText("Selected recipes").waitFor();
        assert.equal(await review.locator("li").count(),55);
        await review.locator("footer [data-close]").click();
        await shot("all-matching");
        await search("supper");
        await selected(55,54);
        await cancel.click();
        await navigate(()=>page.reload());
        await cart(3).waitFor();
        assert.ok(await bar.isHidden());
        await center(title(3));
        await settle();
        await title(3).tap();
        await page.waitForURL(u=>u.hash==="#recipe-preview" && u.searchParams.get("url")===url(3));
        await navigate(()=>page.goBack());
        await cart(3).waitFor();
        await select.click();
        await box(3).check();
        await settle();
        await page.goto(base+"/recipes?viewer_user_id=user-a#recipesPage");
        await page.waitForLoadState("networkidle");
        await navigate(()=>page.goBack());
        await cart(3).waitFor();
        assert.ok(await bar.isHidden(),"Leaving search should end selection");
        await select.click();
        await box(3).check();
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await bar.waitFor({state:"hidden"});
        assert.ok(await select.isDisabled());
        assert.ok(batches.every(b=>b.length<=24 && new Set(b).size===b.length));
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack,errors.slice(0,2),page.url(),batches.slice(-1),writes.length,
            (await root.innerText({timeout:200}).catch(()=>"")).slice(-320),
            (await page.locator("dialog[open]").first().innerText({timeout:250}).catch(()=>"")).slice(-250));
        process.exitCode=1;
    } finally {await browser.close();}
})();
