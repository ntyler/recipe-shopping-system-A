// One selection per open cookbook. Cards in both presentations can share a key.
function cookbookRecipeSelection(detail, membership, destinations, moved) {
    "use strict";
    const ui = window.RecipeSelection;
    const page = detail.closest("#cookbooksPage");
    const scroller = page.closest("[data-app-content]");
    const select = detail.querySelector(".cb-select");
    const menu = detail.querySelector(".cb-menu");
    const bar = detail.querySelector(".rl-bulk");
    const summary = bar.querySelector("strong");
    const more = bar.querySelector(".rl-more");
    const options = bar.querySelector("[popover]");
    const review = page.querySelector("#cookbookCart .rl-review");
    const warning = document.createElement("span");
    warning.setAttribute("role", "alert");
    warning.hidden = true;
    bar.append(warning);
    ui.bindMenus(bar);

    const key = row => row.selection_key || row.url;
    const eligible = row => row.saved_recipe && row.url;
    const links = "a[data-recipe-url]";
    const cards = new Map();
    let source, chosen, pending, activeReview, expired = false;
    let matches = [], visible = [], loading = false;
    let shown = new Set(), all = [];
    const active = () => !!source && !expired && !page.hidden && !detail.hidden;

    function syncCard(card, row) {
        ui.syncCard(card, row, chosen, links);
    }

    function add(card, row) {
        if (!eligible(row)) return;
        const id = key(row);
        card.dataset.selectableUrl = id;
        const label = document.createElement("label");
        label.className = "rl-select";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.dataset.recipeBatchSelect = "";
        box.setAttribute("aria-label", "Select " + row.name);
        label.append(box);
        card.append(label);
        if (!cards.has(id)) cards.set(id, {row, nodes:[]});
        cards.get(id).nodes.push(card);
        syncCard(card, row);
    }

    function actions() {
        if (!chosen) return;
        ui.syncBulkButtons(bar, [...chosen.values()].map(row => membership.status(row.url)), !!pending);
        options.querySelector('[data-action="visible"]').disabled = !shown.size;
        options.querySelector('[data-action="matches"]').disabled = loading || !all.length;
        options.querySelector('[data-action="clear-selection"]').disabled = !chosen.size;
    }

    function update() {
        select.disabled = expired || (!chosen && !all.length);
        select.setAttribute("aria-pressed", String(!!chosen));
        detail.classList.toggle("is-selecting", !!chosen);
        bar.hidden = !chosen;
        if (!chosen) return;
        summary.textContent = chosen.size + " selected";
        const outside = [...chosen.keys()].filter(id => !shown.has(id)).length;
        if (outside) {
            const note = document.createElement("small");
            note.textContent = outside + " outside current view";
            summary.append(" ", note);
        }
        actions();
    }

    function view() {
        const inMenu = !menu.hidden;
        all = inMenu ? [...menu.querySelectorAll("[data-selectable-url]")].map(card =>
            cards.get(card.dataset.selectableUrl).row) : matches;
        shown = new Set(inMenu ? [...menu.querySelectorAll("details[open] [data-selectable-url]")].map(card =>
            card.dataset.selectableUrl) : visible.map(key));
        update();
    }

    function changed(only) {
        pending?.abort();
        pending = null;
        warning.hidden = true;
        const targets = only ? [cards.get(only)] : cards.values();
        for (const {row, nodes} of targets) for (const card of nodes) syncCard(card, row);
        update();
    }

    function cancel(restore = true) {
        cancelPress();
        if (!chosen) return;
        if (options.matches(":popover-open")) options.hidePopover();
        const focus = bar.contains(document.activeElement) || document.activeElement?.matches("[data-recipe-batch-select]");
        // At the end of a long collection, removing a sticky bar can clamp scrollTop.
        if (restore && active()) {
            const remaining = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
            if (remaining < bar.offsetHeight + 24)
                detail.style.minHeight = Math.ceil(detail.offsetHeight - remaining) + "px";
        }
        chosen = null;
        changed();
        if (restore && focus) select.focus({preventScroll:true});
    }

    function toggle(card, checked) {
        if (!chosen || !active()) return;
        const id = card.dataset.selectableUrl;
        if (checked ?? !chosen.has(id)) chosen.set(id, cards.get(id).row);
        else chosen.delete(id);
        changed(id);
    }

    const cancelPress = ui.bind(detail, {
        cards:"[data-selectable-url]", links,
        enabled:() => active() && !chosen,
        active:() => active() && !!chosen,
        start(card) {
            const id = card.dataset.selectableUrl;
            chosen = new Map([[id, cards.get(id).row]]);
            changed();
        },
        toggle, cancel
    });
    select.onclick = () => {
        if (!active()) return;
        if (chosen) return cancel();
        chosen = new Map();
        changed();
    };
    detail.addEventListener("change", event => {
        if (!event.target.matches("[data-recipe-batch-select]")) return;
        event.stopPropagation();
        toggle(event.target.closest("[data-selectable-url]"), event.target.checked);
    });

    async function openReview(action) {
        if (!chosen?.size || pending || !active()) return;
        const task = pending = new AbortController();
        const snapshot = chosen;
        const book = source;
        actions();
        try {
            const recipes = await membership.verify([...chosen.values()], book.id, task.signal);
            if (!recipes || task.signal.aborted || !active()) return;
            const books = action === "move-selection" && await destinations(task.signal);
            if (task.signal.aborted || !active() || ui.overlayOpen()) return;
            const finish = () => { if (chosen === snapshot) cancel(); };
            if (action === "plan") {
                window.openLibraryMealPlan(recipes, {clearSelection:finish});
            } else if (action === "move-selection") {
                ui.moveToCookbook(review, books, recipes, () => {
                    if (chosen !== snapshot) return;
                    finish();
                    return moved();
                }, book);
            } else {
                window.RecipeMembership.openCart(review, recipes, action, {onSaved() {
                    finish();
                    window.dispatchEvent(new Event("recipe-cart-changed"));
                }});
            }
            const dialog = action === "plan" ? document.getElementById("libraryMealPlan") : review;
            if (dialog?.open) {
                activeReview = dialog;
                dialog.addEventListener("close", () => {
                    if (activeReview === dialog && !dialog.open) activeReview = null;
                }, {once:true});
            }
        } catch (error) {
            if (task.signal.aborted) return;
            warning.textContent = error.message || "Could not review these recipes. Try again.";
            warning.hidden = false;
        } finally {
            if (pending === task) {
                pending = null;
                actions();
            }
        }
    }

    bar.onclick = event => {
        const button = event.target.closest("button");
        if (!chosen || !button || button === more || button.disabled) return;
        if (options.contains(button)) {
            options.hidePopover();
            more.focus({preventScroll:true});
        }
        const action = button.dataset.action || button.dataset.cart;
        if (action === "cancel") return cancel();
        if (action === "clear-selection") chosen.clear();
        else if (action === "matches" || action === "visible") {
            for (const row of all) if (action === "matches" || shown.has(key(row))) chosen.set(key(row), row);
        } else {
            warning.hidden = true;
            return void openReview(action);
        }
        changed();
    };

    function leave() {
        // Back navigation can change cookbooks while a bulk review is still open.
        if (activeReview?.open) {
            activeReview.close();
            if (activeReview !== review) activeReview.remove();
        }
        activeReview = null;
        cancel(false);
        detail.style.minHeight = "";
    }
    new MutationObserver(() => { if (page.hidden) leave(); }).observe(page, {attributeFilter:["hidden"]});
    window.addEventListener("pagehide", leave);
    return {
        add, view, leave,
        enter(book) {
            if (source?.id !== book?.id) leave();
            source = book;
            cards.clear();
            matches = visible = all = [];
            shown.clear();
        },
        results(rows, pageRows, partial) {
            detail.style.minHeight = "";
            loading = partial;
            matches = rows.filter(eligible);
            visible = pageRows.filter(eligible);
            view();
        },
        status(changedAccount) {
            if (changedAccount) {
                expired = true;
                leave();
                select.disabled = true;
            } else actions();
        }
    };
}
