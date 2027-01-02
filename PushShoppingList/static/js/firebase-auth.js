import { bindSummaryEmailHistory } from "./summary-email-history.js";
import { bindCustomSpending } from "./custom-spending.js";
import { initializeApp } from "https://www.gstatic.com/firebasejs/12.14.0/firebase-app.js";
import { getAnalytics } from "https://www.gstatic.com/firebasejs/12.14.0/firebase-analytics.js";
import {
    getAuth,
    onAuthStateChanged,
    browserLocalPersistence,
    browserSessionPersistence,
    setPersistence,
    signInWithEmailAndPassword,
    createUserWithEmailAndPassword,
    sendPasswordResetEmail,
    signInWithPopup,
    GoogleAuthProvider,
    signOut
} from "https://www.gstatic.com/firebasejs/12.14.0/firebase-auth.js";

const localDevelopmentFirebaseConfig = {
    apiKey: "",
    authDomain: "",
    projectId: "",
    storageBucket: "",
    messagingSenderId: "",
    appId: "",
    measurementId: ""
};

window.shoppingFirebaseAuthStatus = window.shoppingFirebaseAuthStatus || {
    initialized: false
};

function firebaseConfigFromPage() {
    const element = document.getElementById("firebaseWebConfig");

    if (!element) {
        return localDevelopmentFirebaseConfig;
    }

    try {
        return {
            ...localDevelopmentFirebaseConfig,
            ...JSON.parse(element.textContent || "{}")
        };
    } catch (error) {
        console.warn("Firebase config JSON could not be parsed.", error);
        return localDevelopmentFirebaseConfig;
    }
}

function missingFirebaseConfig(config) {
    return ["apiKey", "authDomain", "projectId", "appId"].some((key) => !String(config[key] || "").trim());
}

function isDevelopmentHost() {
    return ["", "localhost", "127.0.0.1", "::1"].includes(window.location.hostname);
}

const firebaseConfig = firebaseConfigFromPage();
// The HTML and versioned JavaScript can update independently. An older
// cached shell may not have loaded the shared guard before this module.
if (!window.shoppingDeviceSignOut) {
    try {
        await import("./device-sign-out.js");
    } catch {
        console.warn("The sign-in session helper could not be loaded.");
    }
}
const deviceSignOut = window.shoppingDeviceSignOut;
let app = null;
let analytics = null;
let auth = null;
let googleProvider = null;

if (missingFirebaseConfig(firebaseConfig)) {
    console.warn("Firebase config is missing. Check the Flask Firebase web config values.");
} else {
    try {
        const initializedApp = initializeApp(firebaseConfig);
        const initializedAuth = getAuth(initializedApp);
        const initializedGoogleProvider = new GoogleAuthProvider();

        app = initializedApp;
        auth = initializedAuth;
        googleProvider = initializedGoogleProvider;
        window.shoppingFirebaseAuthStatus.initialized = true;
        try {
            analytics = getAnalytics(app);
        } catch {
            // Analytics may be unavailable even when authentication works.
        }

        if (isDevelopmentHost()) {
            console.log("Firebase Auth initialized.");
        }
    } catch (error) {
        console.warn("Firebase Auth initialization failed.", error);
    }
}

let backendSession = null;
let explicitAuthInProgress = false;
const TWO_FACTOR_PANEL_RETURN_KEY = "shoppingTwoFactorPanelReturn";
const POST_AUTH_HOME_LOCAL_STORAGE_KEYS = [
    "scrollY",
    "user-account-open-panel",
    "user-account-settings-open",
];
const POST_AUTH_HOME_SESSION_STORAGE_KEYS = [
    TWO_FACTOR_PANEL_RETURN_KEY,
    "recipe-edit-page-return-state",
    "recipe-edit-pending-action",
];
const POST_AUTH_HOME_RESET_KEY = "shopping-post-auth-home-reset";


function formValue(form, name) {
    return String((form.elements[name] || {}).value || "").trim();
}

async function setFirebasePersistenceForForm(form) {
    const rememberChoice = form ? form.elements.remember_me : null;
    const persistence = rememberChoice && !rememberChoice.checked
        ? browserSessionPersistence
        : browserLocalPersistence;

    await setPersistence(auth, persistence);
}

function firebaseErrorMessage(error, action = "sign-in") {
    const code = String(error && error.code || "");

    if (action === "password-reset") {
        if (code === "auth/network-request-failed") {
            return "Check your connection and try sending the reset email again.";
        }
        if (code === "auth/too-many-requests") {
            return "Too many reset requests. Please wait a few minutes before trying again.";
        }
        return "We couldn't send the password reset email. Please try again later.";
    }

    if (code === "auth/email-already-in-use") {
        return "Try another email address or sign in to continue.";
    }

    if (code === "auth/invalid-email") {
        return "Enter a valid email address.";
    }

    if (code === "auth/invalid-credential" || code === "auth/wrong-password" || code === "auth/user-not-found") {
        return "We could not sign you in with that email and password.";
    }

    if (code === "auth/weak-password") {
        return "Use a stronger password. Firebase requires at least 6 characters.";
    }

    if (code === "auth/popup-closed-by-user" || code === "auth/cancelled-popup-request") {
        return "Google sign-in was canceled. You can try again.";
    }

    if (code === "auth/popup-blocked") {
        return "Allow pop-ups for this site, then tap Continue with Google again.";
    }

    if (code === "auth/network-request-failed") {
        return "Check your connection and try signing in again.";
    }

    if (code === "auth/configuration-not-found") {
        return "Firebase rejected this sign-in method. Confirm Email/Password and Google providers are enabled.";
    }

    return code ? "Could not complete sign-in. Please try again." : String(error?.message || "Please try again.");
}

function statusForForm(form) {
    if (!form) {
        return null;
    }

    let status = form.querySelector("[data-firebase-status]");
    if (status) {
        return status;
    }

    status = document.createElement("div");
    status.className = "user-firebase-status";
    status.setAttribute("data-firebase-status", "");
    status.setAttribute("aria-live", "polite");
    status.hidden = true;

    const heading = form.querySelector("h3");
    let headingBlock = heading;

    while (headingBlock && headingBlock.parentElement !== form) {
        headingBlock = headingBlock.parentElement;
    }

    if (headingBlock) {
        headingBlock.insertAdjacentElement("afterend", status);
    } else {
        form.prepend(status);
    }

    return status;
}

function setStatus(form, message, type) {
    const status = statusForForm(form);

    if (!status) {
        return;
    }

    status.textContent = message || "";
    status.classList.toggle("success", type === "success");
    status.classList.toggle("error", type === "error");
    status.hidden = !message;
}

function setBusy(form, busy) {
    if (!form) {
        return;
    }

    form.querySelectorAll("button, input, select, textarea").forEach((control) => {
        control.disabled = busy;
    });
}

async function backendJson(url, options = {}) {
    const response = await fetch(url, {
        credentials: "same-origin",
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        }
    });
    const payload = await response.json().catch(() => ({}));

    if (!response.ok || payload.success === false || (url === "/auth/firebase-login" && payload.success !== true)) {
        const message = Array.isArray(payload.errors)
            ? payload.errors.join(" ")
            : (payload.error || payload.message || "The server could not complete authentication.");
        const error = new Error(message);
        if (Number.isInteger(payload.retry_after)) error.retryAfter = payload.retry_after;
        throw error;
    }

    return payload;
}

async function loadBackendSession() {
    backendSession = await backendJson("/auth/session", { method: "GET" });
    applyBackendSessionState(backendSession);
    return backendSession;
}

async function syncFirebaseUser(firebaseUser, profile, interactive = false, registration = false) {
    const idToken = await firebaseUser.getIdToken(true);
    if (deviceSignOut.signal.aborted || (!interactive && (explicitAuthInProgress || deviceSignOut.blocked()))) {
        throw new Error("Authentication was interrupted.");
    }
    return backendJson("/auth/firebase-login", {
        method: "POST",
        signal: deviceSignOut.signal,
        body: JSON.stringify({ idToken, profile, interactive, registration })
    });
}

