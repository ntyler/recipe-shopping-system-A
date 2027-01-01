// Exercise real touch release clicks, scrolling and long-press context menus in Chrome.
const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const base = process.argv[2];
const cookie = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844}, hasTouch:true, isMobile:true, reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(8000);
    page.on("pageerror", error => errors.push(error.stack));
    page.on("console", message => {
        if (["warning","error"].includes(message.type())) errors.push(message.text());
    });
    await page.context().addCookies([{...cookie,url:base}]);
    const covers = JSON.parse(process.env.RECIPE_TEST_COVERS || "[]");
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname.startsWith("/fixture-cover/"))
            return route.fulfill({path:covers[Number(pathname.split("/").at(-1))] || "PushShoppingList/static/images/ai-pantry-home-hero.png"});
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const cards = root.locator(".rl-grid .rl-card");
    const first = cards.first(), second = cards.nth(1);
    const photo = first.locator(".rl-photo");
    const bar = root.locator(".rl-bulk");
    const checked = root.locator("[data-recipe-batch-select]:checked");
    const select = root.locator(".rl-toolbar [data-action=select]");
    const region = page.locator("[data-app-content]");
    const review = root.locator(".rl-review");
    const client = await page.context().newCDPSession(page);
    const touch = (type, ...touchPoints) => client.send("Input.dispatchTouchEvent",{type,touchPoints});
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/selection-" + name + ".png",animations:"disabled"
        });
    };
    const center = async locator => {
        const box = await locator.boundingBox();
        return {x:Math.floor(box.x+box.width/2), y:Math.floor(box.y+box.height/2),id:1};
    };
    async function alignFirst() {
        await region.evaluate(el => {
            const target = el.querySelector(".rl-grid");
            const toolbar = el.querySelector(".rl-bulk");
            const gap = 50 + (innerWidth >= 1100 ? toolbar.offsetHeight : 0);
            el.scrollBy({top:target.getBoundingClientRect().top-el.getBoundingClientRect().top-gap,behavior:"instant"});
        });
        await page.waitForTimeout(120);
    }
    async function hold(locator) {
        const point = await center(locator);
        assert.ok(await locator.evaluate((el, p) => el.contains(document.elementFromPoint(p.x,p.y)), point));
        await touch("touchStart",point);
        await page.waitForTimeout(590);
        await touch("touchEnd");
        await page.waitForTimeout(90);
    }
    try {
        await page.goto(base+"/recipes#recipesPage");
        await first.waitFor();
        assert.equal(new URL(page.url()).pathname, "/recipes");
        assert.match(await page.title(),/Recipes/);
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await page.waitForFunction(()=>document.querySelectorAll(".rl-grid .rl-card").length === 27);
        await alignFirst();
        await shot("before");
        // Scrolling and a second finger cancel pending presses.
        const p = await center(photo);
        await touch("touchStart",p);
        await touch("touchMove",{...p,y:p.y-60});
        await page.waitForTimeout(580);
        await touch("touchEnd");
        assert.ok(await bar.isHidden());
        await alignFirst();
        await touch("touchStart",p);
        await touch("touchStart",p,{...p,id:2,x:p.x+90});
        await page.waitForTimeout(580);
        await touch("touchCancel");
        assert.ok(await bar.isHidden());
        await alignFirst();
        await touch("touchStart",p);
        await touch("touchCancel");
        await page.waitForTimeout(550);
        assert.ok(await bar.isHidden());
        await hold(first.locator("[data-recipe-favorite]"));
        assert.ok(await bar.isHidden());
        const before = await photo.boundingBox();
        await hold(photo);
        assert.ok(await bar.isVisible(), "Long press should enter selection mode");
        assert.equal(await checked.count(),1);
        assert.ok(await first.locator("[data-recipe-batch-select]").isChecked());
        assert.equal(new URL(page.url()).pathname,"/recipes");
        assert.ok(Math.abs((await photo.boundingBox()).y-before.y)<=2,"Card moved on hold");
        assert.equal((await photo.boundingBox()).height,before.height);
        await second.locator("h3 a").tap();
        assert.equal(await checked.count(),2);
        await second.locator(".rl-photo").tap();
        assert.equal(await checked.count(),1);
        await second.locator("[data-time]").tap();
        assert.equal(await checked.count(),2);
        await first.locator("[data-menu=actions]").tap();
        await first.locator("[data-popup=actions]").waitFor();
        await page.keyboard.press("Escape");
        assert.equal(await checked.count(),2);
        await alignFirst();
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-action=clear-selection]").waitFor();
        await shot("more");
        assert.ok(await bar.locator("[data-cart=remove]").isDisabled());
        await bar.locator("[popovertarget=rl-tools]").tap();
        const tools = root.locator("#rl-tools");
        await tools.waitFor();
        const toolsBox = await tools.boundingBox();
        assert.ok(toolsBox.y > 0 && toolsBox.y + toolsBox.height <= (await bar.locator(".rl-more").boundingBox()).y);
        await page.keyboard.press("Escape");
        assert.equal(await checked.count(),2);
        await bar.locator("[data-cart=add]").tap();
        await review.locator("[data-apply]:enabled").waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),2);
        await review.getByText("Cancel").tap();
        assert.equal(await checked.count(),2);
        await region.evaluate(el=>el.scrollTop=el.scrollHeight);
        await page.waitForTimeout(180);
        const last = await cards.last().boundingBox();
        assert.ok(last.y + last.height <= (await bar.boundingBox()).y,"Last card covered by the selection bar");

        for (const [width,height] of [[320,700],[390,844],[430,932],[768,1024],[1366,860],[1920,1080]]) {
            await page.setViewportSize({width,height});
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),[320,768,1366].includes(width)?"light":"dark");
            await alignFirst();
            const bounds = await bar.boundingBox();
            const header = await page.locator(".app-topbar").boundingBox();
            const nav = await page.locator(".app-mobile-bottom-nav").boundingBox();
            assert.ok(bounds.x>=0 && bounds.x+ bounds.width <=width && bounds.y>=header.y+header.height-1,JSON.stringify({bounds,header,width}));
            assert.ok(bounds.y+bounds.height<=(nav?.y || height),JSON.stringify({width,bounds,nav}));
            if (nav) assert.ok(nav.y-bounds.y-bounds.height<=12,JSON.stringify({width,bounds,nav}));
            assert.equal(await region.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true,"Overflow at "+width);
            assert.equal(await checked.count(),2);
            const check = await first.locator(".rl-select").boundingBox();
            const heart = await first.locator("[data-recipe-favorite]").boundingBox();
            assert.ok(check.x+check.width<=heart.x || check.y>=heart.y+heart.height,"Checkbox overlaps favorite");
            await shot(width);
            await region.evaluate(el=>el.scrollBy({top:450,behavior:"instant"}));
            await page.waitForTimeout(100);
            assert.ok(Math.abs((await bar.boundingBox()).y-bounds.y)<2,"Toolbar moved on scroll at "+width);
        }
        await root.locator("[data-view=list]").click();
        await alignFirst();
        await shot("list");
        const box = first.locator("[data-recipe-batch-select]");
        await box.uncheck();
        assert.equal(await photo.getAttribute("aria-pressed"),"false");
        await box.check();
        assert.equal(await photo.getAttribute("aria-pressed"),"true");
        await photo.focus();
        await page.keyboard.press("Space");
        assert.equal(await checked.count(),1);
        await page.keyboard.press("Enter");
        assert.equal(await checked.count(),2);
        await page.keyboard.press("Escape");
        assert.ok(await bar.isHidden());
        assert.equal(await checked.count(),0);
        await page.setViewportSize({width:390,height:844});
        await alignFirst();
        await hold(first.locator("h3 a"));
        assert.equal(await checked.count(),1);
        await page.waitForTimeout(220);
        await shot("list-mobile");
        await first.locator("[data-action=details]").tap();
        assert.equal(await checked.count(),1);
        assert.equal(await first.locator("[data-action=details]").getAttribute("aria-expanded"),"true");
        await first.locator(".rl-cart").tap();
        await review.locator("[data-apply]:enabled").waitFor();
        assert.equal(await review.locator(".rl-review-recipes section").count(),1);
        await page.keyboard.press("Escape");
        assert.equal(await checked.count(),1);
        await alignFirst();
        const beforeCancel = (await first.boundingBox()).y;
        await bar.locator("[data-action=cancel]").tap();
        assert.ok(await bar.isHidden());
        assert.ok(Math.abs((await first.boundingBox()).y-beforeCancel)<=2, "Cancel moved the long-pressed recipe");
        await hold(first.locator("h3 a"));
        assert.equal(await checked.count(),1);
        await bar.locator("[data-action=cancel]").tap();
        assert.ok(Math.abs((await first.boundingBox()).y-beforeCancel)<=2, "Repeated long press and Cancel moved the recipe");
        await select.tap();
        assert.ok(await bar.locator("[data-cart=add]").isDisabled());
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-action=matches]").tap();
        assert.equal(await checked.count(),27);
        await bar.locator(".rl-more").tap();
        await bar.locator("[data-action=clear-selection]").tap();
        assert.equal(await checked.count(),0);
        assert.ok(await bar.isVisible());
        await bar.locator("[data-action=cancel]").tap();
        await photo.tap();
        await page.waitForURL("**/recipe/edit?**");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        console.error(errors,error.stack);
        process.exitCode=1;
    } finally { await browser.close(); }
})();

