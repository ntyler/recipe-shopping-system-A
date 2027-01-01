// Canceling selection and deleting recipes should keep the reader's place.
const {chromium, webkit} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const base = process.argv[2];
const cookie = JSON.parse(fs.readFileSync(0, "utf8"));
const channel = process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome";

(async () => {
    const browser = channel === "webkit" ? await webkit.launch() : await chromium.launch({channel});
    const page = await browser.newPage({viewport:{width:390,height:844},hasTouch:true,isMobile:true});
    const errors = [];
    page.setDefaultTimeout(10000);
    page.on("pageerror", e => errors.push(e.stack));
    page.on("console", m => { if (["warning","error"].includes(m.type())) errors.push(m.text()); });
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname.startsWith("/fixture-cover/"))
            return route.fulfill({path:"PushShoppingList/static/images/ai-pantry-home-hero.png"});
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const cards = root.locator(".rl-grid .rl-card");
    const bar = root.locator(".rl-bulk");
    const select = root.locator(".rl-toolbar [data-action=select]");
    const scroller = page.locator("[data-app-content]");
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/" + channel + "-" + name + ".png",animations:"disabled"
        });
    };
    const ready = n => page.waitForFunction(n => document.querySelectorAll(".rl-grid .rl-card").length === n,n);
    // Let content-visibility measure cards near a distant scroll destination.
    async function align(card) {
        await card.evaluate(async el => {
            const region = el.closest("[data-app-content]");
            for (let i=0; i<6; i++) {
                region.scrollBy({top:el.getBoundingClientRect().top - region.getBoundingClientRect().top - 145,behavior:"instant"});
                await new Promise(requestAnimationFrame);
            }
        });
    }
    async function deleteHere(index, total, capture, {fromEditor=false} = {}) {
        // A slot still occupies its grid position while distant cards load on editor return.
        const card = root.locator(`.rl-grid > .rl-card:nth-child(${index+1})`);
        const deleted = await card.getAttribute("data-recipe-url");
        const next = await root.locator(`.rl-grid > .rl-card:nth-child(${index+2})`).getAttribute("data-recipe-url");
        const url = page.url();
        const position = () => card.evaluate(el => {
            const region = el.closest("[data-app-content]");
            return {top:el.getBoundingClientRect().top,scroll:region.scrollTop,max:region.scrollHeight-region.clientHeight};
        });
        const before = await position();
        assert.ok(before.scroll > 400);
        await shot(capture + "-before");
        await card.locator("[data-menu=actions]").click();
        if (fromEditor) {
            await card.locator("[data-popup=actions] [data-edit]").click();
            await page.locator(".recipe-edit-header-menu-btn").click();
        }
        page.once("dialog", dialog => dialog.accept());
        const removed = page.waitForResponse(r => r.url().endsWith("/purge_recipe"));
        if (fromEditor) await page.locator(".recipe-edit-header-image-menu .delete").click();
        else await card.locator("form[data-removal=purge] button").click();
        assert.ok((await removed).ok());
        if (fromEditor) await page.waitForURL(url, {waitUntil:"load"});
        await root.locator(".rl-count").filter({hasText:String(total)}).waitFor({state:"attached"});
        await page.waitForFunction(() => !document.querySelector(".rl-slot"));
        await page.evaluate(async () => {
            for (let i=0; i<6; i++) await new Promise(requestAnimationFrame);
        });
        assert.equal(page.url(),url);
        assert.equal(await card.getAttribute("data-recipe-url"),next);
        assert.equal(await page.evaluate(url=>window.recipeLibrary.batch().includes(url),deleted),false);
        const after = await position();
        assert.ok(Math.abs(after.top-before.top)<=2 || (after.top>before.top && Math.abs(after.scroll-after.max)<=1),
            JSON.stringify({before,after}));
        await shot(capture + "-after");
    }
    async function exit(card, method, {capture, atBottom=false} = {}) {
        if (capture) await shot(capture + "-selected");
        const state = () => root.evaluate(el => ({
            order:[...el.querySelectorAll(".rl-grid .rl-card")].map(c=>c.dataset.recipeUrl),
            controls:[...el.querySelectorAll("[name=query],.rl-toolbar select,#recipeBrowseFilters select,[data-display],[data-collection]")]
                .map(input=>input.value),
            page:el.querySelector(".rl-pagination span").textContent,
            view:el.querySelector("[data-view][aria-pressed=true]").dataset.view,
            expanded:[...el.querySelectorAll(".rl-card.expanded")].map(c=>c.dataset.recipeUrl)
        }));
        const before = await state();
        const start = await card.evaluate(el => {
            const region = el.closest("[data-app-content]");
            const measure = () => [el.getBoundingClientRect().top,region.scrollTop,region.scrollHeight-region.clientHeight];
            window.positions = [measure()];
            window.recordPosition = () => {
                window.positions.push(measure());
                window.frame = requestAnimationFrame(window.recordPosition);
            };
            window.frame = requestAnimationFrame(window.recordPosition);
            return window.positions[0];
        });
        if (method === "escape") await page.keyboard.press("Escape");
        else if (method === "select") await select.tap();
        else if (page.viewportSize().width >= 1100) await bar.locator("[data-action=cancel]").click();
        else await bar.locator("[data-action=cancel]").tap();
        await bar.waitFor({state:"hidden"});
        const positions = await page.evaluate(async () => {
            for (let i=0; i<8; i++) await new Promise(requestAnimationFrame);
            cancelAnimationFrame(window.frame);
            return window.positions;
        });
        if (capture) await shot(capture + "-canceled");
        for (const [y,scroll,max] of positions) {
            // Removing the bottom toolbar may shorten the scroll range.
            const clamp = atBottom && Math.abs(scroll-max)<=1 ? Math.max(0,start[1]-max) : 0;
            assert.ok(Math.abs(y-start[0]) <= 2+clamp,
                JSON.stringify({width:page.viewportSize().width,method,start,y,scroll,max}));
        }
        assert.deepEqual(await state(),before);
        assert.equal(await root.locator("[data-recipe-batch-select]:checked").count(),0);
        assert.equal(await root.locator(".rl-select:visible").count(),0);
        assert.equal(await bar.locator("strong").textContent(),"0 selected");
        assert.equal(await select.getAttribute("aria-pressed"),"false");
        assert.equal(new URL(page.url()).pathname,"/recipes");
    }
    try {
        await page.goto(base + "/recipes#recipesPage");
        await ready(88);
        assert.match(await page.title(),/Recipes/);
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay,nextjs-portal").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        const middle = cards.nth(44);
        for (const width of [390,320,375,430,768,1366]) {
            await page.setViewportSize({width,height:width>=1100?930:844});
            await select.tap();
            await align(middle);
            await middle.locator("h3 a").tap();
            assert.equal(await root.locator("[data-recipe-batch-select]:checked").count(),1);
            await exit(middle, "cancel", {capture:[390,1366].includes(width) ? "grid-"+width : ""});
        }
        await select.click();
        await align(middle);
        await middle.locator("[data-recipe-batch-select]").check();
        await exit(middle,"escape");
        await page.setViewportSize({width:390,height:844});
        await select.tap();
        await align(select);
        await cards.first().locator(".rl-photo").tap();
        await exit(cards.first(),"select");
        await select.tap();
        await middle.locator("[data-recipe-batch-select]").check();
        await scroller.evaluate(el=>el.scrollTo({top:el.scrollHeight,behavior:"instant"}));
        await page.waitForFunction(()=>{
            const el = document.querySelector("[data-app-content]");
            return Math.abs(el.scrollTop + el.clientHeight - el.scrollHeight) <= 1;
        });
        await exit(cards.last(),"cancel",{atBottom:true});

        await page.setViewportSize({width:1600,height:960});
        await align(cards.nth(84));
        await deleteHere(84,87,"delete-grid");
        await page.setViewportSize({width:390,height:844});

        // Keep selection and expanded details independent of filters and paging.
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await root.locator("[data-view=list]").tap();
        await root.locator("[data-collection]").selectOption("unplanned");
        await root.locator("[name=query]").fill("Recipe");
        await root.locator("[data-remove=query]").waitFor();
        await root.locator("[data-order]").selectOption("rating");
        await root.locator("[data-action=filters]").tap();
        await root.locator("[name=category]").selectOption("Dinner");
        await root.locator("[data-display]").selectOption("24");
        await ready(24);
        await root.locator("[data-action=next]").tap();
        await ready(24);
        assert.match(await root.locator(".rl-pagination span").textContent(),/Page 2 of/);
        const row = cards.nth(12);
        await row.locator("[data-action=details]").tap();
        for (const method of ["cancel","escape"]) {
            await select.tap();
            await align(cards.nth(2));
            await cards.nth(2).locator("h3 a").tap();
            await align(row);
            await row.locator("h3 a").tap();
            assert.equal(await bar.locator("strong").innerText(),"2 selected");
            await exit(row,method);
            assert.equal(await row.locator("[data-action=details]").getAttribute("aria-expanded"),"true");
        }
        await align(row);
        await deleteHere(12,86,"delete-list");
        await deleteHere(12,85,"delete-editor",{fromEditor:true});
        assert.equal(await root.locator("[name=query]").inputValue(),"Recipe");
        assert.equal(await root.locator("[data-order]").inputValue(),"rating");
        assert.equal(await root.locator("[data-collection]").inputValue(),"unplanned");
        assert.match(await root.locator(".rl-pagination span").textContent(),/Page 2 of/);
        assert.ok(await root.evaluate(el=>el.classList.contains("rl-list")));
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("selection-error");
        console.error(errors,error.stack);
        process.exitCode=1;
    } finally { await browser.close(); }
})();
