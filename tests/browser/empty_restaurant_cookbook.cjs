const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440, height:900}, reducedMotion:"reduce"});
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", msg => {
        if (["warning", "error"].includes(msg.type())) errors.push(msg.text());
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
    const url = origin + "/cookbooks#cookbooksCard/vel-asian-cuisine";
    const detail = page.locator("#mobileCookbooks .cb-detail");
    const banner = detail.locator(".cb-banner");
    const starter = detail.locator(".cb-get-started");
    const sheet = page.locator("#cbSheet");
    const button = (root, name) => root.getByRole("button", {name, exact:true});
    const cover = button(banner, "Change cover");
    const choose = name => button(sheet, name).click();
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/" + name + ".png", animations:"disabled"
        });
    };
    try {
        await page.goto(url);
        await banner.getByRole("heading", {name:"Vel Asian Cuisine"}).waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        assert.equal(page.url(), url);
        assert.match(await page.title(), /Cookbooks/);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(), 0);
        assert.equal(await banner.locator(".cb-banner-count").innerText(), "0 recipes");
        assert.match(await banner.innerText(), /Indianapolis, IN/);
        assert.ok(await banner.locator(".cb-banner-art[data-style=bowl]:empty").isVisible());
        assert.ok(await banner.getByRole("link", {name:"Website"}).isVisible());
        assert.ok(await detail.locator(".cb-tabs").isHidden());
        assert.ok(await detail.locator("#mobileBookRecipes").isHidden());
        for (const width of [1440, 320, 390]) {
            await page.setViewportSize({width, height:844});
            assert.ok(await detail.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert.ok(await button(starter, "Import menu").isVisible());
            await shot("vel-" + width);
        }
        await button(starter, "Add recipes").click();
        await sheet.getByRole("searchbox").waitFor();
        await page.keyboard.press("Escape");
        await cover.click();
        await shot("vel-cover-options");
        const upload = require("node:path").join(__dirname, "../../PushShoppingList/static/images/ai-pantry-home-hero__card.webp");
        const chooser = page.waitForEvent("filechooser");
        await choose("Upload photo");
        await (await chooser).setFiles(upload);
        await sheet.locator("img.cb-cover-preview").waitFor();
        assert.equal(await banner.locator(".cb-banner-art img").count(), 0);
        await choose("Generate AI cover");
        await sheet.locator("img.cb-cover-preview").waitFor();
        assert.equal(await banner.locator(".cb-banner-art img").count(), 0);
        await choose("Use website image");
        await choose("Next website image");
        await choose("Use cover");
        await banner.locator(".cb-banner-art img").waitFor();
        await page.reload();
        await banner.locator(".cb-banner-art img").waitFor();
        await cover.click();
        await choose("Use recipe collage");
        await sheet.locator(".cb-cover-collage").waitFor();
        await choose("Use cover");
        await sheet.waitFor({state:"hidden"});
        await page.reload();
        await cover.click();
        await choose("Restore automatic cover");
        await choose("Confirm restore automatic cover");
        await sheet.waitFor({state:"hidden"});
        await button(starter, "Link existing menu").click();
        const picker = page.locator("#cbCardRestaurantPicker");
        await picker.getByRole("button", {name:/Lunch specials/}).click();
        await detail.locator(".cb-tabs").waitFor();
        await button(detail, "Restaurant Menu").click();
        await detail.locator(".cb-menu").getByText("Tom yum", {exact:true}).first().waitFor();
        await button(detail, "Recipes").click();
        await button(starter, "Import menu").click();
        await page.waitForURL("**/#menuUrlPage");
        await page.locator("#menuUrlPage").waitFor();
        await page.locator("#menuUrlPage").getByText("Vel-Asian-Cuisine", {exact:true}).first().waitFor();
        // Adding a first recipe should replace the illustration and keep the existing menu.
        await page.goto(url);
        await button(starter, "Add recipes").click();
        await sheet.getByRole("checkbox", {name:/Challah/}).check();
        await choose("Move 1 recipe");
        await banner.getByText(/^1 recipe/).waitFor();
        await banner.locator(".cb-banner-art img").waitFor();
        await banner.locator(".cb-banner-art img").evaluate(img => img.decode());
        assert.ok(await starter.isHidden());
        assert.ok(await detail.locator(".cb-tabs").isVisible());
        await page.reload();
        await banner.locator(".cb-banner-art img").waitFor();
        assert.ok(await detail.locator("#mobileBookRecipes").isVisible());
        process.stdout.write(JSON.stringify({errors}));
    } catch (error) {
        await shot("vel-failure");
        console.error(errors, page.url(), await sheet.innerText({timeout:500}).catch(() => ""));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
