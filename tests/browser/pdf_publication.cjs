const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, recipe, title, publicUrl} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const context = await browser.newContext({
            viewport:{width:1600,height:940}, colorScheme:"dark", reducedMotion:"reduce"
        });
        context.setDefaultTimeout(15000);
        await context.addInitScript(() => {
            Object.defineProperty(navigator, "clipboard", {
                configurable:true, value:{writeText:async url => {window.copiedLink = url;}}
            });
        });
        await context.addCookies([{...cookie,url:base}]);
        const errors = [], payloads = [], lookups = [];
        context.on("page", page => {
            page.on("pageerror", error => errors.push(error.message));
            page.on("console", msg => { if (["error","warning"].includes(msg.type())) errors.push(msg.text()); });
        });
        await context.route("**/*", async route => {
            const req = route.request(), {origin,pathname} = new URL(req.url());
            if (req.url() === publicUrl) {
                const response = await context.request.get(base + "/test-public-pdf");
                return route.fulfill({response});
            }
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"application/javascript",body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/pdfs/publication/settings" || pathname === "/pdfs/publication") payloads.push(req.postDataJSON());
            if (pathname === "/pdfs/publication/link") lookups.push(req.postDataJSON());
            if (pathname === "/api/recipe_preview/pdf") errors.push("Unexpected temporary PDF");
            return route.continue();
        });
        const shot = async (page,name) => {
            if (screens) await page.screenshot({path:screens + "/" + name + ".png",animations:"disabled"});
        };
        const library = await context.newPage();
        await library.goto(base + "/#recipePdfs");
        assert.ok(await library.title());
        assert.equal(new URL(library.url()).hash,"#recipePdfs");
        const root = library.locator("#recipePdfs"), search = root.locator("input[type=search]");
        const report = root.getByRole("dialog",{name:"Generated PDF Report"});
        const showReport = async () => {
            await root.getByRole("button",{name:"Library Tools"}).click();
            await root.getByRole("button",{name:"Generated PDF Report"}).click();
            await report.getByLabel("Filter PDF findings").selectOption("failed");
        };
        const closeReport = () => report.getByRole("button",{name:"Done"}).click();
        await search.fill(title);
        const cards = root.locator(".rp-card");
        const target = cards.filter({hasText:"Generated recipe"}).filter({hasText:"fromtherestaurant.com"});
        await target.getByText("Sync failed", {exact:true}).waitFor();
        assert.equal(await cards.count(),3);
        assert.equal(await root.locator("[data-state=attention] span").textContent(),"1");
        await shot(library,"publication-before");
        await showReport();
        const finding = report.getByRole("listitem").filter({hasText:"fromtherestaurant.com"});
        assert.ok((await finding.innerText()).includes(title));
        await shot(library,"diagnostics");
        await library.setViewportSize({width:390,height:844});
        assert.ok(await finding.isVisible());
        await shot(library,"diagnostics-mobile");
        await closeReport();
        await library.setViewportSize({width:1600,height:940});
        const [editor] = await Promise.all([
            context.waitForEvent("page"), target.getByRole("link",{name:"View Recipe"}).click()
        ]);
        const preview = editor.locator("#recipePreviewPage");
        await preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
        assert.equal(new URL(editor.url()).searchParams.get("url"),recipe);
        assert.ok((await preview.innerText()).includes(title));
        const error = preview.getByRole("button",{name:"PDF error",exact:true});
        await error.waitFor();
        await shot(editor,"publication-preview");
        const open = preview.getByRole("button",{name:"Open PDF",exact:true});
        const toggle = preview.getByRole("button",{name:"PDF actions",exact:true});
        const copy = preview.getByRole("menuitem",{name:"Copy PDF link",exact:true});
        for (const cached of [false,true]) {
            // Only the initial repair should tell other tabs to refresh.
            if (cached) {
                await showReport();
                assert.equal(await finding.count(),0);
            }
            let popup, response;
            if (!cached) {
                await error.click();
                assert(await copy.isDisabled());
                await preview.getByRole("menuitem",{name:"Retry PDF update", exact:true}).click();
                const updated = editor.waitForResponse(base + "/pdfs/publication/settings",{timeout:60000});
                await editor.getByRole("button",{name:"Save and publish"}).click();
                response = await updated;
                await preview.locator('[data-pdf-state=current]').waitFor();
            } else {
                [popup,response] = await Promise.all([
                    editor.waitForEvent("popup"), editor.waitForResponse(base + "/pdfs/publication/link"),
                    open.click({clickCount:2})
                ]);
            }
            const result = await response.json();
            assert.ok(response.ok(), JSON.stringify(result));
            assert.equal(result.public_url,publicUrl);
            assert.equal(result.reused,cached);
            if (popup) {
                await popup.waitForURL(publicUrl,{waitUntil:"commit"});
                await popup.close();
            }
            await editor.evaluate(() => { window.copiedLink = null; });
            await toggle.click();
            await copy.click();
            await editor.waitForFunction(() => window.copiedLink);
            assert.equal(await editor.evaluate(() => window.copiedLink),publicUrl);
            if (cached) {
                assert.ok(await report.isVisible());
                await closeReport();
                assert.equal(await preview.locator(".recipe-pdf-status").innerText(),"");
            }
            await target.getByText("Synced",{exact:true}).waitFor();
            assert.equal(await search.inputValue(),title);
            assert.equal(await cards.count(),3);
            assert.ok(await target.getByText("Healthy",{exact:true}).isVisible());
            assert.ok(await target.getByText("Shared",{exact:true}).isVisible());
            const published = target.getByRole("link",{name:"Open PDF",exact:true});
            assert.ok(await published.isVisible());
            assert.equal(await published.getAttribute("href"),publicUrl);
            assert.ok(await target.getByRole("button",{name:"Copy Link",exact:true}).isVisible());
            assert.equal(await target.locator(".rp-repair,.rp-reason").count(),0);
            assert.equal(await root.locator("[data-state=attention] span").textContent(),"0");
            assert.equal(await root.locator("[data-state=recipes] span").textContent(),"2");
        }
        const [libraryTab] = await Promise.all([
            library.waitForEvent("popup"),target.getByRole("link",{name:"Open PDF",exact:true}).click()
        ]);
        await libraryTab.waitForURL(publicUrl,{waitUntil:"commit"});
        await libraryTab.close();
        await target.getByRole("button",{name:"Copy Link",exact:true}).click();
        await library.waitForFunction(() => window.copiedLink);
        assert.equal(await library.evaluate(() => window.copiedLink),publicUrl);
        await editor.reload();
        await open.waitFor();
        await shot(editor,"permanent-link");
        await editor.setViewportSize({width:390,height:844});
        await preview.locator('[data-preview-action="options"]').click();
        await toggle.click();
        await copy.click();
        await editor.waitForFunction(() => window.copiedLink);
        assert.equal(await editor.evaluate(() => window.copiedLink),publicUrl);
        await shot(editor,"permanent-link-mobile");
        assert.equal(payloads.length,1);
        assert.equal(payloads[0].url,recipe);
        assert.deepEqual(payloads[0].settings.approved,["show_favorites_rating"]);
        assert.equal(lookups.filter(payload => payload.url === recipe && payload.id).length,2);
        await shot(library,"publication-synced");
        await library.setViewportSize({width:390,height:844});
        await target.evaluate(element => element.scrollIntoView({block:"center",behavior:"instant"}));
        assert.ok(await target.evaluate(el => el.getBoundingClientRect().right <= innerWidth));
        await shot(library,"publication-mobile");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });
