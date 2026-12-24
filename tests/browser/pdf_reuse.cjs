const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, recipe, publicUrl} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1600,height:940}, reducedMotion:"reduce"});
    page.setDefaultTimeout(30000);
    const errors = [], writes = [], lookups = [];
    const preview = page.locator("#recipePreviewPage");
    const ready = () => preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
    const button = (name, root=preview) => root.getByRole("button",{name,exact:true});
    const menu = preview.getByRole("menu",{name:"Recipe PDF"});
    const item = name => menu.getByRole("menuitem",{name,exact:true});
    const toggle = button("PDF actions");
    const render = async (name,root) => {
        const next = page.waitForResponse(base + "/api/recipe_preview");
        await button(name,root).click();
        assert((await next).ok());
        await ready();
    };
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + "/" + name + ".png",animations:"disabled"});
    };
    const open = async (trigger=button("Open PDF"), reuse=true) => {
        const [popup] = await Promise.all([page.waitForEvent("popup"),trigger.click()]);
        await popup.waitForURL(publicUrl,{waitUntil:"commit"});
        await popup.close();
        if (reuse) assert(!await preview.locator(".recipe-pdf-status button").count());
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        page.on("pageerror", e => errors.push(e.message));
        page.on("console", m => { if (["warning","error"].includes(m.type())) errors.push(m.text()); });
        await page.context().route("**/*", async route => {
            const req = route.request(), {origin,pathname} = new URL(req.url());
            if (req.url() === publicUrl) return route.fulfill({response:await page.request.get(base + "/test-corn-pdf")});
            if (origin !== base || pathname === "/static/js/firebase-auth.js") return route.fulfill({body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/pdfs/publication/link") lookups.push(req.postDataJSON());
            if (["/pdfs/publication","/pdfs/publication/settings","/api/recipe_preview/pdf","/api/jobs/create-recipe-pdf","/api/recipe"].includes(pathname)
                    && req.method() !== "GET") writes.push(pathname);
            return route.continue();
        });
        await page.goto(base + "/recipe/edit?viewer_user_id=user-a&url=" + encodeURIComponent(recipe) + "#recipe-preview");
        await ready();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        assert.match(await page.title(),/Corn Spoon Bread/);
        assert.match(page.url(),/#recipe-preview$/);
        assert.match(await preview.innerText(),/yellow cornmeal/);
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal").count(),0);
        // The existing PDF predates personal-field consent. Match its private settings.
        await preview.locator('[data-preview-option="show_favorites_rating"]').uncheck();
        await button("Open PDF").waitFor();
        for (let n=0; n<5; n++) await open();
        assert.deepEqual(lookups,Array(5).fill({url:recipe}));
        assert.deepEqual(writes,[]);
        await shot("corn-five-opens");
        await render("Quick Edit");
        const ingredient = preview.locator('[data-quick-kind="ingredient"]').first();
        await button("Edit ingredient",ingredient).click();
        const dialog = page.locator("dialog.preview-edit-dialog[open]");
        await dialog.locator("[name=quantity]").fill("1/2");
        await render("Done",dialog);
        const snapshot = () => page.evaluate(() => [recipeEditorCurrentSaveSnapshot(),document.getElementById("appContent").scrollTop]);
        const draft = await snapshot();
        assert(await button("Preview PDF").isVisible());
        await toggle.click();
        await open(item("Open shared PDF"));
        assert.deepEqual(await snapshot(),draft);
        assert(await button("Undo").isEnabled());
        await button("Source Details").click();
        const drawer = page.locator("#recipePreviewSourceDrawer");
        await open(drawer.getByRole("link",{name:"Open Generated Recipe PDF",exact:true}));
        await button("Done",drawer).click();
        await drawer.waitFor({state:"hidden"});
        assert.deepEqual(writes,[]);
        await button("Save Changes").click();
        await button("Quick Edit").waitFor();
        await ready();
        await toggle.click();
        await open(item("Open shared PDF"),false);
        assert.deepEqual(writes,["/api/recipe"]);
        await preview.locator('[data-pdf-state=outdated]').waitFor();
        await toggle.click();
        await item("Update shared PDF").click();
        await button("Save and publish",page).click();
        await preview.locator('[data-pdf-state=current]').waitFor();
        await page.reload();
        await ready();
        await button("Open PDF").waitFor();
        await open();
        assert.deepEqual(writes,["/api/recipe","/pdfs/publication/settings"]);
        await shot("corn-updated");
        // A link deleted in another tab must never turn an Open into a publication.
        await page.route(base + "/pdfs/publication/link", route =>
            route.fulfill({json:{ok:true,reused:false}}), {times:1});
        await button("Open PDF").click();
        await preview.locator('[data-pdf-state=missing]').waitFor();
        assert(await button("Preview PDF").isEnabled());
        assert(await page.locator(".recipe-pdf-consent").isHidden());
        await toggle.click();
        assert(await item("Copy PDF link").isDisabled());
        assert(await item("Create shared PDF").isEnabled());
        assert.deepEqual(writes,["/api/recipe","/pdfs/publication/settings"]);
        console.log(JSON.stringify({errors}));
    } catch (err) {
        await shot("corn-failure");
        console.error(writes,lookups,errors);
        throw err;
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exit(1); });
