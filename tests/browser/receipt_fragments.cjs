const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, photos} = JSON.parse(require("node:fs").readFileSync(0,"utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({
        timeout:90000, channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome",
        args: ["--disable-gpu", "--disable-renderer-backgrounding",
               "--disable-backgrounding-occluded-windows", "--disable-features=CalculateNativeWinOcclusion"]
    });
    const context = await browser.newContext({viewport:{width:1440,height:960}, reducedMotion:"reduce"});
    await context.addCookies([{...cookie,url:base}]);
    await context.route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname.endsWith("/firebase-auth.js"))
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const errors = [];
    const warnings = [];
    const open = async (n, mobile=false) => {
        const page = await context.newPage();
        if (mobile) await page.setViewportSize({width:390,height:844});
        page.setDefaultTimeout(65000);
        page.on("pageerror", err => errors.push(err.name));
        page.on("console", msg => {
            if (["warning","error"].includes(msg.type()) && !msg.text().includes("409")) warnings.push(msg.type());
        });
        const root = page.locator("#aiPantrySection.pw");
        const dialog = root.locator("#pwDialog");
        await page.goto(base+"/#aiPantrySection",{waitUntil:"domcontentloaded",timeout:95000});
        await root.locator(".pw-card").first().waitFor();
        assert.match(await page.title(),/Shopping List|AI Pantry/);
        assert.equal(await page.locator("vite-error-overlay, #webpack-dev-server-client-overlay").count(),0);
        assert((await root.innerText()).length>15);
        await root.locator(".pw-upload").click();
        await dialog.locator("[name=receipt_file]").setInputFiles({
            name:"photo.png",mimeType:"image/png",buffer:Buffer.from(photos[n-1],"base64")
        });
        await dialog.locator("#aiPantryUploadReceipt [type=submit]").click();
        const panel = dialog.locator(".pr-duplicate");
        await panel.waitFor();
        assert(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+2));
        return {page,dialog,panel};
    };
    try {
        const abandoned = await open(2);
        assert.match(await abandoned.panel.innerText(), /2 product lines overlap/);
        assert(await abandoned.panel.getByText("Keep separate").isVisible());
        await abandoned.page.close();
        for (const n of [2,3]) {
            const {page,dialog,panel} = await open(n,true);
            await panel.getByText("Combine photos").click();
            const combined = dialog.locator(".pr-combined");
            await combined.waitFor();
            assert.match(await combined.innerText(), new RegExp(n+" receipt photos combined"));
            assert.equal(await dialog.locator("[name=omit_line]:checked").count(),2*(n-1));
            if (n===3) {
                assert.equal(await dialog.locator("[data-pantry-review-row]").count(),7);
                await dialog.locator("button[value=all]").click();
                await dialog.waitFor({state:"hidden"});
            }
            await page.close();
        }
        const repeat = await open(4);
        assert.match(await repeat.panel.innerText(), /part of the same receipt/);
        assert(await repeat.panel.getByText("View existing purchase").isVisible());
        await repeat.panel.getByText("Cancel").click();
        await repeat.dialog.waitFor({state:"hidden"});
        process.stdout.write(JSON.stringify({errors,warnings}));
    } finally {
        await browser.close();
    }
})();
