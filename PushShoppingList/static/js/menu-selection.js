// Dish IDs belong to generation. Only the saved recipe's canonical URL is selectable here.
function menuRecipeSelection(root, moved) {
    "use strict";
    const scope = {menu_key:root.dataset.key};
    const viewer = document.body.dataset.viewerUserId || "";
    const cards = new Map();
    const membership = window.RecipeCollectionActions(root, "menu", (expired, urls) => {
        selection.status(expired);
        for (const url of urls || []) {
            const state = membership.status(url);
            if (state === null) selection.unavailable(url);
            for (const {card,row} of cards.get(url) || []) updateCard(card, row, state);
        }
    });
    const selection = window.RecipeCollectionSelection(root, membership, {
        select:root.querySelector(".menu-select"),
        review:document.querySelector("#menuCart .rl-review"),
        moved(recipes) {
            if (scope.menu_key.startsWith("book:")) moved?.(new Set(recipes.map(row => row.url)));
            membership.refresh();
            showRecipeQuantityUpdatedMessage("", "", "", "Recipes moved.");
        },
        // Resolve offscreen dishes only on explicit bulk selection. Never treat an
        // unverified menu link or an incomplete import as a selectable recipe.
        resolve:(rows, signal) => membership.eligibleRows(rows, scope, signal)
    });
    selection.enter({scope, viewer, id:root.dataset.bookId, name:root.dataset.bookName});

    function recipe(row) {
        return {url:row.recipe, name:row.name, saved_recipe:!!row.recipe};
    }
    function updateCard(card, row, state) {
        const badge = card.querySelector(".ml-inferred");
        if (badge) badge.hidden = !state?.ai_inferred;
        if (state) selection.add(card, row);
    }
    function add(card, dish, existing = false) {
        const row = recipe(dish);
        if (!existing) membership.addActions(card, row);
        if (!cards.has(row.url)) cards.set(row.url, []);
        cards.get(row.url).push({card,row});
        updateCard(card, row, membership.status(row.url));
    }
    function results(matches, visible) {
        selection.results(matches.map(recipe),visible.map(recipe));
    }
    return {add,results};
}

(() => {
    const root = document.querySelector("#menuDishes.menu-panel");
    if (!root) return;
    const selection = menuRecipeSelection(root);
    const rows = Array.from(root.querySelectorAll("[data-menu-membership]"), slot => {
        const row = {recipe:slot.dataset.menuMembership, name:slot.dataset.recipeName};
        selection.add(slot.closest("[data-menu-progress-card]"), row, true);
        return row;
    });
    selection.results(rows,rows);
})();
