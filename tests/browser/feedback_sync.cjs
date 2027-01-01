const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [];
    let failSave = false;
    const open = async width => {
        const page = await browser.newPage({viewport:{width, height:900}, reducedMotion:"reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url:base}]);
        await page.route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (req.method() === "POST" && pathname === "/account/preferences") {
                writes.push(req.postDataJSON().changes);
                if (failSave) return route.fulfill({status:503, json:{error:"Could not save filters."}});
            }
            return route.continue();
        });
        await page.goto(base + "/#settingsFeedbackPanel");
        await page.locator("[data-desk-list=mine] [data-view-ticket]").waitFor();
        return page;
    };
    const list = (page, view = "mine") => page.locator("[data-desk-list=" + view + "]");
    const expectTab = async (page, view) => {
        await list(page, view).waitFor();
        assert.equal(await page.locator('[data-desk-tab][aria-pressed="true"]').getAttribute("data-desk-tab"), view);
        assert.ok(await list(page, view === "admin" ? "mine" : "admin").isHidden());
    };
    const saved = page => page.getByText("Ticket preferences saved to your account.", {exact:true}).waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const expectFilters = (page, view, expected) => page.waitForFunction(({view, expected}) => {
        const container = document.querySelector("[data-desk-list=" + view + "]");
        return Object.entries(expected).every(([key, value]) => key === "scope"
            ? container.querySelector("[data-scope][aria-pressed=true]").dataset.scope === value
            : container.querySelector("[data-filter=" + key + "]").value === value);
    }, {view, expected});
    try {
        const desktop = await open(1440), phone = await open(390);
        await list(phone).locator("[data-filter=search]").fill("imports");
        await list(desktop).locator("[data-filter-toggle]").click();
        assert.deepEqual(writes, []);
        await list(desktop).locator("[data-filter=status]").selectOption("In Progress");
        await list(desktop).locator("[data-filter=priority]").selectOption("Normal");
        await saved(desktop);
        // A save on an older page must preserve the changes from the other device.
        await list(phone).locator("[data-filter=sort]").selectOption("asc");
        await saved(phone);
        const chosen = {status:"In Progress", priority:"Normal", sort:"asc"};
        await expectFilters(phone, "mine", {...chosen, search:"imports"});
        await refresh(desktop);
        await expectFilters(desktop, "mine", {...chosen, search:""});
        for (const page of [desktop, phone]) {
            const desk = page.locator("[data-ticket-workspace]");
            assert.ok(await desk.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            if (process.env.RECIPE_SCREENSHOTS) await desk.screenshot({
                path:process.env.RECIPE_SCREENSHOTS + "/feedback-sync-" + page.viewportSize().width + ".png",
            });
            await list(page).locator("[data-view-ticket]").click();
            await page.locator("[data-order]").getByText("Newest first").waitFor();
        }
        const draft = phone.locator("[data-compose=reply] textarea");
        await draft.fill("Unsent message");
        await desktop.locator("[data-order]").click();
        await saved(desktop);
        await refresh(phone);
        await phone.locator("[data-order]").getByText("Oldest first").waitFor();
        assert.equal(await draft.inputValue(), "Unsent message");
        assert.deepEqual(writes.at(-1), {feedback_newest_first:false});

        const config = page => page.locator("[data-config]#supportConfig");
        const expectPanel = async (page, expanded) => {
            await config(page).waitFor({state:expanded ? "visible" : "hidden"});
            for (const control of ["[data-support-toggle]", "[data-support-heading]"]) {
                assert.equal(await page.locator(control).getAttribute("aria-expanded"), String(expanded));
            }
        };
        await desktop.locator("[data-desk-tab=admin]").click();
        await saved(desktop);
        assert.deepEqual(writes.at(-1), {feedback_admin_tab:"admin"});
        await refresh(phone);
        await phone.waitForFunction(() => window.feedbackPreferences.read().feedback_admin_tab === "admin");
        assert.ok(await draft.isVisible());
        assert.equal(await draft.inputValue(), "Unsent message");
        await phone.evaluate(() => window.openSettingsSection("feedback-support"));
        await expectTab(phone, "admin");
        for (const page of [desktop, phone]) await expectPanel(page, false);
        await desktop.locator("[data-support-toggle]").click();
        await saved(desktop);
        assert.deepEqual(writes.at(-1), {feedback_admin_ai_expanded:true});
        await refresh(phone);
        await expectPanel(phone, true);
        const queue = list(desktop, "admin");
        await queue.locator("[data-filter=routing]").selectOption("ai-resolved");
        await saved(desktop);
        await refresh(phone);
        await expectFilters(phone, "admin", {scope:"closed", routing:"ai-resolved", status:"", sort:"desc"});
        await expectFilters(phone, "mine", {...chosen, search:"imports"});
        await config(desktop).locator("[name=mode]").selectOption("draft");
        await config(desktop).locator("[name=limit]").selectOption("1");
        await config(desktop).locator("summary").click();
        await config(desktop).locator("[name=guide]").first().uncheck();
        await config(desktop).locator("[type=submit]").click();
        await config(desktop).getByText("Settings saved.").waitFor();
        await refresh(phone);
        await config(phone).getByText("Support settings updated.").waitFor();
        assert.equal(await config(phone).locator("[name=mode]").inputValue(), "draft");
        assert.equal(await config(phone).locator("[name=limit]").inputValue(), "1");
        assert.equal(await config(phone).locator("[name=guide]").first().isChecked(), false);
        await config(phone).locator("[name=mode]").selectOption("off");
        await config(desktop).locator("[name=limit]").selectOption("2");
        await config(desktop).locator("[type=submit]").click();
        await config(desktop).getByText("Settings saved.").waitFor();
        await refresh(phone);
        await config(phone).getByText(/Support settings changed elsewhere/).waitFor();
        assert.equal(await config(phone).locator("[name=mode]").inputValue(), "off");
        const count = writes.length;
        await desktop.evaluate(() => window.feedbackTickets.showFor({id:"user-b", name:"Other"}, "submitted"));
        await queue.locator("[data-reset]").click();
        await expectFilters(desktop, "admin", {scope:"closed", routing:"ai-resolved"});
        assert.equal(writes.length, count);
        await queue.locator("[data-reset]").click();
        await saved(desktop);
        await refresh(phone);
        await expectFilters(phone, "admin", {scope:"open", routing:""});
        await desktop.reload();
        await expectFilters(desktop, "mine", chosen);
        await expectTab(desktop, "admin");
        await expectPanel(desktop, true);
        await desktop.locator("[data-support-heading]").click();
        await saved(desktop);
        assert.deepEqual(writes.at(-1), {feedback_admin_ai_expanded:false});
        await refresh(phone);
        await expectPanel(phone, false);
        assert.equal(await config(phone).locator("[name=mode]").inputValue(), "off");
        await desktop.reload();
        await expectTab(desktop, "admin");
        await expectPanel(desktop, false);
        const beforeTemporaryViews = writes.length;
        await desktop.locator("[data-desk-tab=new]").click();
        await desktop.locator("[data-intake] [data-return]:visible").click();
        await expectTab(desktop, "admin");
        await desktop.evaluate(() => window.feedbackTickets.openNotification("feedback-FB-1001"));
        await desktop.locator("#feedback-FB-1001").waitFor();
        await desktop.evaluate(() => window.openSettingsSection("feedback-support"));
        await expectTab(desktop, "admin");
        assert.equal(writes.length, beforeTemporaryViews);
        await desktop.locator("[data-desk-tab=mine]").click();
        await saved(desktop);
        assert.deepEqual(writes.at(-1), {feedback_admin_tab:"mine"});
        await desktop.reload();
        await expectTab(desktop, "mine");
        await desktop.evaluate(() => window.feedbackTickets.openNotification("admin-feedback-FB-1001"));
        await desktop.locator("#admin-feedback-FB-1001").waitFor();
        await desktop.evaluate(() => window.openSettingsSection("feedback-support"));
        await expectTab(desktop, "mine");
        await list(desktop).locator("[data-view-ticket]").click();
        await desktop.locator("[data-order]").getByText("Oldest first").waitFor();
        failSave = true;
        await desktop.locator("[data-order]").click();
        await desktop.locator("[data-ticket-preference-status].pref-error").waitFor();
        await desktop.locator("[data-order]").getByText("Oldest first").waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
