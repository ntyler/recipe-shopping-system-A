/* The selection stays in Recipes until a reviewed plan has been saved. */
(() => {
    "use strict";
    const endpoint = "/api/meal-plan/batches/bulk";
    const count = (n, label) => `${n} ${label}${n === 1 ? "" : "s"}`;
    const dateFormat = new Intl.DateTimeFormat(undefined,{weekday:"short",month:"short",day:"numeric",year:"numeric"});
    const slot = m => dateFormat.format(new Date(m.date+"T12:00:00")) + " · " +
        m.meal_type[0].toUpperCase() + m.meal_type.slice(1);
    const canonical = url => window.withCanonicalViewerUserId?.(url) || url;
    function append(parent, tag, text, className) {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        if (className) el.className = className;
        parent.append(el);
        return el;
    }
    function thumbnail(head, row, image) {
        const thumb = append(head, "div", row.name[0], "lp-thumb");
        thumb.setAttribute("aria-hidden","true");
        if (image || row.image) {
            const img = append(thumb,"img");
            img.alt = "";
            img.onerror = () => img.remove();
            img.src = image || row.image;
        }
    }
    async function request(url, body, options) {
        const response = await fetch(canonical(url), options || (body ? {
            method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
        } : {cache:"no-store"}));
        const data = await response.json().catch(() => {
            throw Error("Meal Planner didn’t respond. Check your connection and retry.");
        });
        if (!response.ok || data.error) throw new Error(data.error || "Could not load the meal plan. Try again.");
        return {...data, marker:response.headers.get("X-Edit-History")};
    }

    function saved(result, date, adjustments, message) {
        const href = canonical("/meal-planner?meal_week=" + date);
        const text = message || count(result.count, "recipe") + (adjustments ? " saved to your meal plan." : " added to your meal plan.");
        if (window.workspaceHistory?.mealPlanned) window.workspaceHistory.mealPlanned(text, href, result.marker);
        else {
            const notice = append(document.body, "div", text, "eh-notice");
            notice.setAttribute("role", "status");
            append(notice, "a", "View Meal Planner").href = href;
            setTimeout(() => notice.remove(), 8000);
        }
        if (Number.isInteger(result.list_count)) document.querySelectorAll("[data-shopping-list-count]")
            .forEach(el => el.textContent = result.list_count);
        window.dispatchEvent(new Event("recipe-cart-changed"));
        window.dispatchEvent(new Event("pantry-updated"));
        Promise.allSettled([window.refreshMealPlannerWorkspace?.({date}), window.shoppingWorkspace?.refresh(),
            window.shoppingList?.ready() && window.shoppingList.refresh()]);
    }

    window.openRecipeSchedule = async function(row, opener) {
        if (document.getElementById("libraryMealPlan")) return;
        const dialog = append(document.body,"dialog","","lp-occurrences");
        dialog.id = "libraryMealPlan";
        dialog.setAttribute("aria-labelledby","lp-title lp-recipe");
        const header = append(dialog,"header");
        append(header,"h2","In meal plan").id = "lp-title";
        const close = append(header,"button","×","lp-close");
        close.setAttribute("aria-label","Close");
        const scroll = append(dialog,"div","","lp-scroll");
        const head = append(scroll,"div","","lp-head");
        thumbnail(head, row);
        const title = append(head,"div");
        append(title,"strong",row.name).id = "lp-recipe";
        const status = append(title,"small","Loading schedule…");
        status.setAttribute("role","status");
        const footer = append(dialog,"footer");
        const error = append(footer,"div");
        error.setAttribute("role","alert");
        error.hidden = true;
        const again = append(footer,"button","Schedule again","lp-apply");
        let busy = false, cancelRemoval;
        function dismiss() {
            if (busy) return;
            dialog.close();
            dialog.remove();
            if (opener.isConnected) opener.focus({preventScroll:true});
        }
        function plan(meal) {
            dismiss();
            window.openLibraryMealPlan([row], meal ? {editing:meal} : {cardButton:opener});
        }
        close.onclick = dismiss;
        again.onclick = () => plan();
        dialog.oncancel = e => {
            e.preventDefault();
            if (!busy) (cancelRemoval || dismiss)();
        };
        dialog.showModal();
        function occurrence(meal) {
            const item = append(scroll,"article");
            append(item,"strong",slot(meal));
            const portions = meal.member_portions || [];
            const servings = meal.planned_servings ? count(meal.planned_servings,"serving") : "Servings not set";
            append(item,"p",servings + " · " + (portions.length ? portions.map(p =>
                (p.name || p.name_snapshot || "Member") + " × " + p.servings).join(" · ") : "Household"));
            if (meal.batch_id) append(item,"small","Prep batch · " + count(meal.batch_servings,"serving") +
                " · " + count(meal.batch_count,"meal"));
            if (meal.batch_notes && meal.batch_notes !== meal.prep_notes) append(item,"p",meal.batch_notes);
            if (meal.prep_notes) append(item,"p",meal.prep_notes);
            const actions = append(item,"div","","lp-meal-actions");
            const edit = append(actions,"button","Edit");
            edit.setAttribute("aria-label","Edit scheduled meal · " + slot(meal));
            edit.onclick = () => plan(meal);
            const remove = append(actions,"button","Remove","lp-delete");
            remove.setAttribute("aria-label","Remove from meal plan · " + slot(meal));
            const planner = append(actions,"a","View in Meal Planner");
            planner.href = canonical("/meal-planner?meal_week=" + meal.date);
            if (row.preview || opener.closest("#recipePreviewPage, [data-collection-actions]")) {
                planner.target = "_blank";
                planner.rel = "noopener";
            }
            remove.onclick = () => {
                cancelRemoval?.();
                actions.hidden = true;
                const confirmation = append(item,"div");
                append(confirmation,"p","Remove just this meal? Other dates, prep tasks and your shopping list will stay unchanged." +
                    (meal.batch_id ? " Manage the entire batch in Meal Planner." : ""));
                const buttons = append(confirmation,"div","","lp-meal-actions");
                const cancel = append(buttons,"button","Cancel");
                const confirm = append(buttons,"button","Remove this meal","lp-delete");
                cancel.onclick = cancelRemoval = () => {
                    confirmation.remove();
                    actions.hidden = false;
                    cancelRemoval = null;
                    error.hidden = true;
                    remove.focus({preventScroll:true});
                };
                cancel.focus();
                confirm.onclick = async () => {
                    if (busy) return;
                    busy = scroll.inert = again.disabled = close.disabled = true;
                    error.hidden = true;
                    try {
                        const result = await request("/api/meal-plan/" + encodeURIComponent(meal.id), null,
                            {method:"DELETE",headers:{"If-Match":'"' + meal.revision + '"'}});
                        busy = false;
                        dismiss();
                        saved(result, meal.date, false, "Scheduled meal removed.");
                    } catch (e) {
                        busy = scroll.inert = again.disabled = close.disabled = false;
                        error.hidden = false;
                        error.textContent = e.message;
                        cancel.focus({preventScroll:true});
                        window.dispatchEvent(new Event("recipe-cart-changed"));
                    }
                };
            };
        }
        try {
            const data = await request("/api/meal-plan/recipes",{urls:[row.url],library:true,active_only:true});
            if (!dialog.open) return;
            const meals = data.recipes[0]?.scheduled || [];
            status.textContent = meals.length ? count(meals.length,"upcoming meal") : "No upcoming meals.";
            meals.forEach(occurrence);
            const next = row.meal_plan?.next_occurrence;
            if (row.meal_plan?.occurrence_count !== meals.length ||
                next?.date !== meals[0]?.date || next?.meal_type !== meals[0]?.meal_type)
                window.dispatchEvent(new Event("recipe-cart-changed"));
        } catch (e) {
            status.textContent = e.message;
        }
    };

    window.openLibraryMealPlan = async function(chosen, {clearSelection, editing, cardButton, searchSession, discoveryOwner} = {}) {
        if (!chosen.length || document.getElementById("libraryMealPlan")) return;
        const opener = cardButton || document.activeElement;
        const dialog = append(document.body, "dialog");
        dialog.id = "libraryMealPlan";
        dialog.setAttribute("aria-labelledby","lp-title");
        dialog.innerHTML = `
            <header><h2 id="lp-title">Add to Meal Plan</h2><button class="lp-close" aria-label="Close">×</button></header>
            <div class="lp-scroll">
                <div class="lp-edit" hidden>
                    <div class="lp-mode" role="group" aria-label="Planning mode">
                        <button data-mode="together" aria-pressed="true">Plan together</button>
                        <button data-mode="separate" aria-pressed="false">Plan separately</button>
                    </div>
                    <p class="lp-hint"></p>
                    <div class="lp-layout">
                        <section class="lp-shared"><h3>Shared schedule</h3></section>
                        <div><section><h3>Selected recipes</h3><div class="lp-items"></div></section>
                        <section class="lp-shopping">
                            <label><input type="checkbox" checked data-shop> Add required ingredients to cart</label>
                            <label><input type="checkbox" checked data-pantry> Account for available pantry inventory</label>
                            <p>Planning a meal won’t deduct stock from your pantry.</p>
                        </section></div>
                    </div>
                </div>
                <section class="lp-review" hidden></section>
            </div>
            <footer><div role="alert" hidden></div><div class="lp-total" aria-live="polite">Loading recipes…</div>
                <div class="lp-actions"><button class="lp-back">Cancel</button>
                <button class="lp-apply" disabled>Review changes</button></div></footer>`;
        const find = selector => dialog.querySelector(selector);
        const error = find("[role=alert]"), total = find(".lp-total"), apply = find(".lp-apply");
        const back = find(".lp-back"), close = find(".lp-close"), scroll = find(".lp-scroll");
        const edit = find(".lp-edit"), review = find(".lp-review"), schedule = find(".lp-shared");
        const cart = find("[data-shop]"), pantry = find("[data-pantry]");
        const model = window.MealPlanSchedule, today = model.formatDate(new Date());
        let busy = false, separate = false, shared, entries, pending, position = 0;
        const active = () => entries.filter(entry => entry.action !== "skip");
        function dismiss() {
            if (busy) return;
            dialog.close();
            dialog.remove();
            if (opener?.isConnected) opener.focus({preventScroll:true});
        }
        function warn(message = "") {
            error.textContent = message;
            error.hidden = !message;
        }
        close.onclick = dismiss;
        dialog.oncancel = event => { event.preventDefault(); dismiss(); };
        back.onclick = () => {
            if (busy) return;
            if (!pending) return dismiss();
            pending = null;
            warn();
            review.hidden = true;
            edit.hidden = false;
            back.textContent = "Cancel";
            apply.textContent = "Review changes";
            scroll.scrollTop = position;
        };
        dialog.showModal();

        // Panels edit local drafts. All writes must go through the one batch confirmation.
        function panel(container, draft, meal) {
            const form = append(container, "form");
            form.addEventListener("submit", e => {e.preventDefault(); e.stopImmediatePropagation();}, true);
            const editor = new window.MealPlanPanel(form, {today, recipePreview:true, onSubmit:() => {}});
            editor.draft = draft;
            editor.ui.membersLoaded = true;
            if (meal) editor.edit = {scope:"meal", id:meal.id, title:meal.recipe_name};
            editor.options.onRender = update;
            editor.render(false);
            return editor;
        }
        function together(entry) {
            if (entry.servings !== null) return model.withMealServings(shared.draft, entry.servings);
            return shared.draft;
        }
        function current(entry) {
            if (entry.action === "adjust") return entry.adjustment;
            return separate ? entry.draft : together(entry);
        }
        function update(editor) {
            // Respect each card’s saved scale initially. A shared portions change
            // applies to every dish except explicit recipe overrides.
            if (editor === shared) {
                const d = shared.draft;
                if (d.portionMode === "family" || Object.values(d.householdDefaults).some(n => Number(n) !== shared.initial)
                    || Object.values(d.days).some(day => day.overrides.household)) {
                    for (const entry of entries) if (!entry.customAmount) entry.servings = null;
                }
            }
            const dates = new Set(), slots = new Set(), sizes = new Set();
            let incomplete = false;
            for (const entry of active()) {
                const summary = model.summary(current(entry));
                const meals = summary.days.flatMap(day => day.meals.map(m => ({...m, date:day.date})));
                const servings = new Set(meals.map(m => m.planned_servings));
                for (const meal of meals) {
                    dates.add(meal.date);
                    slots.add(meal.date + meal.meal_type);
                    sizes.add(meal.planned_servings);
                }
                incomplete ||= !summary.valid;
                const ui = (separate || entry.action === "adjust" ? entry.editor : shared)?.ui;
                incomplete ||= ui?.loading || (current(entry).portionMode === "family" && ui?.memberReview.length > 0);
                entry.when.textContent = !summary.valid ? summary.errors[0] :
                    slot(meals[0]) + (meals.length > 1 ? ` + ${meals.length-1} more` : "") +
                    (separate || entry.action === "adjust" ? ` · ${count(summary.totalServings, "serving")} total` : "");
                if (document.activeElement !== entry.amount) entry.amount.value = servings.size === 1 ? meals[0].planned_servings : "";
                entry.reset.hidden = entry.servings === null;
                entry.minus.disabled = Number(entry.amount.value) <= 1;
            }
            const n = active().length;
            schedule.hidden = separate || !entries.some(e => e.action === "add");
            find(".lp-layout").classList.toggle("lp-single", schedule.hidden);
            total.textContent = [count(n,"recipe"), count(dates.size,"day"), count(slots.size,"meal"),
                sizes.size && !incomplete ? (sizes.size === 1 ? count([...sizes][0],"serving") + " each" :
                    `${Math.min(...sizes)}–${Math.max(...sizes)} servings per dish`) : ""].filter(Boolean).join(" · ");
            apply.disabled = busy || !n || incomplete;
            if (!busy) warn();
        }
        function mount(entry) {
            const adjust = entry.action === "adjust";
            const independent = adjust || separate;
            entry.details.hidden = entry.action === "skip";
            if (entry.details.hidden) entry.when.textContent = "Skipped";
            entry.step.hidden = independent || !!cardButton;
            entry.options.hidden = adjust || !entry.recipe.ingredient_requirements.length;
            entry.target.hidden = !!editing || !adjust || entry.recipe.scheduled.length === 1;
            entry.custom.hidden = !independent;
            entry.custom.replaceChildren();
            entry.editor = null;
            if (!independent || entry.details.hidden) return;
            if (adjust) {
                const meal = entry.recipe.scheduled.find(m => m.id === entry.target.value);
                if (entry.adjustment?.edit.id !== meal.id) {
                    entry.adjustment = model.fromSaved({meal}, "meal", shared.draft);
                }
            }
            const details = append(entry.custom,"details");
            append(details, "summary", adjust ? "Adjust scheduled meal" : "Edit schedule");
            details.open = adjust || entry.open;
            details.ontoggle = () => {
                if (!adjust) entry.open = details.open;
                if (details.open && !details.querySelector("form")) {
                    entry.editor = panel(details, current(entry), adjust && entry.adjustment.edit);
                    if (!adjust && entries.filter(e => e.action === "add").length > 1) {
                        const copy = append(details,"button","Copy schedule to other recipes","lp-copy");
                        copy.onclick = () => {
                            if (!confirm("Replace dates, portions, notes and prep tasks for all other new recipes?")) return;
                            for (const other of entries) {
                                if (other === entry || other.action !== "add") continue;
                                other.draft = structuredClone(entry.draft);
                                mount(other);
                            }
                            update();
                        };
                    }
                }
            };
        }
        function addRow(entry, index) {
            const {recipe, row} = entry;
            const item = append(find(".lp-items"), "article");
            const head = append(item, "div", "", "lp-head");
            thumbnail(head, recipe, recipe.image_url || row.image);
            const title = append(head,"div");
            append(title,"strong",recipe.name);
            entry.when = append(title,"small");
            const remove = append(head,"button","×","lp-remove");
            remove.hidden = !!editing || !!cardButton;
            remove.setAttribute("aria-label","Remove " + recipe.name + " from plan");
            remove.onclick = () => {
                entries.splice(entries.indexOf(entry),1);
                item.remove();
                if (!entries.length) return dismiss();
                update();
            };
            if (row.review) append(item, "small", `Food Review · ${row.review} to check` +
                (row.conflicts ? ` · ${row.conflicts} conflicts` : ""), "lp-warning");
            if (recipe.scheduled.length && !editing) {
                const last = recipe.scheduled.find(m => m.date >= today) || recipe.scheduled.at(-1);
                append(item,"small",`Already planned · ${slot(last)}` + (recipe.scheduled.length > 1 ?
                    ` + ${recipe.scheduled.length - 1} more` : ""), "lp-warning");
                const action = append(item,"select");
                action.setAttribute("aria-label","Plan for " + recipe.name);
                action.add(new Option("Schedule again","add"));
                action.add(new Option("Adjust existing plan","adjust"));
                action.add(new Option("Skip","skip"));
                action.onchange = () => {entry.action = action.value; mount(entry); update();};
            }
            entry.details = append(item,"div");
            entry.target = append(entry.details,"select");
            entry.target.setAttribute("aria-label","Choose scheduled meal for " + recipe.name);
            for (const m of recipe.scheduled) entry.target.add(new Option(slot(m),m.id));
            entry.target.value = (recipe.scheduled.find(m => m.date >= today) || recipe.scheduled.at(-1))?.id || "";
            if (editing) {
                entry.action = "adjust";
                entry.target.value = editing.id;
            }
            entry.target.onchange = () => {mount(entry); update();};
            entry.step = append(entry.details,"div","","lp-servings");
            append(entry.step,"span","Servings per meal");
            entry.reset = append(entry.step,"button","Reset","lp-reset");
            const stepper = append(entry.step,"div","","lp-stepper");
            entry.minus = append(stepper,"button","−");
            entry.amount = append(stepper,"input");
            Object.assign(entry.amount, {type:"number",min:"0.01",step:"any",placeholder:"Varies",inputMode:"decimal"});
            const plus = append(stepper,"button","+");
            for (const [control, label] of [[entry.minus,"Decrease servings"],[entry.amount,"Servings"],[plus,"Increase servings"]])
                control.setAttribute("aria-label", label + " for " + recipe.name);
            const set = value => { entry.servings = value; entry.customAmount = value !== null; update(); };
            entry.reset.onclick = () => set(null);
            entry.minus.onclick = () => set(Math.max(1, Number(entry.amount.value)-1));
            plus.onclick = () => set(Number(entry.amount.value)+1);
            entry.amount.oninput = () => set(entry.amount.value);
            entry.options = append(entry.details,"details");
            entry.options.dataset.mealIngredientOptions = "";
            append(entry.options,"summary","Ingredient choices");
            append(entry.options,"div").dataset.mealIngredientOptionList = "";
            window.renderMealPlannerIngredientOptions({dataset:{ingredientRequirements:JSON.stringify(recipe.ingredient_requirements)}}, item, "library"+index);
            entry.custom = append(entry.details,"div");
            mount(entry);
        }
        function chooseMode(mode) {
            if (separate === (mode === "separate")) return;
            separate = !separate;
            for (const button of dialog.querySelectorAll("[data-mode]")) button.setAttribute("aria-pressed",button.dataset.mode === mode);
            find(".lp-hint").textContent = separate ? "Open a recipe to change its dates, meals or portions." :
                "Use one schedule for all dishes. Adjust servings for each recipe below.";
            for (const entry of entries) {
                if (separate && !entry.draft) entry.draft = structuredClone(together(entry));
                mount(entry);
            }
            update();
        }
        function batch(entry) {
            const meal = entry.adjustment?.edit;
            const body = model.payload(current(entry));
            const row = {recipe_url:entry.recipe.url, ...body};
            if (entry.action === "adjust") {
                row.adjust_id = meal.id;
                row.revision = entry.recipe.scheduled.find(m => m.id === meal.id).revision;
                row.allocations[0].prep_notes = body.prep_notes;
            } else {
                row.ingredient_option_selections = window.collectMealPlannerIngredientOptionSelections(entry.options);
                if (body.allocations.some(a => entry.recipe.scheduled.some(m => m.date === a.date && m.meal_type === a.meal_type))) {
                    throw Error(entry.recipe.name + " is already scheduled for that meal. Choose a different time, adjust the existing plan or skip it.");
                }
            }
            return row;
        }
        function showReview(data) {
            position = scroll.scrollTop;
            edit.hidden = true;
            review.hidden = false;
            review.replaceChildren();
            append(review,"h3","Review your meal plan");
            const included = active();
            for (const [i, row] of pending.batches.entries()) {
                const section = append(review,"article");
                append(section,"strong",included[i].recipe.name + (row.adjust_id ? " · Adjust existing" : ""));
                for (const a of row.allocations) {
                    const parts = a.member_portions;
                    const servings = parts ? model.sum(parts.map(p => Number(p.servings))) : a.planned_servings;
                    append(section,"div",`${slot(a)} · ${count(servings,"serving")}`);
                    if (parts) append(section,"small",parts.map(p =>
                        (current(included[i]).members.find(m => m.id === p.member_id)?.name || "Member") + " × " + p.servings).join(" · "));
                    if (a.prep_notes && a.prep_notes !== row.prep_notes) append(section,"small",a.prep_notes);
                }
                if (row.prep_notes) append(section,"small",row.prep_notes);
                for (const prep of row.prep_steps) append(section,"small",prep.date + " · " + prep.instruction);
                const {review:checks, conflicts} = included[i].row;
                if (checks) append(section,"small",`Food Review · ${checks} to check` +
                    (conflicts ? ` · ${conflicts} conflicts` : ""), "lp-warning");
            }
            append(review,"h3",pending.cart ? "Shopping cart" : "Meal plan only");
            append(review,"p",!pending.cart ? "No ingredients will be added to the cart." :
                pending.pantry ? "Totals include items already in your cart. Pantry stock is applied once." :
                    "These recipes use their full quantities. Existing items keep their pantry settings.");
            for (const text of data.warnings) append(review,"p",text,"lp-warning");
            for (const row of data.lines) {
                const line = append(review,"article","","lp-line");
                append(line,"strong",row.name);
                append(line,"strong",row.covered ? "Covered" : row.buy ? "Buy " + row.buy : "Check amount");
                append(line,"small",[row.need && "Need " + row.need, pending.pantry && row.have && "Have " + row.have,
                    row.reason].filter(Boolean).join(" · "));
                if (row.sources.length > 1) {
                    const details = append(line,"details");
                    append(details,"summary",count(row.sources.length,"source"));
                    for (const source of row.sources) append(details,"small",
                        (source.existing ? "In cart · " : "") + source.label + " · " + source.quantity);
                }
            }
            scroll.scrollTop = 0;
            back.textContent = "Back";
            apply.textContent = pending.batches.some(b => b.adjust_id) ? "Save changes" : "Add to Meal Plan";
        }
        apply.onclick = async () => {
            if (busy) return;
            busy = true;
            warn();
            apply.disabled = close.disabled = back.disabled = scroll.inert = true;
            const label = apply.textContent;
            apply.textContent = pending ? "Saving…" : "Reviewing…";
            try {
                if (pending) {
                    const result = await request(endpoint, pending);
                    const date = pending.batches.flatMap(b => b.allocations.map(a => a.date)).sort()[0];
                    busy = false;
                    dismiss();
                    clearSelection?.(pending.batches.map(row => row.recipe_url));
                    saved(result, date, pending.batches.some(b => b.adjust_id));
                } else {
                    const body = {library_action:"review", batches:active().map(batch), active_only:!!editing,
                        request_id:Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,"0")).join(""),
                        cart:cart.checked, pantry:cart.checked && pantry.checked};
                    if (searchSession) body.search_session = searchSession;
                    if (discoveryOwner) body.discovery_owner = discoveryOwner;
                    const data = await request(endpoint,body);
                    pending = {...body, library_action:"save", review_token:data.review_token};
                    showReview(data);
                }
            } catch (e) {
                apply.textContent = label;
                warn(e.message || "Could not save your plan. Please try again.");
            } finally {
                busy = false;
                apply.disabled = close.disabled = back.disabled = scroll.inert = false;
                apply.focus({preventScroll:true});
            }
        };
        try {
            if (cardButton) {
                // The card has its own cart action. Let the user opt into doing both.
                cart.checked = false;
                pantry.disabled = true;
                find(".lp-mode").hidden = find(".lp-hint").hidden = true;
                schedule.querySelector("h3").textContent = "Schedule";
                const recipe = find(".lp-items").parentElement;
                recipe.querySelector("h3").hidden = true;
                // Put the recipe and any food warnings first on small screens.
                schedule.before(recipe);
                find(".lp-layout").classList.add("lp-card");
            }
            if (editing) {
                find("#lp-title").textContent = "Edit scheduled meal";
                find(".lp-mode").hidden = find(".lp-hint").hidden = true;
                find(".lp-items").previousElementSibling.textContent = slot(editing);
                dialog.classList.add("lp-adjust");
            }
            const [data, family] = await Promise.all([request("/api/meal-plan/recipes",
                {urls:chosen.map(row => row.url),library:true,active_only:!!(editing || cardButton)}),
                request("/api/meal-plan/members")]);
            if (!dialog.open) return;
            entries = chosen.map((row,i) => {
                const recipe = row.preview ? data.recipes[0] : data.recipes.find(r => r.url === row.url);
                if (!recipe) throw Error(row.name + " is no longer available. Refresh Recipes and try again.");
                if (editing) {
                    const meal = recipe.scheduled.find(m => m.id === editing.id);
                    if (!meal || meal.revision !== editing.revision)
                        throw Error("This meal changed. Reopen the schedule to review it.");
                    cart.checked = meal.in_cart;
                    pantry.checked = !meal.buy_full;
                    pantry.disabled = !cart.checked;
                }
                const servings = Number((Number(row.base_serving_count || recipe.default_servings) * (row.quantity || 1)).toPrecision(12));
                return {recipe,row,action:"add",initial:servings,servings:null,open:i === 0};
            });
            shared = panel(schedule,model.create({today,servings:entries[0].initial,members:family.members,groups:family.groups}));
            shared.initial = entries[0].initial;
            for (const entry of entries) if (entry.initial !== entries[0].initial) entry.servings = entry.initial;
            entries.forEach(addRow);
            find(".lp-hint").textContent = "Use one schedule for all dishes. Adjust servings for each recipe below.";
            for (const button of dialog.querySelectorAll("[data-mode]")) button.onclick = () => chooseMode(button.dataset.mode);
            cart.onchange = () => { pantry.disabled = !cart.checked; };
            edit.hidden = false;
            update();
        } catch (e) {
            total.textContent = "";
            warn(e.message);
        }
    };
})();
