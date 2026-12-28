(() => {
    "use strict";
    const config = document.getElementById("interfacePreferences");
    if (!config || window.interfaceFormats) return;
    const {csrf, defaults, commands, reserved, preferences} = JSON.parse(config.textContent);
    const byId = id => document.getElementById(id);
    const form = byId("languagePreferences");
    const registry = Object.fromEntries(commands.flatMap(([, actions]) => actions));
    const mac = /Mac|iPhone|iPad/.test(navigator.platform);
    const mod = mac ? "Cmd" : "Ctrl";
    const alt = mac ? "Option" : "Alt";
    const display = chord => chord.replace("Mod", mod).replace("Alt", alt).split("+").join(" + ");
    let saving = false;

    // Dates in forms, sort keys and stored data always retain their original values.
    function formats(options) {
        const fallback = "en-US";
        const languages = Array.from(form?.elements.language.options || [], option => option.value);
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
        const note = container.querySelector(".pref-status");
        const controls = [...container.querySelectorAll("button:enabled, select, input")];
        const focused = document.activeElement;
        controls.forEach(el => el.disabled = true);
        status(note, "Saving…");
        try {
            const response = await fetch(config.dataset.url, {
                method: "POST", credentials: "same-origin",
                headers: {"Content-Type": "application/json", "Accept": "application/json", "X-CSRF-Token": csrf},
                body: JSON.stringify({revision: preferences.revision, changes}),
            });
            const result = await response.json();
            if (!response.ok || !result.preferences) {
                status(note, result.error || "Couldn’t save changes. Try again.", true);
                return false;
            }
            Object.assign(preferences, result.preferences);
            window.dispatchEvent(new Event('preferences-saved'));
            status(note, container.matches("dialog") ? "" : "Changes saved.");
            return true;
        } catch {
            status(note, "Couldn’t save changes. Check your connection and try again.", true);
            return false;
        } finally {
            saving = false;
            controls.forEach(el => el.disabled = false);
            if (document.activeElement === document.body && controls.includes(focused)) focused.focus({preventScroll: true});
        }
    }

    if (form) {
        const note = form.querySelector(".pref-status");
        const submit = form.querySelector('[type="submit"]');
        const fields = [...form.querySelectorAll("select")];
        const draft = () => Object.fromEntries(fields.map(field => [field.name, field.value]));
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
            submit.disabled = fields.every(field => field.value === preferences[field.name]);
            status(note, submit.disabled ? "" : "Unsaved changes");
            preview();
        }
        fill(preferences);
        window.addEventListener('history-preferences', event=>{
            Object.assign(preferences,event.detail);
            fill(preferences);
            applyFormats();
            changed();
        });
        changed();
        form.addEventListener("change", changed);
        byId("restoreLanguage").onclick = () => { fill(defaults); changed(); };
        form.onsubmit = async event => {
            event.preventDefault();
            if (submit.disabled || !await save(draft(), form)) return;
            submit.disabled = true;
            applyFormats();
        };
        byId("settingsLanguagePanel").addEventListener("preferences:show", preview);
        setInterval(() => { if (form.getClientRects().length) preview(); }, 30000);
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
    updateSearchHint();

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

    const panel = byId("settingsKeyboardShortcutsPanel");
    if (!panel) return;
    const enabled = byId("shortcutsEnabled");
    const filter = byId("filterShortcuts");
    const list = byId("shortcutGroups");
    const dialog = byId("shortcutDialog");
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

    function render() {
        enabled.checked = preferences.enabled;
        updateSearchHint();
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
        render();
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
    window.addEventListener('history-preferences', event=>{
        Object.assign(preferences,event.detail);
        render();
    });
    render();
})();
