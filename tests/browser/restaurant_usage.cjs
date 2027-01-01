const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const {cookie, recipe} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 920}, reducedMotion: "reduce"});
        page.setDefaultTimeout(12000);
        const errors = [], requests = [];
        let failSecond = true, active = 0, peak = 0, switchRevision = false;
        let releaseOld, startedOld;
        const oldPending = new Promise(resolve => { startedOld = resolve; });
        const release = new Promise(resolve => { releaseOld = resolve; });
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.route("**/*", async route => {
            const {origin, pathname, searchParams: params} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
            if (pathname.startsWith("/test-thumb/")) {
                peak = Math.max(peak, ++active);
                await new Promise(resolve => setTimeout(resolve, 12));
                active--;
                return route.fulfill({contentType: "image/svg+xml", body: pathname.endsWith("/2") ? "bad" :
                    '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><circle r="4"/></svg>'});
            }
            if (pathname !== "/api/recipe/restaurant-usage") return route.continue();
            const id = params.get("restaurant_id");
            const review = params.has("review_only"), query = params.get("q") || "";
            const count = id === "mar" ? 224 : Number(id);
            const number = Number(params.get("page")), size = Number(params.get("per_page"));
            const start = (number - 1) * size;
            requests.push([id, number, query, review]);
            if (number === 2 && failSecond) {
                failSecond = false;
                return route.fulfill({json: {ok: false}});
            }
            if (id === "77" && number === 2) {
                startedOld();
                await release;
            }
            if (id === "101" && number === 2) switchRevision = true;
            const all = Array.from({length: count}, (_, i) => ({
                title: "Dish " + i, url: "https://example.test/" + i, total_time: "25 min",
                thumbnail_url: i < 18 ? "/test-thumb/" + i : "",
                review_reason_labels: i % 2 ? ["Needs AI review"] : [],
                duplicate_badge: i === 1 ? "2 similar" : "", duplicate_group_id: i === 1 ? "pair" : "",
            }));
            const matches = all.filter(r => r.title.includes(query) && (!review || r.review_reason_labels.length));
            return route.fulfill({json: {
                ok: true, restaurant_id: id, restaurant_name: "Restaurant " + id,
                recipe_count: count, review_recipe_count: Math.floor(count / 2), review_only: review,
                page: number, revision: switchRevision ? "two" : "one", filtered_recipe_count: matches.length,
                has_more: start + size < matches.length, recipes: matches.slice(start, start + size),
            }});
        });
        await page.goto(base + "/recipe/edit?" + new URLSearchParams({viewer_user_id: "user-a", url: recipe}),
            {waitUntil: "domcontentloaded"});
        await page.waitForFunction(() => !!document.querySelector("#recipeEditRestaurantId")?.value);
        await page.locator(".recipe-edit-restaurant-edit").first().evaluate(el => el.click());
        const panel = page.locator("[data-restaurant-usage-panel]");
        const list = panel.locator("[data-restaurant-usage-list]");
        const rows = list.locator("article");
        const progress = panel.locator("[data-restaurant-usage-progress]");
        const search = panel.getByRole("searchbox");
        const view = page.locator("[data-restaurant-usage-view]");
        const close = panel.getByLabel("Close restaurant usage");
        const form = page.locator("[data-restaurant-edit-form]");
        const tab = key => form.locator('[data-r-tab="' + key + '"]');
        const menuItem = form.locator('[data-restaurant-edit-field="menu_item_url"]');
        const save = form.locator("[data-restaurant-edit-save]");
        assert(await form.getByRole("combobox").first().isVisible());
        assert.equal(await menuItem.inputValue(), recipe);
        await tab("notes").click();
        await form.locator('[data-restaurant-edit-field="restaurant_note_text"]').fill("Draft");
        assert(await save.isEnabled());
        const open = async n => {
            await page.evaluate(id => setRecipeRestaurantEditMode({id, restaurant_name: "Restaurant " + id}), String(n));
            await view.click();
        };
        const complete = async n => {
            await progress.waitFor({state: "hidden"});
            assert.equal(await rows.count(), n);
            assert.equal(await list.evaluate(el => el.scrollWidth - el.clientWidth), 0);
        };
        await view.click();
        const retry = progress.getByRole("button", {name: "Retry"});
        await retry.waitFor();
        assert.equal(await rows.count(), 50);
        assert.equal(await panel.getByText("Load More").count(), 0);
        const first = await rows.first().elementHandle();
        await list.evaluate(el => { el.scrollTop = 300; });
        await retry.click();
        await complete(224);
        assert(await first.evaluate(el => el.isConnected));
        assert.equal(await list.evaluate(el => el.scrollTop), 300);
        assert.deepEqual(requests.map(r => r[1]), [1, 2, 2, 3, 4, 5]);
        await page.waitForFunction(() => Array.from(document.querySelectorAll("[data-usage-src]"))
            .every(i => i.complete && i.hasAttribute("src")));
        assert(peak > 0 && peak <= 4);
        assert.equal(await list.locator(".is-fallback img[hidden]").count(), 1);
        assert((await rows.first().locator("a").getAttribute("href")).includes("/recipe/edit?"));
        assert(await rows.nth(1).locator(".recipe-edit-restaurant-duplicate-badge").isVisible());
        await close.click();
        assert.equal(await tab("notes").getAttribute("aria-selected"), "true");
        assert.equal(await form.locator('[data-restaurant-edit-field="restaurant_note_text"]').inputValue(), "Draft");
        await tab("overview").click();
        assert.equal(await menuItem.inputValue(), recipe);
        await page.setViewportSize({width: 390, height: 844});
        for (const n of [0, 1, 20, 50, 500, 1000]) {
            await open(n);
            await complete(n);
            if (!n) assert(await list.getByText("No recipes currently reference this restaurant.").isVisible());
            if (n > 50) {
                await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
                // Wait for the browser to paint the formerly off-screen row.
                await page.waitForFunction(expected => {
                    const element = document.querySelector("[data-restaurant-usage-list]");
                    const link = element.lastElementChild.querySelector("a");
                    return link.innerText === expected && link.getBoundingClientRect().top < element.getBoundingClientRect().bottom;
                }, "Dish " + (n - 1));
            }
            await close.click();
        }
        await open(77);
        await oldPending;
        await open(101);
        releaseOld();
        await complete(101);
        assert.deepEqual(requests.filter(r => r[0] === "101").map(r => r[1]), [1, 2, 1, 2, 3]);
        assert.equal((await panel.locator("h3").innerText()), "Recipes Using Restaurant 101 — 101");
        await close.click();
        const draft = page.locator('[data-restaurant-edit-field="restaurant_name"]');
        await draft.fill("Pending restaurant name");
        await view.click();
        await complete(101);
        await close.click();
        assert.equal(await draft.inputValue(), "Pending restaurant name");
        await open(1000);
        await rows.first().waitFor();
        await search.fill("Dish 999");
        await list.getByText("Dish 999", {exact: true}).waitFor();
        await complete(1);
        await panel.locator(".recipe-edit-restaurant-review-toggle-track").click();
        await complete(1);
        await search.fill("Dish 998");
        await list.getByText("No review items match your search").waitFor();
        await search.clear();
        await rows.first().waitFor();
        await complete(500);
        await search.fill("stale query");
        await close.click();
        await open(1);
        await complete(1);
        await page.waitForTimeout(260);
        assert.equal(await search.inputValue(), "");
        assert(!requests.some(r => r[2] === "stale query"));
        assert.equal(await rows.count(), 1);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exit(1);});
