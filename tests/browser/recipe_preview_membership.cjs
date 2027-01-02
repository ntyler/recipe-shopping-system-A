const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const {adding,...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const errors = [];
    const writes = [];
    page.setDefaultTimeout(9000);
    page.on("pageerror", e=>errors.push(e.stack));
    page.on("console", m=>{ if(["warning","error"].includes(m.type())) errors.push(m.text()); });
    page.on("dialog", d=>d.accept());
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (route.request().method() !== "GET" &&
            ["/api/recipe-library/cart/apply","/api/recipe_preview/shopping-list","/api/meal-plan/batches","/api/meal-plan/batches/bulk"].includes(pathname))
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
    const group = root.locator("[data-preview-membership]");
    const plan = group.locator(".rl-scheduled");
    const cart = group.locator(".rl-cart");
    const schedule = page.locator("#libraryMealPlan");
    const review = page.locator("#recipePreviewCart dialog");
    const action = review.locator("select");
    const apply = review.locator("[data-apply]:enabled");
    const notice = page.locator(".eh-notice");
    const address = base + "/recipe/edit?viewer_user_id=user-a&url=" +
        encodeURIComponent("https://example.com/dish0") + "#recipe-preview";
    const widths = [390,320,430,768,1366,1920];
    async function pair(inPlan,inCart) {
        const labels = [inPlan ? "In meal plan" : "Add to meal plan", inCart ? "In cart" : "Add to cart"];
        await page.waitForFunction(labels=>{
            const buttons=document.querySelectorAll("#recipePreviewPage [data-preview-membership] :is(.rl-scheduled,.rl-cart)");
            return buttons.length===2 && [...buttons].every((el,i)=>el.getClientRects().length && !el.disabled &&
                el.innerText.trim().startsWith(labels[i]) && el.getAttribute("aria-label")?.startsWith(labels[i]));
        },labels);
        assert.equal(await cart.getAttribute("aria-haspopup"),inCart ? "dialog" : null);
    }
    async function layout(name,inPlan,inCart) {
        await pair(inPlan,inCart);
        const actions = root.locator(".recipe-preview-actions :is([data-preview-action=back],[data-preview-action=edit],[data-preview-action=options],[data-preview-action=print])");
        assert.equal(await actions.count(),4);
        for (const width of widths) {
            await page.setViewportSize({width,height:width===1920?1080:width===1366?768:844});
            for (const theme of ["dark","light"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await group.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
                await fits(plan);
                await fits(cart);
                const a = await plan.boundingBox(), b = await cart.boundingBox();
                assert.ok(a.height>=44 && a.y===b.y && a.height===b.height && a.x+a.width<b.x);
                const sameColor = await group.evaluate(el=>
                    getComputedStyle(el.querySelector(".rl-cart")).color === getComputedStyle(el.querySelector(".rl-scheduled")).color
                );
                assert.equal(sameColor,!inCart && !inPlan,"Cart and plan states at "+width+" in "+theme);
                assert.ok(await actions.evaluateAll(list=>list.every(el=>{
                    const r = el.getBoundingClientRect();
                    return r.height>=44 && r.left>=-1 && r.right<=innerWidth+1;
                })), "Preview toolbar clipped or too small at "+width+" in "+theme);
                if (width===390 && theme==="dark" || width===1366 && theme==="light") {
                    await shot(name+"-"+theme+"-"+width);
                    if (process.env.RECIPE_SCREENSHOTS && width===390) await group.screenshot({
                        path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
                    });
                }
            }
        }
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
    }
    async function addActions() {
        const dialog = page.locator("#recipePreviewMealDialog");
        const submit = dialog.locator("[data-schedule-submit]:enabled");
        await root.locator('[data-preview-scale="2"]:visible').click();
        await root.locator('[data-preview-scale="2"][aria-pressed=true]').first().waitFor({state:"attached"});
        await layout("neither",false,false);
        await plan.click();
        await submit.waitFor();
        assert.equal(await dialog.locator('[data-schedule-field="household"]').inputValue(),"8");
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        assert.ok(await plan.evaluate(el=>document.activeElement===el));
        assert.deepEqual(writes,[]);
        const position = (await plan.boundingBox()).y;
        await page.route("**/api/meal-plan/batches",route=>
            route.fulfill({json:{ok:false,error:"Test meal error"}}),{times:1});
        await plan.click();
        await submit.click();
        await dialog.getByText("Test meal error",{exact:true}).waitFor();
        await pair(false,false);
        await submit.click();
        await dialog.waitFor({state:"hidden"});
        await pair(true,false);
        assert.ok(Math.abs((await plan.boundingBox()).y-position)<3,"Adding a meal must not scroll away from the header");
        assert.deepEqual(writes,["/api/meal-plan/batches"]);
        assert.equal(await notice.getByText("View Meal Planner").getAttribute("target"),"_blank");
        await notice.getByText("Undo").click();
        await pair(false,false);
        await notice.getByText("Redo").click();
        await layout("plan-only",true,false);
        await plan.click();
        await schedule.locator("article .lp-delete").first().click();
        await schedule.getByText("Remove this meal",{exact:true}).click();
        await pair(false,false);
        await page.route("**/api/recipe_preview/shopping-list",route=>
            route.fulfill({json:{ok:false,error:"Test cart error"}}),{times:1});
        await group.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
        const originalY = (await cart.boundingBox()).y;
        await cart.click();
        await group.getByText("Test cart error",{exact:true}).waitFor();
        await pair(false,false);
        const pending = await cart.evaluate(el=>{
            el.click();
            el.click();
            return [el.disabled,el.getAttribute("aria-busy"),el.innerText.trim()];
        });
        assert.deepEqual(pending,[true,"true","Adding…"]);
        await pair(false,true);
        assert.ok(Math.abs((await cart.boundingBox()).y-originalY)<3,"Cart confirmation should not move the buttons");
        assert.ok(await group.getByText("Test cart error").isHidden());
        await notice.getByText("Undo").click();
        await pair(false,false);
        await notice.getByText("Redo").click();
        await layout("cart-only",false,true);
        assert.equal(writes.filter(path=>path==="/api/recipe_preview/shopping-list").length,1);
        await cart.tap();
        await review.getByText(/Direct · 2× · 8 servings/).waitFor();
        await page.keyboard.press("Escape");
        await plan.tap();
        await submit.click();
        await dialog.waitFor({state:"hidden"});
        await layout("both",true,true);
        assert.equal(page.url(),address);
        assert.equal(await page.locator("dialog[open]").count(),0);
        await page.reload({waitUntil:"domcontentloaded",timeout:30000});
        await pair(true,true);
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.context().addCookies([{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
        let release;
        if (adding) {
            const gate = new Promise(resolve=>{release=resolve;});
            await page.route("**/api/meal-plan?*",async route=>{
                await gate;
                await route.fulfill({json:{ok:true,meals:[]}});
            },{times:1});
        }
        await page.goto(address, {waitUntil:"domcontentloaded",timeout:30000});
        if (adding) {
            await group.getByText("Checking meal plan and cart…").waitFor();
            assert.equal(await group.locator("button:visible").count(),0);
            release();
            await group.getByText("Retry").click();
        }
        await pair(!adding,!adding);
        assert.match(await page.title(), /Papas a la Huancaína/);
        assert.match(await root.locator("h1").first().innerText(), /Papas a la Huancaína/);
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(),0);
        if (adding) {
            await addActions();
            console.log(JSON.stringify({errors}));
            return;
        }
        assert.match(await plan.innerText(),/In meal plan[\s\S]*Today · Dinner/);
        assert.equal(await cart.innerText(),"In cart");
        const pdf = root.locator("[data-preview-action=pdf]").first();
        const originalPDF = await pdf.innerText();
        for (const width of widths) {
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
                assert.equal(await review.locator("[data-portions]").innerText(),
                    width <= 365 ? "2× · 8 servings" : "Direct · 2× · 8 servings");
                assert.match(await review.innerText(),/crema/);
                await fits(action);
                await fits(review.locator("header [data-close]"));
                await fits(review.locator("[data-step='-1']"));
                await fits(review.locator("[data-step='1']"));
                assert.equal(await review.locator("input").inputValue(),"8");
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
        await pair(true,false);
        await notice.getByText("Undo").click();
        await pair(true,true);
        await notice.getByText("Redo").click();
        await pair(true,false);
        await plan.click();
        await schedule.locator("article .lp-delete").first().click();
        await schedule.getByText("Remove this meal",{exact:true}).click();
        await pair(false,false);
        await notice.getByText("Undo").click();
        await pair(true,false);
        await notice.getByText("Redo").click();
        await pair(false,false);
        assert.match(await root.locator("h1").first().innerText(),/Unsaved recipe title/);
        assert.equal(page.url(),address);
        assert.equal(await root.locator('[data-preview-scale="3"]').first().getAttribute("aria-pressed"),"true");
        await root.locator('[data-preview-action="shopping"]').click();
        await pair(false,true);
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
