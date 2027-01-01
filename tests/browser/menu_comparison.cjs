const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0,"utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:960},reducedMotion:"reduce"});
    page.setDefaultTimeout(45000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    page.on("console", m => {
        if (["warning","error"].includes(m.type())) errors.push(m.text() + " " + m.location().url);
    });
    await page.context().addCookies([{...cookie,url:origin}]);
    await page.route("**/*", route => {
        const {origin:site,pathname} = new URL(route.request().url());
        if (site !== origin || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const viewer = page.locator(".ml-page-dialog[open]");
    const button = name => viewer.getByRole("button",{name,exact:true});
    const filters = viewer.locator(".mv-counts");
    const chip = kind => filters.locator('[data-kind="' + kind + '"]');
    const pane = n => viewer.locator(".mv-pane").nth(n);
    const list = viewer.locator(".mv-change-list");
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/diff-" + name + ".png", animations:"disabled",
        });
    };
    async function start(root) {
        await page.locator(root+" .ml-card").filter({hasText:"Winter Edition"}).locator(".ml-preview").click({timeout:120000});
        await button("Compare").click();
        await chip("increase").waitFor({timeout:120000});
        assert.ok(await viewer.getByLabel("Highlight changes").isChecked());
        assert.match(await pane(0).locator("select").getAttribute("title"),/Original/);
        assert.match(await pane(1).locator("select").getAttribute("title"),/Winter Edition/);
        assert.equal(await viewer.getByLabel("Comparison mode").inputValue(),"content");
        assert.equal(await chip("design").count(),0);
        await viewer.locator(".mv-strip [data-changes]").first().waitFor();
    }
    async function fish() {
        await pane(0).locator('img[alt*="Page 2 of"]').waitFor();
        await pane(1).locator('img[alt*="Page 1 of"]').waitFor();
        assert.match(await viewer.locator(".mv-diff-status").textContent(), /Sea bass.*\+25\.0%/);
        for (const n of [0,1]) {
            const focus = pane(n).locator(".mv-mark.is-active");
            await focus.waitFor();
            const box = await focus.boundingBox(), area = await pane(n).locator(".mv-sheet").boundingBox();
            assert.ok(box.width > 0 && box.x >= area.x - 3 && box.x + box.width <= area.x + area.width + 3);
        }
    }
    try {
        await page.goto(origin+"/menus");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await start("[data-menus]");
        await button("Changes list").click();
        await viewer.locator(".mv-mark").first().waitFor();
        await viewer.locator(".mv-strip button img").last().waitFor();
        assert.match(await list.locator("button small").first().innerText(),/p\. 1/);
        await shot("overview");
        await list.getByText("Sea bass",{exact:true}).click();
        await fish();
        await button("Zoom in").click();
        await fish();
        await shot("move");
        await button("Fit page").click();
        await button("Next change").click();
        await button("Previous change").click();
        await fish();
        await chip("increase").click();
        assert.equal(await list.locator("button").count(),1);
        await fish();
        await viewer.getByLabel("Highlight changes").uncheck();
        assert.equal(await viewer.locator(".mv-mark").count(),0);
        assert.equal(await viewer.locator(".mv-strip [data-changes]").count(),0);
        await viewer.getByLabel("Highlight changes").check();
        await fish();
        await viewer.getByLabel("Comparison mode").selectOption("design");
        await chip("design").waitFor();
        assert.equal(await chip("increase").count(),0);
        await button("Next change").click();
        await shot("design");
        await viewer.getByLabel("Comparison mode").selectOption("all");
        await chip("added").waitFor();
        await chip("design").waitFor();
        await button("Swap versions").click();
        await chip("decrease").waitFor({timeout:90000});
        assert.match(await pane(0).locator("select").getAttribute("title"),/Winter Edition/);
        await list.getByText("Sea bass",{exact:true}).click();
        assert.match(await viewer.locator(".mv-diff-status").textContent(),/-20\.0%/);
        await button("Compare").click();
        assert.equal(await viewer.locator(".mv-mark").count(),0);
        await button("Close preview").click();
        await page.goto(origin+"/cookbooks#cookbooksCard/supper/linked");
        await start("[data-linked-library]");
        await chip("increase").click();
        await fish();
        await viewer.locator(".mv-strip button img").last().waitFor();
        await shot("linked");
        await page.setViewportSize({width:960,height:720});
        await button("Changes list").click();
        await shot("compact");
        assert.ok(await viewer.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await page.setViewportSize({width:390,height:844});
        await button("Compare").waitFor({state:"hidden"});
        assert.equal(await viewer.locator(".mv-mark").count(),0);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch(error) {
        await shot("failure");
        throw new Error(error.stack + JSON.stringify(errors));
    } finally { await browser.close(); }
})();
