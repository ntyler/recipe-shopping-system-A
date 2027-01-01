const {chromium, webkit} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const channel = process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome";
    const browser = channel === "webkit" ? await webkit.launch() : await chromium.launch({channel});
    const page = await browser.newPage({viewport:{width:390,height:844}, hasTouch:true, isMobile:true, reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(8000);
    page.on("pageerror", e=>errors.push(e.stack));
    page.on("console", m=>{if (["warning","error"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    await page.context().addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    await page.route("**/*", route=>{
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/fixture-cover/0")
            return route.fulfill({path:"PushShoppingList/static/images/ai-pantry-home-hero.png"});
        return route.continue();
    });
    const home = page.locator("#homeRecentRecipes");
    const card = n => home.locator("[data-recent-recipe-row]").nth(n);
    const bar = home.locator(".rl-bulk");
    const select = page.locator("[data-recent-select]");
    const checked = home.locator("[data-recipe-batch-select]:checked");
    const library = page.locator("#currentRecipeUrlLogCard.rl");
    const review = home.locator(".rl-review");
    const plan = page.locator("#libraryMealPlan");
    const center = n => card(n).evaluate(el=>el.scrollIntoView({block:"center",inline:"start",behavior:"instant"}));
    const position = n => card(n).evaluate(el=>{
        const {x,y} = el.getBoundingClientRect();
        return [x,y,el.parentElement.scrollLeft];
    });
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+channel+"-recent-"+name+".png",animations:"disabled"
        });
    };
    const client = channel === "webkit" ? null : await page.context().newCDPSession(page);
    async function hold(locator, swipe = false) {
        const box = await locator.boundingBox();
        const x = Math.round(box.x+box.width/2), y = Math.round(box.y+box.height/2);
        const pointer = {pointerId:1, pointerType:"touch", button:0, isPrimary:true, clientX:x, clientY:y};
        if (client) {
            const touch = (type,...touchPoints)=>client.send("Input.dispatchTouchEvent",{type,touchPoints});
            await touch("touchStart",{x,y,id:1});
            if (swipe) for (let i=1;i<=5;i++) await touch("touchMove",{x:x-i*30,y,id:1});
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
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
        await select.waitFor();
        assert.equal(new URL(page.url()).pathname,"/");
        assert.match(await page.title(),/Shopping List|AI Pantry/);
        assert.equal(await library.count(),0);
        await page.evaluate(()=>document.fonts.ready);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await center(0);
        const first = card(0).locator(".rl-photo");
        await hold(first,true);
        assert.ok(await bar.isHidden());
        if (client) assert.ok((await position(0))[2]>0);
        await center(0);
        const start = await position(0);
        await hold(first);
        await bar.waitFor();
        assert.ok((await position(0)).every((v,i)=>Math.abs(v-start[i])<=2));
        assert.equal(await checked.count(),1);
        assert.equal(await first.getAttribute("aria-pressed"),"true");
        const nav = await page.locator(".app-mobile-bottom-nav").boundingBox();
        const actions = await bar.boundingBox();
        assert.ok(actions.y+actions.height<=nav.y && actions.y+actions.height>=nav.y-20);
        await shot("mobile");
        await card(0).locator("[data-menu=actions]").tap();
        await card(0).locator("[data-popup=actions]").waitFor();
        await page.keyboard.press("Escape");
        assert.equal(await checked.count(),1);
        await center(1);
        await card(1).locator("h3 a").tap();
        assert.equal(await checked.count(),2);
        const before = await position(1);
        assert.ok(before[2]>0);
        await bar.locator("[data-action=cancel]").tap();
        await page.waitForTimeout(250);
        const after = await position(1);
        assert.ok(after.every((v,i)=>Math.abs(v-before[i])<=2),"Moved from "+before+" to "+after);
        assert.ok(await bar.isHidden());
        assert.equal(await first.getAttribute("aria-pressed"),null);
        assert.equal(await checked.count(),0);
        assert.equal(new URL(page.url()).pathname,"/");
        await shot("cancel");

        await select.tap();
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-action=visible]").tap();
        assert.equal(await checked.count(),4);
        for (const width of [320,430,768,1366,1920,390]) {
            await page.setViewportSize({width,height:width>1100?960:844});
            await center(0);
            assert.ok(await home.evaluate(el=>el.parentElement.scrollWidth<=el.parentElement.clientWidth+1));
            assert.ok(await bar.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            const box = await card(0).locator(".rl-select").boundingBox();
            const heart = await card(0).locator("[data-recipe-favorite]").boundingBox();
            assert.ok(box.x+box.width<=heart.x || box.y>=heart.y+heart.height);
            await shot(String(width));
        }
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-action=move-selection]").tap();
        await review.getByText("Destination for 4 selected").waitFor();
        await review.locator("footer [data-close]").tap();
        assert.equal(await checked.count(),4);
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-cart=remove]").tap();
        await review.locator("[data-apply]:enabled").waitFor();
        await review.locator("footer [data-close]").tap();
        assert.equal(await checked.count(),4);
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-action=clear-selection]").tap();
        assert.equal(await checked.count(),0);
        assert.ok(await bar.locator("[data-cart=add]").isDisabled());
        await center(0);
        await card(0).locator(".rl-select").tap();
        await center(3);
        await card(3).locator(".rl-photo").tap();
        await bar.locator("[data-cart=add]").tap();
        await review.locator("[data-apply]:enabled").waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        await review.locator("footer [data-close]").tap();
        assert.equal(await checked.count(),2);
        await bar.locator("[data-cart=add]").tap();
        await review.locator("[data-apply]:enabled").tap();
        await bar.waitFor({state:"hidden"});
        await card(3).locator(".in-cart").waitFor();
        assert.equal(await home.locator(".in-cart").count(),4);
        assert.equal(await checked.count(),0);

        await select.tap();
        for (const n of [2,3]) {
            await center(n);
            await card(n).locator(".rl-photo").tap();
        }
        await bar.locator("[data-action=plan]").tap();
        const apply = plan.locator(".lp-apply:enabled");
        await apply.waitFor();
        assert.equal(await plan.locator(".lp-items article").count(),2);
        await plan.locator(".lp-back").tap();
        await plan.waitFor({state:"hidden"});
        assert.equal(await checked.count(),2);
        await bar.locator("[data-action=plan]").tap();
        await apply.waitFor();
        await plan.locator("[data-shop]").uncheck();
        await apply.click();
        await plan.locator(".lp-review").waitFor();
        await apply.click();
        await bar.waitFor({state:"hidden"});
        await card(3).locator(".in-plan").waitFor();
        assert.equal(await home.locator(".in-plan").count(),4);
        assert.equal(await library.count(),0);

        await select.tap();
        await center(0);
        await first.press("Space");
        assert.equal(await checked.count(),1);
        await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        await select.tap();
        await first.tap();
        const fold = page.locator('[data-home-section=recipes] .home-fold-section');
        await fold.tap();
        await fold.tap();
        assert.equal(await checked.count(),0);
        assert.ok(await bar.isHidden());
        await page.setViewportSize({width:1366,height:960});
        await select.click();
        await first.click();
        await page.locator('[data-home-section="recipes"] a[data-app-page-target="recipesPage"]').click();
        await library.locator(".rl-card").first().waitFor();
        assert.equal(await library.locator("[data-recipe-batch-select]:checked").count(),0);
        await page.locator('[data-app-nav-action="home"]:visible').first().click();
        await home.waitFor();
        assert.ok(await bar.isHidden());
        assert.equal(await checked.count(),0);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        await first.tap();
        await page.waitForURL("**/recipe/edit?**",{waitUntil:"commit"});
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(errors,e.stack,page.url());
        process.exitCode=1;
    } finally {await browser.close();}
})();
