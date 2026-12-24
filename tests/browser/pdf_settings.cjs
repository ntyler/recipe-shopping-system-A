const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, recipe, publicUrl} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1700, height:940}, reducedMotion:"reduce"});
    page.setDefaultTimeout(24000);
    const errors = [], writes = [];
    const preview = page.locator("#recipePreviewPage");
    const ready = () => preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
    const button = (name, root=preview) => root.getByRole("button", {name, exact:true});
    const dialog = page.locator(".recipe-pdf-consent");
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
        await button("Save PDF settings").click();
        const req = page.waitForResponse(base + "/pdfs/publication/settings");
        await button("Save and publish",dialog).click();
        const res = await req;
        assert(res.ok(), await res.text());
        assert.equal((await res.json()).public_url,publicUrl);
        await button("Copy PDF Link").waitFor();
        await button("Save PDF settings").waitFor({state:"hidden"});
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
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
        await button("Save PDF settings").click();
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
        for (let i=0; i<5; i++) {
            const [tab] = await Promise.all([page.waitForEvent("popup"), button("Open PDF").click()]);
            await tab.waitForURL(publicUrl,{waitUntil:"commit"});
            await tab.close();
        }
        assert.deepEqual(writes, ["/api/recipe_preview/pdf","/pdfs/publication/settings"]);
        await preview.locator('[data-preview-option="print_notes"]').uncheck();
        await compareAndPublish();
        await shot("pdf-saved");
        await render("Quick Edit");
        await preview.locator('[data-preview-option="show_nutrition"]').uncheck();
        await button("Larger text").click();
        const save = page.waitForResponse(r => r.url() === base + "/api/recipe" && r.request().method() === "POST");
        await button("Save Changes").click();
        const saved = await save;
        assert(saved.ok(),await saved.text());
        await button("Quick Edit").waitFor();
        await ready();
        await button("Copy PDF Link").waitFor();
        assert.deepEqual(writes.slice(4), ["/api/recipe","/pdfs/publication"]);
        await page.reload();
        await ready();
        assert(!await preview.locator('[data-preview-option="show_nutrition"]').isChecked());
        assert(!await preview.locator('[data-preview-option="print_notes"]').isChecked());
        assert.equal(await button("Larger text").getAttribute("aria-pressed"), "true");
        assert(!await button("Save PDF settings").isVisible());
        await shot("pdf-options-restored");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("pdf-settings-failure");
        console.error(writes,errors,(await preview.innerText()).slice(0,650));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });
