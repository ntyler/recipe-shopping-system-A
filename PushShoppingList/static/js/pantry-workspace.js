(() => {
    "use strict";
    let workspace;
    const scope = () => "pantry:" + recipeFavoriteSyncScope() + ":";
    const paths = {
        all: "aiPantryInventory", soon: "aiPantryUseSoon", expired: "aiPantryExpired",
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
    const section = item => item.category || nice(item.store_section);
    const urgency = (a, b) => life(a).sort_key[0] - life(b).sort_key[0] ||
        collator.compare(life(a).sort_key[1], life(b).sort_key[1]);
    const dateText = item => {
        const status = life(item);
        if (status.key === "untracked") return "No date available";
        if (status.key === "frozen") return "Frozen";
        if (isExpired(item)) return Math.abs(status.days_until) + (status.days_until === -1 ? " day" : " days") + " past use-by";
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
        const output = find(".pw-output");
        const prefix = scope();
        const setting = key => safeStorageGet(localStorage, prefix + key);
        const remember = (key, value) => safeStorageSet(localStorage, prefix + key, value);
        let data = JSON.parse(find("[data-inventory]").textContent);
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
        let modalVersion = 0, loadVersion = 0, cookVersion = 0, dirty = false, saving = false;
        const cards = new Map();

        async function get(view, id) {
            const url = new URL(root.dataset.url, location.origin);
            url.searchParams.set("view", view);
            if (id) url.searchParams.set("id", id);
            const response = await fetch(url, {headers: {"X-Requested-With":"fetch"}});
            if (!response.ok || response.redirected) throw new Error("Couldn’t load this view. Please try again.");
            return ["item","items"].includes(view) ? response.json() : response.text();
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
        async function refresh() {
            const version = ++loadVersion;
            try {
                const next = await get("items");
                if (version !== loadVersion) return false;
                data = next;
                find(".pw-error").hidden = true;
                cards.clear();
                selected.clear();
                if (loc && !data.locations.some(l => l.value === loc)) loc = "";
                render();
                if (tab === "ai" && !root.closest("[hidden]")) cook(tool);
                return true;
            } catch (err) {
                error(err.message);
                return false;
            }
        }
        function close() {
            if (saving || (dirty && !confirm("Discard unsaved changes?"))) return;
            dialog.close();
            body.replaceChildren();
            dirty = false;
            ++modalVersion;
        }
        function panel(title, wide = false) {
            ++modalVersion;
            dirty = false;
            warning.hidden = true;
            find("#pwTitle").textContent = title;
            dialog.classList.toggle("pw-wide", wide);
            body.replaceChildren();
            if (!dialog.open) dialog.showModal();
            dialog.scrollTop = 0;
            find("dialog [data-pw=close]").focus({preventScroll:true});
            return modalVersion;
        }
        dialog.oncancel = event => { event.preventDefault(); close(); };
        dialog.oninput = event => { if (event.target.closest("form")) dirty = true; };
        window.addEventListener("beforeunload", event => {
            if (dirty && dialog.open) { event.preventDefault(); event.returnValue = ""; }
        });
        async function submit(url, payload = new FormData(), then) {
            if (saving) return;
            saving = true;
            warning.hidden = true;
            const area = dialog.open ? body : root;
            area.inert = true;
            area.setAttribute("aria-busy", "true");
            try {
                const headers = {"X-Requested-With":"fetch", "X-Pantry-Workspace":"1"};
                if (!(payload instanceof FormData)) {
                    headers["Content-Type"] = "application/json";
                    payload = JSON.stringify(payload);
                }
                const response = await fetch(url, {method:"POST", body:payload, headers});
                if (response.redirected || !response.headers.get("content-type")?.includes("application/json")) {
                    throw new Error("Couldn’t confirm the change. Refresh to check your inventory.");
                }
                const result = await response.json();
                if (!response.ok || !result.ok) throw new Error(result.error || result.message || "Update failed.");
                dirty = false;
                saving = false;
                if (selecting) setSelecting(false);
                close();
                if (url === "/pantry/add_missing") {
                    await refreshLazySection("recipe-view", {cacheBust:true});
                } else if (url !== "/pantry/receipt/upload") {
                    await refresh();
                }
                toast(result.message);
                if (then) then();
            } catch (err) {
                error(err.message);
            } finally {
                saving = false;
                area.inert = false;
                area.removeAttribute("aria-busy");
            }
        }

        function matches(item) {
            if (tab === "soon" && !isSoon(item) || tab === "expired" && !isExpired(item)) return false;
            if (loc && item.storage_location !== loc) return false;
            const query = text(search.value);
            if (query && !text([name(item), item.product_name, section(item), item.store_section, item.storage_location_label].join(" ")).includes(query)) return false;
            const f = filters;
            if (f.category && f.category !== section(item) || f.source && f.source !== item.source) return false;
            if (f.receipt && item.source_receipt_id !== f.receipt) return false;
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
        function card(item) {
            if (cards.has(item.id)) return cards.get(item.id);
            const el = clone("pwCard");
            const get = s => el.querySelector(s);
            const main = get(".pw-open");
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
            const warning = get(".pw-warning");
            warning.textContent = item.restriction || (item.name_suggestion?.suggested_name ? "Review name" : "");
            warning.hidden = !warning.textContent;
            const badge = get(".pw-date");
            badge.dataset.level = life(item).urgency;
            badge.title = [item.freeze_by_date && "Freeze by " + item.freeze_by_date, item.expiration_date && "Use by " + item.expiration_date].filter(Boolean).join(" · ");
            badge.querySelector("span").textContent = dateText(item);
            const actions = get(".pw-actions");
            actions.setAttribute("aria-label", "Actions for " + name(item));
            actions.onclick = () => itemActions(item);
            if (item.image_display_url) {
                const img = new Image();
                img.alt = "";
                img.loading = "lazy";
                img.decoding = "async";
                img.onerror = () => img.remove();
                img.sizes = list ? "84px" : "(max-width: 600px) 46vw, 260px";
                if (item.image_srcset) img.srcset = item.image_srcset;
                img.src = item.image_display_url;
                get(".pw-photo").append(img);
            }
            cards.set(item.id, el);
            return el;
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
            bulk.hidden = !selecting;
            selectButton.setAttribute("aria-pressed", String(selecting));
            selectButton.title = selecting ? "Exit selection mode (Esc)" : "Select pantry items to move or remove";
            items.classList.toggle("pw-selecting", selecting);
            for (const item of visible) {
                const main = card(item).querySelector(".pw-open");
                if (selecting) main.setAttribute("aria-pressed", String(selected.has(item.id)));
                else main.removeAttribute("aria-pressed");
            }
            checkAll.disabled = !visible.length;
            checkAll.checked = !!visible.length && selected.size === visible.length;
            checkAll.indeterminate = !!selected.size && !checkAll.checked;
            bulk.querySelector("[data-selectable-count]").textContent = visible.length;
            bulk.querySelector("strong").textContent = selected.size + " selected";
            bulk.querySelectorAll("button:not([data-pw=select])").forEach(el => el.disabled = !selected.size);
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
            if (!button || selecting || event.pointerType !== "touch" || !event.isPrimary || event.button !== 0) return;
            press = {id: event.pointerId, x: event.clientX, y: event.clientY};
            press.timer = setTimeout(() => {
                press = null;
                if (saving || dialog.open || !button.isConnected || root.closest("[hidden]")) return;
                const item = visible.find(row => cards.get(row.id).contains(button));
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
        items.oncontextmenu = event => {
            if ((press || heldButton) && event.target.closest(".pw-open")) event.preventDefault();
        };

        function renderItems({keepAnchor = false} = {}) {
            cancelPress();
            if (!keepAnchor) anchorId = null;
            items.classList.toggle("pw-list", list);
            const view = find("[data-pw=view]");
            view.replaceChildren(clone(list ? "pwGrid" : "pwList"));
            view.title = list ? "Grid view" : "List view";
            view.setAttribute("aria-label", view.title);
            find("[data-pw=sort]").title = "Sort by " + sorts[order];
            const groupMap = new Map();
            const results = data.items.filter(matches).sort(compare);
            for (const item of results) {
                const label = grouping === "location" ? item.storage_location_label || "Unset" :
                    grouping === "section" ? nice(item.store_section) : "";
                if (!groupMap.has(label)) groupMap.set(label, []);
                groupMap.get(label).push(item);
            }
            visible = [];
            const children = [];
            for (const [label, rows] of groupMap) {
                if (label) {
                    const header = btn(label + " (" + rows.length + ")", () => {
                        if (collapsed.has(label)) collapsed.delete(label);
                        else collapsed.add(label);
                        renderItems();
                    }, "pw-group");
                    header.setAttribute("aria-expanded", String(!collapsed.has(label)));
                    children.push(header);
                    if (collapsed.has(label)) continue;
                }
                visible.push(...rows);
                children.push(...rows.map(card));
            }
            items.replaceChildren(...children);
            const ids = new Set(visible.map(item => item.id));
            for (const id of selected) if (!ids.has(id)) selected.delete(id);
            updateBulk();
            find("[data-results]").textContent = results.length + " matching items";
            const empty = find(".pw-empty");
            empty.hidden = !!results.length;
            const filtered = Boolean(loc || search.value || Object.keys(filters).length);
            const first = !data.items.length && tab === "all";
            empty.querySelector("h3").textContent = first ? "Your pantry is empty." : filtered ?
                "No pantry items match your search." : tab === "soon" ? "Nothing needs attention soon." :
                "No items are past their recorded use-by date.";
            empty.querySelector("p").textContent = first ? "Add your first item or upload a receipt to get started." : "";
            empty.querySelector("div").replaceChildren(...(first ? [btn("Add Item", () => edit(), "pw-primary"),
                btn("Upload Receipt", () => receipts())] : filtered ? [btn("Clear filters", reset)] : []));
            const chips = find(".pw-filters");
            chips.replaceChildren();
            for (const [key,value] of Object.entries(filters)) {
                const title = ({purchase:"Purchased ",use:"Use by ",receipt:"Receipt ",status:"Status "})[key] || "";
                const label = key === "receipt" ? "Selected receipt" : title + nice(value);
                chips.append(btn(label + " ×", () => { delete filters[key]; renderItems(); }));
            }
            if (filtered) chips.append(btn("Clear all", reset));
        }

        function render() {
            const all = data.items;
            const counts = {all: all.length, soon: all.filter(isSoon).length, expired: all.filter(isExpired).length};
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
            find(".pw-inventory").hidden = tab === "ai";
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
            renderItems();
        }
        function clear() { search.value = loc = ""; filters = {}; collapsed.clear(); }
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
                cards.clear();
                collapsed.clear();
                close();
                renderItems();
            };
            body.append(form);
        }
        function sort() {
            panel("Sort pantry");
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
            }
            form.onsubmit = event => {
                event.preventDefault();
                const values = new FormData(form);
                if (!item && data.items.some(i => i.status !== "used" && !isExpired(i) &&
                    (!fields.storage_location.value || !i.storage_location || fields.storage_location.value === i.storage_location) &&
                    (!fields.unit.value || !i.unit || text(fields.unit.value) === text(i.unit)) &&
                    text(name(i)) === text(values.get("ingredient_name"))) &&
                    !confirm("This ingredient is already in your pantry. Add to its existing quantity?")) return;
                submit(item ? itemPath(item,"update") : "/pantry/items/add", values);
            };
            body.append(form);
            fields.ingredient_name.focus({preventScroll:true});
        }

        function itemActions(item) {
            panel(name(item));
            const lifecycle = action => {
                const values = new FormData();
                values.set("action", action);
                submit(itemPath(item,"lifecycle"),values);
            };
            body.append(btn("Edit item or quantity", () => edit(item)), btn("Move to location", () => move([item.id])),
                btn("Add to shopping list", () => {
                    const values = new FormData();
                    values.append("missing_items",name(item));
                    submit("/pantry/add_missing", values);
                }));
            if (item.status !== "used") {
                if (item.status !== "frozen") body.append(btn("Mark opened today", () => lifecycle("mark_opened")),
                    btn("Mark frozen", () => lifecycle("mark_frozen")));
                body.append(btn("Mark as used", () => lifecycle("mark_used")),
                    btn("Dismiss reminders today", () => lifecycle("dismiss_today")));
            }
            body.append(btn("Item photo", () => { panel(name(item)); body.append(showImage(item)); }));
            if (item.source === "receipt") body.append(btn("View receipt details", async () => {
                await edit(item);
                if (find(".pw-form details")) find(".pw-form details").open = true;
            }));
            body.append(btn("Remove item", () => remove([item.id]), "pw-danger"));
        }

        function submitItems(action, ids, location) {
            // A refresh while the dialog is open can invalidate the selection.
            if (ids.some(id => selecting ? !selected.has(id) : !data.items.some(item => item.id === id))) {
                error("The inventory changed. Close this dialog and review your selection.");
                return;
            }
            const values = new FormData();
            for (const id of ids) values.append("pantry_item_id", id);
            if (location) values.set("storage_location", location);
            submit("/pantry/items/" + action, values);
        }
        function remove(ids) {
            if (!ids.length) return;
            const single = ids.length === 1;
            const item = single && data.items.find(i => i.id === ids[0]);
            if (single && !item) return error("This item is no longer in your pantry.");
            const count = ids.length + (single ? " item" : " items");
            panel("Remove " + ids.length + (single ? " pantry item?" : " pantry items?"));
            const message = (single ? name(item) : "These items") + " will be permanently removed from your pantry.";
            const footer = node("footer");
            const cancel = btn("Cancel", close);
            footer.append(cancel, btn("Remove " + count, () => submitItems("delete_selected", ids), "pw-danger"));
            body.append(node("p", message), footer);
            cancel.focus({preventScroll:true});
        }
        function move(ids) {
            if (!ids.length) return;
            panel(ids.length === 1 ? "Move to location" : "Move " + ids.length + " items to location");
            for (const location of data.locations) {
                body.append(btn(location.label, () => submitItems("move_selected", ids, location.value)));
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
            const placeholder = lazySectionElement("recipe-view");
            if (placeholder && placeholder.dataset.lazyLoaded !== "1") {
                body.append(node("p","Checking your shopping list…"));
                await loadLazySection("recipe-view",{userInitiated:true});
                if (version !== modalVersion) return;
                body.replaceChildren();
            }
            const purchases = checkedShoppingItemsForPantry();
            if (!purchases.length) {
                body.append(node("p","Check off bought items in Shopping Lists first."),btn("Open shopping list", () => {
                    close();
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

        async function receipts(history = false) {
            const version = panel(history ? "Receipts & Images" : "Upload Receipt", true);
            body.append(node("p","Loading receipts…"));
            try {
                const html = await get("receipts");
                if (version !== modalVersion) return;
                body.innerHTML = html;
                const review = find("#aiPantryReceiptReview");
                if (review) body.prepend(review);
                const prior = body.querySelector(".ai-pantry-history");
                const details = node("details");
                details.open = history;
                details.append(node("summary","Receipt history & images"));
                const filter = values => {
                    if (dirty && !confirm("Discard changes to the review?")) return;
                    dirty = false;
                    close(); clear(); filters = values; navigate("all");
                };
                details.append(btn("Receipt items", () => filter({source:"receipt"})),
                    btn("Item images", () => filter({extra:"images"})));
                if (prior) {
                    for (const row of prior.querySelectorAll("[data-receipt-id]")) {
                        const receipt = row.dataset.receiptId;
                        if (receipt && data.items.some(item => item.source_receipt_id === receipt)) {
                            row.append(btn("Show items", () => filter({receipt})));
                        }
                    }
                    details.append(prior);
                }
                if (history) body.prepend(details);
                else body.append(details);
                bindPantryReceiptConfidenceToggle(body);
                bindPantryReceiptDateWarnings(body);
                for (const form of body.querySelectorAll("form")) {
                    form.onsubmit = event => {
                        event.preventDefault();
                        const values = new FormData(form, event.submitter);
                        const upload = form.enctype === "multipart/form-data";
                        if (upload && !form.receipt_file.files.length && !form.receipt_text.value.trim()) {
                            return error("Choose a receipt or paste its text.");
                        }
                        if (!upload && event.submitter.value === "selected" && !values.has("candidate_index")) {
                            return error("Select at least one receipt item.");
                        }
                        submit(form.getAttribute("action"), values, upload ? () => receipts() : null);
                    };
                }
            } catch (err) {
                body.replaceChildren(btn("Try again",() => receipts(history)));
                error(err.message);
            }
        }

        async function cook(key) {
            const version = ++cookVersion;
            tool = key;
            for (const el of find(".pw-choices").children) el.setAttribute("aria-pressed",String(el.dataset.pw === key));
            output.replaceChildren(node("p","Loading cooking tools…"));
            try {
                const html = await get(key === "suggestions" ? "soon" : key);
                if (version !== cookVersion || tab !== "ai") return;
                output.innerHTML = html;
                for (const form of output.querySelectorAll("form[action]")) {
                    form.onsubmit = event => {
                        event.preventDefault();
                        submit(form.getAttribute("action"),new FormData(form));
                    };
                }
            } catch (err) {
                if (version === cookVersion) output.replaceChildren(node("p",err.message),btn("Try again",() => cook(key)));
            }
        }
        function navigate(key, push = true) {
            if (key === "ai") key = tool || "cook";
            if (push) appShellUpdateHash(paths[key]);
            const next = ["all","soon","expired"].includes(key) ? key : "ai";
            if (tab !== next) {
                selected.clear(); selecting = false;
                if (next === "soon" || next === "expired") {
                    delete filters.status;
                    if (filters.extra === "attention") delete filters.extra;
                }
            }
            tab = next;
            render();
            if (tab === "ai") cook(key);
            scroller.scrollTop = 0;
        }
        function more() {
            panel("Pantry tools");
            body.append(btn("Manage Locations", locations),btn("Receipts & Images", () => receipts(true)),
                btn("Move Bought Items to Pantry",bought),btn("Cook with AI",() => { close(); navigate("ai"); }));
        }
        const commands = {
            add: () => edit(), receipts: () => receipts(), history: () => receipts(true), locations, bought,
            more, filter:options, sort, close,
            view: () => { list = !list; remember("view",list ? "list" : "grid"); cards.clear(); renderItems({keepAnchor:true}); },
            select: () => {
                const restoreFocus = bulk.contains(document.activeElement);
                setSelecting(!selecting);
                if (restoreFocus) selectButton.focus();
            },
            clear: () => selectAll(false),
            delete: () => remove([...selected]), move: () => move([...selected]),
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
        function open(target) {
            const position = returnPosition;
            returnPosition = null;
            if (position !== null && target === "aiPantrySection") {
                if (tab !== "all") appShellUpdateHash(paths[tab === "ai" ? tool : tab], true);
                scroller.scrollTop = position;
                return;
            }
            const key = Object.keys(paths).find(k => paths[k] === target) || "all";
            if (dialog.open && dirty) return;
            close();
            navigate(key,false);
            if (target === "aiPantryAddItems") edit();
            if (target === "aiPantryLocations") locations();
            if (["aiPantryUploadReceipt","aiPantryReceiptReview"].includes(target)) receipts();
            if (target.startsWith("pantryItem-")) {
                const found = data.items.find(i => "pantryItem-" + i.id === target);
                if (found) edit(found);
            }
        }
        workspace = {root, open, refresh, selectionKey, leave: () => { cancelPress(); returnPosition = scroller.scrollTop; },
            promptItems: () => data.items.filter(eligible).slice(0,40)
            .map(i => name(i) + " (" + [amount(i),i.product_name,section(i)].filter(Boolean).join(", ") + ")")};
        render();
        for (const message of data.messages) toast(message.text);
    }
    document.addEventListener("keydown", event => workspace?.selectionKey(event));
    window.pantryWorkspace = {
        mount, active: () => workspace?.root.isConnected,
        leave: () => workspace?.leave(),
        open: target => workspace.open(target), refresh: () => workspace.refresh(),
        promptItems: () => workspace.promptItems(),
    };
})();
