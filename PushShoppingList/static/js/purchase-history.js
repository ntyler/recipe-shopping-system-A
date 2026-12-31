// Purchase line identity stays independent of product, position and disclosure state.
window.PurchaseHistory = function ({modal, dialog, groups, esc, btn, recipeLabel, offers, price, saved}) {
    const lines = new Map(), selected = new Set();
    const button = (action,label,attrs='')=>`<button type="button" data-ph="${action}" ${attrs}>${esc(label)}</button>`;
    const describe = group=>[group.date,group.name,group.store!==group.name && group.store,group.total,group.currency].filter(Boolean).join(' · ');
    const offerFor = line=>offers.find(v=>v.id===line.id) || (line.code && offers.find(v=>v.code===line.code));
    function lineHTML(line,group) {
        const offer=offerFor(line);
        lines.set(line.uid,{...line,group,offer});
        return `<div class="ph-item">
            <button type="button" data-purchase="${esc(line.uid)}" aria-label="Select ${esc(line.name)}" aria-pressed="false">
                <span class="ph-mark" aria-hidden="true"></span>
                <span><strong>${esc(line.name)}</strong>${line.size?`<small>${esc(line.size)}</small>`:''}</span>
                <span class="ph-qty">${esc(line.previous)}</span>
            </button>
            ${offer ? btn('product','Buy again',`data-id="${esc(offer.id)}"`) : ''}
        </div>`;
    }
    function groupHTML(group) {
        return `<details class="ph-group"><summary>
            <input type="checkbox" aria-label="Select purchases from ${esc(describe(group))}" hidden>
            <span>${esc(describe(group))}</span></summary>
            ${group.recipes?.length ? `<div class="shop-history-recipes"><strong>Recipes</strong> ${group.recipes.map(r=>recipeLabel(r)).join(' · ')}</div>`:''}
            ${group.lines.map(line=>lineHTML(line,group)).join('')||'<small>No individual products recorded.</small>'}
            ${group.incomplete && group.lines.length?'<small>Only recorded items are available for selection.</small>':''}
            ${group.text ? `<p>${esc(group.text)}</p>` : ''}
            ${group.receipt?`<a class="shop-link" href="/pantry/receipts/${encodeURIComponent(group.receipt)}/file" target="_blank" rel="noopener">View receipt ↗</a>`:''}
        </details>`;
    }

    const content=groups.map(groupHTML).join('');
    dialog('Purchase History',`<div class="ph-root">
        <section class="ph-main">
            <div class="ph-list">
                <div class="ph-search"><input type="search" placeholder="Search purchases" aria-label="Search purchases">
                ${button('select','Select',lines.size?'':'disabled')}</div>
                ${content||'<p>No completed shopping trips or purchases yet.</p>'}
                <small data-empty hidden>No matching purchases.</small>
            </div>
            <div class="ph-bar" role="group" aria-label="Purchase actions" hidden>
                <div class="ph-flex"><strong aria-live="polite"></strong>${button('all','Select all') }${button('more','More') }${button('cancel','Cancel')}</div>
                <div class="ph-pair">${button('cart','Buy again','class="shop-primary"') }${button('pantry','Add to Pantry')}</div>
            </div>
        </section>
        <section class="ph-view" hidden></section>
    </div>`);
    const root=modal.querySelector('.ph-root');
    const get=selector=>root.querySelector(selector);
    const main=get('.ph-main'), list=get('.ph-list'), bar=get('.ph-bar'), panel=get('.ph-view');
    const search=get('[type=search]'), select=get('[data-ph=select]'), close=modal.querySelector('[data-shop=close]');
    const abort=new AbortController(), {signal}=abort;
    const rows=[...list.querySelectorAll('[data-purchase]')];
    const buckets=[...list.querySelectorAll('.ph-group')].map((node,i)=>({
        node, group:groups[i], check:node.querySelector('summary input'),
        keys:groups[i].lines.map(line=>line.uid),
        context:[describe(groups[i]),groups[i].text,...(groups[i].recipes||[]).map(r=>r.name)].join(' ').toLowerCase()
    }));
    let picking=false, anchor=null, focusBefore, version=0, saving=false;
    let matches=new Set(lines.keys());
    const visible=()=>buckets.filter(b=>b.node.open).flatMap(b=>b.keys.filter(id=>matches.has(id)));
    const valueOf=row=>row.dataset.purchase;
    function sync() {
        main.classList.toggle('ph-selecting',picking);
        select.setAttribute('aria-pressed',String(picking));
        bar.hidden=!picking;
        for (const row of rows) {
            const id=valueOf(row);
            row.parentNode.hidden=!matches.has(id);
            row.setAttribute('aria-pressed',String(selected.has(id)));
        }
        for (const {keys,check} of buckets) {
            const filtered=keys.filter(k=>matches.has(k));
            const count=filtered.filter(k=>selected.has(k)).length;
            check.hidden=!picking || !filtered.length;
            check.checked=!!count && count===filtered.length;
            check.indeterminate=!!count && count!==filtered.length;
        }
        if (!picking) return;
        const hidden=selected.size-visible().filter(id=>selected.has(id)).length;
        bar.querySelector('strong').textContent=selected.size+' selected'+(hidden?' · '+hidden+' hidden':'');
        for (const b of bar.querySelectorAll('.ph-pair button')) b.disabled=!selected.size;
        const all=get('[data-ph=all]');
        all.disabled=!matches.size;
        const filtered=matches.size!==lines.size;
        const allPicked=matches.size && [...matches].every(id=>selected.has(id));
        all.textContent=allPicked?(filtered?'Clear matches':'Clear all'):(filtered?'Select matches':'Select all');
        all.title='All matching items, including collapsed purchases';
    }
    const set=(ids,on=true)=>{ for (const id of ids) on?selected.add(id):selected.delete(id); };
    function toggle(row,event) {
        const id=valueOf(row);
        const order=visible();
        if (event?.shiftKey && order.includes(anchor) && order.includes(id)) {
            const a=order.indexOf(anchor), b=order.indexOf(id);
            set(order.slice(Math.min(a,b),Math.max(a,b)+1));
        } else {
            set([id],!selected.has(id));
            anchor=id;
        }
        picking=selected.size>0;
        sync();
    }
    function clear() {
        const restore=bar.contains(document.activeElement);
        const position=list.scrollTop;
        selected.clear();
        picking=false;
        anchor=null;
        sync();
        if (restore) select.focus({preventScroll:true});
        // Headers can unwrap when the group checkboxes disappear. Keep enough
        // room below the last row to avoid clamping a scroll near the end.
        if (list.scrollTop!==position) {
            const gap=position+list.clientHeight-list.scrollHeight;
            if (gap>0) list.style.paddingBottom=(parseFloat(getComputedStyle(list).paddingBottom)+gap)+'px';
            list.scrollTop=position;
        }
    }
    function selectAll() {
        if (!matches.size) return;
        picking=true;
        set(matches);
        sync();
    }
    for (const {node,keys,check} of buckets) {
        node.addEventListener('toggle',sync);
        check.onclick=e=>e.stopPropagation();
        check.onchange=()=>{
            set(keys.filter(k=>matches.has(k)),check.checked);
            sync();
        };
    }
    search.oninput=()=>{
        list.style.removeProperty("padding-bottom");
        const q=search.value.trim().toLowerCase();
        matches=new Set();
        for (const {node,keys,context} of buckets) {
            const groupMatch=context.includes(q);
            const hits=keys.filter(k=>{
                const l=lines.get(k);
                return groupMatch || [l.name,l.size,l.code,l.brand,l.store,l.sku].join(' ').toLowerCase().includes(q);
            });
            node.hidden=!groupMatch && !hits.length;
            hits.forEach(id=>matches.add(id));
        }
        get('[data-empty]').hidden=!groups.length || buckets.some(b=>!b.node.hidden);
        anchor=null;
        sync();
    };
    window.RecipeSelection.bind(list,{
        host:modal, scroller:list, signal, cards:'[data-purchase]', links:'[data-purchase]',
        enabled:()=>panel.hidden, active:()=>picking && panel.hidden,
        start:toggle, toggle, range:row=>toggle(row,{shiftKey:true}), cancel:clear
    });
    list.addEventListener('click',event=>{
        const row=event.target.closest('[data-purchase]');
        if (row) toggle(row,event);
    });
    modal.addEventListener('close',()=>abort.abort(),{once:true});
    modal.addEventListener('cancel',e=>{
        if (saving || !panel.hidden || picking) {
            e.preventDefault();
            if (!saving) panel.hidden?clear():back();
        }
    },{signal});
    modal.addEventListener('keydown',e=>{
        if (e.key==='Escape' && !panel.hidden) {
            e.preventDefault();
            if (!saving) back();
        } else if (panel.hidden && (e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='a' && !e.target.matches('input[type=search]')) {
            e.preventDefault();
            selectAll();
        }
    },{signal});
    sync();
    // Keep the original scroll container and its focus target mounted during review.
    function back() {
        if (saving) return;
        version++;
        panel.hidden=true;
        panel.replaceChildren();
        main.inert=false;
        (focusBefore?.getClientRects().length ? focusBefore : select).focus({preventScroll:true});
    }
    function show(title,body,footer='') {
        if (panel.hidden) focusBefore=document.activeElement;
        main.inert=true;
        panel.hidden=false;
        panel.innerHTML=`<div class="ph-top">${button('back','‹ Back','class="shop-link"')}<h3>${esc(title)}</h3></div>
            <div class="ph-body">${body}</div>
            <div class="ph-error" role="alert" hidden></div>${footer}`;
        get('[data-ph=back]').focus({preventScroll:true});
        return ++version;
    }
    function error(message) {
        const target=get('.ph-error');
        target.textContent=message;
        target.hidden=!message;
    }
    const request=(mode,ids,body={})=>window.shoppingWorkspace.selectionRequest({
        action:'purchase_history', stage:'review', mode, ids, ...body
    });
    function source(line) {
        return [line.group.date,line.store||line.group.store||line.group.name,line.previous].filter(Boolean).join(' · ');
    }
    function selectedItems(compare) {
        const body=[...selected].map(id=>{
            const line=lines.get(id);
            const choices=compare && line.offer?.package ? offers.filter(v=>!v.disabled && v.package===line.offer.package && v.cents!=null) : [];
            return `<article><strong>${esc(line.name)}</strong><small>${esc(source(line))}</small>
                ${compare ? (choices.length?choices.map(v=>`<div class="ph-flex"><span>${esc([v.label,v.size].filter(Boolean).join(' · '))}</span><b>${esc(price(v))}</b></div>`).join(''):'<small>No matching prices available.</small>') : button('remove','Deselect',`data-id="${esc(id)}" class="shop-link"`)}
            </article>`;
        }).join('');
        show(compare?'Compare prices':'Review selected ('+selected.size+')',
            (compare?'<small>Saved prices for matching packages at enabled stores.</small>':'')+body);
    }
    function options(values,current) {
        return values.map(({value,label})=>`<option value="${esc(value)}" ${value===current?'selected':''}>${esc(label)}</option>`).join('');
    }
    async function more() {
        const ids=[...matches];
        const stores=[...new Set(ids.map(id=>lines.get(id).store||lines.get(id).group.store).filter(Boolean))].sort();
        const trips=buckets.filter(b=>b.keys.some(k=>matches.has(k))).map(b=>({label:describe(b.group),value:b.group.group}));
        const smart=[['missing','Missing from pantry'],['low','Below target'],['in_cart','Already in cart'],['verify','Needs review']];
        const current=show('More actions',`
            <div class="ph-pair">${button('review','Review selected',selected.size?'':'disabled') }${button('compare','Compare prices',selected.size?'':'disabled')}</div>
            <h4>Select items</h4>
            <small>Selections add to your existing picks. Filters apply except for an entire trip or receipt.</small>
            <div class="ph-pair">${button('visible','Visible ('+visible().length+')',visible().length?'':'disabled') }${button('matching','All matching ('+ids.length+')',ids.length?'':'disabled')}</div>
            <label>Entire trip or receipt<select data-group><option value="">Choose a purchase…</option>${options(trips)}</select></label>
            <label>Store<select data-store><option value="">Choose a store…</option>${options(stores.map(value=>({label:value,value})))}</select></label>
            <div class="ph-pair"><label>From<input type="date" data-from></label><label>Through<input type="date" data-through></label></div>
            ${button('date','Select date range')}
            <h4>Smart selection</h4>
            <div class="ph-smart" role="status">${ids.length?'Checking pantry and cart…':'No matching items.'}</div>
            ${button('clear','Clear selection','class="shop-link"')}`);
        if (!ids.length) return;
        try {
            const data=await request('cart',ids);
            if (signal.aborted || current!==version) return;
            const smartBox=get('.ph-smart');
            smartBox.replaceChildren();
            for (const [key,label] of smart) {
                const hits=data.lines.filter(r=>key==='verify'?r.status==='verify':r[key]).map(r=>r.uid);
                const pick=document.createElement('button');
                pick.type='button';
                pick.textContent=label+' ('+hits.length+')';
                pick.disabled=!hits.length;
                pick.onclick=()=>choose(hits);
                smartBox.append(pick);
            }
        } catch (e) {
            if (current===version && !signal.aborted) get('.ph-smart').textContent=e.message;
        }
    }
    function choose(ids) {
        if (!ids.length) return error('No purchases matched. Try another range or search.');
        set(ids);
        picking=true;
        sync();
        back();
    }
    const labels={
        add:'Suggested', covered:'Enough on hand', cart:'Already in cart', verify:'Needs verification',
        ready:'Ready', duplicate:'Possible duplicate', partial:'Partially imported', imported:'Already imported'
    };
    const field=(name,label,value,attrs='')=>`<label>${label}<input name="${name}" value="${esc(value)}" ${attrs}></label>`;
    function pantryFields(row,data) {
        return `<label>Storage<select name="location">${options(data.locations,row.location)}</select></label>
            <details ${row.date?'':'open'}><summary>Product, dates and status</summary>
                ${field('name','Product name',row.name,'maxlength="140"')}
                <div class="ph-pair">
                ${field('date','Purchased',row.date,`type="date" max="${esc(data.today)}"`)}
                ${field('expiration','Expiration',row.expiration,'type="date"')}</div>
                <label>Status<select name="status">
                    <option value="available">Available</option><option value="opened">Opened</option><option value="frozen">Frozen</option>
                </select></label>
                ${field('status_date','Status date',data.today,`type="date" max="${esc(data.today)}"`)}
            </details>`;
    }
    function reviewLine(row,data,cart) {
        const line=lines.get(row.uid);
        const included=['ready','add','partial'].includes(row.status);
        const flagged=['duplicate','imported','verify'].includes(row.status);
        const original=line.amount && line.measure;
        const description=cart ? `<small>
            ${row.target?`${row.saved?'Saved target':'Target'} ${esc(row.target_label)} · `:''}Have ${esc(row.have)} · Free ${esc(row.free)} · In cart ${esc(row.cart)}
            ${row.need!=='0'?` · Need ${esc(row.need)}`:''}
            </small>` : '';
        const warning=row.warning || ({
            imported:'Previously added to Pantry. Adding again creates another batch.',
            duplicate:'Check for a matching batch before adding another.',
            partial:'Only the unimported amount is suggested.',
            verify:'Check the quantity, unit and purchase date.'
        })[row.status];
        return `<article data-uid="${esc(row.uid)}">
            <label class="ph-include"><input name="include" type="checkbox" ${included?'checked':''}>
                <span><strong>${esc(line.name)}</strong><small>${esc(source(line))}</small></span>
            </label>
            <span class="ph-status ${flagged?'ph-warn':''}">${labels[row.status]}</span>
            ${cart && row.name.toLowerCase()!==line.name.toLowerCase()?`<small>Buy as ${esc(row.name)}</small>`:''}
            ${description}
            ${cart && row.package_note?`<small>${esc(row.package_note)}</small>`:''}
            ${warning?`<small class="ph-warn">${esc(warning)}</small>`:''}
            <div class="ph-fields" ${included?'':'hidden'}>
                ${flagged?`<label class="ph-include"><input type="checkbox" name="confirm">${row.status==='imported'?'Add another batch':'I verified this item'}</label>`:''}
                <div class="ph-pair">
                    ${field('amount',cart?'Amount to buy':'Amount to add',cart?(row.suggestion==='0'?'':row.suggestion):row.amount,'maxlength="30" placeholder="Amount"')}
                    ${field('unit','Unit',row.unit,'maxlength="30" placeholder="e.g. each"')}
                </div>
                ${cart && original ? button('original','Use original amount','class="shop-link"') : ''}
                ${cart?'':pantryFields(row,data)}
            </div>
        </article>`;
    }
    async function review(mode) {
        const cart=mode==='cart', title=cart?'Buy again':'Add to Pantry';
        const ids=[...selected];
        const current=show(title,'<p role="status">Checking purchases and quantities…</p>');
        try {
            const data=await request(mode,ids);
            if (current!==version || signal.aborted) return;
            const counts=new Map();
            for (const row of data.lines) counts.set(row.status,(counts.get(row.status)||0)+1);
            show(title,`<small>${cart?'Add the shortage to your current shopping list. Free excludes expired and reserved stock.':'Create separate inventory batches. Verify the dates and the amount you still have.'}</small>
                <p class="ph-counts">${[...counts].map(([key,n])=>labels[key]+' ('+n+')').join(' · ')}</p>
                ${data.lines.map(row=>reviewLine(row,data,cart)).join('')}`,
                `<div class="ph-foot">${button('save','Review','class="shop-primary"')}</div>`);
            const save=get('[data-ph=save]');
            const articles=[...panel.querySelectorAll('[data-uid]')];
            const included=()=>articles.filter(a=>a.querySelector('[name=include]').checked);
            function update(event) {
                const article=event?.target.closest('[data-uid]');
                if (article) {
                    article.querySelector('.ph-fields').hidden=!article.querySelector('[name=include]').checked;
                    if (event.target.name==='status' && event.target.value==='frozen')
                        article.querySelector('[name=location]').value='freezer';
                }
                error('');
                const n=included().length;
                save.disabled=!n;
                save.textContent=(cart?'Add to cart':'Add to Pantry')+' ('+n+')';
            }
            for (const article of articles) article.oninput=update;
            update();
            save.onclick=async()=>{
                if (saving) return;
                const entries=included().map(article=>{
                    const result={uid:article.dataset.uid};
                    for (const field of article.querySelectorAll('.ph-fields [name]')) {
                        result[field.name]=field.type==='checkbox'?field.checked:field.value.trim();
                    }
                    return result;
                });
                saving=true;
                panel.inert=true;
                close.disabled=true;
                save.disabled=true;
                save.textContent='Saving…';
                try {
                    const result=await request(mode,ids,{stage:'apply',entries,token:data.token});
                    await saved(result,mode);
                } catch (e) {
                    update();
                    error(e.message);
                } finally {
                    saving=false;
                    panel.inert=false;
                    close.disabled=false;
                }
            };
        } catch (e) {
            if (current===version && !signal.aborted) {
                get('.ph-body').replaceChildren();
                error(e.message);
            }
        }
    }
    panel.addEventListener('change',e=>{
        if (e.target.matches('[data-group]') && e.target.value)
            choose(buckets.find(b=>b.group.group===e.target.value).keys);
        if (e.target.matches('[data-store]') && e.target.value)
            choose([...matches].filter(id=>(lines.get(id).store||lines.get(id).group.store)===e.target.value));
    });
    root.addEventListener('click',e=>{
        const el=e.target.closest('[data-ph]');
        if (!el || saving) return;
        const action=el.dataset.ph;
        switch (action) {
            case 'select': if (picking) clear(); else { picking=true; sync(); } break;
            case 'cancel': clear(); break;
            case 'all': if ([...matches].every(id=>selected.has(id))) {set(matches,false);sync();} else selectAll(); break;
            case 'more': more(); break;
            case 'visible': choose(visible()); break;
            case 'matching': choose([...matches]); break;
            case 'date': {
                const from=get('[data-from]').value, to=get('[data-through]').value;
                if ((!from && !to) || (from && to && from>to)) return error('Choose a valid date range.');
                choose([...matches].filter(id=>{
                    const day=lines.get(id).group.date;
                    return day && (!from || day>=from) && (!to || day<=to);
                }));
                break;
            }
            case 'review': case 'compare': selectedItems(action==='compare'); break;
            case 'remove': {
                selected.delete(el.dataset.id);
                el.closest('article').remove();
                sync();
                get('.ph-top h3').textContent='Review selected ('+selected.size+')';
                if (!selected.size) { back(); clear(); }
                break;
            }
            case 'back': back(); break;
            case 'clear': back(); clear(); break;
            case 'cart': case 'pantry': review(action); break;
            case 'original': {
                const article=el.closest('article'), line=lines.get(article.dataset.uid);
                article.querySelector('[name=amount]').value=line.amount;
                article.querySelector('[name=unit]').value=line.measure;
                break;
            }
        }
    });
};
