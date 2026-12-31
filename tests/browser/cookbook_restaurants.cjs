const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440, height:900}, reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(10000);
    page.on("pageerror", e => errors.push(e.message));
    page.on("console", msg => {
        if (["error", "warning"].includes(msg.type())) errors.push(msg.text());
    });
    await page.context().addCookies([{...cookie, url:base}]);
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript", body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#mobileCookbooks");
    const sheet = root.locator("#cbSheet");
    const library = root.locator(".cb-library");
    const card = name => library.locator(".cb-card").filter({has:page.getByRole("link", {name, exact:true})});
    const choose = name => sheet.getByRole("button", {name, exact:true}).click();
    const search = library.getByRole("searchbox");
    const actions = name => library.getByRole("button", {name:"Actions for " + name}).click();
    const field = sheet.locator(".cb-restaurant-field > button");
    const shot = async name => {
        assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/" + name + ".png", animations:"disabled",
        });
    };
    try {
        await page.goto(base + "/cookbooks#cookbooksCard");
        await card("Breads").waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        assert.match(await page.title(), /Cookbooks/);
        assert.ok(await card("Unclassified").locator(".cb-restaurant").isHidden());
        await search.fill("garden cafe");
        assert.equal(await library.locator(".cb-card").count(), 2);
        await search.clear();
        await search.blur();
        await shot("restaurant-cards");
        await card("Supper Club").locator(".cb-restaurant").click();
        await sheet.getByText(/Matched from this menu/).waitFor();
        await choose("Edit restaurant");
        const sourceEditor = page.locator("[data-restaurant-master]:visible");
        await sourceEditor.locator('[data-restaurant-edit-field="restaurant_city"]').fill("South Boston");
        await sourceEditor.locator("[data-restaurant-edit-save]").click();
        await sheet.waitFor({state:"hidden"});
        await card("Supper Club").locator(".cb-restaurant").click();
        await sheet.getByText(/Matched from this menu/).waitFor();
        await choose("Link restaurant");
        assert.ok(await sheet.getByRole("radio", {name:/Garden Café/}).isChecked());
        await choose("Link to cookbook");
        await sheet.waitFor({state:"hidden"});
        await actions("Supper Club");
        await choose("Change restaurant");
        await sheet.getByRole("radio", {name:/Harbor Bistro/}).check();
        await choose("Link to cookbook");
        await card("Supper Club").getByText("Harbor Bistro").waitFor();
        await library.getByRole("button", {name:"New Cookbook"}).click();
        await sheet.getByLabel("Cookbook name").fill("Weekday lunches");
        await field.click();
        await sheet.getByRole("searchbox").fill("boston");
        await shot("restaurant-picker");
        await sheet.getByRole("searchbox").press("Enter");
        assert.match(await field.innerText(), /Garden Café/);
        await choose("Create cookbook");
        await card("Weekday lunches").getByText("Garden Café").waitFor();
        await page.setViewportSize({width:390, height:844});
        await page.reload();
        await card("Weekday lunches").getByText("Garden Café").waitFor();
        await shot("restaurant-cards-phone");
        await library.locator("[data-cb=view]").click();
        await actions("Weekday lunches");
        await choose("Rename cookbook");
        await field.click();
        await sheet.getByRole("searchbox").fill("Seaside Kitchen");
        await choose("Add new restaurant");
        const editor = page.locator("[data-restaurant-master]:visible");
        const name = editor.locator('[data-restaurant-edit-field="restaurant_name"]');
        assert.equal(await name.inputValue(), "Seaside Kitchen");
        await editor.getByRole("button", {name:"Create restaurant", exact:true}).click();
        await field.getByText("Seaside Kitchen").waitFor();
        await choose("Save changes");
        await card("Weekday lunches").getByText("Seaside Kitchen").click();
        await sheet.getByRole("switch", {name:"Auto-assign restaurant"}).waitFor();
        await choose("Close");
        await actions("Weekday lunches");
        await choose("Rename cookbook");
        await field.click();
        await sheet.getByRole("radio", {name:/Remove restaurant/}).click();
        assert.match(await field.innerText(), /Select restaurant/);
        await choose("Save changes");
        await sheet.waitFor({state:"hidden"});
        await card("Weekday lunches").waitFor();
        assert.ok(await card("Weekday lunches").locator(".cb-restaurant").isHidden());
        await card("Breads").getByRole("link").click();
        await root.locator(".cb-detail .cb-restaurant").getByText("Garden Café").click();
        await sheet.getByText("South Boston", {exact:true}).waitFor();
        process.stdout.write(JSON.stringify({errors}));
    } catch (error) {
        await shot("restaurant-failure");
        console.error(errors, await sheet.innerText().catch(() => ""));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
