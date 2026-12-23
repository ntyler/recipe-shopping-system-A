const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookies, screens} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    async function login(user) {
        const context = await browser.newContext({viewport:{width:1440, height:960}, reducedMotion:"reduce"});
        await context.addCookies([{...cookies[user], url:base}]);
        await context.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        const page = await context.newPage();
        page.setDefaultTimeout(10000);
        page.on("pageerror", e => errors.push(e.message));
        await page.goto(base + "/#settingsFeedbackPanel");
        await page.locator("#settingsFeedbackPanel").waitFor();
        return page;
    }
    const snap = async (page, name) => {
        if (screens) await page.screenshot({path:screens + "/settings-inbox-" + name + ".png"});
    };
    const count = async (page, n) => {
        const bell = page.locator("#notificationBell");
        await page.waitForFunction(n => {
            const el = document.querySelector("#notificationBell .notice-badge");
            return el.hidden === !n && el.textContent === String(n);
        }, n);
        assert.equal(await bell.getAttribute("aria-label"), n ? "Notifications, "+n+" unread" : "Notifications");
    };
    let page;
    try {
        const agent = await login("user-a");
        page = agent;
        await count(agent, 2);
        const menu = "#notificationPopover";
        await agent.locator("#notificationBell").click();
        const adminLink = agent.locator(menu+" a").filter({hasText:"RSL-FB-1001"});
        assert.match(await adminLink.innerText(), /Admin Queue/);
        await adminLink.click();
        await agent.locator("#admin-feedback-FB-1001").waitFor();
        await count(agent, 1);
        const support = async (id, message) => {
            const response = await agent.request.post(base+"/feedback/"+id+"/admin", {
                form:{action:"reply",support_comment:message},
                headers:{"X-Requested-With":"XMLHttpRequest", "X-Feedback-Workspace":"tickets"}
            });
            assert.ok((await response.json()).ok);
        };
        page = await login("user-b");
        const bell = page.locator("#notificationBell");
        const popover = page.locator(menu);
        const center = page.locator("#notificationCenter");
        const ticket = page.locator("#feedback-FB-1001");
        const row = page.locator("[data-desk-list=mine] [data-ticket=FB-1001]");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await count(page, 0);
        await bell.click();
        await popover.getByText("No notifications yet.").waitFor();
        await page.keyboard.press("Escape");
        assert.ok(await bell.evaluate(el => document.activeElement === el));
        await support("FB-1002","This filter is available in Recipes.");
        await support("FB-1001","Thanks for the example. Could you share the serving size?");
        await page.evaluate(() => window.dispatchEvent(new Event("focus")));
        await count(page, 2);
        await row.locator(".desk-unread").waitFor();
        await row.locator('[data-status="Awaiting Customer"]').waitFor();
        await row.locator(".desk-preview summary").click();
        await count(page, 2);
        await snap(page, "badge");
        await bell.press("Enter");
        await popover.waitFor();
        assert.equal(await popover.locator(".notice-row").count(), 2);
        await count(page, 2);
        await snap(page, "dropdown");
        await page.setViewportSize({width:390,height:844});
        await page.waitForFunction(() => {
            const box = document.getElementById("notificationPopover").getBoundingClientRect();
            return box.x >= 0 && box.right <= document.documentElement.clientWidth;
        });
        const box = await popover.boundingBox();
        assert.ok(box.x >= 0 && box.x+box.width <= 390 && box.y+box.height <= 844);
        await snap(page,"mobile");
        await page.setViewportSize({width:1440,height:960});
        await popover.getByText("View all notifications").click();
        await center.locator(".notice-row").first().waitFor();
        await count(page,2);
        await page.mouse.move(0,0);
        await snap(page,"center");
        const sibling = await page.context().newPage();
        await sibling.goto(base + "/#settingsFeedbackPanel");
        await count(sibling,2);
        await center.locator("input").fill("fb-1001");
        await page.waitForFunction(() => document.querySelectorAll("#notificationCenter .notice-row").length === 1);
        await center.locator(".notice-open").click();
        await ticket.getByText(/Thanks for the example/).waitFor();
        await count(page,1);
        await count(sibling,1);
        assert.ok(await sibling.locator("[data-desk-list=mine] [data-ticket=FB-1001] .desk-unread").isHidden());
        await sibling.close();
        await snap(page,"read");
        await support("FB-1001","The serving size issue is fixed.");
        await bell.click();
        await count(page,2);
        await popover.locator(".notice-open").filter({hasText:"FB-1001"}).first().click();
        await ticket.getByText("The serving size issue is fixed.").waitFor();
        await count(page,1);
        await bell.click();
        await popover.getByText("View all notifications").click();
        await center.locator("input").fill("");
        await center.locator("[data-notice-state=unread]").click();
        await center.locator(".notice-row.is-unread").filter({hasText:"FB-1002"}).waitFor();
        await page.route("**/api/notifications", route =>
            route.fulfill({status:503, json:{ok:false}}), {times:1});
        await center.locator("[data-notice-read]").click();
        await center.locator("[data-notice-error]").waitFor();
        await count(page,1);
        await center.locator("[data-notice-read]").click();
        await count(page,0);
        await center.getByText("You’re all caught up.").waitFor();
        await center.locator("[data-notice-state=read]").click();
        await page.waitForFunction(() => document.querySelectorAll("#notificationCenter .notice-row").length === 3);
        await page.mouse.move(0,0);
        await snap(page,"zero");
        await page.setViewportSize({width:320,height:768});
        assert.ok(await center.evaluate(el => el.scrollWidth <= el.clientWidth+1));
        await page.setViewportSize({width:1440,height:960});
        await support("FB-1001","New update");
        await support("FB-1002","Another update");
        await bell.click();
        await count(page,2);
        await popover.locator("[data-notice-all]").click();
        await count(page,0);
        await page.reload();
        await count(page,0);
        await center.locator(".notice-row").first().waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await page.setViewportSize({width:390,height:844});
        await page.waitForFunction(() => document.documentElement.dataset.publicAuthTheme === "light");
        await page.evaluate(() => Promise.all(document.getAnimations().filter(a =>
            a.effect?.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => {}))));
        await snap(page,"center-mobile");
        // The same bell must work outside the single-page workspace.
        await support("FB-1002", "You can now filter by prep time.");
        const editor = await page.context().newPage();
        editor.setDefaultTimeout(10000);
        await editor.goto(base + "/recipe/edit?viewer_user_id=user-b&url=https%3A%2F%2Fexample.com%2Fdish");
        await count(editor,1);
        await editor.locator("#notificationBell").click();
        const deepLink = editor.locator(menu + " .notice-open").first();
        assert.equal(await deepLink.getAttribute("href"), "/#feedback-FB-1002");
        await deepLink.click();
        await editor.locator("#feedback-FB-1002").getByText("You can now filter by prep time.").waitFor();
        await count(editor,0);
        await editor.close();
        // Simulate a long history to check compact counts and loading more.
        await page.route("**/api/notifications*", async route => {
            const response = await route.fetch();
            const data = await response.json();
            const limit = Number(new URL(route.request().url()).searchParams.get("limit"));
            const items = Array.from({length:105}, (_,i) => ({...data.recent[0], id:String(i), unread:true}));
            return route.fulfill({json:{...data, items:items.slice(0,limit),
                matches:105,total:105,unread_count:105,recent:items.slice(0,6)}});
        });
        await page.evaluate(() => window.dispatchEvent(new Event("focus")));
        await page.locator("#notificationBell .notice-badge").filter({hasText:"99+"}).waitFor();
        assert.equal(await bell.getAttribute("aria-label"),"Notifications, 105 unread");
        assert.equal(await center.locator(".notice-row").count(),20);
        await center.locator("[data-notice-more]").click();
        await page.waitForFunction(() => document.querySelectorAll("#notificationCenter .notice-row").length === 40);
        console.log(JSON.stringify({errors}));
    } catch (err) {
        if (page) await snap(page,"failure");
        console.error(err, errors, page?.url());
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
