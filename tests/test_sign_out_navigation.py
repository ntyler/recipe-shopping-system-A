import re
import time
from urllib.parse import urlsplit

import pytest

from PushShoppingList.app import create_app
from PushShoppingList.routes import account_routes, main_routes
from PushShoppingList.services import guest_session_service
from PushShoppingList.services import job_service
from PushShoppingList.services import storage_service
from PushShoppingList.services import user_account_service as accounts
from test_public_auth_page import seeded_app


def assert_canonical_sign_in(location):
    parsed = urlsplit(location)
    assert parsed.path == "/"
    assert parsed.query == ""
    assert parsed.fragment == ""


def configure_guest_demo_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(guest_session_service, "GUEST_SESSIONS_FILE", tmp_path / "guest_sessions.json")
    monkeypatch.setattr(guest_session_service, "GUEST_DATA_DIR", tmp_path / "guests")
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(storage_service, "GUEST_DATA_DIR", tmp_path / "guests")
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setenv("JOB_QUEUE_MODE", "inline")


@pytest.fixture
def auth_app(monkeypatch, tmp_path):
    app = seeded_app(monkeypatch, tmp_path)
    monkeypatch.setattr(main_routes, "firebase_web_config", lambda: {
        "appId": "test", "apiKey": "test", "authDomain": "example.test", "projectId": "test",
    })

    def verify(token):
        if token == "second-profile":
            return {"ok": True, "firebase_user": {
                "email": "second@example.com", "uid": "second-cook", "email_verified": True,
                "auth_time": int(time.time()), "firebase": {"sign_in_provider": "google.com"},
            }}
        if token not in {"remembered", "fresh"}:
            return {"ok": False, "errors": ["Invalid credentials."]}
        return {"ok": True, "firebase_user": {
            "email": "cook@example.com", "uid": "test-cook", "email_verified": True,
            "auth_time": int(time.time()) if token == "fresh" else 1,
        }}

    monkeypatch.setattr(account_routes, "firebase_user_from_id_token", verify)
    return app


def test_logout_revokes_only_this_login_and_requires_explicit_reauthentication(auth_app):
    phone = auth_app.test_client()
    desktop = auth_app.test_client()
    login = "/auth/firebase-login"
    for device in (phone, desktop):
        assert device.post(login, json={"idToken": "remembered"}).status_code == 200
        assert device.get("/auth/session").json["authenticated"]

    previous_cookie = phone.get_cookie("session").value
    response = phone.post("/auth/logout", json={})
    assert response.json["authenticated"] is False
    assert phone.get_cookie("shopping_signed_out").http_only
    assert desktop.get("/auth/session").json["authenticated"]
    assert not desktop.get_cookie("shopping_signed_out")

    # A delayed response can restore Flask's signed cookie, even after logout.
    phone.set_cookie("session", previous_cookie)
    assert phone.get("/sections/current-recipes").status_code == 401
    assert phone.get("/auth/session").json["signed_out"]
    for attempt in (
        {"idToken": "fresh"},
        {"idToken": "remembered", "interactive": True},
        {"idToken": "bad", "interactive": True},
    ):
        assert phone.post(login, json=attempt).status_code == 401
        assert phone.get("/auth/session").json["signed_out"]

    assert phone.post(login, json={"idToken": "fresh", "interactive": True}).status_code == 200
    assert phone.get("/auth/session").json["authenticated"]
    assert not phone.get_cookie("shopping_signed_out")

    # The old login stays invalid independently of the browser marker.
    replay = auth_app.test_client()
    replay.set_cookie("session", previous_cookie)
    assert replay.get("/sections/current-recipes").status_code == 401
    assert not replay.get("/auth/session").json["authenticated"]


def enable_second_factor():
    user = accounts.find_user_by_id("public-auth-user")
    user["two_factor"] = {"enabled": True, "secret": "", "backup_codes": accounts.hash_backup_codes(["ABC123"])}
    accounts.save_current_user_record(user)


def test_sign_out_survives_pending_second_factor(auth_app):
    client = auth_app.test_client()
    client.post("/account/sign-out")
    enable_second_factor()
    response = client.post("/auth/firebase-login", json={"idToken": "fresh", "interactive": True})
    assert response.json["requires_2fa"]
    client.post("/account/2fa/verify", data={"code": "incorrect"})
    state = client.get("/auth/session").json
    assert state["pending_2fa"] and state["signed_out"] and not state["authenticated"]
    client.post("/account/2fa/verify", data={"code": "ABC123"})
    state = client.get("/auth/session").json
    assert state["authenticated"] and not state["signed_out"]


