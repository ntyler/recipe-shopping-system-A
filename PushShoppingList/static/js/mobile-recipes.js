function createMobileRecipeBrowser(root, cookbook) {
    "use strict";
    const page = root.closest("[data-app-page-workspace]");
    const scroller = page.closest("[data-app-content]");
    const find = selector => root.querySelector(selector);
    const results = find(".mr-results");
    const message = find(".mr-message");
    const sheet = find("dialog");
    const form = sheet.querySelector("form");
    const chips = find(".mr-chips");
    const key = "recipe-browser:" + recipeFavoriteSyncScope() + ":book:" + cookbook.id;
    const filterFields = ["query", "book", "category", "cuisine", "profiles", "rating", "minutes", "calories"];
    const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
    const byUrl = new Map();
    let records = [];
    let loading = false;
    let state = {};
    try {
        state = JSON.parse(safeStorageGet(sessionStorage, key) || "{}") || {};
    } catch {
        safeStorageRemove(sessionStorage, key);
    }
    let order = state.order || "original";
    let favorites = state.favorites === true;
    let filters = state.filters || {};
    let restore = state.scroll || 0;
    let anchor = state.anchor;
    let list = safeStorageGet(localStorage, key + ":view") === "list";
    const collection = cookbookCollection(results, "cookbooks:" + recipeFavoriteSyncScope() + ":recipes",
        makeCard, () => { restore = scroller.scrollTop = 0; save(); render(); }, key);
    collection.display(find(".mr-sort"), () => sheet.close());

    function save(scroll = 0, link = null) {
        anchor = link && {url: link.dataset.recipeUrl, top: link.getBoundingClientRect().top};
        safeStorageSet(sessionStorage, key, JSON.stringify({order, favorites, filters, scroll, anchor}));
    }

    function setView() {
        root.classList.toggle("mr-list", list);
        const view = find("[data-mr-view]");
        view.title = list ? "Switch to grid view" : "Switch to list view";
        view.setAttribute("aria-label", view.title);
        for (const image of results.querySelectorAll("img")) image.sizes = imageSize();
    }

    function imageSize() {
        return list ? "100px" : "(max-width: 599px) 46vw, (max-width: 899px) 31vw, 23vw";
    }

    function makeCard(row) {
        const card = find("[data-mr-card]").content.firstElementChild.cloneNode(true);
        const get = selector => card.querySelector(selector);
        const link = get(".mr-open");
        link.dataset.recipeUrl = row.url;
        link.href = recipeEditPageUrl(row.url);
        link.title = row.name;
        get("h3").textContent = row.name;
        const heart = get(".mr-heart");
        heart.dataset.recipeUrl = row.url;
        heart.dataset.recipeName = row.name;
        setRecipeFavoriteButtonState(heart, row.favorite);
        get(".mr-more").setAttribute("aria-label", "Actions for " + row.name);
        get(".mr-more").onclick = () => cookbook.actions(row);
        if (row.image) {
            get(".mr-photo").append(cookbookImage(row, imageSize()));
            if (row.aiImage) {
                const badge = document.createElement("small");
                badge.className = "ia-ai-image";
                badge.textContent = "AI image";
                get(".mr-photo").append(badge);
            }
        }
        const stars = get(".mr-rating");
        stars.setAttribute("aria-label", row.rating ? row.rating + " out of 5 stars" : "Unrated");
        stars.firstElementChild.textContent = "★".repeat(row.rating);
        stars.lastElementChild.textContent = "☆".repeat(5 - row.rating);
        get(".mr-time").hidden = !row.time;
        get(".mr-time span").textContent = row.time;
        get(".mr-energy").textContent = row.energy;
        get(".mr-energy").hidden = !row.energy;
        get(".mr-category").hidden = !row.category;
        get(".mr-category").textContent = row.category;
        get(".mr-book").hidden = !row.book && !row.inferred;
        if (row.inferred) get(".mr-book").classList.add("cb-inferred");
        get(".mr-book span").textContent = row.inferred ? "AI inferred" : row.book;
        cookbook.addActions(card, row);
        return card;
    }

    function searchText(value) {
        return value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/\s+/g, " ").trim();
    }

    function matches(row, criteria, onlyFavorites) {
        return (!onlyFavorites || row.favorite) &&
            (!criteria.query || recipeSearchMatches(row.search, criteria.query)) &&
            (!criteria.book || row.book === criteria.book) &&
            (!criteria.category || row.category === criteria.category) &&
            (!criteria.cuisine || row.cuisine === criteria.cuisine) &&
            (!criteria.profiles || row.profiles.includes(criteria.profiles)) &&
            (!criteria.rating || row.rating >= Number(criteria.rating)) &&
            (!criteria.minutes || (row.minutes != null && row.minutes <= Number(criteria.minutes))) &&
            (!criteria.calories || (row.calories != null && row.calories <= Number(criteria.calories)));
    }

    function compare(a, b) {
        if (order === "asc" || order === "desc") {
            return collator.compare(a.name, b.name) * (order === "asc" ? 1 : -1);
        }
        if (order === "original") return 0;
        if (a[order] == null || b[order] == null) return Number(a[order] == null) - Number(b[order] == null);
        return (a[order] - b[order]) * (order === "minutes" || order === "calories" ? 1 : -1);
    }

    function showMessage(text, action, callback) {
        message.hidden = !text;
        message.querySelector("strong").textContent = text;
        const button = message.querySelector("button");
        button.hidden = !action;
        button.textContent = action || "";
        button.onclick = callback || null;
    }

    function updateToolbar() {
        for (const tab of root.querySelectorAll("[data-mr-tab]")) {
            tab.setAttribute("aria-pressed", String(favorites === (tab.dataset.mrTab === "favorites")));
        }
        const active = Object.keys(filters);
        const badge = find("[data-mr-badge]");
        badge.hidden = active.length === 0;
        badge.textContent = active.length;
        const filterButton = find('[data-mr-panel="filters"]');
        filterButton.setAttribute("aria-label", "Filter recipes" + (active.length ? ", " + active.length + " active" : ""));
        const sortButton = find('[data-mr-panel="sort"]');
        sortButton.classList.toggle("mr-selected", order !== "original");
        for (const option of sheet.querySelectorAll("[data-mr-order]")) {
            const current = option.dataset.mrOrder === order;
            option.setAttribute("aria-pressed", String(current));
            if (current) {
                sortButton.title = "Sort recipes by " + option.textContent.trim();
                sortButton.setAttribute("aria-label", sortButton.title);
            }
        }
        chips.replaceChildren();
        active.forEach(field => {
            const control = form.elements[field];
            control.value = filters[field];
            const label = field === "query" ? filters.query : control.selectedOptions[0]?.textContent;
            const chip = document.createElement("button");
            chip.type = "button";
            chip.textContent = label + " ×";
            chip.setAttribute("aria-label", "Remove " + label + " filter");
            chip.onclick = () => {
                delete filters[field];
                render(true);
                filterButton.focus({preventScroll: true});
            };
            chips.append(chip);
        });
    }

    function render(resetScroll = false) {
        // Keep the same nodes and decoded images when only the filter changes.
        const criteria = {...filters, query: searchText(filters.query || "")};
        const visible = records.filter(row => matches(row, criteria, favorites));
        if (order !== "original") visible.sort(compare);
        const pageRows = collection.render(visible, resetScroll, loading, loading || resetScroll || !anchor ? null : restoreCard);
        cookbook.results(visible, pageRows || [], loading);
        if (!loading) cookbook.updateCount(visible.length);
        updateToolbar();
        if (loading) {
            showMessage("");
        } else if (!records.length) {
            showMessage("This cookbook is empty.", "Add recipes", cookbook.add);
        } else if (!visible.length) {
            const noFavorites = favorites && !records.some(row => row.favorite);
            showMessage(noFavorites ? "No favorites yet. Tap a heart to save a recipe." : "No matching recipes",
                noFavorites ? "Show all recipes" : "Clear filters", () => {
                    filters = {};
                    favorites = false;
                    render(true);
                });
        } else {
            showMessage("");
        }
        if (resetScroll) {
            scroller.scrollTop = 0;
            restore = 0;
            save();
        }
    }

    function setCards(cards, partial = false) {
        loading = partial;
        records = cards;
        byUrl.clear();
        records.forEach(row => {
            byUrl.set(row.url, row);
            if (row.search !== undefined) return;
            row.search = recipeSearchIndex(row);
            row.added = Date.parse(row.added) || null;
            row.updated = Date.parse(row.updated) || null;
        });
        if (partial && (order !== "original" || favorites || Object.keys(filters).length)) return;
        if (!partial) {
            prepareOptions();
            if (sheet.open) updateCount();
        }
        render();
    }

    function prepareOptions() {
        const drafting = sheet.open ? draftFilters() : null;
        for (const field of ["book", "category", "cuisine", "profiles"]) {
            const options = [...new Set(records.flatMap(row => row[field]).filter(Boolean))].sort(collator.compare);
            const select = form.elements[field];
            select.closest("label").hidden = options.length === 0;
            select.replaceChildren(new Option("All", ""), ...options.map(value => new Option(value, value)));
            if (drafting?.[field]) select.value = drafting[field];
        }
        for (const field of ["rating", "minutes", "calories"]) {
            form.elements[field].closest("label").hidden = !records.some(row => row[field] != null && row[field] > 0);
        }
        for (const field of Object.keys(filters)) {
            const control = form.elements[field];
            if (!filterFields.includes(field) || control.closest("label").hidden ||
                (control.options && ![...control.options].some(o => o.value === filters[field]))) delete filters[field];
        }
        const sorts = [...sheet.querySelectorAll("[data-mr-order]")];
        for (const option of sorts) {
            const field = option.dataset.mrOrder;
            option.hidden = !["original", "asc", "desc"].includes(field) && !records.some(row => row[field] > 0);
        }
        if (!sorts.some(o => !o.hidden && o.dataset.mrOrder === order)) order = "original";
    }

    // Placeholder and real row heights can differ, particularly on narrow screens.
    // Once the cards are mounted, align the link that opened the recipe editor.
    function restoreCard() {
        if (!anchor || page.hidden || root.closest("[hidden]")) return;
        const link = byUrl.get(anchor.url)?.node?.querySelector(".mr-open");
        if (!results.contains(link)) return;
        scroller.scrollTop += link.getBoundingClientRect().top - anchor.top;
        restore = scroller.scrollTop;
        anchor = null;
    }
    function open() {
        if (page.hidden || page.classList.contains("rp-mode") || root.closest("[hidden]")) return;
        if (restore > 0) scroller.scrollTop = restore;
        if (!loading && !results.querySelector(".cb-slot")) restoreCard();
    }

    function syncFavorite(url, value) {
        const row = byUrl.get(url);
        if (!row || row.favorite === value) return;
        row.favorite = value;
        if (row.node) setRecipeFavoriteButtonState(row.node.querySelector(".mr-heart"), value);
        if (favorites) render();
    }

    function draftFilters() {
        return Object.fromEntries(filterFields.map(field => [field, form.elements[field].value.trim()])
            .filter(([, value]) => value));
    }

    function showSheet(panel) {
        const sorting = panel === "sort";
        sheet.querySelector("h3").textContent = sorting ? "Sort recipes" : "Filter recipes";
        find(".mr-fields").hidden = sorting;
        find("footer").hidden = sorting;
        find(".mr-sort").hidden = !sorting;
        for (const field of filterFields) form.elements[field].value = filters[field] || "";
        form.elements.favorites.checked = favorites;
        updateCount();
        sheet.showModal();
        if (sorting) sheet.querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
    }

    form.addEventListener("submit", event => {
        event.preventDefault();
        filters = draftFilters();
        favorites = form.elements.favorites.checked;
        sheet.close();
        render(true);
    });
    let countTimer;
    function updateCount() {
        if (loading) {
            find("[data-local-count]").textContent = "Searching all recipes…";
            return;
        }
        const criteria = draftFilters();
        const count = records.filter(row => matches(row, criteria, form.elements.favorites.checked)).length;
        find("[data-local-count]").textContent = count + (count === 1 ? " match" : " matches");
    }
    form.addEventListener("input", () => {
        clearTimeout(countTimer);
        countTimer = setTimeout(updateCount, 180);
    });
    find("[data-mr-clear]").onclick = () => { form.reset(); updateCount(); };
    find("[data-mr-close]").onclick = () => sheet.close();
    for (const button of root.querySelectorAll("[data-mr-panel]")) {
        button.onclick = () => showSheet(button.dataset.mrPanel);
    }
    for (const option of root.querySelectorAll("[data-mr-order]")) {
        option.onclick = () => {
            order = option.dataset.mrOrder;
            sheet.close();
            render(true);
        };
    }
    for (const tab of root.querySelectorAll("[data-mr-tab]")) {
        tab.onclick = () => {
            favorites = tab.dataset.mrTab === "favorites";
            render(true);
        };
    }
    find("[data-mr-view]").onclick = () => {
        list = !list;
        safeStorageSet(localStorage, key + ":view", list ? "list" : "grid");
        setView();
    };
    results.addEventListener("click", event => {
        const heart = event.target.closest(".mr-heart");
        if (heart) return toggleRecipeFavorite(heart, event);
        const link = event.target.closest(".mr-open");
        if (!link) return;
        if (shouldLetRecipeEditorLinkNavigate(event)) return;
        restore = scroller.scrollTop;
        save(restore, link);
        rememberRecipeEditPageReturnState(link);
    });

    setView();
    return {syncFavorite, setCards, open, destroy:collection.destroy, remember() { restore = scroller.scrollTop; save(restore); }};
}
