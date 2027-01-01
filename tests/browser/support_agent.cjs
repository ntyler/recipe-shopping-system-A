const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const {cookies, screens} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const page = await browser.newPage({viewport:{width:1920,height:1032}, reducedMotion:"reduce"});
    page.setDefaultTimeout(30000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("requestfailed", req => {
        if (req.failure().errorText !== "net::ERR_ABORTED")
            errors.push(req.failure().errorText + " " + new URL(req.url()).pathname);
    });
    page.on("console", msg => {
        if (["error","warning"].includes(msg.type())) errors.push(msg.text().slice(0,180));
    });
    await page.route("**/*", route => {
        const url = new URL(route.request().url());
        // Use the signed-in fixture instead of the hosted Firebase modules.
        if (url.origin === "https://www.gstatic.com" && url.pathname.includes("firebasejs/")) {
            const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                "signInWithPopup", "GoogleAuthProvider", "signOut", "sendEmailVerification"];
            return route.fulfill({contentType:"text/javascript",
                body:names.map(n=>"export function "+n+"(){return {}}").join("\n")});
        }
        if (url.origin !== base) return route.fulfill({body:""});
        // Avoid hundreds of simultaneous loopback connections on Windows.
        // Only serve static scripts and styles, using the app's actual files.
        if (/^\/static\/(?:js|css)\/[\w.-]+\.(?:js|css)$/.test(url.pathname)) {
            const file = path.join(__dirname, "../../PushShoppingList", url.pathname);
            if (require("node:fs").existsSync(file)) return route.fulfill({path:file});
        }
        if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const desk = page.locator("#settingsFeedbackPanel");
    const queue = desk.locator("[data-desk-list=admin]");
    async function visit(uid) {
        await page.context().addCookies([{...cookies[uid], url:base}]);
        await page.goto(base + "/?test=" + uid + "#settingsFeedbackPanel");
        await desk.waitFor();
        assert.equal(await page.title(), "Feedback & Support · AI Pantry");
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(() => window.aiPantryTheme.setPreference("dark"));
    }
    async function check(label) {
        assert.ok(await desk.evaluate(el => el.scrollWidth <= el.clientWidth + 1), label + " overflow");
        if (screens) await page.screenshot({path:screens+"/"+label+".png",animations:"disabled"});
    }
    try {
        await visit("user-b");
        assert.equal(await queue.count(),0);
        await desk.locator("[data-desk-list=mine] [data-view-ticket]").click();
        const legacy = desk.locator("#feedback-FB-1001");
        await legacy.getByRole("button", {name:"Request human support"}).waitFor();
        assert.equal(await legacy.locator(".desk-ai-feedback").count(),0);
        await check("existing-before");
        await legacy.locator("[name=commentText]").fill("Where do I paste a website link?");
        await legacy.locator("[data-compose=reply] [type=submit]").click();
        await legacy.locator(".desk-message").getByText(/Website URL/).waitFor();
        await legacy.locator(".desk-routing").scrollIntoViewIfNeeded();
        await check("existing-reply");
        await desk.locator("[data-desk-tab=new]").click();
        await desk.locator('[data-category-card="General Feedback"]').click();
        await desk.locator("[name=subject]").fill("Importing a recipe from a website");
        await desk.locator("[name=description]").fill("Where do I paste the link for a recipe?");
        await desk.locator("[data-ai-consent]").waitFor();
        await desk.locator("#feedbackForm [type=submit]").click();
        await desk.locator("[data-saved-routing]").waitFor();
        await desk.locator("[data-open-saved]").click();
        await desk.locator(".desk-author").getByText("AI Pantry Assistant", {exact:true}).waitFor();
        await desk.locator(".desk-message").getByText(/Website URL/).waitFor();
        await check("customer-ticket");
        await page.setViewportSize({width:390,height:844});
        await desk.locator(".desk-routing").scrollIntoViewIfNeeded();
        await check("customer-mobile");
        await desk.getByRole("button", {name:"Request human support"}).click();
        await desk.getByText("Escalated to human support", {exact:true}).waitFor();
        assert.equal(await desk.locator(".desk-ai-feedback").count(),0);
        await page.setViewportSize({width:1920,height:1032});
        await visit("user-a");
        await desk.locator("[data-desk-tab=admin]").click();
        assert.equal(await queue.locator("[data-filter=routing]").inputValue(),"human");
        await queue.locator(".desk-row:visible .desk-unread").waitFor();
        await check("support-queue");
        await queue.locator("[data-filter=routing]").selectOption("ai");
        assert.equal(await queue.locator(".desk-row:visible").count(),1);
        assert.equal(await queue.locator(".desk-row:visible").getAttribute("data-ticket"),"FB-1001");
        await queue.locator(".desk-row:visible [data-view-ticket]").click();
        await desk.getByRole("button", {name:"Take over ticket"}).click();
        const handBack = desk.getByRole("button", {name:"Hand back to AI"});
        await handBack.waitFor();
        await handBack.scrollIntoViewIfNeeded();
        await check("staff-hand-back");
        await page.setViewportSize({width:390,height:844});
        await handBack.scrollIntoViewIfNeeded();
        await check("staff-hand-back-mobile");
        await handBack.click();
        await desk.locator('.desk-routing[data-routing="ready"]').waitFor();
        assert.equal(await handBack.count(),0);
        await check("staff-ai-ready");
        await page.setViewportSize({width:1920,height:1032});
        await desk.locator("[data-back]").click();
        await queue.locator('.desk-row:visible[data-ticket="FB-1001"]').getByText("AI ready").waitFor();
        await visit("user-b");
        await desk.locator('[data-desk-list=mine] [data-ticket="FB-1001"] [data-view-ticket]').click();
        await legacy.getByText("AI will review your next message").waitFor();
        assert.equal(await legacy.locator(".desk-ai-feedback").count(),0);
        assert.equal(await legacy.locator(".desk-message").getByText(/Website URL/).count(),1);
        await legacy.locator("[name=commentText]").fill("Where can I see its progress?");
        await legacy.locator("[data-compose=reply] [type=submit]").click();
        await legacy.getByText("Escalated to human support", {exact:true}).waitFor();
        const sendAI = desk.getByRole("button", {name:"Send AI reply", exact:true});
        assert.equal(await sendAI.count(),0);
        await visit("user-a");
        await desk.locator("[data-desk-tab=admin]").click();
        await queue.locator("[data-filter=routing]").selectOption("human");
        await queue.locator('[data-ticket="FB-1001"] [data-view-ticket]').click();
        await sendAI.waitFor();
        await sendAI.scrollIntoViewIfNeeded();
        await check("admin-ai-reply");
        await sendAI.click();
        await desk.locator("[data-ai-outcome]").filter({hasText:"No reply was sent"}).waitFor();
        assert.equal(await desk.getByText(/Send me your password/).count(),0);
        await page.setViewportSize({width:390,height:844});
        await sendAI.scrollIntoViewIfNeeded();
        await check("admin-ai-reply-mobile");
        await sendAI.click();
        await desk.locator(".desk-message").getByText(/Job Activity/).waitFor();
        await desk.locator('.desk-badge[data-status="Awaiting Customer"]:visible').waitFor();
        assert.equal(await sendAI.count(),0);
        assert.equal(await desk.locator(".desk-message").getByText("Where can I see its progress?").count(),1);
        await page.setViewportSize({width:1920,height:1032});
        await desk.locator(".desk-routing").scrollIntoViewIfNeeded();
        await check("admin-ai-sent");
        await visit("user-b");
        await desk.locator('[data-desk-list=mine] [data-ticket="FB-1001"] [data-view-ticket]').click();
        await legacy.locator(".desk-message").getByText(/Job Activity/).waitFor();
        await visit("user-a");
        await desk.locator("[data-desk-tab=admin]").click();
        await queue.locator("[data-filter=routing]").selectOption("human");
        await queue.locator(".desk-row:visible [data-view-ticket]").click();
        await desk.getByText("The customer requested a person.", {exact:true}).waitFor();
        assert.equal(await sendAI.count(),0);
        await check("staff-ticket");
        await desk.getByRole("button", {name:"Take over ticket"}).click();
        await desk.locator('.desk-badge[data-status="In Progress"]:visible').waitFor();
        assert.equal(await handBack.count(),0);
        await desk.locator("[data-back]").click();
        const toolbar = queue.locator("[data-support-toggle]");
        const heading = queue.getByRole("button", {name:"AI support for new tickets and customer replies"});
        const config = queue.locator("#supportConfig");
        async function checkDisclosure(open) {
            assert.equal(await config.isVisible(), open);
            for (const control of [toolbar, heading]) {
                assert.equal(await control.getAttribute("aria-controls"), "supportConfig");
                assert.equal(await control.getAttribute("aria-expanded"), String(open));
                const chevron = control.locator("svg:last-child");
                assert.ok(await chevron.isVisible());
                assert.equal(await chevron.evaluate(el => getComputedStyle(el).transform !== "none"), open);
            }
        }
        await checkDisclosure(false);
        await check("settings-collapsed");
        await toolbar.click();
        await checkDisclosure(true);
        await queue.locator("[name=mode]").selectOption("draft");
        await heading.click();
        await checkDisclosure(false);
        await heading.press("Enter");
        await checkDisclosure(true);
        assert.equal(await queue.locator("[name=mode]").inputValue(), "draft");
        assert.equal(await toolbar.locator("[data-ai-mode]").textContent(), "Autonomous");
        await queue.locator("[data-config] [type=submit]").click();
        await queue.getByText("Settings saved.").waitFor();
        await check("support-settings");
        await page.setViewportSize({width:390,height:844});
        await toolbar.click();
        await checkDisclosure(false);
        await check("settings-mobile-collapsed");
        await heading.click();
        await checkDisclosure(true);
        await heading.press("Space");
        await checkDisclosure(false);
        await toolbar.click();
        await checkDisclosure(true);
        await check("settings-mobile");
        console.log(JSON.stringify({errors}));
    } catch (error) {
        if (screens) await page.screenshot({path:screens+"/failure.png"});
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