def test_upgraded_cookie_and_reissued_session_are_both_revoked(auth_app):
    client = auth_app.test_client()
    serializer = auth_app.session_interface.get_signing_serializer(auth_app)
    legacy_cookie = serializer.dumps({"user_id": "public-auth-user"})
    client.set_cookie("session", legacy_cookie)
    assert client.get("/auth/session").json["authenticated"]
    upgraded_cookie = client.get_cookie("session").value
    assert legacy_cookie != upgraded_cookie
    client.post("/auth/logout")

    for old_cookie in (legacy_cookie, upgraded_cookie):
        replay = auth_app.test_client()
        replay.set_cookie("session", old_cookie)
        assert replay.get("/sections/current-recipes").status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    (("get", "/logout"), ("post", "/account/sign-out")),
)
def test_native_sign_out_routes_redirect_to_clean_public_sign_in(auth_app, method, path):
    app = auth_app

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "public-auth-user"
            session["email"] = "user@example.com"

        response = getattr(client, method)(path)
        assert response.status_code == 302
        assert_canonical_sign_in(response.headers["Location"])
        assert client.post("/auth/firebase-login", json={"idToken": "remembered"}).status_code == 401

        login_page = client.get("/")
        assert 'data-public-auth-main' in login_page.get_data(as_text=True)
        assert "no-store" in login_page.headers.get("Cache-Control", "")

        with client.session_transaction() as session:
            assert "user_id" not in session
            assert "email" not in session


def test_json_sign_out_retains_guest_workspace_for_purge_and_clears_identity(
    monkeypatch,
    tmp_path,
):
    configure_guest_demo_paths(monkeypatch, tmp_path)
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        client.get("/guest/start")
        with client.session_transaction() as session:
            guest_session_id = session["guest_session_id"]

        guest_file = tmp_path / "guests" / guest_session_id / "shopping_list.txt"
        guest_file.write_text("temporary item", encoding="utf-8")

        response = client.post("/auth/logout", json={})

        assert response.status_code == 200
        assert response.get_json()["authenticated"] is False
        assert "guest_demo_session=;" in response.headers.get("Set-Cookie", "")
        assert guest_file.exists()

        with client.session_transaction() as session:
            assert "is_guest" not in session
            assert "guest_session_id" not in session

    records = guest_session_service.load_guest_sessions()["guest_sessions"]
    assert records[0]["is_active"] is False


def test_password_reset_in_security_settings(auth_app):
    from test_ingredient_image_lightbox import run_browser

    assert run_browser(auth_app, BROWSER_SETTINGS_RESET, {}) == {"errors": []}


def test_add_account_from_account_menu_and_profile(auth_app):
    from test_ingredient_image_lightbox import run_browser

    assert run_browser(auth_app, BROWSER_ADD_ACCOUNT, {}) == {"errors": []}


def test_sign_out_from_shared_menu_in_browser(auth_app, monkeypatch):
    from test_ingredient_image_lightbox import run_browser

    monkeypatch.setattr(main_routes, "global_search", lambda *args, **kwargs: {
        "query": "corn", "total_count": 0, "groups": [], "available_groups": [],
    })
    assert run_browser(auth_app, BROWSER_SIGN_OUT, {}) == {"errors": []}


@pytest.mark.parametrize("mobile,legacy,two_factor", [
    (True, True, False),
    (True, False, True),
    (False, False, False),
])
def test_google_button_after_sign_out(auth_app, mobile, legacy, two_factor):
    from test_ingredient_image_lightbox import run_browser

    if two_factor:
        enable_second_factor()
    if legacy:
        # Reproduce an older cached HTML shell served with current JS assets.
        @auth_app.after_request
        def omit_guard(response):
            if response.mimetype == "text/html" and not response.direct_passthrough:
                html = re.sub(r'<script src="[^"]*/device-sign-out\.js[^"]*"></script>', "",
                              response.get_data(as_text=True))
                response.set_data(html.replace("data-explicit-login-completed", "").replace("data-device-signed-out", ""))
            return response

    assert run_browser(auth_app, BROWSER_GOOGLE, {
        "mobile": mobile, "legacy": legacy, "twoFactor": two_factor,
    }) == {"errors": []}


