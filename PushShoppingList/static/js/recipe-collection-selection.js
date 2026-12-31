// Shared selection for cookbooks, menus and full search results.
window.RecipeCollectionSelection = function(detail, membership, config) {
    "use strict";
    const {page = detail, select, review, links, destinations = loadDestinations, moved, resolve} = config;

    async function loadDestinations(signal) {
        const response = await fetch("/sections/cookbooks?view=destinations", {signal,cache:"no-store"});
        if (!response.ok || response.redirected) throw Error("Could not load cookbooks. Try again.");
        return (await response.json()).books;
    }
    const ui = window.RecipeSelection;
    const scroller = page.closest("[data-app-content]");
    const bar = detail.querySelector(".rl-bulk");
    const summary = bar.querySelector("strong");
    const reviewSelection = bar.querySelector('[data-action="review-selection"]');
    const more = bar.querySelector(".rl-more");
    const options = bar.querySelector("[popover]");
    const warning = document.createElement("span");
    warning.setAttribute("role", "alert");
    warning.hidden = true;
    bar.append(warning);
    ui.bindMenus(bar);

    const key = row => row.selection_key || row.url;
    const eligible = row => row.saved_recipe && row.url;
    // Unchecked links can be verified on demand. Never offer a known stub.
    const available = row => !resolve || membership.status(row.url) !== null;
    const cards = new Map();
    let source, chosen, pending, activeReview, expired = false;
    let loading = false;
    let shown = new Set(), all = [];
    const active = () => !!source && !expired && !page.hidden && !detail.hidden;

    function syncCard(card, row) {
        if (links) ui.syncCard(card, row, chosen, links);
        else card.querySelector("[data-recipe-batch-select]").checked = chosen?.has(key(row)) ?? false;
    }

    function add(card, row) {
        if (!eligible(row) || card.hasAttribute("data-selectable-url")) return;
        const id = key(row);
        card.dataset.selectableUrl = id;
        const label = document.createElement("label");
        label.className = "rl-select";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.dataset.recipeBatchSelect = "";
        box.setAttribute("aria-label", "Select " + row.name);
        box.onkeydown = event => {
            if (event.key === "Enter") {
                event.preventDefault();
                if (!event.repeat) box.click();
            }
        };
        label.append(box);
        card.append(label);
        if (!cards.has(id)) cards.set(id, {row, nodes:[]});
        cards.get(id).nodes.push(card);
        syncCard(card, row);
    }

    function unavailable(url) {
        const entry = cards.get(url);
        if (!entry || chosen?.has(url)) return;
        for (const card of entry.nodes) {
            delete card.dataset.selectableUrl;
            card.querySelector(".rl-select")?.remove();
        }
        cards.delete(url);
    }

    function actions() {
        if (!chosen) return;
        // An unchanged count can still have a pending "select all matches" request.
        if (reviewSelection) reviewSelection.disabled = !!pending;
        ui.syncBulkButtons(bar, [...chosen.values()].map(row => membership.status(row.url)), !!pending);
        options.querySelector('[data-action="visible"]').disabled = !!pending || !shown.size ||
            (resolve && !all.some(row => shown.has(key(row)) && available(row)));
        options.querySelector('[data-action="matches"]').disabled = !!pending || loading || !all.some(available);
        options.querySelector('[data-action="clear-selection"]').disabled = !chosen.size;
    }

    function update() {
        select.disabled = expired || (!chosen && !all.some(available));
        select.setAttribute("aria-pressed", String(!!chosen));
        detail.classList.toggle("is-selecting", !!chosen);
        bar.hidden = !chosen;
        if (!chosen) return;
        summary.textContent = chosen.size + " selected";
        const outside = [...chosen.keys()].filter(id => !shown.has(id)).length;
        if (outside) {
            const note = document.createElement("small");
            note.textContent = outside + (config.outsideLabel || " outside current view");
            summary.append(" ", note);
        }
        actions();
    }

    function changed(only) {
        pending?.abort();
        pending = null;
        bar.removeAttribute("aria-busy");
        warning.hidden = true;
        const targets = only ? (cards.has(only) ? [cards.get(only)] : []) : cards.values();
        for (const {row, nodes} of targets) {
            for (const card of nodes) syncCard(card, row);
            if (resolve && membership.status(row.url) === null) unavailable(key(row));
        }
        update();
        config.onChange?.(!!chosen);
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
        cards:"[data-selectable-url]", links:links || ":not(*)",
        enabled:card => active() && !chosen && cards.has(card.dataset.selectableUrl),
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

    async function selectRows(action) {
        const rows = all.filter(row => action === "matches" || shown.has(key(row)));
        if (!resolve) {
            for (const row of rows) chosen.set(key(row), row);
            changed();
            return;
        }
        await run(async signal => {
            const ready = await resolve(rows, signal, action);
            if (!ready || signal.aborted || !active()) return;
            for (const row of ready) chosen.set(key(row), row);
            changed();
        });
    }

    async function run(work) {
        if (!chosen || pending || !active()) return;
        const task = pending = new AbortController();
        warning.hidden = true;
        bar.setAttribute("aria-busy", "true");
        actions();
        try {
            await work(task.signal);
        } catch (error) {
            if (task.signal.aborted) return;
            warning.textContent = error.message || "Could not review these recipes. Try again.";
            warning.hidden = false;
        } finally {
            if (pending === task) {
                pending = null;
                bar.removeAttribute("aria-busy");
                actions();
            }
        }
    }

    function openReview(action) {
        if (!chosen?.size) return;
        const snapshot = chosen;
        return run(async signal => {
            const searchSession = source.scope?.search_session;
            const scope = searchSession && action === "move-selection" ? {...source.scope, move:true} : source.scope;
            const recipes = await membership.verify([...chosen.values()], scope, signal);
            if (!recipes || signal.aborted || !active()) return;
            const books = action === "move-selection" && await destinations(signal);
            if (signal.aborted || !active() || ui.overlayOpen()) return;
            const finish = () => { if (chosen === snapshot) cancel(); };
            if (action === "plan") {
                window.openLibraryMealPlan(recipes, {clearSelection:finish, searchSession});
            } else if (action === "move-selection") {
                ui.moveToCookbook(review, books, recipes, () => {
                    if (chosen !== snapshot) return;
                    finish();
                    return moved(recipes);
                }, source);
            } else {
                window.RecipeMembership.openCart(review, recipes, action, {searchSession, onSaved() {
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
        });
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
        if (action === "review-selection") {
            if (pending) return;
            activeReview = review;
            config.reviewSelection([...chosen.values()], shown, row => {
                chosen.delete(key(row));
                changed(key(row));
            });
            return;
        }
        if (action === "clear-selection") chosen.clear();
        else if (action === "matches" || action === "visible") return selectRows(action);
        else return openReview(action);
        changed();
    };

    function leave() {
        // Back navigation can change collections while a bulk review is still open.
        if (activeReview?.open) {
            activeReview.close();
            if (activeReview !== review) activeReview.remove();
        }
        activeReview = null;
        cancel(false);
        detail.style.minHeight = "";
    }
    new MutationObserver(() => { if (page.hidden) leave(); }).observe(page, {attributeFilter:["hidden"]});
    window.addEventListener("pagehide", () => {
        if (chosen && !expired) config.suspend?.([...chosen.values()]);
        leave();
    });
    return {
        add, leave, unavailable, cancel,
        restore(rows) {
            if (!active()) return;
            chosen = new Map(rows.filter(eligible).map(row => [key(row),row]));
            changed();
        },
        enter(book) {
            if (source?.id !== book?.id) leave();
            source = book;
            cards.clear();
            all = [];
            shown.clear();
        },
        results(rows, pageRows, partial) {
            detail.style.minHeight = "";
            loading = partial;
            all = rows.filter(eligible);
            shown = new Set(pageRows.filter(eligible).map(key));
            update();
        },
        status(changedAccount) {
            if (changedAccount) {
                expired = true;
                leave();
                select.disabled = true;
            } else if (resolve) update();
            else actions();
        }
    };
};
