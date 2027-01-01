const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish" + i;
const endpoint = "/api/cookbooks/membership";

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context = await browser.newContext({viewport:{width:1366,height:900},hasTouch:true,reducedMotion:"reduce"});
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
    const notice = page.locator(".eh-notice");
    const center = locator => locator.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    const y = locator => locator.evaluate(el=>el.getBoundingClientRect().top);
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    async function reachable(button) {
        await center(button);
        await button.waitFor();
        assert.ok(await button.evaluate(el=>{
            const r=el.getBoundingClientRect();
            return r.width>=44 && r.height>=44 && r.left>=-1 && r.right<=innerWidth+1 &&
                el.scrollWidth<=el.clientWidth+1 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }),"Clipped or hidden at "+page.viewportSize().width+" "+button);
    }
    async function returned(button,top) {
        assert.equal(await button.evaluate(el=>el===document.activeElement),true,"Focus moved");
        assert.ok(Math.abs(await y(button)-top)<3,"Scroll moved");
        assert.match(page.url(), /#cookbooksCard\/supper/);
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(base+"/cookbooks#cookbooksCard",{waitUntil:"domcontentloaded"});
        await root.locator(".cb-open").first().waitFor();
        assert.match(await page.title(),/Cookbooks/);
        assert.equal(await root.locator(".cb-library .recipe-membership").count(),0);
        assert.deepEqual(batches,[]);
        await root.locator(".cb-open").filter({hasText:"Supper Club"}).click();
        await cart(3).waitFor();
        assert.match(page.url(),/cookbooksCard\/supper/);
        assert.equal(await grid.locator(".recipe-membership").count(),4);
        assert.equal(await grid.locator(".mr-card").count(),5);
        assert.deepEqual(batches.map(b=>b.length),[4]);
        for (const i of [0,1,2,3]) {
            assert.equal(await plan(i).getAttribute("aria-label").then(t=>t.startsWith("In meal plan")),i<2);
            assert.equal(await cart(i).innerText(),[1,2].includes(i)?"In cart":"Add to cart");
        }
        assert.match(await plan(0).innerText(),/Today · Breakfast \+1\smore/);
        for (const width of [1366,1920,768,320,375,430,390]) {
            await page.setViewportSize({width,height:width>1099?920:844});
            for (const theme of ["light","dark"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await page.locator("#appContent").evaluate(el=>el.scrollTop=0);
                await shot("cookbook-"+theme+"-"+width);
                assert.ok(await grid.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                for (const i of [0,1,2,3]) {
                    await reachable(plan(i));
                    await reachable(cart(i));
                }
                const slots = await grid.locator("[data-cookbook-membership]").evaluateAll(groups=>groups.map(group=>{
                    const plan = group.querySelector(".rl-scheduled").getBoundingClientRect();
                    const cart = group.querySelector(".rl-cart").getBoundingClientRect();
                    return {top:plan.top,stacked:cart.top>=plan.bottom,width:group.firstElementChild.clientWidth};
                }));
                assert.ok(Math.abs(slots[0].top-slots[1].top)<2,JSON.stringify(slots));
                for (const slot of slots) assert.equal(slot.stacked,slot.width<292,JSON.stringify(slots));
            }
        }
        await grid.locator("[data-mr-view]").tap();
        await reachable(cart(3));
        await shot("cookbook-list");
        await grid.locator("[data-mr-view]").tap();
        await center(cart(3));
        const before = await y(cart(3));
        await cart(3).tap();
        await apply.waitFor();
        assert.match(await review.innerText(),/Garden salad/);
        assert.equal(await review.locator("input").inputValue(),"6");
        await shot("cookbook-cart");
        await page.keyboard.press("Escape");
        await review.waitFor({state:"hidden"});
        await returned(cart(3),before);
        assert.deepEqual(writes,[]);
        // A quick double tap during a status refresh should open one fresh review.
        await cart(3).evaluate(el=>{
            window.dispatchEvent(new Event("recipe-cart-changed"));
            el.click();
            el.click();
            if (el.ariaBusy!=="true") throw Error("Expected a pending action");
        });
        await apply.waitFor();
        assert.equal(await cart(3).getAttribute("aria-busy"),null);
        await apply.evaluate(el=>{el.click();el.click();});
        await cart(3).getByText("In cart").waitFor();
        await returned(cart(3),before);
        assert.equal(writes.length,1);
        assert.deepEqual(writes[0].recipes,[{url:url(3),quantity:1.5,action:"add"}]);
        await notice.getByText("Undo").click();
        await cart(3).getByText("Add to cart").waitFor();
        await notice.getByText("Redo").click();
        await cart(3).getByText("In cart").waitFor();
        await root.locator("[data-cb=menu]").tap();
        // Menu actions mount near the viewport. Scroll past the banner to the fourth dish.
        await center(menu.getByText("Garden salad", {exact:true}));
        await cart(3,menu).getByText("In cart").waitFor();
        assert.equal(await menu.getByText(/Order online/).first().getAttribute("href"),"https://example.com/order0");
        await menu.getByText("$10.50").waitFor();
        await center(cart(3,menu));
        await shot("cookbook-menu");
        await cart(3,menu).tap();
        await review.locator("select").selectOption("adjust");
        await review.locator("input").fill("4");
        await apply.click();
        await review.waitFor({state:"hidden"});
        await cart(3,menu).tap();
        await review.getByText(/Direct · 1× · 4 servings/).waitFor();
        await review.locator("select").selectOption("remove");
        await apply.click();
        await cart(3,menu).getByText("Add to cart").waitFor();
        assert.equal(await cart(3).textContent().then(t=>t.trim()),"Add to cart");
        await cart(1,menu).tap();
        await review.getByText(/Meal plan quantities are protected/).waitFor();
        assert.equal(await review.locator('option[value="remove"]').count(),0);
        await page.keyboard.press("Escape");
        await center(plan(3,menu));
        const position = await y(plan(3,menu));
        await plan(3,menu).tap();
        await submit.waitFor();
        assert.match(await dialog.locator(".lp-items").innerText(),/Garden salad/);
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("cookbook-planner");
        await submit.click();
        await dialog.locator(".lp-review").getByText("Meal plan only").waitFor();
        await submit.evaluate(el=>{el.click();el.click();});
        await plan(3,menu).getByText("In meal plan").waitFor();
        await returned(plan(3,menu),position);
        assert.equal(writes.at(-1).batches[0].recipe_url,url(3));
        assert.equal(await cart(3,menu).innerText(),"Add to cart");
        assert.equal(writes.filter(w=>w.library_action==="save").length,1);
        await root.locator("[data-cb=recipes]").tap();
        await plan(3).getByText("In meal plan").waitFor();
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
        await page.route("**"+endpoint+"?*",r=>r.fulfill({json:{recipes:{}}}),{times:1});
        await page.evaluate(()=>window.dispatchEvent(new Event("recipe-cart-changed")));
        await slot(2).getByText("Retry").waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        assert.ok(await cart(2).isDisabled());
        await slot(2).getByText("Retry").click();
        await slot(2).getByText("Retry").waitFor({state:"hidden"});
        assert.ok(await cart(2).isEnabled());
        // Remove a direct contribution from Recipes while its namesake remains in the plan.
        const other = await context.newPage();
        other.on("pageerror",e=>errors.push(e.stack));
        other.setDefaultTimeout(10000);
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
        await grid.locator('[data-mr-panel="filters"]').tap();
        await grid.locator("input[name=query]").fill("Garden");
        await grid.getByText("Apply filters").tap();
        await grid.locator(".mr-chips button").waitFor();
        assert.equal(await grid.locator(".mr-card").count(),1);
        await plan(3).focus();
        await page.keyboard.press("Enter");
        await submit.waitFor();
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        assert.equal(await grid.locator(".mr-card").count(),1);
        assert.ok(await grid.locator(".mr-chips button").isVisible());
        await grid.locator(".mr-chips button").click();
        await page.clock.setFixedTime(new Date("2035-01-04T11:00:00"));
        await page.evaluate(()=>window.dispatchEvent(new Event("app-calendar-changed")));
        await plan(0).getByText("Add to meal plan").waitFor();
        await root.locator(".cb-detail .cb-back").tap();
        await root.locator(".cb-open").filter({hasText:"Unclassified"}).tap();
        await cart(5).waitFor();
        await root.locator(".cb-detail .cb-back").tap();
        await root.locator(".cb-open").filter({hasText:"Soups"}).tap();
        await cart(4).waitFor();
        await root.locator("[data-cb=advanced]").tap();
        const legacy = root.locator("#cookbooksCard [data-cookbook-recipe-card]");
        await cart(4,legacy).waitFor();
        await reachable(cart(4,legacy));
        await shot("cookbook-management");
        await cart(4,legacy).tap();
        await review.getByText("Potato soup").first().waitFor();
        await page.keyboard.press("Escape");
        await review.waitFor({state:"hidden"});
        await page.evaluate(()=>{
            document.body.dataset.viewerUserId="user-b";
            window.dispatchEvent(new Event("recipe-cart-changed"));
        });
        await slot(4,legacy).getByText("Account changed. Reload Cookbooks.").waitFor();
        assert.equal(await root.locator(".rl-cart:visible,.rl-scheduled:visible").count(),0);
        // Reopen via Home and exercise progressive mounting without persisting hundreds of test recipes.
        const large = Array.from({length:550},(_,i)=>({
            name:"Soup "+i, url:url(i), saved_recipe:true, rating:4, profiles:[], category:"Soup",
            section:"Course "+Math.floor(i/25)
        }));
        await page.route("**/sections/cookbooks?view=cards&id=supper",r=>{
            const parts = [{cards:large.slice(0,16),book:{name:"Supper Club",id:"supper",count:large.length,menu:true},
                sections:[],links:[{name:"Dinner",url:"/menus/dinner"}]}];
            for (let i=16;i<large.length;i+=96) parts.push(large.slice(i,i+96));
            return r.fulfill({contentType:"application/x-ndjson",body:parts.map(p=>JSON.stringify(p)+"\n").join("")});
        });
        await page.route("**"+endpoint+"?*",r=>{
            const links = r.request().postDataJSON().urls;
            batches.push(links);
            return r.fulfill({json:{recipes:Object.fromEntries(links.map(url=>[url,{
                url,cart:{direct:false,planned:false,quantity:1},meal_plan:null,has_ingredients:true
            }]))}});
        });
        const start = batches.length;
        await page.goto(base+"/#cookbooksCard/supper",{waitUntil:"domcontentloaded"});
        await cart(0).waitFor();
        await grid.locator(".mr-results[aria-busy=false]").waitFor();
        assert.equal(await grid.locator(".mr-card").count(),large.length);
        assert.ok(await grid.locator(".recipe-membership").count()<50);
        await center(slot(549));
        await cart(549).waitFor();
        await reachable(plan(549));
        assert.ok(batches.slice(start).flat().length<60);
        assert.ok(batches.every(b=>b.length<=24 && new Set(b).size===b.length));
        await root.locator("[data-cb=menu]").tap();
        await menu.locator("article").first().waitFor();
        const nav = menu.getByRole("navigation", {name:"Menu categories"});
        for (const [width,columns] of [[390,1],[1366,2],[1920,3]]) {
            await page.setViewportSize({width,height:844});
            assert.equal(await menu.locator(".cb-dishes").first().evaluate(el =>
                getComputedStyle(el).gridTemplateColumns.split(" ").length), columns);
            assert.ok(await menu.evaluate(el => el.scrollWidth<=el.clientWidth+1));
            const jump = nav.getByText("Course 3", {exact:true});
            await jump.click();
            await nav.locator('[aria-current="location"]').filter({hasText:"Course 3"}).waitFor();
            await reachable(cart(75,menu));
            await center(slot(135,menu));
            await nav.locator('[aria-current="location"]').filter({hasText:"Course 5"}).waitFor();
        }
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack, errors.slice(0,3),batches.slice(-2), writes.length,
            (await page.locator("dialog[open]").first().innerText({timeout:120}).catch(()=>"")).slice(-420));
        process.exitCode=1;
    } finally {await browser.close();}
})();
