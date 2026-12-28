// Current Recipes has one URL order. Filtering, paging and view changes only
// operate on projections of that order. Never infer batch scope from mounted cards.
window.recipeLibrary = (() => {
    "use strict";
    const sizes = [24, 48, 96];
    const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
    const isMenu = r => r.needs_ai_recipe || ["menu_item_stub", "menu_item_inferred"].includes(r.source_type);
    const tab = document.getElementById("recipesPage");
    const scroller = tab?.closest("[data-app-content]");
    const key = "recipe-browser:" + recipeFavoriteSyncScope();
    const sessionKey = key + ":return";
    const viewKey = key + ":view";
    const displayKey = key + ":display";
    const savedSize = Number(safeStorageGet(localStorage, displayKey));
    let pageSize = sizes.includes(savedSize) ? savedSize : 0;
    const get = selector => root.querySelector(selector);
    const all = selector => [...root.querySelectorAll(selector)];
    const button = (text, data) => {
        const el = document.createElement("button");
        el.type = "button";
        el.textContent = text;
        Object.assign(el.dataset, data);
        return el;
    };
    let root, rows = [], matching = [], visible = [], byUrl = new Map();
    const home = document.getElementById("homeRecentRecipes");
    const recentGrid = home?.querySelector(".app-home-recipe-grid");
    const recentByUrl = new Map();
    let filters = {}, page = 0, order = "manual", selecting = false, reordering = false;
    let view = safeStorageGet(localStorage, viewKey) === "list" ? "list" : "grid";
    let selected = new Set(), expanded = new Set();
    let pendingOrder = false, purging = false, dragged, timer;
    const pendingRating = new Set();
    const scaleChanges = new Map();
    let refreshQuantities;
    // There are two independent costs: building a card's menus/forms and fetching
    // its cover. Keep both moving without waiting for a scroll or an intersection.
    const pendingCards = new Set(), pendingCovers = new Set(), fetching = new Set();
    let grid, cardTemplate, topButton, frame, first = 0, last = 0, rangeDirty = false;
    let backgroundReady = !window.recipeHeaderReady;
    window.recipeHeaderReady?.then(() => {
        backgroundReady = true;
        viewportChanged();
    });
    const pageFor = index => pageSize ? Math.floor(index / pageSize) : 0;
    // Reading innerWidth between card insertions forces a synchronous layout
    // on mobile. Only recheck the viewport when it changes.
    let compact = innerWidth < 700;
    const screenCount = () => view === "list" || reordering ? 8 : compact ? 4 : 10;

    function requestFrame() {
        if (!frame && grid?.isConnected && !document.hidden && !tab.hidden) frame = requestAnimationFrame(progress);
    }

    function viewportChanged() {
        rangeDirty = true;
        requestFrame();
    }

    // Cards in each grid row share a bottom edge. Binary search lets a direct
    // jump to the end take priority without measuring the entire collection.
    function updateRange() {
        const bounds = scroller.getBoundingClientRect();
        const items = grid.children;
        let lo = 0, hi = items.length;
        while (lo < hi) {
            const mid = (lo + hi) >>> 1;
            if (items[mid].getBoundingClientRect().bottom <= bounds.top) lo = mid + 1;
            else hi = mid;
        }
        first = last = lo;
        while (last < items.length && items[last].getBoundingClientRect().top < bounds.bottom) last++;
        rangeDirty = false;
        topButton.hidden = scroller.scrollTop < Math.max(400, scroller.clientHeight);
    }

    function nextIndex(queue) {
        for (let i = first; i < last; i++) if (queue.has(i)) return i;
        // Give the next screen a head start after a jump, then resume in order.
        const ahead = last + screenCount();
        for (let i = last; i < ahead; i++) if (queue.has(i)) return i;
        return queue.values().next().value;
    }

    function fetchCover(i, priority) {
        pendingCovers.delete(i);
        const row = visible[i];
        const img = row.cover;
        fetching.add(img);
        img.fetchPriority = priority;
        img.decoding = priority === "high" ? "auto" : "async";
        img.onload = img.onerror = event => {
            fetching.delete(img);
            img.onload = img.onerror = null;
            if (event.type === "error") {
                const card = img.closest(".rl-card");
                if (card) card.querySelector('[data-action="photo"]').hidden = true;
                img.remove();
            }
            if (rangeDirty) requestFrame();
            else loadCovers();
        };
        img.sizes = "(max-width: 540px) 50vw, 340px";
        if (row.srcset) img.srcset = row.srcset;
        img.src = row.image;
    }

    function fillSlot(i) {
        pendingCards.delete(i);
        const card = cardFor(visible[i], i);
        grid.children[i].replaceWith(card);
        bindRecipeQuantityInputs(card);
        return card;
    }

    function progress() {
        frame = 0;
        if (!grid?.isConnected || document.hidden || tab.hidden) return;
        if (!backgroundReady && scroller.scrollTop < 40) return;
        if (rangeDirty) updateRange();
        // Preserve the reader's current row when earlier slots change height.
        const top = pendingCards.size && first > 0 ? grid.children[first]?.getBoundingClientRect().top : null;
        const deadline = performance.now() + 5;
        while (pendingCards.size) {
            const i = nextIndex(pendingCards);
            if (!backgroundReady && (i < first || i >= last)) break;
            fillSlot(i);
            if (performance.now() >= deadline) break;
        }
        if (top != null) {
            const delta = grid.children[first].getBoundingClientRect().top - top;
            if (delta) scroller.scrollBy({top:delta, behavior:"instant"});
        }
        loadCovers();
        if (pendingCards.size && backgroundReady) requestFrame();
    }

    function loadCovers() {
        if (!pendingCovers.size || !grid?.isConnected || document.hidden || tab.hidden) return;
        const network = navigator.connection;
        const limit = network?.saveData || /2g/.test(network?.effectiveType) ? 1 : compact ? 2 : 4;
        while (pendingCovers.size) {
            const i = nextIndex(pendingCovers);
            const urgent = i >= first && i < last;
            if (!backgroundReady && !urgent) break;
            // Leave room for a jump even if every background slot is busy.
            if (fetching.size >= limit + (urgent ? 2 : 0)) break;
            fetchCover(i, urgent ? "high" : "low");
        }
    }

    if (scroller) {
        scroller.addEventListener("scroll", viewportChanged, {passive:true});
        window.addEventListener("resize", () => {
            compact = innerWidth < 700;
            viewportChanged();
        });
        document.addEventListener("visibilitychange", viewportChanged);
        window.addEventListener("pageshow", viewportChanged);
        new MutationObserver(viewportChanged).observe(tab, {attributes:true, attributeFilter:["hidden"]});
    }

    function remember() {
        if (grid?.isConnected) updateRange();
        const state = JSON.stringify({
            filters, page, order, selecting, selected: [...selected], expanded: [...expanded],
            scroll: scroller?.scrollTop, anchor:visible[first]?.url,
            offset:grid?.children[first]?.getBoundingClientRect().top - scroller?.getBoundingClientRect().top,
            at: Date.now()
        });
        safeStorageSet(sessionStorage, sessionKey, state);
        // The editor return token is consumed once. Keep the position with this
        // history entry for subsequent Back/Forward traversals as well.
        try {
            history.replaceState({...history.state, [sessionKey]:state}, "");
        } catch { /* Session storage still covers the first return. */ }
    }

    function restore() {
        const back = performance.getEntriesByType("navigation")[0]?.type === "back_forward";
        const value = (back && history.state?.[sessionKey]) || safeStorageGet(sessionStorage, sessionKey);
        if (!value) return;
        safeStorageSet(sessionStorage, sessionKey, "");
        try {
            const state = JSON.parse(value);
            if (Date.now() - state.at > 3600000) return;
            ({filters, page, order, selecting} = state);
            selected = new Set(state.selected);
            expanded = new Set(state.expanded);
            return state;
        } catch { /* Discard an unreadable UI preference. */ }
    }

    function bindCardActions(container) {
        container.addEventListener("click", click);
        container.addEventListener("keydown", menuKeys);
        container.addEventListener("beforetoggle", positionMenu, true);
    }

    function prepareCard(row, position) {
        row.position = position;
        row.book = row.cookbook_is_unclassified || !row.cookbook_name ? "Unclassified" : row.cookbook_name;
    }

    function renderRecent(collection) {
        if (!recentGrid) return;
        const open = new Set([...recentGrid.querySelectorAll(".expanded")].map(card => card.dataset.recipeUrl));
        const template = home.querySelector("[data-recent-card]").content.firstElementChild;
        if (cardTemplate) {
            // The list of available cookbooks can change without a page reload.
            const books = '[data-popup="book"]';
            template.querySelector(books).replaceWith(cardTemplate.querySelector(books).cloneNode(true));
        }
        // The same recipe can be mounted in both panes. Never move its image
        // between them or include a dashboard entry in the batch selection.
        recentByUrl.clear();
        const cards = collection.slice(0, 4).map((source, index) => {
            const row = {...source, cover:null};
            prepareCard(row, index);
            recentByUrl.set(row.url, row);
            const card = cardFor(row, index, template);
            if (open.has(row.url)) details(card, true);
            return card;
        });
        recentGrid.replaceChildren(...cards);
        home.hidden = !cards.length;
        home.parentElement.querySelector(".app-home-empty-state").hidden = !!cards.length;
        bindRecipeQuantityInputs(recentGrid);
    }

    function mount(section) {
        if (!section.matches(".rl")) return;
        clearTimeout(timer);
        const position = !root ? restore() : {scroll:scroller?.scrollTop};
        const scroll = position?.scroll;
        if (!root && scroll == null) {
            try {
                const saved = JSON.parse(safeStorageGet(sessionStorage,key + ":library") || "{}");
                filters = saved.filters || {};
                order = saved.order || "manual";
            } catch { /* Ignore unavailable storage. */ }
        }
        const filtersOpen = root?.querySelector("#recipeBrowseFilters")?.hidden === false;
        root = section;
        cardTemplate = get("[data-library-card]").content.firstElementChild;
        topButton = get(".rl-top");
        const index = get("[data-library-index]");
        rows = JSON.parse(index.textContent);
        if (rows.some(row => row.review)) window.ingredientAssessments?.followLibrary();
        index.remove();
        const previous = byUrl;
        byUrl = new Map();
        for (const [position, row] of rows.entries()) {
            const old = previous.get(row.url);
            if ((old?.cover?.naturalWidth || fetching.has(old?.cover)) &&
                    old.image === row.image && old.srcset === row.srcset) row.cover = old.cover;
            prepareCard(row, position);
            row.search = recipeSearchIndex(row) + " " + recipeSearchText([row.source_href, Object.values(row.ingredients)]);
            byUrl.set(row.url, row);
        }
        selected = new Set([...selected].filter(url => byUrl.has(url)));
        expanded = new Set([...expanded].filter(url => byUrl.has(url)));
        for (const field of ["book","category","cuisine","profiles"]) {
            const values = new Set(rows.flatMap(r => r[field]).filter(Boolean));
            const select = get('[name="' + field + '"]');
            for (const value of [...values].sort(collator.compare)) select.add(new Option(value, value));
        }
        for (const field of ["added","updated"]) {
            const available = rows.some(row => Number.isFinite(Date.parse(row[field])));
            get('[data-order] option[value="' + field + '"]').hidden = !available;
            if (field === "added") {
                get('[data-quick="added"]').hidden = !available;
                get('[data-order] option[value="oldest"]').hidden = !available;
            }
        }
        if (![...get("[data-order]").options].some(option => !option.hidden && option.value === order)) order = "manual";
        get("#recipeBrowseFilters").hidden = !filtersOpen;
        get('[data-action="filters"]').setAttribute("aria-expanded", String(filtersOpen));
        bindCardActions(root);
        root.addEventListener("change", change);
        get("[name=query]").oninput = event => {
            const query = event.target.value;
            clearTimeout(timer);
            timer = setTimeout(() => filter("query", query), 65);
        };
        root.ondragstart = event => {
            const card = event.target.closest(".rl-card");
            if (!reordering || !card || !event.target.matches("[draggable=true]") || pendingOrder) {
                if (reordering) event.preventDefault();
                return;
            }
            dragged = card;
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", card.dataset.recipeUrl);
            card.classList.add("is-dragging");
        };
        root.ondragover = event => {
            if (!dragged) return;
            event.preventDefault();
            const target = event.target.closest(".rl-card");
            if (target !== get(".rl-drop")) {
                get(".rl-drop")?.classList.remove("rl-drop");
                if (target !== dragged) target?.classList.add("rl-drop");
            }
        };
        root.ondragend = endDrag;
        root.ondrop = event => {
            if (!dragged) return;
            event.preventDefault();
            const target = event.target.closest(".rl-card");
            const from = byUrl.get(dragged.dataset.recipeUrl);
            endDrag();
            if (target) move(from, byUrl.get(target.dataset.recipeUrl).position);
        };
        overview();
        renderRecent(rows);
        render(position?.anchor);
        if (scroll && scroller) requestAnimationFrame(() => {
            const i = visible.findIndex(row => row.url === position.anchor);
            scroller.scrollTop = i >= 0 ? scroller.scrollTop + grid.children[i].getBoundingClientRect().top -
                scroller.getBoundingClientRect().top - position.offset : scroll;
            viewportChanged();
        });
    }

    function endDrag() {
        dragged?.classList.remove("is-dragging");
        get(".rl-drop")?.classList.remove("rl-drop");
        dragged = null;
    }

    function matches(row, field, value) {
        switch (field) {
            case "query": return recipeSearchMatches(row.search, value);
            case "reviewStatus":
                if (value === "conflict") return row.conflicts > 0 || row.alternative_conflicts > 0;
                if (value === "verify") return row.review > row.conflicts + (row.alternative_conflicts || 0);
                return value === "clear" ? !row.review : !!row.review;
            case "favorites": return row.favorite;
            case "ingredient": return Object.hasOwn(row.ingredients, value);
            case "profiles": return row.profiles.includes(value);
            case "assigned": return !!row.cookbook_name && !row.cookbook_is_unclassified;
            case "rating": return row.rating >= Number(value);
            case "minutes":
            case "calories": return row[field] != null && row[field] <= Number(value);
            case "missing": return !row[value];
            default: return row[field] === value;
        }
    }

    function compare(a,b) {
        if (order === "asc" || order === "desc") return collator.compare(a.name,b.name) * (order === "asc" ? 1 : -1);
        const date = ["added","oldest","updated"].includes(order);
        const value = row => date ? Date.parse(order === "updated" ? row.updated : row.added) : row[order] ?? NaN;
        const left = value(a), right = value(b);
        if (!Number.isFinite(left) || !Number.isFinite(right)) return Number.isFinite(right) - Number.isFinite(left);
        return (left - right) * (["rating","added","updated"].includes(order) ? -1 : 1);
    }

    function overview() {
        const totals = {manual:0, ai:0, imported:0, assigned:0, unclassified:0, image:0, pdf:0, favorites:0, review:0};
        const popular = new Map();
        for (const row of rows) {
            totals[row.origin]++;
            totals[matches(row,"assigned",true) ? "assigned" : "unclassified"]++;
            if (!row.image) totals.image++;
            if (!row.pdf) totals.pdf++;
            if (row.favorite) totals.favorites++;
            if (row.review) totals.review++;
            for (const [id,name] of Object.entries(row.ingredients)) {
                if (!id) continue;
                if (!popular.has(id)) popular.set(id, {name,count:0});
                popular.get(id).count++;
            }
        }
        all("[data-total]").forEach(el => el.textContent = totals[el.dataset.total] ?? "");
        const box = get(".rl-ingredients");
        box.hidden = !popular.size;
        for (const [id,item] of [...popular].sort((a,b) =>
            b[1].count-a[1].count || collator.compare(a[1].name,b[1].name)).slice(0,5)) {
            const el = button(item.name, {ingredient:id});
            const count = document.createElement("span");
            count.textContent = item.count;
            el.append(count);
            const line = document.createElement("div");
            line.className = "rl-ingredient-line";
            line.append(el);
            if (window.IngredientLinks) line.insertAdjacentHTML("beforeend",window.IngredientLinks.markup(item.name,item,"icon"));
            box.append(line);
        }
    }

    function filter(field, value) {
        if (value) filters[field] = value;
        else delete filters[field];
        if (field === "book") delete filters.assigned;
        reordering = false;
        page = 0;
        render();
    }

    function controls() {
        const chips = get(".rl-chips");
        chips.replaceChildren();
        for (const input of all("#recipeBrowseFilters select, [name=query]")) {
            if (input.value !== (filters[input.name] || "")) input.value = filters[input.name] || "";
        }
        for (const [field,value] of Object.entries(filters)) {
            const select = get('#recipeBrowseFilters select[name="' + CSS.escape(field) + '"]');
            const label = select?.selectedOptions[0]?.text || ({
                favorites:"Favorites", assigned:"Cookbook recipes",
                ingredient: matching[0]?.ingredients[value] || value
            })[field] || value;
            chips.append(button(label + " ×", {remove:field}));
        }
        if (chips.childElementCount) chips.append(button("Clear filters", {action:"reset"}));
        for (const el of all("[data-recipe-tab]")) {
            el.setAttribute("aria-pressed", String((el.dataset.recipeTab === "favorites") === !!filters.favorites));
        }
        get("[data-order]").value = order;
        get("[data-display]").value = pageSize || "all";
        get(".rl-reorder").hidden = !reordering;
        get('#rl-tools [data-action="reorder"]').textContent = reordering ? "Finish reordering" : "Manual reorder mode";
        root.classList.toggle("rl-list", view === "list" || reordering);
        root.classList.toggle("is-reordering", reordering);
        for (const el of all("[data-view]")) {
            el.setAttribute("aria-pressed", String(el.dataset.view === (reordering ? "list" : view)));
        }
    }

    function batch({stubsOnly, menuOnly, section, selectedOnly} = {}) {
        return rows.filter(row => (!selectedOnly || selected.has(row.url)) && (!stubsOnly || row.needs_ai_recipe) &&
            (!menuOnly || isMenu(row)) && (section == null || String(row.menu_section || "").trim() === section))
            .map(row => row.url);
    }

    function syncSelection() {
        const count = selected.size;
        const offPage = count - visible.filter(r => selected.has(r.url)).length;
        const summary = count + " selected" + (offPage ? " · " + offPage + (pageSize ? " outside this page" : " outside these results") : "");
        get(".rl-bulk").hidden = !selecting;
        get(".rl-bulk strong").textContent = summary;
        get("[data-scope]").textContent = summary;
        get('[data-action="matches"]').textContent = "Select all matching (" + matching.length + ")";
        get('[data-action="clear-selection"]').disabled = !count;
        root.classList.toggle("is-selecting", selecting);
        get('.rl-toolbar [data-action="select"]').setAttribute("aria-pressed", String(selecting));
        get('#rl-tools [data-action="select"]').hidden = selecting;
        const eligible = {stub:batch({selectedOnly:true,stubsOnly:true}).length,menu:batch({selectedOnly:true,menuOnly:true}).length};
        for (const el of all("[data-selected]")) el.disabled = purging || !(eligible[el.dataset.selected] ?? count);
        for (const box of all("[data-recipe-batch-select]")) box.checked = selected.has(box.dataset.recipeUrl);
    }

    function render(anchor) {
        if (!root) return;
        const entries = Object.entries(filters);
        matching = rows.filter(r => entries.every(([field,value]) => matches(r,field,value)));
        if (order !== "manual") matching.sort(compare);
        const pages = pageSize ? Math.ceil(matching.length / pageSize) : 1;
        page = Math.max(0,Math.min(page,pages - 1));
        const start = page * pageSize;
        visible = pageSize ? matching.slice(start,start + pageSize) : matching;
        safeStorageSet(sessionStorage,key + ":library", JSON.stringify({filters,order}));
        controls();
        grid = get(".rl-grid");
        pendingCards.clear();
        pendingCovers.clear();
        // Keep already requested private thumbnails alive without retaining their forms.
        for (const img of grid.querySelectorAll(".rl-photo img")) img.remove();
        const focus = Math.max(0, visible.findIndex(row => row.url === anchor));
        first = focus;
        last = Math.min(visible.length, focus + screenCount());
        grid.replaceChildren(...visible.map((row, i) => {
            if (i >= first && i < last) return cardFor(row, i);
            pendingCards.add(i);
            const slot = document.createElement("div");
            slot.className = "rl-slot";
            slot.setAttribute("aria-hidden", "true");
            return slot;
        }));
        bindRecipeQuantityInputs(grid);
        for (const i of pendingCovers) {
            if (fetching.size >= screenCount()) break;
            fetchCover(i,"high");
        }
        viewportChanged();
        syncSelection();
        get(".rl-empty").hidden = !!visible.length;
        if (!visible.length && rows.length) get(".rl-empty h3").textContent =
            filters.favorites && !rows.some(r => r.favorite) ? "No favorites yet" : "No matching recipes";
        const count = matching.length;
        const total = count + (count === 1 ? " recipe" : " recipes");
        get(".rl-results").textContent = pageSize && count
            ? "Showing " + (start+1) + "–" + (start+visible.length) + " of " + total
            : (entries.length ? "Showing " + count + " matching " + (count === 1 ? "recipe" : "recipes") : "Showing all " + total);
        get(".rl-pagination").hidden = pages <= 1;
        get(".rl-pagination span").textContent = "Page " + (page+1) + " of " + pages;
        get('[data-action="previous"]').disabled = !page;
        get('[data-action="next"]').disabled = page + 1 >= pages;
    }

    function cardFor(row, index, recentTemplate = null) {
        // Import directly into the active document. Moving a cached image
        // through a template's inert document starts another private request.
        const card = document.importNode(recentTemplate || cardTemplate, true);
        const find = selector => card.querySelector(selector);
        const each = (selector,fn) => card.querySelectorAll(selector).forEach(fn);
        const number = row.position + 1;
        card.dataset.recipeUrl = row.url;
        card.dataset.sourceType = row.source_type;
        card.dataset.needsAiRecipe = row.needs_ai_recipe ? "1" : "0";
        card.dataset.menuSection = row.menu_section || "";
        each("[data-recipe-favorite], [data-recipe-batch-select], [data-review], select, .rl-menu button, [data-preview], [data-edit]", el => {
            el.dataset.recipeUrl = row.url;
            el.dataset.recipeNumber = number;
            el.dataset.recipeName = row.name;
        });
        const select = find("[data-recipe-batch-select]");
        if (select) {
            select.setAttribute("aria-label","Select " + row.name);
            select.checked = selected.has(row.url);
        }
        setRecipeFavoriteButtonState(find("[data-recipe-favorite]"),row.favorite);
        find("h3 a").textContent = row.name;
        const photo = find(".rl-photo");
        photo.setAttribute("aria-label","View " + row.name);
        if (row.image) {
            const img = row.cover ??= new Image();
            img.alt = row.name;
            img.dataset.fullSrc = row.full_image || row.image;
            if (recentTemplate) {
                img.loading = "lazy";
                img.fetchPriority = index === 0 ? "high" : "auto";
                img.decoding = "async";
                img.onerror = () => {
                    find('[data-action="photo"]').hidden = true;
                    img.remove();
                };
                img.sizes = "(max-width: 540px) 60vw, 340px";
                if (row.srcset) img.srcset = row.srcset;
                img.src = row.image;
                photo.append(img);
            } else {
                if (!img.hasAttribute("src")) pendingCovers.add(index);
                if (!img.complete || img.naturalWidth || pendingCovers.has(index)) photo.append(img);
            }
        }
        find('[data-action="photo"]').hidden = !photo.querySelector("img");
        each("[data-preview],[data-edit]", link => {
            link.href = row.edit + (link.hasAttribute("data-preview") ? "#recipe-preview" : "#recipe-editor");
        });
        for (const [selector,href] of [["source",row.source_href],["order-link",row.menu_order_url],
            ["generated",row.pdf],["original",row.source_pdf]]) {
            each("[data-" + selector + "]", link => {
                if (href && /^(https?:\/\/|\/(?!\/))/i.test(href)) link.href = href;
                else link.remove();
            });
        }
        const pdf = find("[data-generated]");
        if (pdf) pdf.dataset.publishRecipe = row.url;
        if (!pdf && !find("[data-original]")) find("[data-documents]").remove();
        updateStars(card, row);
        find("[data-time]").hidden = !row.time;
        find("[data-time] span").textContent = row.time;
        find("[data-category]").textContent = row.category;
        find("[data-inferred]").hidden = !row.ai_inferred;
        const stub = row.needs_ai_recipe || row.source_type === "menu_item_stub";
        each("[data-stub]", el => el.hidden = !stub);
        const failure = row.import_failure_status;
        if (failure?.failed) {
            find("[data-failed]").textContent = failure.label;
            find("[data-failed]").title = failure.title;
        }
        const review = find("[data-review]");
        review.hidden = !row.review;
        if (row.review) {
            const target = new URL(row.edit, location.href);
            target.searchParams.set("food_review", "1");
            target.hash = "recipe-preview";
            review.href = target.href;
            review.textContent = "Food Review (" + row.review + ")";
            review.dataset.conflict = String(!!row.conflicts);
            review.title = row.alternative_conflicts
                ? row.conflicts + " selected conflicts · " + row.alternative_conflicts + " alternative conflicts"
                : "Review ingredients in Quick Edit";
            review.setAttribute("aria-label", review.textContent + " for " + row.name);
        }
        find("[data-menu-ai]").hidden = !stub && !(row.ai_inferred && row.parent_menu_snapshot_id);
        each("[data-menu-section]", el => {
            el.dataset.menuSection = row.menu_section || "";
            el.hidden = !(stub && row.menu_section);
        });
        find("[data-menu-snapshot-id]").hidden = !row.parent_menu_snapshot_id;
        find("[data-menu-snapshot-id]").dataset.menuSnapshotId = row.parent_menu_snapshot_id || "";
        for (const type of ["actions","book"]) {
            const popup = find('[data-popup="' + type + '"]');
            const trigger = find('[data-menu="' + type + '"]');
            popup.id = (recentTemplate ? "recent-" : "rl-") + type + "-" + number;
            trigger.setAttribute("popovertarget",popup.id);
            trigger.setAttribute("aria-label",(type === "book" ? "Assign cookbook for " : "Actions for ") + row.name);
        }
        find('[data-menu="book"] span').textContent = row.book;
        each("[data-cookbook-id]", el => el.hidden = el.dataset.cookbookId === row.cookbook_id);
        find('[data-popup="book"] strong').hidden = !find('[data-cookbook-id]:not([hidden])');
        bindScale(find(".rl-scale"), row, find("[data-energy]"));
        find("[data-description]").textContent = row.description;
        find("[data-basis]").textContent = row.serving_basis ? "Serving basis · " + row.serving_basis : "";
        details(card,!recentTemplate && expanded.has(row.url));
        each("[data-move]", el => {
            const offset = row.position + Number(el.dataset.move);
            el.disabled = !canMove() || offset < 0 || offset >= rows.length;
            if (!canMove()) el.title = "Choose Manual reorder mode in Recipe Tools";
        });
        each("form", form => {
            form.elements.url.value = row.url;
            form.dataset.confirmMessage = form.dataset.removal === "purge"
                ? "Permanently purge “" + row.name + "” from Current Recipes and every cookbook? This also removes unused shopping-list ingredients and the generated PDF."
                : "Remove “" + row.name + "” from Current Recipes and clear unused shopping-list ingredients? Cookbook entries will be kept.";
        });
        return card;
    }

    const energyNumber = new Intl.NumberFormat("en-US", {maximumSignificantDigits:10});
    function bindEnergy(container, row) {
        const serving = container.querySelector("[data-energy-serving]");
        const total = container.querySelector("[data-energy-total]");
        const single = row.kcal_per_serving;
        const batch = row.kcal_at_base;
        const fmt = energyNumber.format;
        if (Number.isFinite(single)) serving.textContent = fmt(single) + " kcal / serving";
        else if (!Number.isFinite(batch) && row.energy) {
            serving.textContent = row.energy + " · " + (row.serving_basis || "Basis unspecified");
        }
        container.hidden = !serving.textContent && !Number.isFinite(batch);
        return quantity => {
            if (!Number.isFinite(batch)) return;
            const value = batch * quantity;
            const amount = Number.isFinite(value) ? fmt(value) + " kcal total" : "";
            if (total.textContent !== amount) total.textContent = amount;
            const count = row.base_serving_count * quantity;
            total.title = Number.isFinite(single) && count > 0
                ? fmt(count) + (count === 1 ? " serving × " : " servings × ") + fmt(single) + " kcal per serving"
                : fmt(batch) + " kcal × " + fmt(quantity) + (quantity === 1 ? " batch" : " batches");
        };
    }

    function bindScale(control, row, energy) {
        const field = control.querySelector("[data-servings]");
        const scale = control.querySelector("select");
        const reset = control.querySelector("[data-reset-scale]");
        const status = control.querySelector("[data-scale-status]");
        const text = String(row.base_servings ?? "").trim();
        const updateEnergy = bindEnergy(energy, row);
        const base = row.base_serving_count;
        const editable = Number.isFinite(base) && base > 0;
        const current = () => scaleChanges.get(row.url)?.quantity ?? row.quantity;
        const count = quantity => Number(formatRecipeScaledNumber(base * quantity));
        const presets = row.scaling_options.filter(item => !item.custom);
        if (!presets.some(item => item.value === 1)) presets.push({value:1, label:"1x"});
        for (const item of presets) scale.add(new Option(item.label, item.value));
        scale.setAttribute("aria-label","Scale " + row.name);
        reset.setAttribute("aria-label","Reset scale for " + row.name);
        reset.title = editable ? "Reset to " + base + " servings" : "Reset to 1x";
        field.setAttribute("aria-label","Servings for " + row.name);
        field.disabled = !editable;
        if (editable) field.max = String(count(1000));
        field.closest(".rl-stepper").hidden = !editable;
        const fallback = control.querySelector("[data-yield-text]");
        fallback.hidden = editable;
        fallback.textContent = text || "Not set";

        function display(quantity, error = "") {
            updateEnergy(quantity);
            // Keep the full ratio in the option value. Rounding a label such as
            // 1.1667x must never turn 7 servings back into 7.0002 on reload.
            scale.querySelector("[data-custom]")?.remove();
            scale.value = String(quantity);
            if (scale.selectedIndex < 0) {
                const label = Number(quantity.toPrecision(5)) + "x";
                const option = new Option(label, String(quantity), false, true);
                option.dataset.custom = "";
                scale.add(option);
            }
            scale.title = formatRecipeScaleMultiplierLabel(quantity);
            scale.dataset.lastSavedValue = String(row.quantity);
            if (editable && !field.dataset.draft) field.value = count(quantity);
            control.querySelector('[data-step="-1"]').disabled = count(quantity) <= 0.01;
            control.querySelector('[data-step="1"]').disabled = quantity >= 1000;
            reset.disabled = quantity === 1;
            const hint = editable ? (quantity === 1 ? "" : "Original yield · " + base + (base === 1 ? " serving" : " servings"))
                : "Set a single serving count in Edit recipe.";
            status.textContent = error || (scaleChanges.has(row.url) ? "Saving…" : hint);
            status.classList.toggle("is-error", !!error);
        }

        function apply(quantity) {
            delete field.dataset.draft;
            if (!Number.isFinite(quantity) || quantity <= 0 || quantity > 1000) {
                display(current(), "Choose a scale up to 1000x.");
                return;
            }
            if (quantity !== current()) queueScale(row.url, quantity);
            display(quantity);
        }
        function commit() {
            if (!field.dataset.draft) return;
            delete field.dataset.draft;
            if (!field.value || !field.validity.valid) {
                display(current(), "Enter 0.01 to " + count(1000) + " servings.");
                return;
            }
            const target = field.valueAsNumber;
            apply(target === count(current()) ? current() : target / base);
        }
        function step(delta) {
            const from = field.validity.valid && field.value ? field.valueAsNumber : count(current());
            const target = Math.min(count(1000), Math.max(0.01, Number(formatRecipeScaledNumber(from + delta))));
            apply(target / base);
        }
        for (const button of control.querySelectorAll("[data-step]")) {
            const delta = Number(button.dataset.step);
            button.setAttribute("aria-label", (delta > 0 ? "Increase" : "Decrease") + " servings for " + row.name);
            button.onclick = () => step(delta);
        }
        field.oninput = () => {
            field.dataset.draft = "1";
            display(field.value && field.validity.valid ? field.valueAsNumber / base : current());
        };
        field.onblur = commit;
        field.onkeydown = event => {
            if (!["Enter","Escape","ArrowUp","ArrowDown"].includes(event.key)) return;
            event.preventDefault();
            event.stopPropagation();
            if (event.key === "Enter") commit();
            else if (event.key === "Escape") {
                delete field.dataset.draft;
                display(current());
            } else step(event.key === "ArrowUp" ? 1 : -1);
        };
        scale.onchange = () => apply(Number(scale.value));
        reset.onclick = () => apply(1);
        control.addEventListener("scaleupdated", event => {
            if (!field.dataset.draft) display(current(), event.detail);
        });
        display(current());
    }

    function syncQuantity(url, quantity, error = "") {
        for (const [map, container] of [[byUrl,grid], [recentByUrl,recentGrid]]) {
            const row = map.get(url);
            if (!row) continue;
            row.quantity = quantity;
            const card = [...container.children].find(el => el.dataset.recipeUrl === url);
            card?.querySelector(".rl-scale").dispatchEvent(new CustomEvent("scaleupdated", {detail:error}));
        }
    }

    function queueScale(url, quantity) {
        const pending = scaleChanges.get(url);
        if (pending) {
            pending.quantity = quantity;
            return;
        }
        const change = {quantity};
        scaleChanges.set(url, change);
        change.promise = saveScale(url, change);
    }

    async function saveScale(url, change) {
        // Serialize writes per recipe, coalescing clicks while a request is in flight.
        let saved = (byUrl.get(url) || recentByUrl.get(url)).quantity, error = "";
        while (saved !== change.quantity) {
            const requested = change.quantity;
            try {
                const data = await postRecipeQuantity(url, requested, "recipe_library");
                saved = requested;
                syncRecipeQuantityInputs(url, saved);
                updateRecipeQuantityDisplays(url, saved, data);
            } catch {
                if (requested !== change.quantity) continue;
                error = "Couldn’t save. Restored the previous scale.";
                break;
            }
        }
        scaleChanges.delete(url);
        syncQuantity(url, saved, error);
        clearTimeout(refreshQuantities);
        refreshQuantities = setTimeout(() => {
            refreshStoreMarkup({quantityOnly:true,cacheBust:true})
                .catch(err => console.warn("Unable to refresh shopping quantities.", err));
        }, 300);
        return !error;
    }

    function pendingScale(url) {
        return scaleChanges.get(url)?.promise;
    }

    function details(card, open) {
        card.classList.toggle("expanded",open);
        card.querySelector(".rl-details").hidden = !open;
        card.querySelector('[data-action="details"]').setAttribute("aria-expanded",String(open));
    }

    function change(event) {
        const el = event.target;
        if (el.matches("[data-recipe-batch-select]")) {
            if (el.checked) selected.add(el.dataset.recipeUrl);
            else selected.delete(el.dataset.recipeUrl);
            syncSelection();
        } else if (el.matches("[data-display]")) {
            pageSize = sizes.includes(Number(el.value)) ? Number(el.value) : 0;
            safeStorageSet(localStorage, displayKey, String(pageSize || "all"));
            page = 0;
            render();
        } else if (el.matches("[data-order]")) {
            order = el.value;
            reordering = false;
            page = 0;
            render();
        } else if (el.closest("#recipeBrowseFilters")) filter(el.name,el.value);
    }

    function click(event) {
        const el = event.target.closest("button, a");
        if (!el) return;
        const d = el.dataset;
        const card = el.closest(".rl-card");
        const recent = event.currentTarget === home;
        const row = (recent ? recentByUrl : byUrl).get(card?.dataset.recipeUrl);
        const menu = el.closest("[popover]");
        if (menu?.matches(":popover-open")) menu.hidePopover();
        if (d.star) return rate(row,Number(d.star));
        if (d.move) return move(row,row.position + Number(d.move));
        if (d.remove) return filter(d.remove,"");
        if (d.recipeTab) return filter("favorites",d.recipeTab === "favorites");
        if (d.view) {
            reordering = false;
            view = d.view;
            safeStorageSet(localStorage,viewKey,view);
            controls();
            return;
        }
        if (d.quick || d.ingredient) {
            filters = {};
            order = "manual";
            if (d.ingredient) filters.ingredient = d.ingredient;
            else if (d.quick === "review") filters.reviewStatus = "any";
            else if (d.quick === "added") order = "added";
            else if (d.quick === "unclassified") filters.book = "Unclassified";
            else if (["favorites","assigned"].includes(d.quick)) filters[d.quick] = true;
            else if (["pdf","image"].includes(d.quick)) filters.missing = d.quick;
            else filters.origin = d.quick;
            page = 0;
            reordering = false;
            render();
            get(".rl-toolbar").scrollIntoView({block:"nearest"});
            return;
        }
        switch (d.action) {
            case "filters": {
                const panel = get("#recipeBrowseFilters");
                panel.hidden = !panel.hidden;
                el.setAttribute("aria-expanded",String(!panel.hidden));
                if (!panel.hidden) panel.querySelector("select").focus();
                return;
            }
            case "photo": return openRecipeImageLightbox(card.querySelector("img"));
            case "discover": return openRecipeDiscovery(get("[name=query]").value);
            case "reset": filters = {}; page = 0; break;
            case "select":
            case "cancel":
                selecting = !selecting;
                if (!selecting) selected.clear();
                reordering = false;
                controls();
                return syncSelection();
            case "top":
                scroller.scrollTop = 0;
                get("[name=query]").focus({preventScroll:true});
                return;
            case "matches":
            case "visible": {
                if (!pageSize && d.action === "visible") updateRange();
                const scope = d.action === "matches" ? matching : pageSize ? visible : visible.slice(first,last);
                for (const item of scope) selected.add(item.url);
                return syncSelection();
            }
            case "clear-selection": selected.clear(); return syncSelection();
            case "review-selection":
                return window.ingredientAssessments.selected([...selected])
                    .then(message => showRecipeQuantityUpdatedMessage("", "", "", message))
                    .catch(error => window.alert(error.message));
            case "details":
                if (recent) return details(card,!card.classList.contains("expanded"));
                if (expanded.has(row.url)) expanded.delete(row.url);
                else expanded.add(row.url);
                return details(card,expanded.has(row.url));
            case "assign": return card.querySelector('[data-menu="book"]').click();
            case "expand":
            case "collapse":
                expanded = new Set(d.action === "expand" ? byUrl.keys() : []);
                for (const item of all(".rl-card")) details(item,d.action === "expand");
                return;
            case "reorder":
                if (!reordering) {
                    filters = {};
                    order = "manual";
                    if (!selected.size) selecting = false;
                }
                reordering = !reordering;
                break;
            case "previous":
            case "next":
                page += d.action === "next" ? 1 : -1;
                render();
                get(".rl-toolbar").scrollIntoView({block:"start"});
                get(".rl-card h3 a")?.focus({preventScroll:true});
                return;
            case "purge": return purge();
            default: return;
        }
        render();
    }

    // Native popovers provide Escape, outside-click dismissal and top-layer placement.
    function positionMenu(event) {
        const menu = event.target;
        if (event.newState !== "open" || !menu.matches(".rl-menu")) return;
        const trigger = event.source || event.currentTarget.querySelector('[popovertarget="' + menu.id + '"]') || document.activeElement;
        const rect = trigger.getBoundingClientRect();
        const below = innerHeight - rect.bottom - 12;
        const above = rect.top - 12;
        const up = below < Math.min(410,above);
        menu.style.maxHeight = Math.max(100,up ? above : below) + "px";
        menu.style.top = up ? "auto" : rect.bottom + 4 + "px";
        menu.style.bottom = up ? innerHeight - rect.top + 4 + "px" : "auto";
        const width = window.visualViewport?.width || document.documentElement.clientWidth;
        menu.style.width = Math.min(304,width - 16) + "px";
        menu.style.left = Math.max(8,Math.min(width - 312,rect.right - 304)) + "px";
        if (trigger.matches(":focus-visible")) requestAnimationFrame(() => menu.querySelector("button:not(:disabled),a")?.focus());
    }

    function menuKeys(event) {
        const menu = event.target.closest(".rl-menu");
        if (!menu || !["ArrowDown","ArrowUp"].includes(event.key)) return;
        const items = [...menu.querySelectorAll("button:enabled, a, summary, input")].filter(el => el.getClientRects().length);
        event.preventDefault();
        items[(items.indexOf(event.target) + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
    }

    function canMove() {
        return !pendingOrder && order === "manual" && !Object.keys(filters).length;
    }

    async function move(row, target) {
        if (!canMove() || !row || target < 0 || target >= rows.length || row.position === target) return;
        const next = rows.slice();
        next.splice(row.position,1);
        next.splice(target,0,row);
        pendingOrder = true;
        try {
            await postRecipeUrlOrder(next.map(item => item.url));
            if (byUrl.get(row.url) === row) {
                rows = next;
                rows.forEach((item,i) => item.position = i);
                renderRecent(rows);
                page = pageFor(target);
            }
            await refreshLazySection("recipe-view",{cacheBust:true});
        } catch (error) {
            alert(error.message || "Unable to save recipe order.");
        } finally {
            pendingOrder = false;
            render(row.url);
            all(".rl-card").find(card => card.dataset.recipeUrl === row.url)?.querySelector("h3 a").focus();
        }
    }

    function updateStars(card, row) {
        for (const el of card.querySelectorAll("[data-star]")) {
            const n = Number(el.dataset.star);
            el.classList.toggle("filled",n <= row.rating);
            el.setAttribute("aria-pressed",String(n === row.rating));
            el.disabled = pendingRating.has(row.url);
            el.title = n === row.rating ? "Clear rating" : "Rate " + n + " out of 5";
        }
    }

    async function rate(row, value) {
        if (pendingRating.has(row.url)) return;
        pendingRating.add(row.url);
        const expected = row.rating;
        const rating = value === expected ? 0 : value;
        try {
            const response = await fetch("/api/recipe_preview/rating", {
                method:"POST", headers:{"Content-Type":"application/json","X-Requested-With":"fetch"},
                body:JSON.stringify({url:row.url,expected,rating})
            });
            const data = await response.json();
            if (Number.isInteger(data.rating)) {
                for (const map of [byUrl,recentByUrl]) {
                    if (map.has(row.url)) map.get(row.url).rating = data.rating;
                }
            }
            if (!response.ok || !data.ok) throw new Error(data.error || "Could not save rating.");
        } catch (error) {
            alert(error.message || "Could not save rating.");
        } finally {
            pendingRating.delete(row.url);
            const recent = recentByUrl.get(row.url);
            if (recent) updateStars(recentGrid.children[recent.position], recent);
            const current = byUrl.get(row.url);
            if (current && (order === "rating" || filters.rating)) {
                render(row.url);
                if (!tab.hidden) {
                    all(".rl-card").find(card => card.dataset.recipeUrl === row.url)
                        ?.querySelector('[data-star="' + value + '"]').focus({preventScroll:true});
                }
            } else if (current) {
                const card = grid.children[visible.indexOf(current)];
                if (card) updateStars(card, current);
            }
        }
    }

    function selectionWarning() {
        const outside = selected.size - visible.filter(row => selected.has(row.url)).length;
        return outside ? " Includes " + outside + (pageSize ? " outside the current page." : " outside the current results.") : "";
    }

    async function purge() {
        const urls = batch({selectedOnly:true});
        if (!urls.length || purging || !confirm("Permanently purge " + urls.length +
            " selected recipe(s) from Current Recipes and every cookbook?" + selectionWarning() +
            " This also removes generated PDFs and unused shopping-list ingredients. This cannot be undone.")) return;
        purging = true;
        syncSelection();
        const warnings = [];
        let completed = 0;
        try {
            const endpoint = get('[data-action="purge"]').dataset.endpoint;
            for (const url of urls) {
                const response = await fetch(endpoint,{
                    method:"POST",headers:{"Content-Type":"application/json","X-Requested-With":"fetch"},
                    body:JSON.stringify({url})
                });
                const result = await response.json();
                if (!response.ok || !result.ok) throw new Error(result.error || "Unable to purge recipe.");
                completed++;
                selected.delete(url);
                warnings.push(...(result.warnings || []));
                get(".rl-bulk strong").textContent = "Purged " + completed + " of " + urls.length;
            }
        } catch (error) {
            warnings.push("Stopped after " + completed + " of " + urls.length + ". " + error.message);
        } finally {
            purging = false;
            if (warnings.length) alert(warnings.join("\n"));
            location.reload();
        }
    }

    function syncFavorite(url, favorite) {
        if (recentByUrl.has(url)) recentByUrl.get(url).favorite = favorite;
        const row = byUrl.get(url);
        if (!row || row.favorite === favorite) return;
        row.favorite = favorite;
        all('[data-total="favorites"]').forEach(el => el.textContent = rows.filter(r => r.favorite).length);
        if (filters.favorites) render();
    }

    function reveal(url) {
        const row = byUrl.get(url);
        if (!row) return;
        if (!matching.includes(row)) {
            filters = {};
            order = "manual";
            page = pageFor(row.position);
        } else page = pageFor(matching.indexOf(row));
        render(url);
    }

    function invalidate() {
        if (!root) return;
        if (!tab.hidden) refreshLazySection("current-recipes",{cacheBust:true});
        else root.dataset.lazyLoaded = "";
    }

    if (window.BroadcastChannel) {
        const channel = new BroadcastChannel("pantry-food-rules");
        channel.onmessage = invalidate;
    }
    window.addEventListener('pantry-food-rules', invalidate);
    window.addEventListener('storage', event => {
        if (event.key === 'ingredient-master-data-version') invalidate();
    });
    window.addEventListener("pageshow", event => {
        if (!event.persisted || !root) return;
        safeStorageSet(sessionStorage,sessionKey,"");
        invalidate();
    });
    function returnToCard(url) {
        if (!root) return;
        const card = all(".rl-card").find(el => el.dataset.recipeUrl === url);
        card?.querySelector("h3 a").focus({preventScroll:true});
    }
    if (recentGrid) {
        const index = home.querySelector("[data-recent-index]");
        bindCardActions(home);
        renderRecent(JSON.parse(index.textContent));
        index.remove();
    }
    return {mount,batch,syncFavorite,reveal,selectionWarning,invalidate,remember,returnToCard,syncQuantity,pendingScale};
})();
