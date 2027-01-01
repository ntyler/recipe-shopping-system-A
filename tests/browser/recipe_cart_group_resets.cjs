const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const cookie = JSON.parse(require("node:fs").readFileSync(0,"utf8"));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844},hasTouch:true,reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(15000);
    page.on("pageerror",error => errors.push(error.stack));
    page.on("console",message => { if (message.type() === "error") errors.push(message.text()); });
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route("**/*",route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#currentRecipeUrlLogCard.rl");
    const card = root.locator('.rl-card[data-recipe-url="https://example.com/dish5"]');
    const dialog = root.locator(".rl-review");
    const group = (kind,count) => dialog.getByRole("button",{name:"Reset all "+kind+" ingredients ("+count+")",exact:true});
    const groups = dialog.locator(".rl-reset-groups");
    const expandAll = groups.getByRole("button",{name:"Expand all",exact:true});
    const collapseAll = groups.getByRole("button",{name:"Collapse all",exact:true});
    const selection = () => groups.locator("input").evaluateAll(inputs =>
        inputs.map(input => [input.checked,input.indeterminate]));
    async function expanded(...names) {
        for (const name of ["Added","Removed","Modified"]) {
            const open = names.includes(name);
            assert.equal(await toggle(name).getAttribute("aria-expanded"),String(open));
            assert.equal(await groups.getByRole("group",{name:name+" ingredients",exact:true}).isVisible(),open);
        }
        assert.equal(await collapseAll.isDisabled(),names.length === 0);
        assert.equal(await expandAll.isDisabled(),names.length === await groups.locator(".rl-reset-toggle:enabled").count());
    }
    const toggle = name => groups.getByRole("button",{name:new RegExp("^"+name+" ")});
    const choice = name => groups.getByRole("checkbox",{name,exact:true});
    const selectAll = kind => choice("Select all "+kind+" ingredients");
    const deselectAll = kind => choice("Deselect all "+kind+" ingredients");
    const selectEverything = choice("Select all ingredients");
    const deselectEverything = choice("Deselect all ingredients");
    const selected = count => dialog.getByRole("button",{name:"Reset selected ("+count+")",exact:true});
    const line = name => dialog.locator("details:visible").filter({hasText:name});
    async function counts(added,removed,modified) {
        for (const [kind,n] of Object.entries({added,removed,modified})) {
            const button = group(kind,n);
            await button.waitFor();
            assert.equal(await button.isEnabled(),n>0);
        }
        assert.equal(await dialog.locator("footer input").inputValue(),"4");
    }
    async function saveAndOpen() {
        await dialog.locator("[data-apply]:enabled").tap();
        await dialog.waitFor({state:"hidden"});
        await card.locator(".in-cart").tap();
        await line("Shrimp").waitFor();
    }
    async function shot(name) {
        if (process.env.RECIPE_SCREENSHOTS) await dialog.screenshot({
            path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
        });
    }
    try {
        await page.goto(base+"/recipes#recipesPage",{waitUntil:"domcontentloaded",timeout:30000});
        await card.waitFor();
        assert.equal(new URL(page.url()).pathname,"/recipes");
        assert.match(await page.title(),/Recipes|AI Pantry/);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await card.locator(".in-cart").tap();
        await counts(2,2,2);
        await expanded("Removed");
        for (const [width,height] of [[390,844],[320,568],[1440,960]]) {
            await page.setViewportSize({width,height});
            const overflow = await dialog.evaluate(el=>[el,...el.querySelectorAll(".rl-reset-groups,.rl-reset-groups button,footer")]
                .filter(node=>node.scrollWidth>node.clientWidth+1 || node.getBoundingClientRect().bottom>innerHeight+1)
                .map(node=>[node.className,node.clientWidth,node.scrollWidth,node.getBoundingClientRect().bottom]));
            assert.deepEqual(overflow,[]);
            await shot("groups-"+width);
        }
        // The master checkbox covers collapsed groups without expanding them.
        await selectEverything.press("Space");
        await selected(6).waitFor();
        assert.equal(await toggle("Added").getAttribute("aria-expanded"),"false");
        assert.equal(await toggle("Modified").getAttribute("aria-expanded"),"false");
        assert.equal(await groups.locator(".rl-reset-options > div input:checked").count(),6);
        assert.ok(await deselectAll("removed").isChecked());
        await shot("all-desktop");
        await deselectAll("removed").click();
        await selected(4).waitFor();
        assert.ok(await selectEverything.evaluate(input=>input.indeterminate));
        await selectEverything.click();
        await selected(6).waitFor();
        await deselectEverything.click();
        await dialog.locator("[data-open-list]").waitFor();
        assert.equal(await groups.locator(":checked,:indeterminate").count(),0);
        // Selections survive collapse and can span multiple open groups.
        await toggle("Added").click();
        await choice("Cilantro").press("Space");
        assert.ok(await selectAll("added").evaluate(input=>input.indeterminate));
        await selectAll("added").press("Space");
        assert.ok(await deselectAll("added").isChecked());
        assert.ok(await choice("Avocado").isChecked());
        await toggle("Added").click();
        await toggle("Removed").click();
        await choice("Onion").waitFor({state:"hidden"});
        await selected(2).waitFor();
        assert.equal(await dialog.locator("[data-open-list]").isVisible(),false);
        await dialog.getByRole("button",{name:"Clear selection",exact:true}).click();
        await dialog.locator("[data-open-list]").waitFor();
        assert.equal(await groups.locator(":checked").count(),0);
        await toggle("Added").click();
        await selectAll("added").click();
        await toggle("Removed").click();
        await selectAll("removed").click();
        await selected(4).waitFor();
        await deselectAll("removed").click();
        await selected(2).waitFor();
        assert.ok(await deselectAll("added").isChecked());
        assert.equal(await choice("Onion").isChecked(),false);
        assert.equal(await choice("Calamari rings").isChecked(),false);
        await selectAll("removed").click();
        await choice("Calamari rings").uncheck();
        assert.ok(await selectAll("removed").evaluate(input=>input.indeterminate));
        await shot("group-selection-desktop");
        // Exclude one ingredient from each group, then preview the other three.
        await selectEverything.click();
        await selected(6).waitFor();
        await choice("Avocado").uncheck();
        await choice("Calamari rings").uncheck();
        await toggle("Modified").click();
        await choice("Lemon juice").uncheck();
        assert.ok(await selectEverything.evaluate(input=>input.indeterminate));
        await selected(3).waitFor();
        await expanded("Added","Removed","Modified");
        const exceptions = await selection();
        await collapseAll.press("Space");
        await expanded();
        assert.deepEqual(await selection(),exceptions);
        await selected(3).waitFor();
        await shot("collapsed-desktop");
        await expandAll.press("Enter");
        await expanded("Added","Removed","Modified");
        assert.deepEqual(await selection(),exceptions);
        assert.equal(await choice("Avocado").isChecked(),false);
        assert.equal(await choice("Onion").isChecked(),true);
        await shot("selected-desktop");
        await selected(3).click();
        await counts(1,1,1);
        await expanded("Added","Removed","Modified");
        assert.equal(await groups.locator(":checked").count(),0);
        assert.equal(await groups.locator(":indeterminate").count(),0);
        assert.equal(await line("Cilantro").count(),0);
        assert.equal(await line("Calamari rings").count(),0);
        assert.match(await line("Onion").innerText(),/⅛ cup/);
        assert.match(await line("Shrimp").innerText(),/Buy 2 oz/);
        assert.match(await line("Lemon juice").innerText(),/Buy ¾ cup/);
        await line("Avocado").waitFor();
        await dialog.locator("footer [data-close]").click();
        await card.locator(".in-cart").click();
        await counts(2,2,2);
        // Cancel discards the preview, but keeps the checks and layout.
        await expanded("Added","Removed","Modified");
        await selected(3).waitFor();
        assert.deepEqual(await selection(),exceptions);
        await toggle("Removed").click();
        await choice("Avocado").check();
        await selected(4).waitFor();
        const remembered = await selection();
        await dialog.locator("header [data-close]").click();
        await dialog.waitFor({state:"hidden"});

        // A different recipe still opens Removed by default. Changing that
        // layout must not overwrite the first recipe's choices.
        const other = root.locator('.rl-card[data-recipe-url="https://example.com/dish0"]');
        await other.locator(".rl-cart").click();
        await line("crema").locator("summary").click();
        await line("crema").getByRole("button",{name:/Remove crema/i}).click();
        await group("removed",1).waitFor();
        await expanded("Removed");
        assert.equal(await groups.locator(":checked,:indeterminate").count(),0);
        await collapseAll.click();
        await dialog.locator("footer [data-close]").click();
        await dialog.waitFor({state:"hidden"});

        await page.reload({waitUntil:"domcontentloaded",timeout:30000});
        await card.locator(".in-cart").click();
        await counts(2,2,2);
        await expanded("Added","Modified");
        await selected(4).waitFor();
        assert.deepEqual(await selection(),remembered);
        assert.ok(await deselectAll("added").isChecked());
        assert.ok(await choice("Shrimp").isChecked());
        assert.equal(await choice("Lemon juice").isChecked(),false);
        await shot("remembered-desktop");
        await dialog.getByRole("button",{name:"Clear selection",exact:true}).click();
        await dialog.locator("[data-open-list]").waitFor();
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        await card.locator(".in-cart").click();
        await counts(2,2,2);
        assert.equal(await groups.locator(":checked,:indeterminate").count(),0);
        await dialog.locator("[data-open-list]").waitFor();
        await shot("reopened-desktop");
        await group("added",2).click();
        await counts(0,2,2);
        assert.equal(await line("Cilantro").count(),0);
        assert.equal(await line("Avocado").count(),0);
        assert.match(await line("Shrimp").innerText(),/6 oz/);
        await dialog.locator("footer [data-close]").click();
        await card.locator(".in-cart").click();
        await counts(2,2,2);
        await page.setViewportSize({width:390,height:844});
        await expanded("Added","Modified");
        await shot("reopened-phone");
        // Replacing a removed recipe ingredient is a single modification,
        // even before the replacement has been saved.
        await dialog.getByRole("button",{name:/Add ingredient/}).tap();
        const form = dialog.locator(".rl-ingredient-form");
        await form.getByLabel("Ingredient").fill("Onion");
        await form.getByLabel("Amount").fill("1/2 cup");
        await form.getByRole("button",{name:"Add",exact:true}).tap();
        await counts(2,1,3);
        assert.equal(await dialog.getByText("Onion removed").count(),0);
        await selectEverything.tap();
        await selected(6).waitFor();
        await shot("all-phone");
        await deselectEverything.tap();
        await dialog.locator("[data-apply]:visible").waitFor();
        assert.equal(await groups.locator(":checked,:indeterminate").count(),0);
        // Reset a saved total and a draft replacement in the same group.
        await toggle("Added").tap();
        await selectAll("modified").tap();
        await selected(3).waitFor();
        await deselectAll("modified").tap();
        await dialog.locator("[data-apply]:visible").waitFor();
        assert.equal(await groups.locator(":checked").count(),0);
        await selectAll("modified").tap();
        await choice("Lemon juice").tap();
        assert.ok(await selectAll("modified").evaluate(input=>input.indeterminate));
        assert.ok(await choice("Onion").isChecked());
        assert.ok(await choice("Shrimp").isChecked());
        await selected(2).waitFor();
        assert.equal(await dialog.locator("[data-apply]").isVisible(),false);
        assert.equal(await choice("Lemon juice").isChecked(),false);
        await shot("selected-phone");
        const partial = await selection();
        await expanded("Modified");
        await collapseAll.tap();
        await expanded();
        await selected(2).waitFor();
        assert.deepEqual(await selection(),partial);
        await shot("collapsed-phone");
        await expandAll.tap();
        await expanded("Added","Removed","Modified");
        assert.deepEqual(await selection(),partial);
        await page.setViewportSize({width:320,height:568});
        assert.ok(await dialog.evaluate(el=>[el,...el.querySelectorAll(".rl-reset-groups,footer")]
            .every(node=>node.scrollWidth<=node.clientWidth+1)));
        await collapseAll.tap();
        await expanded();
        assert.deepEqual(await selection(),partial);
        await shot("selected-320");
        await selected(2).tap();
        await counts(2,1,1);
        await expanded();
        assert.match(await line("Lemon juice").innerText(),/Buy ¾ cup/);
        assert.match(await line("Onion").innerText(),/Buy ⅛ cup/);
        assert.match(await line("Shrimp").innerText(),/Buy 2 oz/);
        await page.setViewportSize({width:390,height:844});
        await group("modified",1).tap();
        await counts(2,1,0);
        assert.match(await line("Onion").innerText(),/Buy ⅛ cup/);
        await dialog.locator("footer [data-close]").tap();
        await card.locator(".in-cart").tap();
        await counts(2,2,2);
        await expanded();
        // The draft replacement was discarded. Only the existing modification
        // is still in the same group and eligible to be remembered.
        await selected(1).waitFor();
        await toggle("Modified").tap();
        assert.ok(await choice("Shrimp").isChecked());
        assert.equal(await groups.locator('.rl-reset-options > div input:checked').count(),1);
        await dialog.getByRole("button",{name:"Clear selection",exact:true}).tap();
        await toggle("Modified").tap();
        await toggle("Added").tap();
        await group("removed",2).tap();
        await counts(2,0,2);
        await line("Onion").waitFor();
        await line("Calamari rings").waitFor();
        await shot("restored-removed");
        await saveAndOpen();
        await counts(2,0,2);
        await expanded("Added");
        // An edited addition still belongs to Added. Keep that edit and a
        // new pending removal while resetting both previously modified totals.
        await line("Cilantro").locator("summary").tap();
        await dialog.getByRole("textbox",{name:"Whole list total for Cilantro"}).fill("1 cup");
        await line("Cilantro").getByRole("button",{name:"Set total"}).tap();
        await line("Cilantro").getByText("Buy 1 cup",{exact:true}).waitFor();
        await counts(2,0,2);
        await line("Onion").locator("summary").tap();
        await line("Onion").getByRole("button",{name:/Remove Onion/}).tap();
        await counts(2,1,2);
        await group("modified",2).tap();
        await counts(2,1,0);
        assert.match(await line("Shrimp").innerText(),/Buy 2 oz/);
        assert.match(await line("Lemon juice").innerText(),/Buy ½ cup/);
        assert.match(await line("Cilantro").innerText(),/Buy 1 cup/);
        assert.equal(await line("Onion").count(),0);
        await saveAndOpen();
        await counts(2,1,0);
        await selectEverything.tap();
        await selected(3).waitFor();
        await expandAll.tap();
        await expanded("Added","Removed");
        assert.ok(await toggle("Modified").isDisabled());
        assert.ok(await deselectAll("added").isChecked());
        assert.ok(await deselectAll("removed").isChecked());
        await choice("Avocado").tap();
        assert.ok(await selectEverything.evaluate(input=>input.indeterminate));
        await shot("all-except-phone");
        await collapseAll.tap();
        await expanded();
        const mobileSelection = await selection();
        await dialog.locator("header [data-close]").tap();
        await dialog.waitFor({state:"hidden"});
        await card.locator(".in-cart").tap();
        await counts(2,1,0);
        await expanded();
        await selected(2).waitFor();
        assert.deepEqual(await selection(),mobileSelection);
        await expandAll.tap();
        await shot("remembered-phone");
        await selected(2).tap();
        await counts(1,0,0);
        await saveAndOpen();
        await counts(1,0,0);
        await expanded("Added");
        assert.equal(await groups.locator(":checked,:indeterminate").count(),0);
        await dialog.locator("[data-open-list]").waitFor();
        assert.equal(await line("Cilantro").count(),0);
        await line("Onion").waitFor();
        await line("Avocado").waitFor();
        await group("added",1).tap();
        await saveAndOpen();
        assert.equal(await dialog.locator(".rl-reset-groups button").count(),0);
        assert.equal(await groups.locator("input").count(),0);
        assert.equal(await dialog.locator("footer input").inputValue(),"4");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("error").catch(()=>{});
        console.error(errors,error.message,await dialog.innerText({timeout:500}).catch(()=>""));
        process.exitCode=1;
    } finally { await browser.close(); }
})();
