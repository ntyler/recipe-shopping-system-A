(() => {
    "use strict";
    let workspace;
    let openHistoryOnLoad = location.hash === "#aiPantryExpired" &&
        new URLSearchParams(location.search).get("keep_history") === "1";
    const scope = () => "pantry:" + recipeFavoriteSyncScope() + ":";
    const paths = {
        all: "aiPantryInventory", soon: "aiPantryUseSoon", expired: "aiPantryExpired", trash: "aiPantryTrash",
        cook: "aiPantryCookWithWhatIHave", feeling: "aiPantryCookWhatImFeeling",
        missing: "aiPantryMissingIngredients", suggestions: "aiPantrySuggestions",
    };
    const sorts = {
        original: "Inventory order", asc: "Name A–Z", desc: "Name Z–A", earliest: "Expiring soonest",
        latest: "Expiring latest", recent: "Recently purchased", oldest: "Oldest purchased",
        quantity: "Quantity", location: "Storage location", category: "Food category",
    };
    const text = value => String(value || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
    const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
    const nice = value => String(value || "").toLowerCase().replaceAll("_", " ").replace(/\b\w/g, ch => ch.toUpperCase());
    const life = item => item.lifecycle_status;
    const isSoon = item => ["soon", "urgent"].includes(life(item).urgency);
    const isExpired = item => life(item).urgency === "expired";
    const eligible = item => !isExpired(item) && item.status !== "used" && item.quantity > 0;
    const name = item => item.ingredient_name || item.product_name;
    const amount = item => [item.quantity, item.unit].join(" ").trim();
    function keepTimeLeft(ms) {
        if (ms <= 0) return "Expired";
        if (ms < 60000) return "Under 1 min left";
        const minutes = Math.ceil(ms / 60000);
        const hours = Math.floor(minutes / 60);
        const days = Math.floor(hours / 24);
        if (days) return days + (days === 1 ? " day" : " days") +
            (hours % 24 ? " " + hours % 24 + " hr" : "") + " left";
        if (hours) return hours + " hr" + (minutes % 60 ? " " + minutes % 60 + " min" : "") + " left";
        return minutes + " min left";
    }
    const section = item => item.category || nice(item.store_section);
    const urgency = (a, b) => life(a).sort_key[0] - life(b).sort_key[0] ||
        collator.compare(life(a).sort_key[1], life(b).sort_key[1]);
    const dateLabel = item => ({best_by:"Best by", expires:"Expires"})[item.expiration_date_type] || "Use by";
    const dateText = item => {
        const status = life(item);
        if (status.key === "untracked") return "No date available";
        if (status.key === "frozen") return "Frozen";
        if (isExpired(item)) {
            const past = ({best_by:"best-by",expires:"expiration"})[item.expiration_date_type] || "use-by";
            return Math.abs(status.days_until) + (status.days_until === -1 ? " day" : " days") + " past " + past;
        }
        if (status.days_until > 3) {
            const day = new Date(status.target_date + "T12:00");
            return status.target_label + " " + (window.interfaceFormats?.date(day) ??
                day.toLocaleDateString(undefined, {month:"short", day:"numeric"}));
        }
        return status.detail;
    };
    function node(tag, value, cls) {
        const el = document.createElement(tag);
        if (value != null) el.textContent = value;
        if (cls) el.className = cls;
        return el;
    }
    function btn(label, action, cls) {
        const el = node("button", label, cls);
        el.type = "button";
        el.onclick = action;
        return el;
    }
    function link(label, url) {
        const el = node("a", label);
        el.href = url;
        el.target = "_blank";
        el.rel = "noopener";
        return el;
    }
    function select(label, choices, value = "") {
        const wrapper = node("label", label);
        const control = node("select");
        for (const [key, title] of choices) control.add(new Option(title, key));
        control.value = value;
        wrapper.append(control);
        return wrapper;
    }
    function mount(root) {
        const find = selector => root.querySelector(selector);
        const clone = id => find("#" + id).content.firstElementChild.cloneNode(true);
        const scroller = root.closest("[data-app-content]");
        const dialog = find("dialog");
        const body = find(".pw-body");
        const warning = find("dialog [role=alert]");
        const search = find(".pw-search input");
        const items = find(".pw-items");
        const bulk = find(".pw-bulk");
        const selectButton = find(".pw-tools [data-pw=select]");
        const checkAll = find("[data-visible]");
        const prefix = scope();
        const setting = key => safeStorageGet(localStorage, prefix + key);
        const remember = (key, value) => safeStorageSet(localStorage, prefix + key, value);
        const initial = find("[data-inventory]");
        let data = JSON.parse(initial.textContent);
        initial.textContent = "";
        let tab = "all", tool, loc = "", filters = {}, visible = [], selecting = false;
        let returnPosition = null;
        let order = setting("sort") || "original";
        let list = setting("view") === "list";
        let grouping = setting("group") || "";
        let confidence = setting("confidence") === "true";
        const selected = new Set();
        let anchorId = null;
        let press = null, heldButton = null;
        const collapsed = new Set();
        let modalVersion = 0, loadVersion = 0, dirty = false, saving = false;
        const cards = new Map();
        const keeps = find(".pw-keeps");
        const keptFilter = find(".pw-kept-filter");
        const keepError = find(".pw-keep-error");
        const keepActions = find(".pw-keep-actions");
        const keepNotice = find(".pw-keep-undo");
        const historyButton = find("[data-keep-history]");
        const keepSteps = [...keepNotice.querySelectorAll("[data-keep-step]")];
        let keepHistory = {}, keepNoticeTimer, keepClock, checkKeepPreview;
        let kept = new Set(), keepProfile = "", keptOnly = false, savingKeep = null, keepRequest = 0;
        let disposeReceipts;
        const entries = new Map();
        const stateKey = prefix + "inventory:state";
        let restored;
        try { restored = JSON.parse(safeStorageGet(sessionStorage,stateKey)); } catch { /* corrupt saved view */ }
        if (restored && typeof restored === "object") {
            search.value = restored.search || "";
            if (data.locations.some(place=>place.value===restored.loc)) loc = restored.loc;
            filters = restored.filters || {};
            if (Array.isArray(restored.collapsed)) restored.collapsed.forEach(label=>collapsed.add(label));
        }
        function rememberView() {
            if (!root.isConnected || root.closest("[hidden]")) return;
            safeStorageSet(sessionStorage,stateKey,JSON.stringify({
                search:search.value,loc,filters,tab,collapsed:[...collapsed],top:scroller.scrollTop
            }));
        }
        function indexItems() {
            const next = new Map();
            for (const item of data.items) {
                const previous = entries.get(item.id);
                if (previous && (previous.item === item || JSON.stringify(previous.item) === JSON.stringify(item))) {
                    next.set(item.id,previous);
                    continue;
                }
                const entry = {item,query:text([name(item),item.product_name,section(item),
                    item.store_section,item.storage_location_label].join(" "))};
                next.set(item.id,entry);
                cards.delete(item.id);
            }
            for (const id of entries.keys()) if (!next.has(id)) cards.delete(id);
            entries.clear();
            for (const [id,entry] of next) entries.set(id,entry);
            // Keep closures bound to the live item for reused cards.
            data.items = data.items.map(item=>entries.get(item.id).item);
        }
        const collection = cookbookCollection(items, prefix+"inventory", entry=>card(entry.item), ()=>{
            renderItems({keepPage:true});
            find(".pw-tools").scrollIntoView({block:"nearest"});
        });
        collection.display(find(".pw-display"),()=>{});
        const limit = find(".pw-display select");
        limit.setAttribute("aria-label","Display pantry items");
        limit.options[0].textContent = "All items";
        indexItems();

        async function get(view, id, signal) {
            const url = new URL(root.dataset.url, location.origin);
            url.searchParams.set("view", view);
            if (id) url.searchParams.set("id", id);
            if (view === "items") url.searchParams.set("progressive","1");
            const response = await fetch(url, {signal,cache:"no-store",headers: {"X-Requested-With":"fetch"}});
            if (!response.ok || response.redirected) throw new Error("Couldn’t load this view. Please try again.");
            return ["item","items","food-rules"].includes(view) ? response.json() : response.text();
        }
        function error(message) {
            if (dialog.open) {
                warning.hidden = false;
                warning.textContent = message;
                warning.scrollIntoView({block:"nearest"});
            } else {
                const alert = find(".pw-error");
                alert.hidden = false;
                alert.replaceChildren(message, btn("Retry", () => refresh()));
            }
        }
        function toast(message) {
            showRecipeQuantityUpdatedMessage("", "", "", message);
        }
        let inventoryController;
        async function refresh() {
            const version = ++loadVersion;
            try {
                inventoryController?.abort();
                inventoryController = new AbortController();
                const next = await get("items", null, inventoryController.signal);
                if (version !== loadVersion) return false;
                data = next;
                selected.clear();
                anchorId = null;
                find(".pw-error").hidden = true;
                indexItems();
                if (next.review_pending) recheckRules();
                else {
                    reviewController?.abort();
                    delete root.dataset.reviewing;
                }
                if (loc && !data.locations.some(l => l.value === loc)) loc = "";
                render(true);
                return true;
            } catch (err) {
                if (version === loadVersion) error(err.message);
                return false;
            }
        }
        function close() {
            if (saving || (dirty && !confirm("Discard unsaved changes?"))) return;
            checkKeepPreview = null;
            dialog.close();
            disposeReceipts?.();
            disposeReceipts = null;
            body.replaceChildren();
            dirty = false;
            ++modalVersion;
        }
        function panel(title, wide = false) {
            checkKeepPreview = null;
            disposeReceipts?.();
            disposeReceipts = null;
            ++modalVersion;
            dirty = false;
            warning.hidden = true;
            find("#pwTitle").textContent = title;
            dialog.classList.toggle("pw-wide", wide);
            body.classList.remove("pw-menu");
            body.replaceChildren();
            if (!dialog.open) dialog.showModal();
            dialog.scrollTop = 0;
            find("dialog [data-pw=close]").focus({preventScroll:true});
            return modalVersion;
        }
        function menu(title) {
            panel(title);
            body.classList.add("pw-menu");
        }
        dialog.oncancel = event => { event.preventDefault(); close(); };
        dialog.oninput = event => { if (event.target.closest("form")) dirty = true; };
        window.addEventListener("beforeunload", event => {
            if (dirty && dialog.open) { event.preventDefault(); event.returnValue = ""; }
        });
        function applyEdit(result) {
            const entry = entries.get(result.card.id);
            if (!entry || data.today!==result.today) return false;
            const old = entry.item, index = data.items.indexOf(old);
            if (index<0) return false;
            data.items.splice(index,1);
            data.items.splice(result.position,0,result.card);
            data.locations = result.locations;
            data.low_stock = result.low_stock;
            data.revision = result.revision;
            indexItems();
            const updated = entries.get(result.card.id);
            if (!grouping && updated !== entry && entry.node?.parentNode === items) {
                updated.node = card(updated.item);
                entry.node.replaceWith(updated.node);
            }
            render(true);
            return true;
        }

        async function submit(url, payload = new FormData(), then, onDuplicate) {
            if (saving) return;
            saving = true;
            warning.hidden = true;
            const area = dialog.open ? body : root;
            area.inert = true;
            area.setAttribute("aria-busy", "true");
            try {
                const headers = {"X-Requested-With":"fetch", "X-Pantry-Workspace":"1"};
                const previous = data;
                if (url==="/pantry/selection") Object.assign(headers,await batchHeaders());
                if (url==="/pantry/items/move_selected") headers["X-Pantry-Revision"]=payload.get("revision");
                if (url.endsWith("/update") && url.startsWith("/pantry/items/") && data.revision)
                    headers["X-Pantry-Revision"] = data.revision;
                if (!(payload instanceof FormData)) {
                    headers["Content-Type"] = "application/json";
                    payload = JSON.stringify(payload);
                }
                const response = await fetch(url, {method:"POST", body:payload, headers});
                if (response.redirected || !response.headers.get("content-type")?.includes("application/json")) {
                    throw new Error("Couldn’t confirm the change. Refresh to check your inventory.");
                }
                const result = await response.json();
                if (response.status === 409 && result.duplicate && onDuplicate) {
                    onDuplicate(result.duplicate);
                    return;
                }
                if (response.status === 409 && url === "/pantry/cleanup") await refresh();
                if (!response.ok || !result.ok) throw new Error(result.error || result.message || "Update failed.");
                dirty = false;
                saving = false;
                if (selecting) setSelecting(false);
                close();
                if (url === "/pantry/add_missing") {
                    await refreshLazySection("recipe-view", {cacheBust:true});
                } else if (result.card && previous===data && !root.hasAttribute("data-reviewing") && applyEdit(result)) {
                    // The server confirmed this row and its new inventory revision.
                    // Discard any older snapshot still on the wire.
                    ++loadVersion;
                    inventoryController?.abort();
                } else if (url !== "/pantry/receipt/upload") {
                    await refresh();
                }
                if (result.message) toast(result.message);
                if (then) then(result);
                if (result.shopping_changed) {
                    window.dispatchEvent(new Event("recipe-cart-changed"));
                    window.dispatchEvent(new Event("pantry-updated"));
                    await refreshLazySection("recipe-view", {cacheBust:true});
                }
            } catch (err) {
                error(err.message);
            } finally {
                saving = false;
                area.inert = false;
                area.removeAttribute("aria-busy");
            }
        }

        // Keep choices belong to the assistant profile and batch, independent of
        // Pantry's bulk action selection, search, pagination and display order.
        function paintKeep(control, id) {
            const on = kept.has(id);
            control.setAttribute("aria-pressed", String(on));
            control.querySelector("span").textContent = savingKeep?.id === id ? "Saving…" : on ? "Kept" : "Keep";
            control.setAttribute("aria-disabled", String(!!savingKeep));
        }
        function updateKeepActions() {
            keepActions.hidden = keeps.hidden || !selecting;
            if (keepActions.hidden) return;
            const locked = !keepProfile || !!savingKeep;
            const ids = [...selected];
            for (const button of keepActions.children) {
                const keep = button.dataset.pw === "keep";
                button.disabled = locked || !ids.some(id => kept.has(id) !== keep);
                button.querySelector("span").textContent = savingKeep?.ids && savingKeep.keep === keep
                    ? "Saving…" : button.getAttribute("aria-label");
            }
        }
        function setKeepDeadline(clock, entry) {
            const date = new Date(entry.expires_at * 1000);
            const stamp = window.interfaceFormats?.dateTime(date) ?? date.toLocaleString();
            clock.dateTime = date.toISOString();
            clock.title = "Expires " + stamp;
            return stamp;
        }
        function deadlineLine(entry, preview = false) {
            const line = node("div", null, "pw-keep-deadline");
            const clock = node("time", null, "pw-keep-left");
            const stamp = setKeepDeadline(clock, entry);
            line.append(clock, node("span", (preview ? "Change and saved selection expire " : "Expires ") + stamp));
            return line;
        }
        // One timer for all visible steps. The server still verifies the deadline on every write.
        function updateKeepClocks() {
            clearTimeout(keepClock);
            if (keeps.hidden || !root.isConnected) return;
            const now = Date.now();
            let wait = Infinity, expired = false;
            for (const clock of root.querySelectorAll(".pw-keep-left[datetime]")) {
                const left = Date.parse(clock.dateTime) - now;
                const text = keepTimeLeft(left);
                if (clock.textContent !== text) {
                    clock.textContent = text;
                    if (left <= 0) expired = true;
                }
                clock.classList.toggle("is-soon", left < 86400000);
                if (left > 0) wait = Math.min(wait, left % 60000 || 60000);
                else clock.closest(".pw-keep-step")?.querySelectorAll("button").forEach(button => button.disabled = true);
            }
            if (Number.isFinite(wait)) keepClock = setTimeout(updateKeepClocks, wait + 10);
            if (expired) {
                checkKeepPreview?.();
                syncKeeps();
            }
        }
        function renderKeepHistory(container) {
            container.replaceChildren();
            for (const direction of ["undo","redo"]) {
                const entry = keepHistory[direction];
                if (!entry) continue;
                const undo = direction === "undo";
                const list = node("ol");
                for (const step of [entry, ...entry.later]) {
                    const row = node("li");
                    const count = step.count + (step.count === 1 ? " item" : " items");
                    const willKeep = undo ? !step.keep : step.keep;
                    const selectedCount = step.selection?.selected.length ?? step.selected_count;
                    row.append(node("strong", willKeep ? "Mark " + count + " to keep" : "Clear Keep for " + count),
                        node("small", selectedCount + " of " + step.count + " selected"), deadlineLine(step));
                    list.append(row);
                }
                container.append(node("h4", undo ? "Undo" : "Redo"), list);
            }
            if (!container.childElementCount) container.append(node("p", "No Keep changes are available."));
        }
        function showKeepHistory() {
            panel("Keep history");
            const container = node("div", null, "pw-keep-history");
            body.append(node("p", "Each change and its saved selection expire together. The next step is listed first."),
                container);
            renderKeepHistory(container);
            updateKeepClocks();
        }
        historyButton.onclick = () => {
            showKeepHistory();
            syncKeeps();
        };
        function previewKeepStep(direction) {
            const entry = keepHistory[direction];
            if (!entry || savingKeep) return;
            const undo = direction === "undo";
            const action = undo ? "Undo" : "Redo";
            const willKeep = undo ? !entry.keep : entry.keep;
            const revision = data.revision, profile = keepProfile;
            // Look up every batch, including items hidden by filters or pagination.
            const affected = entry.ids?.map(id => entries.get(id)?.item) || [];
            const complete = affected.length === entry.count && affected.every(item => item && isExpired(item));
            panel(action + " preview");

            let saved = entry.selection, dirtySelection = false;
            // A sync must never replace a reviewed step with a different one.
            checkKeepPreview = () => {
                const current = keepHistory[direction];
                if (entry.expires_at * 1000 <= Date.now()) {
                    checkKeepPreview = null;
                    body.replaceChildren(node("p", "This change and its saved selection have expired. Your Keep choices are unchanged."),
                        btn("Back to Pantry", close));
                    return false;
                }
                if (complete && saved && !keeps.hidden && keepProfile === profile && current?.token === entry.token &&
                    keepHistory.revision === revision && data.revision === revision) {
                    if (current.selection.version > saved.version) {
                        showSelection(current.selection, "Updated on another device. Review your selection.");
                    }
                    return true;
                }
                checkKeepPreview = null;
                body.replaceChildren(btn("Reload Pantry", () => { close(); refresh(); }));
                error("Your Pantry or Keep history changed. Reload Pantry to review the latest items.");
                return false;
            };
            if (!checkKeepPreview()) return;
            const heading = node("h4");
            const selection = node("label", null, "pw-keep-all");
            const all = node("input");
            all.type = "checkbox";
            all.setAttribute("aria-label", "Select all items");
            const summary = node("small");
            summary.setAttribute("role", "status");
            selection.append(all, node("span", "Select all"), summary);
            const syncStatus = node("div", null, "pw-keep-sync");
            const message = node("small");
            message.setAttribute("role", "status");
            const retry = btn("Retry", saveSelection);
            retry.hidden = true;
            syncStatus.append(message, retry);
            const list = node("ul", null, "pw-keep-items");
            list.setAttribute("aria-label", "Affected items");
            const choices = [];
            affected.sort((a,b) => collator.compare(name(a), name(b)) || urgency(a,b));
            for (const item of affected) {
                const row = node("li");
                const label = node("label");
                const check = node("input");
                check.type = "checkbox";
                check.value = item.id;
                choices.push(check);
                const status = life(item);
                const day = new Date(status.target_date + "T12:00");
                const date = window.interfaceFormats?.date(day) ?? day.toLocaleDateString();
                const details = [amount(item), item.storage_location_label || "Unset", status.target_label + " " + date];
                const info = node("span");
                info.append(node("strong", name(item)), node("small", details.filter(Boolean).join(" · ")));
                label.append(check, info);
                row.append(label);
                list.append(row);
            }
            const footer = node("footer");
            const selectedIds = () => choices.filter(check => check.checked).map(check => check.value);
            const apply = btn(action, () => {
                if (savingKeep || dirtySelection || !checkKeepPreview()) return;
                const ids = selectedIds();
                if (!ids.length) return;
                close();
                syncKeeps({[direction]:entry.token, ids, selection_version:saved.version});
            }, "pw-primary");
            function updateSelection() {
                const n = selectedIds().length;
                all.checked = n === choices.length;
                all.indeterminate = n > 0 && !all.checked;
                apply.disabled = !n || !!savingKeep || dirtySelection;
                summary.textContent = n + " of " + choices.length + " selected";
                const count = n + (n === 1 ? " item" : " items");
                heading.textContent = n ? (willKeep ? "Mark " + count + " to keep" : "Clear Keep for " + count)
                    : "Select items to " + direction;
            }
            function showSelection(next, text) {
                saved = next;
                dirtySelection = false;
                retry.hidden = true;
                const checked = new Set(saved.selected);
                for (const choice of choices) choice.checked = checked.has(choice.value);
                message.textContent = text;
                updateSelection();
            }
            async function saveSelection() {
                dirtySelection = true;
                updateSelection();
                if (savingKeep) return;
                // Supersede earlier reads. Drain rapid checkbox edits in order, even if the dialog closes.
                ++keepRequest;
                savingKeep = {preview:true};
                paintKeeps();
                retry.hidden = true;
                message.textContent = "Saving selection…";
                try {
                    while (dirtySelection) {
                        dirtySelection = false;
                        const result = await window.assistantTrashKeeps.savePreview({
                            profile, revision, [direction]:entry.token, ids:selectedIds(), selection_version:saved.version
                        });
                        saved = result.selection;
                    }
                    message.textContent = "Selection saved";
                    if (entry.expires_at * 1000 - Date.now() <= 86400000) {
                        document.dispatchEvent(new Event("notifications:changed"));
                    }
                } catch (err) {
                    if (err.selection) {
                        showSelection(err.selection, "Updated on another device. Review your selection.");
                    } else if (err.status === 409) {
                        keepHistory = {};
                    } else {
                        dirtySelection = true;
                        retry.hidden = false;
                        message.textContent = "Selection not saved. Try again.";
                    }
                    if (!body.contains(list)) toast(err.message || "Selection not saved.");
                } finally {
                    if (keepHistory[direction]?.token === entry.token) keepHistory[direction].selection = saved;
                    savingKeep = null;
                    updateSelection();
                    paintKeeps();
                    if (data.revision !== revision || !keepHistory[direction]) syncKeeps();
                }
            }
            all.onchange = () => {
                for (const choice of choices) choice.checked = all.checked;
                saveSelection();
            };
            list.onchange = saveSelection;
            showSelection(saved, saved.version ? "Selection saved" : "Selections sync across your devices.");
            footer.append(btn("Cancel", close), apply);
            body.append(heading, node("p", "Selected items will be " + (willKeep ? "unchecked" : "checked") +
                " in AI Assistant Trash previews. Nothing moves to Trash."), deadlineLine(entry, true), selection, syncStatus, list, footer);
            updateKeepClocks();
            if (list.scrollHeight > list.clientHeight) list.tabIndex = 0;
            syncKeeps();
        }
        function paintKeeps() {
            checkKeepPreview?.();
            items.classList.toggle("pw-has-keeps", !keeps.hidden && !!keepProfile);
            updateKeepActions();
            keepNotice.hidden = keeps.hidden || !(keepHistory.undo || keepHistory.redo);
            historyButton.hidden = keepNotice.hidden;
            historyButton.disabled = !!savingKeep;
            if (keeps.hidden) return;
            for (const step of keepSteps) {
                const direction = step.dataset.keepStep;
                const entry = keepHistory[direction];
                step.hidden = !entry;
                const clock = step.querySelector(".pw-keep-left");
                if (!entry) {
                    clock.removeAttribute("datetime");
                    continue;
                }
                setKeepDeadline(clock, entry);
                const count = entry.count + (entry.count === 1 ? " item" : " items");
                const undo = direction === "undo";
                const message = entry.keep
                    ? (undo ? "Marked " + count + " to keep." : "Keep " + count + ".")
                    : (undo ? "Cleared Keep for " : "Clear Keep for ") + count + ".";
                const status = step.querySelector("span");
                if (status.textContent !== message) status.textContent = message;
                const depth = entry.available;
                const history = step.querySelector("small");
                const summary = depth + (depth === 1 ? " change" : " changes") + " available to " + direction;
                if (history.textContent !== summary) history.textContent = summary;
                const preview = step.querySelector(".pw-keep-preview");
                preview.disabled = !!savingKeep;
                const partial = entry.selection && entry.selection.selected.length !== entry.count;
                preview.textContent = partial ? "Preview (" + entry.selection.selected.length + "/" + entry.count + ")" : "Preview";
                const button = step.querySelector("[data-keep-apply]");
                if (partial) button.setAttribute("aria-haspopup", "dialog");
                else button.removeAttribute("aria-haspopup");
                button.disabled = !!savingKeep;
                button.textContent = (undo ? "Undo" : "Redo") + (savingKeep?.[direction] ? "ing…" : "");
            }
            const historyView = body.querySelector(".pw-keep-history");
            if (historyView) renderKeepHistory(historyView);
            updateKeepClocks();
            const count = find("[data-keep-count]");
            const label = keepProfile ? kept.size + " kept" : keepError.hidden ? "Loading…" : "Unavailable";
            if (count.textContent !== label) count.textContent = label;
            keptFilter.textContent = keptOnly ? "Show all expired" : "Show kept only";
            keptFilter.disabled = !keptOnly && !kept.size;
            for (const [id, card] of cards) {
                const control = card.querySelector(".pw-keep");
                if (control) paintKeep(control, id);
            }
        }
        async function syncKeeps(change) {
            const api = window.assistantTrashKeeps;
            if (!api || keeps.hidden || savingKeep || !root.isConnected) return;
            const request = ++keepRequest;
            const direction = change?.undo ? "undo" : change?.redo ? "redo" : null;
            const inventory = data, revision = data.revision;
            let repaint = !!change;
            if (change) {
                savingKeep = change;
                paintKeeps();
            }
            try {
                const result = change ? await api.set({profile:keepProfile, revision, ...change}) : await api.read();
                if (request !== keepRequest || inventory !== data || revision !== data.revision) return;
                const changed = result.kept.length !== kept.size || result.kept.some(key => !kept.has(key));
                repaint ||= changed || keepProfile !== result.profile || !keepError.hidden ||
                    keepHistory.revision !== result.revision ||
                    ["undo","redo"].some(key => result[key]?.token !== keepHistory[key]?.token ||
                        result[key]?.expires_at !== keepHistory[key]?.expires_at ||
                        JSON.stringify(result[key]?.later) !== JSON.stringify(keepHistory[key]?.later) ||
                        result[key]?.selection?.version !== keepHistory[key]?.selection?.version ||
                        result[key]?.available !== keepHistory[key]?.available);
                kept = new Set(result.kept);
                keepProfile = result.profile;
                keepHistory = {undo:result.undo, redo:result.redo, revision:result.revision};
                keepError.hidden = true;
                if (change) document.dispatchEvent(new Event("notifications:changed"));
                if (openHistoryOnLoad && tab === "expired" && !dialog.open && !root.closest("[hidden]")) {
                    openHistoryOnLoad = false;
                    const url = new URL(location.href);
                    url.searchParams.delete("keep_history");
                    window.history.replaceState(window.history.state, "", url);
                    showKeepHistory();
                }
                if (change?.ids && !direction) {
                    const ids = change.ids;
                    // Leave a newer selection alone if it changed while this request was in flight.
                    if (selecting && tab === "expired" && selected.size === ids.length && ids.every(id => selected.has(id))) {
                        setSelecting(false);
                        if (document.activeElement === document.body || bulk.contains(document.activeElement)) {
                            selectButton.focus({preventScroll:true});
                        }
                    }
                    if (!result.changed) toast("Your Keep choices are already up to date.");
                } else if (direction) {
                    const message = direction === "undo" ? "Keep change undone" : "Keep change reapplied";
                    toast(message + (result.changed ? " for " + result.changed +
                        (result.changed === 1 ? " item" : " items") : "") + ".");
                }
                if (result.changed || direction) {
                    // Keep the next history action in reach when working far down the list.
                    clearTimeout(keepNoticeTimer);
                    keepNotice.classList.add("is-recent");
                    keepNoticeTimer = setTimeout(() => keepNotice.classList.remove("is-recent"), data.undo_seconds * 1000);
                }
                if (keptOnly && changed) {
                    const focus = document.activeElement;
                    const buttons = () => [...items.querySelectorAll(".pw-keep")];
                    const index = buttons().indexOf(focus);
                    renderItems({keepPage:true});
                    if (index >= 0) {
                        const next = buttons();
                        (next.includes(focus) ? focus : next[index] || next.at(-1) || keptFilter).focus();
                    }
                }
            } catch (err) {
                if (request !== keepRequest) return;
                repaint = true;
                if (direction && err.status === 409) keepHistory = {};
                keepError.hidden = false;
                keepError.querySelector("span").textContent = err.status ? err.message :
                    change ? "Couldn’t save Keep changes. Check your connection." : "Couldn’t load kept items.";
                const retry = keepError.querySelector("button");
                retry.textContent = err.status === 409 ? "Reload Pantry" : "Reload choices";
                retry.onclick = () => err.status === 409 ? refresh() : syncKeeps();
                if (change) toast(keepError.querySelector("span").textContent);
            } finally {
                if (request === keepRequest) {
                    savingKeep = null;
                    if (repaint) paintKeeps();
                    if (direction && document.activeElement === document.body && !keeps.hidden) {
                        const next = keepSteps.find(step => !step.hidden && step.dataset.keepStep === direction)
                            || keepSteps.find(step => !step.hidden);
                        (next?.querySelector("[data-keep-apply]") || selectButton).focus({preventScroll:true});
                    }
                    if (data !== inventory || data.revision !== revision) syncKeeps();
                }
            }
        }
        for (const step of keepSteps) {
            const direction = step.dataset.keepStep;
            step.querySelector(".pw-keep-preview").onclick = () => previewKeepStep(direction);
            step.querySelector("[data-keep-apply]").onclick = () => {
                const entry = keepHistory[direction];
                if (!entry) return;
                if (!entry.selection || entry.selection.selected.length !== entry.count) return previewKeepStep(direction);
                syncKeeps({[direction]:entry.token, selection_version:entry.selection.version});
            };
        }
        keptFilter.onclick = () => {
            keptOnly = !keptOnly;
            paintKeeps();
            renderItems();
        };
        function matches(item) {
            if (tab === "soon" && !isSoon(item) || tab === "expired" && !isExpired(item)) return false;
            if (keptOnly && !kept.has(item.id)) return false;
            if (loc && item.storage_location !== loc) return false;
            const query = text(search.value);
            if (query && !entries.get(item.id).query.includes(query)) return false;
            const f = filters;
            if (f.category && f.category !== section(item) || f.source && f.source !== item.source) return false;
            if (f.receipt && item.source_receipt_id !== f.receipt) return false;
            if (f.item && item.id !== f.item) return false;
            if (f.purchase && item.purchased_date !== f.purchase || f.use && item.expiration_date !== f.use) return false;
            if (f.status === "soon" ? !isSoon(item) :
                f.status && f.status !== life(item).urgency && f.status !== item.status) return false;
            if (f.extra === "attention" && !isSoon(item) && !isExpired(item)) return false;
            if (f.extra === "images" && !item.image_display_url && item.source !== "photo") return false;
            if (f.extra === "missing" && item.storage_location && item.unit && item.expiration_date) return false;
            if (f.extra === "suggested" && !item.name_suggestion?.suggested_name) return false;
            if (f.extra === "low" && !(item.quantity <= 1 && item.status !== "used")) return false;
            return true;
        }
        function compare(a,b) {
            const key = {earliest:"expiration_date", latest:"expiration_date", recent:"purchased_date", oldest:"purchased_date"}[order];
            if (key) {
                if (!a[key] || !b[key]) return Boolean(b[key]) - Boolean(a[key]);
                return a[key].localeCompare(b[key]) * (["latest","recent"].includes(order) ? -1 : 1);
            }
            switch (order) {
                case "asc": case "desc": return collator.compare(name(a),name(b)) * (order === "asc" ? 1 : -1);
                case "quantity": return a.quantity - b.quantity;
                case "location": return collator.compare(a.storage_location_label,b.storage_location_label);
                case "category": return collator.compare(section(a),section(b));
                default: return tab === "all" ? 0 : urgency(a,b);
            }
        }
        function displayRestriction(el, item) {
            const warning = el.querySelector(".pw-warning");
            warning.textContent = item.restriction || (item.name_suggestion?.suggested_name ? "Review name" : "");
            warning.classList.toggle("pw-checking", item.restriction === "Checking food rules…");
            warning.hidden = !warning.textContent;
        }
        let reviewController;
        async function recheckRules() {
            reviewController?.abort();
            reviewController = new AbortController();
            const {signal} = reviewController;
            const inventory = data;
            const pending = new Set(data.items.map(item=>item.id));
            function mark(id, message) {
                const entry = entries.get(id);
                if (!entry || signal.aborted || data!==inventory) return;
                entry.item.restriction = message;
                const el = cards.get(id);
                if (el) displayRestriction(el,entry.item);
            }
            function accept(batch) {
                for (const [id,marker] of Object.entries(batch)) {
                    if (typeof marker !== "string") continue;
                    mark(id,marker);
                    pending.delete(id);
                }
            }
            root.dataset.reviewing = "";
            for (const id of pending) mark(id,"Checking food rules…");
            try {
                if (!inventory.review_pending || !window.TextDecoderStream) {
                    accept((await get("food-rules",null,signal)).markers);
                } else {
                    const url = new URL(root.dataset.url, location.href);
                    url.searchParams.set("view","review-lines");
                    url.searchParams.set("revision",inventory.revision);
                    const response = await fetch(url,{cache:"no-store",signal});
                    if (!response.ok || response.redirected) throw Error();
                    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
                    let buffer = "", complete = false;
                    try {
                        while (!complete) {
                            const {value,done} = await reader.read();
                            if (done) throw Error();
                            const lines = (buffer+value).split("\n");
                            buffer = lines.pop();
                            for (const line of lines) {
                                const batch = JSON.parse(line);
                                if (batch===null) {complete=true;break;}
                                accept(batch);
                            }
                        }
                    } finally {reader.cancel().catch(()=>{});}
                }
                if (pending.size) throw Error();
            } catch {
                if (signal.aborted || inventory!==data) return;
                for (const id of pending) mark(id,"Food Review unavailable. Refresh to recheck.");
                error("Some food checks could not be confirmed. Refresh to recheck.");
            } finally {
                if (!signal.aborted && inventory===data) delete root.dataset.reviewing;
            }
        }
        function card(item) {
            if (cards.has(item.id)) return cards.get(item.id);
            const el = clone("pwCard");
            const get = s => el.querySelector(s);
            el.dataset.pantryId = item.id;
            const main = get(".pw-open");
            if (selecting) main.setAttribute("aria-pressed",String(selected.has(item.id)));
            main.onclick = event => {
                // A touch release can synthesize a click after a long press.
                if (heldButton === main && event.detail) {
                    heldButton = null;
                    return;
                }
                if (selecting) toggle(item.id, event.shiftKey);
                else edit(item);
            };
            get("strong").textContent = name(item);
            get(".pw-amount").textContent = [amount(item), item.storage_location_label || "Unset"].join(" · ");
            const category = get(".pw-category");
            category.textContent = section(item);
            if (confidence) category.append(" · " + item.confidence_label + " confidence");
            displayRestriction(el,item);
            const badge = get(".pw-date");
            badge.dataset.level = life(item).urgency;
            badge.title = [item.freeze_by_date && "Freeze by " + item.freeze_by_date, item.expiration_date && dateLabel(item) + " " + item.expiration_date].filter(Boolean).join(" · ");
            badge.querySelector("span").textContent = dateText(item);
            const actions = get(".pw-actions");
            actions.setAttribute("aria-label", "Actions for " + name(item));
            actions.onclick = () => itemActions(item);
            if (isExpired(item)) {
                const keep = clone("pwKeep");
                keep.setAttribute("aria-label", "Keep " + name(item) + " unchecked in AI Trash previews");
                keep.onclick = () => syncKeeps({id:item.id, keep:!kept.has(item.id)});
                get(".pw-info").append(node("span", "Kept", "pw-kept-label"));
                paintKeep(keep, item.id);
                el.append(keep);
            }
            const photo = get(".pw-photo");
            if (/^produce/i.test(item.store_section)) photo.replaceChildren(clone("pwProduce"));
            else if (/^dairy/i.test(item.store_section)) photo.replaceChildren(clone("pwDairy"));
            if (item.image_display_url) {
                const img = new Image();
                img.draggable = false;
                img.alt = "";
                img.dataset.cbSrc = item.image_display_url;
                img.decoding = "async";

                img.sizes = list ? "84px" : "(max-width: 600px) 46vw, 260px";
                if (item.image_srcset) img.dataset.cbSet = item.image_srcset;
                photo.append(img);
            }
            cleanup.draggable(main, item);
            cards.set(item.id, el);
            return el;
        }

        function chooseMatching(rows) {
            selected.clear();
            anchorId = null;
            for (const item of rows) selected.add(item.id);
            close();
            updateBulk();
        }
        function bulkMore() {
            panel(selected.size + " selected");
            const group = (title, choices) => {
                body.append(node("h4",title,"pw-batch-heading"));
                const grid = node("div",null,"pw-batch-grid");
                for (const [key,label,run,disabled,danger] of choices) {
                    const action = btn(label,run,danger ? "pw-danger" : "");
                    action.disabled = disabled ?? !selected.size;
                    action.dataset.batch = key;
                    grid.append(action);
                }
                body.append(grid);
            };
            const actions = [
                ["quantity","Adjust quantities"],["expiration","Update expiration"],
                ["opened","Mark opened"],["frozen","Mark frozen"]
            ];
            if (selected.size) {
                group("Inventory management", [
                    ...actions.map(([key,label])=>[key,label,()=>batchForm(key,label)]),
                    ["move","Move to location",commands.move],
                    ["restock","Add to cart",commands.restock]
                ]);
                group("Consumption and cleanup",[
                    ["used","Used up",commands.used],
                    ["waste","Throw away",commands.waste,false,true],
                    ["delete","Remove entry",commands.delete,false,true]
                ]);
            }
            const option=(key,label,rows)=>[key,label+" ("+rows.length+")",()=>chooseMatching(rows),!rows.length];
            const mounted = visible.filter(item=>items.contains(cards.get(item.id) || null));
            const low = new Set(data.low_stock);
            group("Selection",[
                option("visible","Select visible",mounted),option("all","All matching",visible),
                option("expired","Expired",visible.filter(isExpired)),option("soon","Expiring soon",visible.filter(isSoon)),
                option("low","Low stock",visible.filter(i=>low.has(i.id))),["clear","Clear selection",()=>chooseMatching([])]
            ]);
            body.append(node("p","All matching includes every page in expanded groups. Set restocking targets under Add to cart."));
            for (const [key,label] of [["storage_location_label","Location"],["store_section","Store section"]]) {
                const list = node("details"), grid = node("div",null,"pw-batch-grid");
                const groups = new Map();
                for (const item of visible) {
                    const value = nice(item[key]) || "Unset";
                    if (!groups.has(value)) groups.set(value,[]);
                    groups.get(value).push(item);
                }
                for (const [title,rows] of groups) {
                    grid.append(btn(title+" ("+rows.length+")",()=>chooseMatching(rows)));
                }
                list.append(node("summary","Select by "+label.toLowerCase()),grid);
                body.append(list);
            }
        }
        function batchInput(label, value="", type="text") {
            const wrap=node("label",label), input=node("input");
            input.type=type;
            input.value=value;
            input.autocomplete="off";
            input.maxLength=60;
            wrap.append(input);
            return wrap;
        }
        async function batchHeaders() {
            return {"Content-Type":"application/json", "X-Viewer-User-Id":document.getElementById("notificationBell").dataset.viewer,
                "X-CSRF-Token":await window.shoppingQuantityToken()};
        }
        async function batchRequest(request) {
            const response=await fetch("/pantry/selection",{method:"POST",headers:await batchHeaders(),body:JSON.stringify(request)});
            if (response.redirected) throw Error("Sign in and reopen your pantry.");
            const result=await response.json();
            if (!response.ok || !result.ok) throw Error(result.error || "Unable to review these items.");
            return result;
        }
        function batchForm(action,title) {
            const inventory=data;
            const ids=[...selected];
            if (!ids.length) return;
            const version=panel(title);
            const request={action,ids,revision:data.revision};
            const fields=node("div",null,"pw-batch-entry");
            const controls=node("footer",null,"pw-batch-foot");
            const next=btn("Review changes",review,"pw-primary");
            controls.append(btn("Cancel",close),next);
            body.append(node("p",ids.length+" selected · "+(action==="cart"?"Current shopping list":"Each inventory lot stays separate.")),fields,controls);
            let readOptions;
            if (action==="cart") {
                next.disabled=true;
                fields.append(node("p","Checking inventory and shopping demand…"));
                batchRequest({...request,stage:"suggest"}).then(result=>{
                    if (version!==modalVersion) return;
                    fields.replaceChildren();
                    readOptions=restockFields(fields,result.lines);
                    next.disabled=false;
                }).catch(err=>{ if (version===modalVersion) error(err.message); });
            } else {
                const qty=action==="quantity", date=action==="expiration";
                const choices=qty?[["set","Set quantity"],["increase","Increase by"],["decrease","Decrease by"],
                    ["multiply","Multiply by"],["individual","Edit individually"]]:
                    [["set","Set date"],["extend","Extend by days"],["individual","Edit individually"],["clear","Clear expiration"]];
                const mode=select("Action",choices,"set");
                const input=batchInput(qty?"Amount":"Date",qty||date?"":data.today,qty?"text":"date");
                const freezers=data.locations.filter(l=>l.value==="freezer" || l.removable);
                const location=select("Freezer location",freezers.map(l=>[l.value,l.label]),"freezer");
                if (date || qty) fields.append(mode);
                else input.lastChild.max=data.today;
                fields.append(input);
                if (action==="frozen") fields.append(location);
                if (qty) fields.append(node("p","Enter a number to keep existing units, or a compatible amount such as ½ cup. Choose “Used up” to empty a lot."));
                if (action==="expiration") fields.append(node("p","Changes affect only the recorded use-by date."));
                const values = new Map();
                for (const id of ids) {
                    const item=entries.get(id).item;
                    const detail=node("div",null,"pw-batch-entry");
                    const entry=batchInput("New "+(qty?"amount":"date"),qty?item.quantity:item.expiration_date,qty?"text":"date");
                    const old=qty?amount(item):item[date?"expiration_date":action+"_date"]||"No date";
                    detail.append(node("strong",name(item)),node("small",[item.storage_location_label,old].filter(Boolean).join(" · ")),entry);
                    values.set(id,entry);
                    fields.append(detail);
                }
                const sync=()=>{
                    const choice=mode.lastChild.value;
                    input.hidden=["individual","clear"].includes(choice);
                    if (date) {
                        input.firstChild.textContent=choice==="extend"?"Days":"Expiration date";
                        input.lastChild.type=choice==="extend"?"number":"date";
                        input.lastChild.value="";
                    }
                    if (qty) input.firstChild.textContent=choice==="multiply"?"Multiplier":"Amount";
                    for (const field of values.values()) field.hidden=choice!=="individual";
                };
                mode.onchange=sync;
                sync();
                readOptions=()=>({mode:mode.lastChild.value,value:input.lastChild.value.trim(),location:location.lastChild.value,
                    values:mode.lastChild.value==="individual"?Object.fromEntries([...values].map(([k,el])=>[k,el.lastChild.value.trim()])):{}});
            }
            async function review() {
                if (data!==inventory) return error("Inventory changed. Close and review your selection.");
                warning.hidden=true;
                next.disabled=true;
                const options=readOptions();
                fields.inert=true;
                try {
                    const result=await batchRequest({...request,stage:"review",options});
                    if (version!==modalVersion) return;
                    const summary=node("div");
                    summary.append(node("h4","Review changes"));
                    for (const line of result.lines) {
                        const row=node("div",null,"pw-batch-entry");
                        row.append(node("strong",line.name));
                        if (line.product && line.product!==line.name) row.append(node("small",line.product));
                        row.append(node("small",line.before+" → "+line.after));
                        if (line.warning) row.append(node("p",line.warning,"pw-review"));
                        if (action==="cart" && Object.hasOwn(options.values[line.id],"target"))
                            row.append(node("b",line.target?"Save target · "+line.target+" "+line.unit:"Clear target"));
                        summary.append(row);
                    }
                    const footer=node("footer",null,"pw-batch-foot");
                    footer.append(btn("Back",()=>{
                        summary.remove(); footer.remove();
                        fields.hidden=controls.hidden=false;
                        warning.hidden=true;
                        dialog.scrollTop=0;
                        next.focus({preventScroll:true});
                    }),btn(action==="cart"?"Confirm restocking":"Apply changes",()=>{
                        if (data!==inventory) return error("Inventory changed. Close and review your selection.");
                        submit("/pantry/selection",{...request,options,stage:"apply",token:result.token});
                    },"pw-primary"));
                    fields.hidden=controls.hidden=true;
                    body.append(summary,footer);
                    dialog.scrollTop=0;
                    footer.firstChild.focus({preventScroll:true});
                } catch(err) {
                    if (version===modalVersion) error(err.message);
                } finally {fields.inert=false;next.disabled=false;}
            }
        }
        function restockFields(fields,lines) {
            fields.append(node("p","Targets are optional. Leave Add blank to use the suggested amount, or enter your own. Only the shopping list and saved targets will change."));
            const read=new Map();
            for (const line of lines) {
                const row=node("div",null,"pw-batch-entry");
                const include=node("label",line.name,"pw-check");
                const box=node("input");
                box.type="checkbox"; box.checked=true;
                include.prepend(box);
                row.append(include);
                if (line.product && line.product!==line.name) row.append(node("small",line.product));
                row.append(node("p","Have "+line.have+" · Available "+line.free),
                    node("p","In cart "+line.cart+" · List demand "+line.need));
                if (line.warning) row.append(node("p",line.warning,"pw-review"));
                const group=node("div",null,"pw-batch-fields");
                const target=batchInput("Target",line.target);
                const add=batchInput("Add"+(line.unit?" ("+line.unit+")":""));
                const unit=batchInput("Unit");
                if (line.unit) group.append(target);
                else group.append(unit);
                group.append(add);
                const suggestion=node("b");
                function sync() {
                    group.hidden=!box.checked;
                    suggestion.hidden=!box.checked;
                    const changed=target.lastChild.value.trim()!==line.target;
                    const auto=changed && target.lastChild.value.trim() && !line.warning;
                    add.lastChild.placeholder=changed?(auto?"Auto":"Enter amount"):line.suggestion||"Enter amount";
                    suggestion.textContent=changed?(auto?"Recalculate on review":""):
                        line.suggestion?"Suggested · "+line.suggestion+" "+line.unit:"";
                }
                target.oninput=box.onchange=sync;
                sync();
                row.append(group,suggestion);
                fields.append(row);
                read.set(line.id,()=>({skip:!box.checked,amount:add.lastChild.value.trim(),unit:unit.lastChild.value.trim(),
                    ...(target.lastChild.value.trim()!==line.target?{target:target.lastChild.value.trim()}: {})}));
            }
            return ()=>({values:Object.fromEntries([...read].map(([id,fn])=>[id,fn()]))});
        }

        function setSelecting(active) {
            selecting = active;
            selectAll(false);
        }
        function selectAll(checked) {
            anchorId = null;
            selected.clear();
            if (checked) visible.forEach(item => selected.add(item.id));
            updateBulk();
        }
        function toggle(id, range) {
            const start = range && anchorId !== null ? visible.findIndex(item => item.id === anchorId) : -1;
            if (start !== -1) {
                const end = visible.findIndex(item => item.id === id);
                if (end < 0) return;
                for (let i = Math.min(start, end); i <= Math.max(start, end); ++i) selected.add(visible[i].id);
            } else if (selected.has(id)) {
                selected.delete(id);
                anchorId = null;
            } else {
                selected.add(id);
                anchorId = id;
            }
            updateBulk();
        }
        function updateBulk() {
            if (selecting) items.closest(".pw-inventory").classList.add("pw-selection-space");
            bulk.hidden = !selecting;
            selectButton.setAttribute("aria-pressed", String(selecting));
            selectButton.title = selecting ? "Exit selection mode (Esc)" : "Select pantry items for bulk actions";
            const wasSelecting = items.classList.contains("pw-selecting");
            items.classList.toggle("pw-selecting", selecting);
            if (wasSelecting || selecting) for (const [id,element] of cards) {
                const main = element.querySelector(".pw-open");
                const pressed = selecting ? String(selected.has(id)) : null;
                if (main.getAttribute("aria-pressed")===pressed) continue;
                if (selecting) main.setAttribute("aria-pressed",pressed);
                else main.removeAttribute("aria-pressed");
            }
            checkAll.disabled = !visible.length;
            checkAll.checked = !!visible.length && selected.size === visible.length;
            checkAll.indeterminate = !!selected.size && !checkAll.checked;
            bulk.querySelector("[data-selectable-count]").textContent = visible.length;
            bulk.querySelector("strong").textContent = selected.size + " selected";
            bulk.querySelectorAll(".pw-bulk-actions button").forEach(el => el.disabled = !selected.size);
            updateKeepActions();
            for (const button of items.querySelectorAll(".pw-group-pick")) {
                const n=button.group.filter(e=>selected.has(e.item.id)).length;
                button.setAttribute("aria-checked",!n?"false":n===button.group.length?"true":"mixed");
            }
        }
        checkAll.onchange = () => selectAll(checkAll.checked);

        function selectionKey(event) {
            if (!selecting || saving || event.defaultPrevented || event.isComposing) return;
            const escape = event.key === "Escape";
            const all = (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "a";
            // Space on the native item button already dispatches a click.
            if (!escape && !all) return;
            const target = event.target;
            if (target !== document.body && target !== scroller && !root.contains(target)) return;
            if (target.isContentEditable || target.closest('input:not([type=checkbox]),textarea,select,[role=textbox],[role=dialog]')) return;
            if (!bulk.getClientRects().length || document.querySelector("dialog[open], :is(:popover-open, .is-fallback-open)")) return;
            event.preventDefault();
            if (escape) commands.select();
            else selectAll(true);
        }

        function cancelPress() {
            if (press) clearTimeout(press.timer);
            press = null;
        }
        items.onpointerdown = event => {
            cancelPress();
            heldButton = null;
            const button = event.target.closest(".pw-open");
            if (!button || selecting || !["touch","pen"].includes(event.pointerType) || !event.isPrimary || event.button !== 0) return;
            press = {id: event.pointerId, x: event.clientX, y: event.clientY};
            press.timer = setTimeout(() => {
                press = null;
                if (saving || dialog.open || !button.isConnected || root.closest("[hidden]")) return;
                const item = entries.get(button.closest(".pw-card").dataset.pantryId)?.item;
                if (!item) return;
                heldButton = button;
                const top = button.getBoundingClientRect().top;
                selecting = true;
                toggle(item.id, false);
                // Keep the pressed card under the finger when the toolbar appears.
                scroller.scrollTop += button.getBoundingClientRect().top - top;
            }, 500);
        };
        items.onpointermove = event => {
            if (press && event.pointerId === press.id &&
                Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) cancelPress();
        };
        items.onpointerup = items.onpointercancel = items.onlostpointercapture = cancelPress;
        scroller.addEventListener("scroll",cancelPress,{passive:true});
        document.addEventListener("pointerdown",e=>{ if (press && !e.isPrimary) cancelPress(); },true);
        window.addEventListener("blur",cancelPress);
        items.oncontextmenu = event => {
            if ((press || heldButton) && event.target.closest(".pw-open")) event.preventDefault();
        };

        function renderItems({keepAnchor = false, keepPage = false} = {}) {
            cancelPress();
            if (!keepAnchor) anchorId = null;
            items.classList.toggle("pw-list", list);
            const view = find("[data-pw=view]");
            view.replaceChildren(clone(list ? "pwGrid" : "pwList"));
            view.title = list ? "Grid view" : "List view";
            view.setAttribute("aria-label", view.title);
            find("[data-pw=sort]").title = "Sort by " + sorts[order];
            const results = data.items.filter(matches);
            if (order!=="original") results.sort(compare);
            const counts = new Map();
            const rows = [];
            visible = [];
            for (const item of results) {
                const label = grouping === "location" ? item.storage_location_label || "Unset" :
                    grouping === "section" ? nice(item.store_section) : "";
                const entry = entries.get(item.id);
                entry.group = label;
                if (!counts.has(label)) counts.set(label,[]);
                counts.get(label).push(entry);
            }
            for (const [label,group] of counts) {
                rows.push(...group);
                if (!label || !collapsed.has(label)) for (const entry of group) visible.push(entry.item);
            }
            const groupPage = grouping ? (subset,nodes)=>{
                const fragment = document.createDocumentFragment();
                let current, container;
                subset.forEach((entry,i)=>{
                    const label = entry.group;
                    if (label !== current) {
                        current = label;
                        const header = btn(label + " (" + counts.get(label).length + ")", () => {
                            if (collapsed.has(label)) collapsed.delete(label);
                            else collapsed.add(label);
                            renderItems({keepPage:true});
                        }, "pw-group");
                        header.setAttribute("aria-expanded", String(!collapsed.has(label)));
                        container = node("div",null,"pw-group-body");
                        container.hidden = collapsed.has(label);
                        const groupRow=node("div",null,"pw-group-row");
                        const pick=btn("",()=>{
                            const on=pick.group.every(e=>selected.has(e.item.id));
                            for (const entry of pick.group) on?selected.delete(entry.item.id):selected.add(entry.item.id);
                            anchorId=null;
                            updateBulk();
                        },"pw-group-pick");
                        pick.group=counts.get(label);
                        pick.disabled=collapsed.has(label);
                        pick.setAttribute("aria-label","Select "+label+" ("+pick.group.length+")");
                        pick.setAttribute("role","checkbox");
                        groupRow.append(pick,header);
                        fragment.append(groupRow,container);
                    }
                    if (nodes[i]) container.append(nodes[i]);
                });
                return fragment;
            } : null;
            collection.render(rows,!keepPage && !keepAnchor,false,null,groupPage,entry=>collapsed.has(entry.group));
            rememberView();
            const ids = new Set(visible.map(item => item.id));
            for (const id of selected) if (!ids.has(id)) selected.delete(id);
            updateBulk();
            find("[data-results]").textContent = results.length + " matching items";
            const empty = find(".pw-empty");
            empty.hidden = !!results.length;
            const filtered = Boolean(loc || search.value || Object.keys(filters).length);
            const first = !data.items.length && tab === "all";
            empty.querySelector("h3").textContent = first ? "Your pantry is empty." : filtered ?
                "No pantry items match your search." : keptOnly ? "No expired items marked Keep." :
                tab === "soon" ? "Nothing needs attention soon." :
                "No items are past their recorded use-by date.";
            empty.querySelector("p").textContent = first ? "Add your first item or upload a receipt to get started." : "";
            empty.querySelector("div").replaceChildren(...(first ? [btn("Add Item", () => edit(), "pw-primary"),
                btn("Upload Receipt", () => receipts())] : filtered ? [btn("Clear filters", reset)] : []));
            const chips = find(".pw-filters");
            chips.replaceChildren();
            for (const [key,value] of Object.entries(filters)) {
                const title = ({purchase:"Purchased ",use:"Use by ",receipt:"Receipt ",status:"Status "})[key] || "";
                const label = key === "receipt" ? "Selected receipt" : key === "item" ? "Selected item" : title + nice(value);
                chips.append(btn(label + " ×", () => { delete filters[key]; renderItems(); }));
            }
            if (filtered) chips.append(btn("Clear all", reset));
        }

        function render(keepPage=false) {
            const all = data.items;
            const counts = {all: all.length, soon: all.filter(isSoon).length, expired: all.filter(isExpired).length,
                trash: data.trash.length};
            find("[data-total]").textContent = counts.all;
            const homeCount = document.querySelector("[data-home-pantry-total]");
            if (homeCount) {
                homeCount.dataset.count = counts.all;
                homeCount.textContent = window.interfaceFormats?.number(counts.all) ?? counts.all;
            }
            for (const el of root.querySelectorAll("[data-tab]")) {
                const key = el.dataset.tab;
                el.setAttribute("aria-pressed", String(key === tab));
                if (key !== "ai") el.querySelector("span").textContent = counts[key];
            }
            find(".pw-inventory").hidden = tab === "ai" || tab === "trash";
            keeps.hidden = tab !== "expired" || !counts.expired || !document.getElementById("aiAssistant");
            if (keeps.hidden) keptOnly = false;
            paintKeeps();
            if (!keeps.hidden) syncKeeps();
            cleanup.render(tab);
            find(".pw-ai").hidden = tab !== "ai";
            const locations = find(".pw-locations");
            locations.replaceChildren();
            for (const {label,value} of [{label:"All",value:""}, ...data.locations]) {
                const chip = btn(label, () => {
                    loc = value;
                    for (const el of locations.children) el.setAttribute("aria-pressed", String(el === chip));
                    renderItems();
                });
                chip.append(node("span", value ? all.filter(i => i.storage_location === value).length : all.length));
                chip.setAttribute("aria-pressed", String(loc === value));
                locations.append(chip);
            }
            const metrics = find(".pw-metrics");
            metrics.replaceChildren();
            for (const [key,label,count] of [["all","Total items",counts.all],["soon","Use soon",counts.soon],
                ["expired","Expired",counts.expired],["none","No date",all.filter(i => life(i).urgency === "neutral").length]]) {
                const control = btn(label, () => {
                    clear();
                    if (key === "none") filters.status = "neutral";
                    navigate(key === "none" ? "all" : key);
                });
                control.append(node("strong",count));
                control.dataset.metric = key;
                metrics.append(control);
            }
            const attention = find(".pw-attention");
            const priority = all.filter(i => isSoon(i) || isExpired(i)).sort(urgency);
            attention.replaceChildren();
            for (const item of priority.slice(0,4)) {
                const control = btn(name(item), () => edit(item));
                control.dataset.level = life(item).urgency;
                control.append(node("small", dateText(item)));
                attention.append(control);
            }
            if (!priority.length) attention.append(node("p", "Nothing needs attention soon."));
            else attention.append(btn("View all", () => { clear(); filters.extra = "attention"; navigate("all"); }));
            if (tab==="ai" || tab==="trash") {
                collection.cancel();
                rememberView();
            } else renderItems({keepPage});
        }
        function clear() { search.value = loc = ""; filters = {}; keptOnly = false; collapsed.clear(); }
        function reset() { clear(); render(); }
        search.oninput = renderItems;

        function options() {
            panel("Filter pantry");
            const form = node("form", null, "pw-form");
            const field = (key,label,choices) => {
                const wrapper = select(label,[["","All"],...choices], filters[key] || "");
                wrapper.lastChild.name = key;
                form.append(wrapper);
            };
            const unique = values => [...new Set(values)].filter(Boolean).sort(collator.compare).map(v => [v,nice(v)]);
            field("category","Category",unique(data.items.map(section)));
            field("source","Source",unique(data.items.map(i => i.source)));
            field("status","Status",[["soon","Use soon"],["urgent","Today"],["expired","Expired"],["neutral","No date"],
                ["frozen","Frozen"],["available","Available"],["opened","Opened"],["used","Used"]]);
            field("extra","Review",[["images","Item photos"],["missing","Missing details"],["suggested","Suggested names"],
                ["attention","Needs attention"],["low","One or fewer left"]]);
            for (const [key,label] of [["purchase","Purchased on"],["use","Use by"]]) {
                const wrapper = node("label",label);
                const input = node("input");
                input.type = "date";
                input.name = key;
                input.value = filters[key] || "";
                wrapper.append(input);
                form.append(wrapper);
            }
            const group = select("Group by",[["","None"],["location","Storage location"],["section","Store section"]],grouping);
            const show = node("label","Show confidence","pw-check");
            const check = node("input");
            check.type = "checkbox";
            check.checked = confidence;
            show.prepend(check);
            const footer = node("footer", null, "wide");
            footer.append(btn("Clear all", () => { close(); reset(); }), node("button","Apply filters","pw-primary"));
            form.append(group, show, footer);
            form.oninput = e => e.stopPropagation();
            form.onsubmit = event => {
                event.preventDefault();
                filters = Object.fromEntries([...new FormData(form)].filter(([,v]) => v));
                grouping = group.lastChild.value;
                confidence = check.checked;
                remember("group", grouping);
                remember("confidence", String(confidence));
                for (const [id,el] of cards) {
                    const item = entries.get(id).item;
                    el.querySelector(".pw-category").textContent = section(item) +
                        (confidence ? " · " + item.confidence_label + " confidence" : "");
                }
                collapsed.clear();
                close();
                renderItems();
            };
            body.append(form);
        }
        function sort() {
            menu("Sort pantry");
            for (const [key,label] of Object.entries(sorts)) {
                const control = btn(label, () => { order = key; remember("sort",key); close(); renderItems(); });
                control.setAttribute("aria-pressed", String(order === key));
                body.append(control);
            }
        }

        const itemPath = (item, action) => "/pantry/items/" + encodeURIComponent(item.id) + "/" + action;
        function showImage(item) {
            const image = clone("pwImage");
            image.dataset.pantryItemId = item.id;
            image.dataset.pantryItemName = name(item);
            if (item.image_url || item.image_display_url) {
                const img = image.querySelector("img");
                img.hidden = false;
                img.alt = name(item);
                img.onerror = () => { img.hidden = true; image.querySelector("p").textContent = "Image unavailable."; };
                img.src = item.image_url || item.image_display_url;
                const download = image.querySelector("a");
                download.href = img.src;
                download.hidden = false;
                image.querySelector("[data-pantry-image-upload-button]").textContent = "Replace";
                image.querySelector("[data-pantry-image-generate]").textContent = "Regenerate";
            }
            return image;
        }
        async function edit(item) {
            const version = panel(item ? "Edit item" : "Add Item");
            const form = clone("pwEditor");
            const fields = form.elements;
            let scan;
            const updateDateLabel = details => {
                fields.expiration_date.parentElement.firstChild.textContent = dateLabel(details);
            };
            if (item?.status === "used") fields.status.add(new Option("Used", "used"));
            for (const location of data.locations) fields.storage_location.add(new Option(location.label,location.value));
            for (const category of data.sections) fields.store_section.add(new Option(nice(category),category));
            if (item) {
                body.append(node("p","Loading details…"));
                let full;
                try { full = (await get("item",item.id)).item; }
                catch (err) {
                    if (version === modalVersion) {
                        body.replaceChildren(btn("Retry", () => edit(item)));
                        error(err.message);
                    }
                    return;
                }
                if (version !== modalVersion) return;
                body.replaceChildren();
                for (const field of fields) {
                    if (!field.name || full[field.name] == null) continue;
                    field.value = full[field.name];
                }
                updateDateLabel(full);
                const source = form.querySelector(".pw-source");
            if (item.status === "frozen" && item.frozen_best_by_date_label) {
                source.append(node("p","Frozen best by " + item.frozen_best_by_date_label));
            }
                source.append(node("p",[nice(item.source),full.store,item.confidence_label + " confidence"].filter(Boolean).join(" · ")));
                if (item.name_suggestion?.suggested_name) {
                    const suggestion = item.name_suggestion.suggested_name;
                    fields.ingredient_name.parentElement.after(btn("Use suggested name · " + suggestion, () => {
                        fields.ingredient_name.value = suggestion;
                        dirty = true;
                    }, "wide"));
                }
                const receipt = full.source_receipt;
                if (receipt?.receipt_id) {
                    source.append(link("View receipt", "/pantry/receipts/" + encodeURIComponent(receipt.receipt_id) + "/file"));
                }
                const photo = node("details",null,"wide");
                photo.append(node("summary","Item photo"), showImage({...item,...full}));
                form.querySelector("footer").before(photo);
                form.querySelector("button[type=submit]").textContent = "Save changes";
            } else {
                fields.purchased_date.value = data.today;
                fields.storage_location.value = loc;
                const store = node("label","Store");
                const input = node("input");
                input.name = "store";
                store.append(input);
                form.querySelector("details").append(store);
                if (window.personalProfiles?.scanPackage) {
                    const scanButton = btn("Scan label or date", () => window.personalProfiles.scanPackage({
                        ...scan, product_name:fields.product_name.value, expiration_date:fields.expiration_date.value,
                        apply(values) {
                            if (version !== modalVersion) return;
                            scan = values;
                            fields.product_name.value = values.product_name;
                            if (!fields.ingredient_name.value) fields.ingredient_name.value = values.product_name;
                            fields.expiration_date.value = values.expiration_date;
                            updateDateLabel(values);
                            dirty = true;
                        },
                    }), "wide");
                    form.prepend(window.foodLabelScanner.cameraButton(scanButton));
                }
            }
            form.onsubmit = event => {
                event.preventDefault();
                const values = new FormData(form);
                if (scan) {
                    for (const [key,value] of Object.entries(scan)) {
                        if (!values.has(key)) values.set(key,value);
                    }
                }
                if (!item && !scan && data.items.some(i => !i.separate_batch && i.status !== "used" && !isExpired(i) &&
                    (!fields.purchased_date.value || !i.purchased_date || i.purchased_date === fields.purchased_date.value) &&
                    (!fields.expiration_date.value || !i.expiration_date || i.expiration_date === fields.expiration_date.value) &&
                    (!fields.storage_location.value || !i.storage_location || fields.storage_location.value === i.storage_location) &&
                    (!fields.unit.value || !i.unit || text(fields.unit.value) === text(i.unit)) &&
                    text(name(i)) === text(values.get("ingredient_name"))) &&
                    !confirm("This ingredient is already in your pantry. Add to its existing quantity?")) return;
                submit(item ? itemPath(item,"update") : "/pantry/items/add", values);
            };
            body.append(form);
            bindRecipeIngredientUnitPickerTrigger(fields.unit);
            fields.ingredient_name.focus({preventScroll:true});
        }

        function itemActions(item) {
            menu(name(item));
            if (window.IngredientLinks && item.ingredient_name) {
                body.insertAdjacentHTML('afterbegin',window.IngredientLinks.markup(
                    'Open master ingredient',{...item,name:item.ingredient_name},'action'));
            }
            const lifecycle = action => {
                const values = new FormData();
                values.set("action", action);
                submit(itemPath(item,"lifecycle"),values);
            };
            body.append(btn("Edit item or quantity", () => edit(item), "pw-next"), btn("Move to location", () => move([item.id]), "pw-next"),
                btn("Add to shopping list", () => {
                    const values = new FormData();
                    values.append("missing_items",name(item));
                    submit("/pantry/add_missing", values);
                }));
            if (item.status !== "used") {
                body.append(node("hr"));
                if (item.status !== "frozen") body.append(btn("Mark opened today", () => lifecycle("mark_opened")),
                    btn("Mark frozen", () => lifecycle("mark_frozen")));
                body.append(btn("Mark as Used Up", () => cleanup.review([item.id],"used"), "pw-next"),
                    btn("Throw Away", () => cleanup.review([item.id],"waste"), "pw-danger pw-next"),
                    btn("Dismiss reminders today", () => lifecycle("dismiss_today")));
            }
            body.append(node("hr"), btn("Item photo", () => { panel(name(item)); body.append(showImage(item)); }, "pw-next"));
            if (item.source === "receipt") body.append(btn("View receipt details", async () => {
                await edit(item);
                if (find(".pw-form details")) find(".pw-form details").open = true;
            }, "pw-next"));
            body.append(btn("Remove Entry", () => cleanup.review([item.id],"correction"), "pw-next"));
        }

        function submitItems(action, ids, location) {
            // A refresh while the dialog is open can invalidate the selection.
            if (ids.some(id => selecting ? !selected.has(id) : !data.items.some(item => item.id === id))) {
                error("The inventory changed. Close this dialog and review your selection.");
                return;
            }
            const values = new FormData();
            for (const id of ids) values.append("pantry_item_id", id);
            values.set("revision",data.revision);
            if (location) values.set("storage_location", location);
            submit("/pantry/items/" + action, values);
        }
        function move(ids) {
            if (!ids.length) return;
            const original=data;
            panel(ids.length === 1 ? "Move to location" : "Move " + ids.length + " items to location");
            for (const location of data.locations) {
                body.append(btn(location.label, () => original===data?submitItems("move_selected", ids, location.value):error("Inventory changed. Refresh your selection.")));
            }
        }
        function locations() {
            panel("Manage Locations");
            function locationForm(location) {
                const form = node("form", null, "pw-location");
                const input = node("input");
                input.name = "storage_location";
                input.required = true;
                input.value = location?.label || "";
                input.placeholder = "New location";
                input.setAttribute("aria-label", location?.label || "New location");
                form.append(input, node("button",location ? "Rename" : "Add", location ? "" : "pw-primary"));
                form.onsubmit = event => {
                    event.preventDefault();
                    const values = new FormData(form);
                    if (location) values.set("old_storage_location", location.value);
                    submit("/pantry/locations/" + (location ? "update" : "add"), values, locations);
                };
                if (location) form.append(btn("Remove",() => {
                    if (!confirm("Remove " + location.label + " from storage locations?")) return;
                    const values = new FormData();
                    values.set("storage_location", location.value);
                    submit("/pantry/locations/delete", values, locations);
                },"pw-danger"));
                body.append(form);
            }
            body.append(node("p","Default locations · " + data.locations.filter(l => !l.removable).map(l => l.label).join(", ")));
            locationForm();
            data.locations.filter(l => l.removable).forEach(locationForm);
        }

        async function bought() {
            const version = panel("Move Bought Items to Pantry");
            if (window.PantryShopping && window.shoppingQuantityToken) {
                body.append(node("p","Check off bought items on your list or select them when you finish shopping."),
                    btn("Finish shopping",()=>{ close(); window.PantryShopping.finish("current"); },"pw-primary"),
                    btn("Open shopping list",()=>{ close(); location.assign("/shopping-lists"); }));
                return;
            }
            const placeholder = lazySectionElement("recipe-view");
            if (placeholder && placeholder.dataset.lazyLoaded !== "1") {
                body.append(node("p","Checking your shopping list…"));
                await loadLazySection("recipe-view",{userInitiated:true});
                if (version !== modalVersion) return;
                body.replaceChildren();
            }
            let purchases = checkedShoppingItemsForPantry();
            if (!placeholder && document.body.hasAttribute("data-pantry-document")) {
                body.append(node("p","Checking your shopping list…"));
                try {
                    const response = await fetch("/sections/recipe-view?view=index",{cache:"no-store"});
                    if (!response.ok || response.redirected) throw Error();
                    const {members, groups} = await response.json();
                    if (version!==modalVersion) return;
                    purchases = [...new Map(groups.flatMap(g=>g.members).map(name=>[members[name].key,name]))]
                        .filter(([key])=>safeStorageGet(localStorage,"item-checked:"+key)==="1")
                        .map(([,name])=>({name,quantity:1}));
                    body.replaceChildren();
                } catch {
                    if (version===modalVersion) body.replaceChildren(btn("Retry",bought));
                    return;
                }
            }
            if (!purchases.length) {
                body.append(node("p","Check off bought items in Shopping Lists first."),btn("Open shopping list", () => {
                    close();
                    if (!placeholder) return location.assign("/shopping-lists");
                    openAppPage("shoppingListsPage",{targetId:"sectionView",lazySection:"recipe-view"});
                }));
                return;
            }
            body.append(node("p","Matching items in the same location are combined. Used or expired items stay separate. Your shopping list stays intact."));
            const form = node("form");
            const rows = purchases.map(item => {
                const row = node("div",null,"pw-purchase");
                const check = node("input");
                check.type = "checkbox";
                check.checked = true;
                const name = node("label",item.name,"pw-check");
                name.prepend(check);
                const qty = node("input");
                qty.type = "number"; qty.min = "0.01"; qty.step = "any"; qty.required = true;
                qty.value = item.quantity;
                qty.setAttribute("aria-label","Quantity for " + item.name);
                const quantity = node("label","Quantity");
                quantity.append(qty);
                const place = select("Location",[["","Auto"],...data.locations.map(l => [l.value,l.label])]);
                check.onchange = () => { qty.disabled = place.lastChild.disabled = !check.checked; };
                row.append(name,quantity,place);
                form.append(row);
                return () => check.checked && {...item,quantity:Number(qty.value),storage_location:place.lastChild.value};
            });
            form.append(node("button","Move selected items","pw-primary"));
            form.onsubmit = event => {
                event.preventDefault();
                const purchases = rows.map(read => read()).filter(Boolean);
                if (!purchases.length) return error("Select at least one purchase.");
                submit("/pantry/move_bought_items", {items:purchases,purchased_date:data.today});
            };
            body.append(form);
        }

        async function receipts(start = "upload", id = "") {
            const version = panel("Receipts & Images", true);
            body.append(node("p", "Loading receipts…"));
            try {
                const html = await get("receipts", id);
                if (version !== modalVersion) return;
                body.innerHTML = html;
                const leave = () => !saving && (!dirty || confirm("Discard unsaved changes?"));
                disposeReceipts = window.mountPantryReceipts({
                    dialog, body, warning, start, items: data.items, get, submit, error, showImage,
                    node, btn, link, name, text, collator,
                    markDirty: value => { dirty = value; },
                    resume: receiptId => { if (leave()) receipts("review", receiptId); },
                    processed: result => receipts("review", result.receipt_id),
                    filter(values) {
                        if (!leave()) return;
                        dirty = false;
                        close(); clear(); filters = values; navigate("all");
                    },
                });
            } catch (err) {
                if (version !== modalVersion) return;
                body.replaceChildren(btn("Try again", () => receipts(start, id)),
                    btn("Receipt History", () => receipts("history")));
                error("Couldn’t load receipts. Try again or check your history.");
            }
        }

        function navigate(key, push = true, restore = false) {
            const launch = ["cook", "feeling", "missing", "suggestions"].includes(key);
            if (key === "ai") key = tool || "cook";
            if (push) appShellUpdateHash(paths[key]);
            const next = ["all","soon","expired","trash"].includes(key) ? key : "ai";
            if (tab !== next) {
                selected.clear(); selecting = false;
                if (next === "soon" || next === "expired") {
                    delete filters.status;
                    if (filters.extra === "attention") delete filters.extra;
                }
            }
            tab = next;
            render(restore);
            if (tab === "ai") {
                tool = key;
                if (launch) openRecipeDiscovery({preset: key});
            }
            scroller.scrollTop = 0;
        }
        function more() {
            menu("Pantry tools");
            body.append(btn("Manage Locations", locations, "pw-next"), btn("Receipts & Images", () => receipts("history"), "pw-next"),
                btn("Move Bought Items to Pantry", bought, "pw-next"), btn("Cook with AI", () => { close(); navigate("ai"); }, "pw-next"));
        }
        const commands = {
            add: () => edit(), receipts: () => receipts(), history: () => receipts("history"), locations, bought,
            more, filter:options, sort, close,
            view: () => { list = !list; remember("view",list ? "list" : "grid"); renderItems({keepAnchor:true}); },
            select: () => {
                const restoreFocus = bulk.contains(document.activeElement);
                setSelecting(!selecting);
                if (restoreFocus) selectButton.focus({preventScroll:true});
            },
            bulkMore, restock: () => batchForm("cart","Add to cart"),
            keep: () => syncKeeps({ids:[...selected], keep:true}),
            clearKeep: () => syncKeeps({ids:[...selected], keep:false}),
            used: () => cleanup.review([...selected],"used"),
            waste: () => cleanup.review([...selected],"waste"),
            delete: () => cleanup.review([...selected],"correction"), move: () => move([...selected]),
        };
        root.addEventListener("click", event => {
            const el = event.target.closest("[data-pw],[data-tab]");
            if (!el) return;
            const key = el.dataset.pw;
            if (commands[key]) commands[key]();
            else navigate(key || el.dataset.tab);
        });
        const insights = find(".pw-insights");
        insights.onclick = () => insights.setAttribute("aria-expanded",String(insights.getAttribute("aria-expanded") !== "true"));
        let opened = false;
        function open(target) {
            opened = true;
            const position = returnPosition;
            returnPosition = null;
            if (position !== null && target === "aiPantrySection") {
                if (tab !== "all") appShellUpdateHash(paths[tab === "ai" ? tool : tab], true);
                scroller.scrollTop = position;
                return;
            }
            const initial = restored;
            restored = null;
            const explicit = Object.keys(paths).find(k => paths[k] === target);
            const previous = ["all","soon","expired","trash"].includes(initial?.tab) ? initial.tab : "all";
            const key = explicit || (target==="aiPantrySection" || target==="pantryPage" ? previous : "all");
            if (key === "expired" && dialog.open && body.querySelector(".pw-keep-history")) return;
            if (dialog.open && dirty) return;
            close();
            const restore = initial && previous===key;
            navigate(key,false,!!restore);
            if (restore && initial.top) scroller.scrollTop = initial.top;
            if (target === "aiPantryAddItems") edit();
            if (target === "aiPantryLocations") locations();
            if (target === "aiPantryUploadReceipt") receipts();
            if (target === "aiPantryReceiptReview") receipts("review");
            if (target.startsWith("pantryItem-")) {
                const found = data.items.find(i => "pantryItem-" + i.id === target);
                if (found) edit(found);
            }
        }
        const cleanup = window.createPantryCleanup({root, find, node, btn, select, panel, body, close, submit, error,
            text, name, amount, isExpired, selected, getData: () => data});
        workspace = {root, open, refresh, recheckRules, selectionKey, syncKeeps, leave: () => { rememberView(); cancelPress(); cleanup.cancelDrag(); returnPosition = scroller.scrollTop; },
            promptItems: () => data.items.filter(eligible).slice(0,40)
            .map(i => name(i) + " (" + [amount(i),i.product_name,section(i)].filter(Boolean).join(", ") + ")")};
        // A retry from the loading placeholder may have no pending navigation.
        setTimeout(() => {
            if (!opened && root.isConnected && !root.closest("[hidden]")) open(location.hash.slice(1) || "aiPantrySection");
        }, 0);
        window.addEventListener("pagehide",rememberView);
        if (data.review_pending) recheckRules();
        for (const message of data.messages) toast(message.text);
    }
    document.addEventListener("keydown", event => workspace?.selectionKey(event));
    function refreshKeeps() {
        if (!document.hidden && workspace?.root.isConnected && !workspace.root.closest("[hidden]")) workspace.syncKeeps();
    }
    document.addEventListener("visibilitychange", refreshKeeps);
    for (const event of ["focus","online","pageshow"]) window.addEventListener(event, refreshKeeps);
    setInterval(refreshKeeps, 15000);
    window.pantryWorkspace = {
        mount, refreshKeeps, active: () => workspace?.root.isConnected,
        recheckRules: () => workspace?.root.isConnected && workspace.recheckRules(),
        leave: () => workspace?.leave(),
        open: target => workspace.open(target), refresh: () => workspace.refresh(),
        promptItems: () => workspace.promptItems(),
    };
    if (document.body.hasAttribute("data-pantry-document")) {
        const open = async () => {
            const root = await loadLazySection("pantry",{userInitiated:true});
            if (root?.matches(".pw")) workspace.open(location.hash.slice(1) || "aiPantrySection");
        };
        open();
        window.addEventListener("hashchange",open);
    }
})();
