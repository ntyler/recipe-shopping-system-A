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

    function close(restore = false) {
        if (menu.hidden) return;
        menu.hidden = true;
        bell.setAttribute("aria-expanded", "false");
        if (restore) bell.focus();
    }

    function alignMenu() {
        if (menu.hidden) return;
        const header = menu.offsetParent.getBoundingClientRect();
        const anchor = bell.getBoundingClientRect();
        const left = Math.max(8, Math.min(anchor.right - menu.offsetWidth, document.documentElement.clientWidth - menu.offsetWidth - 8));
        menu.style.left = (left - header.left) + "px";
        menu.style.top = (anchor.bottom - header.top + 8) + "px";
        const bottomNav = document.querySelector(".app-mobile-bottom-nav");
        const bottom = bottomNav?.offsetHeight ? bottomNav.getBoundingClientRect().top : innerHeight;
        menu.style.maxHeight = Math.max(120, bottom - anchor.bottom - 20) + "px";
    }

    bell.addEventListener("click", () => {
        if (!menu.hidden) return close(true);
        document.querySelectorAll("[data-account-menu][open]").forEach(el => { el.open = false; });
        menu.hidden = false;
        bell.setAttribute("aria-expanded", "true");
        alignMenu();
        refresh();
    });
    window.addEventListener("resize", alignMenu);
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && !menu.hidden) {
            event.preventDefault();
            close(true);
        }
    });
    for (const event of ["click", "focusin"]) {
        document.addEventListener(event, e => {
            if (!menu.contains(e.target) && !bell.contains(e.target)) close();
        });
    }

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
        if (page && window.feedbackTickets) {
            link.addEventListener("click", e => {
                if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.defaultPrevented) return;
                e.preventDefault();
                close();
                window.feedbackTickets.openNotification(target);
            });
        }
        if (full && event.unread) {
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
            empty.textContent = !snapshot.total ? "No notifications yet."
                : state === "unread" && !snapshot.unread_count ? "You’re all caught up."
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
        const count = data.unread_count;
        badge.textContent = count > 99 ? "99+" : String(count);
        badge.hidden = count === 0;
        bell.title = count ? "Notifications, " + count + " unread" : "Notifications";
        bell.setAttribute("aria-label", bell.title);
        for (const box of boxes) {
            const all = box.querySelector("[data-notice-all]");
            if (!count && document.activeElement === all) (box === menu ? bell : search).focus();
            all.hidden = !count;
        }
        showList(menu, data.recent);
        if (center) {
            page.querySelector("[data-notice-count]").textContent = count;
            category.hidden = data.views.length < 2 && !category.value;
            if (data.items) {
                showList(center, data.items);
                more.hidden = data.items.length >= data.matches;
            }
        }
        document.dispatchEvent(new CustomEvent("notifications:updated", {detail:data.unread_tickets}));
        alignMenu();
    }

    function parameters() {
        if (!center || page.hidden) return "";
        return "?" + new URLSearchParams({state, limit, search:search.value.trim(), view:category.value});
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
        render({recent:[], items:[], unread_count:0, matches:0, unread_tickets:{mine:{},admin:{}}, views:[]});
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

    async function acknowledge(ids) {
        if (writing || !ids?.length || !snapshot) return;
        writing = true;
        ++revision;
        for (const box of boxes) box.setAttribute("aria-busy", "true");
        let saved = false;
        try {
            const response = await fetch(endpoint, {
                method:"POST", headers:{"Content-Type":"application/json", "X-CSRF-Token":snapshot.csrf},
                body:JSON.stringify({ids}), signal:AbortSignal.timeout(15000)
            });
            if (!response.ok || !(await response.json()).ok) throw new Error();
            saved = true;
        } catch {
            showError("Couldn’t mark notifications as read. Try again.");
        } finally {
            writing = false;
            for (const box of boxes) box.removeAttribute("aria-busy");
            if (saved) changed();
            else if (pending) refresh();
        }
    }

    for (const box of boxes) {
        box.addEventListener("click", event => {
            const button = event.target.closest("button");
            if (button?.hasAttribute("data-notice-all")) acknowledge(snapshot?.unread_ids);
            if (button?.dataset.noticeRead) acknowledge([button.dataset.noticeRead]);
            if (event.target.closest("a")) close();
        });
    }

    if (center) {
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
        new MutationObserver(() => { if (!page.hidden) refresh(); })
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
    window.setInterval(refresh, 45000);
    refresh();
})();