function requestCollapseAllBeforeAuthReload() {
    if (typeof window.requestShoppingListAuthCollapseAll === "function") {
        window.requestShoppingListAuthCollapseAll();
        return;
    }

    try {
        localStorage.setItem("shopping-auth-collapse-all-pending", "1");
    } catch (error) {
        // Collapse-on-auth is a UI preference; auth should continue if storage is unavailable.
    }
}

function cancelCollapseAllBeforeAuthReload() {
    if (typeof window.clearShoppingListAuthCollapseAllRequest === "function") {
        window.clearShoppingListAuthCollapseAllRequest();
        return;
    }

    try {
        localStorage.removeItem("shopping-auth-collapse-all-pending");
        sessionStorage.removeItem("shopping-auth-collapse-all-active");
    } catch (error) {
        // Collapse-on-auth is a UI preference; auth should continue if storage is unavailable.
    }
}

function clearPostAuthenticationNavigationState() {
    try {
        POST_AUTH_HOME_LOCAL_STORAGE_KEYS.forEach((key) => localStorage.removeItem(key));
    } catch (error) {
        // Storage can be unavailable in private or restricted browser contexts.
    }

    try {
        POST_AUTH_HOME_SESSION_STORAGE_KEYS.forEach((key) => sessionStorage.removeItem(key));
    } catch (error) {
        // Storage can be unavailable in private or restricted browser contexts.
    }
}

function closePostAuthenticationTransientUi() {
    document.querySelectorAll("dialog[open]").forEach((dialog) => {
        if (typeof dialog.close === "function") {
            dialog.close();
        } else {
            dialog.removeAttribute("open");
        }
    });
    document.querySelectorAll("[data-account-menu][open]").forEach((menu) => menu.removeAttribute("open"));
    document.querySelectorAll("[data-profile-menu-panel], [data-app-mobile-nav-drawer], [data-app-mobile-nav-backdrop]")
        .forEach((panel) => {
            panel.hidden = true;
            panel.setAttribute("aria-hidden", "true");
        });
    document.querySelectorAll("[data-profile-menu-trigger], [data-app-mobile-nav-toggle]")
        .forEach((trigger) => trigger.setAttribute("aria-expanded", "false"));
    document.body.classList.remove("app-mobile-navigation-open");
}



function navigateToCanonicalHomeAfterAuthentication(options = {}) {
    if (options.collapseAllBeforeReload) {
        requestCollapseAllBeforeAuthReload();
    }

    clearPostAuthenticationNavigationState();
    closePostAuthenticationTransientUi();

    try {
        sessionStorage.setItem(POST_AUTH_HOME_RESET_KEY, "1");
    } catch (error) {
        // The canonical URL replacement still resets the page when storage is unavailable.
    }

    if (typeof window.openHomeWorkspace === "function") {
        window.openHomeWorkspace({ updateHash: false, scroll: false });
    }

    const homeLink = document.querySelector('[data-app-nav-action="home"]');
    if (homeLink && typeof window.appShellSetActiveLink === "function") {
        window.appShellSetActiveLink(homeLink);
    }

    window.scrollTo({ top: 0, left: 0, behavior: "auto" });
    const mainContent = document.querySelector("[data-app-content]");
    if (mainContent && typeof mainContent.scrollTo === "function") {
        mainContent.scrollTo({ top: 0, left: 0, behavior: "auto" });
    }

    const canonicalHomeUrl = new URL("/", window.location.origin);
    if ("scrollRestoration" in window.history) {
        window.history.scrollRestoration = "manual";
    }
    window.history.replaceState({}, document.title, canonicalHomeUrl.pathname);
    window.location.replace(canonicalHomeUrl.href);
}

function reloadAccountSection(options = {}) {
    if (options.collapseAllBeforeReload) {
        requestCollapseAllBeforeAuthReload();
    }

    window.location.hash = "userAccountSection";
    window.location.reload();
}

function hasAccountActionToken() {
    const params = new URLSearchParams(window.location.search);
    return Boolean(
        params.get("two_factor_recovery_token")
        || params.get("reset_token")
        || params.get("account_delete_token")
    );
}

function needsPostTwoFactorDisableSignOut() {
    const params = new URLSearchParams(window.location.search);
    return params.get("two_factor_disabled") === "1";
}

function removeQueryParams(names) {
    const params = new URLSearchParams(window.location.search);
    names.forEach((name) => params.delete(name));
    const query = params.toString();
    const nextUrl = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash || ""}`;
    window.history.replaceState({}, document.title, nextUrl);
}

async function finishPostTwoFactorDisableSignOut() {
    if (!auth || !needsPostTwoFactorDisableSignOut()) {
        return;
    }

    explicitAuthInProgress = true;
    removeQueryParams(["two_factor_disabled"]);
    await deviceSignOut.start();
}

function handleFirebaseBackendLogin(result, form, successMessage) {
    if (deviceSignOut.signal.aborted) return false;
    if (result?.requires_verification) {
        cancelCollapseAllBeforeAuthReload();
        window.location.replace("/");
        return true;
    }
    if (result && result.requires_2fa) {
        setStatus(form, "Enter your authenticator code to finish signing in.", "success");
        reloadAccountSection();
        return true;
    }

    if (result?.success && result.user) deviceSignOut.loginCompleted?.();
    setStatus(form, successMessage, "success");
    navigateToCanonicalHomeAfterAuthentication({ collapseAllBeforeReload: true });
    return true;
}

function firebaseEmailActionSettings() {
    return {
        url: `${window.location.origin}/#userAccountSection`,
        handleCodeInApp: false
    };
}

let notificationStatusTimer;
function setPushNotificationsStatus(message, type = "success", inline = false) {
    const general = document.querySelector("[data-push-notifications-status]");
    const reminder = document.querySelector("[data-keep-timing-status]");
    const email = document.querySelector("[data-summary-email-status]");
    const pushRetry = document.querySelector("[data-push-retry-status]");
    const phoneFailure = document.querySelector("[data-phone-failure-status]");
    const followupRetry = document.querySelector("[data-phone-failure-retry-status]");
    const status = inline === "phone-failure-retry" ? followupRetry : inline === "phone-failure" ? phoneFailure :
        inline === "push-retry" ? pushRetry : inline === "email" ? email : inline ? reminder : general;

    if (!status) {
        return;
    }

    if (general) general.hidden = true;
    if (reminder) reminder.hidden = true;
    if (email) email.hidden = true;
    if (pushRetry) pushRetry.hidden = true;
    if (phoneFailure) phoneFailure.hidden = true;
    if (followupRetry) followupRetry.hidden = true;
    status.textContent = message || "";
    status.classList.toggle("success", type === "success");
    status.classList.toggle("error", type === "error");
    status.hidden = !message;
    window.clearTimeout(notificationStatusTimer);
    if (message && type === "success") {
        notificationStatusTimer = window.setTimeout(() => { status.hidden = true; }, 4000);
    }
}

let notificationRead;

function setPushNotificationsBusy(panel, busy, allowPreferenceChanges = false) {
    if (!panel) {
        return;
    }

    // A refresh that started before a local edit cannot replace the draft or saved result.
    if (busy) notificationRead?.abort();
    panel.setAttribute("aria-busy", String(busy));
    updateEmailPhoneTestButton(panel);
    panel.querySelectorAll(".notification-status button, .notification-actions button").forEach(button => {
        button.disabled = busy;
    });
    panel.querySelector(".notification-preferences").disabled = busy && !allowPreferenceChanges;
    panel.querySelector("[data-keep-reminder-hours]").disabled = busy && !allowPreferenceChanges;
    for (const group of panel.querySelectorAll(".alert-retries")) {
        group.disabled = busy && !allowPreferenceChanges;
    }
    for (const input of panel.querySelectorAll(".notification-account [data-notification-preference]")) {
        input.disabled = busy && !allowPreferenceChanges;
    }
}

function collectNotificationPreferences(panel) {
    const preferences = {};

    if (!panel) {
        return preferences;
    }

    panel.querySelectorAll("[data-notification-preference]").forEach((input) => {
        if (input.checked !== input.defaultChecked) {
            preferences[input.dataset.notificationPreference] = input.checked;
        }
    });

    return preferences;
}

function updateEmailPhoneTestButton(panel) {
    const button = panel.querySelector("[data-email-phone-test]");
    button.disabled = panel.dataset.notificationsEnabled !== "1" || !panel.dataset.notificationTopic
        || panel.getAttribute("aria-busy") === "true" || button.hasAttribute("aria-busy")
        || Number(button.dataset.readyAt) > Date.now();
}

