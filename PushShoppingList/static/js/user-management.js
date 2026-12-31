(() => {
    "use strict";
    const root = document.getElementById("settingsUserManagementPanel");
    if (!root) return;
    const find = selector => root.querySelector(selector);
    const all = selector => [...root.querySelectorAll(selector)];
    const directory = find("[data-directory]");
    const results = find("[data-results]");
    const message = find("[data-message]");
    const search = find("[data-search]");
    const sort = find("[data-sort]");
    const refine = find("[data-refine]");
    const filters = find("#managementFilters");
    const actions = find("#managementActions");
    const confirm = find("[data-confirm]");
    const drawer = find("[data-drawer]");
    const accountFilter = find("[data-account-filter]");
    const backToRecord = find("[data-return-record]");
    let scopedReview, opener, menuTrigger;
    const form = confirm.querySelector("form");
    const reason = form.querySelector("textarea");
    const submit = form.querySelector("[type=submit]");
    const error = find("[data-error]");
    const devices = find("[data-devices]");
    const support = find("[data-support]");
    const account = support.querySelector("select");
    const preferences = window.managementPreferences;
    let deviceRequest, destination;
    const size = 10;
    let data, selected, action, loading, saving;
    let view = "all", page = 0;

    function element(tag, text, className) {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        if (className) node.className = className;
        return node;
    }
    function button(label, onClick, className) {
        const node = element("button", label, className);
        node.type = "button";
        node.onclick = onClick;
        return node;
    }
    const format = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"short"});
    function date(value, fallback = "Not recorded") {
        return Number.isFinite(Date.parse(value)) ? window.interfaceFormats?.dateTime(new Date(value)) ?? format.format(new Date(value)) : fallback;
    }
    function day(value) {
        const date = new Date(value);
        if (Number.isNaN(date.valueOf())) return "";
        return new Date(date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    }
    function person(user, interactive = false) {
        const box = interactive ? button("", event => promptFor(user, "review", "", event.currentTarget), "um-person") :
            element("div", undefined, "um-person");
        if (interactive) {
            box.setAttribute("aria-label", "View details for " + user.name);
            box.dataset.accountId = user.id;
        }
        const initials = user.name.split("@")[0].trim().split(/\s+/).slice(0,2).map(s => s[0]).join("");
        const avatar = element("span", initials.toUpperCase() || "?", "um-avatar");
        if (user.avatar) {
            const image = element("img");
            image.alt = "";
            image.onerror = () => image.remove();
            image.src = "/static/" + user.avatar;
            avatar.append(image);
        }
        const info = element("span");
        const name = element("strong", user.name);
        if (user.me) name.append(element("span", "You", "um-you"));
        info.append(name, element("small", user.email || "No email"));
        box.append(avatar, info);
        return box;
    }
    function roles(user) {
        const box = element("div", undefined, "um-roles");
        for (const role of user.sources) {
            const badge = element("span", role, "um-badge");
            badge.dataset.role = role;
            box.append(badge);
        }
        if (user.unlimited) {
            box.append(element("small", "Admin Unlimited"));
        }
        if (user.effective && user.effective !== "Admin Unlimited") box.append(element("small", "Testing " + user.effective));
        if (data.owner && view === "admins" && user.sources.includes("Granted Admin")) {
            const info = [date(user.granted, ""), user.grantor].filter(Boolean).join(" · ");
            box.append(element("small", info || "Grant details unavailable"));
        }
        return box;
    }
    function eventList(events, compact = false) {
        const list = element("div", undefined, "um-events");
        for (const event of events) {
            const item = element("details");
            const header = element("summary");
            const actor = element("small", "By " + (event.actor || "Unknown administrator"));
            header.append(element("strong", event.action));
            if (!compact && event.target) header.append(element("span", event.target));
            header.append(element("small", date(event.at)));
            item.append(header);
            if (compact) header.append(actor);
            else item.append(actor);
            const before = event.before?.join(" + ");
            const after = event.after?.join(" + ");
            if (before || after) item.append(element("p", (before || "Not recorded") + " → " + (after || "Not recorded")));
            if (event.reason) item.append(element("p", event.reason));
            if (compact && !before && !after && !event.reason) item.append(element("p", "No further details recorded."));
            list.append(item);
        }
        return list;
    }
    function tickets(user, kind) {
        if (drawer.open) drawer.close();
        if (actions.matches(":popover-open")) actions.hidePopover();
        window.feedbackTickets.showFor(user, kind);
    }
    function facts(entries) {
        const list = element("dl");
        for (const [key, value] of entries) list.append(element("dt", key), element("dd", value));
        return list;
    }
    function activitySection(user, detail) {
        const events = detail.history;
        const section = element("details", undefined, "um-history");
        const summary = element("summary");
        summary.append(element("strong", "Administrative Activity (" + events.length + ")"));
        if (events.length) {
            const recent = events.length > 5 ? " · Showing 5 most recent" : "";
            summary.append(element("small", "Last activity · " + date(events[0].at, "Date unavailable") + recent));
        }
        section.append(summary);
        if (events.length) section.append(eventList(events.slice(0, 5), true));
        else section.append(element("p", "No administrative activity has been recorded for this account."));
        section.append(button("View full activity history →", () => {
            opener = null;
            drawer.close();
            choose("events", {user, detail});
            backToRecord.focus();
            accountFilter.scrollIntoView({block:"nearest"});
        }, "um-link"));
        return section;
    }
    function showRecord(user, detail) {
        const body = find("[data-record]");
        find("#recordTitle").textContent = destination === "support" ? "Support record" : "Account details";
        body.replaceChildren(person(user), roles(user));
        if (detail.notice_failed) body.append(element("p", "The account notice email could not be sent.", "um-warning"));
        const {account, membership, usage, devices} = detail;
        const fields = [
            ["Username", account.username || "Not set"],
            ["User ID", user.id], ["Sign-in provider", detail.provider || "Unknown"],
            ["Account status", user.status.replaceAll("_"," ")], ["Created", date(user.created)],
            ["Last sign-in", date(user.login, "Never recorded")],
            ["Notifications", account.notifications_enabled ? "Enabled" : "Disabled"]
        ];
        const security = [
            ["Email verified", user.verified ? "Yes" : "No"],
            ["Verified on", date(user.verified_at, "Not recorded")],
            ["Verification requested", date(user.requested_at, "Not recorded")],
            ["Phone verified", account.phone_verified ? "Yes" : "No"],
            ["2FA", user.mfa ? "Enabled" : "Disabled"],
            ["Backup codes remaining", account.two_factor_backup_codes_remaining]
        ];
        if (data.owner && user.sources.includes("Granted Admin")) {
            fields.push(["Granted by", user.grantor || "Unknown"], ["Granted on", date(user.granted)]);
        }
        const history = activitySection(user, detail);
        const sessions = element("h5", "Device status");
        const activity = element("h5", "Membership & usage");
        const sections = {activity, sessions, history:history.querySelector("summary")};
        const jump = heading => {
            if (heading === sections.history) history.open = true;
            else heading.tabIndex = -1;
            heading.focus({preventScroll:true});
            const top = heading.getBoundingClientRect().top - drawer.getBoundingClientRect().top;
            drawer.scrollTop += top - drawer.firstElementChild.offsetHeight - 12;
        };
        const links = element("div", undefined, "um-jumps");
        for (const section of Object.values(sections)) {
            const label = section === sections.history ? "Administrative Activity" : section.textContent;
            links.append(button(label, () => jump(section), "um-link"));
        }
        body.append(links, element("h5", "Account overview"), facts(fields),
            element("h5", "Security & verification"), facts(security), element("h5", "Support tickets"));
        if (user.submitted === null) {
            body.append(element("p", "Ticket counts are unavailable."));
        } else {
            for (const [key, label] of [["submitted","Submitted"], ["pending","Open submitted"], ["assigned","Open assigned"]]) {
                const link = button(label, () => tickets(user, key), "um-ticket");
                link.append(element("span", user[key] + " ›"));
                body.append(link);
            }
        }
        const workspace = account.workspace;
        body.append(activity, facts([
            ["Membership", membership?.label || (membership === null ? "No confirmed plan" : "Unavailable")],
            ["Plan testing", user.unlimited ? "Admin Unlimited" : "Disabled"],
            ...(user.effective ? [["Effective plan on this device", user.effective]] : []),
            ["Workspace", workspace.workspace_exists ? "Found" : "Not found"],
            ["Recipe files", workspace.saved_recipe_files], ["Uploaded files", workspace.uploaded_files],
        ]));
        if (usage) {
            body.append(element("p", "Recorded activity · " + usage.month), facts([
                ["Recipe imports", usage.imports], ["Pantry scans", usage.scans], ["API requests", usage.requests],
            ]));
        } else body.append(element("p", "Usage is unavailable."));
        body.append(sessions);
        if (!devices?.length) body.append(element("p", devices ? "No recent device reports." : "Device reports unavailable."));
        for (const device of devices || []) {
            body.append(facts([
                [device.device_label || "Unknown device", device.activity_label || "Not recorded"],
                ["Last active", date(device.last_active_at)],
                ["Last report", date(device.timestamp)],
            ]));
            if (device.matched_identity_from_device) body.append(element("small", "Matched by device ID"));
        }
        body.append(history);
        drawer.showModal();
        drawer.scrollTop = 0;
        if (sections[destination]) jump(sections[destination]);
    }
    const titles = {grant_testing:"Grant plan testing", revoke_testing:"Revoke plan testing", review:"View details", grant:"Grant admin access", revoke:"Revoke admin access", resend:"Resend verification email"};
    function promptFor(user, kind, section = "", trigger = document.activeElement) {
        if (saving || loading) return;
        destination = section;
        opener = actions.matches(":popover-open") ? menuTrigger : trigger;
        if (actions.matches(":popover-open")) actions.hidePopover();
        selected = user;
        action = kind;
        form.reset();
        error.textContent = "";
        if (kind === "review" && user.me) {
            submitAction(true);
            return;
        }
        find("#confirmTitle").textContent = kind === "review" ? "Review Account" : titles[kind];
        reason.placeholder = kind === "review" ? "For example, investigating a reported membership or account access issue." : "";
        find("[data-person]").replaceChildren(person(user), roles(user));
        const warning = find("[data-warning]");
        if (kind === "grant_testing" || kind === "revoke_testing") {
            warning.textContent = kind === "grant_testing"
                ? "This admin will have unlimited AI usage and can test customer plans. Provider charges still apply."
                : "This removes unlimited usage and plan testing. The account keeps administrator access.";
        } else if (kind === "resend") {
            warning.textContent = "Send a new verification link to this account? Your reason will be recorded. Only the recipient can verify the address.";
        } else if (kind === "review") {
            warning.textContent = "You are about to view another user’s private account information. This action and your reason will be recorded for accountability. The account holder can see the review and your reason. An email notice is sent when configured.";
        } else {
            warning.textContent = (kind === "grant"
                ? "This person will have administrator access to accounts and the support queue."
                : user.sources.includes("Configured Admin")
                    ? "Only the grant will be removed. Configured admin access will remain."
                    : "This account will lose administrator access on the next request.") +
                (user.assigned === null ? " Open ticket count unavailable." : " Open tickets assigned to this account: " + user.assigned + ".") +
                " Assignments will stay unchanged.";
        }
        submit.textContent = kind === "review" ? "Open Account Details" : titles[kind];
        submit.classList.toggle("um-revoke", kind === "revoke");
        submit.disabled = true;
        confirm.showModal();
        reason.focus();
    }
    function menu(user, anchor) {
        menuTrigger = anchor;
        if (actions.matches(":popover-open")) actions.hidePopover();
        actions.replaceChildren(button(titles.review, () => promptFor(user,"review")));
        for (const [label, section] of [["Open support record", "support"], ["View devices", "sessions"], ["Membership & usage", "activity"], ["Administrative Activity", "history"]]) {
            actions.append(button(label, () => promptFor(user, "review", section)));
        }
        if (user.can_resend) actions.append(button(titles.resend, () => promptFor(user,"resend")));
        if (user.submitted !== null) actions.append(
            button("Submitted tickets (" + user.submitted + ")", () => tickets(user,"submitted")),
            button("Open assignments (" + user.assigned + ")", () => tickets(user,"assigned"))
        );
        if (user.testing_action) actions.append(button(titles[user.testing_action],
            () => promptFor(user, user.testing_action), user.testing_action === "revoke_testing" ? "um-danger" : ""));
        if (user.action) actions.append(button(titles[user.action], () => promptFor(user,user.action),
            user.action === "revoke" ? "um-danger" : ""));
        actions.showPopover({source:anchor});
        const rect = anchor.getBoundingClientRect();
        const height = actions.offsetHeight;
        actions.style.left = Math.max(8, rect.right - actions.offsetWidth) + "px";
        actions.style.top = Math.max(8, rect.bottom + height + 8 > innerHeight ?
            rect.top - height - 4 : rect.bottom + 4) + "px";
        actions.firstChild.focus({preventScroll:true});
    }
    function userTable(users) {
        const table = element("table");
        const columns = ["User", "Access level", "Status", "Email verified", "2FA", "Last sign-in"];
        if (view === "admins") columns.push("Open tickets");
        columns.push("Actions");
        const header = table.createTHead().insertRow();
        for (const label of columns) header.append(element("th", label));
        const body = table.createTBody();
        for (const user of users) {
            const row = body.insertRow();
            function cell(child) {
                const td = row.insertCell();
                td.dataset.label = columns[td.cellIndex];
                td.append(child);
                return td;
            }
            cell(person(user, true));
            cell(roles(user));
            const state = element("span", {active:"Active",pending:"Pending verification",inactive:"Inactive"}[user.state], "um-state");
            state.classList.toggle("um-ok", user.active);
            state.classList.toggle("um-warning", user.state === "pending");
            const status = cell(state);
            if (user.state === "inactive" && user.status !== "inactive") status.append(element("small", user.status.replaceAll("_"," ")));
            cell(element("span", user.verified ? "✓ Yes" : "No", user.verified ? "um-ok" : ""));
            const warn = user.admin && user.active && !user.mfa;
            const security = element("span", user.mfa ? "Enabled" : warn ? "⚠ Disabled" : "Disabled",
                user.mfa ? "um-ok" : warn ? "um-warning" : "");
            if (warn) security.title = "Active administrator without two-factor authentication";
            cell(security);
            cell(date(user.login, "Never recorded"));
            if (view === "admins" && user.assigned === null) {
                cell("Unavailable");
            } else if (view === "admins") {
                const link = button(user.assigned + " ›", () => tickets(user,"assigned"), "um-link");
                link.setAttribute("aria-label", user.assigned + " open tickets assigned to " + user.name);
                cell(link);
            }
            const trigger = button("•••", () => menu(user, trigger), "um-more");
            trigger.setAttribute("aria-label", "Actions for " + user.name);
            trigger.setAttribute("aria-controls", actions.id);
            trigger.dataset.accountId = user.id;
            cell(trigger);
        }
        return table;
    }

    function showFilters(open) {
        filters.hidden = !open;
        refine.setAttribute("aria-expanded", String(open));
    }
    function reset() {
        page = 0;
        search.value = "";
        sort.value = "login";
        all("[data-key]").forEach(el => { el.value = ""; });
        showFilters(false);
    }
    const deviceField = selector => devices.querySelector(selector);
    // Only fields declared in the account preference schema can be synced.
    // Navigation, searches and the contents of an account review stay local.
    function viewPreferences() {
        const prefix = "management_" + view + "_";
        return Object.entries(preferences?.read() || {})
            .filter(([key]) => key.startsWith(prefix))
            .map(([key, value]) => ({
                key, value, name:key === "management_devices_only" ? "devices" : key.slice(prefix.length),
            }));
    }
    function preferenceField(name) {
        if (view === "devices") {
            if (name === "size") return deviceField("[data-device-size]");
            return deviceField("[data-device-controls]")?.elements.namedItem(name);
        }
        return name === "sort" ? sort : filters.querySelector('[data-key="' + name + '"]');
    }
    function saveFilters(changed) {
        if (!preferences || scopedReview) return;
        const changes = {};
        for (const {key, name, value} of viewPreferences()) {
            if (changed && changed !== name) continue;
            const field = preferenceField(name);
            if (!field) continue;
            const next = name === "actor" || name === "account"
                ? field.selectedOptions[0]?.dataset.ref || "" : field.value;
            if (value !== next) changes[key] = next;
        }
        // Selecting a guest session clears the account type and vice versa.
        // Keep the pair together when rebasing a save from a different device.
        if ("management_devices_type" in changes || "management_devices_guest" in changes) {
            changes.management_devices_type = preferenceField("type").value;
            changes.management_devices_guest = preferenceField("guest").value;
        }
        if (Object.keys(changes).length) preferences.save(changes);
    }
    function applyFilters() {
        if (!preferences || scopedReview) return false;
        let changed = false;
        for (const {name, value} of viewPreferences()) {
            const field = preferenceField(name);
            if (!field) continue;
            const next = name === "actor" || name === "account"
                ? [...field.options].find(option => option.dataset.ref === value)?.value || "" : value;
            if (field.value === next) continue;
            const previous = field.value;
            field.value = next;
            if (field.selectedIndex === -1) field.value = "";
            if (field.value !== previous) changed = true;
        }
        return changed;
    }
    root.addEventListener("management-filters:sync", () => {
        if (!data || scopedReview) return;
        const changed = applyFilters();
        if (view === "devices") {
            if (!root.hidden && (changed || !deviceField("[data-device-controls]"))) loadDevices(1);
        } else if (changed) {
            page = 0;
            render();
        }
    });
    const chips = {
        devices:["devices","1"], active:["activity","active"], inactive:["activity","inactive"],
        registered:["type","registered"], guest:["type","guest"], expired:["guest","expired"],
        unlinked:["type","unlinked"]
    };
    let searchTimer, deviceTimer;
    function formatDeviceTimes() {
        const relative = new Intl.RelativeTimeFormat(undefined, {numeric:"auto"});
        for (const time of devices.querySelectorAll("time[datetime]")) {
            const value = new Date(time.dateTime);
            const exact = date(time.dateTime, "Unknown");
            time.title = exact;
            time.textContent = exact;
            if (time.dataset.format === "date") {
                time.textContent = window.interfaceFormats?.date(value) ?? value.toLocaleDateString();
            } else if (time.dataset.format === "relative") {
                const minutes = Math.floor((Date.now() - value) / 60000);
                if (minutes >= 0) time.textContent = minutes < 1 ? "Just now" : minutes < 60 ?
                    relative.format(-minutes, "minute") : minutes < 1440 ?
                    relative.format(-Math.floor(minutes / 60), "hour") : relative.format(-Math.floor(minutes / 1440), "day");
            }
        }
    }
    function deviceQuery(nextPage) {
        const params = new URLSearchParams();
        const controls = deviceField("[data-device-controls]");
        // Send the saved filters with the first request, before the form has loaded.
        const fields = controls ? new FormData(controls) :
            viewPreferences().map(({name, value}) => [name === "account" ? "account_ref" : name, value]);
        for (const [key, value] of fields) {
            if (!value) continue;
            if (key.endsWith("_from") || key.endsWith("_until")) {
                const midnight = new Date(value + "T00:00:00");
                if (key.endsWith("_until")) midnight.setDate(midnight.getDate() + 1);
                if (Number.isFinite(+midnight)) params.set(key, midnight.toISOString());
            } else params.set(key, value);
        }
        params.set("page", nextPage ?? deviceField("[data-device-results]")?.dataset.currentPage ?? 1);
        if (controls) params.set("size", deviceField("[data-device-size]").value);
        return params;
    }
    function markDeviceFilters(params) {
        const keys = [...params.keys()].filter(k => !["page","size","sort"].includes(k));
        const active = keys.length ? Object.entries(chips).find(([, [field, value]]) =>
            keys.length === 1 && params.get(field) === value)?.[0] : "all";
        for (const chip of devices.querySelectorAll("[data-device-chip]")) {
            chip.setAttribute("aria-pressed", String(chip.dataset.deviceChip === active));
        }
        deviceField("[data-device-refine] span").textContent = keys.filter(key => key !== "q").length || "";
        deviceField("[data-reset-devices]").hidden = !keys.length;
    }
    async function loadDevices(nextPage, moveFocus = false) {
        clearTimeout(searchTimer);
        clearTimeout(deviceTimer);
        deviceRequest?.abort();
        const controller = new AbortController();
        deviceRequest = controller;
        const params = deviceQuery(nextPage);
        const url = new URL(devices.dataset.url, location.href);
        url.search = params;
        devices.setAttribute("aria-busy", "true");
        if (!deviceField("[data-device-reports]")) devices.textContent = "Loading device reports…";
        try {
            const response = await fetch(url, {cache:"no-store", signal:controller.signal});
            if (!response.ok || response.redirected) throw new Error();
            const reports = new DOMParser().parseFromString(await response.text(), "text/html").querySelector("[data-device-reports]");
            if (!reports) throw new Error();
            if (controller.signal.aborted) return;
            if (deviceField("[data-device-controls]")) {
                // Keep the input and its selection intact during live search.
                const accountFilter = deviceField("[data-device-status-filter]");
                const previous = accountFilter.value;
                accountFilter.replaceChildren(...reports.querySelector("[data-device-status-filter]").children);
                if (previous && ![...accountFilter.options].some(o => o.value === previous)) {
                    accountFilter.add(new Option("Unavailable account", previous));
                }
                accountFilter.value = previous;
                for (const chip of reports.querySelectorAll("[data-device-chip]")) {
                    deviceField('[data-device-chip="' + chip.dataset.deviceChip + '"] strong').textContent = chip.querySelector("strong").textContent;
                }
                deviceField("[data-device-status-filter-count]").textContent = reports.querySelector("[data-device-status-filter-count]").textContent;
                deviceField("[data-device-results]").replaceWith(reports.querySelector("[data-device-results]"));
            } else {
                devices.replaceChildren(reports);
                applyFilters();
            }
            markDeviceFilters(deviceQuery());
            formatDeviceTimes();
            initGuestCountdowns();
            if (moveFocus) {
                const count = deviceField("[data-device-status-filter-count]");
                count.tabIndex = -1;
                count.focus({preventScroll:true});
                count.scrollIntoView({block:"center"});
            }
            const expiry = [...devices.querySelectorAll("[data-guest-countdown]")]
                .map(item => Date.parse(item.dataset.guestExpiresAt) - Date.now()).filter(ms => ms > 0);
            if (expiry.length && Math.min(...expiry) < 2147482000) deviceTimer = setTimeout(() => {
                if (!root.hidden && !devices.hidden) loadDevices();
            }, Math.min(...expiry) + 1000);
        } catch {
            if (!controller.signal.aborted) devices.textContent = "Device reports unavailable. Refresh to try again.";
        } finally {
            if (!controller.signal.aborted) devices.removeAttribute("aria-busy");
        }
    }
    devices.addEventListener("input", event => {
        if (event.target.name !== "q") return;
        clearTimeout(searchTimer);
        deviceRequest?.abort();
        searchTimer = setTimeout(() => loadDevices(1), 240);
    });
    devices.addEventListener("submit", event => {
        event.preventDefault();
        loadDevices(1);
    });
    devices.addEventListener("change", event => {
        const target = event.target;
        if (target.name === "q") return;
        const fields = deviceField("[data-device-controls]").elements;
        if (target.name === "guest" && target.value) fields.type.value = "";
        if (target.name === "type") fields.guest.value = "";
        saveFilters(target.hasAttribute("data-device-size") ? "size" : target.name);
        loadDevices(1, target.hasAttribute("data-device-size"));
    });
    devices.addEventListener("click", async event => {
        const btn = event.target.closest("button");
        if (!btn) return;
        if (btn.hasAttribute("data-manage-guests")) {
            await openSettingsSection("admin-support");
            const panel = document.getElementById("adminSupportContent");
            if (panel && !panel.closest("[hidden]")) {
                // This shortcut is temporary, including while an account refresh is in flight.
                panel.dataset.maintenanceShortcut = "guests";
                showMaintenanceTool(panel, "guests");
                panel.querySelector('.um-tabs [data-open-tool="guests"]')?.focus();
            }
        } else if (btn.hasAttribute("data-device-refine")) {
            const box = deviceField("#deviceFilters");
            box.hidden = !box.hidden;
            btn.setAttribute("aria-expanded", String(!box.hidden));
        } else if (btn.dataset.deviceChip || btn.hasAttribute("data-reset-devices")) {
            const controls = deviceField("[data-device-controls]");
            const order = controls.elements.sort.value;
            controls.reset();
            controls.elements.devices.value = "";
            controls.elements.sort.value = order;
            const filter = chips[btn.dataset.deviceChip];
            if (filter) controls.elements[filter[0]].value = filter[1];
            saveFilters();
            loadDevices(1);
        } else if (btn.dataset.devicePage) {
            loadDevices(btn.dataset.devicePage, true);
        } else if (btn.hasAttribute("data-device-expand")) {
            const detail = document.getElementById(btn.getAttribute("aria-controls"));
            detail.hidden = !detail.hidden;
            btn.setAttribute("aria-expanded", String(!detail.hidden));
        } else if (btn.hasAttribute("data-copy-id")) {
            try {
                await navigator.clipboard.writeText(btn.previousElementSibling.textContent);
                btn.textContent = "Copied";
            } catch {
                btn.textContent = "Copy failed";
            }
            setTimeout(() => { btn.textContent = "Copy"; }, 2000);
        }
    });
    document.getElementById("adminSupportSection")?.addEventListener("click", async event => {
        if (!event.target.closest("[data-view-devices]")) return;
        await openSettingsSection("user-management");
        if (!root.hidden) {
            choose("devices");
            find('[data-view="devices"]').focus();
        }
    });
    const lookup = find("[data-account-search]");
    function filterAccounts() {
        const query = lookup.value.trim().toLowerCase();
        const previous = account.value;
        const matches = data.users.filter(user => (user.name + " " + user.email).toLowerCase().includes(query));
        account.length = 1;
        account.options[0].text = matches.length ? "Choose account" : "No matching accounts";
        for (const user of matches.sort((a,b) => a.name.localeCompare(b.name))) {
            account.add(new Option(user.name + " · " + user.email, user.id, false, user.id === previous));
        }
        if (query && matches.length === 1) account.selectedIndex = 1;
        support.querySelector("button").disabled = !matches.length;
    }
    lookup.oninput = filterAccounts;
    support.querySelector("form").onsubmit = event => {
        event.preventDefault();
        const user = data.users.find(item => item.id === account.value);
        if (user) promptFor(user, "review", "support", event.submitter || account);
    };
    function setAccountScope(review) {
        // Keep only the open review in memory while the user navigates its filtered log.
        scopedReview = review;
        accountFilter.hidden = !review;
        find("[data-filter-target]").textContent = review ? "Activity for " + review.user.name : "";
    }
    function choose(key, review = null, clear = false) {
        setAccountScope(review);
        message.textContent = "";
        reset();
        view = ["active","inactive","pending"].includes(key) ? "all" : key;
        if (key !== view) find('[data-key="state"]').value = key;
        find('[data-key="sources"] option[value="User"]').disabled = view === "admins";
        if (clear) saveFilters();
        else applyFilters();
        const events = view === "events" || view === "support";
        const reports = view === "devices";
        sort.hidden = find("[data-users]").hidden = find(".um-key").hidden = events || reports;
        find("[data-events]").hidden = !events;
        find('[data-key="action"]').closest("label").hidden = view === "support";
        support.hidden = view !== "support";
        if (!support.hidden) filterAccounts();
        devices.hidden = !reports;
        find("[data-directory] > .um-toolbar").hidden = find("[data-count]").parentElement.hidden = results.hidden = reports;
        if (reports && !loading) loadDevices();
        if (!reports) {
            clearTimeout(searchTimer);
            clearTimeout(deviceTimer);
            deviceRequest?.abort();
            devices.removeAttribute("aria-busy");
        }
        search.placeholder = events ? "Search activity" : "Search name or email";
        search.setAttribute("aria-label", search.placeholder);
        render();
    }
    function compare(a,b) {
        const key = sort.value;
        if (key === "login" || key === "created") {
            const diff = (Date.parse(b[key]) || 0) - (Date.parse(a[key]) || 0);
            if (diff) return diff;
        } else {
            const diff = String(a[key]).localeCompare(String(b[key]));
            if (diff) return diff;
        }
        return a.name.localeCompare(b.name);
    }
    function render() {
        if (!data) return;
        const query = search.value.trim().toLowerCase();
        const keys = all("[data-key]").filter(el => el.value);
        const rules = Object.fromEntries(keys.map(el => [el.dataset.key, el.value]));
        const counts = {
            all:data.users.length, admins:data.users.filter(u => u.admin).length,
            active:data.users.filter(u => u.active).length
        };
        counts.pending = data.users.filter(u => u.state === "pending").length;
        counts.inactive = counts.all - counts.active - counts.pending;
        const summary = rules.state && view === "all" ? rules.state : view;
        for (const btn of all("[data-summary]")) {
            btn.querySelector("strong").textContent = counts[btn.dataset.summary];
            btn.setAttribute("aria-pressed", String(btn.dataset.summary === summary));
        }
        for (const btn of all("[data-view]")) {
            btn.setAttribute("aria-pressed", String(btn.dataset.view === view));
            if (btn.firstElementChild) btn.firstElementChild.textContent = counts[btn.dataset.view];
        }
        refine.querySelector("span").textContent = keys.length || "";
        find("[data-clear]").hidden = !query && !keys.length && sort.value === "login";
        if (view === "devices") {
            find("[data-directory] > .um-pages").hidden = true;
            return;
        }
        const events = view === "events" || view === "support";
        const rows = events ? data.events.filter(e =>
            (!scopedReview || e.target_id === scopedReview.user.id) &&
            (view !== "support" || e.action === "Account reviewed") &&
            (!rules.actor || rules.actor === e.actor) && (!rules.action || rules.action === e.action) &&
            (!rules.from || day(e.at) >= rules.from) && (!rules.through || day(e.at) <= rules.through) &&
            [e.actor,e.target,e.action,e.reason].join(" ").toLowerCase().includes(query)
        ) : data.users.filter(u =>
            (view !== "admins" || u.admin) && (u.name + " " + u.email).toLowerCase().includes(query) &&
            keys.every(el => el.dataset.key === "sources" ? u.sources.includes(el.value) :
                String(u[el.dataset.key]) === el.value)
        ).sort(compare);
        page = Math.min(page, Math.max(0, Math.ceil(rows.length / size) - 1));
        const start = page * size;
        const slice = rows.slice(start, start + size);
        find("[data-count]").textContent = "Showing " + (rows.length ? (start+1) + "–" + (start + slice.length) : "0") +
            " of " + rows.length + (events ? " event" : " user") + (rows.length === 1 ? "" : "s");
        results.replaceChildren(!slice.length ? element("p", events ? "No matching activity." : "No matching users.") :
            events ? eventList(slice) : userTable(slice));
        const pages = find("[data-directory] > .um-pages");
        pages.hidden = rows.length <= size;
        pages.firstElementChild.disabled = !page;
        pages.lastElementChild.disabled = start + size >= rows.length;
        pages.querySelector("span").textContent = (page+1) + " / " + Math.ceil(rows.length / size);
    }

    async function request(options = {}) {
        const response = await fetch(root.dataset.endpoint, {cache:"no-store", ...options,
            headers:{Accept:"application/json", ...options.headers}});
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || "Refresh and try again.");
        return payload;
    }
    async function refresh(note = "") {
        if (loading) return;
        preferences?.refresh();
        loading = true;
        find("[data-refresh]").disabled = true;
        directory.inert = true;
        message.textContent = "Loading accounts…";
        try {
            const latest = await request();
            if (scopedReview && (latest.csrf !== data?.csrf || latest.owner !== data.owner ||
                    !latest.users.some(user => user.id === scopedReview.user.id))) setAccountScope(null);
            data = latest;
            for (const key of ["action","actor"]) {
                const select = find('[data-key="' + key + '"]');
                const value = select.value;
                select.length = 1;
                for (const option of [...new Set(data.events.map(e => e[key]))].filter(Boolean).sort()) {
                    const item = new Option(option,option);
                    if (key === "actor") item.dataset.ref = data.actor_refs[option];
                    select.add(item);
                }
                select.value = value;
                if (select.selectedIndex < 0) select.value = "";
            }
            if (applyFilters()) page = 0;
            if (view === "support") filterAccounts();
            if (view === "devices") loadDevices();
            else devices.replaceChildren();
            window.feedbackTickets?.updateAgents(data.users);
            render();
            directory.hidden = false;
            message.textContent = [note, ...(data.errors || [])].filter(Boolean).join(" ");
            if (data.previous && !root.hidden) {
                const previous = data.previous;
                const user = data.users.find(item => item.id === previous.user_id);
                destination = "";
                if (user && previous.workspace) showRecord(user, {
                    account:previous, provider:previous.provider_label, history:data.events.filter(item => item.target_id === user.id),
                });
                else if (user) {
                    search.value = user.email;
                    render();
                }
            }
        } catch {
            directory.hidden = true;
            setAccountScope(null);
            data = null;
            account.length = 1;
            lookup.value = "";
            deviceRequest?.abort();
            devices.replaceChildren();
            results.replaceChildren();
            message.textContent = (note ? note + " " : "") + "Unable to load accounts. Check your access and refresh.";
        } finally {
            directory.inert = false;
            loading = false;
            find("[data-refresh]").disabled = false;
        }
    }
    reason.oninput = () => { submit.disabled = !reason.value.trim() || saving; };
    confirm.oncancel = event => { if (saving) event.preventDefault(); };
    form.onsubmit = event => {
        event.preventDefault();
        if (reason.value.trim()) submitAction(false);
    };
    async function submitAction(selfReview) {
        if (saving) return;
        saving = true;
        error.textContent = "";
        form.querySelectorAll("button,textarea").forEach(el => el.disabled = true);
        try {
            const {csrf, owner} = data;
            const result = await request({
                method:"POST", headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},
                body:JSON.stringify({action, id:selected.id, reason:reason.value.trim()})
            });
            if (confirm.open) confirm.close();
            await refresh(result.message);
            if (action === "review" && data?.csrf === csrf && data.owner === owner) {
                const latest = data.users.find(user => user.id === selected.id);
                if (latest && !root.hidden && root.getClientRects().length) showRecord(latest, result);
            }
        } catch (err) {
            const target = selfReview ? message : error;
            target.textContent = err instanceof SyntaxError ? "Check the activity log before retrying." : err.message;
        } finally {
            saving = false;
            form.querySelectorAll("button,textarea").forEach(el => el.disabled = false);
        }
    }
    drawer.onclose = () => {
        if (drawer.open) return;
        find("[data-record]").replaceChildren();
        // A directory refresh replaces the table row that opened the dialog.
        const target = opener?.dataset.accountId ? all("[data-account-id]").find(el =>
            el.dataset.accountId === opener.dataset.accountId && el.className === opener.className) : opener;
        if (!root.hidden) target?.focus({preventScroll:true});
        opener = null;
    };
    find("[data-remove-account]").onclick = () => {
        setAccountScope(null);
        applyFilters();
        page = 0;
        render();
        search.focus();
    };
    backToRecord.onclick = async () => {
        if (!scopedReview || loading) return;
        const review = scopedReview;
        // Revalidate admin access and the current login before restoring the already reviewed snapshot.
        await refresh();
        if (review !== scopedReview || root.hidden) return;
        opener = backToRecord;
        destination = "history";
        showRecord(data.users.find(user => user.id === review.user.id), {
            ...review.detail, history:data.events.filter(event => event.target_id === review.user.id)
        });
    };
    new MutationObserver(() => {
        if (root.hidden && scopedReview) setAccountScope(null);
    }).observe(root, {attributes:true, attributeFilter:["hidden"]});
    all("[data-close]").forEach(btn => btn.onclick = () => btn.closest("dialog").close());
    all("[data-summary]").forEach(btn => btn.onclick = () => choose(btn.dataset.summary, null, true));
    all("[data-view]").forEach(btn => btn.onclick = () => choose(btn.dataset.view));
    refine.onclick = () => showFilters(filters.hidden);
    find("[data-clear]").onclick = () => choose(view, scopedReview, true);
    search.oninput = () => { page = 0; render(); };
    sort.onchange = filters.onchange = event => {
        page = 0;
        render();
        saveFilters(event.target === sort ? "sort" : event.target.dataset.key);
    };
    all("[data-page]").forEach(btn => btn.onclick = () => {
        page += Number(btn.dataset.page);
        render();
        search.scrollIntoView({block:"center", behavior:"instant"});
    });
    find("[data-refresh]").onclick = () => refresh();
    root.addEventListener("management:show", () => refresh());
})();
