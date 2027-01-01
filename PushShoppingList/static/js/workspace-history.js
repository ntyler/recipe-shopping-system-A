// A single toolbar. Draft adapters retain ownership of their values and validation.
// Saved operations are applied only by the original workspace's server adapter.
(() => {
    'use strict';
    const find = selector => document.querySelector(selector);
    const group = find('[data-edit-history]');
    if (!group || window.workspaceHistory) return;
    const {viewer, token, page} = group.dataset;
    let mayHaveHistory = !group.hasAttribute('data-history-empty');
    const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('workspace-history') : null;
    const actions = group.parentElement;
    const search = find('.app-header-search');
    const toggle = group.querySelector('[data-history-toggle]');
    const mobile = matchMedia('(max-width:767px)');
    const directions = ['undo','redo'];
    const names = {undo:'Undo',redo:'Redo'};
    const headings = {classifications:'Ingredient Master Data',equipment:'Equipment Master Data',shopping:'Current shopping list',recipe:'Recipe',planner:'Meal Planner',
        pantry:'Pantry',stores:'Stores',cookbooks:'Cookbooks',menus:'Menus',family:'Family Members',
        restaurants:'Restaurant sources',preferences:'Settings',rules:'Food Rules',favorites:'Recipe favorites'};
    const pages = {mealPlannerPage:'planner',shoppingListsPage:'shopping',pantryPage:'pantry',
        storesPage:'stores',cookbooksPage:'cookbooks',menusPage:'menus'};
    const make = (tag, text, cls) => {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        if (cls) el.className = cls;
        return el;
    };
    const button = (label, run) => {
        const el = make('button',label);
        el.type = 'button';
        el.onclick = run;
        return el;
    };
    const panel = make('section','','eh-panel');
    panel.id = toggle.getAttribute('aria-controls');
    panel.setAttribute('aria-label','Edit history');
    panel.setAttribute('role','region');
    const notice = make('div','','eh-notice');
    notice.setAttribute('role','status');
    panel.hidden = notice.hidden = true;
    document.body.append(panel,notice);
    const visible = el => el && !el.closest('[hidden]') && el.getClientRects().length > 0;
    const adapters = new Map(), selected = new Map();
    const empty = () => ({undo:[],redo:[],records:[]});
    let scope, saved = empty(), busy = false, pending = 0, loading = false, message = '',
        timer, frame, generation = 0, cartFocus = false, showSaved = false;
    function toast(text, direction, run) {
        clearTimeout(timer);
        // A modal makes the rest of the document inert, including the normal
        // history notice. Keep this same receipt and action reachable in Discover.
        const host = find('#recipeDiscovery[open], #mealPlanShoppingListsDialog[open]') ||
            find('#shoppingReview[open] footer:has(.st-next)') || document.body;
        if (notice.parentElement !== host) host.append(notice);
        notice.replaceChildren(make('span',text));
        if (run) notice.append(button(names[direction], () => {notice.hidden = true; run();}));
        notice.hidden = false;
        timer = setTimeout(()=>notice.hidden = true,6000);
    }
    function close(focus = false) {
        panel.hidden = true;
        toggle.setAttribute('aria-expanded','false');
        if (focus) toggle.focus({preventScroll:true});
    }
    let libraryShopping = false;
    let libraryPlanner = false;
    function current() {
        const drawer = find('#shopCart');
        const modal = [...document.querySelectorAll('dialog[open], [aria-modal=true]:not(.recipe-edit-dialog), #recipeSummaryEditor')]
            .some(el => visible(el) && el !== drawer && !el.contains(group));
        if (modal) return {area:'',title:'Finish editing the open dialog first'};
        const field = adapters.get('fields')?.();
        if (field?.active) return {area:'fields',title:field.title,record:field.key};
        if (visible(drawer) && (drawer.classList.contains('le-active') || drawer.getAttribute('aria-modal')==='true' || cartFocus)) {
            return {area:'shopping',record:window.shoppingWorkspace?.historyList?.() || 'current', drawer:true};
        }
        const recipe = window.recipeEditHistory?.workspace?.();
        if (recipe?.active) return {area:'recipe',record:recipe.key,title:recipe.title};
        for (const [name, get] of adapters) {
            const view = get();
            if (view?.active && name!=='shopping' && name!=='checks') return {area:name,record:view.key,title:view.title};
        }
        if (location.pathname.includes('/master-data/restaurant-sources')) return {area:'restaurants'};
        if (find('[data-equipment-selection]')) return {area:'equipment',record:'equipment'};
        if (find('[data-classification-review]')) return {area:'classifications',record:'ingredients'};
        if (location.pathname.includes('/master-data/')) return {area:'',title:'Use this editor’s local history'};
        if (visible(find('#settingsFamilyMembersPanel'))) return {area:'family',record:''};
        if (visible(find('#settingsDisplayPanel')) || visible(find('#settingsLanguagePanel')) || visible(find('#settingsKeyboardShortcutsPanel'))) return {area:'preferences'};
        const active = find('[data-app-page-workspace]:not([hidden])');
        const recipes = visible(find('#recipesPage'));
        if (recipes || visible(find('[data-app-home-dashboard]'))) {
            const page = recipes ? 'Recipes' : 'Home';
            if (libraryPlanner) return {area:'planner',record:'',title:page + ' · Meal Planner'};
            if (libraryShopping) return {area:'shopping',record:'current',title:page + ' · Current shopping list'};
            return recipes ? {area:'favorites',record:'library',title:'Recipes · Favorites'}
                : {area:'favorites',record:'home',title:'Home · Recent recipes'};
        }
        const area = pages[active?.id] || pages[location.hash.slice(1)] ||
            ({'/meal-planner':'planner','/pantry':'pantry','/stores':'stores','/shopping-lists':'shopping','/purchase-history':'shopping',
                '/cookbooks':'cookbooks','/menus':'menus'})[location.pathname] || (page==='menus' ? 'menus' : '');
        if (area === 'menus') {
            const id = location.pathname.match(/^\/menus\/([^/]+)/)?.[1];
            if (id) return {area,record:decodeURIComponent(id)};
        }
        if (area === 'cookbooks') {
            const id = location.hash.match(/^#cookbooksCard\/([^/]+)/)?.[1];
            if (id) return {area,record:decodeURIComponent(id)};
        }
        return {area, record:area==='shopping' ? 'current' : undefined};
    }
    function draftView() {
        const name = scope.area==='shopping' && (!scope.drawer || scope.record==='current' && !adapters.get('shopping')?.()?.active)
            ? 'checks' : scope.area;
        const data = name === 'recipe' ? window.recipeEditHistory?.workspace?.() : adapters.get(name)?.();
        if (data?.active && (data.exclusive || data.undo.length || data.redo.length || data.busy)) return data;
    }
    function local() {
        const data = draftView();
        if (!showSaved || data?.exclusive || data?.busy) return data;
    }
    const timeline = () => local() || saved;
    function position() {
        if (panel.hidden) return;
        const rect = toggle.getBoundingClientRect();
        const viewport = window.visualViewport;
        const bottom = (viewport?.height || innerHeight) + (viewport?.offsetTop || 0);
        Object.assign(panel.style, mobile.matches ? {
            left:'0',right:'0',top:'auto',bottom:Math.max(0,innerHeight-bottom)+'px',
            maxHeight:Math.floor((viewport?.height || innerHeight)*.77)+'px'
        } : {
            top:rect.bottom+8+'px',bottom:'auto',right:'auto',
            left:Math.max(12,Math.min(innerWidth-panel.offsetWidth-12,rect.right-panel.offsetWidth))+'px',
            maxHeight:Math.min(490,innerHeight-rect.bottom-20)+'px'
        });
    }
    function renderPanel(view, blocked) {
        const header = make('header');
        const heading = make('h2','Edit history');
        heading.prepend(toggle.querySelector('svg').cloneNode(true));
        const dismiss = button('×',()=>close(true));
        dismiss.setAttribute('aria-label','Close edit history');
        header.append(heading,dismiss);
        const title = make('div',view.title || scope.title || headings[scope.area] || 'No editable workspace','eh-scope');
        const list = make('div','','eh-list');
        const footer = make('footer');
        const focus = panel.contains(document.activeElement);
        panel.replaceChildren(header,title);
        const draft = draftView();
        if (draft && !draft.exclusive && (saved.undo.length || saved.redo.length)) {
            const changeView = button(view===saved ? (scope.area==='recipe'?'Preview changes':'Checkmarks') : 'Saved changes',()=>{
                showSaved = view!==saved;
                render();
            });
            changeView.disabled = blocked;
            changeView.className = 'eh-switch';
            header.insertBefore(changeView,dismiss);
        }
        if (view===saved && scope.record==null && saved.records.length>1) {
            const picker = make('select','','eh-scope');
            picker.setAttribute('aria-label','History for');
            for (const row of saved.records) picker.add(new Option(row.title,row.record,false,row.record===saved.record));
            picker.disabled = blocked;
            picker.onchange = () => { selected.set(scope.area,picker.value); load(); };
            title.replaceWith(picker);
        }
        for (const dir of directions) {
            const entries = view[dir];
            if (!entries.length) continue;
            const section = make('div','','eh-'+dir);
            const arrow = group.querySelector('[data-history-step='+dir+'] svg');
            section.append(make('small',names[dir]+' · '+entries.length));
            const rows = entries.map((entry,i)=>{
                const row = button('',()=>move(dir,i+1,entry));
                row.append(arrow.cloneNode(true),make('span',entry.label));
                row.disabled = blocked;
                row.title = names[dir]+' '+(i+1)+(i?' changes':' change');
                const seconds = Math.max(0,Math.floor((Date.now()-entry.time)/1000));
                if (entry.time) row.append(make('time',seconds<60?'Just now':seconds<3600?
                    Math.floor(seconds/60)+'m ago':Math.floor(seconds/3600)+'h ago'));
                row.onpointerenter = row.onfocus = () => {
                    rows.forEach((item,n)=>item.classList.toggle('eh-range', n<=i));
                    footer.textContent = row.title;
                };
                section.append(row);
                return row;
            });
            section.onpointerleave = section.onfocusout = () => {
                rows.forEach(item=>item.classList.remove('eh-range'));
                footer.textContent = summary;
            };
            list.append(section);
        }
        const summary = view.undo.length+' to undo · '+view.redo.length+' to redo';
        footer.textContent = summary;
        if (!list.childElementCount) list.append(make('p',loading?'Loading history…':message ||
            view.hint || 'No reversible changes here yet.','eh-empty'));
        panel.append(list,footer);
        position();
        if (focus) dismiss.focus({preventScroll:true});
    }
    function render() {
        const view = timeline();
        const blocked = busy || !!view.busy || (view===saved && (loading || pending>0));
        for (const btn of group.querySelectorAll('[data-history-step]')) {
            const dir = btn.dataset.historyStep;
            const entry = view[dir][0];
            btn.disabled = blocked || !entry;
            btn.title = entry ? names[dir]+' '+entry.label : 'Nothing to '+dir;
            btn.setAttribute('aria-description',btn.title);
        }
        if (!panel.hidden) renderPanel(view,blocked);
    }
    function url(area, record) {
        const query = new URLSearchParams({area});
        if (record != null) query.set('record',record);
        return '/api/edit-history?'+query;
    }
    const headers = {'X-Viewer-User-Id':viewer,'X-CSRF-Token':token,'Content-Type':'application/json'};
    async function load() {
        const id = ++generation;
        saved = empty();
        message = '';
        const {area,record} = scope;
        loading = !!(mayHaveHistory && viewer && token && headings[area] && area!=='rules' && (area!=='recipe' || record));
        render();
        if (!loading) return;
        // Defer the optional read until the editor has had a chance to paint.
        if (panel.hidden) await new Promise(resolve=>requestAnimationFrame(()=>setTimeout(resolve,0)));
        if (generation!==id) return;
        try {
            const res = await fetch(url(area,record ?? selected.get(area)),{headers,cache:'no-store',priority:'low'});
            if (!res.ok) throw Error();
            const data = await res.json();
            if (id===generation && data.ok) saved = data;
        } catch {
            if (id===generation) message = 'History is unavailable. Reopen to retry.';
        } finally {
            if (id===generation) {loading = false; render();}
        }
    }
    function sync() {
        const next = current();
        const changed = !scope || next.area!==scope.area || next.record!==scope.record || next.drawer!==scope.drawer;
        scope = next;
        if (changed) { showSaved=false; close(); load(); }
        else render();
    }
    function update() {
        if (!frame) frame = requestAnimationFrame(()=>{frame=0;sync();});
    }
    async function refresh(target,result) {
        if (['pantry','planner'].includes(target.area)) window.dispatchEvent(new Event('pantry-updated'));
        if (target.area === 'equipment') {
            try { localStorage.setItem("equipment-master-data-version",String(Date.now())); } catch {}
            await window.MasterDataRegistryRefresh?.();
        } else if (target.area === 'classifications') {
            try { localStorage.setItem("ingredient-master-data-version",String(Date.now())); } catch {}
            window.dispatchEvent(new Event('pantry-updated'));
            await window.MasterDataRegistryRefresh?.();
        } else if (target.area === 'shopping') {
            window.dispatchEvent(new Event('recipe-cart-changed'));
            if (Number.isInteger(result.list_count)) document.querySelectorAll('[data-shopping-list-count]').forEach(el=>el.textContent=result.list_count);
            window.dispatchEvent(new Event('shopping-selection-restored'));
            await Promise.all([window.shoppingList?.ready() && window.shoppingList.refresh(), window.shoppingWorkspace?.refresh()]);
        } else if (target.area==='preferences') {
            window.dispatchEvent(new CustomEvent('history-preferences',{detail:result.preferences}));
        } else if (target.area==='restaurants') {
            window.dispatchEvent(new Event('restaurant-source-saved'));
        } else if (target.area==='stores') window.storesWorkspace?.invalidate();
        else if (target.area==='pantry') {
            if (result?.cart) await refresh({area:'shopping'},result);
            if (window.pantryWorkspace?.active()) await window.pantryWorkspace.refresh();
        }
        else if (target.area==='family') await window.familyMembersSettings?.historyChanged();
        else if (target.area==='planner') {
            if (result?.cart) await refresh({area:'shopping'}, result);
            await window.refreshMealPlannerWorkspace?.();
        }
        else if (target.area==='cookbooks') {
            const mobileBooks = window.mobileCookbooks;
            const managing = find('#cookbooksPage')?.classList.contains('cb-managing');
            await mobileBooks?.invalidate();
            if (managing || !mobileBooks) await window.refreshCookbooksMarkup?.();
        }
        else if (target.area==='recipe') await window.recipeEditHistory?.applySaved(target.record,result.recipe);
        else if (target.area==='menus') {
            const selector = find('.menu-builder-form') ? '.menu-builder-form' : '.restaurant-menu-hero';
            const form = find(selector);
            if (form && current().record===target.record) {
                const response = await fetch(location.href,{cache:'no-store'});
                const doc = new DOMParser().parseFromString(await response.text(),'text/html');
                const fresh = doc.querySelector(selector);
                if (!fresh) throw Error();
                form.replaceChildren(...fresh.childNodes);
                document.title = doc.title;
            } else await window.menuLibrary?.open(false);
        }
    }
    async function reverse(area, record, entry, direction) {
        const response = await fetch(url(area),{method:'POST',headers,body:JSON.stringify({record,id:entry.id,direction})});
        const data = await response.json();
        if (!response.ok || !data.ok) throw Error(data.error || 'Unable to restore this change.');
        channel?.postMessage(area);
        return data;
    }
    async function move(direction,count=1,expected) {
        if (busy) return;
        window.recipeEditHistory?.flush();
        sync();
        const draft = local(), view = draft || saved, target = scope;
        if (!draft && target?.area === 'equipment' && window.EquipmentRegistry?.hasPendingWork()) {
            toast('Finish editing equipment before using History.');
            return;
        }
        const entries = view[direction].slice(0,count);
        if (!entries.length || view.busy || (!draft && (pending || loading)) ||
            (expected && (expected.id ? entries.at(-1)?.id!==expected.id : entries.at(-1)!==expected))) return;
        if ((count>=5 || entries.some(entry=>entry.bulk)) &&
            !window.confirm(names[direction]+' '+(count>1?count+' changes':entries[0].label)+'?')) return;
        close(panel.contains(document.activeElement));
        busy = true;
        render();
        let done = 0, last, error;
        try {
            for (const entry of entries) {
                if (scope.area!==target.area || scope.record!==target.record) break;
                if (draft) {
                    if (local()?.[direction][0]!==entry || !await draft.move(direction,entry)) break;
                } else {
                    last = await reverse(target.area,view.record,entry,direction);
                    if (scope.area===target.area && scope.record===target.record) saved = last;
                    if (target.area==='favorites') {
                        const {urls,favorite} = last.result;
                        applyRecipeFavoriteSyncPayload({urls,favorite,scope:recipeFavoriteSyncScope(),updatedAt:Date.now()});
                        publishRecipeFavoriteState(urls,favorite);
                        urls.forEach(url=>invalidateRecipeEditorCache(url));
                    }
                }
                done++;
            }
        } catch (e) {
            error = e.message;
        }
        try {
            if (last) await refresh(target,last.result);
        } catch {
            error = 'The view could not refresh. Reopen it to see the saved change.';
        } finally {
            busy = false;
            sync();
        }
        if (error || done!==count) {
            toast((done ? done+' of '+count+' changes completed. ' : '')+(error || 'History stopped. Check the current workspace.'));
            if (!draft) load();
        } else if (!draft?.notifies) {
            const other = direction==='undo'?'redo':'undo';
            const next = timeline()[other][0];
            toast((direction==='undo'?'Undone · ':'Restored · ')+(count>1?count+' changes':entries[0].label),
                other, next && (()=>move(other,1,next)));
        }
    }
    async function moveAddition(id, direction='undo',record='current',area='shopping') {
        if (busy || visible(find('.le-panel'))) return;
        busy = true;
        render();
        const target = scope;
        const other = direction==='undo'?'redo':'undo';
        try {
            const data = await reverse(area,record,{id},direction);
            await refresh({area},data.result);
            const text = (area==='planner' ? 'Meal plan' : area==='pantry' ? 'Pantry' : area==='stores' ? 'Store' : 'Shopping list') +
                (direction==='undo' ? ' change undone.' : ' change restored.');
            if (area==='shopping' && target.area==='recipe' && current().record===target.record && typeof shoppingPreviewStatus==='function') {
                shoppingPreviewStatus(text,data.result.list_count);
            }
            toast(text,other,()=>moveAddition(id,other,record,area));
        } catch (e) { toast(e.message,direction,()=>moveAddition(id,direction,record,area)); }
        finally { busy = false; sync(); if (scope.area===area) load(); }
    }
    // Read only first-party mutation receipts. Never inspect or clone request/response bodies.
    const original = window.fetch;
    window.fetch = async function historyFetch(input, init) {
        const method = (init?.method || input?.method || 'GET').toUpperCase();
        if (!['POST','PATCH','DELETE','PUT'].includes(method)) return original.call(this,input,init);
        const dest = new URL(input?.url || input,location.href);
        if (dest.origin!==location.origin || dest.pathname==='/api/edit-history') return original.call(this,input,init);
        const addition = dest.pathname==='/api/recipe_preview/shopping-list';
        const libraryCart = dest.pathname==='/api/recipe-library/cart/apply';
        const receipt = addition || libraryCart || ['/api/recipe','/api/recipe/ingredient','/api/shopping/estimates'].includes(dest.pathname);
        if (receipt && viewer && token) {
            const extra = new Headers(init?.headers || input?.headers);
            extra.set('X-Edit-Receipt','1');
            init = {...init,headers:extra};
        }
        const saving = receipt || dest.pathname==='/api/recipe_favorite' || /^(\/pantry\/|\/api\/(meal-plan|cookbooks|stores|shopping\/|master-data\/restaurant-sources)|\/account\/preferences|\/save_item_)/.test(dest.pathname);
        if (saving) {pending++;update();}
        try {
            const res = await original.call(this,input,init);
            if (res.ok && res.headers?.get?.('X-Recipe-Shopping-Changed')==='1') {
                // The cart drawer and full list share this refresh and its
                // cross-tab notification, including quantity-only changes.
                window.dispatchEvent(new Event('pantry-updated'));
                window.dispatchEvent(new Event('recipe-cart-changed'));
            }
            if (res.ok && /^\/(?:admin|api)\/master-data\/ingredients\/(?:\d+(?:\/store-section)?|reclassify-misc(?:\/undo)?)$/.test(dest.pathname))
                window.dispatchEvent(new Event('pantry-updated'));
            const marker = res.headers?.get?.('X-Edit-History');
            if (marker==='unavailable') toast('Saved. This change can’t be undone.');
            else if (marker) {
                const [area,key,id] = JSON.parse(marker);
                if (libraryCart || area==='favorites') {
                    libraryShopping = libraryCart;
                    libraryPlanner = false;
                }
                if (area==='stores' && dest.pathname==='/api/stores/bulk-enabled')
                    toast('Store settings updated.', 'undo', ()=>moveAddition(id,'undo',key,area));
                if (area==='equipment') {
                    try { localStorage.setItem("equipment-master-data-version",String(Date.now())); } catch {}
                    toast('Equipment types updated.', 'undo', ()=>move('undo',1,{id}));
                }
                if (area==='classifications') {
                    try { localStorage.setItem("ingredient-master-data-version",String(Date.now())); } catch {}
                    if (find('.ig-dialog[open]'))
                        toast('Ingredient sections updated.', 'undo', ()=>move('undo',1,{id}));
                }
                if (libraryCart) toast('Shopping cart updated','undo',()=>moveAddition(id));
                else if (area==='shopping' || area==='planner') window.dispatchEvent(new Event('recipe-cart-changed'));
                mayHaveHistory = true;
                channel?.postMessage(area);
                // Changes made in the planner or pantry can change an open list's available stock.
                if (['pantry','planner'].includes(area) && dest.pathname!=='/api/shopping/pantry')
                    window.dispatchEvent(new Event('pantry-updated'));
                if (area==='shopping' && addition) toast('Added ingredients to your shopping list','undo',()=>moveAddition(id));
                if (area===scope.area) {
                    if (scope.record==null) selected.set(area,key);
                    load();
                }
            }
            return res;
        } finally { if (saving) {pending--;update();} }
    };
    function place() {
        const parent = mobile.matches && search ? search : actions;
        if (group.parentElement!==parent) parent.append(group);
        position();
    }
    function register(area, adapter, signal) {
        adapters.set(area,adapter);
        signal?.addEventListener('abort',()=>{if (adapters.get(area)===adapter) adapters.delete(area); update();},{once:true});
        update();
        return ()=>{if (adapters.get(area)===adapter) adapters.delete(area);update();};
    }
    function organized(id,listId,n) {
        toast(`Moved ${n} item${n===1?'':'s'} by store section.`,'undo',()=>moveAddition(id,'undo',listId));
    }
    async function mealPlanned(text, href, marker) {
        const preview = !!find('#recipePreviewPage, #recipeDiscovery[open]');
        const [,record,id] = marker && marker !== 'unavailable' ? JSON.parse(marker) : [];
        let undo;
        if (preview) {
            // The toolbar continues to undo recipe edits. Target this planner receipt only.
            if (id) undo = () => moveAddition(id, 'undo', record, 'planner');
        } else {
            libraryPlanner = true;
            sync();
            await load();
            if (id && scope.area === 'planner' && saved.undo[0]?.id === id) undo = () => move('undo', 1, {id});
        }
        toast(text + (marker === 'unavailable' ? ' Undo unavailable.' : ''), 'undo', undo);
        const link = make('a','View Meal Planner');
        link.href = href;
        if (preview) { link.target = '_blank'; link.rel = 'noopener'; }
        notice.append(link);
    }
    function plannerSelectionSaved(text, marker) {
        if (marker === "unavailable") return;
        const [,record,id] = marker ? JSON.parse(marker) : [];
        toast(text, "undo", id ? () => moveAddition(id, "undo", record, "planner") : null);
    }
    function shoppingSelectionSaved(text, marker) {
        if (marker === "unavailable") return;
        const [area,record,id] = marker ? JSON.parse(marker) : [];
        toast(text, "undo", id ? () => moveAddition(id, "undo", record, area) : null);
    }
    async function refreshArea(area, result={}) {
        await refresh({area},result);
        if (area===scope.area) load();
    }
    // The header is inert inside a modal. Expose the same session-bound journal
    // to its local controls without changing the history scope of the page below.
    async function profileHistory(direction, entry) {
        if (!viewer || !token) return;
        if (direction) return reverse('profiles', '', entry, direction);
        const response = await fetch(url('profiles',''), {headers, cache:'no-store'});
        if (!response.ok) throw Error('Profile history is unavailable.');
        return response.json();
    }
    window.workspaceHistory = {register,update,move,organized,shoppingSelectionSaved,mealPlanned,plannerSelectionSaved,refreshArea,profileHistory,get busy(){return busy;}};
    for (const btn of group.querySelectorAll('[data-history-step]')) btn.onclick = ()=>move(btn.dataset.historyStep);
    toggle.onclick = () => {
        if (!panel.hidden) return close();
        sync();
        panel.hidden = false;
        toggle.setAttribute('aria-expanded','true');
        if (message) load(); else render();
        panel.querySelector('button').focus({preventScroll:true});
    };
    document.addEventListener('keydown',event=>{
        if (event.key==='Escape' && !panel.hidden) {event.preventDefault();close(true);return;}
        if (event.defaultPrevented || event.isComposing || event.altKey || !(event.metaKey || event.ctrlKey) ||
            event.target.closest('input:not([type=checkbox],[type=radio]),textarea,select,[contenteditable]:not([contenteditable=false]),[role=textbox],[role=combobox],[role=listbox]')) return;
        const key = event.key.toLowerCase();
        if (key!=='z' && !(key==='y' && event.ctrlKey)) return;
        const dir = event.shiftKey || key==='y' ? 'redo':'undo';
        window.recipeEditHistory?.flush();
        sync();
        if (!timeline()[dir].length) return;
        event.preventDefault();
        move(dir);
    });
    function activate(event) {
        if (group.contains(event.target) || panel.contains(event.target) || notice.contains(event.target)) return;
        if (showSaved) {showSaved=false; update();}
        close();
        const next = !!event.target.closest('#shopCart,.shop-cart');
        if (next!==cartFocus) {cartFocus = next; update();}
    }
    document.addEventListener('pointerdown',activate,true);
    document.addEventListener('focusin',activate,true);
    const observer = new MutationObserver(update);
    document.querySelectorAll('[data-app-page-workspace], [data-app-home-dashboard], #shopCart, #recipePreviewPage, #settingsLanguagePanel, #settingsKeyboardShortcutsPanel, #recipeEditForm, #rulesCard').forEach(el=>
        observer.observe(el,{attributes:true,attributeFilter:['hidden','open','inert']}));
    // A modal can remove itself on close before the queued toggle reaches
    // document. Recheck the active history even when no edit was committed.
    const dialogChanged = event => { if (event.target.matches('dialog')) update(); };
    document.addEventListener('toggle', dialogChanged, true);
    document.addEventListener('close', dialogChanged, true);
    window.addEventListener('hashchange',update);
    window.addEventListener('popstate',update);
    if (channel) channel.onmessage = ({data})=>{
        if (['shopping','planner','pantry'].includes(data)) window.dispatchEvent(new Event('recipe-cart-changed'));
        if (visible(find('[data-app-home-dashboard]'))) {
            if (data==='planner') window.refreshMealPlannerWorkspace?.();
            if (data==='shopping') window.shoppingWorkspace?.refresh();
        }
        mayHaveHistory = true;
        if (scope.area===data && !busy) load();
    };
    window.addEventListener('pageshow',e=>{if(e.persisted){mayHaveHistory=true;close();load();}});
    window.addEventListener('pagehide',()=>{close();notice.hidden=true;generation++;saved=empty();});
    window.addEventListener('resize',position);
    window.visualViewport?.addEventListener('resize',position);
    mobile.addEventListener('change',place);
    group.hidden = false;
    place();
    sync();
})();
