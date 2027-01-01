const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:960}, reducedMotion:"reduce"});
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", msg => {
        if (["warning","error"].includes(msg.type())) errors.push(msg.text() + " " + msg.location().url);
    });
    page.setDefaultTimeout(30000);
    await page.context().addCookies([{...cookie, url:origin}]);
    await page.route("**/*", route => {
        const {origin:site,pathname} = new URL(route.request().url());
        if (site !== origin || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript", body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const shot = async name => {
        assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/previews-" + name + ".png", animations:"disabled",
        });
    };
    const ready = async root => {
        await root.locator(".ml-paper img").nth(1).waitFor({timeout:120000});
        assert.ok(await root.locator(".ml-paper img").evaluateAll(images =>
            images.every(img => img.naturalHeight > img.naturalWidth && getComputedStyle(img).objectFit === "contain") &&
            images[0].src !== images[1].src));
        assert.equal(await root.locator(".ml-pages:visible").count(),2);
        assert.equal(await root.locator("time:visible").count(),2);
    };
    try {
        await page.goto(origin + "/menus");
        const menus = page.locator("[data-menus]");
        await ready(menus);
        assert.match(await page.title(),/Menus/);
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        const midnight = menus.locator(".ml-card").filter({hasText:"Midnight"});
        await midnight.locator(".ml-paper").hover();
        await menus.locator(".ml-hover-page:popover-open").waitFor();
        await shot("hover");
        await page.keyboard.press("Escape");
        await midnight.locator(".ml-more").click();
        await menus.getByText("Name this version").click();
        await menus.locator("input[name=version]").fill("Winter Edition");
        await menus.getByText("Save name").click();
        await page.mouse.move(10,10);
        await menus.getByText("Winter Edition", {exact:true}).waitFor();
        await ready(menus);
        await menus.getByRole("button",{name:/Preview Garden Café · Dinner · Winter Edition · /}).waitFor();
        await menus.getByRole("button",{name:/Actions for Garden Café · Dinner · Winter Edition · /}).waitFor();
        await menus.locator(".ml-hover-page:popover-open").waitFor({state:"hidden"});
        await shot("menus");
        const search = menus.getByRole("searchbox");
        await search.fill("winter edition");
        assert.equal(await menus.locator(".ml-card").count(),1);
        await search.fill("");
        await menus.locator("[data-layout]").click();
        await shot("list");
        await page.goto(origin + "/cookbooks#cookbooksCard/supper/linked");
        const linked = page.locator("[data-linked-library]");
        await ready(linked);
        await linked.getByText("Winter Edition", {exact:true}).waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await shot("linked");
        for (const width of [320,390]) {
            await page.setViewportSize({width,height:844});
            await page.locator(".cb-tabs").evaluate(el => el.scrollIntoView());
            await shot(String(width));
        }
        await linked.locator(".ml-preview").first().click();
        const preview = linked.getByRole("dialog");
        await preview.getByText(/Page 1 of/).waitFor();
        await preview.locator("img").evaluate(img => img.decode());
        await shot("dialog");
        await preview.getByRole("button",{name:"Close preview"}).click();
        await linked.locator("[data-layout]").click();
        await shot("mobile-list");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        throw new Error(error.stack + JSON.stringify(errors));
    } finally { await browser.close(); }
})();
