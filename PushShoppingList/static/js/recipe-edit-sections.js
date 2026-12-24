/* Standalone editor sections reuse the existing controls and their listeners. */
function revealRecipeEditControlPanel(control) {
    if (!recipeEditorStandalonePageIsActive()) return;
    const panel = control?.closest?.("[data-recipe-edit-tab-panel]");
    if (panel) setRecipeEditActiveTab(panel.dataset.recipeEditTabPanel);
}

function initRecipeEditAiTools() {
    const preview = document.querySelector(".recipe-edit-header-actions .recipe-edit-preview-button");
    const assistant = document.querySelector(".recipe-edit-ai-assistant-card");
    if (!preview || !assistant) return;

    // Build the tools with the standalone editor so cached page templates work too.
    if (!document.querySelector("#recipeEditAiToolsButton")) {
        const tools = [
            ["infer", "sparkles", "Infer Missing Details"],
            ["recipe", "pot", "Regenerate Recipe"],
            ["ingredients", "basket", "Regenerate Ingredients"],
            ["description", "document", "Regenerate Description"],
            ["steps", "sparkles", "Auto-Fill Step Details"],
            ["recheck", "shield-check", "Recheck Food Rules"],
            ["analyze", "sparkles", "Analyze Food Rules with AI"],
            ["refresh_rules", "sparkles", "Reassess Food Rules with AI"],
            ["alternatives", "sparkles", "Suggest Ingredient Alternatives"],
            ["food_report", "chart", "Food Rules Analysis Report"],
            ["food_settings", "settings", "Food Rules AI Settings"],
            ["report", "chart", "AI Quality Report"],
            ["settings", "settings", "Advanced AI Settings"],
        ];
        preview.setAttribute("aria-label", "Preview Recipe");
        preview.insertAdjacentHTML("beforebegin", `
            <div class="recipe-edit-section-menu-wrap recipe-edit-ai-tools">
                <button type="button" id="recipeEditAiToolsButton"
                        aria-label="AI Tools" title="AI Tools" aria-haspopup="menu"
                        aria-controls="recipeAiToolActions" aria-expanded="false">
                    ${recipeEditSvgIcon("sparkles")}
                    <span class="recipe-preview-action-label">AI Tools</span>
                    ${recipeEditSvgIcon("chevron-down")}
                </button>
                <div id="recipeEditAiToolsMenu" class="recipe-edit-row-menu recipe-edit-section-menu" hidden>
                    <div id="recipeAiToolActions" role="menu" aria-labelledby="recipeEditAiToolsButton"
                         aria-describedby="recipeAiHelpHint">
                        ${tools.map(([action, icon, label]) => `
                            ${action === "recheck" ? '<div role="presentation" class="recipe-ai-section">Food Rules</div>' : ''}
                            ${action === "report" ? '<div role="separator"></div>' : ''}
                            <button type="button" role="menuitem" tabindex="-1" data-ai-tool="${action}">
                                ${recipeEditSvgIcon(icon)}
                                <span${action === "description" ? " data-recipe-description-ai-label" : ""}>${label}</span>
                            </button>
                        `).join("")}
                    </div>
                    <div role="group" aria-label="AI tool help">
                        ${tools.map(([action, , label]) => `
                            ${action === "recheck" ? '<div class="recipe-ai-section" aria-hidden="true"></div>' : ''}
                            ${action === "report" ? '<div class="recipe-ai-divider"></div>' : ''}
                            <button type="button" tabindex="-1" data-ai-help="${action}" data-label="${label}"
                                    aria-label="About ${label}" aria-controls="recipeAiToolHelp"
                                    aria-haspopup="dialog" aria-expanded="false">
                                ${recipeEditSvgIcon("info")}
                            </button>
                        `).join("")}
                    </div>
                    <span hidden id="recipeAiHelpHint">Press Right Arrow for help with the selected tool.</span>
                </div>
            </div>`);
    }
    const trigger = document.querySelector("#recipeEditAiToolsButton");
    globalThis.recipeEditHistory?.attach(trigger.closest('.recipe-edit-ai-tools'));
    const menu = document.querySelector("#recipeEditAiToolsMenu");
    const help = initRecipeAiToolHelp(menu);

    const items = () => Array.from(menu.querySelectorAll('[role="menuitem"]:enabled'));
    const show = (event, last = false) => {
        help.syncLabels();
        if (menu.hidden) toggleRecipeEditSectionMenu(trigger, event);
        const options = items();
        options[last ? options.length - 1 : 0]?.focus();
    };
    const close = () => {
        closeRecipeEditRowMenus();
        trigger.focus({ preventScroll: true });
    };
    trigger.addEventListener("click", event => menu.hidden ? show(event) : close());
    trigger.addEventListener("keydown", event => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") show(event, event.key === "ArrowUp");
    });
    menu.addEventListener("keydown", event => {
        if (help.handleKey(event)) return;
        // The floating menu is portaled to the body. Resume tab order at its trigger.
        if (event.key === "Tab" || event.key === "Escape") {
            if (event.key === "Escape") event.preventDefault();
            event.stopPropagation();
            close();
            return;
        }
        const options = items();
        const index = options.indexOf(document.activeElement);
        const next = {
            ArrowDown: (index + 1) % options.length,
            ArrowUp: (index + options.length - 1) % options.length,
            Home: 0,
            End: options.length - 1,
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        options[next]?.focus();
    });
    menu.addEventListener("click", event => {
        const item = event.target.closest("[data-ai-tool]");
        if (!item || item.disabled) return;
        close();
        const action = item.dataset.aiTool;
        const previewTools = recipeAiPreview();
        if (previewTools && !previewTools.ready()) return;
        if (["recheck", "alternatives", "analyze", "refresh_rules", "food_report", "food_settings"].includes(action)) {
            return reviewRecipeFoodRules(action);
        }
        if (action === "settings") {
            if (previewTools) return previewTools.settings();
            setRecipeEditActiveTab("recipeinformation");
            assistant.open = true;
            assistant.querySelector(".recipe-edit-ai-advanced").open = true;
            const firstSetting = assistant.querySelector(".recipe-edit-ai-overwrite-toggle input");
            requestAnimationFrame(() => {
                firstSetting.focus({ preventScroll: true });
                firstSetting.scrollIntoView({ block: "center", behavior: "instant" });
            });
        } else if (action === "steps") {
            import('./recipe-step-analysis.js').then(tool => tool.openStepAnalysis());
        } else if (action === "report") {
            openRecipeEditAiAnalysis(document.getElementById("recipeEditAiAnalysisButton"), trigger);
        } else if (action === "description") {
            regenerateRecipeDescription(trigger);
        } else if (action === "infer") {
            inferMissingRecipeDetails(item);
        } else if (action === "recipe") {
            rerunRecipePredictionFromMenu(item);
        } else if (action === "ingredients") {
            regenerateRecipeIngredientsSection(item);
        }
    });
}

