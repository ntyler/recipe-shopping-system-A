const assert = require("node:assert/strict");

module.exports = async ({page, root, panel}) => {
    const food = root.locator(".pw-open");
    const item = name => food.filter({hasText: name});
    const selected = root.locator(".pw-open[aria-pressed=true] strong");
    const bar = root.locator(".pw-bulk");
    const master = bar.locator("input");
    const select = root.locator(".pw-tools [data-pw=select]");
    const search = root.locator(".pw-search input");
    const action = key => root.locator(".pw-tools [data-pw=" + key + "]").click();
    const bulk = async key => {
        if (["clear","delete"].includes(key)) {
            await bar.locator("[data-pw=bulkMore]").click();
            return panel.locator("[data-batch="+key+"]").click();
        }
        await bar.locator("[data-pw=" + key + "]").click();
    };
    const count = async n => {
        assert.equal(await bar.locator("strong").innerText(), n + " selected");
        assert.equal(await selected.count(), n);
        const total = await food.count();
        assert.equal(await bar.locator("[data-selectable-count]").textContent(), String(total));
        assert.equal(await master.isChecked(), n > 0 && n === total);
        assert.equal(await master.evaluate(el => el.indeterminate), n > 0 && n < total);
        for (const key of ["move", "restock"])
            assert.equal(await bar.locator("[data-pw=" + key + "]").isDisabled(), !n);
    };

    await page.setViewportSize({width: 1440, height: 900});
    await select.click();
    await count(0);
    const names = await food.locator("strong").allTextContents();
    const shift = {modifiers: ["Shift"]};
    await food.first().click();
    await food.nth(4).click(shift);
    await count(5);
    assert.deepEqual(await selected.allTextContents(), names.slice(0, 5));
    await food.nth(2).click();
    await count(4);
    await bulk("clear");
    await count(0);
    await action("sort");
    await page.keyboard.press("Control+a");
    await count(0);
    await panel.getByText("Name Z–A").click();
    await food.first().press("Space");
    await food.nth(7).click();
    await action("view");
    await food.nth(4).click(shift);
    assert.deepEqual(await selected.allTextContents(), ["Item 12", "Item 08", "Item 07", "Item 06", "Item 05"]);
    await page.keyboard.press("Control+a");
    await count(12);
    await master.click();
    await count(0);
    await page.keyboard.press("Meta+a");
    await count(12);

    await search.fill("Item 01");
    await count(1);
    await search.fill("not present");
    await count(0);
    assert.ok(await master.isDisabled());
    await search.fill("Item");
    await page.keyboard.press("Control+a");
    assert.equal(await search.evaluate(el => el.selectionEnd - el.selectionStart), 4);
    await page.keyboard.press("Escape");
    await count(0);
    await search.fill("");
    await root.locator(".pw-locations button").filter({hasText:"Fridge"}).click();
    await master.click();
    await count(6);
    await root.locator(".pw-locations button").first().click();
    await count(6);
    await bulk("clear");
    await action("filter");
    await panel.getByLabel("Group by").selectOption("location");
    await panel.getByText("Apply filters").click();
    const group = root.locator(".pw-group-pick").first();
    await group.click();
    assert.equal(await group.getAttribute("aria-checked"), "true");
    await count(6);
    await food.first().click();
    assert.equal(await group.getAttribute("aria-checked"), "mixed");
    await count(5);
    await master.click();
    await count(12);
    await root.locator(".pw-group").first().click();
    await count(6);
    await master.click();
    await master.click();
    await count(6);
    await root.locator(".pw-group").first().click();
    await count(6);
    await root.locator("[data-tab=expired]").click();
    assert.ok(await bar.isHidden());
    await select.click();
    await master.click();
    await count(4);
    await page.keyboard.press("Escape");
    assert.ok(await bar.isHidden());
    await root.locator("[data-tab=all]").click();

    // An inventory refresh invalidates the selection behind a confirmation.
    await select.click();
    await item("Item 05").click();
    await bulk("delete");
    await page.evaluate(() => window.pantryWorkspace.refresh());
    await panel.locator("footer").getByRole("button", {name:"Remove Entry", exact:true}).click();
    await panel.getByText(/inventory changed/).waitFor();
    await panel.getByText("Cancel").click();
    await count(0);

    // Only the chosen IDs should move. An unsuccessful request allows retry.
    await item("Item 03").click();
    await item("Item 04").click();
    await bulk("move");
    await page.route("**/pantry/items/move_selected", route =>
        route.fulfill({json: {ok:false, error:"Move failed"}}), {times:1});
    const counter = panel.getByText("Counter", {exact:true});
    await counter.click();
    await panel.getByText("Move failed").waitFor();
    await count(2);
    await counter.click();
    await item("Item 03").getByText(/Counter/).waitFor();
    assert.ok(await bar.isHidden());

    await action("view");
    await page.setViewportSize({width:390, height:844});
    const region = page.locator("[data-app-content]");
    await region.evaluate(el => el.scrollTop = 0);
    const cdp = await page.context().newCDPSession(page);
    const touch = (type, ...touchPoints) => cdp.send("Input.dispatchTouchEvent", {type, touchPoints});
    const {x,y} = await food.first().boundingBox();
    const point = {x:x+45, y:y+55};
    await touch("touchStart", point);
    await touch("touchMove", {...point, y:point.y-50});
    await page.waitForTimeout(600);
    await touch("touchEnd");
    assert.ok(await bar.isHidden());
    await region.evaluate(el => el.scrollTop = 0);
    await touch("touchStart", point);
    await bar.waitFor({timeout:2500});
    await touch("touchEnd");
    await food.nth(1).tap();
    await count(2);
    await region.evaluate(el => el.scrollTop = el.scrollHeight);
    const box = await bar.boundingBox();
    const nav = await page.locator(".app-mobile-bottom-nav").boundingBox();
    assert.ok(box.y >= 0 && box.y + box.height < nav.y);
    const scroll = await region.evaluate(el=>el.scrollTop);
    await bar.locator("[data-pw=select]").tap();
    assert(Math.abs(await region.evaluate(el=>el.scrollTop)-scroll)<5);
    assert.ok(await bar.isHidden());

    await select.click();
    await item("Item 01").click();
    await item("Item 02").click();
    await bulk("delete");
    await panel.getByText("Review 2 items").waitFor();
    await page.keyboard.press("Escape");
    await panel.waitFor({state:"hidden"});
    await count(2);
    await bulk("delete");
    await panel.getByRole("button", {name:"Remove Entry (2)", exact:true}).click();
    await root.locator("[data-total]").filter({hasText:"10"}).waitFor();
    assert.ok(await bar.isHidden());
};
