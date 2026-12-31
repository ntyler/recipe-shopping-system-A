// Share card gestures without coupling the selection or lifetime of different views.
window.RecipeSelection = (() => {
    "use strict";
    function overlayOpen(host) {
        return [...document.querySelectorAll('dialog[open], :popover-open, [aria-modal=true]')]
            .some(el => el !== host && el.getClientRects().length);
    }

    function bind(pane, {cards, links, enabled, active, start, toggle, range, cancel, signal, host, scroller,
                         blocked = () => overlayOpen(host)}) {
        if (!pane) return () => {};
        function selectionCard(target) {
            if (!(target instanceof Element)) return;
            const card = target.closest(cards);
            if (!card || !pane.contains(card)) return;
            const control = target.closest("a, button, label, input, select, textarea, summary, [contenteditable], [popover], .rl-move, .rl-scale");
            if (!control || control.matches(links)) return card;
        }

        let press, heldCard;
        function cancelPress() {
            if (press) clearTimeout(press.timer);
            press = null;
        }
        signal?.addEventListener("abort", cancelPress, {once:true});
        const capture = {capture:true, signal};
        // A second finger anywhere cancels a pending long press.
        document.addEventListener("pointerdown", event => {
            cancelPress();
            heldCard = null;
            if (event.pointerType !== "touch" || !event.isPrimary || event.button !== 0) return;
            const card = selectionCard(event.target);
            if (!card || !enabled(card) || blocked()) return;
            press = {id:event.pointerId, x:event.clientX, y:event.clientY};
            press.timer = setTimeout(() => {
                press = null;
                if (!enabled(card) || document.hidden || !pane.contains(card) || !card.getClientRects().length ||
                    card.closest("[hidden], [inert]") || blocked()) return;
                heldCard = card;
                const top = card.getBoundingClientRect().top;
                start(card);
                const delta = card.getBoundingClientRect().top - top;
                if (delta) (scroller || card.closest("[data-app-content]"))?.scrollBy({top:delta,behavior:"instant"});
            }, 500);
        }, capture);
        document.addEventListener("pointermove", event => {
            if (press && event.pointerId === press.id &&
                Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) cancelPress();
        }, {...capture, passive:true});
        document.addEventListener("beforetoggle", event => {
            if (event.newState === "open") cancelPress();
        }, capture);
        for (const type of ["pointerup","pointercancel","lostpointercapture","visibilitychange"]) {
            document.addEventListener(type, cancelPress, capture);
        }
        for (const type of ["blur","pagehide","hashchange","popstate","resize","scroll"]) {
            window.addEventListener(type, cancelPress, {capture:type === "scroll", passive:true, signal});
        }
        pane.addEventListener("contextmenu", event => {
            if (selectionCard(event.target) && (press || heldCard || (active() && event.pointerType === "touch")))
                event.preventDefault();
        }, {signal});
        // Lifting a held finger can synthesize a click even if the new checkbox covers the link.
        pane.addEventListener("click", event => {
            if (heldCard && (event.detail || event.pointerType === "touch")) {
                heldCard = null;
                event.preventDefault();
                event.stopPropagation();
                return;
            }
            if (!active()) return;
            const card = selectionCard(event.target);
            if (!card) return;
            event.preventDefault();
            event.stopPropagation();
            if (event.shiftKey && range) range(card);
            else toggle(card);
        }, capture);
        document.addEventListener("keydown", event => {
            if (event.key === "Escape") cancelPress();
            if (!active() || event.defaultPrevented || event.isComposing) return;
            if (event.key === "Escape" && !blocked()) {
                event.preventDefault();
                cancel();
            } else if (event.key === " " && event.target.matches?.(links)) {
                const card = selectionCard(event.target);
                if (card) {
                    event.preventDefault();
                    if (!event.repeat) toggle(card);
                }
            }
        }, {signal});
        return cancelPress;
    }

    function syncCard(card, row, selection, previewTargets) {
        const checked = selection?.has(row.selection_key || row.url) ?? false;
        const box = card.querySelector("[data-recipe-batch-select]");
        const pressed = selection ? String(checked) : null;
        if (box.checked === checked && card.querySelector(previewTargets).getAttribute("aria-pressed") === pressed) return;
        box.checked = checked;
        for (const link of card.querySelectorAll(previewTargets)) {
            if (selection) {
                link.setAttribute("role","button");
                link.setAttribute("aria-pressed",pressed);
                link.setAttribute("aria-label","Select " + (row.name || row.title));
            } else {
                link.removeAttribute("role");
                link.removeAttribute("aria-pressed");
                if (link.matches(".rl-photo")) link.setAttribute("aria-label","View " + row.name);
                else link.removeAttribute("aria-label");
            }
        }
    }

    function syncBulkButtons(container, chosen, busy = false, extra = {}) {
        const eligible = {
            ...extra,
            // Related cards with pending status are verified before opening the review.
            add: chosen.some(row => !row || row.cart?.direct || (row.has_ingredients ?? Object.keys(row.ingredients || {}).length)),
            remove: chosen.some(row => !row || row.cart?.direct),
        };
        for (const el of container.querySelectorAll("[data-selected]"))
            el.disabled = busy || !(eligible[el.dataset.selected] ?? chosen.length);
    }

    function bindMenus(container, toolsTrigger) {
        container.addEventListener("keydown", menuKeys);
        container.addEventListener("beforetoggle", event => positionMenu(event, toolsTrigger?.()), true);
    }

    // Native popovers provide Escape, outside-click dismissal and top-layer placement.
    function positionMenu(event, toolsTrigger) {
        const menu = event.target;
        if (event.newState !== "open" || !menu.matches(".rl-menu")) return;
        const trigger = (menu.id === "rl-tools" && toolsTrigger?.isConnected && toolsTrigger) ||
            event.source || event.currentTarget.querySelector('[popovertarget="' + menu.id + '"]') || document.activeElement;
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

    function moveToCookbook(review, books, chosen, onSaved, source) {
        const {dialog,content,status,apply,busy,append} = window.RecipeMembership.dialogFor(review, "Move to cookbook");
        if (source?.name) append(content, "p", "Current cookbook · " + source.name);
        if (source?.scope?.menu_key?.startsWith("menu:"))
            append(content, "p", "The dishes will stay on this menu. Copies in unrelated cookbooks will be preserved.");
        const label = append(content, "label", "Destination for " + chosen.length + " selected");
        const select = append(label, "select");
        for (const book of books) {
            const id = book.dataset?.cookbookId ?? book.id;
            if (source && id === source.id) continue;
            select.add(new Option(book.dataset?.cookbookName ?? book.name, id));
        }
        const list = append(content, "ul");
        const sources = [];
        for (const row of chosen) {
            const item = append(list, "li", row.name);
            if (!source?.scope?.search_session) continue;
            const books = row.sources;
            if (books.length < 2) {
                append(item, "small", books.length ? "From " + books[0].name : "From your recipe library");
                sources.push(books[0] || {});
            } else {
                const label = append(item, "label", "Move from");
                const from = append(label, "select");
                from.setAttribute("aria-label", "Move " + row.name + " from");
                for (const book of books) from.add(new Option(book.name, book.id));
                sources.push(from);
            }
        }
        apply.textContent = "Move recipes";
        apply.disabled = !select.options.length;
        if (apply.disabled) status.textContent = "Create another cookbook first.";
        apply.onclick = async function save() {
            busy(true);
            const form = new FormData();
            form.set("cookbook_id", select.value);
            if (source?.scope?.search_session) {
                form.set("search_session", source.scope.search_session);
                form.set("viewer_user_id", source.viewer);
                for (const from of sources) form.append("search_source", from.value ?? from.id ?? "");
            } else if (source?.scope?.menu_key) {
                form.set("source_menu_key", source.scope.menu_key);
                form.set("viewer_user_id", source.viewer);
            } else if (source) form.set("source_cookbook_id", source.id);
            else form.set("overwrite_existing", "1");
            for (const row of chosen) form.append("recipe_urls", row.url);
            try {
                await submitCookbookApi("/api/cookbooks/move_recipes", form);
                if (!dialog.open || apply.onclick !== save) return;
                dialog.close();
                await onSaved();
            } catch (error) {
                if (apply.onclick === save) status.textContent = error.message;
            } finally {
                if (apply.onclick === save) busy(false);
            }
        };
        dialog.showModal();
    }

    return {bind, bindMenus, overlayOpen, syncCard, syncBulkButtons, moveToCookbook};
})();
