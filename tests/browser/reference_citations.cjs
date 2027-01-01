const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens} = JSON.parse(require("fs").readFileSync(0,"utf8"));
const base = process.argv[2];
(async () => {
    const browser = await chromium.launch({channel:"chrome", headless:true});
    try {
        const page = await browser.newPage({viewport:{width:1920,height:1040}});
        page.setDefaultTimeout(8500);
        const errors = [];
        page.on("pageerror",error=>errors.push(error.message));
        page.on("console",m=>{if (["error","warning"].includes(m.type())) errors.push(m.text());});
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
        assert.match(await page.locator("body").innerText(),/Health Conditions Master Library/);
        await page.locator('[data-id="hc010"] [data-details=references]').click();
        await panel.locator("[data-combined-state=none]").waitFor();
        await modal.locator("[data-review-one]").first().click();
        await panel.locator("[data-combined-state=verified]").waitFor();
        await panel.locator('[data-combined-field="category"] > summary').click();
        assert.match(await panel.innerText(),/4 of 4 core checks verified/);
        assert.match(await panel.innerText(),/P028/);
        const card=modal.locator("[data-report]").first();
        assert.match(await card.locator(".hc-metadata").innerText(),/No clear source review date/);
        assert.doesNotMatch(await card.locator(".hc-validation").innerText(),/outside the field|P060|Verification error/);
        const shot=async (element,name)=>{
            await element.evaluate(e=>e.scrollIntoView({block:"start"}));
            assert(await element.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
            if(screens) await page.screenshot({path:screens+"/cholesterol-"+name+".png", animations:"disabled"});
        };
        await shot(panel,"desktop");
        const technical=card.locator(":scope > .hc-diagnostics");
        assert.equal(await technical.getAttribute("open"),null);
        await technical.locator("summary").click();
        assert.match(await technical.innerText(),/Original citations · P002/);
        assert.match(await technical.innerText(),/Reconciled citations · P002, P028, P060/);
        await shot(technical,"diagnostics");
        await technical.locator("summary").click();
        await page.setViewportSize({width:390,height:844});
        await shot(panel,"mobile");
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1);});
