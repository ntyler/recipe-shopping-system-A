const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, archive, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1366, height:850}});
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [], edits = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", message => {
            if (["error","warning"].includes(message.type()) && !message.text().includes("409"))
                errors.push(message.text());
        });
        await page.route("**/*", route => {
            const request = route.request(), url = new URL(request.url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (request.method() === "PATCH") edits.push(request.postDataJSON());
            return route.continue();
        });
        const shot = async name => {
            if (screens) await page.screenshot({path:screens + "/rename-" + name + ".png"});
        };
        const root = page.locator("[data-exports]"), cards = root.locator(".ml-card");
        const card = title => cards.filter({hasText:title});
        const first = card("Evening Specials"), renamed = card("Weekend Dinner");
        const rename = first.getByRole("button", {name:/Rename PDF/});
        const dialog = root.getByRole("dialog", {name:"Rename PDF"});
        const name = dialog.getByRole("textbox", {name:"PDF name"});
        const save = dialog.getByRole("button", {name:"Save name"});
        const search = root.getByRole("searchbox");
        await page.goto(base + "/menus/exported-pdfs");
        assert.equal(page.url(), base + "/menus/exported-pdfs");
        assert.match(await page.title(), /Exported PDFs/);
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await root.getByLabel("Sort PDFs").selectOption("name");
        const href = await first.locator(".ml-link").getAttribute("href");
        await rename.click();
        assert.equal(await name.inputValue(), "Evening Specials");
        await name.fill("Weekend Dinner");
        await shot("dialog");
        for (const width of [320, 390]) {
            await page.setViewportSize({width, height:844});
            assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert.ok(await save.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        }
        await shot("mobile");
        await dialog.getByRole("button", {name:"Cancel"}).click();
        await rename.click();
        assert.equal(await name.inputValue(), "Evening Specials");
        await name.fill("  ");
        await save.click();
        await dialog.getByText(/Enter a PDF name/).waitFor();
        await page.keyboard.press("Escape");
        assert.equal(edits.length, 0);
        await page.setViewportSize({width:1366, height:850});
        await first.getByRole("checkbox").check();
        await card("Garden Brunch").getByRole("checkbox").check();
        await search.fill("Evening Specials");
        await rename.click();
        await name.fill("Winter_Supper_menu.pdf");
        await save.click();
        await dialog.getByText(/already exists/).waitFor();
        assert.equal(await name.inputValue(), "Winter_Supper_menu.pdf");
        await name.fill("Weekend Dinner.pdf");
        await name.press("Enter");
        await dialog.waitFor({state:"hidden"});
        await root.getByText(/Renamed to .*Weekend Dinner.pdf/).waitFor();
        assert.equal(edits.length, 2);
        assert.equal(await search.inputValue(), "");
        assert.deepEqual(await cards.locator("h3").allTextContents(),
            ["Garden Brunch", "Summer Lunch", "Weekend Dinner", "Winter Supper"]);
        assert.ok(await renamed.getByRole("checkbox", {name:/Weekend Dinner.pdf/}).isChecked());
        assert.equal(await renamed.locator(".ml-link").getAttribute("href"), href);
        await page.mouse.move(0, 0);
        await shot("library");
        const [zip] = await Promise.all([page.waitForEvent("download"), root.getByRole("button", {name:"Download ZIP"}).click()]);
        await zip.saveAs(archive);
        await page.reload();
        await renamed.locator(".ml-preview").waitFor();
        await search.fill("weekend");
        assert.equal(await cards.count(), 1);
        const [pdf] = await Promise.all([page.waitForEvent("download"), renamed.getByRole("link", {name:/Download Weekend Dinner/}).click()]);
        assert.equal(pdf.suggestedFilename(), "Weekend Dinner.pdf");
        await renamed.getByRole("button", {name:/Preview Weekend Dinner/}).click();
        await root.getByRole("dialog").locator('img[alt*="Page 1 of 2"]').first().waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
