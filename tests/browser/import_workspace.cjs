const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const cookie = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({
        viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true, reducedMotion: "reduce"
    });
    page.setDefaultTimeout(6500);
    page.setDefaultNavigationTimeout(30000);
    const errors = [];
    const uploads = [];
    const assets = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["error", "warning"].includes(message.type())) errors.push(message.text());
    });
    await page.context().addCookies([{...cookie, url: base}]);
    const intercept = route => {
        const request = route.request();
        const {origin, pathname} = new URL(request.url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
        if (pathname.includes("/import-workspace.")) assets.push(pathname);
        if (pathname.startsWith("/api/jobs/") && request.method() === "POST") {
            uploads.push({pathname, body: request.postDataBuffer().toString()});
            return route.fulfill({json: {ok: false, error: "Test import stopped before processing"}});
        }
        return route.continue();
    };
    await page.route("**/*", intercept);
    const panels = page.locator([
        ".im-page:visible",
        ".im-page:visible :is(.im-create-card,.im-grid,.im-method,.im-panel,.im-result,.im-preview,.im-progress-choice):visible",
        "#importSourceSheet[open]",
        "#extractProgressModalBackdrop [role=dialog]:visible",
        "#recipeFileLoadingOverlay [role=dialog]:visible",
    ].join(", "));
    const shot = async name => {
        const overflow = await panels
            .evaluateAll(nodes => nodes.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.id || el.className));
        assert.deepEqual(overflow, [], name + " horizontal overflow: " + overflow.join(", "));
        if (process.env.RULES_QA) await page.screenshot({path: process.env.RULES_QA + "/" + name + ".png"});
    };
    const home = page.locator("#importPage");
    const create = home.getByRole("button", {name:"Start New Import", exact:true});
    const picker = page.getByRole("dialog", {name:"Start New Import"});
    const flow = page.locator(".im-flow:visible");
    const back = () => flow.locator(".im-back").click();
    const open = async id => {
        await home.locator("a[href='#" + id + "']").click();
        await page.locator("#" + id).waitFor();
    };

    try {
        await page.goto(base + "/");
        assert.equal(assets.length, 0);
        await page.locator(".app-toolbar-primary[aria-label=Import]").click();
        await home.locator(".im-result").first().waitFor();
        assert.equal(await home.locator(".im-result").count(), 5);
        assert.equal(await home.locator(".im-method").count(), 6);
        assert.ok(await create.locator("svg").isVisible());
        const hideBadges = home.getByRole("checkbox", {name: "Hide AI-Inferred Recipe badges"});
        const badges = home.locator(".im-inferred:visible");
        assert.equal(await hideBadges.count(), 0);
        assert.equal(await badges.count(), 0);
        assert.equal(await home.locator(".im-label small:visible").count(), 2);
        assert.ok(page.url().endsWith("#importPage"));
        assert.ok(await page.title());
        for (const theme of ["light", "dark"]) {
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode), theme);
            for (const [width, height] of [[320,680], [375,812], [390,844], [393,852], [430,932], [768,1024], [1100,800], [1220,800], [1440,900], [1920,1080]]) {
                await page.setViewportSize({width, height});
                await shot("import-" + width + "-" + theme);
                assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth), String(width));
                assert.ok(await home.locator(".im-method").evaluateAll(rows => rows.every(el => el.getBoundingClientRect().height >= 44)));
            }
        }
        await create.press("Enter");
        await picker.waitFor();
        const targets = root => root.locator(".im-method").evaluateAll(links => links.map(link => link.hash));
        assert.deepEqual(await targets(picker), await targets(home));
        await shot("import-picker-desktop");
        await page.keyboard.press("Escape");
        assert.ok(await create.evaluate(el => el === document.activeElement));
        assert.equal(uploads.length, 0);
        await create.click();
        await picker.getByRole("button", {name:"Close import options"}).click();
        await home.locator(".im-tips summary").press("Enter");
        await home.getByRole("link", {name:"Help & Support"}).waitFor();
        await shot("import-tips");
        await home.locator(".im-tips summary").press("Enter");
        for (const row of [home.locator(".im-method").first(), home.locator(".im-result").first()]) {
            await row.focus();
            assert.ok(await row.evaluate(el => {
                const style = getComputedStyle(el);
                return el.matches(":focus-visible") && style.outlineStyle !== "none" && parseFloat(style.outlineOffset) < 0;
            }), "Keyboard focus must stay visible inside the clipped panel");
        }
        await page.setViewportSize({width:390, height:844});
        await create.click();
        await shot("import-picker-mobile");
        await picker.getByRole("link", {name:"Website URL"}).click();
        await page.locator("#recipeUrlsPage").waitFor();
        assert.ok(await picker.isHidden());
        assert.equal(uploads.length, 0);
        const field = flow.locator("textarea");
        const start = flow.locator("[data-import-start]");
        const submitMenu = async () => {
            await flow.locator("[data-import-progress]").selectOption("watch");
            // The mock job stops before processing. Only accept the expected menu estimate.
            page.once("dialog", dialog => dialog.type() === "confirm" && dialog.message().includes("AI allowance")
                ? dialog.accept() : dialog.dismiss());
            await start.click();
        };
        await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {
            configurable:true, value:{readText:async () => "https://example.com/main"}
        }));
        await flow.locator("[data-import-paste]").click();
        assert.equal(await field.inputValue(), "https://example.com/main");
        await page.context().setOffline(true);
        await start.click();
        assert.match(await flow.innerText(), /Reconnect/);
        assert.equal(uploads.length, 0);
        await page.context().setOffline(false);
        await field.fill("https://example.com/main\nwrong link");
        assert.ok(await start.isDisabled());
        assert.match(await flow.innerText(), /line 2/);
        await shot("invalid-links");
        await field.fill("https://example.com/main\nhttps://example.com/main\nhttps://example.com/other");
        assert.match(await flow.innerText(), /duplicate skipped/);
        await shot("website");
        await flow.locator(".recipe-import-cookbook-select").click();
        await shot("destination");
        await page.locator('[data-import-cookbook-option][data-cookbook-id="test"]').first().click();
        await start.click();
        await page.locator("#extractSummary", {hasText:"Test import stopped before processing"}).waitFor();
        assert.equal(uploads.length, 1);
        await shot("link-progress");
        assert.deepEqual(JSON.parse(uploads[0].body).urls, ["https://example.com/main", "https://example.com/other"]);
        assert.equal(JSON.parse(uploads[0].body).cookbook_id, "test");
        const hideUrls = async () => {
            await page.locator("#extractProgressModalBackdrop button[onclick*='hideExtractProgressModal']:visible").first().click();
            assert(await start.evaluate(el => el === document.activeElement));
        };
        await hideUrls();
        await back();
        const photo = {name:"sample.png", mimeType:"image/png",
            buffer:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l9sAAAAASUVORK5CYII=", "base64")};
        const doc = {name:"soup.txt", mimeType:"text/plain", buffer:Buffer.from("Soup recipe")};
        async function choose(selector, file, source) {
            const waiting = page.waitForEvent("filechooser");
            await flow.locator(selector).click();
            if (source) await page.locator('[data-file-source="' + source + '"]').click();
            const chooser = await waiting;
            assert.equal(await chooser.element().getAttribute("capture"), source === "camera" ? "environment" : null);
            if (file) await chooser.setFiles(file);
        }
        for (const [id, file, source, uploadMode] of [
            ["scanRecipePage", photo, "camera", "read_text"], ["generateImagePage", photo, "photos", "vision"],
            ["importDocumentPage", doc, null, "read_text"], ["menuDocumentPage", doc, "files", "read_text"]
        ]) {
            const before = uploads.length;
            await open(id);
            if (id === "scanRecipePage") {
                await shot("scan-empty");
                await flow.locator("[data-import-choose]").click();
                await shot("sources");
                await page.keyboard.press("Escape");
                await page.waitForSelector("#importSourceSheet", {state:"hidden"});
                assert.equal(await page.locator("dialog[open]").count(), 0);
                await choose("[data-import-choose]", doc, "files");
                assert.ok(await start.isDisabled());
            }
            await choose("[data-import-choose]", file, source);
            await flow.locator("[data-file-name]", {hasText:file.name}).waitFor();
            if (file === photo) await flow.locator(".im-preview img").waitFor();
            await shot(id);
            await choose("[data-import-replace]", null, source);
            assert.equal(await flow.locator("[data-file-name]").textContent(), file.name);
            await flow.locator("[data-import-remove]").click();
            assert.ok(await start.isDisabled());
            await choose("[data-import-choose]", file, source);
            assert.equal(uploads.length, before);
            if (id === "menuDocumentPage") await submitMenu();
            else await start.click();
            await page.locator("#recipeFileLoadingOverlay .recipe-qty-progress-close").waitFor();
            await page.waitForFunction(() => !document.querySelector(".im-flow[aria-busy=true]"));
            if (id === "scanRecipePage") await shot("file-progress");
            assert.equal(uploads.length, before + 1);
            const {pathname, body} = uploads[before];
            assert.equal(pathname, "/api/jobs/doc-photo-import");
            assert.ok(body.includes('filename="' + file.name + '"'));
            assert.ok(body.includes('name="upload_mode"\r\n\r\n' + uploadMode));
            assert.ok(body.includes('name="cookbook_id"\r\n\r\ntest'));
            assert.ok(body.includes('name="import_mode"\r\n\r\n' + (id === "menuDocumentPage" ? "menu_extract" : "recipe")));
            await page.locator("#recipeFileLoadingOverlay .recipe-qty-progress-close").click();
            assert(await start.evaluate(el => el === document.activeElement));
            await back();
        }
        await create.click();
        await picker.getByRole("link", {name:"Restaurant Website"}).click();
        await page.locator("#menuUrlPage").waitFor();
        assert.ok(await picker.isHidden());
        await field.fill("https://example.com/menu");
        const suggest = flow.getByRole("button", {name:"Use Pisco Mar"});
        await suggest.waitFor();
        await field.fill("https://example.com/menu\nhttps://other.example.com/menu");
        assert.ok(await suggest.isHidden());
        await field.fill("https://example.com/menu");
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/restaurant-import.png",
        });
        await suggest.click();
        await flow.getByRole("button", {name:"Link to cookbook"}).click();
        await flow.getByRole("button", {name:"Link to cookbook"}).waitFor({state:"hidden"});
        await flow.locator("#imRestaurantValue", {hasText:"Pisco Mar"}).waitFor();
        await flow.locator(".cb-restaurant-field > button").click();
        await flow.getByRole("radio", {name:/Pisco Mar/}).waitFor();
        await flow.getByRole("searchbox", {name:/Search by restaurant/}).press("Escape");
        const menuRequest = page.waitForRequest("**/api/jobs/menu-import");
        await submitMenu();
        await menuRequest;
        await page.locator("#extractSummary", {hasText:"Test import stopped before processing"}).waitFor();
        assert.equal(uploads.at(-1).pathname, "/api/jobs/menu-import");
        await hideUrls();
        await back();
        await page.locator('.app-mobile-bottom-nav').getByRole('button', {name:'Open all navigation'}).click();
        await page.locator('#appMobileNavigationDrawer [data-app-page-target="cookbooksPage"]').click();
        await page.locator(".cb-card .cb-restaurant", {hasText:"Pisco Mar"}).waitFor();
        await page.locator("#mobileCookbooks [data-cb=import]").click();
        await home.waitFor();
        await open("recipeUrlsPage");
        assert.equal(await flow.locator("[data-import-cookbook-name]").textContent(), "pisco-mar");
        await back();
        assert.equal(assets.length, 2);
        await home.locator(".im-history").scrollIntoViewIfNeeded();
        await shot("recent");
        await page.evaluate(() => setRecipeBadgesHidden(false));
        assert.equal(await badges.count(), 2);
        assert.equal(await home.locator("[data-status]:visible").count(), 5);
        await page.reload();
        await badges.first().waitFor();
        assert.equal(await badges.count(), 2);
        await home.locator(".im-history").scrollIntoViewIfNeeded();
        await shot("recent-with-badges");
        await home.locator(".im-result").first().click();
        await page.waitForURL("**/recipe/edit?**#recipe-preview");
        assert.equal(new URL(page.url()).searchParams.get("url"), "https://example.com/dish0");
        assert.equal(new URL(page.url()).hash, "#recipe-preview");
        const desktop = await browser.newPage({viewport: {width:1440, height:900}});
        desktop.setDefaultTimeout(8000);
        desktop.setDefaultNavigationTimeout(30000);
        desktop.on("pageerror", error => errors.push(error.message));
        await desktop.route("**/*", intercept);
        await desktop.context().addCookies([{...cookie, url:base}]);
        await desktop.goto(base + "/#generateImagePage");
        await desktop.locator("#generateImagePage [data-import-choose]").waitFor();
        if (process.env.RULES_QA) await desktop.screenshot({path: process.env.RULES_QA + "/desktop-photo.png"});
        const chooser = desktop.waitForEvent("filechooser");
        await desktop.locator("#generateImagePage [data-import-choose]").click();
        await (await chooser).setFiles(photo);
        await desktop.locator("#generateImagePage .im-preview img").waitFor();
        if (process.env.RULES_QA) await desktop.screenshot({path: process.env.RULES_QA + "/desktop-preview.png"});
        assert.equal(await desktop.locator("dialog[open]").count(), 0);
        assert.equal(uploads.length, 6);
        process.stdout.write(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        console.error(errors, page.url());
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
