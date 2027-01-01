const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1440, height:960}, reducedMotion:"reduce"});
        page.setDefaultTimeout(7500);
        const errors = [], writes = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });
        await page.context().addCookies([{...cookie, url:base}]);
        let failLookup = false;
        await page.context().route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/api/reverse_geocode") return route.fulfill({json: failLookup ?
                {ok:false} : {ok:true, address:{street:"3 Example Street", city:"Example City", country:"Canada"}}});
            if (pathname === "/save_home_address") writes.push(req.postData());
            return route.continue();
        });
        await page.addInitScript(() => {
            window.lookups = 0;
            navigator.geolocation.getCurrentPosition = (success, failure) => {
                window.lookups++;
                if (window.failureCode) failure({code:window.failureCode});
                else success({coords:{latitude:0, longitude:0}});
            };
        });

        const root = page.locator("#home-address-section");
        const button = name => root.getByRole("button", {name, exact:true});
        const click = name => button(name).click();
        const field = key => root.locator('[name="address_' + key + '"]');
        const current = root.locator("#homeAddressSummary");
        const editor = root.locator("#homeAddressEditor");
        const status = root.locator('[role="status"]');
        const notice = message => status.filter({hasText:message}).waitFor();
        const save = async () => {
            await click("Save Address");
            await editor.waitFor({state:"hidden"});
        };
        const menu = async (label, command) => {
            await click("Actions for " + label);
            await root.getByRole("menuitem", {name:command, exact:true}).click();
        };
        const open = key => page.locator('.settings-workspace-nav [data-settings-section="' + key + '"]').click();

        await page.goto(base + "/#settingsWorkspaceSection");
        await open("location");
        await root.getByText("No home address added").waitFor();
        assert.equal(page.url(), base + "/#home-address-section");
        assert.equal(await page.evaluate(() => window.lookups), 0);

        await click("Add Address");
        assert.ok(await button("Save Address").isDisabled());
        await field("label").fill("Home");
        await click("Save Address");
        assert.equal(await field("street").getAttribute("aria-invalid"), "true");
        assert.equal(writes.length, 0);
        await field("street").fill("1 Example Street");
        await field("city").fill("Example City");
        await editor.evaluate(form => { form.requestSubmit(); form.requestSubmit(); });
        await notice("Address saved");
        assert.equal(writes.length, 1);
        await page.reload();
        await current.waitFor();
        assert.match(await current.innerText(), /1 Example Street/);
        await click("Edit Address");
        assert.ok(await button("Save Address").isDisabled());
        await field("street").fill("Uncommitted draft");
        await open("stores-shopping");
        const nearest = page.getByRole("button", {name:"Find Nearest Stores"});
        await nearest.waitFor();
        await Promise.all([
            page.waitForResponse(res => new URL(res.url()).pathname === "/save_home_address"),
            nearest.click(),
        ]);
        await nearest.filter({hasText:"Find Nearest Stores"}).waitFor();
        assert.equal(writes.length, 2);
        assert.ok(!writes.at(-1).includes("Uncommitted draft"));
        await open("location");
        assert.equal(await field("street").inputValue(), "Uncommitted draft");
        await click("Cancel");
        assert.match(await current.innerText(), /1 Example Street/);

        await click("Add Address");
        assert.equal(await field("street").inputValue(), "");
        await field("label").fill("Work");
        await field("street").fill("2 Example Street");
        await page.route("**/save_home_address", route =>
            route.fulfill({json:{ok:false, error:"Please retry your save."}}), {times:1});
        await click("Save Address");
        await notice("Please retry your save.");
        assert.equal(await field("street").inputValue(), "2 Example Street");
        assert.ok(await button("Save Address").isEnabled());
        await save();
        assert.match(await current.innerText(), /2 Example Street/);
        await menu("Home", "Edit Address");
        await field("street").fill("4 Example Street");
        await save();
        assert.match(await current.innerText(), /2 Example Street/);
        await menu("Home", "Rename");
        await field("label").fill("Cabin");
        await click("Save Name");
        await notice("Address renamed");
        await click("Use");
        await notice("Active shopping address updated");
        assert.match(await current.innerText(), /4 Example Street/);
        assert.equal(await root.locator("[data-address-list] li").count(), 2);
        await button("Actions for Cabin").press("Enter");
        await root.locator("#addressMenu:popover-open button:focus").waitFor();
        assert.equal(await root.getByRole("menuitem", {name:"Set as Active"}).count(), 0);
        await page.keyboard.press("ArrowDown");
        assert.equal(await page.locator(":focus").textContent(), "Rename");
        await page.keyboard.press("Escape");
        await root.locator("#addressMenu").waitFor({state:"hidden"});
        await menu("Work", "Set as Active");
        await current.filter({hasText:"2 Example Street"}).waitFor();
        page.once("dialog", dialog => dialog.dismiss());
        await menu("Cabin", "Remove");
        assert.equal(await root.locator("[data-address-list] li").count(), 2);
        page.once("dialog", dialog => dialog.accept());
        await menu("Cabin", "Remove");
        await notice("Removed from Saved Addresses");
        assert.equal(await root.locator("[data-address-list] li").count(), 1);
        let prompt;
        page.once("dialog", dialog => { prompt = dialog.message(); return dialog.accept(); });
        await menu("Work", "Remove");
        await root.locator("[data-address-empty]").waitFor();
        assert.match(prompt, /remain your active/);
        assert.match(await current.innerText(), /2 Example Street/);

        const count = writes.length;
        for (const [code, message] of [[1,"denied"],[2,"could not determine"],[3,"timed out"],[0,"Couldn’t find"]]) {
            failLookup = true;
            await page.evaluate(value => { window.failureCode = value; }, code);
            await click("Use My Location");
            await notice(message);
            assert.ok(await field("street").isEditable());
            await click("Cancel");
        }
        failLookup = false;
        await click("Use My Location");
        await notice("Review the detected address");
        assert.equal(await field("street").inputValue(), "3 Example Street");
        assert.equal(writes.length, count);
        await click("Cancel");
        assert.match(await current.innerText(), /2 Example Street/);
        await click("Use My Location");
        await notice("Review the detected address");
        await save();
        await open("profile");
        await page.goBack();
        await current.waitFor();
        assert.match(await current.innerText(), /3 Example Street/);
        await page.goForward();
        await page.locator("#settingsProfilePanel").waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
