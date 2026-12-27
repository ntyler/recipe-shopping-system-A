const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({
        viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true, reducedMotion: "reduce",
    });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(10000);
    await page.context().addCookies([{...cookie, url: base}]);
    const calls = [];
    await page.route("**/*", route => {
        const {origin, pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType: "text/javascript", body: ""});
        calls.push(pathname);
        return route.continue();
    });

    try {
        const stores = page.locator("#storesPage");
        const list = stores.locator(".stores-list");
        const search = stores.getByRole("searchbox");
        const first = stores.locator("[data-store-row=s0]");
        const last = stores.locator("[data-store-row=s999]");
        await page.goto(base + "/stores");
        await first.waitFor();
        assert.equal(await list.getAttribute("data-ready"), "1000");
        assert(await list.locator("[data-store-row]").count() < 60);
        assert.equal(await stores.locator("[data-store-action=add]").isVisible(), false);
        assert.equal(calls.some(path => path.startsWith("/api/stores/locations/")), false);
        assert.equal(calls.includes("/api/stores/catalog"), false);
        await list.evaluate(el => el.scrollIntoView({block: "end"}));
        await last.waitFor();
        await search.fill("0999");
        assert.equal(await list.getAttribute("data-ready"), "1");
        assert(await last.isVisible());
        await search.fill("");
        await stores.locator("[data-store-filter]").selectOption("disabled");
        assert.equal(await list.getAttribute("data-ready"), "500");
        await stores.locator("[data-store-sort]").selectOption("za");
        assert.equal(await list.locator(".store-entry").first().getAttribute("data-store-row"), "s999");
        await stores.locator("[data-store-action=clear]").click();
        await first.getByRole("switch").click();
        await first.locator("[aria-checked=false]").waitFor();
        assert.equal(await stores.locator("[data-store-enabled]").first().textContent(), "499");
        await first.locator("[data-store-action=locations]").click();
        await first.getByText("No nearby locations saved.").waitFor();
        await first.locator("[data-store-action=manage]").click();
        assert(await stores.locator("dialog input[name=store_label]").evaluate(el => el.readOnly));
        await page.keyboard.press("Escape");
        await stores.locator("dialog").waitFor({state: "hidden"});
        assert.equal(await stores.evaluate(el => el.scrollWidth > el.clientWidth), false);

        await page.setViewportSize({width: 1440, height: 900});
        await page.goto(base + "/#storesPage");
        await first.waitFor();
        await search.fill("0999");
        await last.waitFor();
        await stores.getByText("Compare prices", {exact: true}).click();
        await page.locator("#priceComparisonPage").waitFor();
        await page.goBack();
        await last.waitFor();
        assert.equal(await search.inputValue(), "0999");
        assert.equal(await list.getAttribute("data-ready"), "1");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
