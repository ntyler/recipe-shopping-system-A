const { chromium } = require(process.argv[1]);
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
            if (pathname === "/static/js/firebase-auth.js")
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
        assert.equal(await page.locator(".rules-edit-btn").count(),4);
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
            assert.ok((await page.locator("#rulesCard").innerText()).includes(updated));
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
        await shown(dialog.getByText(/stay in this draft/));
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
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error);process.exitCode=1;});
