(() => {
    "use strict";
    const panel = document.getElementById("aiAssistant");
    if (!panel) return;
    const $ = selector => panel.querySelector(selector);
    const form = $("form"), input = $("textarea"), file = $("input[type=file]");
    const log = $("[data-turns]"), conversation = $("[data-conversation]");
    const archive = $("[data-archive]"), error = $("[data-error]"), working = $("[data-working]");
    const triggers = document.querySelectorAll("[data-open-assistant]");
    const mobile = matchMedia("(max-width: 900px)");
    // Keep the confirmation visible on resize unless the user scrolled up to review items.
    let atBottom = true;
    conversation.addEventListener("scroll", () => {
        atBottom = conversation.scrollHeight - conversation.clientHeight - conversation.scrollTop <= 2;
    });
    new ResizeObserver(() => {
        const actions = log.querySelector(".aa-select-all ~ .aa-options");
        if (!actions) return;
        // A reflow can fire a scroll event before this callback. Keep a partly
        // clipped confirmation row reachable without jumping past an expanded list.
        const rect = actions.getBoundingClientRect();
        const edge = conversation.getBoundingClientRect().bottom;
        if (atBottom || (rect.top < edge && rect.bottom > edge)) conversation.scrollTop = conversation.scrollHeight;
    }).observe(conversation);
    const toolbar = document.querySelector("[data-app-header]");
    if (toolbar) new ResizeObserver(() => {
        panel.style.setProperty("--aa-top", toolbar.getBoundingClientRect().bottom + "px");
    }).observe(toolbar);
    const headers = {"X-Viewer-User-Id":panel.dataset.user, "X-CSRF-Token":panel.dataset.token};
    const prefix = "ai-pantry.assistant." + panel.dataset.user + ".";
    const base = "/api/assistant";
    const pages = {
        recipes:"recipesPage", menus:"menusPage", cookbooks:"cookbooksCard", shopping:"shoppingViewsSection",
        pantry:"aiPantrySection", planner:"mealPlannerPage", stores:"storesPage", prices:"priceComparisonPage",
        pantry_expired:"aiPantryExpired", pantry_soon:"aiPantryUseSoon", pantry_trash:"aiPantryTrash",
        home:"appPageHeader", import:"importPage", settings:"settingsProfilePanel", support:"settingsFeedbackPanel",
        notifications:"settingsNotificationsPanel", billing:"settingsUsageBillingPanel",
        activity:"jobActivitySection", family:"settingsFamilyMembersPanel"
    };
    let state, busy = false, opener, attachment, recognition, version = 0;
    function remember(name, value) {
        const key = prefix + name;
        try {
            if (value === undefined) return localStorage.getItem(key);
            if (value === null) localStorage.removeItem(key);
            else localStorage.setItem(key, value);
        } catch { /* The panel still works without browser persistence. */ }
    }
    const preferences = window.assistantPreferences;
    const view = preferences?.read() || {};
    let pendingSync = false;
    function saveView(changes) {
        Object.assign(view, changes);
        if (preferences) preferences.save(changes);
        else {
            if ("assistant_open" in changes) remember("open", changes.assistant_open ? "yes" : "no");
            if ("assistant_chat" in changes) remember("chat", changes.assistant_chat);
        }
    }
    // Only import this browser's legacy selection before the account has a saved view.
    if (view.assistant_open == null && view.assistant_chat == null) {
        let opened = remember("open"), chat = remember("chat");
        try {
            chat ??= sessionStorage.getItem(prefix + "chat");
            if (!opened && sessionStorage.getItem(prefix + "reopen")) opened = "yes";
        } catch { /* Browser storage is optional. */ }
        const initial = {};
        if (opened === "yes" || opened === "no") initial.assistant_open = opened === "yes";
        if (chat === "" || (chat && /^[\w-]{22}$/.test(chat))) initial.assistant_chat = chat;
        if (Object.keys(initial).length) saveView(initial);
    }
    const routine = $("[data-routine]");
    routine.checked = remember("routine") === "yes";
    routine.onchange = () => remember("routine", routine.checked ? "yes" : null);
    function today() {
        const now = new Date();
        return [now.getFullYear(), String(now.getMonth()+1).padStart(2,"0"), String(now.getDate()).padStart(2,"0")].join("-");
    }
    function recipe() {
        if (typeof integratedRecipePreview !== "undefined" && integratedRecipePreview?.url) return integratedRecipePreview.url;
        const params = new URLSearchParams(location.search);
        return document.querySelector("[data-recipe-edit-url]")?.dataset.recipeEditUrl || params.get("recipe_url") || params.get("url") || "";
    }
    function currentPage() {
        const target = location.hash.slice(1) || document.querySelector(".app-sidebar .app-nav-link.is-active")?.dataset.appNavTarget;
        if (target?.startsWith("aiPantry")) return "pantry";
        return Object.keys(pages).find(k => pages[k] === target) || (recipe() ? "recipes" : "home");
    }
    function context() {
        const key = currentPage();
        $("[data-context]").textContent = recipe() ? "Selected recipe" : state?.pages[key] || "";
        return key;
    }
    function element(tag, text, css) {
        const item = document.createElement(tag);
        if (text) item.textContent = text;
        if (css) item.className = css;
        return item;
    }
    function icon(name) {
        return $("[data-icons]").content.querySelector('[data-icon="'+name+'"] svg').cloneNode(true);
    }
    function button(text, action, css="aa-link") {
        const result = element("button", text, css);
        result.type = "button";
        result.onclick = action;
        return result;
    }
    function alertUser(message="") {
        error.textContent = message;
        error.hidden = !message;
    }
    async function request(path, data, endpoint=base) {
        const options = {headers:{...headers}, cache:"no-store"};
        if (data) {
            options.method = "POST";
            if (data instanceof FormData) options.body = data;
            else {
                // Browsers cap keepalive bodies at 64 KiB. Upload photos immediately instead.
                options.headers["Content-Type"] = "application/json";
                options.body = JSON.stringify(data);
                if (path === "/draft" || (["/trash-keeps", "/trash-keeps/preview", "/trash-selection"].includes(path) &&
                    new Blob([options.body]).size < 60000)) options.keepalive = true;
            }
        }
        const response = await fetch(endpoint + path, options);
        if (response.redirected) throw Error("Refresh and sign in again.");
        const result = await response.json().catch(() => ({}));
        if (!response.ok || result.error) {
            const err = Error(result.error || "Could not complete this request. Please refresh.");
            err.status = response.status;
            if (response.status === 409 && result.draft) err.draft = result.draft;
            if (response.status === 409 && result.selection) err.selection = result.selection;
            throw err;
        }
        return result;
    }
    const conflict = $("[data-draft-conflict]");
    let draftTimer, writing, trashReview, checking = false;
    const previews = new WeakMap();
    async function previewPhoto(container, photo) {
        const image = container.querySelector("img"), name = container.querySelector("span");
        previews.set(container, photo);
        if (image.src) URL.revokeObjectURL(image.src);
        image.removeAttribute("src");
        image.hidden = true;
        container.hidden = !photo;
        name.textContent = photo?.name || "";
        if (!photo) return;
        if (!photo.blob) {
            const args = new URLSearchParams({profile:state.revision, chat:state.chat, id:photo.id});
            try {
                const response = await fetch(base + "/draft/photo?" + args, {headers, cache:"no-store"});
                if (!response.ok || response.headers.get("Content-Type") !== "image/jpeg") throw Error();
                photo.blob = await response.blob();
            } catch {
                if (previews.get(container) === photo) name.textContent = "Photo unavailable · " + photo.name;
                return;
            }
        }
        if (previews.get(container) !== photo) return;
        image.src = URL.createObjectURL(photo.blob);
        image.hidden = false;
        ready();
    }
    function setPhoto(photo) {
        attachment = photo || null;
        previewPhoto($("[data-attachment]"), attachment);
    }
    function draftChanged() {
        return state && (input.value !== state.draft.text || attachment?.id !== state.draft.photo?.id);
    }
    function savedStatus() {
        draftStatus(input.value || attachment ? "Draft saved" : "");
    }
    function draftStatus(message) {
        const status = $("[data-draft-status]");
        status.textContent = message;
        status.hidden = !message;
        $("[data-context]").hidden = !!message;
    }
    function displayDraft(draft) {
        state.draft = draft;
        if (input.value !== draft.text) input.value = draft.text;
        conflict.hidden = true;
        $("[data-saved-text]").textContent = "";
        previewPhoto($("[data-saved-photo]"), null);
        if (attachment?.id !== draft.photo?.id || (attachment && !attachment.blob)) setPhoto(draft.photo);
        savedStatus();
        ready();
    }
    function draftConflict(saved) {
        state.draft = saved;
        showHistory(false);
        conflict.hidden = false;
        $("[data-saved-text]").textContent = saved.text || (saved.photo ? "" : "The saved draft was sent or cleared.");
        previewPhoto($("[data-saved-photo]"), saved.photo);
        draftStatus("Choose a draft");
        ready();
    }
    function draftEdited() {
        clearTimeout(draftTimer);
        if (conflict.hidden) {
            draftStatus("Saving draft…");
            draftTimer = setTimeout(flushDraft, 450);
        }
        ready();
    }
    // Serialize saves. If typing continues during a request, use its new version for the next write.
    async function writeDraft() {
        try {
            while (draftChanged()) {
                const {chat, revision:profile, draft} = state;
                const local = attachment;
                const fields = {chat, profile, version:draft.version, text:input.value, photo_id:draft.photo?.id || ""};
                let body = fields;
                if (local && local.id !== draft.photo?.id) {
                    if (!local.blob) throw Error("Photo unavailable.");
                    body = new FormData();
                    for (const [key, value] of Object.entries(fields)) body.set(key, value);
                    body.set("photo", local.blob, local.name);
                    draftStatus("Uploading photo…");
                } else if (!local && draft.photo) fields.remove_photo = true;
                const result = await request("/draft", body);
                if (local) local.id = result.draft.photo.id;
                state.draft = result.draft;
            }
            savedStatus();
            return true;
        } catch (err) {
            if (err.draft) draftConflict(err.draft);
            else if (err.status === 400 || err.status === 413) {
                setPhoto(state.draft.photo);
                alertUser(err.message);
                draftStatus(draftChanged() ? "Draft not saved" : "");
            }
            else draftStatus("Draft not saved");
            return false;
        }
    }
    function flushDraft() {
        clearTimeout(draftTimer);
        if (!conflict.hidden) return false;
        if (!writing && draftChanged()) {
            writing = writeDraft().finally(() => { writing = null; ready(); });
        }
        if (writing) return writing;
        savedStatus();
        return true;
    }
    $("[data-keep-draft]").onclick = () => {
        conflict.hidden = true;
        $("[data-saved-text]").textContent = "";
        previewPhoto($("[data-saved-photo]"), null);
        flushDraft();
        ready();
    };
    $("[data-use-draft]").onclick = () => displayDraft(state.draft);
    async function refreshDraft() {
        if (checking || busy || panel.hidden || document.hidden || !state || !conflict.hidden || recognition) return;
        if (writing || draftChanged()) return flushDraft();
        const current = state, draft = state.draft;
        checking = true;
        try {
            const args = new URLSearchParams({chat:state.chat, profile:state.revision});
            if (trashReview) args.set("review",trashReview.id);
            const result = await request("/draft?" + args);
            if (current !== state || busy || writing || panel.hidden || !conflict.hidden || recognition ||
                    state.draft !== draft || draftChanged()) return;
            if (trashReview && result.selection === null) {
                return run("Refreshing chat…", () => load(state.chat));
            }
            if (result.selection) trashReview?.refresh(result.selection);
            if (result.draft.version <= draft.version) {
                if (attachment && !attachment.blob) setPhoto(draft.photo);
                return;
            }
            displayDraft(result.draft);
            if (!result.draft.text && !result.draft.photo && !busy) {
                if (state.chat) run("Refreshing chat…", () => load(state.chat));
                else preferences?.refresh();
            }
        } catch { /* Keep the current text and retry when connectivity returns. */ }
        finally { checking = false; }
    }
    window.addEventListener("pagehide", flushDraft);
    document.addEventListener("visibilitychange", () => document.hidden ? flushDraft() : refreshDraft());
    for (const event of ["focus","online","pageshow"]) window.addEventListener(event, refreshDraft);
    setInterval(refreshDraft, 5000);
    // Pantry can use the assistant's account and CSRF checks even with the chat closed.
    window.assistantTrashKeeps = {
        read: () => request("/trash-keeps"),
        savePreview: change => request("/trash-keeps/preview", change),
        async set(change) {
            const result = await request("/trash-keeps", change);
            if (trashReview) refreshDraft();
            return result;
        }
    };
    function canSend() {
        return !busy && state && conflict.hidden && (attachment ? !!attachment.blob : !!input.value.trim());
    }
    function ready() {
        $("[type=submit]").disabled = !canSend();
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, window.innerHeight * .2) + "px";
        if (pendingSync && !busy && !hasDraft()) restoreView();
    }
    async function run(label, action) {
        if (busy) return;
        busy = true;
        alertUser();
        working.textContent = label;
        working.hidden = false;
        panel.setAttribute("aria-busy", "true");
        const controls = panel.querySelectorAll("button:not([data-close]):enabled,textarea:enabled,input:enabled");
        for (const el of controls) el.disabled = true;
        conversation.scrollTop = conversation.scrollHeight;
        try { await action(); }
        catch (err) {
            if (err.draft) draftConflict(err.draft);
            else alertUser(err.message || "Connection failed. Reopen the assistant to check your last request.");
        }
        finally {
            busy = false;
            working.hidden = true;
            panel.removeAttribute("aria-busy");
            for (const el of controls) el.disabled = false;
            ready();
        }
    }
    function navigate(key, reload=false) {
        if (mobile.matches || key === "rules" || key === "scan") closePanel();
        if (key === "rules" || key === "scan") {
            document.querySelector('[data-shop="'+key+'"]')?.click();
            return;
        }
        if (!Object.hasOwn(pages, key)) return;
        const target = pages[key];
        if (key.startsWith("pantry_")) {
            if (document.getElementById("pantryPage") && typeof openAiPantryPanel === "function") {
                openAiPantryPanel({targetId:target}).then(context)
                    .catch(() => alertUser("Couldn't open Pantry. Please try again."));
            } else {
                location.assign("/pantry#" + target);
            }
            return;
        }
        const link = document.querySelector('[data-app-nav-target="'+target+'"],[data-settings-target="'+target+'"]');
        if (!reload && link) link.click();
        else if (reload || !document.getElementById(target)) {
            const next = new URL("/#"+target, location.origin);
            if (reload && location.pathname === "/" && !location.search) {
                history.replaceState(history.state, "", next);
                location.reload();
            } else location.assign(next);
        } else {
            location.hash = target;
            document.getElementById(target).scrollIntoView({block:"start"});
        }
        setTimeout(context, 100);
    }
    function showHistory(show) {
        archive.hidden = !show;
        conversation.hidden = show;
        form.hidden = show;
        $("[data-history]").setAttribute("aria-expanded",String(show));
    }
    function prompts() {
        if (!state) return;
        const page = context();
        const suggestions = {
            pantry:"What is expiring soon?", recipes:"What can I make with my pantry?",
            shopping:"Compare prices for my list", prices:"Which store has the lowest total?",
            planner:"What's on my meal plan?", import:"How do I import a restaurant menu?",
            support:"Help me describe an issue for support"
        };
        const items = [...new Set([recipe() ? "What am I missing for this recipe?" : suggestions[page],
            ...state.suggestions, "What can I cook with my pantry?", "Plan five dinners and build a shopping list",
            "Take me to my food rules"].filter(Boolean))].slice(0,4);
        const counts = state.pantry_counts;
        $("[data-situation]").textContent = counts && (counts.expired || counts.use_soon)
            ? "Pantry · " + counts.expired + " expired · " + counts.use_soon + " marked Use Soon"
            : "Ask a question, find a page or plan your next meal.";
        const container = $("[data-prompts]");
        container.replaceChildren();
        items.forEach((item,i) => {
            const prompt = button(item, () => { input.value = item; draftEdited(); input.focus(); }, "");
            prompt.prepend(icon(["recipe","time","list","ai"][i]));
            prompt.append(icon("more"));
            container.append(prompt);
        });
    }
    function renderChats() {
        const container = $("[data-chats]");
        container.replaceChildren();
        if (!state.chats.length) container.append(element("p","Start a conversation to see it here."));
        for (const chat of state.chats) {
            const row = element("div","","aa-row");
            const select = button(chat.title, () => run("Opening chat…", async () => {
                await load(chat.id, true);
                showHistory(false);
                conversation.scrollTop = conversation.scrollHeight;
            }), "aa-chat");
            select.append(element("small",new Date(chat.time*1000).toLocaleString()));
            const remove = button("", () => {
                if (!confirm("Delete this chat? Changes already made in AI Pantry will remain.")) return;
                run("Deleting chat…", async () => {
                    if (!await flushDraft()) return;
                    await request("/forget",{chat:chat.id,confirm:true});
                    if (chat.id === state.chat) {
                        resetComposer();
                        await load("", true);
                    }
                    else await load(state.chat);
                });
            }, "");
            remove.setAttribute("aria-label","Delete chat " + chat.title);
            remove.append(icon("trash"));
            row.append(select,remove);
            container.append(row);
        }
    }
    function trashChoices(box, rows, confirm, turn) {
        const scope = {chat:state.chat, profile:state.revision, id:turn.id};
        const key = prefix + "trash." + turn.id;
        let saved = turn.selection, saving = false, dirty = false;
        const header = element("label","","aa-select-all");
        const all = element("input"), count = element("small");
        all.type = "checkbox";
        all.setAttribute("aria-label","Select all expired items");
        count.setAttribute("aria-live","polite");
        header.append(all, "Select all", count);
        const status = element("small","","aa-selection-status");
        status.setAttribute("role","status");
        box.append(header, status);
        const checks = rows.map(row => {
            const label = element("label","","aa-trash-choice");
            const check = element("input");
            check.type = "checkbox";
            label.append(check, element("span",row.textContent));
            row.replaceChildren(label);
            check.onchange = edit;
            return check;
        });
        const selected = () => checks.flatMap((check, i) => check.checked ? [i] : []);
        function update() {
            const indexes = selected();
            all.checked = indexes.length === checks.length;
            all.indeterminate = indexes.length > 0 && !all.checked;
            count.textContent = indexes.length + " of " + checks.length + " selected";
            confirm.disabled = !indexes.length || saving || dirty;
        }
        function show(indexes, message) {
            const checked = new Set(indexes);
            checks.forEach((check, i) => check.checked = checked.has(i));
            status.textContent = message;
            update();
        }
        function edit() {
            dirty = true;
            update();
            save();
        }
        // Serialize rapid changes and coalesce any edits made during each save.
        async function save() {
            if (saving || !dirty) return;
            saving = true;
            status.textContent = "Saving selection…";
            try {
                while (dirty) {
                    dirty = false;
                    const result = await request("/trash-selection", {...scope, version:saved.version, selected:selected()});
                    saved = result.selection;
                }
                status.textContent = "Selection saved";
                window.pantryWorkspace?.refreshKeeps?.();
            } catch (err) {
                if (err.selection) {
                    dirty = false;
                    saved = err.selection;
                    show(saved.selected, err.message);
                } else {
                    dirty = true;
                    status.textContent = err.status === 409 ? err.message : "Selection not saved. Retrying…";
                }
            } finally {
                saving = false;
                update();
                if (!dirty) {
                    try { sessionStorage.removeItem(key); } catch { /* Optional. */ }
                }
            }
        }
        all.onchange = () => {
            for (const check of checks) check.checked = all.checked;
            edit();
        };
        const kept = rows.length - saved.selected.length;
        const message = saved.remembered
            ? "Left " + kept + (kept === 1 ? " item" : " items") + " unchecked from an earlier review."
            : saved.version ? "Selection saved" : "";
        show(saved.selected, message);
        // Import this tab's older choices only before any device has saved the preview.
        try {
            const previous = JSON.parse(sessionStorage.getItem(key));
            if (!saved.version && Array.isArray(previous)) {
                show(previous, "");
                edit();
            }
        } catch { /* Browser storage is optional. */ }
        return {
            id:turn.id,
            decision: () => ({selected:selected(), selection_version:saved.version}),
            refresh(next) {
                if (saving) return;
                if (dirty) return save();
                if (next.version <= saved.version) return;
                saved = next;
                show(saved.selected,"Selection updated. Review the checked items before confirming.");
            }
        };
    }
    function preview(turn, answer) {
        const box = element("div","","aa-preview");
        const choosing = turn.state === "pending" && turn.page === "pantry_trash";
        const title = choosing ? "Move expired items to Trash" : turn.preview.title;
        box.append(element("strong",title),element("small","Shopping for " + turn.preview.profile));
        const rows = turn.preview.lines.map(line => element("li",line));
        const confirm = button(turn.preview.confirm || (turn.page === "support" ? "Send ticket" : "Confirm"), null,"aa-primary");
        if (choosing) trashReview = trashChoices(box, rows, confirm, turn);
        const list = entries => {
            const ul = element("ul");
            for (const entry of entries) ul.append(entry);
            return ul;
        };
        if (turn.page === "pantry_trash" && rows.length > 4) {
            const remaining = rows.length - 4;
            const more = element("details","","aa-removals");
            more.append(element("summary", remaining+" more item"+(remaining===1 ? "" : "s")), list(rows.slice(4)));
            box.append(list(rows.slice(0,4)), more);
        } else {
            box.append(list(rows));
        }
        if (turn.state === "pending" && turn.preview.notice) box.append(element("small",turn.preview.notice));
        if (turn.state === "pending") {
            const decide = decision => run(decision === "confirm" ? "Applying changes…" : "Cancelling…", async () => {
                const data = {id:turn.id, decision, today:today()};
                if (choosing && decision === "confirm") Object.assign(data, trashReview.decision());
                let result;
                try {
                    result = await request("/decision",data);
                } catch (err) {
                    if (choosing && err.status === 409) await load(state.chat);
                    throw err;
                }
                await load(state.chat);
                if (result.applied) {
                    const receipt = state.turns.find(t => t.id === turn.id)?.receipt;
                    // Large cleanups may exceed the journal limit but still update Pantry.
                    changed(receipt?.[0] || (turn.page === "pantry_trash" ? "pantry" : ""));
                }
            });
            const actions = element("div","","aa-options");
            confirm.onclick = () => decide("confirm");
            actions.append(confirm, button("Cancel", () => decide("cancel")));
            box.append(actions);
        } else {
            const labels = {working:"Check your workspace for the result.",expired:"Preview expired. Ask again for an update.",
                            cancelled:"Cancelled. No changes made."};
            box.append(element("div",turn.outcome || labels[turn.state],"aa-"+turn.state));
        }
        answer.append(box);
    }
    function changed(area,result) {
        document.dispatchEvent(new Event("notifications:changed"));
        document.dispatchEvent(new Event("assistant:changed"));
        const planner = document.getElementById("mealPlannerPage");
        if (planner) planner.dataset.mealPlannerStale = "1";
        if (area) window.workspaceHistory?.refreshArea?.(area, result || {cart:area==="planner"})
            .catch(() => alertUser("Your change was saved. Reopen the page to refresh the view."));
    }
    function draw() {
        $("[data-profile]").textContent = "Shopping for " + state.profile;
        $("[data-welcome]").hidden = !!state.turns.length;
        $("[data-prompts]").hidden = !!state.turns.length;
        prompts();
        renderChats();
        trashReview = null;
        log.replaceChildren();
        for (const turn of state.turns) {
            const question = element("div", turn.question, "aa-question");
            if (turn.photo) question.prepend(element("small","Photo attached"));
            const answer = element("div","","aa-answer");
            const sender = element("strong","AI Assistant");
            sender.prepend(icon("ai"));
            answer.append(sender);
            if (!turn.preview || turn.state === "pending") answer.append(document.createTextNode(turn.answer));
            if (turn.preview) preview(turn,answer);
            const options = element("div","","aa-options");
            if (turn.page && state.pages[turn.page] && turn.state !== "pending") {
                options.append(button("Open "+state.pages[turn.page], () => navigate(turn.page,turn.state === "applied")));
            }
            if (turn.receipt) {
                options.append(button("Undo", () => run("Undoing…",async () => {
                    const [area,record,id] = turn.receipt;
                    const response = await request("?area="+encodeURIComponent(area),{id,record,direction:"undo"},"/api/edit-history");
                    await load(state.chat);
                    changed(area,response.result);
                })));
            }
            if (options.childElementCount) answer.append(options);
            log.append(question,answer);
        }
        conversation.scrollTop = state.turns.length ? conversation.scrollHeight : 0;
    }
    async function load(chat, select=false) {
        if (!await flushDraft()) return;
        const id = ++version;
        if (select && chat !== view.assistant_chat) saveView({assistant_chat:chat});
        const args = new URLSearchParams({today:today()});
        if (chat != null) args.set("chat",chat);
        const response = await request("?"+args);
        if (version !== id) return;
        state = response;
        displayDraft(state.draft);
        draw();
    }
    function resetComposer() {
        state = null;
        input.value = "";
        setPhoto(null);
        draftStatus("");
    }
    function closePanel(restore=false) {
        recognition?.abort();
        flushDraft();
        panel.hidden = true;
        if (!restore) saveView({assistant_open:false});
        if (location.hash === "#aiAssistant") {
            history.replaceState(history.state, "", location.pathname + location.search);
        }
        document.body.classList.remove("aa-open");
        triggers.forEach(t => t.setAttribute("aria-expanded","false"));
        if (!restore && opener?.isConnected) opener.focus({preventScroll:true});
    }
    function openPanel(trigger, restore=false) {
        if (busy && !panel.hidden) return;
        const chat = hasDraft() && state ? state.chat : view.assistant_chat;
        opener = trigger;
        if (!restore) {
            saveView({assistant_open:true});
            document.querySelector("[data-app-mobile-nav-close]")?.click();
        }
        document.body.classList.add("aa-open");
        panel.hidden = false;
        triggers.forEach(t => t.setAttribute("aria-expanded","true"));
        showHistory(false);
        if (!busy) run("Loading your workspace…", async () => {
            await load(chat);
        }).then(() => { if (!restore && !panel.hidden && !mobile.matches) input.focus(); });
    }
    triggers.forEach(t => t.addEventListener("click", () => panel.hidden ? openPanel(t) : closePanel()));
    $("[data-close]").onclick = () => closePanel();
    $("[data-history]").onclick = () => showHistory(archive.hidden);
    $("[data-return]").onclick = () => showHistory(false);
    async function startChat() {
        await run("Starting chat…",async () => {
            recognition?.abort();
            showHistory(false);
            await load("", true);
        });
        if (!panel.hidden && !conversation.hidden && error.hidden && conflict.hidden) input.focus({preventScroll:true});
    }
    panel.querySelectorAll("[data-new]").forEach(control => control.onclick = startChat);
    $("[data-photo]").onclick = () => file.click();
    $("[data-remove-photo]").onclick = event => {
        // Keep keyboard navigation in the composer when the focused control disappears.
        if (document.activeElement === event.currentTarget) $("[data-photo]").focus({preventScroll:true});
        setPhoto(null);
        flushDraft();
        ready();
    };
    file.onchange = () => {
        const photo = file.files[0];
        file.value = "";
        if (!photo || !state) return;
        if (photo.size > 5000000) { alertUser("Choose a photo under 5 MB."); return; }
        alertUser();
        // A null ID marks a local file until the server returns its saved attachment ID.
        setPhoto({id:null, name:photo.name, blob:photo});
        flushDraft();
        ready();
    };
    const voice = $("[data-voice]");
    const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
    voice.hidden = !Speech;
    voice.onclick = () => {
        if (recognition) { recognition.stop(); return; }
        try {
            const listener = new Speech();
            listener.lang = document.documentElement.lang || navigator.language;
            listener.onresult = event => {
                if (listener !== recognition || busy || panel.hidden) return;
                input.value = (input.value + " " + event.results[0][0].transcript).trim().slice(0,3000);
                draftEdited();
                input.focus();
            };
            listener.onerror = event => {
                if (event.error !== "aborted") alertUser("Dictation failed. Check your microphone and browser permissions.");
            };
            listener.onend = () => {
                recognition = null;
                ready();
                voice.setAttribute("aria-pressed","false");
                voice.setAttribute("aria-label","Dictate a message");
            };
            listener.start();
            recognition = listener;
            voice.setAttribute("aria-pressed","true");
            voice.setAttribute("aria-label","Stop dictation");
        } catch { alertUser("Dictation isn't available in this browser."); }
    };
    form.onsubmit = event => {
        event.preventDefault();
        if (!canSend()) return;
        recognition?.abort();
        const data = new FormData();
        for (const [key,value] of Object.entries({chat:state.chat,profile:state.revision,page:context(),
                recipe:recipe(),question:input.value,today:today(),routine:routine.checked?"yes":"no"})) data.set(key,value);
        run("Thinking…", async () => {
            if (!await flushDraft()) return;
            data.set("draft_version", state.draft.version);
            if (attachment) data.set("photo_id", attachment.id);
            const result = await request("/message",data);
            resetComposer();
            await load(result.chat, true);
            if (result.applied) changed(state.turns.at(-1)?.receipt?.[0]);
            if (result.navigate) navigate(result.navigate);
        }).then(() => {if (!panel.hidden && !mobile.matches) input.focus();});
    };
    input.oninput = draftEdited;
    panel.addEventListener("keydown",event => {
        event.stopPropagation();
        if (event.key === "Escape") closePanel();
        if (event.key === "Enter" && !event.shiftKey && event.target === input && !event.isComposing) {
            event.preventDefault();
            form.requestSubmit();
        }
        if (event.key === "Tab" && mobile.matches) {
            const nodes = [...panel.querySelectorAll("button:enabled,input:enabled,textarea:enabled")].filter(b=>b.getClientRects().length);
            if (event.target === (event.shiftKey ? nodes[0] : nodes.at(-1))) {
                event.preventDefault();
                (event.shiftKey ? nodes.at(-1) : nodes[0])?.focus();
            }
        }
    });
    addEventListener("hashchange",() => {
        if (location.hash === "#aiAssistant" && panel.hidden) openPanel();
        if (!panel.hidden) prompts();
    });
    function hasDraft() {
        return !!(writing || !conflict.hidden || draftChanged() ||
                  (!panel.hidden && (input.value || attachment)) || recognition);
    }
    function restoreView() {
        pendingSync = busy || hasDraft();
        if (pendingSync) return;
        if (!view.assistant_open) {
            if (!panel.hidden) closePanel(true);
        } else if (panel.hidden || (view.assistant_chat != null && state?.chat !== view.assistant_chat)) {
            openPanel(null, true);
        }
    }
    panel.addEventListener("assistant:sync", ({detail}) => {
        if (view.assistant_open === detail.assistant_open && view.assistant_chat === detail.assistant_chat) return;
        Object.assign(view, detail);
        restoreView();
    });
    if (location.hash === "#aiAssistant") openPanel();
    else restoreView();
})();
