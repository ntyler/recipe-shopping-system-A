const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, photos} = JSON.parse(require("node:fs").readFileSync(0,"utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({
        channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome",
        args: ["--disable-gpu", "--disable-renderer-backgrounding",
               "--disable-backgrounding-occluded-windows", "--disable-features=CalculateNativeWinOcclusion"]
    });
    const page = await browser.newPage({viewport:{width:1440,height:980}, reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(45000);
    page.on("pageerror", e => errors.push(e.message));
    await page.context().addCookies([{...cookie,url:base}]);
    await page.context().route("**/*", route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname.endsWith("/firebase-auth.js"))
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const root = page.locator("#aiPantrySection.pw");
    const dialog = root.locator("#pwDialog");
    const find = selector => dialog.locator(selector);
    const file = n => ({name:"part" + n + ".png", mimeType:"image/png",buffer:Buffer.from(photos[n-1],"base64")});
    try {
        await page.goto(base + "/#aiPantrySection");
        await page.bringToFront();
        await root.locator(".pw-card").first().waitFor();
        await root.locator(".pw-upload").click();
        await find("#pr-upload").waitFor();
        await find("[name=receipt_file]").setInputFiles([file(2),file(1)]);
        await find("[data-camera]").setInputFiles(file(3));
        await find('[aria-label="Move photo 2 up"]').click();
        await find("[data-camera]").setInputFiles(file(3));
        await find('[aria-label="Remove photo 4"]').click();
        assert.deepEqual(await find(".pr-parts li strong").allTextContents(),["part1.png","part2.png","part3.png"]);
        await page.setViewportSize({width:375,height:812});
        assert(await find(".pr-parts").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await find("#aiPantryUploadReceipt [type=submit]").click();
        const combined = find(".pr-combined");
        await combined.waitFor();
        assert.match(await combined.innerText(),/4 overlapping lines automatically skipped/);
        await combined.locator("summary").click();
        assert.equal(await find("[name=omit_line]:checked").count(),4);
        assert(!await find("button[value=all]").isVisible());
        await find("button[value=resolve_photos]").click();
        await find("button[value=all]").waitFor();
        assert.equal(await find("[data-pantry-review-row]").count(),7);
        await find("button[value=all]").click();
        await dialog.waitFor({state:"hidden"});
        await page.goto(base+"/purchase-history");
        await page.locator("[data-trip]").first().waitFor();
        assert.equal(await page.locator("[data-trip]").count(),1);
        // Phone layouts show the trip list first.
        await page.locator("[data-trip]").click();
        await page.locator(".ph-list summary").filter({hasText:"View receipt"}).first().click();
        assert.equal(await page.locator(".ph-receipt img").count(),3);
        process.stdout.write(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
