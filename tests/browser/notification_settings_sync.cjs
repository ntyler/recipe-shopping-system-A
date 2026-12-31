const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [], writes = [];
    const open = async (permission, width) => {
        const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: "reduce"});
        page.setDefaultTimeout(20000);
        page.on("pageerror", error => errors.push(error.message));
        await page.context().addCookies([{...cookie, url: base}]);
        await page.addInitScript(permission => {
            window.Notification = {permission, requestPermission() { throw Error("Unexpected permission prompt"); }};
        }, permission);
        await page.route("**/*", route => {
            const req = route.request();
            const {origin, pathname} = new URL(req.url());
            if (origin === "https://www.gstatic.com" && pathname.includes("firebasejs/")) {
                const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                    "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                    "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                    "sendEmailVerification", "signInWithPopup", "GoogleAuthProvider", "signOut"];
                return route.fulfill({contentType:"text/javascript", body:names.map(n =>
                    "export function " + n + "(){return {}}").join("\n")});
            }
            if (origin !== base) return route.fulfill({body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname.startsWith("/account/notifications/")) {
                errors.push("Unexpected device action " + pathname);
                return route.abort();
            }
            if (pathname === "/account/notifications" && req.method() === "POST") writes.push(req.postDataJSON());
            return route.continue();
        });
        await page.goto(base + "/#settingsNotificationsPanel");
        await page.locator("[data-notifications-bound]").waitFor();
        return page;
    };
    const option = (page, name) => page.locator('[data-notification-preference="' + name + '"]');
    const saved = page => page.locator('[data-notifications-bound][aria-busy="false"]').waitFor();
    const refresh = page => page.evaluate(() => window.dispatchEvent(new Event("online")));
    try {
        const desktop = await open("default", 1440);
        const phone = await open("denied", 390);
        await option(desktop, "recipe_import_complete").uncheck();
        await saved(desktop);
        // Save from an older page before it has seen the desktop's change.
        await option(phone, "shopping_list_updated").uncheck();
        await saved(phone);
        assert.equal(await option(phone, "recipe_import_complete").isChecked(), false);
        await refresh(desktop);
        await desktop.locator('[data-notification-preference="shopping_list_updated"]:not(:checked)').waitFor();
        await desktop.locator("[data-push-notifications-disable]").click();
        await saved(desktop);
        await refresh(phone);
        await phone.locator("[data-push-notifications-enable]").click();
        await saved(phone);
        await refresh(desktop);
        await desktop.locator("[data-push-notifications-disable]").waitFor();
        await desktop.locator("[data-push-browser-enable]").waitFor();
        assert.ok(await phone.locator("[data-push-browser-enable]").isHidden());
        assert.match(await phone.locator("[data-browser-permission]").innerText(), /blocked/);
        await phone.reload();
        await phone.locator("[data-notifications-bound]").waitFor();
        assert.equal(await option(phone, "shopping_list_updated").isChecked(), false);
        assert.equal(await option(phone, "recipe_import_complete").isChecked(), false);
        assert.deepEqual(writes, [
            {preferences: {recipe_import_complete: false}}, {preferences: {shopping_list_updated: false}},
            {enabled: false}, {enabled: true},
        ]);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
