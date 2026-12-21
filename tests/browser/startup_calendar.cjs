const {chromium} = require(process.argv[1]);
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
        assert.ok(await page.locator("#mealPlannerRecipe option").count() >= 14);
        assert.equal(await page.locator("#mealPlannerPage").getAttribute("data-meal-week"), "2026-07-06");
        assert.deepEqual(documents, ["/"]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
