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
        content.inert = more.inert = quantity.inert = meta.inert = false;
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
            content.inert = more.inert = quantity.inert = meta.inert = value;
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

    const resetGroupLabels = new Map([["added","Added"],["removed","Removed"],["changed","Modified"]]);
    const temporaryPreferences = new Map();
    const preferenceWrites = new Map();
    const draftWrites = new Map();

    function cartPreferences(url, previewUrls) {
        const {viewerUserId,userId} = document.body.dataset;
        const scope = JSON.stringify([viewerUserId || userId || "local",previewUrls || url.trim()]);
        const layoutKey = "recipe-cart-groups:" + scope;
        const selectionKey = "recipe-cart-selection:" + scope;
        const pendingKey = "recipe-cart-pending:" + scope;
        function read(key) {
            if (!scope) return;
            try {
                const saved = JSON.parse(temporaryPreferences.get(key) ?? localStorage.getItem(key));
                if (Array.isArray(saved)) return saved;
            } catch { /* Use the default if storage is blocked or the preference is invalid. */ }
        }
        function write(key,items) {
            if (!scope) return;
            const value = JSON.stringify(items);
            try {
                if (key !== layoutKey && !items.length) localStorage.removeItem(key);
                else localStorage.setItem(key,value);
                temporaryPreferences.delete(key);
            } catch {
                // Keep the preference for subsequent opens on this page.
                temporaryPreferences.set(key,value);
            }
        }
        const validGroups = items => Array.isArray(items) && items.every(kind => resetGroupLabels.has(kind));
        const validSelection = items => (Array.isArray(items) ? items : []).filter(pair => Array.isArray(pair) && pair.length === 2 &&
            typeof pair[0] === "string" && /^[0-9a-f]{32}$/.test(pair[0]) && resetGroupLabels.has(pair[1]));
        const layout = previewUrls ? undefined : read(layoutKey);
        const expanded = new Set(validGroups(layout) ? layout : ["removed"]);
        let selected = previewUrls ? [] : validSelection(read(selectionKey));
        const validRows = rows => Array.isArray(rows) && rows.length <= 1024 &&
            rows.every(id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id));
        let openRows = new Set(), renderRows;
        let previewScroll, previewScrollId, renderScroll;
        let csrf, previewId, timer, defaults = {}, changes = {}, base = {}, warning, baseline = {};
        let render, tag, cartRevision, generation = 0, draftGeneration = 0, retrySave = false, watching = false;
        const pending = () => (read(pendingKey) || []).filter(pair => Array.isArray(pair) && pair.length === 3 &&
            (pair[0] === "open_rows" || (!previewUrls && (pair[0] === "expanded" || pair[0] === "selected"))) &&
            Array.isArray(pair[1]));
        const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
        const endpoint = scoped("/api/recipe-library/cart/preferences");
        // Keep writes ordered even when a dialog is closed and immediately reopened.
        // A cart preview can be aborted on close. Preference writes must survive it.
        function flush() {
            clearTimeout(timer);
            timer = undefined;
            if (!csrf || !(previewScroll || Object.keys(defaults).length || Object.keys(changes).length)) return;
            const body = previewId ? {preview_id:previewId} : {url};
            if (previewScroll) body.scroll = previewScroll;
            previewScroll = undefined;
            if (Object.keys(defaults).length) body.defaults = defaults;
            if (Object.keys(changes).length) body.changes = changes;
            if (Object.keys(base).length) body.base = base;
            defaults = {};
            changes = {};
            base = {};
            const version = ++generation;
            tag = null;
            const task = Promise.resolve(preferenceWrites.get(scope)).then(async () => {
                const response = await fetch(endpoint, {
                    method:"POST", keepalive:true, body:JSON.stringify(body), signal:AbortSignal.timeout(10000),
                    headers:{"Content-Type":"application/json","X-CSRF-Token":csrf}
                });
                const result = await response.json();
                if (!response.ok || !result.ok) throw Error("Unable to sync cart preferences.");
                if (body.scroll) previewScrollId = result.scroll?.id;
                baseline = result.reset_preferences;
                // A successful merge can contain additional checks from another device.
                const remaining = pending().filter(([field,value]) =>
                    !same(body.changes?.[field],value) && !same(baseline[field],value));
                write(pendingKey,remaining.map(([field,value,prior]) =>
                    [field,value,body.changes?.[field] ? baseline[field] : prior]));
                if (version === generation) {
                    retrySave = remaining.length > 0;
                    if (!retrySave) receive(baseline);
                    if (warning) warning.hidden = !retrySave;
                }
            }).catch(() => {
                if (body.scroll && version === generation) previewScroll = body.scroll;
                retrySave = true;
                if (warning) warning.hidden = false;
            }).finally(() => {
                if (preferenceWrites.get(scope) === task) preferenceWrites.delete(scope);
            });
            preferenceWrites.set(scope,task);
        }
        function setPreviewScroll(position) {
            if (!previewId) return;
            generation++;
            previewScroll = position;
            // Sample a continuous gesture, coalescing with row changes and
            // keeping only the latest position while a write is in flight.
            if (timer === undefined) timer = setTimeout(function send() {
                if (preferenceWrites.has(scope)) timer = setTimeout(send,150);
                else flush();
            },150);
        }
        function receivePreviewScroll(scroll) {
            if (!previewId || previewScroll || !scroll || scroll.id === previewScrollId) return;
            previewScrollId = scroll.id;
            renderScroll?.(scroll);
        }
        function queue(field,items,before) {
            if (!csrf || (previewUrls && field !== "open_rows")) return;
            generation++;
            // Send a delta from the start of a burst of individual toggles.
            // Explicit all/clear actions replace the whole field.
            if (!before) delete base[field];
            else if (!(field in changes)) base[field] = before;
            changes[field] = items;
            const rest = pending().filter(([name]) => name !== field);
            write(pendingKey,[...rest,[field,items,baseline[field] ?? null]]);
            clearTimeout(timer);
            timer = setTimeout(flush,180);
        }
        function receive(remote) {
            baseline = remote;
            const saved = {...remote,...changes};
            const layoutChanged = validGroups(saved.expanded) && !same(saved.expanded,[...expanded]);
            const selectionChanged = Array.isArray(saved.selected) && !same(saved.selected,selected);
            if (layoutChanged) {
                expanded.clear();
                for (const kind of saved.expanded) expanded.add(kind);
                write(layoutKey,[...expanded]);
            }
            if (selectionChanged) {
                selected = validSelection(saved.selected);
                write(selectionKey,selected);
            }
            if (layoutChanged || selectionChanged) render?.(selectionChanged);
            if (validRows(saved.open_rows) && !same(saved.open_rows,[...openRows])) {
                openRows = new Set(saved.open_rows);
                renderRows?.();
            }
        }
        function reconcile(remote) {
            // Retry a failed write only if another device hasn't since changed
            // that field. A lost response must not bring back cleared checks.
            const retry = pending().filter(([field,,prior]) => same(remote[field] ?? null,prior));
            write(pendingKey,retry);
            for (const [field,value] of retry) {
                if (field === "expanded" && validGroups(value)) changes.expanded = value;
                if (field === "selected") changes.selected = validSelection(value);
                if (field === "open_rows" && validRows(value)) {
                    changes.open_rows = value;
                    base.open_rows = remote.open_rows || [];
                }
            }
            retrySave = false;
            receive(remote);
            flush();
        }
        function connect(data) {
            if (!data.reset_preferences || !data.quantity_csrf || (previewUrls && !data.preview_id)) return;
            previewId = data.preview_id;
            csrf = data.quantity_csrf;
            cartRevision = previewUrls ? undefined : data.cart_revision;
            // Older browsers may have only local preferences. Offer those as
            // defaults once. Explicitly empty account settings take precedence.
            const remote = data.reset_preferences;
            if (!remote.expanded && validGroups(layout)) defaults.expanded = [...expanded];
            if (!remote.selected && selected.length) defaults.selected = selected;
            reconcile(remote);
            receivePreviewScroll(data.scroll);
        }
        function watch(signal,updateCart) {
            if (!csrf || signal.aborted || watching) return;
            watching = true;
            const query = previewId ? "preview_id=" + encodeURIComponent(previewId) : "recipe_url=" + encodeURIComponent(url);
            const source = scoped("/api/recipe-library/cart/preferences?" + query);
            let next, request, lastScroll, delay = 0;
            function stop() {
                clearTimeout(next);
                request?.abort();
                request = null;
            }
            function schedule(ms) {
                clearTimeout(next);
                if (!signal.aborted && !document.hidden) next = setTimeout(check,ms);
            }
            async function check() {
                if (preferenceWrites.has(scope) || draftWrites.has(scope) || Object.keys(changes).length ||
                    (previewScroll && !retrySave)) return schedule(250);
                const version = generation;
                const draftVersion = draftGeneration;
                const start = performance.now();
                let interval = 900;
                const controller = request = new AbortController();
                const timeout = setTimeout(() => controller.abort(),10000);
                try {
                    const target = cartRevision ? source + "&cart_revision=" + encodeURIComponent(cartRevision) : source;
                    const response = await fetch(target,{
                        cache:"no-store", signal:controller.signal, headers:tag ? {"If-None-Match":tag} : {}
                    });
                    const data = response.status === 304 ? null : await response.json();
                    // A response started before a local tap must never roll it back.
                    if (request !== controller || version !== generation || draftVersion !== draftGeneration) return;
                    if (data && (!response.ok || !data.ok || !data.reset_preferences)) throw Error();
                    delay = 0;
                    if (warning) warning.hidden = true;
                    if (data) {
                        // Re-arm the long poll sooner during continuous scrolling.
                        // Unchanged responses still use the normal busy-server delay.
                        if (data.scroll?.id && data.scroll.id !== lastScroll) interval = 180;
                        lastScroll = data.scroll?.id;
                        if (retrySave) {
                            if (previewId && data.scroll?.id !== previewScrollId) previewScroll = undefined;
                            reconcile(data.reset_preferences);
                        } else receive(data.reset_preferences);
                        receivePreviewScroll(data.scroll);
                        if (data.cart_revision) cartRevision = data.cart_revision;
                        if (updateCart && data.cart_revision) updateCart(data);
                        if (generation === version && draftVersion === draftGeneration) tag = response.headers.get("ETag");
                    }
                } catch {
                    if (request !== controller) return;
                    if (warning) warning.hidden = false;
                    delay = Math.min(15000,delay * 2 || 1000);
                } finally {
                    clearTimeout(timeout);
                    if (request === controller) {
                        request = null;
                        // Conditional reads may return immediately on a busy server.
                        schedule(Math.max(delay, interval - (performance.now() - start)));
                    }
                }
            }
            function resume() {
                stop();
                schedule(0);
            }
            signal.addEventListener("abort",() => { stop(); render = renderRows = renderScroll = null; },{once:true});
            document.addEventListener("visibilitychange",resume,{signal});
            window.addEventListener("online",resume,{signal});
            window.addEventListener("pageshow",resume,{signal});
            window.addEventListener("pagehide",stop,{signal});
            schedule(0);
        }
        return {
            expanded, connect, flush, watch,
            onChange(callback) { render = callback; },
            onRows(callback) { renderRows = callback; },
            onPreviewScroll(callback) { renderScroll = callback; },
            setPreviewScroll,
            rowOpen: id => openRows.has(id),
            setRows(ids,open) {
                // One change set per gesture. Leave rows in other sections or
                // temporarily absent from this preview alone.
                const before = [...openRows];
                for (const id of ids) {
                    if (open) openRows.add(id);
                    else openRows.delete(id);
                }
                if (openRows.size !== before.length) queue("open_rows",[...openRows],before);
                renderRows?.();
            },
            waiting: Promise.all([preferenceWrites.get(scope),draftWrites.get(scope)]),
            finishDraft: () => draftWrites.get(scope),
            writeDraft(work) {
                if (!csrf || !cartRevision) return;
                draftGeneration++;
                tag = null;
                const task = Promise.resolve(draftWrites.get(scope)).then(() => work(async draft => {
                    const response = await fetch(scoped("/api/recipe-library/cart/draft"), {
                        method:"POST", keepalive:true, signal:AbortSignal.timeout(10000),
                        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},
                        body:JSON.stringify({url,cart_revision:cartRevision,...draft})
                    });
                    const result = await response.json();
                    if (!response.ok || !result.ok) throw Error("Unable to share this draft.");
                    return result;
                })).finally(() => {
                    if (draftWrites.get(scope) === task) draftWrites.delete(scope);
                });
                draftWrites.set(scope,task);
                return task;
            },
            warnIn(element) { warning = element; },
            saveLayout(before) {
                write(layoutKey,[...expanded]);
                queue("expanded",[...expanded],before);
            },
            loadSelection: () => new Map(selected),
            saveSelection(items,partial) {
                if (same(items,selected)) return;
                const before = selected;
                selected = items;
                write(selectionKey,items);
                queue("selected",items,partial ? before : null);
            }
        };
    }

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
        renderServings(meta,row);
    }

    function renderServings(meta, row, scale = row.quantity, adjustable = false) {
        const base = row.base_serving_count;
        const portions = n => formatRecipeScaledNumber(n) + (n === 1 ? " serving" : " servings");
        const direct = row.cart?.direct;
        meta.querySelector("[data-yield]").textContent = base && (!direct || scale !== 1)
            ? portions(base) + " per batch" : "";
        meta.querySelector("[data-portions]").hidden = !direct;
        if (!direct) return;
        const trigger = meta.querySelector("[data-cart-scale]");
        const validScale = scale > 0 && scale <= 1000;
        const multiplier = validScale ? formatRecipeScaledNumber(scale) + "×" : "Scale";
        trigger.disabled = !adjustable;
        trigger.setAttribute("aria-label",validScale ? "Scale recipe, " + multiplier : "Scale recipe");
        trigger.querySelector("[data-multiplier]").textContent = multiplier;
        meta.querySelector("[data-servings]").textContent = base && validScale ? " · " + portions(base * scale) : "";
        for (const preset of meta.querySelectorAll("[data-scale]")) {
            preset.setAttribute("aria-pressed", Number(preset.dataset.scale) === scale);
        }
    }

    // The same recipe can wrap differently on a phone. Prefer the row at the
    // top edge, keeping the relative distance as a fallback for hidden rows.
    function scrollPosition(body) {
        const max = body.scrollHeight - body.clientHeight;
        if (max <= 0) return null;
        const top = Math.max(0,Math.min(max,Math.round(body.scrollTop)));
        const position = {top,max};
        if (!top || top === max) return position;
        const rect = body.getBoundingClientRect();
        const hit = document.elementFromPoint(rect.left + body.clientWidth / 2,rect.top + 0.5);
        const row = hit?.closest("[data-cart-anchor]");
        if (row && body.contains(row)) {
            position.anchor = row.dataset.cartAnchor;
            position.offset = Math.max(0,Math.min(top,Math.round(rect.top - row.getBoundingClientRect().top)));
        }
        return position;
    }

    function restoreScroll(body, position) {
        const max = body.scrollHeight - body.clientHeight;
        let target = max * position.top / position.max;
        if (position.anchor) {
            const row = [...body.querySelectorAll("[data-cart-anchor]")].find(item =>
                item.dataset.cartAnchor === position.anchor && item.getClientRects().length);
            if (row) {
                const rect = row.getBoundingClientRect();
                // An expanded editor can be collapsed on the other device.
                // Show its heading when the original offset no longer fits.
                target = body.scrollTop + rect.top - body.getBoundingClientRect().top +
                    (position.offset < rect.height ? position.offset : 0);
            }
        }
        body.scrollTop = Math.max(0,Math.min(max,Math.round(target)));
    }

    const lineEditors = new WeakMap();
    function syncRowActions(parent) {
        for (const actions of parent.querySelectorAll(".rl-row-actions")) {
            const scope = actions.closest(".rl-line-group,.rl-review-lines");
            const [expand,collapse] = actions.children;
            const active = document.activeElement;
            expand.disabled = !scope.querySelector("details[data-cart-row]:not([open])");
            collapse.disabled = !scope.querySelector("details[data-cart-row][open]");
            if (active === expand && expand.disabled) collapse.focus({preventScroll:true});
            if (active === collapse && collapse.disabled) expand.focus({preventScroll:true});
        }
    }

    // The pantry service reconciles stock across the whole list. Never scale a
    // purchase locally or assume that the recipe quantity is the amount to buy.
    function renderLines(parent, lines, append, addEditor, projected, preferences) {
        const icons = parent.closest("dialog").querySelector("[data-review-icons]").content;
        const icon = key => icons.querySelector("[data-" + key + "] svg").cloneNode(true);
        const groups = {check:[], buy:[], covered:[]};
        for (const line of lines) {
            groups[!line.buy ? "check" : line.covered ? "covered" : "buy"].push(line);
        }
        function rowActions(header,scope,title) {
            const actions = append(header,"div","","rl-row-actions");
            for (const [label,open] of [["Expand",true],["Collapse",false]]) {
                const button = append(actions,"button",title ? label : label + " all");
                button.type = "button";
                button.setAttribute("aria-label",label + " all ingredients" + (title ? " in " + title : ""));
                button.onclick = () => {
                    const items = [...scope.querySelectorAll("details[data-cart-row]")];
                    if (preferences) return preferences.setRows(items.map(item => item.dataset.cartRow),open);
                    for (const item of items) {
                        if (item.open !== open) lineEditors.get(item)(open);
                    }
                    syncRowActions(parent);
                };
            }
        }
        if (Object.values(groups).filter(rows => rows.length).length > 1) {
            const overview = append(parent,"div","","rl-row-overview");
            if (parent.closest('[data-cart-mode="bulk"]')) overview.dataset.cartAnchor = "overview";
            append(overview,"strong","Ingredients (" + lines.length + ")");
            rowActions(overview,parent);
        }
        for (const [kind, title] of [["check","Needs review"],["buy","To buy"],["covered","Already covered"]]) {
            const rows = groups[kind];
            if (!rows.length) continue;
            const group = append(parent,"div","","rl-line-group rl-" + kind);
            group.dataset.cartAnchor = kind;
            const heading = append(group,"div","","rl-line-heading");
            const caption = append(heading,"div","","rl-line-caption");
            const label = append(caption,"h4",title + " (" + rows.length + ")");
            label.prepend(icon(kind));
            const checking = kind === "check";
            const hasSources = rows.some(line => line.sources?.length);
            append(caption,"span",checking && hasSources ? "This recipe" : "Whole list");
            rowActions(heading,group,title);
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
                const id = line.edit?.id || line.row_id;
                if (!id) continue;
                if (line.edit) item.dataset.quantityId = id;
                item.dataset.cartRow = id;
                item.dataset.cartAnchor = "line:" + id;
                // Native toggle events are asynchronous and can be coalesced.
                // Remember the state we rendered so only user changes publish.
                let editor, opened = false;
                function setOpen(value, prepare = false) {
                    if (!value && opened) {
                        if (item.contains(document.activeElement)) summary.focus({preventScroll:true});
                        editor?.collapse();
                    }
                    opened = item.open = value;
                    if (line.edit && (value || prepare)) editor ??= addEditor(item,detail,line);
                    return editor;
                }
                lineEditors.set(item,setOpen);
                if (preferences?.rowOpen(id)) setOpen(true);
                item.ontoggle = () => {
                    if (!item.isConnected || item.open === opened) return;
                    setOpen(item.open);
                    preferences?.setRows([id],opened);
                    if (!preferences) syncRowActions(parent);
                    if (opened) item.scrollIntoView({block:"nearest"});
                };
            }
        }
        syncRowActions(parent);
    }

    function quantityControl(container, row, index, append, onInput, shareCursor) {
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
        // Native number controls don't expose a text selection. Keep the decimal
        // keyboard, spinbutton semantics and arrow keys for shared servings.
        if (shareCursor) {
            field.type = "text";
            field.maxLength = 60;
            field.dataset.cartCursor = "servings";
            field.setAttribute("role","spinbutton");
            field.setAttribute("aria-valuemin",field.min);
            field.setAttribute("aria-valuemax",field.max);
            field.onkeydown = event => {
                if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
                event.preventDefault();
                buttons[Number(event.key === "ArrowUp")].click();
            };
        }
        function number() {
            if (!shareCursor) return field.valueAsNumber;
            const text = field.value.replace(",",".");
            return /^(?:\d+\.?\d*|\.\d+)$/.test(text) ? Number(text) : NaN;
        }
        function limits() {
            const value = number();
            buttons[0].disabled = !(value > 1);
            buttons[1].disabled = value >= Number(field.max);
            if (shareCursor) {
                if (Number.isFinite(value)) field.setAttribute("aria-valuenow",String(value));
                else field.removeAttribute("aria-valuenow");
            }
        }
        field.oninput = () => { limits(); onInput(number()); };
        function setValue(value) {
            const formatted = formatRecipeScaledNumber(value);
            if (number() === Number(formatted)) return;
            field.value = formatted;
            field.oninput();
        }
        for (const button of buttons) {
            const delta = Number(button.dataset.step);
            button.setAttribute("aria-label",(delta > 0 ? "Increase " : "Decrease ") + unit.toLowerCase() + " for " + row.name);
            button.onclick = () => {
                const next = (number() || 0) + delta;
                setValue(Math.min(Number(field.max), Math.max(0, next)));
            };
        }
        function show(value, visible) {
            container.hidden = !visible;
            field.disabled = !visible;
            field.value = formatRecipeScaledNumber(value);
            limits();
        }
        return {show, setValue};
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
        let timer, token, revision = 0, currentLines, quantityCsrf, pendingCart, updateNotice;
        let edits = new Map();
        let initialResets = [], resetOptions = [];
        let snapshot, restoreControls, sharedDraft, draftTimer, queuedDraft, activeField, reviewingRemote = false;
        let queuedCursor, pendingCursor, cursorId, lastPosition, restoringCursor = false, composing = false;
        let queuedScroll, pendingScroll, scrollId, lastScrollTop = 0;
        let draftSequence = 0;
        function useSnapshot(data) {
            snapshot = data;
            const row = chosen[0];
            row.cart = data.cart;
            row.quantity = data.cart.quantity;
            row.base_serving_count = data.base_serving_count;
            currentLines = data.lines;
            initialResets = resetOptions = data.ingredient_resets || [];
        }
        // Keep the preview's identity stable when the user changes quantities
        // or temporarily skips one of the selected recipes.
        const previewUrls = single ? null : chosen.map(row => row.url.trim()).sort();
        const preferences = cartPreferences(single ? chosen[0].url : null, previewUrls);
        let requestPreferences = !showDetails && (!single || !removing);
        const controller = new AbortController();
        window.addEventListener("pagehide",preferences.flush,{signal:controller.signal});
        dialog.addEventListener("close",preferences.flush,{once:true});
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
            apply.hidden = value || !!pendingCart;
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
                await preferences.waiting;
                if (!dialog.open || controller.signal.aborted) return;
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
                useSnapshot(data);
                quantityCsrf = data.quantity_csrf;
                preferences.connect(data);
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
        const note = append(toolbar,"small","Changes apply to this cart only.");
        const resetRecipe = append(toolbar,"button","Reset recipe","rl-reset-recipe");
        resetRecipe.type = "button";
        resetRecipe.title = "Restore original ingredients and quantities at the selected servings";
        const add = append(toolbar,"button","Add ingredient","rl-add-ingredient");
        add.type = "button";
        const groups = append(tools,"div","","rl-reset-groups");
        groups.setAttribute("role","group");
        groups.setAttribute("aria-label","Reset by group");
        const removed = append(tools,"div","","rl-removed");
        const syncWarning = append(single ? tools : content,"small","Couldn’t sync this cart. Retrying automatically…","rl-warning");
        syncWarning.hidden = true;
        preferences.warnIn(syncWarning);
        // Only persist changes that exist in the saved cart. A draft addition
        // or removal vanishes when the dialog closes without an update.
        const savedGroupMap = () => new Map(initialResets.map(option => [option.quantity_id || option.id,option.status]));
        let savedGroups = savedGroupMap();
        const remembered = showDetails ? preferences.loadSelection() : new Map();
        const stillEligible = ([id,kind]) => savedGroups.get(id) === kind;
        const selectedResets = new Map([...remembered].filter(stillEligible));
        function rememberSelection(partial) {
            preferences.saveSelection([...selectedResets].filter(stillEligible),partial);
        }
        if (remembered.size !== selectedResets.size) rememberSelection();
        const chevron = dialog.querySelector("[data-review-icons]").content.querySelector("[data-expand] svg");
        const clearSelection = dialog.querySelector("[data-clear-resets]");
        const resetSelected = dialog.querySelector("[data-reset-selected]");
        let previewStatus = "";
        function showResetActions() {
            const choosing = !tools.hidden && selectedResets.size > 0;
            clearSelection.hidden = resetSelected.hidden = !choosing;
            resetSelected.textContent = "Reset selected (" + selectedResets.size + ")";
            status.textContent = choosing ? "You’ll preview these changes before saving." : previewStatus;
        }
        dialog.addEventListener("close",() => {
            clearSelection.hidden = resetSelected.hidden = true;
            clearSelection.onclick = resetSelected.onclick = null;
        },{once:true});
        let addedIds = new Map();
        const ingredientEdits = changes => [...changes.values()].filter(change => change.operation);
        const resetKey = option => "reset:" + option.id;
        const availableResets = () => edits.has("reset") ? [] :
            resetOptions.filter(option => !edits.has(resetKey(option)));
        const resetError = message => status.textContent = message;
        resetRecipe.onclick = () => {
            // Dropping the draft also undoes any additions and removals not yet saved.
            const candidate = new Map();
            if (resetOptions.length) candidate.set("reset",{operation:"reset"});
            review({candidate,restoring:true,invalid:resetError});
        };
        // A shopping row may have both a saved change and an unsaved one.
        // Count it once, using its current relationship to the original recipe.
        function groupedChanges(available) {
            const rows = new Map();
            for (const option of available) {
                const id = option.quantity_id || option.id;
                if (!rows.has(id)) rows.set(id,{id,status:option.status,options:[]});
                rows.get(id).options.push(option);
            }
            for (const id of addedIds.keys()) {
                const row = rows.get(id);
                if (row) row.status = "changed";
                else rows.set(id,{id,status:"added",options:[]});
            }
            for (const [id,edit] of edits) {
                if (edit.operation === "remove") {
                    const row = rows.get(id);
                    if (row?.status === "added") rows.delete(id);
                    else rows.set(id,{id,status:"removed",options:row?.options || []});
                } else if (!edit.operation && !rows.has(id)) {
                    rows.set(id,{id,status:"changed",options:[]});
                }
            }
            return [...rows.values()];
        }
        function restoreIngredients(entries, label) {
            const candidate = new Map(edits);
            for (const {id,options} of entries) {
                candidate.delete(id);
                if (addedIds.has(id)) candidate.delete(addedIds.get(id));
                for (const option of options)
                    candidate.set(resetKey(option),{operation:"reset_ingredient",change:option.id});
            }
            // All selected resets share one server preview, apply token and undo step.
            const message = label && entries.length + " " + label.toLowerCase() +
                (entries.length === 1 ? " ingredient reset." : " ingredients reset.");
            review({candidate,id:label ? undefined : entries[0].id,groupMessage:message,restoring:true,invalid:resetError});
        }
        function restoreIngredient(option) {
            restoreIngredients([{id:option.quantity_id,options:[option]}]);
        }
        function removalAction(row,id,name,option) {
            const edit = edits.get(id);
            const undo = edit?.operation === "remove";
            const button = append(row,"button",undo ? "Undo" : "Reset","rl-restore-one");
            button.type = "button";
            button.setAttribute("aria-label",(undo ? "Undo removal of " : "Reset ") + name);
            button.onclick = () => {
                if (!undo) return restoreIngredient(option);
                const candidate = new Map(edits);
                if (edit.previous) candidate.set(id,edit.previous);
                else candidate.delete(id);
                review({candidate,id,invalid:resetError});
            };
        }
        function showResetGroups(entries,lines) {
            preferences.onChange(null);
            groups.replaceChildren();
            // Previews may hide a checked ingredient. Leave its saved selection
            // intact until the preview is applied or the user changes the checks.
            const current = new Map(entries.map(entry => [entry.id,entry.status]));
            for (const [id,kind] of selectedResets) {
                if (current.get(id) !== kind) selectedResets.delete(id);
            }
            if (!entries.length) return;
            const byId = new Map(lines.map(line => [line.edit?.id,line]));
            const groupControls = [];
            function select(ids,checked,replaceAll = false) {
                for (const id of ids) {
                    if (checked) selectedResets.set(id,current.get(id));
                    else selectedResets.delete(id);
                }
                rememberSelection(!replaceAll);
                syncSelection();
                showResetActions();
            }
            function selectionToggle(parent,items,group) {
                const bulk = append(parent,"label","","rl-select-group");
                const input = append(bulk,"input");
                input.type = "checkbox";
                input.onchange = () => select(items.keys(),input.checked,items === current);
                const caption = append(bulk,"span");
                return count => {
                    input.checked = count === items.size;
                    input.indeterminate = count > 0 && count < items.size;
                    const action = input.checked ? "Deselect all" : "Select all";
                    caption.textContent = group ? action : action + " ingredients";
                    if (group) input.setAttribute("aria-label",action + " " + group.toLowerCase() + " ingredients");
                };
            }
            append(groups,"small","Reset by group");
            const overview = append(groups,"div","","rl-reset-overview");
            overview.dataset.cartAnchor = "overview";
            const visibility = append(overview,"div","","rl-reset-visibility");
            const expandAll = append(visibility,"button","Expand all");
            const collapseAll = append(visibility,"button","Collapse all");
            expandAll.type = collapseAll.type = "button";
            expandAll.onclick = () => setExpanded(true);
            collapseAll.onclick = () => setExpanded(false);
            const syncAll = selectionToggle(overview,current);
            // Change only visibility. Keep the checkboxes and the pending reset intact.
            function setExpanded(open,only) {
                const before = only && [...preferences.expanded];
                for (const {kind} of groupControls) {
                    if (only && only !== kind) continue;
                    if (open) preferences.expanded.add(kind);
                    else preferences.expanded.delete(kind);
                }
                preferences.saveLayout(before);
                const focused = document.activeElement;
                syncExpansion();
                if (focused === expandAll || focused === collapseAll)
                    (open ? collapseAll : expandAll).focus({preventScroll:true});
            }
            function syncExpansion() {
                let opened = 0;
                for (const {kind,toggle,panel} of groupControls) {
                    const open = preferences.expanded.has(kind);
                    if (!open && panel.contains(document.activeElement)) toggle.focus({preventScroll:true});
                    panel.hidden = !open;
                    toggle.setAttribute("aria-expanded",String(open));
                    if (open) opened++;
                }
                expandAll.disabled = opened === groupControls.length;
                collapseAll.disabled = opened === 0;
            }
            for (const [kind,label] of resetGroupLabels) {
                const members = entries.filter(entry => entry.status === kind);
                const header = append(groups,"div","","rl-reset-heading");
                header.dataset.cartAnchor = kind;
                const title = label + " (" + members.length + ")";
                const toggle = append(header,"button",title,"rl-reset-toggle");
                toggle.prepend(chevron.cloneNode(true));
                const badge = append(toggle,"small");
                const all = append(header,"button","Reset all","rl-reset-all");
                toggle.type = all.type = "button";
                toggle.disabled = all.disabled = !members.length;
                all.setAttribute("aria-label","Reset all " + label.toLowerCase() + " ingredients (" + members.length + ")");
                all.onclick = () => restoreIngredients(members,label);
                const panel = append(groups,"div","","rl-reset-options");
                panel.setAttribute("role","group");
                panel.setAttribute("aria-label",label + " ingredients");
                if (!members.length) {
                    panel.hidden = true;
                    toggle.setAttribute("aria-expanded","false");
                    continue;
                }
                toggle.onclick = () => setExpanded(panel.hidden,kind);
                const choices = new Map();
                const syncGroup = selectionToggle(panel,choices,label);
                groupControls.push({kind,toggle,panel,badge,syncGroup,choices});
                for (const {id,options} of members) {
                    const line = byId.get(id);
                    const name = line?.name || edits.get(id)?.name || options[0]?.name || edits.get(addedIds.get(id))?.name;
                    const row = append(panel,"div");
                    row.dataset.cartAnchor = "option:" + id;
                    const choice = append(row,"label");
                    const check = append(choice,"input");
                    check.type = "checkbox";
                    check.setAttribute("aria-label",name);
                    choices.set(id,check);
                    check.onchange = () => select([id],check.checked);
                    const text = append(choice,"span",kind === "removed" ? name + " removed" : name);
                    const original = options.map(option => option.original).filter(Boolean).join(" + ");
                    if (original) append(text,"small","Original · " + original);
                    if (kind === "removed") removalAction(row,id,name,options[0]);
                    else if (line?.need) append(choice,"small","List · " + line.need);
                }
            }
            function syncSelection() {
                syncAll(selectedResets.size);
                for (const {badge,syncGroup,choices} of groupControls) {
                    let count = 0;
                    for (const [id,check] of choices) {
                        check.checked = selectedResets.has(id);
                        if (check.checked) count++;
                    }
                    syncGroup(count);
                    badge.textContent = count ? count + " selected" : "";
                }
            }
            clearSelection.onclick = () => {
                select(current.keys(),false,true);
                overview.querySelector("input").focus();
            };
            resetSelected.onclick = () => restoreIngredients(entries.filter(entry => selectedResets.has(entry.id)),"Selected");
            preferences.onChange(selectionChanged => {
                if (!dialog.open || !overview.isConnected) return;
                syncExpansion();
                if (!selectionChanged) return;
                // Preserve local draft rows and never select an ingredient
                // that changed groups since this cart was loaded.
                const saved = preferences.loadSelection();
                for (const [id,kind] of current) {
                    if (savedGroups.get(id) !== kind) continue;
                    if (saved.get(id) === kind) selectedResets.set(id,kind);
                    else selectedResets.delete(id);
                }
                syncSelection();
                if (!tools.inert && !content.inert) showResetActions();
            });
            if (!showDetails) preferences.watch(controller.signal);
            syncExpansion();
            syncSelection();
        }
        function showChanges(lines) {
            removed.replaceChildren();
            const available = availableResets();
            const entries = groupedChanges(available);
            showResetGroups(entries,lines);
            resetRecipe.hidden = !available.length && ![...edits.values()].some(edit =>
                !edit.operation || edit.operation === "add" || edit.operation === "remove");
            note.hidden = !resetRecipe.hidden;
            // Removing a cart-only addition leaves no difference from the
            // original recipe, but the user can still undo that draft removal.
            for (const [id, edit] of edits) {
                if (edit.operation !== "remove" || entries.some(entry => entry.id === id)) continue;
                const row = append(removed,"div");
                append(row,"span",edit.name + " removed");
                removalAction(row,id,edit.name);
            }
        }
        const currentTotals = append(content, "div", "", "rl-review-lines");
        const rowPreferences = single && removing ? null : preferences;
        rowPreferences?.onRows(() => {
            if (controller.signal.aborted || !dialog.open) return;
            // Keep the original and projected lists in step, including when
            // a quantity edit moves an ingredient into another section.
            for (const item of content.querySelectorAll("[data-cart-row]")) {
                const opened = preferences.rowOpen(item.dataset.cartRow);
                if (item.open !== opened) lineEditors.get(item)(opened);
            }
            syncRowActions(content);
            lastScrollTop = content.scrollTop;
        });
        function renderCurrent() {
            currentTotals.replaceChildren();
            if (currentLines.length) renderLines(currentTotals,currentLines,append,addEditor,false,rowPreferences);
            else append(currentTotals,"small","Open the shopping list for the current quantities.","rl-review-note");
        }
        if (showDetails) renderCurrent();
        const totals = append(content, "div", "", "rl-review-lines");
        function restorePreviewScroll(position) {
            if (!position || !dialog.open || controller.signal.aborted) return;
            // Wait for the projection and expanded rows to determine the final
            // scroll range, including on the first review after reopening.
            if (totals.inert || reviewingRemote || document.hidden) {
                pendingScroll = position;
                return;
            }
            pendingScroll = undefined;
            restoreScroll(content,position);
            lastScrollTop = content.scrollTop;
        }
        if (!single) {
            const signal = controller.signal;
            preferences.onPreviewScroll(restorePreviewScroll);
            content.addEventListener("scroll",rememberScroll,{signal,passive:true});
            document.addEventListener("visibilitychange",() => {
                if (document.hidden) preferences.flush();
                else restorePreviewScroll(pendingScroll);
            },{signal});
        }
        add.onclick = () => openIngredient();
        function openIngredient(mirrored = false) {
            clearField();
            const form = append(tools,"form","","rl-ingredient-form");
            form.dataset.cartAnchor = "form";
            tools.insertBefore(form,groups);
            const name = append(append(form,"label","Ingredient"),"input");
            const amount = append(append(form,"label","Amount"),"input");
            name.placeholder = "e.g. Cilantro";
            amount.placeholder = "e.g. ½ cup";
            name.maxLength = 140;
            amount.maxLength = 60;
            name.dataset.cartCursor = "ingredient";
            amount.dataset.cartCursor = "amount";
            name.required = amount.required = true;
            append(form,"small","This amount is for the selected servings. The saved recipe stays unchanged.");
            const error = append(form,"small","","rl-warning");
            error.setAttribute("role","alert");
            const buttons = append(form,"div");
            const back = append(buttons,"button","Cancel");
            back.type = "button";
            const submit = append(buttons,"button","Add","rl-primary");
            submit.type = "submit";
            const disabled = apply.disabled;
            function drafting(value) {
                toolbar.hidden = groups.hidden = value;
                more.inert = quantity.inert = meta.inert = list.inert = removed.inert = currentTotals.inert = totals.inert = value;
                apply.disabled = value || disabled;
                open.disabled = value;
            }
            const binding = {
                kind:"add", mirrored,
                matches: field => field?.kind === "add" && name.value === field.name && amount.value === field.value,
                fill(field) {
                    syncText(name,field.name);
                    syncText(amount,field.value);
                    error.textContent = "";
                },
                clear() {
                    if (!binding.mirrored) drafting(false);
                    add.hidden = false;
                    form.remove();
                }
            };
            activeField = binding;
            function close() {
                clearField();
                add.focus();
                stageField(null);
                catchUp();
            }
            back.onclick = close;
            name.oninput = amount.oninput = () => {
                if (binding.mirrored) {
                    releaseMirror();
                    drafting(true);
                }
                stageField(name.value || amount.value ? {kind:"add",name:name.value,value:amount.value} : null);
            };
            form.onsubmit = event => {
                event.preventDefault();
                event.stopPropagation();
                const candidate = new Map(edits);
                const addition = Symbol();
                const change = {operation:"add",name:name.value.trim(),value:amount.value.trim()};
                if (!quantity.hidden) change.scale = recipes[0].quantity;
                candidate.set(addition,change);
                error.textContent = "";
                clearField();
                review({candidate,addition,invalid(message) {
                    activeField = binding;
                    binding.mirrored = false;
                    tools.insertBefore(form,groups);
                    drafting(true);
                    error.textContent = message;
                    name.focus();
                }});
            };
            if (mirrored) {
                add.hidden = true;
            } else {
                drafting(true);
                name.focus();
            }
            form.scrollIntoView({block:"nearest"});
            return binding;
        }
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
            if (endpoint === "apply" && sharedDraft) body.draft_id = sharedDraft.id;
            if (changes.size || body.draft_id) {
                headers["X-CSRF-Token"] = quantityCsrf;
                const quantities = [...changes.values()].filter(change => !change.operation);
                const ingredients = ingredientEdits(changes);
                if (quantities.length) body.quantity_changes = quantities;
                if (ingredients.length) body.ingredient_changes = ingredients.map(change =>
                    change.operation === "remove" ? {operation:"remove",id:change.id,version:change.version} : change);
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
            field.dataset.cartCursor = "total";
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
            const option = availableResets().find(option => option.quantity_id === id);
            if (option?.original) append(editor,"small","Original for these servings · " + option.original);
            const actions = append(editor,"div","","rl-ingredient-actions");
            if (option) {
                const restore = append(actions,"button","Reset ingredient","rl-reset-ingredient");
                restore.type = "button";
                restore.setAttribute("aria-label","Reset " + line.name);
                restore.onclick = () => restoreIngredient(option);
            }
            const remove = append(actions,"button","Remove ingredient","rl-remove-ingredient");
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
            const binding = {
                kind:"total", id, mirrored:false,
                matches: incoming => incoming?.kind === "total" && incoming.id === id && field.value === incoming.value,
                fill(incoming) {
                    syncText(field,incoming.value);
                    error.textContent = "";
                    field.removeAttribute("aria-invalid");
                    updateDraft();
                },
                clear() {
                    field.value = value;
                    updateDraft();
                    binding.mirrored = false;
                },
                collapse() {
                    if (queuedCursor?.item === id) queuedCursor = null;
                    if (pendingCursor?.item === id) pendingCursor = null;
                    if (activeField !== binding || !draft) return;
                    // Keep a partially typed total, but don't leave the other
                    // controls locked by an editor that is no longer visible.
                    lockEditor(false);
                    binding.wasDisabled = apply.disabled;
                    binding.mirrored = true;
                    apply.disabled = true;
                }
            };
            function updateDraft() {
                const changed = field.value.trim() !== value;
                confirm.textContent = checking && !changed && value ? "Confirm" : "Set total";
                confirm.disabled = !checking && !changed;
                actions.hidden = changed;
                revert.hidden = !changed && !edits.has(id);
                revert.textContent = changed ? "Cancel edit" : "Undo edit";
                // A remote preview remains editable, but only a local edit
                // should lock the rest of this device's controls.
                if (binding.mirrored) return;
                lockEditor(changed);
            }
            function lockEditor(changed) {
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
                more.inert = quantity.inert = meta.inert = list.inert = tools.inert = changed;
                for (const other of content.querySelectorAll("[data-quantity-id]")) {
                    if (other !== item) other.inert = changed;
                }
                if (!changed) queueMicrotask(catchUp);
            }
            function cancelEdit() {
                field.value = value;
                field.oninput();
            }
            revert.onclick = () => {
                if (draft || binding.mirrored) {
                    cancelEdit();
                    field.focus();
                    return;
                }
                const candidate = new Map(edits);
                candidate.delete(id);
                review({candidate,invalid,id});
            };
            field.oninput = () => {
                if (activeField !== binding) clearField();
                else releaseMirror();
                error.textContent = "";
                field.removeAttribute("aria-invalid");
                updateDraft();
                activeField = draft ? binding : null;
                stageField(draft ? {kind:"total",id,name:line.name,value:field.value} : null);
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
                    activeField = binding;
                    field.value = entry;
                    invalid(message);
                }});
            };
            return binding;
        }
        function resetProjection(lines = currentLines || []) {
            clearSelection.hidden = resetSelected.hidden = true;
            totals.replaceChildren();
            currentTotals.hidden = false;
            currentTotals.inert = totals.inert = tools.inert = false;
            showChanges(lines);
        }
        function summaryFor(parent, id) {
            return [...parent.querySelectorAll("[data-quantity-id]")].find(el => el.dataset.quantityId === id)?.querySelector("summary");
        }
        function review({candidate,invalid,id,advance,addition,rescale,restoring,groupMessage,remote=false} = {}) {
            if (remote || activeField?.mirrored) clearField();
            const generation = ++revision;
            reviewingRemote = remote;
            clearTimeout(draftTimer);
            queuedDraft = queuedCursor = queuedScroll = undefined;
            if (single) pendingCursor = pendingScroll = undefined;
            clearTimeout(timer);
            const previousStatus = status.textContent;
            const wasDisabled = apply.disabled;
            apply.disabled = true;
            // A different serving count or ingredient selection changes the
            // quantity basis. Never carry a previous list override across it.
            const changes = candidate || new Map([...edits].filter(([,edit]) => rescale && edit.operation));
            const reset = !candidate && changes.size < edits.size;
            if (!candidate) edits = changes;
            const active = payload(changes);
            showReviewOnly(!active.length);
            const editing = active[0]?.action;
            tools.hidden = !single || removing || editing === "remove" || !(showDetails && currentLines.length);
            content.classList.toggle("rl-removing",editing === "remove" && single);
            if (single && !removing) {
                renderServings(meta,chosen[0],active[0]?.quantity,!quantity.hidden);
                apply.textContent = editing === "remove" ? "Remove from cart" : "Update cart";
                meta.querySelector("[data-caption]").textContent = {
                    remove:"Remove from cart", another:"Add another batch", add:showDetails ? "Add extra quantity" : caption,
                    adjust:"Adjust quantity"
                }[editing] || caption;
            }
            if (!active.length) {
                edits = changes;
                addedIds.clear();
                resetOptions = initialResets;
                resetProjection();
                status.textContent = showDetails ? "" : removing ? "No direct quantities to remove." : "Choose a recipe to add or adjust.";
                if (candidate && !remote) (summaryFor(currentTotals,id) || add).focus();
                if (restoring) status.textContent = groupMessage || "Original ingredients restored for the selected servings.";
                previewStatus = status.textContent;
                showResetActions();
                if (!remote) publishPreview();
                reviewingRemote = false;
                if (remote) showRemoteFields();
                catchUp();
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
                    if (rescale && ingredientEdits(changes).some(edit => edit.operation === "remove")) {
                        // A serving change generates new quantity versions. Keep the
                        // exclusions bound to the same rows in the new projection.
                        const resets = new Map([...changes].filter(([,edit]) =>
                            edit.operation === "reset" || edit.operation === "reset_ingredient"));
                        const base = editing === "quantities" && !resets.size ? currentLines :
                            (await send("review",{recipes:active},resets)).lines;
                        if (revision !== generation || !dialog.open) return;
                        for (const [key,edit] of changes) {
                            if (edit.operation !== "remove") continue;
                            const row = base.find(line => line.edit?.id === key && line.sources?.length);
                            if (!row) throw Error("The ingredients changed. Reopen the recipe to review them.");
                            changes.set(key,{...edit,version:row.edit.version,previous:null});
                        }
                    }
                    if (requestPreferences) await preferences.waiting;
                    const body = {recipes:active,include_reset_preferences:requestPreferences};
                    if (requestPreferences && previewUrls && active.length < previewUrls.length) {
                        const included = new Set(active.map(row => row.url.trim()));
                        body.skipped_urls = previewUrls.filter(url => !included.has(url));
                    }
                    const result = await send("review",body,changes);
                    if (!dialog.open || revision !== generation) return;
                    if (requestPreferences) {
                        requestPreferences = false;
                        preferences.connect(result);
                        preferences.watch(controller.signal);
                    }
                    token = result.token;
                    edits = changes;
                    resetOptions = result.ingredient_resets || [];
                    const additions = [...changes.keys()].filter(k => changes.get(k).operation === "add");
                    addedIds = new Map((result.added_ingredients || []).map((item,i) => [item,additions[i]]));
                    if (addition) id = [...addedIds].find(([,key]) => key === addition)?.[0];
                    resetProjection(result.lines);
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
                        renderLines(totals,result.lines,append,addEditor,true,rowPreferences);
                    }
                    status.textContent = active.length + (active.length === 1 ? " recipe" : " recipes") +
                        " · " + result.added + (result.added === 1 ? " new item" : " new items") +
                        " · " + result.removed + " removed";
                    if (single && !removing && editing === "remove")
                        status.textContent = "Only this recipe’s direct quantities will be removed. Other recipes, manual items and meal plans stay in the cart.";
                    if (ingredients.length && !result.lines.length) {
                        status.textContent = "All ingredients removed. Update cart to remove this recipe from the list.";
                    } else if (groupMessage) {
                        status.textContent = groupMessage + " Update cart to save.";
                    } else if (edits.has("reset") && edits.size === 1) {
                        status.textContent = "Original ingredients and quantities at the selected servings. Update cart to save.";
                    } else if (ingredients.length) {
                        status.textContent = edits.size + (edits.size === 1 ? " change" : " changes") + " · Update cart to save.";
                    } else if (edits.size) {
                        status.textContent = edits.size + (edits.size === 1 ? " total confirmed" : " totals confirmed") +
                            " · Update cart to save.";
                    } else if (reset) status.textContent += " · Review amounts again for the new quantities.";
                    if (remote && sharedDraft) status.textContent = "Shared draft · " + status.textContent;
                    previewStatus = status.textContent;
                    showResetActions();
                    apply.disabled = false;
                    if (!remote) publishPreview();
                    reviewingRemote = false;
                    if (remote) showRemoteFields();
                    if (candidate && !remote) {
                        const next = groupMessage ? groups.querySelector("button:enabled") :
                            advance && totals.querySelector(".rl-check summary");
                        (next || summaryFor(totals,id) || removed.querySelector("button") || add).focus();
                    }
                    if (!single) restorePreviewScroll(pendingScroll);
                } catch (error) {
                    if (revision === generation && dialog.open) {
                        reviewingRemote = false;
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
        const presets = meta.querySelector(".rl-scale-presets");
        if (presets) controller.signal.addEventListener("abort",() => { presets.onclick = null; },{once:true});
        function configureRecipe(row) {
            const {direct, planned} = row.cart || {};
            const item = append(list,"section");
            if (!single) {
                // Use the position in the sorted set, independent of display order.
                item.dataset.cartAnchor = "recipe:" + previewUrls.indexOf(row.url.trim());
                append(item,"strong",row.name);
            }
            if (planned && showDetails) {
                const note = append(item,"p","Meal plan quantities are protected. ");
                const link = append(note,"a","Manage in Meal Planner");
                link.href = scoped("/meal-planner" + (row.meal_plan ? "?meal_week=" + row.meal_plan.next_occurrence.date : ""));
                link.target = "_blank";
                link.rel = "noopener";
            } else if (planned) append(item,"small","Meal plan quantities are kept separately.");
            if (removing && !direct) {
                append(item,"small","No direct quantity to remove.");
                return;
            }
            if (!removing && !direct && !(row.has_ingredients ?? Object.keys(row.ingredients || {}).length)) {
                append(item,"small","No ingredients available. Complete this recipe first.");
                return;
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
                return;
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
            const stepper = quantityControl(controls, row, recipes.length, append, value => {
                entry.quantity = value / base;
                if (canAdjust) {
                    const unchanged = value === Number(formatRecipeScaledNumber(current * base));
                    select.value = entry.action = unchanged ? "skip" : "adjust";
                }
                review({rescale:true});
            },showDetails && !!snapshot?.cart_basis);
            if (single && direct) {
                presets.onclick = event => {
                    const preset = event.target.closest("[data-scale]");
                    if (!preset) return;
                    presets.hidePopover();
                    stepper.setValue(base * Number(preset.dataset.scale));
                    meta.querySelector("[data-cart-scale]").focus({preventScroll:true});
                };
            }
            function display() {
                entry.action = select.value;
                entry.quantity = current + Number(entry.action === "another");
                const adjustable = ["add","adjust"].includes(entry.action) || (canAdjust && entry.action === "skip");
                stepper.show(entry.quantity * base, adjustable);
            }
            display();
            if (showDetails) restoreControls = state => {
                select.value = state.action;
                display();
                entry.quantity = state.quantity;
                stepper.show(state.quantity * base,!controls.hidden);
            };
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
        for (const row of chosen) configureRecipe(row);
        // A draft contains only the editable inputs to review(). Every device
        // obtains its own calculated rows and apply token from that endpoint.
        function draftState(field = null) {
            const {action,quantity} = recipes[0];
            const input = dialog.querySelector('[data-cart-cursor="servings"]');
            // A number alone loses the caret's context in values like "1." or "2.50".
            if (!field && input && !input.disabled &&
                input.value !== formatRecipeScaledNumber(quantity * (chosen[0].base_serving_count || 1))) {
                field = {kind:"servings",value:input.value};
            }
            return field || action !== "skip" || edits.size ?
                {action,quantity,edits:[...edits.values()],field} : null;
        }
        function publishPreview() {
            if (!snapshot?.cart_basis || pendingCart || !recipes.length) return;
            queuedDraft = draftState();
            queuedCursor = position();
            queuedScroll = content.scrollTop ? scrollPosition(content) : null;
            flushDraft();
        }
        function stageField(field) {
            if (!snapshot?.cart_basis || pendingCart || !recipes.length) return;
            queuedDraft = draftState(field);
            queuedCursor = position();
            queuedScroll = content.scrollTop ? scrollPosition(content) : null;
            clearTimeout(draftTimer);
            draftTimer = setTimeout(flushDraft,250);
        }
        function position() {
            const input = document.activeElement;
            const field = input?.dataset.cartCursor;
            if (!field || !dialog.contains(input)) return null;
            const cursor = {field,start:input.selectionStart,end:input.selectionEnd,direction:input.selectionDirection};
            if (field === "total") cursor.item = input.closest("[data-quantity-id]").dataset.quantityId;
            return cursor;
        }
        function rememberCursor() {
            if (restoringCursor || composing || pendingCart || document.hidden || !dialog.open) return;
            const cursor = position();
            if (!cursor) {
                lastPosition = undefined;
                return;
            }
            const signature = JSON.stringify(cursor);
            if (signature === lastPosition) return;
            if (cursor.field === "servings" && tools.inert && !reviewingRemote) return;
            lastPosition = signature;
            pendingCursor = undefined;
            queuedCursor = cursor;
            // Text and its range travel together. Arrow keys, taps and selection
            // changes also work on untouched fields, without creating a draft.
            if (queuedDraft === undefined) {
                clearTimeout(draftTimer);
                draftTimer = setTimeout(flushDraft,120);
            }
        }
        function rememberScroll() {
            if (!dialog.open || content.inert || pendingCart || reviewingRemote || document.hidden ||
                content.scrollTop === lastScrollTop) return;
            lastScrollTop = content.scrollTop;
            const next = scrollPosition(content);
            if (!next) return;
            pendingScroll = undefined;
            if (!single) return preferences.setPreviewScroll(next);
            // Throttle continuous wheel/touch movement, keeping the last sample
            // ready to flush even if the dialog closes before the next tick.
            if (queuedScroll === undefined && queuedDraft === undefined && queuedCursor === undefined)
                draftTimer = setTimeout(flushDraft,150);
            queuedScroll = next;
        }
        function flushDraft() {
            clearTimeout(draftTimer);
            if (composing && dialog.open && !document.hidden) return;
            if ((queuedDraft === undefined && queuedCursor === undefined && queuedScroll === undefined) || pendingCart) return;
            // Coalesce movements during a slow write. A position must never
            // supersede a text update that may still need to be retried.
            if (queuedDraft === undefined && dialog.open && !document.hidden && preferences.finishDraft()) {
                draftTimer = setTimeout(flushDraft,120);
                return;
            }
            const state = queuedDraft;
            const cursor = queuedCursor;
            const scroll = queuedScroll;
            queuedDraft = queuedCursor = queuedScroll = undefined;
            const basis = snapshot.cart_basis;
            const sequence = ++draftSequence;
            preferences.writeDraft(async sendDraft => {
                if (pendingCart || basis !== snapshot.cart_basis) return;
                try {
                    const result = await sendDraft({basis,state,cursor,scroll,previous:sharedDraft?.id || null});
                    if (result.conflict) {
                        deferDraft(result.draft,result.cursor,result.scroll);
                    } else if (result.outdated) {
                        // Refresh the cart revision before retrying a shared-list change.
                        if (sequence === draftSequence && queuedDraft === undefined) {
                            queuedDraft = state;
                            if (queuedCursor === undefined) queuedCursor = cursor;
                            if (queuedScroll === undefined) queuedScroll = scroll;
                        }
                    } else {
                        if (state !== undefined) sharedDraft = result.draft;
                        if (cursor !== undefined && "cursor" in result) cursorId = result.cursor?.id;
                        if (scroll !== undefined && "scroll" in result) scrollId = result.scroll?.id;
                        syncWarning.hidden = true;
                    }
                } catch {
                    syncWarning.hidden = false;
                    if (sequence === draftSequence && queuedDraft === undefined && !controller.signal.aborted) {
                        queuedDraft = state;
                        if (queuedCursor === undefined) queuedCursor = cursor;
                        if (queuedScroll === undefined) queuedScroll = scroll;
                        draftTimer = setTimeout(flushDraft,2500);
                    }
                }
            });
        }
        function deferDraft(draft, cursor, scroll) {
            if (controller.signal.aborted || !dialog.open) return;
            pendingCart = {...snapshot,draft,cursor,scroll,draftConflict:true};
            updateNotice.firstElementChild.textContent = "Draft changed elsewhere. Loading it will replace your edits.";
            updateNotice.hidden = false;
            apply.hidden = true;
        }
        function syncText(input,value) {
            if (input.value === value) return;
            // Updating a control directly never emits another input event.
            // Keep a selection or caret in place when the field already has focus.
            const {selectionStart,selectionEnd,selectionDirection} = input;
            input.value = value;
            if (input === document.activeElement) {
                input.setSelectionRange(selectionStart,selectionEnd,selectionDirection);
                lastPosition = JSON.stringify(position());
            }
        }
        function releaseMirror() {
            if (!activeField?.mirrored) return;
            apply.disabled = activeField.wasDisabled;
            activeField.mirrored = false;
        }
        function clearField() {
            releaseMirror();
            activeField?.clear();
            activeField = null;
        }
        function sameField(field) {
            return activeField && activeField.kind === field?.kind && activeField.id === field.id;
        }
        function totalEditor(id,focus = false) {
            const item = summaryFor(currentTotals.hidden ? totals : currentTotals,id)?.parentElement;
            if (!item) return;
            const binding = lineEditors.get(item)(focus || item.open || preferences.rowOpen(id),true);
            syncRowActions(content);
            return {item,binding};
        }
        function showField(field) {
            if (field?.kind === "servings") {
                clearField();
                const input = quantity.querySelector('[data-cart-cursor="servings"]');
                // Formatting can only decorate the independently reviewed number.
                const formatted = value => formatRecipeScaledNumber(value.replace(",","."));
                if (input && formatted(field.value) === formatted(input.value))
                    syncText(input,field.value);
                return;
            }
            if (!field) return clearField();
            if (!sameField(field)) {
                clearField();
                if (field.kind === "add") {
                    openIngredient(true);
                } else {
                    const editor = totalEditor(field.id);
                    if (!editor) return;
                    activeField = editor.binding;
                    activeField.mirrored = true;
                    if (editor.item.open) editor.item.scrollIntoView({block:"nearest"});
                }
                // The current apply token doesn't include unfinished text.
                activeField.wasDisabled = apply.disabled;
                apply.disabled = true;
            }
            activeField.fill(field);
        }
        function showRemoteFields() {
            showField(sharedDraft?.state.field);
            receiveViewport(pendingCursor,pendingScroll);
        }
        function receiveViewport(cursor,scroll) {
            if (!snapshot?.cart_basis || pendingCart || queuedCursor !== undefined || queuedDraft !== undefined || composing ||
                controller.signal.aborted || !dialog.open || content.inert || !recipes.length) return;
            if (reviewingRemote || document.hidden) {
                pendingCursor = cursor;
                pendingScroll = scroll;
                return;
            }
            pendingCursor = pendingScroll = undefined;
            const matches = value => value === null || (value && value.basis === snapshot.cart_basis &&
                value.draft_id === (sharedDraft?.id || null));
            if (cursor?.id !== cursorId && matches(cursor)) receiveCursor(cursor);
            // Focus may scroll an editor into view. An explicit scroll made
            // after that edit wins, including when reopening on another device.
            if (queuedScroll === undefined && scroll?.id !== scrollId && matches(scroll)) {
                scrollId = scroll?.id;
                if (scroll) restoreScroll(content,scroll);
            }
            // Scroll events are asynchronous, including those from focus and
            // scrollIntoView. Don't send our own restoration back to a peer.
            lastScrollTop = content.scrollTop;
        }
        function receiveCursor(cursor) {
            cursorId = cursor?.id;
            const adding = cursor?.field === "ingredient" || cursor?.field === "amount";
            if (!adding && activeField?.matches({kind:"add",name:"",value:""})) clearField();
            if (!cursor) return;
            restoringCursor = true;
            try {
                let input;
                if (adding) {
                    if (!activeField && !tools.hidden) showField({kind:"add",name:"",value:""});
                    input = tools.querySelector('[data-cart-cursor="' + cursor.field + '"]');
                } else if (cursor.field === "total") {
                    input = totalEditor(cursor.item,true)?.item.querySelector('[data-cart-cursor="total"]');
                } else if (cursor.field === "servings") {
                    input = quantity.querySelector('[data-cart-cursor="servings"]');
                }
                if (!input || input.disabled || input.closest("[inert]") || !input.getClientRects().length) return;
                if (input !== document.activeElement) {
                    input.focus({preventScroll:true});
                    input.scrollIntoView({block:"nearest"});
                }
                input.setSelectionRange(cursor.start,cursor.end,cursor.direction);
            } finally {
                // Browsers also fire asynchronous selectionchange events for a
                // restored range. Never broadcast those back to the sender.
                lastPosition = JSON.stringify(position());
                restoringCursor = false;
            }
        }
        function receiveDraft(draft) {
            if (!snapshot?.cart_basis || !recipes.length) return;
            if (draft?.basis !== snapshot.cart_basis) draft = null;
            if (draft?.id === sharedDraft?.id) return;
            const previous = sharedDraft?.state;
            const state = draft?.state;
            const projection = value => value && (value.action !== "skip" || value.edits.length)
                ? JSON.stringify([value.action,value.quantity,value.edits]) : "";
            const samePreview = projection(previous) === projection(state);
            // A peer can continue typing or finish an acknowledged field. An
            // unrelated preview must not replace locally typed text.
            const prior = previous?.field;
            const emptyForm = activeField?.matches({kind:"add",name:"",value:""});
            const continued = activeField?.matches(prior) && (
                (samePreview && (!state?.field || sameField(state.field))) ||
                state?.edits.some(edit => prior.kind === "add"
                    ? edit.operation === "add" && edit.name === prior.name.trim() && edit.value === prior.value.trim()
                    : edit.id === prior.id && edit.entry === prior.value.trim()));
            if (((quantity.inert || (tools.inert && !reviewingRemote)) && !continued && !emptyForm) ||
                queuedDraft !== undefined || pendingCart) {
                deferDraft(draft);
                return;
            }
            // A position from the old text cannot be applied to a newer draft.
            queuedCursor = queuedScroll = undefined;
            sharedDraft = draft;
            const controls = state || {action:"skip",quantity:chosen[0].quantity};
            if (!samePreview || prior?.kind === "servings") {
                restoreControls(controls);
                lastPosition = JSON.stringify(position());
            }
            if (samePreview) {
                // An in-flight preview will create its rows before filling the field.
                if (!reviewingRemote) showField(state?.field);
                return;
            }
            const candidate = new Map();
            for (const edit of state?.edits || []) {
                const id = edit.operation === "add" ? Symbol() : edit.operation === "reset" ? "reset" :
                    edit.operation === "reset_ingredient" ? "reset:" + edit.change : edit.id;
                candidate.set(id,edit);
            }
            if (!candidate.size && (!state || state.action === "skip")) {
                for (const [id,kind] of preferences.loadSelection()) {
                    if (savedGroups.get(id) === kind) selectedResets.set(id,kind);
                }
            }
            review({candidate,remote:true,invalid:message => {
                apply.disabled = true;
                status.textContent = message;
            }});
        }
        // Keep one dialog, subscription and set of close handlers. Rebuild the
        // editable rows only when this recipe's saved projection really changed.
        function receiveCart(data) {
            if (!data.cart || data.cart_basis === snapshot.cart_basis) {
                if (pendingCart && !pendingCart.draftConflict && data.cart) {
                    pendingCart = null;
                    updateNotice.hidden = true;
                    showReviewOnly(!payload(edits).length);
                }
                if (pendingCart && !pendingCart.draftConflict) {
                    pendingCart.draft = data.draft;
                    pendingCart.cursor = data.cursor;
                    pendingCart.scroll = data.scroll;
                    return;
                }
                receiveDraft(data.draft);
                if (pendingCart) {
                    pendingCart.cursor = data.cursor;
                    pendingCart.scroll = data.scroll;
                } else receiveViewport(data.cursor,data.scroll);
                if (queuedDraft !== undefined || queuedCursor !== undefined || queuedScroll !== undefined) flushDraft();
                return;
            }
            pendingCart = data;
            updateNotice.firstElementChild.textContent = "Cart updated elsewhere. Loading it will discard your draft.";
            catchUp();
        }
        function catchUp() {
            if (!pendingCart || !dialog.open || controller.signal.aborted || content.inert) return;
            // Protect typing, a pending preview and any staged changes. A stale
            // preview can't be applied on top of another device's changes.
            if (quantity.inert || (tools.inert && !reviewingRemote) || queuedDraft !== undefined ||
                (payload(edits).length && (!sharedDraft || pendingCart.draftConflict))) {
                updateNotice.hidden = false;
                apply.hidden = true;
                return;
            }
            loadLatest();
        }
        function loadLatest() {
            if (!pendingCart || !dialog.open || content.inert || controller.signal.aborted) return;
            const data = pendingCart;
            const row = chosen[0];
            const membershipChanged = row.cart.direct !== data.cart.direct || row.cart.planned !== data.cart.planned ||
                row.quantity !== data.cart.quantity;
            const scroll = content.scrollTop;
            const focused = document.activeElement;
            const focusedId = focused?.closest("[data-quantity-id]")?.dataset.quantityId;
            const focusedLabel = focused?.getAttribute("aria-label");
            const servingFocus = quantity.contains(focused);
            pendingCart = null;
            sharedDraft = null;
            queuedDraft = queuedCursor = pendingCursor = cursorId = lastPosition = undefined;
            queuedScroll = pendingScroll = scrollId = undefined;
            clearTimeout(draftTimer);
            clearField();
            updateNotice.hidden = true;
            clearTimeout(timer);
            revision++;
            token = null;
            edits.clear();
            addedIds.clear();
            tools.querySelector(".rl-ingredient-form")?.remove();
            more.inert = quantity.inert = meta.inert = list.inert = removed.inert = false;
            currentTotals.inert = totals.inert = tools.inert = open.disabled = false;
            useSnapshot(data);
            savedGroups = savedGroupMap();
            selectedResets.clear();
            for (const [id,kind] of preferences.loadSelection()) {
                if (savedGroups.get(id) === kind) selectedResets.set(id,kind);
            }
            recipes.length = 0;
            list.replaceChildren();
            more.querySelector("select")?.remove();
            quantity.replaceChildren();
            quantity.hidden = more.hidden = true;
            presets.onclick = null;
            toolbar.hidden = groups.hidden = false;
            resetSelected.hidden = clearSelection.hidden = true;
            meta.hidden = !data.cart.direct && !data.cart.planned;
            if (meta.hidden) {
                preferences.onChange(null);
                currentTotals.replaceChildren();
                totals.replaceChildren();
                tools.hidden = true;
                showReviewOnly(true);
                status.textContent = "This recipe is no longer in your cart.";
            } else {
                configureRecipe(row);
                renderCurrent();
                review({remote:true});
                receiveDraft(data.draft);
            }
            content.scrollTop = scroll;
            const matching = focusedLabel && [...dialog.querySelectorAll("[aria-label]")].find(
                el => el.getAttribute("aria-label") === focusedLabel && el.getClientRects().length);
            const next = matching || (focusedId && summaryFor(currentTotals,focusedId)) ||
                (servingFocus && quantity.querySelector("input"));
            restoringCursor = true;
            if (next) next.focus({preventScroll:true});
            else if (!focused?.isConnected || updateNotice.contains(focused))
                dialog.querySelector("header [data-close]").focus({preventScroll:true});
            restoringCursor = false;
            lastPosition = JSON.stringify(position());
            receiveViewport(data.cursor,data.scroll);
            if (membershipChanged) onSaved?.([row.url]);
        }
        if (showDetails) {
            updateNotice = document.createElement("div");
            updateNotice.className = "rl-cart-update";
            updateNotice.hidden = true;
            updateNotice.setAttribute("aria-live","polite");
            append(updateNotice,"span","Cart updated elsewhere. Loading it will discard your draft.");
            const latest = append(updateNotice,"button","Load latest");
            latest.type = "button";
            latest.onclick = loadLatest;
            status.before(updateNotice);
            controller.signal.addEventListener("abort",() => {
                clearTimeout(draftTimer);
                updateNotice.remove();
            },{once:true});
            window.addEventListener("pagehide",flushDraft,{signal:controller.signal});
            dialog.addEventListener("close",flushDraft,{once:true});
            if (snapshot.cart_basis && "cursor" in snapshot) {
                const options = {signal:controller.signal};
                content.addEventListener("scroll",rememberScroll,{...options,passive:true});
                for (const event of ["focusin","input","select","keyup","pointerup"])
                    dialog.addEventListener(event,rememberCursor,options);
                document.addEventListener("selectionchange",rememberCursor,options);
                dialog.addEventListener("compositionstart",() => { composing = true; },options);
                dialog.addEventListener("compositionend",() => {
                    composing = false;
                    rememberCursor();
                    flushDraft();
                },options);
                document.addEventListener("visibilitychange",() => {
                    if (document.hidden) flushDraft();
                    else receiveViewport(pendingCursor,pendingScroll);
                },options);
            }
            cancel.onclick = () => {
                // In review-only mode this button is Close, just like the X.
                if (!apply.hidden && !pendingCart && snapshot.cart_basis) {
                    queuedDraft = queuedCursor = queuedScroll = null;
                    flushDraft();
                }
                dialog.close();
            };
            preferences.watch(controller.signal,receiveCart);
        }
        apply.onclick = async function save() {
            if (pendingCart) return;
            busy(true);
            try {
                await preferences.finishDraft();
                if (pendingCart) return;
                const applied = payload(edits);
                const result = await send("apply", {recipes:applied, token}, edits);
                sharedDraft = null;
                queuedDraft = queuedCursor = queuedScroll = undefined;
                preferences.saveSelection([]);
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
                    catchUp();
                }
            }
        };
        if (!dialog.open) dialog.showModal();
        review({remote:true});
        if (showDetails) {
            receiveDraft(snapshot.draft);
            receiveViewport(snapshot.cursor,snapshot.scroll);
        }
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