BROWSER_AUTH_SETUP = r"""
const { chromium } = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const errors = [];
// Only the provider is simulated. The app code, forms and session cookies are real.
const sdk = `
    export const initializeApp = () => ({}), getAnalytics = () => ({});
    export const browserLocalPersistence = 'local', browserSessionPersistence = 'session';
    export const setPersistence = async (auth, mode) => {
        sessionStorage.testPersistence = mode;
        if (window.holdStorage) await new Promise(resolve => window.finishStorage = resolve);
    };
    export class GoogleAuthProvider {
        setCustomParameters(parameters) {
            this.parameters = parameters;
            return this;
        }
    }
    export const createUserWithEmailAndPassword = () => {}, sendEmailVerification = () => {};
    export const sendPasswordResetEmail = async (auth, email, settings) => {
        (window.resetAttempts ??= []).push({email, settings});
        if (window.resetFailure) throw {code: window.resetFailure};
        if (window.holdReset) await new Promise(resolve => window.finishReset = resolve);
    };
    export const signInWithPopup = async (auth, provider) => {
        if (!(provider instanceof GoogleAuthProvider)) throw Error('Expected Google provider');
        if (provider.parameters?.prompt !== 'select_account' || provider.parameters.login_hint) {
            throw Error('Google account selection was not requested');
        }
        window.popupStarted = true;
        if (window.popupError) throw {code: window.popupError};
        const popup = window.open('about:blank', '_blank', 'width=380,height=550');
        if (!popup) throw {code: 'auth/popup-blocked'};
        popup.close();
        localStorage.testCredential = window.invalidCredential ? 'bad' : (window.selectedAccount || 'fresh');
        user.email = window.selectedAccount === 'second-profile' ? 'second@example.com' : 'cook@example.com';
        user.providerData = [{providerId: 'google.com'}];
        auth.currentUser = user;
        auth.listener(user);
        return {user};
    };
    const user = { email: 'cook@example.com', getIdToken: async () => localStorage.testCredential };
    export const getAuth = () => ({currentUser: localStorage.testCredential ? user : null});
    export const onAuthStateChanged = (auth, listener) => {
        auth.listener = listener;
        listener(auth.currentUser).finally(() => window.observerFinished = true);
    };
    export const signInWithEmailAndPassword = async (auth) => {
        localStorage.testCredential = 'fresh';
        auth.currentUser = user;
        auth.listener(user);
        return {user};
    };
    export const signOut = async (auth) => {
        if (localStorage.failProvider) throw Error('offline provider');
        localStorage.removeItem('testCredential');
        auth.currentUser = null;
        auth.listener(null);
    };
`;
async function setup(browser, mobile, storageState) {
    const context = await browser.newContext({
        viewport: mobile ? {width: 390, height: 844} : {width: 1366, height: 900},
        isMobile: mobile, hasTouch: mobile, serviceWorkers: 'block', storageState,
    });
    context.setDefaultTimeout(10000);
    context.on('page', page => page.on('pageerror', e => errors.push(e.message)));
    await context.route('**/*', route => {
        const url = route.request().url();
        if (url.startsWith(base + '/')) return route.continue();
        if (url.startsWith('https://www.gstatic.com/firebasejs/')) {
            return route.fulfill({contentType: 'application/javascript', body: sdk,
                headers: {'Access-Control-Allow-Origin': '*'}});
        }
        return route.abort();
    });
    const page = await context.newPage();
    await page.goto(base + '/');
    await page.waitForFunction(() => window.observerFinished);
    if (storageState) return page;
    await page.evaluate(() => {
        localStorage.testCredential = 'remembered';
        localStorage['ai-pantry-public-theme'] = 'dark';
    });
    await page.reload({waitUntil: 'commit'});
    await page.locator('[data-profile-menu-trigger]').waitFor();
    return page;
}
async function signOut(page) {
    await page.waitForLoadState('domcontentloaded');
    const trigger = page.locator('[data-profile-menu-trigger]');
    if (await trigger.getAttribute('aria-expanded') !== 'true') await trigger.click();
    await page.locator('[data-profile-menu-panel] [data-firebase-sign-out-form] button').click();
}
async function signedOut(page) {
    await page.locator('[data-public-auth-main]').waitFor();
    await page.waitForFunction(() => window.observerFinished);
    const state = await (await page.request.get(base + '/auth/session')).json();
    assert.equal(state.authenticated, false);
    assert.equal(state.signed_out, true);
    assert.equal(await page.locator('[data-app-layout]').count(), 0);
    assert.equal(await page.evaluate(() => localStorage['ai-pantry-public-theme']), 'dark');
}
async function capture(page, file) {
    const dir = process.env.AI_PANTRY_GOOGLE_SCREENSHOTS || process.env.AI_PANTRY_SIGN_OUT_SCREENSHOTS;
    if (dir) await page.screenshot({path: dir + '/' + file + '.png'});
}
"""


