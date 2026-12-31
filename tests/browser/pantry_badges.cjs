const assert = require("node:assert/strict");

module.exports = async ({page, root, panel}) => {
    const checkbox = panel.getByRole("checkbox", {name: "Hide AI-Inferred Recipe badges"});
    const discovery = page.locator("#recipeDiscovery");
    const cards = discovery.locator(".rd-card");
    const badges = cards.getByText("AI-inferred", {exact: true});

    await root.locator("[data-pw=more]").tap();
    assert.equal(await checkbox.count(), 0);
    if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
        path: process.env.RECIPE_SCREENSHOTS + "/pantry-badges.png", animations: "disabled"
    });
    await panel.getByText("Cook with AI", {exact: true}).tap();
    await root.locator(".pw-choices [data-pw=cook]").tap();
    await cards.getByText("Lime pie", {exact: true}).waitFor();
    assert.equal(await cards.locator(".rd-match:visible").count(), 3);
    assert.equal(await cards.locator(".rd-inferred:visible").count(), 0);

    await discovery.locator("[data-rd=close]").tap();
    await root.locator("[data-tab=all]").tap();
    await root.locator("[data-pw=more]").tap();
    await page.evaluate(() => setRecipeBadgesHidden(false));
    await panel.locator("[data-pw=close]").tap();
    await page.reload();
    await root.locator("[data-pw=more]").tap();
    await panel.getByText("Cook with AI", {exact: true}).tap();
    await root.locator("[data-pw=suggestions]").tap();
    await badges.first().waitFor();
    assert.deepEqual((await cards.filter({has: page.getByText("AI-inferred", {exact: true})})
        .locator("h4").allTextContents()).sort(), ["Lime pie", "Lime tart"]);
    assert.equal(await cards.locator(".rd-match:visible").count(), 3);
};
