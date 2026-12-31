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
        home:"appPageHeader", import:"importPage", settings:"settingsProfilePanel", support:"settingsFeedbackPanel",
        notifications:"settingsNotificationsPanel", billing:"settingsUsageBillingPanel",
        activity:"jobActivitySection", family:"settingsFamilyMembersPanel"
    };
    let state, busy = false, opener, photoUrl, recognition, version = 0;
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
                options.headers["Content-Type"] = "application/json";
                options.body = JSON.stringify(data);
            }
        }
        const response = await fetch(endpoint + path, options);
        if (response.redirected) throw Error("Refresh and sign in again.");
        const result = await response.json().catch(() => ({}));
        if (!response.ok || result.error) throw Error(result.error || "Could not complete this request. Please refresh.");
        return result;
    }
    function ready() {
        $("[type=submit]").disabled = busy || !state || (!input.value.trim() && !file.files.length);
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
        for (const el of panel.querySelectorAll("button:not([data-close]),textarea,input")) el.disabled = true;
        conversation.scrollTop = conversation.scrollHeight;
        try { await action(); }
        catch (err) { alertUser(err.message || "Connection failed. Reopen the assistant to check your last request."); }
        finally {
            busy = false;
            working.hidden = true;
            panel.removeAttribute("aria-busy");
            for (const el of panel.querySelectorAll("button:not([data-close]),textarea,input")) el.disabled = false;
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
        const recent = state.expiring.map(item => item.name).join(", ");
        $("[data-situation]").textContent = recent ? "Expiring in the next five days · " + recent :
            "Ask a question, find a page or plan your next meal.";
        const container = $("[data-prompts]");
        container.replaceChildren();
        items.forEach((item,i) => {
            const prompt = button(item, () => { input.value = item; ready(); input.focus(); }, "");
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
                    await request("/forget",{chat:chat.id,confirm:true});
                    if (chat.id === state.chat) await load("", true);
                    else await load(state.chat);
                });
            }, "");
            remove.setAttribute("aria-label","Delete chat " + chat.title);
            remove.append(icon("trash"));
            row.append(select,remove);
            container.append(row);
        }
    }
    function preview(turn, answer) {
        const box = element("div","","aa-preview");
        box.append(element("strong",turn.preview.title),element("small","Shopping for " + turn.preview.profile));
        const list = element("ul");
        for (const line of turn.preview.lines) list.append(element("li",line));
        box.append(list);
        if (turn.state === "pending") {
            const decide = decision => run(decision === "confirm" ? "Applying changes…" : "Cancelling…", async () => {
                const result = await request("/decision",{id:turn.id, decision, today:today()});
                await load(state.chat);
                if (result.applied) changed(state.turns.at(-1)?.receipt);
            });
            const actions = element("div","","aa-options");
            actions.append(button(turn.preview.confirm || (turn.page === "support" ? "Send ticket" : "Confirm"), () => decide("confirm"),"aa-primary"),
                           button("Cancel", () => decide("cancel")));
            box.append(actions);
        } else {
            const labels = {working:"Check your workspace for the result.",expired:"Preview expired. Ask again for an update.",
                            cancelled:"Cancelled. No changes made."};
            box.append(element("div",turn.outcome || labels[turn.state],"aa-"+turn.state));
        }
        answer.append(box);
    }
    function changed(receipt,result) {
        document.dispatchEvent(new Event("notifications:changed"));
        document.dispatchEvent(new Event("assistant:changed"));
        const planner = document.getElementById("mealPlannerPage");
        if (planner) planner.dataset.mealPlannerStale = "1";
        if (receipt) window.workspaceHistory?.refreshArea?.(receipt[0], result || {cart:receipt[0]==="planner"})
            .catch(() => alertUser("Your change was saved. Reopen the page to refresh the view."));
    }
    function draw() {
        $("[data-profile]").textContent = "Shopping for " + state.profile;
        $("[data-welcome]").hidden = !!state.turns.length;
        prompts();
        renderChats();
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
                    changed(turn.receipt,response.result);
                })));
            }
            if (options.childElementCount) answer.append(options);
            log.append(question,answer);
        }
        conversation.scrollTop = conversation.scrollHeight;
    }
    async function load(chat, select=false) {
        const id = ++version;
        if (select && chat !== view.assistant_chat) saveView({assistant_chat:chat});
        const args = new URLSearchParams({today:today()});
        if (chat != null) args.set("chat",chat);
        const response = await request("?"+args);
        if (version !== id) return;
        state = response;
        draw();
    }
    function clearPhoto() {
        if (photoUrl) URL.revokeObjectURL(photoUrl);
        photoUrl = null;
        file.value = "";
        $("[data-attachment]").hidden = true;
        $("[data-attachment] img").removeAttribute("src");
        ready();
    }
    function closePanel(restore=false) {
        recognition?.abort();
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
            await load(hasDraft() && state ? state.chat : view.assistant_chat);
        }).then(() => { if (!restore && !panel.hidden && !mobile.matches) input.focus(); });
    }
    triggers.forEach(t => t.addEventListener("click", () => panel.hidden ? openPanel(t) : closePanel()));
    $("[data-close]").onclick = () => closePanel();
    $("[data-history]").onclick = () => showHistory(archive.hidden);
    $("[data-return]").onclick = () => showHistory(false);
    $("[data-new]").onclick = () => run("Starting chat…",async () => {
        recognition?.abort();
        clearPhoto();
        input.value = "";
        showHistory(false);
        await load("", true);
    });
    $("[data-photo]").onclick = () => file.click();
    $("[data-remove-photo]").onclick = clearPhoto;
    file.onchange = () => {
        const photo = file.files[0];
        if (!photo) return clearPhoto();
        if (photo.size > 5000000) { clearPhoto(); alertUser("Choose a photo under 5 MB."); return; }
        if (photoUrl) URL.revokeObjectURL(photoUrl);
        photoUrl = URL.createObjectURL(photo);
        $("[data-attachment] img").src = photoUrl;
        $("[data-attachment] span").textContent = photo.name;
        $("[data-attachment]").hidden = false;
        alertUser();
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
                input.value = (input.value + " " + event.results[0][0].transcript).trim().slice(0,3000);
                ready();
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
        if (!state || busy || (!input.value.trim() && !file.files.length)) return;
        recognition?.abort();
        const data = new FormData();
        for (const [key,value] of Object.entries({chat:state.chat,profile:state.revision,page:context(),
                recipe:recipe(),question:input.value,today:today(),routine:routine.checked?"yes":"no"})) data.set(key,value);
        if (file.files.length) data.set("photo",file.files[0]);
        run("Thinking…", async () => {
            const result = await request("/message",data);
            input.value = "";
            clearPhoto();
            await load(result.chat, true);
            if (result.applied) changed(state.turns.at(-1)?.receipt);
            if (result.navigate) navigate(result.navigate);
        }).then(() => {if (!panel.hidden && !mobile.matches) input.focus();});
    };
    input.oninput = ready;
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
        return !!(input.value || file.files.length || recognition);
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
