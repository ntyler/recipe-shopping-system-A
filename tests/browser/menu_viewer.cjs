const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const origin = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:960}, reducedMotion:"reduce"});
    const errors = [];
    let changed = false, recovered = false;
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", msg => {
        if (msg.location().url.includes("v=outdated") && msg.text().includes("409")) return;
        if (["warning","error"].includes(msg.type())) errors.push(msg.text() + " " + msg.location().url);
    });
    page.setDefaultTimeout(30000);
    await page.context().addCookies([{...cookie, url:origin}]);
    await page.route("**/*", async route => {
        const {origin:site,pathname} = new URL(route.request().url());
        if (site !== origin || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript", body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        // The print layout changed while the user was looking at a cached cover.
        if (pathname.endsWith("/thumbnail")) {
            const query = new URL(route.request().url()).searchParams;
            if (!query.has("page") && !changed) {
                changed = true;
                const response = await route.fetch({timeout:120000});
                const body = await response.json();
                if (body.preview) body.preview.version = "outdated";
                return route.fulfill({response,json:body});
            }
            if (query.get("v") === "outdated") recovered = true;
        }
        return route.continue();
    });
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
            path:process.env.RECIPE_SCREENSHOTS + "/viewer-" + name + ".png", animations:"disabled",
        });
    };
    const viewer = page.locator(".ml-page-dialog[open]");
    const tool = name => viewer.getByRole("button", {name,exact:true});
    const sheet = viewer.locator(".mv-sheet").first();
    const onPage = async number => {
        await sheet.locator('img[alt*="Page ' + number + ' of"]').waitFor({timeout:90000});
        assert.equal(await viewer.getByRole("spinbutton").inputValue(), String(number));
        assert.equal(await viewer.locator("[aria-current=page]").textContent(), String(number));
        assert.ok(await viewer.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1));
    };
    const open = async root => {
        const card = page.locator(root + " .ml-card").filter({hasText:"Midnight"});
        await card.locator(".ml-preview").click({timeout:120000});
    };
    try {
        await page.goto(origin + "/menus");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await open("[data-menus]");
        await onPage(1);
        assert.ok(await tool("First page").isDisabled());
        await page.keyboard.press("ArrowRight");
        await onPage(2);
        await page.waitForFunction(() => [...document.querySelectorAll(".ml-page-dialog[open] [data-page]")]
            .every(btn => btn.querySelector("img")?.naturalWidth), null, {timeout:60000});
        await shot("reader");
        const choice = viewer.getByRole("combobox",{name:"Menu version"});
        const initial = await choice.inputValue();
        await choice.selectOption({index:1});
        await onPage(2);
        assert.match(await sheet.locator("img").getAttribute("alt"), /Classic/);
        assert.match(await viewer.locator(".mv-pane").first().locator("a").getAttribute("href"),
            new RegExp((await choice.inputValue()).split(":").pop()));
        await tool("Compare").click();
        await viewer.locator(".mv-sheet img").nth(1).waitFor({timeout:90000});
        assert.ok(recovered);
        await tool("First page").click();
        await onPage(1);
        await viewer.locator(".mv-sheet img").nth(1).waitFor();
        await shot("compare");
        await tool("Compare").click();
        await choice.selectOption(initial);
        await tool("Last page").click();
        assert.ok(await tool("Next page").isDisabled());
        const jump = viewer.getByRole("spinbutton");
        await jump.fill("1");
        await jump.press("Enter");
        await onPage(1);
        await tool("Go to page 2").click();
        await onPage(2);
        await tool("Zoom in").click();
        assert.equal(await tool("Fit page").textContent(),"125%");
        await tool("Zoom out").click();
        await tool("Fullscreen").click();
        await tool("Exit fullscreen").waitFor();
        await shot("full");
        await tool("Exit fullscreen").click();
        await tool("Fullscreen").waitFor();
        await page.keyboard.press("Escape");
        await viewer.waitFor({state:"hidden"});
        await page.goto(origin + "/cookbooks#cookbooksCard/supper/linked");
        await open("[data-linked-library]");
        await onPage(2);
        assert.match(await viewer.locator(".mv-pane").first().locator("a").getAttribute("href"),/from=linked/);
        await tool("Previous page").click();
        await onPage(1);
        await page.setViewportSize({width:390,height:844});
        await page.waitForFunction(() => document.querySelector(".ml-page-dialog[open] [data-page] img")?.naturalWidth);
        await shot("dialog");
        const touch = await page.context().newCDPSession(page);
        await touch.send("Emulation.setTouchEmulationEnabled", {enabled:true, maxTouchPoints:2});
        const bounds = await sheet.boundingBox();
        const gesture = (type,offsets) => touch.send("Input.dispatchTouchEvent",{type,touchPoints:
            offsets.map((offset,id) => ({id, x:bounds.x + bounds.width/2 + offset,y:bounds.y + bounds.height/2}))});
        await gesture("touchStart",[90]);
        await gesture("touchMove",[-90]);
        await gesture("touchEnd",[]);
        await onPage(2);
        await gesture("touchStart",[-30,30]);
        await gesture("touchMove",[-70,70]);
        await gesture("touchEnd",[]);
        await page.waitForFunction(() => document.querySelector(".ml-page-dialog[open] [data-fit]").textContent !== "100%");
        await shot("pinch");
        await tool("Fit page").click();
        await touch.send("Emulation.setTouchEmulationEnabled", {enabled:false});
        await touch.detach();
        await page.setViewportSize({width:320,height:640});
        await onPage(2);
        await shot("small");
        await page.setViewportSize({width:844,height:390});
        await onPage(2);
        await shot("landscape");
        await tool("Close preview").click();
        assert.equal(await page.locator("vite-error-overlay,nextjs-portal").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("failure");
        throw new Error(error.stack + JSON.stringify(errors));
    } finally { await browser.close(); }
})();
