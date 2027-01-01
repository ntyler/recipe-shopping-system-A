const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage({
            viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, reducedMotion: "reduce",
        });
        const errors = [];
        const documents = [];
        page.setDefaultTimeout(8000);
        page.on("pageerror", error => errors.push(error.message));
        page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text() + " " + msg.location().url); });
        await page.context().addCookies([{...cookie, url: base}]);
        await page.context().route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin === base && pathname === "/api/jobs/recent") {
                return route.fulfill({json:{ok:true, jobs:[{
                    id:"test-activity", job_type:"upload-generated-pdf", status:"failed",
                    current_step:"Upload failed", error:"Could not connect to storage.",
                    created_at:"2026-12-15T21:00:00Z", finished_at:"2026-12-15T21:00:03Z"
                }]}});
            }
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType: "text/javascript", body: ""});
            if (pathname === "/api/device-status") return route.fulfill({json: {ok: true}});
            if (route.request().resourceType() === "fetch" && ["/terms", "/privacy"].includes(pathname))
                documents.push(pathname);
            return route.continue();
        });
        const workspace = page.locator("#settingsWorkspaceSection");
        const menu = workspace.locator(".settings-workspace-nav");
        const back = workspace.locator("[data-settings-back]");
        const region = page.locator("[data-app-content]");
        const entry = key => menu.locator('[data-settings-section="' + key + '"]');
        const panel = key => workspace.locator('[data-settings-panel="' + key + '"]');
        const frames = () => page.evaluate(() => new Promise(resolve =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
        const expectSection = async key => {
            await panel(key).waitFor();
            await frames();
            assert.equal(await workspace.locator("[data-settings-panel]:visible").count(), 1);
            assert.equal(await entry(key).getAttribute("aria-current"), "page");
            assert.equal(await page.locator("#userAccountSection:visible,[data-app-home-dashboard]:visible").count(), 0);
            const phone = page.viewportSize().width <= 900;
            assert.equal(await menu.isVisible(), !phone);
            assert.equal(await back.isVisible(), phone);
            assert.ok(await region.evaluate(e => e.scrollWidth <= e.clientWidth + 1), key + " overflow");
        };
        const open = async key => {
            await entry(key).click();
            await expectSection(key);
        };
        const returnToMenu = async () => {
            await back.tap();
            await menu.waitFor();
            await frames();
            assert.equal(await workspace.locator("[data-settings-panel]:visible").count(), 0);
        };

        await page.goto(base + "/#settingsWorkspaceSection");
        await menu.waitFor();
        assert.equal(await entry("privacy").count(), 0);
        assert.equal(await panel("privacy").count(), 0);
        assert.equal(await entry("chatgpt_models").count(), 0);
        assert.equal(await panel("profile").isVisible(), false);
        await open("job-activity");
        const jobs = panel("job-activity");
        const job = jobs.locator('[data-job-id="test-activity"]');
        await job.waitFor();
        assert.equal(await page.locator("[data-job-activity-panel]").count(), 1);
        assert.equal(await page.locator("#userAccountSection [data-job-activity-panel]").count(), 0);
        assert.equal(new URL(page.url()).hash, "#jobActivitySection");
        await jobs.locator("[data-job-activity-active-filter]").tap();
        await jobs.getByText("No jobs match the selected filters.").waitFor();
        await jobs.locator("[data-job-activity-active-filter]").tap();
        await job.waitFor();
        await jobs.locator("[data-collapse-toggle]").tap();
        await job.waitFor({state:"hidden"});
        await returnToMenu();
        await open("job-activity");
        await job.waitFor();
        await page.reload();
        await expectSection("job-activity");
        const initialTheme = await page.evaluate(() => window.aiPantryTheme.getPreference());
        for (const [width,theme] of [[320,"light"], [390,"dark"], [1024,"light"], [1440,"dark"]]) {
            await page.setViewportSize({width,height:900});
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode),theme);
            await job.waitFor();
            await frames();
            assert.ok(await jobs.evaluate(el => el.scrollWidth <= el.clientWidth+1), "job panel at " + width);
        }
        const profileItem = async name => {
            await page.locator("[data-profile-menu-trigger]:visible").first().tap();
            const menu = page.locator("#appProfileMenu");
            if (name === "Feedback & Support" && process.env.SETTINGS_CONTACT_QA) {
                await menu.screenshot({path:process.env.SETTINGS_CONTACT_QA+"/settings-support-menu.png"});
            }
            await menu.getByRole("menuitem",{name,exact:true}).tap();
        };
        const updates = page.locator("#whatsNewPage");
        await profileItem("What’s New");
        await updates.waitFor();
        assert.equal(new URL(page.url()).hash, "#whatsNewPage");
        assert.equal(await page.title(), "What’s New · AI Pantry");
        assert.ok(await page.locator("#notificationsPage").isHidden());
        await page.reload();
        await updates.waitFor();
        for (const [width,theme] of [[320,"light"], [390,"dark"], [1440,"dark"]]) {
            await page.setViewportSize({width,height:900});
            await page.evaluate(mode => window.aiPantryTheme.setPreference(mode), theme);
            await frames();
            assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth+1), "updates overflow at " + width);
            if (process.env.SETTINGS_CONTACT_QA) {
                await page.screenshot({path:process.env.SETTINGS_CONTACT_QA+"/settings-updates-"+width+".png"});
            }
            if (width <= 390) {
                const lastLink = updates.getByRole("link",{name:"View Job Activity"});
                await region.evaluate(el => { el.scrollTop = el.scrollHeight; });
                await frames();
                const link = await lastLink.boundingBox();
                const bottom = await page.locator(".app-mobile-bottom-nav:visible").first().boundingBox();
                assert.ok(link.y + link.height <= bottom.y + 1, "updates link obscured at " + width);
                await region.evaluate(el => { el.scrollTop = 0; });
            }
        }
        await updates.getByRole("button",{name:"Discover recipes"}).tap();
        await page.locator("#recipeDiscovery").getByRole("button",{name:"Close discovery"}).tap();
        await updates.getByRole("link",{name:"Open Recipes"}).tap();
        await page.locator("#recipesPage").waitFor();
        // The library becomes visible before its lazy section finishes pushing history.
        await page.waitForURL(url => url.hash === "#recipesPage");
        await page.goBack();
        await updates.waitFor();
        await updates.getByRole("link",{name:"Feedback & Support"}).tap();
        await expectSection("feedback-support");
        await page.goBack();
        await updates.waitFor();
        await updates.getByRole("link",{name:"View Job Activity"}).tap();
        await expectSection("job-activity");
        await profileItem("Feedback & Support");
        await expectSection("feedback-support");
        assert.equal(new URL(page.url()).hash, "#settingsFeedbackPanel");
        await profileItem("Notifications");
        await page.locator("#notificationsPage").waitFor();
        assert.ok(await updates.isHidden());
        assert.equal(new URL(page.url()).hash, "#notificationsPage");
        await page.locator("#notificationsPage .app-notification-action-grid").getByRole("button", {name:/Job Activity/}).click();
        await expectSection("job-activity");
        await page.goto(base + "/#userAccountSection");
        await page.locator("[data-account-menu] summary").click();
        await page.locator("[data-job-activity-open]").click();
        await expectSection("job-activity");
        await jobs.locator("[data-job-activity-active-filter]").click();
        await jobs.getByText("No jobs match the selected filters.").waitFor();
        await page.goto(base + "/#userAccountSection");
        await page.locator("#userAccountSection").waitFor();
        assert.ok(await jobs.isHidden());
        await page.evaluate(() => window.openHomeRecentImport("test-activity"));
        await expectSection("job-activity");
        await job.getByText("Hide Details").waitFor();
        await page.setViewportSize({width:390,height:844});
        await returnToMenu();
        await open("security");
        assert.ok(await panel("security").locator("#accountTwoFactorPanel [data-two-factor-return-form]").isVisible());
        await page.goBack();
        await menu.waitFor();
        await page.goForward();
        await expectSection("security");
        await panel("security").getByText("AI Pantry (local)", {exact:true}).waitFor();
        assert.equal(await page.locator("[data-firebase-change-password]").count(), 0);
        await panel("security").getByRole("button", {name:"Change Password",exact:true}).tap();
        await expectSection("profile");
        const form = panel("profile").locator("#userProfileEditForm");
        assert.ok(await form.locator("input[name=password]").evaluate(e => document.activeElement === e));
        assert.ok(await panel("profile").locator(".settings-panel-action").isHidden());
        assert.ok(await form.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const firstName = await form.locator("input[name=first_name]").boundingBox();
        const lastName = await form.locator("input[name=last_name]").boundingBox();
        assert.ok(lastName.y >= firstName.y + firstName.height, "Profile fields stack on phones");
        await form.locator("input[name=first_name]").fill("Draft");
        await returnToMenu();
        await open("notifications");
        assert.ok(await panel("notifications").locator("#accountPushNotificationsPanel").isVisible());
        await returnToMenu();
        await open("feedback-support");
        await panel("feedback-support").locator("#feedbackSupportSection").waitFor();
        assert.ok(await panel("notifications").isHidden());
        assert.equal(await panel("feedback-support").locator("[data-feedback-support-close]").count(), 0);
        await returnToMenu();
        await open("profile");
        await panel("profile").locator(".settings-panel-action").tap();
        assert.equal(await form.locator("input[name=first_name]").inputValue(), "Draft");
        page.once("dialog", dialog => dialog.accept());
        await form.locator("[data-user-profile-close]").tap();
        await form.waitFor({state: "hidden"});
        assert.notEqual(await form.locator("input[name=first_name]").inputValue(), "Draft");
        await returnToMenu();

        await region.evaluate(e => { e.scrollTop = e.scrollHeight; });
        await frames();
        const position = await region.evaluate(e => e.scrollTop);
        assert.ok(position > 0);
        const row = await entry("danger-zone").boundingBox();
        assert.ok(row.y + row.height < (await page.locator(".app-mobile-bottom-nav").boundingBox()).y);
        await open("danger-zone");
        assert.ok(await panel("danger-zone").locator("#accountDeletePanel form").isVisible());
        assert.equal(await workspace.locator("[data-firebase-account-delete-confirm-form]").count(), 0);
        await returnToMenu();
        assert.ok(Math.abs(await region.evaluate(e => e.scrollTop) - position) <= 1);
        assert.deepEqual(documents, []);
        // The viewport checks previewed themes in this tab without saving an account preference.
        await page.evaluate(theme => window.aiPantryTheme.setPreference(theme), initialTheme);
        const legal = [["terms", "/terms"], ["privacy-policy", "/privacy"]];
        const documentBody = article => article.evaluate(el => {
            const copy = el.cloneNode(true);
            copy.querySelector("h1")?.remove();
            return copy.textContent;
        });
        const sharedStyles = article => article.evaluate(el => {
            const style = selector => getComputedStyle(el.querySelector(selector));
            return {
                dates: style(".public-legal-dates > div").display,
                links: style(".public-legal-toc a").color,
                paragraph: style(".public-legal-section p").lineHeight,
            };
        });
        const panelLayout = reader => reader.evaluate(el => {
            const {x, y, width} = el.getBoundingClientRect();
            const {padding, border, borderRadius, backgroundColor, boxShadow} = getComputedStyle(el);
            return {x, y, width, padding, border, borderRadius, backgroundColor, boxShadow};
        });
        await open("profile");
        const mobileLayout = await panelLayout(panel("profile"));
        await returnToMenu();
        for (const [key, path] of legal) {
            await open(key);
            const reader = panel(key);
            const article = reader.locator("article.public-legal-article");
            await article.waitFor();
            assert.deepEqual(await panelLayout(reader), mobileLayout);
            const title = reader.locator("h1");
            assert.equal(await title.count(), 1);
            assert.equal(await title.innerText(), (await entry(key).textContent()).trim());
            assert.equal(await title.evaluate(el => getComputedStyle(el).fontSize), "22px");
            assert.equal(await title.evaluate(el => getComputedStyle(el).outlineStyle), "none");
            assert.equal(await reader.locator("[data-public-auth-header]").count(), 0);
            const href = page.url();
            assert.equal(new URL(href).hash, "#" + await reader.getAttribute("id"));
            const [published] = await Promise.all([
                page.context().waitForEvent("page"),
                reader.getByRole("link", {name:"Open in new tab"}).click(),
            ]);
            await published.waitForLoadState();
            assert.equal(new URL(published.url()).pathname, path);
            const original = published.locator("article.public-legal-article");
            assert.equal(await original.locator("h1").innerText(), "AI Pantry " + await title.innerText());
            assert.equal(await documentBody(article), await documentBody(original));
            assert.deepEqual(await sharedStyles(article), await sharedStyles(original));
            await published.close();
            const links = article.locator(".public-legal-toc a");
            for (const link of [links.first(), links.last()]) {
                await link.click();
                await frames();
                assert.equal(page.url(), href);
                const target = reader.locator(".public-legal-section h2:focus");
                assert.equal(await target.textContent(), await link.textContent());
                const heading = await target.boundingBox();
                assert.ok(heading.y >= (await region.boundingBox()).y);
                assert.ok(heading.y + heading.height <= (await page.locator(".app-mobile-bottom-nav").boundingBox()).y);
            }
            await returnToMenu();
        }
        await open("terms");
        // Navigating to a legacy bookmark should replace that entry, leaving Terms one step back.
        await page.evaluate(() => { location.hash = "settingsPrivacyPanel"; });
        await expectSection("privacy-policy");
        assert.equal(new URL(page.url()).hash, "#settingsPrivacyPolicyPanel");
        await page.goBack();
        await expectSection("terms");
        await page.goForward();
        await expectSection("privacy-policy");
        assert.equal(new URL(page.url()).hash, "#settingsPrivacyPolicyPanel");
        await returnToMenu();
        assert.deepEqual(documents, ["/terms", "/privacy"]);
        await open("family-members");
        assert.equal(new URL(page.url()).pathname, "/settings/family-members");
        await page.reload();
        await expectSection("family-members");
        await returnToMenu();

        for (const width of [320, 375, 390, 393, 414, 430, 768, 1024, 1440, 1920]) {
            await page.setViewportSize({width, height: 800});
            for (const theme of ["dark", "light"]) {
                await page.evaluate(value => window.aiPantryTheme.setPreference(value), theme);
                await open("security");
                if (width <= 900) await returnToMenu();
                await open("sessions");
                assert.ok(await panel("sessions").locator("[data-firebase-sign-out-form]").isVisible());
                if (width <= 900) await returnToMenu();
                else assert.ok((await menu.boundingBox()).x < (await panel("sessions").boundingBox()).x);
            }
        }
        // A different query forces a fresh document load, not just a hash change.
        documents.length = 0;
        await page.goto(base + "/?source=bookmark#settingsPrivacyPanel");
        await expectSection("privacy-policy");
        await panel("privacy-policy").locator("article.public-legal-article").waitFor();
        assert.equal(page.url(), base + "/?source=bookmark#settingsPrivacyPolicyPanel");
        assert.deepEqual(documents, ["/privacy"]);
        await page.goto(base + "/?source=bookmark#settingsTermsPanel");
        await expectSection("terms");
        await open("profile");
        const desktopLayout = await panelLayout(panel("profile"));
        const editProfile = await panel("profile").getByRole("button", {name:"Edit Profile"}).boundingBox();
        const description = await panel("profile").locator(".settings-panel-header p").boundingBox();
        assert.ok(editProfile.width < desktopLayout.width / 2, "Edit Profile stays compact");
        assert.ok(editProfile.x > description.x + description.width, "Profile actions leave room for the heading");
        for (const [key] of legal) {
            await open(key);
            const reader = panel(key);
            await reader.locator("article.public-legal-article").waitFor();
            assert.deepEqual(await panelLayout(reader), desktopLayout);
            const title = reader.locator("h1");
            assert.equal(await title.evaluate(el => getComputedStyle(el).fontSize), "28px");
            assert.equal(await title.evaluate(el => getComputedStyle(el).outlineStyle), "none");
            const heading = await title.boundingBox();
            const action = await reader.getByRole("link", {name:"Open in new tab"}).boundingBox();
            assert.ok(heading.x + heading.width < action.x);
            assert.ok(Math.abs(heading.y + heading.height / 2 - action.y - action.height / 2) < 1);
        }
        await page.goBack();
        await expectSection("terms");
        await page.goForward();
        await expectSection("privacy-policy");
        assert.deepEqual(documents, ["/privacy", "/terms"]);
        await entry("terms").press("Enter");
        await expectSection("terms");
        assert.ok(await panel("terms").locator("h1").evaluate(el =>
            el.matches(":focus-visible") && getComputedStyle(el).outlineStyle !== "none"));
        await page.keyboard.press("Tab");
        assert.ok(await panel("terms").locator(".settings-document-link:focus-visible").isVisible());
        await page.goto(base + "/?account_panel=two_factor#accountTwoFactorPanel");
        await expectSection("security");
        await open("notifications");
        assert.equal(new URL(page.url()).search, "");
        await page.reload();
        await expectSection("notifications");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
