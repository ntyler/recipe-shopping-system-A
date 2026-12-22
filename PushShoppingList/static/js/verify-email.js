(() => {
    "use strict";
    const screen = document.querySelector("[data-verify-email]");
    const notice = document.getElementById("verification-notice");
    function status(message, error = false) {
        notice.textContent = message;
        notice.toggleAttribute("data-error", error);
    }

    const confirmation = document.getElementById("verify-link");
    if (confirmation) {
        // The one-time code never travels in a URL to the web server.
        const token = location.hash.slice(1);
        history.replaceState(null, "", location.pathname);
        if (!token) return status("This link is incomplete. Sign in to request another email.", true);
        confirmation.elements.token.value = token;
        confirmation.querySelector("button").disabled = false;
        return;
    }

    const firebase = screen.dataset.provider === "firebase";
    const check = document.getElementById("verify-check");
    const resend = document.getElementById("verify-resend");
    const edit = document.getElementById("verify-edit");
    const change = document.getElementById("verify-change");
    const email = document.getElementById("verify-new-email");
    const send = edit.querySelector("button");
    const back = document.getElementById("verify-back");
    let busy = false;
    let lastCheck = 0;
    let until = Date.now() + Number(screen.dataset.retry) * 1000;
    let timer;

    function updateControls() {
        const wait = Math.max(0, Math.ceil((until - Date.now()) / 1000));
        check.disabled = change.disabled = busy;
        send.disabled = resend.disabled = busy || wait > 0;
        resend.textContent = wait ? "Resend verification email (" + wait + "s)" : "Resend verification email";
        clearTimeout(timer);
        if (wait) timer = setTimeout(updateControls, 1000);
    }

    async function run(action, automatic = false) {
        if (busy || (automatic && Date.now() - lastCheck < 10000)) return;
        busy = true;
        lastCheck = Date.now();
        updateControls();
        const checking = action === "check";
        if (!automatic) status(checking ? "Checking verification…" : "Sending email…");
        try {
            const session = await fetch("/auth/session", { cache: "no-store" }).then(r => r.json());
            if (session.authenticated || session.pending_2fa || !session.requires_verification) {
                location.replace("/");
                return;
            }
            if (checking && !firebase) {
                status("Follow the link in your email. If you verified on another device, sign in again.");
                return;
            }
            let idToken;
            if (firebase) {
                const auth = window.shoppingFirebaseAuth?.auth;
                await auth?.authStateReady?.();
                const user = auth?.currentUser;
                if (!user) {
                    status("Sign in again to check your email. If you changed it, use your new address.", true);
                    return;
                }
                await user.reload();
                idToken = await user.getIdToken(true);
            }
            const response = await fetch(checking ? "/auth/firebase-login" : "/auth/verification", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRF-Token": screen.dataset.csrf },
                signal: window.shoppingDeviceSignOut?.signal,
                body: JSON.stringify({ action, idToken, interactive: true,
                    email: action === "change" ? email.value.trim() : undefined })
            });
            const result = await response.json();
            if (result.retry_after) until = Date.now() + result.retry_after * 1000;
            if (!response.ok || !result.success) {
                status(result.error || "We couldn't verify your account. Please sign in again.", true);
            } else if (checking && !result.requires_verification && (result.user || result.requires_2fa)) {
                if (!result.requires_2fa) window.shoppingDeviceSignOut?.loginCompleted();
                location.replace(result.requires_2fa ? "/#userAccountSection" : "/");
            } else if (checking) {
                status("Your email isn’t verified yet. If the link expired, request a new one.");
            } else if (action === "change") {
                location.replace("/");
            } else {
                status(result.message);
            }
        } catch (error) {
            status(error?.code ? "Sign in again to check your email address." : "Check your connection and try again.", true);
        } finally {
            busy = false;
            updateControls();
        }
    }

    check.addEventListener("click", () => run("check"));
    resend.addEventListener("click", () => run("resend"));
    edit.addEventListener("submit", event => {
        event.preventDefault();
        if (!send.disabled) run("change");
    });
    change.addEventListener("click", () => {
        edit.hidden = !edit.hidden;
        change.setAttribute("aria-expanded", String(!edit.hidden));
        change.textContent = edit.hidden ? "Change email address" : "Cancel change";
        if (!edit.hidden) email.focus();
    });
    back.addEventListener("submit", event => {
        if (!window.shoppingDeviceSignOut) return;
        event.preventDefault();
        window.shoppingDeviceSignOut.start();
    });
    function onReturn() {
        if (document.visibilityState === "visible" && document.readyState === "complete") run("check", true);
    }
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("focus", onReturn);
    window.addEventListener("pageshow", event => { if (event.persisted) onReturn(); });
    updateControls();
})();
