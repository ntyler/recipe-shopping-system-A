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
    const icons = document.getElementById("shopIcons")?.content;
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

    let summaryStatusTimer;

    function summaryStatus(text, error = false) {
        clearTimeout(summaryStatusTimer);
        for (const box of boxes) {
            let status = box.querySelector("[data-summary-status]");
            if (!status) {
                status = document.createElement("p");
                status.dataset.summaryStatus = "";
                status.setAttribute("role", "status");
                box.querySelector("[data-notice-list]").before(status);
            }
            status.hidden = !text;
            status.textContent = text;
            status.classList.toggle("is-error", error);
        }
        if (text) summaryStatusTimer = setTimeout(() => summaryStatus(""), 10000);
    }

    const deliveryActions = {
        "summary-failure": {
            icon:"shopping-cart", path:"custom-history", channel:"summary", parameter:"summary_attempt",
            view:"View notification history", resend:"Resend push",
            payload:event => ({summary_id:event.summary_id, attempt_id:event.attempt_id})
        },
        "summary-email-failure": {
            icon:"mail", path:"summary-failure-email", channel:"summary-email", parameter:"summary_email",
            view:"View email", resend:"Resend email", payload:event => ({email_id:event.email_id})
        },
        "summary-email-push-failure": {
            icon:"bell", path:"summary-failure-email/push-history", channel:"summary-email-push", parameter:"summary_email_push",
            view:"View push about failed email", resend:"Resend phone alert", payload:event => ({attempt_id:event.attempt_id})
        }
    };

    async function resendSummary(event, button, action) {
        if (writing || !snapshot || button.disabled) return;
        const email = event.category === "summary-email-failure";
        const payload = action.payload(event);
        const label = button.textContent;
        writing = true;
        ++revision;
        button.disabled = true;
        button.textContent = "Resending…";
        summaryStatus("");
        try {
            const response = await fetch("/account/notifications/" + action.path + "/resend?" +
                new URLSearchParams({viewer_user_id:viewer}), {
                method:"POST", cache:"no-store", signal:AbortSignal.timeout(email ? 45000 : 15000),
                headers:{"Content-Type":"application/json", Accept:"application/json"},
                body:JSON.stringify(payload)
            });
            const result = await response.json();
            if (!response.ok || !result.success) {
                summaryStatus(result.errors?.[0] || "Check notification history for the latest result.", true);
            } else {
                const accepted = email ? "Mail server accepted the resend for “" : "ntfy accepted the resend for “";
                summaryStatus(accepted + event.title + "”.");
            }
        } catch {
            summaryStatus(email ? "Resend unconfirmed. Check your inbox and refresh email history."
                : "Resend unconfirmed. Check your phone and refresh history.", true);
        } finally {
            writing = false;
            button.disabled = false;
            button.textContent = label;
            document.dispatchEvent(new CustomEvent(action.channel + ":resent",
                {detail:event.summary_id}));
            changed();
        }
    }

    function summaryFailure(row, link, event, action) {
        row.classList.add("summary-delivery-failure");
        const attemptId = event.email_id ?? event.attempt_id;
        const url = new URL(home, location.href);
        url.searchParams.set("summary_history", event.summary_id);
        url.searchParams.set(action.parameter, attemptId);
        url.hash = "settingsNotificationsPanel";
        link.href = url.href;
        link.addEventListener("click", async e => {
            if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.defaultPrevented) return;
            if (document.querySelector("[data-custom-editor]:not([hidden])")) {
                // Keep an unsaved draft intact when following an alert.
                link.target = "_blank";
                link.rel = "noopener";
                if (event.unread) void acknowledge([event.id]);
                close();
                return;
            }
            e.preventDefault();
            if (event.unread) await acknowledge([event.id]);
            close();
            const open = new CustomEvent(action.channel + ":open-history", {
                cancelable:true, detail:{summaryId:event.summary_id, attemptId}
            });
            if (document.dispatchEvent(open)) location.assign(link.href);
        });
        const label = document.createElement("span");
        label.className = "notice-history-link";
        label.textContent = action.view + " →";
        row.querySelector(".notice-copy").append(label);
        if (event.category === "summary-failure") row.querySelector("[data-notice-source]").textContent = "Spending summary · " + event.reference;
        if (event.can_resend) {
            const resend = document.createElement("button");
            resend.type = "button";
            resend.dataset.noticeResend = "";
            resend.textContent = action.resend;
            resend.setAttribute("aria-label", resend.textContent + " for " + event.title);
            resend.onclick = () => resendSummary(event, resend, action);
            row.append(resend);
        }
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
            const action = deliveryActions[event.category];
            const symbol = action?.icon || {meal:"meal", price:"price", budget:"shopping-cart", pantry:"pantry", scan:"camera", pdf:"document", import:"document"}[event.category];
            const svg = icons?.querySelector('[data-icon="'+symbol+'"] svg');
            if (svg) row.querySelector(".notice-symbol").replaceChildren(svg.cloneNode(true));
            row.querySelector("[data-notice-source]").textContent = event.reference;
            row.querySelector(".notice-subject").textContent = event.subject;
            if (action) {
                summaryFailure(row, link, event, action);
            } else if (event.category === "menu") {
                const svg = icons?.querySelector('[data-icon="document"] svg');
                if (svg) row.querySelector(".notice-symbol").replaceChildren(svg.cloneNode(true));
                link.href = "/menus?" + new URLSearchParams({monitor:event.menu || "digest"});
                if(event.menu) {
                    const actions=document.createElement("div");
                    actions.className="ia-actions";
                    for(const [key,label] of [["snooze","Remind tomorrow"],["dismiss","Dismiss"]]) {
                        const control=document.createElement("button");
                        control.type="button";
                        control.textContent=label;
                        control.onclick=async()=>{
                            actions.inert=true;
                            try {
                                const response=await fetch("/api/menu-monitor?"+new URLSearchParams({viewer_user_id:viewer}),{
                                    method:"POST",headers:{"Content-Type":"application/json","X-Requested-With":"fetch"},
                                    body:JSON.stringify({key:event.menu,action:key,notice:event.id})
                                });
                                if(!response.ok)throw Error();
                                changed();
                            } catch { showError("Couldn’t update this alert. Refresh your notifications and try again."); }
                            finally { actions.inert=false; }
                        };
                        actions.append(control);
                    }
                    row.append(actions);
                }
                link.addEventListener("click",async e=>{
                    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
                    e.preventDefault();
                    if (event.unread) await acknowledge([event.id]);
                    close();
                    location.assign(link.href);
                });
            } else if (event.category === "import") {
                if (event.images || event.recipes) {
                    const actions = document.createElement("div");
                    actions.className = "ia-actions";
                    const add = (label, action) => {
                        const button = document.createElement("button");
                        button.type = "button";
                        button.textContent = label;
                        button.onclick = () => { close(); action(button); };
                        actions.append(button);
                    };
                    if (event.images) add("Generate images", async () => {
                        try {
                            const source = await fetchJobStatus(event.job);
                            window.importActivity.images(event.cookbook_id, menuEnrichmentRecipeUrls(source));
                        } catch (err) { alert(err.message); }
                    });
                    if (event.recipes) add("Generate recipes", el => window.importActivity.recipes(event.job, el));
                    row.append(actions);
                }
                const job = encodeURIComponent(event.job);
                link.href = event.cookbook_id
                    ? "/cookbooks?import_job=" + job + "#cookbooksCard/" + encodeURIComponent(event.cookbook_id)
                    : "/?import_job=" + job + "#importPage";
                link.addEventListener("click", async e => {
                    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
                    e.preventDefault();
                    if (event.unread) await acknowledge([event.id]);
                    close();
                    location.assign(link.href);
                });
            } else if (event.category === 'budget' || event.category === 'pantry') {
                if (event.category === 'pantry') {
                    const deadline = new Date(event.expires_at * 1000);
                    row.querySelector(".notice-subject").textContent += " " + deadline.toLocaleString(undefined,
                        {month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}) + ".";
                    link.href = (document.body.dataset.appPantryPath || "/pantry") + "?keep_history=1#aiPantryExpired";
                } else {
                    row.dataset.level = event.level;
                    const path = document.querySelector('[data-purchase-history-link]')?.pathname || '/purchase-history';
                    link.href = path+'?'+new URLSearchParams({
                        view:'spending',month:event.month,currency:event.currency,budget:event.budget
                    });
                }
                link.addEventListener('click', async e=>{
                    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.defaultPrevented) return;
                    e.preventDefault();
                    if (event.unread) await acknowledge([event.id]);
                    close();
                    location.assign(link.href);
                });
            } else if (event.category === 'pdf') {
                link.href = window.recipePublication.recipePage(event.url);
                link.addEventListener('click', e => {
                    e.preventDefault();
                    close();
                    if (event.unread) void acknowledge([event.id]);
                    window.recipePublication.follow(event.url, event.ready);
                });
            } else {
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
            }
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

    const dayFormat = new Intl.DateTimeFormat(undefined, {month:'short',day:'numeric',year:'numeric'});
    function drawerRows(events, rows, list, today) {
        const yesterday = new Date(today);
        yesterday.setDate(today.getDate()-1);
        const expanded = new Set([...list.querySelectorAll('details[open]')].map(el=>el.dataset.batch));
        const result = [], batches = new Map();
        let lastDay;
        for (const [i,event] of events.entries()) {
            const stamp = new Date(event.created_at);
            const day = stamp.toDateString();
            if (day !== lastDay) {
                const heading = document.createElement('h3');
                heading.className = 'notice-day';
                heading.textContent = day===today.toDateString()?'Today':day===yesterday.toDateString()?'Yesterday':
                    Number.isFinite(+stamp)?dayFormat.format(stamp):'Date unavailable';
                result.push(heading);
                lastDay=day;
            }
            // Group only related meals for one viewer, role and local day.
            if (event.category!=='meal' || !event.meal_type || !event.meal_group || !Number.isFinite(+stamp)) {
                result.push(rows[i]);
                continue;
            }
            const key = JSON.stringify([viewer,event.view,day,event.meal_type,event.meal_group]);
            if (!batches.has(key)) {
                const group = document.createElement('details');
                group.dataset.batch = key;
                group.className='notice-meals';
                group.open=expanded.has(key);
                batches.set(key,{group,event,index:result.length});
                result.push(group);
            }
            batches.get(key).group.append(rows[i]);
        }
        for (const {group,event,index} of batches.values()) {
            const n = group.childElementCount;
            if (n===1) {
                result[index] = group.firstElementChild;
                continue;
            }
            const summary = document.createElement('summary');
            const label = document.createElement('strong');
            const meals = {breakfast:'breakfasts',lunch:'lunches',dinner:'dinners',snack:'snacks'};
            label.textContent = n+' '+(meals[event.meal_type] || 'meals')+' planned';
            const unread = group.querySelectorAll('.is-unread').length;
            const info = document.createElement('span');
            info.textContent = unread ? unread+' unread' : 'Read';
            const first = group.firstElementChild;
            const copy = document.createElement('span');
            copy.className = 'notice-copy';
            copy.append(label,info);
            summary.append(first.querySelector('.notice-symbol').cloneNode(true),copy,
                first.querySelector('time').cloneNode(true));
            group.prepend(summary);
        }
        return result;
    }

    function showList(box, events) {
        const list = box.querySelector("[data-notice-list]");
        // Polling should leave keyboard focus and scroll positions intact.
        const today = new Date();
        const signature = events.length ? JSON.stringify([today.toDateString(),events]) : null;
        if (signature && rendered.get(list) === signature) {
            list.querySelectorAll("time").forEach(updateTime);
            return;
        }
        rendered.set(list, signature);
        const focused = list.contains(document.activeElement) ? document.activeElement : null;
        const id = focused?.closest(".notice-row")?.dataset.noticeId;
        const batch = focused?.closest("details")?.dataset.batch;
        // The initial header update has no rows to restore. Reading scrollTop
        // here would force layout of the recipe being mounted at the same time.
        const scroll = list.childElementCount ? list.scrollTop : 0;
        const rows = events.map(event => buildRow(event, box === center));
        if (!rows.length) {
            const empty = document.createElement("p");
            empty.className = "notice-empty";
            empty.textContent = snapshot.notifications_paused ? "Notifications are paused in Settings."
                : box === center && search.value.trim() ? "No notifications match your search."
                : (box===menu?drawerFilter:state) === "unread" && !snapshot.unread_count ? "You’re all caught up."
                : !snapshot.total ? "No notifications yet."
                : "No notifications match these filters.";
            rows.push(empty);
        }
        list.replaceChildren(...(box===menu && events.length?drawerRows(events,rows,list,today):rows));
        if (scroll) list.scrollTop=scroll;
        if (id || batch) {
            const row = rows.find(el => el.dataset.noticeId === id);
            const group = [...list.querySelectorAll('details')].find(el=>el.dataset.batch===batch);
            (row?.querySelector(focused.tagName) || row?.querySelector("a") || group?.querySelector("summary")
                || list.querySelector("summary,a") || (box===menu?menu.querySelector('[aria-pressed=true]'):search) || bell).focus({preventScroll:true});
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

    function visibleScans() {
        return snapshot?.notifications_paused || snapshot?.preferences?.some(p => p.key === "scan" && !p.enabled)
            ? [] : scanEvents;
    }

    function updateInboxSettings(data) {
        const prefs = data.preferences;
        const keep = prefs?.find(p => p.key === "pantry_keep_history");
        document.documentElement.toggleAttribute("data-keep-reminders-muted", keep?.enabled === false);
        const summary = document.querySelector("[data-inbox-summary]");
        if (summary && prefs) {
            const text = prefs.filter(p => p.enabled).length + " of " + prefs.length + " alerts selected. " +
                (data.notifications_paused ? "Delivery paused." :
                keep?.enabled ? "Pantry Undo & Redo reminders are on." : "Pantry Undo & Redo reminders are off.");
            if (summary.textContent !== text) summary.textContent = text;
        }
    }

    function render(data) {
        snapshot = data;
        updateInboxSettings(data);
        const muteTrips = !!data.notifications_paused || !!data.preferences?.some(pref => pref.key === "handoff" && !pref.enabled);
        if (document.documentElement.hasAttribute("data-handoff-muted") !== muteTrips) {
            document.documentElement.toggleAttribute("data-handoff-muted", muteTrips);
            document.dispatchEvent(new Event("notifications:handoff"));
        }
        document.documentElement.toggleAttribute("data-budget-alerts-muted", !!data.budget_alerts_muted);
        scanEvents = scanEvents.filter(e=>e.expires*1000>Date.now());
        const scans = visibleScans();
        const count = data.unread_count + scans.filter(e=>e.unread).length;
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
        const events = [...scans,...(data.drawer || data.recent)].sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at));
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
        window.importActivity?.update(data.activity || []);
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
            const menuAlerts = data => (data?.drawer || []).filter(e=>e.category==="menu").map(e=>e.id).join(",");
            const menusChanged = snapshot && menuAlerts(snapshot)!==menuAlerts(data);
            render(data);
            if (menusChanged) document.dispatchEvent(new Event("menu-monitor-change"));
        } catch {
            if (request === revision) showError("Couldn’t load notifications.");
        } finally {
            loading = false;
            for (const box of boxes) box.removeAttribute("aria-busy");
            if (pending) refresh();
        }
    }

    function clearSession() {
        summaryStatus("");
        scanEvents = [];
        render({recent:[], items:[], unread_count:0, matches:0, unread_tickets:{mine:{},admin:{}}, views:[]});
        document.getElementById("noticePreferences")?.close();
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
                category.add(new Option("My notifications", "mine"));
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
        // Share the same role-scoped choices even while the inbox page is hidden.
        document.body.append(dialog);
        const open = page.querySelector("[data-notice-preferences]");
        const form = dialog.querySelector("form");
        const error = dialog.querySelector('[role="alert"]');
        const submit = form.querySelector('[type="submit"]');
        const confirmation = page.querySelector("[data-notice-confirmation]");
        const description = confirmation.textContent;
        let initial;
        let confirmationTimer;
        async function showPreferences() {
            if (!snapshot?.preferences) await refresh();
            if (!snapshot?.preferences) {
                const summary = document.querySelector("[data-inbox-summary]");
                if (summary) summary.textContent = "Couldn’t load inbox choices. Try again.";
                return;
            }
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
        }
        open.addEventListener("click", showPreferences);
        document.addEventListener("click", event => {
            if (event.target.closest("[data-inbox-settings]")) showPreferences();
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
                if (snapshot) updateInboxSettings(snapshot);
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
            if (button?.hasAttribute("data-notice-all")) acknowledge([...(snapshot?.unread_ids||[]),...visibleScans().filter(e=>e.unread).map(e=>e.id)]);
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
            if (page.hidden) document.getElementById("noticePreferences").close();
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
    window.setInterval(() => {
        if (!document.hidden && snapshot?.activity?.length && !loading && !writing) refresh();
    }, 3000);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    // Keep a visible workspace current when the sender is on another account.
    window.setInterval(() => {
        if (!document.hidden && !loading && !writing) refresh();
    }, pollInterval);
    if (window.recipeHeaderReady) window.recipeHeaderReady.then(refresh);
    else refresh();
})();
