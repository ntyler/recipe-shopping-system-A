(() => {
    "use strict";
    const bell = document.getElementById("notificationBell");
    if (!bell) return;
    const {viewer, endpoint, home} = bell.dataset;
    const badge = bell.querySelector(".notice-badge");
    const menu = document.getElementById("notificationPopover");
    const page = document.getElementById("notificationsPage");
    const center = document.getElementById("notificationCenter");
    const boxes = [menu, center].filter(Boolean);
    const search = center?.querySelector("input");
    const category = center?.querySelector("select");
    const more = center?.querySelector("[data-notice-more]");
    const template = document.getElementById("notificationItem");
    const rendered = new WeakMap();
    const pageSize = 20;
    const pollInterval = 15000;
    const syncKey = "ai-pantry:notifications:" + viewer;
    const relative = new Intl.RelativeTimeFormat("en", {numeric:"auto", style:"short"});
    let snapshot;
    let state = "all";
    let limit = pageSize;
    let loading = false;
    let writing = false;
    let pending = false;
    let revision = 0;
    let searchTimer;
    let channel;

    let drawerFilter = 'all';
    const sessionRead = new Set();
    let scanEvents = [];
    function close(restore = false) {
        if (!menu.hidden) window.shoppingWorkspace?.close(restore);
    }
    bell.addEventListener('click', () => {
        window.shoppingWorkspace?.toggle(menu, bell);
        if (!menu.hidden) refresh();
    });
    for (const button of menu.querySelectorAll('[data-filter]')) {
        button.onclick = () => {
            drawerFilter = button.dataset.filter;
            for (const tab of menu.querySelectorAll('[data-filter]'))
                tab.setAttribute('aria-pressed',String(button===tab));
            if (snapshot) render(snapshot);
        };
    }
    document.addEventListener('shopping:scans', e => {
        scanEvents = e.detail.filter(s=>s.outcome==='review'||s.outcome==='conflict').map(s=>({
            id:s.key, category:'scan', created_at:new Date(s.stamp*1000).toISOString(), expires:s.expires,
            title:s.ingredient+(s.outcome==='conflict'?' · Conflict found':' needs review'),
            subject:s.unclear.length ? 'Photo '+s.unclear.join(', ')+' unclear · '+s.title : s.title,
            reference:'View scan', unread:!sessionRead.has(s.key)
        }));
        if (snapshot) render(snapshot);
    });

    function updateTime(time) {
        const stamp = Date.parse(time.dateTime);
        if (!Number.isFinite(stamp)) {
            time.textContent = "Date unavailable";
            return;
        }
        const seconds = Math.max(0, (Date.now() - stamp) / 1000);
        const unit = [[31536000,"year"], [2592000,"month"], [86400,"day"], [3600,"hour"], [60,"minute"]]
            .find(([size]) => seconds >= size);
        const label = unit ? relative.format(-Math.floor(seconds / unit[0]), unit[1]) : "Just now";
        time.title = new Date(stamp).toLocaleString();
        time.textContent = label;
        time.setAttribute("aria-label", label + ", " + time.title);
    }

    function buildRow(event, full) {
        const row = template.content.firstElementChild.cloneNode(true);
        const link = row.querySelector("a");
        const admin = event.view === "admin";
        const target = (admin ? "admin-feedback-" : "feedback-") + encodeURIComponent(event.ticket);
        row.dataset.noticeId = event.id;
        row.classList.toggle("is-unread", event.unread);
        row.querySelector(".notice-dot").hidden = !event.unread;
        row.querySelector("[data-notice-source]").textContent = admin ? "Admin Queue" : "My Tickets";
        row.querySelector("strong").textContent = event.title;
        row.querySelector(".notice-subject").textContent = event.reference + " · " + event.subject;
        const time = row.querySelector("time");
        time.dateTime = event.created_at;
        updateTime(time);
        link.href = (page ? "" : home) + "#" + target;
        if (event.category && event.category!=="support") {
            row.dataset.kind = event.category;
            row.querySelector(".notice-symbol").textContent = {meal:"▦",price:"↓",scan:"!"}[event.category];
            row.querySelector("[data-notice-source]").textContent = event.reference;
            row.querySelector(".notice-subject").textContent = event.subject;
            link.href = event.category === 'meal' ? home+'#mealPlannerPage' : '#';
            link.addEventListener('click', async e => {
                e.preventDefault();
                if (event.category !== 'scan') {
                    try {
                        const current = await (await fetch(endpoint,{cache:'no-store'})).json();
                        if (current.viewer !== viewer || !current.drawer?.some(r=>r.id===event.id)) throw Error();
                    } catch {
                        showError("This update is no longer available. Refresh your inbox.");
                        return;
                    }
                }
                if (event.unread) await acknowledge([event.id]);
                close();
                window.shoppingWorkspace?.follow(event);
            });
        } else if (page && window.feedbackTickets) {
            link.addEventListener("click", e => {
                if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.defaultPrevented) return;
                e.preventDefault();
                close();
                window.feedbackTickets.openNotification(target);
            });
        }
        if (event.unread) {
            const button = document.createElement("button");
            button.type = "button";
            button.dataset.noticeRead = event.id;
            button.textContent = "Mark as read";
            button.setAttribute("aria-label", "Mark as read · " + event.reference + " · " + event.title);
            row.append(button);
        }
        return row;
    }

    function showList(box, events) {
        const list = box.querySelector("[data-notice-list]");
        // Polling should leave keyboard focus and scroll positions intact.
        const signature = events.length ? JSON.stringify(events) : null;
        if (signature && rendered.get(list) === signature) {
            list.querySelectorAll("time").forEach(updateTime);
            return;
        }
        rendered.set(list, signature);
        const focused = list.contains(document.activeElement) ? document.activeElement : null;
        const id = focused?.closest(".notice-row")?.dataset.noticeId;
        const rows = events.map(event => buildRow(event, box === center));
        if (!rows.length) {
            const empty = document.createElement("p");
            empty.className = "notice-empty";
            empty.textContent = box === center && search.value.trim() ? "No notifications match your search."
                : state === "unread" && !snapshot.unread_count ? "You’re all caught up."
                : !snapshot.total ? "No notifications yet."
                : "No notifications match these filters.";
            rows.push(empty);
        }
        list.replaceChildren(...rows);
        if (id) {
            const row = rows.find(el => el.dataset.noticeId === id);
            (row?.querySelector(focused.tagName) || row?.querySelector("a") || rows[0]?.querySelector("a")
                || search || bell).focus({preventScroll:true});
        }
    }

    function showError(message = "") {
        for (const box of boxes) {
            const error = box.querySelector("[data-notice-error]");
            error.hidden = !message;
            error.textContent = message;
            if (message) {
                const retry = document.createElement("button");
                retry.type = "button";
                retry.textContent = "Refresh";
                retry.addEventListener("click", refresh);
                error.append(retry);
                if (!snapshot) box.querySelector("[data-notice-list]").replaceChildren();
            }
        }
    }

    function render(data) {
        snapshot = data;
        scanEvents = scanEvents.filter(e=>e.expires*1000>Date.now());
        const count = data.unread_count + scanEvents.filter(e=>e.unread).length;
        badge.textContent = count > 99 ? "99+" : String(count);
        badge.hidden = count === 0;
        menu.querySelector("[data-notice-unread]").textContent = count ? count + " unread" : "";
        bell.title = count ? "Notifications, " + count + " unread" : "Notifications";
        bell.setAttribute("aria-label", bell.title);
        for (const box of boxes) {
            const all = box.querySelector("[data-notice-all]");
            if (!count && document.activeElement === all) (box === menu ? bell : search).focus();
            all.hidden = !count;
        }
        const events = [...scanEvents,...(data.drawer || data.recent)].sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at));
        showList(menu, events.filter(e=>drawerFilter==="all" || e.unread));
        if (center) {
            page.querySelector("[data-notice-count]").textContent = count;
            if (data.items) {
                page.querySelector("[data-notice-preferences]").disabled = !data.preferences;
                if (data.preferences) updateFilters(data);
                showList(center, data.items);
                more.hidden = data.items.length >= data.matches;
            }
        }
        document.dispatchEvent(new CustomEvent("notifications:updated", {detail:data.unread_tickets}));

    }

    function parameters() {
        if (!center || page.hidden) return "";
        const value = category.value;
        const byView = value === "mine" || value === "admin";
        return "?" + new URLSearchParams({state, limit, search:search.value.trim(),
            view:byView ? value : "", topic:byView ? "" : value});
    }

    // Serialize refreshes. A newer filter or read invalidates a pending snapshot.
    async function refresh() {
        if (document.hidden) return;
        const request = ++revision;
        if (loading || writing) {
            pending = true;
            return;
        }
        pending = false;
        loading = true;
        const params = parameters();
        for (const box of boxes) box.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(endpoint + params, {
                cache:"no-store", headers:{Accept:"application/json"}, signal:AbortSignal.timeout(15000)
            });
            if (request !== revision) return;
            if ([401,403].includes(response.status)) return clearSession();
            if (!response.ok) throw new Error();
            const data = await response.json();
            if (request !== revision || params !== parameters()) return;
            if (!data.ok || !Array.isArray(data.recent)) throw new Error();
            if (data.viewer !== viewer) return clearSession();
            showError();
            render(data);
        } catch {
            if (request === revision) showError("Couldn’t load notifications.");
        } finally {
            loading = false;
            for (const box of boxes) box.removeAttribute("aria-busy");
            if (pending) refresh();
        }
    }

    function clearSession() {
        scanEvents = [];
        render({recent:[], items:[], unread_count:0, matches:0, unread_tickets:{mine:{},admin:{}}, views:[]});
        page?.querySelector("#noticePreferences")?.close();
        snapshot = null;
        showError("Sign in again to view notifications.");
    }

    function changed() {
        if (channel) channel.postMessage("refresh");
        else {
            try { localStorage.setItem(syncKey, String(Date.now())); } catch { /* Polling remains available. */ }
        }
        refresh();
    }

    async function postUpdate(path, body) {
        if (writing || !snapshot) return false;
        writing = true;
        ++revision;
        for (const box of boxes) box.setAttribute("aria-busy", "true");
        let saved = false;
        try {
            const response = await fetch(endpoint + path, {
                method:"POST", headers:{"Content-Type":"application/json", "X-CSRF-Token":snapshot.csrf},
                body:JSON.stringify(body), signal:AbortSignal.timeout(15000)
            });
            saved = response.ok && (await response.json()).ok;
            return saved;
        } catch {
            return false;
        } finally {
            writing = false;
            for (const box of boxes) box.removeAttribute("aria-busy");
            if (saved) changed();
            else if (pending) refresh();
        }
    }

    async function acknowledge(ids) {
        if (writing || !snapshot) return;
        const wanted = new Set(ids);
        for (const event of scanEvents) {
            if (wanted.delete(event.id)) {
                event.unread = false;
                sessionRead.add(event.id);
            }
        }
        render(snapshot);
        ids = [...wanted];
        if (!ids.length) return;
        if (!await postUpdate("", {ids})) showError("Couldn’t mark notifications as read. Try again.");
    }

    function updateFilters(data) {
        for (const button of center.querySelectorAll("[data-notice-state]")) {
            button.querySelector("span").textContent = data.counts[button.dataset.noticeState];
        }
        const options = data.preferences.filter(pref => data.topics.includes(pref.key));
        const signature = JSON.stringify([data.views, options.map(option => option.key)]);
        if (rendered.get(category) !== signature) {
            rendered.set(category, signature);
            const previous = category.value;
            category.replaceChildren(new Option("All categories", ""));
            if (data.views.length > 1) {
                category.add(new Option("My Tickets", "mine"));
                category.add(new Option("Admin Queue", "admin"));
            }
            for (const pref of options) category.add(new Option(pref.label, pref.key));
            category.value = previous;
            if (previous && !category.value) refresh();
        }
        category.hidden = options.length < 2;
    }

    function bindPreferences() {
        const dialog = page.querySelector("#noticePreferences");
        const open = page.querySelector("[data-notice-preferences]");
        const form = dialog.querySelector("form");
        const error = dialog.querySelector('[role="alert"]');
        const submit = form.querySelector('[type="submit"]');
        const confirmation = page.querySelector("[data-notice-confirmation]");
        const description = confirmation.textContent;
        let initial;
        let confirmationTimer;
        open.addEventListener("click", () => {
            if (!snapshot?.preferences) return;
            initial = snapshot.preferences;
            clearTimeout(confirmationTimer);
            confirmation.textContent = description;
            error.hidden = true;
            form.querySelectorAll(".notice-setting").forEach(row => row.remove());
            for (const section of form.querySelectorAll("fieldset")) {
                const items = initial.filter(pref => pref.view === section.dataset.noticeGroup);
                section.hidden = !items.length;
                for (const pref of items) {
                    const row = form.querySelector("template").content.firstElementChild.cloneNode(true);
                    const input = row.querySelector("input");
                    input.name = pref.key;
                    input.checked = pref.enabled;
                    input.setAttribute("aria-label", pref.label);
                    const help = row.querySelector("small");
                    help.id = "notice-help-" + pref.key;
                    help.textContent = pref.description;
                    input.setAttribute("aria-describedby", help.id);
                    row.querySelector("strong").textContent = pref.label;
                    section.append(row);
                }
            }
            dialog.showModal();
        });
        form.querySelector("[data-notice-defaults]").addEventListener("click", () => {
            for (const input of form.querySelectorAll("input")) input.checked = true;
        });
        form.querySelectorAll("[data-notice-cancel]").forEach(button =>
            button.addEventListener("click", () => dialog.close()));
        dialog.addEventListener("cancel", event => {
            if (submit.disabled) event.preventDefault();
        });
        form.addEventListener("submit", async event => {
            event.preventDefault();
            if (writing) return;
            const patch = {};
            for (const pref of initial) {
                const enabled = form.elements[pref.key].checked;
                if (enabled !== pref.enabled) patch[pref.key] = enabled;
            }
            if (!Object.keys(patch).length) return dialog.close();
            error.hidden = true;
            form.querySelectorAll("button,input").forEach(el => el.disabled = true);
            const saved = await postUpdate("/preferences", {preferences:patch});
            form.querySelectorAll("button,input").forEach(el => el.disabled = false);
            if (saved) {
                // A quick reopen can precede the refresh that follows the save.
                for (const pref of snapshot?.preferences || []) {
                    if (pref.key in patch) pref.enabled = patch[pref.key];
                }
                dialog.close();
                confirmation.textContent = "Notification preferences saved.";
                confirmationTimer = setTimeout(() => { confirmation.textContent = description; }, 4000);
            } else {
                error.textContent = "Couldn’t save your preferences. Please try again.";
                error.hidden = false;
                submit.focus();
            }
        });
    }

    for (const box of boxes) {
        box.addEventListener("click", event => {
            const button = event.target.closest("button");
            if (button?.hasAttribute("data-notice-all")) acknowledge([...(snapshot?.unread_ids||[]),...scanEvents.filter(e=>e.unread).map(e=>e.id)]);
            if (button?.dataset.noticeRead) acknowledge([button.dataset.noticeRead]);
            if (event.target.closest("a") && !event.defaultPrevented) close();
        });
    }

    if (center) {
        bindPreferences();
        const filters = center.querySelectorAll("[data-notice-state]");
        for (const button of filters) {
            button.addEventListener("click", () => {
                state = button.dataset.noticeState;
                for (const el of filters) el.setAttribute("aria-pressed", String(el === button));
                limit = pageSize;
                refresh();
            });
        }
        search.addEventListener("input", () => {
            clearTimeout(searchTimer);
            limit = pageSize;
            searchTimer = setTimeout(refresh, 180);
        });
        category.addEventListener("change", () => { limit = pageSize; refresh(); });
        more.addEventListener("click", () => { limit += pageSize; refresh(); });
        new MutationObserver(() => {
            if (page.hidden) page.querySelector("#noticePreferences").close();
            else refresh();
        })
            .observe(page, {attributes:true, attributeFilter:["hidden"]});
    }

    try {
        channel = new BroadcastChannel(syncKey);
        channel.onmessage = refresh;
    } catch {
        window.addEventListener("storage", e => { if (e.key === syncKey) refresh(); });
    }
    document.addEventListener("notifications:changed", changed);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    // Keep a visible workspace current when the sender is on another account.
    window.setInterval(() => {
        if (!document.hidden && !loading && !writing) refresh();
    }, pollInterval);
    refresh();
})();
