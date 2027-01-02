const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const url = i => "https://example.com/dish" + i;
const endpoint = "/api/search/membership";
const all = base + "/search?viewer_user_id=user-a&q=supper";
const filtered = all + "&type=recipes";

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context = await browser.newContext({viewport:{width:1366,height:920},hasTouch:true,reducedMotion:"reduce"});
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [], batches = [], writes = [];
    page.on("pageerror", e => errors.push(e.stack));
    page.on("console", m => {if (["error","warning"].includes(m.type())) errors.push(m.text()+" "+m.location().url);});
    await context.addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    await context.route("**/*", route => {
        const request = route.request();
        const {origin,pathname} = new URL(request.url());
        if (origin!==base || pathname==="/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname===endpoint) batches.push(request.postDataJSON().urls);
        if (["/api/recipe-library/cart/apply","/api/meal-plan/batches/bulk"].includes(pathname))
            writes.push(request.postDataJSON());
        return route.continue();
    });
    const root = page.locator("#searchResultsPage");
    const dish = i => root.locator('[data-search-membership="'+url(i)+'"]');
    const cart = i => dish(i).locator(".rl-cart");
    const plan = i => dish(i).locator(".rl-scheduled");
    const review = page.locator("#searchCart dialog");
    const apply = review.locator("[data-apply]:visible:enabled");
    const dialog = page.locator("#libraryMealPlan");
    const submit = dialog.locator(".lp-apply:enabled");
    const notice = page.locator(".eh-notice");
    const input = page.locator("[data-app-global-search]");
    const dropdown = page.locator("[data-global-search-dropdown]");
    const suggestions = dropdown.locator("[data-global-search-result]");
    const icons = dropdown.locator(".app-search-status");
    const suggestion = i => dropdown.locator('[data-global-search-result][href*="dish'+i+'"]');
    const center = el => el.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
    const top = el => el.evaluate(node=>node.getBoundingClientRect().top);
    const event = name => page.evaluate(name=>window.dispatchEvent(new Event(name)),name);
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    async function returned(button,y) {
        assert.ok(await button.evaluate(el=>el===document.activeElement));
        assert.ok(Math.abs(await top(button)-y)<3,"Scroll position changed");
        assert.equal(page.url(),filtered);
        assert.equal(await root.locator("#globalSearchResultsQuery").inputValue(),"supper");
        assert.match(await root.locator('[aria-current="page"]').innerText(),/Recipes/i);
    }
    try {
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await page.goto(all);
        await cart(3).waitFor();
        assert.equal(page.url(),all);
        assert.match(await page.title(),/Search AI Pantry/);
        await root.getByRole("heading",{name:"Search results"}).waitFor();
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        assert.equal(await review.count(),1);
        assert.equal(await root.locator(".global-search-result-row button").count(),0);
        assert.equal(await root.locator(".global-search-recipe").count(),5); // Includes menu-only stub.
        assert.equal(await root.locator('[data-search-membership$="/stub"]:visible').count(),0);
        assert.ok(await root.locator(".global-search-result-group").count()>=2);
        assert.equal(await root.locator(".global-search-result-group").last().locator(".recipe-membership").count(),0);
        assert.equal(batches.length,1);
        assert.match(await plan(0).innerText(),/Today · Breakfast \+1\smore/);
        for (const i of [0,1,2,3]) {
            assert.equal((await plan(i).getAttribute("aria-label")).startsWith("In meal plan"),i<2);
            assert.equal(await cart(i).innerText(),[1,2].includes(i)?"In cart":"Add to cart");
        }
        assert.equal(await dish(1).getAttribute("data-recipe-name"),await dish(2).getAttribute("data-recipe-name"));
        await page.keyboard.press("Control+k");
        assert.ok(await input.evaluate(el=>el===document.activeElement));
        await suggestion(1).locator(".app-search-status").waitFor();
        // The unfiltered list has a four-recipe cap including the menu-only stub.
        assert.equal(await icons.count(),2);
        await dropdown.locator("[data-global-search-favorites]").click();
        await suggestion(2).locator(".app-search-status").waitFor();
        assert.equal(await icons.count(),3);
        for (const [i,n] of [1,2,1,0].entries()) {
            assert.equal(await suggestion(i).locator(".app-search-status svg").count(),n);
            assert.equal(await suggestion(i).locator("button,a,[tabindex]").count(),0);
        }
        assert.match(await suggestion(0).getAttribute("aria-description"),/In meal plan · Today · Breakfast \+1\smore/);
        assert.match(await suggestion(1).locator(".app-search-status").getAttribute("title"),/In cart/);
        // Wrap to the last option, then scroll back up past the Favorites toolbar.
        await page.setViewportSize({width:568,height:320});
        const count = await suggestions.count();
        for (let i=count-1; i>=0; i--) {
            await input.press("ArrowUp");
            assert.ok(await suggestions.nth(i).evaluate(row=>{
                const menu=row.closest("[data-global-search-dropdown]");
                const toolbar=menu.querySelector(".app-global-search-scope-toolbar");
                const box=row.getBoundingClientRect();
                return row.getAttribute("aria-selected")==="true" &&
                    box.top>=toolbar.getBoundingClientRect().bottom-1 &&
                    box.bottom<=menu.getBoundingClientRect().bottom+1;
            }), "Selected option stays fully visible below Favorites");
        }
        for (const width of [1366,1920,768,320,375,430,390]) {
            await page.setViewportSize({width,height:width>1099?920:844});
            for (const theme of ["light","dark"]) {
                await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                await page.locator("#appContent").evaluate(el=>el.scrollTop=0);
                await input.focus();
                await suggestion(1).locator(".app-search-status").waitFor();
                if (width<768) {
                    const box = await dropdown.boundingBox();
                    assert.ok(box.width>=width-40 && box.x+box.width<=width,"Narrow search at "+width);
                }
                assert.ok(await icons.evaluateAll(list=>list.every(el=>{
                    const r=el.getBoundingClientRect();
                    return r.left>0 && r.right<=innerWidth && r.height>=16 && el.closest("a").scrollWidth<=el.closest("a").clientWidth;
                })), "Quick search overflow at "+width);
                await shot("quick-"+theme+"-"+width);
                await page.keyboard.press("Escape");
                await dropdown.waitFor({state:"hidden"});
                await input.blur();
                await shot("search-"+theme+"-"+width);
                assert.ok(await root.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"Results overflow at "+width);
                const controls = root.locator(".global-search-results-query-row :is(input,button), .global-search-results-favorites, .global-search-result-filters a, .search-select");
                assert.ok(await controls.evaluateAll(list=>list.every(el=>{
                    const rect = el.getBoundingClientRect();
                    return rect.width>=44 && rect.height>=44 && rect.left>=0 && rect.right<=innerWidth+1;
                })), "Search controls clipped or too small at "+width+" in "+theme);
                for (const i of [0,1,2,3]) {
                    await center(dish(i));
                    assert.ok(await dish(i).evaluate(el=>{
                        const p=el.querySelector(".rl-scheduled"), c=el.querySelector(".rl-cart");
                        const stacked=c.getBoundingClientRect().top>=p.getBoundingClientRect().bottom;
                        if (stacked!==(c.parentElement.clientWidth<292)) return false;
                        return [p,c].every(b=>{
                            const r=b.getBoundingClientRect();
                            return r.width>=44 && r.height>=44 && r.left>=-1 && r.right<=innerWidth+1 &&
                                b.scrollWidth<=b.clientWidth+1 && b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                        });
                    }),"Clipped or hidden at "+width+" on recipe "+i);
                }
            }
        }
        await root.locator('.global-search-result-filters a[href$="type=recipes"]').tap();
        await cart(3).waitFor();
        await center(cart(3));
        const y = await top(cart(3));
        await cart(3).tap();
        await apply.waitFor();
        assert.equal(await review.locator("input").inputValue(),"6");
        await shot("cart");
        await page.keyboard.press("Escape");
        await review.waitFor({state:"hidden"});
        await returned(cart(3),y);
        assert.deepEqual(writes,[]);
        await cart(3).evaluate(el=>{el.click();el.click();});
        await apply.evaluate(el=>{el.click();el.click();});
        await cart(3).getByText("In cart").waitFor();
        assert.equal(writes.length,1);
        assert.deepEqual(writes[0].recipes,[{url:url(3),quantity:1.5,action:"add"}]);
        await returned(cart(3),y);
        await notice.getByText("Undo").click();
        await cart(3).getByText("Add to cart").waitFor();
        await notice.getByText("Redo").click();
        await cart(3).getByText("In cart").waitFor();
        await cart(3).tap();
        await review.locator("select").selectOption("adjust");
        await review.locator("input").fill("4");
        await apply.click();
        await review.waitFor({state:"hidden"});
        await cart(3).tap();
        await review.getByText(/Direct · 1× · 4 servings/).waitFor();
        await review.locator("select").selectOption("another");
        await apply.click();
        await review.waitFor({state:"hidden"});
        await cart(3).tap();
        await review.getByText(/Direct · 2× · 8 servings/).waitFor();
        await review.locator("select").selectOption("remove");
        await apply.click();
        await cart(3).getByText("Add to cart").waitFor();
        await cart(1).tap();
        await review.getByText(/Meal plan quantities are protected/).waitFor();
        assert.equal(await review.locator('option[value="remove"]').count(),0);
        await page.keyboard.press("Escape");
        await center(plan(3));
        const pos = await top(plan(3));
        await plan(3).tap();
        await submit.waitFor();
        assert.match(await dialog.locator(".lp-items").innerText(),/Garden salad/);
        assert.ok(!await dialog.locator("[data-shop]").isChecked());
        await shot("planner");
        await submit.click();
        await dialog.locator(".lp-review").getByText("Meal plan only").waitFor();
        await submit.evaluate(el=>{el.click();el.click();});
        await plan(3).getByText("In meal plan").waitFor();
        await returned(plan(3),pos);
        assert.equal(writes.at(-1).batches[0].recipe_url,url(3));
        assert.equal(await cart(3).innerText(),"Add to cart");
        assert.equal(writes.filter(w=>w.library_action==="save").length,1);
        await plan(3).tap();
        await dialog.locator("article").first().getByText("Edit",{exact:true}).click();
        await dialog.locator(".lp-items [data-schedule-field=single-meal]").selectOption("snack");
        await submit.click();
        await dialog.locator(".lp-review").getByText(/Snack/).waitFor();
        await submit.click();
        await plan(3).getByText(/Snack/).waitFor();
        await plan(3).tap();
        assert.equal(await dialog.getByText("View in Meal Planner").first().getAttribute("target"),"_blank");
        await dialog.getByText("Schedule again").click();
        await dialog.locator(".lp-items").waitFor();
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        await plan(3).tap();
        await dialog.locator("article .lp-delete").first().click();
        await dialog.getByText("Remove this meal").click();
        await plan(3).getByText("Add to meal plan").waitFor();
        await center(dish(2));
        await page.route("**"+endpoint+"?*",r=>r.fulfill({json:{recipes:{}}}),{times:1});
        await event("recipe-cart-changed");
        await dish(2).getByText("Retry").waitFor();
        assert.equal(await cart(2).innerText(),"In cart");
        assert.ok(await cart(2).isDisabled());
        await dish(2).getByText("Retry").click();
        await dish(2).getByText("Retry").waitFor({state:"hidden"});
        assert.ok(await cart(2).isEnabled());
        await shot("filtered");

        // Live membership on Favorites and the suggestion list, including a write in another tab.
        await page.goto(base+"/search?viewer_user_id=user-a&favorites=1");
        await root.getByRole("heading",{name:"Favorite recipes"}).waitFor();
        await plan(3).waitFor();
        await center(plan(3));
        await plan(3).focus();
        await page.keyboard.press("Enter");
        await submit.waitFor();
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        assert.ok(await page.locator("#globalSearchResultsFavorites").isChecked());
        await root.locator(".global-search-result-group").evaluate(el=>el.scrollIntoView({block:"start"}));
        await shot("favorites-mobile");
        await input.focus();
        await suggestion(2).locator(".app-search-status").waitFor();
        const other = await context.newPage();
        other.setDefaultTimeout(10000);
        await other.goto(base+"/recipes#recipesPage",{waitUntil:"domcontentloaded"});
        await other.locator('#currentRecipeUrlLogCard .rl-card[data-recipe-url="'+url(2)+'"] .rl-cart').click();
        const otherDialog = other.locator("#currentRecipeUrlLogCard .rl-review");
        await otherDialog.locator("select").selectOption("remove");
        await otherDialog.locator("[data-apply]:enabled").click();
        await otherDialog.waitFor({state:"hidden"});
        await other.close();
        await page.bringToFront();
        await cart(2).getByText("Add to cart").waitFor();
        assert.equal(await cart(1).innerText(),"In cart");
        await input.focus();
        await suggestion(1).locator(".app-search-status").waitFor();
        await suggestion(2).locator(".app-search-status").waitFor({state:"hidden"});
        await input.press("Escape");
        await page.clock.setFixedTime(new Date("2035-01-04T11:00:00"));
        await event("app-calendar-changed");
        await plan(0).getByText("Add to meal plan").waitFor();
        await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
        await event("app-calendar-changed");
        await plan(0).getByText("In meal plan").waitFor();

        // Quick search works even without the full card scripts and dialogs.
        const noCards = all+"&type=cookbooks";
        await page.goto(noCards);
        assert.equal(await page.evaluate(()=>typeof window.RecipeMembership),"undefined");
        assert.equal(await review.count(),0);
        let release, started;
        const waiting = new Promise(resolve=>{started=resolve;});
        const held = new Promise(resolve=>{release=resolve;});
        await page.route("**"+endpoint+"?*",async route=>{
            started();
            const data = await route.fetch();
            await held;
            await route.fulfill({response:data}).catch(()=>{});
        },{times:1});
        await input.focus();
        await suggestion(0).waitFor();
        await waiting;
        assert.equal(await icons.count(),0);
        await input.fill("salad");
        await suggestion(1).locator(".app-search-status").waitFor();
        release();
        await input.press("ArrowDown");
        const active = await input.getAttribute("aria-activedescendant");
        assert.equal(active,await suggestions.first().getAttribute("id"));
        await input.press("ArrowUp");
        assert.match(await dropdown.locator('[aria-selected=true]').innerText(),/View all/);
        assert.equal(await suggestion(0).count(),0);
        assert.equal(await icons.count(),1);
        await page.route("**"+endpoint+"?*",r=>r.fulfill({json:{recipes:{}}}),{times:1});
        await event("pantry-updated");
        await icons.waitFor({state:"hidden"});
        assert.equal(await dropdown.locator('[aria-selected=true]').count(),1);
        await event("recipe-cart-changed");
        await suggestion(1).locator(".app-search-status").waitFor();
        await input.press("Enter");
        await page.waitForURL(base+"/search?viewer_user_id=user-a&q=salad");
        await cart(1).waitFor();
        await input.focus();
        await input.fill("papas");
        await suggestion(0).locator(".app-search-status").waitFor();
        await input.press("ArrowDown");
        const recorded = page.waitForResponse(r=>r.url().includes("/api/global-search/recent"));
        await input.press("Enter");
        await page.waitForURL(u=>u.hash==="#recipe-preview" && u.searchParams.get("url")===url(0));
        assert.ok((await recorded).ok());
        await page.goto(noCards);
        await input.focus();
        await input.fill("");
        await dropdown.getByText("RECENT",{exact:true}).waitFor();
        await suggestion(0).locator(".app-search-status").waitFor();
        await input.press("Escape");
        assert.ok(!await dropdown.isVisible());
        await input.blur();
        await input.tap();
        await suggestion(0).locator(".app-search-status").tap();
        await page.waitForURL(u=>u.hash==="#recipe-preview" && u.searchParams.get("url")===url(0));
        await page.goto(all);
        await cart(1).waitFor();
        await plan(1).click();
        await dialog.locator("article").first().waitFor();
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await dialog.waitFor({state:"detached"});
        await page.reload();
        await cart(1).waitFor();
        await input.focus();
        await suggestion(1).locator(".app-search-status").waitFor();
        await page.evaluate(()=>document.body.dataset.viewerUserId="user-b");
        await root.getByText("Account changed. Reload Search.").first().waitFor();
        assert.equal(await root.locator(".rl-cart:visible,.rl-scheduled:visible").count(),0);
        assert.equal(await icons.count(),0);

        // Stress viewport loading and duplicate appearances without creating hundreds of recipe files.
        await page.goto(filtered);
        await cart(3).waitFor();
        const start = batches.length;
        await page.route("**"+endpoint+"?*",route=>{
            const links = route.request().postDataJSON().urls;
            batches.push(links);
            return route.fulfill({json:{recipes:Object.fromEntries(links.map(url=>[url,{
                url,cart:{direct:false,planned:true,quantity:1},meal_plan:null,has_ingredients:true
            }]))}});
        });
        await root.locator(".global-search-result-list").evaluate(list=>{
            const source = list.firstElementChild;
            const entries = Array.from({length:550},(_,i)=>{
                const el=source.cloneNode(true), slot=el.querySelector("[data-search-membership]");
                slot.replaceChildren();
                slot.dataset.searchMembership="https://example.com/dish"+(i===1?100:100+i);
                return el;
            });
            list.replaceChildren(...entries);
        });
        await cart(100).last().waitFor();
        assert.deepEqual(await cart(100).allInnerTexts(),["In cart","In cart"]);
        assert.ok(await root.locator(".recipe-membership").count()<50);
        await center(dish(649));
        await plan(649).waitFor();
        assert.ok(batches.slice(start).flat().length<60);
        assert.ok(batches.every(b=>b.length<=24 && new Set(b).size===b.length));
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await shot("failure");
        console.error(e.stack,errors.slice(0,3),page.url(),batches.slice(-1),writes.length,
            (await page.locator("body").innerText({timeout:200}).catch(()=>"")).slice(-480));
        process.exitCode=1;
    } finally {await browser.close();}
})();
