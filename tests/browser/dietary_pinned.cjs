const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {screens,profile} = JSON.parse(fs.readFileSync(0,"utf8"));

(async()=>{
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1720,height:1000},reducedMotion:"reduce"});
    page.setDefaultTimeout(5000);
    const errors=[], writes=[], base=process.argv[2];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{
        if (["warning","error"].includes(m.type()))
            errors.push((m.location().url || "").split("?")[0]+" "+m.text().slice(0,140));
    });
    await page.route("**/*",async route=>{
        const req=route.request(), {origin,pathname}=new URL(req.url());
        if (pathname==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin!==base) return route.fulfill({body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (req.method()!=="GET") {
            if (pathname!=="/api/food_rules") return route.fulfill({json:{ok:true}});
            writes.push(req.postDataJSON());
            if (writes.length===1) return route.fulfill({json:{ok:false,error:"Try again."}});
        }
        return route.continue();
    });
    const root = page.locator("#rulesCard .dp-private");
    const find = css=>root.locator(css);
    const view = key=>find("[data-profile-view="+key+"]").click();
    const command = key=>find("[data-table-action="+key+"]");
    const add = find(".fd-tools [data-add-rule]");
    const row = rid=>find('tr[data-rid="'+rid+'"]');
    const cell = (rid,field)=>row(rid).locator("[data-cell="+field+"]");
    const rows = find("tr[data-rid]");
    const start = async (...ids)=>assert.deepEqual(
        (await rows.evaluateAll(els=>els.map(el=>el.dataset.rid))).slice(0,ids.length),ids);
    const newId = async ()=>{
        const active = find('tr[data-pinned]:has([data-cell=label]:focus)');
        await active.waitFor();
        assert.ok(await active.locator("[data-cell=label]").evaluate(el=>{
            const box=el.getBoundingClientRect();
            return document.elementFromPoint(box.left+box.width/2,box.top+box.height/2)===el;
        }),"New restriction is visible without further scrolling");
        assert.ok(await active.evaluate(el=>el===el.parentElement.firstElementChild));
        assert.equal(await active.locator("[aria-invalid=true]").count(),0);
        assert.equal(await active.locator(".fd-new").innerText(),"NEW");
        return active.getAttribute("data-rid");
    };
    const shot = async (name,anchor=root)=>{
        await page.mouse.move(0,0);
        await anchor.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        const bad = await find(".fd-list,.fd-draft,.fd-filters,tr[data-rid],td,textarea,[data-assign]").evaluateAll(
            els=>els.filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>e.outerHTML.slice(0,80)));
        assert.deepEqual(bad,[],name);
        if (!screens) return;
        fs.mkdirSync(screens,{recursive:true});
        const box=await anchor.boundingBox(), size=page.viewportSize();
        const nav=await page.locator(".app-mobile-bottom-nav").boundingBox();
        const table=await find(".fd-list").boundingBox();
        const clip={x:box.x,y:box.y,width:box.width,height:Math.min(nav?.y??size.height,table.y+table.height)-box.y};
        await page.screenshot({path:screens+"/pinned-"+name+".png",clip,animations:"disabled"});
    };
    try {
        await page.goto(base+"/test-rules");
        await page.evaluate(()=>sessionStorage.setItem("pantry.ruleLayout","table"));
        await page.locator('[data-settings-section="rules-automation"]').click();
        await add.waitFor();
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.title(),"Shopping List");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        assert.equal(await rows.count(),4);
        await add.click();
        const blank = await newId();
        assert.ok(await command("save").isDisabled());
        assert.equal(await cell(blank,"key").inputValue(),"review");
        assert.ok(await cell(blank,"independent").isChecked());
        await shot("desktop");
        await cell(blank,"label").fill("  ");
        assert.equal(await cell(blank,"label").getAttribute("aria-invalid"),"false");
        await cell(blank,"label").press("Tab");
        assert.equal(await cell(blank,"label").getAttribute("aria-invalid"),"true");
        assert.equal(await cell(blank,"terms").getAttribute("aria-invalid"),"false");
        const saveBox=await command("save").boundingBox();
        await page.mouse.click(saveBox.x+5,saveBox.y+5);
        assert.equal(await cell(blank,"terms").getAttribute("aria-invalid"),"true");
        await command("discard").click();
        assert.equal(await find("[data-new]").count(),0);

        await add.click();
        const first=await newId();
        await cell(first,"label").fill("Whole grains");
        await cell(first,"terms").fill("whole wheat, oats");
        await cell(first,"key").selectOption("prefer");
        await row(first).locator("[data-assign]").click();
        const picker=find(".fd-assign");
        await picker.getByLabel("Additives").check();
        await picker.locator("[data-apply]").click();
        await cell(first,"independent").uncheck();
        await start(first);
        await add.click();
        const second=await newId();
        await cell(second,"label").fill("Check color");
        await cell(second,"terms").fill("red 40");
        for (const direction of ["ascending","descending"]) {
            await find("[data-sort=label]").click();
            await start(second,first);
            assert.equal(await find("th[data-column=label]").getAttribute("aria-sort"),direction);
            const labels=await find("tr:not([data-pinned]) [data-cell=label]").evaluateAll(els=>els.map(el=>el.value));
            const sorted=[...labels].sort();
            assert.deepEqual(labels,direction==="ascending"?sorted:sorted.reverse());
        }
        await row(first).locator("[data-delete]").click();
        assert.equal(await row(first).count(),0);
        await start(second);
        await command("undo").click();
        await start(second,first);
        await command("redo").click();
        assert.equal(await row(first).count(),0);
        await command("undo").click();
        await start(second,first);
        await shot("multiple");

        const search = find("[data-filter=search]");
        await search.fill("check color");
        assert.match(await find(".fd-result").innerText(),/1 new rule shown outside filters/);
        await cell(second,"label").fill("Review color");
        assert.match(await find(".fd-result").innerText(),/2 new rules shown outside filters/);
        await cell(second,"label").fill("Check color");
        assert.match(await find(".fd-result").innerText(),/1 new rule shown outside filters/);
        await find("[data-filter=profile]").selectOption(profile);
        await find("[data-filter=type]").selectOption("avoid");
        await find("[data-filter=status]").selectOption("assigned");
        await search.fill("zzzz");
        await start(second,first);
        assert.equal(await rows.count(),2);
        assert.match(await find(".fd-result").innerText(),/2 new rules shown outside filters/);
        await view("profiles");
        assert.ok(await row(second).isVisible());
        assert.ok(await row(first).isVisible());
        const group=find('[data-group="'+profile+'"]');
        await group.locator("[data-add-rule]").click();
        const extra=await newId();
        assert.equal(await cell(extra,"key").inputValue(),"avoid");
        assert.ok(!await cell(extra,"independent").isChecked());
        assert.equal(await row(extra).locator("[data-assign]").innerText(),"Additives");
        assert.equal(await search.inputValue(),"zzzz");
        await row(extra).locator("[data-delete]").click();
        await view("types");
        assert.ok(await row(second).isVisible());
        assert.ok(await row(first).isVisible());
        await find("[data-clear]").click();
        await find("[data-expand=none]").click();
        await find("[data-group=review] [data-add-rule]").click();
        const last=await newId();
        assert.equal(await cell(last,"key").inputValue(),"review");
        await row(last).locator("[data-delete]").click();
        await view("table");
        await start(second,first);
        await page.setViewportSize({width:768,height:1024});
        await shot("tablet",find(".fd-draft"));
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await add.click();
        const mobile=await newId();
        await shot("mobile",find(".fd-draft"));
        await row(mobile).locator("[data-delete]").click();
        assert.equal(writes.length,0);
        await page.setViewportSize({width:1720,height:1000});
        await command("save").click();
        await find(".fd-draft").getByText("Try again.").waitFor();
        await start(second,first);
        assert.equal(await cell(first,"terms").inputValue(),"whole wheat, oats");
        assert.equal(await find("[data-pinned]").count(),2);
        await command("save").click();
        await find(".fd-draft").waitFor({state:"hidden"});
        assert.equal(await find(".fd-just-saved").count(),2);
        await shot("saved");
        assert.equal(await find("[data-pinned],.fd-new").count(),0);
        assert.equal(await find("th[data-column=label]").getAttribute("aria-sort"),"descending");
        const labels=await find("[data-cell=label]").evaluateAll(els=>els.map(el=>el.value));
        assert.deepEqual(labels,[...labels].sort().reverse());
        assert.equal(writes.length,2);
        assert.deepEqual(writes[0],writes[1]);
        assert.doesNotMatch(JSON.stringify(writes),/pinned|isNew|isPinned|touched|insertionOrder/);
        await page.reload();
        await row(first).waitFor();
        assert.equal(await cell(second,"terms").inputValue(),"red 40");
        assert.equal(await rows.count(),6);
        assert.equal(await find("[data-new]").count(),0);
        process.stdout.write(JSON.stringify({errors,first,second}));
    } catch (e) {
        console.error(errors,await root.innerText({timeout:300}).catch(()=>"No dashboard"));
        throw e;
    } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
