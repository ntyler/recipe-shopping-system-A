const { chromium } = require(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const options = JSON.parse(fs.readFileSync(0, "utf8"));
(async () => {
    const base = process.argv[2], errors = [];
    const browser = await chromium.launch({ channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome" });
    try {
        const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, colorScheme: "light", reducedMotion: "reduce" });
        page.setDefaultTimeout(5000);
        page.on("pageerror", e => errors.push(e.message));
        page.on("console", m => { if (["warning", "error"].includes(m.type())) errors.push(m.text().slice(0,140)); });
        await page.route("**/*", route => {
            const {origin, pathname} = new URL(route.request().url());
            // Leave the application's panel event handlers intact. Block all external SDK traffic.
            if (origin === "https://www.gstatic.com" && pathname.includes("firebasejs/")) {
                const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                    "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                    "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                    "sendEmailVerification", "signInWithPopup", "GoogleAuthProvider", "signOut"];
                return route.fulfill({contentType:"text/javascript", body:names.map(n=>"export function "+n+"(){return {}}").join("\n")});
            }
            if (origin !== base) return route.fulfill({status:200,body:""});
            if (pathname === "/account/preferences") return route.continue();
            if (pathname === "/api/device-status" || route.request().method() !== "GET") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        const profile = page.locator("#userAccountSection");
        const capture = async name => {
            if (!options.screens) return;
            fs.mkdirSync(options.screens, {recursive:true});
            await page.screenshot({path:options.screens+"/profile-"+name+".png",animations:"disabled"});
        };
        await page.goto(base + "/profile-test");
        await profile.locator(".user-account-profile").waitFor();
        // The external Firebase client is offline. Simulate its signed-in indicator.
        const showBadge = () => profile.locator("[data-firebase-connected-indicator]").evaluate(el => { el.hidden = false; });
        await showBadge();
        const set = theme => page.evaluate(value => window.aiPantryTheme.setPreference(value),theme);
        // Check the rendered foreground and background colors.
        const check = async selector => {
            const root = page.locator(selector).first();
            await root.waitFor();
            const issues = await root.evaluate(container => {
                const ctx = document.createElement("canvas").getContext("2d", {willReadFrequently:true});
                function luminance(color) {
                    ctx.clearRect(0, 0, 1, 1);
                    ctx.fillStyle = color;
                    ctx.fillRect(0, 0, 1, 1);
                    const [r, g, b] = [...ctx.getImageData(0, 0, 1, 1).data].map(v =>
                        v <= 10 ? v / 3294.6 : ((v / 255 + 0.055) / 1.055) ** 2.4);
                    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
                }
                function backgrounds(el) {
                    for (let node = el; node; node = node.parentElement) {
                        const style = getComputedStyle(node);
                        if (style.backgroundColor !== "rgba(0, 0, 0, 0)") return [style.backgroundColor];
                    }
                    return ["white"];
                }
                const results = [];
                for (const el of [container, ...container.querySelectorAll("*")]) {
                    if (!el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true}) ||
                        el.closest('[hidden], [aria-hidden="true"], :disabled, [aria-disabled="true"]')) continue;
                    const style = getComputedStyle(el);
                    function verify(label, color, surfaces, minimum) {
                        for (const surface of surfaces) {
                            const a = luminance(color), b = luminance(surface);
                            const ratio = (Math.max(a,b) + 0.05) / (Math.min(a,b) + 0.05);
                            if (ratio < minimum)
                                results.push([label.slice(0, 36), ratio.toFixed(2), color, surface]);
                        }
                    }
                    if (el.matches('input:not([type=checkbox], [type=radio], [type=file], [type=hidden])') && el.value)
                        verify("value " + el.name, style.color, backgrounds(el), 4.5);
                    const text = [...el.childNodes].filter(n => n.nodeType === Node.TEXT_NODE)
                        .map(n => n.textContent.trim()).join("");
                    if (text) verify(text, style.color, backgrounds(el), 4.5);
                    if (el.matches(".app-profile-overview button"))
                        verify("border " + el.textContent.trim(), style.borderColor, backgrounds(el.parentElement), 3);
                }
                return results;
            });
            if (issues.length) errors.push({selector, theme:await resolved(), issues});
        };
        const resolved = () => page.evaluate(() => document.documentElement.dataset.appResolvedTheme);
        const click = selector => page.locator(selector).first().click();
        const inspect = async selector => {
            for (const mode of ["dark", "light"]) {
                await set(mode);
                await check(selector);
            }
        };
        const overview = ".app-profile-overview";
        assert.match(await profile.innerText(), /Alex Morgan/);
        const shares = await profile.locator(".app-profile-usage-list > div").evaluateAll(rows =>
            rows.map(row => parseFloat(getComputedStyle(row).getPropertyValue("--share"))));
        assert.deepEqual(shares, [50, 25, 25, 0]);
        for (const [width, height, name] of [[1600,1000,"desktop"], [820,1024,"tablet"],
                                             [390,844,"mobile"], [320,700,"small"]]) {
            await page.setViewportSize({width,height});
            for (const mode of ["dark","light"]) {
                await set(mode);
                assert.equal(await resolved(), mode);
                await check("#userAccountSection");
                assert.equal(await profile.locator(".app-profile-action-grid").count(), 0);
                assert.ok(await profile.locator(".profile-settings-link").isVisible());
                assert.ok(await profile.evaluate(el => el.scrollWidth <= el.clientWidth + 1), name + " overflow");
                if (options.screens) {
                    if (width < 1000) await page.setViewportSize({width, height:width < 540 ? 1980 : 1440});
                    await capture(name + "-" + mode);
                    await page.setViewportSize({width,height});
                }
            }
        }
        await click(".user-account-menu summary");
        const menu = page.locator(".user-account-menu-panel");
        const rect = await menu.boundingBox();
        assert.ok(rect.x >= 0 && rect.x + rect.width <= 320, JSON.stringify(rect));
        await click(".user-account-menu summary");

        await page.setViewportSize({width:390,height:844});
        await click(".user-firebase-info-btn");
        await inspect("#firebaseAuthInfoPopover");
        const popover = await page.locator("#firebaseAuthInfoPopover").boundingBox();
        assert.ok(popover.x >= 0 && popover.x + popover.width <= 390);
        await page.keyboard.press("Escape");
        await page.setViewportSize({width:1600,height:1000});
        await set("system");
        for (const colorScheme of ["dark", "light"]) {
            await page.emulateMedia({colorScheme});
            await page.waitForFunction(mode => document.documentElement.dataset.appResolvedTheme === mode, colorScheme);
            await check(overview);
        }
        const settings = profile.locator(overview + " .profile-settings-link");
        await profile.locator(".app-profile-cost-card button").focus();
        await page.keyboard.press("Tab");
        assert.ok(await settings.evaluate(el => el === document.activeElement && getComputedStyle(el).outlineStyle !== "none"));
        await inspect(overview);
        await settings.hover();
        await inspect(overview);
        await click(".user-firebase-info-btn");
        await inspect("#firebaseAuthInfoPopover");
        await click("[data-firebase-auth-learn-more]");
        await inspect(".user-firebase-info-modal");
        await page.keyboard.press("Escape");
        await click(".user-account-menu summary");
        await inspect(".user-account-menu-panel");
        await click(".user-account-menu-panel button");
        await inspect("#userProfileEditForm");
        await page.goBack();
        await click(overview + " .app-profile-cost-card button");
        await inspect("#accountUsageDashboardPanel");
        for (const [key, panel] of [
            ["security", "#accountTwoFactorPanel"],
            ["notifications", "#accountPushNotificationsPanel"],
            ["feedback-support", "#feedbackSupportSection"],
            ["danger-zone", "#accountDeletePanel"],
            ["sessions", "#settingsSessionsPanel"],
        ]) {
            await click('#settingsWorkspaceSection [data-settings-section="' + key + '"]');
            await inspect(panel);
        }
        await page.goto(base + "/#settingsDisplayPanel");
        await inspect("#settingsDisplayPanel");
        await click('.settings-appearance-option:has(input[value="dark"])');
        await page.locator('[data-app-theme-choice][value="dark"]:enabled:checked').waitFor({state:"attached"});
        await page.goto(base + "/#userAccountSection");
        await page.reload();
        await profile.waitFor();
        assert.equal(await resolved(), "dark");
        await check(overview);
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(error => {console.error(error);process.exitCode=1;});
