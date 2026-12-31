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
        const more = dialog.querySelector(".rl-more-actions");
        const quantity = dialog.querySelector("footer .rl-quantity");
        const meta = dialog.querySelector(".rl-review-meta");
        dialog.querySelector("header img")?.remove();
        more.querySelector("select")?.remove();
        quantity.replaceChildren();
        more.hidden = quantity.hidden = meta.hidden = true;
        content.inert = more.inert = quantity.inert = false;
        content.classList.remove("rl-removing");
        dialog.removeAttribute("data-cart-mode");
        dialog.querySelector("h3").textContent = title;
        content.replaceChildren();
        content.scrollTop = 0;
        status.textContent = "";
        apply.disabled = true;
        apply.onclick = null;
        // Recipes reuses this dialog for cart details, bulk changes and cookbook moves.
        apply.hidden = false;
        const open = dialog.querySelector("[data-open-list]");
        open.hidden = true;
        open.disabled = false;
        open.onclick = null;
        const cancel = dialog.querySelector("footer [data-close]");
        cancel.textContent = "Cancel";
        cancel.hidden = false;
        const closeButtons = dialog.querySelectorAll("[data-close]");
        for (const close of closeButtons) {
            close.disabled = false;
            close.onclick = () => dialog.close();
        }
        function busy(value) {
            dialog.oncancel = value ? event => event.preventDefault() : null;
            for (const close of closeButtons) close.disabled = value;
            content.inert = more.inert = quantity.inert = value;
            apply.disabled = value;
        }
        const append = (parent, tag, text, cls) => {
            const el = document.createElement(tag);
            if (text) el.textContent = text;
            if (cls) el.className = cls;
            parent.append(el);
            return el;
        };
        return {dialog, content, status, apply, busy, append, more, quantity, meta, cancel};
    }

    const scoped = url => window.withCanonicalViewerUserId?.(url) || url;

    function recipeHeading(dialog, meta, row, caption) {
        dialog.querySelector("h3").textContent = row.name;
        if (row.image) {
            const image = document.createElement("img");
            image.alt = "";
            image.onerror = () => image.remove();
            dialog.querySelector("header").prepend(image);
            image.src = row.image;
        }
        meta.hidden = false;
        meta.querySelector("[data-caption]").textContent = caption;
        const base = row.base_serving_count;
        const portions = n => formatRecipeScaledNumber(n) + (n === 1 ? " serving" : " servings");
        const direct = row.cart?.direct;
        meta.querySelector("[data-yield]").textContent = base && (!direct || row.quantity !== 1)
            ? portions(base) + " per batch" : "";
        meta.querySelector("[data-portions]").textContent = direct
            ? "Direct · " + formatRecipeScaledNumber(row.quantity) + "×" + (base ? " · " + portions(base * row.quantity) : "")
            : "";
    }

    // The pantry service reconciles stock across the whole list. Never scale a
    // purchase locally or assume that the recipe quantity is the amount to buy.
    function renderLines(parent, lines, append, addEditor, projected = false) {
        const icons = parent.closest("dialog").querySelector("[data-review-icons]").content;
        const icon = key => icons.querySelector("[data-" + key + "] svg").cloneNode(true);
        const groups = {check:[], buy:[], covered:[]};
        for (const line of lines) {
            groups[!line.buy ? "check" : line.covered ? "covered" : "buy"].push(line);
        }
        for (const [kind, title] of [["check","Needs review"],["buy","To buy"],["covered","Already covered"]]) {
            const rows = groups[kind];
            if (!rows.length) continue;
            const group = append(parent,"div","","rl-line-group rl-" + kind);
            const heading = append(group,"div","","rl-line-heading");
            const label = append(heading,"h4",title + " (" + rows.length + ")");
            label.prepend(icon(kind));
            const checking = kind === "check";
            const hasSources = rows.some(line => line.sources?.length);
            append(heading,"span",checking && hasSources ? "This recipe" : "Whole list");
            if (group === parent.querySelector(".rl-line-group"))
                append(group,"small",checking ? "Select an ingredient to confirm or change the list total." :
                    "Select an ingredient to change its total or remove it.", "rl-edit-hint");
            for (const line of rows) {
                const item = append(group,"details");
                const summary = append(item,"summary");
                const name = append(summary,"span");
                append(name,"strong",line.name);
                if (line.cart_only) append(name,"small","Added to cart only","rl-confirmed");
                if (line.edit?.confirmed) {
                    const total = line.need === line.buy ? "" : " · " + line.need + " total";
                    append(name,"small","Confirmed" + total,"rl-confirmed");
                }
                const sources = line.sources || [];
                const single = sources.length === 1 && !sources[0].planned && sources[0].quantity;
                const amount = append(summary,"span","","rl-line-amount");
                if (checking && single) amount.textContent = single;
                else {
                    if (single) append(name,"small",single + " for this recipe");
                    else for (const source of sources) append(name,"small",
                        (source.planned ? "Meal plan" : "Direct") + " · " + (source.quantity || "Check amount"));
                    amount.textContent = checking ? (sources.length ? "" : "Check amount")
                        : kind === "covered" ? "No purchase needed" : (projected ? "Buy " : "") + line.buy;
                }
                amount.append(icon("expand"));
                const detail = append(item,"div","","rl-breakdown");
                for (const [key, value] of [["Whole list needs",line.need],["In pantry",line.have],["To buy",line.buy]]) {
                    if (value) append(append(detail,"div",key),"span",value);
                }
                if (line.reason) append(detail,"p",line.reason);
                if (line.edit) {
                    item.dataset.quantityId = line.edit.id;
                    item.ontoggle = () => {
                        if (!item.open) return;
                        if (!detail.querySelector(".rl-total-editor")) addEditor(item, detail, line);
                        item.scrollIntoView({block:"nearest"});
                    };
                }
            }
        }
    }

    function quantityControl(container, row, index, append, onInput) {
        const unit = row.base_serving_count ? "Servings" : "Batches";
        const label = append(container,"label",unit);
        const stepper = append(container,"div","","rl-cart-stepper");
        const dialog = container.closest("dialog");
        stepper.append(dialog.querySelector("[data-stepper]").content.cloneNode(true));
        const field = stepper.querySelector("input");
        field.id = dialog.getAttribute("aria-labelledby") + "-quantity-" + index;
        label.htmlFor = field.id;
        field.max = String((row.base_serving_count || 1) * 1000);
        const buttons = stepper.querySelectorAll("button");
        function limits() {
            buttons[0].disabled = !(field.valueAsNumber > 1);
            buttons[1].disabled = field.valueAsNumber >= Number(field.max);
        }
        field.oninput = () => { limits(); onInput(field.valueAsNumber); };
        for (const button of buttons) {
            const delta = Number(button.dataset.step);
            button.setAttribute("aria-label",(delta > 0 ? "Increase " : "Decrease ") + unit.toLowerCase() + " for " + row.name);
            button.onclick = () => {
                const next = (field.valueAsNumber || 0) + delta;
                field.value = formatRecipeScaledNumber(Math.min(Number(field.max), Math.max(0, next)));
                field.oninput();
            };
        }
        return (value, visible) => {
            container.hidden = !visible;
            field.disabled = !visible;
            field.value = formatRecipeScaledNumber(value);
            limits();
        };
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
        const single = chosen.length === 1;
        const {dialog,content,status,apply,busy,append,meta,more,quantity,cancel} = dialogFor(element,
            showDetails ? "In cart" : removing ? "Remove from cart" : action === "add" ? "Add to shopping cart" : "Review shopping cart");
        const caption = dialog.querySelector("h3").textContent;
        dialog.dataset.cartMode = single ? "single" : "bulk";
        let timer, token, revision = 0, currentLines, quantityCsrf;
        let edits = new Map();
        const controller = new AbortController();
        dialog.addEventListener("close", () => {
            clearTimeout(timer);
            revision++;
            controller.abort();
            if (opener?.isConnected) opener.focus({preventScroll:true});
        }, {once:true, signal:controller.signal});
        apply.textContent = removing ? "Remove from cart" : "Update cart";
        const open = dialog.querySelector("[data-open-list]");
        function showReviewOnly(value) {
            if (!showDetails) return;
            open.hidden = !value || chosen[0].chooseIngredients;
            apply.hidden = value;
            cancel.textContent = value ? "Close" : "Cancel";
            cancel.hidden = !open.hidden && !quantity.hidden;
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
                quantityCsrf = data.quantity_csrf;
            } catch (error) {
                if (!controller.signal.aborted) status.textContent = "Couldn’t load quantities. Reopen the cart to retry.";
                return;
            }
        }
        const recipes = [];
        if (single) recipeHeading(dialog, meta, chosen[0], caption);
        if (!showDetails) append(content, "p", removing
            ? "Only direct recipe quantities will be removed. Your recipes, manual items and meal plans stay saved."
            : "Review quantities for your current shopping list. Original recipes stay unchanged.", "rl-review-note");
        const list = append(content, "div", "", "rl-review-recipes");
        const tools = append(content,"div","","rl-ingredient-tools");
        tools.hidden = true;
        const toolbar = append(tools,"div","","rl-ingredient-bar");
        append(toolbar,"small","Changes apply to this cart only.");
        const add = append(toolbar,"button","Add ingredient","rl-add-ingredient");
        add.type = "button";
        const removed = append(tools,"div","","rl-removed");
        let addedIds = new Map();
        const ingredientEdits = changes => [...changes.values()].filter(change => change.operation);
        function showRemoved() {
            removed.replaceChildren();
            for (const [id, edit] of edits) {
                if (edit.operation !== "remove") continue;
                const row = append(removed,"div");
                append(row,"span",edit.name + " removed");
                const restore = append(row,"button","Undo");
                restore.type = "button";
                restore.setAttribute("aria-label","Undo removal of " + edit.name);
                restore.onclick = () => {
                    const candidate = new Map(edits);
                    if (edit.previous) candidate.set(id,edit.previous);
                    else candidate.delete(id);
                    review({candidate,id,invalid:message => status.textContent = message});
                };
            }
        }
        const currentTotals = append(content, "div", "", "rl-review-lines");
        if (showDetails) {
            if (currentLines.length) renderLines(currentTotals, currentLines, append, addEditor);
            else append(currentTotals,"small","Open the shopping list for the current quantities.","rl-review-note");
        }
        const totals = append(content, "div", "", "rl-review-lines");
        add.onclick = () => {
            const form = append(tools,"form","","rl-ingredient-form");
            const name = append(append(form,"label","Ingredient"),"input");
            const amount = append(append(form,"label","Amount"),"input");
            name.placeholder = "e.g. Cilantro";
            amount.placeholder = "e.g. ½ cup";
            name.maxLength = 140;
            amount.maxLength = 60;
            name.required = amount.required = true;
            const hint = append(form,"small","This amount is for the selected servings. The saved recipe stays unchanged.");
            const error = append(form,"small","","rl-warning");
            error.setAttribute("role","alert");
            const buttons = append(form,"div");
            const back = append(buttons,"button","Cancel");
            back.type = "button";
            const submit = append(buttons,"button","Add","rl-primary");
            submit.type = "submit";
            const disabled = apply.disabled;
            function drafting(value) {
                toolbar.hidden = value;
                more.inert = quantity.inert = list.inert = removed.inert = currentTotals.inert = totals.inert = value;
                apply.disabled = value || disabled;
                open.disabled = value;
            }
            function close() {
                drafting(false);
                form.remove();
                add.focus();
            }
            back.onclick = close;
            form.onsubmit = event => {
                event.preventDefault();
                event.stopPropagation();
                const candidate = new Map(edits);
                const addition = Symbol();
                candidate.set(addition,{operation:"add",name:name.value.trim(),value:amount.value.trim()});
                error.textContent = "";
                drafting(false);
                form.remove();
                review({candidate,addition,invalid(message) {
                    tools.append(form);
                    drafting(true);
                    error.textContent = message;
                    name.focus();
                }});
            };
            drafting(true);
            name.focus();
            form.scrollIntoView({block:"nearest"});
        };
        let picker;
        function payload(changes) {
            const active = recipes.filter(r => r.action !== "skip").map(({url,action,quantity}) =>
                ({url,action,quantity,...(action === "add" && picker ? picker.selection() : {})}));
            if (!active.length && changes.size && showDetails)
                active.push({url:chosen[0].url,action:"quantities"});
            return active;
        }
        async function send(endpoint, body, changes) {
            const headers = {"Content-Type":"application/json"};
            if (changes.size) {
                headers["X-CSRF-Token"] = quantityCsrf;
                const quantities = [...changes.values()].filter(change => !change.operation);
                const ingredients = ingredientEdits(changes);
                if (quantities.length) body.quantity_changes = quantities;
                if (ingredients.length) body.ingredient_changes = ingredients.map(change =>
                    change.operation === "add" ? change : {operation:"remove",id:change.id,version:change.version});
            }
            if (searchSession) body.search_session = searchSession;
            if (discoveryOwner) body.discovery_owner = discoveryOwner;
            const response = await fetch(scoped("/api/recipe-library/cart/" + endpoint), {
                method:"POST", headers, body:JSON.stringify(body),
                signal:controller.signal
            });
            const result = await response.json();
            if (!response.ok || !result.ok) throw new Error(result.error || "Unable to update cart.");
            if (result.quantity_csrf) quantityCsrf = result.quantity_csrf;
            return result;
        }
        function addEditor(item, detail, line) {
            const {id,version,value,shared} = line.edit;
            const editor = append(detail,"form","","rl-total-editor");
            const label = append(editor,"label","Whole list total");
            const field = append(label,"input");
            field.type = "text";
            field.value = value;
            field.placeholder = "e.g. 1½ cups";
            field.maxLength = 60;
            field.autocomplete = "off";
            field.setAttribute("aria-label","Whole list total for " + line.name);
            const checking = !line.buy;
            const confirm = append(editor,"button",checking && value ? "Confirm" : "Set total","rl-primary");
            confirm.type = "submit";
            confirm.disabled = !checking;
            if (shared) append(editor,"small","This total includes other recipes or items on the list.");
            append(editor,"small","Only matching pantry stock is deducted. The recipe stays unchanged.");
            const error = append(editor,"small","","rl-warning");
            error.setAttribute("role","alert");
            function invalid(message) {
                updateDraft();
                error.textContent = message;
                field.setAttribute("aria-invalid","true");
                field.focus();
            }
            const revert = append(editor,"button","Undo edit","rl-undo-total");
            revert.type = "button";
            revert.hidden = !edits.has(id);
            const remove = append(editor,"button","Remove ingredient","rl-remove-ingredient");
            remove.type = "button";
            remove.hidden = !single || !line.sources?.length;
            remove.setAttribute("aria-label","Remove " + line.name + " from this cart recipe");
            remove.onclick = () => {
                const candidate = new Map(edits);
                if (addedIds.has(id)) {
                    candidate.delete(addedIds.get(id));
                    candidate.delete(id);
                } else {
                    candidate.set(id,{operation:"remove",id,version,name:line.name,previous:edits.get(id)});
                }
                review({candidate,id,invalid});
            };
            // A projection replaces all rows. Keep an unfinished value from
            // being lost when another total or the serving count changes.
            let draft;
            function updateDraft() {
                const changed = field.value.trim() !== value;
                confirm.textContent = checking && !changed && value ? "Confirm" : "Set total";
                confirm.disabled = !checking && !changed;
                remove.hidden = changed || !single || !line.sources?.length;
                revert.hidden = !changed && !edits.has(id);
                revert.textContent = changed ? "Cancel edit" : "Undo edit";
                if (changed === !!draft) return;
                if (changed) {
                    draft = {status:status.textContent, disabled:apply.disabled};
                    status.textContent = "Set the total for " + line.name + " or cancel the edit.";
                    open.disabled = apply.disabled = true;
                    editor.scrollIntoView({block:"nearest"});
                } else {
                    status.textContent = draft.status;
                    apply.disabled = draft.disabled;
                    open.disabled = false;
                    draft = null;
                }
                more.inert = quantity.inert = list.inert = tools.inert = changed;
                for (const other of content.querySelectorAll("[data-quantity-id]")) {
                    if (other !== item) other.inert = changed;
                }
            }
            function cancelEdit() {
                field.value = value;
                field.oninput();
            }
            item.addEventListener("toggle", () => {
                if (!item.open && draft) cancelEdit();
            });
            revert.onclick = () => {
                if (draft) {
                    cancelEdit();
                    field.focus();
                    return;
                }
                const candidate = new Map(edits);
                candidate.delete(id);
                review({candidate,invalid,id});
            };
            field.oninput = () => {
                error.textContent = "";
                field.removeAttribute("aria-invalid");
                updateDraft();
            };
            editor.onsubmit = event => {
                event.preventDefault();
                event.stopPropagation();
                if (confirm.disabled) return;
                const entry = field.value.trim();
                if (!entry || /^0+(?:\.0+)?(?:\s*[a-z]+)?$/i.test(entry))
                    return invalid("Enter a positive quantity and unit.");
                const candidate = new Map(edits);
                candidate.set(id,{id,version,entry});
                cancelEdit();
                review({candidate,id,advance:checking,invalid(message) {
                    field.value = entry;
                    invalid(message);
                }});
            };
        }
        function resetProjection() {
            totals.replaceChildren();
            currentTotals.hidden = false;
            currentTotals.inert = totals.inert = tools.inert = false;
            showRemoved();
        }
        function summaryFor(parent, id) {
            return [...parent.querySelectorAll("[data-quantity-id]")].find(el => el.dataset.quantityId === id)?.querySelector("summary");
        }
        function review({candidate,invalid,id,advance,addition} = {}) {
            const generation = ++revision;
            clearTimeout(timer);
            const previousStatus = status.textContent;
            const wasDisabled = apply.disabled;
            apply.disabled = true;
            // A different serving count or ingredient selection changes the
            // quantity basis. Never carry a previous list override across it.
            const reset = !candidate && edits.size > 0;
            if (!candidate) edits.clear();
            const changes = candidate || edits;
            const active = payload(changes);
            showReviewOnly(!active.length);
            const editing = active[0]?.action;
            tools.hidden = !single || removing || editing === "remove" || !(showDetails && currentLines.length);
            content.classList.toggle("rl-removing",editing === "remove" && single);
            if (single && !removing) {
                apply.textContent = editing === "remove" ? "Remove from cart" : "Update cart";
                meta.querySelector("[data-caption]").textContent = {
                    remove:"Remove from cart", another:"Add another batch", add:showDetails ? "Add extra quantity" : caption,
                    adjust:"Adjust quantity"
                }[editing] || caption;
            }
            if (!active.length) {
                edits = changes;
                addedIds.clear();
                resetProjection();
                status.textContent = showDetails ? "" : removing ? "No direct quantities to remove." : "Choose a recipe to add or adjust.";
                if (candidate) (summaryFor(currentTotals,id) || add).focus();
                return;
            }
            if (active.some(r => r.action !== "quantities" && !(r.quantity > 0 && r.quantity <= 1000))) {
                resetProjection();
                status.textContent = "Choose a positive amount up to 1,000 batches.";
                return;
            }
            // Leave rows in place while checking so quick taps don't move the stepper.
            currentTotals.inert = totals.inert = tools.inert = true;
            status.textContent = "Checking cart and pantry…";
            timer = setTimeout(async () => {
                try {
                    const result = await send("review",{recipes:active},changes);
                    if (!dialog.open || revision !== generation) return;
                    token = result.token;
                    edits = changes;
                    const additions = [...changes.keys()].filter(k => changes.get(k).operation === "add");
                    addedIds = new Map((result.added_ingredients || []).map((item,i) => [item,additions[i]]));
                    if (addition) id = [...addedIds].find(([,key]) => key === addition)?.[0];
                    resetProjection();
                    if (result.options) {
                        picker.render(result);
                        if (!result.selected_items.length) {
                            status.textContent = result.ingredient_mode === "missing" ?
                                "Your pantry covers these ingredients." : "Choose at least one ingredient.";
                            return;
                        }
                    }
                    const ingredients = ingredientEdits(edits);
                    tools.hidden = !single || removing || editing === "remove" || !(result.lines.length || ingredients.length);
                    if (result.lines.length || ingredients.length) {
                        currentTotals.hidden = true;
                        if (!single) append(totals,"h4","Cart totals after changes","rl-review-note");
                        renderLines(totals,result.lines,append,addEditor,true);
                    }
                    status.textContent = active.length + (active.length === 1 ? " recipe" : " recipes") +
                        " · " + result.added + (result.added === 1 ? " new item" : " new items") +
                        " · " + result.removed + " removed";
                    if (single && !removing && editing === "remove")
                        status.textContent = "Only this recipe’s direct quantities will be removed. Other recipes, manual items and meal plans stay in the cart.";
                    if (ingredients.length && !result.lines.length) {
                        status.textContent = "All ingredients removed. Update cart to remove this recipe from the list.";
                    } else if (ingredients.length) {
                        status.textContent = edits.size + (edits.size === 1 ? " change" : " changes") + " · Update cart to save.";
                    } else if (edits.size) {
                        status.textContent = edits.size + (edits.size === 1 ? " total confirmed" : " totals confirmed") +
                            " · Update cart to save.";
                    } else if (reset) status.textContent += " · Review amounts again for the new quantities.";
                    apply.disabled = false;
                    if (candidate) {
                        const next = advance && totals.querySelector(".rl-check summary");
                        (next || summaryFor(totals,id) || removed.querySelector("button") || add).focus();
                    }
                } catch (error) {
                    if (revision === generation && dialog.open) {
                        if (candidate) {
                            currentTotals.inert = totals.inert = tools.inert = false;
                            tools.hidden = false;
                            showReviewOnly(!payload(edits).length);
                            apply.disabled = wasDisabled;
                            status.textContent = previousStatus;
                            invalid(error.message);
                            return;
                        }
                        resetProjection();
                        status.textContent = error.message;
                    }
                }
            }, 180);
        }
        for (const row of chosen) {
            const {direct, planned} = row.cart || {};
            const item = append(list,"section");
            if (!single) append(item,"strong",row.name);
            if (planned && showDetails) {
                const note = append(item,"p","Meal plan quantities are protected. ");
                const link = append(note,"a","Manage in Meal Planner");
                link.href = scoped("/meal-planner" + (row.meal_plan ? "?meal_week=" + row.meal_plan.next_occurrence.date : ""));
                link.target = "_blank";
                link.rel = "noopener";
            } else if (planned) append(item,"small","Meal plan quantities are kept separately.");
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
            const fields = single ? more : append(item,"div","","rl-cart-fields");
            fields.hidden = false;
            const select = append(fields,"select");
            select.setAttribute("aria-label","Shopping action for " + row.name);
            if (single) select.title = "More shopping actions";
            const choices = direct ? {skip:"Already in cart · Skip",adjust:"Adjust quantity",another:"Add another batch",remove:"Remove from cart"}
                : {add:planned ? "Add extra quantity" : "Add to cart",skip:planned ? "Meal plan · Skip" : "Skip"};
            if (showDetails) choices.skip = "Review ingredients";
            for (const [value,title] of Object.entries(choices)) select.add(new Option(title,value));
            select.value = entry.action;
            const canAdjust = showDetails && direct;
            const controls = single ? quantity : append(fields,"div","","rl-quantity");
            const showQuantity = quantityControl(controls, row, recipes.length, append, value => {
                entry.quantity = value / base;
                if (canAdjust) {
                    const unchanged = value === Number(formatRecipeScaledNumber(current * base));
                    select.value = entry.action = unchanged ? "skip" : "adjust";
                }
                review();
            });
            function display() {
                entry.action = select.value;
                entry.quantity = current + Number(entry.action === "another");
                const adjustable = ["add","adjust"].includes(entry.action) || (canAdjust && entry.action === "skip");
                showQuantity(entry.quantity * base, adjustable);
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
        }
        apply.onclick = async function save() {
            busy(true);
            try {
                const applied = payload(edits);
                const result = await send("apply", {recipes:applied, token}, edits);
                dialog.close();
                for (const badge of document.querySelectorAll("[data-shopping-list-count]")) badge.textContent = result.list_count;
                await Promise.allSettled([onSaved(applied.map(row => row.url)), window.shoppingWorkspace?.refresh(),
                    window.shoppingList?.ready() && window.shoppingList.refresh()]);
            } catch (error) {
                if (apply.onclick === save) status.textContent = error.message;
            } finally {
                if (apply.onclick === save) {
                    busy(false);
                    if (dialog.open) apply.disabled = true;
                }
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
