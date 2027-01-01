const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1440,height:920}, reducedMotion:"reduce"});
        page.setDefaultTimeout(12000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => {
            if (["error","warning"].includes(msg.type())) errors.push(msg.text());
        });
        await page.context().addCookies([{...cookie,url:base}]);
        await page.context().route("**/*", route => {
            const {origin,pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript",body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await page.goto(base + "/#recipePdfs");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        const root = page.locator("#recipePdfs");
        await root.locator(".rp-card").first().waitFor();
        assert.match(page.url(), /#recipePdfs/);
        assert.ok(await page.title());
        await root.locator("[data-tools]").click();
        await root.locator('[data-sync="outdated"]').click();
        const dialog = root.locator("dialog[open]");
        const apply = dialog.getByRole("button", {name:/Regenerate selected/});
        await dialog.getByText(/Lemon Parmesan Orzo/).waitFor();
        assert.ok(await apply.isDisabled());
        await dialog.getByLabel("Select all outdated PDFs").check();
        assert.ok(await apply.isEnabled());
        for (const [width,height] of [[1440,920],[390,844]]) {
            await page.setViewportSize({width,height});
            assert.ok(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth + 2));
            if (screens) await page.screenshot({path:screens + "/scan-" + width + ".png",animations:"disabled"});
        }
        await apply.click();
        await root.locator("[data-progress-info]").filter({hasText:"1 synced · 0 failed"}).waitFor();
        process.stdout.write(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
