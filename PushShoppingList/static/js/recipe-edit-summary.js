/* A projection of the canonical editor fields; saving still uses the original controls. */
function recipeEditCompactSummaryValues() {
    const read = id => String(document.getElementById(id)?.value || "").trim();
    const categories = collectRecipeEditorCategoryValues();
    const tags = [categories.meal_type, ...recipeEditCuisineTagValues(),
        ...recipeEditDietaryPreferenceValues(), categories.main_ingredient,
        categories.cooking_method, categories.occasion, ...recipeEditCustomCategoryValues()];
    const seen = new Set();
    return {
        title: read("recipeEditDisplayName"),
        description: read("recipeEditDescription"),
        servings: read("recipeEditServings").replace(/\s+servings?$/i, ""),
        scale: formatRecipeScaleMultiplierLabel(currentRecipeEditScaleMultiplier()),
        time: read("recipeEditTotalTime"),
        difficulty: read("recipeEditLevel"),
        tags: tags.filter(value => {
            const key = String(value || "").trim().toLowerCase();
            if (!key || seen.has(key)) return false;
            seen.add(key);
            return true;
        }),
    };
}

function openRecipeEditSummaryField(tab, fieldId) {
    if (tab === "recipeimage") return openRecipeEditCoverDialog();
    setRecipeEditActiveTab(tab);
    const field = document.getElementById(fieldId);
    if (field) {
        field.focus({ preventScroll: true });
        field.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    if (fieldId === "recipeEditCustomAdd") openRecipeEditMultiselect("custom");
}

function addRecipeEditSummaryNote() {
    setRecipeEditActiveTab("notes");
    const row = addRecipeReflectionNoteRow();
    const field = row?.querySelector('[data-field="text"]');
    field?.focus();
}

function syncRecipeEditCompactSummary() {
    const summary = document.getElementById("recipeEditCompactSummary");
    if (!summary) return;
    const values = recipeEditCompactSummaryValues();
    for (const key of ["title", "description", "servings", "scale", "time", "difficulty"]) {
        const target = summary.querySelector(`[data-summary-value="${key}"]`);
        const value = values[key] || (key === "title" ? "Untitled recipe"
            : key === "description" ? "Add a description" : "Not set");
        if (target.textContent !== value) target.textContent = value;
        target.title = value;
        target.classList.toggle("is-unspecified", !values[key]);
        const metric = target.closest(".recipe-edit-summary-metric");
        if (metric) {
            const label = { servings: "Servings", scale: "Scale", time: "Total time", difficulty: "Difficulty" }[key];
            metric.setAttribute("aria-label", `${label}: ${value}. Edit ${label.toLowerCase()}.`);
        }
    }
    const tags = summary.querySelector("[data-summary-tags]");
    const tagKey = JSON.stringify(values.tags);
    if (tags.dataset.values !== tagKey) {
        tags.dataset.values = tagKey;
        tags.setAttribute("aria-label", `Edit recipe tags${values.tags.length ? `: ${values.tags.join(", ")}` : ""}`);
        tags.replaceChildren(...values.tags.slice(0, 4).map(value => {
            const chip = document.createElement("span");
            chip.className = "recipe-edit-summary-chip";
            chip.textContent = value;
            return chip;
        }));
        if (values.tags.length > 4) {
            const more = document.createElement("span");
            more.className = "recipe-edit-summary-chip";
            more.textContent = `+${values.tags.length - 4}`;
            more.title = values.tags.slice(4).join(", ");
            tags.appendChild(more);
        }
    }
}

function positionRecipeSummaryEditor(panel, trigger) {
    const anchor = trigger.getBoundingClientRect();
    const header = trigger.closest(".recipe-edit-compact-summary, .recipe-preview-metrics").getBoundingClientRect();
    const viewport = window.visualViewport;
    const x = viewport?.offsetLeft || 0;
    const y = viewport?.offsetTop || 0;
    const width = Math.min(viewport?.width || window.innerWidth, document.documentElement.clientWidth);
    const height = viewport?.height || window.innerHeight;
    const gap = 8;
    panel.style.maxWidth = `${width - 2 * gap}px`;
    const below = y + height - anchor.bottom - 2 * gap;
    const above = anchor.top - y - 2 * gap;
    const flip = below < panel.scrollHeight + 2 && above > below;
    // Keep the editor usable even when a mobile keyboard shortens the viewport.
    const room = Math.min(height - 2 * gap, Math.max(180, flip ? above : below));
    panel.style.maxHeight = `${room}px`;
    const left = anchor.left + (anchor.width - panel.offsetWidth) / 2;
    const top = flip ? anchor.top - gap - panel.offsetHeight : anchor.bottom + gap;
    const right = Math.min(header.right, x + width - gap);
    panel.style.left = `${Math.max(x + gap, Math.min(left, right - panel.offsetWidth))}px`;
    panel.style.top = `${Math.max(y + gap, Math.min(top, y + height - gap - panel.offsetHeight))}px`;
}

function recipeSummaryInputError(input) {
    const value = input.value.trim();
    if (input.dataset.summaryInput === "recipeEditScaleMultiplier") {
        return validateRecipeEditScaleMultiplier(value) === null ? RECIPE_EDIT_SCALE_ERROR_MESSAGE : "";
    }
    if (input.dataset.summaryInput === "recipeEditServingsCount") {
        return !value || !input.validity.valid ? "Enter at least one serving." : "";
    }
    if (value && !Number.isFinite(parseRecipeEditDurationMinutes(value))) {
        return "Enter minutes or a duration such as 1 hr 15 min.";
    }
    return "";
}

function applyRecipeSummaryInput(input) {
    const error = recipeSummaryInputError(input);
    input.setAttribute("aria-invalid", String(Boolean(error)));
    if (error) return;
    const control = document.getElementById(input.dataset.summaryInput);
    const value = control.id.endsWith("Time") ? normalizeRecipeEditDurationValue(input.value) : input.value;
    if (control.value === value) return;
    control.value = value;
    control.dispatchEvent(new Event("input", {bubbles: true}));
}

function recipeSummaryEditorBody(key) {
    const done = '<button type="button" class="summary-done" data-summary-done>Done</button>';
    const input = (id, label, attributes = '') =>
        `<input data-summary-input="${id}" aria-label="${label}" autocomplete="off"
            aria-describedby="recipeSummaryError" ${attributes}>`;
    if (key === "servings") {
        return `<div class="summary-edit-row">
            <div class="summary-stepper">
                <button type="button" data-step="-1" aria-label="Decrease servings">−</button>
                ${input("recipeEditServingsCount", "Servings", 'type="number" min="1" step="any" inputmode="numeric"')}
                <button type="button" data-step="1" aria-label="Increase servings">+</button>
            </div>${done}</div>`;
    }
    if (key === "scale") {
        return `<div class="summary-presets">${[0.5, 1, 1.5, 2, 3].map(value =>
            `<button type="button" data-pick="${value}">${value}x</button>`).join("")}</div>
            <div class="summary-edit-row"><label>Custom ${input("recipeEditScaleMultiplier", "Custom scale", 'placeholder="1 or 1/2"')}</label>${done}</div>`;
    }
    if (key === "time") {
        return `<div class="summary-times">
            <label>Prep time ${input("recipeEditPrepTime", "Prep time")}</label>
            <label>Cook time ${input("recipeEditCookTime", "Cook time")}</label>
            <label>Inactive time ${input("recipeEditInactiveTime", "Inactive time")}</label>
            <label>Total time ${input("recipeEditTotalTime", "Total time")}</label>
            <div class="summary-edit-row">
                <div aria-live="polite"><span data-time-status></span><button type="button" data-recalculate hidden></button></div>
                ${done}
            </div></div>`;
    }
    return '<div class="summary-difficulties"></div>';
}

function openRecipeSummaryEditor(trigger, key, label, fieldId, onClose) {
    const field = document.getElementById(fieldId);
    const form = document.getElementById("recipeEditForm");
    if (!field || !form || form.dataset.saving === "true") return;
    const panel = document.createElement("div");
    panel.id = "recipeSummaryEditor";
    panel.className = "recipe-summary-editor";
    panel.dataset.metric = key;
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", `Edit ${label.toLowerCase()}`);
    panel.setAttribute("popover", "manual");
    panel.innerHTML = `
        <div class="summary-edit-row summary-edit-heading">
            <strong>${label}</strong>
            <button type="button" data-summary-cancel aria-label="Cancel edit" title="Cancel edit (Esc)">×</button>
        </div>
        ${recipeSummaryEditorBody(key)}
        <div id="recipeSummaryError" role="alert" hidden></div>`;

    if (key === "difficulty") {
        for (const option of field.options) {
            const choice = document.createElement("button");
            choice.type = "button";
            choice.dataset.pick = option.value;
            choice.textContent = option.text;
            choice.disabled = option.disabled;
            choice.setAttribute("aria-pressed", String(option.selected));
            panel.querySelector(".summary-difficulties").appendChild(choice);
        }
    }

    // The popover inputs have no form names. Valid edits go straight through the
    // original fields and their input handlers. Keep the old values only for cancel.
    const inputs = [...panel.querySelectorAll("[data-summary-input]")];
    const originals = new Map();
    for (const input of inputs) {
        const control = document.getElementById(input.dataset.summaryInput);
        originals.set(control, control.value);
        input.value = control.value;
    }
    if (key === "servings") {
        const servings = document.getElementById("recipeEditServings");
        originals.set(servings, servings.value);
    }
    const timeState = key === "time" && {...recipeEditTotalTimeCalculationStates.get(form)};
    const totalInput = panel.querySelector('[data-summary-input="recipeEditTotalTime"]');
    const error = panel.querySelector("#recipeSummaryError");
    const position = () => positionRecipeSummaryEditor(panel, trigger);

    function refresh() {
        if (key === "servings") {
            panel.querySelector("[data-step='-1']").disabled = Number(field.value) <= 1;
        } else if (key === "scale") {
            const scale = validateRecipeEditScaleMultiplier(inputs[0].value);
            for (const choice of panel.querySelectorAll("[data-pick]")) {
                choice.setAttribute("aria-pressed", String(scale === Number(choice.dataset.pick)));
            }
        } else if (key === "time") {
            if (document.activeElement !== totalInput && !totalInput.matches('[aria-invalid="true"]')) {
                totalInput.value = field.value;
            }
            const status = document.querySelector("[data-recipe-edit-total-time-status]");
            const calculated = calculateRecipeEditTimeBreakdownMinutes();
            if (calculated === null) syncRecipeEditTotalTimeStatus();
            const reset = panel.querySelector("[data-recalculate]");
            reset.hidden = calculated === null || !status.classList.contains("is-manual");
            reset.textContent = reset.hidden ? "" : `Use calculated (${formatRecipeEditDurationMinutes(calculated)})`;
            panel.querySelector("[data-time-status]").textContent = status.textContent;
        }
        const invalid = inputs.find(input => input.getAttribute("aria-invalid") === "true");
        error.textContent = invalid ? recipeSummaryInputError(invalid) : "";
        error.hidden = !invalid;
    }

    function undo() {
        if (![...originals].some(([control, value]) => control.value !== value)) return;
        for (const [control, value] of originals) control.value = value;
        if (key === "servings") syncRecipeEditServingsStepper();
        if (key === "time") {
            recipeEditTotalTimeCalculationStates.set(form, timeState);
            syncRecipeEditTotalTimeStatus();
            originals.forEach((_, control) => resizeRecipeEditContentSizedInput(control));
        }
        // Reapplying the original scale uses base quantities, never the preview.
        field.dispatchEvent(new Event(key === "scale" ? "input" : "change", {bubbles: true}));
    }

    const controller = new AbortController();
    const {signal} = controller;
    const observer = new ResizeObserver(position);
    function close(cancel = false, restoreFocus = true) {
        const invalid = panel.querySelector('[aria-invalid="true"]');
        if (!cancel && invalid) {
            invalid.focus({preventScroll: true});
            return false;
        }
        controller.abort();
        observer.disconnect();
        if (cancel) undo();
        panel.remove();
        if (!onClose && !cancel) globalThis.recipeEditHistory?.record();
        trigger.setAttribute("aria-expanded", "false");
        trigger.removeAttribute("aria-controls");
        if (restoreFocus) trigger.focus({preventScroll: true});
        onClose?.(cancel);
        return true;
    }

    panel.addEventListener("input", event => {
        event.stopPropagation();
        applyRecipeSummaryInput(event.target);
        refresh();
    });
    panel.addEventListener("change", event => event.stopPropagation());
    panel.addEventListener("click", event => {
        const button = event.target.closest("button");
        if (!button) return;
        if (button.hasAttribute("data-summary-cancel")) return close(true);
        if (button.hasAttribute("data-summary-done")) return close();
        if (button.hasAttribute("data-step")) {
            stepRecipeEditServings(Number(button.dataset.step), false);
            inputs[0].value = field.value;
            inputs[0].removeAttribute("aria-invalid");
            refresh();
            if (button.disabled) inputs[0].focus({preventScroll: true});
        } else if (button.hasAttribute("data-recalculate")) {
            totalInput.value = "";
            applyRecipeSummaryInput(totalInput);
            refresh();
            panel.querySelector("[data-summary-done]").focus({preventScroll: true});
        } else if (button.hasAttribute("data-pick")) {
            if (key === "scale") {
                inputs[0].value = button.dataset.pick;
                applyRecipeSummaryInput(inputs[0]);
            } else if (field.value !== button.dataset.pick) {
                field.value = button.dataset.pick;
                field.dispatchEvent(new Event("change", {bubbles: true}));
            }
            close();
        }
    });
    document.addEventListener("keydown", event => {
        if (event.isComposing) return;
        if (event.key === "Escape" || (event.key === "Enter" && inputs.includes(event.target))) {
            event.preventDefault();
            event.stopPropagation();
            close(event.key === "Escape");
        } else if (key === "difficulty" && ["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) {
            event.preventDefault();
            const choices = [...panel.querySelectorAll("[data-pick]:enabled")];
            const next = choices.indexOf(event.target) + (event.key === "ArrowUp" ? -1 : 1);
            const index = event.key === "Home" ? 0 : event.key === "End" ? choices.length - 1
                : (next + choices.length) % choices.length;
            choices[index].focus();
        }
    }, {signal});

    // Handle outside clicks before Save or a different editor can consume them.
    function outside(event) {
        if (panel.contains(event.target)) return;
        const sameTrigger = trigger.contains(event.target);
        if (sameTrigger && event.type === "focusin") return;
        if (!close(false, sameTrigger) || sameTrigger) {
            event.preventDefault();
            event.stopPropagation();
        }
    }
    document.addEventListener("click", outside, {capture: true, signal});
    document.addEventListener("focusin", outside, {capture: true, signal});
    document.addEventListener("submit", outside, {capture: true, signal});
    window.addEventListener("scroll", position, {capture: true, passive: true, signal});
    window.addEventListener("resize", position, {signal});
    window.visualViewport?.addEventListener("resize", position, {signal});
    window.visualViewport?.addEventListener("scroll", position, {signal});
    trigger.setAttribute("aria-expanded", "true");
    trigger.setAttribute("aria-controls", panel.id);
    trigger.after(panel);
    refresh();
    panel.showPopover?.();
    position();
    observer.observe(panel);
    observer.observe(trigger);
    const first = inputs[0] || panel.querySelector('[aria-pressed="true"]') || panel.querySelector("[data-pick]");
    first.focus({preventScroll: true});
    first.select?.();
}

function organizeRecipeEditCompactSummary() {
    if (!recipeEditorStandalonePageIsActive() || document.getElementById("recipeEditCompactSummary")) return;
    const workspace = document.querySelector(".recipe-edit-main-workspace");
    if (!workspace) return;
    const summary = document.createElement("section");
    summary.id = "recipeEditCompactSummary";
    summary.className = "recipe-edit-compact-summary";
    summary.setAttribute("aria-label", "Recipe summary");
    summary.innerHTML = `
        <div class="recipe-edit-summary-media">
            <button type="button" class="recipe-edit-summary-photo" data-recipe-edit-cover-view
                data-summary-cover-dialog aria-label="Edit recipe image" aria-haspopup="dialog" aria-controls="recipeEditCoverDialog">
                <img data-recipe-edit-cover-image alt="Recipe image" hidden>
                <span data-recipe-edit-cover-empty>Add recipe image</span>
            </button>
        </div>
        <div class="recipe-edit-summary-content">
            <h1 class="recipe-edit-summary-title"><button type="button" data-summary-tab="recipeinformation"
                data-summary-field="recipeEditDisplayName" data-summary-value="title">Recipe</button></h1>
            <div class="recipe-edit-summary-rating-row"><button type="button" class="recipe-edit-summary-note"
                data-summary-add-note><span aria-hidden="true">＋</span> Add Note</button></div>
            <div class="recipe-edit-summary-tags-row">
                <button type="button" class="recipe-edit-summary-tags" data-summary-tags data-summary-tab="recipeinformation"
                    data-summary-field="recipeEditCategoryMealType" aria-label="Edit recipe tags"></button>
                <button type="button" class="recipe-edit-summary-add-tags" data-summary-tab="recipeinformation"
                    data-summary-field="recipeEditCustomAdd">＋ Add Tags</button>
            </div>
            <button type="button" class="recipe-edit-summary-description" data-summary-value="description"
                data-summary-tab="recipeinformation" data-summary-field="recipeEditDescription"></button>
        </div>
        <div class="recipe-edit-summary-metrics"></div>`;
    const metrics = [
        ["servings", "Servings", "servings", "recipeEditServingsCount"],
        ["scale", "Scale", "scale", "recipeEditScaleMultiplier"],
        ["time", "Total Time", "inactive", "recipeEditTotalTime"],
        ["difficulty", "Difficulty", "difficulty", "recipeEditLevel"],
    ];
    metrics.forEach(([key, label, icon, field]) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "recipe-edit-summary-metric";
        button.dataset.summaryMetric = key;
        button.setAttribute("aria-haspopup", "dialog");
        button.setAttribute("aria-expanded", "false");
        button.addEventListener("click", () => openRecipeSummaryEditor(button, key, label, field));
        button.setAttribute("aria-label", `Edit ${label.toLowerCase()}`);
        button.innerHTML = `${recipeEditMetadataIcon(icon)}<span><strong data-summary-value="${key}"></strong><span>${label}</span></span>`;
        summary.querySelector(".recipe-edit-summary-metrics").appendChild(button);
    });
    const rating = document.getElementById("recipeEditRating")?.closest(".recipe-edit-rating-field");
    if (rating) summary.querySelector(".recipe-edit-summary-rating-row").prepend(rating);
    const favorite = document.getElementById("recipeEditFavoriteButton");
    if (favorite) summary.querySelector(".recipe-edit-summary-media").appendChild(favorite);
    const image = summary.querySelector("img");
    image.addEventListener("load", () => handleRecipeEditorCoverImageLoad(image));
    image.addEventListener("error", () => handleRecipeEditorCoverImageError(image));
    summary.addEventListener("click", event => {
        const target = event.target.closest("[data-summary-tab], [data-summary-add-note], [data-summary-cover-dialog]");
        if (target?.hasAttribute("data-summary-cover-dialog")) return openRecipeEditCoverDialog(target);
        if (target?.hasAttribute("data-summary-add-note")) addRecipeEditSummaryNote();
        else if (target) openRecipeEditSummaryField(target.dataset.summaryTab, target.dataset.summaryField);
    });
    workspace.prepend(summary);
    document.body.dataset.recipeEditCompact = "true";
    syncRecipeEditCompactSummary();
}
