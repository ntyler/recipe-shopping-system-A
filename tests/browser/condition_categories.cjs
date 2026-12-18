const {chromium}=require(process.argv[1]);
const assert=require("node:assert/strict");
const fs=require("node:fs");
const {screens}=JSON.parse(fs.readFileSync(0,"utf8"));
const base=process.argv[2];
(async()=>{
    const browser=await chromium.launch({channel:"chrome",headless:true});
    const tab=await browser.newPage({viewport:{width:1680,height:1040},reducedMotion:"reduce"});
    const errors=[];
    tab.setDefaultTimeout(8500);
    tab.on("pageerror",e=>errors.push(e.message));
    tab.on("console",m=>{ if (["warning","error"].includes(m.type())) errors.push(m.text().slice(0,160)); });
    await tab.route("**/*",route=>{
        const url=new URL(route.request().url());
        if(url.pathname==="/static/js/firebase-auth.js" || url.origin!==base) return route.fulfill({body:"",contentType:"text/javascript"});
        if(url.pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const shot=async name=>{if(screens) await tab.screenshot({path:screens+"/categories-"+name+".png",animations:"disabled"});};
    const menu=tab.locator("#hcLibraryMenu"), manager=tab.locator("#hcCategoryManager"), editor=tab.locator("#hcCategoryEditor");
    const option=name=>menu.getByRole("menuitemradio",{name,exact:true});
    const command=name=>menu.getByRole("menuitem",{name,exact:true});
    const row=tab.locator('tr[data-id="hc005"]'), cat=row.locator("[name=category]");
    const name=row.locator("[name=name]"), field=editor.locator("input");
    const submit=()=>editor.locator("[type=submit]").click();
    const select=async (button,label)=>{ await button.click(); await option(label).click(); };
    const manage=async origin=>{await origin.click(); await command("Manage categories…").click(); await manager.waitFor();};
    const done=async()=>{await manager.locator("[data-close-manager]").click(); await manager.waitFor({state:"hidden"});};
    async function fit(target) {
        assert.ok(await target.evaluate(el=>{
            const r=el.getBoundingClientRect();
            return r.x>=0 && r.y>=0 && r.right<=innerWidth+1 && r.bottom<=innerHeight+1 &&
                el.scrollWidth<=el.clientWidth+1 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }),"control fits viewport and receives clicks");
    }
    async function inlineStyles(control) {
        return control.evaluate(async el=>{
            await Promise.allSettled(el.getAnimations().map(animation=>animation.finished));
            const style=getComputedStyle(el);
            const properties=["backgroundColor","borderColor","borderRadius","color","fontSize","fontWeight",
                "lineHeight","minHeight","padding","textAlign","boxShadow"];
            return Object.fromEntries(properties.map(key=>[key,style[key]]));
        });
    }
    try {
        await tab.goto(base+"/test-rules");
        await tab.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await tab.goto(base+"/admin/master-data/units");
        const unit=tab.locator('[data-unit-row-activate="category"]').first();
        const idleStyle=await inlineStyles(unit);
        await unit.hover();
        const hoverStyle=await inlineStyles(unit);
        await shot("units");
        await tab.mouse.move(0,0);
        const url=base+"/admin/master-data/health-conditions";
        await tab.goto(url);
        assert.equal(tab.url(),url);
        assert.equal(await tab.title(),"Health Conditions Master Library");
        assert.equal(await tab.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        assert.ok(await tab.locator(".hc-records tr").count()>=28);
        assert.equal(await tab.locator("#hcFilter-limit").innerText(),"All");
        for (const width of [1920, 1728, 1440, 1280, 1680]) {
            await tab.setViewportSize({width,height:1040});
            assert.ok(await tab.locator(".hc-filters").evaluate(el=>el.scrollWidth<=el.clientWidth+1),
                "Filter bar fits at width "+width);
            if (width===1920) await shot("wide");
        }
        await shot("all");
        const kind=row.locator("[name=kind]");
        for (const control of [cat,kind]) {
            assert.deepEqual(await inlineStyles(control),idleStyle);
            assert.equal(await control.evaluate(el=>getComputedStyle(el,"::after").opacity),"0");
            await control.hover();
            assert.deepEqual(await inlineStyles(control),hoverStyle);
            assert.equal(await control.evaluate(el=>getComputedStyle(el,"::after").opacity),"1");
            await shot("hover-"+await control.getAttribute("name"));
            await tab.mouse.move(0,0);
        }
        await kind.press("ArrowDown");
        assert.equal(await option("Medical condition").getAttribute("aria-checked"),"true");
        await option("Food allergy").click();
        assert.equal(await kind.innerText(),"Food allergy");
        await row.locator("[data-cancel]").click();
        assert.equal(await kind.innerText(),"Medical condition");
        for (const trigger of await tab.locator(".hc-filters button.hc-select").all()) {
            await trigger.click();
            await fit(menu);
            assert.equal(await menu.getByRole("menuitem").count(),0);
            assert.equal(await menu.locator('[aria-checked=true]').count(),1);
            await tab.keyboard.press("Escape");
            assert.ok(await trigger.evaluate(b=>document.activeElement===b));
        }
        await select(tab.locator("#hcFilter-limit"),"25");
        await select(tab.locator("#hcFilter-sort"),"Category");
        assert.equal(await tab.locator(".hc-records tr").count(),25);
        await tab.locator("[data-reset]").click();
        assert.equal(await tab.locator("#hcFilter-limit").innerText(),"All");
        await cat.press("ArrowDown");
        await fit(menu);
        assert.equal(await option("Digestive").getAttribute("aria-checked"),"true");
        await fit(command("+ Add category"));
        await shot("menu");
        await tab.keyboard.press("End");
        assert.ok(await command("Manage categories…").evaluate(b=>b===document.activeElement));
        await tab.keyboard.press("Home");
        await tab.keyboard.type("Thy");
        await tab.keyboard.press("Enter");
        assert.equal(await cat.innerText(),"Thyroid");
        await row.locator("[data-cancel]").click();
        assert.equal(await cat.innerText(),"Digestive");
        await cat.click();
        await tab.locator("#libraryTitle").click();
        assert.ok(await menu.isHidden());
        await name.fill("Pending condition name");
        await manage(cat);
        await fit(manager);
        await shot("manage");
        await manager.getByRole("button",{name:"Rename Digestive",exact:true}).click();
        await field.fill("Thy-roid");
        await submit();
        assert.match(await editor.locator("[role=alert]").innerText(),/already exists/);
        await field.fill("Digestive Health");
        await submit();
        await manager.getByRole("button",{name:"Delete Digestive Health"}).click();
        await submit();
        assert.match(await editor.locator("[role=alert]").innerText(),/replacement/);
        await select(editor.locator("[name=replacement]"),"Other");
        await submit();
        await editor.waitFor({state:"hidden"});
        await done();
        assert.equal(await name.inputValue(),"Pending condition name");
        assert.equal(await cat.innerText(),"Other");
        await row.locator("[data-cancel]").click();
        assert.equal(await cat.innerText(),"Other");
        await row.locator("[data-details]").click();
        const dialog=tab.locator(".hc-editor"), detail=dialog.locator("[name=category]");
        await detail.click();
        await command("+ Add category").click();
        await field.fill("Test group");
        await submit();
        await editor.waitFor({state:"hidden"});
        assert.equal(await detail.innerText(),"Test group");
        await dialog.locator("[data-cancel-details]").click();
        assert.equal(await cat.innerText(),"Other");
        await tab.reload();
        await manage(cat);
        await manager.getByRole("button",{name:"Delete Test group"}).click();
        assert.ok(await editor.locator("[name=replacement]").isHidden());
        await submit();
        await editor.waitFor({state:"hidden"});
        await done();
        for (const [width,height,theme] of [[820,1080,"dark"],[390,844,"light"],[360,740,"dark"]]) {
            await tab.setViewportSize({width,height});
            await tab.evaluate(value=>window.aiPantryTheme.setPreference(value),theme);
            assert.ok(await tab.locator(".hc-library").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await cat.evaluate(el=>el.scrollIntoView({block:"center"}));
            for (const control of [cat,kind]) {
                assert.equal(await control.evaluate(el=>getComputedStyle(el,"::after").opacity),"1");
                assert.ok((await control.boundingBox()).height>=44);
            }
            await shot("inline-"+width);
            await cat.click();
            await fit(menu);
            await fit(command("Manage categories…"));
            assert.equal(await option("Test group").count(),0);
            await shot("menu-"+width);
            await command("Manage categories…").click();
            await fit(manager);
            await shot("manager-"+width);
            await done();
        }
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1);});
