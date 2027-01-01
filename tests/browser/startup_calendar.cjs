const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({
            viewport: {width: 393, height: 852}, isMobile: true, hasTouch: true,
            timezoneId: "America/Los_Angeles", colorScheme: "dark",
        });
        const errors = [], documents = [], requests = [];
        page.setDefaultTimeout(10000);
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => {
            if (["warning", "error"].includes(msg.type())) errors.push(msg.text());
        });
        await page.context().addCookies([
            {...cookie, url: base},
            {name: "ai_pantry_local_date", value: "2026-07-07", url: base},
        ]);
        await page.route("**/*", route => {
            const req = route.request();
            const url = new URL(req.url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            if (req.isNavigationRequest()) documents.push(url.pathname);
            requests.push(url.pathname);
            return route.continue();
        });
        // Local 11:59 pm is already tomorrow in UTC.
        await page.clock.setFixedTime(new Date("2026-07-09T06:59:00Z"));
        await page.goto(base);
        await page.locator('[data-home-section="meals"][data-calendar-date="2026-07-08"]').waitFor();
        assert.equal(requests.filter(path => path === "/api/meal-plan/workspace").length, 1);
        assert.ok(!requests.includes("/static/js/rules-editor.js"));
        assert.ok(!requests.includes("/api/planning/week"));
        await page.clock.setFixedTime(new Date("2026-07-09T07:01:00Z"));
        await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
        await page.locator('[data-home-section="meals"][data-calendar-date="2026-07-09"]').waitFor();
        assert.equal(requests.filter(path => path === "/api/meal-plan/workspace").length, 2);
        await page.locator(".home-plan-action button").tap();
        await page.locator("#mealPlannerDialog[open]").waitFor();
        await page.waitForFunction(() => document.querySelector("#mealPlannerRecipe")?.options.length >= 14);
        assert.equal(requests.filter(path => path === "/api/meal-plan/recipes").length, 1);
        assert.equal(await page.locator("#mealPlannerPage").getAttribute("data-meal-week"), "2026-07-06");
        const planner = page.locator("#mealPlannerPage");
        const search = planner.locator("[data-planner-search]").first();
        await search.fill("Recipe 12");
        await page.waitForFunction(() => document.querySelector("#mealPlannerRecipe").options.length === 2);
        await search.fill("");
        await page.waitForFunction(() => document.querySelector("#mealPlannerRecipe").options.length >= 14);
        await page.keyboard.press("Escape");
        const display = planner.locator("[data-planner-display]");
        assert.match(await planner.locator(".app-meal-planner-toolbar strong").innerText(), /2026/);
        assert.equal(await display.inputValue(), "weekly");
        await display.selectOption("continuous");
        await planner.locator('[data-start="2026-07-13"]').waitFor();
        assert.equal(await planner.locator("[data-planner-panel=meals] .planner-week-block").count(), 2);
        const next = planner.locator('[aria-label="Next week"]');
        await next.tap();
        await page.waitForFunction(() => document.querySelector("#mealPlannerPage").dataset.mealWeek === "2026-07-13");
        await page.goBack();
        await page.waitForFunction(() => document.querySelector("#mealPlannerPage").dataset.mealWeek === "2026-07-06");
        for (const view of ["prep", "shopping", "meals"]) {
            await planner.locator('[data-planner-view="' + view + '"]').tap();
            await planner.locator('[data-planner-panel="' + view + '"] [data-start="2026-07-06"]').waitFor();
        }
        assert.deepEqual(documents, ["/"]);
        await page.reload();
        await planner.locator('[data-start="2026-07-13"]').waitFor();
        assert.equal(await display.inputValue(), "continuous");
        assert.equal(await page.locator("#mealPlannerRecipe option").count(), 1);
        assert.equal(requests.filter(path => path === "/api/meal-plan/recipes").length, 1);
        await display.selectOption("weekly");
        await page.waitForFunction(() => document.querySelectorAll("#plannerMealsPanel .planner-week-block").length === 1);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
