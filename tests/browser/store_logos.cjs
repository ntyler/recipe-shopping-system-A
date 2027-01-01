const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const {cookie, logo: artwork} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const upload = {name:"market.png", mimeType:"image/png", buffer:Buffer.from(artwork, "base64")};

(async () => {
    const browser = await chromium.launch({channel:"chrome"});
    const page = await browser.newPage({viewport:{width:390,height:844}, reducedMotion:"reduce"});
    const errors = [];
    await page.context().addCookies([{...cookie, url:base}]);
    page.on("pageerror", e => errors.push(e.message));
    await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (["grocer.org","fresh.org"].includes(url.hostname)) errors.push("Browser contacted the store");
        if (url.origin !== base || url.pathname.endsWith("/firebase-auth.js"))
            return route.fulfill({contentType:"text/javascript",body:""});
        if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    try {
        // Start outside the directory, before any store has been edited.
        await page.goto(base + "/shopping-lists");
        const oldLogo = page.locator("[data-shopping-stores] store-logo[brand=old_market] img");
        await oldLogo.evaluate(img => img.decode());
        const oldSrc = await oldLogo.getAttribute("src");
        await page.goto(base + "/stores");
        const oldCard = page.locator("[data-store-row=old_market] store-logo img");
        await oldCard.evaluate(img => img.decode());
        assert.equal(await oldCard.getAttribute("src"), oldSrc);
        await page.locator("[data-store-action=add]").click();
        const dialog = page.locator(".stores-dialog");
        assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await dialog.locator("[name=store_label]").fill("The Grocer");
        await dialog.locator("[name=homepage_url]").fill("https://grocer.org");
        await dialog.locator("[type=submit]").click();
        const row = page.locator("[data-store-row=the_grocer]");
        const logo = row.locator("store-logo img");
        await logo.evaluate(img => img.decode());
        const src = await logo.getAttribute("src");
        assert.match(src, /^\/api\/stores\/logos\//);
        assert.equal(await logo.getAttribute("alt"), "");
        await page.getByRole("button", {name:"List view"}).click();
        await logo.evaluate(img => img.decode());
        const choose = dialog.locator("[name=store_logo]");
        const reset = dialog.locator("[data-reset-logo]");
        const save = dialog.locator("[type=submit]");
        const preview = dialog.locator(".store-logo-preview > img");
        const manage = row.locator("[data-store-action=manage]");
        await manage.click();
        // The file picker, keyboard paste and drag all stage the same multipart field.
        // Use isolated image data so the tests never read or replace the desktop clipboard.
        const picker = dialog.locator("store-logo-picker");
        const paste = dialog.locator("[data-paste-logo]");
        const transfer = await page.evaluateHandle(async data => {
            const image = await (await fetch("data:image/png;base64," + data)).blob();
            const transfer = new DataTransfer();
            transfer.items.add(new File([image], "clipboard.png", {type:"image/png"}));
            Object.defineProperty(navigator, "clipboard", {configurable:true, value:{
                read: async () => [new ClipboardItem({"image/png":image})]
            }});
            return transfer;
        }, artwork);
        await paste.click();
        await preview.evaluate(img => img.decode());
        assert.equal(await choose.evaluate(el => el.files[0].type), "image/png");
        await reset.click();
        await page.evaluate(() => { navigator.clipboard.read = async () => {throw new Error("permission denied")}; });
        await paste.click();
        await dialog.locator("small[role=alert]").waitFor();
        assert.match(await dialog.locator("small[role=alert]").textContent(), /Paste command/);
        assert.equal(await preview.count(), 0);
        await choose.setInputFiles({...upload,buffer:Buffer.from("invalid")});
        await dialog.locator("small[role=alert]").waitFor();
        await choose.setInputFiles(upload);
        await preview.evaluate(img => img.decode());
        assert.equal(await reset.textContent(), "Undo");
        await reset.click();
        assert.equal(await preview.count(), 0);
        const name = dialog.locator("[name=store_label]");
        await name.focus();
        assert.equal(await name.evaluate(el => {
            const clipboardData = new DataTransfer();
            clipboardData.setData("text/plain", "New store name");
            return el.dispatchEvent(new ClipboardEvent("paste", {clipboardData, bubbles:true, cancelable:true}));
        }), true, "Text paste should pass through to the focused input");
        assert.equal(await name.evaluate((el, clipboardData) =>
            el.dispatchEvent(new ClipboardEvent("paste", {clipboardData, bubbles:true, cancelable:true})), transfer), false);
        await preview.evaluate(img => img.decode());
        assert.equal(await name.inputValue(), "The Grocer");
        await save.click();
        const manual = row.locator("store-logo img[src*='upload-']");
        await manual.evaluate(img => img.decode());
        const uploadedSrc = await manual.getAttribute("src");
        await manage.click();
        await reset.waitFor();
        assert.equal(await reset.textContent(), "Use automatic");
        assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await reset.click();
        await dialog.getByRole("button", {name:"Cancel"}).click();
        await manage.click();
        await dialog.locator("store-logo img[src*='upload-']").evaluate(img => img.decode());
        await dialog.getByRole("button", {name:"Cancel"}).click();
        await dialog.waitFor({state:"hidden"});
        assert(await page.evaluate(clipboardData => document.body.dispatchEvent(
            new ClipboardEvent("paste", {clipboardData, bubbles:true, cancelable:true})), transfer));
        await transfer.dispose();
        await page.setViewportSize({width:1440,height:900});
        await page.goto(base + "/shopping-lists");
        const sidebar = page.locator("[data-shopping-stores] store-logo[brand=the_grocer] img");
        await sidebar.evaluate(img => img.decode());
        assert.equal(await sidebar.getAttribute("src"), uploadedSrc);
        assert(await sidebar.isVisible());
        await page.goto(base + "/stores");
        await manage.click();
        await reset.click();
        await save.click();
        await row.locator("store-logo img:not([src*='upload-'])").evaluate(img => img.decode());
        assert.equal(await logo.getAttribute("src"), src);
        await page.locator("[data-store-action=add]").click();
        await dialog.locator("[name=store_label]").fill("No Website");
        const drop = await picker.evaluateHandle((el, data) => {
            const dataTransfer = new DataTransfer();
            const drag = type => el.dispatchEvent(new DragEvent(type, {dataTransfer, bubbles:true, cancelable:true}));
            dataTransfer.setData("text/uri-list", "https://grocer.org/logo.png");
            if (drag("drop") || !el.textContent.includes("Copy Image")) throw Error("Link drop should stay in editor");
            dataTransfer.clearData();
            const pixels = Uint8Array.from(atob(data), c => c.charCodeAt(0));
            const file = new File([pixels], "drop.png", {type:"image/png"});
            dataTransfer.items.add(file);
            if (drag("dragover") || !el.hasAttribute("data-dragging")) throw Error("Drag target was not highlighted");
            drag("dragleave");
            if (el.hasAttribute("data-dragging")) throw Error("Drag highlight persisted");
            dataTransfer.items.add(file);
            drag("drop");
            dataTransfer.items.remove(1);
            return dataTransfer;
        }, artwork);
        assert.match(await dialog.locator("small[role=alert]").textContent(), /one logo/);
        await picker.dispatchEvent("dragover", {dataTransfer:drop});
        await picker.locator(".store-logo-preview").dispatchEvent("drop", {dataTransfer:drop});
        await drop.dispose();
        assert.equal(await picker.getAttribute("data-dragging"), null);
        await preview.evaluate(img => img.decode());
        assert.equal(await choose.evaluate(el => el.files[0].name), "drop.png");
        await save.click();
        await page.locator("[data-store-row=no_website] store-logo img[src*='upload-']").evaluate(img => img.decode());
        const aldi = page.locator("[data-store-row=aldi]");
        await aldi.locator("[data-store-action=manage]").click();
        await choose.setInputFiles(upload);
        await save.click();
        await aldi.locator("store-logo img[src*='upload-']").evaluate(img => img.decode());
        await page.goto(base + "/shopping-lists");
        await page.locator("[data-shopping-stores] store-logo[brand=aldi] img[src*='upload-']").evaluate(img => img.decode());
        await page.goto(base + "/stores");
        await aldi.locator("[data-store-action=manage]").click();
        await dialog.getByRole("button", {name:"Restore default"}).click();
        await dialog.locator("store-logo img[data-brand=aldi]").evaluate(img => img.decode());
        await save.click();
        await aldi.locator("store-logo img[data-brand=aldi]").evaluate(img => img.decode());
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });
