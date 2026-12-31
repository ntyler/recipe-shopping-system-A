// A scheduled meal is an occurrence. Several occurrences can share a recipe or prep batch.
window.PlannerSelection = function (page, {signal, scroller, refresh, shift, monday, dateOf}) {
    const find = selector => page.querySelector(selector);
    const panel = find("#plannerMealsPanel");
    const select = find("[data-planner-select]");
    const bar = find(".rl-bulk");
    const dialog = find("#plannerBulkReview");
    const ui = window.RecipeSelection;
    if (!select || !bar || !dialog || !ui) return;
    const menu = bar.querySelector(".rl-menu");
    const summary = bar.querySelector("strong");
    const cards = ".app-meal-card[data-meal-plan-id]";
    const links = "a.app-meal-image-link, a[data-recipe-url]";
    const chosen = new Map();
    const owner = () => document.body.dataset.viewerUserId || document.body.dataset.userId || "";
    const viewer = owner();
    const linkLabels = new WeakMap();
    const rows = () => [...chosen.values()].sort((a,b) => a.date.localeCompare(b.date));
    const active = () => selecting && !panel.hidden && !page.hidden && owner() === viewer;
    let selecting = false;
    function read(card) {
        const cell = card.closest("[data-meal-plan-date]").dataset;
        return {
            id:card.dataset.mealPlanId, date:cell.mealPlanDate, slot:cell.mealPlanType,
            name:card.querySelector("[data-meal-name]").dataset.mealName,
            servings:Number(card.dataset.portions) || null,
            batch:card.dataset.mealPlanBatchId, plan:card.dataset.mealPlanGroupId,
            family:card.querySelector("[data-meal-family-details] summary")?.textContent.trim()
        };
    }
    function position() {
        if (bar.hidden) return;
        const rect = page.getBoundingClientRect();
        const nav = document.querySelector(".app-mobile-bottom-nav")?.getBoundingClientRect();
        const edge = Math.min(innerWidth,rect.right);
        const left = Math.max(0,rect.left);
        bar.style.width = Math.min(680,edge-left) + "px";
        bar.style.left = (left + edge - bar.offsetWidth)/2 + "px";
        bar.style.bottom = (nav?.height ? Math.max(0,innerHeight-nav.top)+8 : 16) + "px";
    }
    function sync() {
        select.hidden = panel.hidden;
        select.setAttribute("aria-pressed",String(selecting));
        panel.classList.toggle("selecting-meals",selecting);
        if (selecting || panel.hidden || page.hidden) page.style.removeProperty("padding-bottom");
        bar.hidden = !active();
        for (const card of panel.querySelectorAll(cards)) {
            const checked = chosen.has(card.dataset.mealPlanId);
            card.classList.toggle("meal-selected",checked);
            card.querySelector(".planner-check input").checked = checked;
            for (const link of card.querySelectorAll(links)) {
                if (selecting) {
                    if (!linkLabels.has(link)) linkLabels.set(link,link.getAttribute("aria-label"));
                    link.setAttribute("aria-label",card.querySelector(".planner-check input").getAttribute("aria-label"));
                    link.setAttribute("role","button");
                    link.setAttribute("aria-pressed",String(checked));
                } else if (linkLabels.has(link)) {
                    const label = linkLabels.get(link);
                    if (label) link.setAttribute("aria-label",label);
                    else link.removeAttribute("aria-label");
                    linkLabels.delete(link);
                    link.removeAttribute("role");
                    link.removeAttribute("aria-pressed");
                }
            }
        }
        const other = rows().filter(row => monday(row.date) !== page.dataset.mealWeek).length;
        summary.textContent = chosen.size + " selected";
        if (other) add(summary,"small",other + " in other weeks");
        for (const b of bar.querySelectorAll("[data-selected], [data-action=review-selection], [data-action=clear-selection]"))
            b.disabled = !chosen.size;
        const today = page.dataset.localDay;
        const week = find('#plannerMealsPanel [data-start="' + page.dataset.mealWeek + '"]');
        menu.querySelector("[data-action=week]").disabled = !week?.querySelector(cards);
        menu.querySelector("[data-action=today]").disabled = !panel.querySelector('[data-meal-plan-date="' + today + '"] ' + cards);
        position();
    }
    function remember() {
        if (!viewer || viewer !== owner()) return;
        const state = {...history.state};
        if (selecting) state.mealSelection = {viewer, ids:[...chosen.keys()]};
        else delete state.mealSelection;
        history.replaceState(state,"");
    }
    function cancel(focus = true) {
        menu.hidePopover();
        // Retain only the clearance needed to keep the final day under the user's finger.
        const top = scroller.scrollTop;
        selecting = false;
        chosen.clear();
        sync();
        if (focus && scroller.scrollTop < top) {
            page.style.paddingBottom = (top - scroller.scrollTop + parseFloat(getComputedStyle(page).paddingBottom)) + "px";
            scroller.scrollTop = top;
        }
        remember();
        if (focus) select.focus({preventScroll:true});
    }
    function toggle(card) {
        const row = read(card);
        selecting = true;
        if (!chosen.delete(row.id)) chosen.set(row.id,row);
        sync();
        remember();
    }
    ui.bind(panel,{cards,links,scroller,signal,active,cancel,enabled:() => !selecting && owner() === viewer,
        start:toggle,toggle});
    ui.bindMenus(bar);
    panel.addEventListener("change",event => {
        if (event.target.matches(".planner-check input")) toggle(event.target.closest(cards));
    },{signal});
    select.addEventListener("click",() => {
        if (selecting) return cancel();
        selecting = true;
        sync();
        remember();
    },{signal});
    bar.addEventListener("click",event => {
        const button = event.target.closest("[data-action]");
        if (!button || !active()) return;
        const action = button.dataset.action;
        menu.hidePopover();
        if (action === "cancel") return cancel();
        if (action === "week" || action === "today") {
            for (const card of panel.querySelectorAll(cards)) {
                const row = read(card);
                if (action === "today" ? row.date === page.dataset.localDay : monday(row.date) === page.dataset.mealWeek)
                    chosen.set(row.id,row);
            }
        } else if (action === "clear-selection") chosen.clear();
        else return open(action);
        sync();
        remember();
    },{signal});
    const resize = new ResizeObserver(position);
    resize.observe(page);
    const observer = new MutationObserver(() => {
        if (panel.hidden || page.hidden || owner() !== viewer) {
            if (dialog.open) dialog.close();
            if (selecting) cancel(false);
            select.hidden = panel.hidden;
            return;
        }
        // Remount checks after loading a week or changing the calendar layout.
        if (!selecting) { select.hidden = false; return; }
        const mounted = new Set([...panel.querySelectorAll("[data-start]")].map(w => w.dataset.start));
        for (const card of panel.querySelectorAll(cards)) {
            if (chosen.has(card.dataset.mealPlanId)) chosen.set(card.dataset.mealPlanId,read(card));
        }
        for (const row of chosen.values()) {
            if (mounted.has(monday(row.date)) && !panel.querySelector('[data-meal-plan-id="' + CSS.escape(row.id) + '"]'))
                chosen.delete(row.id);
        }
        sync();
    });
    observer.observe(panel,{childList:true,subtree:true,attributes:true,attributeFilter:["hidden"]});
    observer.observe(page,{attributes:true,attributeFilter:["data-meal-week","hidden"]});
    observer.observe(document.body,{attributes:true,attributeFilter:["data-viewer-user-id","data-user-id"]});
    signal.addEventListener("abort",() => {resize.disconnect(); observer.disconnect(); dialog.close();},{once:true});
    const saved = history.state?.mealSelection;
    if (viewer && viewer === saved?.viewer && !page.hidden) {
        for (const card of panel.querySelectorAll(cards)) {
            if (saved.ids.includes(card.dataset.mealPlanId)) chosen.set(card.dataset.mealPlanId,read(card));
        }
        selecting = chosen.size > 0;
    }
    sync();

    const title = dialog.querySelector("h3");
    const body = dialog.querySelector(".planner-review-body");
    const status = dialog.querySelector("[role=status]");
    const back = dialog.querySelector("[data-back]");
    const proceed = dialog.querySelector("[data-proceed]");
    const close = dialog.querySelector("header button");
    const titles = {"review-selection":"Selected meals", cart:"Add to cart", move:"Reschedule meals",
        copy:"Copy meals", adjust:"Adjust servings", cook:"Mark as cooked", remove:"Remove from meal plan"};
    const format = new Intl.DateTimeFormat(undefined,{weekday:"short",month:"short",day:"numeric",year:"numeric",timeZone:"UTC"});
    const when = row => format.format(dateOf(row.date)) + " · " + row.slot[0].toUpperCase() + row.slot.slice(1);
    const portions = n => n ? n + (n === 1 ? " serving" : " servings") : "Servings not set";
    let action, options, token, pending, form, revision = 0;
    function add(host, tag, text, cls) {
        const el = document.createElement(tag);
        if (text != null) el.textContent = text;
        if (cls) el.className = cls;
        host.append(el);
        return el;
    }
    function field(host, label, type, value, choices) {
        const wrap = add(host,"label",label);
        const input = add(wrap,choices ? "select" : "input");
        if (choices) for (const [key,name] of Object.entries(choices)) input.add(new Option(name,key));
        else input.type = type;
        if (type === "number") {
            input.step = "any";
            input.min = "0.0001";
            input.max = "10000";
        }
        input.value = value ?? "";
        input.required = true;
        return input;
    }
    function describe(parent, row) {
        const el = add(parent,"section");
        add(el,"strong",row.name);
        add(el,"span",when(row) + " · " + portions(row.servings));
        const meta = [row.batch && "Prep batch",row.plan && "Meal plan",row.cooked && "Cooked",row.family].filter(Boolean);
        if (meta.length) add(el,"small",meta.join(" · "));
        if (row.people?.length) add(el,"small",row.people.map(p => p.name+" "+p.servings).join(" · "));
        return el;
    }
    function summaryView() {
        body.replaceChildren();
        const meals = rows();
        const total = meals.reduce((n,r) => n+(r.servings || 0),0);
        const unset = meals.filter(r => !r.servings).length;
        add(body,"p",meals.length + " selected · " + portions(+total.toFixed(4)) + (unset ? " · " + unset + " unset" : ""));
        for (const row of meals) {
            const el = describe(body,row);
            const remove = add(el,"button","Deselect");
            remove.setAttribute("aria-label","Deselect " + row.name + " on " + when(row));
            remove.onclick = () => {
                chosen.delete(row.id);
                sync();
                remember();
                if (chosen.size) summaryView();
                else dialog.close();
            };
        }
        back.hidden = true;
        proceed.textContent = "Done";
    }
    function configure() {
        status.textContent = "";
        token = null;
        back.textContent = "Cancel";
        proceed.textContent = "Review changes";
        proceed.disabled = false;
        if (form) return body.replaceChildren(form);
        form = add(body,"form");
        form.onsubmit = e => { e.preventDefault(); proceed.click(); };
        const meals = rows();
        const adjusting = action === "adjust";
        const tools = add(form,"div",null,"planner-fields");
        const mode = field(tools,adjusting ? "Servings" : "Schedule",null,adjusting ? "each" : "shift",
            adjusting ? {set:"Set to",add:"Increase by",minus:"Decrease by",times:"Multiply by",each:"Per meal"} :
            {shift:"Shift by days",week:"Choose week",date:"Same date",each:"Per meal"});
        const value = field(tools,"Amount","number",adjusting ? 1 : 7);
        const periods = {breakfast:"Breakfast",lunch:"Lunch",dinner:"Dinner",snack:"Snack"};
        const slot = !adjusting && field(form,"Meal period",null,"keep",{keep:"Keep original",...periods});
        add(form,"p","Check each meal below. You can edit individual values before review.");
        const fields = meals.map(row => {
            const block = describe(form,row);
            if (adjusting) return {row,amount:field(block,"New servings","number",row.servings)};
            const group = add(block,"div",null,"planner-fields");
            return {row,date:field(group,"Date","date",row.date),period:field(group,"Meal period",null,row.slot,periods)};
        });
        function fill() {
            for (const {row,amount,date} of fields) {
                if (adjusting) {
                    const n = +value.value;
                    const next = {set:n, add:row.servings+n, minus:row.servings-n, times:row.servings*n}[mode.value];
                    if (mode.value !== "each") amount.value = row.servings || mode.value === "set" ? +next.toFixed(4) : "";
                } else {
                    if (!value.value || !value.validity.valid) continue;
                    if (mode.value === "date") date.value = value.value;
                    if (mode.value === "shift") date.value = shift(row.date,Number(value.value));
                    if (mode.value === "week") {
                        const days = (dateOf(monday(value.value))-dateOf(monday(meals[0].date)))/86400000;
                        date.value = shift(row.date,days);
                    }
                }
            }
        }
        mode.onchange = () => {
            const dates = ["date","week"].includes(mode.value);
            value.parentNode.firstChild.textContent = dates ? (mode.value === "week" ? "Week containing" : "Date") :
                adjusting ? "Amount" : "Days";
            value.parentNode.hidden = value.disabled = mode.value === "each";
            value.type = dates ? "date" : "number";
            value.min = dates ? "0001-01-01" : adjusting ? "0.0001" : "-36500";
            value.max = dates ? "9999-12-31" : adjusting ? "10000" : "36500";
            value.step = adjusting ? "any" : "1";
            value.value = dates ? shift(meals[0].date,7) : adjusting ? 1 : 7;
            fill();
        };
        value.oninput = fill;
        if (slot) slot.onchange = () => {
            for (const {period,row} of fields) period.value = slot.value === "keep" ? row.slot : slot.value;
        };
        mode.onchange();
        form.collect = () => Object.fromEntries(fields.map(({row,amount,date,period}) =>
            [row.id, adjusting ? amount.value : {date:date.value,meal_type:period.value}]));
    }

    function changed() {
        token = null;
        proceed.disabled = false;
        proceed.textContent = "Update review";
        status.textContent = "Review your changes before confirming.";
    }
    function cooking(events) {
        const total = events.reduce((sum,event) => sum+Number(event.servings),0);
        add(body,"h4","Pantry deductions · " + portions(+total.toFixed(4)));
        add(body,"p","Confirm what you used. Leave an amount blank to skip it.");
        for (const event of events) {
            const block = add(body,"section");
            const source = event.ref.startsWith("batch:") ? "Prep batch" : when(chosen.get(event.ref.slice(5)));
            add(block,"strong",event.title + " · " + source);
            const servings = field(block,"Servings cooked","number",event.servings);
            servings.oninput = () => {
                options.servings[event.ref] = servings.value;
                for (const line of event.lines) delete options.amounts[line.key];
                for (const input of block.querySelectorAll("input[type=text]")) input.disabled = true;
                changed();
            };
            for (const l of event.lines) {
                const el = add(block,"div",null,"planner-stock");
                add(el,"strong",l.name);
                add(el,"small","Need " + l.need + " · Have " + l.have + " · Available " + l.available);
                if (l.short) add(el,"p","Not enough available for the full amount.","planner-caution");
                if (l.reason) add(el,"p","Skipped · " + l.reason,"planner-caution");
                else {
                    const use = field(el,"Use" + (l.unit ? " (" + l.unit + ")" : ""),"text",l.amount);
                    use.required = false;
                    use.placeholder = "Skip";
                    use.oninput = () => {
                        options.amounts[l.key] = use.value.trim();
                        changed();
                    };
                    add(el,"small","After cooking · " + l.remaining);
                }
            }
        }
    }
    function render(data) {
        token = data.review_token;
        body.replaceChildren();
        const count = (n,name) => n + " " + name + (n === 1 ? "" : "s");
        add(body,"p",[count(data.meals.length,"meal"),count(data.recipes,"recipe"),
            portions(data.servings),data.batches && count(data.batches,"prep batch")].filter(Boolean).join(" · "));
        if (action === "adjust") {
            const total = data.changes.reduce((sum,c) => sum+c.after.servings,0);
            add(body,"b","After changes · " + portions(+total.toFixed(4)));
        }
        if (action === "cart") {
            const choice = field(body,"Current shopping list",null,options.pantry ? "missing" : "full",
                {missing:"Buy only what’s missing",full:"Buy full amounts"});
            choice.onchange = () => {
                options.pantry = choice.value === "missing";
                void submit(false);
            };
        }
        for (const warning of new Set(data.warnings)) add(body,"p",warning,"planner-caution");
        const overview = add(body,"details");
        overview.open = !data.cooking && !data.lines.length;
        add(overview,"summary",data.changes.length ? "Review changes" : "Selected meals");
        for (const row of data.meals) {
            const el = describe(overview,row);
            const after = data.changes.find(c => c.before.id === row.id)?.after;
            if (after) {
                add(el,"b","→ " + (action === "adjust" ? portions(after.servings) : when(after)));
                if (action === "adjust" && after.people.length)
                    add(el,"small",after.people.map(p => p.name+" "+p.servings).join(" · "));
            }
        }
        if (data.lines.length) add(body,"h4","Shopping list after adding");
        for (const line of data.lines) {
            const el = add(body,"section");
            const detail = add(el,"details");
            add(detail,"summary",line.name);
            for (const src of line.sources) add(detail,"small",(src.existing ? "Already on list · " : "") + src.label + " · " + src.quantity);
            add(el,"span","Have " + line.have + " · Need " + line.need);
            if (line.reason) add(el,"p","Check amount · " + line.reason,"planner-caution");
            else add(el,"b",line.covered && options.pantry ? "Covered by pantry" : "Buy " + line.buy);
        }
        if (data.ingredients?.length) {
            const ingredients = add(body,"details");
            add(ingredients,"summary","Updated ingredients");
            for (const line of data.ingredients) add(ingredients,"p",line.name + " · " + (line.quantity || "Check amount"));
        }
        if (data.cart_changes.length) {
            add(body,"h4","Changes to the current shopping list");
            for (const line of data.cart_changes) {
                const el = add(body,"section");
                add(el,"strong",line.name + " · " + line.before + " → " + line.after);
                add(el,"small",line.source);
            }
        }
        if (data.cooking?.length) cooking(data.cooking);
        back.textContent = form ? "Back" : "Cancel";
        proceed.textContent = action === "adjust" ? "Save servings" : titles[action];
        if (action === "remove") proceed.textContent = "Remove " + count(data.meals.length,"meal");
        status.textContent = data.blocked || "";
        proceed.disabled = Boolean(data.blocked);
        body.scrollTop = 0;
    }
    async function submit(apply) {
        if (pending || !active() || !chosen.size) return;
        const version = ++revision;
        pending = true;
        back.disabled = close.disabled = apply;
        proceed.disabled = true;
        body.inert = true;
        status.textContent = apply ? "Saving…" : "Checking meals…";
        const request = {action,meal_ids:rows().map(row => row.id),options,
            stage:apply ? "apply" : "review",review_token:token};
        try {
            const response = await fetch(window.withCanonicalViewerUserId("/api/meal-plan/selection"),{
                method:"POST",signal,headers:{"Content-Type":"application/json","X-Requested-With":"fetch"},
                body:JSON.stringify(request)
            });
            if (response.redirected) throw new Error("Sign in again, then reopen the planner.");
            const data = await response.json().catch(() => { throw new Error("Could not load the selection. Please try again."); });
            if (version !== revision || !active()) return;
            if (!response.ok || !data.ok) throw new Error(data.error || "Unable to review the selected meals.");
            if (!apply) return render(data);
            dialog.close();
            const result = {cart:"Shopping cart updated", adjust:"Servings updated", cook:"Cooking recorded",
                remove:"Removed from meal plan", move:"Meals rescheduled", copy:"Meals copied"};
            window.workspaceHistory?.plannerSelectionSaved?.(result[action],response.headers.get("X-Edit-History"));
            for (const id of data.applied) chosen.delete(id);
            if (chosen.size) {sync(); remember();}
            else cancel();
            if (Number.isInteger(data.list_count)) {
                document.querySelectorAll("[data-shopping-list-count]").forEach(el => el.textContent = data.list_count);
                window.dispatchEvent(new Event("recipe-cart-changed"));
                if (window.shoppingList?.ready()) void window.shoppingList.refresh();
                void window.shoppingWorkspace?.refresh();
            }
            if (action === "cook") window.dispatchEvent(new Event("pantry-updated"));
            void refresh();
        } catch (error) {
            if (version !== revision) return;
            token = null;
            status.textContent = error.message;
            proceed.textContent = "Review again";
            proceed.disabled = false;
        } finally {
            if (version === revision) {
                pending = false;
                body.inert = false;
                back.disabled = close.disabled = false;
            }
        }
    }
    function open(next) {
        if (!chosen.size || dialog.open) return;
        action = next;
        token = form = null;
        options = action === "cook" ? {servings:{},amounts:{}} : action === "cart" ? {pantry:true} : {};
        title.textContent = titles[action];
        status.textContent = "";
        back.textContent = "Cancel";
        back.hidden = false;
        proceed.disabled = false;
        proceed.textContent = "Review";
        dialog.classList.toggle("planner-remove",action === "remove");
        body.replaceChildren();
        dialog.showModal();
        if (action === "review-selection") summaryView();
        else if (["move","copy","adjust"].includes(action)) configure();
        else void submit(false);
    }
    proceed.onclick = () => {
        if (action === "review-selection") return dialog.close();
        if (form?.isConnected) {
            if (!form.reportValidity()) return;
            options.values = form.collect();
        }
        void submit(Boolean(token));
    };
    back.onclick = () => form && !form.isConnected ? configure() : dialog.close();
    close.onclick = () => dialog.close();
    dialog.oncancel = event => { if (close.disabled) event.preventDefault(); };
    dialog.onclose = () => {
        revision++;
        pending = false;
        body.inert = false;
        close.disabled = back.disabled = false;
    };
};
