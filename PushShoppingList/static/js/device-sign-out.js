// Loaded on every shell page, including routes that don't load the Firebase SDK.
(() => {
    if (window.shoppingDeviceSignOut) return;
    const key = "shopping-device-sign-out";
    const body = document.body;
    const privatePage = body.hasAttribute("data-private-workspace");
    const serverSignedOut = body.hasAttribute("data-device-signed-out");
    const authRequests = new AbortController();
    let pending = false;
    let leaving = false;
    let openRegistration = false;
    let screen;

    function storedState() {
        try {
            return localStorage.getItem(key);
        } catch {
            return null;
        }
    }

    function record(state) {
        try {
            if (state) localStorage.setItem(key, state);
            else localStorage.removeItem(key);
        } catch {
            // The independent HttpOnly sign-out cookie still guards restoration.
        }
    }

    function blocked() {
        return pending || leaving || serverSignedOut || Boolean(storedState());
    }

    function protect() {
        authRequests.abort();
        if (screen) return;
        document.querySelectorAll("dialog[open]").forEach((dialog) => dialog.close());
        const layout = document.querySelector("[data-app-layout]");
        if (layout) layout.inert = true;
        body.classList.add("auth-sign-out-pending");
        screen = document.createElement("div");
        screen.className = "auth-sign-out-screen";
        screen.setAttribute("data-sign-out-protection", "");
        screen.setAttribute("role", "status");
        screen.innerHTML = '<span class="auth-sign-out-spinner" aria-hidden="true"></span>Signing out…';
        body.append(screen);
    }

    function offerRetry() {
        protect();
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "btn";
        retry.textContent = "Retry sign out";
        retry.addEventListener("click", start);
        screen.replaceChildren("Couldn’t confirm sign out. Check your connection.", retry);
        retry.focus();
    }

    function clearPostSignOutClientState() {
        try {
            ["shoppingTwoFactorPanelReturn", "recipe-edit-page-return-state", "recipe-edit-pending-action",
                "shopping-post-auth-home-reset", "shopping-auth-collapse-all-active"]
                .forEach((name) => sessionStorage.removeItem(name));
            const prefixes = ["extract_closed_", "extract_refreshed_", "item-checked:", "shopping-partial:", "recipe-task-checked:"];
            const scoped = Object.keys(localStorage).filter((name) => prefixes.some((p) => name.startsWith(p)));
            ["scrollY", "user-account-open-panel", "user-account-settings-open", "store-open-panels",
                "shopping-view", "import-recipe-cookbook-destination", "recipe-image-progress-event",
                "shopping-auth-collapse-all-pending", ...scoped].forEach((name) => localStorage.removeItem(name));
        } catch {
            // Navigation and server logout still work without storage.
        }
    }

    function navigateToCanonicalSignInAfterSignOut() {
        if (leaving) return;
        leaving = true;
        protect();
        clearPostSignOutClientState();
        if ("scrollRestoration" in history) history.scrollRestoration = "manual";
        // Only the tab that requested a new account should open registration.
        window.location.replace(openRegistration ? "/?auth=create" : "/");
    }

    async function start() {
        if (pending || leaving) return;
        pending = true;
        record("pending");
        protect();
        if (screen.querySelector("button")) screen.textContent = "Signing out…";
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 15000);
        try {
            window.requestShoppingListAuthCollapseAll?.();
        } catch {
            // Workspace preferences cannot prevent sign out.
        }
        try {
            // Never let an unavailable identity provider prevent server logout.
            // The public page also clears any remembered Firebase user on arrival.
            const clearFirebase = Promise.resolve().then(() => window.shoppingFirebaseAuth?.signOut())
                .catch(() => console.warn("Firebase sign out will be retried on the sign-in page."));
            const response = await fetch("/auth/logout", {
                method: "POST", credentials: "same-origin", redirect: "error",
                keepalive: true,
                headers: { "Content-Type": "application/json" }, body: "{}",
                signal: controller.signal,
            });
            const result = await response.json();
            if (!response.ok || result.success !== true || result.authenticated !== false) {
                throw new Error("Sign out was not confirmed.");
            }
            await Promise.race([clearFirebase, new Promise((resolve) => setTimeout(resolve, 1500))]);
            record("signed-out");
            navigateToCanonicalSignInAfterSignOut();
        } catch {
            if (!leaving) {
                record("failed");
                offerRetry();
            }
        } finally {
            clearTimeout(timeout);
            pending = false;
        }
    }

    function loginCompleted() {
        if (!authRequests.signal.aborted && storedState() === "signed-out") record(null);
    }

    window.shoppingDeviceSignOut = { blocked, start, loginCompleted, signal: authRequests.signal };
    document.addEventListener("click", (event) => {
        if (event.target.closest("[data-add-account]")) {
            document.getElementById("addAccountDialog").showModal();
        }
    });
    document.addEventListener("submit", (event) => {
        if (event.target.matches("[data-add-account-form]")) {
            const choice = event.submitter?.value;
            if (choice !== "create" && choice !== "sign-in") return;
            openRegistration = choice === "create";
        } else if (!event.target.closest("[data-firebase-sign-out-form]")) return;
        event.preventDefault();
        start();
    });

    window.addEventListener("storage", (event) => {
        if (event.key !== key || !event.newValue || leaving) return;
        if (event.newValue === "pending") {
            protect();
        } else if (event.newValue === "failed") {
            offerRetry();
        } else {
            navigateToCanonicalSignInAfterSignOut();
        }
    });
    window.addEventListener("pageshow", (event) => {
        if (event.persisted && privatePage) {
            protect();
            window.location.reload();
        }
    });

    const state = storedState();
    if (serverSignedOut && !privatePage && state !== "signed-out") {
        record("signed-out");
    } else if (state === "pending" || state === "failed") {
        // Never silently restore a private page after an interrupted logout.
        offerRetry();
    } else if (body.hasAttribute("data-explicit-login-completed") && !serverSignedOut) {
        loginCompleted();
    }
})();