function updatePushNotificationControls(panel, enabled) {
    if (!panel) {
        return;
    }

    panel.dataset.notificationsEnabled = enabled ? "1" : "0";
    const paused = !panel.querySelector('[data-notification-preference="all_notifications"]').checked;
    panel.querySelector("[data-push-notifications-status-label]").textContent =
        !enabled ? "Push disabled" : paused ? "Push paused" : "Push enabled";
    panel.querySelector("[data-push-notifications-summary]").textContent = !enabled
        ? "Enable push to receive alerts on connected devices."
        : paused ? "Turn on Allow notifications to resume automatic alerts."
        : "Push is set up for connected devices.";
    panel.querySelector("[data-push-notifications-enable]").hidden = enabled;
    panel.querySelector("[data-push-notifications-disable]").hidden = !enabled;
    panel.querySelector("[data-push-device-subscribe]").hidden = !enabled;
    panel.querySelector("[data-push-notifications-test]").disabled =
        !enabled || panel.getAttribute("aria-busy") === "true";
    const phoneAlert = panel.querySelector('[data-notification-preference="summary_email_failure_push"]');
    const emailAlert = panel.querySelector('[data-notification-preference="summary_failure_email"]');
    const hint = panel.querySelector("[data-email-phone-hint]");
    updateEmailPhoneTestButton(panel);
    hint.textContent = !enabled || !panel.dataset.notificationTopic
        ? "Enable push and connect your phone to receive alerts." :
        !phoneAlert.checked ? "" :
        paused ? "Turn on Allow notifications to resume alerts." :
        !emailAlert.checked ? "Turn on email alerts above to receive these pushes." : "";
    hint.hidden = !hint.textContent;
    const followup = panel.querySelector('[data-notification-preference="summary_phone_failure_email"]');
    const followupHint = panel.querySelector("[data-phone-failure-hint]");
    followupHint.textContent = !followup.checked ? "" :
        paused ? "Turn on Allow notifications to resume these emails." :
        !emailAlert.checked ? "Turn on email alerts for custom summaries above." :
        !phoneAlert.checked ? "Turn on “Notify my phone if the alert email fails” above." :
        !enabled || !panel.dataset.notificationTopic ? "Enable push and connect your phone to use this alert." : "";
    followupHint.hidden = !followupHint.textContent;
    updateBrowserPermission(panel);
}

// Device rows come from the account. Permission and registration belong to this browser.
function updateBrowserPermission(panel) {
    const enabled = panel.dataset.notificationsEnabled === "1";
    const browser = panel.querySelector("[data-browser-permission]");
    const button = panel.querySelector("[data-push-browser-enable]");
    const supported = "Notification" in window && "serviceWorker" in navigator && "PushManager" in window;
    const permission = supported ? Notification.permission : "unsupported";
    const connected = panel.dataset.browserConnected === "1" && panel.dataset.localSubscription === "1";
    const configured = Boolean(panel.dataset.webPushPublicKey?.trim());
    button.hidden = !enabled || !configured || !supported || permission === "denied" || (permission === "granted" && connected);
    browser.textContent = !supported ? "This browser doesn’t support push notifications." :
        permission === "denied" ? "Notifications are blocked in this browser’s site settings." :
        !configured ? "Browser push is unavailable. Use a device subscription instead." :
        permission !== "granted" ? "This browser hasn’t been granted permission." :
        enabled && connected ? "Push is enabled on this browser." : "This browser allows notifications.";
}

async function checkLocalSubscription(panel) {
    if (panel.closest("[hidden]")) return;
    if (window.Notification?.permission === "granted" && navigator.serviceWorker && window.PushManager) {
        try {
            const registration = await navigator.serviceWorker.getRegistration("/static/js/push-notifications-sw.js");
            const subscription = await registration?.pushManager.getSubscription();
            panel.dataset.localSubscription = subscription ? "1" : "0";
        } catch {
            // Site policies may prevent inspection. Leave the explicit setup action available.
            delete panel.dataset.localSubscription;
        }
    }
    updateBrowserPermission(panel);
}

function alertRetrySettings(group, saved) {
    const push = group.dataset.retrySetting === "summary_email_failure_push_retry";
    const followup = group.dataset.retrySetting === "summary_phone_failure_email_retry";
    const [count, interval] = group.querySelectorAll("select");
    if (saved) {
        count.value = count.dataset.saved = String(saved.count);
        interval.value = interval.dataset.saved = String(saved.minutes);
    }
    const retries = Number(count.value);
    interval.disabled = retries === 0;
    const preview = group.querySelector("p");
    const condition = push ? "For temporary push failures, " : followup ? "If this email fails, " : "If the alert email fails, ";
    if (!retries) {
        preview.textContent = push ? "Send each phone alert once. You can still resend it from Push history."
            : followup ? "Send once. You can still resend a failed email from Email history."
            : "Send each alert email once. You can still resend it from Email history.";
    } else if (interval.value === "increasing") {
        const waits = group.dataset.retrySteps.split(",").slice(0, retries)
            .map(minutes => minutes < 60 ? minutes + " min" : minutes / 60 + " hr");
        preview.textContent = condition + "retry after " + waits.join(", then ") + ".";
    } else {
        preview.textContent = condition + "wait " + interval.selectedOptions[0].textContent.trim()
            + " before " + (retries === 1 ? "retrying once." : "each retry.");
    }
    if (count.value !== count.dataset.saved || interval.value !== interval.dataset.saved) {
        return {count:retries, minutes:interval.value === "increasing" ? interval.value : Number(interval.value)};
    }
}

function applyNotificationSettingsUser(panel, user) {
    if (!panel || !user) {
        return;
    }

    const phoneChanged = panel.dataset.notificationTopic !== user.notification_topic ||
        (panel.dataset.notificationsEnabled === "1") !== Boolean(user.notifications_enabled);
    panel.dataset.browserConnected = user.browser_push_connected ? "1" : "0";
    updatePushNotificationTopicUi(panel, user);
    if (phoneChanged) panel.dispatchEvent(new Event("phone:updated"));
    updatePushNotificationDevices(panel, user.notification_devices || []);

    const preferences = user.notification_preferences || {};
    for (const group of panel.querySelectorAll(".alert-retries")) {
        alertRetrySettings(group, user[group.dataset.retrySetting]);
    }
    const timing = panel.querySelector("[data-keep-reminder-hours]");
    if (user.pantry_keep_reminder_hours != null) {
        timing.value = timing.dataset.saved = String(user.pantry_keep_reminder_hours);
    }
    panel.querySelectorAll("[data-notification-preference]").forEach((input) => {
        const key = String(input.dataset.notificationPreference || "");

        if (Object.prototype.hasOwnProperty.call(preferences, key)) {
            input.checked = input.defaultChecked = Boolean(preferences[key]);
        }
    });
    updatePushNotificationControls(panel, Boolean(user.notifications_enabled));
    for (const summary of spendingSummaries) summary.apply(user[summary.key]);
    customSpending?.apply(user);
}

function updatePushNotificationTopicUi(panel, user) {
    if (!panel || !user) {
        return;
    }

    const topic = String(user.notification_topic || user.ntfy_topic || "").trim();
    const historyUrl = String(user.ntfy_url || "").trim();
    const deepLink = String(user.ntfy_deep_link || "").trim();
    const topicNode = panel.querySelector("[data-push-notification-topic]");
    const historyLink = panel.querySelector("[data-push-history-link]");
    const copyButton = panel.querySelector("[data-ntfy-url]");
    const lastTest = panel.querySelector("[data-push-last-test-label]");

    panel.dataset.notificationTopic = topic;
    panel.dataset.ntfyUrl = historyUrl;
    panel.dataset.ntfyDeepLink = deepLink;

    if (topicNode) {
        topicNode.textContent = topic || "Not created yet";
    }

    if (historyLink) {
        historyLink.href = historyUrl || "#";
        historyLink.hidden = !historyUrl;
    }

    if (copyButton) {
        copyButton.dataset.ntfyUrl = historyUrl;
        copyButton.hidden = !historyUrl;
    }

    if (lastTest) {
        lastTest.textContent = user.last_test_notification_label || "Not sent yet";
    }
}

