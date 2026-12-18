const {chromium}=require(process.argv[1]);
const assert=require("node:assert/strict");
const fs=require("node:fs");
const {screens,admin}=JSON.parse(fs.readFileSync(0,"utf8"));

async function checkRegistry(tab,name,menu) {
    const table=tab.locator(".hc-table"), rows=table.locator("tbody tr");
    const field=k=>tab.locator(".hc-filters [name="+k+"]");
    const edit=k=>rows.first().locator("[name="+k+"]");
    const detail=k=>tab.locator("dialog [name="+k+"]");
    const click=k=>tab.locator(".hc-library [data-"+k+"]").click();
    const save=async()=>{
        await click("save");
        await tab.locator(".hc-editing").waitFor({state:"detached"});
    };
    assert.equal(await tab.title(),"Health Conditions Master Library");
    assert.equal(await tab.locator('nav.master-data-tabs a[aria-current="page"]').innerText(),"Health Conditions Master Library");
    assert.equal(await tab.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
    assert.equal(await table.locator("th").count(),8);
    assert.equal(await rows.count(),25);
    await click("next");
    assert.match(await tab.locator("[data-page]").innerText(),/Page 2/);
    await click("prev");
    for (const value of ["50","100","250","all"]) {
        await field("limit").selectOption(value);
        assert.ok(await rows.count()>=28);
    }
    const first=await edit("name").inputValue();
    await field("sort").selectOption("reverse");
    assert.notEqual(await edit("name").inputValue(),first);
    await field("category").selectOption("thyroid");
    await field("kind").selectOption("Medical condition");
    await field("query").fill("Hashimotos");
    assert.equal(await rows.count(),1);
    assert.equal(await rows.locator("[data-edit]").count(),0);
    const addTag=group=>rows.first().locator("[data-tags="+group+"] [data-tag-add]").click();
    const chip=label=>rows.first().getByRole("button",{name:label,exact:true});
    const saveButton=tab.locator("[data-save]");
    await edit("name").click();
    await edit("name").fill("Revert this text");
    await edit("name").press("Escape");
    assert.equal(await edit("name").inputValue(),"Hashimoto’s Disease");
    assert.equal(await saveButton.count(),0);
    await rows.locator("[data-expand]").click();
    assert.equal(await rows.locator("[data-tag-edit]").count(),5);
    await rows.locator("[data-expand]").click();
    await chip("Edit alias Hashimoto’s").click();
    await edit("aliases").fill("Temporary");
    await edit("aliases").press("Escape");
    assert.equal(await saveButton.count(),0);
    await addTag("aliases");
    await edit("aliases").fill("I.B.S.");
    assert.ok(await saveButton.isDisabled());
    await edit("aliases").press("Escape");
    await addTag("abbreviations");
    await edit("abbreviations").fill("HcTest");
    await edit("abbreviations").press(",");
    await edit("abbreviations").press("Escape");
    assert.ok(await chip("Edit abbreviation HcTest").isVisible());
    await chip("Remove abbreviation HcTest").click();
    assert.equal(await saveButton.count(),0);
    await edit("category").click();
    await edit("category").fill("Diges");
    await edit("category").press("ArrowDown");
    if (screens) await tab.screenshot({path:screens+"/master-category.png",animations:"disabled"});
    await edit("category").press("Enter");
    assert.equal(await edit("category").inputValue(),"Digestive");
    await edit("kind").selectOption("Other");
    await edit("active").uncheck();
    await rows.locator("[data-more]").click();
    await tab.locator("#hcMore [data-details=info]").click();
    assert.match(await tab.locator("dialog [data-timestamps]").innerText(),/hc001/);
    await detail("description").fill("Unsaved description");
    await tab.locator("dialog [type=submit]").click();
    await rows.locator("[data-new-ref]").click();
    assert.equal(await detail("url").count(),3);
    assert.ok(await detail("url").last().evaluate(el=>el===document.activeElement));
    await detail("url").last().fill("https://medlineplus.gov/");
    await tab.locator("dialog [type=submit]").click();
    assert.match(await rows.locator("[data-details]").innerText(),/3 references/);
    await field("query").fill("unrelated");
    assert.equal(await rows.count(),1);
    assert.ok(await saveButton.isEnabled());
    await click("cancel");
    assert.equal(await rows.count(),0);
    await field("query").fill("Hashimotos");
    assert.ok(await edit("active").isChecked());
    assert.equal(await edit("kind").inputValue(),"Medical condition");
    assert.equal(await edit("category").inputValue(),"Thyroid");
    await rows.locator("[data-details]").click();
    assert.equal(await detail("url").count(),2);
    assert.match(await detail("description").inputValue(),/thyroid/);
    await click("close");
    await edit("name").fill("Unsaved change");
    await click("cancel");
    assert.equal(await edit("name").inputValue(),"Hashimoto’s Disease");
    await field("status").selectOption("inactive");
    assert.equal(await rows.count(),0);
    await click("new");
    assert.ok(await rows.first().evaluate(row=>row.hasAttribute("data-pinned")));
    await edit("name").fill("g.e.r.d.");
    await edit("category").fill("Digestive");
    assert.ok(await tab.locator("[data-save]").isDisabled());
    assert.match(await tab.locator("#hcInlineError").innerText(),/already belongs/);
    await edit("name").fill("Example condition");
    await rows.locator("[data-tags=aliases] [data-tag-add]").click();
    await edit("aliases").fill("Example alias, Other alias");
    await edit("aliases").press("Enter");
    await rows.getByLabel("Remove alias Other alias").click();
    await rows.locator("[data-tags=abbreviations] [data-tag-add]").click();
    await edit("abbreviations").fill("EXM");
    await edit("abbreviations").press("Enter");
    await edit("kind").selectOption("Other");
    assert.ok(await tab.locator("[data-save]").isDisabled());
    await rows.locator("[data-new-ref]").click();
    await detail("description").fill("Example description");
    await detail("url").fill("https://nih.gov.example.com/bad");
    const apply=tab.locator("dialog [type=submit]");
    await apply.click();
    assert.match(await tab.locator("dialog [role=alert]").innerText(),/HTTPS/);
    await detail("url").fill("https://medlineplus.gov/");
    await detail("title").fill("Example reference");
    await detail("publisher").fill("Example publisher");
    await detail("notes").fill("Internal annotation");
    await detail("ref-date").fill("2024-01-02");
    await detail("reviewed_at").fill("2024-01-04");
    await click("add-ref");
    await tab.locator("dialog fieldset button").last().click();
    await apply.click();
    await name.fill("EXM");
    await menu.getByText(/No matches/).waitFor();
    await save();
    await menu.getByRole("option",{name:/Example condition/}).waitFor();
    assert.equal(await rows.count(),0);
    await click("reset");
    await field("query").fill("Example alias");
    assert.equal(await rows.count(),1);
    await rows.locator("[data-details=references]").click();
    assert.equal(await detail("notes").inputValue(),"Internal annotation");
    await click("close");
    assert.equal(await rows.locator("[data-edit]").count(),0);
    const id=await rows.getAttribute("data-id");
    await chip("Edit alias Example alias").click();
    await edit("aliases").fill("Alternative example");
    await edit("aliases").press("Enter");
    await addTag("abbreviations");
    await edit("abbreviations").fill("alternative EXAMPLE");
    assert.ok(await saveButton.isDisabled());
    await edit("abbreviations").press("Escape");
    await edit("category").click();
    await edit("category").fill("Example group");
    await tab.locator("#hcCategories").getByText("Create “Example group”").click();
    await edit("name").fill("Updated example");
    await edit("name").press("Enter");
    assert.ok(await saveButton.isEnabled());
    if (screens) await tab.screenshot({path:screens+"/master-active.png",animations:"disabled"});
    await click("reset");
    const row=tab.locator("tr[data-id='"+id+"']");
    await click("next");
    assert.ok(await row.isVisible());
    await field("sort").selectOption("reverse");
    assert.equal(await row.locator("[name=name]").inputValue(),"Updated example");
    let prompted=false;
    tab.once("dialog",async d=>{prompted=d.message().includes("unsaved");await d.dismiss();});
    await rows.nth(2).locator("[name=active]").click();
    assert.ok(await rows.nth(2).locator("[name=active]").isChecked());
    assert.ok(prompted);
    assert.equal(await row.locator("[name=name]").inputValue(),"Updated example");
    await tab.route("**/api/master-data/health-conditions",r=>r.fulfill({json:{error:"Save failed"}}),{times:1});
    await click("save");
    await tab.locator("[data-error]").filter({hasText:"Save failed"}).waitFor();
    assert.equal(await row.locator("[name=name]").inputValue(),"Updated example");
    await save();
    await menu.getByRole("option",{name:/Updated example/}).waitFor();
    await tab.reload();
    await field("query").fill("Alternative example");
    await row.waitFor();
    assert.equal(await row.locator("[name=name]").inputValue(),"Updated example");
    assert.equal(await row.locator("[name=category]").inputValue(),"Example group");
    assert.ok(await chip("Edit abbreviation EXM").isVisible());
    assert.equal(await row.locator("[name=kind]").inputValue(),"Other");
    await edit("category").fill("ExampLE-group");
    await edit("category").press("Enter");
    assert.equal(await edit("category").inputValue(),"Example group");
    await row.locator("[data-more]").click();
    await tab.locator("#hcMore [data-details=description]").click();
    await apply.click();
    assert.equal(await saveButton.count(),0);
    await name.fill("ibs");
    await menu.getByRole("option",{name:/Irritable Bowel/}).waitFor();
}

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
            assert.equal(await tab.locator('tr[data-id=hc001] [name="name"]').inputValue(),"Hashimoto’s Disease");
            await tab.locator("[data-close]").click();
            const nav=tab.getByRole("navigation",{name:"Master data"});
            for (const label of ["Ingredient","Units","Types","Cuisine Categories","Store Sections"]) {
                await nav.getByText(label,{exact:true}).click();
                await nav.locator('[aria-current=page]').filter({hasText:label}).waitFor();
                assert.equal(await nav.getByRole("link").last().innerText(),"Health Conditions Master Library");
            }
            await nav.getByText("Equipment",{exact:true}).click();
            await tab.setViewportSize({width:360,height:812});
            await nav.getByText("Health Conditions Master Library",{exact:true}).click();
            await tab.locator(".hc-records [data-tag-add]").first().waitFor();
            for (const width of [1920,1440,1280,768,390,360]) {
                await tab.setViewportSize({width,height:width<=390?812:960});
                for (const theme of ["dark","light"]) {
                    await tab.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
                    await tab.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
                    if (screens && ((width===1440 && theme==="dark") || (width===390 && theme==="light"))) {
                        await tab.screenshot({path:screens+"/master-"+(width===1440?"desktop":"mobile")+".png",animations:"disabled"});
                    }
                    if (screens && theme==="dark" && [1280,1920].includes(width)) {
                        await tab.screenshot({path:screens+"/master-"+width+".png",animations:"disabled"});
                    }
                    assert.ok(await tab.locator(".hc-library").evaluate(e=>e.scrollWidth<=e.clientWidth+1), "overflow at "+width);
                    assert.ok(await nav.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                    assert.ok(await tab.locator(".hc-table td").evaluateAll(cells=>
                        cells.every(cell=>cell.scrollWidth<=cell.clientWidth+1)), "cell overflow at "+width);
                    if (width>=1280) assert.ok(await tab.locator(".hc-table").evaluate(
                        table=>getComputedStyle(table).display==="table"));
                }
            }
            await tab.locator("[data-new]").click();
            assert.ok(await tab.locator(".hc-records tr:first-child [name=name]").evaluate(e=>e===document.activeElement));
            if (screens) {
                await tab.locator(".hc-editing").evaluate(el=>el.scrollIntoView({block:"center"}));
                await tab.screenshot({path:screens+"/master-new.png",animations:"disabled"});
            }
            await tab.locator(".hc-editing [data-new-ref]").click();
            assert.ok(await tab.locator("dialog").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await tab.locator("[data-close]").click();
            await tab.locator("[data-cancel]").click();
            const firstRow=tab.locator(".hc-records tr").first();
            await firstRow.locator("[data-tags=aliases] [data-tag-add]").click();
            await firstRow.locator("[name=aliases]").fill("Sample alias");
            await firstRow.locator("[name=aliases]").press("Enter");
            await firstRow.evaluate(el=>el.scrollIntoView({block:"center"}));
            assert.ok(await firstRow.locator("[data-save]").evaluate(el=>{
                const r=el.getBoundingClientRect();
                return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
            }));
            if (screens) await tab.screenshot({path:screens+"/master-mobile-edit.png",animations:"disabled"});
            await firstRow.locator("[data-cancel]").click();
            await tab.setViewportSize({width:1440,height:960});
            await tab.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
            await checkRegistry(tab,name,menu);
            await tab.getByLabel("Search library").fill("ibs");
            assert.match(await tab.locator(".hc-records").innerText(),/Irritable Bowel Syndrome/);
            await tab.locator(".hc-records [name=active]").uncheck();
            await tab.locator("[data-save]").click();
            await tab.locator('.hc-editing').waitFor({state:"detached"});
            assert.match(await tab.locator(".hc-records").innerText(),/Inactive/);
            await menu.getByText(/No matches/).waitFor();
            await tab.locator(".master-data-maintenance summary").click();
            for (const code of ["description","duplicates","references","category","review","integrity","inactive"]) {
                await tab.locator("[data-scan="+code+"]").click();
                assert.ok(await tab.locator(".hc-scan-filter").isVisible());
            }
            assert.match(await tab.locator(".hc-records").innerText(),/Irritable Bowel Syndrome/);
            assert.ok(!requests.some(url=>/Example%20alias|EXM|Hashimoto/.test(url)));
            assert.equal(writes.length+suggestions.length,0);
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
        if (screens && admin && context.pages().length>1) await context.pages()[1].screenshot({path:screens+"/master-error.png"});
        console.error(errors);
        throw error;
    } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
