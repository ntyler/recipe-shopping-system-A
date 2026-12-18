const {chromium}=require(process.argv[1]);
const assert=require("node:assert/strict");
const fs=require("node:fs");
const {screens,admin}=JSON.parse(fs.readFileSync(0,"utf8"));

(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const context=await browser.newContext({viewport:{width:1440,height:960},reducedMotion:"reduce"});
    const base=process.argv[2], errors=[], requests=[], suggestions=[], writes=[];
    context.setDefaultTimeout(6500);
    context.on("page",tab=>{
        tab.on("pageerror",e=>errors.push(e.message));
        tab.on("console",m=>{if (["warning","error"].includes(m.type())) errors.push(m.text().slice(0,200));});
    });
    await context.route("**/*",route=>{
        const request=route.request(), url=new URL(request.url()), path=url.pathname;
        requests.push(request.url());
        if (path==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (url.origin!==base) return route.fulfill({body:""});
        if (path==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (request.method()!=="GET" && !path.endsWith("/master-data/health-conditions")) {
            if (path==="/api/food_rules/suggest") suggestions.push(request.postDataJSON());
            else if (path==="/api/food_rules") writes.push(request.postDataJSON());
            else return route.fulfill({json:{ok:true}});
        }
        return route.continue();
    });
    const page=await context.newPage();
    const root=page.locator("#rulesCard .dp-private"), modal=root.locator(".hc-dialog");
    const name=modal.locator("[data-hc-name]"), menu=modal.getByRole("listbox");
    const hc=k=>root.locator("[data-hc="+k+"]");
    const cmd=k=>root.locator("[data-table-action="+k+"]").click();
    const submit=()=>modal.locator("[type=submit]").click();
    const start=async()=>{
        await hc("manage").click();
        await hc("new").click();
        await name.waitFor();
    };
    const shot=async file=>{
        if (!screens) return;
        fs.mkdirSync(screens,{recursive:true});
        await page.screenshot({path:screens+"/"+file+".png",animations:"disabled"});
    };
    try {
        await page.goto(base+"/test-rules");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await start();
        assert.equal(await page.title(),"Shopping List");
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        assert.equal(await name.getAttribute("role"),"combobox");
        const master=modal.locator("[data-open-master]");
        assert.equal(await master.count(),admin?1:0);
        if (admin) assert.ok(await master.isDisabled());
        await name.click();
        await menu.getByRole("option").first().waitFor();
        assert.ok(await menu.getByRole("option").count()>=28);
        await name.press("Escape");
        assert.ok(await modal.isVisible() && !await menu.isVisible());
        for (const text of ["Hash","Hashimotos","Hashimoto's Thyroiditis","HASHIMOTO’S"]) {
            await name.fill(text);
            assert.equal(await menu.getByRole("option").count(),1);
            assert.match(await menu.innerText(),/Hashimoto’s Disease/);
            assert.ok(await menu.locator("mark").count()>=1);
        }
        await name.press("ArrowDown");
        assert.ok(await name.getAttribute("aria-activedescendant"));
        await name.press("Enter");
        assert.equal(await name.inputValue(),"Hashimoto’s Disease");
        assert.match(await modal.locator("[data-hc-description]").inputValue(),/thyroid/);
        if (admin) {
            const popup=context.waitForEvent("page");
            await master.click();
            const tab=await popup;
            await tab.locator("dialog[open]").waitFor();
            assert.equal(tab.url(),base+"/admin/master-data/health-conditions");
            assert.equal(await tab.locator('[name="name"]').inputValue(),"Hashimoto’s Disease");
            await tab.locator("[data-close]").click();
            if (screens) await tab.screenshot({path:screens+"/picker-library.png",animations:"disabled"});
            await tab.setViewportSize({width:360,height:780});
            await tab.locator("[data-new]").click();
            assert.ok(await tab.locator("dialog").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await tab.locator("[data-close]").click();
            await tab.setViewportSize({width:1440,height:960});
            await tab.getByLabel("Search library").fill("ibs");
            assert.match(await tab.locator(".hc-records").innerText(),/Irritable Bowel Syndrome/);
            await tab.locator(".hc-records button").click();
            await tab.locator("[name=active]").uncheck();
            await tab.locator("dialog [type=submit]").click();
            await tab.locator("dialog").waitFor({state:"hidden"});
            assert.match(await tab.locator(".hc-records").innerText(),/Inactive/);
            await tab.close();
        } else {
            await modal.locator("[data-picker-clear]").click();
            assert.equal(await name.inputValue(),"");
            await modal.locator("[data-picker-toggle]").click();
            await menu.getByRole("option").first().waitFor();
            for (const width of [1920,1440,1280,768,390,360]) {
                await page.setViewportSize({width,height:width<=390?812:960});
                for (const theme of ["dark","light"]) {
                    await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                    await name.fill("thy");
                    await name.press("ArrowDown");
                    await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
                    const box=await menu.boundingBox(), anchor=await name.boundingBox();
                    assert.ok(box && Math.abs(box.width-anchor.width)<2 && Math.abs(box.x-anchor.x)<2);
                    assert.ok(box.x>=0 && box.x+box.width<=width+1 && box.y>=0 && box.y+box.height<=page.viewportSize().height+1);
                    assert.ok(box.height>100);
                    assert.ok(await modal.evaluate(d=>[d,d.querySelector(".hc-body")].every(e=>e.scrollWidth<=e.clientWidth+1)));
                    if (theme==="dark" && width===1440) await shot("picker-desktop");
                    if (width===390) await shot(theme==="light"?"picker-mobile":"picker-mobile-dark");
                }
            }
            await page.setViewportSize({width:1440,height:960});
            await name.fill("ibs");
            await menu.getByRole("option",{name:/Irritable Bowel/}).click();
            assert.equal(await name.inputValue(),"Irritable Bowel Syndrome");
            await modal.locator("[data-hc-description]").fill("Custom note");
            await name.fill("g.e.r.d.");
            await name.press("ArrowUp");
            await name.press("Enter");
            assert.equal(await name.inputValue(),"Gastroesophageal Reflux Disease");
            assert.equal(await modal.locator("[data-hc-description]").inputValue(),"Custom note");
            await name.fill("My custom name");
            assert.match(await menu.innerText(),/No matches/);
            await name.press("Tab");
            assert.ok(!await menu.isVisible());
            await submit();
            await cmd("undo");
            await cmd("redo");
            await cmd("discard");
            await start();
            await name.fill("hash");
            await menu.getByRole("option").click();
            await modal.locator("[data-nickname]").fill("Personal notes");
            await modal.locator(".hc-selection summary").click();
            await modal.locator(".hc-selection a").first().waitFor();
            await shot("picker-selection");
            await modal.locator(".hc-selection summary").click();
            assert.equal(writes.length,0);
            await modal.locator("[data-ask-condition] button").click();
            const guide=page.locator("#rulesEditorModal");
            await guide.locator("[data-consent]").waitFor();
            assert.equal(suggestions.length,0);
            assert.ok(await guide.locator("[data-guide-action=generate]").isDisabled());
            await guide.locator("[data-consent]").check();
            await guide.locator("[data-guide-action=generate]").click();
            await guide.locator("[data-health-choice]").waitFor();
            assert.equal(suggestions.length,1);
            assert.doesNotMatch(JSON.stringify(suggestions),/Personal notes|Custom note/);
            assert.equal(await guide.locator("[data-category]").inputValue(),"review");
            assert.ok(!await guide.locator("[data-health-confirm]").isChecked());
            await guide.locator("[data-health-choice]").selectOption("new");
            await guide.locator("[data-health-name]").fill("hashimotos");
            await guide.locator("[data-health-name]").press("Escape");
            await guide.locator("[data-health-use]").click();
            assert.equal(await guide.locator("[data-health-choice] option:checked").innerText(),"Personal notes");
            await guide.locator("[data-health-choice]").selectOption("new");
            await guide.locator("[data-health-name]").fill("GERD");
            await guide.getByRole("option",{name:/Gastroesophageal/}).click();
            assert.equal(await guide.locator("[data-health-name]").inputValue(),"Gastroesophageal Reflux Disease");
            await guide.locator("[data-health-name]").press("Escape");
            await guide.waitFor({state:"hidden"});
            await start();
            await name.fill("Hashimotos");
            assert.match(await menu.innerText(),/Already added/);
            await name.press("Escape");
            await modal.locator("[data-edit-condition]").click();
            assert.equal(await modal.locator("[data-nickname]").inputValue(),"Personal notes");
            await submit();
            await cmd("save");
            const confirm=root.locator(".fd-confirm");
            for (const box of await confirm.locator("input").all()) await box.check();
            await confirm.locator("[value=confirm]").click();
            await root.locator(".fd-draft").waitFor({state:"hidden"});
            assert.equal(writes.length,1);
            await page.reload();
            await hc("manage").click();
            await hc("edit").click();
            assert.equal(await modal.locator("[data-nickname]").inputValue(),"Personal notes");
            await modal.locator("[data-unlink-master]").click();
            assert.equal(await name.inputValue(),"Personal notes");
            assert.equal(await name.getAttribute("data-master"),"");
            assert.ok(!await page.evaluate(()=>/Hashimoto|Personal notes/.test(JSON.stringify([localStorage,sessionStorage]))));
            assert.ok(!requests.some(url=>/Hashimoto|Personal%20notes/i.test(url)));
        }
        process.stdout.write(JSON.stringify({errors}));
    } catch (error) {
        await shot("picker-error-"+admin);
        console.error(errors);
        throw error;
    } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
