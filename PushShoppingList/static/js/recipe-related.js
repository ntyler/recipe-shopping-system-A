/* One recommendation session per open reader. No food or library data goes into the printable model. */
function createRelatedRecipes(state, root, make, signal) {
    const tabNames = ['Similar Recipes', 'Pairs Well With', 'Same Restaurant', 'Linked Recipes'];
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
    const add = button('Link Recipe','related-add');
    add.insertAdjacentHTML('afterbegin',recipePreviewIcon('plus'));
    add.setAttribute('aria-haspopup','dialog');
    add.onclick = () => openLink(add);
    const controls = make('div','related-controls');
    controls.append(all,add);
    heading.append(title,controls);
    const bar = make('div','related-tabs');
    bar.setAttribute('role','tablist');
    bar.setAttribute('aria-label','Related recipes');
    const panel = make('div','related-panel');
    panel.id = 'related-results';
    panel.setAttribute('role','tabpanel');
    const status = make('span','related-status');
    status.setAttribute('role','status');
    const results = make('div','related-results');
    results.append(panel);
    root.append(heading,bar,status,results);
    let active = 0, expanded = false, section = '', data, signature;
    let request, render, reviewController, observer, visible = false;
    const reviews = new Map();
    const favorites = new Map();
    const versions = new Map();
    const viewerId = document.body.dataset.viewerUserId;
    const membershipTemplate = document.getElementById('recipeMembershipTemplate');
    const membership = new Map();
    const verified = new Set();
    let refreshCards;
    let linked = new Map();
    const selectionTemplate = document.getElementById('relatedSelectionTemplate');
    const selection = viewerId && selectionTemplate && membershipTemplate && window.RecipeSelection
        ? bindSelection() : null;

    function groups() {
        return [data?.related,data?.pairings,data?.restaurant?.recipes,data?.links?.recipes];
    }

    function membershipValid(value) {
        return window.RecipeMembership.valid(value?.cart, value?.meal_plan) &&
            Number.isFinite(value.cart.quantity) && value.cart.quantity > 0 && typeof value.has_ingredients === 'boolean';
    }

    function membershipRow(row, value) {
        return {...value, name:row.title, url:row.url, image:row.image, quantity:value.cart.quantity};
    }

    // Only the results panel is replaced on tab/filter changes. Keep this preview's
    // selected URLs and toolbar outside it, independent of the editor and library.
    function bindSelection() {
        const select = button('Select','related-select');
        select.setAttribute('aria-controls',panel.id);
        select.setAttribute('aria-pressed','false');
        select.hidden = true;
        controls.insertBefore(select,add);
        const bulk = selectionTemplate.content.firstElementChild.cloneNode(true);
        const summary = bulk.querySelector('strong');
        const warning = make('span','related-selection-error');
        warning.setAttribute('role','alert');
        warning.hidden = true;
        bulk.append(warning);
        results.append(bulk);
        const more = bulk.querySelector('.rl-more');
        const menu = bulk.querySelector('[popover]');
        menu.setAttribute('role','menu');
        more.setAttribute('aria-controls',menu.id);
        more.setAttribute('aria-haspopup','menu');
        more.setAttribute('aria-expanded','false');
        for (const item of menu.querySelectorAll('button')) {
            item.setAttribute('role','menuitem');
            item.tabIndex = -1;
        }
        const {close} = bindReadingMenu(more,menu,signal);
        const review = document.querySelector('#recipePreviewCart .rl-review');
        const books = () => document.querySelectorAll('#recipeEditCookbookField [data-recipe-edit-cookbook-option]');
        const shown = new Map();
        let chosen = null, checking, source = state.url;

        function updateActions() {
            if (!chosen) return;
            const values = [...chosen.keys()].map(url => membership.get(url));
            window.RecipeSelection.syncBulkButtons(bulk, values, !!checking);
            menu.querySelector('[data-action=visible]').disabled = !shown.size;
            menu.querySelector('[data-action=clear-selection]').disabled = !chosen.size;
        }

        function sync() {
            checking?.abort();
            checking = null;
            warning.hidden = true;
            select.hidden = !sameViewer() || !data;
            select.disabled = !chosen && !shown.size;
            select.setAttribute('aria-pressed',String(!!chosen));
            root.classList.toggle('is-selecting',!!chosen);
            bulk.hidden = !chosen;
            for (const card of panel.querySelectorAll('[data-selectable-url]')) {
                const row = shown.get(card.dataset.selectableUrl);
                window.RecipeSelection.syncCard(card,row,chosen,'.related-link');
            }
            if (!chosen) return;
            summary.textContent = chosen.size + ' selected';
            const outside = [...chosen.keys()].filter(url => !shown.has(url));
            if (outside.length) {
                const filtered = groups()[active]?.some(row => chosen.has(row.url) && !shown.has(row.url));
                summary.append(' ',make('small','',outside.length + (filtered ? ' outside view' : ' in other tabs')));
            }
            menu.querySelector('[data-action=move-selection]').hidden = !books().length;
            updateActions();
        }

        function cancel() {
            if (!sameViewer()) select.hidden = true;
            if (!chosen) return;
            const restore = bulk.contains(document.activeElement) || document.activeElement?.matches('[data-recipe-batch-select]');
            close();
            // On the last screenful removing a sticky footer can clamp scrollTop.
            const content = root.closest('#appContent');
            if (content) {
                const remaining = content.scrollHeight - content.scrollTop - content.clientHeight;
                const reserve = results.offsetHeight - remaining;
                if (reserve > panel.offsetHeight) panel.style.minHeight = Math.ceil(reserve) + 'px';
            }
            chosen = null;
            sync();
            if (restore && !select.hidden) select.focus({preventScroll:true});
        }

        function toggle(card, checked) {
            const url = card.dataset.selectableUrl;
            if (!chosen || !shown.has(url)) return;
            if (checked ?? !chosen.has(url)) chosen.set(url,shown.get(url));
            else chosen.delete(url);
            sync();
        }
        select.onclick = () => {
            if (chosen) return cancel();
            if (!sameViewer() || !shown.size) return;
            chosen = new Map();
            sync();
        };
        window.RecipeSelection.bind(panel, {
            cards:'[data-selectable-url]', links:'.related-link', signal,
            enabled:() => !chosen && sameViewer() && !state.historyBusy,
            active:() => !!chosen && sameViewer(),
            start(card) { chosen = new Map(); toggle(card,true); },
            toggle, cancel
        });
        panel.addEventListener('change', event => {
            if (!event.target.matches('[data-recipe-batch-select]')) return;
            event.stopPropagation();
            toggle(event.target.closest('.related-card'),event.target.checked);
        });
        window.addEventListener('pagehide',cancel,{signal});
        signal.addEventListener('abort',() => checking?.abort(),{once:true});

        async function reviewSelection(action) {
            if (!chosen?.size || checking || !sameViewer() || signal.aborted) return;
            const rows = [...chosen.values()];
            const request = checking = new AbortController();
            warning.hidden = true;
            updateActions();
            try {
                // Recheck the complete selection, including hidden tabs. Never commit
                // a partial set if a recipe is no longer available to this viewer.
                const recipes = [];
                for (let i=0; i<rows.length; i+=12) {
                    const block = rows.slice(i,i+12);
                    const {recipes:values} = await post('/membership',{urls:block.map(r => r.url)},request.signal);
                    if (request.signal.aborted || !sameViewer()) return;
                    for (const row of block) {
                        const value = values?.[row.url];
                        if (!membershipValid(value)) throw new Error('Missing recipe');
                        recipes.push(membershipRow(row,value));
                    }
                }
                if (window.RecipeSelection.overlayOpen()) return;
                if (action === 'plan') {
                    window.openLibraryMealPlan(recipes,{clearSelection:cancel});
                } else if (action === 'move-selection') {
                    window.RecipeSelection.moveToCookbook(review,books(),recipes,() => {
                        cancel();
                        showRecipeQuantityUpdatedMessage('','','','Recipes moved.');
                    });
                } else {
                    window.RecipeMembership.openCart(review,recipes,action,{onSaved() {
                        cancel();
                        window.dispatchEvent(new Event('recipe-cart-changed'));
                    }});
                }
            } catch {
                if (request.signal.aborted) return;
                warning.textContent = 'Couldn’t check every recipe. Retry or change your selection.';
                warning.hidden = false;
            } finally {
                if (checking === request) {
                    checking = null;
                    updateActions();
                }
            }
        }
        bulk.onclick = event => {
            const target = event.target.closest('button');
            if (!target || target === more || !chosen) return;
            if (menu.contains(target)) {
                close();
                more.focus({preventScroll:true});
            }
            const action = target.dataset.action || target.dataset.cart;
            if (action === 'cancel') return cancel();
            if (action === 'visible') {
                for (const [url,row] of shown) chosen.set(url,row);
                sync();
            } else if (action === 'clear-selection') {
                chosen.clear();
                sync();
            } else void reviewSelection(action);
        };

        return {cancel, updateActions, draw(listed = []) {
            if (source !== state.url) {
                cancel();
                source = state.url;
            }
            shown.clear();
            for (const row of listed) {
                if (!row.url || row.url === state.url) continue;
                shown.set(row.url,row);
                if (chosen?.has(row.url)) chosen.set(row.url,row);
            }
            sync();
        }};
    }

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
            const next = {ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:tabs.length-1}[event.key];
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

    async function linkRequest(body, abort = signal) {
        const viewer = document.body.dataset.viewerUserId;
        if (!data?.links?.csrf) throw new Error('Wait for related recipes to load and try again.');
        const response = await fetch('/api/recipe_preview/related/links?viewer_user_id=' + encodeURIComponent(viewer), {
            method:'POST', signal:abort, headers:{'Content-Type':'application/json','X-CSRF-Token':data.links.csrf},
            body:JSON.stringify({url:state.url,...body}),
        });
        const result = await response.json().catch(() => null);
        if (!response.ok || !result) {
            if ([404,409].includes(response.status)) void load(true);
            throw new Error(result?.error || 'Could not update recipe links. Try again.');
        }
        return result;
    }

    // Each local action on the same pair shares a revision cursor. An edit in a
    // different session must never be overwritten when stepping back through history.
    async function restore({source,target,cursor}, value) {
        if (source !== state.url) throw new Error('Open the original recipe to change this relationship.');
        const action = !value ? 'remove' : cursor.current ? 'update' : 'create';
        const links = await linkRequest({action,target,id:cursor.current?.id,revision:cursor.current?.revision,
            type:value?.type,note:value?.note});
        cursor.current = links.recipes.find(item => item.url === target)?.relationship || null;
        versions.set(target,cursor);
        if (data?.links) {
            data.links = {...data.links,...links};
            draw();
        } else void load(true);
    }
    async function save(selected, after) {
        const target = selected.url, before = selected.relationship || null;
        let cursor = versions.get(target);
        if (!cursor || cursor.current?.id !== before?.id || cursor.current?.revision !== before?.revision) {
            cursor = {current:before};
        }
        const action = {kind:'relationship',source:state.url,target,cursor,before,after,
            label:(!after ? 'Unlink ' : before ? 'Edit relationship with ' : 'Link ') + selected.title,
            message:!after ? 'Relationship removed.' : before ? 'Relationship updated.' : 'Recipes linked.'};
        await restore(action,after);
        if (signal.aborted) return;
        globalThis.recipeEditHistory?.recordAction(action);
        if (!before) tabs[3].click();
    }
    function openLink(trigger,row,mode) {
        if (!data?.links || add.hidden) return;
        recipeRelationshipDialog({state,make,button,links:data.links,signal,trigger,row,mode,save,
            search:(query,offset,abort) => linkRequest({action:'search',query,offset},abort)});
    }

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
        if (!add.hidden) {
            const existing = linked.get(row.url);
            const options = existing ? [['Edit relationship','chain','edit'],['Edit note','note','note'],
                ['Remove relationship','unlink','remove']] : [['Link Recipe','chain','create']];
            for (const [label,icon,mode] of options) {
                const item = button(label);
                item.setAttribute('role','menuitem');
                item.tabIndex = -1;
                item.insertAdjacentHTML('afterbegin',recipePreviewIcon(icon));
                item.onclick = () => {
                    close();
                    openLink(trigger,existing || row,mode);
                };
                menu.append(item);
            }
        }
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
        if (selection && row.url && row.url !== state.url && sameViewer()) {
            entry.dataset.selectableUrl = row.url;
            const label = make('label','rl-select');
            const box = make('input');
            box.type = 'checkbox';
            box.dataset.recipeBatchSelect = '';
            box.setAttribute('aria-label','Select ' + row.title);
            label.append(box);
            entry.append(label);
        }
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
        const relationship = linked.get(row.url)?.relationship;
        if (relationship) {
            const type = data.links.types.find(item => item.value === relationship.type);
            const badge = make('span','related-badge',active === 3 ? type.label : 'Linked');
            badge.insertAdjacentHTML('afterbegin',recipePreviewIcon('chain'));
            badge.title = type.label;
            info.append(badge);
            if (active === 3 && relationship.note) {
                const note = make('span','related-note');
                const text = relationship.note;
                if (text.length > 105) {
                    const more = button('Read more','related-read');
                    const toggle = open => {
                        note.textContent = open ? text : Array.from(text).slice(0,100).join('') + '…';
                        more.setAttribute('aria-expanded',String(open));
                        more.textContent = open ? 'Show less' : 'Read more';
                    };
                    more.onclick = () => toggle(more.getAttribute('aria-expanded') !== 'true');
                    toggle(false);
                    info.append(note,more);
                } else {
                    note.textContent = text;
                    info.append(note);
                }
            }
        }
        const flag = make('small','related-review');
        flag.dataset.reviewUrl = row.url;
        info.append(flag);
        if (membershipTemplate && window.RecipeMembership) {
            const group = membershipTemplate.content.firstElementChild.cloneNode(true);
            group.dataset.relatedMembership = row.url;
            group.dataset.recipeName = row.title;
            group.setAttribute('aria-label', 'Shopping and meal plan · ' + row.title);
            group.onclick = event => {
                const button = event.target.closest('button');
                if (!button) return;
                event.stopPropagation();
                if (button.hasAttribute('data-retry-membership')) return refreshCards();
                const status = membership.get(row.url);
                if (!status || !sameViewer()) return;
                const recipe = membershipRow(row,status);
                window.RecipeMembership.openCard(recipe, button, document.querySelector('#recipePreviewCart .rl-review'),
                    () => window.dispatchEvent(new Event('recipe-cart-changed')));
            };
            info.append(group);
        }
        if (active === 0 && row.points) info.append(explain(row));
        entry.append(link,actions(row,index),info);
        return entry;
    }

    function sameViewer() {
        return !state.accountChanged && viewerId === document.body.dataset.viewerUserId;
    }

    function expireMembership() {
        state.accountChanged = true;
        selection?.cancel();
        clearTimeout(state.membershipTimer);
        membership.clear();
        verified.clear();
        syncPreviewMembership(state);
        panel.querySelectorAll('[data-related-membership]').forEach(node => displayMembership(node));
    }

    async function post(path, body, abort) {
        if (!sameViewer()) {
            expireMembership();
            throw new Error('Account changed');
        }
        const response = await fetch('/api/recipe_preview/related' + path + '?viewer_user_id=' + encodeURIComponent(viewerId), {
            method:'POST', signal:abort, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
        });
        if (!abort.aborted && (!sameViewer() || [401,403].includes(response.status))) expireMembership();
        if (!response.ok || !sameViewer()) throw new Error('Could not load recommendations');
        return response.json();
    }

    function displayMembership(group, failed = false) {
        const url = group.dataset.relatedMembership;
        const changed = !sameViewer();
        const value = !changed && membership.get(url);
        window.RecipeMembership.display(group, value, {failed, changed});
    }

    // The same URL can occur in several tabs. Keep verified values across draws,
    // but only request the visible results and nearby blocks of a long View All list.
    function watchMembership(abort) {
        const groups = [...panel.querySelectorAll('[data-related-membership]')];
        if (!groups.length) return;
        const blocks = [];
        let controller, timer;
        async function check() {
            if (abort.aborted) return;
            if (!sameViewer()) return expireMembership();
            controller?.abort();
            controller = new AbortController();
            const signal = controller.signal;
            window.syncAppLocalCalendarDate?.();
            for (const block of blocks) {
                const pending = block.filter(group => !verified.has(group.dataset.relatedMembership));
                if (!pending.length) continue;
                const urls = [...new Set(pending.map(group => group.dataset.relatedMembership))];
                let values;
                try {
                    values = (await post('/membership', {urls}, signal)).recipes;
                } catch { /* Show Retry without replacing previously verified labels. */ }
                if (signal.aborted) return;
                if (!sameViewer()) return expireMembership();
                for (const group of pending) {
                    const url = group.dataset.relatedMembership;
                    const value = values?.[url];
                    const valid = membershipValid(value);
                    if (valid) {
                        membership.set(url, value);
                        verified.add(url);
                    }
                    displayMembership(group, !valid);
                }
                selection?.updateActions();
            }
        }
        refreshCards = () => {
            controller?.abort();
            clearTimeout(timer);
            timer = setTimeout(check, 60);
        };
        groups.forEach(group => displayMembership(group));
        for (let i=0; i<groups.length; i+=12) {
            const block = groups.slice(i,i+12);
            if (!i || !window.IntersectionObserver) {
                blocks.push(block);
                continue;
            }
            const watching = new IntersectionObserver(entries => {
                if (!entries.some(entry => entry.isIntersecting) || abort.aborted) return;
                watching.disconnect();
                blocks.push(block);
                refreshCards();
            }, {rootMargin:'240px'});
            block.forEach(group => watching.observe(group));
            abort.addEventListener('abort', () => watching.disconnect(), {once:true});
        }
        refreshCards();
        abort.addEventListener('abort', () => {
            clearTimeout(timer);
            controller?.abort();
            refreshCards = null;
        }, {once:true});
    }
    window.RecipeMembership?.watch(() => {
        verified.clear();
        refreshCards?.();
    }, () => !document.hidden, signal);

    // Review only visible rows in bounded batches, independently of the ranking request.
    function watchReviews() {
        reviewController?.abort();
        reviewController = new AbortController();
        const abort = reviewController.signal;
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
            if (!node.dataset.status) display(node);
            if (!reviews.has(node.dataset.reviewUrl)) {
                if (watching) watching.observe(node);
                else pending.add(node);
            }
        }
        void flush();
    }

    function keepTabsInPlace() {
        // This is the last section in the reader. If the next list is short,
        // the browser can clamp scrollTop as soon as the old cards disappear.
        // Reserve only what is needed to keep the current viewport filled.
        const content = root.closest('#appContent');
        if (!content || !panel.childElementCount) return;
        const viewport = content.getBoundingClientRect();
        const tabsRect = bar.getBoundingClientRect();
        if (tabsRect.bottom < viewport.top || tabsRect.top > viewport.bottom) {
            panel.style.minHeight = '';
            return;
        }
        const remaining = content.scrollHeight - content.scrollTop - content.clientHeight;
        const minimum = panel.offsetHeight - remaining;
        const top = content.scrollTop;
        // WebKit can clamp the scroll position while the panel is briefly empty.
        // Keep the old height until the new controls and cards are attached.
        panel.style.minHeight = panel.offsetHeight + 'px';
        return () => {
            panel.style.minHeight = minimum > 0 ? Math.ceil(minimum) + 'px' : '';
            if (content.scrollTop !== top) content.scrollTop = top;
        };
    }

    function draw() {
        const restoreTabs = keepTabsInPlace();
        try { drawResults(); }
        finally { restoreTabs?.(); }
    }

    function drawResults() {
        render?.abort();
        reviewController?.abort();
        render = new AbortController();
        panel.replaceChildren();
        linked = new Map((data?.links?.recipes || []).map(row => [row.url,row]));
        tabs[3].textContent = tabNames[3] + ' (' + linked.size + ')';
        add.hidden = !data?.links?.csrf || !!data.links.unavailable;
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
            selection?.draw();
            return;
        }
        if (!data) {
            const retry = button('Retry');
            retry.onclick = () => load(true);
            panel.append(make('p','recipe-preview-empty','Could not load related recipes.'),retry);
            status.textContent = 'Could not load related recipes.';
            selection?.draw();
            return;
        }
        let rows = groups()[active] || [];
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
        const listed = expanded ? rows : rows.slice(0,4);
        if (!rows.length) {
            selection?.draw();
            if (active === 3) {
                const empty = make('div','related-empty');
                empty.innerHTML = recipePreviewIcon('chain');
                if (data.links?.error) {
                    const retry = button('Retry');
                    retry.onclick = () => load(true);
                    empty.append(make('strong','',data.links.error),retry);
                } else if (add.hidden) {
                    empty.append(make('strong','','Save this recipe to your library to link recipes.'));
                } else {
                    const start = button('Link a recipe','related-add');
                    start.onclick = () => openLink(start);
                    empty.append(make('strong','','No linked recipes yet'),
                        make('span','','Connect a favorite pairing, variation or recipe you use in this dish.'),start);
                }
                panel.append(empty);
                return;
            }
            panel.append(make('p','recipe-preview-empty',[
                'No matching recipes in your library.',
                'No complementary courses found in your library.',
                data.restaurant?.available ? 'No other saved recipes from this restaurant.' :
                    'Link this recipe to a restaurant to see other dishes from the same location.'
            ][active]));
            return;
        }
        const list = make('div','reading-matches');
        list.append(...listed.map(card));
        panel.append(list);
        selection?.draw(listed);
        all.hidden = rows.length <= 4;
        all.setAttribute('aria-expanded',String(expanded));
        all.textContent = expanded ? 'Show less' : 'View All (' + rows.length + ')';
        watchReviews();
        watchMembership(render.signal);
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
        const background = force && visible && viewer && data;
        if (!background) {
            data = viewer ? undefined : {related:[]};
            draw();
        }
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
            if (background && JSON.stringify(data) === JSON.stringify(result)) {
                // Recheck food rules without replacing focused buttons or open explanations.
                watchReviews();
                return;
            }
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
        reviewController?.abort();
    },{once:true});
    document.addEventListener('recipe-favorite-change',({detail}) => {
        favorites.set(detail.url,detail.favorite);
    },{signal});
    window.addEventListener('pantry-food-rules',() => {
        reviews.clear();
        if (data) watchReviews();
    },{signal});
    document.addEventListener('visibilitychange',() => {
        if (visible && !document.hidden) void load(true);
    },{signal});
    window.addEventListener('pageshow',event => {
        if (event.persisted) void load(true);
    },{signal});
    return {load,restore};
}
