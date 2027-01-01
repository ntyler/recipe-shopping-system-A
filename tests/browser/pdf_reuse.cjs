const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, recipe, publicUrl} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1600,height:940}, reducedMotion:"reduce", hasTouch:true});
    page.setDefaultTimeout(30000);
    const errors = [], writes = [], lookups = [];
    const preview = page.locator("#recipePreviewPage");
    const ready = () => preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
    const button = (name, root=preview) => root.getByRole("button",{name,exact:true});
    const menu = preview.getByRole("menu",{name:"Recipe PDF"});
    const item = name => menu.getByRole("menuitem",{name,exact:true});
    const toggle = button("PDF actions");
    const split = preview.locator(".recipe-pdf-control");
    const primary = split.locator('[data-preview-action="pdf"]');
    const tip = preview.locator("#recipePdfHelp");
    const geometry = () => split.evaluate(el => [el,...el.children].map(node => {
        const {x,y,width,height} = node.getBoundingClientRect();
        return [x,y,width,height];
    }));
    async function checkStatus(status, description, bounds) {
        await preview.locator('.recipe-pdf-control[data-pdf-status="' + status + '"]').waitFor({timeout:6000});
        assert.equal(await preview.locator('[data-pdf-state]').getAttribute("data-pdf-state"),status);
        assert.match(await tip.textContent(),description);
        assert.equal(await split.locator('button[aria-describedby="recipePdfHelp"]').count(),2);
        assert.equal(await split.locator(".recipe-edit-inline-icon-warning").isVisible(),["outdated","failed"].includes(status));
        const borders = await split.locator("button").evaluateAll(nodes => nodes.map(n => getComputedStyle(n).borderColor));
        assert.equal(borders[0],borders[1]);
        if (bounds) assert.deepEqual(await geometry(),bounds);
        if (screens) {
            const {x,y,width,height} = await split.boundingBox();
            await page.screenshot({path:screens + "/status-" + status + ".png",animations:"disabled",
                clip:{x:x-105,y:y-9,width:width+191,height:height+18}});
        }
        return borders[0];
    }
    async function checkMobileHelp() {
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await button("Preview Options").tap();
        await button("Larger text").tap();
        await preview.locator('.recipe-pdf-control[data-pdf-status="outdated"]').waitFor();
        // Emulate holding the control through the synthesized click. A fresh tap still opens the menu.
        await primary.dispatchEvent("pointerdown",{pointerType:"touch"});
        await tip.waitFor({timeout:2500});
        await primary.dispatchEvent("pointerup",{pointerType:"touch"});
        await primary.dispatchEvent("click",{detail:1});
        const box = await tip.boundingBox();
        assert(box && box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844);
        await toggle.tap();
        await menu.waitFor();
        assert(await tip.isHidden());
        const update = item("Update shared PDF");
        const background = locator => locator.evaluate(el => getComputedStyle(el).backgroundColor);
        assert.notEqual(await background(update),await background(item("Open shared PDF")));
        assert(await preview.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
        await shot("status-mobile");
        await page.keyboard.press("Escape");
        assert(await toggle.evaluate(el => el === document.activeElement));
        const phoneBounds = await geometry();
        await button("Normal text").tap();
        await preview.locator('.recipe-pdf-control[data-pdf-status="current"]').waitFor();
        // Text size is now in the recipe card. Tapping it scrolls the toolbar out of view.
        await page.locator("#appContent").evaluate(el=>el.scrollTo({top:0,behavior:"instant"}));
        assert.deepEqual(await geometry(),phoneBounds);
        await page.setViewportSize({width:1600,height:940});
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
    }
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
        await button("Preview Options").click();
        await preview.locator('[data-preview-option="show_favorites_rating"]').uncheck();
        await page.keyboard.press("Escape");
        await button("Open PDF").waitFor();
        await page.mouse.move(0,0);
        const bounds = await geometry();
        const normal = await checkStatus("current", /matches your current recipe/,bounds);
        await primary.hover();
        await tip.waitFor();
        if (screens) await page.screenshot({path:screens + "/status-help.png",animations:"disabled",
            clip:{x:1190,y:80,width:390,height:158}});
        await page.keyboard.press("Escape");
        assert(await tip.isHidden());
        await button("Larger text").click();
        const amber = await checkStatus("outdated", /Preview your latest changes/,bounds);
        assert.notEqual(amber,normal);
        await primary.focus();
        await page.keyboard.press("Tab");
        await tip.waitFor();
        assert(await toggle.evaluate(el => el === document.activeElement));
        await page.keyboard.press("ArrowDown");
        assert(await tip.isHidden());
        assert(await item("Preview current recipe").evaluate(el => el === document.activeElement));
        await page.keyboard.press("Escape");
        assert(await menu.isHidden() && await tip.isHidden());
        await button("Normal text").click();
        assert.equal(await checkStatus("current", /matches your current recipe/,bounds),normal);
        await checkMobileHelp();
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
        assert(await button("Update PDF").isVisible());
        await toggle.click();
        await open(item("Open shared PDF"));
        assert.deepEqual(await snapshot(),draft);
        assert(await page.locator('[data-history-step="undo"]').isEnabled());
        await button("Links & PDFs").click();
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
        await page.route(base + "/api/recipe_preview/pdf", route =>
            route.fulfill({contentType:"application/pdf",body:"%PDF-test"}), {times:1});
        await toggle.click();
        const [download] = await Promise.all([page.waitForEvent("download"),item("Download PDF").click()]);
        assert.equal(await download.failure(),null);
        assert.equal(await split.getAttribute("data-pdf-status"),"outdated");
        // Hold the first response until the pending state is checked, then simulate
        // an unverified result. Only the explicit retry can reach mock storage.
        let fail;
        const pending = new Promise(resolve => { fail = resolve; });
        await page.route(base + "/pdfs/publication/settings",async route => {
            await pending;
            await route.fulfill({json:{ok:false,public_url:publicUrl}});
        },{times:1});
        await toggle.click();
        await item("Update shared PDF").click();
        await button("Save and publish",page).click();
        await checkStatus("updating", /being updated/,bounds);
        assert(await primary.isDisabled() && await split.locator("[data-pdf-menu-toggle]").isDisabled());
        assert.equal(await primary.evaluate(el => getComputedStyle(el,"::before").animationName),"none");
        await primary.hover({force:true});
        await tip.waitFor({timeout:2000});
        await page.mouse.move(0,0);
        await tip.waitFor({state:"hidden",timeout:2000});
        fail();
        const red = await checkStatus("failed", /Open the PDF menu to retry/,bounds);
        assert.notEqual(red,amber);
        assert.notEqual(red,normal);
        assert(await button("Retry update").isVisible());
        await toggle.click();
        assert(await item("Preview current recipe").isEnabled());
        await item("Retry PDF update").click();
        await button("Save and publish",page).click();
        await preview.locator('[data-pdf-state=current]').waitFor();
        assert.equal(await checkStatus("current", /matches your current recipe/,bounds),normal);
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
        await page.mouse.move(0,0);
        assert.equal(await checkStatus("missing", /create a shared PDF/,bounds),normal);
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
