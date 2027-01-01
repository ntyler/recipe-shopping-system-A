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
    const securityPanel = find("[data-security-url]");
    const sessionsPanel = find("[data-sessions-url]");
    let menuPosition = 0;
    let lastButton;
    let active;
    let editorDirty = false;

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

    // Only swap the action forms when the account changes state. A routine refresh
    // must preserve a password or authenticator code the user is currently entering.
    function applySecurityStatus(status) {
        const content = securityPanel.querySelector("[data-two-factor-state]");
        const current = content.dataset.twoFactorState;
        const next = status.two_factor_enabled ? "enabled" :
            !status.two_factor_setup_pending ? "disabled" :
            current === "setup" && status.setup_in_this_session ? "setup" : "pending";
        if (current !== next) {
            const template = securityPanel.querySelector('template[data-two-factor-view="' + next + '"]');
            if (current !== "setup") {
                const previous = document.createElement("template");
                previous.dataset.twoFactorView = current;
                content.querySelectorAll("form").forEach(form => form.reset());
                previous.content.append(...content.childNodes);
                content.after(previous);
            }
            content.replaceChildren(template.content);
            template.remove();
            content.dataset.twoFactorState = next;
            securityPanel.querySelector(".user-two-factor-backup-panel")?.remove();
            securityPanel.querySelector("[data-two-factor-recovery-link]")?.remove();
        }
        const badge = securityPanel.querySelector("[data-two-factor-status]");
        badge.dataset.on = status.two_factor_enabled ? "yes" : "no";
        const label = status.two_factor_enabled ? "Enabled" : status.two_factor_setup_pending ? "Setup in progress" : "Disabled";
        if (badge.textContent.trim() !== label) badge.textContent = label;
        const remaining = content.querySelector("[data-backup-count]");
        if (remaining) remaining.textContent = status.two_factor_backup_codes_remaining;
        const verified = securityPanel.querySelector("[data-verified-status]");
        verified.dataset.on = status.email_verified ? "yes" : "no";
        verified.textContent = status.email_verified ? "Verified" : "Unverified";
        securityPanel.querySelectorAll("[data-security-email]").forEach(el => { el.textContent = status.email; });
        const reset = securityPanel.querySelector("[data-firebase-change-password]");
        if (reset) reset.dataset.userEmail = status.email;
    }

    function sessionTime(node, value) {
        const date = new Date(value);
        const valid = value && Number.isFinite(date.getTime());
        node.closest("div").hidden = !valid;
        if (!valid) return;
        node.dateTime = date.toISOString();
        node.dataset.localTime = "";
        node.textContent = window.interfaceFormats?.dateTime(date) || date.toLocaleString();
    }

    function applySessions(status) {
        const current = status.sessions.find(item => item.current);
        const others = status.sessions.filter(item => !item.current);
        sessionsPanel.querySelector("[data-session-email]").textContent = status.email;
        sessionsPanel.querySelector("[data-settings-browser]").textContent = current.device;
        sessionTime(sessionsPanel.querySelector("[data-session-first]"), current.first_seen);
        sessionTime(sessionsPanel.querySelector("[data-session-signin]"), status.last_sign_in_at);
        const template = sessionsPanel.querySelector("[data-session-entry]");
        const list = sessionsPanel.querySelector("[data-other-sessions]");
        list.replaceChildren(...others.map(item => {
            const row = template.content.cloneNode(true);
            row.querySelector("[data-session-device]").textContent = item.device;
            sessionTime(row.querySelector("[data-session-first]"), item.first_seen);
            sessionTime(row.querySelector("[data-session-last]"), item.last_seen);
            return row;
        }));
        const message = sessionsPanel.querySelector("[data-sessions-message]");
        const text = others.length ? "" : "No other browsers are signed in.";
        if (message.textContent !== text) message.textContent = text;
    }

    let accountRead;
    async function refreshAccountPanel() {
        if (document.hidden || (mobile.matches && workspace.dataset.settingsView === "menu")) return;
        const panel = [securityPanel, sessionsPanel].find(item => item && !item.closest("[hidden]"));
        if (!panel) return;
        accountRead?.abort();
        const read = accountRead = new AbortController();
        try {
            const response = await fetch(panel.dataset.securityUrl || panel.dataset.sessionsUrl, {
                signal: read.signal, cache: "no-store", headers: {Accept: "application/json"},
            });
            if (!response.ok && ![401, 403].includes(response.status)) throw new Error();
            const status = response.ok && !response.redirected ? await response.json() : null;
            if (read.signal.aborted) return;
            if (!status || String(status.user_id) !== document.body.dataset.userId ||
                (panel === securityPanel && status.auth_provider !== panel.dataset.securityProvider) ||
                (panel === sessionsPanel && !status.sessions.some(item => item.current))) {
                panel.querySelector("[data-account-stale]").hidden = false;
                panel.querySelectorAll(".settings-account-block, [data-settings-notices]")
                    .forEach(block => { block.hidden = true; });
                return;
            }
            if (panel === sessionsPanel) applySessions(status);
            else applySecurityStatus(status);
        } catch {
            if (!read.signal.aborted && panel === sessionsPanel) {
                panel.querySelector("[data-sessions-message]").textContent =
                    "Couldn’t refresh sessions. The list may be out of date. We’ll retry automatically.";
            }
        } finally {
            if (accountRead === read) accountRead = null;
        }
    }

    if (securityPanel || sessionsPanel) {
        workspace.querySelectorAll("[data-account-stale] button").forEach(button =>
            button.addEventListener("click", () => location.reload()));
        const channel = "BroadcastChannel" in window ? new BroadcastChannel("ai-pantry-security") : null;
        channel?.addEventListener("message", refreshAccountPanel);
        if (new URLSearchParams(location.search).get("account_panel") === "two_factor" ||
            document.querySelector(".user-two-factor-backup-panel")) channel?.postMessage("refresh");
        document.addEventListener("visibilitychange", refreshAccountPanel);
        window.addEventListener("focus", refreshAccountPanel);
        window.addEventListener("online", refreshAccountPanel);
        window.addEventListener("pageshow", event => { if (event.persisted) refreshAccountPanel(); });
        window.setInterval(refreshAccountPanel, 60000);
        refreshAccountPanel();
    }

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
        if (panel.dataset.settingsPanel === "privacy-storage") panel.dispatchEvent(new Event("receipts:show"));
        requestAnimationFrame(() => {
            if (workspace.hidden || active !== panel) return;
            const showMenu = menu && mobile.matches;
            if (panel === securityPanel || panel === sessionsPanel) refreshAccountPanel();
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
