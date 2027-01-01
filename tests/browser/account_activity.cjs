const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {cookies, screens} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1480,height:950}, reducedMotion:"reduce"});
    page.setDefaultTimeout(7500);
    const errors = [], reviews = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", msg => {
        if (["warning", "error"].includes(msg.type())) errors.push([msg.text(),msg.location().url]);
    });
    await page.route("**/*", route => {
        const req = route.request();
        const {origin, pathname} = new URL(req.url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (req.method() === "POST" && pathname !== "/account/preferences") {
            if (pathname !== "/account/user-management") return route.fulfill({json:{success:true}});
            reviews.push(req.postDataJSON());
        }
        return route.continue();
    });
    const panel = page.locator("#settingsUserManagementPanel");
    const drawer = panel.locator("[data-drawer]");
    const confirm = panel.locator("[data-confirm]");
    const scope = panel.locator("[data-account-filter]");
    const directory = panel.locator("[data-directory]:not([inert])");
    const log = panel.locator("[data-results] .um-events details");
    const history = drawer.locator(".um-history");
    const entries = history.locator("details");
    const button = (root, name) => root.getByRole("button", {name, exact:true});
    const person = name => button(panel,"View details for " + name);
    const snapshot = async (name, target = page) => {
        if (screens) await target.screenshot({path:screens + "/" + name + ".png", animations:"disabled"});
    };
    async function open(uid) {
        await page.goto("about:blank");
        await page.context().clearCookies();
        await page.context().addCookies([{...cookies[uid],url:base}]);
        await page.goto(base + "/#settingsUserManagementPanel");
        await directory.waitFor();
        assert.equal(await page.title(), "User Management · AI Pantry");
        assert.equal(page.url(), base + "/#settingsUserManagementPanel");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
    }
    const close = async () => {
        await page.keyboard.press("Escape");
        await drawer.waitFor({state:"hidden"});
    };
    const viaMenu = async (name, section) => {
        await button(panel, "Actions for " + name).click();
        await button(panel.locator("#managementActions"), section).click();
        await drawer.waitFor();
        assert(!await confirm.isVisible());
    };
    try {
        await open("user-a");
        await page.reload();
        await directory.waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        const me = person("Morgan Reed");
        await me.focus();
        const bounds = await me.boundingBox();
        await page.keyboard.press("Enter");
        await drawer.waitFor();
        assert(!await confirm.isVisible());
        assert.deepEqual(await me.boundingBox(), bounds);
        assert.match(await drawer.innerText(), /Account overview/);
        assert.match(await drawer.innerText(), /Security & verification/);
        assert.match(await history.innerText(), /Administrative Activity \(12\)/);
        assert.equal(await history.getAttribute("open"), null);
        assert(!await entries.first().isVisible());
        await snapshot("account-desktop");
        await button(drawer,"Administrative Activity").click();
        assert.equal(await entries.count(),5);
        assert.equal(await history.getAttribute("open"),"");
        assert.doesNotMatch(await entries.first().innerText(), /user-a@example.com.*user-a@example.com/s);
        const first = entries.first().locator("summary");
        await first.focus();
        await page.keyboard.press("Enter");
        assert.match(await entries.first().innerText(), /Historical review 12/);
        await button(drawer,"View full activity history →").scrollIntoViewIfNeeded();
        await snapshot("recent-activity",drawer);
        await first.click();
        assert.equal(await entries.first().getAttribute("open"),null);
        await history.locator(":scope > summary").click();
        assert.equal(await history.getAttribute("open"),null);
        await close();
        await page.waitForFunction(() => document.activeElement?.dataset.accountId === "user-a");
        assert.deepEqual(await me.boundingBox(), bounds);
        for (const label of ["View details","Membership & usage","View devices","Open support record"]) {
            await viaMenu("Morgan Reed",label);
            await close();
        }
        await viaMenu("Morgan Reed","Administrative Activity");
        await entries.first().waitFor();
        const count = reviews.length;
        await button(drawer,"View full activity history →").click();
        await scope.waitFor();
        assert.match(await scope.innerText(), /Morgan Reed/);
        assert.equal(await log.count(),10);
        assert.match(await panel.locator("[data-count]").innerText(), /of 12 events/);
        await panel.locator("[data-page='1']").click();
        assert.equal(await log.count(),2);
        const search = panel.locator("[data-search]");
        await search.fill("Different account");
        assert.equal(await log.count(),0);
        await search.fill("historical review 2");
        assert.equal(await log.count(),1);
        await snapshot("filtered-log");
        await button(scope,"Back to account details").click();
        await entries.first().waitFor();
        assert.equal(reviews.length, count);
        await button(drawer,"Close").click();
        await panel.locator("[data-clear]").click();
        assert(await scope.isVisible());
        assert.match(await panel.locator("[data-count]").innerText(), /of 12 events/);
        await search.fill("historical review 2");
        await button(scope,"Remove filter").click();
        assert(!await scope.isVisible());
        assert.equal(await search.inputValue(), "historical review 2");
        await panel.locator("[data-clear]").click();
        assert.match(await panel.locator("[data-count]").innerText(), /of 13 events/);
        await panel.locator("[data-view=support]").click();
        await panel.locator("[data-account-search]").fill("Morgan Reed");
        await button(panel,"Open Support Record").click();
        await drawer.waitFor();
        await close();
        assert(reviews.every(req => req.id === "user-a" && !req.reason));

        await panel.locator("[data-view=all]").click();
        await person("Taylor Brooks").click();
        await confirm.waitFor();
        assert.equal(await confirm.locator("h4").innerText(),"Review Account");
        assert.match(await confirm.innerText(),/account holder can see/i);
        const approve = button(confirm, "Open Account Details");
        await confirm.locator("textarea").fill("   ");
        assert(await approve.isDisabled());
        await confirm.locator("textarea").fill("Investigating a reported membership issue");
        await snapshot("review-confirmation",confirm);
        await approve.click();
        await drawer.waitFor();
        await button(drawer,"Administrative Activity").click();
        await button(drawer,"View full activity history →").click();
        await scope.waitFor();
        assert.equal(await log.count(),1);
        await button(scope,"Back to account details").click();
        await entries.first().waitFor();
        assert.equal(reviews.filter(req => req.id === "user-b").length,1);
        await close();

        await open("configured");
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        for (const width of [390,320]) {
            await page.setViewportSize({width,height:844});
            await person("Jamie Chen").click();
            await drawer.waitFor();
            assert(await drawer.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert(!await confirm.isVisible());
            if (width === 390) await snapshot("mobile-details");
            await button(drawer,"Administrative Activity").click();
            await history.getByText("No administrative activity has been recorded for this account.").waitFor();
            assert.match(await drawer.innerText(), /No recent device reports/);
            assert(await drawer.evaluate(el => el.scrollTop > 0 && el.scrollWidth <= el.clientWidth + 1));
            if (width === 390) await snapshot("mobile-empty");
            await close();
        }
        console.log(JSON.stringify({errors}));
    } catch (e) {
        await snapshot("account-failure");
        console.error(e, errors);
        process.exitCode = 1;
    } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
