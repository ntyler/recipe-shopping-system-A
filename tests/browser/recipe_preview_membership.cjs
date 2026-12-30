const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const errors = [];
    const writes = [];
    page.setDefaultTimeout(9000);
    page.on("pageerror", e=>errors.push(e.stack));
    page.on("console", m=>{ if(m.type()==="error") errors.push(m.text()); });
    page.on("dialog", d=>d.accept());
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (route.request().method() !== "GET" &&
            ["/api/recipe-library/cart/apply","/api/recipe_preview/shopping-list","/api/meal-plan/batches/bulk"].includes(pathname))
            writes.push(pathname);
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/fixture-cover/0")
            return route.fulfill({path:"PushShoppingList/static/images/ai-pantry-home-hero.png"});
        return route.continue();
    });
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
    const root = page.locator("#recipePreviewPage");
    const group = root.locator(".recipe-membership");
    const plan = group.locator(".rl-scheduled");
    const cart = group.locator(".rl-cart");
    const schedule = page.locator("#libraryMealPlan");
    const review = page.locator("#recipePreviewCart dialog");
    const action = review.locator("select");
    const apply = review.locator("[data-apply]:enabled");
    const notice = page.locator(".eh-notice");
    const address = base + "/recipe/edit?viewer_user_id=user-a&url=" +
        encodeURIComponent("https://example.com/dish0") + "#recipe-preview";
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.context().addCookies([{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
        await page.goto(address, {waitUntil:"domcontentloaded",timeout:30000});
        await plan.waitFor();
        assert.match(await root.locator("h1").first().innerText(), /Papas a la Huancaína/);
        assert.match(await plan.innerText(),/In meal plan[\s\S]*Today · Dinner/);
        assert.equal(await cart.innerText(),"In cart");
        const pdf = root.locator("[data-preview-action=pdf]").first();
        const originalPDF = await pdf.innerText();
        for (const width of [390,320,430,768,1366,1920]) {
            await page.setViewportSize({width,height:width===1920?1080:width===1366?768:844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await group.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
                await fits(cart);
                await fits(plan);
                await shot("preview-"+theme+"-"+width);
                const position = (await plan.boundingBox()).y;
                await plan.tap();
                await schedule.locator("article").first().waitFor();
                assert.match(await schedule.innerText(), /4 servings/);
                assert.equal(await schedule.locator("article a").first().getAttribute("target"),"_blank");
                await fits(schedule.locator(".lp-apply"));
                await shot("preview-plan-"+theme+"-"+width);
                await page.keyboard.press("Escape");
                assert.ok(await plan.evaluate(el=>document.activeElement===el));
                await cart.tap();
                await action.waitFor();
                assert.equal(await action.inputValue(),"skip");
                assert.equal(await apply.count(),0);
                assert.match(await review.innerText(),/Direct · 2× · 8 servings/);
                assert.match(await review.innerText(),/crema/);
                await fits(action);
                await fits(review.locator("footer [data-close]"));
                assert.ok(await review.locator(".rl-review-body").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                await fits(review.locator("[data-open-list]"));
                if (width<=540) assert.equal(Math.round((await review.boundingBox()).width),width);
                await shot("preview-cart-"+theme+"-"+width);
                await action.selectOption("adjust");
                await fits(review.locator("input"));
                await fits(action);
                assert.ok(await review.locator("label").evaluate(el=>el.clientHeight<90));
                await action.selectOption("skip");
                await page.keyboard.press("Escape");
                assert.ok(await cart.evaluate(el=>document.activeElement===el));
                assert.ok(Math.abs((await plan.boundingBox()).y-position)<3);
            }
        }
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        assert.deepEqual(writes,[]);
        await plan.click();
        await schedule.locator("article").getByText("Edit",{exact:true}).click();
        const slot = schedule.locator(".lp-items [data-schedule-field=single-meal]");
        await slot.waitFor();
        assert.equal(await slot.inputValue(),"dinner");
        await slot.selectOption("lunch");
        await schedule.locator(".lp-apply:enabled").click();
        await schedule.locator(".lp-review").getByText(/Lunch/).waitFor();
        await schedule.locator(".lp-apply:enabled").click();
        await plan.getByText(/Today · Lunch/).waitFor();
        await plan.click();
        await schedule.getByText("Schedule again").click();
        await schedule.locator(".lp-items article").waitFor();
        await page.keyboard.press("Escape");
        await cart.click();
        await review.locator("[data-open-list]").click();
        await page.locator('[data-shop="list"]:visible').waitFor();
        await page.locator('[data-shop="close"]:visible').first().click();
        assert.equal(await pdf.innerText(),originalPDF);
        await root.locator('[data-preview-scale="3"]:visible').click();
        await root.locator('[data-preview-scale="3"][aria-pressed=true]').first().waitFor({state:"attached"});
        await cart.click();
        await review.getByText(/Direct · 2× · 8 servings/).waitFor();
        await page.keyboard.press("Escape");
        await root.locator("[data-preview-action=edit]:visible").click();
        await root.locator("h1 .quick-pencil").click();
        await root.locator("h1 input").fill("Unsaved recipe title");
        await root.locator("h1 input").press("Enter");
        await cart.click();
        await action.selectOption("adjust");
        await review.locator("input").fill("6");
        await apply.waitFor();
        await shot("preview-adjust");
        await apply.click();
        await review.waitFor({state:"hidden"});
        await cart.click();
        await review.getByText(/Direct · 1.5× · 6 servings/).waitFor();
        await action.selectOption("remove");
        await apply.click();
        await cart.waitFor({state:"hidden"});
        assert.ok(await plan.isVisible());
        await notice.getByText("Undo").click();
        await cart.waitFor();
        await notice.getByText("Redo").click();
        await cart.waitFor({state:"hidden"});
        await plan.click();
        await schedule.locator("article .lp-delete").first().click();
        await schedule.getByText("Remove this meal",{exact:true}).click();
        await group.waitFor({state:"hidden"});
        await notice.getByText("Undo").click();
        await plan.waitFor();
        await notice.getByText("Redo").click();
        await group.waitFor({state:"hidden"});
        assert.match(await root.locator("h1").first().innerText(),/Unsaved recipe title/);
        assert.equal(page.url(),address);
        assert.equal(await root.locator('[data-preview-scale="3"]').first().getAttribute("aria-pressed"),"true");
        await root.locator('[data-preview-action="shopping"]').click();
        await cart.waitFor();
        assert.ok(await plan.isHidden());
        await cart.click();
        await review.getByText(/Direct · 3× · 12 servings/).waitFor();
        await page.keyboard.press("Escape");
        await page.emulateMedia({media:"print"});
        assert.ok(await cart.isHidden());
        await page.emulateMedia({media:"screen"});
        await cart.waitFor();
        assert.equal(await page.locator("dialog[open]").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failed");
        console.error(errors,await page.locator("body").innerText().then(text=>text.slice(0,750)),error);
        process.exitCode=1;
    } finally { await browser.close(); }
})();