function updatePushNotificationDevices(panel, devices) {
    if (!panel || !Array.isArray(devices)) {
        return;
    }

    devices.forEach((device) => {
        const key = String(device.key || "").trim();
        const item = key ? panel.querySelector(`[data-notification-device="${key}"]`) : null;

        if (!item) {
            return;
        }

        const status = String(device.status || "Not Connected").trim() || "Not Connected";
        const statusClass = String(device.status_class || status.toLowerCase().replace(/\s+/g, "-")).trim();
        const statusNode = item.querySelector("[data-notification-device-status]");

        item.querySelector("[data-device-seen]").textContent = device.last_seen_at_label || "";
        item.classList.remove("connected", "pending", "not-connected");
        item.classList.add(statusClass);

        if (statusNode) {
            statusNode.textContent = status;
        }
    });
}

function notificationDeviceType() {
    const ua = navigator.userAgent || "";

    if (/iphone|ipad|ipod/i.test(ua)) {
        return "iphone";
    }

    if (/android/i.test(ua)) {
        return "android";
    }

    return "browser";
}

function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - base64String.length % 4) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);

    for (let i = 0; i < rawData.length; i += 1) {
        outputArray[i] = rawData.charCodeAt(i);
    }

    return outputArray;
}

async function buildBrowserPushSubscription(panel) {
    if (!("Notification" in window)) {
        return {
            permission: "unsupported",
            subscription: null,
            message: "Browser notifications are not supported here."
        };
    }

    let permission = Notification.permission;

    if (permission === "default") {
        permission = await Notification.requestPermission();
    }

    if (permission !== "granted") {
        return {
            permission,
            subscription: null,
            message: "Notification permission was not granted."
        };
    }

    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
        return {
            permission,
            subscription: null,
            message: "Browser push is not supported here."
        };
    }

    let registration = null;

    try {
        registration = await navigator.serviceWorker.register("/static/js/push-notifications-sw.js");
    } catch (error) {
        return {
            permission,
            subscription: null,
            message: "Browser permission is enabled, but the service worker could not be registered."
        };
    }

    const publicKey = String(panel.dataset.webPushPublicKey || "").trim();

    if (!publicKey) {
        return {
            permission,
            subscription: null,
            message: "Browser push is unavailable. Use a device subscription instead."
        };
    }

    let subscription = await registration.pushManager.getSubscription();

    if (!subscription) {
        subscription = await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(publicKey)
        });
    }

    return {
        permission,
        subscription: subscription.toJSON ? subscription.toJSON() : subscription,
        message: "Browser notifications connected."
    };
}

async function notificationAccountRequest(path, options, query = {}) {
    const viewer = document.body.dataset.userId;
    const url = "/account/notifications" + path + "?" + new URLSearchParams({...query, viewer_user_id:viewer});
    const result = await backendJson(url, options);
    if (result.user && String(result.user.user_id) !== viewer) {
        throw new Error("Account changed. Reload Settings.");
    }
    return result;
}

function bindNotificationSync(panel) {
    const channel = "BroadcastChannel" in window ? new BroadcastChannel("ai-pantry-notification-settings") : null;
    async function refresh() {
        if (document.hidden || panel.closest("[hidden]") || panel.getAttribute("aria-busy") === "true") return;
        notificationRead?.abort();
        const read = notificationRead = new AbortController();
        try {
            const result = await notificationAccountRequest("", {cache: "no-store", signal: read.signal});
            if (!read.signal.aborted) applyNotificationSettingsUser(panel, result.user);
        } catch {
            // Keep the last known choices while offline and retry on return.
        } finally {
            if (notificationRead === read) notificationRead = null;
        }
    }
    channel?.addEventListener("message", refresh);
    panel.addEventListener("notifications:saved", () => {
        channel?.postMessage("saved");
        document.dispatchEvent(new Event("notifications:changed"));
    });
    panel.addEventListener("notifications:show", refresh);
    window.addEventListener("online", refresh);
    window.addEventListener("focus", refresh);
    window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
    document.addEventListener("visibilitychange", refresh);
    window.setInterval(refresh, 60000);
    refresh();
}

async function saveNotificationSettings(panel, enabled = null, options = {}) {
    const preferences = collectNotificationPreferences(panel);
    const body = {};
    const timing = panel.querySelector("[data-keep-reminder-hours]");
    if (timing.value !== timing.dataset.saved) body.pantry_keep_reminder_hours = Number(timing.value);
    for (const group of panel.querySelectorAll(".alert-retries")) {
        body[group.dataset.retrySetting] = alertRetrySettings(group);
    }
    if (options.custom) body.custom_summary = options.custom;
    if (Object.keys(preferences).length) body.preferences = preferences;
    for (const summary of spendingSummaries) body[summary.key] = summary.changes();

    if (typeof enabled === "boolean") {
        body.enabled = enabled;
    }

    if (options.browserPermission !== undefined) {
        body.browser_permission = options.browserPermission;
    }

    if (options.browserSubscription) {
        body.browser_push_subscription = options.browserSubscription;
    }

    if (options.device) {
        body.device = options.device;
    }

    setPushNotificationsBusy(panel, true);
    const emailChanged = preferences.summary_failure_email !== undefined
        || preferences.summary_email_failure_push !== undefined || body.summary_failure_email_retry;
    const inline = body.summary_phone_failure_email_retry ? "phone-failure-retry" :
        preferences.summary_phone_failure_email !== undefined ? "phone-failure" :
        body.summary_email_failure_push_retry ? "push-retry" :
        emailChanged ? "email" : body.pantry_keep_reminder_hours !== undefined;
    if (inline) setPushNotificationsStatus("Saving…", "pending", inline);
    else setPushNotificationsStatus(options.statusMessage || "Saving notification settings...", "pending");

    try {
        const result = await notificationAccountRequest("", {
            method: "POST",
            keepalive: true,
            body: JSON.stringify(body)
        });
        if (!result.user) throw new Error("Could not save notification settings. Please try again.");
        applyNotificationSettingsUser(panel, result.user);
        panel.dispatchEvent(new Event("notifications:saved"));
        if (inline) setPushNotificationsStatus("Saved.", "success", inline);
        else setPushNotificationsStatus(options.custom ? "" : options.successMessage || "Notification settings saved.",
            options.successType || "success");
        return result;
    } catch (error) {
        timing.value = timing.dataset.saved;
        for (const group of panel.querySelectorAll(".alert-retries")) {
            for (const input of group.querySelectorAll("select")) input.value = input.dataset.saved;
            alertRetrySettings(group);
        }
        panel.querySelectorAll("[data-notification-preference]").forEach(input => {
            input.checked = input.defaultChecked;
        });
        for (const summary of spendingSummaries) summary.reset();
        options.onError?.(error.message);
        setPushNotificationsStatus(error.message, "error", inline);
    } finally {
        setPushNotificationsBusy(panel, false);
        updatePushNotificationControls(panel, panel.dataset.notificationsEnabled === "1");
    }
}

async function enablePushNotifications(panel) {
    setPushNotificationsBusy(panel, true);
    setPushNotificationsStatus("Enabling notifications...", "pending");

    try {
        const browserPush = await buildBrowserPushSubscription(panel);
        panel.dataset.localSubscription = browserPush.subscription ? "1" : "0";
        await saveNotificationSettings(panel, null, {
            browserPermission: browserPush.permission,
            browserSubscription: browserPush.subscription,
            statusMessage: "Saving notification subscription...",
            successMessage: browserPush.message,
            successType: browserPush.subscription ? "success" : "error",
        });
    } catch (error) {
        setPushNotificationsStatus(error.message, "error");
    } finally {
        setPushNotificationsBusy(panel, false);
        updatePushNotificationControls(panel, panel.dataset.notificationsEnabled === "1");
    }
}

