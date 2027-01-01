const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440, height:900}, reducedMotion:"reduce"});
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
        if (["error","warning"].includes(message.type())) errors.push(message.text());
    });
    page.setDefaultTimeout(15000);
    await page.context().addCookies([{...cookie, url:origin}]);
    await page.route("**/*", route => {
        const {origin:site, pathname} = new URL(route.request().url());
        if (site !== origin || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript", body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#mobileCookbooks");
    const card = name => root.locator(".cb-card").filter({has:page.getByRole("link", {name, exact:true})});
    const bread = card("Breads");
    const trigger = bread.locator(".cb-menu-picker");
    const picker = root.getByRole("dialog", {name:"Restaurant menu for Breads"});
    const detail = root.locator(".cb-detail");
    const shot = async name => {
        assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/" + name + ".png", animations:"disabled",
        });
    };
    try {
        const url = origin + "/cookbooks#cookbooksCard";
        await page.goto(url);
        await trigger.waitFor();
        assert.match(await page.title(), /Cookbooks/);
        assert.ok(await card("Unclassified").locator(".cb-menu-picker").isHidden());
        assert.equal(await trigger.innerText(), "Select menu");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await trigger.click();
        const search = picker.getByRole("searchbox");
        await search.waitFor();
        await shot("menu-options-desktop");
        await search.fill("weekend");
        await search.press("ArrowDown");
        await page.keyboard.press("Enter");
        await trigger.getByText("Weekend brunch").waitFor();
        assert.equal(page.url(), url);
        assert.ok(await bread.locator(".cb-menu-badge").isVisible());
        assert.equal(await bread.locator(".cb-restaurant").innerText(), "Garden Café");
        await page.reload();
        await trigger.getByText("Weekend brunch").waitFor();
        await shot("menu-selected");
        await bread.getByRole("link").click();
        await detail.getByText("Challah", {exact:true}).first().waitFor();
        await detail.getByRole("button", {name:"Restaurant Menu", exact:true}).click();
        await detail.getByText("French toast", {exact:true}).waitFor();
        assert.equal(await detail.locator(".cb-dish").count(), 2);
        assert.equal(await detail.locator(".cb-dish-title[data-recipe-url]").count(), 1);
        await shot("menu-brunch");
        await detail.locator(".cb-back").click();
        await page.setViewportSize({width:390, height:844});
        await trigger.click();
        const selected = picker.getByRole("button", {name:/Weekend brunch/});
        await selected.waitFor();
        assert.equal(await selected.getAttribute("aria-pressed"), "true");
        const box = await picker.boundingBox();
        assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= 390 && box.y + box.height <= 844);
        await shot("menu-options-phone");
        await page.keyboard.press("Escape");
        await picker.waitFor({state:"hidden"});
        assert.ok(await trigger.evaluate(el => el === document.activeElement));
        await trigger.click();
        await picker.getByRole("button", {name:/Wine list/}).click();
        await trigger.getByText("Wine list (PDF)").waitFor();
        await trigger.click();
        await picker.getByRole("button", {name:"Remove menu link"}).click();
        await trigger.getByText("Select menu").waitFor();
        assert.ok(await bread.locator(".cb-menu-badge").isHidden());
        await page.reload();
        await trigger.getByText("Select menu").waitFor();
        await bread.getByRole("link").click();
        await detail.getByText("Challah", {exact:true}).first().waitFor();
        assert.ok(await detail.locator(".cb-tabs").isHidden());
        await detail.locator(".cb-back").click();
        await root.getByRole("button", {name:"Switch to list view"}).click();
        const supper = card("Supper Club").locator(".cb-menu-picker");
        await supper.click();
        const original = root.getByRole("dialog", {name:"Restaurant menu for Supper Club"});
        await original.getByRole("button", {name:"Remove menu link"}).click();
        await supper.getByText("Select menu").waitFor();
        await supper.click();
        await original.getByRole("button", {name:"Restore original menu"}).click();
        await supper.getByText("Dinner", {exact:true}).waitFor();
        await shot("menu-picker-list");
        await supper.click();
        await original.getByRole("button", {name:"View linked menu"}).click();
        await detail.locator(".cb-menu").waitFor();
        assert.equal(page.url(), url + "/supper/menu");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(), 0);
        process.stdout.write(JSON.stringify({errors}));
    } catch (error) {
        await shot("menu-picker-failure");
        console.error(errors, await picker.innerText({timeout:500}).catch(() => ""));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
