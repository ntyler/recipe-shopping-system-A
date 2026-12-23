// Shared by the app shell and the standalone personal food rules editor.
function splitFoodRestrictionTerms(value) {
    const seen = new Set();

    return String(value || "")
        .split(/[,;\n]+/)
        .map(term => term.trim().toLowerCase().replace(/\s+/g, " "))
        .filter(term => {
            if (!term || seen.has(term)) {
                return false;
            }

            seen.add(term);
            return true;
        });
}

function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = String(value || "");
    return div.innerHTML;
}

function escapeAttribute(value) {
    return escapeHtml(value).replace(/"/g, "&quot;");
}

function recipeEditListboxOptions(menu) {
    return menu ? [...menu.querySelectorAll('[role="option"]:not([disabled])')] : [];
}

function clearRecipeEditListboxActiveOption(menu) {
    if (!menu) {
        return;
    }
    recipeEditListboxOptions(menu).forEach(option => option.classList.remove("is-active"));
    menu.dataset.activeIndex = "-1";
    menu.recipeEditAnchorButton?.removeAttribute("aria-activedescendant");
}

function setRecipeEditListboxActiveOption(menu, index) {
    const options = recipeEditListboxOptions(menu);
    if (!menu || !options.length) {
        clearRecipeEditListboxActiveOption(menu);
        return;
    }

    const nextIndex = Math.max(0, Math.min(Number(index) || 0, options.length - 1));
    options.forEach((option, optionIndex) => option.classList.toggle("is-active", optionIndex === nextIndex));
    menu.dataset.activeIndex = String(nextIndex);
    const activeOption = options[nextIndex];
    const input = menu.recipeEditAnchorButton;
    if (input) {
        input.setAttribute("aria-activedescendant", activeOption.id);
    }
    if (menu.classList.contains("recipe-edit-floating-menu")) {
        activeOption.scrollIntoView({ block: "nearest" });
    }
}