BROWSER_SETTINGS_RESET = BROWSER_AUTH_SETUP + r"""
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await setup(browser, false);
        await page.waitForLoadState('domcontentloaded');
        await page.waitForFunction(() => window.observerFinished);
        await page.locator('[data-profile-menu-trigger]').click();
        await page.locator('[data-profile-menu-panel] [data-app-nav-target="userAccountSection"]').click();
        const menu = page.locator('[data-account-menu]');
        await menu.locator('summary').click();
        await capture(page, 'security-profile-menu');
        assert.doesNotMatch(await menu.innerText(), /SECURITY|COMMUNICATIONS|Change Password|Email Verified|Two-Factor Authentication|Push Notifications|Feedback & Support/);
        await menu.locator('summary').click();
        await page.goto(base + '/#settingsSecurityPanel');
        await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
        const security = page.locator('#settingsSecurityPanel');
        const label = 'Send Password Reset Email';
        const button = security.locator('[data-firebase-change-password]');
        const status = security.locator('[data-settings-auth-status][role=status]');
        await security.getByText('Verified', {exact: true}).waitFor();
        await security.getByText('Firebase', {exact: true}).waitFor();
        await security.locator('#accountTwoFactorPanel').waitFor();
        assert.equal(await page.locator('[data-firebase-change-password]').count(), 1);
        assert.equal(await page.evaluate(() => window.resetAttempts?.length || 0), 0);
        await page.evaluate(() => { window.holdReset = true; });
        await security.getByRole('button', {name:label,exact:true}).click();
        assert.equal(await button.isDisabled(), true);
        assert.equal(await button.innerText(), 'Sending...');
        await button.dispatchEvent('click');
        assert.deepEqual(await page.evaluate(() => window.resetAttempts), [{
            email:'cook@example.com', settings:{url:base + '/#userAccountSection', handleCodeInApp:false}
        }]);
        await page.evaluate(() => window.finishReset());
        await status.getByText('Password reset email sent. Check your inbox for instructions.', {exact:true}).waitFor();
        assert.equal(await button.isEnabled(), true);
        assert.equal(await button.innerText(), label);
        await capture(page, 'security-success');
        await page.setViewportSize({width: 360, height: 844});
        await page.evaluate(() => {
            window.aiPantryTheme.setPreference('dark');
            window.resetFailure = 'auth/network-request-failed';
        });
        await button.click();
        await status.getByText('Check your connection and try sending the reset email again.').waitFor();
        assert.equal(await button.isEnabled(), true);
        assert.equal(await button.innerText(), label);
        assert.ok(await security.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await capture(page, 'security-error');
        await page.evaluate(() => {
            window.holdReset = false;
            window.resetFailure = null;
        });
        await button.click();
        await status.getByText('Password reset email sent. Check your inbox for instructions.', {exact:true}).waitFor();
        assert.ok(!(await status.evaluate(el => el.classList.contains('error'))));
        assert.equal(await page.evaluate(() => window.resetAttempts.length), 3);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(e => {console.error(e); process.exit(1);});
"""


