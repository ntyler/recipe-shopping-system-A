// Keep the calendar independent of the editor. A dialog owns its requests and
// shares one name index and a small detail cache across all its recipe rows.
(function (global) {
    'use strict';
    const sessions = new WeakMap();
    const endpoint = '/api/meal-plan/recipes';
    async function recipes(signal, urls) {
        const response = await fetch(global.withCanonicalViewerUserId(endpoint), {
            signal, cache:'no-store',
            ...(urls ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({urls})} : {})
        });
        if (!response.ok || response.redirected) throw new Error('Unable to load recipes.');
        const data = await response.json();
        if (!Array.isArray(data.recipes)) throw new Error('Invalid recipe list.');
        return data.recipes;
    }
    function fill(option, recipe) {
        Object.assign(option.dataset, {
            recipeEditUrl:recipe.edit_url || '', recipeImageUrl:recipe.image_url || '',
            recipeImageAlt:recipe.image_alt || '', defaultServings:recipe.default_servings || 1,
            yieldServings:recipe.yield_servings || '', yieldLabel:recipe.yield_label || '',
            ingredientRequirements:JSON.stringify(recipe.ingredient_requirements || [])
        });
    }
    function status(row, message, retry) {
        row.message.textContent = message;
        row.retry.hidden = !retry;
        row.retry.onclick = retry || null;
    }
    function populate(session, row) {
        const {select, search} = row;
        const token = ++row.generation;
        const term = search.value.trim().toLowerCase();
        const matches = session.names.filter(item => item.name.toLowerCase().includes(term));
        const selected = select.selectedOptions[0];
        const keep = selected?.value;
        select.replaceChildren(select.options[0], ...(keep ? [selected] : []));
        if (!keep) select.value = '';
        // Options used by a saved plan must be available synchronously during restoration.
        const ready = new Set([keep]);
        function append(item, target) {
            if (ready.has(item.url)) return;
            const option = new Option(item.name, item.url);
            if (session.details.has(item.url)) fill(option, session.details.get(item.url));
            target.appendChild(option);
        }
        if (!term) session.details.forEach(item => {
            append(item,select);
            ready.add(item.url);
        });
        let cursor = 0;
        function batch() {
            if (token !== row.generation || session.signal.aborted || !select.isConnected) return;
            const limit = Math.min(cursor + 100, matches.length);
            const fragment = document.createDocumentFragment();
            while (cursor < limit) append(matches[cursor++], fragment);
            select.appendChild(fragment);
            if (cursor < matches.length) requestAnimationFrame(batch);
        }
        batch();
        if (!select.hasAttribute('data-loading-recipe')) {
            status(row, term || !matches.length ? matches.length + (matches.length === 1 ? ' recipe found' : ' recipes found') : '');
        }
    }
    function bind(dialog, root) {
        const session = sessions.get(dialog);
        if (!session) return;
        const select = root.querySelector('[name="recipe_url"]');
        const row = {select, generation:0, search:root.querySelector('[data-planner-search]'),
            message:root.querySelector('[data-planner-recipe-status]'), retry:root.querySelector('[data-planner-recipe-retry]')};
        session.rows.set(select,row);
        row.search.value = '';
        row.search.oninput = () => {if (session.names) populate(session,row);};
        delete select.dataset.loadingRecipe;
        if (session.names) populate(session,row);
        else {
            select.replaceChildren(select.options[0]);
            status(row,'Loading recipes…');
        }
    }
    function open(dialog) {
        if (!dialog.querySelector('[data-planner-search]')) return;
        sessions.get(dialog)?.controller.abort();
        const controller = new AbortController();
        const session = {controller, signal:controller.signal, rows:new WeakMap(), details:new Map(), requests:new Map()};
        sessions.set(dialog,session);
        dialog.addEventListener('close', () => {
            // Retrying a plan can reopen the same dialog before its old close event fires.
            if (dialog.open) return;
            controller.abort();
            if (sessions.get(dialog) === session) sessions.delete(dialog);
        },{signal:session.signal});
        bind(dialog,dialog);
        function index() {
            const rows = fn => dialog.querySelectorAll('[name="recipe_url"]').forEach(select => fn(session.rows.get(select)));
            rows(row => status(row,'Loading recipes…'));
            session.ready = recipes(session.signal).then(names => {
                if (session.signal.aborted) return;
                session.names = names;
                rows(row => populate(session,row));
                return true;
            }).catch(() => {
                if (!session.signal.aborted) rows(row => status(row,'Could not load recipes.',index));
                return false;
            });
        }
        index();
    }
    function needsDetails(select) {
        const dialog = select.closest('dialog');
        const session = sessions.get(dialog);
        const row = session?.rows.get(select);
        if (!row) return false;
        const option = select.selectedOptions[0], url = select.value;
        const token = row.pending = {};
        if (url && session.details.has(url)) fill(option,session.details.get(url));
        if (!url || option.dataset.defaultServings !== undefined) {
            delete select.dataset.loadingRecipe;
            status(row,'');
            return false;
        }
        select.dataset.loadingRecipe = '1';
        dialog.querySelector('[data-meal-batch-save]').disabled = true;
        status(row,'Loading recipe…');
        const current = () => !session.signal.aborted && token === row.pending && select.isConnected && select.value === url;
        if (!session.requests.has(url)) {
            session.requests.set(url,recipes(session.signal,[url]).finally(() => session.requests.delete(url)));
        }
        session.requests.get(url).then(([item]) => {
            if (!current()) return;
            if (!item) throw new Error('No recipe.');
            session.details.set(url,item);
            fill(option,item);
            global.syncMealPlannerServingsFromRecipe(select);
        }).catch(() => {
            if (current()) status(row,'Could not load this recipe.',() => needsDetails(select));
        });
        return true;
    }
    async function prepare(dialog,batches) {
        const session = sessions.get(dialog);
        if (!session) return;
        if (!await session.ready) throw new Error('Unable to load the recipe list. Please retry.');
        const urls = [...new Set(batches.map(item => item.recipe_url))];
        while (urls.length) {
            const rows = await recipes(session.signal,urls.splice(0,100));
            rows.forEach(item => session.details.set(item.url,item));
        }
        if (!session.signal.aborted) populate(session,session.rows.get(dialog.querySelector('#mealPlannerRecipe')));
    }
    global.PlannerRecipes = {open,bind,prepare,needsDetails,pending:dialog => !!dialog.querySelector('[data-loading-recipe]')};
})(window);