async function subscribeCurrentDeviceToNtfy(panel) {
    const deviceType = notificationDeviceType();
    setPushNotificationsBusy(panel, true);
    setPushNotificationsStatus("Opening subscription…", "pending");
    try {
        const result = await notificationAccountRequest("/device-subscribe", {
            method: "POST",
            body: JSON.stringify({ device_type: deviceType })
        });
        applyNotificationSettingsUser(panel, result.user);
        panel.dispatchEvent(new Event("notifications:saved"));

        const deepLink = String(result.deep_link || panel.dataset.ntfyDeepLink || "").trim();
        const historyUrl = String(result.history_url || panel.dataset.ntfyUrl || "").trim();

        if (deviceType === "android" && deepLink) {
            window.location.href = deepLink;
        } else if (deviceType === "iphone") {
            const setup = panel.querySelector("[data-phone-setup]");
            setup.open = true;
            setup.scrollIntoView({block:"center"});
            setPushNotificationsStatus("Copy your topic into ntfy, then allow notifications.");
            return;
        } else if (historyUrl) {
            window.open(historyUrl, "_blank", "noopener,noreferrer");
        } else {
            throw new Error("Could not open the subscription. Please try again.");
        }
        setPushNotificationsStatus("Finish subscribing on your device.");
    } catch (error) {
        setPushNotificationsStatus(error.message, "error");
    } finally {
        setPushNotificationsBusy(panel, false);
        updatePushNotificationControls(panel, panel.dataset.notificationsEnabled === "1");
    }
}

let spendingSummaries = [];
let customSpending;

// Compare local calendar dates as UTC midnights so daylight saving can't shift a week.
function nextBiweeklyDate(schedule) {
    const {starts_on, last_sent, timezone} = schedule;
    const parts = new Intl.DateTimeFormat("en-US", {
        timeZone:timezone, year:"numeric", month:"numeric", day:"numeric"
    }).formatToParts(new Date());
    const today = Object.fromEntries(parts.map(({type, value}) => [type, Number(value)]));
    const localDate = Date.UTC(today.year, today.month - 1, today.day);
    const first = Date.parse(starts_on);
    const dayMs = 24 * 60 * 60 * 1000;
    const interval = 14 * dayMs;
    const earliest = Math.max(first, localDate, last_sent ? Date.parse(last_sent) + dayMs : first);
    const next = first + Math.ceil((earliest - first) / interval) * interval;
    return new Intl.DateTimeFormat(undefined, {month:"short", day:"numeric", timeZone:"UTC"}).format(next);
}

function bindSpendingSummary(section) {
    const cadence = section.dataset.spendingCadence;
    const get = key => section.querySelector("[data-" + cadence + "-" + key + "]");
    const checkbox = section.querySelector("input");
    const day = get("day"), hour = get("hour");
    const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    const defaults = {hour:Number(section.dataset.defaultHour), timezone:deviceZone};
    if (day) defaults.weekday = cadence === "biweekly" ? 0 : 6;
    const preview = section.querySelector(".summary-preview");
    let saved, timeZone;
    for (let i = 0; i < 24; i++) {
        const label = new Date(2026, 0, 1, i).toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
        hour.add(new Option(label, String(i)));
    }
    function closePreview() {
        preview.hidden = true;
        get("preview").setAttribute("aria-expanded", "false");
        get("message").textContent = "";
    }
    function draw() {
        get("schedule").hidden = !checkbox.checked;
        get("zone").textContent = timeZone.replaceAll("_", " ");
        get("local").hidden = timeZone === deviceZone;
        const next = get("next");
        if (next) {
            next.hidden = !saved.starts_on || !section.closest('[data-notifications-enabled="1"]');
            next.textContent = next.hidden ? "" : "Next on " + nextBiweeklyDate(saved);
        }
    }
    function apply(schedule) {
        saved = schedule || defaults;
        if (timeZone !== saved.timezone) closePreview();
        if (day) day.value = saved.weekday;
        hour.value = saved.hour;
        timeZone = saved.timezone;
        draw();
    }
    function changes() {
        const selection = {hour:Number(hour.value), timezone:timeZone};
        if (day) selection.weekday = Number(day.value);
        if (checkbox.checked && (!checkbox.defaultChecked ||
            Object.keys(selection).some(key => selection[key] !== saved[key]))) {
            return selection;
        }
    }
    checkbox.addEventListener("change", draw);
    get("local").addEventListener("click", () => {
        timeZone = deviceZone;
        closePreview();
        draw();
        hour.dispatchEvent(new Event("change"));
    });
    function showPreview(message) {
        const target = get("message");
        if (!section.hasAttribute("data-ranked-summary")) {
            target.textContent = message;
            return;
        }
        // Keep the phone message intact, with emphasis on the two ranking headings.
        target.replaceChildren();
        for (const [index, line] of message.split("\n").entries()) {
            if (index) target.append("\n");
            if (line === "Top stores" || line === "Top categories") {
                const heading = document.createElement("b");
                heading.textContent = line;
                target.append(heading);
            } else {
                target.append(line);
            }
        }
    }
    get("preview").addEventListener("click", async () => {
        if (!preview.hidden) return closePreview();
        // A sticky save confirmation can cover the rankings on a narrow screen.
        if (document.querySelector("[data-push-notifications-status].success:not([hidden])")) {
            setPushNotificationsStatus("");
        }
        const zone = timeZone;
        preview.hidden = false;
        get("preview").setAttribute("aria-expanded", "true");
        get("message").textContent = "Calculating your summary…";
        try {
            const data = await notificationAccountRequest("", {cache:"no-store"}, {[cadence + "_preview"]:zone});
            if (!preview.hidden && zone === timeZone) showPreview(data.message);
        } catch (error) {
            get("message").textContent = error.message;
        }
    });
    apply(JSON.parse(section.dataset.schedule));
    return {key:cadence + "_spending_schedule", apply, changes, reset:() => apply(saved)};
}

function bindPhoneSetup(panel) {
    const setup = panel.querySelector("[data-phone-setup]");
    const enabled = () => panel.dataset.notificationsEnabled === "1";
    const openSetup = panel.querySelector("[data-open-phone-setup]");
    panel.querySelector("[data-email-phone-setup]").addEventListener("click", () => {
        if (enabled()) return openSetup.click();
        const enablePush = panel.querySelector("[data-push-notifications-enable]");
        enablePush.focus({preventScroll:true});
        enablePush.scrollIntoView({block:"center"});
    });
    openSetup.addEventListener("click", () => {
        setup.open = true;
        setup.querySelector("summary").focus({preventScroll:true});
        setup.scrollIntoView({block:"center"});
    });
    const code = setup.querySelector("[data-phone-code]");
    const topic = setup.querySelector("[data-phone-topic]");
    const copy = setup.querySelector("[data-phone-copy]");
    setup.querySelector("[data-phone-test]").addEventListener("click", () => {
        if (panel.getAttribute("aria-busy") !== "true") panel.querySelector("[data-push-notifications-test]").click();
    });
    const update = () => {
        topic.textContent = panel.dataset.notificationTopic || "";
        code.hidden = true;
        code.removeAttribute("src");
        if (!enabled()) setup.open = false;
        if (!setup.open || !topic.textContent) return;
        const query = new URLSearchParams({viewer_user_id:document.body.dataset.userId, phone_code:"1"});
        code.src = "/account/notifications?" + query;
    };
    code.onload = () => { code.hidden = !setup.open; };
    setup.addEventListener("toggle", update);
    panel.addEventListener("phone:updated", update);
    copy.addEventListener("click", async () => {
        if (!enabled() || !topic.textContent) return;
        try {
            await navigator.clipboard.writeText(topic.textContent);
            setPushNotificationsStatus("Topic copied. Add it in ntfy on your phone.");
        } catch {
            const selection = window.getSelection();
            selection.selectAllChildren(topic);
            setPushNotificationsStatus("Copy the selected topic and add it in ntfy on your phone.", "pending");
        }
    });
}

