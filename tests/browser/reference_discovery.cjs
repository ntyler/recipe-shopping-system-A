const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens} = JSON.parse(require("fs").readFileSync(0,"utf8"));
const base = process.argv[2];
(async () => {
    const browser = await chromium.launch({channel:"chrome", headless:true});
    try {
        const page = await browser.newPage({viewport:{width:1920,height:1040}});
        page.setDefaultTimeout(8500);
        const errors = [], prompts = [];
        page.on("pageerror",error=>errors.push(error.message));
        page.on("console",m=>{if (["error","warning"].includes(m.type())) errors.push(m.text());});
        page.on("dialog",async prompt=>{
            prompts.push(prompt.message());
            if (prompts.length===1) await prompt.dismiss();
            else await prompt.accept();
        });
        await page.route("**/*",route=>{
            const url = new URL(route.request().url());
            if (url.origin!==base || url.pathname==="/static/js/firebase-auth.js") {
                return route.fulfill({contentType:"application/javascript",body:""});
            }
            if (url.pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await page.goto(base+"/test-rules");
        const url=base+"/admin/master-data/health-conditions";
        await page.goto(url);
        assert.equal(page.url(),url);
        assert.match(await page.title(),/Health Conditions/);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        const modal=page.locator(".hc-editor"), panel=modal.locator("[data-combined]");
        await page.locator('[data-id="hc012"] [data-details=references]').click();
        await panel.locator("[data-combined-state=none]").waitFor();
        const review=modal.locator("[data-review-one]").first();
        await review.click();
        assert.match(prompts[0],/Search for missing evidence/);
        assert.equal(await panel.locator("[data-candidate]").count(),0);
        await review.click();
        const add=panel.locator("[data-combined-action=add_candidate]");
        await add.waitFor();
        assert.equal(prompts.length,2);
        assert.equal(await modal.locator(".hc-source").count(),1);
        assert.match(await panel.innerText(),/Supporting reference available/);
        const shot=async name=>{
            await panel.evaluate(e=>e.scrollIntoView({block:"start"}));
            assert(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
            if (screens) await page.screenshot({path:screens+"/review-crohn-"+name+".png",animations:"disabled"});
        };
        await shot("suggested");
        await add.click();
        await panel.locator("[data-combined-state=verified]").waitFor();
        await panel.locator('[data-combined-field="description"] > summary').click();
        assert.match(await panel.innerText(),/4 of 4 core checks/);
        assert.equal(await modal.locator(".hc-source").count(),2);
        await shot("verified");
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference("light"));
        await shot("mobile");
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1);});
