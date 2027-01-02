const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {screens, archive, numbered, ...cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport:{width:1366, height:850}});
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [], edits = [], undos = [], redos = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", message => {
            if (["error","warning"].includes(message.type()) && !message.text().includes("409"))
                errors.push(message.text());
        });
        await page.route("**/*", route => {
            const request = route.request(), url = new URL(request.url());
            if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript", body:""});
            if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (request.method() === "PATCH") edits.push(request.postDataJSON());
            if (url.pathname === "/api/menu-exports/undo-rename" && request.method() === "POST")
                undos.push(request.postDataJSON());
            if (url.pathname === "/api/menu-exports/redo-rename" && request.method() === "POST")
                redos.push(request.postDataJSON());
            return route.continue();
        });
        const shot = async name => {
            if (screens) await page.screenshot({path:screens + "/rename-" + name + ".png"});
        };
        const root = page.locator("[data-exports]"), cards = root.locator(".ml-card");
        const card = title => cards.filter({hasText:title});
        const first = card("Evening Specials"), renamed = card("Weekend Dinner");
        const rename = first.getByRole("button", {name:/Rename PDF/});
        const dialog = root.getByRole("dialog", {name:"Rename PDF"});
        const name = dialog.getByRole("textbox", {name:"PDF name"});
        const save = dialog.getByRole("button", {name:"Save name"});
        const search = root.getByRole("searchbox");
        const undo = root.getByRole("button", {name:"Undo last bulk rename"});
        const redo = root.getByRole("button", {name:"Redo last bulk rename"});
        const log = root.getByRole("button", {name:"Rename history", exact:true});
        const timeline = root.getByRole("dialog", {name:"Bulk rename history", exact:true});
        const reapply = root.getByRole("dialog", {name:"Redo last bulk rename"});
        const restore = root.getByRole("dialog", {name:"Undo last bulk rename"});
        await page.goto(base + "/menus/exported-pdfs");
        assert.equal(page.url(), base + "/menus/exported-pdfs");
        assert.match(await page.title(), /Exported PDFs/);
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await log.click();
        await timeline.getByText(/No bulk renames yet/).waitFor();
        await page.keyboard.press("Escape");
        await root.getByLabel("Sort PDFs").selectOption("name");
        const href = await first.locator(".ml-link").getAttribute("href");
        await rename.click();
        assert.equal(await name.inputValue(), "Evening Specials");
        await name.fill("Weekend Dinner");
        await shot("dialog");
        for (const width of [320, 390]) {
            await page.setViewportSize({width, height:844});
            assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            assert.ok(await save.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        }
        await shot("mobile");
        await dialog.getByRole("button", {name:"Cancel"}).click();
        await rename.click();
        assert.equal(await name.inputValue(), "Evening Specials");
        await name.fill("  ");
        await save.click();
        await dialog.getByText(/Enter a PDF name/).waitFor();
        await page.keyboard.press("Escape");
        assert.equal(edits.length, 0);
        await page.setViewportSize({width:1366, height:850});
        await first.getByRole("checkbox").check();
        await card("Garden Brunch").getByRole("checkbox").check();
        await search.fill("Evening Specials");
        await rename.click();
        await name.fill("Winter_Supper_menu.pdf");
        await save.click();
        await dialog.getByText(/already exists/).waitFor();
        assert.equal(await name.inputValue(), "Winter_Supper_menu.pdf");
        await name.fill("Weekend Dinner.pdf");
        await name.press("Enter");
        await dialog.waitFor({state:"hidden"});
        await root.getByText(/Renamed to .*Weekend Dinner.pdf/).waitFor();
        assert.ok(await undo.isHidden());
        assert.equal(edits.length, 2);
        assert.equal(await search.inputValue(), "");
        assert.deepEqual(await cards.locator("h3").allTextContents(),
            ["Garden Brunch", "Summer Lunch", "Weekend Dinner", "Winter Supper"]);
        assert.ok(await renamed.getByRole("checkbox", {name:/Weekend Dinner.pdf/}).isChecked());
        assert.equal(await renamed.locator(".ml-link").getAttribute("href"), href);
        await page.mouse.move(0, 0);
        await shot("library");
        const [zip] = await Promise.all([page.waitForEvent("download"), root.getByRole("button", {name:"Download ZIP"}).click()]);
        await zip.saveAs(archive);
        await page.reload();
        await renamed.locator(".ml-preview").waitFor();
        await search.fill("weekend");
        assert.equal(await cards.count(), 1);
        const [pdf] = await Promise.all([page.waitForEvent("download"), renamed.getByRole("link", {name:/Download Weekend Dinner/}).click()]);
        assert.equal(pdf.suggestedFilename(), "Weekend Dinner.pdf");
        await renamed.getByRole("button", {name:/Preview Weekend Dinner/}).click();
        await root.getByRole("dialog").locator('img[alt*="Page 1 of 2"]').first().waitFor();
        await page.keyboard.press("Escape");
        await search.fill("");

        const batch = root.getByRole("button", {name:"Rename selected"});
        const preview = root.getByRole("dialog", {name:"Rename 3 PDFs"});
        const baseName = preview.getByRole("textbox", {name:"PDF name"});
        const start = preview.getByRole("spinbutton", {name:"Start at"});
        const names = preview.locator("li strong");
        const apply = preview.getByRole("button", {name:"Save names"});
        assert.ok(await batch.isDisabled());
        await card("Summer Lunch").getByRole("checkbox").check();
        assert.ok(await batch.isDisabled());
        await card("Garden Brunch").getByRole("checkbox").check();
        await card("Winter Supper").getByRole("checkbox").check();
        await search.fill("Summer");
        await batch.click();
        await preview.getByText("Includes 2 PDFs hidden by filters.").waitFor();
        await baseName.fill("Brunch.pdf");
        assert.deepEqual(await names.allTextContents(), ["Brunch 01.pdf", "Brunch 02.pdf", "Brunch 03.pdf"]);
        await start.fill("0");
        await apply.click();
        assert.ok(await start.evaluate(el => !el.validity.valid));
        await preview.getByRole("button", {name:"Cancel"}).click();
        assert.equal(edits.length, 2);
        await search.fill("");
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await batch.click();
        assert.equal(await start.inputValue(), "1");
        assert.equal(await baseName.inputValue(), "");
        await baseName.fill("Weekend Menus");
        await page.mouse.move(0, 0);
        await shot("numbered");
        for (const width of [320,390]) {
            await page.setViewportSize({width, height:844});
            for (const el of [root, batch, preview, apply, preview.locator("li").first()])
                assert.ok(await el.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
        }
        await shot("numbered-mobile");
        await start.fill("7");
        await preview.getByRole("button", {name:/Move up.*Garden Brunch/}).click();
        assert.match(await preview.locator("li small").first().textContent(), /Garden Brunch/);
        const filenames = ["Weekend Menus 07.pdf", "Weekend Menus 08.pdf", "Weekend Menus 09.pdf"];
        assert.deepEqual(await names.allTextContents(), filenames);
        await apply.click();
        await root.getByText("Renamed 3 PDFs.").waitFor();
        assert.ok(await undo.isVisible());
        assert.ok(await redo.isHidden());
        assert.equal(edits.length, 3);
        assert.equal(edits[2].start, 7);
        assert.equal(edits[2].sources.length, 3);
        assert.equal(await root.locator(".ml-export-check input:checked").count(), 3);
        await page.setViewportSize({width:1366, height:850});
        assert.deepEqual(await cards.locator("h3").allTextContents(),
            ["Weekend Dinner", "Weekend Menus 07", "Weekend Menus 08", "Weekend Menus 09"]);
        await shot("numbered-library");
        const [batchZip] = await Promise.all([page.waitForEvent("download"), root.getByRole("button", {name:"Download ZIP"}).click()]);
        await batchZip.saveAs(numbered);
        await page.reload();
        await card("Weekend Menus 07").locator(".ml-preview").waitFor();
        await search.fill("Weekend Menus");
        assert.equal(await cards.count(), 3);
        await card("Weekend Menus 08").getByRole("button", {name:/Rename PDF/}).click();
        assert.equal(await name.inputValue(), "Weekend Menus 08");
        assert.ok(await dialog.getByRole("spinbutton").isHidden());
        await dialog.getByRole("button", {name:"Cancel"}).click();
        await search.fill("Weekend Menus 08");
        await card("Weekend Menus 08").getByRole("checkbox").check();
        await undo.click();
        await restore.getByText(/Includes 2 PDFs hidden by filters/).waitFor();
        await restore.getByRole("button", {name:"Cancel"}).click();
        assert.equal(undos.length, 0);
        await search.fill("");
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await page.mouse.move(0, 0);
        await shot("undo-library");
        await undo.click();
        const previous = ["Garden Brunch", "Summer Lunch", "Winter Supper"];
        assert.deepEqual(await restore.locator("li small").allTextContents(), filenames.map(n => n.slice(0, -4)));
        assert.deepEqual(await restore.locator("li strong").allTextContents(), previous);
        const confirm = restore.getByRole("button", {name:"Restore names"});
        await shot("undo");
        for (const width of [320, 390]) {
            await page.setViewportSize({width, height:844});
            for (const el of [root, restore, confirm, restore.locator("li").first()])
                assert.ok(await el.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
        }
        await shot("undo-mobile");
        await confirm.click();
        await root.getByText("Restored previous names for 3 PDFs.").waitFor();
        assert.equal(undos.length, 1);
        assert.deepEqual(Object.keys(undos[0]), ["id"]);
        assert.ok(await undo.isHidden());
        assert.ok(await redo.isVisible());
        assert.ok(await card("Summer Lunch").getByRole("checkbox").isChecked());
        assert.deepEqual(await cards.locator("h3").allTextContents(),
            ["Garden Brunch", "Summer Lunch", "Weekend Dinner", "Winter Supper"]);
        await page.setViewportSize({width:1366, height:850});
        await shot("undo-restored");
        await page.reload();
        await card("Summer Lunch").locator(".ml-preview").waitFor();
        assert.ok(await undo.isHidden());
        const [original] = await Promise.all([page.waitForEvent("download"),
            card("Summer Lunch").getByRole("link", {name:/Download Summer Lunch/}).click()]);
        assert.equal(original.suggestedFilename(), "Summer_Lunch_menu.pdf");
        await redo.waitFor();
        await search.fill("Garden Brunch");
        await redo.click();
        await reapply.getByText(/Includes 2 PDFs hidden by filters/).waitFor();
        await reapply.getByRole("button", {name:"Cancel"}).click();
        assert.equal(redos.length, 0);
        await search.fill("");
        await root.getByLabel("Sort PDFs").selectOption("oldest");
        await card("Summer Lunch").getByRole("checkbox").check();
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await page.mouse.move(0, 0);
        await shot("redo-library");
        await redo.click();
        assert.deepEqual(await reapply.locator("li small").allTextContents(), previous);
        assert.deepEqual(await reapply.locator("li strong").allTextContents(), filenames.map(n => n.slice(0, -4)));
        const confirmRedo = reapply.getByRole("button", {name:"Redo rename"});
        await shot("redo");
        for (const width of [320, 390]) {
            await page.setViewportSize({width, height:844});
            for (const el of [root, reapply, confirmRedo, reapply.locator("li").first()])
                assert.ok(await el.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
        }
        await shot("redo-mobile");
        await confirmRedo.click();
        await root.getByText("Reapplied numbered names to 3 PDFs.").waitFor();
        assert.equal(redos.length, 1);
        assert.deepEqual(Object.keys(redos[0]), ["id"]);
        assert.notEqual(redos[0].id, undos[0].id);
        assert.ok(await redo.isHidden());
        assert.ok(await undo.isVisible());
        assert.ok(await card("Weekend Menus 08").getByRole("checkbox").isChecked());
        await page.setViewportSize({width:1366, height:850});
        await root.getByLabel("Sort PDFs").selectOption("name");
        await shot("redo-complete");
        await page.reload();
        await undo.waitFor();
        assert.ok(await redo.isHidden());
        assert.deepEqual(await cards.locator("h3").allTextContents(),
            ["Weekend Dinner", "Weekend Menus 07", "Weekend Menus 08", "Weekend Menus 09"]);
        const [reapplied] = await Promise.all([page.waitForEvent("download"),
            card("Weekend Menus 08").getByRole("link", {name:/Download Weekend Menus 08/}).click()]);
        assert.equal(reapplied.suggestedFilename(), "Weekend Menus 08.pdf");
        await undo.click();
        assert.deepEqual(await restore.locator("li strong").allTextContents(), previous);
        await restore.getByRole("button", {name:"Cancel"}).click();

        async function renameThree(titles, label) {
            const clear = root.getByRole("button", {name:"Clear selection"});
            if (await clear.isVisible()) await clear.click();
            for (const title of titles) await card(title).getByRole("checkbox").check();
            await batch.click();
            await baseName.fill(label);
            await apply.click();
            await preview.waitFor({state:"hidden"});
            await card(label + " 01").waitFor();
        }
        await renameThree(["Weekend Menus 07", "Weekend Menus 08", "Weekend Dinner"], "Brunch Service");
        await renameThree(["Brunch Service 02", "Brunch Service 03", "Weekend Menus 09"], "Sunday Specials");
        const finalNames = await cards.locator("h3").allTextContents();
        await log.click();
        await timeline.getByRole("button", {name:"Undo 3 renames through Weekend Menus"}).waitFor();
        assert.deepEqual(await timeline.locator("[data-rename-batches] li strong").allTextContents(),
            ["Sunday Specials", "Brunch Service", "Weekend Menus"]);
        await page.keyboard.press("Escape");
        await undo.click();
        await confirm.click();
        await redo.waitFor();
        await page.reload();
        await undo.waitFor();
        await redo.waitFor();
        await cards.locator(".ml-preview:visible").nth(3).waitFor();
        await page.mouse.move(0, 0);
        await shot("history-library");
        await log.click();
        const undoTwo = timeline.getByRole("button", {name:"Undo 2 renames through Weekend Menus"});
        await undoTwo.waitFor();
        await timeline.getByRole("button", {name:"Redo 1 rename for Sunday Specials"}).waitFor();
        await shot("history");
        for (const width of [320, 390]) {
            await page.setViewportSize({width, height:844});
            for (const el of [root, timeline, undoTwo, timeline.locator("li").first()])
                assert.ok(await el.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
        }
        await shot("history-mobile");
        await undoTwo.click();
        const range = root.getByRole("dialog", {name:"Undo 2 bulk renames"});
        assert.deepEqual((await range.locator("[data-rename-changes] li strong").allTextContents()).sort(),
            ["Garden Brunch", "Summer Lunch", "Weekend Dinner", "Winter Supper"]);
        await range.getByRole("button", {name:"Back"}).click();
        await undoTwo.click();
        await page.setViewportSize({width:1366, height:850});
        await shot("history-preview");
        await range.getByRole("button", {name:"Undo 2 renames"}).click();
        await timeline.getByText("Undid 2 renames for 4 PDFs.").waitFor();
        assert.deepEqual(await cards.locator("h3").allTextContents(),
            ["Garden Brunch", "Summer Lunch", "Weekend Dinner", "Winter Supper"]);
        await timeline.getByRole("button", {name:"Redo 2 renames through Brunch Service"}).click();
        await root.getByRole("button", {name:"Redo 2 renames", exact:true}).click();
        await timeline.getByText("Redid 2 renames for 4 PDFs.").waitFor();
        await timeline.getByRole("button", {name:"Close"}).click();
        await redo.click();
        await confirmRedo.click();
        await reapply.waitFor({state:"hidden"});
        assert.ok(await redo.isHidden());
        assert.deepEqual(await cards.locator("h3").allTextContents(), finalNames);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
