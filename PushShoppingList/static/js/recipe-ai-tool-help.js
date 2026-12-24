/* Read-only help for the shared editor and recipe preview toolbar. */
function recipeAiToolExplanation(action, scope) {
    const preview = Boolean(recipeAiPreview());
    const save = preview ? "Save Changes" : "Save Recipe";
    const usage = "May use your AI allowance";
    const draft = "Updates draft";
    const immediate = "Saves immediately";
    const noUsage = "No AI usage";
    const overwriteAiFields = recipeInferOverwriteEnabled();
    const previewOnly = recipeInferPreviewEnabled();

    switch (action) {
    case "infer": {
        const summary = "Checks for missing recipe details.";
        const overwrite = overwriteAiFields
            ? "Overwrite is on. Previously inferred values can also change."
            : "Keeps existing values in those fields.";
        if (previewOnly) return {
            impact: "Preview only", summary, usage,
            detail: "Shows a summary without applying or saving changes. " + (overwriteAiFields
                ? "Overwrite is on, so the preview includes previously inferred fields."
                : "Only missing fields are considered."),
        };
        if (scope.draft) return {
            impact: draft, summary, usage,
            detail: overwrite + " Review before choosing " + save + ".",
        };
        return {
            impact: immediate, summary, usage,
            detail: overwrite + " Also requests new nutrition estimates and categories.",
        };
    }
    case "recipe":
        return {
            impact: draft, usage,
            summary: "Fills missing details and can replace recipe notes and previously inferred fields, even with Overwrite off.",
            detail: "Asks for confirmation first. Review the draft before choosing " + save + ".",
        };
    case "ingredients": {
        const inDraft = scope.draft;
        return {
            impact: inDraft ? draft : immediate, usage,
            summary: "Rebuilds the ingredient list, including quantities and units, after you confirm.",
            detail: inDraft
                ? "Review the draft before choosing " + save + "."
                : "Replaces the current rows and saves the result without a separate review.",
        };
    }
    case "description":
        return {
            impact: "Review first", usage,
            summary: "Proposes a new description based on this recipe. You can compare it with the current text.",
            detail: "Only the description changes if you accept. Choose " + save + " to keep it.",
        };
    case "steps":
        return {
            impact: "Review first", usage: "Checking just times and temperatures uses no AI. Other checks may use your AI allowance.",
            summary: "Suggests sections, times, temperatures and links to ingredients and equipment.",
            detail: "Fills gaps by default. Review before applying. Instruction text stays intact.",
        };
    case "recheck":
        return {
            impact: "Read only", usage: "No new AI usage",
            summary: "Check ingredients and alternatives against your selected profiles.",
            detail: "Uses local rules and existing evidence. See Food Review under Ingredients.",
        };
    case "analyze":
        return {
            impact: "Review first", usage,
            summary: "Check ingredient composition and eligible rules with AI.",
            detail: "Reuses current assessments. You confirm before sending new checks. Custom terms require permission.",
        };
    case "refresh_rules":
        return {
            impact: "Review first", usage: "Uses your AI allowance",
            summary: "Run fresh AI checks even when saved results exist.",
            detail: "Asks for confirmation. Your recipe and verified decisions stay intact.",
        };
    case "food_report":
        return {
            impact: "Read only", usage: "No new AI usage",
            summary: "See local results, AI coverage and evidence for every ingredient and rule.",
            detail: "Includes alternatives and checks that need verification.",
        };
    case "food_settings":
        return {
            impact: "Settings only", usage: "No new AI usage",
            summary: "Manage automatic checks, data sharing and daily limits.",
            detail: "Opening settings makes no changes.",
        };
    case "alternatives":
        return {
            impact: "Review first", usage,
            summary: "Find potential ingredient replacements based on your active food rules.",
            detail: "Suggestions require your approval and may use your AI allowance. Choose a flagged ingredient before requesting AI suggestions.",
        };
    case "report":
        return {
            impact: "Read only", usage: noUsage,
            summary: "Checks the saved recipe for missing details, confidence scores and potential issues.",
            detail: "Opening the report leaves your recipe unchanged. Applying fixes is a separate action.",
        };
    case "settings":
        return {
            impact: "Settings only", usage: noUsage,
            summary: "Choose whether to overwrite previously inferred fields or preview missing details without applying them.",
            detail: "Overwrite is " + (overwriteAiFields ? "on" : "off") + ". Preview Only is "
                + (previewOnly ? "on" : "off") + ". Opening settings leaves the recipe unchanged.",
        };
    }
}

