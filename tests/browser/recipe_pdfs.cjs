const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1440,height:940}, reducedMotion:"reduce",
        timezoneId:"America/Indiana/Indianapolis", locale:"en-US"});
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", message => { if (["error","warning"].includes(message.type())) errors.push(message.text()); });
    await page.context().addCookies([{...cookie,url:base}]);
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
        value:{writeText:async url => { window.lastCopied = url; }},
    }));
    let uploads = 0, loads = 0, empty = false, planned = 0;
    await page.route("**/*", async route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js")
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (pathname === "/pdfs/publication") {
            const payload = route.request().postDataJSON();
            if (payload.plan === "missing") {
                ++planned;
                return route.fulfill({json:{items:[{id:"local",title:"Lemon Parmesan Orzo",new_public:true,approval:"reviewed"}],
                    counts:{missing:1,outdated:0,invalid:0,private:0,review:1,new_public:1}}});
            }
            assert.ok(payload.id);
            if (payload.action === "review") return route.fulfill({json:{confirmation:{approval:"reviewed"}}});
            assert.equal(payload.approval,"reviewed");
            ++uploads;
            return route.fulfill({json:{ok:true,public_url:"https://example.com/public.pdf"}});
        }
        if (pathname === "/sections/shared-recipe-pdfs") {
            ++loads;
            if (empty) return route.fulfill({json:{pdfs:[]}});
            if (uploads) {
                const response = await route.fetch();
                const json = await response.json();
                json.pdfs.find(row => row.title === "Lemon Parmesan Orzo").public_url = "https://example.com/public.pdf";
                return route.fulfill({response,json});
            }
        }
        return route.continue();
    });
    const root = page.locator("#recipePdfs");
    const cards = root.locator(".rp-card");
    const orzo = cards.filter({hasText:"Lemon Parmesan Orzo"});
    const dialog = root.locator("dialog");
    const action = (name,within=dialog) => within.getByRole("button",{name,exact:true}).click();
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + "/" + name + ".png",animations:"disabled"});
    };
    const open = async () => {
        await page.locator("[data-open-pdfs]:visible").click();
        await orzo.waitFor();
        assert.equal(new URL(page.url()).hash,"#recipePdfs");
    };
    try {
        await page.goto(base + "/#recipesPage");
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        assert.equal(loads,0);
        await open();
        assert.equal(await cards.count(),4);
        assert.ok(await page.title());
        assert.equal(await page.locator("vite-error-overlay, nextjs-portal [data-nextjs-dialog-overlay]").count(),0);
        assert.deepEqual(await root.locator("[data-state]").evaluateAll(nodes => nodes.map(n => n.dataset.state)),
            ["all","recipes","shared","private","attention","unlinked","duplicates","trash"]);
        assert.ok(await root.locator(".rp-selection").isHidden());
        assert.ok(await root.locator("#rpToolList").isHidden());
        await shot("desktop");
        const create = orzo.getByRole("button",{name:"Create Share Link",exact:true});
        const tooltip = root.getByRole("tooltip");
        await create.hover();
        await tooltip.waitFor();
        assert.equal(await tooltip.innerText(),"Create Share Link");
        await page.mouse.move(0,0);
        await tooltip.waitFor({state:"hidden"});
        await orzo.getByRole("link",{name:"View Recipe"}).focus();
        await page.keyboard.press("Tab");
        assert.ok(await create.evaluate(el => document.activeElement === el));
        await tooltip.waitFor();
        assert.equal(await tooltip.innerText(),"Create Share Link");
        await page.keyboard.press("Escape");
        await tooltip.waitFor({state:"hidden"});
        await root.locator("input[type=search]").focus();
        assert.equal(await root.locator("[data-state=shared] span").textContent(),"3");
        assert.equal(await root.locator(".rp-order select").inputValue(),"new");
        const broken = root.getByRole("button",{name:/^Broken Links/});
        const checkWarnings = async () => {
            const warning = cards.filter({hasText:"Summer Garden Salad"});
            await root.evaluate(el => Promise.allSettled(el.getAnimations({subtree:true})
                .filter(animation => animation instanceof CSSTransition).map(animation => animation.finished)));
            const red = await root.locator("[data-empty-trash]").evaluate(el => getComputedStyle(el).color);
            const colors = await warning.evaluate(el => [
                getComputedStyle(el).borderLeftColor,
                ...[".rp-file","p.rp-link-warning",".rp-condition"].map(selector => getComputedStyle(el.querySelector(selector)).color)
            ]);
            assert.deepEqual(colors,[red,red,red,red]);
            assert.equal(await broken.evaluate(el => getComputedStyle(el).color),red);
        };
        assert.equal(await broken.locator("span").textContent(),"1");
        await checkWarnings();
        assert.equal(await orzo.locator(".rp-link-warning").count(),0);
        await broken.click();
        assert.equal(await cards.count(),1);
        await checkWarnings();
        assert.match(await cards.innerText(),/Legacy PDF folder · summer_garden_salad\.pdf/);
        assert.equal(await cards.getByRole("link",{name:"View Recipe"}).count(),0);
        assert.ok(await cards.getByRole("link",{name:"Open PDF"}).isVisible());
        await shot("broken-links");
        await action("PDF Details",cards);
        assert.match(await dialog.innerText(),/No linked recipe/);
        await action("Done");
        await root.locator("input[type=search]").fill("orzo");
        assert.equal(await broken.locator("span").textContent(),"0");
        assert.equal(await broken.evaluate(el => el.classList.contains("rp-has-broken-links")),false);
        assert.equal(await cards.count(),0);
        await root.getByText("No matching PDFs found.").waitFor();
        await root.locator("input[type=search]").fill("summer_garden");
        assert.equal(await cards.count(),1);
        await root.locator("[data-clear]").click();
        assert.equal(loads,1);
        await root.locator("[data-state=private]").click();
        assert.equal(await cards.count(),1);
        await orzo.waitFor();
        await root.locator("[data-clear]").click();
        await root.locator("input[type=search]").fill("honey");
        assert.equal(await cards.count(),1);
        assert.match(await cards.innerText(), /Jul.*4.*2026/);
        await root.locator("[data-clear]").click();
        await root.locator(".rp-order select").selectOption("az");
        assert.match(await cards.first().innerText(),/Honey/);
        await root.locator("[data-filters]").click();
        await root.locator("[data-site]").selectOption("kitchen.example.com");
        assert.equal(await cards.count(),3);
        await root.locator("[data-kind]").selectOption("public");
        assert.equal(await cards.count(),2);
        await root.locator("[data-to]").fill("2026-07-04");
        await cards.filter({hasText:"Honey"}).waitFor();
        await root.locator("[data-clear]").click();
        await page.evaluate(() => window.aiPantryTheme.setPreference("system"));
        await page.emulateMedia({colorScheme:"light",reducedMotion:"reduce"});
        await checkWarnings();
        await page.evaluate(() => window.aiPantryTheme.setPreference("light"));
        await shot("light");
        await checkWarnings();
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
        await root.locator("[data-filters]").click();
        await action("Library Tools",root);
        await action("Sync Missing PDFs",root);
        await dialog.getByText("1 eligible generated PDF",{exact:true}).waitFor();
        assert.match(await dialog.innerText(),/New public link/);
        await shot("sync-desktop");
        await action("Cancel");
        assert.equal(planned,1);
        assert.equal(uploads,0);
        await root.locator(".rp-order select").selectOption("new");
        for (const width of [1920,1440,1366,1100,1024,768,320,390]) {
            await page.setViewportSize({width,height:900});
            await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
            const overflow = await root.evaluate(el => [document.documentElement,el,...el.querySelectorAll(".rp-card,.rp-tools,.rp-actions,.rp-choices,.rp-states,.rp-secondary,#rpFilters")]
                .filter(e => e.scrollWidth > e.clientWidth + 1).map(e => [e.className,e.scrollWidth,e.clientWidth]));
            assert.deepEqual(overflow,[],String(width) + "px " + JSON.stringify(overflow));
            const icons = root.locator(".rp-actions .rp-icon");
            assert.equal(await icons.count(),12);
            assert.ok(await icons.evaluateAll(buttons => buttons.every(b =>
                b.getAttribute("aria-label") && !b.innerText && b.offsetWidth >= 44 && b.offsetHeight >= 44 &&
                b.querySelector("svg").getBoundingClientRect().width > 0)), "icon button at " + width);
            if (width >= 1366) {
                const positions = await cards.locator(".rp-states .rp-badge").evaluateAll(badges => badges.map(b => b.getBoundingClientRect().right));
                assert.equal(positions.length,4);
                assert.equal(new Set(positions).size,1,"visibility badge positions at " + width + "px " + positions.join(", "));
                if (width === 1920) await shot("wide");
            }
            if (width === 320) {
                await shot("small");
                await action("Library Tools",root);
                await root.locator("#rpToolList").waitFor();
                assert.ok(await root.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
                await page.keyboard.press("Escape");
            }
        }
        assert.equal(await orzo.locator(".rp-actions").evaluate(el => el.firstElementChild.offsetTop === el.lastElementChild.offsetTop),true);
        await root.locator("[data-tools]").blur();
        await page.mouse.move(0,0);
        await shot("mobile");
        const check = page.waitForResponse(base + "/pdfs/publication/link");
        await action("Copy Link",cards.filter({hasText:"Honey"}));
        assert.equal((await (await check).json()).reused,false);
        assert.equal(await page.evaluate(() => window.lastCopied),undefined,"Unverified legacy link was copied");
        await orzo.locator(".rp-more").click();
        await action("PDF Details");
        assert.match(await dialog.innerText(),/\.pdf/);
        await action("Done");
        await action("Create Share Link",orzo);
        await shot("sharing-mobile");
        await dialog.locator("select").selectOption("7");
        await dialog.locator("input[type=checkbox]").uncheck();
        await shot("share");
        await action("Create Share Link");
        await dialog.locator('[aria-label="AI Pantry link"]').waitFor();
        await action("Done");
        await action("Copy Link",orzo);
        assert.match(await page.evaluate(() => window.lastCopied),/\/share\//);
        await orzo.locator(".rp-more").click();
        await action("Create Public Link");
        assert.equal(uploads,0);
        await action("Upload and publish");
        await dialog.locator('[aria-label="Public Cloudflare link"]').waitFor();
        assert.equal(uploads,1);
        await action("Revoke Share Link");
        assert.match(await dialog.innerText(),/will remain accessible/);
        await action("Revoke Share Link");
        await dialog.waitFor({state:"hidden"});
        assert.match(await orzo.innerText(),/Shared/);
        await root.locator("[data-back=favorites]").click();
        await page.locator('[data-recipe-tab="favorites"][aria-pressed="true"]:visible').waitFor();
        await open();
        assert.match(await orzo.innerText(),/Shared/);
        await page.setViewportSize({width:1440,height:940});
        await root.locator("[data-back=all]").click();
        await page.locator('[data-recipe-tab="all"]:visible').waitFor();
        await page.locator('[data-recipe-tab="favorites"]:visible').click();
        await page.waitForFunction(() => !document.querySelector("#recipeBrowseFilters").dataset.loading);
        assert.equal(await page.locator("[data-current-recipe-row]:visible").count(),1);
        await page.goto(base + "/#settingsProfilePanel");
        await page.getByRole("link",{name:"Shared Recipe PDFs"}).click();
        await orzo.waitFor();
        await page.goBack();
        await page.getByRole("link",{name:"Shared Recipe PDFs"}).waitFor();
        await page.goto(base + "/#sharedRecipePdfsSection");
        await orzo.waitFor();
        assert.equal(new URL(page.url()).hash,"#recipePdfs");
        empty = true;
        await page.reload();
        await root.getByText("No recipe PDFs yet").waitFor();
        await action("Browse Recipes",root);
        await page.locator('[data-recipe-tab="all"]:visible').waitFor();
        process.stdout.write(JSON.stringify({errors}));
    } catch (err) {
        await shot("failed");
        console.error(err,errors,await root.innerText({timeout:1000}).catch(() => ""));
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
