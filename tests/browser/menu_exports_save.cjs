const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1366, height:850}});
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [], posts = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", message => {
            if (["error","warning"].includes(message.type()) && !message.text().includes("409")) {
                errors.push(message.text());
            }
        });
        page.on("download", () => errors.push("Saving must not start a download"));
        await page.route("**/*", route => {
            const request = route.request(), url = new URL(request.url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (url.pathname === "/api/menu-exports" && request.method() === "POST") {
                posts.push(request.postDataJSON());
            }
            return route.continue();
        });
        const shot = async name => {
            if (screens) await page.screenshot({path:screens + "/save-merge-" + name + ".png"});
        };
        const root = page.locator("[data-exports]"), cards = root.locator(".ml-card");
        const card = title => cards.filter({hasText:title});
        const merge = root.getByRole("button", {name:"Merge PDFs", exact:true});
        const dialog = root.getByRole("dialog");
        const name = dialog.getByRole("textbox", {name:"Name in library"});
        const save = dialog.getByRole("button", {name:"Save to library"});
        const search = root.getByRole("searchbox");
        await page.goto(base + "/menus/exported-pdfs");
        assert.equal(page.url(), base + "/menus/exported-pdfs");
        assert.match(await page.title(), /Exported PDFs/);
        await cards.locator(".ml-preview:visible").nth(2).waitFor();
        for (const title of ["Evening Specials", "Garden Brunch", "Winter Supper"])
            await card(title).getByRole("checkbox").check();
        await merge.click();
        await name.fill("   ");
        await save.click();
        await dialog.getByText(/Enter a PDF name/).waitFor();
        await dialog.getByRole("button", {name:"Cancel"}).click();
        assert.equal(posts.length, 0);
        await merge.click();
        await dialog.getByRole("button", {name:/Move up.*Garden Brunch/}).click();
        await name.fill("Weekend Menus");
        await shot("desktop");
        for (const width of [320, 390]) {
            await page.setViewportSize({width, height:844});
            assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert.ok(await save.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        }
        await shot("mobile");
        await name.fill("Winter_Supper_menu.pdf");
        await save.click();
        await dialog.getByText(/already exists/).waitFor();
        assert.equal(await name.inputValue(), "Winter_Supper_menu.pdf");
        assert.deepEqual(await dialog.locator("li strong").allTextContents(),
            ["Garden Brunch", "Evening Specials", "Winter Supper"]);
        await name.fill("Weekend Menus.pdf");
        await save.click();
        await dialog.waitFor({state:"hidden"});
        await root.getByText(/Saved .*Weekend Menus.pdf.*6 pages/).waitFor();
        const saved = card("Weekend Menus");
        await saved.getByText("6 pages").waitFor();
        assert.equal(await cards.count(), 4);
        assert.equal(await root.locator(".ml-export-check input:checked").count(), 0);
        assert.equal(await saved.locator(".ml-link").getAttribute("href"),
            await root.getByRole("link", {name:"Open PDF", exact:true}).getAttribute("href"));
        assert.equal(posts.length, 2);
        assert.deepEqual(posts[0].sources, posts[1].sources);
        await page.setViewportSize({width:1366, height:850});
        await shot("library");
        await page.reload();
        await saved.locator(".ml-preview").waitFor();
        await search.fill("Weekend");
        assert.equal(await cards.count(), 1);
        await saved.locator(".ml-preview").click();
        await dialog.locator('img[alt*="Page 1 of 6"]').first().waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
