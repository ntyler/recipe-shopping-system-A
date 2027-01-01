const assert = require("node:assert/strict");

module.exports = async ({page, root}) => {
    const display = root.locator(".pw-display select");
    const search = root.locator(".pw-search input");
    const cards = root.locator(".pw-open");
    const addCard = root.getByRole("button", {name:"Add Pantry Item", exact:true});
    const complete = async n => {
        await page.waitForFunction(n => document.querySelectorAll(".pw-items .pw-open").length === n &&
            document.querySelector('.pw-items[aria-busy=false]') && !document.querySelector(".pw[data-reviewing]"), n);
        assert.equal(await root.locator(".pw-error:visible").count(), 0);
    };
    assert.equal(await display.inputValue(), "all");
    await complete(121);
    await addCard.waitFor();
    assert.equal(new Set(await cards.locator("strong").allTextContents()).size, 121);
    await display.selectOption("50");
    await complete(50);
    assert.equal(await addCard.count(), 0);
    await root.locator(".pw-tools [data-pw=select]").click();
    await root.locator("[data-visible]").check();
    assert.equal(await root.locator(".pw-bulk strong").innerText(), "121 selected");
    await root.locator(".cb-pager button").last().click();
    await root.locator(".cb-pager").getByText("51–100 of 121").waitFor();
    await complete(50);
    assert.equal(await root.locator(".pw-open[aria-pressed=true]").count(), 50);
    await root.locator(".pw-tools [data-pw=select]").click();
    await root.locator(".cb-pager button").last().click();
    await complete(21);
    await addCard.waitFor();
    await search.fill("Food 120");
    await complete(1);
    assert.equal(await addCard.count(), 0);
    assert.equal(await cards.locator("strong").innerText(), "Food 120");
    await page.reload();
    await complete(1);
    assert.equal(await display.inputValue(), "50");
    assert.equal(await search.inputValue(), "Food 120");
    await search.fill("");
    await complete(50);
    await display.selectOption("all");
    await complete(121);
};