function bindSummaryAlertTest(panel, {channel, buttonSelector, resultSelector, path}) {
    const push = channel === "push";
    const button = panel.querySelector(buttonSelector);
    if (!button || (!push && button.disabled)) return;
    const label = button.querySelector("span");
    const initialLabel = label.textContent;
    const result = panel.querySelector(resultSelector);
    const status = result.querySelector('[role="status"]');
    const preview = result.querySelector("details");

    function show(state, message) {
        result.hidden = false;
        result.dataset.state = state;
        status.textContent = message;
        // A small phone may have room for the button but not the result below it.
        if (state !== "pending" && button.getBoundingClientRect().top > 0) {
            result.scrollIntoView({block:"nearest"});
        }
    }

    preview.addEventListener("toggle", () => {
        if (preview.open) result.scrollIntoView({block:"nearest"});
    });

    function resetAfter(seconds) {
        const readyAt = Date.now() + seconds * 1000;
        button.dataset.readyAt = String(readyAt);
        function update() {
            if (Number(button.dataset.readyAt) !== readyAt) return;
            const remaining = Math.ceil((readyAt - Date.now()) / 1000);
            if (push) updateEmailPhoneTestButton(panel);
            else button.disabled = remaining > 0;
            label.textContent = remaining > 0 ? "Send again in " + remaining + "s" : initialLabel;
            if (remaining > 0) window.setTimeout(update, 1000);
        }
        update();
    }

    button.addEventListener("click", async () => {
        if (button.disabled) return;
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        label.textContent = "Sending…";
        preview.hidden = true;
        preview.open = false;
        show("pending", push ? "Sending a sample alert to your phone…"
            : "Sending a sample failure alert to your account email…");
        let wait = 0;
        try {
            const response = await notificationAccountRequest(path, {
                method: "POST", body: "{}", cache: "no-store",
                headers: {Accept:"application/json"}, signal: AbortSignal.timeout(push ? 15000 : 45000)
            });
            if (!response.success || !response.preview) throw new TypeError();
            wait = response.retry_after;
            if (push) {
                preview.querySelector("[data-push-test-title]").textContent = response.preview.title;
                preview.querySelector("[data-push-test-message]").textContent = response.preview.message;
                if (response.last_test_notification_label) {
                    panel.querySelector("[data-push-last-test-label]").textContent = response.last_test_notification_label;
                }
                panel.dispatchEvent(new Event("notifications:saved"));
            } else {
                preview.querySelector(".summary-email-copy strong").textContent = response.preview.subject;
                preview.querySelector(".summary-email-copy p").textContent = response.preview.body;
            }
            preview.hidden = false;
            preview.open = push || channel === "phone-failure-email";
            show("success", push ? "Push service accepted the test. Check your phone for the [Test] alert."
                : "Mail server accepted the test email. Check your inbox or spam folder.");
        } catch (error) {
            wait = error.retryAfter || 0;
            if (push) panel.dispatchEvent(new Event("summary-email:push-test-failed"));
            const unknown = push ? "Couldn’t confirm the test push. Check your phone before trying again."
                : "Couldn’t confirm the test email. Check your inbox before trying again.";
            show("error", error instanceof TypeError || error.name === "TimeoutError" ? unknown : error.message);
        } finally {
            button.removeAttribute("aria-busy");
            resetAfter(wait);
            if (!push) panel.dispatchEvent(new Event(channel === "email" ? "summary-email:tested" : "phone-failure-email:tested"));
        }
    });
}

function bindPushNotificationsPanel() {
    const panel = document.querySelector("[data-push-notifications-panel]");

    if (!panel || panel.dataset.notificationsBound) return;
    panel.dataset.notificationsBound = "1";
    updatePushNotificationControls(panel, panel.dataset.notificationsEnabled === "1");
    spendingSummaries = Array.from(panel.querySelectorAll("[data-spending-cadence]"), bindSpendingSummary);
    customSpending = bindCustomSpending(panel, notificationAccountRequest, saveNotificationSettings);
    bindPhoneSetup(panel);
    for (const group of panel.querySelectorAll(".alert-retries")) alertRetrySettings(group);
    bindSummaryAlertTest(panel, {
        channel:"email", path:"/summary-failure-email/test",
        buttonSelector:"[data-summary-email-test]", resultSelector:"[data-email-test-result]"
    });
    bindSummaryAlertTest(panel, {
        channel:"push", path:"/summary-failure-email/test-push",
        buttonSelector:"[data-email-phone-test]", resultSelector:"[data-phone-test-result]"
    });
    bindSummaryAlertTest(panel, {
        channel:"phone-failure-email", path:"/summary-phone-failure-email/test",
        buttonSelector:"[data-phone-failure-test]", resultSelector:"[data-phone-failure-test-result]"
    });
    bindSummaryEmailHistory(panel, notificationAccountRequest);
    bindNotificationSync(panel);
    panel.addEventListener("notifications:show", () => checkLocalSubscription(panel));
    window.addEventListener("focus", () => checkLocalSubscription(panel));
    checkLocalSubscription(panel);

    document.querySelectorAll("[data-push-notifications-open]").forEach((button) => {
        button.addEventListener("click", () => {
            if (panel.closest("[data-settings-panel]")) {
                window.openSettingsSection("notifications");
                return;
            }
            if (typeof window.openUserAccountWorkspace === "function") {
                window.openUserAccountWorkspace({
                    targetId: "accountPushNotificationsPanel",
                    updateHash: false,
                    scroll: false,
                });
            }
            panel.hidden = false;
            setPushNotificationsStatus("", "success");
            hideAccountMenuPanels(panel);

            const menu = document.querySelector("[data-account-menu]");
            if (menu) {
                menu.open = false;
            }

            window.requestAnimationFrame(() => {
                panel.scrollIntoView({ behavior: "smooth", block: "start" });
                const firstControl = panel.querySelector("[data-push-notifications-close]");
                if (firstControl) {
                    firstControl.focus({ preventScroll: true });
                }
            });
        });
    });

    const closeButton = panel.querySelector("[data-push-notifications-close]");
    if (closeButton) {
        closeButton.addEventListener("click", () => {
            panel.hidden = true;
            if (typeof window.rememberAccountPanelElement === "function") {
                window.rememberAccountPanelElement(panel, false);
            }
            setPushNotificationsStatus("", "success");
            if (typeof window.scrollToUserAccountProfile === "function") {
                window.scrollToUserAccountProfile("auto");
            }
        });
    }

    panel.querySelector("[data-push-notifications-enable]").addEventListener("click", () => saveNotificationSettings(panel, true));
    panel.querySelector("[data-push-notifications-disable]").addEventListener("click", () => saveNotificationSettings(panel, false));
    panel.querySelector("[data-push-browser-enable]").addEventListener("click", () => enablePushNotifications(panel));
    panel.querySelector("[data-push-device-subscribe]").addEventListener("click", () => subscribeCurrentDeviceToNtfy(panel));

    const testButton = panel.querySelector("[data-push-notifications-test]");
    if (testButton) {
        testButton.addEventListener("click", async () => {
            if (panel.dataset.notificationsEnabled !== "1") {
                setPushNotificationsStatus("Enable push notifications before sending a test notification.", "error");
                return;
            }

            setPushNotificationsBusy(panel, true);
            setPushNotificationsStatus("Sending test notification...", "pending");

            try {
                const result = await notificationAccountRequest("/test", {
                    method: "POST",
                    body: JSON.stringify({})
                });
                applyNotificationSettingsUser(panel, result.user);
                panel.dispatchEvent(new Event("notifications:saved"));
                setPushNotificationsStatus("Notification sent successfully", "success");
            } catch (error) {
                setPushNotificationsStatus(error.message, "error");
            } finally {
                setPushNotificationsBusy(panel, false);
                updatePushNotificationControls(panel, panel.dataset.notificationsEnabled === "1");
            }
        });
    }

    // Batch quick edits. Prevent other actions from returning older preference values
    // before this batch has reached the account.
    let preferenceSaveTimer;
    function flushPreferences() {
        if (!preferenceSaveTimer) return;
        window.clearTimeout(preferenceSaveTimer);
        preferenceSaveTimer = null;
        saveNotificationSettings(panel);
    }
    window.addEventListener("pagehide", flushPreferences);
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) flushPreferences();
    });
    panel.querySelectorAll("[data-notification-preference], [data-keep-reminder-hours], .summary-schedule select, .alert-retries select").forEach(input => {
        input.addEventListener("change", () => {
            const group = input.closest(".alert-retries");
            if (group) alertRetrySettings(group);
            window.clearTimeout(preferenceSaveTimer);
            setPushNotificationsBusy(panel, true, true);
            preferenceSaveTimer = window.setTimeout(flushPreferences, 250);
        });
    });
}

