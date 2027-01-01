const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {screens,rid,sweet,seaweed,paused} = JSON.parse(fs.readFileSync(0,"utf8"));
(async()=>{
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1500,height:1020},reducedMotion:"reduce"});
    page.setDefaultTimeout(5000);
    const errors=[], requests=[], writes=[], base=process.argv[2];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{if (["error","warning"].includes(m.type())) errors.push(m.text().slice(0,140));});
    let offline = false;
    await page.route("**/*",async route=>{
        const req=route.request(), {origin,pathname}=new URL(req.url());
        if (pathname==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin!==base) return route.fulfill({body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (req.method()!=="GET") {
            if (pathname==="/api/food_rules") writes.push(req.postDataJSON());
            else if (pathname==="/api/food_rules/suggest") {
                requests.push(req.postDataJSON());
                if (offline) return route.fulfill({json:{ok:false,error:"Offline"}});
            } else return route.fulfill({json:{ok:true}});
        }
        return route.continue();
    });
    const dashboard = page.locator("#rulesCard .dp-private");
    const modal = page.locator("#rulesEditorModal");
    const field = key=>modal.locator("[data-"+key+"]");
    const action = key=>field("guide-action="+key);
    const command = key=>dashboard.locator("[data-table-action="+key+"]");
    const view = key=>dashboard.locator("[data-profile-view="+key+"]").click();
    const primary = field("destination-profile");
    const ask = async (text,trigger=dashboard.locator(".fd-tools [data-ask]"))=>{
        await trigger.click();
        await field("intake").fill(text);
        await action("begin").click();
        await field("consent").check();
        await action("generate").click();
        await (offline?action("manual"):primary).waitFor();
    };
    const cancel = ()=>modal.locator(".rules-editor-cancel").click();
    const shot = async name=>{
        await modal.locator(".dp-picker").evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
        for (const el of [modal,modal.locator("#rulesEditorFields"),modal.locator(".dp-picker")])
            assert.ok(await el.evaluate(e=>e.scrollWidth<=e.clientWidth+1),name+" overflow "+el);
        if (screens) {
            fs.mkdirSync(screens,{recursive:true});
            await modal.screenshot({path:screens+"/"+name+".png",animations:"disabled"});
        }
    };
    try {
        await page.goto(base+"/test-rules");
        await page.evaluate(()=>sessionStorage.setItem("pantry.ruleLayout","table"));
        await page.locator('[data-settings-section="rules-automation"]').click();
        await dashboard.locator(".fd-tools [data-ask]").waitFor();
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.title(),"Shopping List");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        const active=dashboard.locator("[data-metric=active] b");
        const count=Number(await active.innerText());
        const existing=dashboard.locator('tr[data-rid="'+rid+'"]');

        // Resolve the screenshot scenario without replacing or duplicating the saved rule.
        await dashboard.locator("[data-filter=search]").fill("zzz");
        assert.equal(await existing.count(),0);
        await ask("Hashimoto's");
        assert.equal(await primary.inputValue(),"new");
        assert.equal(await field("profile-name").inputValue(),"Hashimoto’s Disease");
        assert.match(await field("associations").innerText(),/Seaweed/);
        assert.equal(await field("resolution").inputValue(),"link");
        assert.equal(await field("category").inputValue(),"review");
        assert.ok(!await field("selected").isChecked());
        assert.ok(await field("rule-independent").isChecked());
        await field("selected").check();
        assert.ok(await action("apply").isDisabled());
        await field("store-profile").check();
        await shot("linked-review");
        await action("apply").click();
        assert.equal(await existing.count(),1);
        assert.match(await existing.innerText(),/Seaweed, Hashimoto/);
        assert.equal(Number(await active.innerText()),count);
        await command("undo").click();
        assert.doesNotMatch(await existing.innerText(),/Hashimoto/);
        await command("redo").click();
        assert.match(await existing.innerText(),/Hashimoto/);

        // An unsaved profile wins over the proposed new name, even across punctuation.
        await dashboard.locator(".fd-tools [data-profile-command=new]").click();
        await field("pname").fill("Gluten Free");
        await field("profile-command=commit").click();
        await ask("Gluten-free");
        assert.equal(await field("basis").innerText(),"Existing profile match");
        assert.match(await primary.locator("option:checked").innerText(),/Gluten Free/);
        await cancel();
        await command("undo").click();

        await view("profiles");
        await ask("Gluten-free",dashboard.locator('[data-group="'+seaweed+'"] [data-ask]'));
        assert.equal(await primary.inputValue(),seaweed);
        assert.equal(await field("basis").innerText(),"Selected profile");
        await cancel();
        await view("table");
        await page.setViewportSize({width:820,height:1024});
        await ask("Prefer oats");
        assert.equal(await field("basis").innerText(),"AI recommended");
        assert.equal(await field("profile-name").inputValue(),"Whole Grains");
        await shot("ai-tablet");
        await field("rule-independent").check();
        await primary.selectOption(paused);
        assert.ok(await field("rule-independent").isChecked());
        await field("additional").locator("summary").click();
        await modal.locator('[data-also="'+sweet+'"]').check();
        await field("selected").check();
        await action("generate").click();
        await page.locator("[data-card] [data-selected]:not(:checked)").waitFor();
        assert.equal(await primary.inputValue(),paused);
        assert.ok(await field("rule-independent").isChecked());
        assert.ok(await modal.locator('[data-also="'+sweet+'"]').isChecked());
        assert.equal(await field("basis").innerText(),"Manually selected");
        await cancel();

        offline = true;
        await ask("Avoid corn syrup");
        await action("manual").click();
        assert.equal(await primary.inputValue(),sweet);
        await field("label").fill("No corn syrup");
        await field("terms").fill("corn syrup");
        await field("selected").check();
        assert.ok(await action("apply").isEnabled());
        await cancel();
        offline = false;
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await ask("Avoid corn syrup");
        assert.equal(await primary.inputValue(),sweet);
        assert.equal(await field("basis").innerText(),"Existing profile match");
        assert.ok(!await field("rule-independent").isChecked());
        await shot("existing-mobile");
        const total = requests.length;
        await primary.selectOption(paused);
        await field("terms").fill("corn syrup, hfcs, corn syrup solids");
        assert.equal(await primary.inputValue(),paused);
        assert.equal(await field("basis").innerText(),"Manually selected");
        assert.match(await field("assignment-info").innerText(),/inactive/);
        await field("additional").locator("summary").click();
        await modal.locator('[data-also="'+sweet+'"]').check();
        await field("selected").check();
        assert.equal(requests.length,total);
        assert.doesNotMatch(await field("assignment-info").innerText(),/inactive/);
        await action("apply").click();
        assert.equal(writes.length,0);
        await page.setViewportSize({width:1500,height:1020});
        await command("save").click();
        await dashboard.locator(".fd-draft").waitFor({state:"hidden"});
        assert.equal(writes.length,1);
        await page.reload();
        await existing.waitFor();
        assert.match(await existing.innerText(),/Hashimoto/);
        await ask("Hashimoto’s Disease");
        assert.equal(await field("basis").innerText(),"Existing profile match");
        assert.match(await primary.locator("option:checked").innerText(),/Hashimoto/);
        assert.equal(await field("resolution").inputValue(),"unchanged");
        assert.ok(await field("storage").isHidden());
        await field("selected").check();
        assert.ok(await action("apply").isDisabled());
        await cancel();
        await ask("Avoid corn syrup");
        assert.equal(await field("basis").innerText(),"Existing profile match");
        await cancel();
        assert.ok(!JSON.stringify(requests).includes(seaweed));
        assert.ok(!await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]).includes("Hashimoto")));
        process.stdout.write(JSON.stringify({errors}));
    } catch(e) {
        console.error(errors,await modal.innerText({timeout:300}).catch(()=>"No dialog"));
        throw e;
    } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
