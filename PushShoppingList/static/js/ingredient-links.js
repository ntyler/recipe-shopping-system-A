// Resolve only visible ingredient references, in batches. Names remain usable while loading.
(() => {
    'use strict';
    const csrf = document.currentScript.dataset.csrf;
    const endpoint = '/api/master-data/ingredients/links';
    const esc = text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;')
        .replaceAll('>','&gt;').replaceAll('"','&quot;');
    const valid = id => /^\d+$/.test(id) && Number.isSafeInteger(+id) && +id > 0;
    const selector = '[data-im-name]';
    const cache = new Map(), waiting = new Map(), pending = new Set();
    let scheduled = false;
    function url(id) {
        return valid(id) ? masterDataViewerUrl('/admin/master-data/ingredients', {edit_ingredient_id:id}) : '';
    }
    function markup(label, item = {}, mode = 'name') {
        const name = item.ingredient || (!item.extra_number && item.display_name) || item.name || label;
        const ids = Array.isArray(item.master_ids) && item.master_ids.length
            ? item.master_ids : [item.ingredient_id || item.master_ingredient_id].filter(Boolean);
        const images = mode==='image' ? ` data-im-images="${esc(JSON.stringify(item.recipe_images || []))}"` : '';
        return `<span data-im-name="${esc(name)}" data-im-ids="${esc(ids.join(','))}" data-im-mode="${mode}"${images}>${mode==='name'?esc(label):''}</span>`;
    }
    async function post(body, signal) {
        const response = await fetch(endpoint, {method:'POST', cache:'no-store', signal,
            headers:{'Content-Type':'application/json','X-CSRF-Token':csrf}, body:JSON.stringify(body)});
        if (!response.ok) throw new Error(response.status===409 ? 'Already linked. Close to refresh.' : 'Could not load this ingredient. Try again.');
        return response.json();
    }
    function anchor(record, label) {
        const a = document.createElement('a');
        a.href = url(record.id);
        a.className = 'im-link';
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.title = 'Open master ingredient';
        const subject = label && label!=='Open master ingredient' ? label : record.name;
        a.setAttribute('aria-label', 'Open master ingredient for '+subject+' (new tab)');
        a.textContent = label;
        a.addEventListener('click', event => event.stopPropagation());
        return a;
    }
    function button(label, action) {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = label;
        b.addEventListener('click', event => {event.stopPropagation(); action();});
        return b;
    }
    function picker(name, matches) {
        const dialog = document.createElement('dialog');
        dialog.className = 'im-picker';
        const choosing = matches.length > 0;
        const title = choosing ? 'Choose a master ingredient' : 'Link to master ingredient';
        dialog.setAttribute('aria-label', title);
        dialog.innerHTML = '<h3></h3><strong></strong><div class="im-results"></div><p role="status"></p>';
        dialog.querySelector('h3').textContent = title;
        dialog.querySelector('strong').textContent = name;
        const results = dialog.querySelector('.im-results');
        const status = dialog.querySelector('[role=status]');
        const cancel = button('Cancel', () => dialog.close());
        dialog.append(cancel);
        let timer, request, saving = false;
        dialog.addEventListener('cancel', e => { if (saving) e.preventDefault(); });
        dialog.addEventListener('close', () => {
            clearTimeout(timer);
            request?.abort();
            dialog.remove();
        });
        if (choosing) {
            for (const record of matches) results.append(anchor(record, record.name));
        } else {
            const search = document.createElement('input');
            search.type = 'search';
            search.placeholder = 'Search master ingredients';
            search.setAttribute('aria-label', search.placeholder);
            search.maxLength = 250;
            search.value = name;
            const create = button('Create new ingredient', () => choose(null));
            const confirm = button('Confirm link', save);
            confirm.hidden = true;
            let selection;
            function choose(target) {
                selection = target;
                confirm.hidden = false;
                confirm.textContent = target ? 'Confirm link' : 'Confirm creation';
                status.textContent = target
                    ? `Link unassigned “${name}” labels in this workspace to “${target.name}”? Recipes and quantities stay unchanged.`
                    : `Create “${name}” in Master Data Management? Recipes and quantities stay unchanged.`;
                confirm.focus();
            }
            async function save() {
                if (saving) return;
                saving = true;
                request?.abort();
                clearTimeout(timer);
                for (const control of dialog.querySelectorAll('button,input')) control.disabled = true;
                try {
                    await post({action:selection?'link':'create',name,ingredient_id:selection?.ingredient_id,confirm:true});
                    dialog.close();
                    refresh();
                } catch (error) {
                    status.textContent = error.message;
                    refresh();
                } finally {
                    saving = false;
                    for (const control of dialog.querySelectorAll('button,input')) control.disabled = false;
                }
            }
            async function lookup() {
                const current = request = new AbortController();
                try {
                    const params = new URLSearchParams({search:search.value.trim(),limit:12});
                    const response = await fetch('/api/master-data/ingredients/options?'+params,{signal:current.signal});
                    if (!response.ok) throw new Error();
                    const data = await response.json();
                    if (current.signal.aborted) return;
                    status.textContent = data.ingredients.length ? '' : 'No matching master ingredients.';
                    create.hidden = false;
                    for (const record of data.ingredients) results.append(button(record.name, () => choose(record)));
                } catch {
                    if (!current.signal.aborted) status.textContent = 'Search unavailable. Try again.';
                }
            }
            function queueSearch() {
                clearTimeout(timer);
                request?.abort();
                results.replaceChildren();
                create.hidden = confirm.hidden = true;
                status.textContent = 'Searching…';
                timer = setTimeout(lookup, 180);
            }
            search.addEventListener('input', queueSearch);
            results.before(search);
            results.after(create);
            cancel.before(confirm);
            queueSearch();
        }
        document.body.append(dialog);
        dialog.showModal();
    }

    function renderImage(node, master) {
        const urls = [...new Set([master?.thumb_url, master?.image_url, ...JSON.parse(node.dataset.imImages)])]
            .filter(url => typeof url==='string' && /^(?:\/(?![\/\\])|https:\/\/)/i.test(url));
        node.replaceChildren();
        if (!urls.length) return;
        const img = new Image();
        img.alt = '';
        img.hidden = true;
        img.decoding = 'async';
        img.referrerPolicy = 'no-referrer';
        img.onload = () => { img.hidden = false; };
        img.onerror = () => {
            if (img.isConnected && urls.length) img.src = urls.shift();
            else img.remove();
        };
        node.append(img);
        img.src = urls.shift();
    }
    function render(node, {matches, stale, image}) {
        if (!node.isConnected) return;
        const {imName:name, imMode:mode='name'} = node.dataset;
        if (mode==='image') return renderImage(node, stale ? null : image || (matches.length===1 ? matches[0] : null));
        const label = mode==='name' ? node.textContent : mode==='action' ? 'Open master ingredient' : '';
        let control;
        if (mode==='link') {
            if (!matches.length && !stale) {
                control = button('Link to master ingredient', () => picker(name, []));
                control.className = 'im-assign';
            }
        } else if (matches.length === 1 && !stale) {
            // A returning user may still have keyboard focus on this link.
            if (node.firstElementChild?.getAttribute('href')===url(matches[0].id)) return;
            control = anchor(matches[0], label);
        } else if (matches.length) {
            control = button(label, () => picker(name, matches));
            control.className = 'im-link';
            control.title = 'Choose a master ingredient';
            control.setAttribute('aria-label', control.title+' for '+name);
            control.setAttribute('aria-haspopup','dialog');
        }
        node.replaceChildren(control || (mode==='name' ? label : ''));
    }
    async function flush() {
        scheduled = false;
        const batch = [];
        let size = 0;
        for (const [key, entry] of waiting) {
            if (pending.has(key)) continue;
            if (batch.length >= 100 || (size += entry.ids.length)>500) break;
            batch.push([key,entry]);
            pending.add(key);
        }
        if (!batch.length) return;
        try {
            const {results} = await post({action:'resolve', items:batch.map(([, {name,ids,image}])=>({name,ids,image}))});
            batch.forEach(([key, entry], i) => {
                if (entry !== waiting.get(key)) return;
                if (cache.size >= 1000) cache.delete(cache.keys().next().value);
                cache.set(key, results[i]);
                entry.nodes.forEach(node => render(node, results[i]));
            });
        } catch {
            // A failed lookup must not interrupt shopping or turn an unknown into a create action.
            for (const [key,entry] of batch) {
                if (entry.image && waiting.get(key)===entry) {
                    for (const node of entry.nodes) if (node.isConnected) renderImage(node, null);
                }
            }
        } finally {
            for (const [key,entry] of batch) {
                pending.delete(key);
                if (waiting.get(key)===entry) waiting.delete(key);
            }
            if (waiting.size) schedule();
        }
    }
    function schedule() {
        if (!scheduled) {
            scheduled = true;
            requestAnimationFrame(flush);
        }
    }
    function resolve(node) {
        const name = node.dataset.imName.trim();
        const ids = node.dataset.imIds ? node.dataset.imIds.split(',') : [];
        const image = node.dataset.imMode==='image';
        if (!name || name.length>250 || ids.length>500 || !ids.every(valid)) {
            if (image) renderImage(node, null);
            return;
        }
        const key = JSON.stringify([name,ids,image]);
        if (cache.has(key)) return render(node, cache.get(key));
        if (!waiting.has(key)) waiting.set(key, {name,ids,image,nodes:new Set()});
        waiting.get(key).nodes.add(node);
        schedule();
    }
    const visible = new IntersectionObserver(entries => {
        for (const {target,isIntersecting} of entries) if (isIntersecting) {
            visible.unobserve(target);
            resolve(target);
        }
    }, {rootMargin:'180px'});
    function scan(root) {
        if (root.matches(selector)) visible.observe(root);
        if (root.childElementCount) root.querySelectorAll(selector).forEach(node => visible.observe(node));
    }
    function refresh() {
        cache.clear();
        waiting.clear();
        scan(document.body);
    }
    window.addEventListener('pageshow', event => { if (event.persisted) refresh(); });
    async function details(items, signal) {
        const {results} = await post({action:'resolve', details:true, items}, signal);
        return results.map(({matches, stale}) => !stale && matches.length === 1 ? matches[0] : null);
    }
    window.IngredientLinks = {markup, url, refresh, details};
    scan(document.body);
    new MutationObserver(changes => {
        for (const change of changes) {
            for (const node of change.addedNodes) {
                if (node.nodeType===1 && node.isConnected && !node.matches('.im-link,.im-assign')) scan(node);
            }
            for (const node of change.removedNodes) {
                if (node.nodeType!==1 || node.isConnected) continue;
                if (node.matches(selector)) visible.unobserve(node);
                if (node.childElementCount) node.querySelectorAll(selector).forEach(ref=>visible.unobserve(ref));
            }
        }
    }).observe(document.body, {subtree:true,childList:true});
})();
