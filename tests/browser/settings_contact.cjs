const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {cookies, screens} = JSON.parse(fs.readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], posts = [];
    let flashes = 0, failSave = false;
    const page = await browser.newPage({viewport: {width: 1440, height: 1080}, reducedMotion:"reduce"});
    page.setDefaultTimeout(8000);
    if (screens) page.setDefaultNavigationTimeout(30000);
    page.on("response", res => {
        if (res.status() >= 400) errors.push(res.status() + " " + new URL(res.url()).pathname);
    });
    page.on("pageerror", e => errors.push(e.message));
    page.on("console", msg => {
        if (["error", "warning"].includes(msg.type())) errors.push(msg.text().slice(0, 200));
    });
    await page.addInitScript(() => {
        if (location.href === "about:blank") return;
        window.homeFlashes = 0;
        window.open = url => { window.subscriptionUrl = url; };
        window.prompts = 0;
        window.Notification = {
            permission: "default",
            async requestPermission() { window.prompts++; return this.permission = "granted"; }
        };
        const registration = {pushManager: {
            async getSubscription() { return this.saved; },
            async subscribe() { return this.saved = {endpoint:"https://example.invalid/test"}; },
        }};
        navigator.serviceWorker.getRegistration = async () => registration;
        navigator.serviceWorker.register = async () => registration;
        const observe = () => {
            if (document.querySelector("[data-app-home-dashboard]")?.getClientRects().length) window.homeFlashes++;
            requestAnimationFrame(observe);
        };
        requestAnimationFrame(observe);
    });
    await page.route("**/*", async route => {
        const req = route.request();
        const {origin, pathname} = new URL(req.url());
        if (origin === "https://www.gstatic.com" && pathname.includes("firebasejs/")) {
            const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                "sendEmailVerification", "signInWithPopup", "GoogleAuthProvider", "signOut"];
            return route.fulfill({contentType:"text/javascript", body:names.map(n=>"export function "+n+"(){return {}}").join("\n")});
        }
        if (origin !== base) return route.fulfill({body:""});
        // Reuse the real scripts and styles without hundreds of loopback requests on each reload.
        if (/^\/static\/(?:js|css)\/[\w.-]+\.(?:js|css)$/.test(pathname)) {
            const file = path.join(__dirname, "../../PushShoppingList", pathname);
            if (fs.existsSync(file)) return route.fulfill({path:file});
        }
        if (pathname === "/api/device-status") return route.fulfill({json: {ok:true}});
        if (req.method() === "POST") {
            posts.push(pathname);
            if (pathname === "/account/notifications/test")
                return route.fulfill({json: {success:true}});
            if (pathname === "/account/notifications/device-subscribe") {
                assert.equal(req.postDataJSON().device_type, "browser");
                return route.fulfill({json: {success:true, deep_link:"ntfy://subscribe/test-only", history_url:"https://example.invalid/subscription"}});
            }
            if (pathname === "/account/notifications" && failSave)
                return route.fulfill({json: {success:false, errors:["Could not save preferences."]}});
            if (pathname !== "/account/notifications" && pathname !== "/account/preferences" &&
                    pathname !== "/api/notifications" && !pathname.startsWith("/feedback/"))
                return route.fulfill({json:{success:true}});
        }
        return route.continue();
    });
    const account = async key => {
        // Stop the previous user's background requests before switching the session cookie.
        if (page.url() !== "about:blank") await page.goto("about:blank");
        await page.context().addCookies([{...cookies[key], url:base}]);
    };
    const nav = key => page.locator('[data-settings-nav-button][data-settings-section="'+key+'"]');
    const notifications = page.locator("#settingsNotificationsPanel");
    const feedback = page.locator("#settingsFeedbackPanel");
    const supportNav = page.locator('[data-app-sidebar] [data-app-nav-action="feedback-support"]');
    const frame = () => page.evaluate(() => new Promise(resolve =>
        requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const verify = async panel => {
        await panel.waitFor();
        await frame();
        assert.equal(await page.locator("[data-settings-panel]:visible").count(), 1);
        assert.equal(await nav(await panel.getAttribute("data-settings-panel")).getAttribute("aria-current"), "page");
        assert.equal(await page.title(), (await panel.locator(".settings-panel-header h3").innerText())+" · AI Pantry");
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay,[data-app-home-dashboard]:visible").count(), 0);
        assert.ok(await page.locator("[data-app-content]").evaluate(e => e.scrollWidth <= e.clientWidth + 1));
        assert.ok(await panel.evaluate(e => e.scrollWidth <= e.clientWidth + 1));
        if (panel === feedback) {
            assert.equal(await supportNav.getAttribute("aria-current"), "page");
            const overflow = await panel.evaluate(root => Array.from(root.querySelectorAll(
                ".desk-nav,.desk-filters,.desk-scopes,.desk-row,.desk-preview,.desk-queue-tools,.desk-tools,.intake-cards"
            )).filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className));
            assert.deepEqual(overflow, [], "Ticket controls at " + page.viewportSize().width);
        }
    };
    const visit = async (hash, panel) => {
        flashes += await page.evaluate(() => window.homeFlashes || 0);
        await page.goto(base + "/#" + hash);
        await verify(panel);
    };
    const switchTo = async key => {
        if (page.viewportSize().width <= 900) await page.locator("[data-settings-back]").click();
        await nav(key).click();
        await verify(key === "notifications" ? notifications : feedback);
    };
    const snap = async (name, target = page) => {
        if (!screens) return;
        await page.mouse.move(1,1);
        await target.screenshot({path: screens+"/settings-"+name+".png", animations:"disabled"});
    };
    try {
        await account("user-a");
        await page.goto(base + "/#notificationsPage");
        await page.locator("[data-notifications-bound]").waitFor({state:"attached"});
        await page.getByRole("button", {name:"Push Settings", exact:true}).click();
        await verify(notifications);
        assert.equal(await page.locator("#noticePreferences").isVisible(), false);
        assert.equal(await page.evaluate(() => window.prompts), 0);
        await visit("settingsCommunicationsPanel", notifications);
        assert.equal(new URL(page.url()).hash, "#settingsNotificationsPanel");
        await page.locator("[data-notifications-bound]").waitFor();
        assert.equal(await notifications.locator(".notification-options [data-notification-preference]").count(), 8);
        assert.ok(await notifications.locator('[data-notification-preference="all_notifications"]').isChecked());
        assert.ok(!await notifications.locator('[data-notification-preference="pantry_keep_history"]').isChecked());
        assert.equal(await notifications.locator("[data-notification-device]").count(), 3);
        assert.ok(await notifications.locator("[data-push-notifications-enable]").isHidden());
        assert.ok(await notifications.locator("[data-push-advanced-settings] code").isHidden());
        await supportNav.click();
        await verify(feedback);
        assert.equal(new URL(page.url()).hash, "#settingsFeedbackPanel");
        assert.equal(await feedback.locator('[data-feedback-ticket]').count(), 2);
        await feedback.locator("[data-desk-tab=admin]").click();
        await feedback.getByText("Ticket preferences saved to your account.", {exact:true}).waitFor();
        const previewRow = feedback.locator("[data-desk-list=admin] [data-feedback-ticket]");
        assert.ok(await previewRow.locator(".desk-unread").isVisible(), "Submitting from My Tickets alerts the admin queue");
        await previewRow.locator(".desk-preview summary").click();
        assert.ok(await previewRow.locator(".desk-preview p").isVisible());
        assert.ok(await previewRow.locator(".desk-unread").isVisible(), "Previewing a ticket must leave it unread");
        await feedback.locator("[data-desk-tab=mine]").click();
        await feedback.getByText("Ticket preferences saved to your account.", {exact:true}).waitFor();
        assert.deepEqual(await feedback.evaluate(el => {
            const ids = Array.from(el.querySelectorAll("[id]"), node => node.id);
            return ids.filter((id, i) => ids.indexOf(id) !== i);
        }), []);
        await page.goBack();
        await verify(notifications);
        await page.goForward();
        await verify(feedback);
        await page.reload();
        await verify(feedback);
        await page.locator('[data-shop="cart"]').click();
        await page.locator("#shopCart").waitFor();
        await verify(feedback);
        await snap("support-with-cart");
        await page.locator('[data-shop="cart"]').click();
        await page.locator("#shopCart").waitFor({state:"hidden"});
        for (const width of [1440, 1920, 1024, 768, 430, 390, 375, 320]) {
            const height = width <= 430 ? 844 : 1080;
            await page.setViewportSize({width, height});
            for (const theme of ["dark","light"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                for (const key of ["notifications","feedback-support"]) {
                    await switchTo(key);
                    if ([390,1440].includes(width) || (key === "feedback-support" && width === 320)) await snap(key+"-"+width+"-"+theme);
                    if (key === "feedback-support" && width === 320 && theme === "dark") {
                        const ticket = feedback.locator("[data-desk-list=mine] .desk-row:visible").first();
                        const preview = ticket.locator(".desk-preview summary");
                        await preview.press("Enter");
                        await ticket.locator(".desk-preview p").waitFor();
                        await verify(feedback);
                        const left = await preview.boundingBox();
                        const right = await ticket.locator("[data-view-ticket]").boundingBox();
                        assert.ok(left.x + left.width <= right.x, "Ticket actions must not overlap");
                        await preview.press("Enter");
                        assert.ok(await ticket.locator(".desk-preview p").isHidden());
                    }
                    const last = key === "notifications" ? notifications.locator("[data-push-advanced-settings] summary") :
                        feedback.locator("[data-feedback-ticket]:visible").last();
                    await last.evaluate(e => e.scrollIntoView({block:"center",behavior:"instant"}));
                    await frame();
                    const box = await last.boundingBox();
                    const bar = page.locator(".app-mobile-bottom-nav:visible").first();
                    const bottom = await bar.count() ? await bar.boundingBox() : null;
                    if (width === 390 && theme === "dark") await snap(key+"-bottom-390-dark");
                    assert.ok(box.y + box.height <= (bottom?.y || height) + 1, key+" covered at "+width);
                }
            }
        }
        // Only the two deliberate ticket tab selections should have saved anything.
        assert.deepEqual(posts, ["/account/preferences", "/account/preferences"]);
        assert.equal(await page.evaluate(() => window.prompts), 0);
        await visit("admin-feedback-FB-1001", feedback);
        await feedback.locator("#admin-feedback-FB-1001").waitFor();
        await verify(feedback);
        await feedback.locator("[data-back]").click();
        assert.ok(await feedback.locator("[data-desk-list=admin]").isVisible());
        await visit("feedback-FB-1001", feedback);
        await feedback.locator("#feedback-FB-1001").waitFor();
        await verify(feedback);
        await visit("accountPushNotificationsPanel", notifications);
        await notifications.locator("[data-push-advanced-settings] summary").click();
        assert.ok(await notifications.locator("[data-push-notification-topic]").isVisible());
        await verify(notifications);
        await notifications.locator("[data-push-advanced-settings] summary").click();
        await page.evaluate(() => {
            window.Notification.permission = "denied";
            window.dispatchEvent(new Event("focus"));
        });
        await notifications.getByText(/blocked in this browser/).waitFor();
        assert.ok(await notifications.locator("[data-push-browser-enable]").isHidden());
        await page.evaluate(() => {
            window.Notification.permission = "default";
            window.dispatchEvent(new Event("focus"));
        });
        await notifications.locator("[data-push-device-subscribe]").click();
        await notifications.getByText("Finish subscribing on your device.").waitFor();
        assert.equal(await page.evaluate(() => window.subscriptionUrl), "https://example.invalid/subscription");
        await notifications.locator("[data-push-browser-enable]").click();
        await notifications.getByText("Browser notifications connected.").waitFor();
        assert.equal(await page.evaluate(() => window.prompts), 1);
        assert.ok(await notifications.locator("[data-push-browser-enable]").isHidden());
        assert.equal(await notifications.locator('[data-notification-device="browser"] [data-notification-device-status]').innerText(), "Connected");
        const first = notifications.locator('[data-notification-preference="recipe_import_complete"]');
        failSave = true;
        await first.uncheck();
        await notifications.getByText("Could not save preferences.").waitFor();
        assert.ok(await first.isChecked());
        failSave = false;
        await first.uncheck();
        await notifications.locator('[data-notification-preference="recipe_pdf_generated"]').uncheck();
        await notifications.getByText("Notification settings saved.").waitFor();
        await notifications.locator("[data-push-notifications-test]").click();
        await notifications.getByText("Notification sent successfully").waitFor();
        await verify(notifications);
        await notifications.locator("[data-push-notifications-disable]").click();
        await notifications.locator("[data-push-notifications-enable]").waitFor();
        assert.ok(await notifications.locator("[data-push-notifications-test]").isDisabled());
        await notifications.locator("[data-push-notifications-enable]").click();
        await notifications.locator("[data-push-notifications-disable]").waitFor();
        assert.equal(await page.evaluate(() => window.prompts), 1);
        assert.equal(posts.filter(p => p === "/account/notifications").length, 5);
        await page.reload();
        await verify(notifications);
        assert.ok(!await first.isChecked());

        await account("user-b");
        await page.goto(base + "/?test=member#feedbackSupportSection");
        await verify(feedback);
        assert.equal(await feedback.locator(".admin-feedback-section,[data-feedback-ticket]").count(), 0);
        await feedback.locator(".feedback-empty").waitFor();
        await snap("support-empty");
        await feedback.locator("[data-desk-tab=new]").click();
        const form = feedback.locator("#feedbackForm");
        await require("./feedback_intake.cjs")({page,feedback,form,verify:()=>verify(feedback),snap});
        await form.locator("[type=submit]").click();
        assert.equal(await form.evaluate(f => f.checkValidity()), false);
        assert.equal(await form.locator("[aria-invalid=true]").count(), 4);
        await form.locator("[name=subject]").fill("Shopping list quantities");
        await form.locator("[name=description]").fill("The quantities changed after I refreshed my list. I attached both views and the item details.");
        await form.locator("[name=list_name]").fill("Weekly groceries");
        await form.locator("[name=ingredient]").fill("Milk");
        await form.locator("[name=scope]").selectOption("My household");
        await form.locator("[name=effect]").selectOption({index:2});
        assert.match(await form.locator("[data-percent]").innerText(), /100%/);
        await snap("intake-form", form);
        const files = form.locator("[name=attachment]");
        const list = form.locator("[data-files] .feedback-file");
        const notice = form.locator(".feedback-file-error");
        const textFile = {name:"example.txt",mimeType:"text/plain",buffer:Buffer.from("Example")};
        const image = {name:"feedback.png", mimeType:"image/png",buffer:await form.screenshot()};
        const receipt = {name:"review.png", mimeType:"image/png",buffer:await form.locator(".feedback-form-grid").screenshot()};
        const count = async n => form.locator("[data-count]").getByText(new RegExp("^"+n+" of 10")).waitFor();
        await require("./feedback_reads.cjs")({page,form,image,textFile,verify:()=>verify(feedback),snap});
        await files.setInputFiles([textFile, {...textFile, name:"blocked.exe"}, {...textFile, name:"empty.txt",buffer:Buffer.alloc(0)}]);
        await count(1);
        await list.filter({hasText:"blocked.exe"}).getByText(/Unsupported/).waitFor();
        await list.filter({hasText:"empty.txt"}).getByText(/No data/).waitFor();
        assert.ok(await form.locator("[type=submit]").isDisabled());
        await files.setInputFiles([image, {...textFile, name:"copy.txt"}]);
        await count(2);
        await list.getByText(/Already attached as example.txt/).waitFor();
        await form.locator("[data-clear]").click();
        await count(0);
        await files.setInputFiles({...textFile,name:"wrong.png"});
        await list.getByText(/does not match/).waitFor();
        await form.locator("[data-clear]").click();
        await files.evaluate(input => {
            const data = new DataTransfer();
            const mb = new Uint8Array(1024*1024);
            data.items.add(new File([new Uint8Array(10*mb.length + 1)], "too-big.txt"));
            for (let i=0; i<6; i++) {
                data.items.add(new File([String(i), ...Array(9).fill(mb)], "large-"+i+".txt"));
            }
            input.files = data.files;
            input.dispatchEvent(new Event("change"));
        });
        await list.getByText(/10 MB limit/).waitFor();
        await list.getByText(/50 MB combined/).waitFor();
        await count(5);
        await form.locator("[data-clear]").click();
        await count(0);
        await files.setInputFiles(Array.from({length:11},(_,i)=>({...textFile,name:i+".txt",buffer:Buffer.from(String(i))})));
        await count(10);
        await list.getByText(/up to 10/).waitFor();
        await form.getByRole("button",{name:"Remove 0.txt",exact:true}).click();
        await form.getByRole("button",{name:"Retry 10.txt",exact:true}).click();
        await count(10);
        assert.ok(await form.locator("[type=submit]").isEnabled());
        await form.locator("[data-clear]").click();
        await files.setInputFiles([textFile,image]);
        await count(2);
        await form.locator(".feedback-drop").evaluate((el) => {
            const dataTransfer = new DataTransfer();
            dataTransfer.items.add(new File(["list"], "list.csv", {type:"text/csv"}));
            el.dispatchEvent(new DragEvent("drop", {dataTransfer,bubbles:true,cancelable:true}));
        });
        await count(3);
        await form.locator("[name=description]").evaluate((el, encoded) => {
            const clipboardData = new DataTransfer();
            clipboardData.items.add(new File([Uint8Array.from(atob(encoded), c => c.charCodeAt(0))], "review.png", {type:"image/png"}));
            el.dispatchEvent(new ClipboardEvent("paste",{clipboardData,bubbles:true,cancelable:true}));
        }, receipt.buffer.toString("base64"));
        await count(4);
        await form.getByRole("button",{name:"Remove list.csv"}).click();
        await count(3);
        const preview = page.locator("#feedbackImageViewer");
        const enlarge = form.getByRole("button",{name:"Enlarge feedback.png"});
        await enlarge.click();
        await preview.getByText("1 of 2").waitFor();
        await page.keyboard.press("ArrowRight");
        await preview.getByText("2 of 2").waitFor();
        await page.keyboard.press("Escape");
        assert.ok(await enlarge.evaluate(el => el === document.activeElement));
        for (const width of [1920,390,320,1440]) {
            await page.setViewportSize({width,height:width < 450 ? 844 : width === 1920 ? 1032 : 1080});
            for (const theme of ["light","dark"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                if (width > 900) {
                    await page.locator("[data-app-content]").evaluate(el => el.scrollTop = 0);
                } else {
                    await form.locator("[type=submit]").evaluate(el => el.scrollIntoView({block:"end",behavior:"instant"}));
                }
                await verify(feedback);
                assert.equal(await form.locator("[data-pick=camera]").isVisible(),width < 450);
                if (width !== 320) await snap("uploads-"+width+"-"+theme);
            }
        }
        await page.setViewportSize({width:390,height:844});
        for (const selector of ["photos","camera"]) {
            const choose = page.waitForEvent("filechooser");
            await form.locator("[data-pick="+selector+"]").click();
            const picker = await choose;
            assert.equal(picker.isMultiple(), selector === "photos");
            await picker.setFiles({name:"mobile.png",mimeType:"image/png",buffer:await form.screenshot()});
            await count(4);
            await form.getByRole("button",{name:"Remove mobile.png"}).click();
        }
        await enlarge.click();
        await preview.locator("img").evaluate(img => {
            const touch = clientX => new Touch({identifier:1,target:img,clientX,clientY:75});
            img.dispatchEvent(new TouchEvent("touchstart",{touches:[touch(250)]}));
            img.dispatchEvent(new TouchEvent("touchend",{changedTouches:[touch(20)]}));
        });
        await preview.getByText("2 of 2").waitFor();
        await snap("upload-viewer-mobile");
        await preview.locator("[data-close]").click();
        await page.setViewportSize({width:1440,height:1080});
        await form.getByRole("button",{name:"Remove review.png"}).click();
        await count(2);
        await form.locator("[data-change]").last().click();
        await feedback.locator('[data-category-card="Feature Request"]').click();
        assert.equal(await form.locator("[data-assessment]").isVisible(),false);
        assert.equal(await form.evaluate(f=>new FormData(f).has("scope")),false);
        await form.locator("[data-change]").last().click();
        await feedback.locator('[data-category-card="Shopping List Issue"]').click();
        await count(2);
        assert.match(await form.locator("[data-attachment-summary]").innerText(), /2 files/);
        assert.equal(await form.locator("[name=list_name]").inputValue(),"Weekly groceries");
        await switchTo("notifications");
        await page.goBack();
        await verify(feedback);
        assert.equal(await form.locator("[name=subject]").inputValue(), "Shopping list quantities");
        await count(2);
        assert.equal(await list.first().locator("b").innerText(), "example.txt");
        await page.route("**/feedback/submit", route => route.fulfill({json:{ok:false,errors:["Please retry."]}}),{times:1});
        await form.locator("[type=submit]").click();
        await notice.getByText("Please retry.").waitFor();
        await count(2);
        assert.equal(await form.locator("[name=subject]").inputValue(), "Shopping list quantities");
        flashes += await page.evaluate(() => window.homeFlashes);
        await form.evaluate(f => {f.requestSubmit(f.querySelector("[type=submit]")); f.requestSubmit();});
        await feedback.locator("[data-confirmation]").waitFor();
        assert.equal(await feedback.locator("[data-saved-id]").innerText(),"RSL-FB-1002");
        assert.equal(await feedback.locator("[data-saved-category]").innerText(),"Shopping Lists");
        await snap("intake-confirmation",feedback.locator("[data-confirmation]"));
        assert.equal(await feedback.locator("[data-desk-list=mine] [data-ticket=FB-1002]").count(),1);
        await feedback.locator("[data-open-saved]").click();
        await page.locator("#feedback-FB-1002").waitFor();
        await verify(feedback);
        await feedback.getByRole("heading",{name:"Shopping list quantities"}).waitFor();
        assert.equal(posts.filter(p => p === "/feedback/submit").length, 1);
        const ticket = page.locator("#feedback-FB-1002");
        await ticket.locator("[data-back]").click();
        await snap("customer-tickets");
        await page.locator("[data-desk-list=mine] [data-feedback-ticket]").click();
        await ticket.locator(".feedback-saved .feedback-thumbnail").click();
        await preview.getByText("1 of 1").waitFor();
        await page.waitForFunction(() => document.querySelector("#feedbackImageViewer img").naturalWidth > 0);
        await preview.locator("[data-close]").click();
        const download = page.waitForEvent("download");
        await ticket.getByLabel("Download example.txt").click();
        assert.equal((await download).suggestedFilename(), "example.txt");
        const reply = async (target, field, text) => {
            await target.locator("[name="+field+"]").fill(text);
            await target.locator("input[name][type=file]").setInputFiles([textFile, image, receipt]);
            await target.getByText(/^3 of 10/).waitFor();
            const done = page.waitForResponse(res=>res.url().includes("/thread?view="));
            await target.locator("[type=submit]").click();
            await done;
            await verify(feedback);
            await feedback.getByText(text,{exact:true}).first().waitFor();
        };
        await reply(ticket.locator("[data-compose=reply]"),"commentText","Follow-up details");
        await account("user-a");
        await page.goto(base+"/?test=admin#admin-feedback-FB-1002");
        const admin = page.locator("#admin-feedback-FB-1002");
        await admin.locator("[data-kind=reply] .feedback-saved").last().waitFor();
        await admin.getByText("Reported Issue",{exact:true}).click();
        await admin.getByText("Weekly groceries",{exact:true}).waitFor();
        await admin.getByText("Impact & Severity",{exact:true}).click();
        await admin.getByText("My household",{exact:true}).waitFor();
        await snap("intake-admin",admin.locator(".desk-fold").filter({hasText:"Impact & Severity"}));
        await reply(admin.locator("[data-compose=reply]"),"support_comment","Thanks for the screenshots");
        await require("./feedback_tickets.cjs")({page,feedback,verify:()=>verify(feedback),snap,textFile});
        await account("user-b");
        await page.goto(base+"/?test=returned#feedback-FB-1002");
        await ticket.locator("[data-role=support] .feedback-saved").waitFor();
        assert.equal(await ticket.locator(".feedback-saved .feedback-file").count(),8);
        await ticket.locator(".desk-log").evaluate(el=>el.scrollIntoView({block:"center"}));
        await verify(feedback);
        await snap("upload-thread");
        for (const width of [390,320]) {
            await page.setViewportSize({width,height:844});
            await ticket.locator("[data-compose] [type=submit]").evaluate(el=>el.scrollIntoView({block:"end",behavior:"instant"}));
            await verify(feedback);
            assert.equal(await ticket.locator("[data-role=support] .feedback-file").count(), 3);
            if (width === 390) await snap("upload-thread-mobile");
        }
        flashes += await page.evaluate(() => window.homeFlashes);
        console.log(JSON.stringify({errors,flashes}));
    } catch (e) {
        await snap("failure");
        console.error(e, page.url(), errors, posts);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
