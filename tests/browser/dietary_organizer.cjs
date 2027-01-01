const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {screens} = JSON.parse(fs.readFileSync(0,"utf8"));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], saves = [], requests = [], base = process.argv[2];
    const page = await browser.newPage({viewport:{width:1440,height:940},colorScheme:"dark",reducedMotion:"reduce"});
    page.setDefaultTimeout(5500);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{ if (["warning","error"].includes(m.type())) errors.push(m.text().slice(0,140)); });
    let fail = false;
    await page.route("**/*",async route=>{
        const req = route.request(), {origin,pathname} = new URL(req.url());
        if (pathname === "/static/js/firebase-auth.js") return route.fulfill({contentType:"text/javascript",body:""});
        if (origin !== base) return route.fulfill({status:200,body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (req.method() !== "GET") {
            if (!pathname.startsWith("/api/food_rules")) return route.fulfill({json:{ok:true}});
            if (pathname === "/api/food_rules") saves.push(req.postDataJSON());
            if (pathname.endsWith("/organize")) {
                requests.push(req.postDataJSON());
                if (fail) return route.fulfill({json:{ok:false,error:"Try again."}});
            }
        }
        return route.continue();
    });
    const dialog = page.locator("#dietaryOrganizer");
    const fields = page.locator("#rulesCard .dp-private");
    const pending = fields.locator(".fd-draft");
    const org = selector=>dialog.locator(selector);
    const click = key=>org("[data-action="+key+"]").click();
    const launch = page.locator("#rulesCard [data-profile-command=organize]");
    const save = fields.locator("[data-table-action=save]");
    const shot = async name=>{
        assert.ok(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1 &&
            d.querySelector(".org-body").scrollWidth<=d.querySelector(".org-body").clientWidth+1 &&
            d.getBoundingClientRect().bottom<=innerHeight && d.getBoundingClientRect().top>=0));
        if (!screens) return;
        fs.mkdirSync(screens,{recursive:true});
        await page.screenshot({path:screens+"/"+name+".png",animations:"disabled"});
    };
    const analyze = async ()=>{
        await org("[data-share]").check();
        await click("analyze");
        await org("[data-action=apply]").waitFor();
    };
    try {
        await page.goto(base+"/test-rules");
        await page.evaluate(()=>sessionStorage.setItem("pantry.ruleLayout","table"));
        await page.locator('[data-settings-section="rules-automation"]').click();
        await launch.waitFor();
        assert.equal(await page.title(),"Shopping List");
        assert.equal(page.url(),base+"/#rulesCard");
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await launch.click();
        await shot("organize-scope");
        assert.ok(await org("[data-action=analyze]").isDisabled());
        await org("[data-scope]").selectOption("selected");
        await org("[data-pick]").first().check();
        await org("[data-share]").check();
        fail = true;
        await click("analyze");
        await org("[data-action=retry]").waitFor();
        fail = false;
        await click("retry");
        await org("[data-action=apply]").waitFor();
        assert.equal(requests[0].rules.length,1);
        await click("setup");
        await org("[data-scope]").selectOption("all");
        assert.ok(await org("[data-action=analyze]").isDisabled());
        await click("resume");
        await click("regenerate");
        await click("retry");
        await org("[data-action=apply]").waitFor();
        assert.deepEqual(requests.at(-1),requests[0]);
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        assert.equal(saves.length,0);

        const label = fields.locator("tr:has([data-category=require]) [data-cell=label]").first();
        await label.fill("My organic draft");
        await launch.click();
        await analyze();
        assert.equal(await org("[data-pid]").count(),2);
        await shot("organize-review");
        await click("none");
        assert.ok(await org("[data-action=apply]").isDisabled());
        await click("all");
        await click("expand");
        await org("[data-member]").last().uncheck();
        await org("[data-ind]").first().uncheck();
        await org("[data-enabled]").first().uncheck();
        assert.ok(await org("[data-action=apply]").isDisabled());
        assert.match(await org(".org-impact").innerText(),/Deactivate/);
        await org("[data-enabled]").first().check();
        await org("[data-impact]").check();
        await click("apply");
        assert.equal(saves.length,0);
        assert.equal(Number(await fields.locator("[data-metric=profiles] b").innerText()),2);
        await fields.locator("[data-table-action=undo]").click();
        assert.equal(Number(await fields.locator("[data-metric=profiles] b").innerText()),0);
        assert.equal(await label.inputValue(),"My organic draft");
        await fields.locator("[data-table-action=redo]").click();
        assert.equal(Number(await fields.locator("[data-metric=profiles] b").innerText()),2);
        await save.click();
        await pending.waitFor({state:"hidden"});
        assert.equal(saves.length,1);
        assert.deepEqual(saves[0].dietary.profiles.map(g=>g.rule_ids.length),[1,2]);
        assert.equal(saves[0].dietary.rows.require[0].independent,false);
        await page.reload();
        await launch.waitFor();
        // Conflicts and duplicates can include unsaved rule rows. Only an explicit
        // merge removes a row, and the whole edit must be reversible.
        await fields.locator("[data-profile-view=types]").click();
        for (const category of ["require","avoid"]) {
            const group = fields.locator("[data-group="+category+"]");
            await group.locator("[data-add-rule]").click();
            const row = group.locator("tr[data-new]");
            await row.locator("[data-cell=label]").fill("Organic "+category);
            await row.locator("[data-cell=terms]").fill("organic");
        }
        await fields.locator("[data-profile-view=table]").click();
        assert.ok(Number(await fields.locator("[data-metric=conflict] b").innerText())>0);
        await launch.click();
        await org("[data-scope]").selectOption("all");
        await analyze();
        assert.equal(requests.at(-1).new_ids.length,2);
        await org(".org-notes summary").click();
        assert.match(await org(".org-notes").innerText(),/Contradiction/);
        await click("merge");
        assert.match(await org(".org-impact").innerText(),/Merge into/);
        await click("expand");
        await org("[data-pid] [data-action=rule]").last().click();
        await org("[data-category]").selectOption("prefer");
        await click("update");
        assert.match(await org(".org-impact").innerText(),/Avoid → Prefer/);
        await org("[data-impact]").check();
        await click("apply");
        assert.equal(await fields.locator("tr[data-rid]").count(),5);
        assert.equal(await fields.locator("tr[data-rid] [data-category=prefer]").count(),1);
        await fields.locator("[data-table-action=undo]").click();
        assert.equal(await fields.locator("tr[data-rid]").count(),6);
        await fields.locator("[data-table-action=discard]").click();
        await pending.waitFor({state:"hidden"});
        assert.equal(saves.length,1);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await page.setViewportSize({width:390,height:844});
        await launch.click();
        await shot("organize-mobile");
        await org("[data-scope]").selectOption("assigned");
        await analyze();
        assert.equal(requests.at(-1).rules.length,3);
        assert.equal(await org("[data-pid]").count(),2);
        await shot("organize-mobile-review");
        await click("new");
        const custom = org("[data-pid]").last();
        await custom.locator("[data-name]").fill("Private checks");
        await custom.locator("[data-kind]").selectOption("Medical condition");
        await custom.locator("select[data-extra]").selectOption({index:1});
        await custom.locator("[data-action=link]").click();
        assert.ok(await org("[data-action=apply]").isDisabled());
        await org("[data-approve]").check();
        assert.ok(await org("[data-action=apply]").isEnabled());
        await org("footer [data-action=cancel]").click();
        await dialog.waitFor({state:"hidden"});
        assert.equal(saves.length,1);
        process.stdout.write(JSON.stringify({errors}));
    } catch(e) {
        console.error(errors,await dialog.innerText({timeout:400}).catch(()=>"no dialog"));
        throw e;
    } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
