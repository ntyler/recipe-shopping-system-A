const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:900},reducedMotion:"reduce"});
    const errors = [], writes = [];
    page.setDefaultTimeout(10000);
    page.on("pageerror", error => errors.push(error.stack));
    page.on("console", message => {
        if (["error","warning"].includes(message.type())) errors.push(message.text());
    });
    await page.context().addCookies([{...cookie,url:base}]);
    let fail = false, delay = false;
    await page.route("**/*", async route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/api/recipe_quantity") {
            writes.push(route.request().postDataJSON());
            if (fail) return route.fulfill({json:{ok:false,error:"Test failure"}});
            if (delay) await new Promise(resolve => setTimeout(resolve, 300));
        }
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const card = n => root.locator('.rl-card[data-recipe-url="https://example.com/dish' + n + '"]');
    const first = card(0);
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/nutrition-"+name+".png", animations:"disabled"
        });
    };
    try {
        await page.goto(base + "/#recipesPage");
        await first.waitFor();
        assert.match(page.url(), /#recipesPage$/);
        assert.match(await page.title(),/Shopping List|AI Pantry/);
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await first.locator("[data-action=details]").click();
        await first.scrollIntoViewIfNeeded();
        const field = first.locator("[data-servings]");
        const scale = first.locator("select");
        const energy = async (n, serving, total) => {
            const row = card(n).locator("[data-energy]");
            assert.ok(await row.isVisible());
            assert.equal(await row.locator("[data-energy-serving]").textContent(), serving);
            assert.equal(await row.locator("[data-energy-total]").textContent(), total);
        };
        const papas = count => energy(0, "659 kcal / serving", (659*count).toLocaleString("en-US")+" kcal total");
        const check = async (n, target, multiplier) => {
            const select = card(n).locator("select");
            await card(n).locator('select[data-last-saved-value="'+multiplier+'"]').waitFor();
            assert.equal(await card(n).locator("[data-servings]").inputValue(), String(target));
            assert.equal(Number(await select.inputValue()), multiplier);
            if (n === 0) await papas(target);
        };
        const enter = async (input, value, key = "Enter") => {
            await input.fill(String(value));
            await input.press(key);
        };
        await check(0,4,1);
        await energy(1,"300 kcal / serving","1,800 kcal total");
        await energy(2,"329.5 kcal / serving","988.5 kcal total");
        await energy(3,"200 kcal · per 100 g","");
        await energy(4,"","425 kcal total");
        await energy(5,"340 kcal · Basis unspecified","");
        assert.ok(await card(6).locator("[data-energy]").isHidden());
        await shot("default");
        const drawer = page.locator("#shopCart");
        await page.locator(".shop-cart").click();
        await drawer.getByRole("button", {name:"View shopping list", exact:true}).click();
        const potatoesInCart = drawer.locator(".shop-line-name").filter({hasText:/potato/i}).locator(".st-lines b");
        await potatoesInCart.filter({hasText:/^4$/}).waitFor();
        await enter(field,8);
        await check(0,8,2);
        await potatoesInCart.filter({hasText:/^8$/}).waitFor();
        await drawer.locator("[data-shop=close]").click();
        assert.match(await first.locator("[data-energy-total]").getAttribute("title"), /8 servings × 659 kcal/);
        await shot("double");
        await field.fill("7");
        await papas(7);
        assert.equal(await scale.inputValue(),"1.75");
        await field.press("Enter");
        await check(0,7,1.75);
        await shot("after");
        await first.locator("[data-action=details]").click();
        assert.ok(await field.isHidden());
        await papas(7);
        await first.locator("[data-action=details]").click();
        await check(0,7,1.75);
        await page.setViewportSize({width:1920,height:1000});
        await shot("wide");
        await page.setViewportSize({width:1440,height:900});
        await scale.selectOption({label:"2x"});
        await check(0,8,2);
        await first.locator("[data-reset-scale]").click();
        await check(0,4,1);
        await page.reload();
        await first.waitFor();
        await papas(4);
        if (await field.isHidden()) await first.locator("[data-action=details]").click();
        await check(0,4,1);
        const beforeInvalid = writes.length;
        for (const value of ["","0","-5","4001"]) {
            await enter(field,value);
            await check(0,4,1);
            assert.match(await first.locator("[role=status]").innerText(),/Enter/);
        }
        await enter(field,9,"Escape");
        await check(0,4,1);
        assert.equal(writes.length,beforeInvalid);
        await enter(field,"2.5","Tab");
        await check(0,2.5,0.625);
        await field.press("ArrowUp");
        await check(0,3.5,0.875);
        await first.locator('[data-step="-1"]').click();
        await check(0,2.5,0.625);
        fail = true;
        await enter(field,"9");
        await first.getByText(/Couldn’t save/).waitFor();
        await check(0,2.5,0.625);
        fail = false;
        delay = true;
        await first.locator('[data-step="1"]').click({clickCount:3});
        await check(0,5.5,1.375);
        delay = false;
        await root.locator("[data-view=list]").click();
        await check(0,5.5,1.375);
        await enter(card(1).locator("[data-servings]"),7);
        await check(1,7,7/6);
        await enter(card(2).locator("[data-servings]"),10);
        await check(2,10,10/3);
        for (const index of [3,4]) {
            assert.ok(await card(index).locator("[data-servings]").isHidden());
            assert.ok(await card(index).locator("select").isEnabled());
        }
        await check(5,2.5,1);
        await page.reload();
        await check(1,7,7/6);
        await check(2,10,10/3);
        await energy(1,"300 kcal / serving","2,100 kcal total");
        await energy(2,"329.5 kcal / serving","3,295 kcal total");
        await papas(5.5);
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await shot("list");
        await root.locator("[data-view=grid]").click();
        await page.setViewportSize({width:820,height:1024});
        await papas(5.5);
        await shot("tablet-light");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await shot("tablet-dark");
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await page.setViewportSize({width:390,height:844});
        await first.locator("[data-action=details]").click();
        await enter(field,8);
        await check(0,8,2);
        await first.locator('[data-step="-1"]').click();
        await check(0,7,1.75);
        await first.scrollIntoViewIfNeeded();
        await shot("phone");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await shot("phone-dark");
        assert.ok(await first.evaluate(el => el.scrollWidth <= el.clientWidth));
        await page.setViewportSize({width:320,height:720});
        await first.locator(".rl-scale").scrollIntoViewIfNeeded();
        await shot("small");
        assert.ok(await first.locator(".rl-scale").evaluate(el => el.scrollWidth <= el.clientWidth));
        await first.locator("[data-reset-scale]").click();
        await check(0,4,1);
        await field.press("ArrowDown");
        await check(0,3,0.75);
        await page.setViewportSize({width:1440,height:900});
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await scale.selectOption({label:"1x"});
        await check(0,4,1);
        delay = true;
        await field.fill("7");
        await first.locator(".rl-details [data-preview]").click();
        await page.waitForURL("**/recipe/edit?**#recipe-preview");
        const potatoes = page.locator("li[data-preview-requirement-id]").filter({hasText:/potatoes/i}).first();
        await potatoes.waitFor();
        await shot("preview");
        assert.match(await potatoes.innerText(),/7\s+pieces?\s*potatoes/i);
        assert.equal(await page.locator("#recipePreviewServings").inputValue(),"7");
        assert.equal(await page.locator("#recipeEditServings").inputValue(),"4 servings");
        const nutrition = page.locator("[data-preview-nutrition]");
        await nutrition.getByText("659 kcal", {exact:true}).first().waitFor();
        await nutrition.locator('[data-preview-nutrition-mode="whole_recipe"]').click();
        await nutrition.getByText(/4,?613 kcal/).first().waitFor();
        await shot("preview-total");
        await page.goto(base + "/recipe/edit?viewer_user_id=user-a&url=" +
            encodeURIComponent("https://example.com/dish1") + "#recipe-preview");
        const milk = page.locator("li[data-preview-requirement-id]").filter({hasText:/milk/i}).first();
        await milk.waitFor();
        assert.match(await milk.innerText(), /1 1\/6\s+cups?\s*milk/i);
        assert.equal(await page.locator("#recipePreviewServings").inputValue(),"7");
        assert.ok(writes.every(write => write.source === "recipe_library"));
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
