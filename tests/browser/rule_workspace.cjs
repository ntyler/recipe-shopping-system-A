const {chromium}=require(process.argv[1]);
const assert=require("node:assert/strict");
const fs=require("node:fs");
const {screens}=JSON.parse(fs.readFileSync(0,"utf8"));

(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page=await browser.newPage({viewport:{width:1920,height:1080},reducedMotion:"reduce"});
    const base=process.argv[2], errors=[], writes=[], calls=[];
    page.setDefaultTimeout(10000);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{if (["warning","error"].includes(m.type())) errors.push(m.text());});
    await page.route("**/*",async route=>{
        const req=route.request(), {origin,pathname}=new URL(req.url());
        if (pathname==="/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin!==base) return route.fulfill({body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (req.method()!=="GET") {
            if (pathname==="/api/food_rules") writes.push(req.postDataJSON());
            else if (pathname==="/api/food_rules/condition-research") calls.push(req.postDataJSON().action);
            else if (pathname!=="/api/food_rules/condition-links") return route.fulfill({json:{ok:true}});
        }
        return route.continue();
    });
    const root=page.locator("#rulesCard .dp-private"), modal=root.locator(".hc-dialog");
    const btn=key=>root.locator('[data-fr="'+key+'"]');
    const command=key=>root.locator('[data-table-action="'+key+'"]').click();
    const tab=key=>root.locator('.fr-tabs [data-view="'+key+'"]');
    const rows=root.locator(".fr-record");
    const row=name=>rows.filter({hasText:name});
    const form=root.locator(".fr-edit");
    const apply=async()=>{
        await form.locator("[type=submit]").click();
        await form.waitFor({state:"hidden",timeout:3500}).catch(async e=>{
            throw Error(await form.locator("[role=alert]").innerText() || e.message);
        });
    };
    const shot=async name=>{
        assert.ok(await root.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        if (screens) await root.screenshot({path:screens+"/"+name+".png",animations:"disabled"});
    };
    try {
        await page.goto(base+"/test-rules");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await btn("new").waitFor();
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.title(),"Shopping List");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        const citric=row("No citric acid");
        await citric.getByText("1 suggestion").waitFor();
        assert.equal(await rows.count(),4);
        await shot("compact");
        await tab("possible").click();
        assert.equal(await rows.count(),1);
        await citric.locator(".fr-reason").click();
        await form.locator("[data-reason-choice=hc009]").click();
        await shot("inline");
        await apply();
        await tab("linked").click();
        assert.equal(await rows.count(),1);
        assert.equal(await citric.locator(".fr-linked").count(),1);
        await citric.locator(".fr-name").click();
        await form.locator("[data-fr-fields] summary").click();
        await form.locator("[name=terms]").fill("unrelated item");
        await form.locator("[type=submit]").click();
        await form.getByText(/no longer matches/).waitFor();
        await btn("cancel").click();
        await tab("all").click();
        const nitrate=row("No nitrates");
        await nitrate.locator(".fr-name").click();
        await form.locator("[data-reason-choice=preference]").click();
        await apply();
        await tab("preference").click();
        assert.equal(await rows.count(),1);
        await command("undo");
        assert.equal(await rows.count(),0);
        await command("redo");
        assert.equal(await rows.count(),1);
        await tab("all").click();
        await btn("bulk").click();
        assert.equal(await root.locator("tr[data-rid]").count(),4);
        assert.equal(await root.locator(".ci-stats [data-ci-filter=ci-missing] b").innerText(),"0");
        await btn("compact").click();
        await btn("privacy").click();
        assert.equal(await root.locator(".fr-reason").count(),0);
        await btn("privacy").click();
        await btn("review").click();
        await modal.locator(".fr-shortcuts summary").click();
        assert.ok(await modal.locator("[data-fr-tool=auto]").isVisible());
        await page.keyboard.press("Escape");
        await btn("new").click();
        await btn("library").click();
        await modal.locator("[data-topic=hc005] [data-pick]").check();
        await modal.locator("[type=submit]").click();
        await modal.locator("[type=submit]").click();
        await row("Gluten").first().waitFor();
        await command("undo");
        assert.equal(await rows.count(),4);
        for (const n of [1,2]) {
            await btn("new").click();
            await form.locator("[name=label]").fill("Check item "+n);
            await form.locator("[name=terms]").fill("item "+n);
            await form.locator("[name=when]").selectOption("profile");
            await form.locator("[type=submit]").click();
            assert.match(await form.locator("[role=alert]").innerText(),/Select a profile/);
            await form.locator("[name=when]").selectOption("always");
            await apply();
        }
        assert.equal(await rows.count(),5);
        await btn("next").click();
        assert.equal(await rows.count(),1);
        await btn("prev").click();
        await row("Check item 1").locator(".fr-name").click();
        await form.locator("[data-fr-fields] summary").click();
        await form.locator("[name=label]").fill("Discard me");
        await btn("cancel").click();
        assert.equal(await row("Discard me").count(),0);
        for (const width of [768,390,320]) {
            await page.setViewportSize({width,height:860});
            await shot("compact-"+width);
        }
        await page.setViewportSize({width:390,height:844});
        await row("Check item 1").locator(".fr-reason").click();
        await form.locator("[data-reason-choice=dismiss]").click();
        await apply();
        await command("undo");
        await page.setViewportSize({width:1440,height:960});
        await root.locator("[data-filter=search]").fill("organic");
        assert.equal(await row("No nitrites").count(),0);
        assert.equal(await rows.count(),1);
        await root.locator("[data-clear]").click();
        assert.equal(writes.length,0);
        await command("save");
        const confirm=root.locator(".fd-confirm");
        await confirm.waitFor();
        for (const input of await confirm.locator("input").all()) await input.check();
        await confirm.locator("[value=confirm]").click();
        await root.locator(".fd-draft").waitFor({state:"hidden"});
        assert.equal(writes.length,1);
        await page.reload();
        await tab("linked").click();
        await citric.locator(".fr-linked").waitFor();
        await tab("preference").click();
        assert.match(await nitrate.innerText(),/Personal preference/);
        assert.deepEqual(calls,[]);
        console.log(JSON.stringify({errors,writes:writes.length}));
    } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
