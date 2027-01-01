const {chromium,webkit}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert=require("node:assert/strict");
const cookie=JSON.parse(require("node:fs").readFileSync(0,"utf8"));
const base=process.argv[2];
const engine=process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome";
(async()=>{
    const browser=engine==="webkit"?await webkit.launch():await chromium.launch({channel:engine});
    const context=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,reducedMotion:"reduce"});
    await context.addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    const page=await context.newPage();
    page.setDefaultTimeout(10000);
    await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
    const errors=[], generations=[], saves=[], carts=[], plans=[];
    page.on("pageerror",e=>errors.push(e.stack));
    page.on("console",m=>{if (["error","warning"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    let fail=false, failSave=false, pausePreview=false, releasePreview;
    await context.route("**/*", async route=>{
        const req=route.request();
        const {origin,pathname}=new URL(req.url());
        if (origin!==base || pathname==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (req.method()==="POST") {
            if (pathname==="/api/recipe-discovery" && req.postDataJSON().action==="preview") {
                generations.push(req.postDataJSON());
                if (pausePreview) {
                    pausePreview=false;
                    await new Promise(resolve=>releasePreview=resolve);
                    return route.fulfill({json:{error:"Stopped"}});
                }
                if (fail) {
                    fail=false;
                    return route.fulfill({json:{error:"Temporary preview failure"}});
                }
            }
            if (pathname.startsWith("/api/recipe-discovery/") && req.postDataJSON().action==="save") {
                if (failSave) {
                    failSave=false;
                    return route.fulfill({json:{error:"Temporary save failure"}});
                }
                saves.push(req.postDataJSON());
            }
            if (pathname==="/api/recipe-library/cart/apply") carts.push(req.postDataJSON());
            if (pathname==="/api/meal-plan/batches/bulk" && req.postDataJSON().library_action==="save") plans.push(req.postDataJSON());
        }
        return route.continue();
    });
    const hold=await require("./recipe_hold.cjs")(page,engine);
    const root=page.locator("#recipeDiscovery");
    const button=name=>root.locator('[data-rd="'+name+'"]');
    const shot=async name=>{
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+engine+"-discover-"+name+".png",animations:"disabled"
        });
    };
    const bar=root.locator(".rl-bulk");
    const selected=(n,outside=0)=>bar.locator("strong").filter({hasText:new RegExp("^"+n+" selected"+(outside?outside+" outside current results":"")+"$")}).waitFor();
    const more=bar.locator(".rl-more");
    const option=async act=>{
        await more.tap();
        await bar.locator("[data-action="+act+"],[data-cart="+act+"]").tap();
    };
    const review=page.locator("#rdSelectionReview");
    const apply=review.locator("[data-apply]:enabled");
    const dismiss=review.locator("footer [data-close]:enabled");
    const cart=page.locator("#discoveryCart dialog");
    const saveCart=cart.locator("[data-apply]:visible:enabled");
    const plan=page.locator("#libraryMealPlan");
    const submit=plan.locator(".lp-apply:enabled");
    const item=i=>root.locator('.rd-card[data-url="https://example.com/dish'+i+'"]');
    const idea=root.locator(".rd-card").filter({hasText:"Papas doradas"});
    const ready=()=>root.locator("#rdResults:visible").and(root.locator(".rd-scroll:not([inert]) #rdResults")).waitFor();
    const center=el=>el.evaluate(n=>n.scrollIntoView({block:"center",behavior:"instant"}));
    const position=()=>root.locator(".rd-scroll").evaluate(el=>el.scrollTop);
    const twice=el=>el.evaluate(e=>{e.click();e.click();});
    const check=i=>item(i).locator(".rl-select input").check();
    const hidden=el=>el.waitFor({state:"hidden"});
    try {
        await page.goto(base+"/#appPageHeader");
        assert.equal(await page.title(),"Shopping List");
        assert.equal(page.url(),base+"/#appPageHeader");
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay").count(),0);
        await page.getByRole("button",{name:/Discover recipes with AI/}).click();
        await button("both").click();
        await root.locator("[name=query]").fill("potato");
        await button("submit").click();
        await ready();
        await center(item(3));
        await item(3).locator(".rl-cart").waitFor();
        await center(item(3));
        await shot("initial");
        await hold(item(3).locator("h4"),true);
        assert.ok(await bar.isHidden());
        await center(item(3));
        await page.waitForTimeout(200);
        const before=await position();
        await hold(item(3).locator("h4"));
        await selected(1);
        assert.equal(await position(),before);
        await bar.locator("[data-action=cancel]").tap();
        assert.equal(await position(),before);
        await button("select").click();
        await check(3);
        await check(2);
        await selected(2);
        await page.keyboard.press("Escape");
        await hidden(bar);
        assert.ok(await root.isVisible());
        await button("extend").click();
        await ready();
        await center(idea);
        await page.waitForTimeout(280);
        await hold(idea.locator("h4"));
        await selected(1);
        await center(item(3));
        await item(3).locator("h4").tap();
        await selected(2);
        for (const width of [320,375,390,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width>1099?950:844});
            for (const theme of ["light","dark"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await center(item(3));
                await shot(theme+"-"+width);
                assert.ok(await root.evaluate(el=>[el,el.querySelector(".rd-scroll"),el.querySelector(".rl-bulk")].every(x=>x.scrollWidth<=x.clientWidth+1)),"overflow "+width);
                for (const el of [button("select"),more,bar.locator("[data-cart=add]"),bar.locator("[data-action=plan]")]) {
                    assert.ok(await el.evaluate(n=>{
                        const r=n.getBoundingClientRect();
                        return r.width>=40&&r.height>=40&&n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                    }),"clipped "+width+" "+el);
                }
            }
        }
        await page.setViewportSize({width:390,height:844});
        await more.tap();
        await shot("more");
        await page.keyboard.press("Escape");
        await selected(2);
        await bar.locator("[data-cart=add]").click();
        await apply.waitFor();
        assert.match(await review.innerText(),/1 needs AI/);
        await shot("mixed");
        assert.equal(generations.length,0);
        await review.locator("[data-ready]").click();
        await saveCart.waitFor();
        assert.equal(await cart.locator(".rl-review-recipes section").count(),1);
        await page.keyboard.press("Escape");
        await selected(2);
        assert.equal(carts.length,0);
        assert.equal(generations.length,0);
        await center(idea);
        await idea.getByText("Preview recipe",{exact:true}).tap();
        await button("back").waitFor();
        await root.locator("#rdPreview [data-review] .rd-tags").waitFor();
        assert.equal(await root.locator("[data-discovery-membership] .rd-tags").count(),0);
        await button("back").tap();
        await selected(2);
        assert.equal(generations.length,1);
        await option("visible");
        assert.equal(await root.locator("[data-conflicts] .rl-select input:checked").count(),0);
        assert.equal(await root.locator(".rd-card[hidden] .rl-select input:checked").count(),0);
        assert.equal(await root.locator(".rd-card:visible .rl-select input:not(:checked)").count(),0);
        await option("loaded");
        const count=await root.locator(".rd-card").count();
        assert.ok(count>=6);
        await bar.locator("strong").filter({hasText:count+" selected"}).waitFor();
        await bar.locator("strong").click();
        await dismiss.waitFor();
        assert.equal(await review.locator("ul>li").count(),count);
        assert.match(await review.innerText(),/Potential conflict/);
        await dismiss.click();
        await option("clear-selection");
        await selected(0);
        await check(3);
        await idea.locator(".rl-select input").check();
        await root.locator("[data-conflicts] summary").first().click();
        await root.locator(".rd-card").filter({hasText:"Potato dip"}).locator(".rl-select input").check();
        await selected(3);
        await bar.locator("[data-cart=add]").click();
        await apply.waitFor();
        assert.match(await review.innerText(),/1 preview ready/);
        fail=true;
        await twice(apply);
        await review.getByText("Temporary preview failure").waitFor();
        assert.equal(saves.length,0);
        await twice(apply);
        await review.getByText(/Previews ready\. Review/).waitFor();
        assert.equal(saves.length,0);
        assert.equal(generations.length,3);
        await review.locator("summary").first().click();
        await shot("previews");
        await review.locator("select").selectOption("__new");
        await review.locator("input:not([type=checkbox])").fill("AI picks");
        await twice(apply);
        await saveCart.waitFor();
        assert.equal(saves.length,2);
        assert.ok(saves[1].book && !saves[1].new_book);
        assert.equal(carts.length,0);
        assert.equal(await cart.locator(".rl-review-recipes section").count(),3);
        await twice(saveCart);
        await hidden(cart);
        await hidden(bar);
        assert.equal(carts.length,1);
        assert.equal(carts[0].recipes.length,3);
        await center(idea);
        await idea.locator(".rl-cart").getByText("In cart").waitFor();
        await button("select").tap();
        await check(3);
        await idea.locator(".rl-select input").check();
        await option("copy");
        await apply.waitFor();
        await review.locator("select").selectOption("soups");
        await apply.click();
        await hidden(bar);
        await button("select").click();
        await check(3);
        await idea.locator(".rl-select input").check();
        await option("favorite");
        await apply.click();
        await hidden(bar);
        await button("select").click();
        await check(3);
        await idea.locator(".rl-select input").check();
        await bar.locator("[data-action=plan]").tap();
        await apply.click();
        await submit.waitFor();
        await plan.locator("[data-shop]").uncheck();
        await submit.click();
        await plan.locator(".lp-review").waitFor();
        await submit.click();
        await hidden(bar);
        assert.equal(plans.length,1);
        assert.equal(plans[0].batches.length,2);
        await button("select").click();
        await check(3);
        await check(1);
        await option("remove");
        await apply.click();
        await saveCart.click();
        await hidden(cart);
        await selected(1);
        assert.equal(carts[1].recipes.length,1);
        assert.equal(carts[1].recipes[0].url,"https://example.com/dish3");
        await option("clear-selection");
        await button("more").tap();
        await ready();
        const rice=root.locator(".rd-card").filter({hasText:"Green rice"});
        await rice.locator(".rl-select input").check();
        await selected(1);
        await root.locator("[name=refinement]").fill("Make it vegetarian");
        await root.locator("#rdRefine button").tap();
        await ready();
        await selected(1,1);
        await bar.locator("strong").tap();
        await dismiss.waitFor();
        assert.match(await review.innerText(),/Green rice/);
        await shot("outside");
        await dismiss.click();
        await option("save");
        pausePreview=true;
        const request=page.waitForRequest(req=>req.url()===base+"/api/recipe-discovery" &&
            req.method()==="POST" && req.postDataJSON().action==="preview");
        await apply.click();
        await request;
        await dismiss.filter({hasText:"Stop"}).tap();
        releasePreview();
        await review.getByText(/Stopped\. Completed/).waitFor();
        assert.equal(saves.length,2);
        await apply.click();
        await review.getByText(/Previews ready\. Review/).waitFor();
        assert.equal(saves.length,2);
        failSave=true;
        await apply.click();
        await review.getByText("Temporary save failure").waitFor();
        await apply.click();
        await hidden(review);
        await hidden(bar);
        assert.equal(saves.length,3);
        await button("close").click();
        await page.evaluate(()=>openRecipeDiscovery("potato"));
        await button("local").tap();
        await button("submit").click();
        await ready();
        assert.ok(await bar.isHidden());
        await button("select").click();
        await check(3);
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await hidden(bar);
        assert.equal(generations.length,5);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack,errors.slice(0,2),generations.length,saves.length,carts.length,
            (await page.locator("dialog[open]").allInnerTexts()).join(" ").slice(-440));
        process.exitCode=1;
    } finally {await browser.close();}
})();
