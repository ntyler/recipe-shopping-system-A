const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const base = process.argv[2];
const { screens } = JSON.parse(fs.readFileSync(0, "utf8"));
const sdk = `
    export const initializeApp = () => ({}), getAnalytics = () => ({});
    export const browserLocalPersistence = {}, browserSessionPersistence = {}, setPersistence = async () => {};
    export class GoogleAuthProvider {}
    export const sendPasswordResetEmail = () => {}, signInWithPopup = () => {};
    const user = {
        email: "sample@example.test",
        async reload() { window.reloaded = true; },
        async getIdToken(force) {
            if (!force) throw Error("Expected a fresh token");
            return localStorage.verified && window.reloaded ? "confirmed" : "initial";
        }
    };
    export const getAuth = () => ({currentUser: localStorage.registered ? user : null});
    export const onAuthStateChanged = (auth, listener) => {
        auth.listener = listener;
        listener(auth.currentUser);
    };
    export const createUserWithEmailAndPassword = async auth => {
        localStorage.registered = "1";
        auth.currentUser = user;
        auth.listener(user);
        return {user};
    };
    export const signInWithEmailAndPassword = createUserWithEmailAndPassword;
    export const signOut = async auth => { delete localStorage.registered; auth.currentUser = null; };
`;
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    try {
        const page = await browser.newPage({serviceWorkers: "block"});
        page.on("pageerror", error => errors.push(error.message));
        page.setDefaultTimeout(10000);
        await page.route("**/*", route => {
            const url = route.request().url();
            if (url.startsWith(base + "/")) return route.continue();
            if (url.startsWith("https://www.gstatic.com/firebasejs/")) return route.fulfill({
                body: sdk, contentType:"application/javascript", headers:{"Access-Control-Allow-Origin":"*"}
            });
            return route.abort();
        });
        await page.goto(base + "/");
        await page.locator('[data-auth-mode-target="create"]').first().click();
        const form = page.locator("#firebaseCreateAccountForm");
        for (const [key, value] of Object.entries({username:"Sample",email:"sample@example.test",
            password:"sample-secret",confirm_password:"sample-secret"})) {
            await form.locator('[name="' + key + '"]').fill(value);
        }
        await form.locator('button[type="submit"]').click();
        await page.locator("#verify-check").waitFor();
        assert(await page.locator("#verify-resend").isDisabled());
        assert.equal(await page.locator("[data-app-layout]").count(), 0);
        await page.locator("#verify-check").click();
        await page.getByText(/isn’t verified yet/).waitFor();
        let checks = 0;
        for (const theme of ["dark", "light"]) {
            await page.evaluate(t => localStorage.setItem("ai-pantry-public-theme",t),theme);
            await page.reload();
            await page.locator("#verify-check").waitFor();
            for (const width of [1920,1440,1024,768,430,390,375,320]) {
                await page.setViewportSize({width,height:width >= 768 ? 960 : 844});
                assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
                assert.equal(await page.locator("#verification-address").innerText(),"sample@example.test");
                if (screens && [1440,390].includes(width)) {
                    await page.screenshot({path:path.join(screens,"verify-" + theme + "-" + width + ".png"),fullPage:true});
                }
                checks++;
            }
        }
        await page.locator("#verify-change").click();
        assert(await page.locator("#verify-new-email").isVisible());
        await page.locator("#verify-change").click();
        await page.evaluate(() => {
            localStorage.verified = "1";
            window.dispatchEvent(new Event("focus"));
        });
        await page.locator("[data-app-layout]").waitFor();
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({checks}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