function positionRecipeAiToolHelp(panel, menu, anchor) {
    const margin = 8;
    const view = window.visualViewport;
    const left = (view?.offsetLeft || 0) + margin;
    const top = (view?.offsetTop || 0) + margin;
    const width = (view?.width || document.documentElement.clientWidth) - 2 * margin;
    const height = (view?.height || window.innerHeight) - 2 * margin;
    const bounds = menu.getBoundingClientRect();
    const row = anchor.getBoundingClientRect();
    panel.style.maxWidth = Math.min(width, bounds.width) + "px";
    panel.style.maxHeight = height + "px";
    const box = panel.getBoundingClientRect();
    let x = bounds.right + margin;
    let y = row.top;
    if (panel.classList.contains("is-inspecting")) {
        // Dock the compact control just below the sticky toolbar. The original
        // menu keeps its dimensions and scroll position while it's tucked away.
        panel.style.left = Math.round(Math.max(left, Math.min(bounds.left, left + width - box.width))) + "px";
        panel.style.top = Math.round(Math.max(top, Math.min(bounds.top, top + height - box.height))) + "px";
        return;
    }
    if (x + box.width > left + width) x = bounds.left - margin - box.width;
    if (x < left) {
        // On narrow screens keep the selected control available for a second tap.
        x = Math.max(left, Math.min(bounds.left, left + width - box.width));
        if (bounds.bottom + margin + box.height <= top + height) y = bounds.bottom + margin;
        else if (bounds.top - margin - box.height >= top) y = bounds.top - margin - box.height;
        else y = row.bottom + margin + box.height <= top + height
            ? row.bottom + margin : row.top - margin - box.height;
    }
    panel.style.left = Math.round(x) + "px";
    panel.style.top = Math.round(Math.max(top, Math.min(y, top + height - box.height))) + "px";
}

