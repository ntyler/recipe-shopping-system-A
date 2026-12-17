/* A local preview of possible writes. Never call an action or synchronize a form here. */
const recipeAiImpact = (() => {
    const saved = JSON.parse(document.getElementById("recipeAiImpactContext").textContent);
    const inferred = new Set(saved.inferred);
    function recordSaved(fields) {
        for (const key of fields || []) inferred.add(key);
        saved.missingYield = saved.missingYield.filter(key => !fields?.includes(key));
    }
    const labels = {
        servings: "Servings", level: "Difficulty", prep_time: "Prep time", cook_time: "Cook time",
        inactive_time: "Inactive time", total_time: "Total time", ingredients: "Ingredients",
        equipment: "Equipment", instructions: "Instructions", recipe_notes: "Recipe notes",
        description: "Description", steps: "Instruction details", nutrition: "Nutrition",
        categories: "Categories", recipe_amount: "Recipe amount", yield: "Yield",
    };
    const controls = {
        servings: "ServingsCount", level: "Level", total_time: "TotalTime", prep_time: "PrepTime",
        inactive_time: "InactiveTime", cook_time: "CookTime", description: "Description",
    };
    const kinds = {fill: "May fill", replace: "May replace", review: "Review first", preview: "Preview only"};
    const missing = value => saved.placeholders.includes(String(value ?? "").trim().toLowerCase().replace(/\s+/g, " "));

    // Save serialization normalizes units and writes bundle order. Read only
    // the ingredient identity and protection flags needed to predict scope.
    function ingredientInfo(row) {
        const read = field => recipeIngredientDirectField(row, field)?.value.trim();
        const options = recipeIngredientSubstitutionContainer(row)?.querySelectorAll("[data-substitution-option-row]");
        return {
            name: read("ingredient") || read("original_text"),
            ingredient_image_url: read("ingredient_image_url"),
            substitutions: options,
        };
    }

    function readDraft() {
        const recipe = {
            ingredients: recipeEditIngredientRows().map(ingredientInfo).filter(item => item.name),
            equipment: collectRecipeEquipmentRows(),
            instructions: collectRecipeInstructionRows(),
            recipe_notes: collectRecipeNoteSections(),
        };
        for (const [field, suffix] of Object.entries(controls)) {
            recipe[field] = document.getElementById("recipeEdit" + suffix)?.value;
        }
        recipe.servings = document.getElementById("recipeEditServings").value;
        return recipe;
    }

    function resolve(action) {
        const targets = [];
        const preview = recipeAiPreview();
        const previewOnly = action === "infer" && recipeInferPreviewEnabled();
        const add = (key, kind, label = labels[key]) => targets.push({key, kind: previewOnly ? "preview" : kind, label});
        const result = {targets, draft: true};
        if (action === "settings" || action === "report") return result;
        if (action === "description") {
            add("description", "review");
            return result;
        }
        if (action === "steps") {
            if (collectRecipeInstructionRows().length) add("steps", "review");
            else result.notice = "Add an instruction to analyze step details.";
            return result;
        }

        const recipe = readDraft();
        const overwrite = action === "recipe" || recipeInferOverwriteEnabled();
        const ingredientsOnly = action === "ingredients";
        result.draft = Boolean(preview) || action === "recipe" || recipeInferPreviewEnabled()
            || recipeAiRequiresDraft(recipe, {ingredientsOnly, overwriteAiFields: overwrite, readOnly: true});
        const choices = recipe.ingredients.some(item => item.substitutions?.length);
        const ingredients = () => {
            const standard = recipe.ingredients.some(item => !item.substitutions?.length);
            add("ingredients", standard ? "replace" : "fill", choices ? "Standard ingredients" : "Ingredients");
            result.choices = choices;
        };
        if (ingredientsOnly) {
            ingredients();
            return result;
        }

        const empty = key => {
            if (Array.isArray(recipe[key])) return !recipe[key].length;
            if (key === "servings" && !missing(recipeEditOriginalSnapshot?.scaling?.base_servings)) return false;
            if (key === "recipe_amount" || key === "yield") return saved.missingYield.includes(key);
            return missing(recipe[key]);
        };
        // The draft path only applies fields the editor supports. Illustrated
        // instructions and equipment (including pending images) are kept intact.
        const fields = ["servings", "level", "prep_time", "cook_time", "inactive_time", "total_time",
            "ingredients", "equipment", "instructions", "recipe_notes"];
        if (!result.draft || previewOnly) fields.push("recipe_amount", "yield");
        for (const key of fields) {
            if (result.draft && !previewOnly &&
                (recipeAiHasIllustratedSection(recipe, key) || preview?.hasPendingImage(key))) continue;
            const blank = empty(key);
            if (!blank && !(overwrite && inferred.has(key)) && !(action === "recipe" && key === "recipe_notes")) continue;
            if (key === "ingredients") ingredients();
            else add(key, blank ? "fill" : "replace");
        }
        if (saved.menuStub) result.notice = "This menu item may need a full recipe. Additional sections may change.";
        else if (!targets.length) result.notice = "No eligible recipe details detected in this draft.";
        // Only immediate inference runs these follow-ups, even if inference was skipped.
        if (!result.draft) {
            add("nutrition", collectRecipeNutritionRows().some(item => item.value) ? "replace" : "fill");
            add("categories", document.querySelector("[data-summary-tags]")?.children.length ? "replace" : "fill");
        }
        return result;
    }

    function highlight(scope) {
        const root = document.getElementById(recipeAiPreview() ? "recipePreviewPage" : "recipeEditForm");
        if (!root || !scope.targets.length) return () => {};
        const marked = new Set();
        function mark(node, target) {
            if (!node || node.closest("[hidden]")) return;
            // A shared tab may represent several fields. Prioritize replacement risk.
            if (node.dataset.aiImpact === "replace") return;
            node.dataset.aiImpact = target.kind;
            node.dataset.aiImpactTarget = target.key;
            marked.add(node);
        }
        const all = (selector, target) => root.querySelectorAll(selector).forEach(node => mark(node, target));
        const isPreview = root.id === "recipePreviewPage";

        function standardIngredients(target) {
            if (!isPreview) {
                all("#recipeEditIngredientsTitle, .recipe-choices-standard", target);
                for (const row of recipeEditIngredientRows()) {
                    const item = ingredientInfo(row);
                    if (item.name && !item.substitutions?.length) mark(row, target);
                }
                return;
            }
            all(".recipe-preview-ingredients h2", target);
            const model = integratedRecipePreview.model;
            const choices = new Set(model.ingredient_groups.filter(group => group.is_choice).map(group => group.requirement_id));
            const standard = line => !choices.has(model.ingredients[line.dataset.previewSourceIndex]?.requirement_id);
            for (const line of root.querySelectorAll(".recipe-preview-ingredients > ul > li")) {
                if (line.matches(".recipe-preview-total")) {
                    const sources = [...line.querySelectorAll("[data-preview-source-index]")];
                    if (sources.length && sources.every(standard)) mark(line.querySelector("summary"), target);
                    sources.filter(standard).forEach(source => mark(source, target));
                } else if (!line.matches(".recipe-preview-choice-group") && standard(line)) {
                    mark(line, target);
                }
            }
        }

        function stepDetails(target) {
            if (!isPreview) {
                all("#recipeEditInstructionsTitle, #recipeEditInstructions [data-instruction-row-number]", target);
                return;
            }
            all(".recipe-preview-instructions h2", target);
            const rows = document.querySelectorAll("#recipeEditInstructions .recipe-edit-instruction-row");
            for (const step of root.querySelectorAll(".recipe-preview-instructions ol > li")) {
                const meta = rows[step.dataset.quickIndex]?.recipeStepMetadata;
                if (!meta) {
                    mark(step.querySelector(".recipe-preview-step-number"), target);
                    continue;
                }
                for (const field of step.querySelectorAll("[data-step-field]")) {
                    const key = field.dataset.stepField;
                    const value = meta[{ingredient: "ingredients_used", equipment: "equipment_used"}[key] || key];
                    if (Array.isArray(value) ? !value.length : !value) mark(field, target);
                }
            }
        }

        for (const target of scope.targets) {
            const key = target.key;
            if (!isPreview) {
                const tab = {steps: "instructions", recipe_notes: "notes"}[key]
                    || (controls[key] || key === "categories" ? "recipeinformation" : key);
                all('[data-recipe-edit-tab="' + tab + '"][aria-selected="false"]', target);
            }
            if (key === "ingredients" && scope.choices) {
                standardIngredients(target);
            } else if (key === "steps") {
                stepDetails(target);
            } else if (isPreview) {
                const selectors = {
                    ingredients: ".recipe-preview-ingredients", instructions: ".recipe-preview-instructions",
                    equipment: ".recipe-preview-equipment", recipe_notes: "[data-preview-notes] > summary",
                    description: ".recipe-preview-description",
                };
                const node = root.querySelector(selectors[key] || '[data-preview-metric="' + key + '"]');
                // A recipe without a description has no paragraph in read mode.
                mark(node || (key === "description" ? root.querySelector(".recipe-preview-summary-text") : null), target);
            } else if (controls[key]) {
                const metric = {servings: "servings", total_time: "time", level: "difficulty"}[key];
                if (metric) all('[data-summary-metric="' + metric + '"]', target);
                if (key === "description") all('[data-summary-value="description"]', target);
                const id = "recipeEdit" + controls[key];
                mark(recipeEditFieldContainer(id) || document.getElementById(id), target);
            } else {
                const selector = {
                    ingredients: "#recipeEditPanelIngredients", equipment: "#recipeEditPanelEquipment",
                    instructions: "#recipeEditPanelInstructions", recipe_notes: ".recipe-edit-recipe-notes-section",
                    nutrition: "#recipeEditPanelNutrition", categories: "[data-summary-tags], .recipe-edit-categories-panel",
                }[key];
                if (selector) all(selector, target);
            }
        }

        return () => {
            for (const node of marked) {
                delete node.dataset.aiImpact;
                delete node.dataset.aiImpactTarget;
            }
        };
    }

    function describe(scope, list) {
        list.replaceChildren();
        list.hidden = !scope.targets.length && !scope.notice;
        if (list.hidden) return;
        const heading = document.createElement("strong");
        heading.textContent = "Potentially affected";
        list.append(heading);
        for (const [kind, label] of Object.entries(kinds)) {
            const items = scope.targets.filter(target => target.kind === kind);
            if (!items.length) continue;
            const group = document.createElement("div");
            group.dataset.aiImpactKind = kind;
            const key = document.createElement("b");
            key.textContent = label;
            group.append(key, " " + items.map(item => item.label).join(", "));
            list.append(group);
        }
        if (scope.notice) list.append(document.createTextNode(scope.notice));
    }
    return {resolve, highlight, describe, recordSaved};
})();