BROWSER_ADD_ACCOUNT = BROWSER_AUTH_SETUP + r"""
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        for (const mobile of [false, true]) {
            const page = await setup(browser, mobile);
            await page.waitForFunction(() => window.observerFinished);
            const trigger = page.locator('[data-profile-menu-trigger]');
            const openMenu = mobile ? trigger : page.locator('[data-app-sidebar] [data-shop="account"]');
            const menu = page.locator('[data-profile-menu-panel]');
            const dialog = page.getByRole('dialog', {name: 'Add Account'});
            const cancel = dialog.getByRole('button', {name: 'Cancel'});
            const size = mobile ? 'mobile' : 'desktop';
            let logouts = 0;
            page.on('request', request => { if (request.url().endsWith('/auth/logout')) logouts++; });
            await openMenu.click();
            const item = menu.getByRole('menuitem', {name: 'Add Account'});
            await item.waitFor();
            await capture(page, 'account-menu-' + size);
            if (mobile) await item.tap();
            else await item.press('Enter');
            await cancel.waitFor();
            assert.ok(await cancel.evaluate(el => el === document.activeElement));
            await page.keyboard.press('Escape');
            await dialog.waitFor({state: 'hidden'});
            assert.ok(await trigger.evaluate(el => el === document.activeElement));
            await openMenu.click();
            await menu.getByRole('menuitem', {name: 'My Profile', exact: true}).click();
            const card = page.locator('#userAccountSection').getByRole('button', {name: 'Add Account'});
            await card.waitFor();
            await capture(page, 'account-page-' + size);
            await card.click();
            await cancel.click();
            assert.ok(await card.evaluate(el => el === document.activeElement));
            assert.equal(logouts, 0);
            assert.equal((await (await page.request.get(base + '/auth/session')).json()).authenticated, true);
            await card.click();
            await capture(page, 'account-confirm-' + size);
            await dialog.getByRole('button', {name: mobile ? 'Use an existing account' : 'Create a new account'}).click();
            await signedOut(page);
            assert.equal(logouts, 1);
            await page.locator(mobile ? '#firebaseSignInForm' : '#firebaseCreateAccountForm').waitFor();
            assert.equal(page.url(), base + '/');
            await page.context().close();
        }
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(e => {console.error(e); process.exit(1);});
"""


BROWSER_SIGN_OUT = BROWSER_AUTH_SETUP + r"""
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const phone = await setup(browser, true);
        const desktop = await setup(browser, false);
        const otherTab = await phone.context().newPage();
        const search = base + '/search?viewer_user_id=public-auth-user&q=corn';
        await otherTab.goto(search);
        await otherTab.locator('[data-profile-menu-trigger]').waitFor();
        let automatic = 0;
        phone.context().on('request', req => {
            if (req.url().endsWith('/auth/firebase-login') && !req.postDataJSON().interactive) automatic++;
        });
        await phone.route('**/auth/logout', r => r.abort(), {times: 1});
        await signOut(phone);
        const retry = phone.getByRole('button', {name: 'Retry sign out'});
        await retry.waitFor();
        assert.equal(await phone.locator('[data-app-layout]').evaluate(el => el.inert), true);
        await phone.reload();
        await retry.waitFor();
        await capture(phone, 'phone-retry');
        await retry.click();
        await signedOut(phone);
        await signedOut(otherTab);
        await capture(phone, 'phone-signed-out');
        assert.equal((await (await desktop.request.get(base + '/auth/session')).json()).authenticated, true);
        await phone.evaluate(() => localStorage.testCredential = 'remembered');
        await phone.reload();
        await signedOut(phone);
        assert.equal(await phone.evaluate(() => localStorage.testCredential), undefined);
        await phone.goto(search);
        await signedOut(phone);
        await phone.goBack();
        await signedOut(phone);
        const form = phone.locator('[data-firebase-sign-in-form]');
        await form.locator('[name=identity]').fill('cook@example.com');
        await form.locator('[name=password]').fill('test-only');
        await form.locator('[type=submit]').click();
        await phone.locator('[data-profile-menu-trigger]').waitFor();
        assert.equal(await phone.evaluate(() => localStorage.getItem('shopping-device-sign-out')), null);
        assert.equal(automatic, 0);

        // Standalone search, like the recipe editor, has no Firebase module.
        await desktop.goto(search);
        assert.equal(await desktop.evaluate(() => Boolean(window.shoppingFirebaseAuth)), false);
        await signOut(desktop);
        await signedOut(desktop);
        assert.equal(await desktop.evaluate(() => localStorage.testCredential), undefined);
        await capture(desktop, 'desktop-signed-out');
        assert.equal((await (await phone.request.get(base + '/auth/session')).json()).authenticated, true);

        await phone.evaluate(() => localStorage.failProvider = '1');
        await signOut(phone);
        await signedOut(phone);
        assert.equal(await phone.evaluate(() => localStorage.testCredential), 'fresh');
        assert.equal(automatic, 0);
        const state = await phone.context().storageState();
        await phone.context().close();
        const reopened = await setup(browser, true, state);
        await signedOut(reopened);
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(e => {console.error(e); process.exit(1);});
"""

