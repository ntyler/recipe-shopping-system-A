(() => {
    "use strict";
    const page = document.getElementById("storesPage");
    if (!page || window.storesWorkspace) return;

    const find = selector => page.querySelector(selector);
    const list = find(".stores-list");
    const search = find("input[type=search]");
    const filter = find("[data-store-filter]");
    const sort = find("[data-store-sort]");
    const status = find("[data-store-status]");
    const error = find("[data-store-error]");
    const dialog = find("dialog");
    const form = dialog.querySelector("form");
    const content = page.closest("[data-app-content]");
    const viewer = document.body.dataset.userId;
    const preferences = viewer && "stores.view.v1." + viewer;
    const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
    const logos = new Map(Object.entries({
        aldi: "ALDI", kroger: "Kroger", walmart: "Walmart", meijer: "meijer", target: "Target", costco: "Costco",
    }));
    const bootstrap = document.getElementById("storesInitial");
    const byKey = new Map();
    const mounted = new Map();
    const branches = new Map();
    const pending = new Set();
    let catalog, locations, enabled, rows = [], active = false, updated = 0;
    let expanded = null, editing = null, branchRequest, loading, frame, rowHeight, extent = 0;
    let restore, position, dirty = false;
    const ttl = 30000;
    const channel = viewer && window.BroadcastChannel ? new BroadcastChannel("stores:" + viewer) : null;

    function node(tag, className, text) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined) el.textContent = text;
        return el;
    }

    function button(action, text) {
        const el = node("button", "", text);
        el.type = "button";
        el.dataset.storeAction = action;
        return el;
    }

    async function request(path, {signal, body, json} = {}) {
        const headers = {"X-Requested-With": "fetch"};
        if (json) {
            headers["Content-Type"] = "application/json";
            headers["X-CSRF-Token"] = await window.shoppingQuantityToken();
            headers["X-Viewer-User-Id"] = viewer;
            body = JSON.stringify(json);
        }
        const url = new URL(path, location.origin);
        if (viewer) url.searchParams.set("viewer_user_id", viewer);
        const response = await fetch(url, {
            method: body ? "POST" : "GET", body, signal, cache: "no-store",
            headers,
        });
        if (response.status === 409) throw new Error("Stores changed. Review your selection again.");
        if (!response.ok || response.redirected) throw new Error("Store request failed");
        const data = await response.json();
        if (data.ok === false) throw new Error(data.error);
        return data;
    }

    function scrollRoot() {
        return content && /auto|scroll/.test(getComputedStyle(content).overflowY)
            ? content : document.scrollingElement;
    }

    function listOffset() {
        const root = scrollRoot();
        return (root === content ? root.getBoundingClientRect().top : 0) - list.getBoundingClientRect().top;
    }

    function snapshot() {
        if (!rowHeight || page.hidden) return null;
        const offset = listOffset();
        const index = Math.max(0, Math.min(rows.length - 1, indexAt(offset)));
        return {
            key: rows[index]?.key, delta: offset - topAt(index), scroll: scrollRoot().scrollTop,
            expanded, query: search.value, sort: sort.value, filter: filter.value,
        };
    }

    function remember() {
        position = snapshot();
        if (preferences && position) {
            history.replaceState({...history.state, stores: {...position, viewer}}, "");
        }
    }

    function preferencesFrom(saved) {
        if (!saved) return;
        for (const input of [sort, filter]) {
            const value = input === sort ? saved.sort : saved.filter;
            if ([...input.options].some(option => option.value === value)) input.value = value;
        }
        search.value = saved.query || "";
    }

    function resetView() {
        restore = null;
        position = null;
        try {
            if (preferences) sessionStorage.setItem(preferences, JSON.stringify({sort: sort.value, filter: filter.value}));
        } catch { /* optional in private browsing */ }
        if (listOffset() > 0) scrollRoot().scrollTop = 0;
        render();
    }

    function miles(value) {
        return Number.isFinite(value) ? value.toLocaleString(undefined, {maximumFractionDigits: 2}) + " mi" : "";
    }

    function updateLocation(entry, store) {
        const control = entry.querySelector("[data-store-action=locations]");
        const info = locations?.get(store.key);
        control.setAttribute("aria-expanded", expanded === store.key);
        const title = info?.count ? info.count + (info.count === 1 ? " location" : " locations") : "Locations";
        control.setAttribute("aria-label", title + " for " + store.label);
        control.textContent = title + (expanded === store.key ? " ▴" : " ▾");
        if (info && miles(info.miles)) control.append(node("small", "", miles(info.miles)));
    }

    function updateToggle(entry, store) {
        const toggle = entry.querySelector("[role=switch]");
        const on = enabled.has(store.key);
        toggle.setAttribute("aria-checked", on);
        toggle.setAttribute("aria-disabled", pending.has(store.key));
        toggle.textContent = pending.has(store.key) ? "Saving…" : on ? "Enabled" : "Disabled";
    }

    function makeEntry(store) {
        const entry = node("div", "store-entry");
        entry.dataset.storeRow = store.key;
        entry.dataset.signature = signature(store);
        entry.setAttribute("role", "listitem");
        const line = node("div", "store-line");
        const cell = node("div", "app-page-store-cell");
        const brand = store.key.replaceAll("_", "-").replace(/[^a-z0-9-]/gi, "");
        const logo = node("span", "app-page-store-logo store-logo store-logo-" + brand,
            logos.get(store.key) || store.label.slice(0, 2).toUpperCase());
        logo.setAttribute("aria-hidden", "true");
        const name = node("div", "store-name");
        name.title = store.label;
        name.append(node("strong", "", store.label), node("small", "", store.host || "No store link"));
        cell.append(logo, name);
        const toggle = button("toggle");
        toggle.setAttribute("role", "switch");
        toggle.setAttribute("aria-label", "Enable " + store.label);
        const actions = node("div", "stores-actions");
        if (store.url) {
            const link = node("a", "", "Open Store");
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            link.href = store.url;
            link.setAttribute("aria-label", "Open Store – " + store.label);
            actions.append(link);
        }
        const manage = button("manage", "Manage");
        manage.setAttribute("aria-label", "Manage " + store.label);
        actions.append(manage);
        line.append(cell, toggle, button("locations"), actions);
        entry.append(line);
        updateToggle(entry, store);
        updateLocation(entry, store);
        selection.decorate(entry);
        return entry;
    }

    // All results are searchable from the first response. Only the open row
    // has variable height. Keep it and keyboard focus mounted during scrolling.
    let openIndex = -1;
    const topAt = index => index * rowHeight + (openIndex >= 0 && index > openIndex ? extent : 0);
    function indexAt(y) {
        const index = Math.floor(y / rowHeight);
        return openIndex < 0 || index <= openIndex ? index : Math.max(openIndex, Math.floor((y - extent) / rowHeight));
    }

    function schedule() {
        if (active && !frame) frame = requestAnimationFrame(paint);
    }

    function paint() {
        cancelAnimationFrame(frame);
        frame = 0;
        if (!active || page.hidden || !rowHeight) return;
        const offset = listOffset();
        const focused = document.activeElement.closest("[data-store-row]")?.dataset.storeRow;
        const first = Math.max(0, indexAt(offset) - 8);
        const end = Math.min(rows.length, indexAt(offset + innerHeight) + 10);
        const large = rows.length > 160;
        const desired = new Set();
        for (let i = first; i < end; i++) desired.add(i);
        if (openIndex >= 0) desired.add(openIndex);
        if (focused) {
            const i = rows.findIndex(store => store.key === focused);
            if (i >= 0) desired.add(i);
        }
        // Finish short lists in idle frames even when the user never scrolls.
        if (!large) {
            let budget = 20;
            for (let i = 0; i < rows.length; i++) {
                if (mounted.has(rows[i].key)) desired.add(i);
                else if (budget > 0) { desired.add(i); budget--; }
            }
            if (desired.size < rows.length) schedule();
        }
        const keep = new Set([...desired].map(i => rows[i].key));
        for (const [key, entry] of mounted) {
            if (!keep.has(key)) { entry.remove(); mounted.delete(key); }
        }
        let next = list.firstElementChild;
        for (const index of [...desired].sort((a, b) => a - b)) {
            const store = rows[index];
            let entry = mounted.get(store.key);
            if (!entry) {
                entry = makeEntry(store);
                mounted.set(store.key, entry);
            }
            entry.style.top = topAt(index) + "px";
            entry.setAttribute("aria-posinset", index + 1);
            entry.setAttribute("aria-setsize", rows.length);
            if (entry !== next) list.insertBefore(entry, next);
            next = entry.nextElementSibling;
        }
        list.dataset.ready = String(rows.length);
    }

    function layout() {
        rowHeight = parseFloat(getComputedStyle(list).getPropertyValue("--store-height")) || 84;
        extent = find(".store-details")?.offsetHeight || 0;
        list.style.height = topAt(rows.length) + "px";
        paint();
    }

    function render(anchor) {
        if (!catalog || !active) return;
        const query = search.value.trim().toLocaleLowerCase();
        const mode = filter.value;
        const needsLocation = ["with","without"].includes(mode) || sort.value === "nearest";
        const matches = {
            enabled: row => enabled.has(row.key), disabled: row => !enabled.has(row.key),
            with: row => locations.has(row.key), without: row => !locations.has(row.key),
        };
        rows = catalog.rows.filter(row => (!query || row.terms.includes(query))
            && (!matches[mode] || (needsLocation && !locations) || matches[mode](row)));
        const nearest = row => locations?.get(row.key)?.miles ?? Infinity;
        const order = {
            az: (a,b) => collator.compare(a.label,b.label),
            za: (a,b) => collator.compare(b.label,a.label),
            enabled: (a,b) => Number(enabled.has(b.key)) - Number(enabled.has(a.key)),
            nearest: (a,b) => nearest(a) - nearest(b),
        }[sort.value];
        if (order) rows.sort(order);
        openIndex = rows.findIndex(row => row.key === expanded);
        if (openIndex < 0 && expanded !== null) collapse();
        const count = catalog.rows.length;
        find("[data-store-count]").textContent = count;
        page.querySelectorAll("[data-store-enabled]").forEach(el => el.textContent = enabled.size);
        find('[data-store-action="add"]').hidden = !catalog.can_manage;
        find('[data-store-action="clear"]').hidden = !query && mode === "all" && sort.value === "saved";
        status.textContent = !count ? "No stores configured yet." : !rows.length ? "No matching stores."
            : rows.length + (rows.length === count ? "" : " of " + count) + (count === 1 ? " store" : " stores");
        if (needsLocation && !locations) status.textContent += " · Waiting for locations";
        else if (sort.value === "nearest" && !rows.some(row => Number.isFinite(nearest(row)))) {
            status.textContent += " · No saved distances";
        }
        layout();
        selection.sync();
        const returning = restore && (!needsLocation || locations);
        if (returning) {
            anchor = restore;
            restore = null;
            if (anchor.expanded && rows.some(row => row.key === anchor.expanded) && expanded !== anchor.expanded) {
                expand(anchor.expanded);
            }
        }
        if (anchor) {
            const index = rows.findIndex(row => row.key === anchor.key);
            const root = scrollRoot();
            const top = index >= 0 && anchor.delta >= 0
                ? root.scrollTop + topAt(index) + anchor.delta - listOffset() : anchor.scroll;
            root.scrollTo({top, behavior: "instant"});
            paint();
            if (returning) {
                // A previous workspace's smooth scroll can finish on the next
                // compositor frame, particularly in the mobile content pane.
                requestAnimationFrame(() => {
                    if (!active || page.hidden || position !== anchor) return;
                    root.scrollTo({top, behavior: "instant"});
                    paint();
                });
            }
        }
    }
    const detailsObserver = new ResizeObserver(() => {
        if (active && expanded !== null) layout();
    });

    function collapse() {
        branchRequest?.abort();
        detailsObserver.disconnect();
        find(".store-details")?.remove();
        const key = expanded;
        expanded = null;
        openIndex = -1;
        if (mounted.has(key) && byKey.has(key)) updateLocation(mounted.get(key), byKey.get(key));
    }

    function expand(key) {
        collapse();
        expanded = key;
        openIndex = rows.findIndex(row => row.key === key);
        paint();
        const entry = mounted.get(key);
        updateLocation(entry, byKey.get(key));
        const region = node("div", "store-details");
        region.setAttribute("role", "region");
        region.setAttribute("aria-label", "Saved locations for " + byKey.get(key).label);
        entry.append(region);
        detailsObserver.observe(region);
        loadBranches(key, region);
    }

    async function loadBranches(key, region) {
        branchRequest?.abort();
        const controller = branchRequest = new AbortController();
        const {signal} = controller;
        region.textContent = "Loading locations…";
        try {
            let data = branches.get(key);
            if (!data || Date.now() - data.time > ttl) {
                data = await request("/api/stores/locations/" + encodeURIComponent(key), {signal});
                if (signal.aborted) return;
                if (branches.size >= 8) branches.delete(branches.keys().next().value);
                branches.set(key, {...data, time: Date.now()});
            }
            const title = data.address ? "Selected · " + data.address : "No selected location";
            region.replaceChildren(node("strong", "", title));
            if (!data.branches.length) region.append(node("p", "", "No nearby locations saved."));
            const settings = find('.app-page-rail a[href$="#storeOptionsSection"]').cloneNode(true);
            settings.textContent = "Location settings";
            region.append(node("div"));
            region.lastChild.append(settings);
            let index = 0;
            function more() {
                if (signal.aborted || !region.isConnected) return;
                const batch = document.createDocumentFragment();
                const end = Math.min(index + 16, data.branches.length);
                for (; index < end; index++) {
                    const item = data.branches[index];
                    const row = node("div", "store-branch");
                    row.append(node("span", "", [item.address, miles(item.miles)].filter(Boolean).join(" · ")));
                    if (item.address === data.address && item.miles === data.miles) {
                        row.append(node("strong", "", "Selected"));
                    } else {
                        const use = button("choose", "Select");
                        use.dataset.index = item.index;
                        use.setAttribute("aria-label", "Select " + item.address);
                        row.append(use);
                    }
                    batch.append(row);
                }
                region.append(batch);
                if (index < data.branches.length) requestAnimationFrame(more);
            }
            more();
            layout();
        } catch {
            if (signal.aborted) return;
            region.replaceChildren("Couldn’t load saved locations. ", button("detail-retry", "Retry"));
        }
    }

    function acceptCatalog(data) {
        catalog = data;
        enabled = new Set(data.enabled);
        byKey.clear();
        for (const row of data.rows) {
            // Old saved links may have malformed hosts or ports.
            if (row.url) {
                try { row.host = new URL(row.url).hostname; }
                catch { row.url = ""; }
            }
            row.terms = [row.label, row.key, row.url].join(" ").toLocaleLowerCase();
            byKey.set(row.key, row);
        }
        for (const [key, entry] of mounted) {
            const row = byKey.get(key);
            if (!row) continue;
            if (entry.dataset.signature !== signature(row)) {
                const replacement = makeEntry(row);
                if (entry.lastChild.classList.contains("store-details")) replacement.append(entry.lastChild);
                entry.replaceWith(replacement);
                mounted.set(key, replacement);
            } else updateToggle(entry, row);
        }
    }

    function signature(row) {
        return JSON.stringify([row.label, row.url]);
    }

    async function refresh(initial) {
        loading?.abort();
        const controller = loading = new AbortController();
        const {signal} = controller;
        find('[data-store-action="retry"]').hidden = true;
        error.textContent = "";
        try {
            const data = initial || await request("/api/stores/catalog", {signal});
            if (signal.aborted) return;
            const anchor = snapshot();
            const previous = enabled;
            acceptCatalog(data);
            render(anchor);
            if (previous && (previous.size !== enabled.size || data.enabled.some(key => !previous.has(key))))
                syncShopping();
            // Let the list paint before requesting the saved location summary.
            await new Promise(requestAnimationFrame);
            if (signal.aborted) return;
            const summary = await request("/api/stores/locations", {signal});
            if (signal.aborted) return;
            locations = new Map(Object.entries(summary.locations));
            find("[data-saved-location-count]").textContent = summary.saved_count;
            for (const [key, entry] of mounted) updateLocation(entry, byKey.get(key));
            updated = Date.now();
            dirty = false;
            render(snapshot());
        } catch {
            if (signal.aborted) return;
            if (!catalog) status.textContent = "Couldn’t load stores.";
            else error.textContent = "Some store information couldn’t be refreshed.";
            find('[data-store-action="retry"]').hidden = false;
        }
    }

    async function applyBulk(json) {
        if (pending.size) throw new Error("Wait for the current store change to finish.");
        const token = Symbol();
        pending.add(token);
        try {
            const result = await request("/api/stores/bulk-enabled", {json});
            loading?.abort();
            catalog.enabled = result.enabled;
            enabled = new Set(result.enabled);
            if (active) {
                for (const [id, entry] of mounted) updateToggle(entry, byKey.get(id));
                render(snapshot());
                if (!locations) refresh(catalog);
            } else dirty = true;
            channel?.postMessage("changed");
            syncShopping();
        } catch (err) {
            invalidate(false);
            throw err;
        } finally {
            pending.delete(token);
        }
    }

    // The shopping rail displays the first five enabled stores. Other shopping
    // workspaces and the advanced settings form refresh on their next visit.
    function syncShopping() {
        const target = document.querySelector('[data-lazy-section="store-options"]');
        if (target) target.dataset.lazyLoaded = "";
        const stores = [...enabled].map(key => byKey.get(key)).filter(Boolean).slice(0, 5);
        const shopping = document.querySelector("[data-shopping-stores]");
        if (shopping) {
            const icon = document.querySelector("[data-shopping-store-icon]");
            shopping.replaceChildren();
            for (const store of stores) {
                const li = node("li");
                li.append(icon.content.cloneNode(true), node("span", "", store.label));
                shopping.append(li);
            }
            if (!stores.length) shopping.append(node("li", "", "No enabled stores yet."));
        }
        window.PriceComparison?.reload();
        window.shoppingWorkspace?.refresh();
    }

    function manage(key) {
        editing = key;
        const store = byKey.get(key);
        const fields = form.elements;
        fields.store_label.value = store?.label || "";
        fields.store_url.value = store?.url || "";
        fields.urlStoreSelector.value = store?.selector || "";
        find("#storesDialogTitle").textContent = store ? "Manage " + store.label : "Add Store";
        form.querySelector('[role=alert]').textContent = "";
        form.querySelector('[data-store-action=delete]').hidden = !store || !catalog.can_manage;
        form.querySelector('[type=submit]').hidden = !catalog.can_manage;
        for (const input of form.querySelectorAll("input")) input.readOnly = !catalog.can_manage;
        dialog.showModal();
    }

    async function save(action, key, control) {
        if (pending.size) {
            error.textContent = "Please wait for the current store change to finish.";
            return;
        }
        const modal = action === "save" || action === "delete";
        const alert = modal ? form.querySelector("[role=alert]") : error;
        alert.textContent = "";
        const encoded = encodeURIComponent(key);
        let body = new FormData();
        let path;
        if (action === "toggle") {
            path = "/api/stores/" + encoded + "/enabled";
            body.set("enabled", enabled.has(key) ? "0" : "1");
        } else if (action === "choose") {
            path = "/select_nearby_store_location/" + encoded;
            body.set("nearby_index", control.dataset.index);
        } else if (action === "delete") {
            if (!confirm("Remove " + byKey.get(key).label + " from your stores?")) return;
            path = "/delete_store/" + encoded;
        } else {
            body = new FormData(form);
            if (!body.get("store_label").trim()) {
                alert.textContent = "Enter a store name.";
                return;
            }
            for (const field of ["store_url", "urlStoreSelector"]) {
                if (body.get(field) && !/^https?:\/\//i.test(body.get(field))) {
                    alert.textContent = "Use an http or https link.";
                    return;
                }
            }
            path = key === null ? "/add_store" : "/update_store/" + encoded;
        }
        if (modal) body.set("view", "directory");
        pending.add(key);
        if (modal) form.querySelectorAll("button").forEach(el => el.disabled = true);
        if (action === "toggle") updateToggle(mounted.get(key), byKey.get(key));
        if (action === "choose") control.disabled = true;
        try {
            const result = await request(path, {body});
            loading?.abort();
            const anchor = active ? snapshot() : null;
            if (action === "toggle") {
                catalog.enabled = result.enabled;
                enabled = new Set(result.enabled);
            } else if (action === "choose") {
                branches.delete(key);
                if (active && expanded === key) expand(key);
            } else {
                dialog.close();
                acceptCatalog(result);
            }
            if (active) {
                for (const [id, row] of mounted) {
                    if (byKey.has(id)) updateToggle(row, byKey.get(id));
                }
                render(anchor);
                if (action === "toggle" && !mounted.has(key)) filter.focus({preventScroll: true});
            }
            channel?.postMessage("changed");
            syncShopping();
            if (!active) dirty = true;
            else if (action !== "toggle" || !locations) refresh(catalog);
        } catch {
            alert.textContent = "Couldn’t confirm the change. Check your connection and try again.";
            dirty = true;
        } finally {
            pending.delete(key);
            if (modal) form.querySelectorAll("button").forEach(el => el.disabled = false);
            if (action === "choose") control.disabled = false;
            if (mounted.has(key) && byKey.has(key)) updateToggle(mounted.get(key), byKey.get(key));
        }
    }

    page.addEventListener("click", event => {
        const control = event.target.closest("[data-store-action]");
        if (!control) return;
        const key = control.closest("[data-store-row]")?.dataset.storeRow;
        const action = control.dataset.storeAction;
        switch (action) {
            case "add": manage(null); break;
            case "manage": manage(key); break;
            case "cancel": dialog.close(); break;
            case "delete": save(action, editing, control); break;
            case "toggle": case "choose": save(action, key, control); break;
            case "clear":
                search.value = "";
                sort.value = "saved";
                filter.value = "all";
                resetView();
                search.focus({preventScroll: true});
                break;
            case "locations":
                if (expanded === key) { collapse(); layout(); }
                else expand(key);
                break;
            case "detail-retry": expand(key); break;
            case "retry": refresh(); break;
        }
    });
    form.addEventListener("submit", event => {
        event.preventDefault();
        if (catalog.can_manage) save("save", editing);
    });
    dialog.addEventListener("cancel", event => { if (pending.size) event.preventDefault(); });
    dialog.querySelector("a").addEventListener("click", () => dialog.close());
    filter.addEventListener("change", resetView);
    sort.addEventListener("change", resetView);
    search.addEventListener("input", resetView);

    const selection = window.StoreSelection.attach({
        page, list, mounted, byKey, viewer, request, applyBulk, scrollRoot,
        state: () => ({active, rows, enabled, pending, catalog}),
        remember: () => { remember(); return position; },
    });

    function choose(keys, saved) {
        if (saved) {
            preferencesFrom(saved);
            position = saved;
        }
        selection.choose(keys);
        window.openAppPage("storesPage", {targetId: "storesPage"});
    }

    // Changing a virtual row's height also changes the observed card height.
    // Only respond to width changes and write layout outside the observer turn.
    let lastWidth, resizeFrame;
    const resize = new ResizeObserver(([entry]) => {
        if (lastWidth === entry.contentRect.width) return;
        lastWidth = entry.contentRect.width;
        cancelAnimationFrame(resizeFrame);
        resizeFrame = requestAnimationFrame(() => {
            if (active && !page.hidden) layout();
        });
    });
    const container = find(".app-page-table-card");
    function open() {
        if (active) return;
        active = true;
        restore = position;
        if (preferences && !restore) {
            try {
                if (history.state?.stores?.viewer === viewer) position = restore = history.state.stores;
                preferencesFrom(restore || JSON.parse(sessionStorage.getItem(preferences)));
            } catch { /* Storage may be disabled. */ }
        }
        resize.observe(container);
        document.addEventListener("scroll", schedule, {capture: true, passive: true});
        if (!restore) scrollRoot().scrollTop = 0;
        if (catalog) render();
        if (dirty || !catalog || Date.now() - updated > ttl) {
            dirty = false;
            branches.clear();
            const initial = bootstrap?.isConnected && JSON.parse(bootstrap.textContent);
            bootstrap?.remove();
            refresh(initial);
        }
    }

    function leave() {
        if (!active) return;
        remember();
        active = false;
        selection.clear(false);
        loading?.abort();
        cancelAnimationFrame(frame);
        frame = 0;
        cancelAnimationFrame(resizeFrame);
        resize.disconnect();
        document.removeEventListener("scroll", schedule, true);
        if (dialog.open) dialog.close();
        collapse();
    }

    function invalidate(notify = true) {
        if (notify) channel?.postMessage("changed");
        branches.clear();
        dirty = true;
        if (!active) return;
        if (expanded !== null) expand(expanded);
        refresh();
    }

    if (channel) channel.onmessage = () => invalidate(false);
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", event => {
        if (event.persisted && !page.hidden) { dirty = true; open(); }
    });
    window.storesWorkspace = {open, leave, invalidate, choose};
})();
