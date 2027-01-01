// The inline table and dialog use the same write and post-save refresh path.
async function postRulesChange(section, payload) {
    const url = section === "food_restrictions" ? "/api/food_rules" : "/api/rules_display/" + section;
    const response = await fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Requested-With": "fetch"},
        body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data?.ok) {
        const error = new Error(data?.error || "The request failed. Check your connection and try again.");
        error.checks = data?.checks;
        throw error;
    }
    return data;
}

async function refreshSavedRules(section, title) {
    let message = title + " saved.";
    try {
        if (section === "food_restrictions" || section === "home_stores") {
            await refreshStoreMarkup({cacheBust: true});
        } else {
            await refreshLazySection("rules", {cacheBust: true});
        }
        if (document.getElementById("rulesCard")?.dataset.lazyLoaded !== "1") {
            throw new Error("Rules refresh failed");
        }
    } catch {
        message = "Rules saved. Reload the page to see the latest settings.";
    }
    return message;
}

// One editor survives lazy card replacement. Each opening gets an independent draft.
(() => {
    const dialog = document.getElementById("rulesEditorModal");
    const discard = document.getElementById("rulesDiscardDialog");
    const form = document.getElementById("rulesEditorForm");
    const fields = document.getElementById("rulesEditorFields");
    const status = document.getElementById("rulesEditorStatus");
    const save = form?.querySelector(".rules-editor-save");
    const primary = form?.querySelector(".diet-submit");
    const cancel = form?.querySelector(".rules-editor-cancel");
    const dietarySections = {
        require: ["Required", "✓", "Products need at least one match in every Required rule."],
        avoid: ["Avoid", "×", "Any matching term excludes the product."],
        review: ["Review", "!", "Flag matches for review without excluding them."],
        prefer: ["Prefer", "★", "Give matches a ranking advantage among eligible products."],
    };
    let session;

    function notice(message) {
        showRecipeQuantityUpdatedMessage("", "", "", message);
    }

    function setRulesEditorStatus(message = "", error = false) {
        status.textContent = message;
        status.classList.toggle("error", error);
    }

    function openRulesEditor(button, shortcut) {
        if (session) return;
        if (!dialog?.isConnected || !form || !discard || !status || !save || !fields) {
            notice("The rules editor is unavailable. Reload the page and try again.");
            return;
        }
        const group = button.closest(".rules-group");
        try {
            const data = JSON.parse(document.getElementById("rulesEditorData").textContent);
            const section = button.dataset.rulesEdit;
            if (section === "food_restrictions" && (shortcut || data.dietary?.profiles?.length) &&
                (typeof createDietaryProfiles !== "function" ||
                 !Object.keys(dietarySections).every(key => Array.isArray(data.food_rules[key])))) {
                notice("Dietary profiles could not load. Reload the page to edit these rules.");
                return;
            }
            const title = group.querySelector("h3").textContent;
            document.getElementById("rulesEditorTitle").textContent = "Edit " + title;
            document.getElementById("rulesEditorHelp").textContent = group.querySelector(".rules-impact p").textContent;
            session = {section, data, title, button:shortcut?.closest("[role=menu]")?.opener || shortcut || button, busy: false, invalid: false};
            dialog.dataset.activeSection = section;
            setRulesEditorStatus();
            const initial = section === "food_restrictions" ? data.food_rules
                : {...data.rules_display[section], address: data.home_address, enabled_stores: data.enabled_stores};
            renderDraft(initial);
            const state = captureState();
            session.initial = state.draft;
            session.initialProfiles = state.dietary;
            session.history = createEditHistory(state);
            syncControls();
            dialog.showModal();
            fields.scrollTop = 0;
            fields.querySelector("input:not([type=hidden]), textarea")?.focus({preventScroll: true});
            if (shortcut?.dataset.profileCommand === "organize") openOrganizer(true);
            else if (shortcut) session.profiles?.command(shortcut.dataset.profileCommand, shortcut.dataset.target);
        } catch (error) {
            session = null;
            if (dialog?.open) dialog.close();
            console.error("Cannot open the rules editor.", error);
            notice("Couldn’t open the rules editor. Reload the page and try again.");
        }
    }

    // The dashboard owns persistence and history. A focused tool returns one edit or nothing.
    document.addEventListener("dietary-tool",event=>{
        if (session) return;
        const tool = event.detail;
        const {command,target,button,snapshot,saved} = tool;
        const data = {...JSON.parse(document.getElementById("rulesEditorData").textContent),...snapshot};
        const kinds = data.dietary_kinds;
        const {food_rules:food,dietary:meta} = snapshot;
        if (command==="organize") {
            if (typeof openDietaryOrganizer!=="function") return notice("Reload to use the organizer.");
            return openDietaryOrganizer({
                draft:food,meta,saved,kinds,categories:dietarySections,health:tool.health,editPerson:data.edit_person,
                cancel:()=>button.focus({preventScroll:true}),
                apply:(rules,profiles,consent)=>tool.apply(rules,profiles,consent,"Organize dietary profiles")
            });
        }
        const asking = command==="ask";
        if (asking && (typeof createDietaryGuide!=="function" || typeof previewDietarySuggestions!=="function" ||
                typeof recommendDietaryProfile!=="function")) {
            return notice("Suggestions are unavailable. You can still add rules manually.");
        }
        session = {section:"food_restrictions",tool,button,data};
        dialog.dataset.activeSection=session.section;
        dialog.dataset.dietaryTool=command;
        document.getElementById("rulesEditorTitle").textContent=asking ? "Ask AI" : "Manage Dietary Profiles";
        const context = tool.condition?.name || (tool.category ? dietarySections[tool.category][0] : meta.profiles.find(p=>p.id===tool.profile)?.name);
        document.getElementById("rulesEditorHelp").textContent=(asking && context ? context+" · " : "")+
            "Apply changes to your draft, then save them on the dashboard.";
        fields.innerHTML='<div data-guide></div>';
        const root=fields.firstElementChild;
        root.hidden=!asking;
        setRulesEditorStatus();
        const applyTool=(...args)=>{
            finish();
            tool.apply(...args);
        };
        const profiles = session.profiles = createDietaryProfiles(fields,data,dietarySections,{
            applyTool,message:setRulesEditorStatus,sync:syncControls
        });
        fields.querySelector(".dp-panel").hidden = command!=="profiles";
        if (asking) {
            const collect=()=>Object.fromEntries(Object.entries(food).map(([key,rows])=>[key,
                rows.map(r=>({label:r.label.trim(),terms:splitFoodRestrictionTerms(r.terms)}))]));
            session.guide=createDietaryGuide(root,kinds,{
                dietarySections,primary,profiles,collect,category:tool.category,profile:tool.profile,
                health:tool.health,condition:tool.condition,
                sync:syncControls,message:setRulesEditorStatus,previewSuggestions:previewDietarySuggestions,
                apply(rules) {
                    profiles.apply(rules);
                    const next={}, rows={};
                    for (const [key,items] of Object.entries(rules)) {
                        rows[key]=items.map(item=>item.info);
                        next[key]=items.map(item=>{
                            const prior=food[key][item.sourceIndex];
                            if (prior && (!item.operation || item.operation==="linked")) return prior;
                            return {label:prior?.label ?? item.label,terms:item.terms};
                        });
                    }
                    const affected = Object.values(rules).flat().find(item=>item.operation)?.info.id;
                    const conditions=tool.health.withSuggestions(rules);
                    applyTool(next,{...meta,rows,conditions},profiles.approvals(),"Apply dietary suggestions",affected);
                }
            });
        }
        syncControls();
        dialog.showModal();
        fields.scrollTop=0;
        if (asking && tool.master) session.guide.begin(tool.master.name,"review",tool.master.guide_kind || tool.master.kind);
        else if (asking) root.querySelector("[data-intake]").focus();
        else if (command==="profiles") {
            tool.attachProfilePicker?.(dialog,fields,finish,button);
            fields.querySelector(".dp-panel button").focus({preventScroll:true});
        }
        else profiles.command(command,target);
    });

    function closeRulesEditor() {
        if (!session || session.busy || session.guide?.busy()) return;
        if (session.tool) return finish();
        if (session.profiles?.active()) return session.profiles.close();
        if (session.guide?.active()) {
            session.guide.cancel();
            fields.querySelector("[data-intake]").focus();
            return;
        }
        if (isDirty()) {
            discard.returnValue = "keep";
            discard.showModal();
        } else {
            finish();
        }
    }

    function finish() {
        const {section, button} = session;
        session = null;
        dialog.close();
        delete dialog.dataset.dietaryTool;
        dialog.classList.remove("diet-active");
        fields.classList.remove("dp-managing");
        primary.hidden = true;
        fields.replaceChildren();
        const replacement = button.id && document.getElementById(button.id);
        const target = button.isConnected ? button : replacement || document.querySelector('[data-rules-edit="' + section + '"]');
        target?.focus({preventScroll: true});
    }

    document.addEventListener("click", event => {
        if (event.target.closest("#rulesCard [data-workspace=ready]")) return;
        const shortcut = event.target.closest("#rulesCard [data-profile-command]");
        if (shortcut) return openRulesEditor(shortcut.closest(".rules-group").querySelector("[data-rules-edit]"), shortcut);
        const button = event.target.closest("[data-rules-edit]");
        if (button) openRulesEditor(button);
    });
    if (!dialog || !form || !fields || !discard || !status || !save) return;

    dialog.addEventListener("cancel", event => {
        event.preventDefault();
        closeRulesEditor();
    });
    discard.addEventListener("close", () => {
        if (discard.returnValue === "discard" && session) finish();
    });
    window.addEventListener("beforeunload", event => {
        if (!session || !isDirty()) return;
        event.preventDefault();
        event.returnValue = true;
    });

    // Keep incomplete rows and exact typing in history. Normalize only at the API boundary.
    function collectRulesTextRows() {
        return Array.from(fields.querySelectorAll("[data-rules-text-row]"), row => ({
            key: row.dataset.key,
            label: row.querySelector("[data-rules-row-label]").value,
            value: row.querySelector("[data-rules-row-value]").value,
        }));
    }

    function collectRulesHomeStoresPayload() {
        const address = {};
        for (const input of fields.querySelectorAll("[data-rules-address-field]")) {
            address[input.dataset.rulesAddressField] = input.value;
        }
        const enabled_stores = Array.from(fields.querySelectorAll("[data-rules-store-key]:checked"),
            input => input.dataset.rulesStoreKey);
        return {address, enabled_stores, rows: collectRulesTextRows()};
    }

    function collectRulesFoodRestrictions(normalize = false) {
        const rules = {};
        for (const list of fields.querySelectorAll("[data-rules-food-list]")) {
            rules[list.dataset.rulesFoodList] = Array.from(list.querySelectorAll("[data-rules-food-row]"), row => {
                const label = row.querySelector("[data-rules-food-label]").value;
                const terms = row.querySelector("[data-rules-food-terms]").value;
                return normalize ? {label: label.trim(), terms: splitFoodRestrictionTerms(terms)} : {label, terms};
            });
        }
        return rules;
    }

    function capture() {
        if (session.section === "food_restrictions") return JSON.stringify(collectRulesFoodRestrictions());
        if (session.section === "home_stores") return JSON.stringify(collectRulesHomeStoresPayload());
        return JSON.stringify({rows: collectRulesTextRows()});
    }

    function captureState() {
        const state = {draft: capture()};
        if (session.profiles) state.dietary = JSON.stringify(session.profiles.snapshot());
        if (session.section === "food_restrictions") {
            // Positional markers belong only to this exact history snapshot.
            // Neither the dirty check nor the API payload includes them.
            state.badges = JSON.stringify(Array.from(fields.querySelectorAll("[data-rules-food-row]"),
                row => row.dataset.dietChange || ""));
        }
        return state;
    }

    function renderDraft(draft) {
        if (session.section === "home_stores") renderRulesHomeStoresEditor(fields, draft);
        else if (session.section === "food_restrictions") renderRulesFoodRestrictionsEditor(fields, draft);
        else renderRulesTextRowsEditor(fields, draft.rows);
    }

    function isDirty() {
        if (session.tool) return false;
        return session.history.current.draft !== session.initial ||
            session.history.current.dietary !== session.initialProfiles;
    }

    function syncControls() {
        if (session.tool) {
            const busy=Boolean(session.guide?.busy());
            fields.inert=busy;
            form.setAttribute("aria-busy",String(busy));
            save.hidden=true;
            form.querySelector("[role=group]").hidden=true;
            cancel.setAttribute("aria-label","Cancel");
            form.querySelectorAll("[data-close-rules]").forEach(b=>b.disabled=busy);
            return;
        }
        if (!session.history) return;
        const {history, guide} = session;
        const busy = session.busy || guide?.busy() || false;
        const managing = session.profiles?.active();
        const guiding = Boolean(guide?.active() || managing);
        if (save.hidden !== guiding) {
            cancel.setAttribute("aria-label", managing ? "Cancel dietary profile changes" : guiding ? "Cancel suggestions" : "Cancel");
            save.hidden = guiding;
            form.querySelector("[role=group]").hidden = guiding;
        }
        let error = "";
        for (const input of fields.querySelectorAll("[required]")) {
            const valid = input.matches("[data-rules-food-terms]")
                ? splitFoodRestrictionTerms(input.value).length > 0 : input.value.trim().length > 0;
            input.setAttribute("aria-invalid", String(!valid));
            if (!valid) error = "Complete each label and its text or matching terms before saving.";
        }
        if (session.section !== "food_restrictions" && !fields.querySelector("[data-rules-text-row]")) {
            error = "Keep at least one rule in this section.";
        }
        if (error || session.invalid) setRulesEditorStatus(error, Boolean(error));
        session.invalid = Boolean(error);
        for (const button of fields.querySelectorAll("[data-suggest]")) {
            button.disabled = busy || session.invalid;
        }
        for (const button of form.querySelectorAll("[data-history]")) {
            button.disabled = busy || guiding || !history.next(button.dataset.history);
        }
        form.querySelectorAll("[data-close-rules]").forEach(button => button.disabled = busy);
        fields.inert = busy;
        form.setAttribute("aria-busy", String(busy));
        const start = fields.querySelector(".diet-start");
        if (start) start.inert = session.invalid;
        fields.querySelectorAll("[data-profile-command]:not(.dp-flow *)").forEach(el => el.disabled = session.invalid);
        save.disabled = busy || guiding || !isDirty() || Boolean(error);
    }

    function record(label, typing = false) {
        if (!typing) session.group = null;
        const entry = session.history.record(captureState(), label, session.group);
        setRulesEditorStatus();
        syncControls();
        return entry;
    }

    function move(direction) {
        if (session.tool) return;
        const entry = session.history.next(direction);
        if (session.busy || session.guide?.active() || session.profiles?.active() || !session.history.move(direction)) return;
        const scroll = fields.scrollTop;
        const prompts = [...fields.querySelectorAll("[data-rules-food-prompt]")].map(input => input.value);
        const draft = JSON.parse(session.history.current.draft);
        if (session.section === "food_restrictions") {
            renderFoodLists(draft);
            if (session.profiles) session.profiles.restore(JSON.parse(session.history.current.dietary));
            const badges = JSON.parse(session.history.current.badges);
            fields.querySelectorAll("[data-rules-food-row]").forEach((row, i) => {
                if (badges[i]) markFoodRule(row, badges[i]);
            });
        } else renderDraft(draft);
        fields.querySelectorAll("[data-rules-food-prompt]").forEach((input, i) => input.value = prompts[i]);
        fields.scrollTop = scroll;
        session.group = null;
        setRulesEditorStatus();
        syncControls();
        if (entry.dietChanges) {
            if (direction === "redo") {
                if (entry.profileChanges) session.profiles.draw(entry.profileChanges.expand);
                showAppliedRules(entry.dietChanges, entry.profileChanges);
            }
            else setRulesEditorStatus("Undid dietary suggestions. Your previous draft is restored.");
        }
        // The history button just used may now be disabled.
        if (!dialog.contains(document.activeElement) || document.activeElement.disabled) {
            form.querySelector("[data-history]:enabled")?.focus();
        }
    }

    fields.addEventListener("focusin", () => { session.group = {}; });
    fields.addEventListener("input", event => {
        if (session.tool || event.target.closest(".dp-flow")) return;
        if (!event.target.closest("[data-guide]") && !event.target.matches("[data-rules-food-prompt]")) record("Edit rule", event.target.type !== "checkbox");
    });
    // Keep Tab within the active dialog even at the browser chrome boundary.
    for (const modal of [dialog, discard]) {
        modal.addEventListener("keydown", event => {
            if (event.key !== "Tab") return;
            const controls = Array.from(modal.querySelectorAll("button:enabled, input:enabled, textarea:enabled, select:enabled, summary, a[href]"))
                .filter(el => el.getClientRects().length && !el.closest("[inert]"));
            const first = controls[0], last = controls[controls.length - 1];
            if (session.busy || session.guide?.busy() || (event.shiftKey ? event.target === first : event.target === last)) {
                event.preventDefault();
                if (!session.busy) (event.shiftKey ? last : first).focus();
            }
        });
    }

    dialog.addEventListener("keydown", event => {
        if (event.isComposing) return;
        if (event.key === "Enter" && event.target.matches("[data-rules-food-prompt]")) {
            event.preventDefault();
            suggestRulesFoodRule(event.target.dataset.rulesFoodPrompt);
            return;
        }
        if (!(event.ctrlKey || event.metaKey) || event.altKey ||
            event.target.matches('textarea, input[type="text"], [contenteditable=true]')) return;
        const key = event.key.toLowerCase();
        if (key !== "z" && key !== "y") return;
        event.preventDefault();
        event.stopPropagation();
        move(key === "y" || event.shiftKey ? "redo" : "undo");
    });

    let backdropDown = false;
    dialog.addEventListener("pointerdown", event => { backdropDown = event.target === dialog; });
    dialog.addEventListener("click", event => {
        if (session.busy || session.guide?.busy() || event.target.closest("[data-guide]")) return;
        if (event.target === dialog && backdropDown) return closeRulesEditor();
        const button = event.target.closest("button");
        if (!button) return;
        if (button.dataset.profileCommand==="back" && session.tool && session.tool.command!=="profiles") return finish();
        if (button.dataset.profileCommand) return session.profiles.command(button.dataset.profileCommand,button.dataset.target);
        if (button === primary) return session.guide?.submit();
        if (button.hasAttribute("data-close-rules")) return closeRulesEditor();
        if (button.dataset.history) return move(button.dataset.history);
        if (button.hasAttribute("data-undo-suggestions")) return move("undo");
        if (button.dataset.jumpRule) return focusFoodRule(button.dataset.jumpRule);
        if (button.dataset.suggest) return suggestRulesFoodRule(button.dataset.suggest);
        if (button.dataset.addRule) {
            const key = button.dataset.addRule;
            const row = key === "text" ? addRulesTextRow() : addRulesFoodRuleRow(key);
            session.profiles?.draw();
            record("Add rule");
            row.querySelector("input").focus();
        } else if (button.matches(".rules-editor-delete-btn")) {
            const row = button.closest("[data-rules-text-row], [data-rules-food-row]");
            const adjacent = row.nextElementSibling || row.previousElementSibling;
            const add = row.closest("section").querySelector("[data-add-rule]");
            if (session.profiles?.confirmRemoval(row)) return;
            row.remove();
            record("Remove rule");
            (adjacent?.querySelector("input") || add).focus();
            if (!status.textContent) setRulesEditorStatus("Rule removed from the draft. Use Undo to restore it.");
        }
    });

    function renderRulesHomeStoresEditor(container, draft) {
        const address = draft.address;
        const enabled = new Set(draft.enabled_stores);
        const stores = session.data.available_stores;
        const toggle = session.data.can_toggle_stores || session.data.can_manage_stores;
        container.innerHTML = `
            <section>
                <h3>Home address</h3>
                <div class="rules-editor-address-grid">
                    ${rulesAddressInput("street", "Street", address.street)}
                    ${rulesAddressInput("apartment", "Apartment", address.apartment)}
                    ${rulesAddressInput("city", "City", address.city)}
                    ${rulesAddressInput("county", "County", address.county)}
                    ${rulesAddressInput("state", "State", address.state)}
                    ${rulesAddressInput("zip", "ZIP / Postal code", address.zip)}
                    ${rulesAddressInput("country", "Country", address.country)}
                </div>
            </section>
            <section>
                <h3>Enabled stores</h3>
                <div class="rules-editor-store-grid">
                    ${stores.map(store => `
                        <label>
                            <input type="checkbox" data-rules-store-key="${escapeAttribute(store.key)}"
                                ${enabled.has(store.key) ? "checked" : ""} ${toggle ? "" : "disabled"}>
                            <store-logo brand="${escapeAttribute(store.key)}"></store-logo>
                            <span>${escapeHtml(store.label || store.key)}</span>
                        </label>`).join("") || "<p>No stores available.</p>"}
                </div>
            </section>
            <section>
                <h3>Search notes <small>Display only</small></h3>
                <div id="rulesEditorRows"></div>
            </section>`;
        draft.rows.forEach(row => addRulesTextRow(row, false));
    }

    function rulesAddressInput(field, label, value) {
        return `<label><span>${label}</span>
            <input type="text" data-rules-address-field="${field}" value="${escapeAttribute(value)}">
        </label>`;
    }

    function renderRulesTextRowsEditor(container, rows) {
        container.innerHTML = `
            <section>
                <div class="rules-editor-section-heading">
                    <h3>${session.section === "best_product_ranking" ? "Ranking criteria" : "Choice notes"}</h3>
                    <button type="button" data-add-rule="text"><span aria-hidden="true">+</span> Add Rule</button>
                </div>
                <div id="rulesEditorRows"></div>
            </section>`;
        rows.forEach(row => addRulesTextRow(row));
    }

    function deleteButton() {
        return `<button type="button" class="rules-editor-delete-btn" aria-label="Remove rule" title="Remove rule">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18m-12 0V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/></svg>
        </button>`;
    }

    function addRulesTextRow(row = {}, removable = true) {
        const item = document.createElement("div");
        item.className = "rules-editor-row";
        item.dataset.rulesTextRow = "1";
        item.dataset.key = row.key || "";
        item.innerHTML = `
            <label><span>Label</span><input type="text" required data-rules-row-label></label>
            <label><span>Text</span><textarea rows="2" required data-rules-row-value></textarea></label>
            ${removable ? deleteButton() : ""}`;
        item.querySelector("input").value = row.label || "";
        item.querySelector("textarea").value = row.value || "";
        fields.querySelector("#rulesEditorRows").append(item);
        return item;
    }

    function renderRulesFoodRestrictionsEditor(container, foodRules) {
        // Older rules cards only support Required and Avoid. Keep manual edits
        // available even if the optional guide script or controls are missing.
        const sections = Object.keys(dietarySections).filter(key =>
            key === "require" || key === "avoid" || Array.isArray(foodRules[key]));
        container.innerHTML = '<div data-guide></div>' + sections.map(key => {
            const [title, icon, help] = dietarySections[key];
            const example = key === "require" ? "Organic only" : "Avoid dyes";
            return `<section>
                <div class="rules-editor-section-heading">
                    <details class="diet-help"><summary data-category="${key}"><span aria-hidden="true">${icon}</span> ${title} ⓘ</summary>
                        <p>${help}</p></details>
                    <button type="button" data-add-rule="${key}"><span aria-hidden="true">+</span> Add ${title}</button>
                </div>
                ${["require","avoid"].includes(key) ? `<div class="rules-editor-food-ai">
                    <input type="text" autocomplete="off" maxlength="240" data-rules-food-prompt="${key}" aria-label="${title} rule prompt"
                           placeholder="e.g. ${example}">
                    <button type="button" data-suggest="${key}" aria-label="Ask ChatGPT for ${title} rules">
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10 4 2.2 6L18 12l-5.8 2L10 20l-2-6-6-2 6-2zM19 2v6m-3-3h6"/></svg>
                        Ask ChatGPT
                    </button>
                </div>` : ""}
                <div data-rules-food-list="${key}"></div>
            </section>`;
        }).join("");
        renderFoodLists(foodRules);
        const root = container.querySelector("[data-guide]");
        const kinds = session.data.dietary_kinds;
        if (session.data.dietary && sections.length === Object.keys(dietarySections).length &&
                typeof createDietaryProfiles === "function") {
            session.profiles = createDietaryProfiles(fields, session.data, dietarySections, {
                record, message:setRulesEditorStatus, sync:syncControls, retry: ids => saveRulesEditor(null, ids),
                organize: openOrganizer
            });
        }
        if (primary && Object.keys(kinds || {}).length && sections.length === Object.keys(dietarySections).length &&
                typeof createDietaryGuide === "function" && typeof previewDietarySuggestions === "function") {
            try {
                session.guide = initGuide(root, kinds);
            } catch (error) {
                console.warn("Couldn’t start dietary suggestions.", error);
                primary.hidden = true;
                dialog.classList.remove("diet-active");
            }
        }
        if (!session.guide) {
            container.querySelectorAll(".rules-editor-food-ai").forEach(row => row.remove());
            root.innerHTML = "<p>AI suggestions are unavailable. You can still edit your rules manually.</p>";
        }
    }

    function openOrganizer(shortcut = false) {
        if (typeof openDietaryOrganizer !== "function") {
            return setRulesEditorStatus("Reload the page to use the organizer.", true);
        }
        const snapshot = captureState();
        openDietaryOrganizer({
            draft: JSON.parse(snapshot.draft), meta: JSON.parse(snapshot.dietary),
            saved: session.data.dietary, kinds: session.data.dietary_kinds, categories: dietarySections,
            cancel: () => { if (shortcut) finish(); },
            apply: (draft, meta, consent, changed) => {
                const prior = new Map();
                const badges = JSON.parse(snapshot.badges);
                Object.values(JSON.parse(snapshot.dietary).rows).flat().forEach((row,i) => prior.set(row.id,badges[i]));
                renderFoodLists(draft);
                session.profiles.restore(meta, consent);
                for (const row of fields.querySelectorAll("[data-rules-food-row]")) {
                    const rid = row.profileInfo.id;
                    const badge = changed.has(rid) ? "Organized" : prior.get(rid);
                    if (badge) markFoodRule(row, badge);
                }
                record("Organize dietary profiles");
                setRulesEditorStatus("Profiles updated in your draft. Use Undo to restore it or Save Changes to keep it.");
                const panel = fields.querySelector(".dp-panel");
                panel.scrollIntoView({block:"start"});
                panel.querySelector("button").focus({preventScroll:true});
            }
        });
    }

    function initGuide(root, kinds) {
        return createDietaryGuide(root, kinds, {
            dietarySections, primary, profiles:session.profiles,
            collect: () => collectRulesFoodRestrictions(true),
            sync: syncControls, message: setRulesEditorStatus, previewSuggestions: previewDietarySuggestions,
            apply: applyDietaryRules,
        });
    }

    function markFoodRule(row, description) {
        row.dataset.dietChange = description;
        row.dataset.tone = row.parentElement.dataset.rulesFoodList;
        const heading = row.querySelector("label span");
        const badge = heading.querySelector(".diet-badge") || document.createElement("span");
        badge.className = "diet-badge";
        badge.textContent = "✧ " + description;
        heading.append(badge);
    }

    function applyDietaryRules(rules) {
        const changes = [];
        const profileChanges = session.profiles?.apply(rules);
        for (const list of fields.querySelectorAll("[data-rules-food-list]")) {
            const key = list.dataset.rulesFoodList;
            const previous = [...list.children];
            list.replaceChildren();
            rules[key].forEach((rule, index) => {
                // Reuse untouched controls to preserve manual typing and earlier badges.
                const row = previous[rule.sourceIndex];
                if (row) {
                    list.append(row);
                    row.classList.remove("diet-highlight");
                    if (rule.operation === "merged") {
                        row.querySelector("[data-rules-food-terms]").value = rule.terms.join(", ");
                    }
                } else addRulesFoodRuleRow(key, rule);
                if (rule.info) list.children[index].profileInfo = rule.info;
                if (rule.operation) {
                    const action = rule.operation === "added" ? "Suggested" : "Updated";
                    markFoodRule(list.children[index], rule.operation === "linked" ? "Linked" : rule.fromAI ? "AI " + action : action);
                    changes.push({key, index, operation: rule.operation, count: rule.replaced || 1});
                }
            });
        }
        session.profiles?.draw(profileChanges.expand);
        const entry = record("Apply dietary suggestions");
        if (!entry) return;
        entry.dietChanges = changes;
        entry.profileChanges = profileChanges;
        showAppliedRules(changes, profileChanges);
    }

    function focusFoodRule(key) {
        const row = fields.querySelector(`[data-rules-food-list="${key}"] .diet-highlight`);
        if (!row) return;
        const bounds = row.getBoundingClientRect();
        const heading = row.closest("section").querySelector(".rules-editor-section-heading").getBoundingClientRect();
        const top = bounds.bottom - heading.top + 36 <= fields.clientHeight
            ? heading.top - 16 : bounds.top - Math.min(64, fields.clientHeight / 5);
        fields.scrollTop += top - fields.getBoundingClientRect().top;
        row.querySelector("[data-rules-food-label]").focus({preventScroll: true});
    }

    function showAppliedRules(changes, profileChanges) {
        const groups = new Map();
        for (const {key, index} of changes) {
            groups.set(key, (groups.get(key) || 0) + 1);
            fields.querySelector(`[data-rules-food-list="${key}"]`).children[index].classList.add("diet-highlight");
        }
        const summary = ["added", "merged", "replaced", "linked"].map(operation => {
            const n = changes.reduce((sum, change) => sum + (change.operation === operation ? change.count : 0), 0);
            return n ? `${n} rule${n === 1 ? "" : "s"} ${operation}` : "";
        }).filter(Boolean).join(", ");
        const result = changes.every(change => change.operation === "added")
            ? `${summary} to your draft.` : `Draft updated. ${summary}.`;
        const jumps = [...groups].map(([key, n]) => {
            const [title, icon] = dietarySections[key];
            return `<button type="button" data-jump-rule="${key}" data-tone="${key}"
                aria-label="Go to ${title}, ${n} changed">${icon} ${title} · ${n}</button>`;
        });
        status.innerHTML = `<div class="diet-success">
            <span><strong>${profileChanges?.text || ""}${result}</strong> Save Changes to activate.</span>
            <button type="button" data-undo-suggestions aria-label="Undo dietary suggestions">Undo</button>
            <div class="diet-jumps">${jumps.join("")}</div></div>`;
        status.scrollTop = 0;
        focusFoodRule(changes[0].key);
    }

    function renderFoodLists(rules) {
        for (const list of fields.querySelectorAll("[data-rules-food-list]")) {
            const key = list.dataset.rulesFoodList;
            list.replaceChildren();
            (rules[key] || []).forEach(rule => addRulesFoodRuleRow(key, rule));
        }
    }

    function addRulesFoodRuleRow(section, rule = {}) {
        const row = document.createElement("div");
        row.className = "rules-editor-row";
        row.dataset.rulesFoodRow = "1";
        row.innerHTML = `
            <label><span>Label</span><input type="text" required data-rules-food-label></label>
            <label><span>Matching terms <small>Separate with commas</small></span>
                <textarea rows="2" required data-rules-food-terms></textarea></label>
            ${deleteButton()}`;
        row.querySelector("input").value = rule.label || "";
        row.querySelector("textarea").value = Array.isArray(rule.terms) ? rule.terms.join(", ") : rule.terms || "";
        fields.querySelector('[data-rules-food-list="' + section + '"]').append(row);
        return row;
    }

    function suggestRulesFoodRule(section) {
        if (session.busy || session.invalid || session.guide?.active()) return;
        const input = fields.querySelector('[data-rules-food-prompt="' + section + '"]');
        const prompt = input.value.trim();
        if (!prompt) {
            setRulesEditorStatus("Describe the restriction you want to add.", true);
            input.focus();
            return;
        }
        input.value = "";
        session.guide.begin(prompt, section);
    }

    async function saveRulesEditor(event, eligibility = []) {
        event?.preventDefault();
        if (!session || session.tool || session.busy || session.guide?.active() || session.profiles?.active()) return;
        record("Edit rule");
        if (save.disabled) return;
        const {section, title} = session;
        const food = section === "food_restrictions";
        const payload = food ? {food_rules: collectRulesFoodRestrictions(true)} : JSON.parse(session.history.current.draft);
        if (session.profiles) {
            payload.dietary = session.profiles.snapshot();
            if (!eligibility.length && session.profiles.previewChecks(payload.food_rules, payload.dietary)) return;
            payload.approvals = {consent:session.profiles.approvals(), eligibility};
        }
        session.busy = true;
        syncControls();
        save.textContent = "Saving…";
        setRulesEditorStatus("Saving changes…");
        try {
            await postRulesChange(section, payload);
        } catch (error) {
            session.busy = false;
            save.textContent = "Save Changes";
            if (session.profiles && error.checks?.length) return session.profiles.confirmChecks(error.checks);
            setRulesEditorStatus(error.message, true);
            syncControls();
            save.focus();
            return;
        }

        // The write succeeded. A refresh error must not prompt a duplicate submission.
        session.initial = session.history.current.draft;
        session.initialProfiles = session.history.current.dietary;
        const region = appMainScrollRegion();
        const top = region?.scrollTop;
        const message = await refreshSavedRules(section, title);
        save.textContent = "Save Changes";
        finish();
        if (region) region.scrollTop = top;
        notice(message);
    }

    form.addEventListener("submit", saveRulesEditor);
})();
