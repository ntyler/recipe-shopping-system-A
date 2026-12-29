/* One recommendation session per open reader. No food or library data goes into the printable model. */
function createRelatedRecipes(state, root, make, signal) {
    const tabNames = ['Similar Recipes', 'Pairs Well With', 'Same Restaurant'];
    const labels = {ingredients:'Ingredients', main:'Main ingredient', cuisine:'Cuisine', course:'Course',
        method:'Cooking method', tags:'Custom tags', diet:'Dietary preferences', time:'Time'};
    const flags = {
        confirmed_conflict:'Confirmed conflict', possible_conflict:'Possible conflict',
        insufficient_information:'Insufficient information', preference_unverified:'Unverified preference',
        preference_not_met:'Preference not met', no_evident_conflict:'No evident conflict',
        unavailable:'Review unavailable',
    };
    const button = (label, cls) => {
        const node = make('button',cls,label);
        node.type = 'button';
        return node;
    };
    const heading = make('div','recipe-preview-section-heading');
    const title = make('h2');
    title.innerHTML = recipePreviewIcon('servings') + 'Related Recipes';
    const all = button('View All');
    all.hidden = true;
    all.setAttribute('aria-controls','related-results');
    heading.append(title,all);
    const bar = make('div','related-tabs');
    bar.setAttribute('role','tablist');
    bar.setAttribute('aria-label','Related recipes');
    const panel = make('div','related-panel');
    panel.id = 'related-results';
    panel.setAttribute('role','tabpanel');
    const status = make('span','related-status');
    status.setAttribute('role','status');
    root.append(heading,bar,status,panel);
    let active = 0, expanded = false, section = '', data, signature;
    let request, render, observer, visible = false;
    const reviews = new Map();
    const favorites = new Map();

    const tabs = tabNames.map((name,index) => {
        const node = button(name);
        node.id = 'related-tab-' + index;
        node.setAttribute('role','tab');
        node.setAttribute('aria-controls',panel.id);
        node.onclick = () => {
            if (index === active) return;
            active = index;
            expanded = false;
            draw();
        };
        node.onkeydown = event => {
            const next = {ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:2}[event.key];
            if (next === undefined) return;
            event.preventDefault();
            const target = tabs[(next+tabs.length)%tabs.length];
            target.click();
            target.focus({preventScroll:true});
        };
        bar.append(node);
        return node;
    });
    all.onclick = () => {
        expanded = !expanded;
        draw();
    };

    function href(row, hash = 'recipe-preview') {
        const url = new URL('/recipe/edit',location.origin);
        url.searchParams.set('viewer_user_id',document.body.dataset.viewerUserId);
        url.searchParams.set('url',row.url);
        url.hash = hash;
        return url.href;
    }

    function actions(row, index) {
        const holder = make('div','reading-photo-actions');
        const heart = button('','recipe-favorite-button');
        heart.innerHTML = recipePreviewIcon('heart');
        Object.assign(heart.dataset,{recipeFavorite:'',collectionFavorite:'',recipeUrl:row.url,recipeName:row.title});
        setRecipeFavoriteButtonState(heart,favorites.get(row.url) ?? row.favorite);
        heart.onclick = event => toggleRecipeFavorite(heart,event);
        const trigger = button('');
        trigger.setAttribute('aria-label','More actions for ' + row.title);
        trigger.innerHTML = recipePreviewIcon('more');
        trigger.setAttribute('aria-expanded','false');
        trigger.setAttribute('aria-haspopup','menu');
        const menu = make('div','related-menu');
        menu.popover = 'auto';
        menu.id = 'related-menu-' + index;
        menu.setAttribute('role','menu');
        menu.setAttribute('aria-label',row.title);
        trigger.setAttribute('aria-controls',menu.id);
        trigger.popoverTargetElement = menu;
        for (const [label,icon] of [['Open recipe','servings'],['Open in new tab','external'],['Open in editor','note']]) {
            const link = make('a');
            link.href = href(row,icon === 'note' ? 'recipe-editor' : 'recipe-preview');
            link.setAttribute('role','menuitem');
            link.tabIndex = -1;
            link.innerHTML = recipePreviewIcon(icon);
            link.append(label);
            if (icon === 'external') {
                link.target = '_blank';
                link.rel = 'noopener';
            }
            menu.append(link);
        }
        const {close} = bindReadingMenu(trigger,menu,render.signal);
        menu.onclick = close;
        holder.append(heart, trigger, menu);
        return holder;
    }

    function explain(row) {
        const details = make('details','related-explanation');
        details.append(make('summary','','Why this match?'));
        const list = make('dl');
        for (const [key, label] of Object.entries(labels)) {
            const reason = row.missing.includes(key) ? 'Missing information' :
                row.shared[key]?.join(', ') || 'Different';
            const field = make('dt','',label);
            field.append(make('small','',reason));
            list.append(field,make('dd','',row.points[key] + ' / ' + data.weights[key]));
        }
        list.append(make('dt','','Total'),make('dd','',row.score + ' / 100'));
        details.append(list,make('small','','Shared ingredients are weighted. Pantry staples count less. Missing details earn no points.'));
        return details;
    }

    function card(row,index) {
        const entry = make('article','related-card');
        const link = make('a','related-link');
        link.href = href(row);
        const photo = make('span','reading-thumb');
        photo.innerHTML = recipePreviewIcon('image');
        if (row.image && (/^\/(?!\/)/.test(row.image) || recipePreviewWebUrl(row.image))) {
            const img = make('img');
            img.alt = '';
            img.loading = 'lazy';
            img.onerror = () => img.remove();
            img.src = row.image;
            photo.append(img);
        }
        link.append(photo,make('strong','',row.title));
        const info = make('div','related-body');
        const meta = make('div','related-meta');
        const rating = Number(row.rating) || 0;
        const stars = make('span','related-stars');
        stars.setAttribute('role','img');
        stars.setAttribute('aria-label',rating + ' out of 5 stars');
        stars.append(make('span','','★'.repeat(rating)), '☆'.repeat(5-rating));
        meta.append(stars);
        if (row.time) {
            const time = make('span','',row.time);
            time.insertAdjacentHTML('afterbegin',recipePreviewIcon('clock'));
            meta.append(time);
        }
        info.append(meta);
        if (active === 0 && row.points) {
            const score = make('strong','related-score',row.score + '% · ' + row.band + ' match');
            const reasons = ['main','cuisine','method','course','tags','diet','ingredients']
                .filter(k => row.points[k]).flatMap(k => row.shared[k] || []).slice(0,3);
            info.append(score,make('span','related-reasons',reasons.join(' · ')));
        } else if (active === 1) {
            info.append(make('span','related-reasons',row.reasons.join(' · ')));
        } else if (active === 2) {
            info.append(make('span','related-reasons',[row.section,row.price].filter(Boolean).join(' · ')));
        }
        const flag = make('small','related-review');
        flag.dataset.reviewUrl = row.url;
        info.append(flag);
        if (active === 0 && row.points) info.append(explain(row));
        entry.append(link,actions(row,index),info);
        return entry;
    }

    async function post(path, body, abort) {
        const viewer = document.body.dataset.viewerUserId;
        const response = await fetch('/api/recipe_preview/related' + path + '?viewer_user_id=' + encodeURIComponent(viewer), {
            method:'POST', signal:abort, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
        });
        if (!response.ok) throw new Error('Could not load recommendations');
        return response.json();
    }

    // Review only visible rows in bounded batches, independently of the ranking request.
    function watchReviews(abort) {
        const nodes = [...panel.querySelectorAll('[data-review-url]')];
        function display(node) {
            const value = reviews.get(node.dataset.reviewUrl);
            node.dataset.status = value || '';
            node.hidden = value === 'inactive';
            node.textContent = value ? flags[value] || flags.unavailable : 'Checking food rules…';
        }
        const pending = new Set();
        let busy = false;
        async function flush() {
            if (busy) return;
            busy = true;
            while (pending.size && !abort.aborted) {
                const batch = [...pending].slice(0,12);
                const urls = batch.map(node => node.dataset.reviewUrl);
                batch.forEach(node => pending.delete(node));
                let result;
                try { result = (await post('/reviews',{urls},abort)).reviews; } catch {}
                if (abort.aborted) break;
                for (const node of batch) {
                    const url = node.dataset.reviewUrl;
                    reviews.set(url,result?.[url] || 'unavailable');
                    display(node);
                }
            }
            busy = false;
        }
        const watching = window.IntersectionObserver && new IntersectionObserver(entries => {
            for (const entry of entries) if (entry.isIntersecting) {
                watching.unobserve(entry.target);
                pending.add(entry.target);
            }
            void flush();
        },{rootMargin:'240px'});
        abort.addEventListener('abort',() => watching?.disconnect(),{once:true});
        for (const node of nodes) {
            display(node);
            if (!reviews.has(node.dataset.reviewUrl)) {
                if (watching) watching.observe(node);
                else pending.add(node);
            }
        }
        void flush();
    }

    function draw() {
        render?.abort();
        render = new AbortController();
        panel.replaceChildren();
        tabs.forEach((tab,index) => {
            tab.tabIndex = active === index ? 0 : -1;
            tab.setAttribute('aria-selected',String(active === index));
        });
        panel.setAttribute('aria-labelledby',tabs[active].id);
        panel.setAttribute('aria-busy',String(data === undefined));
        all.hidden = true;
        if (data === undefined) {
            status.textContent = 'Finding related recipes…';
            const skeleton = make('div','reading-matches');
            for (let i=0;i<4;i++) skeleton.append(make('div','related-placeholder'));
            panel.append(skeleton);
            return;
        }
        if (!data) {
            const retry = button('Retry');
            retry.onclick = () => load(true);
            panel.append(make('p','recipe-preview-empty','Could not load related recipes.'),retry);
            status.textContent = 'Could not load related recipes.';
            return;
        }
        let rows = [data.related,data.pairings,data.restaurant?.recipes][active] || [];
        if (active === 2 && data.restaurant?.available) {
            const header = make('div','related-source');
            header.append(make('strong','',data.restaurant.name || 'Restaurant'),make('span','',rows.length +
                (rows.length === 1 ? ' other recipe' : ' other recipes')));
            if (rows.length) {
                const filter = make('select');
                filter.setAttribute('aria-label','Menu section');
                filter.add(new Option('All sections (' + rows.length + ')',''));
                const counts = new Map();
                for (const row of rows) counts.set(row.section,(counts.get(row.section) || 0)+1);
                for (const [name,count] of counts) filter.add(new Option(name + ' (' + count + ')',name));
                if (!counts.has(section)) section = '';
                filter.value = section;
                filter.onchange = () => {
                    section = filter.value;
                    expanded = false;
                    draw();
                    panel.querySelector('select').focus({preventScroll:true});
                };
                header.append(filter);
                if (section) rows = rows.filter(row => row.section === section);
            }
            panel.append(header);
        }
        status.textContent = rows.length + ' results';
        if (!rows.length) {
            panel.append(make('p','recipe-preview-empty',[
                'No matching recipes in your library.',
                'No complementary courses found in your library.',
                data.restaurant?.available ? 'No other saved recipes from this restaurant.' :
                    'Link this recipe to a restaurant to see other dishes from the same location.'
            ][active]));
            return;
        }
        const list = make('div','reading-matches');
        list.append(...(expanded ? rows : rows.slice(0,4)).map(card));
        panel.append(list);
        all.hidden = rows.length <= 4;
        all.setAttribute('aria-expanded',String(expanded));
        all.textContent = expanded ? 'Show less' : 'View All (' + rows.length + ')';
        watchReviews(render.signal);
    }

    async function load(force = false) {
        if (signal.aborted || !state.model) return;
        const viewer = document.body.dataset.viewerUserId;
        const tags = state.model.tags || [];
        const next = JSON.stringify([viewer,state.url,tags,state.selections,
            document.getElementById('recipeEditForm')?.dataset.editRevision,state.publication?.edit_revision]);
        if (!force && next === signature) return;
        if (force && visible) favorites.clear();
        signature = next;
        request?.abort();
        request = new AbortController();
        const abort = request.signal;
        reviews.clear();
        data = viewer ? undefined : {related:[]};
        draw();
        if (!viewer) return;
        if (!visible && window.IntersectionObserver) {
            if (!observer) {
                observer = new IntersectionObserver(entries => {
                    if (!entries.some(entry => entry.isIntersecting)) return;
                    observer.disconnect();
                    visible = true;
                    void load(true);
                },{rootMargin:'160px'});
                observer.observe(root);
            }
            return;
        }
        try {
            const result = await post('',{url:state.url,tags,recommendations:true,
                ingredient_option_selections:state.selections || {}},abort);
            if (abort.aborted) return;
            data = Array.isArray(result.related) ? result : null;
        } catch {
            if (abort.aborted) return;
            data = null;
        }
        draw();
    }
    signal.addEventListener('abort',() => {
        observer?.disconnect();
        request?.abort();
        render?.abort();
    },{once:true});
    document.addEventListener('recipe-favorite-change',({detail}) => {
        favorites.set(detail.url,detail.favorite);
    },{signal});
    window.addEventListener('pantry-food-rules',() => {
        reviews.clear();
        if (data) draw();
    },{signal});
    document.addEventListener('visibilitychange',() => {
        if (visible && !document.hidden) void load(true);
    },{signal});
    window.addEventListener('pageshow',event => {
        if (event.persisted) void load(true);
    },{signal});
    return load;
}
