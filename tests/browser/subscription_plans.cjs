const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const cookie = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];
const errors = [];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({
            viewport: {width: 1680, height: 1100}, colorScheme: "dark", reducedMotion: "reduce",
        });
        page.setDefaultTimeout(12000);
        page.setDefaultNavigationTimeout(30000);
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => {
            if (msg.type() === "error") errors.push(msg.text() + " " + msg.location().url);
        });
        await page.context().addCookies([{...cookie, url:base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        const plans = page.locator("#subscriptionPlans");
        const usage = page.locator("#settingsUsageBillingPanel");
        const settings = page.locator('[data-settings-section="plans"]');
        const capture = async name => {
            if (process.env.PLANS_QA) await page.screenshot({path:path.join(process.env.PLANS_QA, name + ".png")});
        };
        const expectPlans = async () => {
            await plans.waitFor();
            assert.equal(new URL(page.url()).hash, "#subscriptionPlans");
            assert.equal(await settings.getAttribute("aria-current"), "page");
            assert.equal(await usage.isVisible(), false);
            assert.equal(await plans.locator("[data-plan]").count(), 3);
            assert.equal(await plans.locator(".plan-frequency").count(), 0);
            assert.equal(await plans.locator("tbody").count(), 8);
            assert.equal(await plans.getByText("Pricing coming soon").count(), 2);
            assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(), 0);
        };
        await page.goto(base + "/#settingsUsageBillingPanel");
        await usage.waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await usage.locator(".settings-panel-action").click();
        const details = usage.locator("#accountUsageDashboardPanel");
        await details.waitFor();
        await page.evaluate(() => applyOpenAiUsageDashboard({budget_percent:null, monthly_budget_configured:false, has_usage:false}));
        assert.equal(await details.locator("[data-openai-usage-budget-text]").innerText(), "OpenAI API tokens returned from this app");
        assert.equal(await details.locator("[data-openai-usage-budget-badge]").innerText(), "Not configured");
        assert.match(await details.locator("[data-openai-usage-empty-state]").innerText(), /No OpenAI API usage/);
        await capture("usage-empty");
        await details.locator("[data-usage-dashboard-close]").click();
        await usage.locator(".settings-summary-grid").waitFor();
        await settings.click();
        await expectPlans();
        assert.match(await page.title(), /Choose Your AI Pantry Plan/);
        await capture("desktop");
        await page.goBack();
        await usage.waitFor();
        await page.goForward();
        await expectPlans();
        await page.reload();
        await expectPlans();
        await plans.getByRole("link", {name:"Usage & Billing"}).click();
        await usage.waitFor();
        await usage.getByRole("link", {name:"Plans & Membership"}).click();
        await expectPlans();
        const fit = async (imports, scans, expected) => {
            await plans.locator("#plan-imports").fill(String(imports));
            await plans.locator("#plan-scans").fill(String(scans));
            const result = await plans.locator("[data-fit-name]").innerText();
            assert.ok(result.startsWith(expected), result);
            const selected = plans.locator("[data-best-fit]");
            if (["Free","Plus","Pro"].includes(expected))
                assert.equal(await selected.getAttribute("data-plan"), expected.toLowerCase());
            else assert.equal(await selected.count(), 0);
        };
        await fit(5, 2, "Free");
        await fit(6, 2, "Plus");
        await fit(0, 3, "Plus");
        await fit(50, 20, "Plus");
        await fit(51, 20, "Pro");
        await fit(0, 21, "Pro");
        await fit(200, 80, "Pro");
        await fit(201, 80, "Above");
        await fit(0, 81, "Above");
        await fit(-1, 0, "Check");
        await fit(1.1, 0, "Check");
        await fit(0, 0, "Free");
        for (const [need, name] of [["planning","Plus"],["bulk","Pro"],["automation","Pro"]]) {
            const box = plans.locator('[data-need="' + need + '"]');
            await box.press("Space");
            assert.match(await plans.locator("[data-fit-name]").innerText(), new RegExp(name));
            await box.uncheck();
        }
        await plans.locator('[data-slider="imports"]').press("ArrowRight");
        assert.equal(await plans.locator("#plan-imports").inputValue(), "1");
        await plans.getByRole("button", {name:"Compare Pro"}).press("Enter");
        assert.equal(await page.locator("thead th.plan-selected:focus").innerText(), "Pro");
        await capture("comparison");
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await settings.click();
        await plans.locator("h3:focus").waitFor();
        await capture("light");
        for (const width of [1366, 1280, 1200, 1024, 768, 320, 390]) {
            await page.setViewportSize({width,height:844});
            await expectPlans();
            assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth + 1), width);
            assert.ok(await plans.evaluate(el => el.scrollWidth <= el.clientWidth + 1), width);
            const rows = await plans.locator(".plan-card").evaluateAll(cards => new Set(cards.map(c => c.offsetTop)).size);
            if (width >= 1280) assert.equal(rows, 1, "desktop cards at " + width);
            if (width <= 390) assert.equal(rows, 3, "phone cards at " + width);
            if (width === 1280) await capture("laptop");
        }
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await page.locator("[data-settings-back]").click();
        await settings.click();
        await expectPlans();
        await capture("mobile");
        await plans.getByRole("button", {name:"Compare Free"}).click();
        await capture("mobile-comparison");
        await plans.locator("#plan-imports").fill("120");
        await plans.locator(".plan-estimator").evaluate(el => el.scrollIntoView({block:"center"}));
        await capture("mobile-estimator");
        await page.locator("[data-app-mobile-nav-toggle]:visible").first().click();
        await page.locator("#appMobileNavigationDrawer [data-app-plan-link]").click();
        await expectPlans();
        assert.equal(await page.locator("#appMobileNavigationDrawer").isVisible(), false);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
