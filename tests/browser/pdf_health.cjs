const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1550,height:1060}, reducedMotion:"reduce",
        timezoneId:"America/Indiana/Indianapolis", locale:"en-US"});
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", message => { if (["error","warning"].includes(message.type())) errors.push(message.text()); });
    await page.context().addCookies([{...cookie,url:base}]);
    let repairs = 0, releaseScan;
    const scanGate = new Promise(resolve => { releaseScan = resolve; });
    await page.route("**/*", route => {
        const req = route.request();
        const {origin,pathname} = new URL(req.url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/pdfs/health" && req.postDataJSON().action === "scan")
            return scanGate.then(() => route.continue());
        if (pathname === "/pdfs/health" && req.postDataJSON().action === "repair") ++repairs;
        return route.continue();
    });
    const root = page.locator("#recipePdfs");
    const cards = root.locator(".rp-card");
    const orzo = cards.filter({hasText:"Lemon Parmesan Orzo"});
    const dialog = root.locator("dialog");
    const action = (name,within=dialog) => within.getByRole("button",{name,exact:true}).click();
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + "/health-" + name + ".png",animations:"disabled"});
    };
    const theme = name => page.evaluate(choice => window.aiPantryTheme.setPreference(choice),name);
    const checkColumns = async () => {
        for (const selector of [".rp-actions > :first-child", ".rp-context", ".rp-trash-action", ".rp-more"]) {
            const bounds = await cards.locator(selector).evaluateAll(controls => controls.map(control => {
                const {left,width,height} = control.getBoundingClientRect();
                return [left,width,height];
            }));
            assert.ok(bounds.length >= 2,selector);
            for (const rect of bounds) assert.deepEqual(rect,bounds[0],selector + " at " + page.viewportSize().width);
        }
    };
    try {
        await page.goto(base + "/#recipesPage");
        await theme("dark");
        await page.locator("[data-open-pdfs]:visible").click();
        await orzo.waitFor();
        assert.equal(await root.locator('[data-health=unchecked]').count(),4);
        const tools = root.getByRole("button",{name:"Library Tools"});
        const scan = root.getByRole("button",{name:"Check All PDFs"});
        const bulk = root.locator(".rp-selection");
        assert.ok(await bulk.isHidden());
        await tools.press("ArrowDown");
        assert.ok(await scan.evaluate(el => el === document.activeElement));
        await scan.press("ArrowDown");
        assert.ok(await root.locator("[data-duplicates]").evaluate(el => el === document.activeElement));
        await page.keyboard.press("Escape");
        assert.equal(await tools.getAttribute("aria-expanded"),"false");
        assert.ok(await tools.evaluate(el => el === document.activeElement));
        await tools.click();
        await root.locator("input[type=search]").click();
        assert.ok(await scan.isHidden());
        await tools.click();
        assert.equal(await tools.getAttribute("aria-expanded"),"true");
        await shot("tools");
        await action("Check All PDFs",root);
        assert.ok(await tools.isDisabled() && await scan.isHidden());
        releaseScan();
        await root.getByText("PDF health check complete").waitFor();
        assert.ok(await scan.isHidden() && await tools.isEnabled());
        assert.ok(await bulk.isHidden());
        assert.equal(await orzo.locator("[data-pick-id]").count(),0);
        assert.equal(await root.locator("[data-state=attention] span").textContent(),"2");
        assert.equal(await orzo.locator(".rp-link-warning").count(),0);
        assert.equal(await orzo.evaluate(el => getComputedStyle(el).borderLeftColor),
            await orzo.locator(".rp-reason").evaluate(el => getComputedStyle(el).color));
        assert.equal(await orzo.getByRole("button",{name:"Copy Link"}).count(),0);
        assert.equal(await orzo.getByRole("link",{name:"Open PDF"}).count(),0);
        await root.locator("[data-dismiss]").click();
        await page.mouse.move(0,0);
        const repair = orzo.getByRole("button",{name:"Repair PDF",exact:true});
        assert.ok(await repair.locator("svg").isVisible());
        assert.equal(await repair.evaluate(el => getComputedStyle(el).color),
            await orzo.locator(".rp-reason").evaluate(el => getComputedStyle(el).color));
        await checkColumns();
        await shot("desktop");
        await action("Select",root);
        assert.ok(await bulk.isVisible());
        await orzo.locator("[data-pick-id]").check();
        assert.ok(await bulk.getByRole("button",{name:"Repair Selected (1)"}).isEnabled());
        await action("Clear Selection",bulk);
        await action("Done selecting",root);
        assert.ok(await bulk.isHidden());
        await action("Invalid content",orzo);
        await dialog.locator("summary").click();
        assert.match(await dialog.innerText(),/ERR_FILE_NOT_FOUND/);
        await shot("detail");
        await action("Manage Sharing");
        assert.match(await dialog.innerText(), /Copy disabled/);
        await action("Done");
        await root.locator("[data-state=attention]").click();
        assert.ok(await bulk.isVisible());
        const viewRecipe = orzo.getByRole("link",{name:"View Recipe",exact:true});
        assert.ok(await viewRecipe.isVisible());
        const recipeUrl = new URL(await viewRecipe.getAttribute("href"),base);
        assert.equal(recipeUrl.pathname,"/recipe/edit");
        assert.equal(recipeUrl.searchParams.get("url"),"https://kitchen.example.com/recipes/0");
        await action("Repair PDF",orzo);
        await dialog.getByText("Confirm Repairs").waitFor();
        await shot("preview");
        await action("Cancel");
        assert.equal(repairs,0);
        await theme("light");
        await shot("light");
        await root.locator("[data-state=shared]").click();
        for (const width of [1440,1250,1100,768,390,320]) {
            await page.setViewportSize({width,height:900});
            await orzo.waitFor();
            assert.ok(await root.evaluate(el => el.scrollWidth <= el.clientWidth+1),"overflow at " + width);
            await checkColumns();
            if (width === 390) {
                await theme("dark");
                await orzo.evaluate(el => el.scrollIntoView({block:"center"}));
                await shot("mobile");
            }
        }
        await page.setViewportSize({width:1550,height:1060});
        await root.locator("[data-state=attention]").click();
        await root.locator("[data-select-all]").check();
        await action("Repair Selected (1)",root);
        await action("Confirm Repairs");
        await root.getByText("Repairs complete").waitFor();
        await orzo.waitFor({state:"detached"});
        assert.equal(repairs,1);
        await root.locator("[data-clear]").click();
        await orzo.locator("[data-health=healthy]").waitFor();
        await shot("success");
        await page.reload();
        await orzo.locator("[data-health=healthy]").waitFor();
        await orzo.locator(".rp-more").click();
        await action("Check PDF Health");
        await root.getByText("PDF health check complete").waitFor();
        await action("Filters",root);
        await root.locator("[data-health-filter]").selectOption("healthy");
        assert.equal(await cards.count(),2);
        await root.locator("[data-doc-type]").selectOption("generated_recipe");
        assert.equal(await cards.count(),1);
        await orzo.waitFor();
        // Only the local copy is damaged. Keep the cloud copy accessible alongside Repair.
        await page.route(url => url.pathname === "/sections/shared-recipe-pdfs",async route => {
            const response = await route.fetch();
            const json = await response.json();
            const row = json.pdfs.find(pdf => pdf.title === "Lemon Parmesan Orzo");
            row.health.status = row.health.checks.local.status = "invalid";
            row.health.steps = ["restore"];
            await route.fulfill({response,json});
        });
        await page.reload();
        await repair.waitFor();
        const cloud = orzo.getByRole("link",{name:"Open Cloud PDF"});
        assert.match(await cloud.getAttribute("href"),/^https:\/\/public\.example\.com\//);
        assert.ok(await cloud.locator("svg").isVisible());
        assert.equal(await orzo.locator(".rp-share").count(),0);
        await checkColumns();
        process.stdout.write(JSON.stringify({errors}));
    } catch (err) {
        console.error(err,errors,await root.innerText({timeout:1000}).catch(() => ""));
        await shot("failed");
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
