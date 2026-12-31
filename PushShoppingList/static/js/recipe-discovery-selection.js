// A saved URL identifies a recipe. An unsaved idea only exists within its private job.
"use strict";
window.RecipeDiscoverySelection = function ({
    dialog, results, scroller, actions, previews, api, cancelJob, generateJob,
    savedDetails, markSaved, books, loadSettings, busy, notify
}) {
    const ui = window.RecipeSelection;
    const owner = dialog.dataset.owner;
    const select = dialog.querySelector("[data-rd=select]");
    const bar = dialog.querySelector(".rl-bulk");
    const menu = bar.querySelector("[popover]");
    const summary = bar.querySelector("strong");
    const review = document.getElementById("rdSelectionReview");
    const get = selector => review.querySelector(selector);
    const message = get("[role=status]");
    const apply = get("[data-apply]");
    const ready = get("[data-ready]");
    const destination = get("[data-destination]");
    const book = get("select"), name = get("input");
    const cards = new WeakMap();
    const chosen = new Map();
    let selecting = false, expired = false, reviewState, task;
    const loaded = () => [...results.querySelectorAll(".rd-card")];
    const visible = card => !card.hidden && !card.closest("details:not([open])");
    const id = row => row.url || row.idea;
    const itemRow = (item, job) => ({item, url:item.saved_url, name:item.title,
        idea:item.saved_url ? null : job + "/" + item.index, job, index:item.index});
    const available = row => !row.url || actions.status(row.url) !== null;
    const current = () => dialog.open && !results.hidden && !expired;
    const show = selector => bar.querySelector('[data-action="' + selector + '"]');

    function register(card, item, job) {
        const row = itemRow(item, job);
        cards.set(card, row);
        if (chosen.has(id(row))) chosen.set(id(row), row);
        const label = document.createElement("label");
        label.className = "rl-select";
        label.hidden = true;
        const box = document.createElement("input");
        box.type = "checkbox";
        box.setAttribute("aria-label", "Select " + row.name);
        box.onchange = () => toggle(card);
        box.onkeydown = event => {
            if (event.key !== "Enter") return;
            event.preventDefault();
            if (!event.repeat) box.click();
        };
        label.append(box);
        card.prepend(label);
    }

    function promote(idea, url) {
        const row = chosen.get(idea);
        for (const card of loaded()) {
            const entry = cards.get(card);
            if (entry.idea === idea) entry.url = url;
        }
        if (row) {
            row.url = url;
            chosen.delete(idea);
            if (!chosen.has(url)) chosen.set(url, row);
        }
        update();
    }

    function update() {
        const active = current() && selecting;
        select.hidden = !current() || (!selecting && !results.querySelector(".rd-card"));
        select.disabled = busy();
        select.setAttribute("aria-pressed", String(active));
        bar.hidden = !active;
        bar.inert = busy();
        dialog.classList.toggle("rd-selecting", active);
        if (!current()) return;
        const shown = new Set();
        let canSelect = false, canLoad = false;
        for (const card of loaded()) {
            const row = cards.get(card);
            const checked = chosen.has(id(row));
            const enabled = available(row);
            const label = card.querySelector(".rl-select");
            label.hidden = !active || (!checked && !enabled);
            label.firstChild.checked = checked;
            card.classList.toggle("rd-selected", checked);
            if (enabled && !checked) canLoad = true;
            if (visible(card)) {
                shown.add(id(row));
                if (enabled && !checked) canSelect = true;
            }
        }
        if (!active) return;
        const outside = [...chosen.keys()].filter(key => !shown.has(key)).length;
        summary.textContent = chosen.size + " selected";
        if (outside) append(summary, "small", outside + " outside current results");
        const rows = [...chosen.values()];
        const saved = rows.filter(r => r.url && available(r));
        const ideas = rows.some(r => !r.url);
        ui.syncBulkButtons(bar, rows.filter(available).map(r => r.url ? actions.status(r.url) : undefined));
        const remove = bar.querySelector("[data-cart=remove]");
        remove.disabled = !saved.some(r => actions.status(r.url)?.cart.direct !== false);
        remove.title = remove.disabled ? "Select a recipe with a direct cart quantity" : "";
        show("save").disabled = !ideas;
        show("save").title = ideas ? "" : "Select an unsaved idea";
        show("favorite").disabled = !ideas && !saved.some(r => !r.item.favorite);
        show("favorite").title = show("favorite").disabled ? "Select a recipe that isn't already a favorite" : "";
        show("copy").disabled = !ideas && !saved.length;
        show("visible").disabled = !canSelect;
        show("loaded").disabled = !canLoad;
        show("clear-selection").disabled = show("review-selection").disabled = !chosen.size;
    }

    function toggle(card) {
        const row = cards.get(card);
        if (!chosen.delete(id(row)) && available(row)) chosen.set(id(row), row);
        update();
    }

    function cancel(focus = true) {
        cancelPress();
        if (menu.matches(":popover-open")) menu.hidePopover();
        // Releasing the footer at the end of a long scroll must not clamp scrollTop.
        if (selecting && current() && !bar.hidden && scroller.scrollTop > 0) {
            const extra = Math.ceil(scroller.scrollTop + scroller.clientHeight + bar.offsetHeight - scroller.scrollHeight);
            if (extra > 0) results.style.paddingBottom = extra + "px";
        }
        chosen.clear();
        selecting = false;
        update();
        if (focus) select.focus({preventScroll:true});
    }

    const cancelPress = ui.bind(results, {
        host:dialog, scroller, cards:".rd-card", links:":not(*)",
        enabled:card => current() && !selecting && !busy() && available(cards.get(card)),
        active:() => current() && selecting && !busy(),
        start(card) { selecting = true; toggle(card); },
        toggle, cancel
    });
    select.onclick = () => {
        if (selecting) return cancel();
        selecting = true;
        update();
    };
    results.querySelector("[data-conflicts]").addEventListener("toggle", update);
    ui.bindMenus(bar);
    bar.onclick = event => {
        const button = event.target.closest("button");
        if (!button || button.disabled || !selecting || busy() || task) return;
        const action = button.dataset.action || button.dataset.cart;
        if (!action) return;
        if (menu.contains(button)) {
            menu.hidePopover();
            bar.querySelector(".rl-more").focus({preventScroll:true});
        }
        if (action === "cancel") return cancel();
        if (action === "clear-selection") chosen.clear();
        else if (action === "visible" || action === "loaded") {
            for (const card of loaded()) {
                const row = cards.get(card);
                if ((action === "loaded" || visible(card)) && available(row)) chosen.set(id(row),row);
            }
        } else return openReview(action);
        update();
    };

    function append(parent, tag, text, cls) {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        if (cls) el.className = cls;
        parent.append(el);
        return el;
    }

    // Use only identities across a round trip to the full saved-recipe preview.
    function snapshot() {
        if (!selecting) return;
        return [...chosen.values()].map(row => row.url ? {url:row.url} :
            {job:row.job,index:row.index,preview:previews.get(row.idea)});
    }
    async function restore(refs) {
        if (!Array.isArray(refs)) return;
        const rows = new Map(loaded().map(card => [id(cards.get(card)),cards.get(card)]));
        const saved = refs.filter(ref => ref.url && !rows.has(ref.url));
        if (saved.length) {
            const data = await savedDetails(saved.map(ref => ref.url));
            for (const item of data.ideas) rows.set(item.saved_url, itemRow(item));
        }
        const jobs = new Map();
        chosen.clear();
        for (const ref of refs) {
            const key = ref.url || ref.job + "/" + ref.index;
            if (!ref.url && !rows.has(key)) {
                if (!jobs.has(ref.job)) jobs.set(ref.job, await api("/" + ref.job));
                const item = jobs.get(ref.job).ideas.find(i => !i.saved_url && i.index === ref.index);
                if (item) rows.set(key, itemRow(item, ref.job));
            }
            if (ref.preview) previews.set(key,ref.preview);
            if (rows.has(key)) chosen.set(key,rows.get(key));
        }
        selecting = true;
        update();
    }

    function reset() {
        if (task?.generating) cancelJob(task.id);
        task?.abort();
        task = null;
        if (review.open) review.close();
        reviewState = null;
        cancel(false);
        results.style.paddingBottom = "";
    }

    function expire() {
        expired = true;
        reset();
        previews.clear();
        get("ul").replaceChildren();
        book.replaceChildren();
        name.value = "";
        if (dialog.open) notify("Account changed. Reload to use Discover.");
    }

    const titles = {
        "review-selection":"Selected recipes", save:"Save selected recipes", copy:"Save to cookbook",
        favorite:"Add to favorites", add:"Add to cart", remove:"Remove from cart", plan:"Add to meal plan"
    };
    const wantsPreview = row => !row.url && !row.draft;
    const activeRows = () => reviewState.rows.filter(row => !row.excluded && !row.unavailable);
    function renderReview() {
        const {action,rows} = reviewState;
        const inspect = action === "review-selection";
        const list = get("ul");
        const outside = new Set([...chosen.keys()]);
        for (const card of loaded()) if (visible(card)) outside.delete(id(cards.get(card)));
        const included = activeRows();
        const saved = included.filter(row => row.url);
        const drafts = included.filter(row => !row.url);
        const needs = drafts.filter(wantsPreview);
        const generating = !!needs.length && !inspect && action !== "remove";
        const previewsReady = drafts.length - needs.length;
        const inCart = saved.filter(r=>r.state?.cart.direct || r.state?.cart.planned).length;
        const planned = saved.filter(r=>r.state?.meal_plan).length;
        const counts = [
            included.length + " selected",
            saved.length && saved.length + " saved",
            drafts.length && drafts.length + " unsaved",
            previewsReady && (previewsReady === 1 ? "1 preview ready" : previewsReady + " previews ready"),
            needs.length && (needs.length === 1 ? "1 needs AI" : needs.length + " need AI"),
            inCart && inCart + " in cart",
            planned && planned + " in meal plan"
        ];
        get("[data-counts]").textContent = counts.filter(Boolean).join(" · ");
        list.replaceChildren();
        for (const row of rows) {
            const li = append(list,"li");
            const line = append(li,"div");
            const label = append(line,inspect ? "strong" : "label");
            const item = row.draft || row.item;
            if (!inspect) {
                const check = append(label,"input");
                check.type = "checkbox";
                check.checked = !row.excluded && !row.unavailable;
                check.disabled = !!row.unavailable;
                check.onchange = () => {
                    row.excluded = !check.checked;
                    renderReview();
                    list.children[rows.indexOf(row)].querySelector("input").focus({preventScroll:true});
                };
            }
            append(label,"span",row.name);
            if (inspect) {
                const remove = append(line,"button","Remove");
                remove.setAttribute("aria-label","Remove " + row.name + " from selection");
                remove.onclick = () => {
                    const i = rows.indexOf(row);
                    chosen.delete(id(row));
                    rows.splice(i,1);
                    update();
                    renderReview();
                    (list.children[Math.min(i,rows.length-1)]?.querySelector("button") ||
                        get("footer [data-close]")).focus({preventScroll:true});
                };
            }
            const badges = [
                row.url ? "Saved" : row.draft ? "Preview ready" : "AI required",
                item.restaurant_inspired && "Restaurant inspired",
                outside.has(id(row)) && "Outside current results",
                row.state?.cart.direct && "In cart", row.state?.cart.planned && "Meal plan in cart",
                row.state?.meal_plan && "In meal plan", row.item.favorite && "Favorite",
                row.duplicate && "Already saved · using existing recipe"
            ];
            append(li,"small",badges.filter(Boolean).join(" · "));
            if (item.conflicts.length) append(li,"p","Potential conflict · " + item.conflicts.join(", "),"rd-warning");
            if (item.review.length) append(li,"p","Verify · " + item.review.join(", "),"rd-warning");
            if (row.error || row.unavailable) append(li,"p",row.error || row.unavailable,"rd-warning");
            if (row.draft && !row.url) {
                const details = append(li,"details");
                append(details,"summary","Review ingredients and steps");
                if (item.servings) append(details,"small","Serves " + item.servings);
                for (const ing of item.ingredients) append(details,"p",
                    [ing.quantity,ing.unit,ing.ingredient].filter(Boolean).join(" "));
                const steps = append(details,"ol");
                for (const step of item.steps) append(steps,"li",step);
            }
        }
        destination.hidden = inspect || action === "remove" || (!drafts.length && action !== "copy");
        destination.querySelector("span").textContent = action === "copy" ? "Save to cookbook" : "Save new recipes to";
        get("[data-disclosure]").textContent = generating ?
            "This will use your AI allowance to generate " + needs.length + (needs.length === 1 ? " preview." : " previews.") +
            " Review ingredients, steps and warnings before saving." :
            action === "copy" ? "Existing cookbook copies will be kept." :
            action === "remove" ? "Only direct cart quantities can be removed." :
            inspect ? "" : drafts.length ? "Review the previews above. Saving adds these recipes to My Recipes." : "";
        ready.hidden = !reviewState.checked || !saved.length || !drafts.length || inspect || action === "remove" || action === "save";
        apply.hidden = inspect;
        apply.disabled = !reviewState.checked || !included.length || (action === "save" && !drafts.length);
        apply.textContent = generating ? (needs.some(row => row.error) ? "Retry failed previews" : "Generate & review") :
            action === "save" ? "Save recipes" : action === "copy" ? "Save to cookbook" :
            action === "favorite" ? (drafts.length ? "Save & favorite" : "Add to favorites") :
            drafts.length ? "Save & continue" : action === "plan" ? "Review meal plan" : "Review cart";
        get("footer [data-close]").textContent = inspect ? "Done" : "Cancel";
    }

    function setBusy(value, generating = false) {
        get(".rd-review-body").inert = value;
        apply.disabled = ready.disabled = value;
        get("header [data-close]").disabled = value;
        const close = get("footer [data-close]");
        close.disabled = value && !generating;
        close.textContent = generating ? "Stop" : "Cancel";
    }

    function closeReview() {
        if (task) {
            if (!task.generating) return;
            task.abort();
            cancelJob(task.id);
            message.textContent = "Stopping. AI usage may still apply.";
            return;
        }
        review.close();
    }
    for (const el of review.querySelectorAll("[data-close]")) el.onclick = closeReview;
    review.oncancel = event => { event.preventDefault(); closeReview(); };
    book.onchange = () => { name.parentElement.hidden = book.value !== "__new"; };

    async function execute(label, work, generating = false) {
        if (task || !review.open) return;
        const request = task = new AbortController();
        request.generating = generating;
        setBusy(true,generating);
        message.textContent = label;
        try {
            await work(request);
        } catch (error) {
            if (task === request) message.textContent = error.message || "Couldn’t complete the request. Try again.";
        } finally {
            if (task === request) {
                task = null;
                setBusy(false);
                if (review.open) {
                    if (request.signal.aborted) message.textContent = "Stopped. Completed previews are ready to review.";
                    renderReview();
                }
                update();
            }
        }
    }

    // Reuse private preview jobs and canonical saved identities. No generation on open.
    function remember(row, data) {
        const item = data.ideas[0];
        if (!item?.steps?.length) throw Error("Preview unavailable. Try again.");
        row.draft = item;
        row.error = "";
        previews.set(row.idea,data.job);
        for (const card of loaded()) if (card.dataset.idea === row.idea) {
            const usage = card.querySelector(".rd-usage");
            if (usage) usage.textContent = "Preview ready · Review before saving.";
        }
        if (item.saved_url) savedRow(row,item.saved_url,true);
    }

    function savedRow(row, url, duplicate = false) {
        markSaved(row.idea,row.draft,url);
        promote(row.idea,url);
        row.url = url;
        row.item = row.draft;
        row.duplicate = duplicate;
        for (const selected of reviewState.rows) {
            if (selected !== row && selected.url === url) {
                row.unavailable = "Already included in this selection.";
                break;
            }
        }
    }

    async function openReview(action) {
        const rows = [...chosen.values()].map(row => ({...row}));
        if (!rows.length) return;
        reviewState = {action,rows};
        get("h3").textContent = titles[action];
        get(".rd-review-body").scrollTop = 0;
        name.value = "";
        renderReview();
        review.showModal();
        await execute("Checking selected recipes…", async request => {
            await loadSettings();
            if (request.signal.aborted) return;
            book.replaceChildren(new Option(action === "copy" ? "Choose a cookbook" : "Unclassified",""));
            for (const b of books()) book.add(new Option(b.name,b.id));
            book.add(new Option("+ Create new cookbook","__new"));
            book.onchange();
            for (const row of rows) {
                if (row.url || !previews.has(row.idea)) continue;
                try {
                    const data = await api("/" + previews.get(row.idea));
                    if (request.signal.aborted) return;
                    remember(row,data);
                } catch (error) {
                    row.error = error.message;
                    row.unavailable = "Reopen the preview to try again.";
                }
            }
            const saved = rows.filter(row => row.url);
            if (saved.length) {
                await actions.verify(saved, {}, request.signal, {discover:true});
                if (request.signal.aborted) return;
                for (const row of saved) {
                    row.state = actions.status(row.url);
                    if (!row.state) row.unavailable = "Recipe unavailable. Refresh your results.";
                    else if (action === "remove" && !row.state.cart.direct) row.unavailable = "No direct quantity to remove.";
                }
            }
            if (action === "remove") {
                for (const row of rows) if (!row.url) row.unavailable = "Unsaved ideas have no cart quantity.";
            }
            reviewState.checked = true;
            message.textContent = "";
        });
    }

    async function generatePreviews(rows, request) {
        for (const [index,row] of rows.entries()) {
            if (request.signal.aborted) return;
            request.id = null;
            message.textContent = "Generating " + (index+1) + " of " + rows.length + " · " + row.name;
            try {
                const data = await generateJob({action:"preview",job:row.job,index:row.index},
                    request, () => !request.signal.aborted && review.open);
                if (request.signal.aborted) return;
                remember(row,data);
            } catch (error) {
                row.error = error.message;
                if (/allowance|subscription|not configured|limit/i.test(row.error)) break;
            }
        }
        const remaining = rows.filter(wantsPreview);
        message.textContent = remaining.length ?
            "Some previews are incomplete. Retry or uncheck them to continue." :
            "Previews ready. Review before saving.";
        get(".rd-review-body").scrollTop = 0;
    }

    function complete(urls, text) {
        for (const key of urls) chosen.delete(key);
        if (chosen.size) update();
        else cancel();
        actions.refresh();
        if (text) notify(text + (chosen.size ? " " + chosen.size + " still selected." : ""));
    }

    async function favorite(row, signal) {
        const response = await fetch("/api/recipe_favorite", {
            signal,method:"POST",headers:{"Content-Type":"application/json","X-Edit-Receipt":"library"},
            body:JSON.stringify({url:row.url, favorite:true, discovery_owner:owner})
        });
        const data = await response.json();
        if (!data.ok) throw Error(data.error || "Could not favorite " + row.name);
        if (signal.aborted) return;
        applyRecipeFavoriteSyncPayload({url:row.url,favorite:true});
        publishRecipeFavoriteState(row.url,true);
    }

    async function proceed(onlySaved) {
        if (!reviewState?.checked || task || !review.open) return;
        const {action} = reviewState;
        const rows = activeRows().filter(row => row.url || (!onlySaved && action !== "remove"));
        if (!rows.length) return;
        const needed = rows.filter(wantsPreview);
        if (needed.length)
            return execute("Preparing previews…", request => generatePreviews(needed,request), true);
        let bookId = book.value === "__new" ? "" : book.value;
        let newBook = book.value === "__new" ? name.value.trim() : "";
        if ((!onlySaved && !destination.hidden && book.value === "__new" && !newBook) ||
            (action === "copy" && !newBook && !bookId)) {
            message.textContent = "Choose a cookbook or enter a new name.";
            (book.value === "__new" ? name : book).focus();
            return;
        }
        await execute("Checking recipes…", async request => {
            const drafts = rows.filter(row => !row.url);
            const failed = new Set();
            let savedCount = 0;
            for (const [index,row] of drafts.entries()) {
                if (request.signal.aborted) return;
                message.textContent = "Saving " + (index+1) + " of " + drafts.length + " · " + row.name;
                try {
                    const result = await api("/" + previews.get(row.idea),{action:"save",book:bookId,new_book:newBook});
                    if (request.signal.aborted) return;
                    if (result.book_id) {
                        bookId = result.book_id;
                        book.add(new Option(newBook,bookId));
                        book.value = bookId;
                        book.onchange();
                        newBook = "";
                    }
                    savedRow(row,result.url,result.existing);
                    if (!result.existing) savedCount++;
                    row.error = "";
                } catch (error) {
                    row.error = error.message;
                    failed.add(row);
                }
            }
            if (request.signal.aborted) return;
            if (drafts.length) {
                window.recipeLibrary?.invalidate();
                actions.refresh();
                loadSettings();
            }
            const unique = [...new Map(rows.filter(row => row.url).map(row => [row.url,row])).values()];
            if (action === "save") {
                if (!failed.size) review.close();
                const existing = unique.length - savedCount;
                complete(unique.map(id), savedCount + " saved." + (existing > 0 ? " " + existing + " already saved." : ""));
                if (!failed.size) return;
                reviewState.rows = [...failed];
                message.textContent = "Some recipes could not be saved. Retry the remaining recipes.";
                return;
            }
            if (failed.size) {
                message.textContent = "Some recipes could not be saved. Retry or uncheck the failed recipes.";
                return;
            }
            const verified = await actions.verify(unique,{},request.signal);
            if (!verified?.length || request.signal.aborted || !current()) return;
            if (action === "copy") {
                const result = await api("",{action:"copy",urls:verified.map(row => row.url),
                    book:bookId,new_book:newBook});
                if (request.signal.aborted) return;
                window.recipeLibrary?.invalidate();
                loadSettings();
                review.close();
                complete(unique.map(id), (result.added + savedCount) + " added to cookbook. Existing copies kept.");
                return;
            }
            if (action === "favorite") {
                for (const row of unique) {
                    if (request.signal.aborted) return;
                    try {
                        await favorite(row, request.signal);
                        if (!request.signal.aborted) chosen.delete(id(row));
                    } catch (error) {
                        row.error = error.message;
                        failed.add(row);
                    }
                }
                if (request.signal.aborted) return;
                if (failed.size) {
                    reviewState.rows = [...failed];
                    message.textContent = "Couldn’t favorite every recipe. Retry the remaining recipes.";
                    return;
                }
                review.close();
                complete([], "Favorites updated.");
                return;
            }
            const checked = new Map(unique.map(row=>[actions.status(row.url)?.url || row.url,row]));
            for (const recipe of verified) {
                const item = checked.get(recipe.url)?.item;
                if (item) {
                    recipe.conflicts = item.conflicts.length;
                    recipe.review = item.review.length + recipe.conflicts;
                }
                recipe.chooseIngredients = true;
            }
            const finish = urls => {
                if (current() && selecting) complete(urls.map(url => checked.get(url)?.url || url));
            };
            review.close();
            if (action === "plan") {
                window.openLibraryMealPlan(verified, {clearSelection:finish,discoveryOwner:owner});
            } else {
                window.RecipeMembership.openCart(document.querySelector("#discoveryCart .rl-review"),verified,
                    action,{discoveryOwner:owner,onSaved(urls) {
                        finish(urls);
                        window.dispatchEvent(new Event("recipe-cart-changed"));
                    }});
            }
        });
    }
    apply.onclick = () => proceed(false);
    ready.onclick = () => proceed(true);
    document.addEventListener("recipe-favorite-change",event => {
        const {url,favorite} = event.detail;
        if (chosen.has(url)) chosen.get(url).item.favorite = favorite;
        for (const card of loaded()) if (card.dataset.url === url) cards.get(card).item.favorite = favorite;
        if (current()) update();
    });
    return {register, promote, update, snapshot, restore, reset, expire};
};