function organizeRecipeEditCompactSections() {
    if (!recipeEditorStandalonePageIsActive()
        || document.body.dataset.recipeEditCompactSectionsOrganized === "1") return false;

    const tabsRoot = document.querySelector("[data-recipe-edit-tabs]");
    const tabList = tabsRoot?.querySelector('[role="tablist"]');
    const panelsRoot = tabsRoot?.querySelector(".recipe-edit-tab-panels");
    if (!tabsRoot || !tabList || !panelsRoot) return false;

    const definitions = [
        ["recipeinformation", "RecipeInformation", "Recipe Information"],
        ["cookbookassignment", "CookbookAssignment", "Cookbook Assignment"],
        ["sourceinformation", "SourceInformation", "Source Information"],
    ];
    const sections = {};
    definitions.forEach(([key, suffix, title]) => {
        const button = document.createElement("button");
        button.type = "button";
        button.id = `recipeEditTab${suffix}`;
        button.className = "recipe-edit-tab";
        button.setAttribute("role", "tab");
        button.setAttribute("aria-selected", "false");
        button.setAttribute("aria-controls", `recipeEditPanel${suffix}`);
        button.tabIndex = -1;
        button.dataset.recipeEditTab = key;
        button.textContent = title;
        tabList.appendChild(button);

        const panel = document.createElement("section");
        panel.id = `recipeEditPanel${suffix}`;
        panel.className = "recipe-edit-section recipe-edit-secondary-panel";
        panel.setAttribute("role", "tabpanel");
        panel.setAttribute("aria-labelledby", button.id);
        panel.dataset.recipeEditTabPanel = key;
        panel.hidden = true;
        const heading = document.createElement("h2");
        heading.className = "recipe-edit-secondary-panel-title";
        heading.textContent = title;
        const body = document.createElement("div");
        body.className = "recipe-edit-secondary-panel-body";
        panel.append(heading, body);
        panelsRoot.appendChild(panel);
        sections[key] = body;
    });

    const move = (target, selector) => {
        const element = document.querySelector(selector);
        if (element) target.appendChild(element);
        return element;
    };

    // The canonical information panel keeps all detailed fields, including
    // classification and hidden source metadata used by existing save flows.
    move(sections.recipeinformation, ".recipe-edit-info-panel:not(.recipe-edit-categories-panel)");
    [
        ".recipe-edit-ai-assistant-card",
        ".recipe-edit-health-card",
        ".recipe-edit-confidence-card",
    ].forEach(selector => {
        const card = move(sections.recipeinformation, selector);
        card?.classList.remove("recipe-edit-sticky-action-footer");
    });

    const assignment = document.createElement("div");
    assignment.className = "recipe-edit-grid recipe-edit-compact-assignment-grid";
    sections.cookbookassignment.appendChild(assignment);
    move(assignment, "#recipeEditCookbookField");
    move(assignment, "#recipeEditCategoryMenuSectionField");
    const priceField = recipeEditFieldContainer("recipeEditMenuPrice");
    if (priceField) assignment.appendChild(priceField);

    // Preserve the canonical image inputs inside the recipe form. The cover
    // dialog will move the desktop card out of this storage when initialized.
    const coverControls = document.createElement("div");
    coverControls.id = "recipeEditCoverControls";
    coverControls.hidden = true;
    tabsRoot.appendChild(coverControls);
    move(coverControls, ".recipe-edit-image-card");
    move(coverControls, "[data-recipe-edit-mobile-image-slot]");
    document.querySelector(".recipe-edit-ingredient-gallery-card")?.remove();

    [".recipe-edit-source-documents-card", ".recipe-edit-restaurant-card"].forEach(selector => {
        const card = move(sections.sourceinformation, selector);
        if (card?.tagName === "DETAILS") card.open = true;
    });

    const sidebar = document.querySelector(".recipe-edit-context-sidebar");
    if (sidebar) {
        // Source/restaurant dialogs live alongside the old sidebar cards.
        // Keep their original nodes outside tab panels so opening a dialog is
        // never blocked by a hidden ancestor when another tab is active.
        Array.from(sidebar.children).forEach(child => {
            if (child.matches('[role="dialog"], [class*="modal"], [class*="backdrop"]')) {
                tabsRoot.appendChild(child);
            } else {
                sections.recipeinformation.appendChild(child);
            }
        });
        sidebar.hidden = true;
    }
    document.body.dataset.recipeEditCompactSectionsOrganized = "1";
    initRecipeEditAiTools();
    initRecipeEditTabs();
    return true;
}
