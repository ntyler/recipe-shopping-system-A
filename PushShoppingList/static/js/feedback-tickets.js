(() => {
    "use strict";
    const desk = document.querySelector("[data-ticket-workspace]");
    if (!desk) return;
    const thread = desk.querySelector("[data-desk-thread]");
    const alert = desk.querySelector(".desk-alert");
    const create = desk.querySelector("#feedbackForm");
    const intake = desk.querySelector("[data-intake]");
    const lists = [...desk.querySelectorAll("[data-desk-list]")];
    const queue = desk.querySelector('[data-desk-list="admin"]');
    const tabs = [...desk.querySelectorAll("[data-desk-tab]")];
    const headers = {"X-Requested-With":"XMLHttpRequest", "X-Feedback-Workspace":"tickets"};
    const drafts = new Map();
    let current = "mine";
    let version = 0;
    let pending = "";
    let lastRow;
    let newestFirst = true;

    const relativeTime = new Intl.RelativeTimeFormat("en", {numeric:"auto", style:"short"});
    function updateTimes(container) {
        const now = Date.now();
        for (const time of container.querySelectorAll(".desk-ticket-meta time")) {
            const elapsed = Math.max(0, (now - Date.parse(time.dateTime)) / 1000);
            if (!Number.isFinite(elapsed)) continue;
            const unit = [[31536000, "year"], [2592000, "month"], [86400, "day"], [3600, "hour"], [60, "minute"]]
                .find(([seconds]) => elapsed >= seconds);
            time.querySelector("span").textContent = unit
                ? relativeTime.format(-Math.floor(elapsed / unit[0]), unit[1]) : "Just now";
        }
    }

    const defaultScope = "open";
    const statusScope = status => ["Resolved", "Closed"].includes(status) ? "closed" : "open";
    const preferences = window.feedbackPreferences;
    const initialRouting = queue?.querySelector("[data-filter=routing]")?.value ?? "";
    const config = queue?.querySelector("[data-config]");
    const toggles = queue?.querySelectorAll('[aria-controls="supportConfig"]');

    function setScope(list, scope) {
        list.querySelectorAll("[data-scope]").forEach(button =>
            button.setAttribute("aria-pressed", String(button.dataset.scope === scope)));
    }

    function filter(list) {
        const controls = [...list.querySelectorAll("[data-filter]")];
        const query = Object.fromEntries(controls.map(el => [el.dataset.filter, el.value.trim()]));
        const rows = [...list.querySelectorAll("[data-feedback-ticket]")];
        const holder = list.querySelector(".desk-rows");
        const order = query.sort === "asc" ? 1 : -1;
        rows.sort((a,b) => order * (Date.parse(a.dataset.updated) - Date.parse(b.dataset.updated)));
        const scope = list.querySelector("[data-scope][aria-pressed=true]").dataset.scope;
        const totals = {open:0, closed:0};
        const search = query.search.toLowerCase();
        for (const row of rows) {
            const match = (!list.dataset.account || row.dataset[list.dataset.by] === list.dataset.account) &&
                ["status", "priority", "category", "agent", "routing"].every(key =>
                !query[key] || query[key] === row.dataset[key]) &&
                (!search || Array.from(row.querySelectorAll(".desk-reference, .desk-badge, .desk-row-main, .desk-preview p, .desk-preview dd"))
                    .some(field => field.textContent.toLowerCase().includes(search)));
            if (match) totals[row.dataset.group]++;
            row.hidden = !match || row.dataset.group !== scope;
            holder.append(row);
        }
        const count = totals[scope];
        list.querySelectorAll("[data-scope]").forEach(button =>
            button.querySelector("span").textContent = totals[button.dataset.scope]);
        list.querySelector(".desk-filters").hidden = !rows.length;
        list.querySelector("[data-filter-toggle]").classList.toggle("has-filters",
            Boolean(query.status || query.priority || query.category || query.agent));
        const empty = list.querySelector(".feedback-empty");
        empty.hidden = count > 0;
        empty.textContent = !rows.length ? "No tickets yet. Submit a ticket to start a conversation."
            : query.routing === "human" && scope === "open" && !query.search && !query.status && !query.priority && !query.category && !query.agent
                ? "No tickets need your attention."
            : scope === "open" && totals.closed ? "No open tickets found. Select Closed to see resolved and closed tickets."
            : "No tickets match these filters.";
        const unread = list.querySelectorAll(".desk-row:not([hidden]) .desk-unread:not([hidden])").length;
        list.querySelector("[data-result-count]").textContent = rows.length
            ? (count === rows.length ? count : count + " of " + rows.length) +
                (rows.length === 1 ? " ticket" : " tickets") + (unread ? " · " + unread + " unread" : "") : "";
        list.querySelector("[data-reset]").hidden = !list.dataset.account && scope === defaultScope && controls.every(el => el.value === (el.dataset.filter === "sort" ? "desc" : ""));
        const tab = tabs.find(el => el.dataset.deskTab === list.dataset.deskList);
        tab.querySelector("span").textContent = rows.length;
        tab.classList.toggle("has-unread", !!list.querySelector(".desk-unread:not([hidden])"));
    }
    // A User Management drill-down temporarily replaces the queue filters.
    // Never persist its account ID, searches, drafts, or ticket form fields.
    function saveFilters(list, changed) {
        if (!preferences || list.dataset.account) return;
        const prefix = "feedback_" + list.dataset.deskList + "_";
        const linked = ["scope", "status", "routing"];
        const include = key => !changed || key === changed || (linked.includes(changed) && linked.includes(key));
        const patch = {};
        if (include("scope")) patch[prefix + "scope"] = list.querySelector("[data-scope][aria-pressed=true]").dataset.scope;
        for (const field of list.querySelectorAll("select[data-filter]")) {
            if (include(field.dataset.filter)) patch[prefix + field.dataset.filter] = field.value;
        }
        preferences.save(patch);
    }
    function applyFilters(list, saved, initialize = false) {
        if (list.dataset.account) return;
        const prefix = "feedback_" + list.dataset.deskList + "_";
        const scope = saved[prefix + "scope"];
        let changed = list.querySelector("[data-scope][aria-pressed=true]")?.dataset.scope !== scope;
        if (changed) setScope(list, scope);
        for (const field of list.querySelectorAll("select[data-filter]")) {
            const value = saved[prefix + field.dataset.filter] ?? initialRouting;
            if (field.value === value) continue;
            field.value = value;
            if (field.selectedIndex < 0) field.value = ""; // Former staff member
            changed = true;
        }
        // Avoid moving rows under a focused preview when acknowledging our own save.
        if (initialize || changed) filter(list);
    }
    function setSupportExpanded(expanded) {
        if (!config || config.hidden === !expanded) return;
        config.hidden = !expanded;
        for (const toggle of toggles) toggle.setAttribute("aria-expanded", String(expanded));
    }
    function syncPreferences(saved, initialize = false) {
        for (const list of lists) applyFilters(list, saved, initialize);
        setSupportExpanded(saved.feedback_admin_ai_expanded === true);
        if (newestFirst !== saved.feedback_newest_first) {
            newestFirst = saved.feedback_newest_first;
            const article = thread.querySelector(".desk-ticket");
            if (article) reverseConversation(article);
        }
    }
    function resetFilters(list) {
        delete list.dataset.account;
        const label = list.querySelector("[data-account-filter]");
        if (label) label.hidden = true;
        setScope(list, defaultScope);
        list.querySelectorAll("[data-filter]").forEach(el => { el.value = el.dataset.filter === "sort" ? "desc" : ""; });
        filter(list);
    }
    for (const list of lists) {
        window.interfaceFormats?.localizeTimes(list);
        updateTimes(list);
        if (!preferences) filter(list);
        const toggle = list.querySelector("[data-filter-toggle]");
        const refine = list.querySelector(".desk-refine");
        toggle.onclick = () => {
            refine.hidden = !refine.hidden;
            toggle.setAttribute("aria-expanded", String(!refine.hidden));
        };
        const status = list.querySelector("[data-filter=status]");
        const routing = list.querySelector("[data-filter=routing]");
        list.querySelectorAll("[data-scope]").forEach(button => {
            button.onclick = () => {
                if (routing && routing.value && (routing.value === "ai-resolved") !== (button.dataset.scope === "closed"))
                    routing.value = "";
                if (status.value && statusScope(status.value) !== button.dataset.scope) {
                    status.value = "";
                }
                setScope(list, button.dataset.scope);
                filter(list);
                saveFilters(list, "scope");
            };
        });
        list.addEventListener("input", event => {
            if (!event.target.matches("[data-filter]")) return;
            if (event.target === routing) {
                status.value = "";
                setScope(list, routing.value === "ai-resolved" ? "closed" : "open");
            }
            if (event.target === status && status.value) {
                if (routing) routing.value = "";
                setScope(list, statusScope(status.value));
            }
            filter(list);
            if (event.target.matches("select[data-filter]")) saveFilters(list, event.target.dataset.filter);
        });
        list.querySelector("[data-reset]").onclick = () => {
            const temporary = Boolean(list.dataset.account);
            resetFilters(list);
            if (temporary && preferences) applyFilters(list, preferences.read());
            else saveFilters(list);
        };
    }
    if (preferences) {
        syncPreferences(preferences.read(), true);
        desk.addEventListener("ticket-filters:sync", event => syncPreferences(event.detail));
    }

    let refreshSupportSettings;
    if (config) {
        const button = config.querySelector('[type="submit"]');
        const message = config.querySelector("[data-save-result]");
        const guides = [...config.querySelectorAll("[name=guide]")];
        const readForm = () => ({
            mode: config.elements.mode.value,
            limit: Number(config.elements.limit.value),
            disabled: guides.filter(el => !el.checked).map(el => el.value),
        });
        const signature = ({mode, limit, disabled}) => JSON.stringify([mode, limit, [...disabled].sort()]);
        let saved = signature(readForm());
        let requestId = 0;
        function updateMode(value) {
            const mode = queue.querySelector("[data-ai-mode]");
            if (mode.textContent !== "Unavailable") {
                mode.textContent = [...config.elements.mode.options].find(option => option.value === value).textContent;
                intake.querySelector("[data-ai-consent]").hidden = value === "off";
            }
        }
        // These rules are shared by staff, separate from personal account preferences.
        // Never replace an unsaved edit or accept a read started before a local save.
        refreshSupportSettings = async () => {
            if (document.hidden || queue.closest("[hidden]") || button.disabled) return;
            const id = ++requestId;
            const viewer = document.body.dataset.userId;
            const url = new URL(config.action);
            url.searchParams.set("viewer_user_id", viewer);
            try {
                const response = await fetch(url, {cache:"no-store"});
                if (!response.ok) return;
                const result = await response.json();
                if (id !== requestId || result.viewer !== viewer) return;
                const next = result.settings;
                if (signature(next) === saved) return;
                if (signature(readForm()) !== saved) {
                    message.textContent = "Support settings changed elsewhere. Reload to see them or save to replace them.";
                    return;
                }
                config.elements.mode.value = next.mode;
                config.elements.limit.value = next.limit;
                for (const guide of guides) guide.checked = !next.disabled.includes(guide.value);
                saved = signature(readForm());
                updateMode(next.mode);
                message.textContent = "Support settings updated.";
            } catch { /* Keep the current form until the next refresh. */ }
        };
        document.addEventListener("visibilitychange", refreshSupportSettings);
        for (const event of ["focus", "online", "pageshow"]) window.addEventListener(event, refreshSupportSettings);
        setInterval(refreshSupportSettings, 60000);
        function toggleSupportSettings() {
            const expanded = config.hidden;
            setSupportExpanded(expanded);
            preferences?.save({feedback_admin_ai_expanded: expanded});
            if (expanded) refreshSupportSettings();
        }
        for (const toggle of toggles) toggle.addEventListener("click", toggleSupportSettings);
        config.addEventListener("submit", async event => {
            event.preventDefault();
            if (button.disabled) return;
            requestId++;
            const data = new FormData(config);
            const submitted = readForm();
            button.disabled = true;
            message.textContent = "Saving…";
            try {
                const response = await fetch(config.action, {method:"POST", headers, body:data});
                const result = await response.json();
                if (!result.ok) {
                    message.textContent = result.errors.join(" ");
                    return;
                }
                saved = signature(submitted);
                updateMode(submitted.mode);
                message.textContent = "Settings saved.";
            } catch {
                message.textContent = "Could not save settings. Please try again.";
            } finally {
                button.disabled = false;
            }
        });
    }

    // Preserve actual form nodes so drafts keep verified files. Private notes
    // never share a textarea, picker or draft key with public replies.
    function keepDrafts() {
        const article = thread.firstElementChild;
        if (!article?.dataset.ticket) return;
        for (const form of article.querySelectorAll("[data-compose]")) {
            if (form.querySelector("textarea").value || form.querySelector("[data-files] .feedback-file")) {
                drafts.set(article.id + "/" + form.dataset.compose, form);
            }
        }
    }
    function show(view, detail = false) {
        current = view;
        for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.deskTab === view));
        for (const list of lists) list.hidden = detail || list.dataset.deskList !== view;
        intake.hidden = detail || view !== "new";
        thread.hidden = !detail;
        if (!detail) updateTimes(desk);
        if (!detail && view === "admin") refreshSupportSettings?.();
        alert.hidden = true;
    }
    function switchView(view, update = true) {
        version++;
        pending = "";
        keepDrafts();
        thread.replaceChildren();
        thread.removeAttribute("aria-busy");
        show(view);
        if (view === "new") intake.dispatchEvent(new Event("intake-open"));
        if (update) appShellUpdateHash("settingsFeedbackPanel", true);
    }
    function preferredTab() {
        return queue && preferences?.read().feedback_admin_tab === "admin" ? "admin" : "mine";
    }
    function selectTab(view) {
        switchView(view);
        // Only an explicit list choice changes the default. Links and temporary views don't.
        if (queue && (view === "mine" || view === "admin") && view !== preferredTab()) {
            preferences?.save({feedback_admin_tab: view});
        }
    }
    function report(message) {
        alert.textContent = message;
        alert.hidden = false;
    }

    async function markRead(article, row, list) {
        if (!article.dataset.through || !article.getClientRects().length || document.hidden) return;
        const through = article.dataset.through;
        article.dataset.through = "";
        try {
            const response = await fetch("/feedback/" + encodeURIComponent(article.dataset.ticket) + "/mark-read", {
                method:"POST", headers, body:new URLSearchParams({view:article.dataset.view, through})
            });
            if (!(await response.json()).ok) throw new Error();
            if (row.isConnected && list) {
                row.querySelector(".desk-unread").hidden = true;
                filter(list);
            }
            document.dispatchEvent(new Event("notifications:changed"));
        } catch {
            article.dataset.through = through;
            if (article.isConnected) report("Could not mark this conversation read. Reopen it to try again.");
        }
    }

    // Only reset the disclosure when switching between the two layouts.
    let narrow = desk.clientWidth < 690;
    new ResizeObserver(() => {
        if (!desk.clientWidth) return;
        const next = desk.clientWidth < 690;
        const details = thread.querySelector(".desk-details");
        if (details && next !== narrow) details.open = !next;
        narrow = next;
    }).observe(desk);

    // Reverse the actual entries so keyboard navigation follows the displayed order.
    function reverseConversation(article) {
        const log = article.querySelector(".desk-log");
        const unread = log.querySelector("[data-unread]");
        const firstUnread = newestFirst ? unread?.nextElementSibling : unread?.previousElementSibling;
        unread?.remove();
        log.append(...Array.from(log.children).reverse());
        if (firstUnread) {
            if (newestFirst) firstUnread.after(unread);
            else firstUnread.before(unread);
        }
        const button = article.querySelector("[data-order]");
        button.querySelector("span").textContent = newestFirst ? "Newest first" : "Oldest first";
        button.setAttribute("aria-label", newestFirst ? "Show oldest messages first" : "Show newest messages first");
        log.scrollTop = 0;
    }

    function position(article, row, list, sent) {
        if (!article.isConnected || !article.getClientRects().length) return;
        const log = article.querySelector(".desk-log");
        const unread = log.querySelector("[data-unread]");
        if (!newestFirst && !sent && unread) log.scrollTop = unread.offsetTop - 12;
        else log.scrollTop = newestFirst ? 0 : log.scrollHeight;
        if (!sent) {
            article.querySelector("[data-back]").focus({preventScroll:true});
            desk.scrollIntoView({block:"start", behavior:"instant"});
        }
        if (desk.clientWidth < 690) {
            if (!newestFirst && unread && !sent) unread.scrollIntoView({block:"start",behavior:"instant"});
            else article.querySelector(".desk-main").scrollIntoView({block:newestFirst ? "start" : "end",behavior:"instant"});
        }
        markRead(article, row, list);
    }

    function updateRow(list, id, html) {
        // Only server-rendered, autoescaped templates enter the document.
        const template = document.createElement("template");
        template.innerHTML = html.trim();
        const row = template.content.firstElementChild;
        const previous = [...list.querySelectorAll("[data-feedback-ticket]")].find(el => el.dataset.ticket === id);
        if (previous) {
            row.querySelector(".desk-preview").open = previous.querySelector(".desk-preview").open;
            previous.replaceWith(row);
            if (lastRow === previous) lastRow = row;
        }
        else list.querySelector(".desk-rows").prepend(row);
        filter(list);
        return row;
    }

    async function openTicket(id, view, sent = false) {
        const list = lists.find(el => el.dataset.deskList === view);
        const key = (view === "admin" ? "admin-" : "") + "feedback-" + id;
        if (!list || pending === key) return;
        const request = ++version;
        const wasNote = sent && thread.querySelector('[data-mode="note"][aria-pressed="true"]');
        pending = key;
        if (!sent) {
            keepDrafts();
            thread.textContent = "Loading conversation…";
        }
        show(view, true);
        thread.setAttribute("aria-busy", "true");
        try {
            const response = await fetch("/feedback/" + encodeURIComponent(id) + "/thread?view=" + view, {cache:"no-store"});
            if (!response.ok) throw new Error();
            const result = await response.json();
            if (request !== version) return;
            const row = updateRow(list, id, result.row);
            const other = lists.find(el => el !== list);
            if (other && result.other_row) updateRow(other, id, result.other_row);
            lastRow = row;
            if (sent) keepDrafts();
            thread.innerHTML = result.html;
            window.interfaceFormats?.localizeTimes(thread);
            const article = thread.querySelector(".desk-ticket");
            if (newestFirst) reverseConversation(article);
            const details = article.querySelector(".desk-details");
            details.open = desk.clientWidth >= 690;
            for (const form of article.querySelectorAll("[data-compose]")) {
                const draftKey = article.id + "/" + form.dataset.compose;
                const draft = drafts.get(draftKey);
                if (draft) {
                    draft.hidden = form.hidden;
                    form.replaceWith(draft);
                    drafts.delete(draftKey);
                }
            }
            article.dispatchEvent(new Event("ticket-mounted", {bubbles:true}));
            if (wasNote) article.querySelector('[data-mode="note"]')?.click();
            requestAnimationFrame(() => position(article, row, list, sent));
            return article;
        } catch {
            if (request !== version) return;
            switchView(view);
            report(sent ? "Saved. Reopen the ticket to see your update." : "Could not open this ticket. Check your connection and access.");
        } finally {
            if (request === version) pending = "";
            if (!pending) thread.removeAttribute("aria-busy");
        }
    }

    function route(target, refreshTicket = false) {
        const refresh = preferences?.refresh();
        const match = /^(admin-)?feedback-([a-zA-Z0-9_-]+)$/.exec(target);
        if (match) {
            const view = match[1] ? "admin" : "mine";
            if (refreshTicket || thread.firstElementChild?.id !== target) openTicket(match[2], view);
            else resume();
            return;
        }
        // Returning from another Settings page should keep an in-progress ticket on screen.
        if (current === "new" && !create.hidden) return;
        switchView(preferredTab(), false);
        // A later navigation or a newly opened conversation wins over a slow account refresh.
        const opened = version;
        refresh?.then(() => {
            if (version === opened && current !== preferredTab()) switchView(preferredTab(), false);
        });
    }
    function resume() {
        const article = thread.querySelector(".desk-ticket");
        if (article && lastRow) markRead(article, lastRow, lastRow.closest("[data-desk-list]"));
    }
    document.addEventListener("visibilitychange", resume);
    function showFor(user, kind) {
        if (!queue) return;
        openSettingsSection("feedback-support", {targetId:"settingsFeedbackPanel"});
        switchView("admin", false);
        resetFilters(queue);
        const label = queue.querySelector("[data-account-filter]");
        const assigned = kind === "assigned";
        queue.dataset.account = user.id;
        queue.dataset.by = assigned ? "agent" : "requester";
        label.textContent = (assigned ? "Assigned to " : "Submitted by ") + (user.email || user.name);
        label.hidden = false;
        if (kind === "submitted" && user.submitted > 0 && user.pending === 0) setScope(queue, "closed");
        filter(queue);
    }
    function updateAgents(users) {
        if (!queue) return;
        const select = queue.querySelector('[data-filter="agent"]');
        const selected = select.value;
        const assignee = thread.querySelector('select[name="assigned_to"]');
        const uid = assignee?.value;
        if (assignee) assignee.length = 1;
        select.length = 2;
        for (const user of users) {
            if (user.active && user.admin) {
                select.add(new Option(user.name, user.id));
                assignee?.add(new Option(user.name, user.id));
            }
        }
        if (assignee && uid) {
            assignee.value = uid;
            if (assignee.selectedIndex < 0) assignee.add(new Option("Inactive representative", uid, true, true));
        }
        select.value = selected;
        if (select.selectedIndex < 0) select.value = "";
        filter(queue);
    }
    let refreshVersion = 0;
    document.addEventListener("notifications:updated", async event => {
        const token = ++refreshVersion;
        const request = version;
        const updates = new URLSearchParams();
        for (const list of lists) {
            const view = list.dataset.deskList;
            const unread = new Map(Object.entries(event.detail[view]));
            let changed = false;
            for (const row of list.querySelectorAll("[data-feedback-ticket]")) {
                const indicator = row.querySelector(".desk-unread");
                const hidden = !unread.has(row.dataset.ticket);
                if (indicator.hidden !== hidden) {
                    indicator.hidden = hidden;
                    changed = true;
                }
                if (row.dataset.updated === unread.get(row.dataset.ticket)) unread.delete(row.dataset.ticket);
            }
            if (changed) filter(list);
            for (const id of unread.keys()) updates.append(view, id);
        }
        if (!updates.toString()) return;
        try {
            const response = await fetch("/feedback/rows?" + updates, {cache:"no-store"});
            if (!response.ok) return;
            const result = await response.json();
            if (token !== refreshVersion || request !== version ||
                    result.viewer !== document.getElementById("notificationBell")?.dataset.viewer) return;
            for (const {view, ticket, html} of result.rows) {
                const list = lists.find(el => el.dataset.deskList === view);
                if (list) {
                    const row = updateRow(list, ticket, html);
                    window.interfaceFormats?.localizeTimes(row);
                }
            }
            updateTimes(desk);
        } catch { /* The next inbox refresh retries stale rows. */ }
    });
    function openNotification(targetId) {
        openSettingsSection("feedback-support", {targetId, refreshTicket:true});
    }
    window.feedbackTickets = {route, openNotification, newTicket: () => switchView("new"), showFor, updateAgents};
    desk.addEventListener("click", event => {
        const button = event.target.closest("button");
        if (!button || button.type === "submit") return;
        if (button.dataset.deskTab) selectTab(button.dataset.deskTab);
        if (button.hasAttribute("data-return")) {
            selectTab(button.dataset.return || preferredTab());
            tabs.find(tab => tab.dataset.deskTab === current)?.focus();
        }
        if (button.hasAttribute("data-open-saved")) {
            const id = button.dataset.openSaved;
            appShellUpdateHash("feedback-" + id);
            openTicket(id, "mine");
        }
        if (button.hasAttribute("data-order")) {
            newestFirst = !newestFirst;
            reverseConversation(button.closest(".desk-ticket"));
            preferences?.save({feedback_newest_first:newestFirst});
        }
        if (button.hasAttribute("data-view-ticket")) {
            const id = button.closest("[data-feedback-ticket]").dataset.ticket;
            appShellUpdateHash((current === "admin" ? "admin-" : "") + "feedback-" + id);
            openTicket(id, current);
        }
        if (button.hasAttribute("data-back")) {
            switchView(current);
            if (lastRow && !lastRow.hidden) lastRow.querySelector("[data-view-ticket]").focus();
            else tabs.find(tab => tab.dataset.deskTab === current)?.focus();
        }
        if (button.hasAttribute("data-use-draft")) {
            thread.querySelector('[data-mode="reply"]').click();
            const field = thread.querySelector('[data-compose="reply"] textarea');
            if (!field.value || window.confirm("Replace your reply with the AI draft?")) {
                field.value = thread.querySelector("[data-review-text]").textContent;
                field.dispatchEvent(new Event("input", {bubbles:true}));
                field.focus();
            }
        }
        if (button.dataset.mode) {
            thread.querySelectorAll("[data-mode]").forEach(el =>
                el.setAttribute("aria-pressed", String(el === button)));
            thread.querySelectorAll("[data-compose]").forEach(el => { el.hidden = el.dataset.compose !== button.dataset.mode; });
            thread.querySelector("[data-compose]:not([hidden]) textarea").focus();
        }
        if (button.dataset.jump) {
            const msg = [...thread.querySelectorAll("[data-message]")].find(el => el.dataset.message === button.dataset.jump);
            if (msg) {
                if (desk.clientWidth < 690) thread.querySelector(".desk-details").open = false;
                msg.focus({preventScroll:true});
                msg.scrollIntoView({block:"center"});
            }
        }
    });

    thread.addEventListener("keydown", event => {
        if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.repeat ||
            !event.target.matches("[data-compose] textarea") || !matchMedia("(hover:hover) and (pointer:fine) and (min-width:901px)").matches) return;
        event.preventDefault();
        const form = event.target.form;
        if (!form.querySelector('[type="submit"]').disabled) form.requestSubmit();
    });
    thread.addEventListener("submit", async event => {
        const form = event.target;
        if (!form.matches("[data-manage]")) return;
        event.preventDefault();
        if (form.hasAttribute("aria-busy")) return;
        const data = new FormData(form);
        form.setAttribute("aria-busy", "true");
        const submit = form.querySelector('[type="submit"]');
        submit.disabled = true;
        const aiReply = data.get("action") === "ai_reply";
        const label = submit.textContent;
        if (aiReply) submit.textContent = "Generating…";
        const error = form.querySelector(".desk-error");
        error.textContent = "";
        try {
            const response = await fetch(form.getAttribute("action"), {method:"POST", headers, body:data});
            const result = await response.json();
            if (!result.ok) error.textContent = result.errors.join(" ");
            else {
                document.dispatchEvent(new Event("notifications:changed"));
                if (!form.isConnected) return;
                const article = await openTicket(form.closest("article").dataset.ticket, current, true);
                // The review panel is collapsed on phones. Make a draft or failed attempt visible here too.
                const outcome = aiReply && article?.querySelector("[data-ai-outcome]");
                if (outcome) {
                    const reason = article.querySelector("[data-ai-reason]");
                    if (reason) outcome.textContent = reason.textContent;
                }
            }
        } catch {
            error.textContent = "Could not save changes. Please try again.";
        } finally {
            form.removeAttribute("aria-busy");
            if (aiReply) submit.textContent = label;
            submit.disabled = false;
        }
    });
    desk.addEventListener("ticket-saved", event => {
        // The opposite role may belong to this account, even on the same ticket.
        document.dispatchEvent(new Event("notifications:changed"));
        if (event.target === create) {
            const {feedback_id, row, admin_row} = event.detail;
            for (const list of lists) {
                const html = list.dataset.deskList === "mine" ? row : admin_row;
                if (html) updateRow(list, feedback_id, html);
            }
            updateTimes(desk);
        } else {
            const article = event.target.closest(".desk-ticket");
            openTicket(article.dataset.ticket, article.dataset.view, true);
        }
    });

})();
