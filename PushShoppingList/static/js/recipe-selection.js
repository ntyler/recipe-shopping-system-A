// Share card gestures without coupling the selection or lifetime of different views.
window.RecipeSelection = (() => {
    "use strict";
    function overlayOpen() {
        return document.querySelector("dialog[open], :popover-open") ||
            [...document.querySelectorAll('[aria-modal=true]')].some(el => el.getClientRects().length);
    }

    function bind(pane, {cards, links, enabled, active, start, toggle, cancel, signal}) {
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
            if (!card || !enabled(card) || overlayOpen()) return;
            press = {id:event.pointerId, x:event.clientX, y:event.clientY};
            press.timer = setTimeout(() => {
                press = null;
                if (!enabled(card) || document.hidden || !pane.contains(card) || !card.getClientRects().length ||
                    card.closest("[hidden], [inert]") || overlayOpen()) return;
                heldCard = card;
                const top = card.getBoundingClientRect().top;
                start(card);
                const delta = card.getBoundingClientRect().top - top;
                if (delta) card.closest("[data-app-content]")?.scrollBy({top:delta,behavior:"instant"});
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
            toggle(card);
        }, capture);
        document.addEventListener("keydown", event => {
            if (event.key === "Escape") cancelPress();
            if (!active() || event.defaultPrevented || event.isComposing) return;
            if (event.key === "Escape" && !overlayOpen()) {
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
        const checked = selection?.has(row.url) ?? false;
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

    function moveToCookbook(review, books, chosen, onSaved) {
        const {dialog,content,status,apply,busy,append} = window.RecipeMembership.dialogFor(review, "Move to cookbook");
        const label = append(content, "label", "Destination for " + chosen.length + " selected");
        const select = append(label, "select");
        for (const book of books) {
            select.add(new Option(book.dataset.cookbookName, book.dataset.cookbookId));
        }
        const list = append(content, "ul");
        for (const row of chosen) append(list, "li", row.name);
        apply.textContent = "Move recipes";
        apply.disabled = !select.options.length;
        apply.onclick = async () => {
            busy(true);
            const form = new FormData();
            form.set("cookbook_id", select.value);
            form.set("overwrite_existing", "1");
            for (const row of chosen) form.append("recipe_urls", row.url);
            try {
                await submitCookbookApi("/api/cookbooks/move_recipes", form);
                dialog.close();
                await onSaved();
            } catch (error) { status.textContent = error.message; }
            finally { busy(false); }
        };
        dialog.showModal();
    }

    return {bind, overlayOpen, syncCard, syncBulkButtons, moveToCookbook};
})();
