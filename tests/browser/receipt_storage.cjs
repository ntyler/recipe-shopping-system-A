const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const cookie = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.PANTRY_RECEIPT_QA;

(async () => {
    const browser = await chromium.launch({
        channel: process.env.AI_PANTRY_BROWSER_CHANNEL || (fs.existsSync(chromium.executablePath()) ? undefined : "chrome"),
        args: ["--disable-gpu","--disable-renderer-backgrounding","--disable-backgrounding-occluded-windows"]
    });
    const page = await browser.newPage({viewport:{width:1440,height:1040}, reducedMotion:"reduce"});
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    page.on("console", e => {if (e.type() === "error") errors.push(e.text().slice(0,140));});
    const panel = page.locator("#settingsReceiptStoragePanel");
    const find = s => panel.locator(s);
    const tap = name => panel.getByRole("button",{name,exact:true}).click();
    const shot = async name => {
        await page.evaluate(()=>document.fonts.ready);
        assert(await panel.evaluate(p=>[p,...p.querySelectorAll("fieldset,li,.rs-summary,[data-storage]")]
            .every(el=>el.scrollWidth<=el.clientWidth+2)));
        await find("[data-storage]:not([inert])").waitFor();
        assert(!await find("[data-retry]").isVisible());
        if (screens) await page.screenshot({path:screens+"/privacy-"+name+".png",animations:"disabled"});
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.context().route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname.endsWith("/firebase-auth.js"))
                return route.fulfill({contentType:"text/javascript",body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await page.goto(base+"/#settingsWorkspaceSection");
        await page.bringToFront();
        await page.locator('[data-settings-nav-button][data-settings-section="privacy-storage"]').click();
        await find("li").first().waitFor();
        assert.match(await page.title(),/Shopping List|Pantry|Settings/);
        assert.equal(await find("[data-count]").innerText(), "1");
        assert(!await page.locator("vite-error-overlay,#webpack-dev-server-client-overlay").count());
        await shot("desktop");
        assert.equal(await find("[name=pending_hours]").inputValue(), "24");
        await find("[name=pending_hours]").selectOption("48");
        await find('[value="cloud"]').check();
        await tap("Save preferences");
        await panel.getByText("Preferences saved.").waitFor();
        await tap("Move all to private cloud");
        await tap("Move originals");
        await panel.getByText("Moved originals for 1 receipt.").waitFor();
        await page.reload();
        await find("[data-storage]:not([inert])").waitFor();
        await find("li").first().waitFor();
        assert(await find('[value="cloud"]').isChecked());
        assert.equal(await find("[name=pending_hours]").inputValue(), "48");
        await page.setViewportSize({width:390,height:844});
        await shot("mobile");
        await find("[name=days]").selectOption("30");
        await tap("Save preferences");
        await tap("Cancel");
        assert(!await find("dialog").isVisible());
        await tap("Save preferences");
        await tap("Apply retention");
        await panel.getByText("Preferences saved.").waitFor();
        const [download] = await Promise.all([page.waitForEvent("download"),find('a[download]').click()]);
        assert(!await download.failure());
        await tap("Delete");
        await tap("Cancel");
        assert.equal(await find("[data-count]").innerText(),"1");
        await tap("Delete all originals");
        await tap("Delete originals");
        await panel.getByText("No originals saved.").waitFor();
        assert.equal(await find("[data-count]").innerText(),"0");
        process.stdout.write(JSON.stringify({errors}));
    } catch(e) {
        if (screens) await page.screenshot({path:screens+"/privacy-debug.png"});
        throw e;
    } finally {
        await browser.close();
    }
})();
