const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1680,height:1000},hasTouch:true,reducedMotion:"reduce"});
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(30000);
    await page.context().addCookies([{...cookie,url:base},{name:"ai_pantry_local_date",value:"2035-01-02",url:base}]);
    await page.clock.setFixedTime(new Date("2035-01-02T12:00:00"));
    await page.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin!==base || pathname==="/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const planner = page.locator("#mealPlannerPage");
    const card = planner.getByRole("button",{name:"Create Meal Plan",exact:true});
    const dialog = planner.locator("#mealPlannerDialog");
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS)
            await page.screenshot({path:process.env.RECIPE_SCREENSHOTS+"/planner-create-"+name+".png"});
    };
    const checkEditor = async date => {
        await dialog.waitFor();
        assert.equal(await dialog.locator("#mealPlannerDialogTitle").innerText(),"Add Meals");
        assert.deepEqual(await dialog.evaluate(el => el.mealPlanScheduleState.panel.draft.selectedDates),[date]);
        assert.equal(await dialog.locator("[data-meal-editor]").count(),1);
        await dialog.getByRole("button",{name:"Close meal planning dialog"}).click();
        await dialog.waitFor({state:"hidden"});
    };
    try {
        await page.goto(base+"/meal-planner?meal_week=2035-01-01",{waitUntil:"domcontentloaded"});
        await card.waitFor();
        await page.evaluate(async () => {
            window.aiPantryTheme.setPreference("dark");
            await document.fonts.ready;
            await Promise.allSettled(document.getAnimations().filter(a=>a instanceof CSSTransition).map(a=>a.finished));
        });
        await shot("desktop");
        await card.click();
        await checkEditor("2035-01-02");
        await planner.locator("[data-planner-select]").click();
        await card.waitFor({state:"hidden"});
        await planner.locator("[data-planner-select]").click();
        await planner.getByRole("link",{name:"Next week"}).click();
        await planner.locator('#plannerMealsPanel [data-start="2035-01-08"]').waitFor();
        await page.setViewportSize({width:390,height:844});
        await card.evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        assert.ok(await planner.evaluate(el => el.scrollWidth<=el.clientWidth+1));
        await shot("mobile");
        await card.tap();
        await checkEditor("2035-01-08");
        await planner.locator("#plannerPrepTab").click();
        await card.waitFor({state:"hidden"});
        await planner.locator("#plannerShoppingTab").click();
        assert.equal(await card.count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error);process.exitCode=1;});
