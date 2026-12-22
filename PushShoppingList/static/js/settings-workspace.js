(() => {
    "use strict";
    const workspace = document.querySelector("[data-settings-workspace]");
    if (!workspace || document.body.classList.contains("account-action-token")) return;
    const find = selector => workspace.querySelector(selector);
    const mobile = matchMedia("(max-width: 900px)");
    const region = appMainScrollRegion();
    const profile = find("#userProfileEditForm");
    const profileHost = find('[data-settings-host="userProfileEditForm"]');
    const usage = find("#accountUsageDashboardPanel");
    const support = find("#feedbackSupportSection");
    // Both panels stay mounted so that drafts and selected files survive navigation.
    support?.addEventListener("submit", event => {
        const form = event.target;
        if (event.defaultPrevented) return;
        if (form.getAttribute("aria-busy") === "true") {
            event.preventDefault();
            return;
        }
        form.setAttribute("aria-busy", "true");
        if (event.submitter) event.submitter.disabled = true;
    });
    window.addEventListener("pageshow", event => {
        if (!event.persisted) return;
        support?.querySelectorAll('form[aria-busy="true"]').forEach(form => {
            form.removeAttribute("aria-busy");
            form.querySelectorAll('[type="submit"]').forEach(button => { button.disabled = false; });
        });
    });
    const nav = find(".settings-workspace-nav");
    const notices = find("[data-settings-notices]");
    let menuPosition = 0;
    let lastButton;
    let active;
    let editorDirty = false;

    // Use the current client only. Notification subscriptions are not login sessions.
    const browser = find("[data-settings-browser]");
    if (browser) {
        const ua = navigator.userAgent;
        const agent = /Edg(?:e|A|iOS)?\//.test(ua) ? "Edge" : /Firefox|FxiOS/.test(ua) ? "Firefox" :
            /SamsungBrowser/.test(ua) ? "Samsung Internet" : /Chrome|CriOS/.test(ua) ? "Chrome" :
            /Safari/.test(ua) ? "Safari" : "This browser";
        const platform = /iPhone|iPad|Android|Windows|Macintosh|Linux/.exec(ua)?.[0];
        browser.textContent = [agent, platform].filter(Boolean).join(" · ");
    }

    // Read the published document only on demand. Scope its table of contents
    // to this reader so a heading never replaces the active Settings URL.
    async function loadDocument(panel) {
        if (!panel.dataset.legalUrl || panel.dataset.documentState) return;
        const content = panel.querySelector("[data-legal-content]");
        panel.dataset.documentState = "loading";
        content.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(panel.dataset.legalUrl);
            if (!response.ok || response.redirected) throw new Error();
            const doc = new DOMParser().parseFromString(await response.text(), "text/html");
            const article = doc.querySelector("article.public-legal-article");
            const title = article?.querySelector("h1");
            if (!title) throw new Error();
            // The panel's short title stays mounted and owns focus while the article loads.
            title.remove();
            const prefix = panel.id + "-";
            for (const element of article.querySelectorAll("[id]")) element.id = prefix + element.id;
            for (const element of article.querySelectorAll("[aria-labelledby]")) {
                element.setAttribute("aria-labelledby", prefix + element.getAttribute("aria-labelledby"));
            }
            for (const link of article.querySelectorAll('a[href^="#"]')) {
                const id = link.hash.slice(1);
                link.href = panel.dataset.legalUrl + "#" + id;
                link.addEventListener("click", event => {
                    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
                    const heading = document.getElementById(prefix + id);
                    if (!heading) return;
                    event.preventDefault();
                    heading.tabIndex = -1;
                    heading.focus({preventScroll: true});
                    heading.scrollIntoView({block:"start"});
                });
            }
            content.replaceChildren(article);
            panel.dataset.documentState = "loaded";
        } catch {
            delete panel.dataset.documentState;
            const retry = document.createElement("button");
            retry.type = "button";
            retry.textContent = "Try again";
            retry.onclick = () => loadDocument(panel);
            content.replaceChildren("Couldn’t load this document. ", retry);
        } finally {
            content.removeAttribute("aria-busy");
        }
    }

    function toggle(id, open) {
        const editor = id === "userProfileEditForm";
        if (open === false && editor && editorDirty) {
            if (!confirm("Discard your unsaved profile changes?")) return false;
            profile.reset();
            editorDirty = false;
        }
        const section = editor ? "profile" : "usage-billing";
        const targetId = open === false ? (editor ? "settingsProfilePanel" : "settingsUsageBillingPanel") : id;
        openSettingsSection(section, {targetId});
        return false;
    }

    profile?.addEventListener("input", () => { editorDirty = true; });
    profile?.addEventListener("submit", () => { editorDirty = false; });
    window.addEventListener("beforeunload", event => {
        if (!editorDirty) return;
        event.preventDefault();
        event.returnValue = "";
    });
    find("[data-settings-password]")?.addEventListener("click", () => {
        toggle("userProfileEditForm", true);
        requestAnimationFrame(() => {
            const password = profile?.querySelector("[name=password]");
            password?.focus({preventScroll: true});
            password?.scrollIntoView({block: "center"});
        });
    });

    function activate(panel, target, options) {
        const menu = target === workspace.id;
        const wasMenu = workspace.dataset.settingsView === "menu";
        if (wasMenu && !menu && mobile.matches) menuPosition = region.scrollTop;
        workspace.dataset.settingsView = menu ? "menu" : "detail";
        active = panel;
        if (!menu) lastButton = find('[data-settings-section="' + panel.dataset.settingsPanel + '"]');
        const accountMenu = document.querySelector("[data-account-menu]");
        if (accountMenu) closeAccountMenuDropdown(accountMenu);

        // Keep form nodes mounted across switches, including draft values.
        if (profile) {
            profile.hidden = target !== profile.id;
            profileHost.closest("[data-settings-panel]").querySelector(".settings-panel-action").hidden = !profile.hidden;
        }
        if (usage) {
            usage.hidden = target !== usage.id;
            const billing = usage.closest("[data-settings-panel]");
            billing.querySelector(".settings-panel-action").hidden = !usage.hidden;
            billing.querySelector(".settings-summary-grid").hidden = !usage.hidden;
            if (!usage.hidden) scheduleOpenAiUsageDashboardRefresh(0);
        }
        loadDocument(panel);
        requestAnimationFrame(() => {
            if (workspace.hidden || active !== panel) return;
            const showMenu = menu && mobile.matches;
            if (panel.dataset.settingsPanel === "notifications") {
                panel.querySelector("[data-push-notifications-panel]")?.dispatchEvent(new Event("notifications:show"));
            }
            region.scrollTop = showMenu ? menuPosition : 0;
            if (!mobile.matches) {
                const selected = nav.querySelector('[aria-current="page"]');
                if (selected) {
                    const box = selected.getBoundingClientRect();
                    const frame = nav.getBoundingClientRect();
                    if (box.bottom > frame.bottom) nav.scrollTop += box.bottom - frame.bottom + 8;
                    if (box.top < frame.top) nav.scrollTop -= frame.top - box.top + 8;
                }
            }
            if (options.scroll === false) return;
            const focus = showMenu ? (lastButton || nav.querySelector("h2")) :
                target === profile?.id ? profile.querySelector("input") :
                    panel.querySelector("h1,h2,h3") || panel;
            if (focus) {
                if (!focus.matches("button,a,input")) focus.tabIndex = -1;
                focus.focus({preventScroll:true});
            }
        });
    }

    if (profile) {
        profile.querySelector("[data-user-profile-close]").textContent = "Cancel";
        profile.querySelector("h3").textContent = "Edit Profile";
    }
    if (usage) usage.querySelector("[data-usage-dashboard-close]").textContent = "View summary";
    const account = document.getElementById("userAccountSection");
    if (account) {
        const security = find('[data-settings-host="accountTwoFactorPanel"]');
        const codes = account.querySelector(".user-two-factor-backup-panel");
        if (notices && !workspace.hidden && !find("#settingsSecurityPanel").hidden) {
            if (codes && security) security.prepend(codes);
            const messages = account.querySelectorAll(".user-account-messages, [data-two-factor-recovery-link]");
            notices.append(...messages);
        }
    }
    window.settingsWorkspace = {activate, toggle};
})();
