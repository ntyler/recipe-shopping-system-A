const assert = require("node:assert/strict");

module.exports = async function intake({page,feedback,form,verify,snap}) {
    const catalog = feedback.locator("[data-catalog]");
    const cards = catalog.locator("[data-category-card]");
    const size = width => page.setViewportSize({width,height:width <= 430 ? 844 : 1080});
    const widths = [1920,1440,1024,768,430,390,375,320];
    const render = async (name, target) => {
        for (const width of widths) {
            await size(width);
            for (const theme of ["light","dark"]) {
                await page.evaluate(t => window.aiPantryTheme.setPreference(t),theme);
                await verify();
                assert.ok(await target.evaluate(el => el.scrollWidth <= el.clientWidth + 1),name+" overflow "+width);
                if (width === 1920) await snap(name+"-"+width+"-"+theme,target);
                if (width === 390) {
                    await target.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
                    await snap(name+"-390-"+theme);
                }
                if (width <= 430 && target === form) {
                    const cancel = form.locator("[data-cancel]");
                    await cancel.evaluate(el=>el.scrollIntoView({block:"end",behavior:"instant"}));
                    const box = await cancel.boundingBox();
                    const nav = await page.locator(".app-mobile-bottom-nav:visible").first().boundingBox();
                    assert.ok(!nav || box.y + box.height <= nav.y + 1, "cancel obscured at "+width);
                    const submit = await form.locator("[type=submit]").boundingBox();
                    assert.ok(submit.y > 0 && submit.y + submit.height <= box.y, "submit obscured at "+width);
                    if (width === 390) await snap("intake-summary-390-"+theme);
                }
            }
        }
        await size(1920);
    };
    await catalog.waitFor();
    assert.equal(await cards.count(),10);
    await render("intake-categories",catalog);
    for (const card of await cards.all()) {
        await card.click();
        assert.equal(await form.locator("#feedbackTypeInput").inputValue(),await card.getAttribute("data-category-card"));
        await form.locator("[data-change]").last().click();
    }
    await page.evaluate(()=>window.openStoreRequestFeedback());
    await form.locator("[data-store] select").waitFor();
    assert.equal(await form.locator("[data-store] select").inputValue(),"Store Request");
    assert.match(await form.locator("[name=subject]").inputValue(),/Request store/);
    assert.equal(await form.locator("[data-assessment]").isVisible(),false);
    await form.locator("[data-store] select").selectOption("Store Issue");
    assert.ok(await form.locator("[data-assessment]").isVisible());
    page.once("dialog", dialog=>dialog.accept());
    await form.locator("[data-cancel]").click();
    await feedback.locator("[data-desk-tab=new]").click();
    await cards.first().focus();
    await page.keyboard.press("Enter");
    await form.locator("[data-technical] summary").click();
    const consent = form.locator("[name=include_diagnostics]");
    assert.ok(!await consent.isChecked());
    await consent.check();
    assert.ok(await form.locator("[name=captured_at]").inputValue());
    await form.locator("[name=page]").selectOption("Recipes");
    const diagnostics = await form.evaluate(f => Object.fromEntries(new FormData(f)));
    assert.equal(diagnostics.include_diagnostics,"yes");
    assert.equal(diagnostics.page,"Recipes");
    assert.ok(diagnostics.browser && diagnostics.platform && diagnostics.device);
    await snap("intake-diagnostics",form.locator("[data-technical]"));
    await consent.uncheck();
    const optedOut = await form.evaluate(f => Array.from(new FormData(f).keys()));
    for (const key of ["browser","platform","device","page","captured_at","include_diagnostics"])
        assert.ok(!optedOut.includes(key),key+" must be removed with consent withdrawn");
    await form.locator("[data-technical] summary").click();
    await form.locator("[data-change]").last().click();
    await catalog.locator('[data-category-card="Shopping List Issue"]').click();
    await render("intake-blank",form);
    await page.locator("[data-app-content]").evaluate(el => el.scrollTop = 0);
    await form.evaluate(f=>f.scrollIntoView({block:"start"}));
};
