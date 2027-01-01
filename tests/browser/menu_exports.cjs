const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport: {width: 1366, height: 850}});
        page.setDefaultTimeout(20000);
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [], diagnostics = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", message => {
            if (["warning","error"].includes(message.type())) diagnostics.push(message.text());
        });
        await page.route("**/*", route => {
            const url = new URL(route.request().url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript",body:""});
            if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        const root = page.locator("[data-exports]");
        const cards = root.locator(".ml-card");
        const lunch = cards.filter({hasText:"Summer Lunch"});
        const screenshot = async name => {
            if (screens) await page.screenshot({path: screens + "/" + name + ".png"});
        };
        await page.goto(base + "/menus");
        const menus = page.locator("[data-menus]");
        const source = menus.locator(".ml-card", {hasText:"Summer Lunch"});
        await source.locator(".ml-pdfs", {hasText:"3 PDFs"}).waitFor();
        await menus.getByRole("link", {name:"Exported PDFs"}).click();
        const evening = cards.filter({hasText:"Evening Specials"});
        const trash = evening.getByRole("button", {name:/Delete PDF/});
        const removal = root.getByRole("dialog", {name:"Permanently delete this PDF?"});
        const confirm = removal.getByRole("button", {name:"Delete PDF permanently"});
        await evening.locator(".ml-preview").waitFor();
        await lunch.locator(".ml-preview").waitFor();
        await cards.filter({hasText:"Winter Supper"}).locator(".ml-preview").waitFor();
        await screenshot("delete-library");
        await trash.click();
        await removal.getByText("Evening_menu.pdf").waitFor();
        assert.equal(await removal.getByRole("button", {name:"Cancel"}).evaluate(el => el === document.activeElement), true);
        await screenshot("delete-confirmation");
        await removal.getByRole("button", {name:"Cancel"}).click();
        assert.equal(await cards.count(), 3);
        await root.locator("[data-status]").selectOption("linked");
        assert.equal(await cards.count(), 2);
        await trash.click();
        await confirm.click();
        await evening.waitFor({state:"detached"});
        assert.equal(await cards.count(), 1);
        assert.equal(await root.locator("[data-status]").inputValue(), "linked");
        assert.equal(await lunch.isVisible(), true);
        await root.getByText("Clear filters").click();
        await page.reload();
        await lunch.locator(".ml-preview").waitFor();
        assert.equal(await cards.count(), 2);
        await root.getByRole("link", {name:"Menus", exact:true}).click();
        await source.locator(".ml-pdfs", {hasText:"2 PDFs"}).waitFor();
        await menus.locator(".ml-card", {hasText:"Summer Lunch"}).locator(".ml-more").click();
        await menus.getByRole("button", {name:"Delete permanently"}).click();
        await menus.getByText("PDFs stay in Menus → Exported PDFs").waitFor();
        await menus.getByRole("button", {name:"Delete menu permanently"}).click();
        await menus.locator(".ml-card", {hasText:"Summer Lunch"}).waitFor({state:"detached"});
        await screenshot("menus");
        await menus.getByRole("link", {name:"Exported PDFs"}).click();
        await root.getByRole("heading", {name:/Exported PDFs/}).waitFor();
        assert.equal(page.url(), base + "/menus/exported-pdfs");
        assert.match(await page.title(), /Exported PDFs/);
        await root.locator('.menu-stream[aria-busy="false"]').waitFor();
        await lunch.locator(".ml-preview").waitFor();
        await cards.filter({hasText:"Winter Supper"}).locator(".ml-preview").waitFor();
        assert.equal(await cards.count(), 2);
        assert.equal(await lunch.locator(".ml-unlinked").isVisible(), true);
        await screenshot("desktop");
        await root.locator("[data-status]").selectOption("linked");
        await root.getByText("No matching PDFs.").waitFor();
        await root.getByText("Clear filters").click();
        await root.locator("[data-order]").selectOption("name");
        assert.equal(await cards.first().locator("h3").innerText(), "Summer Lunch");
        await root.getByRole("searchbox").fill("Test Cafe");
        assert.equal(await cards.count(), 1);
        await lunch.locator(".ml-preview").click();
        const viewer = root.getByRole("dialog");
        await viewer.getByRole("link", {name:"Download PDF"}).first().waitFor();
        assert.equal(await viewer.getByRole("link", {name:"Open PDF in new tab"}).getAttribute("href"),
            await lunch.locator(".ml-link").getAttribute("href"));
        assert.equal(await viewer.getByRole("link", {name:"Edit menu"}).count(), 0);
        await viewer.locator('[data-go="next"]').click();
        await viewer.locator('img[alt*="Page 2 of 2"]').first().waitFor();
        await screenshot("viewer");
        await viewer.getByRole("button", {name:"Close preview"}).click();
        const download = page.waitForEvent("download");
        await lunch.locator(".ml-download").click();
        assert.equal((await download).suggestedFilename(), "Summer_Lunch_menu.pdf");
        await root.getByRole("searchbox").fill("");
        for (const width of [320,390]) {
            await page.setViewportSize({width, height:844});
            await lunch.locator(".ml-preview").waitFor();
            assert.ok(await root.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert.ok(await lunch.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        }
        await screenshot("mobile");
        await lunch.locator(".ml-delete-pdf").click();
        await removal.getByText("Summer_Lunch_menu.pdf").waitFor();
        await screenshot("delete-mobile");
        await page.keyboard.press("Escape");
        await removal.waitFor({state:"hidden"});
        await lunch.locator(".ml-delete-pdf").click();
        await confirm.click();
        await lunch.waitFor({state:"detached"});
        assert.equal(await cards.count(), 1);
        await cards.locator(".ml-delete-pdf").click();
        await confirm.click();
        await root.getByText(/No exported PDFs yet/).waitFor();
        assert.equal(await cards.count(), 0);
        await root.getByRole("link", {name:"Menus", exact:true}).click();
        await menus.getByRole("link", {name:"Exported PDFs"}).waitFor();
        console.log(JSON.stringify({errors, diagnostics}));
    } finally {
        await browser.close();
    }
})();
