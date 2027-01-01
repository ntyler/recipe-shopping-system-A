const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(process.argv[1]);
const {cookie, phoneCookie, otherCookie, screens, scenario} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    let expectingConflict = false;
    async function device(width, height, session) {
        const context = await browser.newContext({viewport:{width,height}, reducedMotion:"reduce"});
        context.setDefaultTimeout(30000);
        context.on("page", page => page.on("pageerror", error =>
            errors.push((error.stack || error.message).split("\n").slice(0,3).join("\n"))));
        context.on("requestfailed", req => {
            if (req.failure().errorText !== "net::ERR_ABORTED")
                errors.push(req.failure().errorText + " " + new URL(req.url()).pathname);
        });
        context.on("console", msg => {
            if (expectingConflict && [base+"/api/assistant/draft", base+"/api/assistant/decision"].includes(msg.location().url)
                    && msg.text().includes("409")) return;
            if (["error","warning"].includes(msg.type())) errors.push(msg.text().slice(0,180) + " " + msg.location().url);
        });
        await context.addCookies([{...session,url:base}]);
        await context.route("**/*", serve);
        return context;
    }
    function serve(route) {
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
    }
    async function savedClick(target, matches = () => true) {
        const saved = target.page().waitForResponse(res => res.url() === base+"/account/preferences"
            && res.request().method() === "POST" && res.ok() && matches(res.request().postDataJSON().changes));
        await target.click();
        await (await saved).finished();
    }
    async function typeDraft(target, text) {
        await target.locator("textarea").fill(text);
        await target.getByText("Draft saved", {exact:true}).waitFor();
    }
    async function expectDraft(devicePage, text) {
        await devicePage.waitForFunction(value => document.querySelector("#aiAssistant textarea").value === value, text);
    }
    async function attach(target, name, buffer) {
        await target.locator("input[type=file]").setInputFiles({name, mimeType:"image/png", buffer});
        await target.getByText("Draft saved", {exact:true}).waitFor();
    }
    async function expectPhoto(devicePage, name, selector="[data-attachment]") {
        await devicePage.evaluate(() => window.dispatchEvent(new Event("focus")));
        await devicePage.waitForFunction(({selector, name}) => {
            const preview = document.querySelector("#aiAssistant " + selector);
            return name ? !preview.hidden && preview.querySelector("span").textContent === name
                && preview.querySelector("img").naturalWidth > 0 : preview.hidden;
        }, {selector, name});
    }
    const context = await device(1600,960,cookie);
    let page = await context.newPage();
    let panel = page.locator("#aiAssistant");
    const button = name => panel.getByRole("button",{name,exact:true});
    const closeAssistant = () => savedClick(button("Close assistant"), changes => changes.assistant_open === false);
    async function shot(name) {
        assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        if (screens) {
            await page.screenshot({path:screens+"/"+name+".png",animations:"disabled"});
            await panel.screenshot({path:screens+"/"+name+"-panel.png",animations:"disabled"});
        }
    }
    async function say(text) {
        await panel.locator("textarea").fill(text);
        await button("Send message").click();
        await panel.locator(".aa-question").filter({hasText:text}).waitFor();
    }
    async function expectPantryTab(devicePage, tab, hash) {
        await devicePage.locator('#aiPantrySection [data-tab="'+tab+'"][aria-pressed=true]').waitFor();
        assert.equal(new URL(devicePage.url()).hash, hash);
    }
    async function manageKeeps() {
        await say("Open the expired tab");
        await expectPantryTab(page, "expired", "#aiPantryExpired");
        const pantry = page.locator("#aiPantrySection");
        const toggle = (root, n) => root.locator('[data-pantry-id="'+n+'"] .pw-keep');
        const kept = (root, n) => root.getByText(n+" kept", {exact:true}).waitFor();
        const cards = pantry.locator(".pw-card");
        const checks = panel.locator(".aa-trash-choice input");
        const selection = n => panel.getByText(n+" of 13 selected", {exact:true}).waitFor();
        await kept(pantry,0);
        await say("Move all expired items to Trash");
        await selection(13);
        await checks.nth(1).uncheck();
        await kept(pantry,1);
        assert.equal(await toggle(pantry,1).getAttribute("aria-pressed"), "true");
        await toggle(pantry,0).press("Space");
        await kept(pantry,2);
        await selection(11);
        assert.ok(!await checks.first().isChecked());
        assert.ok(await toggle(pantry,0).evaluate(el=>el===document.activeElement));
        assert.ok(await pantry.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        assert.equal(await page.locator(".pc-bar:visible").count(),0);
        await shot("expired-keeps");
        await pantry.getByRole("button",{name:"Show kept only"}).click();
        assert.equal(await cards.count(),2);
        await toggle(pantry,1).click();
        await kept(pantry,1);
        await selection(12);
        assert.ok(await checks.nth(1).isChecked());
        assert.equal(await cards.count(),1);
        assert.ok(await toggle(pantry,0).evaluate(el=>el===document.activeElement));
        await pantry.getByRole("button",{name:"Show all expired"}).click();
        assert.equal(await cards.count(),13);
        await closeAssistant();
        // Simulate an application error on a save. The failed toggle must not look saved.
        await page.route("**/api/assistant/trash-keeps", async route => {
            if (route.request().method() !== "POST") return route.continue();
            await route.fulfill({json:{error:"Could not save the choice."}});
        });
        await toggle(pantry,10).click();
        const failure = pantry.locator(".pw-keep-error");
        await failure.getByText("Could not save the choice.").waitFor();
        assert.equal(await toggle(pantry,10).getAttribute("aria-pressed"), "false");
        await page.unroute("**/api/assistant/trash-keeps");
        await failure.getByRole("button",{name:"Reload choices"}).click();
        await failure.waitFor({state:"hidden"});
        await kept(pantry,1);
        await toggle(pantry,10).click();
        await kept(pantry,2);
        await page.reload();
        await kept(pantry,2);
        assert.ok(await panel.isHidden());
        const mobile = await device(390,844,phoneCookie);
        const phone = await mobile.newPage();
        await phone.goto(base+"/pantry#aiPantryExpired");
        await expectPantryTab(phone,"expired","#aiPantryExpired");
        const small = phone.locator("#aiPantrySection");
        await kept(small,2);
        assert.ok(await phone.locator("#aiAssistant").isHidden());
        assert.equal(await toggle(small,10).getAttribute("aria-pressed"), "true");
        await small.getByRole("button",{name:"Show kept only"}).click();
        assert.equal(await small.locator(".pw-card").count(),2);
        assert.ok(await small.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        if (screens) await phone.screenshot({path:screens+"/kept-only-mobile.png"});
        await small.locator("[data-pw=view]").click();
        await small.locator(".pw-list").waitFor();
        assert.ok(await small.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        if (screens) await phone.screenshot({path:screens+"/kept-list-mobile.png"});
        await toggle(small,0).click();
        await kept(small,1);
        await toggle(small,10).click();
        await kept(small,0);
        await small.getByText("No expired items marked Keep.").waitFor();
        await small.getByRole("button",{name:"Show all expired"}).click();
        await toggle(small,10).click();
        await kept(small,1);
        await page.evaluate(() => window.dispatchEvent(new Event("focus")));
        await kept(pantry,1);
        await mobile.close();
        await pantry.locator("[data-tab=all]").click();
        assert.ok(await pantry.locator(".pw-keeps").isHidden());
        assert.equal(await pantry.locator(".pw-keep:visible").count(),0);
        await pantry.locator("[data-tab=expired]").click();
        await kept(pantry,1);
        await page.locator(".app-sidebar [data-open-assistant]").click();
        await selection(12);
        await say("Trash all expired items");
        await panel.getByText("Left 1 item unchecked from an earlier review.").waitFor();
        await selection(12);
        assert.equal(await checks.count(),13);
        assert.ok(!await checks.nth(10).isChecked());
        assert.equal(await pantry.locator("[data-tab=trash] span").textContent(), "0");
    }
    async function confirmTrash() {
        await say("Open the expired tab");
        await expectPantryTab(page, "expired", "#aiPantryExpired");
        await say("Move all expired items in my pantry to the trash");
        const move = button("Move to Trash");
        const all = panel.getByRole("checkbox",{name:"Select all expired items"});
        const checks = panel.locator(".aa-trash-choice input");
        const selected = n => panel.getByText(n+" of 13 selected", {exact:true}).waitFor();
        await move.waitFor();
        await selected(13);
        assert.ok(await all.isChecked());
        assert.equal(await panel.locator(".aa-preview li:visible").count(), 4);
        assert.equal(await panel.locator(".aa-trash-choice input:checked").count(), 13);
        const count = (tab,n) => page.locator('#aiPantrySection [data-tab="'+tab+'"] span')
            .filter({hasText:new RegExp("^"+n+"$")}).waitFor();
        await count("expired",13);
        await count("trash",0);
        const saved = target => target.getByText("Selection saved", {exact:true}).waitFor();
        await all.click();
        await selected(0);
        assert.ok(await move.isDisabled());
        await saved(panel);

        // A separate login with no shared browser storage must also see an empty selection.
        const mobile = await device(390,844,phoneCookie);
        const phone = await mobile.newPage();
        await phone.goto(base+"/");
        const companion = phone.locator("#aiAssistant");
        const phoneCount = n => companion.getByText(n+" of 13 selected", {exact:true}).waitFor();
        await phoneCount(0);
        assert.ok(await companion.getByRole("button",{name:"Move to Trash"}).isDisabled());
        await all.click();
        await selected(13);
        await checks.nth(1).uncheck();
        await selected(12);
        await saved(panel);
        assert.ok(await all.evaluate(el => el.indeterminate));
        await phone.evaluate(() => window.dispatchEvent(new Event("focus")));
        await phoneCount(12);
        const phoneChecks = companion.locator(".aa-trash-choice input");
        assert.ok(!await phoneChecks.nth(1).isChecked());
        if (screens) await companion.screenshot({path:screens+"/received-selection.png"});
        await shot("review-trash");
        await page.setViewportSize({width:390,height:844});
        await page.waitForFunction(() => {
            const body = document.querySelector("#aiAssistant [data-conversation]");
            return body.querySelector(".aa-preview .aa-primary").getBoundingClientRect().bottom
                <= body.getBoundingClientRect().bottom;
        });
        await shot("review-trash-mobile");
        const more = panel.locator(".aa-removals summary");
        await more.click();
        assert.equal(await panel.locator(".aa-preview li:visible").count(), 13);
        await more.click();
        await companion.locator(".aa-removals summary").click();
        await phoneChecks.last().uncheck();
        await phoneCount(11);
        await saved(companion);
        // Let the desktop's regular refresh pick up the edit, including the hidden row.
        await selected(11);
        assert.ok(!await checks.last().isChecked());
        assert.ok(await move.isEnabled());
        await page.setViewportSize({width:1600,height:960});
        await page.reload();
        await selected(11);
        assert.ok(!await checks.nth(1).isChecked() && !await checks.last().isChecked());
        const reviewed = await panel.locator(".aa-preview li").allTextContents();
        await count("expired",13);
        await count("trash",0);
        // Hold a confirmation in flight while the second device saves a different selection.
        let release, intercepted;
        const waiting = new Promise(resolve => { intercepted = resolve; });
        const gate = new Promise(resolve => { release = resolve; });
        await page.route("**/api/assistant/decision", async route => {
            intercepted();
            await gate;
            await route.continue();
        }, {times:1});
        expectingConflict = true;
        await move.click();
        await waiting;
        await phoneChecks.first().uncheck();
        await saved(companion);
        release();
        await panel.getByText(/selection changed on another device/i).waitFor();
        expectingConflict = false;
        await selected(10);
        await count("expired",13);
        await count("trash",0);
        await checks.first().check();
        await saved(panel);
        await selected(11);
        await move.click();
        await panel.getByText("Moved 11 expired items to Pantry Trash.").waitFor();
        await phone.evaluate(() => window.dispatchEvent(new Event("focus")));
        await companion.getByText("Moved 11 expired items to Pantry Trash.").waitFor();
        assert.equal(await phoneChecks.count(),0);
        await mobile.close();
        assert.deepEqual(await panel.locator(".aa-preview li").allTextContents(),
            reviewed.filter((_,i) => i !== 1 && i !== 12));
        assert.equal(await checks.count(),0);
        await count("expired",2);
        await count("trash",11);
        await button("Open Pantry Trash").click();
        await expectPantryTab(page, "trash", "#aiPantryTrash");
        await shot("moved-to-trash");
        await button("Undo").click();
        await panel.getByText("Change undone.").waitFor();
        await count("expired",13);
        await count("trash",0);
        // A new request expires the previous review without giving it permission to move anything.
        await say("Trash all expired items");
        await selected(11);
        await say("Move all expired pantry items to Trash");
        await panel.getByText("Preview expired. Ask again for an update.").waitFor();
        await panel.getByText("Left 2 items unchecked from an earlier review.").waitFor();
        await selected(11);
        assert.deepEqual(await panel.locator(".aa-trash-choice:has(input:not(:checked))").allTextContents(),
            [reviewed[1], reviewed[12]]);
        await count("expired",13);
        await count("trash",0);
        await shot("remembered-batches");
        await all.click();
        await saved(panel);
        await selected(13);
        await say("Remove all expired items");
        await selected(13);
        assert.equal(await panel.locator(".aa-trash-choice input:checked").count(), 13);
        await button("Cancel").click();
        await panel.getByText("Cancelled. No changes made.").waitFor();
    }
    try {
        await page.goto(base+"/");
        await page.locator(".app-sidebar [data-open-assistant]").waitFor();
        assert.equal(new URL(page.url()).origin,base);
        assert.ok((await page.title()).length > 0);
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await page.locator(".app-sidebar [data-open-assistant]").click();
        await panel.locator(".aa-prompts button").first().waitFor();
        await panel.getByText("Pantry · 13 expired · 0 marked Use Soon").waitFor();
        if (scenario === "trash" || scenario === "keeps") {
            if (scenario === "keeps") await manageKeeps();
            else await confirmTrash();
            console.log(JSON.stringify({errors}));
            return;
        }
        await shot("welcome");
        await say("Show me my expired items");
        await expectPantryTab(page, "expired", "#aiPantryExpired");
        await page.locator('#aiPantrySection [data-tab="expired"] span').filter({hasText:/^13$/}).waitFor();
        assert.equal(await page.locator('#aiPantrySection [data-tab="soon"] span').textContent(), "0");
        await shot("open-expired");
        await say("Open the Use Soon tab in my pantry");
        await expectPantryTab(page, "soon", "#aiPantryUseSoon");
        await shot("open-soon");
        await say("which items in my pantry are expired");
        await panel.locator(".aa-answer").last().filter({hasText:"Expired · 13 items"}).waitFor();
        await expectPantryTab(page, "soon", "#aiPantryUseSoon");
        await button("Open Expired").last().click();
        await expectPantryTab(page, "expired", "#aiPantryExpired");
        await say("what will I have to throw out this week?");
        await panel.locator(".aa-answer").last().filter({hasText:"Expired · 13 items"}).waitFor();
        await shot("pantry-dates");
        await say("What is expiring soon?");
        await panel.locator(".aa-answer").last().filter({hasText:"Use Soon · 0 items"}).waitFor();
        await expectPantryTab(page, "expired", "#aiPantryExpired");
        await button("Open Use Soon").last().click();
        await expectPantryTab(page, "soon", "#aiPantryUseSoon");
        await say("Plan dinners and shop");
        await button("Confirm").waitFor();
        await shot("plan");
        await button("Confirm").click();
        await button("Undo").waitFor();
        await shot("saved");
        await button("Undo").click();
        await panel.getByText("Change undone.").waitFor();
        await button("New chat").click();
        await panel.getByText("How can I help?").waitFor();
        await say("Add milk to my shopping list");
        await button("Cancel").click();
        await panel.getByText(/Cancelled/).waitFor();
        await button("Close assistant").click();
        await page.locator(".assistant-shortcut").click();
        await button("Chat history").click();
        await savedClick(panel.locator(".aa-chat").filter({hasText:"Show me my expired items"}));
        await panel.getByText("Change undone.").waitFor();
        // Restore the selected older chat, even though the milk chat is more recent.
        await page.reload();
        await panel.getByText("Change undone.").waitFor();
        await expectPantryTab(page, "soon", "#aiPantryUseSoon");
        await button("Open Expired").first().click();
        await expectPantryTab(page, "expired", "#aiPantryExpired");
        assert.equal(await page.locator(".assistant-shortcut").getAttribute("aria-expanded"), "true");
        assert.equal(await panel.locator("textarea").evaluate(el => el === document.activeElement), false);
        await page.close();
        page = await context.newPage();
        panel = page.locator("#aiAssistant");
        await page.goto(base+"/");
        await panel.getByText("Change undone.").waitFor();

        // An independent login, with conflicting legacy browser storage, follows the account.
        const mobile = await device(390,844,phoneCookie);
        const phone = await mobile.newPage();
        await phone.addInitScript(() => {
            localStorage.setItem("ai-pantry.assistant.user-a.open", "no");
            localStorage.setItem("ai-pantry.assistant.user-a.chat", "");
        });
        await phone.goto(base+"/");
        const companion = phone.locator("#aiAssistant");
        await companion.locator("[data-turns]").getByText("Plan dinners and shop").waitFor();
        await savedClick(companion.getByRole("button", {name:"Open Expired", exact:true}).first());
        await expectPantryTab(phone, "expired", "#aiPantryExpired");
        assert.ok(await companion.isHidden());
        await page.evaluate(() => window.assistantPreferences.refresh());
        assert.ok(await panel.isHidden());
        await page.reload();
        assert.ok(await panel.isHidden());
        await savedClick(page.locator(".assistant-shortcut"));
        await panel.getByText("Change undone.").waitFor();
        await phone.evaluate(() => window.assistantPreferences.refresh());
        await companion.locator("[data-turns]").getByText("Plan dinners and shop").waitFor();
        // Continue a multi-line draft on the other device without sharing browser storage.
        await typeDraft(panel, "Suggest\na");
        await expectDraft(phone, "Suggest\na");
        await typeDraft(companion, "Suggest a recipe");
        await page.reload();
        await expectDraft(page, "Suggest a recipe");
        await companion.getByRole("button", {name:"Send message"}).click();
        await companion.getByText("Try papas.").waitFor();
        await panel.getByText("Try papas.").waitFor();
        await expectDraft(page, "");
        const full = await page.screenshot();
        const small = await companion.locator(".aa-mark").screenshot();
        // Delay the phone's write until the desktop has saved a competing edit.
        for (const keepMine of [false, true]) {
            const desktopText = keepMine ? "Desktop revision" : "Desktop draft";
            const phoneText = keepMine ? "Phone revision" : "Phone draft";
            let resume;
            const blocked = new Promise(resolve => { resume = resolve; });
            const started = phone.waitForRequest(base+"/api/assistant/draft");
            await phone.route("**/api/assistant/draft", async route => {
                await blocked;
                await route.continue();
            }, {times:1});
            await companion.locator("textarea").fill(phoneText);
            await started;
            await typeDraft(panel, desktopText);
            const name = keepMine ? "replacement.png" : "meal.png";
            await attach(panel, name, keepMine ? small : full);
            expectingConflict = true;
            resume();
            await companion.locator("[data-saved-text]").filter({hasText:desktopText}).waitFor();
            expectingConflict = false;
            await expectPhoto(phone, name, "[data-saved-photo]");
            assert.equal(await companion.locator("textarea").inputValue(), phoneText);
            assert.ok(await companion.getByRole("button", {name:"Send message"}).isDisabled());
            if (screens && keepMine) await companion.screenshot({path:screens+"/conflict.png"});
            await companion.locator(keepMine ? "[data-keep-draft]" : "[data-use-draft]").click();
            await companion.getByText("Draft saved", {exact:true}).waitFor();
            await expectDraft(phone, keepMine ? phoneText : desktopText);
            await expectDraft(page, keepMine ? phoneText : desktopText);
            await expectPhoto(phone, "meal.png");
            await expectPhoto(page, "meal.png");
        }
        await companion.locator("[data-remove-photo]").click();
        await expectPhoto(page, "");
        assert.equal(await panel.locator("textarea").inputValue(), "Phone revision");
        await companion.locator("textarea").fill("");
        await expectDraft(page, "");
        await companion.locator("[data-history]").click();
        await savedClick(companion.locator(".aa-chat").filter({hasText:"Add milk"}));
        await page.evaluate(() => window.assistantPreferences.refresh());
        await panel.getByText(/Cancelled/).waitFor();

        // An incoming chat change must not move a draft to a different conversation.
        await panel.locator("textarea").fill("Unsent draft");
        await companion.locator("[data-history]").click();
        await savedClick(companion.locator(".aa-chat").filter({hasText:"Show me my expired items"}));
        await page.evaluate(() => window.assistantPreferences.refresh());
        assert.ok(await panel.getByText(/Cancelled/).isVisible());
        assert.equal(await panel.locator("textarea").inputValue(), "Unsent draft");
        await panel.locator("textarea").fill("");
        await panel.getByText("Change undone.").waitFor();
        await page.reload();
        await panel.getByText("Change undone.").waitFor();

        // A different account in the same browser starts closed with its own history.
        await page.evaluate(() => {
            localStorage.setItem("ai-pantry.assistant.user-b.open", "no");
            localStorage.setItem("ai-pantry.assistant.user-b.chat", "");
        });
        // Unload the old workspace before replacing its session so deferred
        // history and pantry requests cannot run under the other account.
        const returnURL = page.url();
        await page.goto("about:blank");
        await context.addCookies([{...otherCookie,url:base}]);
        const imported = page.waitForResponse(res => res.url() === base+"/account/preferences"
            && res.request().method() === "POST" && res.request().postDataJSON().changes.assistant_open === false);
        await page.goto(returnURL);
        assert.equal(await panel.getAttribute("data-user"), "user-b");
        assert.ok(await panel.isHidden());
        assert.equal((await (await imported).json()).preferences.assistant_chat, "");
        await savedClick(page.locator(".assistant-shortcut"));
        await panel.locator(".aa-prompts button").first().waitFor();
        await closeAssistant();
        await page.goto("about:blank");
        await context.addCookies([{...cookie,url:base}]);
        await page.goto(returnURL);
        await panel.getByText("Change undone.").waitFor();
        await closeAssistant();
        await page.reload();
        assert.ok(await panel.isHidden());
        assert.equal(await page.locator(".assistant-shortcut").getAttribute("aria-expanded"), "false");
        await page.setViewportSize({width:390,height:844});
        await page.locator("[data-app-mobile-nav-toggle]").click();
        await page.locator("[data-app-mobile-nav-drawer] [data-open-assistant]").click();
        await panel.getByText("Change undone.").waitFor();
        await shot("mobile");
        await savedClick(button("New chat"));
        await panel.getByText("How can I help?").waitFor();
        await shot("mobile-welcome");
        await typeDraft(panel, "Unsent first message");
        await attach(panel, "first.png", full);
        await phone.reload();
        await companion.locator(".aa-prompts button").first().waitFor();
        await expectDraft(phone, "Unsent first message");
        await expectPhoto(phone, "first.png");
        await attach(companion, "second.png", small);
        await expectPhoto(page, "second.png");
        await companion.locator("textarea").fill("");
        await expectDraft(page, "");
        await expectPhoto(page, "second.png");
        assert.ok(await button("Send message").isEnabled());
        if (screens) await shot("synced-photo");
        await button("Send message").click();
        await panel.locator(".aa-question").filter({hasText:"What can you tell me about this photo?"}).waitFor();
        await expectPhoto(page, "");
        await expectPhoto(phone, "");
        // The photo conversation's preference write may still be finishing.
        await savedClick(button("New chat"), changes => changes.assistant_chat === "");
        await panel.locator(".aa-prompts button").first().waitFor();
        await mobile.close();
        await page.reload();
        await panel.locator(".aa-prompts button").first().waitFor();
        await closeAssistant();
        await page.goto(base+"/#aiAssistant");
        await panel.locator(".aa-prompts button").first().waitFor();
        await closeAssistant();
        await page.reload();
        assert.ok(await panel.isHidden());
        console.log(JSON.stringify({errors}));
    } catch(err) {
        if(screens) await page.screenshot({path:screens+"/failure.png"});
        console.error("Assistant error",await panel.locator("[data-error]").textContent({timeout:1000}).catch(()=>""),errors.slice(0,3));
        throw err;
    } finally { await browser.close(); }
})().catch(error=>{ console.error(error);process.exitCode=1; });
