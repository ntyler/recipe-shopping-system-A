// Grid, list and restaurant menu share one selection for the open cookbook.
function cookbookRecipeSelection(detail, membership, destinations, moved) {
    "use strict";
    const page = detail.closest("#cookbooksPage");
    const menu = detail.querySelector(".cb-menu");
    const selection = window.RecipeCollectionSelection(detail, membership, {
        page, destinations, moved, links:"a[data-recipe-url]",
        select:detail.querySelector(".cb-select"), review:page.querySelector("#cookbookCart .rl-review")
    });
    let matches = [], visible = [], loading = false;
    const rows = new WeakMap();
    function view() {
        if (menu.hidden) return selection.results(matches, visible, loading);
        const dishes = selector => Array.from(menu.querySelectorAll(selector), card => rows.get(card));
        const match = "[data-selectable-url]:not([hidden])";
        selection.results(dishes(match), dishes("details[open] " + match), loading);
    }
    return {
        ...selection, view,
        add(card, row) {
            rows.set(card, row);
            selection.add(card, row);
        },
        enter(book) {
            matches = visible = [];
            loading = false;
            selection.enter(book && {id:book.id, name:book.name, scope:{cookbook_id:book.id}});
        },
        results(rows, pageRows, partial) {
            matches = rows;
            visible = pageRows;
            loading = partial;
            view();
        }
    };
}