function hideAccountMenuPanels(exceptPanel = null) {
    document.querySelectorAll(
        "#userProfileEditForm, [data-account-notices-panel], [data-usage-dashboard-panel], [data-ai-pantry-panel], [data-chatgpt-models-panel], [data-push-notifications-panel], [data-feedback-support-panel], [data-two-factor-panel], [data-delete-account-panel]"
    ).forEach((panel) => {
        if (panel !== exceptPanel && !panel.closest("[data-settings-panel]")) {
            panel.hidden = true;
        }
    });

    if (typeof window.rememberAccountPanelElement === "function" && exceptPanel) {
        window.rememberAccountPanelElement(exceptPanel, true);
    } else if (typeof window.clearRememberedAccountPanelOpen === "function") {
        window.clearRememberedAccountPanelOpen();
    }
}

function bindTwoFactorPanel() {
    const panel = document.querySelector("[data-two-factor-panel]");

    if (!panel) {
        return;
    }

    const scrollToPanel = (behavior = "smooth") => {
        window.requestAnimationFrame(() => {
            panel.scrollIntoView({ behavior, block: "start" });
            const firstControl = panel.querySelector("[data-two-factor-close]");
            if (firstControl) {
                firstControl.focus({ preventScroll: true });
            }
        });
    };

    const scrollToAccountProfile = (behavior = "smooth") => {
        if (typeof window.scrollToUserAccountProfile === "function") {
            window.scrollToUserAccountProfile(behavior);
            return;
        }

        const target = document.querySelector(".user-account-profile")
            || document.getElementById("userAccountSection");

        if (!target) {
            return;
        }

        const scrollToTarget = (scrollBehavior = behavior) => {
            target.scrollIntoView({ behavior: scrollBehavior, block: "start" });
        };

        window.requestAnimationFrame(() => {
            scrollToTarget();
            window.requestAnimationFrame(() => scrollToTarget("auto"));
            window.setTimeout(() => scrollToTarget("auto"), 120);

            const menuSummary = document.querySelector("[data-account-menu] summary");
            if (menuSummary) {
                menuSummary.focus({ preventScroll: true });
            }
        });
    };

    const clearTwoFactorPanelLocation = () => {
        const url = new URL(window.location.href);
        const hadTwoFactorPanelQuery = url.searchParams.get("account_panel") === "two_factor";
        const hadTwoFactorPanelHash = url.hash === "#accountTwoFactorPanel";

        if (!hadTwoFactorPanelQuery && !hadTwoFactorPanelHash) {
            return;
        }

        if (hadTwoFactorPanelQuery) {
            url.searchParams.delete("account_panel");
        }

        url.hash = "userAccountSection";
        window.history.replaceState({}, document.title, url.toString());
    };

    panel.addEventListener("submit", event => {
        if (event.target.matches("[data-two-factor-return-form]")) {
            window.sessionStorage.setItem(TWO_FACTOR_PANEL_RETURN_KEY, "1");
        }
    });

    const shouldReturnToPanel = (
        window.sessionStorage.getItem(TWO_FACTOR_PANEL_RETURN_KEY) === "1"
        || new URLSearchParams(window.location.search).get("account_panel") === "two_factor"
        || window.location.hash === "#accountTwoFactorPanel"
    );

    if (shouldReturnToPanel && !panel.hidden) {
        window.sessionStorage.removeItem(TWO_FACTOR_PANEL_RETURN_KEY);
        if (!panel.closest("[data-settings-panel]")) scrollToPanel("auto");
    }

    const closeButton = panel.querySelector("[data-two-factor-close]");
    if (closeButton) {
        closeButton.addEventListener("click", () => {
            clearTwoFactorPanelLocation();
            panel.hidden = true;
            if (typeof window.rememberAccountPanelElement === "function") {
                window.rememberAccountPanelElement(panel, false);
            }
            window.sessionStorage.removeItem(TWO_FACTOR_PANEL_RETURN_KEY);
            scrollToAccountProfile("auto");
        });
    }
}

function bindDeleteAccountPanel() {
    const panel = document.querySelector("[data-delete-account-panel]");

    if (!panel) {
        return;
    }

    document.querySelectorAll("[data-delete-account-open]").forEach((button) => {
        button.addEventListener("click", () => {
            if (panel.closest("[data-settings-panel]")) {
                window.openSettingsSection("danger-zone", {targetId: "settingsDangerZonePanel"});
                return;
            }
            panel.hidden = false;
            hideAccountMenuPanels(panel);

            const menu = document.querySelector("[data-account-menu]");
            if (menu) {
                menu.open = false;
            }

            window.requestAnimationFrame(() => {
                panel.scrollIntoView({ behavior: "smooth", block: "start" });
                const firstControl = panel.querySelector("[data-delete-account-close]");
                if (firstControl) {
                    firstControl.focus({ preventScroll: true });
                }
            });
        });
    });

    const closeButton = panel.querySelector("[data-delete-account-close]");
    if (closeButton) {
        closeButton.addEventListener("click", () => {
            panel.hidden = true;
            if (typeof window.rememberAccountPanelElement === "function") {
                window.rememberAccountPanelElement(panel, false);
            }
        });
    }
}

function applyBackendSessionState(session) {
    const indicator = document.querySelector("[data-firebase-connected-indicator]");
    const user = session && session.user ? session.user : null;
    const connected = Boolean(session && session.authenticated && user && user.auth_provider === "firebase");

    if (indicator) {
        indicator.hidden = !connected;
    }

    window.shoppingFirebaseAuthStatus.backendVerified = connected;
}

window.addEventListener("shopping:device-stale-revalidate", async () => {
    try {
        await loadBackendSession();
    } catch (error) {
        console.warn("Could not revalidate Flask auth session after stale report.", error);
    }
});

function firebaseUserProfile(firebaseUser, extra = {}) {
    const providerData = Array.isArray(firebaseUser.providerData) ? firebaseUser.providerData : [];
    const primaryProvider = providerData.find((provider) => provider && provider.providerId) || {};

    return {
        display_name: firebaseUser.displayName || "",
        email: firebaseUser.email || "",
        picture: firebaseUser.photoURL || "",
        provider: primaryProvider.providerId || "",
        ...extra
    };
}

function disableFirebaseAuthForms(message) {
    document.querySelectorAll(
        "[data-firebase-create-form], [data-firebase-sign-in-form], [data-firebase-forgot-form]"
    ).forEach((form) => {
        setBusy(form, true);
        setStatus(form, message || "Firebase Authentication is not ready.", "error");
    });
}

function bindCreateAccountForm() {
    const form = document.querySelector("[data-firebase-create-form]");

    if (!form) {
        return;
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        setStatus(form, "", "");

        const email = formValue(form, "email");
        const password = String((form.elements.password || {}).value || "");
        const confirmPassword = String((form.elements.confirm_password || {}).value || "");

        if (password !== confirmPassword) {
            setStatus(form, "Password and confirm password must match.", "error");
            return;
        }

        setBusy(form, true);
        explicitAuthInProgress = true;
        requestCollapseAllBeforeAuthReload();
        try {
            const credential = await createUserWithEmailAndPassword(auth, email, password);
            const result = await syncFirebaseUser(credential.user, firebaseUserProfile(credential.user, {
                first_name: formValue(form, "first_name"),
                last_name: formValue(form, "last_name"),
                username: formValue(form, "username"),
                email
            }), true, true);
            handleFirebaseBackendLogin(result, form, "Opening your account...");
        } catch (error) {
            cancelCollapseAllBeforeAuthReload();
            setStatus(form, firebaseErrorMessage(error), "error");
            setBusy(form, false);
            explicitAuthInProgress = false;
        }
    });
}

