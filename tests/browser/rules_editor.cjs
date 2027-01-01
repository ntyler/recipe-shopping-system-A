const { chromium } = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { screens } = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const base = process.argv[2], errors = [], writes = [];
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({
            viewport: {width: 1920, height: 1020}, colorScheme: "dark", reducedMotion: "reduce", hasTouch: true,
        });
        page.setDefaultTimeout(6000);
        page.on("pageerror", e => errors.push(e.message));
        page.on("console", m => {
            if (["warning", "error"].includes(m.type())) errors.push(m.text().slice(0, 160));
        });
        let rejectNext = false, holdSave;
        await page.route("**/*", async route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            // Exercise the legacy dialog on its fallback path when the enhanced workspace cannot load.
            if (pathname === "/static/js/firebase-auth.js" || pathname === "/static/js/dietary-table.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (origin !== base) return route.fulfill({status:200,body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (request.method() !== "GET") {
                writes.push(pathname);
                if (!/^\/api\/(food_rules|rules_display)/.test(pathname)) return route.fulfill({json:{ok:true}});
                if (holdSave) await holdSave;
                if (rejectNext) {
                    rejectNext = false;
                    return route.fulfill({json:{ok:false, error:"Test save failed. Try again."}});
                }
            }
            return route.continue();
        });
        const shot = async name => {
            if (!screens) return;
            fs.mkdirSync(screens, {recursive:true});
            await page.screenshot({path:screens+"/rules-"+name+".png",animations:"disabled"});
        };
        const dialog = page.locator("#rulesEditorModal");
        const discard = page.locator("#rulesDiscardDialog");
        const nav = page.locator('[data-settings-section="rules-automation"]');
        const save = dialog.locator(".rules-editor-save");
        const cancel = dialog.locator(".rules-editor-cancel");
        const undo = dialog.locator('[data-history=undo]');
        const redo = dialog.locator('[data-history=redo]');
        const edit = key => page.locator('[data-rules-edit="'+key+'"]');
        const shown = el => el.waitFor({state:"visible"});
        const hidden = el => el.waitFor({state:"hidden"});
        const fit = async el => {
            const bounds = await el.evaluate(node => {
                const r = node.getBoundingClientRect();
                return [r.left, r.right, r.top, r.bottom, node.scrollWidth, node.clientWidth];
            });
            const [l,r,t,b,w,c] = bounds;
            assert.ok(l>=0 && r<=page.viewportSize().width+1 && t>=0 && b<=page.viewportSize().height+1 && w<=c+1,
                JSON.stringify({el:String(el),bounds,viewport:page.viewportSize()}));
        };
        const cases = [
            ["home_stores", "Home and Stores", "[data-rules-address-field=city]", "Indianapolis", "Carmel"],
            ["best_product_ranking", "Best Product Ranking", "[data-rules-row-label]", "Ingredient match", "Exact ingredient match"],
            ["saved_product_choices", "Saved Product Choices", "[data-rules-row-label]", "Best product", "Preferred product"],
            ["food_restrictions", "Food Restriction Rules", "[data-rules-food-label]", "Certified organic", "Organic only"],
        ];
        const open = async (key,title) => {
            await edit(key).click();
            await shown(dialog);
            assert.equal(await dialog.count(),1);
            assert.equal(await dialog.locator("#rulesEditorTitle").textContent(),"Edit "+title);
            assert.ok(await save.isDisabled() && await undo.isDisabled() && await redo.isDisabled());
            await fit(dialog);
            await fit(dialog.locator("#rulesEditorFields"));
            await fit(save);
        };
        const close = async key => {
            await hidden(dialog);
            assert.ok(await edit(key).evaluate(el => el === document.activeElement), "focus lost for "+key);
        };

        await page.goto(base + "/test-rules");
        await nav.click();
        await shown(edit("home_stores"));
        assert.equal(page.url(), base+"/#rulesCard");
        assert.equal(await page.title(),"Shopping List");
        assert.equal(await page.locator(".rules-edit-btn[data-rules-edit]").count(),4);
        assert.equal(await page.locator("#rulesCard [data-profile-command=organize]").count(),1);
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal, #webpack-dev-server-client-overlay").count(),0);
        await page.mouse.move(0,0);
        await shot("overview");
        const info = page.locator(".rules-impact").first();
        await info.locator("summary").click();
        assert.ok(await info.locator("p").isVisible());
        await info.locator("summary").click();
        for (const [key,title,selector,initial] of cases) {
            await open(key,title);
            await shot(key);
            assert.equal(await dialog.locator(selector).first().inputValue(),initial);
            await cancel.click();
            await close(key);
        }
        assert.equal(writes.filter(path=>path.includes("food_rules") || path.includes("rules_display")).length,0);

        for (const [key,title,selector,initial,updated] of cases) {
            const field = dialog.locator(selector).first();
            await open(key,title);
            await cancel.focus();
            await page.keyboard.press("Tab");
            assert.ok(await dialog.locator(".rules-editor-close").evaluate(el => el === document.activeElement));
            await page.keyboard.press("Shift+Tab");
            assert.ok(await cancel.evaluate(el => el === document.activeElement));
            await field.fill(updated);
            assert.ok(await save.isEnabled() && await undo.isEnabled());
            await undo.click();
            assert.equal(await field.inputValue(),initial);
            assert.ok(await save.isDisabled());
            await redo.click();
            assert.equal(await field.inputValue(),updated);
            await page.keyboard.press("Escape");
            await shown(discard);
            await discard.getByText("Keep Editing").click();
            assert.equal(await field.inputValue(),updated);
            await cancel.click();
            await shown(discard);
            await discard.getByRole("button",{name:"Discard Changes"}).click();
            await close(key);
            await open(key,title);
            assert.equal(await field.inputValue(),initial);
            await field.fill(updated);
            if (key === "home_stores") {
                const store = dialog.locator("[data-rules-store-key=target]");
                await store.check();
                await cancel.focus();
                await page.keyboard.press("Control+z");
                assert.ok(!await store.isChecked());
                await page.keyboard.press("Control+Shift+z");
                assert.ok(await store.isChecked());
            }
            if (key === "best_product_ranking") {
                const add = dialog.locator("[data-add-rule=text]");
                const notes = dialog.locator("[data-rules-row-value]");
                await add.click();
                assert.ok(await save.isDisabled());
                await dialog.locator("[data-rules-row-label]").last().fill("Size");
                await notes.last().fill("Look for the requested package size.");
                await dialog.locator(".rules-editor-delete-btn").last().click();
                await undo.click();
                assert.equal(await notes.last().inputValue(),"Look for the requested package size.");
                await notes.last().fill("Prefer the requested package size.");
                assert.ok(await redo.isDisabled());
                rejectNext = true;
                await save.click();
                await shown(dialog.getByText("Test save failed. Try again."));
                assert.equal(await field.inputValue(),updated);
                await shot("error");
            }
            if (key === "food_restrictions") {
                const add = dialog.locator("[data-add-rule=avoid]");
                const terms = dialog.locator("[data-rules-food-terms]").last();
                await add.click();
                await dialog.locator("[data-rules-food-label]").last().fill("No malt");
                await terms.fill(" , ; ");
                assert.ok(await save.isDisabled());
                await terms.fill("malt, barley malt");
                await dialog.locator(".rules-editor-delete-btn").last().click();
                await undo.click();
                assert.equal(await terms.inputValue(),"malt, barley malt");
            }
            const top = () => page.locator("[data-app-content]").evaluate(el=>el.scrollTop);
            const scroll = await top();
            const count = writes.length;
            let unlock;
            holdSave = new Promise(resolve => {unlock=resolve;});
            await save.click();
            await shown(dialog.getByRole("button",{name:"Saving…"}));
            assert.ok(await save.isDisabled());
            await dialog.locator("form").evaluate(form=>form.requestSubmit());
            unlock();
            holdSave = null;
            await close(key);
            assert.equal(writes.length,count+1);
            assert.ok(Math.abs(await top() - scroll) <= 1,"scroll changed after saving "+key);
            if (key === "food_restrictions") {
                assert.ok((await page.locator("#rulesEditorData").textContent()).includes(updated));
            } else assert.ok((await page.locator("#rulesCard").innerText()).includes(updated));
            await open(key,title);
            assert.equal(await field.inputValue(),updated);
            await dialog.locator(".rules-editor-close").click();
            await close(key);
        }
        await page.reload();
        await shown(edit("food_restrictions"));
        await open(...cases[2]);
        const label = dialog.locator("[data-rules-row-label]").first();
        const beforeTyping = await label.inputValue();
        await label.press("End");
        await page.keyboard.type(" extra");
        assert.equal(await label.inputValue(),beforeTyping+" extra");
        await label.press("Control+z");
        assert.equal(await label.inputValue(),beforeTyping);
        assert.ok(await save.isDisabled());
        await cancel.click();
        await close("saved_product_choices");
        for (const [key,title,selector,,updated] of cases) {
            await open(key,title);
            assert.equal(await dialog.locator(selector).first().inputValue(),updated);
            if (key === "home_stores") assert.ok(await dialog.locator("[data-rules-store-key=target]").isChecked());
            if (key === "best_product_ranking") assert.equal(await dialog.locator("[data-rules-row-label]").last().inputValue(),"Size");
            if (key === "food_restrictions") assert.equal(await dialog.locator("[data-rules-food-terms]").last().inputValue(),"malt, barley malt");
            await cancel.click();
            await close(key);
        }
        await page.locator('[data-settings-section="security"]').click();
        await hidden(edit("home_stores"));
        await nav.click();
        await open(...cases[3]);
        const prompt = dialog.locator("[data-rules-food-prompt=avoid]");
        await prompt.fill("Avoid dyes");
        await prompt.press("Enter");
        await dialog.locator("[data-consent]").check();
        await dialog.locator("[data-guide-action=generate]").click();
        await dialog.locator("[data-selected]").check();
        await dialog.locator("[data-guide-action=apply]").click();
        await shown(dialog.getByText(/1 rule added to your draft/));
        assert.equal(await dialog.locator("[data-jump-rule=avoid]").count(),1);
        const last = dialog.locator("[data-rules-food-label]").last();
        assert.equal(await last.inputValue(),"No dyes");
        await undo.click();
        assert.equal(await last.inputValue(),"No malt");
        await redo.click();
        await page.mouse.click(10,10);
        await shown(discard);
        await discard.getByRole("button",{name:"Discard Changes"}).click();
        await close("food_restrictions");
        await page.reload();
        await open(...cases[3]);
        assert.equal(await last.inputValue(),"No malt");
        await cancel.click();
        assert.equal(writes.filter(path=>path.endsWith("/suggest")).length,1);

        for (const [width,height,theme] of [[1280,800,"light"],[820,1024,"system"],[390,844,"dark"],[320,640,"light"],[740,360,"dark"]]) {
            await page.setViewportSize({width,height});
            await page.emulateMedia({colorScheme: width === 820 ? "light" : "dark"});
            await page.evaluate(pref => window.aiPantryTheme.setPreference(pref), theme);
            const card = page.locator("#rulesCard");
            assert.ok(await card.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            if (width === 390) {
                await edit("home_stores").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
                await shot("mobile-overview");
            }
            for (const [key,title] of cases) {
                await open(key,title);
                if (width === 1280 && key === "saved_product_choices") await shot("choices-light");
                if (width === 820 && key === "home_stores") await shot("tablet");
                if (width === 390 && key === "food_restrictions") await shot("mobile");
                if (width === 320 && key === "best_product_ranking") await shot("small");
                const footer = await save.boundingBox();
                await dialog.locator("#rulesEditorFields").evaluate(el => el.scrollTop = el.scrollHeight);
                assert.deepEqual(await save.boundingBox(),footer);
                await cancel.tap();
                await close(key);
            }
        }
        assert.equal(writes.filter(path=>path.endsWith("/suggest")).length,1);
        const action = name => dialog.locator("[data-guide-action="+name+"]");
        const consent = dialog.locator("[data-consent]");
        const card = dialog.locator("[data-card]").first();
        const reviewRules = dialog.locator("[data-rules-food-list=review] [data-rules-food-label]");
        const preferRules = dialog.locator("[data-rules-food-list=prefer] [data-rules-food-label]");
        await page.setViewportSize({width:1360,height:900});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await open(...cases[3]);
        await shot("intake");
        const required = dialog.locator("[data-rules-food-list=require] [data-rules-food-label]");
        const badges = dialog.locator(".diet-badge");
        const totals = dialog.locator("[data-totals]");
        const shopping = dialog.locator("[data-shopping]");
        const selected = card.locator("[data-selected]");
        const destination = card.locator("[data-destination]");
        const inlineUndo = dialog.locator("[data-undo-suggestions]");
        const manual = "  Organic only  ";
        await required.fill(manual);
        await action("example").last().click();
        await consent.check();
        await action("generate").click();
        await shown(card);
        const writesBeforePreview = writes.length;
        assert.ok(await action("apply").isDisabled());
        assert.match(await dialog.locator("[data-count]").textContent(),/0 of 1 suggestion selected/);
        await selected.check();
        assert.equal(await action("apply").textContent(),"Apply 1 Suggestion");
        for (const [key,title,effect] of [
            ["avoid","Avoid","excluded"], ["review","Review","flagged"],
            ["prefer","Prefer","rank higher"], ["require","Required","automatically"]
        ]) {
            await card.locator("[data-category]").selectOption(key);
            assert.ok((await destination.textContent()).includes("Will be added to "+title));
            assert.ok((await card.locator("[data-purpose]").textContent()).includes(effect));
            assert.ok((await totals.textContent()).includes(title+" · +1"));
        }
        await dialog.getByText("How this affects your shopping").click();
        assert.match(await shopping.innerText(),/Organic only/);
        assert.match(await shopping.innerText(),/Gluten-free \(New\)/);
        await selected.uncheck();
        assert.ok(!(await shopping.innerText()).includes("Gluten-free"));
        await selected.check();
        await shot("combined-effect");
        await dialog.getByText("How this affects your shopping").click();
        await shot("gluten-review");
        await action("apply").click();
        assert.equal(await required.first().inputValue(),manual);
        assert.equal(await required.last().inputValue(),"Gluten-free");
        assert.ok(await required.last().evaluate(el => el === document.activeElement));
        assert.match(await badges.innerText(),/AI Suggested/);
        await fit(dialog.locator(".diet-highlight"));
        await shot("gluten-applied");
        await inlineUndo.click();
        assert.equal(await badges.count(),0);
        assert.equal(await required.inputValue(),manual);
        assert.ok(await save.isEnabled());
        await redo.click();
        assert.equal(await dialog.locator(".diet-highlight").count(),1);
        assert.equal(writes.length,writesBeforePreview);
        await undo.click();
        await undo.click();
        assert.ok(await save.isDisabled());

        // One chosen replacement can supersede multiple existing rules.
        const avoided = dialog.locator("[data-rules-food-list=avoid] [data-rules-food-label]");
        const beforeReplace = await avoided.evaluateAll(inputs => inputs.map(input => input.value));
        await prompt.fill("Avoid dyes");
        await prompt.press("Enter");
        await consent.check();
        await action("generate").click();
        await selected.check();
        await card.locator("[data-label]").fill("Avoid preservatives");
        await card.locator("[data-terms]").fill("nitrates, nitrites");
        assert.ok(await action("apply").isDisabled());
        await card.locator("[data-resolution]").selectOption("keep");
        assert.ok(await action("apply").isDisabled());
        await card.locator("[data-resolution]").selectOption("replace");
        await card.locator("[data-confirm]").check();
        assert.match(await destination.innerText(),/Replace 2 rules/);
        assert.match(await totals.innerText(),/1 replacement/);
        assert.ok(!(await shopping.textContent()).includes("No nitrates"));
        await action("apply").click();
        assert.match(await badges.innerText(),/AI Updated/);
        assert.match(await dialog.locator("#rulesEditorStatus").innerText(),/2 rules replaced/);
        assert.equal(await avoided.count(),beforeReplace.length-1);
        await inlineUndo.click();
        assert.deepEqual(await avoided.evaluateAll(inputs => inputs.map(input => input.value)),beforeReplace);
        await redo.click();
        assert.equal(await avoided.last().inputValue(),"Avoid preservatives");
        assert.match(await badges.innerText(),/AI Updated/);
        await undo.click();
        assert.ok(await save.isDisabled());

        const priorRequests = writes.length;
        await dialog.locator("[data-rules-food-prompt=require]").fill("Hashimoto's disease");
        await dialog.locator("[data-suggest=require]").click();
        assert.equal(await dialog.locator("[data-kind]").inputValue(), "Medical condition");
        assert.equal(writes.length,priorRequests);
        assert.ok(await action("generate").isDisabled());
        await dialog.locator("[data-intake]").fill("Avoid dyes");
        await action("begin").click();
        assert.equal(await dialog.locator("[data-entry]").count(),2);
        await action("remove").last().click();
        await consent.check();
        await action("generate").click();
        await shown(card);
        assert.ok(!await card.locator("[data-selected]").isChecked());
        assert.ok(await action("all").isDisabled());
        assert.equal(await card.locator("[data-category]").inputValue(),"review");
        assert.equal(await card.locator("[data-terms]").inputValue(),"kelp, dulse");
        assert.ok(await dialog.getByRole("link",{name:/NIDDK/}).isVisible());
        await shot("review");
        assert.equal(await card.locator("[data-destination-profile]").inputValue(),"new");
        await card.locator("[data-destination-profile]").selectOption("");
        await card.locator("[data-selected]").check();
        await card.locator("[data-category]").selectOption("avoid");
        assert.ok(await action("apply").isDisabled());
        await card.locator("[data-confirm]").check();
        assert.ok(await action("apply").isEnabled());
        await card.locator("[data-terms]").fill("organic");
        assert.ok(await action("apply").isDisabled());
        assert.match(await card.locator("[data-conflict]").textContent(), /Contradiction/);
        await card.locator("[data-resolution]").selectOption("replace");
        await card.locator("[data-confirm]").check();
        assert.ok(await action("apply").isEnabled());
        await card.locator("[data-terms]").fill("nitrates, potassium nitrate");
        await card.locator("[data-resolution]").selectOption("merge");
        await card.locator("[data-confirm]").check();
        await action("apply").click();
        assert.match(await badges.innerText(),/Updated/);
        assert.ok(!(await badges.innerText()).includes("AI"), "Built-in guidance used no AI request");
        assert.match(await dialog.locator("#rulesEditorStatus").textContent(),/1 rule merged/);
        assert.match(await dialog.locator("[data-rules-food-list=avoid] [data-rules-food-terms]").nth(1).inputValue(),/potassium nitrate/);
        await undo.click();
        assert.ok(await save.isDisabled());
        await action("example").first().click();
        await dialog.locator("[data-intake]").fill("Avoid dyes");
        await action("begin").click();
        await consent.check();
        rejectNext = true;
        await action("generate").click();
        await shown(dialog.getByText("Test save failed. Try again."));
        await action("generate").click();
        await shown(card);
        assert.equal(await dialog.locator("[data-card]").count(),2);
        await action("all").click();
        assert.match(await dialog.locator("[data-count]").textContent(),/1 of 2 suggestions selected/);
        assert.ok(!await card.locator("[data-selected]").isChecked());
        await action("none").click();
        await card.locator("[data-destination-profile]").selectOption("");
        await card.locator("[data-selected]").check();
        const secondCard = dialog.locator("[data-card]").last();
        await secondCard.locator("[data-destination-profile]").selectOption("");
        await secondCard.locator("[data-category]").selectOption("prefer");
        await secondCard.locator("[data-label]").fill("Prefer local");
        await secondCard.locator("[data-terms]").fill("local");
        await secondCard.locator("[data-selected]").check();
        assert.match(await secondCard.locator("[data-purpose]").innerText(),/Prefer local.*local/);
        assert.equal(await action("apply").textContent(),"Apply 2 Suggestions");
        await action("apply").click();
        assert.equal(await reviewRules.count(),1);
        assert.equal(await preferRules.count(),1);
        assert.equal(await badges.count(),2);
        await dialog.locator("[data-jump-rule=prefer]").click();
        assert.ok(await preferRules.evaluate(el=>el===document.activeElement));
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await dialog.locator("[data-jump-rule=review]").click();
        await fit(dialog.locator("#rulesEditorFields"));
        await fit(inlineUndo);
        await shot("applied-mobile");
        await undo.click();
        assert.equal(await reviewRules.count(),0);
        assert.equal(await preferRules.count(),0);
        assert.equal(await badges.count(),0);
        await redo.click();
        assert.equal(await badges.count(),2);
        const saving = page.waitForRequest(req => req.url()===base+"/api/food_rules" && req.method()==="POST");
        await save.click();
        const payload = (await saving).postDataJSON();
        for (const row of Object.values(payload.food_rules).flat())
            assert.deepEqual(Object.keys(row).sort(),["label","terms"]);
        assert.ok(!JSON.stringify(payload).includes("Hashimoto"));
        await close("food_restrictions");
        await page.reload();
        await open(...cases[3]);
        assert.equal(await badges.count(),0);
        assert.equal(await reviewRules.inputValue(),"Review concentrated iodine sources");
        assert.equal(await preferRules.inputValue(),"Prefer local");
        assert.equal(await dialog.locator("[data-intake]").inputValue(),"");
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await action("example").first().click();
        await fit(dialog.locator("#rulesEditorFields"));
        await shot("intake-mobile");
        await consent.check();
        await action("generate").click();
        await shown(card);
        await fit(dialog.locator("#rulesEditorFields"));
        await shot("review-mobile");
        await card.locator("[data-selected]").check();
        assert.ok(await action("apply").isDisabled());
        await action("delete").first().click();
        assert.equal(await dialog.locator("[data-card]").count(),0);
        assert.equal(await totals.innerText(),"");
        assert.ok(await action("apply").isDisabled());
        await cancel.click();
        assert.equal(await reviewRules.count(),1);
        assert.ok(await save.isDisabled());
        await cancel.click();
        await close("food_restrictions");
        const explanation = await page.evaluate(()=>renderProductCandidateOption({
            id:"kelp",product_name:"Broth",food_rule_status:{checks:[
                {category:"review",outcome:"review",label:"Seaweed",term:"kelp",source:"Ingredients"},
                {category:"prefer",outcome:"preferred",label:"Local",term:"local",source:"Product name"}
            ]}
        },"","broth","store"));
        assert.ok(explanation.includes("⚠ Review") && explanation.includes("kelp · Ingredients"));
        assert.ok(explanation.includes("✓ Preferred"));

        // A missing guide must not disable manual editing or lose saved rules.
        await page.route("**/static/js/dietary-guide.js*", route =>
            route.fulfill({contentType:"text/javascript", body:""}));
        await page.reload();
        await open(...cases[3]);
        const foodLists = dialog.locator("[data-rules-food-list]");
        assert.equal(await foodLists.count(),4);
        assert.equal(await dialog.locator("[data-suggest], [data-intake]").count(),0);
        await shown(dialog.getByText(/AI suggestions are unavailable/));
        await reviewRules.fill("Edited manually");
        assert.ok(await save.isEnabled());
        await undo.click();
        assert.equal(await reviewRules.inputValue(),"Review concentrated iodine sources");
        assert.ok(await save.isDisabled());
        await cancel.click();
        await close("food_restrictions");

        // A cached page may also lack the guide footer and newer categories.
        await page.locator(".diet-submit").evaluate(button => button.remove());
        await page.locator("#rulesEditorData").evaluate(el => {
            const data = JSON.parse(el.textContent);
            delete data.dietary_kinds;
            delete data.food_rules.review;
            delete data.food_rules.prefer;
            el.textContent = JSON.stringify(data);
        });
        await open(...cases[3]);
        assert.deepEqual(await foodLists.evaluateAll(lists => lists.map(list => list.dataset.rulesFoodList)), ["require","avoid"]);
        await dialog.locator("[data-add-rule=avoid]").click();
        await undo.click();
        assert.ok(await save.isDisabled());
        await cancel.click();
        await close("food_restrictions");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error);process.exitCode=1;});
