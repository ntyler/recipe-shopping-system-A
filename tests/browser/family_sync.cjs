const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const open = async width => {
        const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(15000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            return route.continue();
        });
        await page.goto(base + "/settings/family-members");
        await page.locator("#settingsFamilyMembersPanel").waitFor();
        return page;
    };
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    const save = async page => {
        await page.click("#familyEditor [data-family-save]");
        await page.locator("#familyEditor").waitFor({state: "hidden"});
    };
    const portion = page => page.locator('#familyEditor [name="default_portion"]');
    const name = page => page.locator('#familyEditor [name="name"]');
    const card = page => page.locator("[data-family-member-id]");
    const edit = page => card(page).locator("[data-family-name]").click();
    try {
        const desktop = await open(1440);
        const phone = await open(390);
        await desktop.click(".fm-manage");
        await desktop.fill("[data-family-group-create] input", "Weekend");
        await desktop.click("[data-family-group-create] button");
        await desktop.locator("[data-family-groups] input").waitFor();
        await desktop.locator("#familyGroups").getByText("Done").click();
        await desktop.click("[data-family-add]");
        await name(desktop).fill("Max");
        await desktop.locator("#familyEditor").getByLabel("Weekend").check();
        await save(desktop);
        await refresh(phone);
        await card(phone).getByText("Weekend").waitFor();
        const search = phone.locator("[data-family-search]");
        await search.fill("Max");
        await phone.locator("[data-family-group-filter]").selectOption({label: "Weekend"});

        // Independent changes to the same person are merged while the editor stays open.
        await edit(phone);
        await portion(phone).fill("1.5");
        await edit(desktop);
        await name(desktop).fill("Maxwell");
        await save(desktop);
        await refresh(phone);
        assert.equal(await portion(phone).inputValue(), "1.5");
        await save(phone);
        await card(phone).getByText("Maxwell", {exact: true}).waitFor();
        await refresh(desktop);
        await card(desktop).getByText("1.5 servings").waitFor();

        // A stale edit to the same field keeps the draft and cannot overwrite the other save.
        await edit(phone);
        await portion(phone).fill("3");
        await edit(desktop);
        await portion(desktop).fill("2");
        await save(desktop);
        await phone.click("#familyEditor [data-family-save]");
        await phone.locator("#familyEditor").getByText(/Another device changed/).waitFor();
        assert.equal(await portion(phone).inputValue(), "3");
        phone.once("dialog", dialog => dialog.accept());
        await phone.locator("#familyEditor").getByText("Cancel").click();
        await card(phone).getByText("2 servings").waitFor();
        assert.equal(await search.inputValue(), "Max");
        assert.equal(await phone.locator("[data-family-group-filter] option:checked").innerText(), "Weekend");

        await card(desktop).locator(".fm-actions").click();
        desktop.once("dialog", dialog => dialog.accept());
        await desktop.getByRole("menuitem", {name: "Archive Member", exact: true}).click();
        await card(desktop).waitFor({state: "detached"});
        await refresh(phone);
        await card(phone).waitFor({state: "detached"});
        await phone.click('[data-family-filter="archived"]');
        await card(phone).getByText("Maxwell", {exact: true}).waitFor();
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
