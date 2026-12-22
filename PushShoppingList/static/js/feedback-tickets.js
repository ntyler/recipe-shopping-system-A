(() => {
    "use strict";
    const desk = document.querySelector("[data-ticket-workspace]");
    if (!desk) return;
    const thread = desk.querySelector("[data-desk-thread]");
    const alert = desk.querySelector(".desk-alert");
    const create = desk.querySelector("#feedbackForm");
    const lists = [...desk.querySelectorAll("[data-desk-list]")];
    const tabs = [...desk.querySelectorAll("[data-desk-tab]")];
    const headers = {"X-Requested-With":"XMLHttpRequest", "X-Feedback-Workspace":"tickets"};
    const drafts = new Map();
    let current = "mine";
    let version = 0;
    let pending = "";
    let lastRow;

    function filter(list) {
        const controls = [...list.querySelectorAll("[data-filter]")];
        const query = Object.fromEntries(controls.map(el => [el.dataset.filter, el.value.trim()]));
        const rows = [...list.querySelectorAll("[data-feedback-ticket]")];
        const holder = list.querySelector(".desk-rows");
        const order = query.sort === "asc" ? 1 : -1;
        rows.sort((a,b) => order * (Date.parse(a.dataset.updated) - Date.parse(b.dataset.updated)));
        let count = 0;
        for (const row of rows) {
            row.hidden = ["status", "priority", "category", "agent"].some(key =>
                query[key] && query[key] !== row.dataset[key]) ||
                Boolean(query.search && !row.textContent.toLowerCase().includes(query.search.toLowerCase()));
            if (!row.hidden) count++;
            holder.append(row);
        }
        list.querySelector(".desk-filters").hidden = !rows.length;
        const empty = list.querySelector(".feedback-empty");
        empty.hidden = count > 0;
        empty.textContent = rows.length ? "No tickets match these filters." : "No tickets yet. Submit a ticket to start a conversation.";
        const unread = list.querySelectorAll(".desk-unread:not([hidden])").length;
        list.querySelector("[data-result-count]").textContent = rows.length
            ? (count === rows.length ? count : count + " of " + rows.length) +
                (rows.length === 1 ? " ticket" : " tickets") + (unread ? " · " + unread + " unread" : "") : "";
        list.querySelector("[data-reset]").hidden = controls.every(el => el.value === (el.dataset.filter === "sort" ? "desc" : ""));
        const tab = tabs.find(el => el.dataset.deskTab === list.dataset.deskList);
        tab.querySelector("span").textContent = rows.length;
        tab.classList.toggle("has-unread", unread > 0);
    }
    for (const list of lists) {
        filter(list);
        const toggle = list.querySelector("[data-filter-toggle]");
        toggle.onclick = () => toggle.setAttribute("aria-expanded", String(toggle.getAttribute("aria-expanded") !== "true"));
        list.addEventListener("input", () => filter(list));
        list.querySelector("[data-reset]").onclick = () => {
            list.querySelectorAll("[data-filter]").forEach(el => { el.value = el.dataset.filter === "sort" ? "desc" : ""; });
            filter(list);
        };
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
        create.hidden = detail || view !== "new";
        thread.hidden = !detail;
        alert.hidden = true;
    }
    function switchView(view, update = true) {
        version++;
        pending = "";
        keepDrafts();
        thread.replaceChildren();
        thread.removeAttribute("aria-busy");
        show(view);
        if (update) appShellUpdateHash("settingsFeedbackPanel", true);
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
            row.querySelector(".desk-unread").hidden = true;
            filter(list);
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

    function position(article, row, list, sent) {
        if (!article.isConnected || !article.getClientRects().length) return;
        const log = article.querySelector(".desk-log");
        const unread = log.querySelector("[data-unread]");
        if (!sent && unread) log.scrollTop = unread.offsetTop - 12;
        else log.scrollTop = log.scrollHeight;
        if (!sent) {
            article.querySelector("[data-back]").focus({preventScroll:true});
            desk.scrollIntoView({block:"start", behavior:"instant"});
        }
        if (desk.clientWidth < 690) {
            if (unread && !sent) unread.scrollIntoView({block:"start",behavior:"instant"});
            else article.querySelector(".desk-main").scrollIntoView({block:"end",behavior:"instant"});
        }
        markRead(article, row, list);
    }

    function updateRow(list, id, html) {
        // Only server-rendered, autoescaped templates enter the document.
        const template = document.createElement("template");
        template.innerHTML = html.trim();
        const row = template.content.firstElementChild;
        const previous = [...list.querySelectorAll("[data-feedback-ticket]")].find(el => el.dataset.ticket === id);
        if (previous) previous.replaceWith(row);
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
            const article = thread.querySelector(".desk-ticket");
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
        } catch {
            if (request !== version) return;
            switchView(view);
            report(sent ? "Saved. Reopen the ticket to see your update." : "Could not open this ticket. Check your connection and access.");
        } finally {
            if (request === version) pending = "";
            if (!pending) thread.removeAttribute("aria-busy");
        }
    }

    function route(target) {
        const match = /^(admin-)?feedback-([a-zA-Z0-9_-]+)$/.exec(target);
        if (match) {
            const view = match[1] ? "admin" : "mine";
            if (thread.firstElementChild?.id !== target) openTicket(match[2], view);
            else resume();
        } else if (!thread.hidden) switchView(current, false);
    }
    function resume() {
        const article = thread.querySelector(".desk-ticket");
        if (article && lastRow) markRead(article, lastRow, lastRow.closest("[data-desk-list]"));
    }
    document.addEventListener("visibilitychange", resume);
    window.feedbackTickets = {route, newTicket: () => switchView("new")};
    desk.addEventListener("click", event => {
        const button = event.target.closest("button");
        if (!button || button.type === "submit") return;
        if (button.dataset.deskTab) switchView(button.dataset.deskTab);
        if (button.hasAttribute("data-feedback-ticket")) {
            const id = button.dataset.ticket;
            appShellUpdateHash((current === "admin" ? "admin-" : "") + "feedback-" + id);
            openTicket(id, current);
        }
        if (button.hasAttribute("data-back")) {
            switchView(current);
            lastRow?.focus();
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
        const error = form.querySelector(".desk-error");
        error.textContent = "";
        try {
            const response = await fetch(form.getAttribute("action"), {method:"POST", headers, body:data});
            const result = await response.json();
            if (!result.ok) error.textContent = result.errors.join(" ");
            else if (form.isConnected) await openTicket(form.closest("article").dataset.ticket, current, true);
        } catch {
            error.textContent = "Could not save changes. Please try again.";
        } finally {
            form.removeAttribute("aria-busy");
            submit.disabled = false;
        }
    });
    desk.addEventListener("ticket-saved", event => {
        if (event.target === create) {
            const id = event.detail.feedback_id;
            appShellUpdateHash("feedback-" + id);
            openTicket(id, "mine");
        } else {
            const article = event.target.closest(".desk-ticket");
            openTicket(article.dataset.ticket, article.dataset.view, true);
        }
    });

})();
