const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {cookies, screens, sameAccount} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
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
        page.on("console", msg => {
            if (["warning","error"].includes(msg.type()) && !msg.text().includes("503"))
                errors.push(msg.text());
        });
        await page.goto(base + "/#settingsFeedbackPanel");
        await page.locator("#settingsFeedbackPanel").waitFor();
        return page;
    }
    const snap = async (page, name) => {
        if (screens) await page.screenshot({path:screens + "/settings-inbox-" + name + ".png"});
    };
    const count = async (page, n, timeout = 10000) => {
        const bell = page.locator("#notificationBell");
        await page.waitForFunction(n => {
            const el = document.querySelector("#notificationBell .notice-badge");
            return el.hidden === !n && el.textContent === String(n);
        }, n, {timeout});
        assert.equal(await bell.getAttribute("aria-label"), n ? "Notifications, "+n+" unread" : "Notifications");
    };
    async function timeline(viewer, ticket, staff) {
        const previous = viewer.viewportSize();
        await viewer.setViewportSize({width:1840, height:1040});
        const log = ticket.locator(".desk-log");
        const left = log.locator(staff ? "[data-role=user]" : "[data-role=support]").first();
        const right = log.locator(staff ? "[data-role=support]" : "[data-role=user]").first();
        await left.waitFor();
        await right.waitFor();
        const l = await left.boundingBox(), r = await right.boundingBox();
        assert.ok(l.x + l.width < r.x);
        const a = await left.locator(".desk-avatar").boundingBox();
        const b = await right.locator(".desk-avatar").boundingBox();
        assert.ok(Math.abs(a.x - b.x) < 2);
        await snap(log, staff ? "admin-thread" : "customer-thread");
        await viewer.setViewportSize(previous);
    }
    async function header(viewer, name) {
        if (!screens) return;
        const {x, y} = await viewer.locator("#notificationBell").boundingBox();
        await viewer.screenshot({path:screens + "/settings-inbox-" + name + ".png",
            clip:{x:x-115, y:y-12, width:175, height:60}});
    }
    let page;
    try {
        const agent = await login("user-a");
        page = agent;
        if (sameAccount) {
            await require("./notification_roles.cjs")({page, base, count, snap, header});
            console.log(JSON.stringify({errors}));
            return;
        }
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
        // New replies must reach the bell while the customer leaves the tab open.
        await count(page, 2, 22000);
        await row.locator(".desk-unread").waitFor();
        await row.locator('[data-status="Awaiting Customer"]').waitFor();
        await row.locator(".desk-preview summary").click();
        await count(page, 2);
        await snap(page, "badge");
        await header(page,"bell");
        await agent.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await agent.reload();
        await timeline(agent, agent.locator("#admin-feedback-FB-1001"), true);
        await bell.press("Enter");
        await popover.waitFor();
        assert.equal(await popover.locator(".notice-row").count(), 2);
        await count(page, 2);
        assert.equal(await popover.locator("[data-notice-unread]").innerText(),"2 unread");
        await snap(page, "dropdown");
        await snap(popover,"menu");
        await page.setViewportSize({width:390,height:844});
        await page.waitForFunction(() => {
            const box = document.getElementById("notificationPopover").getBoundingClientRect();
            return box.x >= 0 && box.right <= document.documentElement.clientWidth;
        });
        const box = await popover.boundingBox();
        assert.ok(box.x >= 0 && box.x+box.width <= 390 && box.y+box.height <= 844);
        await snap(page,"mobile");
        await page.setViewportSize({width:320,height:640});
        const unread = popover.getByRole("button", {name:"Unread", exact:true});
        await unread.click();
        assert.equal(await unread.getAttribute("aria-pressed"), "true");
        assert.ok(await popover.evaluate(el => {
            const title = el.querySelector(".notice-heading strong").getBoundingClientRect();
            const close = el.querySelector("[data-shop=close]").getBoundingClientRect();
            return close.left >= title.right && close.top < title.bottom && title.top < close.bottom
                && el.scrollWidth <= el.clientWidth + 1;
        }), "The close button stays beside the title on a narrow phone");
        assert.ok(await popover.getByRole("button").evaluateAll(buttons =>
            buttons.every(button => button.getBoundingClientRect().height >= 44)
        ), "Notification actions retain full-height touch targets");
        await popover.getByRole("button", {name:"All", exact:true}).click();
        await page.setViewportSize({width:844,height:390});
        assert.ok(await popover.evaluate(el => {
            const list = el.querySelector("[data-notice-list]");
            const footer = el.querySelector(".notice-footer");
            return list.lastElementChild.getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1;
        }), "Landscape notifications do not overlap the footer");
        await page.setViewportSize({width:1440,height:960});
        await popover.getByText("View all notifications").click();
        await center.locator(".notice-row").first().waitFor();
        await count(page,2);
        await page.mouse.move(0,0);
        assert.equal(await page.title(), "Notifications · AI Pantry");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(), 0);
        assert.equal(await center.locator("[data-notice-state=unread] span").innerText(),"2");
        await snap(page,"center");
        await snap(center,"list");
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
        await timeline(page, ticket, false);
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
        await header(page,"cleared");
        await page.setViewportSize({width:320,height:768});
        assert.ok(await center.evaluate(el => el.scrollWidth <= el.clientWidth+1));
        const controls = center.locator(".notice-controls");
        assert.ok(await controls.evaluate(el => [...el.querySelectorAll("button,select,input")]
            .filter(control => control.offsetWidth)
            .every(control => control.offsetHeight >= 44 && control.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1)
        ), "Inbox filters fit a narrow phone and keep their touch targets");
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
        await count(page,0);
        const settings = page.locator("[data-notice-preferences]");
        const dialog = page.locator("#noticePreferences");
        const replySwitch = dialog.getByRole("switch", {name:"Support replies"});
        async function save() {
            await dialog.locator('[type="submit"]').click();
            await dialog.waitFor({state:"hidden"});
            await page.getByText("Notification preferences saved.").waitFor();
        }
        await settings.click();
        assert.equal(await dialog.getByRole("switch").count(), 14);
        assert.ok(await dialog.getByRole("switch", {name:"Summary email failures"}).isChecked());
        assert.ok(await dialog.getByRole("switch",{name:"Spending summary failures"}).isVisible());
        assert.ok(await dialog.getByRole("switch",{name:"Budget alerts"}).isVisible());
        assert.ok(await dialog.getByRole("switch",{name:"Recipe PDFs"}).isVisible());
        assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth+1));
        await page.setViewportSize({width:844,height:390});
        await dialog.getByRole("button", {name:"Save Changes"}).scrollIntoViewIfNeeded();
        assert.ok(await dialog.locator("footer").evaluate(el => el.getBoundingClientRect().bottom <= innerHeight));
        await page.setViewportSize({width:390,height:844});
        await replySwitch.click();
        await snap(page,"preferences-mobile");
        await dialog.getByText("Cancel").click();
        await settings.click();
        assert.ok(await replySwitch.isChecked());
        await replySwitch.click();
        await page.route("**/api/notifications/preferences", route =>
            route.fulfill({status:503, json:{ok:false}}), {times:1});
        await dialog.locator('[type="submit"]').click();
        await dialog.locator('[role="alert"]').waitFor();
        assert.equal(await replySwitch.isChecked(), false);
        await save();
        await page.reload();
        await settings.click();
        assert.equal(await replySwitch.isChecked(), false);
        const history = await center.locator(".notice-row").count();
        await support("FB-1001","This update should stay on the ticket only.");
        await dialog.getByText("Restore defaults").click();
        assert.ok(await replySwitch.isChecked());
        await save();
        await page.reload();
        await center.locator(".notice-row").first().waitFor();
        assert.equal(await center.locator(".notice-row").count(), history);
        await count(page,0);

        await page.setViewportSize({width:1440,height:960});
        const headers = {"X-Requested-With":"XMLHttpRequest", "X-Feedback-Workspace":"tickets"};
        const update = await agent.request.post(base+"/feedback/FB-1001/admin", {
            form:{action:"details",status:"In Progress"}, headers
        });
        assert.ok((await update.json()).ok);
        await support("FB-1001","Please check the new serving sizes.");
        await page.evaluate(() => window.dispatchEvent(new Event("focus")));
        await count(page,2);
        await center.locator("select").selectOption("ticket_status");
        await page.waitForFunction(() => document.querySelectorAll("#notificationCenter .notice-row").length === 1);
        await count(page,2);
        assert.equal(await center.locator("[data-notice-state=unread] span").innerText(),"1");
        await center.locator("select").selectOption("");
        await center.locator("input").fill("does not exist");
        await center.getByText("No notifications match your search.").waitFor();
        await center.locator("input").fill("");
        await center.locator(".notice-row").first().waitFor();
        await center.locator("[data-notice-all]").click();
        await count(page,0);

        const reply = await page.request.post(base+"/feedback/FB-1001/comment", {
            form:{commentText:"The serving size is correct now."}, headers
        });
        assert.ok((await reply.json()).ok);
        await agent.locator("#notificationBell").click();
        await count(agent,2);
        await agent.locator(menu+" .notice-open").filter({hasText:"Customer replied"}).click();
        await agent.locator("#admin-feedback-FB-1001").getByText("The serving size is correct now.").waitFor();
        await count(agent,1);
        await agent.locator("#notificationBell").click();
        await agent.locator(menu).getByText("View all notifications").click();
        await agent.locator("[data-notice-preferences]").click();
        const staffDialog = agent.locator("#noticePreferences");
        assert.equal(await staffDialog.getByRole("switch").count(),18);
        assert.ok(await staffDialog.getByRole("switch", {name:"Summary email failures"}).isChecked());
        assert.ok(await staffDialog.getByRole("switch",{name:"Budget alerts"}).isVisible());
        assert.ok(await staffDialog.getByRole("switch",{name:"Recipe PDFs"}).isVisible());
        await snap(staffDialog,"preferences");
        await agent.setViewportSize({width:820, height:820});
        assert.ok(await staffDialog.evaluate(el => el.scrollWidth <= el.clientWidth+1));
        await agent.keyboard.press("Escape");
        await staffDialog.waitFor({state:"hidden"});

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
        // A background refresh can still be fetching the simulated history.
        await page?.unrouteAll({behavior:"wait"});
        await browser.close();
    }
})();
