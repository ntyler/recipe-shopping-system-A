const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [];
    let failSave = false;
    const open = async width => {
        const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/api/jobs/recent") return route.fulfill({json: {ok:true, jobs:[{
                id:"test-activity", job_type:"upload-generated-pdf", status:"failed",
                current_step:"Upload failed", error:"Could not connect to storage.",
                created_at:"2026-12-15T21:00:00Z", finished_at:"2026-12-15T21:00:03Z",
            }]}});
            if (req.method() === "POST" && pathname === "/account/preferences") {
                writes.push(req.postDataJSON().changes);
                if (failSave) return route.fulfill({status:503, json:{error:"Could not save filters."}});
            }
            return route.continue();
        });
        await page.goto(base + "/#jobActivitySection");
        await page.locator('#jobActivitySection [data-job-id="test-activity"]').waitFor();
        return page;
    };
    const filter = (page, name) => page.locator('[data-job-activity-' + name + ']');
    const saved = page => page.getByText("Filters saved to your account.", {exact:true}).waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const expectFilters = (page, values) => page.waitForFunction(values => {
        const input = name => document.querySelector('[data-job-activity-' + name + ']');
        return input("active-filter").getAttribute("aria-pressed") === String(values.active) &&
            input("item-filter").value === values.items && input("date-from").value === values.from &&
            input("date-to").value === values.to;
    }, values);
    try {
        const desktop = await open(1440);
        const phone = await open(390);
        const filters = {active:true, items:"passed", from:"2026-12-01", to:"2026-12-31"};
        await filter(desktop, "active-filter").click();
        await filter(desktop, "date-from").fill(filters.from);
        await filter(desktop, "date-to").fill(filters.to);
        await saved(desktop);
        // A different field on an older page must not erase the changes above.
        await filter(phone, "item-filter").selectOption(filters.items);
        await saved(phone);
        await expectFilters(phone, filters);
        await refresh(desktop);
        await expectFilters(desktop, filters);
        for (const page of [desktop, phone]) {
            const section = page.locator("#jobActivitySection");
            assert.ok(await section.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            if (process.env.RECIPE_SCREENSHOTS) await section.screenshot({
                path:process.env.RECIPE_SCREENSHOTS + "/job-activity-" + page.viewportSize().width + ".png",
            });
        }
        const before = writes.length;
        await phone.evaluate(() => window.openHomeRecentImport("test-activity"));
        await phone.locator('#jobActivitySection [data-job-id="test-activity"]').getByText("Hide Details").waitFor();
        await expectFilters(phone, filters);
        assert.equal(writes.length, before);
        await phone.reload();
        await expectFilters(phone, filters);
        await phone.getByText("No jobs match the selected filters.").waitFor();
        await filter(phone, "date-clear").click();
        await saved(phone);
        await refresh(desktop);
        await expectFilters(desktop, {...filters, from:"", to:""});
        assert.deepEqual(writes.at(-1), {job_activity_date_from:"", job_activity_date_to:""});
        await filter(desktop, "item-filter").selectOption("all");
        await filter(desktop, "active-filter").click();
        await saved(desktop);
        await refresh(phone);
        await expectFilters(phone, {active:false, items:"all", from:"", to:""});
        await phone.locator('#jobActivitySection [data-job-id="test-activity"]').waitFor();
        failSave = true;
        await filter(phone, "active-filter").click();
        await phone.locator("[data-job-filter-status].pref-error").waitFor();
        await expectFilters(phone, {active:false, items:"all", from:"", to:""});
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
