// The full results form and filters navigate between documents. Transfer only
// recipe identities and labels, then consume the handoff so new tabs start empty.
(() => {
    "use strict";
    const root = document.getElementById("searchResultsPage");
    const session = root.dataset.searchSession;
    const viewer = document.body.dataset.viewerUserId || "";
    const storageKey = "aiPantry.searchSelection";
    const lifetime = 30 * 60 * 1000;
    const actionsURL = document.currentScript.dataset.actions;
    const scope = {search_session:session};
    const valid = row => typeof row?.url === "string" && row.url && typeof row.name === "string";
    const recipe = ({url,name}) => ({url,name,saved_recipe:true});
    let selection, membership, timer;

    function resume() {
        try {
            const saved = sessionStorage.getItem(storageKey);
            sessionStorage.removeItem(storageKey);
            if (!saved) return;
            const data = JSON.parse(saved);
            if (session && data.session === session && data.viewer === viewer && data.until > Date.now() &&
                Array.isArray(data.rows) && data.rows.every(valid)) return data.rows.map(recipe);
        } catch { /* An invalid or unavailable handoff must not prevent a fresh search. */ }
    }

    function suspend(rows) {
        if (viewer !== (document.body.dataset.viewerUserId || "")) return;
        try {
            sessionStorage.setItem(storageKey, JSON.stringify({
                viewer, session, until:Date.now()+lifetime, rows:rows.map(({url,name}) => ({url,name}))
            }));
        } catch { /* In-page selection still works when storage is unavailable. */ }
    }

    function activity(active) {
        clearTimeout(timer);
        if (active) timer = setTimeout(() => {
            if (window.RecipeSelection.overlayOpen()) return activity(true);
            selection.cancel();
        }, lifetime);
    }

    async function resolve(rows, signal, action) {
        if (action === "matches") {
            const response = await fetch(root.dataset.matchesUrl + location.search, {
                signal, cache:"no-store", headers:{"X-Search-Session":session}
            });
            if (response.status === 403) {
                selection.status(true);
                return;
            }
            if (!response.ok || response.redirected) throw Error("Could not load all matches. Try again.");
            const {recipes} = await response.json();
            if (!Array.isArray(recipes) || !recipes.every(valid))
                throw Error("Could not check every match. Try again.");
            rows = recipes.map(recipe);
        }
        return membership.eligibleRows(rows, scope, signal);
    }

    function reviewSelection(rows, shown, remove) {
        const {dialog, content, status, apply, append} = window.RecipeMembership.dialogFor(
            document.querySelector("#searchCart .rl-review"), "Selected recipes");
        apply.hidden = true;
        dialog.querySelector("footer [data-close]").textContent = "Done";
        const list = append(content, "ul", "", "search-selection-list");
        const count = () => {
            status.textContent = list.children.length ? list.children.length + " selected" : "No recipes selected.";
        };
        for (const row of rows) {
            const item = append(list, "li");
            const name = append(item, "span", row.name);
            if (membership.status(row.url) === null) append(name, "small", "Unavailable");
            else if (!shown.has(row.url)) append(name, "small", "Outside current results");
            const button = append(item, "button", "Remove");
            button.type = "button";
            button.setAttribute("aria-label", "Remove " + row.name + " from selection");
            button.onclick = () => {
                const next = item.nextElementSibling || item.previousElementSibling;
                remove(row);
                item.remove();
                count();
                (next?.querySelector("button") || dialog.querySelector("footer [data-close]")).focus({preventScroll:true});
            };
        }
        count();
        dialog.showModal();
    }

    function init() {
        const cards = new Map();
        const rows = [];
        for (const slot of root.querySelectorAll("[data-search-membership]")) {
            const row = recipe({url:slot.dataset.searchMembership, name:slot.dataset.recipeName});
            if (!cards.has(row.url)) cards.set(row.url, []);
            cards.get(row.url).push({card:slot.closest(".global-search-recipe"),row});
            rows.push(row);
        }
        membership = window.RecipeCollectionActions(root, "search", (expired, urls) => {
            selection.status(expired);
            for (const url of urls || []) {
                const state = membership.status(url);
                if (state === null) selection.unavailable(url);
                if (state) for (const {card,row} of cards.get(url) || []) selection.add(card,row);
            }
        }, scope);
        selection = window.RecipeCollectionSelection(root, membership, {
            select:root.querySelector(".search-select"), review:document.querySelector("#searchCart .rl-review"),
            links:"a.global-search-result-row", outsideLabel:" outside current results",
            suspend, onChange:activity, resolve, reviewSelection,
            moved() {
                membership.refresh();
                showRecipeQuantityUpdatedMessage("", "", "", "Recipes moved.");
            }
        });
        selection.enter({viewer,scope});
        selection.results(rows,rows);
    }

    function start() {
        const rows = resume();
        const template = document.getElementById("searchActionTemplate");
        if (template && !rows) return;
        const ready = () => {
            if (!selection) init();
            if (rows) selection.restore(rows);
        };
        if (window.RecipeMembership) return ready();
        // Empty and non-recipe results normally do not load the cart or planner.
        const script = document.createElement("script");
        script.src = actionsURL;
        script.onload = () => {
            template.replaceWith(template.content);
            ready();
        };
        script.onerror = () => {
            suspend(rows);
            const alert = document.createElement("p");
            alert.setAttribute("role","alert");
            alert.textContent = "Could not load your selected recipes. Reload to retry.";
            root.prepend(alert);
        };
        document.head.append(script);
    }
    start();
    window.addEventListener("pageshow", event => { if (event.persisted) start(); });
})();
