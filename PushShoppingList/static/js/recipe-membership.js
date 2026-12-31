// Shared controls for Home, the Recipes library and the standalone recipe preview.
window.RecipeMembership = (() => {
    "use strict";
    const {valid, watch, scheduleLabel} = window.RecipeCardStatus;

    function bind(card, row) {
        const schedule = card.querySelector(".rl-scheduled");
        const plan = row.meal_plan;
        schedule.hidden = false;
        schedule.classList.toggle("in-plan", !!plan);
        if (!plan) {
            schedule.querySelector("small").textContent = "";
            schedule.setAttribute("aria-label", "Add to meal plan · " + row.name);
        } else {
            const when = scheduleLabel(plan);
            schedule.querySelector("small").textContent = when;
            schedule.setAttribute("aria-label", "In meal plan · " + row.name + " · " + when);
        }
        const direct = row.cart?.direct;
        const planned = row.cart?.planned;
        const action = card.querySelector(".rl-cart");
        const label = direct || planned ? "In cart" : "Add to cart";
        action.querySelector("span").textContent = label;
        action.classList.toggle("in-cart", !!(direct || planned));
        action.setAttribute("aria-label", label + " · " + row.name);
        action.title = direct ? "Adjust or remove these ingredients" :
            planned ? "Review meal plan ingredients or add an extra batch" : "Review ingredients";
        if (row.preview) {
            action.ariaHasPopup = direct || planned ? "dialog" : null;
            if (!direct && !planned) action.title = "Add the displayed ingredients to your shopping list";
        }
    }

    function display(group, value, {failed = false, changed = false, accountMessage = "Account changed. Reload this recipe."} = {}) {
        const notice = group.querySelector('.rl-membership-status');
        const retry = notice.querySelector('button');
        const focus = retry === document.activeElement;
        notice.hidden = !!value && !failed;
        retry.hidden = changed || !failed;
        notice.querySelector('span').textContent = changed ? accountMessage :
            failed ? 'Couldn’t check meal plan and cart.' : 'Checking meal plan and cart…';
        if (value) bind(group, {...value, name:group.dataset.recipeName});
        for (const button of group.querySelectorAll('.rl-cart,.rl-scheduled')) {
            button.hidden = !value;
            button.disabled = failed;
        }
        if (focus && notice.hidden) group.querySelector('.rl-scheduled').focus({preventScroll:true});
    }

    function dialogFor(dialog, title) {
        const content = dialog.querySelector(".rl-review-body");
        const status = dialog.querySelector('[role="status"]');
        const apply = dialog.querySelector("[data-apply]");
        dialog.querySelector("h3").textContent = title;
        content.replaceChildren();
        status.textContent = "";
        apply.disabled = true;
        // Recipes reuses this dialog for cart details, bulk changes and cookbook moves.
        apply.hidden = false;
        dialog.querySelector("[data-open-list]").hidden = true;
        dialog.querySelector("footer [data-close]").textContent = "Cancel";
        const closeButtons = dialog.querySelectorAll("[data-close]");
        for (const close of closeButtons) close.onclick = () => dialog.close();
        function busy(value) {
            dialog.oncancel = value ? event => event.preventDefault() : null;
            for (const close of closeButtons) close.disabled = value;
            content.inert = value;
            apply.disabled = value;
        }
        const append = (parent, tag, text, cls) => {
            const el = document.createElement(tag);
            if (text) el.textContent = text;
            if (cls) el.className = cls;
            parent.append(el);
            return el;
        };
        return {dialog, content, status, apply, busy, append};
    }

    const scoped = url => window.withCanonicalViewerUserId?.(url) || url;

    function cartBreakdown(parent, row, lines, append) {
        const {direct, planned} = row.cart;
        const head = append(parent,"div","","rl-contribution");
        if (row.image) {
            const image = append(head,"img");
            image.alt = "";
            image.onerror = () => image.remove();
            image.src = row.image;
        }
        const title = append(head,"div");
        append(title,"strong",row.name);
        const base = row.base_serving_count;
        const portions = n => formatRecipeScaledNumber(n) + (n === 1 ? " serving" : " servings");
        if (base) append(title,"small","Original recipe · " + portions(base));
        if (direct) {
            append(title,"small","Direct · " + formatRecipeScaledNumber(row.quantity) + "×" +
                (base ? " · " + portions(base * row.quantity) : ""));
        }
        if (planned) {
            const note = append(parent,"p","Meal plan quantities are protected. ");
            const link = append(note,"a","Manage in Meal Planner");
            link.href = scoped("/meal-planner" + (row.meal_plan ? "?meal_week=" + row.meal_plan.next_occurrence.date : ""));
            link.target = "_blank";
            link.rel = "noopener";
        }
        const details = append(parent,"div","","rl-review-lines");
        append(details,"h4","Current ingredients");
        if (!lines.length) append(details,"small","Open the shopping list for the current quantities.");
        for (const line of lines) {
            const item = append(details,"div");
            append(item,"strong",line.name);
            append(item,"b",line.buy ? "Buy " + line.buy : "Check amount");
            append(item,"small",line.sources.map(s =>
                (s.planned ? "Meal plan" : "Direct") + " · " + (s.quantity || "Check amount")).join("  /  "));
            append(item,"small",["Cart total", line.have && "Have " + line.have,
                line.need && "Need " + line.need, line.reason].filter(Boolean).join(" · "));
        }
    }

    function ingredientPicker(item, append, review) {
        const element = append(item, "div", "", "rl-ingredient-picker");
        const label = append(element, "label", "Ingredients to add");
        const mode = append(label, "select");
        const hint = append(element, "small");
        const checks = append(element, "div");
        const options = new Map();
        let choice = "auto";
        for (const [id, text] of [["all","All ingredients"],["missing","Only missing ingredients"],["selected","Selected ingredients"]])
            mode.add(new Option(text, id));
        mode.disabled = true;
        mode.onchange = () => {
            choice = mode.value;
            checks.hidden = choice !== "selected";
            review();
        };
        checks.onchange = review;
        function selection() {
            const data = {ingredient_mode:choice};
            if (choice === "selected")
                data.selected_items = [...options].filter(([, box]) => box.checked).map(([key]) => key);
            return data;
        }
        function render(result) {
            mode.disabled = false;
            mode.value = result.ingredient_mode;
            checks.hidden = mode.value !== "selected";
            const uncertain = result.options.some(row => row.check);
            hint.textContent = uncertain ? "Check amounts or matches. Uncertain items are included in missing ingredients." :
                "Only missing ingredients is recommended. Buy amounts account for your pantry and current cart.";
            hint.classList.toggle("rl-warning", uncertain);
            const keys = new Set(result.options.map(row => row.key));
            for (const [key, box] of options) if (!keys.has(key)) {
                box.parentElement.remove();
                options.delete(key);
            }
            for (const row of result.options) {
                if (!options.has(row.key)) {
                    const line = append(checks, "label");
                    const box = append(line, "input");
                    box.type = "checkbox";
                    options.set(row.key, box);
                    append(line, "span");
                }
                const box = options.get(row.key);
                box.checked = result.selected_items.includes(row.key);
                box.nextElementSibling.textContent = row.name +
                    (row.check ? " · Check amount" : row.enough ? " · In pantry" : "");
            }
        }
        return {element, selection, render};
    }

    async function openCart(element, chosen, action, {onSaved, opener, searchSession, discoveryOwner}) {
        if (!chosen.length || element.open) return;
        const showDetails = action === "details";
        const removing = action === "remove";
        const {dialog,content,status,apply,busy,append} = dialogFor(element,
            showDetails ? "In cart" : removing ? "Remove from cart" : action === "add" ? "Add to shopping cart" : "Review shopping cart");
        let timer, token, revision = 0, currentLines;
        const controller = new AbortController();
        dialog.addEventListener("close", () => {
            clearTimeout(timer);
            revision++;
            controller.abort();
            if (opener?.isConnected) opener.focus({preventScroll:true});
        }, {once:true, signal:controller.signal});
        apply.onclick = null;
        apply.textContent = removing ? "Remove from cart" : "Update cart";
        const open = dialog.querySelector("[data-open-list]");
        function showReviewOnly(value) {
            if (!showDetails) return;
            open.hidden = !value || chosen[0].chooseIngredients;
            apply.hidden = value;
            dialog.querySelector("footer [data-close]").textContent = value ? "Close" : "Cancel";
        }
        if (showDetails) {
            const row = chosen[0];
            status.textContent = "Loading cart and pantry…";
            showReviewOnly(true);
            open.onclick = event => {
                // The drawer's outside-click listener would close it again on mobile.
                event.stopPropagation();
                controller.abort();
                clearTimeout(timer);
                dialog.close();
                window.shoppingWorkspace.openCurrent();
            };
            dialog.showModal();
            try {
                const response = await fetch(scoped("/api/recipe-library/cart?recipe_url=" + encodeURIComponent(row.url)),
                    {cache:"no-store",signal:controller.signal});
                const data = await response.json();
                if (!dialog.open || controller.signal.aborted) return;
                if (!response.ok || !data.ok) throw Error(data.error || "Unable to load this recipe.");
                if (!data.cart.direct && !data.cart.planned) {
                    status.textContent = "This recipe is no longer in your cart.";
                    onSaved();
                    return;
                }
                row.cart = data.cart;
                row.quantity = data.cart.quantity;
                row.base_serving_count = data.base_serving_count;
                currentLines = data.lines;
            } catch (error) {
                if (!controller.signal.aborted) status.textContent = "Couldn’t load quantities. Reopen the cart to retry.";
                return;
            }
        }
        const recipes = [];
        if (!showDetails) append(content, "p", removing
            ? "Only direct recipe quantities will be removed. Your recipes, manual items and meal plans stay saved."
            : "Review quantities for your current shopping list. Original recipes stay unchanged.");
        const list = append(content, "div", "", "rl-review-recipes");
        const totals = append(content, "div", "", "rl-review-lines");
        let picker;
        const payload = () => recipes.filter(r => r.action !== "skip").map(({url,action,quantity}) =>
            ({url,action,quantity,...(action === "add" && picker ? picker.selection() : {})}));
        async function send(endpoint, body) {
            if (searchSession) body.search_session = searchSession;
            if (discoveryOwner) body.discovery_owner = discoveryOwner;
            const response = await fetch(scoped("/api/recipe-library/cart/" + endpoint), {
                method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
                signal:controller.signal
            });
            const result = await response.json();
            if (!response.ok || !result.ok) throw new Error(result.error || "Unable to update cart.");
            return result;
        }
        function review() {
            const generation = ++revision;
            clearTimeout(timer);
            apply.disabled = true;
            totals.replaceChildren();
            const active = payload();
            showReviewOnly(!active.length);
            if (showDetails) apply.textContent = active[0]?.action === "remove" ? "Remove from cart" : "Update cart";
            if (!active.length) {
                status.textContent = showDetails ? "" : removing ? "No direct quantities to remove." : "Choose a recipe to add or adjust.";
                return;
            }
            if (active.some(r => !(r.quantity > 0 && r.quantity <= 1000))) {
                status.textContent = "Choose a positive amount up to 1,000 batches.";
                return;
            }
            status.textContent = "Checking cart and pantry…";
            timer = setTimeout(async () => {
                try {
                    const result = await send("review",{recipes:active});
                    if (!dialog.open || revision !== generation) return;
                    token = result.token;
                    if (result.options) {
                        picker.render(result);
                        if (!result.selected_items.length) {
                            status.textContent = result.ingredient_mode === "missing" ?
                                "Your pantry covers these ingredients." : "Choose at least one ingredient.";
                            return;
                        }
                    }
                    if (result.lines.length) {
                        append(totals, "h4", "Cart totals after changes");
                        for (const line of result.lines) {
                            const el = append(totals, "div");
                            append(el, "strong", line.name);
                            append(el, "b", line.buy ? "Buy " + line.buy : "Check amount");
                            append(el, "small", "Have " + line.have + " · Need " + line.need + (line.reason ? " · " + line.reason : ""));
                        }
                    }
                    status.textContent = active.length + (active.length === 1 ? " recipe" : " recipes") +
                        " · " + result.added + (result.added === 1 ? " new item" : " new items") +
                        " · " + result.removed + " removed";
                    if (showDetails && active[0].action === "remove")
                        status.textContent = "Only this recipe’s direct quantities will be removed. Other recipes, manual items and meal plans stay in the cart.";
                    apply.disabled = false;
                } catch (error) {
                    if (revision === generation) status.textContent = error.message;
                }
            }, 180);
        }
        for (const row of chosen) {
            const {direct, planned} = row.cart || {};
            const item = append(list,"section");
            if (showDetails) cartBreakdown(item, row, currentLines, append);
            else {
                append(item,"strong",row.name);
                if (planned) append(item,"small","Meal plan quantities are kept separately.");
            }
            if (removing && !direct) {
                append(item,"small","No direct quantity to remove.");
                continue;
            }
            if (!removing && !direct && !(row.has_ingredients ?? Object.keys(row.ingredients || {}).length)) {
                append(item,"small","No ingredients available. Complete this recipe first.");
                continue;
            }
            if (row.review && !removing) append(item,"small","Food Review · " + row.review +
                " to check" + (row.conflicts ? " · " + row.conflicts + " conflicts" : ""), "rl-warning");
            const base = row.base_serving_count || 1;
            const current = row.quantity || 1;
            const entry = {url:row.url, quantity:current, action:removing ? "remove" :
                showDetails ? "skip" :
                direct ? (action === "add" ? "skip" : action === "another" ? "another" : "adjust") :
                planned ? "skip" : "add"};
            recipes.push(entry);
            if (removing) {
                append(item,"small","Remove " + formatRecipeScaledNumber(current) + "× from this list");
                continue;
            }
            const fields = append(item,"div","","rl-cart-fields");
            if (showDetails) item.querySelector(".rl-review-lines").before(fields);
            const select = append(fields,"select");
            select.setAttribute("aria-label","Shopping action for " + row.name);
            const choices = direct ? {skip:"Already in cart · Skip",adjust:"Adjust quantity",another:"Add another batch",remove:"Remove from cart"}
                : {add:planned ? "Add extra quantity" : "Add to cart",skip:planned ? "Meal plan · Skip" : "Skip"};
            if (showDetails) choices.skip = "Review ingredients";
            for (const [value,title] of Object.entries(choices)) select.add(new Option(title,value));
            select.value = entry.action;
            const label = append(fields,"label",row.base_serving_count ? "Servings" : "Batches");
            const field = append(label,"input");
            field.type = "number";
            field.inputMode = "decimal";
            field.min = "0";
            field.step = "any";
            field.max = String(base*1000);
            function display() {
                entry.action = select.value;
                entry.quantity = current + Number(entry.action === "another");
                field.value = formatRecipeScaledNumber(entry.quantity * base);
                field.disabled = !["add","adjust"].includes(entry.action);
                if (showDetails) label.hidden = field.disabled;
            }
            display();
            if (row.chooseIngredients && !direct && chosen.length === 1) {
                picker = ingredientPicker(item, append, review);
                picker.element.hidden = entry.action !== "add";
            }
            select.onchange = () => {
                display();
                if (picker) picker.element.hidden = entry.action !== "add";
                review();
            };
            field.oninput = () => { entry.quantity = field.valueAsNumber / base; review(); };
        }
        apply.onclick = async () => {
            busy(true);
            try {
                const applied = payload();
                const result = await send("apply", {recipes:applied, token});
                dialog.close();
                for (const badge of document.querySelectorAll("[data-shopping-list-count]")) badge.textContent = result.list_count;
                await Promise.allSettled([onSaved(applied.map(row => row.url)), window.shoppingWorkspace?.refresh(),
                    window.shoppingList?.ready() && window.shoppingList.refresh()]);
            } catch (error) {
                status.textContent = error.message;
            } finally {
                busy(false);
                if (dialog.open) apply.disabled = true;
            }
        };
        if (!dialog.open) dialog.showModal();
        review();
    }

    // Only use the clicked card's saved recipe, including when inside a different preview.
    function openCard(row, button, dialog, onSaved) {
        const parent = button.closest("#recipeDiscovery[open]");
        if (button.disabled || !button.isConnected ||
            [...document.querySelectorAll("dialog[open]")].some(other => other !== parent)) return;
        if (button.dataset.action === "schedule") {
            if (row.meal_plan) return window.openRecipeSchedule(row, button);
            return window.openLibraryMealPlan([row], {cardButton:button});
        }
        // Cart details fetch a fresh snapshot. Don't change the source row before
        // the library has compared its old and new filter membership.
        return openCart(dialog, [{...row}], row.cart.direct || row.cart.planned ? "details" : "add",
            {opener:button, onSaved});
    }

    return {valid, bind, display, watch, dialogFor, openCart, openCard};
})();
