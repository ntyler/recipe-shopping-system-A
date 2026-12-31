(() => {
    "use strict";
    const config = document.getElementById("interfacePreferences");
    if (!config || window.interfaceFormats) return;
    const {csrf, defaults, commands, reserved, preferences, guest, languages,
        import_local_badges, import_local_appearance} = JSON.parse(config.textContent);
    const theme = window.aiPantryTheme;
    const byId = id => document.getElementById(id);
    const form = byId("languagePreferences");
    const formatKeys = ["language", "date", "time", "numbers"];
    const panel = byId("settingsKeyboardShortcutsPanel");
    const filterPanels = new Map();
    const dialog = byId("shortcutDialog");
    const registry = Object.fromEntries(commands.flatMap(([, actions]) => actions));
    const mac = /Mac|iPhone|iPad/.test(navigator.platform);
    const mod = mac ? "Cmd" : "Ctrl";
    const alt = mac ? "Option" : "Alt";
    const display = chord => chord.replace("Mod", mod).replace("Alt", alt).split("+").join(" + ");
    let saving = false;

    // Dates in forms, sort keys and stored data always retain their original values.
    function formats(options) {
        const fallback = "en-US";
        const language = options.language === "system"
            ? navigator.languages.find(code => languages.includes(code)) || fallback : options.language;
        const dateFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium"});
        const clock = {hour: "numeric", minute: "2-digit"};
        if (options.time === "24") Object.assign(clock, {hour: "2-digit", hourCycle: "h23"});
        if (options.time === "12") clock.hourCycle = "h12";
        const timeFormat = new Intl.DateTimeFormat(undefined, clock);
        const numbers = new Intl.NumberFormat(options.numbers === "system" ? undefined : language);
        function date(value) {
            if (options.date === "system") return dateFormat.format(value);
            return options.date.replace("YYYY", String(value.getFullYear()).padStart(4, "0"))
                .replace("MM", String(value.getMonth() + 1).padStart(2, "0"))
                .replace("DD", String(value.getDate()).padStart(2, "0"));
        }
        const time = value => timeFormat.format(value);
        return {language, date, time, localizeTimes, numberLocale: numbers.resolvedOptions().locale,
            dateTime: value => date(value) + ", " + time(value),
            number: value => numbers.format(value)};
    }

    function applyFormats() {
        window.interfaceFormats = formats(preferences);
        document.documentElement.lang = window.interfaceFormats.language;
        for (const el of document.querySelectorAll(".app-home-summary-card strong")) {
            const count = Number(el.dataset.count ?? el.textContent);
            if (Number.isFinite(count)) {
                el.dataset.count = count;
                el.textContent = window.interfaceFormats.number(count);
            }
        }
        localizeTimes(document);
    }

    function localizeTimes(container) {
        for (const el of container.querySelectorAll("[data-local-time]")) {
            const stamp = new Date(el.dateTime || el.dataset.localTime);
            if (Number.isFinite(stamp.valueOf())) el.textContent = window.interfaceFormats.dateTime(stamp);
        }
    }
    applyFormats();

    function status(node, message = "", error = false) {
        node.textContent = message;
        node.classList.toggle("pref-error", error);
    }

    async function save(changes, container) {
        if (saving) return false;
        saving = true;
        const filterSave = filterPanels.has(container);
        const report = (message, error) => {
            if (container) return status(container.querySelector(".pref-status"), message, error);
            if ("appearance" in changes) {
                document.querySelectorAll("[data-appearance-status]").forEach(el => status(el, message, error));
            }
            if ("hide_ai_inferred_recipe_badges" in changes) {
                document.querySelectorAll("[data-recipe-badge-status]").forEach(el => status(el, message, error));
            }
        };
        const controls = [...document.querySelectorAll("[data-recipe-badge-toggle], [data-app-theme-choice]")];
        if (container && !filterSave) controls.push(...container.querySelectorAll("button:enabled, select, input"));
        const focused = document.activeElement;
        controls.forEach(el => el.disabled = true);
        report("Saving…");
        try {
            const send = () => fetch(config.dataset.url, {
                method: "POST", credentials: "same-origin", keepalive: true,
                headers: {"Content-Type": "application/json", "Accept": "application/json", "X-CSRF-Token": csrf},
                body: JSON.stringify({revision: preferences.revision, changes}),
            });
            const revision = preferences.revision;
            let response = await send();
            // Filter changes contain only the edited fields. Retry once on the latest account revision.
            if (filterSave && response.status === 409) {
                await refreshPreferences();
                if (preferences.revision > revision) response = await send();
            }
            const result = await response.json();
            if (!response.ok || !result.preferences) {
                report(result.error || "Couldn’t save changes. Try again.", true);
                if (response.status === 409) await refreshPreferences();
                return false;
            }
            if (result.preferences.revision >= preferences.revision) Object.assign(preferences, result.preferences);
            window.dispatchEvent(new Event('preferences-saved'));
            report(filterSave ? filterPanels.get(container).savedMessage :
                !container || container.matches("dialog") ? "" : "Changes saved.");
            return true;
        } catch {
            report("Couldn’t save changes. Check your connection and try again.", true);
            return false;
        } finally {
            saving = false;
            controls.forEach(el => el.disabled = false);
            if (document.activeElement === document.body && controls.includes(focused)) focused.focus({preventScroll: true});
            if (!filterSave) flushFilters();
        }
    }

    // Queue rapid edits per panel. Incoming account changes must preserve unsaved fields.
    function filterPreferences(container, prefix, eventName, savedMessage, {keepOnError = false} = {}) {
        if (!container) return;
        const keys = Object.keys(defaults).filter(key => key.startsWith(prefix));
        const group = {container, keys, savedMessage, keepOnError, pending: null, queued: null};
        const read = () => ({
            ...Object.fromEntries(keys.map(key => [key, preferences[key]])),
            ...group.pending, ...group.queued,
        });
        group.sync = () => container.dispatchEvent(new CustomEvent(eventName, {detail: read()}));
        filterPanels.set(container, group);
        return {
            read,
            save(changes) {
                group.queued = {...group.queued, ...changes};
                flushFilters();
            },
            refresh: refreshPreferences,
        };
    }
    async function flushFilters() {
        if (saving) return;
        const group = [...filterPanels.values()].find(item => item.queued);
        if (!group) return;
        group.pending = group.queued;
        group.queued = null;
        const saved = await save(group.pending, group.container);
        group.pending = null;
        if (saved || !group.keepOnError) group.sync();
        flushFilters();
    }
    window.jobActivityPreferences = filterPreferences(byId("jobActivitySection"), "job_activity_", "job-filters:sync",
        guest ? "Filters saved for this guest session." : "Filters saved to your account.");
    window.feedbackPreferences = filterPreferences(!guest && document.querySelector("[data-ticket-workspace]"),
        "feedback_", "ticket-filters:sync", "Ticket preferences saved to your account.");
    window.assistantPreferences = filterPreferences(!guest && byId("aiAssistant"),
        "assistant_", "assistant:sync", "", {keepOnError: true});
    window.managementPreferences = filterPreferences(!guest && byId("settingsUserManagementPanel"),
        "management_", "management-filters:sync", "Directory preferences saved to your account.");
    window.maintenancePreferences = filterPreferences(!guest && byId("adminSupportSection"),
        "maintenance_", "maintenance:sync", "Maintenance view saved to your account.");

    // Display options apply immediately, including in sections mounted during a save.
    let pendingDisplay = {};
    window.syncRecipeBadgeControls = () => {
        const hidden = pendingDisplay.hide_ai_inferred_recipe_badges ?? preferences.hide_ai_inferred_recipe_badges;
        document.documentElement.classList.toggle("show-ai-inferred-recipe-badges", !hidden);
        document.querySelectorAll("[data-recipe-badge-toggle]").forEach(toggle => {
            toggle.checked = hidden;
            toggle.disabled = saving;
        });
    };
    const importMode = byId("defaultImportMode");
    window.defaultImportMode = () => preferences.import_progress || "background";
    if (importMode) {
        importMode.value = window.defaultImportMode();
        importMode.onchange = async () => {
            await save({import_progress:importMode.value}, byId("settingsImportsPanel"));
            importMode.value = window.defaultImportMode();
        };
    }

    function syncDisplay() {
        if (importMode) importMode.value = window.defaultImportMode();
        window.syncRecipeBadgeControls();
        if (!guest) {
            const appearance = pendingDisplay.appearance ?? preferences.appearance;
            if (theme.getPreference() !== appearance) theme.setPreference(appearance, {persist: false});
            else theme.syncControls();
        }
    }
    async function saveDisplay(changes) {
        if (saving) {
            syncDisplay();
            return false;
        }
        pendingDisplay = changes;
        syncDisplay();
        const saved = await save(changes);
        pendingDisplay = {};
        syncDisplay();
        return saved;
    }
    window.setRecipeBadgesHidden = hidden => saveDisplay({hide_ai_inferred_recipe_badges: hidden});
    document.addEventListener("change", event => {
        if (event.target.matches?.("[data-recipe-badge-toggle]")) window.setRecipeBadgesHidden(event.target.checked);
        if (!guest && event.target.matches?.("[data-app-theme-choice]:checked")) {
            saveDisplay({appearance: event.target.value});
        }
    }, true);
    function shortcutsChanged(next) {
        return next.enabled !== preferences.enabled ||
            Object.keys(registry).some(id => next.bindings[id] !== preferences.bindings[id]);
    }
    function applyAccountPreferences(next, preserveDraft = false) {
        const updateShortcuts = shortcutsChanged(next);
        const previous = {...preferences};
        Object.assign(preferences, next);
        syncDisplay();
        for (const group of filterPanels.values()) {
            if (group.keys.some(key => preferences[key] !== previous[key])) group.sync();
        }
        if (updateShortcuts) renderShortcuts();
        if (formatKeys.some(key => preferences[key] !== previous[key])) {
            applyFormats();
            syncLanguageForm?.(preserveDraft ? previous : null);
        }
    }
    window.addEventListener("history-preferences", event => applyAccountPreferences(event.detail));

    // Recheck the signed-in session on return and while a second device is in use.
    let refreshing;
    function refreshPreferences() {
        if (document.hidden) return;
        if (!refreshing) refreshing = readPreferences().finally(() => { refreshing = null; });
        return refreshing;
    }
    async function readPreferences() {
        try {
            const response = await fetch(config.dataset.url, {headers: {Accept: "application/json"}, cache: "no-store"});
            if (!response.ok) return;
            const next = await response.json();
            if (next.csrf !== csrf || next.preferences.revision <= preferences.revision) return;
            // Don't replace the binding being recorded. Recheck when the editor closes.
            if (dialog?.open && shortcutsChanged(next.preferences)) {
                dialog.addEventListener("close", refreshPreferences, {once: true});
                return;
            }
            applyAccountPreferences(next.preferences, true);
        } catch {
            // Keep the current display when offline. The next refresh will retry.
        }
    }
    if (!guest) {
        const channel = "BroadcastChannel" in window ? new BroadcastChannel("ai-pantry-preferences") : null;
        channel?.addEventListener("message", refreshPreferences);
        window.addEventListener("preferences-saved", () => channel?.postMessage("saved"));
        window.addEventListener("pageshow", event => { if (event.persisted) refreshPreferences(); });
        document.addEventListener("visibilitychange", refreshPreferences);
        window.addEventListener("online", refreshPreferences);
        window.addEventListener("focus", () => {
            if ([...filterPanels.keys()].some(el => !el.closest("[hidden]"))) refreshPreferences();
        });
        setInterval(refreshPreferences, 60000);
    }

    // Import both legacy choices in one revision. Keep the public theme for signed-out pages.
    async function initializeDisplay() {
        const changes = {};
        const key = "ai-pantry.hide-ai-inferred-recipe-badges." + document.body.dataset.userId;
        try {
            if (import_local_appearance) {
                const stored = localStorage.getItem(theme.storageKey);
                if (theme.values.includes(stored)) changes.appearance = stored;
            }
            if (import_local_badges && document.body.dataset.userId) {
                const stored = localStorage.getItem(key);
                if (stored === "0" || stored === "1") changes.hide_ai_inferred_recipe_badges = stored === "1";
            }
        } catch { /* The account preference also works with browser storage blocked. */ }
        if (!Object.keys(changes).length) return syncDisplay();
        if (await saveDisplay(changes) && "hide_ai_inferred_recipe_badges" in changes) {
            try { localStorage.removeItem(key); } catch { /* The account now owns this choice. */ }
        }
    }
    initializeDisplay();

    const syncLanguageForm = form ? initLanguageForm() : null;
    function initLanguageForm() {
        const note = form.querySelector(".pref-status");
        const submit = form.querySelector('[type="submit"]');
        const useSaved = byId("useSavedLanguage");
        const fields = [...form.querySelectorAll("select")];
        const conflicts = new Set();
        const edited = field => field.value !== preferences[field.name];
        const draft = (source = fields) => Object.fromEntries(source.map(field => [field.name, field.value]));
        const fill = values => fields.forEach(field => field.value = values[field.name]);
        function preview() {
            const fmt = formats(draft());
            const now = new Date();
            for (const item of form.querySelectorAll("[data-sample]")) {
                const key = item.dataset.sample;
                item.textContent = fmt[key](key === "number" ? 12345.67 : now);
            }
        }
        function changed() {
            for (const field of conflicts) {
                if (!edited(field)) conflicts.delete(field);
            }
            submit.disabled = !fields.some(edited);
            useSaved.hidden = !conflicts.size;
            if (conflicts.size) {
                const saved = [...conflicts].map(field => {
                    const option = [...field.options].find(item => item.value === preferences[field.name]);
                    return option.textContent;
                });
                status(note, "Another device saved " + saved.join(", ") + ". Choose which values to keep.");
            }
            else status(note, submit.disabled ? "" : "Unsaved changes");
            preview();
        }
        function sync(previous) {
            // Keep local edits in the preview, but use the saved formats everywhere else.
            for (const field of fields) {
                const key = field.name;
                if (!previous || field.value === previous[key]) field.value = preferences[key];
                else if (previous[key] !== preferences[key]) conflicts.add(field);
            }
            changed();
            if (submit.disabled) byId("settingsLanguagePanel").dispatchEvent(
                new Event("editor-history-reset", {bubbles: true}));
        }
        sync();
        form.addEventListener("change", changed);
        useSaved.onclick = () => {
            for (const field of conflicts) field.value = preferences[field.name];
            sync(preferences);
        };
        byId("restoreLanguage").onclick = () => { fill(defaults); changed(); };
        form.onsubmit = async event => {
            event.preventDefault();
            if (submit.disabled) return;
            if (!await save(draft(fields.filter(edited)), form)) {
                submit.disabled = !fields.some(edited);
                return;
            }
            conflicts.clear();
            useSaved.hidden = true;
            submit.disabled = true;
            applyFormats();
        };
        byId("settingsLanguagePanel").addEventListener("preferences:show", preview);
        setInterval(() => { if (form.getClientRects().length) preview(); }, 30000);
        return sync;
    }

    function keyChord(event) {
        if (event.shiftKey && !event.altKey && !event.ctrlKey && !event.metaKey &&
            (event.key === "?" || event.code === "Slash")) return "Shift+?";
        const key = /^Key[A-Z]$/.test(event.code) ? event.code.slice(3) :
            /^Digit\d$/.test(event.code) ? event.code.slice(5) : event.key.toUpperCase();
        const modifiers = [event.ctrlKey || event.metaKey ? "Mod" : "", event.altKey ? "Alt" : "",
            event.shiftKey ? "Shift" : ""].filter(Boolean).join("+");
        if (event.metaKey && event.ctrlKey || event.getModifierState("AltGraph") ||
            !Object.hasOwn(reserved, modifiers) || !/^[A-Z0-9]$/.test(key)) return "";
        return modifiers + "+" + key;
    }

    function updateSearchHint() {
        const chord = preferences.enabled && preferences.bindings.search;
        for (const hint of document.querySelectorAll(".app-global-search-shortcut")) {
            hint.hidden = !chord;
            hint.textContent = chord ? display(chord) : "";
        }
    }

    function commandTarget(id) {
        if (id === "search") {
            const input = [...document.querySelectorAll("[data-app-global-search]")].find(el => el.getClientRects().length);
            return input && (() => { input.focus(); input.select(); });
        }
        if (id === "shortcuts") {
            const target = byId("settingsKeyboardShortcutsPanel");
            if (target) return () => openSettingsSection("keyboard-shortcuts");
            const link = document.querySelector('a[href$="#settingsKeyboardShortcutsPanel"]');
            return link && (() => link.click());
        }
        if (id === "newRecipe" && byId("recipesPage")) return async () => {
            await openAppPage("recipesPage", {targetId: "recipesPage"});
            if (byId("recipesPage").hidden) return;
            const button = byId("recipesPage").querySelector(".app-recipes-add-action");
            button?.click();
        };
        if (id === "addItem" && byId("pantryPage")) return async () => {
            await openAiPantryPanel();
            if (!byId("pantryPage").hidden) byId("pantryPage").querySelector('[data-pw="add"]')?.click();
        };
        const anchor = registry[id]?.[2];
        const link = anchor && document.querySelector('[data-app-sidebar] a[href$="#' + anchor + '"]');
        return link && (() => link.click());
    }

    // Respect local controls, IME input and dialogs, including the shortcut recorder.
    document.addEventListener("keydown", event => {
        if (!preferences.enabled || event.defaultPrevented || event.repeat || event.isComposing ||
            event.key === "Escape" || event.target.isContentEditable ||
            event.target.closest?.('input, textarea, select, [role="textbox"], [role="combobox"]')) return;
        const chord = keyChord(event);
        if (!chord) return;
        const id = Object.keys(preferences.bindings).find(action => preferences.bindings[action] === chord);
        if (!id || [...document.querySelectorAll('dialog[open], [aria-modal="true"], [role="dialog"]')]
            .some(el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden")) return;
        const run = commandTarget(id);
        if (run) {
            event.preventDefault();
            run();
        }
    });

    if (!panel) return updateSearchHint();
    const enabled = byId("shortcutsEnabled");
    const filter = byId("filterShortcuts");
    const list = byId("shortcutGroups");
    const note = panel.querySelector(".pref-status");
    const error = dialog.querySelector(".pref-status");
    const preview = byId("shortcutPreview");
    const confirm = byId("saveShortcut");
    const remove = byId("removeShortcut");
    let editing, candidate;

    function element(tag, text, className) {
        const node = document.createElement(tag);
        if (text) node.textContent = text;
        if (className) node.className = className;
        return node;
    }

    function showKeys(container, chord) {
        container.replaceChildren();
        if (!chord) container.textContent = "Unassigned";
        else display(chord).split(" + ").forEach(key => container.append(element("kbd", key)));
    }

    function search() {
        const query = filter.value.trim().toLowerCase().replace(/\s/g, "");
        for (const group of list.children) {
            for (const row of group.querySelectorAll(".pref-row")) {
                row.hidden = !row.dataset.search.includes(query);
            }
            group.hidden = !group.querySelector(".pref-row:not([hidden])");
        }
        byId("noShortcuts").hidden = Boolean(list.querySelector(".pref-row:not([hidden])"));
    }

    function renderShortcuts() {
        updateSearchHint();
        if (!panel) return;
        enabled.checked = preferences.enabled;
        list.replaceChildren();
        for (const [category, actions] of commands) {
            const group = element("section");
            group.append(element("h4", category));
            for (const [id, [label]] of actions) {
                const chord = preferences.bindings[id];
                const row = element("div", "", "pref-row");
                row.dataset.search = [category, label, chord ? display(chord) : "Unassigned"].join(" ").toLowerCase().replace(/\s/g, "");
                const keys = element("span", "", "pref-keys");
                showKeys(keys, chord);
                const edit = element("button", "Edit");
                edit.dataset.edit = id;
                edit.type = "button";
                edit.setAttribute("aria-label", "Edit shortcut for " + label);
                edit.onclick = () => openEditor(id);
                row.append(element("span", label), keys);
                if (chord !== defaults.bindings[id]) {
                    const reset = element("button", "Reset", "pref-link");
                    reset.type = "button";
                    reset.setAttribute("aria-label", "Reset shortcut for " + label);
                    reset.onclick = () => openEditor(id, true);
                    row.append(reset);
                }
                row.append(edit);
                group.append(row);
            }
            list.append(group);
        }
        search();
    }

    function select(chord) {
        candidate = chord;
        showKeys(preview, chord);
        const conflict = chord && Object.keys(registry).find(key => key !== editing && preferences.bindings[key] === chord);
        const warning = conflict ? "Already used by " + registry[conflict][0] + ". Choose another combination." : "";
        status(error, warning, true);
        confirm.disabled = Boolean(conflict) || chord === preferences.bindings[editing];
    }

    function openEditor(id, reset = false) {
        editing = id;
        status(note);
        status(error);
        byId("shortcutDialogTitle").textContent = id ? registry[id][0] : "Restore default shortcuts?";
        byId("shortcutHint").textContent = id
            ? "Press " + mod + " or " + alt + " with a letter or number, or press Shift + ?."
            : "This removes all custom key combinations and enables keyboard shortcuts.";
        preview.hidden = !id;
        remove.hidden = !id || !preferences.bindings[id];
        confirm.textContent = id ? "Save" : "Restore defaults";
        confirm.disabled = false;
        if (id) select((reset ? defaults : preferences).bindings[id]);
        dialog.showModal();
        byId("cancelShortcut").focus();
    }

    dialog.addEventListener("keydown", event => {
        if (event.key === "Escape" || event.key === "Tab") return;
        if (!editing || ["Control","Shift","Meta","Alt","Enter"," "].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.repeat || event.isComposing || saving) return;
        const chord = keyChord(event);
        const blocked = chord && reserved[chord.slice(0, -2)]?.includes(chord.slice(-1));
        if (!chord || blocked) {
            confirm.disabled = true;
            preview.textContent = "Try another shortcut";
            status(error, blocked ? "That shortcut is reserved by the browser or system." :
                "Use " + mod + " or " + alt + " with a letter or number.", true);
            return;
        }
        select(chord);
        if (!confirm.disabled) confirm.focus();
    });
    dialog.addEventListener("cancel", event => { if (saving) event.preventDefault(); });
    byId("cancelShortcut").onclick = () => dialog.close();
    remove.onclick = () => select("");
    confirm.onclick = async () => {
        const changes = editing ? {bindings: {...preferences.bindings, [editing]: candidate}}
            : {enabled: defaults.enabled, bindings: defaults.bindings};
        if (!await save(changes, dialog)) return;
        dialog.close();
        renderShortcuts();
        status(note, editing ? "Shortcut saved." : "Default shortcuts restored.");
        const rowButton = list.querySelector('[data-edit="' + editing + '"]');
        (rowButton?.getClientRects().length ? rowButton : byId("restoreShortcuts")).focus({preventScroll: true});
    };
    filter.oninput = search;
    enabled.onchange = async () => {
        await save({enabled: enabled.checked}, panel);
        enabled.checked = preferences.enabled;
        updateSearchHint();
    };
    byId("restoreShortcuts").onclick = () => openEditor(null);
    renderShortcuts();
})();
