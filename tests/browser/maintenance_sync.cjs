const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [], operations = [];
    let failSave = false;
    const panel = page => page.locator("#adminSupportSection");
    const view = (page, name) => panel(page).locator("[data-tool=" + name + "]").waitFor();
    const select = (page, name) => panel(page).locator(".um-tabs [data-open-tool=" + name + "]").click();
    const saved = page => panel(page).getByText("Maintenance view saved to your account.", {exact:true}).waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const open = async width => {
        const page = await browser.newPage({viewport:{width,height:980}, reducedMotion:"reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/account/preferences" && req.method() === "POST") {
                writes.push(req.postDataJSON().changes);
                if (failSave) return route.fulfill({status:503, json:{error:"Save failed."}});
                return route.continue();
            }
            if (pathname === "/pdfs/cloudflare_unlinked") {
                operations.push("scan");
                return route.fulfill({json:{ok:true, unlinked_pdf_count:1, total_cloudflare_pdfs:2,
                    unlinked_pdfs:[{filename:"sample.pdf", object_key:"recipe-pdfs/sample.pdf"}]}});
            }
            if (req.method() !== "GET") {
                if (pathname === "/account/admin-support/preview-guest-cleanup") {
                    operations.push("preview");
                    return route.continue();
                }
                if (/admin-support|cloudflare|test-local/.test(pathname)) operations.push(pathname);
                return route.fulfill({json:{ok:true}});
            }
            return route.continue();
        });
        await page.goto(base + "/start-guests");
        await view(page, "overview");
        return page;
    };
    try {
        const desktop = await open(1440), phone = await open(390);
        assert.deepEqual(writes, []);
        await panel(desktop).locator(".um-summary [data-open-tool=pdf]").click();
        await saved(desktop);
        await refresh(phone);
        await view(phone, "pdf");
        assert.deepEqual(operations, []);
        await panel(phone).getByRole("button", {name:"Check Unlinked PDFs", exact:true}).click();
        const selected = panel(phone).locator("[data-cloudflare-unlinked-pdf-select-all]");
        await selected.check();
        await panel(phone).locator("[data-refresh]:enabled").waitFor();
        await select(desktop, "images");
        await saved(desktop);
        await refresh(phone);
        await panel(phone).getByText(/next visit/).waitFor();
        assert.ok(await selected.isChecked());
        await view(phone, "pdf");
        await phone.reload();
        await view(phone, "images");
        assert.equal(await selected.count(), 0);
        await select(phone, "guests");
        await saved(phone);
        await refresh(desktop);
        await view(desktop, "guests");
        const expired = panel(desktop).locator("[data-guest-group=expired]");
        await expired.locator("[data-guest-preview]").click();
        await expired.locator("[name=approval]").fill("Private draft");
        await select(phone, "log");
        await saved(phone);
        await refresh(desktop);
        await panel(desktop).getByText(/next visit/).waitFor();
        await view(desktop, "guests");
        assert.equal(await expired.locator("[name=approval]").inputValue(), "Private draft");
        assert.ok(await expired.locator("[type=submit]").isDisabled());
        assert.equal(await panel(phone).locator("[data-guest-group=expired] [name=approval]").inputValue(), "");
        for (const page of [desktop, phone]) {
            assert.ok(await panel(page).evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            if (screens) await panel(page).locator(".um-tabs").screenshot({
                path:screens + "/maintenance-sync-" + page.viewportSize().width + ".png",
            });
        }
        const revisit = async () => {
            await desktop.locator("[data-settings-nav-button][data-settings-section=profile]").click();
            await desktop.locator("[data-settings-nav-button][data-settings-section=admin-support]").click();
        };
        await revisit();
        await view(desktop, "log");
        assert.ok(await panel(desktop).getByText(/next visit/).isHidden());
        await panel(desktop).locator("[data-refresh]").click();
        await panel(desktop).locator("[data-refresh]:enabled").waitFor();
        await view(desktop, "log");
        await panel(desktop).locator("[data-tool=log] summary").first().click();
        await select(phone, "overview");
        await saved(phone);
        await refresh(desktop);
        await panel(desktop).getByText(/next visit/).waitFor();
        await panel(desktop).locator("[data-tool=log] details[open]").waitFor();
        await revisit();
        await view(desktop, "overview");
        assert.deepEqual(writes, ["pdf","images","guests","log","overview"].map(maintenance_tool => ({maintenance_tool})));
        failSave = true;
        await select(desktop, "images");
        await panel(desktop).locator(".pref-error").waitFor();
        await view(desktop, "overview");
        assert.deepEqual(operations, ["scan","preview"]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
