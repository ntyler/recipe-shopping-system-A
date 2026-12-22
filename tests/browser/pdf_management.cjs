const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:990}, reducedMotion:"reduce",
        timezoneId:"America/Indiana/Indianapolis", locale:"en-US"});
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", msg => {
        if (["error","warning"].includes(msg.type())) errors.push(msg.text());
    });
    await page.context().addCookies([{...cookie,url:base}]);
    await page.context().route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#recipePdfs");
    const dialog = root.locator("dialog");
    const card = name => root.locator(".rp-card").filter({hasText:name}).first();
    const recipeLink = within => within.getByRole("link",{name:"View Recipe",exact:true});
    const checkRecipe = async (within,source) => {
        const link = recipeLink(within);
        assert.ok(await link.isVisible());
        const url = new URL(await link.getAttribute("href"),base);
        assert.equal(url.origin,base);
        assert.equal(url.pathname,"/recipe/edit");
        assert.equal(url.searchParams.get("url"),source);
        assert.equal(await link.getAttribute("target"),"_blank");
    };
    const openRecipe = async (within,source) => {
        await checkRecipe(within,source);
        const [recipe] = await Promise.all([
            page.waitForEvent("popup"),
            recipeLink(within).click(),
        ]);
        await recipe.waitForSelector("body[data-recipe-edit-page]",{timeout:8000});
        assert.equal(await recipe.locator("body").getAttribute("data-recipe-edit-url"),source);
        await recipe.close();
    };
    const action = (name,within=dialog) => within.getByRole("button",{name,exact:true}).click();
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + "/management-" + name + ".png",animations:"disabled"});
    };
    const tab = name => root.locator("[data-state="+name+"]").click();
    const widths = [320,390,768,1024,1366,1440,1920];
    const checkWidths = async () => {
        for (const width of widths) {
            await page.setViewportSize({width,height:990});
            const overflow = await root.evaluate(el => [el,...el.querySelectorAll(".rp-card,.rp-tools,.rp-comparison,.rp-actions,.rp-group,dialog[open]")]
                .filter(e => e.scrollWidth > e.clientWidth + 2).map(e => [e.className,e.scrollWidth,e.clientWidth]));
            assert.deepEqual(overflow,[],String(width) + "px " + JSON.stringify(overflow));
        }
        await page.setViewportSize({width:1440,height:990});
    };
    try {
        await page.goto(base + "/#recipePdfs");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await card("Garden Salad Copy").waitFor();
        assert.match(page.url(),/#recipePdfs/);
        assert.ok(await page.title());
        const initialCount = await root.locator(".rp-card").count();
        const orzoUrl = "https://kitchen.example.com/recipes/0";
        await checkRecipe(card("Lemon Parmesan Orzo"),orzoUrl);
        assert.equal(await recipeLink(card("Garden Salad Copy")).count(),0);
        const orzo = card("Lemon Parmesan Orzo"), removeCloud = "Delete Cloud Copy & Move to Trash";
        await action("Move to Trash",card("Garden Salad Copy"));
        await dialog.getByText(/30 days/).waitFor();
        await action("Cancel");
        await page.setViewportSize({width:1920,height:990});
        await orzo.evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("cloud-action");
        await page.setViewportSize({width:1440,height:990});
        await action(removeCloud,orzo);
        await dialog.getByText(/without republishing/).waitFor();
        await shot("cloud-trash");
        await checkWidths();
        await action("Cancel");
        assert.equal(await root.locator("[data-state=trash] span").textContent(),"0");
        await action(removeCloud,orzo);
        await action(removeCloud);
        await dialog.getByText(/Cloud copy deleted/).waitFor();
        await action("Done");
        await tab("trash");
        await orzo.getByText(/Cloud copy deleted/).waitFor();
        await action("Restore",orzo);
        await dialog.getByText(/stay deleted/).waitFor();
        await action("Restore");
        await dialog.getByText(/1 completed/).waitFor();
        await action("Done");
        await tab("shared");
        await checkRecipe(card("Honey Garlic Salmon"),"https://kitchen.example.com/recipes/1");
        await tab("private");
        await checkRecipe(card("Lemon Parmesan Orzo"),orzoUrl);
        await tab("recipes");
        const bread = root.locator(".rp-recipe").filter({hasText:"Corn Spoon Bread"});
        assert.equal(await root.locator(".rp-card").count(),initialCount);
        assert.equal(await root.locator("[data-state=recipes] span").textContent(),"5");
        assert.equal(await bread.locator(".rp-card").count(),2);
        assert.equal(await recipeLink(bread).count(),2);
        for (const pdf of await bread.locator(".rp-card").all()) {
            await checkRecipe(pdf,"https://kitchen.example.com/corn");
        }
        assert.deepEqual((await bread.locator("h3").allTextContents()).sort(),["Generated recipe","Original"]);
        assert.match(await bread.innerText(), /Related documents/);
        assert.equal(await root.locator("[data-state=duplicates] span").textContent(),"0");
        await checkWidths();
        await shot("by-recipe");
        await page.setViewportSize({width:390,height:910});
        await bread.evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("by-recipe-mobile");
        await page.setViewportSize({width:1440,height:990});
        await action("Compare PDFs",bread);
        assert.equal(await dialog.locator(".rp-comparison section").count(),2);
        assert.doesNotMatch(await dialog.innerText(),/Keep This PDF|Manual review|Dismiss match/);
        await action("Done");
        await root.locator("input[type=search]").fill("Corn Spoon");
        assert.equal(await root.locator(".rp-card").count(),2);
        await action("Select",root);
        await root.locator("[data-select-all]").check();
        await root.getByText(/2 selected/).waitFor();
        await bread.locator("summary").click();
        await root.locator("[data-select-all]:disabled").waitFor();
        assert.equal(await root.locator("[data-selected]").textContent(),"");
        await bread.locator("summary").click();
        await root.locator("[data-select-all]:enabled").waitFor();
        assert.equal(await bread.locator("[data-pick-id]:checked").count(),0);
        await action("Done selecting",root);
        await root.locator("[data-filters]").click();
        await root.locator("[data-doc-type]").selectOption("generated_recipe");
        assert.equal(await bread.locator(".rp-card").count(),1);
        await root.locator("[data-filters]").click();
        await root.locator("[data-clear]").click();
        await action("Find Duplicates",root);
        await root.locator(".rp-group").first().waitFor();
        assert.match(await root.innerText(), /1 exact group/);
        assert.equal(await root.locator("[data-state=duplicates] span").textContent(),"8");
        assert.doesNotMatch(await root.locator(".rp-results").innerText(),/Corn Spoon Bread|Related documents/);
        for (const host of ["one.example","two.example"]) {
            const copies = root.locator(".rp-card").filter({hasText:host});
            assert.equal(await copies.count(),2);
            for (const copy of await copies.all()) await checkRecipe(copy,"https://" + host + "/menu?item=stew");
        }
        await checkWidths();
        await card("Garden Stew").evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("duplicates");
        await page.setViewportSize({width:390,height:910});
        await card("Garden Stew").evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("duplicates-mobile");
        await openRecipe(card("two.example"),"https://two.example/menu?item=stew");
        await page.setViewportSize({width:1440,height:990});
        const group = root.locator(".rp-group").filter({hasText:"Exact duplicate"}).first();
        await action("Compare PDFs",group);
        assert.equal(await dialog.locator(".rp-comparison section").count(),2);
        await checkWidths();
        await shot("comparison");
        await action("Done");
        await root.locator("[data-dismiss]").click();
        await page.setViewportSize({width:390,height:910});
        await shot("mobile");
        await group.locator(".rp-card").first().evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("mobile-group");
        await page.setViewportSize({width:1440,height:990});
        await action("Compare PDFs",group);
        await action("Keep This PDF",dialog.locator(".rp-comparison section").last());
        await group.getByText("Kept by you").waitFor();
        assert.equal(await root.locator("[data-state=trash] span").textContent(),"0");
        await action("Compare PDFs",group);
        await action("Undo keep");
        await group.getByText("Recommended to keep").waitFor();
        await tab("unlinked");
        assert.equal(await root.locator("[data-state=unlinked] span").textContent(),"5");
        assert.equal(await root.locator(".rp-card").count(),5);
        assert.equal(await recipeLink(root).count(),0);
        const unlinked = card("Garden Salad Copy");
        assert.equal(await unlinked.locator("[data-health=healthy]").textContent(),"Broken link");
        await action("Broken link",unlinked);
        assert.match(await dialog.innerText(),/No linked recipe/);
        assert.match(await dialog.innerText(),/Healthy/);
        await action("Cancel");
        await checkWidths();
        await page.setViewportSize({width:390,height:910});
        await card("Garden Salad Copy").evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        await shot("broken-links-mobile");
        await page.setViewportSize({width:1440,height:990});
        await tab("all");
        await action("Select",root);
        await root.locator("[data-pick]").selectOption("exact");
        await root.getByText(/1 selected/).waitFor();
        await root.locator("input[type=search]").fill("Orzo");
        assert.equal(await root.locator("[data-selected]").textContent(),"");
        await root.locator("[data-clear]").click();
        await action("Done selecting",root);
        await card("Lemon Parmesan Orzo").locator(".rp-more").click();
        await action("Rename PDF");
        await dialog.locator("input").fill("Lemon Orzo");
        await action("Save Changes");
        await card("Lemon Orzo").waitFor();
        await card("Lemon Orzo").locator(".rp-more").click();
        await action("Move to Trash");
        await dialog.getByText(/30 days/).waitFor();
        await shot("preview");
        await action("Cancel");
        await card("Lemon Orzo").locator(".rp-more").click();
        await action("Move to Trash");
        await action("Move to Trash");
        await dialog.getByText(/1 completed/).waitFor();
        await action("Done");
        await page.reload();
        await tab("trash");
        await card("Lemon Orzo").waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await checkWidths();
        await shot("trash");
        await openRecipe(card("Lemon Orzo"),orzoUrl);
        assert.equal(await root.locator("[data-state=trash] span").textContent(),"1");
        await action("Restore",card("Lemon Orzo"));
        await action("Restore");
        await dialog.getByText(/1 completed/).waitFor();
        await action("Done");
        await tab("all");
        await card("Lemon Orzo").waitFor();
        process.stdout.write(JSON.stringify({errors}));
    } catch (err) {
        console.error(err,errors,await root.innerText({timeout:1000}).catch(() => ""));
        await shot("failed");
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