function bindSignInForm() {
    const form = document.querySelector("[data-firebase-sign-in-form]");

    if (!form) {
        return;
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        setStatus(form, "", "");
        setBusy(form, true);
        explicitAuthInProgress = true;
        requestCollapseAllBeforeAuthReload();

        try {
            await setFirebasePersistenceForForm(form);
            const credential = await signInWithEmailAndPassword(
                auth,
                formValue(form, "identity"),
                String((form.elements.password || {}).value || "")
            );
            const result = await syncFirebaseUser(credential.user, firebaseUserProfile(credential.user), true);
            handleFirebaseBackendLogin(result, form, "Signed in. Loading your workspace...");
        } catch (error) {
            cancelCollapseAllBeforeAuthReload();
            setStatus(form, firebaseErrorMessage(error), "error");
            setBusy(form, false);
            explicitAuthInProgress = false;
        }
    });

    const googleButton = form.querySelector("[data-firebase-google-sign-in]");
    if (googleButton) {
        googleButton.addEventListener("click", async () => {
            if (explicitAuthInProgress || deviceSignOut.signal.aborted) return;
            setStatus(form, "Opening Google sign-in…", "");
            setBusy(form, true);
            explicitAuthInProgress = true;
            let signedInUser;
            try {
                requestCollapseAllBeforeAuthReload();
                // Signing out of AI Pantry can leave a Google account signed in.
                googleProvider.setCustomParameters({ prompt: "select_account" });
                // Start the popup in the tap handler. Firebase queues the
                // persistence change, so no storage round trip precedes opening.
                const [persistence, popup] = await Promise.allSettled([
                    setFirebasePersistenceForForm(form),
                    signInWithPopup(auth, googleProvider),
                ]);
                if (popup.status === "rejected") throw popup.reason;
                signedInUser = popup.value.user;
                if (persistence.status === "rejected") throw persistence.reason;
                setStatus(form, "Finishing sign-in…", "");
                const result = await syncFirebaseUser(signedInUser, firebaseUserProfile(signedInUser), true);
                handleFirebaseBackendLogin(result, form, "Signed in with Google. Loading your workspace...");
            } catch (error) {
                // A failed exchange must not leave a provider credential that
                // the next page load can silently exchange for an app session.
                if (signedInUser && auth.currentUser === signedInUser) {
                    try {
                        await signOut(auth);
                    } catch {
                        console.warn("Could not clear the failed Google sign-in.");
                    }
                }
                cancelCollapseAllBeforeAuthReload();
                setStatus(form, firebaseErrorMessage(error), "error");
                setBusy(form, false);
                explicitAuthInProgress = false;
            }
        });
    }
}

function bindForgotPasswordForm() {
    const form = document.querySelector("[data-firebase-forgot-form]");

    if (!form) {
        return;
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        setStatus(form, "", "");
        setBusy(form, true);

        try {
            const email = formValue(form, "identity");
            await sendPasswordResetEmail(auth, email, firebaseEmailActionSettings());
            setStatus(form, "If this account exists, check your email for a reset link.", "success");
        } catch (error) {
            if (error?.code === "auth/user-not-found") {
                setStatus(form, "If this account exists, check your email for a reset link.", "success");
            } else {
                setStatus(form, firebaseErrorMessage(error), "error");
            }
        } finally {
            setBusy(form, false);
        }
    });
}



function bindTwoFactorCancelButton() {
    const button = document.querySelector("[data-firebase-cancel-two-factor]");

    if (!button) {
        return;
    }

    button.addEventListener("click", async (event) => {
        event.preventDefault();
        button.disabled = true;
        requestCollapseAllBeforeAuthReload();

        try {
            await signOut(auth);
        } catch (error) {
            console.warn("Firebase sign-out before canceling two-factor sign-in failed.", error);
        }

        const form = button.form;
        if (form) {
            form.action = button.formAction || form.action;
            form.submit();
        }
    });
}

function bindSettingsPasswordReset() {
    const button = document.querySelector("[data-firebase-change-password]");
    const status = document.querySelector("[data-settings-auth-status]");
    if (!button || !status) return;

    const showStatus = (message, isError = false) => {
        status.classList.toggle("error", isError);
        status.textContent = message;
    };
    const email = (button.dataset.userEmail || "").trim();
    if (!email || !auth || !deviceSignOut) {
        showStatus(!email ? "This account does not have an email address."
            : "Password reset is unavailable. Please reload the page and try again.", true);
        return;
    }

    const label = button.textContent.trim();
    button.disabled = false;
    button.addEventListener("click", async () => {
        if (button.disabled) return;
        button.disabled = true;
        button.textContent = "Sending...";
        showStatus("");
        try {
            await sendPasswordResetEmail(auth, button.dataset.userEmail.trim(), firebaseEmailActionSettings());
            showStatus("Password reset email sent. Check your inbox for instructions.");
        } catch (error) {
            showStatus(firebaseErrorMessage(error, "password-reset"), true);
        } finally {
            button.textContent = label;
            button.disabled = false;
        }
    });
}

function bindAccountDeleteConfirmForm() {
    const form = document.querySelector("[data-firebase-account-delete-confirm-form]");

    if (!form) {
        return;
    }

    form.addEventListener("submit", async (event) => {
        if (form.dataset.firebaseDeleteSubmitting === "1") {
            return;
        }

        event.preventDefault();
        form.dataset.firebaseDeleteSubmitting = "1";
        explicitAuthInProgress = true;
        form.querySelectorAll("button").forEach((button) => {
            button.disabled = true;
        });
        requestCollapseAllBeforeAuthReload();

        try {
            await signOut(auth);
        } catch (error) {
            console.warn("Firebase sign-out before account deletion failed.", error);
        }

        form.submit();
    });
}

function bindFirebaseForms() {
    bindCreateAccountForm();
    bindSignInForm();
    bindForgotPasswordForm();
    bindTwoFactorCancelButton();
    bindAccountDeleteConfirmForm();
}

async function initializeFirebasePage() {
    if (document.querySelector("[data-verify-email]")) return;
    bindPushNotificationsPanel();
    bindTwoFactorPanel();
    bindDeleteAccountPanel();
    bindSettingsPasswordReset();

    if (!deviceSignOut) {
        disableFirebaseAuthForms("Couldn't load sign-in. Check your connection and reload this page.");
        return;
    }
    if (auth) {
        bindFirebaseForms();
        await finishPostTwoFactorDisableSignOut();
    } else {
        disableFirebaseAuthForms("Firebase Authentication could not be initialized.");
    }

    try {
        await loadBackendSession();
    } catch (error) {
        console.warn("Could not load Flask auth session.", error);
    }
}

// A fallback import may have completed after DOMContentLoaded.
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initializeFirebasePage, { once: true });
} else {
    initializeFirebasePage();
}

if (auth && deviceSignOut && !document.querySelector("[data-verify-email]")) {
    let firstAuthState = true;
    onAuthStateChanged(auth, async (firebaseUser) => {
        const initial = firstAuthState;
        firstAuthState = false;
        if (explicitAuthInProgress) {
            return;
        }

        if (needsPostTwoFactorDisableSignOut()) {
            return;
        }

        if (hasAccountActionToken()) {
            return;
        }

        try {
            const session = await loadBackendSession();
            if (explicitAuthInProgress || deviceSignOut.signal.aborted || session.success !== true) return;
            if (session.signed_out || deviceSignOut.blocked()) {
                // A native form or recipe page can sign out without loading the
                // SDK. Discard its remembered user before any automatic login.
                // Later callbacks can be a new sign-in in another tab.
                if (initial && firebaseUser && !session.pending_2fa && !session.authenticated
                    && auth.currentUser === firebaseUser) {
                    await signOut(auth);
                }
                return;
            }

            if (firebaseUser && !session.authenticated && !session.pending_2fa) {
                // Older servers omit this flag. Only restore a remembered user
                // when the server can confirm there was no explicit sign-out.
                if (session.signed_out !== false) return;
                requestCollapseAllBeforeAuthReload();
                const result = await syncFirebaseUser(firebaseUser, firebaseUserProfile(firebaseUser));
                if (explicitAuthInProgress || deviceSignOut.blocked()) return;
                if (result?.requires_verification) {
                    cancelCollapseAllBeforeAuthReload();
                    window.location.replace("/");
                    return;
                }
                if (result && result.requires_2fa) {
                    reloadAccountSection();
                    return;
                }
                navigateToCanonicalHomeAfterAuthentication({ collapseAllBeforeReload: true });
                return;
            }

            if (!firebaseUser && session.user && session.user.auth_provider === "firebase") {
                await deviceSignOut.start();
            }
        } catch (error) {
            console.warn("Firebase auth state sync failed.");
        }
    });
}

window.shoppingFirebaseAuth = {
    app,
    analytics,
    auth,
    googleProvider,
    signOut: () => auth && signOut(auth)
};
