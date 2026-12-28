/* The standalone source tab shares the recipe form's saved/dirty snapshot.
   Only the patch is submitted. Storage paths and restaurant records stay server-owned. */
globalThis.recipeSourceEditor = (() => {
    const links = {
        document_source_url: ["Source URL", "recipeEditDocumentSourceUrl"],
        source_menu_url: ["Source Menu URL", "recipeEditSourceMenuUrl"],
        menu_item_url: ["Menu Item URL", "recipeEditMenuItemUrl"],
    };
    const docList = document.querySelector("[data-recipe-edit-document-list]");
    const restaurant = document.querySelector(".recipe-edit-restaurant-card");
    if (!docList || !restaurant) return null;
    const form = document.getElementById("recipeEditForm");
    const busy = () => form.dataset.saving === "true";
    const changed = () => updateRecipeEditorDirtyState(form);
    const filename = key => edits[key]?.name || recipe[key + "_pdf_name"] || "";
    const read = key => recipeEditInputValue(links[key][1]);
    const message = document.createElement("p");
    message.className = "source-inline-message";
    message.setAttribute("role", "status");
    message.hidden = true;
    docList.before(message);
    const attribution = document.createElement("div");
    attribution.className = "editor-source-attribution";
    docList.before(attribution);
    let recipe = {}, edits = {}, draft = null, picker = null, menu = null, savedRestaurant = null;
    let preview = "", previewFile = null, reading = false, regenerate = false;
    const pencil = '<svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m4 16 12-12 4 4-12 12H4zM13 7l4 4"/></svg>';

    function element(tag, className, text = "") {
        const node = document.createElement(tag);
        node.className = className;
        node.textContent = text;
        return node;
    }

    function button(text, label, run, className = "") {
        const control = element("button", "source-control " + className, text);
        control.type = "button";
        control.title = label;
        control.setAttribute("aria-label", label);
        control.addEventListener("click", event => {
            event.preventDefault();
            event.stopPropagation();
            if (!busy()) run(control);
        });
        return control;
    }

    function notice(text = "") {
        message.textContent = text;
        message.hidden = !text;
    }

    function closeMenu(focus = false) {
        if (!menu) return;
        menu.trigger.setAttribute("aria-expanded", "false");
        menu.box.remove();
        if (focus) menu.trigger.focus();
        menu = null;
    }

    function closePicker(focus = false) {
        if (!picker) return;
        picker.remove();
        picker = null;
        const trigger = restaurant.querySelector(".source-assign");
        trigger?.setAttribute("aria-expanded", "false");
        globalThis.recipePreviewSources?.sync();
        if (focus) trigger?.focus();
    }

    function load(data, preserve) {
        if (preserve) return;
        closeMenu();
        closePicker();
        draft?.editor.remove();
        draft = null;
        clearPreview();
        reading = false;
        regenerate = false;
        edits = {};
        recipe = data;
        savedRestaurant = null;
        notice();
    }

    function invalidLink(value) {
        if (!value) return false;
        try {
            const url = new URL(value);
            return !/^https?:\/\/[^/]/i.test(value) || /[\s\\]/.test(value)
                || !url.hostname || !!url.username || !!url.password || url.port === "0";
        } catch { return true; }
    }

    function setLink(key, value) {
        setValue(links[key][1], value);
        const initial = key === "source_menu_url" && edits.association
            ? recipeRestaurantDisplaySource?.source_menu_url : recipe[key];
        if (value === (initial || "")) delete edits[key];
        else edits[key] = value;
    }

    function refresh() {
        updateRecipeMenuMetadataUrlLink("recipeEditSourceMenuUrl", "recipeEditSourceMenuUrlLink");
        changed();
        if (docList.closest("dialog[open]")) globalThis.recipeEditHistory?.record("Edit Source Information");
    }

    function finish(apply, restoreFocus = false) {
        if (!draft) return true;
        const { editor, input, key, row, error, initial } = draft;
        const value = input.value.trim();
        if (apply && value !== initial) {
            const link = key in links;
            const stem = value.replace(/\.pdf$/i, "").trim();
            if (link ? invalidLink(value) : !stem || stem.startsWith(".") || stem.endsWith(".")
                || stem.length > 120 || /[<>:"/\\|?*\x00-\x1f]/.test(stem)
                || /^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$/i.test(stem)) {
                error.textContent = link ? "Enter a complete http:// or https:// address, or leave this field blank."
                    : "Enter a valid filename up to 120 characters without a folder path.";
                error.hidden = false;
                input.setAttribute("aria-invalid", "true");
                if (!docList.closest("dialog[open]")) setRecipeEditActiveTab("sourceinformation");
                input.focus();
                return false;
            }
            if (link) setLink(key, value);
            else {
                const name = stem + ".pdf";
                if (!edits[key]?.replacement && name === recipe[key + "_pdf_name"]) delete edits[key];
                else edits[key] = { ...edits[key], name };
            }
        }
        editor.remove();
        draft = null;
        refresh();
        if (restoreFocus) row.querySelector(".source-edit, .source-more")?.focus();
        return true;
    }

    function edit(row, key, label, initial) {
        if (!finish(true)) return;
        closeMenu();
        closePicker();
        const editor = element("div", "source-inline-editor");
        const input = element("input", "");
        input.type = key in links ? "url" : "text";
        input.placeholder = key in links ? "https://" : "Filename.pdf";
        input.value = initial;
        input.setAttribute("aria-label", label);
        const error = element("span", "source-inline-error");
        error.id = "recipeSourceFieldError";
        error.setAttribute("role", "alert");
        error.hidden = true;
        input.setAttribute("aria-describedby", error.id);
        input.addEventListener("keydown", e => {
            if (e.isComposing || !["Enter", "Escape"].includes(e.key)) return;
            e.preventDefault();
            e.stopPropagation();
            finish(e.key === "Enter", true);
        });
        input.addEventListener("input", () => {
            error.hidden = true;
            input.removeAttribute("aria-invalid");
            changed();
        });
        editor.append(input, button("✓", "Apply " + label, () => finish(true, true)),
            button("×", "Cancel " + label, () => finish(false, true)), error);
        draft = { key, input, initial, row, editor, error };
        row.querySelector(".recipe-edit-document-identity").append(editor);
        input.focus();
        input.select();
    }

    function mark(row, text, undo) {
        row.querySelector(".source-pending")?.remove();
        if (!text) return;
        const pending = element("div", "source-pending", text);
        pending.append(button("Undo", "Undo " + text, () => {
            notice();
            undo();
        }));
        row.querySelector(".recipe-edit-document-identity").append(pending);
    }

    const template = docList.querySelector('[data-document-input-id="recipeEditDocumentSourceUrl"]');
    const itemRow = template.cloneNode(true);
    itemRow.dataset.documentInputId = "recipeEditMenuItemUrl";
    delete itemRow.dataset.documentLinkId;
    delete itemRow.dataset.documentOpenSource;
    itemRow.querySelector("strong").textContent = "Menu Item URL";
    itemRow.querySelector("a").setAttribute("aria-label", "Open Menu Item URL");
    docList.querySelector('[data-document-input-id="recipeEditSourceMenuUrl"]').after(itemRow);

    function renderLink(key, [label, id]) {
        const row = docList.querySelector('[data-document-input-id="' + id + '"]');
        const value = read(key);
        const present = value && !invalidLink(value);
        row.hidden = false;
        row.classList.toggle("is-available", !!present);
        let trigger = row.querySelector(".source-edit");
        if (!trigger) {
            trigger = button("", "", () => edit(row, key, label, invalidLink(read(key)) ? "" : read(key)), "source-edit");
            row.querySelector("strong").append(trigger);
            const copy = button("", "Copy " + label, control => copyRecipeEditorDocumentValue(control), "source-copy");
            copy.innerHTML = recipeEditSvgIcon("copy");
            row.append(copy);
        }
        const copy = row.querySelector(".source-copy");
        copy.hidden = !present;
        copy.dataset.copyValue = present ? value : "";
        const title = (present ? "Edit " : "Add ") + label;
        trigger.title = title;
        trigger.setAttribute("aria-label", title);
        trigger.classList.toggle("source-pencil", !!present);
        if (present) trigger.innerHTML = pencil;
        else trigger.textContent = "+ Add";
        row.querySelector("[data-document-status]").hidden = !present;
        row.querySelector("[data-document-open]").hidden = !present;
        mark(row, key in edits ? "Link changed" : "", () => {
            setLink(key, key === "source_menu_url" && edits.association
                ? recipeRestaurantDisplaySource?.source_menu_url || "" : recipe[key] || "");
            refresh();
        });
    }

    function clearPreview() {
        if (preview) URL.revokeObjectURL(preview);
        preview = "";
        previewFile = null;
    }

    function replaceFile(available) {
        const input = element("input", "");
        input.type = "file";
        input.accept = ".pdf,application/pdf";
        input.onchange = async () => {
            const file = input.files[0];
            if (!file || busy() || reading) return;
            if (!/\.pdf$/i.test(file.name) || file.size > 10 * 1024 * 1024) {
                notice("Choose a PDF up to 10 MB.");
                return;
            }
            if (available && !confirm("Replace this recipe’s source PDF when you save? The current backup will be detached.")) return;
            const current = recipe;
            reading = true;
            notice("Checking the PDF…");
            try {
                if (await file.slice(0, 5).text() !== "%PDF-") throw new Error("Choose a valid PDF.");
                const data = await new Promise((resolve, reject) => {
                    const reader = new FileReader();
                    reader.onload = () => resolve(reader.result.split(",")[1]);
                    reader.onerror = () => reject(new Error("Could not read the selected file."));
                    reader.readAsDataURL(file);
                });
                if (recipe !== current) return;
                clearPreview();
                previewFile = file.slice(0, file.size, "application/pdf");
                preview = URL.createObjectURL(previewFile);
                edits.source = { name: file.name, replacement: data };
                notice();
                refresh();
            } catch (err) {
                if (current === recipe) notice(err.message);
            } finally {
                if (current === recipe) reading = false;
            }
        };
        input.click();
    }

    function queueGeneration(available) {
        if (available && !confirm("Regenerate the recipe PDF from your edits when you save? This will replace the current generated PDF.")) return;
        regenerate = true;
        refresh();
    }

    function showOptions(trigger, row, doc) {
        const wasOpen = menu?.trigger === trigger;
        closeMenu();
        if (wasOpen || !finish(true)) return;
        trigger = row.querySelector(".source-more");
        const box = element("div", "source-actions-list");
        const add = (text, action) => box.append(button(text, text + " · " + doc.label, () => {
            closeMenu(true);
            action();
        }));
        add("Rename", () => edit(row, doc.key, doc.label + " filename", filename(doc.key) || doc.filename));
        if (doc.key === "source") add("Replace PDF", () => replaceFile(true));
        else add("Regenerate PDF", () => queueGeneration(true));
        add("Remove", () => {
            if (!confirm("Remove " + doc.label + " from this recipe when you save? Stored copies will not be deleted.")) return;
            if (doc.key === "source") clearPreview();
            else regenerate = false;
            edits[doc.key] = { remove: true };
            refresh();
        });
        trigger.setAttribute("aria-expanded", "true");
        row.append(box);
        menu = { trigger, box };
        box.firstChild.focus();
    }

    function renderDocument(doc) {
        const key = doc.key;
        const row = docList.querySelector('[data-document-logical-kind="' + key + '"]');
        const change = edits[key];
        const replaced = key === "source" && preview;
        const generated = key === "generated" && regenerate;
        const available = !!(doc.available || replaced);
        const name = filename(key) || doc.filename;
        row.hidden = false;
        row.classList.toggle("is-available", available && !change?.remove);
        row.setAttribute("aria-label", doc.label + (replaced ? " · Pending replacement" : " · " + doc.availability));
        const open = row.querySelector("[data-document-open]");
        let actions = row.querySelector(".source-file-actions");
        if (!actions) {
            actions = element("div", "source-file-actions");
            row.append(actions);
            actions.append(open);
        }
        const status = row.querySelector("[data-document-status]");
        status.textContent = available ? name : "No PDF attached";
        status.title = replaced ? "Pending replacement" : doc.availability;
        row.querySelector("[data-document-cloud-status]").hidden = !doc.hasCloudBackup || !!replaced || !!change?.remove;
        open.hidden = !available || !(replaced || doc.openHref);
        open.href = open.dataset.recipePdfUrl = replaced || doc.openHref || "#";
        actions.hidden = !!change?.remove;
        actions.replaceChildren(open);
        if (available) {
            const href = replaced || doc.downloadHref;
            if (href) {
                const download = element("a", "source-download", "Download");
                download.href = href;
                download.download = name;
                download.target = "_blank";
                download.rel = "noopener noreferrer";
                download.setAttribute("aria-label", "Download " + doc.label);
                actions.append(download);
            }
            const more = button("⋯", "More actions for " + doc.label, trigger => showOptions(trigger, row, doc), "source-more");
            more.setAttribute("aria-expanded", "false");
            actions.append(more);
        } else if (!generated) {
            actions.append(key === "source" ? button("+ Add PDF", "Add Source PDF", () => replaceFile(false))
                : button("Generate PDF", "Generate recipe PDF", () => queueGeneration(false)));
        }
        const pending = change?.remove ? "Remove on save" : generated ? "Regenerate on save" :
            replaced ? "Replace on save" : change?.name ? "Renamed" : "";
        mark(row, pending, () => {
            delete edits[key];
            if (key === "source") clearPreview();
            else regenerate = false;
            refresh();
        });
    }

    const association = data => ({restaurant_id: data.restaurant_id || "", menu_id: data.menu_id || ""});
    function assign(option) {
        const selected = association(option);
        const original = option === recipe || (JSON.stringify(selected) === JSON.stringify(association(recipe))
            && (option.restaurant_id || !recipe.restaurant_name));
        const next = original ? recipe : option;
        if (original) delete edits.association;
        else edits.association = selected;
        notice();
        closePicker();
        setRecipeMenuRelationFields(next);
        const select = document.getElementById("recipeEditMenuSourceSelect");
        if (select) select.value = next.value || next.menu_source_value || "";
        recipeRestaurantDisplaySource = next.restaurant_id ? (recipeMenuSourceOptionByValue(select?.value) || next) : null;
        for (const [field, id] of Object.entries(RECIPE_EDIT_MENU_METADATA_INPUT_IDS)) {
            if (field.startsWith("restaurant_")) setValue(id, recipeMenuMetadataText(next[field]));
        }
        if (!("source_menu_url" in edits)) setValue("recipeEditSourceMenuUrl", next.source_menu_url || "");
        else setLink("source_menu_url", edits.source_menu_url);
        refresh();
    }

    function chooseRestaurant(trigger) {
        if (picker) return closePicker(true);
        if (!finish(true)) return;
        trigger = restaurant.querySelector(".source-assign");
        const box = element("div", "source-picker");
        const input = element("input", "");
        input.type = "search";
        input.placeholder = "Search restaurants or menus";
        input.setAttribute("aria-label", input.placeholder);
        const results = element("div", "source-results");
        const options = recipeEditMenuSourceOptions.filter(o => o.restaurant_id);
        const filter = () => {
            const query = input.value.trim().toLowerCase();
            results.replaceChildren();
            for (const option of options) {
                const label = option.restaurant_name || option.label || option.source_menu_url;
                const details = [option.restaurant_address, option.menu_title, option.source_menu_url]
                    .filter(value => value && !label.includes(value));
                if (![label, ...details].join(" ").toLowerCase().includes(query)) continue;
                const result = button(label, label, () => assign(option));
                if (details.length) result.append(element("small", "", details.join(" · ")));
                results.append(result);
            }
            if (!results.childElementCount) results.append(element("p", "", "No matching restaurants. Use Edit to create one."));
        };
        input.oninput = filter;
        input.onkeydown = event => {
            if (["Enter", "ArrowDown"].includes(event.key)) {
                event.preventDefault();
                results.querySelector("button")?.focus();
            }
        };
        box.append(input, button("×", "Close restaurant search", () => closePicker(true)), results);
        trigger.setAttribute("aria-expanded", "true");
        restaurant.querySelector(".source-restaurant-tools").after(box);
        picker = box;
        filter();
        input.focus();
    }

    function renderRestaurant() {
        let tools = restaurant.querySelector(".source-restaurant-tools");
        if (!tools) {
            tools = element("div", "source-restaurant-tools");
            restaurant.querySelector(".recipe-edit-restaurant-summary").after(tools);
        }
        const assigned = recipeEditInputValue("recipeEditRestaurantId") || recipeEditInputValue("recipeEditRestaurantName");
        const trigger = button(assigned ? "Change restaurant" : "+ Assign Restaurant",
            assigned ? "Change restaurant" : "Assign Restaurant", chooseRestaurant, "source-assign");
        trigger.setAttribute("aria-expanded", String(!!picker));
        tools.replaceChildren(trigger);
        if (assigned) tools.append(button("Remove", "Remove restaurant association", () => {
            if (finish(true) && confirm("Remove this restaurant from the recipe? The restaurant record will stay unchanged.")) assign({});
        }));
        if (edits.association) tools.append(element("span", "", "Pending"), button("Undo", "Undo restaurant change", () => {
            assign(recipe);
        }));
        globalThis.recipePreviewSources?.sync();
    }

    function render() {
        if (!recipe || !template) return;
        closeMenu();
        // Restaurant attribution already lives in the adjacent Restaurant Source card.
        const source = recipe.source_attribution;
        const web = read("document_source_url");
        attribution.hidden = !!recipeEditInputValue("recipeEditRestaurantName") || !source
            || (!source.name && (!web || invalidLink(web)));
        if (!attribution.hidden) {
            attribution.innerHTML = recipePreviewSourceHtml({source_attribution:{...source, url:invalidLink(web) ? '' : web}}, '');
        }
        const empty = docList.querySelector("[data-recipe-edit-document-empty]");
        if (empty) empty.hidden = true;
        Object.entries(links).forEach(([key, info]) => renderLink(key, info));
        recipeEditLogicalDocumentViewModels().forEach(renderDocument);
        renderRestaurant();
    }

    function beforeSave() {
        if (reading) {
            notice("Wait for the source PDF to finish loading.");
            return false;
        }
        if (!document.querySelector("[data-source-documents-edit-modal]")?.hidden && recipeSourceDocumentsSnapshot) {
            const error = recipeSourceDocumentsForm().querySelector("[data-source-documents-edit-error]");
            error.hidden = false;
            error.textContent = "Apply or cancel the source changes before saving the recipe.";
            return false;
        }
        closeMenu();
        closePicker();
        return finish(true);
    }

    function beforePdf(button) {
        const modalForm = button?.closest("[data-source-documents-edit-form]");
        if (modalForm) {
            if (!modalForm.querySelector("[data-source-documents-edit-save]").disabled) {
                const error = modalForm.querySelector("[data-source-documents-edit-error]");
                error.hidden = false;
                error.textContent = "Apply your link changes before regenerating the PDF.";
            } else {
                queueGeneration(recipeEditLogicalDocumentViewModel("generated")?.available);
                if (regenerate) closeRecipeSourceDocumentsModal({ force: true });
            }
            return false;
        }
        if (edits.generated?.remove || regenerate) {
            setRecipeEditStatus("Save or undo the pending PDF change in Source Information first.", true);
            return false;
        }
        return beforeSave();
    }

    // Other tabs can change during a save. Only reset the source patch in that
    // case, keeping those newer edits and never submitting an upload twice.
    function acceptSaved(data) {
        if (!data || (!Object.keys(edits).length && !regenerate)) return;
        load(data, false);
        updateRecipeEditorPdfControls(data, { useCurrentForMissing: false });
        render();
        rememberRecipeEditorFieldsAsSaved(form, ["source_edits", "regenerate_pdf", ...Object.keys(RECIPE_EDIT_PDF_INPUT_IDS)]);
    }

    function beforeModal(modalForm) {
        if (busy() || !beforeSave()) return false;
        if (edits.source || edits.generated || regenerate) {
            notice("Save or undo the pending PDF changes before opening Advanced Document Management.");
            return false;
        }
        const apply = modalForm.querySelector("[data-source-documents-edit-save]");
        apply.textContent = "Apply Changes";
        apply.title = "Apply to this draft, then use Save Recipe";
        return true;
    }

    function applyModal(modalForm, values) {
        for (const [key, value] of Object.entries(values)) {
            if (invalidLink(value)) {
                const error = modalForm.querySelector("[data-source-documents-edit-error]");
                error.hidden = false;
                error.textContent = links[key][0] + " must be a valid HTTP or HTTPS URL.";
                modalForm.querySelector('[data-source-documents-edit-field="' + key + '"]').focus();
                return false;
            }
        }
        const initial = JSON.parse(recipeSourceDocumentsSnapshot);
        for (const [key, value] of Object.entries(values)) {
            if (initial[key] !== value) setLink(key, value);
        }
        closeRecipeSourceDocumentsModal({force:true});
        notice("Links applied to this draft. Use Save Recipe to keep your changes.");
        refresh();
        return false;
    }

    function beforeRestaurant() {
        if (busy() || !beforeSave()) return false;
        if (edits.association || "source_menu_url" in edits || "menu_item_url" in edits) {
            notice("Save or undo your pending restaurant and menu changes before editing the shared record.");
            message.scrollIntoView({block:"center"});
            return false;
        }
        return true;
    }

    document.addEventListener("pointerdown", event => {
        if (menu && !menu.box.contains(event.target) && !menu.trigger.contains(event.target)) closeMenu();
        if (picker && !picker.contains(event.target) && !event.target.closest(".source-assign")) closePicker();
    });
    document.addEventListener("keydown", event => {
        if (event.key !== "Escape" || !(menu || picker)) return;
        event.preventDefault();
        event.stopPropagation();
        closeMenu(true);
        closePicker(true);
    }, true);
    function restaurantSnapshot() {
        const ids = [...Object.values(RECIPE_EDIT_MENU_RELATION_INPUT_IDS), "recipeEditMenuSourceSelect",
            "recipeEditSourceMenuUrl", "recipeEditMenuItemUrl", ...Object.entries(RECIPE_EDIT_MENU_METADATA_INPUT_IDS)
                .filter(([key]) => key.startsWith("restaurant_")).map(([, id]) => id)];
        return {record: recipeRestaurantDisplaySource, fields: ids.map(id => [id, recipeEditInputValue(id)])};
    }

    // Restaurant record saves are independent of the recipe draft. Cancel should
    // revert a pending assignment, but keep a shared restaurant the user saved.
    function restaurantSaved() {
        savedRestaurant = restaurantSnapshot();
        recipe = {...recipe, menu_source_value: recipeEditInputValue("recipeEditMenuSourceSelect"),
            source_menu_url:read("source_menu_url"), menu_item_url:read("menu_item_url")};
        for (const [field, id] of Object.entries(RECIPE_EDIT_MENU_METADATA_INPUT_IDS)) {
            if (field.startsWith("restaurant_")) recipe[field] = recipeEditInputValue(id);
        }
        for (const [field, id] of Object.entries(RECIPE_EDIT_MENU_RELATION_INPUT_IDS)) recipe[field] = recipeEditInputValue(id);
    }

    function checkpoint() {
        const initial = restaurantSnapshot();
        const saved = savedRestaurant;
        const url = read("document_source_url");
        const state = this.historyState();
        return () => {
            const current = savedRestaurant && savedRestaurant !== saved ? savedRestaurant : initial;
            for (const [id, value] of current.fields) setValue(id, value);
            setValue("recipeEditDocumentSourceUrl", url);
            this.restoreHistory({...state, restaurant:current.record});
            bindRecipeMenuMetadataUrlLinks();
        };
    }

    return {
        checkpoint, restaurantSaved,
        load, render, renderRestaurant, filename, beforeSave, beforePdf, acceptSaved, beforeModal, applyModal, beforeRestaurant,
        links, read, invalidLink, notice, beforeReport: () => finish(true),
        applyLink(key, value) {
            setLink(key, value);
            refresh();
        },
        hasDraft: () => !!draft && draft.input.value.trim() !== draft.initial,
        historyState: () => ({edits:{...edits},regenerate,previewFile,restaurant:recipeRestaurantDisplaySource}),
        restoreHistory(state) {
            clearPreview();
            edits = {...state.edits};
            regenerate = state.regenerate;
            previewFile = state.previewFile;
            if (previewFile) preview = URL.createObjectURL(previewFile);
            recipeRestaurantDisplaySource = state.restaurant;
            render();
        },
        payload: () => ({ source_edits: edits, ...(regenerate ? {regenerate_pdf: true} : {}) }),
        // The preview URL uniquely identifies this upload without copying megabytes on every keystroke.
        snapshotValue: (key, value) => key === "replacement" && value === edits.source?.replacement ? preview : value,
    };
})();
