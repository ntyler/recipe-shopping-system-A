// One controller per collection, shared by every copy of a recipe across its views.
window.RecipeCollectionActions = function (page, kind, onStatus, requestScope) {
    "use strict";
    const ui = window.RecipeMembership;
    const discovery = kind === "discovery";
    const template = document.getElementById(discovery ? "discoveryMembershipTemplate" : "recipeMembershipTemplate");
    const dialog = document.querySelector("#" + kind + "Cart .rl-review");
    const attribute = "data-" + kind + "-membership";
    const collection = {search:"Search", cookbook:"Cookbooks", menu:"Menus", discovery:"Discovery"}[kind];
    const endpoint = "/api/" + collection.toLowerCase() + "/membership";
    const currentViewer = () => document.body.dataset.viewerUserId || (discovery && page.dataset.owner) || "";
    const viewer = currentViewer();
    const hidden = () => page.hidden || document.hidden || (discovery && !page.open);
    const lifetime = new AbortController();
    const selector = "[" + attribute + "]";
    const slots = new Map(), nearby = new Set(), cache = new Map();
    let book, timer, request, expired = false;

    function addActions(card, row) {
        if (!row.url || (kind === "cookbook" && !row.saved_recipe)) return;
        const slot = document.createElement("div");
        slot.setAttribute(attribute, row.url);
        slot.dataset.recipeName = row.name;
        if (row.image) slot.dataset.image = row.image;
        if (row.review) slot.dataset.review = row.review;
        if (row.conflicts) slot.dataset.conflicts = row.conflicts;
        card.append(slot);
        return slot;
    }

    function openAction(slot, button, value) {
        const row = {...value, name:slot.dataset.recipeName, image:slot.dataset.image, quantity:value.cart.quantity};
        if (discovery) Object.assign(row, {chooseIngredients:true, review:slot.dataset.review, conflicts:slot.dataset.conflicts});
        ui.openCard(row, button, dialog, () => window.dispatchEvent(new Event("recipe-cart-changed")));
    }

    function display(slot) {
        const entry = cache.get(slot.getAttribute(attribute));
        const group = slot.firstElementChild;
        const choice = kind === "cookbook" && slot.closest("[data-cookbook-menu-recipe]")?.querySelector("[data-cookbook-choice-cart]");
        if (choice) choice.hidden = !entry?.value?.has_choices || !entry.ready || expired;
        slot.hidden = entry?.value === null && !entry.failed;
        if (slot.hidden) return;
        if (!group) return;
        ui.display(group, !expired && entry?.value, {failed:entry?.failed, changed:expired,
            accountMessage:"Account changed. Reload " + collection + "."});
        if (slot.dataset.afterSave && entry?.ready && !expired && nearby.has(slot) && !hidden()) {
            const action = group.querySelector(slot.dataset.afterSave === "plan" ? ".rl-scheduled" : ".rl-cart");
            delete slot.dataset.afterSave;
            action.focus({preventScroll:true});
            openAction(slot, action, entry.value);
        }
        const waiting = group.querySelector("button[aria-busy=true]");
        if (waiting && entry?.ready && !expired) {
            waiting.removeAttribute("aria-busy");
            if (waiting === document.activeElement && nearby.has(slot)) openAction(slot, waiting, entry.value);
        }
    }

    function cancel() {
        clearTimeout(timer);
        timer = null;
        request?.abort();
        request = null;
    }

    function accountChanged(denied = false) {
        if (expired) return true;
        if (!denied && viewer === currentViewer()) return false;
        cancel();
        cache.clear();
        expired = true;
        onStatus?.(true);
        // A review opened in the previous workspace cannot be applied here.
        if (dialog.open) dialog.close();
        const planner = document.querySelector("#libraryMealPlan[open]");
        if (planner) {
            planner.close();
            planner.remove();
        }
        for (const group of slots.values()) for (const slot of group) display(slot);
        return true;
    }

    function queue() {
        if (timer || request || !nearby.size || hidden() || expired) return;
        timer = setTimeout(load, 45);
    }

    async function load() {
        timer = null;
        if (accountChanged() || hidden()) return;
        const urls = new Set();
        for (const slot of nearby) {
            const url = slot.getAttribute(attribute);
            const entry = cache.get(url);
            if (!entry?.ready && !entry?.failed) urls.add(url);
            if (urls.size === 24) break;
        }
        if (!urls.size) return;
        const controller = request = new AbortController();
        let states;
        try {
            const result = await window.RecipeCardStatus.lookup(endpoint, viewer, urls, controller.signal, requestScope);
            if (controller.signal.aborted) return;
            if (result.denied) return accountChanged(true);
            states = result.states;
        } catch { /* Keep verified labels and offer Retry. */ }
        if (controller.signal.aborted || accountChanged()) return;
        request = null;
        for (const url of urls) {
            const value = states?.[url];
            const ok = value === null || valid(value);
            cache.set(url, ok ? {value, ready:true} : {value:cache.get(url)?.value, failed:true});
            slots.get(url)?.forEach(display);
        }
        onStatus?.(false, urls);
        queue();
    }

    function valid(value) {
        return value?.url && ui.valid(value.cart, value.meal_plan) &&
            Number.isFinite(value.cart.quantity) && value.cart.quantity > 0 && typeof value.has_ingredients === "boolean";
    }

    // A bulk review needs every selected recipe, including pages the observer has never seen.
    async function verify(rows, scope, signal, {discover = false} = {}) {
        const chosen = new Map();
        for (let i=0; i<rows.length; i+=24) {
            const batch = rows.slice(i,i+24);
            const result = await window.RecipeCardStatus.lookup(endpoint, viewer, batch.map(r=>r.url), signal, scope);
            if (signal.aborted || accountChanged(result.denied)) return;
            for (const row of batch) {
                const value = result.states?.[row.url];
                if (discover && value === null) continue;
                if (value === null) throw new Error(row.name + " is no longer available here. Deselect it or refresh " + collection + ".");
                if (!valid(value)) throw new Error("Could not check " + row.name + ". Try again.");
                chosen.set(value.url, {...value, name:row.name, image:row.image, quantity:value.cart.quantity});
            }
            // Only publish complete batches, so a partial response remains retryable.
            if (discover) {
                for (const {url} of batch) {
                    cache.set(url, {value:result.states[url], ready:true});
                    slots.get(url)?.forEach(display);
                }
                onStatus?.(false, batch.map(row => row.url));
            }
        }
        return [...chosen.values()];
    }

    function refresh() {
        cancel();
        if (accountChanged()) return;
        for (const entry of cache.values()) entry.ready = entry.failed = false;
        queue();
    }

    function enter(id, mode) {
        const key = [id, mode === "manage" || mode === "tools"].join("/");
        if (book === key) return;
        book = key;
        cancel();
        cache.clear();
        queue();
    }

    // Observe the card even while its action slot is hidden. A menu listing
    // may become a usable recipe after generation in a different tab.
    const targets = new Map(), parents = new WeakMap();
    const observer = new IntersectionObserver(entries => {
        for (const {target:card, isIntersecting} of entries) {
            const target = targets.get(card);
            if (!target) continue;
            if (!isIntersecting || !page.contains(target)) {
                nearby.delete(target);
                continue;
            }
            nearby.add(target);
            if (!target.firstElementChild) {
                const group = template.content.firstElementChild.cloneNode(true);
                group.dataset.collectionActions = "";
                group.dataset.recipeName = target.dataset.recipeName;
                group.setAttribute("aria-label", "Shopping and meal plan · " + group.dataset.recipeName);
                target.append(group);
            }
            display(target);
        }
        queue();
    }, {root:page.closest("[data-app-content]"), rootMargin:"350px"});

    function track(slot) {
        const url = slot.getAttribute(attribute);
        if (!page.contains(slot)) {
            const card = parents.get(slot);
            if (card && targets.get(card) === slot) {
                targets.delete(card);
                observer.unobserve(card);
            }
            parents.delete(slot);
            nearby.delete(slot);
            const group = slots.get(url);
            group?.delete(slot);
            if (!group?.size) slots.delete(url);
            return;
        }
        if (!slots.has(url)) slots.set(url,new Set());
        if (slots.get(url).has(slot)) return;
        slots.get(url).add(slot);
        const card = slot.parentElement;
        parents.set(slot, card);
        targets.set(card, slot);
        observer.observe(card);
    }

    const changes = new MutationObserver(records => {
        for (const record of records) {
            if (record.target.closest(selector)) continue;
            for (const node of [...record.addedNodes,...record.removedNodes]) {
                if (node.nodeType !== 1) continue;
                if (node.matches(selector)) track(node);
                else node.querySelectorAll(selector).forEach(track);
            }
        }
    });
    changes.observe(page, {subtree:true, childList:true});
    page.querySelectorAll(selector).forEach(track);
    const visibility = new MutationObserver(refresh);
    visibility.observe(page, {attributeFilter:discovery ? ["open","data-owner"] : ["hidden"]});
    visibility.observe(document.body, {attributeFilter:["data-viewer-user-id"]});
    ui.watch(refresh, () => !hidden(), lifetime.signal);
    window.addEventListener("pagehide", event => {
        cancel();
        if (event.persisted) return;
        lifetime.abort();
        changes.disconnect();
        visibility.disconnect();
        observer.disconnect();
    }, {signal:lifetime.signal});

    page.addEventListener("focusout", event => {
        if (event.target.matches(selector + " button")) event.target.removeAttribute("aria-busy");
    }, {signal:lifetime.signal});
    page.addEventListener("click", event => {
        const button = event.target.closest("button");
        const slot = button?.closest(selector);
        if (!slot) return;
        event.stopPropagation();
        if (accountChanged()) return;
        if (button.hasAttribute("data-retry-membership")) return refresh();
        const entry = cache.get(slot.getAttribute(attribute));
        if (entry?.failed || !entry?.value) return;
        if (entry.ready) return openAction(slot, button, entry.value);
        // A tap just after saving or returning to this tab must use the refreshed state.
        button.focus({preventScroll:true});
        button.setAttribute("aria-busy", "true");
        queue();
    }, {signal:lifetime.signal});
    const status = url => cache.get(url)?.ready ? cache.get(url).value : undefined;
    async function eligibleRows(rows, scope, signal) {
        const unique = [...new Map(rows.map(row => [row.url,row])).values()];
        const unknown = unique.filter(row => status(row.url) === undefined);
        if (unknown.length) await verify(unknown, scope, signal, {discover:true});
        return unique.filter(row => status(row.url));
    }
    return {addActions, enter, refresh, verify, status, eligibleRows,
        hasChoices:url => cache.get(url)?.ready && cache.get(url).value?.has_choices};
};