function initRecipeAiToolHelp(menu) {
    const buttons = [...menu.querySelectorAll("[data-ai-help]")];
    const actionFor = button => menu.querySelector('[data-ai-tool="' + button.dataset.aiHelp + '"]');
    const panel = document.createElement("div");
    panel.id = "recipeAiToolHelp";
    panel.hidden = true;
    panel.innerHTML = `
        <div class="ai-help-heading">
            <strong id="recipeAiHelpTitle"></strong>
            <button type="button" aria-label="Close help">${recipeEditSvgIcon("x")}</button>
        </div>
        <div id="recipeAiHelpBody">
            <span class="ai-help-impact"></span>
            <p class="ai-help-summary"></p>
            <p class="ai-help-detail"></p>
            <div class="ai-help-targets" hidden></div>
            <div class="ai-help-usage"></div>
        </div>
        <button type="button" class="ai-inspect" hidden>View highlights</button>`;
    const backdrop = document.createElement("div");
    backdrop.className = "recipe-ai-help-backdrop";
    backdrop.hidden = true;
    document.body.append(backdrop, panel);
    const close = panel.querySelector("button");
    const title = panel.querySelector("strong");
    const impact = panel.querySelector(".ai-help-impact");
    const summary = panel.querySelector(".ai-help-summary");
    const detail = panel.querySelector(".ai-help-detail");
    const usage = panel.querySelector(".ai-help-usage");
    const targets = panel.querySelector(".ai-help-targets");
    const toggle = panel.querySelector(".ai-inspect");
    const hint = document.getElementById("recipeAiHelpHint");
    const navigationHint = hint.textContent;
    let anchor, pinned, timer, frame, restoring, clearImpact, activeAction;
    const observer = new MutationObserver(() => dismiss());

    function guardRecipe(event) {
        if (panel.contains(event.target)) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.type === "click") dismiss(true);
    }

    function inspectionMode(active) {
        menu.inert = active;
        menu.classList.toggle("is-inspecting", active);
        panel.classList.toggle("is-inspecting", active);
        toggle.textContent = active ? "Back to help" : "View highlights";
        // Let native swipe/wheel gestures reach the actual recipe scroll area.
        // A tap outside still dismisses help without activating recipe controls.
        backdrop.hidden = active || panel.hidden;
        for (const type of ["pointerdown", "click"]) {
            if (active) document.addEventListener(type, guardRecipe, true);
            else document.removeEventListener(type, guardRecipe, true);
        }
    }
    toggle.addEventListener("click", () => {
        inspectionMode(!panel.classList.contains("is-inspecting"));
        panel.scrollTop = 0;
        positionRecipeAiToolHelp(panel, menu, anchor);
    });

    function inspect(action) {
        const scope = recipeAiImpact.resolve(action);
        clearImpact = recipeAiImpact.highlight(scope);
        recipeAiImpact.describe(scope, targets);
        // A projection refresh replaces the card contents. Discard the old
        // highlights even when an unrelated control initiated that refresh.
        const root = document.querySelector(recipeAiPreview() ? "#recipePreviewPage .recipe-preview-card" : ".recipe-edit-tab-panels");
        if (root) observer.observe(root, {childList: true, subtree: true});
        return scope;
    }

    function syncLabels() {
        for (const button of buttons) {
            const label = actionFor(button).querySelector("span:not([aria-hidden])")?.textContent;
            if (label && label !== "Generating...") {
                button.dataset.label = label;
                button.setAttribute("aria-label", "About " + label);
            }
        }
    }

    function dismiss(restore = false) {
        clearTimeout(timer);
        cancelAnimationFrame(frame);
        observer.disconnect();
        clearImpact?.();
        clearImpact = null;
        if (activeAction) {
            activeAction.removeAttribute("aria-describedby");
            hint.textContent = navigationHint;
            activeAction = null;
        }
        if (!anchor) return;
        const previous = anchor;
        anchor = null;
        pinned = false;
        previous.removeAttribute("aria-describedby");
        previous.setAttribute("aria-expanded", "false");
        panel.hidden = true;
        backdrop.hidden = true;
        if (menu.inert) inspectionMode(false);
        if (restore) {
            restoring = true;
            previous.focus({preventScroll: true});
            restoring = false;
        }
    }
    menu.onPickerClose = () => dismiss();

    function reposition() {
        if (!anchor) return;
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => {
            if (menu.hidden || !menu.isConnected) return dismiss();
            const bounds = menu.getBoundingClientRect();
            const row = anchor.getBoundingClientRect();
            if (row.bottom <= bounds.top || row.top >= bounds.bottom) return dismiss();
            positionRecipeAiToolHelp(panel, menu, anchor);
        });
    }

    function show(button, pin = false) {
        if (menu.hidden) return;
        dismiss();
        const action = button.dataset.aiHelp;
        const scope = inspect(action);
        const info = recipeAiToolExplanation(action, scope);
        toggle.hidden = !pin || !scope.targets.length;
        anchor = button;
        pinned = pin;
        title.textContent = button.dataset.label;
        impact.textContent = info.impact;
        impact.classList.toggle("is-warning", info.impact === "Saves immediately");
        summary.textContent = info.summary;
        detail.textContent = info.detail;
        usage.textContent = info.usage;
        panel.setAttribute("role", pin ? "dialog" : "tooltip");
        close.hidden = !pin;
        if (pin) {
            panel.setAttribute("aria-labelledby", title.id);
            panel.setAttribute("aria-describedby", "recipeAiHelpBody");
            button.setAttribute("aria-expanded", "true");
        } else {
            panel.removeAttribute("aria-labelledby");
            panel.removeAttribute("aria-describedby");
            button.setAttribute("aria-describedby", panel.id);
        }
        panel.hidden = false;
        backdrop.hidden = !pin;
        panel.scrollTop = 0;
        positionRecipeAiToolHelp(panel, menu, button);
        if (pin) close.focus({preventScroll: true});
    }

    function leave() {
        clearTimeout(timer);
        if (!pinned && anchor && !anchor.matches(":focus-visible")) {
            timer = setTimeout(() => dismiss(), 280);
        }
    }
    for (const item of menu.querySelectorAll("[data-ai-tool]")) {
        const highlight = () => {
            if (menu.hidden || pinned || item.disabled) return;
            dismiss();
            inspect(item.dataset.aiTool);
            activeAction = item;
            hint.textContent = [navigationHint, ...Array.from(targets.childNodes, node => node.textContent)].join(". ");
            item.setAttribute("aria-describedby", hint.id);
        };
        item.addEventListener("focus", () => {
            if (item.matches(":focus-visible")) highlight();
        });
        item.addEventListener("pointerenter", event => {
            if (event.pointerType !== "mouse" || pinned) return;
            clearTimeout(timer);
            // Let the pointer cross the row on its way to a left-hand tooltip.
            if (anchor) timer = setTimeout(highlight, 280);
            else highlight();
        });
        item.addEventListener("pointerleave", () => {
            if (activeAction === item) dismiss();
            else leave();
        });
        item.addEventListener("blur", () => {
            if (activeAction === item) dismiss();
        });
    }
    for (const button of buttons) {
        button.addEventListener("pointerenter", event => {
            if (event.pointerType !== "mouse" || pinned) return;
            clearTimeout(timer);
            if (anchor !== button) timer = setTimeout(() => show(button), 300);
        });
        button.addEventListener("pointerleave", leave);
        button.addEventListener("focus", () => {
            if (!restoring && button.matches(":focus-visible")) show(button);
        });
        button.addEventListener("blur", () => {
            if (button === anchor && !pinned) dismiss();
        });
        button.addEventListener("click", event => {
            event.stopPropagation();
            if (anchor === button && pinned) dismiss(true);
            else show(button, true);
        });
    }
    backdrop.addEventListener("click", event => {
        event.stopPropagation();
        dismiss(true);
    });
    panel.addEventListener("pointerenter", () => clearTimeout(timer));
    panel.addEventListener("pointerleave", leave);
    panel.addEventListener("click", event => event.stopPropagation());
    close.addEventListener("click", () => dismiss(true));
    panel.addEventListener("keydown", event => {
        if (event.key === "Tab") {
            if (!toggle.hidden && (event.shiftKey ? event.target === toggle : event.target === close)) return;
            event.preventDefault();
            dismiss(true);
        }
    });
    document.addEventListener("keydown", event => {
        if (event.key !== "Escape" || !anchor) return;
        event.stopPropagation();
        event.preventDefault();
        dismiss(pinned);
    }, true);
    document.addEventListener("scroll", reposition, true);
    window.addEventListener("resize", reposition);
    window.visualViewport?.addEventListener("resize", reposition);
    window.visualViewport?.addEventListener("scroll", reposition);

    function handleKey(event) {
        const current = event.target;
        const index = buttons.indexOf(current);
        const key = event.key;
        let next;
        if (index < 0) {
            if (key === "ArrowRight" || (key === "Tab" && !event.shiftKey)) {
                next = buttons.find(button => button.dataset.aiHelp === current.dataset.aiTool);
            }
        } else if (key === "ArrowLeft" || (key === "Tab" && event.shiftKey)) {
            next = actionFor(current);
            if (next.disabled) next = menu.querySelector("[data-ai-tool]:enabled");
        } else if (key === "ArrowUp" || key === "ArrowDown") {
            next = buttons[(index + (key === "ArrowUp" ? -1 : 1) + buttons.length) % buttons.length];
        } else if (key === "Home" || key === "End") {
            next = buttons[key === "Home" ? 0 : buttons.length - 1];
        }
        if (!next) return false;
        event.preventDefault();
        next.focus();
        return true;
    }
    return {handleKey, syncLabels};
}
