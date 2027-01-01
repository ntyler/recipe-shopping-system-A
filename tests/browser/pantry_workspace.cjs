const {chromium,webkit} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, scenario} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = process.env.AI_PANTRY_BROWSER_CHANNEL === "webkit" ? await webkit.launch() : await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({
        viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true, reducedMotion: "reduce"
    });
    const errors = [];
    page.setDefaultTimeout(12000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["error", "warning"].includes(message.type())) errors.push(message.text() + " " + message.location().url);
    });
    await page.context().addCookies([{...cookie, url: base}]);
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
        return route.continue();
    });

    const root = page.locator("#aiPantrySection.pw");
    const cards = root.locator(".pw-card");
    const addCard = root.getByRole("button", {name:"Add Pantry Item", exact:true});
    const panel = root.locator("dialog");
    const nav = page.locator(".app-mobile-bottom-nav");
    const tap = selector => root.locator(selector).first().tap();
    const command = key => tap("[data-pw=" + key + "]");
    try {
        await page.goto(base + (["batch","stream","add"].includes(scenario) ? "/pantry" : "/#aiPantrySection"));
        if (scenario === "add") {
            await addCard.waitFor();
            assert.equal(await cards.count(), 0);
            await addCard.tap();
            await panel.locator("[name=ingredient_name]").fill("Pears");
            await panel.locator("[name=quantity]").fill("4");
            await panel.getByRole("button", {name:"Save item"}).tap();
            await cards.filter({hasText:"Pears"}).waitFor();
            assert.equal(await root.locator("[data-total]").innerText(), "1");
            assert.equal(await addCard.count(), 1);
            console.log(JSON.stringify({errors}));
            return;
        }
        await cards.first().waitFor();
        if (["selection", "cleanup", "stream", "badges", "batch"].includes(scenario)) {
            await require("./pantry_" + scenario + ".cjs")({page, root, panel});
            console.log(JSON.stringify({errors}));
            return;
        }
        const verifyCard = async () => {
            const tile = cards.first();
            const [open, menu] = await Promise.all([
                tile.locator(".pw-open").boundingBox(), tile.locator(".pw-actions").boundingBox(),
            ]);
            assert.ok(menu.x >= open.x && menu.x + menu.width <= open.x + open.width + 1,
                "The actions button should stay inside its item");
        };
        if (process.env.RULES_QA) {
            await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
            await page.evaluate(async () => {
                await document.fonts.ready;
                await Promise.allSettled(document.getAnimations().filter(a=>a instanceof CSSTransition).map(a=>a.finished));
            });
            for (const [width,height] of [[1440,900],[390,844]]) {
                await page.setViewportSize({width,height});
                await addCard.evaluate(el => el.scrollIntoView({block:"nearest", behavior:"instant"}));
                await page.screenshot({path:process.env.RULES_QA + "/pantry-add-" + width + ".png"});
            }
        }
        for (const width of [320, 390, 768, 1440, 390]) {
            await page.setViewportSize({width, height: 700});
            assert.ok(await root.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            await verifyCard();
            assert.ok(await addCard.evaluate(el => !el.nextElementSibling && el.scrollWidth <= el.clientWidth + 1));
            await command("view");
            await root.locator(".pw-list").waitFor();
            assert.equal(await addCard.count(), 0);
            await verifyCard();
            await command("view");
        }
        await cards.first().locator(".pw-actions").tap();
        await panel.getByRole("button", {name:"Edit item or quantity"}).waitFor();
        await command("close");
        await command("sort");
        await panel.getByRole("button", {name:"Inventory order", pressed:true}).tap();
        await panel.waitFor({state:"hidden"});
        assert.equal(await cards.count(), 3);
        await tap("[data-tab=expired]");
        assert.equal(await addCard.count(), 0);
        assert.equal(await cards.count(), 1);
        assert.match(await cards.first().innerText(), /Milk/);
        await tap("[data-tab=all]");
        await command("select");
        assert.equal(await addCard.count(), 0);
        await root.locator("[data-visible]").check();
        const search = root.locator(".pw-search input");
        await search.fill("Lime");
        assert.equal(await root.locator(".pw-bulk strong").innerText(), "1 selected");
        await search.fill("");
        assert.equal(await root.locator(".pw-bulk strong").innerText(), "1 selected");
        await tap(".pw-bulk [data-pw=select]");
        await cards.filter({hasText:"Limes"}).locator(".pw-open").tap();
        await panel.locator("[name=quantity]").fill("5");
        await panel.getByRole("button", {name:"Save changes"}).tap();
        await cards.filter({hasText:"5 pcs"}).waitFor();
        await command("more");
        await panel.getByRole("button", {name:"Move Bought Items to Pantry"}).tap();
        await panel.getByText(/Check off bought items/).waitFor();
        await command("close");
        await page.setViewportSize({width: 390, height: 550});
        const region = page.locator("[data-app-content]");
        const y = await region.evaluate(el => { el.scrollTop = 135; return el.scrollTop; });
        assert.ok(y > 0);
        await nav.getByText("Recipes", {exact:true}).tap();
        await root.waitFor({state:"hidden"});
        await nav.locator("[data-app-mobile-nav-toggle]").tap();
        await page.locator("#appMobileNavigationDrawer [data-app-page-target=pantryPage]").tap();
        await root.waitFor();
        await page.waitForFunction(y => document.querySelector("[data-app-content]").scrollTop === y, y);
        await command("receipts");
        assert(!await panel.locator("[name=receipt_text]").isVisible());
        await panel.locator(".pr-paste summary").tap();
        await panel.locator("[name=receipt_text]").waitFor();
        await command("close");
        await tap("[data-tab=ai]");
        await root.locator("#aiPantryCookWithWhatIHave").waitFor();
        const discovery = page.locator("#recipeDiscovery");
        const submissions = [];
        page.on("request", req => {
            if (req.method() === "POST" && req.url().includes("recipe-discovery"))
                submissions.push(req.postDataJSON().action);
        });
        await command("suggestions");
        await discovery.getByText("No saved recipes use these items").waitFor();
        await discovery.getByText("Use soon · Limes").waitFor();
        await discovery.getByText("Find AI recipes using these items", {exact:false}).waitFor();
        assert.equal(await discovery.locator(".rd-scroll").evaluate(el => el.scrollWidth <= el.clientWidth), true);
        if (process.env.RULES_QA) await page.screenshot({path:process.env.RULES_QA + "/use-soon.png"});
        await discovery.locator("[data-rd=useSoon]").tap();
        await cards.filter({hasText:"Limes"}).waitFor();
        assert.equal(await cards.count(), 1);
        assert.deepEqual(submissions, ["local"]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
