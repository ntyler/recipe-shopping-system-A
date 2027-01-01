const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1931,height:916}, reducedMotion:"reduce"});
    const errors = [];
    page.on("response", res => {
        if (res.status() >= 400) errors.push(res.status() + " " + res.url());
    });
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", msg => {
        if (["error", "warning"].includes(msg.type())) errors.push(msg.text() + " " + msg.location().url);
    });
    page.setDefaultTimeout(30000);
    await page.context().addCookies([{...cookie,url:origin}]);
    await page.route("**/*", route => {
        const {origin:site, pathname} = new URL(route.request().url());
        if (site !== origin || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const detail = page.locator("#mobileCookbooks .cb-detail");
    const panel = detail.locator("[data-linked-library]");
    const createCard = panel.locator(".ml-books").getByRole("link",{name:"Create Menu",exact:true});
    const button = (el,name) => el.getByRole("button", {name,exact:true});
    const tab = total => button(detail, "Linked Menus (" + total + ")");
    const shot = async name => {
        assert.ok(await page.locator("[data-app-content]").evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        assert.ok(await detail.locator(".cb-tabs button:visible").evaluateAll(buttons =>
            buttons.every(b => b.scrollWidth <= b.clientWidth + 1 && Math.abs(b.offsetWidth-buttons[0].offsetWidth) <= 1)));
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/linked-" + name + ".png", animations:"disabled",
        });
    };
    try {
        const path = origin + "/cookbooks#cookbooksCard/supper/";
        await page.goto(path + "menu");
        await tab(1).waitFor();
        assert.match(await page.title(), /Cookbooks/);
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await detail.locator(".cb-menu .cb-dish").first().waitFor();
        await shot("restaurant");
        await tab(1).click();
        await panel.getByRole("heading", {name:"Dinner"}).waitFor();
        assert.equal(page.url(),path + "linked");
        await button(panel,"Associate Existing Menu").click();
        const picker = panel.getByRole("dialog", {name:"Associate Existing Menu"});
        await picker.getByRole("searchbox").fill("weekend");
        await picker.getByRole("button", {name:/Weekend brunch/}).waitFor();
        assert.equal(await picker.getByRole("button", {name:/Dinner/}).count(),0);
        await shot("picker");
        await picker.getByRole("button", {name:/Weekend brunch/}).click();
        await tab(2).waitFor();
        await page.reload();
        await panel.getByText("Weekend brunch", {exact:true}).waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        assert.equal(await panel.locator(".ml-card").count(),2);
        assert.equal(await createCard.getAttribute("href"),await panel.locator("[data-create]").getAttribute("href"));
        assert.ok(await createCard.evaluate(el => el === el.parentElement.lastElementChild &&
            el.offsetHeight === el.previousElementSibling.offsetHeight && !!el.querySelector("svg")));
        await shot("desktop");
        await button(panel,"Filter").click();
        await panel.locator("select[name=pdfs]").selectOption("yes");
        await button(panel,"Apply filters").click();
        await panel.getByText("No matching menus.").waitFor();
        assert.equal(await createCard.count(),0);
        await button(panel,"Clear filters").click();
        const search = panel.getByRole("searchbox");
        await search.fill("french toast");
        assert.equal(await panel.locator(".ml-card").count(),1);
        assert.equal(await createCard.count(),0);
        await button(panel,"Clear filters").click();
        await button(panel,"Sort").click();
        await button(panel,"Most menu items").click();
        assert.equal(await panel.locator(".ml-card h3").first().innerText(),"Weekend brunch");
        for (const width of [768,320,390]) {
            await page.setViewportSize({width,height:844});
            await shot(String(width));
        }
        await detail.locator(".cb-tabs").evaluate(el => el.scrollIntoView());
        await shot("phone");
        await button(panel,"Switch to list view").click();
        assert.equal(await createCard.count(),0);
        await panel.getByRole("link", {name:/Edit menu · Weekend brunch/}).click();
        await page.getByRole("heading", {name:"Edit Menu", exact:true}).waitFor();
        assert.equal(page.url(),origin + "/menus/brunch/edit");
        await page.goBack();
        await button(panel,"Actions for Weekend brunch").click();
        const actions = panel.getByRole("dialog");
        assert.equal(await actions.getByText("Open menu").getAttribute("href"),"/menus/brunch");
        assert.equal(await actions.getByText("Edit menu").getAttribute("href"),"/menus/brunch/edit");
        await button(actions,"Unlink from cookbook").click();
        await button(actions,"Unlink menu").click();
        await tab(1).waitFor();
        assert.equal(await panel.locator(".ml-card").count(),1);
        await button(detail,"Recipes").click();
        await detail.locator(".mr-card").first().waitFor();
        await button(detail,"Restaurant Menu").click();
        await detail.locator(".cb-menu").waitFor();
        await tab(1).click();
        await page.setViewportSize({width:1440,height:960});
        await button(panel,"Switch to grid view").click();
        await createCard.click();
        await page.locator("#msPicker").waitFor();
        await page.waitForLoadState("load");
        assert.match(page.url(),/cookbooks\/supper\/menu-builder/);
        await page.waitForFunction(() => !!document.querySelector('[data-mode="recreate"]')?.onclick);
        await page.locator('[data-mode="recreate"]').click();
        await page.locator("#msOriginal").click();
        await page.locator("#msSave").click();
        await page.waitForURL(/\?menu=.+&from=linked/);
        await page.locator("#msBack").click();
        await page.getByRole("link",{name:"Linked Menus", exact:true}).click();
        await tab(2).waitFor();
        await panel.locator(".ml-card").nth(1).waitFor();
        await page.goto(origin + "/#cookbooksCard/supper/linked");
        await panel.getByText("Dinner", {exact:true}).waitFor();
        await page.goto(origin + "/menus");
        const library = page.locator("[data-menus]");
        await library.getByText("Weekend brunch", {exact:true}).waitFor();
        assert.equal(await library.locator(".ml-create-card").getAttribute("href"),"/menus/custom-builder");
        assert.equal(await library.locator(".ml-card").count(),4);
        await button(library, "Actions for Weekend brunch").click();
        await button(library, "Delete permanently").click();
        await page.route("**/api/menus/brunch?*", route =>
            route.fulfill({json:{ok:false, error:"Menu is busy. Try again."}}), {times:1});
        await button(library, "Delete menu permanently").click();
        await library.getByRole("alert").filter({hasText:"Menu is busy. Try again."}).waitFor();
        assert.equal(await library.locator(".ml-card").count(),4);
        await button(library, "Delete menu permanently").click();
        await library.getByText("Deleted Weekend brunch", {exact:true}).waitFor();
        await page.reload();
        await library.getByText("Dinner", {exact:true}).waitFor();
        assert.equal(await library.locator(".ml-card").count(),3);
        assert.equal(await library.getByText("Weekend brunch", {exact:true}).count(),0);
        await library.locator('.ml-card:has([href="/menus/from-cookbook/bread"]) .ml-more').click();
        assert.equal(await button(library, "Delete permanently").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + "/failure.png"});
        throw new Error(error.message + " " + page.url() + " " + JSON.stringify(errors));
    } finally {
        await browser.close();
    }
})();
