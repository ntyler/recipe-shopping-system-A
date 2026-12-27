// Editors own their inputs, validation and selection. This controller owns
// only display size, scroll position and delivery of existing registry rows.
window.masterEditor.mount(function () {
    "use strict";
    const {signal} = window.masterEditor;
    const panel = document.getElementById("settingsMasterDataPanel");
    const main = panel.closest("main");
    const key = panel.querySelector(".master-data-tabs").dataset.library;
    const owner = document.getElementById("masterDataShortcuts").dataset.owner;
    const preference = "aiPantry.masterData.display." + owner + "." + key;
    const localRows = {
        units: "[data-unit-master-row]",
        types: "[data-type-master-row]",
        cuisine_categories: "[data-cuisine-category-master-row]",
        store_sections: "[data-store-section-master-row]",
        dietary_profiles: "#dietRows tr"
    };
    let controller;
    const api = window.masterTables = {refresh: start, revealSlot};
    signal.addEventListener("abort", () => {
        controller?.abort();
        if (window.masterTables === api) delete window.masterTables;
    }, {once: true});

    function done(status) {
        status.dataset.state = "done";
        api.completed = Math.round(performance.now());
    }

    function remember(select) {
        let stored;
        try { stored = localStorage.getItem(preference); } catch {}
        const option = Array.from(select.options).find(o => o.value === stored);
        if (option) option.defaultSelected = option.selected = true;
        select.addEventListener("change", () => {
            try { localStorage.setItem(preference, select.value); } catch {}
        }, {signal});
    }

    function localTable(selector) {
        const list = panel.querySelector(".unit-master-category-list, #dietRows");
        if (!list) return;
        const anchor = list.closest("table") || list;
        const toolbar = document.createElement("div");
        toolbar.className = "library-display-bar";
        toolbar.innerHTML = '<label>Display <select data-library-display>' +
            '<option value="all">All — Continuous scroll</option>' +
            [50, 100, 250, 500].map(n => '<option>' + n + '</option>').join("") +
            '</select></label><span data-library-status role="status"></span>';
        anchor.before(toolbar);
        const pager = document.createElement("div");
        pager.className = "master-data-pagination";
        pager.innerHTML = '<button type="button">Previous</button><span></span><button type="button">Next</button>';
        anchor.after(pager);
        const select = toolbar.querySelector("select");
        const status = toolbar.querySelector("[data-library-status]");
        remember(select);
        let page = 0;
        function update() {
            const all = Array.from(list.querySelectorAll(selector));
            const rows = all.filter(row => !row.closest("[hidden]") && row.style.display !== "none");
            const size = Number(select.value) || rows.length || 1;
            const pages = Math.max(1, Math.ceil(rows.length / size));
            const active = rows.findIndex(row => row.contains(document.activeElement));
            page = active >= 0 ? Math.floor(active / size) : Math.min(page, pages - 1);
            const start = size * page;
            const visible = new Set(rows.slice(start, start + size));
            for (const row of all) row.toggleAttribute("data-off-page", pages > 1 && !visible.has(row));
            for (const group of list.querySelectorAll("[data-unit-master-category]")) {
                group.toggleAttribute("data-off-page", pages > 1 && !group.querySelector(selector + ":not([data-off-page])"));
            }
            pager.hidden = pages === 1;
            pager.firstElementChild.disabled = !page;
            pager.lastElementChild.disabled = page === pages - 1;
            pager.querySelector("span").textContent = "Page " + (page + 1) + " of " + pages;
            // Each editor already reports its complete filtered count.
            status.textContent = pages === 1 ? "" :
                (start + 1) + "–" + (start + visible.size) + " of " + rows.length;
            done(status);
        }
        pager.addEventListener("click", event => {
            if (!event.target.matches("button")) return;
            page += event.target === pager.firstElementChild ? -1 : 1;
            update();
            select.focus({preventScroll:true});
            toolbar.scrollIntoView({block:"start"});
        });
        select.addEventListener("change", () => { page = 0; update(); });
        // Observe the editor's filtered results, never write its hidden flags.
        const observer = new MutationObserver(changes => {
            if (changes.some(change => change.type === "attributes" ?
                change.target.matches(selector + ", [data-unit-master-category]") :
                [...change.addedNodes, ...change.removedNodes].some(node =>
                    node.nodeType === 1 && (node.matches(selector) || node.tagName === "TR" || node.querySelector(selector))))) {
                update();
            }
        });
        observer.observe(list, {subtree:true, childList:true, attributeFilter:["hidden"]});
        signal.addEventListener("abort", () => observer.disconnect(), {once:true});
        update();
    }

    function setup() {
        if (signal.aborted) return;
        const select = panel.querySelector("[data-library-display]");
        if (select?.dataset.displayKey) {
            const filters = select.form;
            const more = document.createElement("button");
            more.type = "button";
            more.className = "library-more-filters";
            const show = expanded => {
                filters.classList.toggle("library-compact", !expanded);
                more.setAttribute("aria-expanded", String(expanded));
                more.textContent = expanded ? "Hide filters" : "More filters";
            };
            filters.insertBefore(more, filters.querySelector('[type="submit"]'));
            more.onclick = () => show(filters.classList.contains("library-compact"));
            show(["store_section", "equipment_section", "user_id", "sort", "scope"].some(name =>
                filters.elements.namedItem(name)?.value &&
                !["mine", "updated_at_desc"].includes(filters.elements.namedItem(name).value)));
            select.addEventListener("change", () => {
                // The server chooses the size before rendering the first page.
                document.cookie = select.dataset.displayKey + "=" + select.value +
                    "; Path=/admin/master-data; Max-Age=31536000; SameSite=Lax";
                window.masterEditor.invalidate();
                select.form.requestSubmit();
            }, {signal});
            start();
        } else if (select) {
            // Health Conditions applies its saved size before revealing a linked editor.
            const status = panel.querySelector("[data-library-status]");
            if (status.dataset.state !== "loading") done(status);
            panel.addEventListener("library-loaded", () => done(status), {signal});
        } else if (localRows[key]) {
            localTable(localRows[key]);
        }

        const top = document.createElement("button");
        top.type = "button";
        top.className = "library-back-top";
        top.textContent = "↑ Back to top";
        panel.append(top);
        const toggleTop = () => { top.hidden = main.scrollTop < main.clientHeight; };
        top.addEventListener("click", () => {
            main.scrollTop = 0;
            panel.querySelector("[data-master-expand]")?.focus({preventScroll:true});
        });
        main.addEventListener("scroll", toggleTop, {passive:true, signal});
        toggleTop();
    }

    // Allow viewport images to load natively. Promote remaining thumbnails in
    // small batches even if the user never touches the scrollbar.
    function thumbnails(root, stop) {
        const pending = [];
        let running = 0;
        function pump() {
            while (!stop.aborted && pending.length && running < 4) {
                const next = pending.shift();
                const preload = typeof next === "string";
                const image = preload ? new Image() : next;
                if (!preload && (!image.isConnected || image.complete)) continue;
                running++;
                function settled() {
                    image.removeEventListener("load", settled);
                    image.removeEventListener("error", settled);
                    running--;
                    pump();
                }
                image.addEventListener("load", settled, {signal:stop});
                image.addEventListener("error", settled, {signal:stop});
                image.loading = "eager";
                if (preload) image.src = next;
            }
        }
        root.addEventListener("error", event => {
            const image = event.target;
            if (image.matches("img.master-data-thumbnail") && image.dataset.fullSrc && image.getAttribute("src") !== image.dataset.fullSrc) {
                image.src = image.dataset.fullSrc;
            }
        }, {capture:true, signal:stop});
        return rows => {
            for (const row of rows) {
                const img = row.querySelector("img.master-data-thumbnail");
                if (img) pending.push(img.isConnected ? img : img.getAttribute("src"));
            }
            pump();
        };
    }

    function unpack(block) {
        if (!block?.dataset.masterPack) return [block];
        const cells = block.dataset.masterPack.split(",").map(id => {
            const slot = block.cloneNode(true);
            delete slot.dataset.masterPack;
            slot.dataset.masterSlot = id;
            slot.style.removeProperty("--slot-count");
            return slot;
        });
        block.replaceWith(...cells);
        return cells;
    }

    function revealSlot(container, id) {
        const block = Array.from(container.querySelectorAll("[data-master-pack]"))
            .find(row => row.dataset.masterPack.split(",").includes(id));
        if (block) unpack(block);
    }

    function start() {
        if (signal.aborted) return;
        controller?.abort();
        controller = new AbortController();
        const stop = controller.signal;
        const root = panel.querySelector("[data-master-record-results]");
        const status = panel.querySelector("[data-library-status]");
        const images = thumbnails(root, stop);
        const initial = Array.from(root.querySelectorAll("[data-master-record-id]"));
        const blocks = Array.from(root.querySelectorAll("[data-master-slot]"));
        const locations = new Map();
        for (const row of blocks) {
            for (const id of (row.dataset.masterPack || row.dataset.masterSlot).split(",")) locations.set(id, row);
        }
        const slots = new Set(locations.keys());
        const total = Number(status.dataset.total);
        const url = new URL(location.href);
        images(initial);
        if (!slots.size) {
            done(status);
            return;
        }
        api.completed = null;
        url.searchParams.set("limit", "all");
        const priority = new Set();
        const deferred = new Map();
        const visible = new Set();
        const manual = panel.querySelector('[name="sort"]')?.value === "manual_order";
        const virtual = total > 100 && !manual && "IntersectionObserver" in window;
        let observer;
        let busy = false;
        function holdOrder(row) {
            if (row.dataset.orderEnabled !== "true") return;
            row.dataset.orderEnabled = "false";
            row.dataset.waitForGroup = "";
            row.querySelector(".ingredient-order-cell").inert = true;
        }
        initial.forEach(holdOrder);
        function releaseOrder() {
            if (!manual) return;
            const groups = new Map();
            for (const row of root.querySelectorAll("[data-wait-for-group]")) {
                const group = JSON.stringify([row.dataset.userId, row.dataset.storeSection || row.dataset.equipmentType]);
                if (!groups.has(group)) groups.set(group, []);
                groups.get(group).push(row);
            }
            for (const group of groups.values()) {
                for (const row of group) {
                    row.dataset.orderEnabled = String(group.length === Number(row.dataset.sectionCount));
                    row.querySelector(".ingredient-order-cell").inert = false;
                    delete row.dataset.waitForGroup;
                }
            }
            root.dispatchEvent(new CustomEvent("master-rows-added", {bubbles:true, detail:[]}));
            window.EquipmentRegistry?.sync();
        }
        function expand(block) {
            observer?.unobserve(block);
            for (const cell of unpack(block)) {
                locations.set(cell.dataset.masterSlot, cell);
                observer?.observe(cell);
            }
        }
        function cacheRow(row, id) {
            deferred.set(id, row.outerHTML);
            const slot = locations.get(id);
            if (slot.dataset.masterPack) {
                images([row]);
                return;
            }
            // Expose a searchable name and a real thumbnail even for distant
            // records. The heavy editor is attached as the viewport approaches.
            slot.classList.add("has-library-preview");
            slot.removeAttribute("aria-hidden");
            const cell = slot.firstElementChild;
            cell.textContent = row.dataset.recordName;
            const img = row.querySelector("img.master-data-thumbnail");
            if (img) {
                cell.prepend(img);
                images([slot]);
            }
        }
        function mount(rows) {
            if (!rows.length || stop.aborted) return;
            const inserted = [];
            for (const row of rows) {
                const id = row.dataset.masterRecordId;
                if (locations.get(id)?.dataset.masterPack) expand(locations.get(id));
                const slot = locations.get(id);
                if (!slot || !slot.isConnected) continue;
                locations.delete(id);
                holdOrder(row);
                observer?.unobserve(slot);
                slot.replaceWith(row);
                inserted.push(row);
            }
            root.dispatchEvent(new CustomEvent("master-rows-added", {bubbles:true, detail:inserted}));
            images(inserted);
        }
        function parse(html) {
            const template = document.createElement("template");
            template.innerHTML = html;
            return Array.from(template.content.querySelectorAll("tr[data-master-record-id]"));
        }
        if ("IntersectionObserver" in window) {
            observer = new IntersectionObserver(entries => {
                if (stop.aborted) return;
                const ready = [];
                for (const entry of entries) {
                    if (!entry.target.isConnected) continue;
                    if (entry.target.dataset.masterPack) {
                        if (entry.isIntersecting) expand(entry.target);
                        continue;
                    }
                    const id = entry.target.dataset.masterSlot;
                    if (!entry.isIntersecting) {
                        visible.delete(id);
                        priority.delete(id);
                    } else if (deferred.has(id)) {
                        ready.push(deferred.get(id));
                        deferred.delete(id);
                    } else if (slots.has(id)) {
                        visible.add(id);
                        priority.add(id);
                    }
                }
                if (ready.length) mount(parse(ready.join("")));
            }, {root:main, rootMargin:"750px 0px"});
            for (const block of blocks) observer.observe(block);
            stop.addEventListener("abort", () => observer.disconnect(), {once:true});
        }

        function progress() {
            status.dataset.state = slots.size ? "loading" : "done";
            status.textContent = (slots.size ? "Loading " : "Loaded ") +
                (total - slots.size) + " of " + total + " " + status.dataset.label + ".";
        }
        async function load() {
            if (busy || stop.aborted || !root.isConnected) return;
            busy = true;
            progress();
            try {
                while (slots.size && !stop.aborted) {
                    const ids = [...priority].filter(id => slots.has(id)).slice(0, 40);
                    for (const id of slots.keys()) {
                        if (ids.length >= 40) break;
                        if (!priority.has(id)) ids.push(id);
                    }
                    const response = await fetch(url, {
                        headers:{"X-Master-Row-Ids":ids.join(","), "X-Requested-With":"fetch"},
                        signal:stop, cache:"no-store"
                    });
                    if (!response.ok || response.redirected) throw new Error("Batch request failed");
                    const html = await response.text();
                    if (stop.aborted || !root.isConnected) return;
                    const rows = parse(html);
                    const found = new Map(rows.map(row => [row.dataset.masterRecordId, row]));
                    if (rows.length !== ids.length || ids.some(id => !found.has(id))) {
                        throw new Error("Records changed");
                    }
                    const ready = [];
                    for (const id of ids) {
                        const row = found.get(id);
                        // Store distant, untouched rows as markup. Once opened,
                        // keep their actual controls, drafts and listeners alive.
                        if (virtual && !visible.has(id)) cacheRow(row, id);
                        else ready.push(row);
                        slots.delete(id);
                        priority.delete(id);
                        visible.delete(id);
                    }
                    mount(ready);
                    progress();
                    await new Promise(resolve => setTimeout(resolve, 0));
                }
                if (stop.aborted) return;
                releaseOrder();
                done(status);
            } catch (error) {
                if (stop.aborted) return;
                status.dataset.state = "error";
                status.textContent = (total - slots.size) + " of " + total +
                    " loaded. " + (error.message === "Records changed" ? "List changed. " : "Loading paused. ");
                const retry = document.createElement("button");
                retry.type = "button";
                const changed = error.message === "Records changed";
                retry.textContent = changed ? "Refresh" : "Retry";
                retry.onclick = changed ? () => location.reload() : load;
                status.append(retry);
            } finally {
                busy = false;
            }
        }
        load();
    }

    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setup, {once:true, signal});
    else setup();
});
