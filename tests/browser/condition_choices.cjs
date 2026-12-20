const {chromium}=require(process.argv[1]);
const assert=require("node:assert/strict");
const fs=require("node:fs");
const {screens}=JSON.parse(fs.readFileSync(0,"utf8"));

(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page=await browser.newPage({viewport:{width:1540,height:960},reducedMotion:"reduce"});
    const base=process.argv[2], errors=[], writes=[];
    let update=false;
    page.setDefaultTimeout(9000);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{if (["warning","error"].includes(m.type())) errors.push(m.text());});
    await page.route("**/*",async route=>{
        const req=route.request(), {origin,pathname}=new URL(req.url());
        if (pathname==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin!==base) return route.fulfill({body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname==="/api/master-data/health-conditions" && update) {
            const result=await (await route.fetch()).json();
            const row=result.records.find(r=>r.id==="hc001");
            row.library_version="updated";
            row.restrictions[0].explanation="Revised explanation.";
            return route.fulfill({json:result});
        }
        if (req.method()!=="GET") {
            if (pathname==="/api/food_rules") writes.push(req.postDataJSON());
            else {
                if (pathname.includes("suggest")) errors.push("Unexpected AI call");
                return route.fulfill({json:{ok:true}});
            }
        }
        return route.continue();
    });
    const root=page.locator("#rulesCard .dp-private"), modal=root.locator(".hc-dialog");
    const action=k=>root.locator("[data-hc="+k+"]");
    const command=k=>root.locator("[data-table-action="+k+"]").click();
    const pick=k=>modal.locator('[data-topic="'+k+'"] [data-pick]').check();
    const submit=()=>modal.locator("[type=submit]").click();
    try {
        await page.goto(base+"/test-rules");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await action("manage").click();
        assert.equal(await page.title(),"Shopping List");
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await modal.locator("[data-field=q]").fill("sodium");
        assert.equal(await modal.locator("[data-topic]").count(),1);
        await pick("hc009");
        await modal.locator("[data-field=q]").fill("Hashimotos");
        await pick("hc001");
        await modal.locator("[data-field=q]").fill("");
        await pick("hc002");
        await pick("hc003");
        await modal.locator("[data-only-selected]").check();
        assert.equal(await modal.locator("[data-topic]").count(),4);
        await modal.locator("[data-all-topics]").click();
        assert.equal(await modal.locator("[data-rec]").count(),0);
        await modal.locator("[data-all-topics]").click();
        await submit();
        assert.match(await modal.innerText(),/2 duplicates prevented · 1 unresolved conflict/);
        assert.ok(await modal.locator("[type=submit]").isDisabled());
        await modal.locator("[data-resolve]").selectOption("skip");
        assert.ok(await modal.locator("[type=submit]").isEnabled());
        await action("back").click();
        await modal.locator("[data-topic=hc003] [data-pick]").click();
        assert.equal(await modal.locator("[data-topic=hc003]").count(),0);
        await submit();
        await submit();
        assert.equal(writes.length,0);
        await action("expand-links").click();
        assert.match(await root.locator(".fd-list").innerText(),/Hypothyroidism/);
        await command("undo");
        assert.doesNotMatch(await root.innerText(),/Hypothyroidism/);
        await command("redo");
        await command("save");
        const confirm=root.locator(".fd-confirm");
        await confirm.waitFor();
        for (const item of await confirm.locator("input").all()) await item.check();
        await confirm.locator("[value=confirm]").click();
        await root.locator(".fd-draft").waitFor({state:"hidden"});
        assert.equal(writes.length,1);
        update=true;
        await page.reload();
        await action("manage").filter({hasText:"Updates available"}).waitFor();
        await action("manage").click();
        await modal.locator("section").filter({hasText:"Hashimoto"}).locator("[data-hc=recommendations]").click();
        await modal.getByText("Revised explanation.",{exact:false}).first().waitFor();
        await page.keyboard.press("Escape");
        await action("link").first().click();
        await modal.locator("[data-hc-search]").fill("celiac");
        await modal.locator("[data-link-library] [value=hc005]").check();
        await submit();
        await action("manage").click();
        await modal.getByText("Celiac Disease",{exact:true}).waitFor();
        await page.keyboard.press("Escape");
        await command("discard");
        await root.locator("[data-profile-view=conditions]").click();
        await action("browse").click();
        await page.setViewportSize({width:390,height:844});
        await pick("hc005");
        await modal.locator("[data-topic=hc005] [data-rec]").last().uncheck();
        await submit();
        assert.match(await modal.innerText(),/1 new rules?/);
        assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await page.keyboard.press("Escape");
        assert.equal(writes.length,1);
        process.stdout.write(JSON.stringify({errors}));
    } catch (e) {
        if (screens) await page.screenshot({path:screens+"/condition-choice-error.png"});
        console.error(errors,(await root.innerText().catch(()=>"")).slice(-950));
        throw e;
    } finally {await browser.close();}
})().catch(e=>{console.error(e); process.exitCode=1;});
