const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {screens,size} = JSON.parse(fs.readFileSync(0,"utf8"));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [], base = process.argv[2];
    const page = await browser.newPage({viewport:{width:1920,height:1080},hasTouch:true,reducedMotion:"reduce"});
    page.setDefaultTimeout(5000);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{ if (["warning","error"].includes(m.type())) errors.push(m.text().slice(0,160)); });
    await page.route("**/*", async route=>{
        const req=route.request(), {origin,pathname}=new URL(req.url());
        if (pathname==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin!==base) return route.fulfill({body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (req.method()!=="GET") {
            if (pathname.includes("food_rules") || /openai|dietary|suggest/.test(pathname)) writes.push(pathname);
            if (pathname!=="/api/food_rules") return route.fulfill({json:{ok:true}});
        }
        return route.continue();
    });
    const root = page.locator("#rulesCard .dp-private");
    const card = page.locator("#rulesCard .food-dashboard");
    const editor = page.locator("#rulesEditorModal");
    const find = css => root.locator(css);
    const group = text => find(".fd-group").filter({has:page.locator(".fd-line > .fd-disclose .fd-name").getByText(text,{exact:true})}).first();
    const header = g => g.locator(":scope > .fd-line .fd-disclose");
    const button = g => g.locator(":scope > .fd-line .fd-more");
    const menu = find("[role=menu]");
    const action = async (g,key) => {
        await button(g).click();
        await menu.locator("[data-profile-command="+key+"]").click();
    };
    const category = key=>find("[data-profile-view="+key+"]").click();
    const search = find("[data-filter=search]");
    const status = find("[data-filter=status]");
    const clear = ()=>find("[data-clear]").click();
    const save = async () => {
        await editor.locator(".rules-editor-save").click();
        await editor.waitFor({state:"hidden"});
        await find("[data-metric=active]").waitFor();
    };
    const cancel = ()=>editor.locator(".rules-editor-cancel").click();
    const shot = async (name,anchor=card) => {
        await page.mouse.move(0,0);
        await anchor.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const bad = await page.locator("#rulesCard,.fd-line,.fd-actions,.fd-stats,.fd-filters,.fd-list,.fd-detail").evaluateAll(
            els=>els.filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>e.className));
        assert.deepEqual(bad,[], name);
        if (!screens) return;
        fs.mkdirSync(screens,{recursive:true});
        await page.screenshot({path:screens+"/"+name+".png",animations:"disabled"});
    };
    const fitMenu = async () => {
        await menu.waitFor();
        assert.ok(await menu.evaluate(el=>{
            const {left,top,bottom,right}=el.getBoundingClientRect();
            return left>=0 && right<=innerWidth && top>=0 && bottom<=innerHeight &&
                el.contains(document.elementFromPoint(left+15,top+15));
        }));
    };
    try {
        await page.goto(base+"/test-rules");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await find("[data-metric=active]").waitFor();
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.title(),"Shopping List");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        if (size!==undefined) {
            assert.equal(await find("[data-metric=active] b").innerText(),String(size));
            assert.equal(await find(".fd-rule").count(),0);
            if (!size) {
                assert.match(await find(".fd-list").innerText(),/No food restriction rules yet/);
                assert.ok(await find("[data-profile-command=organize]").isDisabled());
                await category("types");
                await find("[data-expand=all]").click();
                assert.match(await find(".fd-list").innerText(),/No required rules/);
            } else {
                await search.fill("item 499");
                assert.equal(await find(".fd-rule").count(),1);
                await clear();
                await find("[data-expand=all]").click();
                assert.equal(await find(".fd-rule").count(),size);
            }
            process.stdout.write(JSON.stringify({errors,writes}));
            return;
        }
        assert.equal(await find(".fd-group").count(),8);
        assert.equal(await find(".fd-rule").count(),0);
        assert.deepEqual(await find(".fd-stats b").allTextContents(),["6","17","1","13","2","1","3","0"]);
        assert.equal(await find(".fd-alerts").isVisible(),false);
        const layout=await page.locator("#rulesCard .rules-group").evaluateAll(els=>els.map(e=>e.getBoundingClientRect().toJSON()));
        assert.equal(layout[0].top,layout[2].top);
        assert.ok(layout[3].width>layout[0].width*3 && layout[3].top>layout[0].bottom);
        await shot("overview",page.locator("#rulesCard"));
        await shot("desktop");
        const additives = group("Preservatives & Additives"), organic = group("Organic");
        const first = additives.locator(".fd-rule").first();
        await header(additives).click();
        assert.equal(await additives.locator(".fd-rule").count(),8);
        assert.doesNotMatch(await additives.innerText(),/Matching terms|Previously Saved/);
        await shot("expanded");
        await header(first).click();
        assert.match(await first.innerText(),/Matching terms/);
        await header(first).click();
        await search.fill("hfcs");
        assert.match(await root.innerText(),/No corn syrup/);
        assert.equal(await find(".fd-group").count(),1);
        await search.fill("gluten-free");
        assert.equal(await find(".fd-group").count(),2);
        assert.match(await find(".fd-result").innerText(),/1 matching rule/);
        await search.fill("XYZ missing");
        assert.match(await root.innerText(),/No matching restrictions/);
        await search.fill("Required");
        assert.match(await root.innerText(),/Certified organic/);
        await clear();
        assert.equal(await header(additives).getAttribute("aria-expanded"),"true");
        assert.equal(await header(organic).getAttribute("aria-expanded"),"false");
        await find("[data-metric=profiles]").click();
        assert.equal(await find(".fd-group").count(),6);
        await find("[data-metric=prefer]").click();
        assert.equal(await find(".fd-group").count(),1);
        await status.selectOption("inactive");
        assert.match(await find(".fd-list").innerText(),/Plant-Based/);
        await clear();
        await status.selectOption("unassigned");
        await find("[data-expand=all]").click();
        assert.match(await find(".fd-list").innerText(),/No chocolate liquor/);
        await clear();
        await category("types");
        await find("[data-expand=all]").click();
        await shot("rule-types");
        assert.equal(await find(".fd-rule").count(),18);
        assert.equal(await find(".fd-rule").filter({hasText:"Check gluten-free label"}).count(),1);
        await status.selectOption("independent");
        assert.equal(await find(".fd-rule").count(),3);
        await clear();
        await find("[data-filter=profile]").selectOption({label:"Plant-Based"});
        assert.equal(await find(".fd-rule").count(),2);
        await clear();
        await find("[data-expand=none]").click();
        assert.equal(await find(".fd-rule:visible").count(),0);
        await category("profiles");
        await button(organic).press("ArrowDown");
        await fitMenu();
        await page.keyboard.press("End");
        assert.equal(await page.evaluate(()=>document.activeElement.textContent),"Remove Dietary Profile");
        await page.keyboard.press("Escape");
        assert.ok(await button(organic).evaluate(el=>document.activeElement===el));
        await button(organic).click();
        await root.locator("h3").click();
        assert.ok(await menu.isHidden());
        await action(additives,"manage");
        assert.ok(await editor.locator("[data-link]").first().evaluate(el=>el===document.activeElement));
        await editor.locator("[data-profile-command=back]").click();
        await cancel();
        await action(first,"independence");
        assert.ok(await editor.locator("[data-independent]").isChecked());
        await editor.locator("[data-profile-command=back]").click();
        await cancel();
        await action(first,"remove-rule");
        assert.match(await editor.innerText(),/Remove this rule everywhere/);
        await editor.locator("[data-profile-command=back]").click();
        await cancel();
        await find("[data-expand=none]").click();
        for (const [width,height] of [[1440,900],[1280,800],[768,1024],[390,844],[360,800]]) {
            await page.setViewportSize({width,height});
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),[1280,390].includes(width)?"light":"dark");
            await shot("width-"+width);
            if (width===390) {
                await find("[data-show-filters]").tap();
                await status.selectOption("inactive");
                assert.equal(await find(".fd-group").count(),1);
                await clear();
                await find("[data-show-filters]").tap();
                assert.ok(await status.isHidden());
                await shot("mobile-groups",find(".dp-toolbar"));
            }
            await header(additives).tap();
            await button(first).tap();
            await fitMenu();
            if (width===390 && screens) await page.screenshot({path:screens+"/mobile-menu.png"});
            await menu.locator("[data-local=why]").tap();
            assert.ok(await first.locator(".dp-why p").first().isVisible());
            await shot("details-"+width,first);
            await header(first).tap();
            await header(additives).tap();
        }
        assert.deepEqual(writes,[]);
        await page.setViewportSize({width:1440,height:900});
        await find("[data-filter=profile]").selectOption({label:"Preservatives & Additives"});
        await header(additives).click();
        await action(first,"edit-rule");
        const field = editor.locator("[data-rules-food-list=avoid] [data-rules-food-label]").first();
        assert.ok(await field.evaluate(el=>el===document.activeElement));
        await field.fill("Skip citric acid");
        await save();
        assert.equal(await find(".fd-group").count(),1);
        assert.match(await additives.innerText(),/Skip citric acid/);
        await clear();
        await find("[data-rules-edit]").click();
        for (const [label,terms] of [["Exclude organic","organic"],["Skip nitrates","nitrates, sodium nitrate, nitrate"]]) {
            await editor.locator("[data-add-rule=avoid]").click();
            const row=editor.locator("[data-rules-food-list=avoid] [data-rules-food-row]").last();
            await row.locator("input").fill(label);
            await row.locator("textarea").fill(terms);
        }
        await save();
        assert.match(await find(".fd-alerts").innerText(),/1 potential conflict/);
        assert.match(await find(".fd-alerts").innerText(),/1 possible duplicate/);
        await find("[data-review=conflict]").click();
        assert.match(await find(".fd-result").innerText(),/2 matching rules/);
        await find("[data-review=duplicate]").click();
        assert.match(await find(".fd-result").innerText(),/2 matching rules/);
        await clear();
        await find("[data-expand=none]").click();
        await shot("issues");
        assert.ok(!await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]).includes("Preservatives & Additives")));
        process.stdout.write(JSON.stringify({errors,writes}));
    } catch(e) {
        console.error(errors,await root.innerText({timeout:250}).catch(()=>"No dashboard"));
        throw e;
    } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
