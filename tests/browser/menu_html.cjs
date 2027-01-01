const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {pathToFileURL} = require("node:url");
const {cookie,id} = JSON.parse(fs.readFileSync(0,"utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1920,height:1032}, reducedMotion:"reduce"});
    const offline = await browser.newPage({viewport:{width:1200,height:900}, javaScriptEnabled:false});
    const errors = [];
    for (const tab of [page,offline]) {
        tab.on("pageerror", error => errors.push(error.message));
        tab.on("console", msg => {
            if (["error","warning"].includes(msg.type())) errors.push(msg.text());
        });
    }
    await page.context().addCookies([{...cookie,url:origin}]);
    await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.origin !== origin || url.pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    await offline.context().setOffline(true);
    offline.on("request", request => {
        if (/^https?:/.test(request.url())) errors.push("Unexpected network request");
    });
    const shot = async (tab,name) => {
        if (process.env.RECIPE_SCREENSHOTS) await tab.screenshot({
            path:path.join(process.env.RECIPE_SCREENSHOTS,"html-"+name+".png"),animations:"disabled",
        });
    };
    const html = page.getByRole("button",{name:"Export HTML"});
    async function download() {
        const [file] = await Promise.all([page.waitForEvent("download"), html.click()]);
        assert.match(file.suggestedFilename(),/^Juniper & Rice .*\.html$/);
        const local = (await file.path())+".html";
        await file.saveAs(local);
        try {
            const text = fs.readFileSync(local,"utf8");
            assert.doesNotMatch(text,/<script|Private branding notes|example\.com|msEditor|recipe_url|data-index=|viewer_user_id/i);
            await offline.goto(pathToFileURL(local).href);
            assert.equal(await offline.locator(".mp-dish").count(),222);
            assert.equal(await offline.locator(".mp-dish-name").last().innerText(),"Milk tea <3");
            assert.ok(await offline.locator("img").evaluateAll(images => images.length>0 &&
                images.every(img => img.src.startsWith("data:image/") && img.naturalWidth>0)));
        } finally { fs.unlinkSync(local); }
    }
    try {
        const editor = origin+"/cookbooks/supper/menu-builder?menu="+id;
        await page.goto(editor);
        await html.waitFor();
        assert.equal(page.url(),editor);
        assert.match(await page.title(),/Menu Studio/);
        assert.equal(await page.locator("#msSheets .mp-dish").count(),222);
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await shot(page,"studio");
        for (const width of [1280,1024,768,430,390,320]) {
            await page.setViewportSize({width,height:844});
            const bar = page.locator("#msEditor .ms-bar");
            assert.ok(await bar.evaluate(el => el.scrollWidth<=el.clientWidth+1 &&
                [...el.querySelectorAll(".ms-actions button")].every(b =>
                    b.getBoundingClientRect().right<=innerWidth+1 && b.scrollWidth<=b.clientWidth+1)), "Toolbar at "+width);
            if (width===390) await shot(page,"studio-phone");
        }
        await download();
        assert.equal(await offline.title(),"Juniper & Rice · Dinner");
        assert.equal(await offline.locator(".mp-price").count(),222);
        assert.equal(await offline.locator(".mp-star").count(),1);
        assert.equal(await offline.locator(".mp-desc").last().innerText(),'</style><script>alert("test")</script>');
        assert.equal(await offline.locator(".mp-logo,.mp-banner img,.mp-section-photo").count(),3);
        assert.equal(await offline.locator(".mp-note").innerText(),"Served hot or iced");
        assert.equal(await offline.locator("nav a").count(),10);
        assert.equal(await offline.locator(".mp-grid").first().evaluate(el => getComputedStyle(el).gridTemplateColumns.split(" ").length),2);
        await shot(offline,"page");
        for (const width of [390,320]) {
            await offline.setViewportSize({width,height:844});
            assert.ok(await offline.evaluate(() => document.documentElement.scrollWidth<=innerWidth));
            assert.equal(await offline.locator(".mp-grid").first().evaluate(el => getComputedStyle(el).gridTemplateColumns.split(" ").length),1);
            if (width===390) await shot(offline,"phone");
        }
        await offline.getByText("Jump to a section").click();
        assert.ok(await offline.locator("nav a").evaluateAll(links => links.every(a =>
            a.getBoundingClientRect().left>=0 && a.getBoundingClientRect().right<=innerWidth)));
        await offline.getByRole("link",{name:"Tea",exact:true}).click();
        assert.equal(new URL(offline.url()).hash,"#section-10");
        await page.setViewportSize({width:1440,height:960});
        await page.locator("#msEditor summary").filter({hasText:"Menu details"}).click();
        await page.locator('[data-field="prices"]').uncheck();
        await page.locator('[data-field="descriptions"]').uncheck();
        await page.locator("#msEditor summary").filter({hasText:"Studio presets"}).click();
        await page.locator('#msEditor [data-look="midnight"]').click();
        await download();
        assert.equal(await offline.locator(".mp-price,.mp-desc,.mp-estimate,.mp-logo,.mp-banner").count(),0);
        assert.equal(await offline.locator("img.mp-ornament").count(),1);
        assert.ok(await page.locator("#msSave").isDisabled());
        await shot(offline,"preset");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot(page,"failure");
        throw new Error(error.stack+" "+JSON.stringify(errors));
    } finally { await browser.close(); }
})();
