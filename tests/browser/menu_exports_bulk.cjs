const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, archive, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1366, height:850}});
        page.setDefaultTimeout(30000);
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [], requests = [];
        let rejectNext = false, unreadable = 0, downloads = 0;
        page.on("download", () => downloads++);
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => {
            if (["warning","error"].includes(msg.type()) && !msg.text().includes("409")) errors.push(msg.text());
        });
        await page.route("**/*", route => {
            const request = route.request(), url = new URL(request.url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript",body:""});
            if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (unreadable && url.pathname.startsWith("/menus/exported-pdfs/") &&
                    url.searchParams.has("download") && --unreadable === 0) {
                return route.fulfill({contentType:"application/pdf", body:"Invalid PDF"});
            }
            if (request.method() === "DELETE") {
                assert.ok(url.pathname.startsWith("/api/menu-exports/"));
                assert.equal(request.postDataJSON().confirmed, true);
                assert.ok(request.postDataJSON().revision);
                requests.push(url.pathname);
                if (rejectNext) {
                    rejectNext = false;
                    return route.fulfill({status:409, json:{error:"This PDF changed. Refresh the library."}});
                }
            }
            return route.continue();
        });
        const shot = async name => {
            if (screens) await page.screenshot({path:screens + "/bulk-" + name + ".png"});
        };
        const root = page.locator("[data-exports]"), cards = root.locator(".ml-card");
        const card = title => cards.filter({hasText:title});
        const check = title => card(title).getByRole("checkbox");
        const all = root.locator("[data-select-exports]"), remove = root.getByRole("button", {name:"Delete selected"});
        const zip = root.getByRole("button", {name:"Download ZIP"});
        const dialog = root.getByRole("dialog"), cancel = dialog.getByRole("button", {name:"Cancel"});
        const confirm = dialog.getByRole("button", {name:"Delete 2 PDFs permanently"});
        const search = root.getByRole("searchbox");
        await page.goto(base + "/menus/exported-pdfs");
        await check("Winter Supper").waitFor();
        assert.equal(page.url(), base + "/menus/exported-pdfs");
        assert.match(await page.title(), /Exported PDFs/);
        assert.ok(await zip.isDisabled());
        assert.ok(await remove.isDisabled());
        assert.equal(await cards.count(), 4);
        await search.fill("Test Cafe");
        assert.equal(await cards.count(), 2);
        await all.check();
        assert.equal(await root.locator(".ml-export-check input:checked").count(), 2);
        await search.fill("");
        assert.equal(await all.evaluate(box => box.indeterminate), true);
        assert.ok(!await check("Winter Supper").isChecked());
        await root.getByRole("button", {name:"Clear selection"}).click();
        assert.ok(await remove.isDisabled());
        await check("Evening Specials").check();
        await check("Winter Supper").check();
        await root.locator("[data-order]").selectOption("name");
        await root.getByText("2 selected", {exact:true}).waitFor();
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await shot("selection");
        await remove.click();
        await confirm.waitFor();
        assert.equal(await dialog.locator("li").count(), 2);
        await dialog.getByText("Evening_menu.pdf").waitFor();
        await dialog.getByText("Winter_Supper_menu.pdf").waitFor();
        await shot("confirmation");
        await cancel.click();
        assert.equal(requests.length, 0);
        // Download across menus and include an unlinked file, even when filtered out.
        await check("Garden Brunch").check();
        await search.fill("Evening");
        await root.getByText("3 selected · 2 hidden by filters").waitFor();
        unreadable = 2;
        await zip.click();
        await root.getByText(/Couldn’t download.*Winter_Supper_menu.pdf/).waitFor();
        assert.equal(downloads, 0);
        const [download] = await Promise.all([page.waitForEvent("download"), zip.click()]);
        assert.equal(download.suggestedFilename(), "AI-Pantry-Exported-PDFs.zip");
        await download.saveAs(archive);
        await root.getByText("ZIP download started for 3 PDFs.").waitFor();
        assert.equal(downloads, 1);
        assert.equal(requests.length, 0);
        await search.fill("");
        assert.equal(await cards.count(), 4);
        assert.equal(await root.locator(".ml-export-check input:checked").count(), 3);
        await zip.hover();
        assert.ok(await zip.evaluate(el => getComputedStyle(el).color !== getComputedStyle(el).backgroundColor));
        await shot("zip");
        await check("Garden Brunch").uncheck();
        await search.fill("Evening");
        await root.getByText("2 selected · 1 hidden by filters").waitFor();
        await remove.click();
        await dialog.getByText(/1 selection is hidden by filters/).waitFor();
        await page.keyboard.press("Escape");
        assert.equal(requests.length, 0);
        await search.fill("");
        for (const width of [320,390]) {
            await page.setViewportSize({width,height:844});
            assert.ok(await root.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            const lines = await root.locator("[data-selected-count]").evaluate(el => {
                const range = document.createRange();
                range.selectNodeContents(el);
                return range.getClientRects().length;
            });
            assert.equal(lines, 1, "Selection count should fit on one line");
            assert.ok(await check("Winter Supper").isChecked());
            assert.ok(await zip.isEnabled());
            assert.ok(await zip.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        }
        await shot("mobile");
        await remove.click();
        await confirm.waitFor();
        await shot("mobile-confirmation");
        await confirm.click();
        await dialog.waitFor({state:"hidden"});
        assert.equal(new Set(requests).size, 2);
        assert.equal(await cards.count(), 2);
        await page.reload();
        await check("Summer Lunch").waitFor();
        assert.equal(await cards.count(), 2);
        assert.ok(await check("Garden Brunch").isVisible());
        assert.ok(await remove.isDisabled());
        await all.check();
        await remove.click();
        rejectNext = true;
        await confirm.click();
        await dialog.getByText(/This PDF changed/).waitFor();
        await dialog.getByText(/Deleted 1 of 2 PDFs/).waitFor();
        assert.equal(await cards.count(), 1);
        assert.equal(await dialog.locator("li").count(), 1);
        assert.ok(await cards.getByRole("checkbox").isChecked());
        await dialog.getByRole("button", {name:"Delete PDF permanently"}).click();
        await root.getByText(/No exported PDFs yet/).waitFor();
        assert.equal(requests.length, 5);
        assert.equal(requests[4], requests[2]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
