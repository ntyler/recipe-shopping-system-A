const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, recipe, publicUrl} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1700, height:940}, reducedMotion:"reduce"});
    page.setDefaultTimeout(48000);
    const errors = [], writes = [];
    const preview = page.locator("#recipePreviewPage");
    const ready = () => preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
    const button = (name, root=preview) => root.getByRole("button", {name, exact:true});
    const dialog = page.locator(".recipe-pdf-consent");
    const indicator = preview.locator('[data-pdf-state]');
    const toolbar = preview.locator('#recipePreviewOptions [data-preview-option=print_substitutes]');
    const footer = preview.locator('.recipe-preview-ingredients [data-preview-option=print_substitutes]');
    const expectSubstitutes = async checked => {
        assert.equal(await toolbar.isChecked(), checked);
        assert.equal(await footer.isChecked(), checked);
    };
    const status = async value => {
        await indicator.filter({hasText:value}).waitFor({timeout:6500}).catch(async err => {
            console.error('Status:',await indicator.textContent(),await indicator.getAttribute('title'));
            throw err;
        });
    };
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + "/" + name + ".png",animations:"disabled"});
    };
    const render = async (name, root) => {
        const next = page.waitForResponse(base + "/api/recipe_preview");
        await button(name,root).click();
        assert((await next).ok());
        await ready();
    };
    const compareAndPublish = async () => {
        const [popup] = await Promise.all([page.waitForEvent("popup"), button("Preview PDF").click()]);
        await popup.waitForURL(/^blob:/, {waitUntil:"commit"});
        await popup.close();
        await button("Update PDF").click();
        const req = page.waitForResponse(base + "/pdfs/publication/settings");
        await button("Save and publish",dialog).click();
        const res = await req;
        assert(res.ok(), await res.text());
        assert.equal((await res.json()).public_url,publicUrl);
        await button("Copy PDF Link").waitFor();
        await status('PDF up to date');
        assert(await button("Update PDF").isDisabled());
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.addInitScript(() => Object.defineProperty(navigator,"clipboard",{
            value:{writeText:async url => {window.copiedLink = url;}}
        }));
        page.on("pageerror", e => errors.push(e.message));
        page.on("console", m => { if (["warning","error"].includes(m.type())) errors.push(m.text()); });
        await page.context().route("**/*", async route => {
            const req = route.request(), {origin,pathname} = new URL(req.url());
            if (req.url() === publicUrl) return route.fulfill({response:await page.request.get(base + "/test-shared-pdf")});
            if (origin !== base || pathname === "/static/js/firebase-auth.js") return route.fulfill({body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (["/pdfs/publication/settings","/pdfs/publication","/api/recipe_preview/pdf","/api/recipe"].includes(pathname)
                    && req.method() !== "GET") writes.push(pathname);
            return route.continue();
        });
        await page.goto(base + "/recipe/edit?viewer_user_id=user-a&url=" + encodeURIComponent(recipe) + "#recipe-preview");
        await ready();
        assert.match(await page.title(), /Papas a la Huanca/);
        assert.match(page.url(), /#recipe-preview$/);
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(),0);
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await preview.locator('[data-preview-option="print_notes"]').check();
        await button("Update PDF").click();
        await dialog.waitFor();
        assert.match(await dialog.innerText(), /recipe notes, favorite status and star rating/);
        await shot("pdf-permission");
        await button("Cancel",dialog).click();
        await dialog.waitFor({state:"hidden"});
        assert.deepEqual(writes, []);
        await compareAndPublish();
        await page.reload();
        await ready();
        assert(await preview.locator('[data-preview-option="print_notes"]').isChecked());
        assert(await preview.locator('[data-preview-option="show_favorites_rating"]').isChecked());
        await status("PDF up to date");
        await render("2x");
        await status("PDF out of date");
        assert.match(await indicator.getAttribute("title"),/Serving size/);
        await preview.locator('[data-preview-option="print_notes"]').uncheck();
        await shot("after");
        await button("Copy PDF Link").click();
        await page.waitForFunction(() => window.copiedLink);
        assert.equal(await page.evaluate(() => window.copiedLink),publicUrl);
        assert.match(await preview.locator('#recipePreviewStatus').textContent(),/last published/);
        const [previous] = await Promise.all([page.waitForEvent("popup"), button("Open PDF").click()]);
        await previous.waitForURL(publicUrl,{waitUntil:"commit"});
        await previous.close();
        assert.deepEqual(writes, ["/api/recipe_preview/pdf","/pdfs/publication/settings"]);
        await compareAndPublish();
        await shot("pdf-saved");
        const broth = preview.locator(".recipe-preview-single").nth(1);
        const swap = broth.locator("summary");
        const task = broth.locator(".recipe-task-check");
        assert.equal(await task.count(), 1);
        assert.equal(await swap.getAttribute("aria-label"), "Swap chicken broth");
        assert.equal((await broth.innerText()).match(/4 cups chicken broth/g)?.length, 1);
        await task.check();
        await swap.press("Enter");
        await broth.getByText("Use vegetable broth", {exact:true}).waitFor();
        assert.equal(await swap.getAttribute("aria-expanded"), "true");
        await page.keyboard.press("Escape");
        await page.waitForFunction(() => !document.querySelector(".recipe-preview-single details[open]"));
        const swapTo = async (name) => {
            await swap.press("ArrowDown");
            const target = broth.getByRole("button", {name:"Use " + name, exact:true});
            await target.waitFor();
            const next = page.waitForResponse(base + "/api/recipe_preview");
            await page.keyboard.press("Space");
            assert((await next).ok());
            await ready();
            assert.equal(await swap.getAttribute("aria-expanded"), "false");
            assert(await swap.evaluate(el => el === document.activeElement));
            assert((await broth.innerText()).includes("4 cups " + name));
            assert(!await task.isChecked());
        };
        await swapTo("vegetable broth");
        await expectSubstitutes(false);
        await status("PDF out of date");
        assert.match(await indicator.getAttribute("title"),/Ingredient choices/);
        const historyAction = async action => {
            const control = preview.locator(`.recipe-preview-heading [data-recipe-history="${action}"]`);
            assert.match(await control.getAttribute("title"), /Swap ingredient/);
            await control.click();
            await page.waitForFunction(() => !integratedRecipePreview.historyBusy && !recipeEditHistory.busy);
            await ready();
        };
        await historyAction("undo");
        await status("PDF up to date");
        assert(await task.isChecked());
        await historyAction("redo");
        await expectSubstitutes(false);
        await status("PDF out of date");
        assert(!await task.isChecked());
        await swapTo("chicken broth");
        await status("PDF up to date");
        await button("Larger text").click();
        await status("PDF out of date");
        await button("Normal text").click();
        await status("PDF up to date");
        await page.reload();
        await ready();
        await status("PDF up to date");
        assert.equal(await button("2x").getAttribute("aria-pressed"),"true");
        await button("Copy PDF Link").click();
        await page.waitForFunction(() => window.copiedLink);
        assert.equal(await page.evaluate(() => window.copiedLink),publicUrl);
        for (let i=0; i<5; i++) {
            const [tab] = await Promise.all([page.waitForEvent("popup"), button("Open PDF").click()]);
            await tab.waitForURL(publicUrl,{waitUntil:"commit"});
            await tab.close();
        }
        assert.deepEqual(writes, ["/api/recipe_preview/pdf","/pdfs/publication/settings",
            "/api/recipe_preview/pdf","/pdfs/publication/settings"]);
        await expectSubstitutes(false);
        await toolbar.check();
        await expectSubstitutes(true);
        await status("PDF out of date");
        await footer.uncheck();
        await expectSubstitutes(false);
        await status("PDF up to date");
        await footer.check();
        await expectSubstitutes(true);
        await status("PDF out of date");
        assert.equal(writes.length, 4);
        await compareAndPublish();
        await page.reload();
        await ready();
        await expectSubstitutes(true);
        await toolbar.uncheck();
        await expectSubstitutes(false);
        await render("Quick Edit");
        await expectSubstitutes(false);
        await preview.locator('[data-preview-rating="3"]').click();
        await preview.locator('[data-preview-option="show_nutrition"]').uncheck();
        await button("Larger text").click();
        const save = page.waitForResponse(r => r.url() === base + "/api/recipe" && r.request().method() === "POST");
        await button("Update PDF").click();
        await button("Save and publish",dialog).click();
        const saved = await save;
        assert(saved.ok(),await saved.text());
        await button("Quick Edit").waitFor();
        await ready();
        await button("Copy PDF Link").waitFor();
        assert.deepEqual(writes.slice(6), ["/api/recipe","/pdfs/publication"]);
        await page.reload();
        await ready();
        await expectSubstitutes(false);
        assert(!await preview.locator('[data-preview-option="show_nutrition"]').isChecked());
        assert(!await preview.locator('[data-preview-option="print_notes"]').isChecked());
        assert.equal(await button("Larger text").getAttribute("aria-pressed"), "true");
        await status("PDF up to date");
        await shot("pdf-options-restored");
        await page.setViewportSize({width:390,height:844});
        await button("Preview Options").click();
        await button("Smaller text").click();
        await status("PDF out of date");
        assert(await button("Update PDF").isVisible());
        assert(await preview.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
        await shot("pdf-mobile");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("pdf-settings-failure");
        console.error(writes,errors,(await preview.innerText()).slice(0,650));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });
