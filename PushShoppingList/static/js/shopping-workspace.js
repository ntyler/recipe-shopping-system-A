// One workspace for the SPA and standalone pages. The editor stays mounted underneath a product.
(() => {
    'use strict';
    const find = selector => document.querySelector(selector);
    const shell = find('[data-app-layout]');
    if (!shell) return;
    const menu = find('.shop-menu');
    const mobile = matchMedia('(max-width:1099px)');
    const bell = find('#notificationBell');
    const product = find('#shopProduct');
    const content = find('#appContent');
    const cartButton = find('.shop-cart');
    const notice = find('#notificationPopover');
    const review = find('#shoppingReview');
    let parkedCorrection, editor, cart;
    const storeButton = find('.shop-location');
    let drawer, opener, origin, picked, activeImage, amount = 1;
    let state, busy, generation = 0, timer, scans = [], associations = [], alternatives;
    let showingRecipes = false;
    const cartScroll = new Map();
    const element = (tag, name, parent) => {
        const el = document.createElement(tag);
        el.className = name;
        parent.append(el);
        return el;
    };
    const status = element('div','shop-status',document.body);
    status.setAttribute('role','status');
    function message(value) {
        const inline = find('.shop-location-dialog[open] [role=alert]');
        if (inline) {
            inline.textContent = value;
            inline.scrollIntoView({block:'nearest'});
            return;
        }
        status.textContent = value;
        clearTimeout(timer);
        timer = setTimeout(()=>status.textContent='',5500);
    }
    function layout() {
        // At narrow widths the drawer makes the recipe inert. Keep an active
        // correction editable across a resize or zoom, just as on mobile entry.
        if (drawer && drawer === review && innerWidth < 1340 && shell.hasAttribute('data-dock')) {
            parkedCorrection = find('.st-correction');
            if (parkedCorrection) {
                review.removeAttribute('open');
                return close(false);
            }
        }
        if (!drawer && innerWidth >= 1340 && parkedCorrection?.isConnected) {
            parkedCorrection = null;
            return window.shoppingWorkspace.review(true);
        }
        const wide = !mobile.matches;
        const dock = !!drawer && innerWidth>=1340;
        const manual = localStorage.getItem('ai-pantry-sidebar-collapsed');
        const rail = wide && (document.body.classList.contains('app-sidebar-collapsed') ||
            (dock && innerWidth<1640) || (manual===null && product && !product.hidden));
        const reflow = shell.hasAttribute('data-dock') !== dock || shell.hasAttribute('data-rail') !== rail;
        if (reflow) document.dispatchEvent(new Event('shopping:before-layout'));
        shell.toggleAttribute('data-rail',rail);
        shell.toggleAttribute('data-dock',dock);
        if (reflow) document.dispatchEvent(new Event('shopping:after-layout'));
        menu.setAttribute('aria-label',wide ? (rail?'Expand sidebar':'Collapse sidebar') : 'Open navigation');
        menu.title = menu.getAttribute('aria-label');
        if (wide) {
            menu.setAttribute('aria-pressed',String(rail));
            menu.removeAttribute('aria-controls');
            menu.removeAttribute('aria-expanded');
        } else {
            menu.removeAttribute('aria-pressed');
            menu.setAttribute('aria-controls','appMobileNavigationDrawer');
            menu.setAttribute('aria-expanded',String(document.body.classList.contains('app-mobile-navigation-open')));
        }
        if (drawer) {
            drawer.setAttribute('role',dock?'complementary':'dialog');
            if (dock) drawer.removeAttribute('aria-modal');
            else drawer.setAttribute('aria-modal','true');
        }
        for (const item of document.querySelectorAll('.app-main-shell,.app-sidebar,.app-mobile-bottom-nav')) {
            if (drawer && !dock && !item.inert) {
                item.dataset.shopLocked = '';
                item.inert = true;
            } else if ((!drawer || dock) && item.hasAttribute('data-shop-locked')) {
                delete item.dataset.shopLocked;
                item.inert = false;
            }
        }
    }
    function dismissRecipeList() {
        if (!showingRecipes) return;
        showingRecipes=false;
        expandedRecipes.clear();
        pendingResets.clear();
        recipeReview=null;
        cart.replaceChildren();
    }
    function close(restore=true) {
        if (editor) return editor.exit(true);
        editOptions(false);
        if (!drawer) return;
        if (drawer === review && review.hasAttribute('open')) return;
        if (drawer===cart) {
            selection.cancel();
            dismissRecipeList();
        }
        drawer.hidden = true;
        drawer = null;
        opener.setAttribute('aria-expanded','false');
        layout();
        if (restore) opener.focus({preventScroll:true});
    }
    function toggle(panel,trigger,{recipes=false}={}) {
        if (editor) return editor.exit(true);
        parkedCorrection = null;
        if (drawer === review && review.hasAttribute('open')) {
            if (panel===cart || panel===review) return window.shoppingReview.resume();
            // Notifications can borrow this column. The cart returns to the
            // still-mounted review without starting another suggestion run.
            review.removeAttribute('open');
        }
        if (drawer===panel) return close();
        if (drawer) {
            drawer.hidden = true;
            if (drawer===cart) dismissRecipeList();
            if (drawer===cart && panel===review) cart.replaceChildren();
            opener.setAttribute('aria-expanded','false');
        }
        opener = trigger;
        drawer = panel;
        if (panel===cart && recipes) {
            // Only the toolbar cart starts here. Editors and review links open ingredients.
            showingRecipes=true;
            expandedRecipes.clear();
            cartScroll.clear();
            cart.replaceChildren();
            drawRecipes(true);
        } else if (panel===cart && state && !cart.querySelector(".shop-scroll")) drawCart();
        panel.hidden = false;
        trigger.setAttribute('aria-expanded','true');
        layout();
        panel.querySelector('[data-shop=close]')?.focus({preventScroll:true});
    }
    document.addEventListener('app:sidebar',layout);
    window.addEventListener('resize',layout);
    document.addEventListener('DOMContentLoaded',layout);
    layout();
    function editOptions(open, focus) {
        const toggle=cart?.querySelector('[data-shop=edit-options]');
        const options=cart?.querySelector('#shopEditOptions');
        if(!toggle || !options) return;
        toggle.setAttribute('aria-expanded',String(open));
        options.hidden=!open;
        if(focus) (open ? options.querySelector(focus==='last'?'button:last-child':'button') : toggle).focus();
    }
    document.addEventListener('focusin',e=>{
        if(!e.target.closest('.le-split')) editOptions(false);
    });
    document.addEventListener('pointerdown',e=>{
        if(!e.target.closest('.le-split')) editOptions(false);
    },true);
    document.addEventListener('keydown',e=>{
        if (cart && drawer===cart) {
            const options=cart.querySelector('#shopEditOptions:not([hidden])');
            if(e.key==='Escape' && options) {
                e.preventDefault();
                e.stopImmediatePropagation();
                return editOptions(false,true);
            }
            if(e.key==='Escape' && editor && find('#shopCart .le-menu[open]')) {
                e.preventDefault();
                e.stopImmediatePropagation();
                const menu=find('#shopCart .le-menu[open]');
                menu.open=false;
                return menu.querySelector('summary').focus();
            }
            if(e.target.closest('.le-split') && ['ArrowUp','ArrowDown','Home','End'].includes(e.key)) {
                e.preventDefault();
                const last=e.key==='End' || (e.key!=='Home' && (options?.contains(e.target)
                    ? e.target===options.firstElementChild : e.key==='ArrowUp'));
                return editOptions(true,last?'last':'first');
            }
        }
        const nav = find('[data-app-mobile-nav-drawer]:not([hidden])');
        if ((!drawer && !nav) || find('dialog[open], [data-profile-menu-panel]:not([hidden]), .reading-more[aria-expanded=true], .reading-shortcuts > button[aria-expanded=true]')) return;
        if (e.key==='Escape' && drawer && drawer!==review) {
            if (editor && find('.quick-picker-menu:not([hidden])')) return;
            // Let the search combobox dismiss its own popup before closing the drawer.
            if (e.target.closest('[data-global-search-form]')?.querySelector('[data-app-global-search][aria-expanded=true]')) return;
            e.preventDefault();
            e.stopImmediatePropagation();
            if (editor) return editor.back();
            if (selection.active()) return selection.cancel();
            close();
        }
        const panel = nav || (!shell.hasAttribute('data-dock') && drawer);
        if (e.key==='Tab' && panel) {
            const els = [...panel.querySelectorAll('button:not(:disabled),a[href],input,select,textarea,summary')].filter(el=>el.getClientRects().length);
            if (!panel.contains(document.activeElement) || document.activeElement===(e.shiftKey?els[0]:els.at(-1))) {
                e.preventDefault();
                (e.shiftKey ? els.at(-1) : els[0])?.focus();
            }
        }
    },true);
    if (!bell || !cartButton || !product) return;
    shell.append(notice);
    notice.classList.add('shop-drawer');
    cart = element('aside','shop-ui shop-drawer',shell);
    cart.id = 'shopCart';
    cart.hidden = true;
    cart.setAttribute('aria-label','Shopping list');
    cart.addEventListener('error',event=>{
        if (event.target.matches('.shop-recipe-photo img')) event.target.remove();
    },true);
    const modal = element('dialog','shop-ui shop-modal',document.body);
    const icons = find('#shopIcons').content;
    const icon = name => icons.querySelector('[data-icon="'+name+'"]').innerHTML;
    let locationOpener;
    modal.addEventListener('close',()=>{
        if (!locationOpener) return;
        // A preferences save can replace the original button in the drawer.
        const trigger = locationOpener === storeButton ? storeButton : cart.querySelector('[data-shop=location]');
        (trigger?.getClientRects().length ? trigger : storeButton).focus({preventScroll:true});
        locationOpener = null;
    });
    product.className = 'shop-ui';
    const viewer = bell.dataset.viewer;
    const home = bell.dataset.home;
    let filteredKeys = new Set();
    const selection = window.ShoppingSelection.attach(cart,{
        cards:'.shop-line[data-pick-key]',list:()=>state.active,
        filtered:key=>filteredKeys.has(key),mount:bar=>cart.append(bar)
    });
    const escape = value => String(value??'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
    const storeLogo = key => key ? `<store-logo brand="${escape(key)}"></store-logo>` : '';
    const btn = (action,label,opts='',store='')=>`<button type="button" data-shop="${action}" ${opts}>${storeLogo(store)}${escape(label)}</button>`;
    const heading = (title,symbol) =>
        `<div class="shop-heading"><h2>${symbol?icon(symbol):''}${escape(title)}</h2>${btn('close','×','aria-label="Close '+escape(title)+'"')}</div>`;
    const recipeURL = r=>'/recipe/edit?viewer_user_id='+encodeURIComponent(viewer)+'&url='+encodeURIComponent(r.url)+'#recipe-preview';
    const recipeLabel = r=>escape(r.name) + (r.ai_inferred
        ? ' <span class="shop-inferred">AI-inferred</span>' : '');
    const currency = (cents,unit)=>new Intl.NumberFormat('en-US',{style:'currency',currency:unit}).format(cents/100);
    const price = offer=>offer?.cents==null?'Price unknown':currency(offer.cents,offer.currency);
    let offers = new Map(), ingredients = new Map(), counts = new Map();
    const offerById = id=>offers.get(id);
    const place = ()=>state?.places.find(v=>v.id===state.location);
    const channel = window.BroadcastChannel && new BroadcastChannel('shopping:'+viewer);
    function dialog(title,html,symbol) {
        modal.setAttribute('aria-label',title);
        modal.classList.toggle('shop-location-dialog',symbol==='map-pin');
        modal.classList.toggle('shop-scan-picker',symbol==='camera');
        modal.innerHTML=heading(title,symbol)+'<div class="shop-controls">'+html+'</div>';
        if (!modal.open) modal.showModal();
    }
    async function api(view='',body) {
        const res = await fetch('/api/shopping/workspace?'+new URLSearchParams({viewer_user_id:viewer,view}),{
            cache:'no-store',signal:AbortSignal.timeout(body?.action==='price_refresh'?300000:
                ['recipe_link_add','recipe_unlink','recipe_unlink_preview'].includes(body?.action)?75000:20000),
            ...(body ? {method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':state.csrf},
                body:JSON.stringify({revision:state.revision,list:state.active,...body})}:{}),
        });
        if ([401,403].includes(res.status)) {
            editor?.destroy();
            editor=null;
            window.shoppingReview?.reset();
            close(false);
            modal.close();
            hideProduct();
            scans = [];
            state = null;
            cart.replaceChildren();
            cartButton.querySelector('span').textContent='–';
            cartButton.setAttribute('aria-label','Shopping list');
            storeButton.querySelector('span').textContent='Location';
            storeButton.title='Shopping location';
            storeButton.setAttribute('aria-label',storeButton.title);
            throw Error('Refresh to check your account.');
        }
        const data = await res.json().catch(()=>null);
        if (!data) throw Error('Could not read the shopping response. Reopen the list before retrying.');
        if (!res.ok || !data.ok || data.viewer!==viewer) {
            const error=Error(data.error || 'Unable to open shopping data.');
            error.status=res.status;
            throw error;
        }
        // Header refreshes intentionally omit recipe quantities.
        if (data.rows) data.cartLoaded = view==='cart';
        if (data.balances) {
            const rows=shoppingRows(data);
            if (data.balances.length===rows.length && rows.every((row,i)=>data.balances[i]?.name===(row.display_name||row.name)))
                rows.forEach((row,i)=>row.pantry=data.balances[i]);
            else delete data.balances;
        }
        if (['selection_apply','repair_apply','price_apply','purchase_history','recipe_remove_apply','recipe_servings','recipe_ingredient','recipe_unlink'].includes(body?.action))
            data.marker=res.headers.get('X-Edit-History');
        if(body?.section_moves) {
            const receipt=res.headers.get('X-Edit-History');
            if(receipt?.startsWith('[')) data.moveReceipt=JSON.parse(receipt)[2];
        }
        return data;
    }
    function preserve(container,html) {
        const focus = container.contains(document.activeElement) ? document.activeElement : null;
        const previous = container.querySelector('.shop-scroll');
        // Scrolling through ingredients should not move the recipe list, or vice versa.
        if (container===cart && previous)
            cartScroll.set(previous.dataset.stList || recipeListOption,previous.scrollTop);
        container.innerHTML=html;
        const pane = container.querySelector('.shop-scroll');
        const scroll = container===cart ? cartScroll.get(pane?.dataset.stList || recipeListOption) : previous?.scrollTop;
        let restoring = !!scroll && !!pane, focusing = !!focus;
        const cancel = () => {restoring = focusing = false;};
        if (pane && (restoring || focusing)) {
            for (const type of ['pointerdown','wheel','keydown','touchstart'])
                pane.addEventListener(type,cancel,{once:true,passive:true});
        }
        const restore = () => {
            if (restoring) {
                pane.scrollTop = scroll;
                if (Math.abs(pane.scrollTop-scroll)<1) restoring = false;
            }
            if (focusing) {
                const same = focus.matches('.shop-view-switch') ? container.querySelector('.shop-view-switch') :
                    [...container.querySelectorAll('button,select,input')].find(n=>n.dataset.shop===focus.dataset.shop &&
                    n.dataset.stMode===focus.dataset.stMode && n.dataset.stId===focus.dataset.stId &&
                    n.dataset.id===focus.dataset.id && (n.dataset.stId || n.getAttribute('aria-label')===focus.getAttribute('aria-label')));
                if (same) {
                    same.focus({preventScroll:true});
                    focusing = false;
                } else if (!container.contains(document.activeElement)) container.querySelector('button')?.focus({preventScroll:true});
            }
        };
        restore();
        return restore;
    }
    function checkedState(row) {
        if (state.active!=='current') return row;
        const names = row.id?[row.package_member]:row.members || [row.name];
        if (!names[0]) return row;
        const count = names.filter(name=>localStorage.getItem('item-checked:'+name.trim().toLowerCase().replace(/\s+/g,' '))==='1').length;
        return {checked:count===names.length, mixed:count>0 && count<names.length || names.some(window.ShoppingSelection.mixed)};
    }
    // Never pass a purchase summary to the editor or quantity correction APIs.
    function shoppingRows(data) {
        if (!data.purchases?.length) return data.rows;
        const merged = new Map();
        for (const purchase of data.purchases) {
            const [first,...others]=purchase.positions;
            merged.set(first,purchase);
            for (const i of others) merged.set(i,null);
        }
        return data.rows.map((r,i)=>merged.has(i)?merged.get(i):r).filter(Boolean);
    }
    function cartSummary(data, items) {
        const packages=data.rows.filter(r=>r.id).length;
        return window.ShoppingTotals.countSummary(data.rows.length-packages,items,packages);
    }
    function display(data, force=false) {
        window.workspaceHistory?.update();
        if (editor) return editor.check(data);
        const changed = data.revision!==state?.revision;
        const rowsChanged = data.cartLoaded!==state?.cartLoaded || (drawer===cart && data!==state &&
            (JSON.stringify(data.rows)!==JSON.stringify(state?.rows) ||
             JSON.stringify(data.purchases)!==JSON.stringify(state?.purchases) ||
             JSON.stringify(data.recipe_checks)!==JSON.stringify(state?.recipe_checks) ||
             JSON.stringify(data.recipe_servings)!==JSON.stringify(state?.recipe_servings)));
        if (data!==state) {
            offers = new Map(data.offers.map(v=>[v.id,v]));
            ingredients = new Map();
            for (const v of data.offers) for (const key of v.ingredients) if (!ingredients.has(key)) ingredients.set(key,v);
            counts = new Map(data.rows.filter(r=>r.id).map(r=>[r.id,r.quantity]));
        }
        if (state && (data.active!==state.active || changed)) selection.cancel();
        const notifyComparison=state && (data.active!==state.active || changed);
        state=data;
        if (notifyComparison) window.dispatchEvent(new Event('shopping-snapshot-changed'));
        const rows = shoppingRows(state);
        const n = rows.filter(r=>!checkedState(r).checked).length;
        // The Home tile counts all combined lines on the current list, including checked ones.
        const summary = find('[data-app-home-dashboard] [data-shopping-count]');
        if (summary && state.active==='current') {
            summary.textContent = rows.length;
            summary.nextElementSibling.textContent = rows.length===1 ? 'item ready to review' : 'items ready to review';
        }
        cartButton.querySelector('span').textContent=n>99?'99+':String(n);
        cartButton.setAttribute('aria-label','Shopping list, '+n+' active lines');
        cartButton.title=cartSummary(state,rows.length);
        storeButton.querySelector('span').textContent=data.home;
        storeButton.title=[data.home,methodName(),place()?.label || 'No preference',place()?.address].filter(Boolean).join(' · ');
        storeButton.setAttribute('aria-label','Shopping location, '+storeButton.title);
        // Keep the initial loading/retry controls available. The review is the
        // only view that replaces the cart and supplies its own quantities.
        if (drawer===cart && (changed || rowsChanged || force || !cart.childElementCount)) drawCart();
        else if (drawer!==cart && (changed || rowsChanged || force || !cart.childElementCount)) {
            // A header response has names only. Keep a status for assistive
            // tools, but never render thousands of hidden rows.
            cart.innerHTML = state.cartLoaded ? "" : '<small data-quantity-status>Loading quantities…</small>';
        }
        if (data.cartLoaded) window.shoppingReview?.reconcile(data.active,data.rows);
        if (changed && !product.hidden) drawProduct();
    }
    async function readDrawer() {
        if (drawer!==cart && drawer!==review) return api();
        // The page's ingredient projection doesn't include recipe photos or servings.
        const initial=drawer===cart && !showingRecipes && !state?.cartLoaded && state?.active==='current'
            && !state.rows.some(r=>r.id) && window.shoppingList?.takeInitialAmounts?.();
        if (initial) {
            const [header,groups]=await Promise.all([api(),initial]);
            if (groups && !header.purchases?.length && header.revision===state?.revision && header.rows.length===groups.length &&
                header.rows.every((r,i)=>r.name===groups[i].name && groups[i].quantity_id &&
                    JSON.stringify(r.members||[r.name])===JSON.stringify(groups[i].members))) {
                return {...header,cartLoaded:true,balances:groups.map(row=>row.pantry),rows:header.rows.map((row,i)=>({...row,...groups[i]}))};
            }
        }
        return api('cart');
    }
    async function refresh() {
        if (busy) return;
        const id = ++generation;
        const pending = cart.querySelector('[data-quantity-status]');
        if (drawer===cart && pending) pending.textContent=showingRecipes?'Loading recipes…':'Loading quantities…';
        try {
            const data=await readDrawer();
            // Changes to a recipe can leave every line in the active saved list unchanged.
            if (generation===id) display(data,showingRecipes && (!!pending || data.active!=='current'));
        } catch (error) {
            if (generation!==id) return;
            if (!state) cart.innerHTML=heading('Shopping list')+'<div class="shop-controls">Unable to load your list.'+btn('retry','Retry')+'</div>';
            else if (drawer===cart) {
                let status = cart.querySelector('[data-quantity-status]');
                if (!status) {
                    status = document.createElement('small');
                    status.dataset.quantityStatus = '';
                    (cart.querySelector('.shop-controls') || cart).prepend(status);
                }
                status.innerHTML='Could not load quantities. '+btn('retry','Retry');
            }
            if (editor) editor.failed(error.message);
            else if (drawer===cart) message(error.message);
        }
    }
    async function write(body, onError) {
        if (busy || !state) return;
        busy=true;
        generation++;
        try {
            const data=await api(drawer===cart || body.action==='create_list'?'cart':'',body);
            // Older servers return a header-only response to a successful write.
            if (data.cartLoaded && data.active==='current' && data.rows.some(r=>!r.id) &&
                !data.rows.some(r=>r.totals || r.amount!=null)) data.cartLoaded=false;
            display(data);
            channel?.postMessage('changed');
            if (!['preferences','create_list'].includes(body.action)) window.dispatchEvent(new Event('recipe-cart-changed'));
            if (body.action==='quantity' && data.active==='current')
                window.refreshLazySection?.('recipe-view',{cacheBust:true});
            return true;
        } catch (error) {
            if (onError) onError(error.message);
            else message(error.message+' Check the current list before retrying.');
            try { display(await api(drawer===cart?'cart':'')); } catch { /* Leave existing quantities unchanged. */ }
            return false;
        } finally {
            busy=false;
            if (drawer===cart && state && !state.cartLoaded) refresh();
        }
    }
    const methodName = (m=state.method) => m==='pickup'?'Pickup':'Delivery';
    function methodControls() {
        return `<div class="shop-flex shop-method" role="group" aria-label="Shopping method">${['pickup','delivery'].map(m=>
            `<button type="button" data-shop="${m}" aria-pressed="${state.method===m}">${icon(m==='pickup'?'shopping':'delivery')}${methodName(m)}</button>`).join('')}</div>`;
    }
    function step(n,id='',name='package') {
        const attrs = `data-id="${escape(id)}"`;
        return `<div class="shop-step">${btn('minus','−',attrs+' aria-label="Decrease '+escape(name)+'" '+(!id&&n===1?'disabled':''))}
            <output>${n}</output>${btn('plus','+',attrs+' aria-label="Increase '+escape(name)+'" '+(n>=9999?'disabled':''))}</div>`;
    }
    function cartQuantity(row) {
        if (row.id || !state.cartLoaded) return null;
        if (window.ShoppingTotals && (row.primary || row.totals?.length || row.qualification || row.sources?.length)) {
            return window.ShoppingTotals.breakdown(row,state.active,true);
        }
        // A browser may get the new static files while the server still sends
        // a single formatted amount. Preserve it without guessing source rows.
        const values = row.totals?.length ? row.totals : [row.amount];
        const lines = values.filter(value=>value!=null && String(value).trim()).map(value=>`<b>${escape(value)}</b>`).join('');
        const note = row.qualification || (lines?'':'Amount unspecified');
        return {amount:`<span class="st-lines">${lines}${note?`<em>${escape(note)}</em>`:''}</span>`};
    }
    const recipeListOption = '__current_recipes__';
    // Expanded recipes show all ingredients, one change category, or the pending reset selection.
    const expandedRecipes = new Map();
    const pendingResets = new Map();
    // The list-wide review temporarily overrides each recipe's own expansion and filter.
    let recipeReview=null;
    function listSelector() {
        const options = state.lists.map(list=>{
            const selected = !showingRecipes && list.id===state.active;
            const option = `<option value="${escape(list.id)}" ${selected?'selected':''}>${escape(list.name)}</option>`;
            return list.id==='current' ? option+`<option value="${recipeListOption}" ${showingRecipes?'selected':''}>Current recipe list</option>` : option;
        });
        return `<select data-shop="list" aria-label="Active shopping list">${options.join('')}</select>`;
    }
    function contributingRecipes(rows) {
        const recipes = new Map();
        for (const row of rows) {
            for (const source of row.sources || row.parts || []) {
                const url = window.ShoppingTotals.recipeUrl(source);
                if (!url || source.manual || source.addition) continue;
                const parsed = new URL(url);
                const key = parsed.protocol+'//'+parsed.host+parsed.pathname.replace(/\/+$/,'')+parsed.search;
                const extra = source.kind==='recipe_extra' || source.recipe_extra;
                const planned = !extra && (source.kind==='meal_plan' || !!source.plan_ref || !!source.origin);
                const label = (planned ? source.label?.replace(/^Meal plan: /,'') : source.label) || 'Untitled recipe';
                const recipe = recipes.get(key) || {key,url,label,items:new Map(),planned:false};
                if (!planned && !extra) Object.assign(recipe,{url,label});
                if (planned) recipe.planned=true;
                // A shopping row can contain several recipes, manual extras and
                // multiple measurements from the same recipe. Keep only its own.
                if (!recipe.items.has(row)) recipe.items.set(row,[]);
                recipe.items.get(row).push(source);
                recipes.set(key,recipe);
            }
        }
        return [...recipes.values()].sort((a,b)=>a.label.localeCompare(b.label));
    }
    function recipeAmount(source) {
        const amount=String(source.display_quantity || source.quantity || '').trim();
        if (!amount) return '<span class="shop-unspecified">Amount unspecified</span>';
        const note=source.note && source.note!=='Check amount or unit' ? `<small>${escape(source.note)}</small>` : '';
        return escape(amount)+note;
    }
    const resetIcon='<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 4v6h6M3.5 10a9 9 0 1 1 .7 6"/></svg>';
    const filterIcon='<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18l-7 8v5l-4 2v-7z"/></svg>';
    const changeLabels={added:'Added',removed:'Removed',changed:'Changed'};
    function recipeChangeCounts(changes,id,label) {
        if (!changes.length) return '';
        const buttons=Object.keys(changeLabels).map(status=>{
            const count=changes.filter(c=>c.status===status).length;
            return count ? `<button type="button" data-shop="recipe-filter" data-change-count="${status}" data-count="${count}"
                aria-controls="${id}" aria-pressed="false"
                aria-label="${count} ${status} ingredient${count===1?'':'s'} for ${escape(label)}">${count} ${status}</button>` : '';
        }).join(' ');
        return `<div class="shop-recipe-changes" id="${id}-changes">${buttons}
            <button type="button" data-shop="recipe-selected" data-selection-count aria-controls="${id}" hidden>
                <svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>
                <span></span>
            </button>
            <button type="button" data-shop="recipe-all" aria-controls="${id}"
                aria-label="Show all ingredients for ${escape(label)}" hidden>Show all</button>
        </div>`;
    }
    function ingredientChange(recipe,change) {
        if (!change) return '';
        const {status,original}=change;
        const label=changeLabels[status];
        const action={added:'Undo addition',removed:'Restore',changed:'Reset'}[status];
        const description=status==='added'?'Undo adding '+change.name+' to '+recipe.label:
            action+' '+change.name+' for '+recipe.label;
        const hint=status==='added'?'Remove this shopping-only ingredient':'Restore '+original;
        return `<dd class="shop-ingredient-change">
            <span>${label}</span>${status==='changed'?`<small>Was ${escape(original)}</small>`:''}
            <button type="button" data-shop="ingredient-reset" data-change="${escape(change.id)}"
                title="${escape(hint)}" aria-label="${escape(description)}">
                ${resetIcon}${action}
            </button>
        </dd>`;
    }
    function resetChoice(recipe,change) {
        return `<label class="shop-reset-choice"><input type="checkbox" data-reset-choice
            value="${escape(change.id)}" data-original="${escape(change.original)}"
            aria-label="Select ${escape(change.name)} for reset in ${escape(recipe.label)}">${escape(change.name)}</label>`;
    }
    function recipeIngredient(recipe,row,sources,change) {
        const name=escape(row.display_name || row.name);
        const key=row.pantry?.key || row.key;
        const amount=sources.map(recipeAmount).join(' + ');
        if (!key) return `<div><dt>${name}</dt><dd>${amount}</dd></div>`;
        const label=escape(recipe.label);
        const value=sources.length===1 ? `data-value="${escape(sources[0].quantity)}"` : '';
        return `<div data-ingredient="${escape(key)}" ${change?`data-change-status="${change.status}"`:''}><dt>${change?resetChoice(recipe,change):name}</dt><dd>
            <button type="button" data-shop="ingredient-quantity" ${value} title="Edit quantity"
                aria-label="Edit quantity of ${name} for ${label}">
                <span>${amount}</span><span class="shop-ingredient-icon shop-control" aria-hidden="true">${icon('edit')}</span>
            </button>
            <button type="button" class="shop-ingredient-icon shop-control" data-shop="ingredient-remove" title="Remove ingredient"
                aria-label="Remove ${name} from ${label} on this shopping list">${icon('trash')}</button>
        </dd>${ingredientChange(recipe,change)}</div>`;
    }
    function recipePhoto(src) {
        const image=src && /^(?:\/(?!\/)|https:\/\/)/i.test(src)
            ? `<img src="${escape(src)}" width="58" height="58" loading="lazy" decoding="async" referrerpolicy="no-referrer" alt="">` : '';
        return `<span class="shop-recipe-photo" aria-hidden="true">${icon('recipes')}${image}</span>`;
    }
    function recipeRow(recipe,index,servings) {
        const open=expandedRecipes.has(recipe.key);
        const id='shopRecipeIngredients-'+index;
        const count=recipe.items.size;
        const label=count+' '+(count===1?'ingredient':'ingredients');
        const info=servings?.[recipe.url];
        const changes=info?.changes || [];
        const summary=recipeChangeCounts(changes,id,recipe.label);
        const active=new Map(changes.filter(c=>c.status!=='removed').map(c=>[c.name,c]));
        const items=[...recipe.items].map(([row,sources])=>
            recipeIngredient(recipe,row,sources,active.get(row.display_name || row.name))).join('');
        const removed=changes.filter(c=>c.status==='removed').map(c=>
            `<div data-change-status="removed"><dt>${resetChoice(recipe,c)}</dt><dd>${escape(c.original)}</dd>
                ${ingredientChange(recipe,c)}</div>`).join('');
        return `<li>${recipePhoto(info?.thumbnail)}
            <div class="shop-recipe-title">${window.ShoppingTotals.sourceLink(recipe,true)}
                <button type="button" class="shop-control" data-shop="recipe-ingredients" data-id="${escape(recipe.key)}"
                    ${summary?`aria-describedby="${id}-changes"`:''}
                    aria-controls="${id}" aria-expanded="${open}" aria-label="${label} for ${escape(recipe.label)}">
                    ${icon('leaf')}<span>${label}${recipe.planned?' · Meal plan':''}</span>
                </button>
                <small class="shop-review-portion"></small>
            </div>
            ${servingControl(recipe,info)}
            <button type="button" class="shop-control" data-shop="remove-recipe" data-url="${escape(recipe.url)}"
                title="Remove from shopping list" aria-label="Remove ${escape(recipe.label)} from current shopping list">
                ${icon('trash')}<span>Remove recipe</span>
            </button>
            ${summary}
            <div class="shop-recipe-ingredients" id="${id}" data-url="${escape(recipe.url)}"
                data-version="${escape(info?.version)}" ${open?'':'hidden'}>
                <span class="shop-recipe-actions">
                    <button type="button" class="shop-control shop-primary" data-shop="ingredient-add" aria-label="Add ingredient to ${escape(recipe.label)}">
                        ${icon('plus')} <span>Add ingredient</span>
                    </button>
                    <button type="button" class="shop-control" data-shop="recipe-reset" aria-label="Reset ingredients for ${escape(recipe.label)}"
                        title="Restore original ingredients at the current servings">
                        ${resetIcon} <span>Reset all</span>
                    </button>
                    <button type="button" class="shop-control" data-shop="recipe-category-reset" hidden>
                        ${resetIcon} <span></span>
                    </button>
                </span>
                ${changes.length?`<span class="shop-recipe-actions shop-reset-selection" hidden>
                    <button type="button" data-shop="recipe-selection-clear" title="Clear selections in all categories for this recipe">Clear selection</button>
                    <button type="button" data-shop="recipe-selection-reset">${resetIcon} <span></span></button>
                    <small role="status" hidden></small>
                </span>
                <span class="shop-reset-tools">
                    <label class="shop-reset-choice shop-reset-visible">
                        <input type="checkbox" data-reset-visible>
                        <span></span><small></small>
                    </label>
                    <button type="button" data-shop="recipe-selected" aria-controls="${id}" aria-pressed="false"
                        aria-label="Show selected ingredients for ${escape(recipe.label)}" hidden>
                        ${filterIcon} Show selected
                    </button>
                </span>`:''}
                <dl>${items}${removed}</dl>
            </div>
        </li>`;
    }
    function visibleResetChoices(panel) {
        return [...panel.querySelectorAll('[data-change-status]:not([hidden]) [data-reset-choice]')];
    }
    function categoryChoices(status,root=cart) {
        // Include collapsed recipes and rows outside the active ingredient filter.
        return [...root.querySelectorAll(`[data-change-status="${status}"] [data-reset-choice]`)];
    }
    function updateResetToggle(toggle,choices) {
        const checked=choices.filter(box=>box.checked).length;
        toggle.checked=checked>0 && checked===choices.length;
        toggle.indeterminate=checked>0 && checked<choices.length;
        return checked;
    }
    function showResetSelection(panel,ids,view) {
        const toolbar=panel.querySelector('.shop-reset-selection');
        if (!toolbar) return;
        const review=panel.querySelector('[data-shop=recipe-selected]');
        review.hidden=!ids;
        review.setAttribute('aria-pressed',String(view==='selected'));
        const visible=visibleResetChoices(panel);
        const recipeName=panel.closest('li').querySelector('a').textContent;
        const toggle=panel.querySelector('[data-reset-visible]');
        const row=toggle.closest('label');
        // The review uses the same checkbox, scoped to this recipe's visible changes.
        const group=panel.querySelector(recipeReview?'.shop-recipe-actions':'.shop-reset-tools');
        if (row.parentElement!==group) group.prepend(row);
        row.hidden=!visible.length;
        const checked=updateResetToggle(toggle,visible);
        const scope=!recipeReview?' visible':Object.hasOwn(changeLabels,view)?' '+view:'';
        const action=(toggle.checked?'Deselect all':'Select all')+scope;
        const choiceLabel=action+' ingredients for reset in '+recipeName;
        const count=`${checked} of ${visible.length} selected`;
        toggle.setAttribute('aria-label',choiceLabel);
        row.querySelector('span').textContent=recipeReview?'All':action;
        row.querySelector('small').textContent=count;
        row.title=recipeReview?choiceLabel+' · '+count:'';
        panel.querySelector('.shop-recipe-actions').hidden=!recipeReview && !!ids;
        toolbar.hidden=!ids || (!!recipeReview && view!=='selected');
        if (!ids) return;
        const reset=toolbar.querySelector('[data-shop=recipe-selection-reset]');
        const label=`Reset selected (${ids.size})`;
        reset.querySelector('span').textContent=label;
        reset.setAttribute('aria-label',label+' for '+recipeName);
        const hidden=ids.size-checked;
        const notice=toolbar.querySelector('small');
        notice.hidden=!hidden;
        notice.textContent=hidden?`${hidden} selected outside this filter`:'';
    }
    function updateSelectionSummary() {
        const categories=cart.querySelector('.shop-reset-categories');
        if (!categories) return;
        let count=0, available=0;
        for (const toggle of categories.querySelectorAll('[data-reset-category]')) {
            const status=toggle.dataset.resetCategory;
            const choices=categoryChoices(status);
            const label=toggle.closest('label');
            toggle.closest('.shop-change-category').hidden=!choices.length;
            const checked=updateResetToggle(toggle,choices);
            const action=toggle.checked?'Deselect':'Select';
            label.querySelector('small').textContent=`${checked} of ${choices.length}`;
            label.title=`${action} all ${status} ingredients across all recipes`;
            toggle.setAttribute('aria-label',`${label.title}, ${checked} of ${choices.length} selected`);
            available+=choices.length;
            count+=checked;
        }
        categories.hidden=!available;
        categories.querySelector('[data-shop=select-all-changes]').setAttribute('aria-disabled',String(count===available));
        const bar=cart.querySelector('.shop-selection-total');
        const recipes=pendingResets.size;
        bar.hidden=!count;
        if (!count && recipeReview?.filter==='selected') setRecipeReview(null);
        if (!count) return;
        bar.querySelector('b').textContent=`${count} ingredient${count===1?'':'s'} selected`;
        bar.querySelector('small').textContent=recipes===1?'In 1 recipe':`Across ${recipes} recipes`;
    }
    function syncRecipeSelection(panel) {
        const {url,version}=panel.dataset;
        const ids=new Set([...panel.querySelectorAll('[data-reset-choice]:checked')].map(box=>box.value));
        if (ids.size) pendingResets.set(url,{version,ids});
        else pendingResets.delete(url);
        setRecipeView(panel.closest('li').querySelector('[data-shop=recipe-ingredients]'));
    }
    function retainSelectionsAfterEdit(url,version,resetIds=[],category) {
        const picks=pendingResets.get(url);
        if (!picks || picks.version!==version) return;
        for (const id of resetIds) picks.ids.delete(id);
        if (picks.ids.size) picks.afterEdit={category};
        else pendingResets.delete(url);
    }
    function setResetChoices(choices,checked) {
        const panels=new Set();
        for (const box of choices) {
            if (box.checked===checked) continue;
            box.checked=checked;
            panels.add(box.closest('.shop-recipe-ingredients'));
        }
        for (const panel of panels) syncRecipeSelection(panel);
        updateSelectionSummary();
    }
    function clearAllSelections() {
        setResetChoices(cart.querySelectorAll('[data-reset-choice]:checked'),false);
        cart.querySelector('.shop-change-category:not([hidden]) [data-reset-category]')?.focus({preventScroll:true});
    }
    function clearResetSelection(button) {
        const panel=button.closest('.shop-recipe-ingredients');
        const first=panel.querySelector('div:not([hidden]) > dt [data-reset-choice]:checked');
        pendingResets.delete(panel.dataset.url);
        setRecipeView(button.closest('li').querySelector('[data-shop=recipe-ingredients]'));
        updateSelectionSummary();
        (first || panel.querySelector('[data-shop=ingredient-add]')).focus({preventScroll:true});
    }
    function reviewCount(total,filter) {
        return total+' '+(filter==='changes' && total===1?'change':filter);
    }
    function setRecipeView(toggle,view=expandedRecipes.get(toggle.dataset.id)) {
        const recipe=toggle.closest('li');
        const panel=recipe.querySelector('.shop-recipe-ingredients');
        const {url,version}=panel.dataset;
        // Collapsing only changes visibility. Discard picks if the recipe itself changed.
        if (pendingResets.get(url)?.version!==version) pendingResets.delete(url);
        const ids=pendingResets.get(url)?.ids;
        // Sync even hidden recipes so the category checkboxes and reset previews include them.
        for (const box of panel.querySelectorAll('[data-reset-choice]')) {
            box.checked=!!ids?.has(box.value);
        }
        const rows=[...panel.querySelectorAll('dl > div')];
        if (recipeReview) view=recipeReview.filter;
        const matches=view==='selected' ? row=>row.querySelector('[data-reset-choice]:checked') :
            view==='changes' ? row=>row.hasAttribute('data-change-status') :
            row=>row.dataset.changeStatus===view;
        recipe.hidden=false;
        if (recipeReview) {
            const total=rows.filter(matches).length;
            recipe.hidden=!total;
            if (!total) return panel;
            const portion=recipePortion(recipe);
            recipe.querySelector('.shop-review-portion').textContent=reviewCount(total,view)+(portion?' · '+portion:'');
        } else {
            // Clearing or resetting the last match returns to the full recipe.
            if (view && view!=='all' && !rows.some(matches)) view='all';
            if (view) expandedRecipes.set(toggle.dataset.id,view);
            else expandedRecipes.delete(toggle.dataset.id);
        }
        const count=recipe.querySelector('[data-selection-count]');
        if (count) {
            count.hidden=!!view || !ids;
            if (!count.hidden) {
                const label=`${ids.size} selected`;
                count.querySelector('span').textContent=label;
                count.setAttribute('aria-label',`Show ${label} ingredient${ids.size===1?'':'s'} for ${recipe.querySelector('a').textContent}`);
            }
        }
        toggle.setAttribute('aria-expanded',String(!!view));
        panel.hidden=!view;
        const filtered=view && view!=='all';
        for (const row of rows) row.hidden=filtered && !matches(row);
        const categoryReset=panel.querySelector('[data-shop=recipe-category-reset]');
        const reset=panel.querySelector('[data-shop=recipe-reset]');
        reset.hidden=!!filtered && !recipeReview;
        reset.querySelector('span').textContent=recipeReview?'Reset recipe':'Reset all';
        categoryReset.hidden=!!recipeReview || !Object.hasOwn(changeLabels,view);
        for (const button of recipe.querySelectorAll('[data-change-count]')) {
            const active=button.dataset.changeCount===view;
            button.setAttribute('aria-pressed',String(active));
            if (active) {
                const count=Number(button.dataset.count);
                const label={added:`Undo ${count} addition${count===1?'':'s'}`,removed:`Restore ${count} removed`,
                    changed:`Reset ${count} changed`}[view];
                categoryReset.querySelector('span').textContent=label;
                const noun=view==='added'?'':count===1?' ingredient':' ingredients';
                categoryReset.setAttribute('aria-label',label+noun+' for '+recipe.querySelector('a').textContent);
            }
        }
        const showAll=recipe.querySelector('[data-shop=recipe-all]');
        if (showAll) showAll.hidden=!filtered;
        showResetSelection(panel,ids,view);
        return panel;
    }
    function renderRecipeViews(host) {
        const filter=recipeReview?.filter;
        if (filter) host.dataset.recipeReview=filter;
        else delete host.dataset.recipeReview;
        const button=cart.querySelector('[data-shop=review-selections]');
        button.innerHTML=filter==='selected'?cartArrow+' Show all recipes':filterIcon+' Show selected';
        for (const show of cart.querySelectorAll('[data-shop=show-changes]')) {
            show.setAttribute('aria-pressed',String(show.dataset.changeView===filter));
        }
        for (const panel of host.querySelectorAll('.shop-recipe-ingredients')) {
            const recipe=panel.closest('li');
            if (filter || recipe.hidden || !panel.hidden || pendingResets.has(panel.dataset.url)) {
                const toggle=recipe.querySelector('[data-shop=recipe-ingredients]');
                const remove=recipe.querySelector('[data-shop=remove-recipe]');
                // Keep a single remove action, with a full label beside Add ingredient in the review.
                if (filter) panel.querySelector('.shop-recipe-actions').append(remove);
                else if (remove.parentElement!==recipe) {
                    const servings=recipe.querySelector('.shop-recipe-servings');
                    (servings || toggle.parentElement).after(remove);
                }
                setRecipeView(toggle);
            }
        }
        const summary=cart.querySelector('.shop-category-review');
        summary.hidden=!filter || filter==='selected';
        if (!summary.hidden) {
            const recipes=host.querySelectorAll('li:not([hidden])').length;
            const count=host.querySelectorAll('li:not([hidden]) [data-change-status]:not([hidden])').length;
            summary.querySelector('[role=status]').textContent=`${reviewCount(count,filter)} in ${recipes} recipe${recipes===1?'':'s'}`;
        }
    }
    function setRecipeReview(filter) {
        const host=cart.querySelector('.shop-recipes');
        // Switching directly between reviews should still return to the original list position.
        const scrollTop=recipeReview?.scrollTop ?? host.scrollTop;
        recipeReview=filter && filter!==recipeReview?.filter ? {filter,scrollTop} : null;
        renderRecipeViews(host);
        host.scrollTop=recipeReview?0:scrollTop;
    }
    function visibleReviewChoices() {
        return [...cart.querySelectorAll('[data-recipe-review] li:not([hidden]) [data-change-status]:not([hidden]) [data-reset-choice]')];
    }
    function rememberReviewFocus(trigger) {
        if (!recipeReview) return;
        // Removing a recipe or resetting everything shown for it takes its row out of the review.
        if (trigger.matches('[data-shop=remove-recipe],[data-shop=recipe-reset],[data-shop=recipe-selection-reset]')) {
            const rows=trigger.closest('ul').querySelectorAll('li:not([hidden])');
            recipeReview.focusAfterEdit={removedIndex:[...rows].indexOf(trigger.closest('li'))};
            return;
        }
        if (trigger.dataset.shop==='ingredient-add') {
            const panel=trigger.closest('.shop-recipe-ingredients');
            const before=new Set([...panel.querySelectorAll('[data-ingredient]')].map(row=>row.dataset.ingredient));
            recipeReview.focusAfterEdit={addedTo:panel.dataset.url,before};
            return;
        }
        const box=trigger.closest('[data-change-status]')?.querySelector('[data-reset-choice]');
        if (box) recipeReview.focusAfterEdit={id:box.value,index:visibleReviewChoices().indexOf(box)};
    }
    function nextReviewChoice(current) {
        // Clearing a recipe hides the entire row, so move focus to another recipe's checkbox.
        const choices=current.matches('[data-reset-visible]') ?
            [...cart.querySelectorAll('[data-recipe-review] li:not([hidden]) [data-reset-visible]')] :
            visibleReviewChoices();
        const index=choices.indexOf(current);
        return choices[index+1] || choices[index-1] || cart.querySelector('.shop-change-category:not([hidden]) [data-reset-category]');
    }
    function toggleRecipeIngredients(button) {
        const toggle=button.closest('li').querySelector('[data-shop=recipe-ingredients]');
        const current=expandedRecipes.get(toggle.dataset.id);
        const status=button.dataset.shop==='recipe-selected'?'selected':button.dataset.changeCount;
        let view='all';
        if (button===toggle && current) view=null;
        else if (status && status!==current) view=status;
        const panel=setRecipeView(toggle,view);
        if (button.hidden) toggle.focus({preventScroll:true});
        if (view) {
            const target=status ? panel.querySelector('dl > div:not([hidden])') : panel.firstElementChild;
            target?.scrollIntoView({block:'nearest'});
        }
    }
    const cartArrow='<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h16m-7-7 7 7-7 7"/></svg>';
    function cartHeader({loading=false,itemCount=''}) {
        const title=showingRecipes?'Recipes in cart':'Shopping list';
        const action=showingRecipes?'view-shopping-list':'view-recipes';
        const label=showingRecipes?'View shopping list':'View recipes in cart';
        return `<div class="shop-cart-header">
            <h2>${title} <span class="shop-cart-count ${showingRecipes?'shop-recipe-count':'shop-item-count'}" role="status">${itemCount}</span></h2>
            <button type="button" class="shop-control" data-shop="close" aria-label="Close ${title}">${icon('x')}</button>
            <div class="shop-count-summary">${showingRecipes||!state.cartLoaded?'':cartSummary(state,itemCount)}</div>
            <div class="shop-cart-nav">
                <div class="shop-cart-picker shop-control">
                    ${icon('shopping-cart')} My Shopping List ${loading?'':listSelector()}
                </div>
                <button type="button" class="shop-view-switch shop-control" data-shop="${action}" ${loading?'disabled':''}>
                    ${icon(showingRecipes?'clipboard-checklist':'recipes')}${label}
                </button>
            </div>
        </div>`;
    }
    async function drawRecipes(loading=false) {
        const restore = preserve(cart,cartHeader({loading})+`
            <div class="shop-reset-categories" role="group" aria-label="Ingredient changes across all recipes" hidden>
                <div class="shop-selection-heading">
                    <button type="button" data-shop="show-changes" data-change-view="changes" aria-controls="shopRecipeList"
                        aria-pressed="false" title="Show added, removed, and changed ingredients across all recipes">${filterIcon} Show all changes</button>
                    <button type="button" data-shop="select-all-changes" aria-label="Select all changes"
                        title="Select added, removed, and changed ingredients across all recipes">Select all</button>
                    <button type="button" data-shop="reset-all-changes" aria-label="Reset all changes"
                        title="Review and reset every ingredient change across all recipes">${resetIcon} Reset all</button>
                </div>
                ${Object.entries(changeLabels).map(([status,label])=>`
                    <div class="shop-change-category">
                        <label class="shop-reset-choice">
                            <input type="checkbox" data-reset-category="${status}">
                            <span>${label}</span><small></small>
                        </label>
                        <button type="button" data-shop="show-changes" data-change-view="${status}"
                            aria-controls="shopRecipeList" aria-pressed="false" aria-label="Show only ${status} ingredients across all recipes"
                            title="Show only ${status} ingredients across all recipes">Show</button>
                        <button type="button" data-shop="reset-change-category" data-category="${status}"
                            aria-label="Reset all ${status} ingredients across all recipes"
                            title="Review and reset all ${status} ingredients across all recipes">Reset</button>
                    </div>`).join('')}
                <div class="shop-category-review" hidden>
                    <span role="status"></span>
                    <button type="button" data-shop="show-all-recipes" aria-controls="shopRecipeList">${cartArrow} Show all recipes</button>
                </div>
            </div>
            <div class="shop-selection-total" hidden>
                <div class="shop-selection-heading">
                    <span role="status" aria-atomic="true"><b></b><small></small></span>
                    <button type="button" data-shop="clear-all-selections"
                        title="Deselect ingredients in every recipe without changing shopping quantities">Clear all selections</button>
                </div>
                <button type="button" data-shop="review-selections" aria-controls="shopRecipeList"></button>
                <button type="button" data-shop="reset-all-selected">${resetIcon} Reset all selected</button>
            </div>
            <div class="shop-scroll shop-recipes" id="shopRecipeList"><p role="status" ${loading?'data-quantity-status':''}>Loading recipes…</p></div>
            <div class="shop-recipe-note">
                <svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.1"/></svg>
                Changes here only affect shopping quantities.
            </div>`);
        if (loading) return;
        const host = cart.querySelector('.shop-recipes');
        // Use all rows, independent of the pantry filter. From a saved list,
        // read the current source index without changing the shopping destination.
        let rows, servings, summary;
        if (state.active==='current' && state.cartLoaded && state.recipe_servings) {
            rows=shoppingRows(state);
            servings=state.recipe_servings;
            summary=cartSummary(state,rows.length);
        } else {
            try {
                const index=await api('',{action:'selection_index',list:'current'});
                rows=index.groups;
                servings=index.recipe_servings;
                summary=window.ShoppingTotals.countSummary(index.ingredient_count,rows.length,index.package_count);
            } catch {
                if (host.isConnected) host.innerHTML='<p role="alert">Could not load recipes.</p>'+btn('retry-recipes','Retry');
                return;
            }
            if (!host.isConnected) return;
        }
        const recipes = contributingRecipes(rows);
        cart.querySelector('.shop-count-summary').textContent=summary;
        cart.querySelector('.shop-recipe-count').textContent=recipes.length;
        if (pendingResets.size) {
            const current=new Set(recipes.map(recipe=>recipe.url));
            for (const [url,picks] of pendingResets) {
                if (!current.has(url)) pendingResets.delete(url);
                else if (picks.afterEdit) {
                    // A local edit changed the recipe version. Keep only changes that still exist.
                    const info=servings?.[url];
                    const ids=new Set((info?.changes || []).filter(c=>c.status!==picks.afterEdit.category && picks.ids.has(c.id))
                        .map(c=>c.id));
                    if (ids.size) pendingResets.set(url,{version:info.version,ids});
                    else pendingResets.delete(url);
                }
            }
        }
        const focusAfterEdit=recipeReview?.focusAfterEdit;
        if (!recipes.length) {
            recipeReview=null;
            host.innerHTML='<p role="status">No recipes contribute to the current shopping list.</p>';
            if (focusAfterEdit) cart.querySelector('[data-shop=view-shopping-list]').focus();
            return;
        }
        const hasServings=recipes.some(recipe=>servings?.[recipe.url]?.servings!=null);
        host.innerHTML=`${state.active==='current'?window.ShoppingTotals?.recipeChecks?.(state.recipe_checks)||'':''}<div class="shop-recipe-headings">
            <span>Image</span>
            <span>Recipe</span>
            ${hasServings?'<span>Servings</span>':''}
            <span>Remove</span>
        </div><ul>${recipes.map((recipe,i)=>recipeRow(recipe,i,servings)).join('')}</ul>`;
        renderRecipeViews(host);
        updateSelectionSummary();
        restore();
        // A reset or refresh can remove the last change being reviewed.
        if (recipeReview && !host.querySelector('li:not([hidden])')) setRecipeReview(null);
        if (focusAfterEdit) {
            // A removal can move a row to Removed or drop a shopping-only addition entirely.
            if (recipeReview) delete recipeReview.focusAfterEdit;
            const {id,index,addedTo,before,removedIndex}=focusAfterEdit;
            if (removedIndex!==undefined) {
                const links=host.querySelectorAll('li:not([hidden]) .shop-recipe-title a');
                (links[removedIndex] || links[removedIndex-1] || links[0])?.focus();
                return;
            }
            // Re-adding the last removed ingredient can close the category review.
            if (addedTo && recipeReview) {
                const panel=[...host.querySelectorAll('li:not([hidden]) .shop-recipe-ingredients')]
                    .find(el=>el.dataset.url===addedTo);
                if (panel) {
                    // The shopping list can normalize names when combining a shared ingredient.
                    const added=[...panel.querySelectorAll('[data-ingredient]:not([hidden])')]
                        .find(row=>!before.has(row.dataset.ingredient));
                    (added?.querySelector('[data-shop=ingredient-quantity]') || panel.querySelector('[data-shop=ingredient-add]')).focus();
                    return;
                }
            }
            const choices=visibleReviewChoices();
            const edited=choices.find(box=>box.value===id);
            const quantity=edited?.closest('[data-ingredient]')?.querySelector('[data-shop=ingredient-quantity]');
            const fallback=cart.querySelector('.shop-reset-categories:not([hidden]) [data-change-view=changes]');
            (quantity || edited || choices[index] || choices[index-1] || fallback || host.querySelector('[data-shop=recipe-ingredients]'))?.focus();
        }
    }
    function servingControl(recipe,info) {
        if (!info) return '';
        const isScale=info.servings==null;
        const value=isScale?info.scale:info.servings;
        const label=isScale?'Recipe scale':'Servings';
        const name=escape(recipe.label);
        const step=isScale?0.5:1;
        return `<div class="shop-recipe-servings" data-url="${escape(recipe.url)}" data-version="${escape(info.version)}" data-field="${isScale?'scale':'servings'}">
            ${isScale?'<span>Recipe scale (×)</span>':''}
            <div class="shop-step">
                <button type="button" class="shop-control" data-shop="recipe-step" data-delta="-${step}" aria-label="Decrease ${label.toLowerCase()} for ${name}" ${value<=step?'disabled':''}>${icon('minus')}</button>
                <input type="number" inputmode="decimal" min="0" step="any" value="${escape(value)}" aria-label="${label} for ${name}">
                <button type="button" class="shop-control" data-shop="recipe-step" data-delta="${step}" aria-label="Increase ${label.toLowerCase()} for ${name}">${icon('plus')}</button>
            </div>
            <small role="alert"></small>
        </div>`;
    }
    async function changeServings(control,delta=0) {
        // Disabling a focused number field on Enter can also fire its change event.
        if (control.getAttribute('aria-busy')==='true') return;
        const input=control.querySelector('input');
        const errorText=control.querySelector('[role=alert]');
        errorText.textContent='';
        const previous=Number(input.defaultValue);
        const value=Number((input.valueAsNumber+delta).toPrecision(12));
        if (busy || !Number.isFinite(value) || value<=0) {
            input.value=previous;
            if (!busy) errorText.textContent='Enter a number greater than zero.';
            return;
        }
        input.value=value;
        if (value===previous) return;
        const {url,field,version}=control.dataset;
        const focused=control.contains(document.activeElement) ? document.activeElement : null;
        busy=true;
        generation++;
        control.setAttribute('aria-busy','true');
        const controls=cart.querySelectorAll('.shop-recipes button:enabled, .shop-recipes input, [data-shop=list], [data-shop=view-shopping-list]');
        controls.forEach(el=>el.disabled=true);
        try {
            const saved=await api('',{action:'recipe_servings',list:'current',url,version,[field]:value});
            retainSelectionsAfterEdit(url,version);
            busy=false;
            await window.shoppingWorkspace.selectionSaved(saved);
        } catch (error) {
            busy=false;
            input.value=previous;
            if (error.status===409) {
                message(error.message);
                await refresh();
            } else errorText.textContent=error.message;
        } finally {
            controls.forEach(el=>el.disabled=false);
            control.removeAttribute('aria-busy');
        }
        if (focused && document.activeElement===document.body) {
            const row=[...cart.querySelectorAll('.shop-recipe-servings')].find(el=>el.dataset.url===url);
            const step=focused.dataset.delta;
            const button=step && row?.querySelector(`[data-delta="${step}"]:enabled`);
            (button || row?.querySelector('input'))?.focus({preventScroll:true});
            if (recipeReview) row?.scrollIntoView({block:'nearest'});
        }
    }
    function recipePortion(recipe) {
        const serving=recipe.querySelector('.shop-recipe-servings');
        const count=serving?.querySelector('input').defaultValue;
        if (!count) return '';
        return serving.dataset.field==='servings' ? count+(count==='1'?' serving':' servings') : count+'×';
    }
    async function resetIngredient(trigger) {
        if (busy || modal.open) return;
        const {url,version}=trigger.closest('.shop-recipe-ingredients').dataset;
        const review=recipeReview;
        const controls=cart.querySelectorAll('.shop-recipes button:enabled, .shop-recipes input, [data-shop=list], [data-shop=view-shopping-list]');
        const name=trigger.closest('[data-change-status]').querySelector('dt').textContent;
        const content=[...trigger.childNodes];
        busy=true;
        generation++;
        controls.forEach(el=>el.disabled=true);
        trigger.textContent='Resetting…';
        try {
            const saved=await api('',{action:'recipe_ingredient',operation:'reset_ingredient',
                list:'current',url,version,change:trigger.dataset.change});
            retainSelectionsAfterEdit(url,version,[trigger.dataset.change]);
            if (review===recipeReview) rememberReviewFocus(trigger);
            busy=false;
            await window.shoppingWorkspace.selectionSaved(saved);
            if (review) return;
            const panel=[...cart.querySelectorAll('.shop-recipe-ingredients')].find(el=>el.dataset.url===url);
            const row=panel && [...panel.querySelectorAll('dl > div:not([hidden]) dt')].find(el=>el.textContent===name);
            const filter=panel?.closest('li').querySelector('[data-change-count][aria-pressed=true]');
            (row?.parentElement.querySelector('button') || filter || panel?.querySelector('[data-shop=ingredient-add]'))?.focus({preventScroll:true});
        } catch (error) {
            busy=false;
            message(error.message);
            await refresh();
        } finally {
            if (trigger.isConnected) trigger.replaceChildren(...content);
            controls.forEach(el=>el.disabled=false);
        }
    }
    function ingredientResetDetails(panel,scope='selected') {
        const boxes=Object.hasOwn(changeLabels,scope) ? categoryChoices(scope,panel) :
            [...panel.querySelectorAll(scope==='all'?'[data-reset-choice]':'[data-reset-choice]:checked')];
        const changes=boxes.map(box=>box.value);
        const items=boxes.map(box=>{
            const status=box.closest('[data-change-status]').dataset.changeStatus;
            const name='<b>'+escape(box.closest('dt').textContent)+'</b>';
            if (status==='added') return `<li>Remove ${name}</li>`;
            if (box.dataset.original==='Amount unspecified') {
                return status==='removed'?`<li>Restore ${name} without a quantity</li>`:`<li>Clear the quantity for ${name}</li>`;
            }
            const action=status==='removed'?'Restore':'Reset';
            return `<li>${action} ${name} to ${escape(box.dataset.original)}</li>`;
        }).join('');
        const last=boxes.every(box=>box.closest('[data-change-status]').dataset.changeStatus==='added') &&
            boxes.length===panel.querySelectorAll('dl > div:not([data-change-status=removed])').length;
        return {changes,items,last,unchecked:boxes.some(box=>!box.checked)};
    }
    function resetAcrossRecipes(scope) {
        if (busy || modal.open) return;
        const category=Object.hasOwn(changeLabels,scope);
        const recipes=[], groups=[];
        let count=0, includesUnchecked=false;
        for (const panel of cart.querySelectorAll('.shop-recipe-ingredients')) {
            const {url,version}=panel.dataset;
            if (scope==='selected' && !pendingResets.has(url)) continue;
            const {changes,items,last,unchecked}=ingredientResetDetails(panel,scope);
            if (!changes.length) continue;
            includesUnchecked ||= unchecked && pendingResets.size>0;
            const row=panel.closest('li');
            const portion=recipePortion(row);
            recipes.push({url,version,changes});
            count+=changes.length;
            groups.push(`<section>
                <b>${escape(row.querySelector('a').textContent)}</b>${portion?` · ${escape(portion)}`:''}
                <ul>${items}</ul>
                ${last?'<small>This removes the last ingredients for this recipe, so it will leave the shopping list.</small>':''}
            </section>`);
        }
        if (!count) return;
        const operation=category?'reset_change_category':scope==='all'?'reset_all_changes':'reset_selections';
        const request={action:'recipe_ingredient',operation,list:'current',recipes};
        if (category) request.category=scope;
        const confirm={added:'Undo additions',removed:'Restore ingredients',changed:'Reset quantities',
            all:'Reset all changes',selected:'Reset all selected'}[scope];
        const action={added:'Remove',removed:'Restore',changed:'Reset quantities for'}[scope] || 'Reset';
        const noun=scope==='all'?'ingredient change':scope+' ingredient';
        const note=category?'Other edits, serving counts and saved recipes will stay the same.':
            scope==='all'?'Serving counts and saved recipes will stay the same.':'Unselected ingredients and saved recipes will stay the same.';
        confirmIngredientReset(request,confirm,`
            <p>${action} <b>${count} ${noun}${count===1?'':'s'}</b> in <b>${recipes.length} recipe${recipes.length===1?'':'s'}</b>?</p>
            ${includesUnchecked?'<p><strong>This includes changes you haven’t selected.</strong></p>':''}
            <div class="shop-reset-summary shop-reset-groups">${groups.join('')}</div>
            <p>${note}</p>`);
    }
    function resetRecipeIngredients(trigger) {
        if (busy || modal.open) return;
        const panel=trigger.closest('.shop-recipe-ingredients');
        const {url,version}=panel.dataset;
        const recipe=trigger.closest('li');
        const portion=recipePortion(recipe);
        const yieldText=portion?' for <b>'+escape(portion)+'</b>':'';
        const request={action:'recipe_ingredient',operation:'reset',list:'current',url,version};
        let confirm='Reset ingredients';
        let question=`Restore the original ingredients and quantities${yieldText}?`;
        let summary='';
        let note='This removes ingredients you added here and restores any you removed. Only this recipe’s share of the shopping list changes.';
        let last=false;
        if (trigger.dataset.shop==='recipe-selection-reset') {
            const selected=ingredientResetDetails(panel);
            const count=selected.changes.length;
            if (!count) return;
            request.operation='reset_selected';
            request.changes=selected.changes;
            confirm='Reset selected';
            question=`Reset ${count} selected ingredient${count===1?'':'s'}${yieldText}?`;
            summary=`<ul class="shop-reset-summary">${selected.items}</ul>`;
            last=selected.last;
        } else if (trigger.dataset.shop==='recipe-category-reset') {
            const filter=recipe.querySelector('[data-change-count][aria-pressed=true]');
            if (!filter) return;
            const category=filter.dataset.changeCount;
            const count=Number(filter.dataset.count);
            const noun=count===1?'ingredient':'ingredients';
            request.operation='reset_category';
            request.category=category;
            confirm={added:count===1?'Undo addition':'Undo additions',removed:'Restore '+noun,changed:'Reset quantities'}[category];
            question={
                added:`Remove ${count} added ${noun} from the current shopping list?`,
                removed:`Restore ${count} removed ${noun} with the original quantities${yieldText}?`,
                changed:`Reset ${count} changed ${noun} to the original quantities${yieldText}?`
            }[category];
            last=category==='added' && !panel.querySelector('dl > div:not([data-change-status=removed],[data-change-status=added])');
        }
        if (request.operation!=='reset') {
            note=last?'This removes the last ingredients, so the recipe will leave your current shopping list. Other recipes stay unchanged.':
                'Your other edits and the quantities needed by other recipes will stay the same.';
        } else if (recipeReview) {
            const outside=panel.querySelectorAll('dl > [data-change-status][hidden]').length;
            if (outside) {
                const noun=outside===1?'change':'changes';
                const scope=recipeReview.filter==='selected' ? `unselected ${noun}` :
                    `${noun} outside the ${changeLabels[recipeReview.filter]} view`;
                note=`This also resets ${outside} ${scope}. Only this recipe’s share of the shopping list changes.`;
            }
        }
        confirmIngredientReset(request,confirm,`
            <div><strong>${escape(recipe.querySelector('a').textContent)}</strong></div>
            <p>${question}</p>
            ${summary}
            <p>${note}</p>`,trigger);
    }
    function confirmIngredientReset(request,confirm,details,trigger) {
        dialog(confirm+'?',`
            <form class="shop-ingredient-edit">
                ${details}
                <p role="alert"></p>
                <div class="shop-flex">${btn('close','Cancel')}
                    <button type="submit" class="shop-primary">${confirm}</button>
                </div>
            </form>`);
        const form=modal.querySelector('.shop-ingredient-edit');
        form.querySelector('[data-shop=close]').focus();
        form.onsubmit=event=>{
            event.preventDefault();
            saveRecipeChange(request,form.querySelector('[role=alert]'),trigger);
        };
    }
    function addRecipeIngredient(trigger) {
        if (busy || modal.open) return;
        const {url,version}=trigger.closest('.shop-recipe-ingredients').dataset;
        const recipe=trigger.closest('li');
        const portion=recipePortion(recipe);
        dialog('Add ingredient',`
            <form class="shop-ingredient-edit">
                <div><strong>${escape(recipe.querySelector('a').textContent)}</strong></div>
                <label>Ingredient name
                    <input name="ingredient" required maxlength="140" placeholder="e.g. Cilantro"></label>
                <label>Quantity${portion?' for '+escape(portion):''}
                    <input name="quantity" required maxlength="60" placeholder="e.g. 1/2 cup or 2"></label>
                <p>${recipeReview?.filter==='selected'
                    ? 'New ingredients appear under Added and start unchecked.'
                    : 'This changes only your current shopping list.'} Your saved recipe stays the same.</p>
                <p role="alert"></p>
                <div class="shop-flex">${btn('close','Cancel')}
                    <button type="submit" class="shop-primary">Add ingredient</button>
                </div>
            </form>`);
        const form=modal.querySelector('.shop-ingredient-edit');
        form.elements.ingredient.focus();
        form.onsubmit=event=>{
            event.preventDefault();
            saveRecipeChange({action:'recipe_ingredient',operation:'add',list:'current',url,version,
                name:form.elements.ingredient.value.trim(),value:form.elements.quantity.value.trim()},
                form.querySelector('[role=alert]'),trigger);
        };
    }
    async function editRecipeIngredient(trigger) {
        if (busy || modal.open) return;
        const removing=trigger.dataset.shop==='ingredient-remove';
        const row=trigger.closest('[data-ingredient]');
        const name=row.querySelector('dt').textContent;
        const recipe=row.closest('li').querySelector('a').textContent;
        const {url,version}=row.closest('.shop-recipe-ingredients').dataset;
        const request={action:'recipe_ingredient',list:'current',url,version,ingredient:row.dataset.ingredient,
            operation:removing?'remove':'quantity'};
        const amount=row.querySelector('[data-shop=ingredient-quantity] span').innerText;
        dialog(removing?'Remove ingredient?':'Edit shopping quantity',`
            <form class="shop-ingredient-edit">
                <div><strong>${escape(name)}</strong><small>${escape(recipe)}</small></div>
                ${removing?`<p>Remove this amount (${escape(amount)}) from your shopping list? Any amount needed by other recipes will stay.</p>`:
                    '<div data-amount-fields></div>'}
                <p>Your saved recipe, scheduled meals and other recipes stay unchanged.</p>
                <p role="alert"></p>
                <div class="shop-flex">${btn('close','Cancel')}
                    <button type="submit" ${removing?'data-confirm-removal':'class="shop-primary"'}>${removing?'Remove ingredient':'Save quantity'}</button>
                </div>
            </form>`);
        const form=modal.querySelector('.shop-ingredient-edit');
        const submit=form.querySelector('[type=submit]');
        const fields=form.querySelector('[data-amount-fields]');
        if (fields) {
            let parts=[{quantity:trigger.dataset.value}];
            if (!trigger.hasAttribute('data-value')) {
                // A meal can contribute several measurements to one editable
                // entry. Request its native IDs instead of splitting a total.
                submit.disabled=true;
                fields.textContent='Loading quantities…';
                try {
                    const data=await api('',{action:'selection_index',list:'current'});
                    if (!form.isConnected || !modal.open) return;
                    const group=data.groups.find(g=>g.key===request.ingredient);
                    parts=group?.parts.filter(p=>!p.manual && p.url && data.recipe_servings[p.url]?.version===version);
                    if (!parts?.length) throw Error('This ingredient changed. Reopen it to see the latest quantities.');
                } catch (error) {
                    fields.textContent='';
                    form.querySelector('[role=alert]').textContent=error.message;
                    return refresh();
                }
            }
            fields.innerHTML=parts.map((p,i)=>`<label>${parts.length===1?'Quantity':(p.origin?'Meal plan':'Recipe')+' · '+(i+1)}
                <input type="text" maxlength="60" ${parts.length===1 || p.quantity?'required':''} data-id="${escape(p.id)}"
                    aria-label="Quantity of ${escape(name)}${parts.length===1?'':' '+(i+1)}"
                    value="${escape(p.quantity)}" placeholder="e.g. 1 1/2 cups"></label>`).join('');
            submit.disabled=false;
            fields.querySelector('input').select();
        }
        form.onsubmit=event=>{
            event.preventDefault();
            if (busy || submit.disabled) return;
            if (fields) {
                const inputs=[...fields.querySelectorAll('input')];
                const changed=inputs.filter(el=>el.value.trim()!==el.defaultValue.trim());
                if (!changed.length) return modal.close();
                if (inputs.length===1) request.value=inputs[0].value.trim();
                else request.values=Object.fromEntries(changed.map(el=>[el.dataset.id,el.value.trim()]));
            }
            saveRecipeChange(request,form.querySelector('[role=alert]'),trigger);
        };
    }
    function sourceFields(quantity, index, count) {
        // Keep fractions exact. A range or a sum is a single shopping entry,
        // so show the original and let the shopper supply a replacement.
        const raw=String(quantity || '').trim();
        const match=raw.match(/^(\d+\s+\d+\/\d+|\d+\/\d+|\d*\s*[¼½¾⅐-⅞]|\d*\.\d+|\d+)\s*([^\d/+–-]*)$/u);
        const amount=match?.[1] || '';
        const unit=match?.[2] || (!/[\d+]/.test(raw) ? raw : '');
        const current=raw && !amount && !unit ? `<small>Current amount · ${escape(raw)}</small>` : '';
        const number=count>1 ? ' '+(index+1) : '';
        return `${current}<div class="shop-source-fields">
            <label>Quantity${number}<input name="quantity" maxlength="29" autocomplete="off"
                value="${escape(amount)}" placeholder="e.g. 1/2" ${count===1?'required':''}></label>
            <label>Unit${number}<input name="unit" data-unit-picker data-confirm-unit maxlength="30" autocomplete="off"
                value="${escape(unit)}" placeholder="e.g. cup"></label>
        </div>`;
    }
    async function sourceEntries(trigger,list,fresh=false) {
        const {ingredient,url,plan,kind}=trigger.dataset;
        // A single current recipe amount already has a versioned write target.
        // Don't load a second copy of a large cart to open its editor.
        if (!fresh && list==='current' && cart.contains(trigger) && state?.active===list && state.recipe_servings?.[url]) {
            const row=shoppingRows(state).find(r=>r.pantry?.key===ingredient);
            const sources=row?.sources?.filter(s=>s.url===url && !s.addition);
            if (sources?.length===1 && !sources[0].kind) {
                const source=sources[0];
                return {name:row.display_name || row.name, recipe_servings:state.recipe_servings,
                    parts:[{id:'single',label:source.label,quantity:source.requirement || source.quantity}]};
            }
        }
        // A displayed ingredient can contain multiple appearances of one
        // recipe, planned meals, or several components from one native entry.
        const linking=trigger.dataset.shop==='link-recipe';
        const request={action:linking?'repair_index':'selection_index',list,relink:trigger.dataset.relink};
        const data=fresh ? await api('',request) : await window.shoppingWorkspace.selectionRequest(request);
        const stale='The item changed. Reopen the list to see its current recipes.';
        if (linking) {
            const matches=data.rows_to_review.filter(r=>r.group===ingredient && (request.relink ?
                r.relink===request.relink : r.name===trigger.dataset.member));
            if (matches.length!==1) throw Error(stale);
            if (!data.recipes.length) throw Error('Add a recipe to this shopping list first.');
            const [entry]=matches;
            return {name:entry.name,version:data.version,recipes:data.recipes,parts:[entry]};
        }
        const group=data.groups.find(g=>g.key===ingredient);
        if (!group) throw Error(stale);
        const parts=group.parts.filter(p=>{
            if (p.manual || p.url!==url) return false;
            if (plan) return p.origin===plan;
            if (kind==='recipe_extra') return p.recipe_extra;
            if (kind==='meal_plan') return p.origin && !p.recipe_extra;
            return !p.origin;
        });
        if (!parts.length || (list==='current' && url && !data.recipe_servings?.[url])) throw Error(stale);
        return {name:group.name,parts,version:data.version,recipe_servings:data.recipe_servings};
    }
    async function locateRecipeIngredient(trigger,list) {
        const {url,recipeTarget,plan}=trigger.dataset;
        const target=JSON.parse(recipeTarget);
        // Purchase summaries don't own quantities. Resolve a unique native
        // source before offering to change anything in the recipe library.
        if (!target.id) {
            const {rows}=await window.shoppingReview.recipeRequest({action:'review',list});
            const matches=rows.flatMap(row=>row.sources.flatMap((s,i)=>
                s.url===url && s.ingredient===target.ingredient && (s.plan_ref || '')===plan &&
                JSON.stringify(s.editor || null)===JSON.stringify(target.origin) ?
                    [{id:row.quantity_id,version:row.quantity_version,source:i}] : []));
            if (matches.length!==1) throw Error('Open the recipe to choose the exact ingredient.');
            Object.assign(target,matches[0]);
        }
        const binding={id:target.id,version:target.version,source:target.source,origin:target.origin,url,list};
        const located=await window.shoppingReview.recipeRequest({...binding,action:'locate'});
        return {...located,binding,snapshot:target.snapshot};
    }
    function recipeUpdateOption(form,trigger,list,data) {
        const {url,kind,recipeTarget}=trigger.dataset;
        const linking=trigger.dataset.shop==='link-recipe';
        if ((!recipeTarget && !linking) || data.parts.length!==1) return ()=>null;
        const note=form.querySelector('[data-source-note]');
        note.insertAdjacentHTML('beforebegin',`<label class="shop-update-recipe">
            <input type="checkbox" name="updateRecipe">${linking?'Add to saved recipe too':'Update saved recipe too'}</label>
            <div class="shop-recipe-target" hidden></div>`);
        const {updateRecipe:check,quantity,unit}=form.elements;
        const picker=linking && form.elements.recipe;
        const optional=form.querySelector('[data-optional-quantity]');
        const required=quantity.required;
        const target=form.querySelector('.shop-recipe-target');
        const submit=form.querySelector('[type=submit]');
        const status=form.querySelector('[role=alert]');
        let planned=kind==='meal_plan';
        let scale=planned ? 1 : data.recipe_servings?.[url]?.scale || 1;
        let located, attempt=0;
        function fields() {
            const item=linking ? located : located?.options[form.elements.recipeLine?.value ?? 0];
            if (!item) return null;
            const raw=normalizeQuantityFractionText(quantity.value).replace(/^\./,'0.');
            const numeric=parseQuantityFraction(raw);
            const amount=planned ? form.elements.baseAmount.value.trim() :
                numeric?.numerator>0 && numeric.denominator>0 ? scaleQuantityForDisplay(raw,1/scale) : '';
            return {item,amount,unit:unit.value.trim()};
        }
        function preview() {
            if (!check.checked || !located) return;
            const edit=fields();
            const summary=target.querySelector('output');
            if (!edit) return summary.textContent='Choose the ingredient to update.';
            const {item,amount,unit}=edit;
            const before=[item.amount,item.unit].filter(Boolean).join(' ') || 'unspecified';
            const label=Number(amount)>1 ? recipeIngredientPluralUnit(unit,amount,{includePieces:true}) : unit;
            const change=linking ? 'Add '+item.name+' · ' : before+' → ';
            summary.textContent=`Saved recipe${scale!==1?' (before '+scale+'× scaling)':''} · ${change}${amount && unit?amount+' '+label:'enter quantity and unit'}`;
        }
        form.addEventListener('input',preview);
        check.onchange=async()=>{
            const current=++attempt;
            note.hidden=check.checked;
            target.hidden=!check.checked;
            unit.required=check.checked;
            quantity.required=required || check.checked;
            if (optional) optional.hidden=check.checked;
            submit.textContent=check.checked?(linking?'Link and add':'Save both'):(linking?'Link recipe':'Save quantity');
            status.textContent='';
            submit.disabled=check.checked && !located;
            for (const el of target.querySelectorAll('input,select')) el.disabled=!check.checked;
            if (!check.checked || located) return preview();
            target.textContent='Checking saved recipe…';
            try {
                const binding=linking && {list,id:data.parts[0].id,url:picker.value,version:data.version,relink:data.parts[0].relink};
                const result=linking ? await api('',{...binding,action:'recipe_link_preview'}) :
                    await locateRecipeIngredient(trigger,list);
                if (!form.isConnected || !check.checked || current!==attempt) return;
                if (linking) {
                    result.binding=binding;
                    planned=result.planned;
                    scale=planned ? 1 : result.scale || 1;
                }
                located=result;
                const choose=!linking && result.options.length>1 ? `<label>Recipe ingredient<select name="recipeLine" required>
                    <option value="">Choose a line</option>${result.options.map((item,i)=>
                        `<option value="${i}">${escape([item.index+1,item.name,item.label,item.amount,item.unit,item.preparation].filter(Boolean).join(' · '))}</option>`).join('')}</select></label>` : '';
                target.innerHTML=choose+(planned?`<label>Quantity for the original recipe
                    <input name="baseAmount" required maxlength="29" placeholder="Before meal scaling"></label>
                    <small>Use the unit above. Other planned shopping amounts stay separate.</small>`:'')+
                    '<output aria-live="polite"></output>'+
                    (result.snapshot?'<small>This will replace the shopping preview with the saved recipe.</small>':'');
                preview();
                submit.disabled=false;
            } catch (error) {
                if (!check.checked || current!==attempt) return;
                target.textContent=linking?'Uncheck to link only on this shopping list.':'Uncheck to save just the shopping quantity.';
                status.textContent=error.message;
            }
        };
        if (linking) {
            // Consent and the preview belong to one recipe only.
            const reset=()=>{
                located=null;
                target.replaceChildren();
                check.checked=false;
                check.disabled=!picker.value;
                check.onchange();
            };
            picker.addEventListener('change',reset);
            form.querySelector('[type=search]')?.addEventListener('input',reset);
            reset();
        }
        return ()=>{
            if (!check.checked) return null;
            const edit=fields();
            const positive=amount=>{
                const n=parseQuantityFraction(normalizeQuantityFractionText(amount).replace(/^\./,'0.'));
                return n && n.denominator>0 && n.numerator>0 && n.numerator/n.denominator<=1000000;
            };
            if (!edit?.unit || !positive(quantity.value) || !positive(edit.amount) || !recipeIngredientUnitRecord(edit.unit))
                throw Error('Enter a positive quantity and choose a recognized unit.');
            const {item,amount,unit}=edit;
            if (linking) {
                if (picker.value!==located.binding.url) throw Error('Check the selected recipe again.');
                return {...located.binding,action:'recipe_link_add',revision:located.revision,
                    quantity:quantity.value.trim(),amount,unit};
            }
            return {...located.binding,action:'correct',revision:located.revision,ref:item.ref,
                fields:{amount,unit,preparation:item.preparation}};
        };
    }
    async function reviewRecipeLinks(trigger) {
        if (busy || modal.open) return;
        dialog('Repair recipe links',`<form class="shop-ingredient-edit shop-repair">
            <div role="status">Checking the current list…</div>
            <div data-results></div>
            <div data-removals aria-live="polite"></div>
            <div role="alert"></div>
            <div class="shop-flex">${btn('close','Cancel')}
                <button class="shop-primary" type="submit" disabled>Apply changes</button>
            </div></form>`);
        const form=modal.querySelector('.shop-repair'), notice=form.querySelector('[role=status]');
        const status=form.querySelector('[role=alert]'), results=form.querySelector('[data-results]');
        const submit=form.querySelector('[type=submit]');
        form.onsubmit=e=>e.preventDefault();
        try {
            const data=await window.shoppingWorkspace.selectionRequest({action:'repair_index',list:'current'});
            if (!modal.open || !form.isConnected) return;
            const filter=trigger.dataset.group;
            const rows=data.rows_to_review.filter(r=>!filter || r.group===filter);
            const recovered=filter?[]:data.recovered;
            const traced=rows.filter(r=>r.previous_recipes?.length).length;
            const units=rows.filter(r=>r.previous_recipes?.some(p=>p.unit_error)).length;
            notice.textContent=filter ? (rows.length?'Choose what to do with this item.':'This item no longer needs review.') :
                `${data.checked_count} ${data.checked_count===1?'item':'items'} checked · ${rows.length} ${rows.length===1?'entry needs':'entries need'} review`;
            if (!filter) {
                const counts=document.createElement('div');
                counts.className='shop-count-summary';
                counts.textContent=window.ShoppingTotals.countSummary(data.ingredient_count,data.checked_count,data.package_count);
                notice.prepend(counts);
            }
            if (traced && !filter) notice.textContent+=` · ${traced} traced to earlier recipes`;
            const restored=recovered.length?`<details><summary>${recovered.length} recipe ${recovered.length===1?'link':'links'} restored automatically</summary>
                <ul>${recovered.map(r=>`<li>${escape(r.name)} · ${escape(r.recipe)} ${escape(r.quantity)}</li>`).join('')}</ul></details>`:'';
            const search=rows.length>3?`<div class="shop-repair-search">
                <input type="search" aria-label="Find an item or recipe" placeholder="Find an item or recipe">
                ${traced?`<select data-history-filter aria-label="Filter by recipe history">
                    <option value="">All entries</option>
                    <option value="traced">Earlier recipes (${traced})</option>
                    ${units?`<option value="units">Unit errors (${units})</option>`:''}
                    ${traced<rows.length?`<option value="unknown">Untraced (${rows.length-traced})</option>`:''}
                </select>`:''}
                <output aria-live="polite"></output></div>`:'';
            results.innerHTML=restored + search + (rows.length?`<div class="shop-repair-rows">${rows.map(row=>{
                const matches=row.related.map(r=>`${r.label} · ${r.name} ${r.quantity}`.trim());
                return `<section data-repair-id="${escape(row.id)}">
                    <strong>${escape(row.name)}</strong>
                    ${window.ShoppingTotals.previousRecipes(row.previous_recipes)}
                    ${row.approved?`<small>Confirmed total · ${escape(row.approved)}</small>`:''}
                    ${matches.length?`<div class="shop-related">Related amounts already on your list
                        <ul>${matches.map(m=>'<li>'+escape(m)+'</li>').join('')}</ul></div>`:''}
                    ${row.removed.length?`<small>Previously used by ${escape(row.removed.join(', '))}. Check whether you still need it.</small>`:''}
                    ${!matches.length && !row.removed.length && !row.previous_recipes?.length?'<small>No recipe match confirmed.</small>':''}
                    <select data-resolution aria-label="Action for ${escape(row.name)}">
                        <option value="">Leave for review</option>
                        <option value="keep">Keep as standalone</option>
                        ${data.recipes.length?'<option value="link">Link to a recipe…</option>':''}
                        <option value="remove">Remove from list</option>
                    </select>
                    <div data-link-fields></div>
                </section>`;
            }).join('')}</div>`:'');
            if (!rows.length) {
                submit.hidden=true;
                form.querySelector('[data-shop=close]').textContent='Done';
                return;
            }
            const byId=new Map(rows.map(r=>[r.id,r]));
            const query=results.querySelector('input[type=search]');
            if (query) {
                const sections=[...results.querySelectorAll('[data-repair-id]')];
                const historyFilter=results.querySelector('[data-history-filter]');
                const keywords=rows.map(r=>[r.name,r.section,...r.removed,...r.related.map(m=>m.label),
                    ...(r.previous_recipes||[]).flatMap(p=>[p.label,...(p.originals||[]),p.unit_error?'unit error':''])
                ].join(' ').toLowerCase());
                query.oninput=()=>{
                    const term=query.value.trim().toLowerCase();
                    const kind=historyFilter?.value;
                    let visible=0;
                    sections.forEach((section,i)=>{
                        const refs=rows[i].previous_recipes||[];
                        const include=!kind || (kind==='units' ? refs.some(p=>p.unit_error) :
                            kind==='unknown' ? !refs.length : refs.length>0);
                        section.hidden=!include || !keywords[i].includes(term);
                        if (!section.hidden) visible++;
                    });
                    results.querySelector('output').textContent=term||kind?visible+' found':'';
                    results.querySelector('.shop-repair-rows').scrollTop=0;
                };
                if (historyFilter) historyFilter.onchange=query.oninput;
                form.addEventListener('invalid',()=>{
                    query.value='';
                    if (historyFilter) historyFilter.value='';
                    query.oninput();
                },true);
            }
            const changed=()=>[...results.querySelectorAll('[data-resolution]')].filter(el=>el.value);
            form.onchange=e=>{
                if (!e.target.matches('[data-resolution]')) return;
                const section=e.target.closest('section'), row=byId.get(section.dataset.repairId);
                const suggested=new Set(row.related.map(r=>r.url));
                const previous=new Set((row.previous_recipes||[]).map(r=>r.url));
                const priority=r=>previous.has(r.url)?2:Number(suggested.has(r.url));
                const sorted=[...data.recipes].sort((a,b)=>priority(b)-priority(a));
                section.querySelector('[data-link-fields]').innerHTML=e.target.value==='link'?
                    `<label>Recipe<select data-recipe required><option value="">Choose a recipe</option>
                        ${sorted.map(r=>`<option value="${escape(r.url)}">${escape(r.label)}${previous.has(r.url)?' · earlier version':suggested.has(r.url)?' · related':''}</option>`).join('')}
                    </select></label>${sourceFields('',0,1)}
                    <small>Adds a separate amount to this list only. Your saved recipe stays the same.</small>`:
                    e.target.value==='remove'?'<small>This removes the line from this list only.</small>':'';
                const edits=changed(), removed=edits.filter(el=>el.value==='remove').length;
                submit.disabled=!edits.length;
                submit.textContent=edits.length?`Apply changes (${edits.length})`:'Apply changes';
                form.querySelector('[data-removals]').textContent=removed?`${removed} to remove`:'';
            };
            form.onsubmit=e=>{
                e.preventDefault();
                const choices={};
                for (const el of changed()) {
                    const section=el.closest('section'), action=el.value;
                    const choice=choices[section.dataset.repairId]={action};
                    if (action==='link') {
                        choice.url=section.querySelector('[data-recipe]').value;
                        choice.quantity=[...section.querySelectorAll('.shop-source-fields input')].map(i=>i.value.trim()).join(' ').trim();
                    }
                }
                if (Object.keys(choices).length)
                    saveRecipeChange({action:'repair_apply',list:'current',version:data.version,choices},status,trigger);
            };
            (query || results.querySelector('[data-resolution]')).focus({preventScroll:true});
        } catch (error) {
            notice.textContent='';
            status.textContent=error.message;
        }
    }

    function recipeLinkFields(fields,entry,recipes) {
        const search=recipes.length>7 ? '<input type="search" placeholder="Find a recipe" aria-label="Find a recipe">' : '';
        fields.innerHTML=`<strong>${escape(entry.name)}</strong>${search}
            <label>Recipe<select name="recipe" required></select></label>
            <div data-link-warning role="status"></div>
            ${sourceFields(entry.quantity,0,1)}
            ${entry.quantity?'':'<small data-optional-quantity>Leave both fields blank to set the quantity later.</small>'}`;
        const picker=fields.querySelector('select');
        const filter=fields.querySelector('[type=search]');
        const warning=fields.querySelector('[data-link-warning]');
        const previous=new Set((entry.previous_recipes || []).map(r=>r.url));
        const suggested=new Set(entry.related.map(r=>r.url));
        const earlier=[], related=[], other=[];
        for (const recipe of recipes) {
            if (previous.has(recipe.url)) earlier.push(recipe);
            else if (suggested.has(recipe.url)) related.push(recipe);
            else other.push(recipe);
        }
        const qty=fields.querySelector('[name=quantity]');
        qty.required=!!entry.quantity;
        picker.onchange=()=>{
            const counted=entry.related.filter(r=>r.url===picker.value).map(r=>[r.quantity,r.name].filter(Boolean).join(' '));
            warning.textContent=counted.length?
                `This recipe already includes ${counted.join(', ')}. Link only if you need a separate amount.`:'';
        };
        const options=()=>{
            const term=filter?.value.trim().toLowerCase() || '';
            picker.replaceChildren(new Option('Choose a recipe',''));
            for (const [label,items] of [['Earlier recipe versions',earlier],['Related ingredients',related],['Other recipes',other]]) {
                const matches=items.filter(r=>r.label.toLowerCase().includes(term));
                if (!matches.length) continue;
                const choices=matches.map(r=>new Option(r.label,r.url));
                if (items===other && picker.options.length===1) picker.append(...choices);
                else {
                    const group=document.createElement('optgroup');
                    group.label=label;
                    group.append(...choices);
                    picker.append(group);
                }
            }
            if (picker.options.length===1) picker.options[0].text='No matching recipes';
            picker.onchange();
        };
        options();
        if (filter) filter.oninput=options;
    }

    async function editSourceQuantity(trigger) {
        if (busy || modal.open) return;
        const {ingredient,url,value}=trigger.dataset;
        const list=trigger.closest('[data-st-list]').dataset.stList;
        const linking=trigger.dataset.shop==='link-recipe';
        dialog(linking?'Link recipe':'Edit shopping quantity',`
            <form class="shop-ingredient-edit">
                <div data-amount-fields>Loading recipe quantities…</div>
                <p data-source-note>Only this shopping list will change.</p>
                <p role="alert"></p>
                <div class="shop-flex">${btn('close','Cancel')}
                    <button type="submit" class="shop-primary" disabled>${linking?'Link recipe':'Save quantity'}</button>
                </div>
            </form>`);
        const form=modal.querySelector('form');
        const fields=form.querySelector('[data-amount-fields]');
        const status=form.querySelector('[role=alert]');
        const submit=form.querySelector('[type=submit]');
        form.onsubmit=event=>event.preventDefault();
        try {
            const data=await sourceEntries(trigger,list);
            if (!modal.open || !form.isConnected) return;
            const {name,parts,recipes}=data;
            if (linking) recipeLinkFields(fields,parts[0],recipes);
            else fields.innerHTML=`<strong>${escape(name)}</strong><small>${escape(parts[0].label)}</small>`+
                parts.map((p,i)=>sourceFields(p.quantity || (parts.length===1 ? value : ''),i,parts.length)).join('');
            const recipeUpdate=recipeUpdateOption(form,trigger,list,data);
            submit.disabled=false;
            fields.querySelector('select,input').focus();
            form.onsubmit=event=>{
                event.preventDefault();
                if (busy || submit.disabled) return;
                let correction;
                try { correction=recipeUpdate(); }
                catch (error) { status.textContent=error.message; return; }
                const values={};
                for (const [i,pair] of [...fields.querySelectorAll('.shop-source-fields')].entries()) {
                    const [qty,unit]=pair.querySelectorAll('input');
                    if (!linking && !correction && qty.value.trim()===qty.defaultValue && unit.value.trim()===unit.defaultValue) continue;
                    if (!qty.value.trim() && (!linking || unit.value.trim() || parts[i].quantity)) {
                        status.textContent='Enter a quantity for this unit.';
                        return qty.focus();
                    }
                    // An omitted unit in an adjustment keeps the previous one.
                    // Clearing a previously set unit explicitly switches to count.
                    values[parts[i].id]=[qty.value.trim(),unit.value.trim() || (unit.defaultValue?'each':'')].join(' ').trim();
                }
                const ids=Object.keys(values);
                if (!ids.length) return modal.close();
                if (correction) return saveRecipeChange(correction,status,trigger,{part:parts[0],value:values[ids[0]]});
                if (linking) {
                    const choice={action:'link',url:form.elements.recipe.value,quantity:values[ids[0]]};
                    return saveRecipeChange({action:'repair_apply',list,version:data.version,relink:parts[0].relink,
                        choices:{[ids[0]]:choice}},status,trigger);
                }
                const version=data.recipe_servings?.[url]?.version;
                if (list==='current' && version) {
                    return saveRecipeChange({action:'recipe_ingredient',list,url,version,operation:'quantity',
                        ingredient,...(values.single ? {value:values.single} : {values})},status,trigger);
                }
                saveRecipeChange({action:'selection_apply',operation:'quantity',list,version:data.version,ids,
                    options:{mode:'individual',values,display_units:true}},status,trigger);
            };
        } catch (error) {
            fields.textContent='';
            status.textContent=error.message;
        }
    }
    function sameMeasure(left,right) {
        const parse=text=>{
            const match=normalizeQuantityFractionText(text || '').match(/^(\d+\s+\d+\/\d+|\d+\/\d+|\d*\.\d+|\d+)\s*(.*)$/);
            if (!match) return null;
            const n=parseQuantityFraction(match[1].replace(/^\./,'0.'));
            return n && [n.numerator/n.denominator,recipeIngredientUnitRecord(match[2])?.name || match[2] || 'each'];
        };
        const a=parse(left), b=parse(right);
        return a && b && a[0]===b[0] && a[1]===b[1];
    }
    async function syncRecipeAmount(trigger,{list,url},{part,value}) {
        // Direct recipe requirements normally recalculate on their own. Only
        // an independent meal snapshot or a prior list edit needs a second write.
        const data=await sourceEntries(trigger,list,true);
        const current=data.parts[0];
        if (data.parts.length!==1 || (part.id!=='single' && current.id!==part.id))
            throw Error('The shopping entry changed. Review its current amount.');
        if (sameMeasure(current.quantity,value)) return;
        if (current.quantity!==part.quantity && !sameMeasure(current.quantity,part.quantity))
            throw Error('The shopping amount changed. Review it before editing again.');
        const values={[current.id]:value};
        if (list==='current') {
            const version=data.recipe_servings[url].version;
            await api('',{action:'recipe_ingredient',operation:'quantity',list,url,version,
                ingredient:trigger.dataset.ingredient,values});
            retainSelectionsAfterEdit(url,version);
        } else {
            const change={operation:'quantity',list,version:data.version,ids:[current.id],
                options:{mode:'individual',values,display_units:true}};
            const review=await api('',{...change,action:'selection_review'});
            await api('',{...change,action:'selection_apply',token:review.token});
        }
    }
    async function refreshCorrectedRecipe(url) {
        window.invalidateRecipeEditorCache?.(url);
        if (document.body.dataset.recipeEditUrl!==url) return;
        const editor=find('#recipeEditForm');
        if (!editor || typeof integratedRecipePreview==='undefined' || !integratedRecipePreview) return;
        const preview=integratedRecipePreview;
        const recipe=await fetchRecipeEditorData(url,{useCache:false});
        if (preview!==integratedRecipePreview || document.body.dataset.recipeEditUrl!==url) return;
        if (preview.quick?.dirty() || editor.dataset.recipeEditDirty==='true')
            throw Error('Reload the recipe after finishing your draft.');
        preview.quick?.leave({replacing:true});
        window.recipeEditGuard?.accepted(editor,recipe);
        populateRecipeEditor(recipe,url,{deferIngredientControls:true});
        preview.draft=recipePreviewDraft();
        preview.selections=undefined;
        await refreshIntegratedRecipePreview({statusMessage:'Ingredient saved.'});
    }
    function moveRecipeFields(trigger,binding,data,form,fields,line,choose) {
        const {recipe,name,label,quantity,token,destinations}=data;
        const status=form.querySelector('[role=alert]');
        const submit=form.querySelector('[type=submit]');
        const available=destinations.some(d=>!d.duplicate);
        fields.innerHTML=`<strong>${escape(name)}${quantity?' · '+escape(quantity):''}</strong>
            <span>From ${escape(label)}</span>
            ${destinations.length>7?'<label>Find a recipe<input type="search" name="filter" autocomplete="off"></label>':''}
            <label>Move to<select name="destination" required></select></label>
            ${recipe.options?.length && available?`<label class="shop-update-recipe">
                <input type="checkbox" name="updateBoth" disabled>Update both saved recipes</label>
                <div class="shop-move-preview" hidden>${choose}<output aria-live="polite"></output></div>`:''}
            <small data-move-note></small>`;
        const picker=form.elements.destination, check=form.elements.updateBoth, select=form.elements.line;
        const filter=form.elements.filter, note=fields.querySelector('[data-move-note]');
        const box=fields.querySelector('.shop-move-preview'), output=fields.querySelector('output');
        let attempt=0, request;
        async function preview() {
            const current=++attempt;
            const dest=destinations.find(d=>d.url===picker.value);
            const both=!!check?.checked;
            status.textContent='';
            submit.disabled=true;
            submit.textContent=both?'Move and update both':'Move item';
            request=null;
            if (check) check.disabled=!dest;
            if (box) box.hidden=!both;
            if (select) select.disabled=!both;
            if (!available) {
                note.textContent=destinations.length?'Every other recipe on this list already includes this item.':
                    'Add another recipe to this shopping list to move this item.';
                return;
            }
            note.textContent=both?'':[recipe.reason,'Only this shopping list will change.'].filter(Boolean).join(' ');
            if (!dest || dest.duplicate) return;
            const move={...binding,token,destination:dest.url};
            if (both) {
                const item=recipe.options[select?select.value:0];
                if (!item) { output.textContent='Choose the exact ingredient to move.'; return; }
                Object.assign(move,{update_recipes:true,recipe_revision:recipe.revision,ref:item.ref});
                output.textContent='Checking both saved recipes…';
                try {
                    const result=await window.shoppingWorkspace.selectionRequest({...move,action:'recipe_unlink_preview'});
                    if (current!==attempt || !modal.open || !form.isConnected) return;
                    const incoming=line({...item,amount:result.amount,unit:result.unit});
                    output.innerHTML=`<span><b>Remove from ${escape(label)}</b>${escape(line(item))}</span>
                        <span><b>Add to ${escape(dest.label)}</b>${escape(incoming)}</span>`;
                    if (!result.scaled) note.textContent='The saved ingredient keeps its original amount. The shopping amount stays the same.';
                    else if (dest.scale!==1) note.textContent=`${dest.label} is scaled to ${dest.scale}×. Your list keeps ${quantity}.`;
                    move.confirmation=result.confirmation;
                } catch (error) {
                    if (current!==attempt) return;
                    output.textContent='';
                    status.textContent=error.message;
                    return;
                }
            }
            request={...move,action:'recipe_unlink'};
            submit.disabled=false;
        }
        function reset() {
            if (check) check.checked=false;
            if (select) select.value='';
            preview();
        }
        function options() {
            const term=filter?.value.trim().toLowerCase() || '';
            picker.replaceChildren(new Option('Choose a recipe',''));
            for (const d of destinations) {
                if (!d.label.toLowerCase().includes(term)) continue;
                const option=new Option(d.label+(d.duplicate?' (already includes this item)':''),d.url);
                option.disabled=d.duplicate;
                picker.append(option);
            }
            if (picker.options.length===1) picker.options[0].text='No matching recipes';
            reset();
        }
        picker.onchange=reset;
        if (filter) filter.oninput=options;
        if (check) check.onchange=preview;
        if (select) select.onchange=preview;
        options();
        (filter || picker).focus();
        form.onsubmit=e=>{
            e.preventDefault();
            if (busy || submit.disabled || !request || request.destination!==picker.value ||
                !!request.update_recipes!==!!check?.checked) return;
            saveRecipeChange(request,status,trigger,request.update_recipes);
        };
    }
    async function changeRecipeLink(trigger) {
        if (busy || modal.open) return;
        const list=trigger.closest('[data-st-list]').dataset.stList;
        const binding={...JSON.parse(trigger.closest('[data-recipe-binding]').dataset.recipeBinding),list};
        const moving=trigger.dataset.shop==='move-recipe-item';
        if (moving) binding.operation='move';
        dialog(moving?'Move to another recipe':'Unlink from recipe',`<form class="shop-ingredient-edit">
            <div data-amount-fields>Checking the recipe link…</div>
            <p role="alert"></p>
            <div class="shop-flex">${btn('close','Cancel')}
                <button type="submit" class="shop-primary" disabled>${moving?'Move item':'Unlink'}</button>
            </div></form>`);
        const form=modal.querySelector('form');
        const fields=form.querySelector('[data-amount-fields]');
        const status=form.querySelector('[role=alert]');
        const submit=form.querySelector('[type=submit]');
        form.onsubmit=e=>e.preventDefault();
        try {
            const data=await window.shoppingWorkspace.selectionRequest({...binding,action:'recipe_unlink_preview'});
            if (!modal.open || !form.isConnected) return;
            if (moving && !Array.isArray(data.destinations))
                throw Error('Restart AI Pantry to load the new recipe move controls.');
            const {recipe,name,label,quantity,token}=data;
            const line=item=>[item.amount,item.unit,item.name].filter(Boolean).join(' ')+
                (item.preparation?' ('+item.preparation+')':'');
            const choose=recipe.options?.length>1 ? `<label>Saved ingredient to remove
                <select name="line" disabled required><option value="">Choose a line</option>
                    ${recipe.options.map((item,i)=>`<option value="${i}">${item.parent+1}. ${escape(line(item))}</option>`).join('')}
                </select></label>`:'';
            if (moving) return moveRecipeFields(trigger,binding,data,form,fields,line,choose);
            fields.innerHTML=`<strong>${escape(name)}</strong><span>${escape(label)}</span>
                <p>Keep ${escape(quantity || name)} on this shopping list as a standalone item.</p>
                ${recipe.options?.length?`<label class="shop-update-recipe">
                    <input type="checkbox" name="removeRecipeIngredient">Remove from saved recipe too</label>
                    <div class="shop-unlink-preview" hidden>${choose}<output aria-live="polite"></output></div>`:
                    `<small>${escape(recipe.reason)} Only this shopping list will change.</small>`}`;
            const check=form.elements.namedItem('removeRecipeIngredient');
            const select=form.elements.namedItem('line');
            const selected=()=>recipe.options?.[select ? select.value : 0];
            function preview() {
                const remove=!!check?.checked;
                const box=fields.querySelector('.shop-unlink-preview');
                if (box) box.hidden=!remove;
                if (select) select.disabled=!remove;
                if (remove) {
                    const item=selected();
                    box.querySelector('output').textContent=item?
                        `Remove ${line(item)} from the saved recipe for ${label}.`:
                        'Choose the exact ingredient to remove.';
                }
                submit.textContent=remove?'Unlink and remove':'Unlink';
                submit.disabled=remove && !selected();
            }
            form.onchange=preview;
            preview();
            form.onsubmit=e=>{
                e.preventDefault();
                if (busy || submit.disabled) return;
                const remove=!!check?.checked;
                const request={...binding,action:'recipe_unlink',token,
                    ...(remove?{remove_recipe_ingredient:true,recipe_revision:recipe.revision,ref:selected().ref}:{})};
                saveRecipeChange(request,status,trigger,remove);
            };
        } catch (error) {
            fields.textContent='';
            status.textContent=error.message;
        }
    }

    async function saveRecipeChange(request,status,trigger,update) {
        if (busy) return;
        busy=true;
        generation++;
        const blockCancel = event=>event.preventDefault();
        modal.addEventListener('cancel',blockCancel);
        const controls=modal.querySelectorAll('input,button,select');
        for (const el of controls) el.disabled=true;
        const moving=request.action==='recipe_unlink' && request.operation==='move';
        status.textContent=update?(moving?'Updating both saved recipes…':'Updating saved recipe…'):'Updating shopping list…';
        let saved, recipeResult, stale=false;
        try {
            if (update) {
                const editor=find('#recipeEditForm');
                if (editor && (document.body.dataset.recipeEditUrl===request.url ||
                    (moving && document.body.dataset.recipeEditUrl===request.destination)) &&
                    (recipeEditorHasUnsavedChanges(editor) || (typeof integratedRecipePreview!=='undefined' && integratedRecipePreview?.quick?.dirty())))
                    throw Error('Finish your open recipe edits before updating the saved recipe.');
                if (request.action==='recipe_link_add' || request.action==='recipe_unlink') {
                    recipeResult=await api('',request);
                    if (recipeResult.link_error) throw Error(recipeResult.link_error);
                } else {
                    recipeResult=await window.shoppingReview.recipeRequest(request);
                    status.textContent='Recipe saved. Checking shopping quantity…';
                    await syncRecipeAmount(trigger,request,update);
                }
                saved=true;
            } else if (request.action==='selection_apply') {
                // Saved lists use the same versioned review as individual selection edits.
                const review=await api('',{...request,action:'selection_review'});
                saved=await api('',{...request,token:review.token});
            } else saved=await api('',request);
        } catch (error) {
            status.textContent=recipeResult ? 'Recipe saved. Shopping amount not confirmed. '+error.message : error.message;
            if (recipeResult || error.status===409 || error.code===409) {
                stale=true;
                status.textContent+=' Close and reopen to review the latest amounts.';
            }
        } finally {
            busy=false;
            modal.removeEventListener('cancel',blockCancel);
            for (const el of controls) el.disabled=stale && !el.matches('[data-shop=close]');
        }
        if (recipeResult) {
            channel?.postMessage('changed');
            refreshFullList();
            refresh();
            if (trigger.closest('#mealPlanShoppingListsDialog')) window.dispatchEvent(new Event('shopping-selection-restored'));
            window.dispatchEvent(new Event('recipe-cart-changed'));
            for (const url of moving?[request.url,request.destination]:[request.url])
                refreshCorrectedRecipe(url).catch(()=>message('Ingredient saved. Reload the recipe to see the change.'));
            if (saved) {
                modal.close();
                const notice=request.action==='recipe_unlink'?recipeResult.message:
                    request.action==='recipe_link_add'?'Item linked and added to the saved recipe.':'Recipe and shopping quantity saved.';
                message([notice,...(recipeResult.warnings || [])].join(' '));
            }
            return;
        }
        if (!saved) return refresh();
        if (request.action==='selection_apply' || request.action==='repair_apply' || request.action==='recipe_unlink') {
            modal.close();
            if (trigger.closest('#mealPlanShoppingListsDialog'))
                window.dispatchEvent(new Event('shopping-selection-restored'));
            return window.shoppingWorkspace.selectionSaved(saved);
        }
        if (request.operation==='quantity' || request.operation==='remove' || request.operation==='add') {
            retainSelectionsAfterEdit(request.url,request.version);
        }
        if (trigger) rememberReviewFocus(trigger);
        if (request.operation==='reset' || request.operation==='reset_selected') pendingResets.delete(request.url);
        if (request.operation==='reset_change_category') {
            for (const {url,version,changes} of request.recipes) {
                retainSelectionsAfterEdit(url,version,changes,request.category);
            }
        }
        if (request.operation==='reset_selections' || request.operation==='reset_all_changes') pendingResets.clear();
        modal.close();
        window.shoppingWorkspace.selectionSaved(saved);
    }
    async function removeRecipe(trigger) {
        if (busy || modal.open) return;
        const name = trigger.closest('li').querySelector('a').textContent;
        const request = {list:'current',url:trigger.dataset.url};
        const outside=recipeReview?.filter==='selected'?'unselected ingredients':'ingredients outside this view';
        dialog('Remove from shopping list?',`
            <div class="shop-recipe-removal">
                <strong>${escape(name)}</strong>
                <p>${recipeReview?`This removes the whole recipe from your shopping list, including ${outside}. `:''}Your saved recipe and scheduled meals will stay unchanged.</p>
                <div data-impact></div>
                <p role="status">Checking ingredients…</p>
                <div class="shop-flex">${btn('close','Cancel')}
                    <button type="button" data-confirm-removal disabled>Remove recipe</button>
                </div>
            </div>`);
        const panel = modal.querySelector('.shop-recipe-removal');
        const status = panel.querySelector('[role=status]');
        const confirm = panel.querySelector('[data-confirm-removal]');
        let review;
        try {
            review = await api('',{...request,action:'recipe_remove_review'});
        } catch (error) {
            status.textContent=error.message;
            return;
        }
        if (!modal.open || !panel.isConnected) return;
        panel.querySelector('[data-impact]').innerHTML = [
            ['Remove',review.removed],['Keep and recalculate',review.shared]
        ].map(([label,items])=>items.length?`<p><b>${label} (${items.length})</b>${escape(items.join(', '))}</p>`:'').join('');
        status.textContent='';
        confirm.disabled=false;
        confirm.onclick=()=>saveRecipeChange({...request,action:'recipe_remove_apply',token:review.token},status,trigger);
    }
    function drawCart() {
        if (editor) return;
        if (showingRecipes) return drawRecipes();
        const totals = new Map();
        let excluded=0, section, needsHint=false;
        // Price the entire snapshot before yielding the first visible lines.
        const rows = shoppingRows(state);
        const lines = (state.active==='current' ? window.ShoppingTotals.withRecipeReferences(rows) : rows).map(row=>{
            const pick = row.pantry?.pick;
            const offer = offerById(pick?.offer || row.id);
            const v = offer && pick ? {...offer,cents:pick.cents} : offer;
            const known = v && !v.disabled && v.cents!=null;
            const status = checkedState(row);
            if (!status.checked && !row.pantry?.filters.includes('enough')) {
                if (known) totals.set(v.currency,(totals.get(v.currency)||0)+v.cents*(row.pantry?.packages ?? row.quantity));
                else excluded++;
            }
            if (!row.id) needsHint=true;
            return {row,v,known,status};
        });
        const line = ({row,v,known,status})=>{
            let header='';
            if (row.section && row.section!==section) {
                const symbol=/^produce/i.test(row.section)?'leaf':/^dairy/i.test(row.section)?'milk':'pantry';
                const label=row.section===row.section.toUpperCase()?row.section.toLowerCase():row.section;
                header=`<h3 class="shop-category">${icon(symbol)}${escape(label)}</h3>`;
            }
            section=row.section;
            const title=window.ShoppingSections.name(row);
            const product = v || (!row.id && ingredients.get(row.name.toLowerCase()));
            const image = v && Object.values(v.photos)[0];
            const pick=row.pantry?.pick;
            const chosen=pick && [pick.label, pick.count+' × '+pick.product+' '+pick.size, currency(pick.total,pick.currency)].join(' · ');
            const store = pick?.store || row.store;
            const metadata=[row.variant,row.size,row.label,chosen || row.preferred_store_label,status.checked?'Checked':status.mixed?'Partly checked':null].filter(Boolean);
            const summary = cartQuantity(row);
            return header+`<div data-pick-key="${escape(row.pantry?.key)}" class="shop-line st-group${row.id?' shop-package':''}">${image?'<img decoding="async" data-cart-photo="'+escape(image)+'" alt="" referrerpolicy="no-referrer">':''}<div>
                <div class="shop-line-name">${product?btn('product',title,'class="shop-link" data-id="'+product.id+'"')+
                    (row.id?'':window.IngredientLinks?.markup(title,row,'icon')||''):
                    '<strong>'+(window.IngredientLinks?.markup(title,row)||escape(title))+'</strong>'}${window.ShoppingSections.marker(row)}
                ${summary?.amount||''}</div>${summary?.details||window.PantryShopping?.caption(row.pantry)||''}
                ${metadata.length?'<small>'+storeLogo(store)+escape(metadata.join(' · '))+'</small>':''}
                ${row.id?`<div class="shop-flex">${step(row.quantity,row.id,row.name)}
                <b>${known?currency(v.cents*(row.pantry?.packages ?? row.quantity),v.currency):!v||v.disabled?'Unavailable':'Price unknown'}</b></div>
                ${btn('remove','Remove','data-id="'+row.id+'" class="shop-link"')}`:''}</div></div>`;
        };
        const total = [...totals].map(([code,n])=>currency(n,code)).join(' + ');
        const estimate = totals.size ? (excluded?'Partial estimate':'Estimated total') :
            excluded?'No prices available yet':lines.some(l=>!l.status.checked)?'Covered by pantry':lines.length?'All items checked':'Your list is empty';
        const store=place();
        const controls = needsHint && !state.cartLoaded
            ? '<small role="status" data-quantity-status>Loading quantities…</small>'
            : state.balances || state.rows.some(row=>row.sources?.length) ? window.ShoppingTotals?.switcher(state.active,lines.map(l=>l.row),true)
            : '<button type="button" class="st-fix-units" data-estimate="units" aria-controls="shoppingReview">Fix missing units</button>';
        const savedName=state.active==='current'?'':state.lists.find(list=>list.id===state.active)?.name;
        const readyToFinish=lines.some(({row,status})=>status.checked && row.pantry && !row.pantry.purchased);
        const restore = preserve(cart,cartHeader({itemCount:lines.length})+`
            <div class="shop-list-actions">
                ${savedName?`<strong title="${escape(savedName)}">${escape(savedName)}</strong>`:''}
                ${state.balances?.length?`
                    <button type="button" class="pick-start shop-control" aria-pressed="false" data-pick="start">
                        <svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true">
                            <rect x="3" y="3" width="18" height="18" rx="3"/>
                            <path d="m7.5 12 3 3 6-6"/>
                        </svg>
                        Select
                    </button>`:''}
                <div class="le-split">
                    <button type="button" data-shop="edit-list" class="shop-control">${icon('edit')}Edit</button>
                    <button type="button" data-shop="edit-options" class="shop-control" aria-controls="shopEditOptions" aria-expanded="false" aria-label="Choose editing mode"></button>
                    <div id="shopEditOptions" role="group" aria-label="Edit shopping list" hidden>
                        <button type="button" data-shop="by-item">${window.ShoppingFreehand.icon('items')}By item</button>
                        <button type="button" data-shop="freehand">${window.ShoppingFreehand.icon('text')}Freehand</button>
                    </div>
                </div>
            </div>
            <div class="shop-scroll" data-st-list="${escape(state.active)}">
            ${window.ShoppingTotals?.recipeChecks?.(state.recipe_checks)||''}<div class="shop-controls">
            ${controls||''}
            <button type="button" data-shop="location" class="shop-place shop-control" aria-haspopup="dialog">
                ${storeLogo(store?.store) || icon('map-pin')}<span>${escape(state.home)} · ${methodName()}${store?'<small>'+escape([store.label,store.address].filter(Boolean).join(' · '))+'</small>':''}</span>
                <b>${store?'Change':'Choose store'}</b></button></div>
            <div data-shop-lines></div>
            ${state.offers.length?'<div class="shop-controls">'+btn('browse','Browse saved products')+'</div>':''}</div>
            <div class="shop-foot"><div class="shop-total">${icon('price')}<span>${estimate}</span><strong>${escape(total)}</strong></div>
            ${excluded?'<small>'+excluded+' unpriced or unavailable '+(excluded===1?'item':'items')+' excluded</small>':''}
            <div class="pb-actions">
                <button type="button" data-shop="quick-add" class="shop-control${readyToFinish?'':' shop-primary'}">${icon('plus')}Add item</button>
                ${state.balances?.length?`
                    <button type="button" data-pb="finish" data-list="${escape(state.active)}" class="shop-control${readyToFinish?' shop-primary':''}">
                        <svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true">
                            <circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>
                        </svg>
                        Finish shopping
                    </button>`:''}
            </div>
            ${window.aiPantryHandoff ? `<button type="button" class="shop-control" data-handoff-list="${escape(state.active)}">Send to shopper</button>` : ''}
            <button type="button" data-shop="full" class="shop-control">
                <svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M14 4h6v6m0-6-7 7M10 20H4v-6m0 6 7-7"/>
                </svg>Open full shopping list
            </button></div>`);
        const host = cart.querySelector('[data-shop-lines]');
        host.closest('[data-st-list]').shoppingRows = state.rows;
        host.closest('[data-st-list]').recipeChecks = state.recipe_checks;
        // Drain photos in list order even when the user never scrolls.
        // Release slots on failed images too.
        const queue = [];
        let last, loading = 0, sent = 0;
        function drain() {
            while (host.isConnected && queue.length && loading<4) {
                const image = queue.shift();
                loading++;
                image.onload = image.onerror = () => {
                    loading--;
                    drain();
                };
                image.fetchPriority = sent++ < 4 ? 'high' : 'low';
                image.src = image.dataset.cartPhoto;
            }
        }
        const visible=lines.filter(({row})=>window.PantryShopping?.visible(row.pantry,state.active)!==false);
        filteredKeys = new Set(visible.map(l=>l.row.pantry?.key));
        selection.render();
        if (!visible.length && lines.length) host.innerHTML='<p class="shop-controls">No items match this filter.</p>';
        window.ShoppingTotals.stream(host,visible,line,()=>{
            for (let el=last?.nextElementSibling || host.firstElementChild; el; el=el.nextElementSibling) {
                const photo = el.querySelector('[data-cart-photo]');
                if (photo) queue.push(photo);
                last = el;
            }
            drain();
            restore();
        });
    }
    function img(src,alt='') {
        return `<img decoding="async" src="${escape(src)}" alt="${escape(alt)}" referrerpolicy="no-referrer">`;
    }
    async function locationDialog(trigger) {
        if (window.homeAddressWorkspace?.editing()) return message('Finish editing your address in Settings first.');
        const {home_address:homeAddress,home_address_history:addresses}=await api('addresses');
        const current = homeAddress?.full_address;
        const places = [{id:'',label:'No preference'}, ...state.places];
        locationOpener = trigger;
        dialog('Shopping location',`
            <div class="shop-address">${icon('home')}<strong>${escape(state.home)}</strong>
                <small>${escape(current||'No address saved')}</small>
                <a class="shop-link" href="${home}#home-address-section">Manage addresses</a></div>
            ${(addresses||[]).filter(a=>a.full_address && a.full_address!==current).map(a=>`
                <button type="button" data-shop="address" data-id="${escape(a.id)}">
                    ${icon('map-pin')}<span><strong>${escape(a.label||'Saved address')}</strong>
                    <small>${escape(a.full_address)}</small></span>${icon('chevron-right')}
                </button>`).join('')}
            <h3>Shopping method</h3>${methodControls()}
            <div class="shop-stores"><h3 id="shopPreferredStore">Preferred store</h3>
                <a class="shop-link" href="${document.getElementById('storesPage') ? '#storesPage' : '/stores'}">Manage stores</a></div>
            <div role="radiogroup" aria-labelledby="shopPreferredStore">
                ${places.map(p=>`<label><input type="radio" name="preferred-store" data-shop="place" data-id="${escape(p.id)}" ${p.id===state.location?'checked':''}>
                    ${storeLogo(p.store)}<span>${escape(p.label)}${p.address?'<small>'+escape(p.address)+'</small>':''}</span></label>`).join('')}
            </div>
            ${state.places.length?'':'<small>No stores saved for this address.</small>'}
            <div role="alert"></div>
            <small class="shop-disclaimer">${icon('help')}For planning only. No order will be placed.</small>`, 'map-pin');
    }
    async function scanPicker() {
        dialog('Scan products',`
            <div class="shop-scan-rules">
                <button type="button" class="shop-scan-card" data-person="scan-rules" aria-haspopup="dialog" aria-describedby="shopScanNotice">
                    ${icon('plus')}<span>Scan Product</span>
                </button>
                <small id="shopScanNotice"><strong>Check labels against your food rules</strong>Rotate one package at a time and pause. The camera stays open and reads results aloud. AI checks up to 6 label photos and can take up to 3 extra date photos for pantry adds. Each read uses your allowance. Photos are cached privately for up to 7 days.</small>
                <label class="shop-scan-commands">
                    <input type="checkbox" data-scan-commands aria-label="Voice commands" aria-describedby="shopCommandNotice">
                    <span>Voice commands <small id="shopCommandNotice">Use the mic to control scans and add products to your list or pantry. Your browser may process audio online.</small></span>
                </label>
            </div>
            <small>Or choose a recipe to check packages against its ingredients.</small>
            <div class="shop-scan-list"><p>Loading recipes…</p></div>`, 'camera');
        const list=modal.querySelector('.shop-scan-list');
        const commands=modal.querySelector('[data-scan-commands]');
        const commandKey='food-rule-scan-commands:'+viewer;
        if (window.SpeechRecognition || window.webkitSpeechRecognition) {
            try { commands.checked=localStorage.getItem(commandKey)==='1'; } catch { /* Private browsing */ }
            commands.onchange=()=>{
                try { localStorage.setItem(commandKey,commands.checked?'1':'0'); } catch { /* Session only */ }
            };
        } else {
            commands.disabled=true;
            modal.querySelector('#shopCommandNotice').textContent='Voice commands are unavailable in this browser.';
        }
        let recipes;
        try {
            ({recipes}=await api('recipes'));
        } catch (error) {
            list.querySelector('p').textContent=error.message;
            return;
        }
        if (!list.isConnected) return;
        list.innerHTML=recipes.map(r=>`<a href="${escape(recipeURL(r))}" data-scan-recipe="${escape(r.name)}">
            <span>${recipeLabel(r)}</span>${icon('chevron-right')}</a>`).join('') ||
            `<a href="${home}#recipesPage">Open a recipe to scan its ingredients${icon('chevron-right')}</a>`;
        if (!recipes.length) return;
        const count=n=>n+(n===1?' recipe':' recipes');
        list.insertAdjacentHTML('beforeend','<p hidden>No matching recipes. Try another name.</p>');
        list.insertAdjacentHTML('beforebegin',`
            <div class="shop-scan-tools">
                <label>${icon('search')}<input type="search" placeholder="Search recipes" aria-label="Search recipes"></label>
                <small role="status">${count(recipes.length)}</small>
            </div>`);
        const rows=list.querySelectorAll('[data-scan-recipe]');
        const status=modal.querySelector('[role=status]');
        modal.querySelector('input[type=search]').oninput=e=>{
            const query=e.target.value.trim().toLowerCase();
            let matches=0;
            for (const row of rows) {
                row.hidden=!row.dataset.scanRecipe.toLowerCase().includes(query);
                if (!row.hidden) matches++;
            }
            status.textContent=count(matches);
            list.querySelector('p').hidden=matches!==0;
            list.scrollTop=0;
        };
    }
    function picker() {
        dialog('Saved products',`<input type="search" placeholder="Search" aria-label="Search">
            <small>Choose a package to compare stores.</small>
            ${state.offers.map(v=>btn('product',[v.name,v.variant,v.size,v.label].filter(Boolean).join(' · '),'data-id="'+v.id+'"',v.store)).join('')||
                'No saved products. Use your existing product search to save choices.'}`);
    }
    modal.addEventListener('input',e=>{
        if (e.target.type==='search') for (const row of modal.querySelectorAll('.shop-controls > :is(a,button,details)'))
            row.hidden=!row.textContent.toLowerCase().includes(e.target.value.toLowerCase());
    });

    function scanFor(v) {
        const rank = ['conflict','review','empty','clear'];
        return scans.filter(s=>s.offers.includes(v.id) && s.expires*1000>Date.now())
            .sort((a,b)=>rank.indexOf(a.outcome)-rank.indexOf(b.outcome))[0];
    }
    function drawProduct() {
        const v = offerById(picked);
        const back = btn('back','‹  Back','class="shop-link"');
        if (!v) {
            product.innerHTML=back+'<p>This offer is no longer available. Choose another product.</p>'+btn('browse','Saved products');
            return;
        }
        const packages = new Map();
        for (const row of state.offers) if (row.family===v.family) {
            if (!packages.has(row.package) || place()?.store===row.store) packages.set(row.package,row);
        }
        const offers = state.offers.filter(row=>row.package===v.package);
        const photo = v.photos[activeImage] ? activeImage : Object.keys(v.photos)[0];
        const scan = scanFor(v);
        const label = {review:'⚠ Needs review',conflict:'× Conflict found',clear:'✓ No evident conflict',empty:'No applicable checks'};
        const used = associations.filter(r=>r.exact.includes(v.candidate) || r.ingredients.some(n=>v.ingredients.includes(n)));
        const gallery = photo?`<button type="button" class="shop-image" data-shop="zoom" data-id="${photo}" aria-label="Enlarge ${photo}">
                ${img(v.photos[photo],v.name+' · '+photo)}</button>
            <div class="shop-flex">${Object.entries(v.photos).map(([name,url])=>`<button type="button" class="shop-thumb" data-id="${name}" data-shop="photo" aria-pressed="${photo===name}">${img(url)}${name}</button>`).join('')}</div>
            <small>Retailer photos · Private evidence stays in your scan.</small>`:'<div class="shop-image">No retailer photo available</div>';
        preserve(product,`<div class="shop-flex">${back} / ${btn('browse','Saved products','class="shop-link"')} / ${escape(v.name)}</div>
            <div class="shop-detail"><div class="shop-gallery">${gallery}</div>
            <div class="shop-info">
            <div><h1>${escape(v.name)}</h1><span>${escape([v.brand,v.variant,v.size,v.count].filter(Boolean).join(' · '))}</span></div>
            <div class="shop-flex"><strong>Package</strong>${[...packages.values()].map(p=>btn('size',[p.variant,p.size,p.count].filter(Boolean).join(' · ')||p.sku||'Size unknown',
                'data-id="'+p.id+'" aria-pressed="'+(v.package===p.package)+'"')).join('')}</div>
            <div class="shop-assessment" data-result="${scan?.outcome||'none'}">
            <div><strong>${scan?label[scan.outcome]:'No current scan'}</strong>
            <small>${scan?escape(scan.ingredient+' · '+(scan.quality!=='complete'?'Incomplete label · ':'')+scan.summary):'Check the exact package against a recipe and profile.'}</small></div>
            ${btn(scan?'result':'scan',scan?'View results':'Check product')}</div>
            <h2>Compare prices</h2>
            ${offers.map(o=>`<label class="shop-offer">
                <input type="radio" name="retailer" data-shop="offer" data-id="${o.id}" ${o.id===picked?'checked':''}>
                ${storeLogo(o.store)}<span><strong>${escape(o.label)}</strong><small>${escape(o.address||'Location unverified')} · ${o.disabled?'Unavailable':o.available===true?'Available':'Availability unknown'}</small>
                <small>${escape(o.updated?'Updated '+o.updated:'Update time unknown')}</small></span>
                <b>${price(o)}<small>${escape(o.unit)}</small></b></label>`).join('')}
            <div class="shop-buy">${step(amount)}${btn('add','Add to list'+(v.cents==null?'':'  ·  '+currency(v.cents*amount,v.currency)), 'class="shop-primary" '+(v.disabled?'disabled':''))}</div>
            <small>${escape(state.lists.find(l=>l.id===state.active)?.name)} · ${escape(state.method)} preference</small>
            </div></div>
            <div class="shop-used"><h2>Used in</h2>${used.map(r=>`<a class="shop-link" href="${escape(recipeURL(r))}">${recipeLabel(r)} · ${r.exact.includes(v.candidate)?'selected product':'ingredient match'} →</a>`).join('')||'<small>No linked recipes found.</small>'}</div>`);
    }
    let priorNav=[];
    function restoreNav() {
        for (const [link,selected] of priorNav) {
            link.classList.toggle('is-active',selected);
            if (selected) link.setAttribute('aria-current','page');
            else link.removeAttribute('aria-current');
        }
        priorNav=[];
    }
    function hideProduct() {
        if (product.hidden) return;
        product.hidden=true;
        if (content.hasAttribute('data-product-inert')) {
            content.inert=false;
            delete content.dataset.productInert;
        }
        if (history.state?.shop) {
            const {shop,...rest}=history.state;
            history.replaceState(rest,'',location.href);
        }
        restoreNav();
        product.replaceChildren();
        shell.removeAttribute('data-product');
        document.dispatchEvent(new Event('shopping:product'));
        layout();
        if (alternatives?.isConnected) {
            alternatives.classList.add('open');
            alternatives.setAttribute('aria-hidden','false');
            document.body.classList.add('modal-open');
        }
        alternatives=null;
        origin?.focus({preventScroll:true});
    }
    async function openProduct(id,push=true) {
        if (!offerById(id)) return message('This product is no longer available.');
        if (product.hidden) {
            origin=document.activeElement;
            alternatives=find('#productAlternativesModal.open');
            if (alternatives) window.closeProductAlternatives();
            product.hidden=false;
            if (!content.inert) {
                content.dataset.productInert='';
                content.inert=true;
            }
            priorNav=[...document.querySelectorAll('.app-sidebar a.app-nav-link')].map(a=>[a,a.classList.contains('is-active')]);
            for (const [a] of priorNav) {
                const store=a.hash==='#storesPage' || a.pathname==='/stores';
                a.classList.toggle('is-active',store);
                if (store) a.setAttribute('aria-current','page');
                else a.removeAttribute('aria-current');
            }
            shell.setAttribute('data-product','');
            document.dispatchEvent(new Event('shopping:product'));
            if (push) history.pushState({...history.state,shop:id},'',location.href);
        } else if (push) history.replaceState({...history.state,shop:id},'',location.href);
        picked=id;
        activeImage=null;
        amount=1;
        modal.close();
        layout();
        drawProduct();
        product.scrollTop=0;
        if (drawer===cart && innerWidth<1340) close(false);
        product.focus({preventScroll:true});
        const data=await api('recipes');
        if (picked===id && !product.hidden) {
            associations=data.recipes;
            drawProduct();
        }
    }
    async function follow(event) {
        try {
            if (event.category==='price') {
                await refresh();
                return await openProduct(event.offer);
            }
            if (event.category==='meal') {
                hideProduct();
                if (!find('#mealPlannerPage')) {
                    sessionStorage.setItem('shop-date:'+viewer,event.date);
                    location.assign(home+'#mealPlannerPage');
                } else {
                    await window.openAppPage('mealPlannerPage',{targetId:'mealPlannerPage'});
                    await window.refreshMealPlannerWorkspace({date:event.date});
                }
                return;
            }
            const scan = scans.find(s=>s.key===event.id);
            if (scan) {
                const found=await scan.open(scan,false);
                if (found) return;
            }
            dialog('Result unavailable','This scan expired or the selection changed. Recheck the package for the current profile.'+btn('scan','Check product'));
        } catch (error) { message(error.message); }
    }
    window.shoppingWorkspace={close,toggle,follow,refresh,
        selectionMessage:message,
        async addScannedProduct(name,barcode) {
            if (!state) await refresh();
            if (editor || busy || !state) throw Error('Shopping list unavailable.');
            // Use the active list and the same revision checks as Add item.
            // Keep existing recipe quantities independent of this package.
            const addition={name,amount:'1',mode:'separate',notes:barcode?'Barcode '+barcode:''};
            if (!await write({action:'edit',additions:[addition]})) throw Error('Shopping list save failed.');
            refreshFullList();
        },
        async recipeLinksForIngredient(name) {
            const key = name.trim().toLowerCase().replace(/\s+/g,' ');
            const {recipes} = await api('recipes');
            return recipes.filter(r=>r.ingredients.includes(key))
                .map(r=>`<a href="${escape(recipeURL(r))}">${recipeLabel(r)}</a>`).join('');
        },
        async selectionRequest(body) {
            if (editor || busy) throw Error('Finish your shopping edits first.');
            if (!state) await refresh();
            if (!state) throw Error('Reopen the shopping list.');
            return api('',body);
        },
        selectionSaved(data) {
            channel?.postMessage('changed');
            refreshFullList();
            const refreshed=refresh();
            if (window.workspaceHistory) window.workspaceHistory.shoppingSelectionSaved(data.message,data.marker);
            else message(data.message);
            return refreshed;
        },
        openCurrent() {
            dismissRecipeList();
            if (drawer !== cart) toggle(cart,cartButton);
            else if (!cart.childElementCount && state) drawCart();
            if (state && state.active !== 'current') return write({action:'preferences',list:'current'});
            return refresh();
        },
        historyList:()=>showingRecipes?'current':state?.active || 'current',
        openList(id) {
            if (find('#mealPlanShoppingListsDialog')) window.MealPlanShopping.openList(id,cartButton);
            else {
                sessionStorage.setItem('shop-list:'+viewer,id);
                location.assign(home+'#shoppingListsPage');
            }
        },
        review(show, returnToCart=false, scroll=0) {
            if (show) {
                if (drawer!==review) toggle(review,cartButton);
                review.setAttribute('open','');
                return;
            }
            review.removeAttribute('open');
            if (drawer===review) close(!returnToCart);
            if (returnToCart) {
                toggle(cart,cartButton);
                refresh().then(()=>{
                    const list=cart.querySelector('.shop-scroll');
                    if (list) list.scrollTop=scroll;
                });
            }
        }
    };
    function reflect() {
        if (history.state?.shop && state) openProduct(history.state.shop,false).catch(err=>message(err.message));
        else hideProduct();
    }
    window.addEventListener('popstate',reflect);
    window.addEventListener('hashchange',()=>{if (!history.state?.shop) hideProduct();});
    document.addEventListener('shopping:scans',e=>{
        scans=e.detail;
        if (!product.hidden) drawProduct();
    });
    cart.addEventListener('keydown',e=>{
        if (!e.target.matches('.shop-recipe-servings input')) return;
        if (e.key==='Enter' && recipeReview) {
            e.preventDefault();
            return changeServings(e.target.closest('.shop-recipe-servings'));
        }
        if (e.key==='Escape') {
            e.stopPropagation();
            e.target.value=e.target.defaultValue;
        }
        if (e.key==='Enter' || e.key==='Escape') {
            e.preventDefault();
            e.target.blur();
        }
    });
    cart.addEventListener('input',e=>{
        if (e.target.matches('.shop-recipe-servings input'))
            e.target.closest('.shop-recipe-servings').querySelector('[role=alert]').textContent='';
    });
    cart.addEventListener('change',e=>{
        if (e.target.matches('[data-reset-category]')) {
            return setResetChoices(categoryChoices(e.target.dataset.resetCategory),e.target.checked);
        }
        if (e.target.matches('[data-reset-choice],[data-reset-visible]')) {
            const panel=e.target.closest('.shop-recipe-ingredients');
            const toggle=panel.closest('li').querySelector('[data-shop=recipe-ingredients]');
            const next=recipeReview?.filter==='selected'?nextReviewChoice(e.target):null;
            const reviewingRecipe=!recipeReview && expandedRecipes.get(toggle.dataset.id)==='selected';
            const position=reviewingRecipe?visibleResetChoices(panel).indexOf(e.target):-1;
            if (e.target.matches('[data-reset-visible]')) {
                for (const box of visibleResetChoices(panel)) box.checked=e.target.checked;
            }
            syncRecipeSelection(panel);
            updateSelectionSummary();
            if (next) next.focus();
            else if (position>=0 && e.target.closest('[hidden]')) {
                const remaining=visibleResetChoices(panel);
                (remaining[position] || remaining.at(-1))?.focus();
            }
        }
        if (e.target.matches('.shop-recipe-servings input')) changeServings(e.target.closest('.shop-recipe-servings'));
    });
    function switchList(list) {
        showingRecipes = list===recipeListOption;
        if (showingRecipes || list===state.active) {
            selection.cancel();
            drawCart();
        } else write({action:'preferences',list}).then(ok=>{if(!ok && state) drawCart();});
    }
    document.addEventListener('change',e=>{
        const {shop,id}=e.target.dataset;
        if (shop==='list') switchList(e.target.value);
        if (shop==='offer') {
            picked=id;
            activeImage=null;
            history.replaceState({...history.state,shop:id},'',location.href);
            drawProduct();
        }
    });
    function createList(trigger) {
        dialog('Create Shopping List', `
            <form class="sl-create-form">
                <label>List name<input name="name" maxlength="100" required autofocus autocomplete="off"
                    placeholder="e.g. Weekend groceries"></label>
                <small>You can find this list under Saved meal shopping lists.</small>
                <p role="alert"></p>
                <footer>${btn('close','Cancel')}<button type="submit" class="shop-primary">Create list</button></footer>
            </form>`);
        const form=modal.querySelector('.sl-create-form');
        const input=form.elements.name;
        const error=form.querySelector('[role=alert]');
        const submit=form.querySelector('[type=submit]');
        const preventClose=event=>event.preventDefault();
        input.focus();
        form.onsubmit=async event=>{
            event.preventDefault();
            if (submit.disabled) return;
            const name=input.value.trim();
            if (!name) {
                error.textContent='Enter a list name.';
                return input.focus();
            }
            error.textContent='';
            modal.addEventListener('cancel',preventClose);
            const controls=modal.querySelectorAll('button,input');
            for (const el of controls) el.disabled=true;
            submit.textContent='Creating…';
            let created;
            try {
                if (!state) await refresh();
                if (!state || busy) {
                    error.textContent='Wait for your shopping lists to load and try again.';
                } else {
                    created=await write({action:'create_list',name},text=>{error.textContent=text;});
                }
            } finally {
                modal.removeEventListener('cancel',preventClose);
                for (const el of controls) el.disabled=false;
                submit.textContent='Create list';
            }
            if (!created) return input.focus();
            modal.close();
            await openEditor(trigger,true);
        };
    }
    async function openEditor(trigger,quick) {
        selection.cancel();
        if(editor || busy) return;
        const savedDialog=trigger.closest('#mealPlanShoppingListsDialog');
        if(savedDialog) {
            window.MealPlanShopping.closeLists();
            if(savedDialog.open) return;
        }
        const opening=drawer!==cart;
        if(opening) toggle(cart,cartButton);
        if(showingRecipes) {
            showingRecipes=false;
            drawCart();
        }
        const requested=trigger.dataset.list;
        if(!state) await refresh();
        if(requested && requested!==state?.active && state)
            await write({action:'preferences',list:requested});
        if(!state || (requested && requested!==state.active) || drawer!==cart || editor)
            return message('Check that the list has finished loading and try again.');
        status.textContent='';
        const snapshot=state;
        let hydrated, editorChanged=false;
        if(opening && !state.cartLoaded) refresh();
        editor=window.createShoppingEditor({
            cart,state,quick,checkedState,freehand:trigger.dataset.shop==='freehand',
            editSource:trigger.dataset.source,
            observed(data) {
                editorChanged=data.revision!==snapshot.revision;
                hydrated=!editorChanged && data.cartLoaded ? data : null;
            },
            reviewSections:()=>api('',{action:'review_sections',list:snapshot.active,revision:snapshot.revision}),
            preview:(text,name)=>api('',{action:'preview_items',text,name,list:snapshot.active,revision:snapshot.revision}),
            async commit(body) {
                generation++;
                busy=true;
                try { return await api('cart',body); }
                finally { busy=false; }
            },
            leave(closing,data,body) {
                editor=null;
                if(data) {
                    if(data.active==='current') {
                        const removed=new Set(body.changes.filter(c=>['remove','manual_remove'].includes(c.kind)).map(c=>c.id));
                        for(const row of snapshot.rows) if(body.clear || removed.has(row.quantity_id)) {
                            for (const n of row.members||[row.package_member||row.name]) {
                                window.ShoppingSelection.clear(n);
                                localStorage.removeItem('item-checked:'+n.trim().toLowerCase().replace(/\s+/g,' '));
                            }
                        }
                    }
                    display(data,true);
                    channel?.postMessage('changed');
                    if(data.active==='current') refreshFullList();
                    if(body.section_moves && data.moveReceipt && window.workspaceHistory) {
                        window.workspaceHistory.organized(data.moveReceipt,body.list,body.section_moves.length);
                    } else message(body.section_moves?'Shopping list reorganized':quick?'Item added':'Shopping list saved');
                } else if(hydrated) display(hydrated);
                else if(!snapshot.cartLoaded || editorChanged) refresh();
                if(closing) close();
                else cart.querySelector('[data-shop="'+(quick?'quick-add':'edit-list')+'"]')?.focus({preventScroll:true});
            },
        });
    }
    function refreshFullList() {
        if(window.shoppingList?.ready() || find('#shoppingListsPage:not([hidden])'))
            window.shoppingList?.refresh();
    }

    async function act(el) {
        const {shop,id,itemKey,storeKey,candidate}=el.dataset;
        if (shop==='edit-options') return editOptions(el.getAttribute('aria-expanded')!=='true',true);
        if (['edit-list','quick-add','by-item','freehand','edit-addition'].includes(shop)) {
            editOptions(false);
            return openEditor(el,shop==='quick-add');
        }
        if (editor && shop!=='cart' && shop!=='close') return editor.exit(true);
        if (shop==='close') return modal.open ? modal.close() : close();
        if (shop==='create-list') return createList(el);
        if (shop==='account') return find('[data-profile-menu-trigger]').click();
        if (shop==='rules') return;
        if (shop==='cart') {
            if (window.shoppingReview?.resume()) return;
            toggle(cart,cartButton,{recipes:true});
            if (drawer===cart) await refresh();
            return;
        }
        if (shop==='retry') return refresh();
        if (shop==='retry-recipes') return drawRecipes();
        if (shop==='view-shopping-list' && !busy) return switchList('current');
        if (shop==='view-recipes' && !busy) return switchList(recipeListOption);
        if (shop==='remove-recipe') return removeRecipe(el);
        if (shop==='recipe-ingredients' || shop==='recipe-filter' || shop==='recipe-all' || shop==='recipe-selected') return toggleRecipeIngredients(el);
        if (shop==='ingredient-add') return addRecipeIngredient(el);
        if (shop==='repair-links') return reviewRecipeLinks(el);
        if (shop==='unlink-recipe' || shop==='move-recipe-item') return changeRecipeLink(el);
        if (shop==='source-quantity' || shop==='link-recipe') return editSourceQuantity(el);
        if (shop==='recipe-selection-clear') return clearResetSelection(el);
        if (shop==='select-all-changes' && el.getAttribute('aria-disabled')!=='true') {
            return setResetChoices(cart.querySelectorAll('[data-reset-choice]'),true);
        }
        if (shop==='clear-all-selections') return clearAllSelections();
        if (shop==='review-selections' && !busy) return setRecipeReview('selected');
        if (shop==='show-changes' && !busy) return setRecipeReview(el.dataset.changeView);
        if (shop==='show-all-recipes' && !busy) {
            const active=cart.querySelector('[data-shop=show-changes][aria-pressed=true]');
            setRecipeReview(null);
            return active?.focus({preventScroll:true});
        }
        if (shop==='reset-change-category') return resetAcrossRecipes(el.dataset.category);
        if (shop==='reset-all-changes') return resetAcrossRecipes('all');
        if (shop==='reset-all-selected') return resetAcrossRecipes('selected');
        if (shop==='recipe-reset' || shop==='recipe-category-reset' || shop==='recipe-selection-reset') return resetRecipeIngredients(el);
        if (shop==='ingredient-reset') return resetIngredient(el);
        if (shop==='ingredient-quantity' || shop==='ingredient-remove') return editRecipeIngredient(el);
        if (shop==='recipe-step') return changeServings(el.closest('.shop-recipe-servings'),Number(el.dataset.delta));
        if (shop==='scan') {
            modal.close();
            const scan=find('.recipe-preview-active .reading-bulk:not([hidden])');
            if (scan && !scan.disabled) {
                if (drawer && !shell.hasAttribute('data-dock')) close();
                scan.click();
            } else await scanPicker();
            return;
        }
        if (shop==='back') return history.state?.shop ? history.back() : hideProduct();
        if (!state||shop==='browse'||shop==='detail') await refresh();
        if (!state) return message('Could not load shopping data. Try again.');
        if (shop==='browse') return picker();
        if (shop==='location') return locationDialog(el);
        if (shop==='address') {
            if (window.homeAddressWorkspace?.editing()) return;
            const result=await api('',{action:'address',id});
            window.homeAddressWorkspace?.update(result);
            window.storesWorkspace?.invalidate();
            modal.close();
            await refresh();
            channel?.postMessage('changed');
            message('Shopping address updated. Refresh local offers in Stores.');
        }
        if (shop==='place'||shop==='pickup'||shop==='delivery') {
            const updated = await write({action:'preferences',...(shop==='place'?{location:id}:{method:shop})});
            if (!modal.open || !state) return;
            if (shop==='place' && updated) return modal.close();
            for (const button of modal.querySelectorAll('.shop-method button'))
                button.setAttribute('aria-pressed',String(button.dataset.shop===state.method));
            for (const radio of modal.querySelectorAll('[data-shop=place]'))
                radio.checked = radio.dataset.id===state.location;
            if (updated) modal.querySelector('[role=alert]').textContent='';
        }
        if (shop==='detail') {
            const v=state.offers.find(o=>(!candidate||o.candidate===candidate) && (!storeKey||o.store===storeKey)
                    && (!itemKey||o.ingredients.includes(itemKey)));
            if (!v) return message('That offer is unavailable. Refresh your product choices.');
            return openProduct(v.id);
        }
        if (shop==='product') return openProduct(id);
        if (shop==='size' && offerById(id)?.package!==offerById(picked)?.package) return openProduct(id);
        if (shop==='photo') { activeImage=id; drawProduct(); }
        if (shop==='zoom') dialog(id+' · Retailer photo',img(offerById(picked).photos[id],id));
        if (shop==='result') return follow({category:'scan',id:scanFor(offerById(picked))?.key});
        if (shop==='full') {
            close(false);
            if (state.active==='current') {
                if (find('#shoppingListsPage')) {
                    hideProduct();
                    await window.openAppPage('shoppingListsPage',{targetId:'shoppingViewsSection'});
                    window.showView?.('section');
                } else {
                    sessionStorage.setItem('shop-list:'+viewer,'current');
                    location.assign(home+'#shoppingListsPage');
                }
            } else if (find('#mealPlanShoppingListsDialog')) window.MealPlanShopping.openList(state.active,cartButton);
            else {
                sessionStorage.setItem('shop-list:'+viewer,state.active);
                location.assign(home+'#shoppingListsPage');
            }
        }
        if (['minus','plus','add','remove'].includes(shop)) {
            const change=shop==='plus'?1:shop==='add'?amount:-1;
            if (!id && shop!=='add') {
                amount=Math.min(9999,Math.max(1,amount+change));
                return drawProduct();
            }
            const offer=id||picked;
            const quantity=shop==='remove'?0:(counts.get(offer)||0)+change;
            if (await write({action:'quantity',offer,quantity}) && shop==='add') {
                amount=1;
                drawProduct();
                product.scrollTop=0;
                if (drawer!==cart) {
                    toggle(cart,cartButton);
                    refresh();
                }
                message('Added to '+state.lists.find(row=>row.id===state.active).name);
            }
        }
    }
    document.addEventListener('click',e=>{
        const el=e.target.closest('[data-shop]');
        if (modal.contains(e.target) && e.target.closest('a')) modal.close();
        if (e.target.closest('[data-scan-recipe]')) sessionStorage.setItem('shop-scan:'+viewer,e.target.closest('a').href);
        if (drawer && !editor && drawer!==review && !drawer.contains(e.target) && !modal.contains(e.target) && !e.target.closest('#notificationBell,.shop-cart,.shop-location,#pantryReconcile,.pick-dialog,.eh-notice')
            && !shell.hasAttribute('data-dock')) close(false);
        if (!product.hidden && e.target.closest('[data-app-nav-link],.app-sidebar a,.app-mobile-bottom-nav a,.app-global-search-dropdown a')) {
            alternatives=null;
            hideProduct();
        }
        if (!el) return;
        if (el.closest('[data-app-mobile-nav-drawer]')) window.setAppMobileNavigationOpen(false);
        act(el).catch(error=>message(error.message));
    });
    function addEntryPoints() {
        for (const page of ['storesPage','priceComparisonPage','shoppingListsPage']) {
            const root=find('#'+page);
            if (root && !root.querySelector('[data-shop=browse]')) (root.querySelector('.sl-tools .view-control-row') || root).insertAdjacentHTML('afterbegin',btn('browse','Browse saved products'));
        }
    }
    addEntryPoints();
    window.addEventListener('shopping-check-changed',()=>{
        channel?.postMessage('changed');
        if (drawer===cart && state && !editor) display(state,true);
        refresh();
    });
    document.addEventListener('change',event=>{
        if (state?.active==='current' && event.target.matches('.item-check')) display(state,true);
    });
    if (channel) channel.onmessage=()=>{refresh();refreshFullList();};
    window.shoppingQuantityToken = async () => state?.csrf || (await api()).csrf;
    window.addEventListener('pantry-filter',e=>{
        if (drawer===cart && state?.active===e.detail && !editor) {
            drawCart();
            cart.querySelector('[data-pb-filter]')?.focus({preventScroll:true});
        }
    });
    window.addEventListener('pantry-updated',()=>{
        channel?.postMessage('changed');
        refreshFullList();
        refresh();
    });
    window.addEventListener('shopping-quantities-applied',event=>{
        if (state?.active===event.detail && state.cartLoaded) {
            // The dock already received a fresh review. Fetch the full cart
            // only when it is visible, and never redraw old quantities on Back.
            if (drawer===review) {
                state.cartLoaded=false;
                cart.replaceChildren();
            } else refresh();
        }
        channel?.postMessage('changed');
    });
    let activation;
    function onActivation() {
        clearTimeout(activation);
        const scheduled = generation;
        if (!document.hidden) activation=setTimeout(()=>{
            if (scheduled===generation && !cart.querySelector('[data-shop=retry]')) refresh();
        },60);
    }
    window.addEventListener('focus',onActivation);
    document.addEventListener('visibilitychange',onActivation);
    const watch=find('#shoppingListsPage');
    if (watch) {
        let later;
        new MutationObserver(()=>{
            clearTimeout(later);
            const scheduled = generation;
            later=setTimeout(()=>{
                if (!watch.hidden && scheduled===generation && !cart.querySelector('[data-shop=retry]')) refresh();
            },300);
        }).observe(watch,{attributes:true,attributeFilter:['hidden']});
    }
    const initialRefresh = window.recipeHeaderReady ? window.recipeHeaderReady.then(refresh) : refresh();
    const historyPage = find('#purchaseHistoryPage');
    if (historyPage) {
        window.PurchaseHistory({
            root:historyPage, esc:escape, recipeLabel, price,
            async load() {
                const [{history,budgets,spending}] = await Promise.all([api('history'), initialRefresh]);
                return {groups:history, budgets, spending, offers:state?.offers || []};
            },
            saved(data, mode) {
                if (mode==='cart') return window.shoppingWorkspace.selectionSaved(data);
                if (window.workspaceHistory) window.workspaceHistory.shoppingSelectionSaved(data.message,data.marker);
                else message(data.message);
                return refresh();
            }
        });
    }
    initialRefresh.then(()=>{
        if (state) window.shoppingReview?.restore();
        reflect();
        for (const [key,target] of [['list','#shoppingListsPage'],['date','#mealPlannerPage']]) {
            const name='shop-'+key+':'+viewer;
            const value=sessionStorage.getItem(name);
            if (value && location.hash===target && find(target)) {
                sessionStorage.removeItem(name);
                if (key==='list' && value==='current') window.showView?.('section');
                else if (key==='list') window.MealPlanShopping.openList(value,cartButton);
                else window.refreshMealPlannerWorkspace({date:value});
            }
        }
    });
    if (sessionStorage.getItem('shop-scan:'+viewer)===location.href) {
        sessionStorage.removeItem('shop-scan:'+viewer);
        const observer=new MutationObserver(()=>{
            const scan=find('.reading-bulk:not([hidden]):enabled');
            if (scan) {observer.disconnect();scan.click();}
        });
        observer.observe(find('#appContent'),{subtree:true,attributes:true,childList:true});
        setTimeout(()=>observer.disconnect(),30000);
    }
})();