BROWSER_GOOGLE = BROWSER_AUTH_SETUP + r"""
const {mobile, legacy, twoFactor} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const mode = legacy ? 'legacy' : mobile ? 'phone' : 'desktop';
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await setup(browser, mobile, {cookies: [], origins: []});
        page.on('console', message => {
            if (['warning', 'error'].includes(message.type()) && !message.text().includes('401')) {
                errors.push(message.type() + ': ' + message.text().slice(0, 120));
            }
        });
        const exchanges = [];
        page.on('request', request => {
            if (request.url() === base + '/auth/firebase-login') {
                const {interactive, profile} = request.postDataJSON();
                exchanges.push([interactive, profile.provider]);
            }
        });
        await page.evaluate(() => {
            localStorage['shopping-device-sign-out'] = 'signed-out';
            localStorage['ai-pantry-public-theme'] = 'dark';
        });
        await page.request.post(base + '/auth/logout');
        await page.reload();
        await signedOut(page);
        assert.equal(page.url(), base + '/');
        assert.match(await page.title(), /Sign in/);
        assert.equal(await page.locator('script[src*="device-sign-out.js"]').count(), legacy ? 0 : 1);
        assert.equal(await page.evaluate(() => !!window.shoppingDeviceSignOut), true);
        const button = page.locator('[data-firebase-google-sign-in]');
        const status = page.locator('[data-firebase-sign-in-form] [data-firebase-status].error');
        const press = () => mobile ? button.tap() : button.click();
        for (const [code, message] of [
            ['auth/popup-closed-by-user', 'canceled'],
            ['auth/popup-blocked', 'Allow pop-ups'],
            ['', 'Invalid credentials'],
        ]) {
            await page.evaluate(value => {
                window.popupError = value;
                window.invalidCredential = !value;
            }, code);
            await press();
            await status.waitFor();
            assert.ok((await status.innerText()).includes(message), await status.innerText());
            assert.equal(await button.isEnabled(), true);
            assert.equal(await page.evaluate(() => localStorage.testCredential), undefined);
            assert.equal(await page.evaluate(() => localStorage['shopping-device-sign-out']), 'signed-out');
            await signedOut(page);
            if (message === 'canceled') await capture(page, mode + '-cancel');
        }
        assert.deepEqual(exchanges, [[true, 'google.com']]);
        if (!mobile) await page.locator('[name=remember_me]').uncheck();
        await page.evaluate(() => {
            window.invalidCredential = false;
            window.holdStorage = true;
            window.popupStarted = false;
        });
        await press();
        // No asynchronous storage wait between the tap and opening Google.
        assert.equal(await page.evaluate(() => window.popupStarted), true);
        assert.equal(await button.isDisabled(), true);
        assert.equal(await page.evaluate(() => localStorage['shopping-device-sign-out']), 'signed-out');
        assert.equal(exchanges.length, 1);
        await page.evaluate(() => window.finishStorage());
        if (twoFactor) {
            const form = page.locator('form[action="/account/2fa/verify"]');
            await form.waitFor();
            await page.waitForFunction(() => window.observerFinished);
            const state = await (await page.request.get(base + '/auth/session')).json();
            assert.ok(state.pending_2fa && state.signed_out && !state.authenticated);
            assert.equal(await page.evaluate(() => localStorage['shopping-device-sign-out']), 'signed-out');
            await form.locator('input[name=code]').fill('ABC123');
            await form.getByRole('button', {name:'Verify Code'}).click();
        }
        const profile = page.locator('[data-profile-menu-trigger]');
        await profile.waitFor();
        await page.waitForFunction(() => window.observerFinished);
        assert.equal(page.url(), base + '/');
        assert.equal(await page.evaluate(() => sessionStorage.testPersistence), mobile ? 'local' : 'session');
        assert.equal(await page.evaluate(() => localStorage.getItem('shopping-device-sign-out')), null);
        await page.reload();
        await profile.waitFor();
        await page.waitForFunction(() => window.observerFinished);
        const state = await (await page.request.get(base + '/auth/session')).json();
        assert.ok(state.authenticated && !state.signed_out);
        assert.equal(state.user.email, 'cook@example.com');
        assert.deepEqual(exchanges, [[true, 'google.com'], [true, 'google.com']]);
        await capture(page, mode + '-home');
        await signOut(page);
        await signedOut(page);
        if (!twoFactor) {
            await page.evaluate(() => { window.selectedAccount = 'second-profile'; });
            await press();
            await profile.waitFor();
            await page.waitForFunction(() => window.observerFinished);
            assert.equal(exchanges.length, 3);
            const switched = await (await page.request.get(base + '/auth/session')).json();
            assert.equal(switched.user.email, 'second@example.com');
            assert.notEqual(switched.user.user_id, state.user.user_id);
            await signOut(page);
            await signedOut(page);
        }
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(e => {console.error(e); process.exit(1);});
"""
