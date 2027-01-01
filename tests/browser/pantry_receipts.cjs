const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, text} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];
const screens = process.env.PANTRY_RECEIPT_QA;

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440, height:960}, reducedMotion:"reduce",
        timezoneId:"America/Indiana/Indianapolis", locale:"en-US"});
    const errors = [];
    page.setDefaultTimeout(6500);
    page.on("pageerror", err => errors.push(err.stack || err.message));
    await page.context().addCookies([{...cookie, url:base}]);
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript", body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname.endsWith("/test-lime.png")) return route.fulfill({contentType:"image/svg+xml",
            body:'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="green"/></svg>'});
        return route.continue();
    });
    const root = page.locator("#aiPantrySection.pw");
    const dialog = root.locator("#pwDialog");
    const find = selector => dialog.locator(selector);
    const snap = async label => {
        if (screens) await dialog.screenshot({path:screens + "/" + label + ".png", animations:"disabled"});
    };
    const tab = key => find("#pr-" + key + "-tab").click();
    const open = async () => {
        await root.locator(".pw-upload").click();
        await find("#pr-upload").waitFor();
    };
    async function layout(key, width) {
        await tab(key);
        const issues = await dialog.evaluate(d => {
            const rect = d.getBoundingClientRect();
            const problems = [];
            if (rect.bottom > innerHeight + 1 || rect.right > innerWidth + 1) problems.push("dialog");
            for (const e of [d, ...d.querySelectorAll(".pw-body,[role=tabpanel],.pr-drop,.pr-card,.pr-tabs,.pr-metadata")]) {
                if (e.scrollWidth > e.clientWidth + 1) problems.push(e.id || e.className);
            }
            return problems;
        });
        assert.deepEqual(issues, [], width + " " + key + " overflowed " + issues.join(","));
    }
    try {
        await page.goto(base + "/#aiPantrySection", {timeout:30000});
        await root.locator(".pw-card").first().waitFor({timeout:30000});
        await open();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        const submit = find("#aiPantryUploadReceipt [type=submit]");
        assert(await submit.isDisabled());
        await page.keyboard.press("ArrowRight");
        await find("#pr-history").waitFor();
        const legacy = find('[data-receipt-id="legacy"]');
        assert.match(await legacy.innerText(), /Unknown Store/);
        assert.match(await legacy.innerText(), /Jul 4, 2026/);
        assert.match(await legacy.innerText(), /10:35 PM/);
        assert(!/T02:|11Z/.test(await legacy.innerText()));
        const cards = find(".pr-card");
        assert.equal(await cards.count(), 2);
        assert.equal(await find('[data-receipt-id="empty"]').count(), 0);
        assert.equal(await find('[data-receipt-id="linked"]').count(), 0);
        const merged = find('[data-receipt-id="older"]');
        assert.match(await merged.innerText(), /3 added/);
        assert.equal(await merged.getByText("View Receipt").count(), 1);
        await merged.locator("summary").click();
        assert.match(await merged.innerText(), /Also uploaded Jun 27, 2026/);
        await merged.locator("summary").click();
        assert.equal(await find('[data-store] option[value="Hidden Store"]').count(), 0);
        assert.match(await legacy.innerText(), /1 added/);
        const first = () => cards.first().getAttribute("data-receipt-id");
        assert.equal(await first(), "legacy");
        await find("[data-order]").selectOption("old");
        assert.equal(await first(), "older");
        await find("[data-order]").selectOption("high");
        assert.equal(await first(), "older");
        await find("[data-order]").selectOption("new");
        await find("[data-store]").selectOption("ALDI");
        assert.equal(await cards.count(), 1);
        await find("[data-status]").selectOption("cancelled");
        assert.equal(await cards.count(), 0);
        await find("[data-clear]").click();
        await find("[data-dates]").click();
        await find("[data-from]").fill("2026-06-27");
        await find("[data-to]").fill("2026-06-27");
        assert.equal(await cards.count(), 1);
        await find("[data-clear]").click();
        await find("[data-dates]").click();
        await tab("images");
        await find(".pr-photo").filter({hasText:"Limes"}).click();
        await find(".pr-image-detail img").waitFor();
        await find(".pr-image-detail").getByText("Back to images").click();
        await find("[data-image-store]").selectOption("ALDI");
        assert.equal(await find(".pr-photo").count(),1);
        for (const width of [1920,1440,1024,768,430,390,375,320]) {
            await page.setViewportSize({width, height: width > 768 ? 960 : 740});
            for (const key of ["upload","history","images"]) {
                await layout(key,width);
                if ([1440,390].includes(width) && key !== "images") await snap(key + "-" + width);
            }
        }
        await page.setViewportSize({width:1440,height:960});
        await tab("upload");
        await find(".pr-drop").evaluate(el => {
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(new File(["bad"], "bad.exe"));
            el.dispatchEvent(new DragEvent("drop", {dataTransfer}));
        });
        await find("[role=alert]").waitFor();
        assert(await submit.isDisabled());
        await dialog.evaluate(async el => {
            const clipboardData = new DataTransfer();
            const canvas = document.createElement("canvas");
            const picture = await new Promise(resolve => canvas.toBlob(resolve));
            clipboardData.items.add(new File([picture], "pasted.png", {type:"image/png"}));
            el.dispatchEvent(new ClipboardEvent("paste", {clipboardData}));
        });
        await find(".pr-thumbnail").waitFor();
        await find("[data-remove]").click();
        await find("[name=receipt_file]").setInputFiles({name:"receipt.txt", mimeType:"text/plain", buffer:Buffer.from(text)});
        assert(await submit.isEnabled());
        await find("[data-remove]").click();
        assert(await submit.isDisabled());
        await find(".pr-paste summary").click();
        await find("[name=receipt_text]").fill(text);
        await submit.click();
        const store = find("input[name=store_name]");
        await store.waitFor();
        assert.equal(await store.inputValue(),"Meijer");
        const expiry = find("#aiPantryReceiptReview receipt-review-countdown");
        assert.match(await expiry.innerText(), /left to review/);
        const originalDeadline = await expiry.getAttribute("datetime");
        assert(Date.parse(originalDeadline) > Date.now());
        await snap("review");
        await page.setViewportSize({width:375,height:740});
        await layout("upload",375);
        await snap("review-mobile");
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        await open();
        await tab("history");
        assert.equal(await find(".pr-card receipt-review-countdown").getAttribute("datetime"), originalDeadline);
        await find(".pr-card").getByText("Resume Review").click();
        await store.waitFor();
        assert.equal(await expiry.getAttribute("datetime"), originalDeadline);
        await store.fill("Corner Market");
        await find("[name=currency_code]").selectOption("USD");
        await find("[name=purchase_date]").fill("2026-07-08");
        assert.equal(await find("[name=candidate_0_expiration_date]").inputValue(),"2026-07-15");
        await find("[name=candidate_0_expiration_date]").fill("2026-07-12");
        await find("[name=purchase_date]").fill("2026-07-09");
        assert.equal(await find("[name=candidate_0_expiration_date]").inputValue(),"2026-07-12");
        await find("button[value=selected]").click();
        await dialog.waitFor({state:"hidden"});
        await root.locator(".pw-card").nth(3).waitFor();
        await page.setViewportSize({width:1440,height:960});
        await root.locator("[data-pw=history]").click();
        await find("#pr-history").waitFor();
        assert.match(await cards.first().innerText(),/Jul 9, 2026 · Corner Market/);
        await snap("history");
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await snap("history-light");
        await find("#pr-history input[type=search]").fill("corner");
        assert.equal(await cards.count(),1);
        await cards.getByText("Show Items").click();
        await dialog.waitFor({state:"hidden"});
        assert.equal(await root.locator(".pw-card").count(),1);
        // Re-upload in a different format. Closing the comparison leaves no new draft.
        const duplicate = find(".pr-duplicate");
        async function uploadAgain() {
            await open();
            await find("[name=receipt_file]").setInputFiles({
                name:"renamed.txt", mimeType:"text/plain", buffer:Buffer.from(text)
            });
            await submit.click();
            await duplicate.waitFor();
            assert.match(await duplicate.innerText(), /Corner Market/);
            assert.match(await duplicate.innerText(), /1 item was previously added/);
            assert.match(await duplicate.getByText("View existing purchase").getAttribute("href"), /^\/purchase-history\?purchase=\w+$/);
            assert.match(await duplicate.getByText("View saved receipt").getAttribute("href"), /^\/pantry\/receipts\/\w+\/file$/);
            assert(!await store.isVisible());
        }
        await uploadAgain();
        await page.setViewportSize({width:375,height:740});
        await layout("upload",375);
        await snap("duplicate-mobile");
        await duplicate.getByText("Cancel", {exact:true}).click();
        await dialog.waitFor({state:"hidden"});
        await uploadAgain();
        // Lose the page without sending a cancellation request.
        await page.reload();
        await root.locator(".pw-card").first().waitFor({timeout:30000});
        await open();
        await tab("history");
        assert.equal(await cards.count(), 3);
        assert.equal(await cards.getByText("Resume Review").count(), 0);
        await page.keyboard.press("Escape");
        await dialog.waitFor({state:"hidden"});
        await uploadAgain();
        await page.setViewportSize({width:1440,height:960});
        await snap("duplicate");
        await duplicate.getByRole("button", {name:"Import anyway"}).click();
        await store.waitFor();
        await tab("history");
        assert.equal(await cards.count(), 3);
        await tab("upload");
        page.once("dialog", d => d.dismiss());
        await find("button[value=selected]").click();
        assert(await store.isVisible());
        page.once("dialog", d => d.accept());
        const added = page.waitForResponse(r => r.url().endsWith("/pantry/receipt/add"));
        await find("button[value=selected]").click();
        assert((await (await added).json()).ok);
        await dialog.waitFor({state:"hidden"});
        // An incomplete scan has two of the earlier ALDI receipt's three lines.
        await open();
        await find("[name=receipt_file]").setInputFiles({
            name:"partial.txt", mimeType:"text/plain",
            buffer:Buffer.from("ALDI\n06/27/2026\n22222 LEMON 2.55 F\n11111 PEAS 5.00 F\nTOTAL 27.55")
        });
        await submit.click();
        await duplicate.waitFor();
        assert.equal(await duplicate.locator("h3").innerText(), "Possible duplicate receipt detected");
        assert.match(await duplicate.innerText(), /2 items also match by name and price/);
        assert.equal(await duplicate.locator(".pr-comparison section").count(), 2);
        assert.equal(await duplicate.locator(".pr-comparison section").last().locator("li").count(), 2);
        assert(!await store.isVisible());
        await duplicate.getByRole("button", {name:"Import anyway"}).click();
        await store.waitFor();
        assert.match(await duplicate.innerText(), /may be a duplicate/);
        assert.equal(await find("button[value=selected]").innerText(), "Add selected again");
        page.once("dialog", d => d.accept());
        await find("button[value=cancel]").click();
        await dialog.waitFor({state:"hidden"});
        // A review can expire while the history tab is open, even behind a filter.
        await page.clock.install();
        await open();
        await tab("history");
        const savedCount = await cards.count();
        assert.equal(savedCount, 4);
        await tab("upload");
        await find("[name=receipt_file]").setInputFiles({
            name:"draft.txt", mimeType:"text/plain", buffer:Buffer.from("Fresh Grocer\n07/10/2026\n334455 APPLES 2.99 F\nTOTAL 2.99")
        });
        await submit.click();
        await expiry.waitFor();
        await tab("history");
        assert.equal(await cards.count(), savedCount + 1);
        await find("[data-status]").selectOption("added");
        await page.clock.fastForward(25 * 3600000);
        await find("[data-clear]").click();
        assert.equal(await cards.count(), savedCount);
        assert.equal(await find("#pr-history [data-count]").innerText(), savedCount + " receipts");
        assert.equal(await cards.getByText("Resume Review").count(), 0);
        process.stdout.write(JSON.stringify({errors}));
    } catch (err) {
        console.error(err, errors, await dialog.innerText({timeout:1000}).catch(()=>""));
        if (screens) await page.screenshot({path:screens + "/failed.png"});
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
