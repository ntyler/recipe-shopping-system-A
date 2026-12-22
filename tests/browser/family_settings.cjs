const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {screens} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const familyUrl = base + "/settings/family-members";

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport: {width: 1920, height: 960}, reducedMotion: "reduce"});
    const errors = [];
    let reads = 0;
    page.setDefaultTimeout(10000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["warning", "error"].includes(message.type())) errors.push(message.text().slice(0, 180));
    });
    await page.route("**/*", route => {
        const req = route.request();
        const {origin, pathname} = new URL(req.url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        if (pathname === "/api/meal-plan/members" && req.method() === "GET") reads++;
        if (pathname === "/api/device-status" || (req.method() !== "GET" && !pathname.startsWith("/api/meal-plan/")))
            return route.fulfill({json: {ok: true}});
        return route.continue();
    });
    const panel = page.locator("#settingsFamilyMembersPanel");
    const nav = key => page.locator('[data-settings-nav-button][data-settings-section="' + key + '"]');
    const rows = panel.locator("[data-family-member-id]");
    const shot = async key => {
        if (screens) await page.screenshot({path: screens + "/family-" + key + ".png", animations: "disabled"});
    };
    const check = async () => {
        await panel.waitFor();
        await panel.locator('[data-family-rows][aria-busy=false]').waitFor({state: "attached"});
        assert.equal(await nav("family-members").getAttribute("aria-current"), "page");
        assert.equal(await page.title(), "Family Members · AI Pantry");
        assert.ok(await page.locator("[data-app-home-dashboard]").isHidden());
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(), 0);
        assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1 &&
            document.documentElement.scrollWidth <= innerWidth && el.getBoundingClientRect().right <= innerWidth + 1));
    };
    try {
        await page.goto(base + "/test-rules");
        await nav("profile").click();
        assert.equal(reads, 0);
        await page.evaluate(() => {
            window.aiPantryTheme.setPreference("dark");
            window.originalSettings = document.querySelector("[data-settings-workspace]");
            const home = document.querySelector("[data-app-home-dashboard]");
            window.homeShown = false;
            new MutationObserver(() => { if (!home.hidden) window.homeShown = true; }).observe(home, {attributes: true});
        });
        await nav("family-members").click();
        await page.waitForURL(familyUrl);
        await check();
        assert.equal(await rows.count(), 3);
        await panel.locator("[data-family-add]").click();
        await panel.locator("#familyMemberNewName").fill("Jamie");
        await panel.locator("[data-family-create] button[type=submit]").click();
        const jamie = panel.locator('[data-family-name][value="Jamie"]');
        await jamie.waitFor();
        await panel.locator("[data-family-groups-section] summary").click();
        await panel.locator("[data-family-group-create] input").fill("Weeknight dinners");
        await panel.locator("[data-family-group-create] button").click();
        await panel.locator("[data-family-groups] input").first().waitFor();
        await panel.locator("[data-family-groups-section] summary").click();
        const row = rows.filter({has: page.locator('[data-family-name][value="Jamie"]')});
        await row.locator("[data-family-edit-groups]").click();
        await panel.locator("[data-family-member-group]").first().check();
        await panel.locator("[data-family-close-groups]").click();
        const portion = row.locator('[data-family-profile="default_portion"]');
        await portion.fill("1.5");
        assert.ok(await page.evaluate(() => !window.dispatchEvent(new Event("beforeunload", {cancelable:true}))));
        await nav("profile").click();
        await page.locator("#settingsProfilePanel").waitFor();
        await page.goBack();
        await check();
        assert.equal(await portion.inputValue(), "1.5");
        await page.goForward();
        await page.locator("#settingsProfilePanel").waitFor();
        await nav("rules-automation").click();
        await page.locator("#rulesCard [data-family-settings-link]").click();
        await check();
        assert.equal(await portion.inputValue(), "1.5");
        assert.ok(await page.evaluate(() => !window.homeShown && window.originalSettings === document.querySelector("[data-settings-workspace]")));
        await row.locator("[data-family-save]").click();
        await row.locator("[data-family-cancel]").waitFor({state: "hidden"});
        assert.equal(reads, 1);
        await page.reload();
        await check();
        assert.equal(await portion.inputValue(), "1.5");
        assert.equal(await row.locator(".family-members-group-chip").innerText(), "Weeknight dinners");
        assert.equal(reads, 1);
        await panel.getByRole("button", {name: "Personal profiles"}).click();
        await page.locator(".pp-dialog [data-family-settings-link]").click();
        await page.locator(".pp-dialog").waitFor({state: "hidden"});
        await check();
        for (const width of [1920, 1440, 1280, 768, 390, 320]) {
            await page.setViewportSize({width, height: width === 390 ? 844 : 960});
            for (const theme of ["dark", "light"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                await panel.evaluate(el => {
                    if (innerWidth <= 1024) el.scrollIntoView({block: "start", behavior: "instant"});
                    else document.querySelector("[data-app-content]").scrollTop = 0;
                    window.scrollTo(0, 0);
                });
                await check();
                await shot(width + "-" + theme);
            }
        }
        await page.setViewportSize({width: 390, height: 844});
        await row.evaluate(el => el.scrollIntoView({block: "center", behavior: "instant"}));
        await shot("390-member");
        await panel.locator("[data-family-add-bulk]").click();
        await check();
        await panel.locator("[data-family-cancel-bulk]").click();
        await panel.locator("[data-family-search]").fill("Jamie");
        assert.equal(await rows.count(), 1);
        await row.locator("[data-family-archive]").click();
        await jamie.waitFor({state: "detached"});
        await page.goto(familyUrl + "?status=archived&viewer_user_id=user-a");
        await check();
        assert.equal(await panel.locator("[data-family-filter]").inputValue(), "archived");
        await row.locator("[data-family-archive]").click();
        await jamie.waitFor({state: "detached"});
        await panel.getByRole("link", {name: "Meal Planner"}).click();
        await page.locator("#mealPlannerPage:not([data-meal-planner-stale])").waitFor();
        assert.equal(new URL(page.url()).pathname, "/");
        const beforeReturn = reads;
        await page.goBack();
        await check();
        assert.equal(await panel.locator("[data-family-filter]").inputValue(), "archived");
        assert.equal(await rows.count(), 0);
        assert.equal(reads, beforeReturn + 1);
        await panel.locator("[data-family-filter]").selectOption("active");
        assert.equal(await portion.inputValue(), "1.5");
        assert.ok(await nav("profile").isHidden());
        await page.locator("[data-settings-back]").click();
        await nav("profile").click();
        await page.locator("#settingsProfilePanel").waitFor();
        assert.equal(await page.title(), "Shopping List");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        console.error(page.url(), errors);
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
