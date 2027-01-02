// Keep line identity independent of the active trip, search and receipt links.
window.PurchaseHistory = function ({root, load, esc, recipeLabel, price, saved}) {
    const get = selector => root.querySelector(selector);
    const list = get('.ph-list'), trips = get('.ph-trips'), panel = get('.ph-view');
    const addPurchase = get('.ph-create-card');
    const panes = get('.ph-panes'), bar = get('.ph-bar'), notice = get('.ph-notice');
    const search = get('[type=search]'), store = get('[data-filter-store]'), month = get('[data-filter-month]');
    const icons = get('[data-ph-icons]').content;
    const icon = name => icons.querySelector(`[data-name="${name}"]`).innerHTML;
    const button = (action,label,attrs='')=>`<button type="button" data-ph="${action}" ${attrs}>${esc(label)}</button>`;
    const lines = new Map(), selected = new Set(), matches = new Set();
    let buckets = [], offers = [], current, anchor, version = 0, saving = false;
    const locale = window.interfaceFormats?.language;
    const monthLabel = new Intl.DateTimeFormat(locale,{month:'long',year:'numeric'});
    const shortDay = new Intl.DateTimeFormat(locale,{month:'short',day:'numeric'});
    const fullDay = new Intl.DateTimeFormat(locale,{dateStyle:'full'});
    const normalize = value => String(value || '').trim().toLocaleLowerCase();
    const linkedReceipt=group=>group.matches?.includes(group.linked_to);
    const purchaseMonth=group=>group.date?.slice(0,7) || 'unknown';
    const count = n => `${n} item${n===1?'':'s'}`;
    const describe = group => [group.date,group.name,group.store!==group.name && group.store,group.total,group.currency].filter(Boolean).join(' · ');
    const title = group => group.store || group.name || 'Shopping trip';
    function day(group,format=fullDay) {
        const date = new Date(group.date+'T12:00:00');
        if (isNaN(date)) return 'Date unavailable';
        const uploaded = group.kind==='receipt' && !group.purchase_date;
        return (uploaded && format!==monthLabel?'Uploaded ':'') + format.format(date);
    }
    function money(amount,currency) {
        if (amount==null || String(amount).trim()==='') return '';
        const n=Number(amount);
        if (!Number.isFinite(n) || !/^[A-Z]{3}$/.test(currency || '')) return [amount,currency].filter(Boolean).join(' ');
        return n.toLocaleString(window.interfaceFormats?.numberLocale,{style:'currency',currency});
    }
    const views=[...root.querySelectorAll('[data-mode]')];
    const insights=window.PurchaseInsights?.create({esc,icon,photo,day,money,selected});
    const overview=get('.ph-spending');
    const spending=window.PurchaseSpending({root:overview,esc,icon,storeMark,locale});
    let mode='trips', activeProduct, productList=[], preferredProduct, focusTrip, spendingRow, locateReceipt;
    function switchView(next,id) {
        mode=next;
        panes.dataset.mode=mode;
        panes.classList.toggle('ph-open',!!id);
        for (const view of views) view.setAttribute('aria-pressed',String(view.dataset.mode===mode));
        const showingSpend=mode==='spending';
        get('.ph-filters').hidden=showingSpend;
        overview.hidden=!showingSpend;
        if (showingSpend) {
            panes.hidden=notice.hidden=true;
            // Keep the expanded store, its filters and scroll position on a direct return.
            if (spendingRow) {
                spendingRow.focus();
                spendingRow=null;
                return;
            }
            return spending.open(store.value,month.value);
        }
        trips.setAttribute('aria-label',mode==='prices'?'Products':'Shopping trips and receipts');
        if (id && mode==='trips') focusTrip=lines.get(id).group;
        if (id && mode==='prices') {
            const line=lines.get(id), query=normalize(search.value);
            preferredProduct=window.PurchaseInsights.productKey(line);
            // A match on the receipt text alone would hide the requested product.
            if (!line.query.includes(query) && !normalize(line.group.store).includes(query)) search.value='';
        }
        filter();
        if (id && !panes.hidden) {
            if (mode==='trips') {
                if (focusLine(id) && attachment(current)) syncTripItem(current,id,'Price history');
            } else get('.ph-heading h2')?.focus({preventScroll:true});
        }
    }
    function focusLine(id,highlight=false) {
        const item=list.querySelector(`[data-purchase="${CSS.escape(id)}"]`);
        if (!item) return false;
        if (highlight) {
            list.querySelector('[data-purchase][aria-current]')?.removeAttribute('aria-current');
            item.setAttribute('aria-current','true');
        }
        item.focus({preventScroll:true});
        item.scrollIntoView({block:mode==='frequent'?'center':'nearest'});
        const preview=list.querySelector('.ph-locate[open]');
        if (preview) {
            // A sticky receipt can cover the row after a full-size preview shrinks.
            list.scrollTop-=Math.max(0,preview.getBoundingClientRect().bottom-item.getBoundingClientRect().top);
        }
        return true;
    }
    function showReceipt(id,{page,ids}={}) {
        for (const entry of list.querySelectorAll('.ph-receipt-match')) entry.classList.remove('ph-receipt-match');
        list.querySelector('.ph-match-count')?.remove();
        const proof=list.querySelector('.ph-proof details');
        let preview;
        if (proof) {
            proof.classList.add('ph-preview');
            proof.open=true;
            if (id) {
                proof.classList.add('ph-locate');
                preview=locateReceipt(ids?{ids:new Set(ids),focusId:id}:id,page);
            }
        }
        if (!id || !focusLine(id,true))
            list.querySelector('.ph-heading h2')?.focus({preventScroll:true});
        return preview;
    }
    function includeTrip(trip) {
        if (store.value!==trip.storeKey) store.value='';
        if (month.value!==trip.monthKey) month.value='';
    }
    function revealItem(trip,id,page) {
        const ids=tripItemIds(trip,id);
        // The receipt may stay open while the user changes trips, filters or views.
        const hidden=ids.some(uid=>!matches.has(uid));
        if (mode!=='trips' || current!==trip || hidden) {
            if (hidden || mode!=='trips') search.value='';
            includeTrip(trip);
            focusTrip=trip.group;
            switchView('trips');
        }
        panes.classList.add('ph-open');
        const preview=showReceipt(id,{page});
        if (ids.length<2) return;

        const related=new Set(ids);
        const entries=[];
        for (const item of list.querySelectorAll('[data-purchase]')) {
            if (!related.has(item.dataset.purchase)) continue;
            const entry=item.closest('.ph-entry');
            entry.classList.add('ph-receipt-match');
            entries.push(entry);
        }
        const label=document.createElement('span');
        label.className='ph-match-count';
        label.textContent=entries.length+' matches';
        list.querySelector('.ph-items-heading h3').append(label);

        // The receipt stays pinned above the items and can change height as a file loads.
        const target=list.querySelector('[data-purchase][aria-current=true]').closest('.ph-entry');
        function align() {
            if (!label.isConnected) return;
            const pane=list.getBoundingClientRect();
            const top=pane.top+list.querySelector('.ph-proof').getBoundingClientRect().height;
            const start=entries[0].getBoundingClientRect().top;
            const end=entries.at(-1).getBoundingClientRect().bottom;
            if (end-start>pane.bottom-top) {
                const row=target.getBoundingClientRect();
                list.scrollTop+=(row.top+row.bottom-top-pane.bottom)/2;
            } else if (end>pane.bottom) list.scrollTop+=Math.ceil(end-pane.bottom);
            else if (start<top) list.scrollTop-=Math.ceil(top-start);
        }
        align();
        preview?.then(align);
    }
    function focusFrequent(id) {
        const {products,productKey}=window.PurchaseInsights;
        const key=productKey(lines.get(id));
        // The displayed row uses the latest matching purchase, even for an older receipt.
        const findRow=()=>productList.find(product=>product.id===key);
        list.querySelector('.ph-repeat[aria-current]')?.removeAttribute('aria-current');
        if (!findRow() && (search.value || store.value || month.value)) {
            let candidates=[...lines.values()].filter(line=>!linkedReceipt(line.group) && productKey(line)===key);
            const repeats=rows=>products(rows)[0]?.count>=2;
            if (!repeats(candidates)) return false;
            // Keep filters that still allow the product to appear on two distinct trips.
            function retain(field,test) {
                if (!field.value) return;
                const filtered=candidates.filter(test);
                if (repeats(filtered)) candidates=filtered;
                else field.value='';
            }
            retain(store,line=>normalize(line.group.store)===store.value);
            retain(month,line=>purchaseMonth(line.group)===month.value);
            const query=normalize(search.value);
            retain(search,line=>line.query.includes(query) || normalize(line.group.store).includes(query));
            filter();
        }
        const product=findRow();
        return !!product && focusLine(product.latest.uid,true);
    }
    function focusPrice(trip,id) {
        includeTrip(trip);
        switchView('prices',id);
        // The product list groups purchases. Only the visit has this receipt line's ID.
        const visit=list.querySelector(`.ph-visit[data-id="${CSS.escape(id)}"]`);
        if (panes.hidden || !visit) return false;
        const row=activeProduct.rows.find(r=>r.line.uid===id);
        if (row.daily) {
            const index=[...activeProduct.series.values()].findIndex(s=>s.days.get(row.date)===row.daily);
            if (index>0) get('.ph-trend').outerHTML=insights.trend(activeProduct,index);
        }
        visit.setAttribute('aria-current','true');
        visit.focus({preventScroll:true});
        // Every row belongs to the selected product. Keep the exact line in view on long lists.
        const visits=list.querySelector('.ph-visits');
        const available=list.clientHeight-list.querySelector('.ph-price-heading').offsetHeight;
        if (visits.offsetHeight<=available) visits.scrollIntoView({block:'nearest'});
        else visit.scrollIntoView({block:'center'});
        return true;
    }
    function openPurchase(row) {
        const trip=buckets.find(b=>b.group.group===row.dataset.id);
        if (!trip) return;
        // Spending can show a different store or month, and always represents the full purchase.
        search.value='';
        includeTrip(trip);
        focusTrip=trip.group;
        switchView('trips');
        spendingRow=row;
        get('.ph-return span').textContent='Back to spending';
        panes.classList.add('ph-open');
        list.scrollTop=0;
        const {line}=row.dataset;
        showReceipt(line);
        if (line && attachment(trip)) syncTripItem(trip,line,'Spending');
    }
    function showProduct(product,open=false) {
        activeProduct=product;
        preferredProduct=product.id;
        for (const el of trips.querySelectorAll('[data-product]')) {
            if (el.dataset.product===product.latest.uid) el.setAttribute('aria-current','true');
            else el.removeAttribute('aria-current');
        }
        list.innerHTML=insights.details(product);
        list.scrollTop=0;
        if (open) {
            panes.classList.add('ph-open');
            if (get('.ph-return').offsetWidth) get('.ph-return').focus({preventScroll:true});
        }
    }
    function empty(message) {
        panes.hidden=true;
        notice.hidden=false;
        const filtered=search.value || store.value || month.value;
        notice.innerHTML=message+(filtered?' '+button('reset','Clear filters','class="shop-link"'):'');
    }
    function drawProducts() {
        anchor=null;
        const products=window.PurchaseInsights.products([...matches].map(id=>lines.get(id)));
        panes.hidden=false;
        notice.hidden=true;
        if (mode==='frequent') {
            productList=products.filter(p=>p.count>=2);
            if (!productList.length) return empty('No repeat purchases here yet. Items appear after two separate trips.');
            // Bulk selection reuses exactly one historical line per product.
            matches.clear();
            productList.forEach(p=>matches.add(p.latest.uid));
            trips.innerHTML='';
            list.innerHTML=insights.frequent(productList);
            list.scrollTop=0;
            sync();
        } else {
            if (!products.length) return empty('No matching items. Price history needs itemized purchases.');
            productList=products.sort((a,b)=>b.priced.length-a.priced.length);
            trips.innerHTML=insights.priceList(productList);
            showProduct(productList.find(p=>p.id===preferredProduct) || productList[0]);
            trips.querySelector('[aria-current]')?.scrollIntoView({block:'nearest'});
            bar.hidden=true;
        }
    }
    for (const view of views) view.onclick=()=>switchView(view.dataset.mode);
    list.addEventListener('change',e=>{
        if (!e.target.matches('[data-series]')) return;
        get('.ph-trend').outerHTML=insights.trend(activeProduct,Number(e.target.value));
        get('[data-series]').focus({preventScroll:true});
    });
    function indexGroups(groups) {
        const previousStore=store.value, previousMonth=month.value;
        lines.clear();
        store.length=month.length=1;
        const byId=new Map(offers.map(o=>[o.id,o]));
        const byCode=new Map(offers.filter(o=>o.code).map(o=>[o.code,o]));
        const stores=new Map(), months=new Map();
        buckets=groups.map(group=>{
            const storeKey=normalize(group.store), monthKey=purchaseMonth(group);
            if (storeKey) stores.set(storeKey,group.store);
            months.set(monthKey,day(group,monthLabel));
            const keys=group.lines.map(line=>{
                const offer=byId.get(line.id) || byCode.get(line.code);
                const query=normalize([line.name,line.size,line.code,line.brand,line.store,line.sku,line.ingredient_name].join(' '));
                lines.set(line.uid,{...line,group,offer,query});
                return line.uid;
            });
            const context=normalize([describe(group),day(group),group.text,...(group.recipes||[]).map(r=>r.name)].join(' '));
            return {group,keys,storeKey,monthKey,context};
        });
        for (const id of selected) {
            if (!lines.has(id) || lines.get(id).group.linked_to) selected.delete(id);
        }
        // Put itemized purchases before receipt-only records from the same day.
        buckets.sort((a,b)=>(b.group.date||'').localeCompare(a.group.date||'') || !!b.keys.length-!!a.keys.length);
        for (const [key,label] of [...stores].sort((a,b)=>a[1].localeCompare(b[1]))) store.add(new Option(label,key));
        for (const [key,label] of months) month.add(new Option(label,key));
        const links=new Map(buckets.filter(b=>linkedReceipt(b.group)).map(b=>[b.group.linked_to,b]));
        for (const bucket of buckets) bucket.linked=links.get(bucket.group.group);
        if (stores.has(previousStore)) store.value=previousStore;
        if (months.has(previousMonth)) month.value=previousMonth;
    }
    function storeMark({group,keys,storeKey}) {
        if (!storeKey && group.kind==='receipt' && !keys.length) return `<span class="ph-logo">${icon('receipt')}</span>`;
        return `<store-logo class="ph-logo" brand="${esc(storeKey)}"></store-logo>`;
    }
    function summary({group,keys}) {
        return keys.length ? count(keys.length) : group.kind==='receipt' ? 'Receipt only' : 'No items recorded';
    }
    function total({group,linked}) {
        const source=group.total!=null && group.total!=='' ? group : linked?.group;
        return money(source?.total,source?.currency);
    }
    const attachment=window.PurchaseReceipt.attachment;
    function breakdown(group) {
        const values=[['Subtotal',group.subtotal],['Tax',group.tax],['Savings',group.savings]];
        const rows=values.map(([label,value])=>{
            const cost=money(value,group.currency);
            return cost?`<div><dt>${label}</dt><dd>${esc(cost)}</dd></div>`:'';
        }).join('');
        return rows?`<dl class="ph-breakdown" aria-label="Receipt totals">${rows}</dl>`:'';
    }
    function tripHTML(bucket) {
        const {group}=bucket, cost=total(bucket);
        return `<button type="button" class="ph-trip" data-trip="${esc(group.group)}">
            ${storeMark(bucket)}
            <span class="ph-label"><strong>${esc(title(group))}</strong>
            <small>${esc(day(group,shortDay))} · ${esc(summary(bucket))}</small>
            ${bucket.keys.length && attachment(bucket)?`<small class="ph-attached">${icon('receipt')} Receipt attached</small>`:''}</span>
            ${cost?`<b>${esc(cost)}</b>`:''}${icon('next')}</button>`;
    }
    function photo(line) {
        const url=line.thumbnail || line.offer?.photos?.Front;
        return `<span class="ph-photo">${icon('package')}${url?`<img src="${esc(url)}" alt="" loading="lazy" referrerpolicy="no-referrer">`:''}</span>`;
    }
    function itemHTML(id) {
        const line=lines.get(id);
        const currency=line.currency || line.group.currency;
        const paid=money(line.purchase_price,currency);
        let qty=line.amount && line.measure ? line.previous : [line.quantity,line.unit].filter(Boolean).join(' ');
        if (line.quantity && !line.unit && line.group.kind==='receipt') {
            const each=Number(line.purchase_price)/Number(line.quantity);
            qty=paid && line.quantity>1 && Number.isFinite(each)
                ? line.quantity+' × '+money(each,currency) : 'Qty '+line.quantity;
        }
        const meta=[line.brand,line.size!==qty && line.size].filter(Boolean).join(' · ');
        const receipt=attachment(current);
        const mark=`<span class="ph-mark">${icon('check')}</span>`;
        const pressed=`aria-pressed="${selected.has(id)}"`;
        return `<div class="ph-entry">
            ${receipt?`<button type="button" class="ph-pick" data-pick="${esc(id)}" aria-label="Select ${esc(line.name)}" ${pressed}>${mark}</button>`:''}
            <button type="button" class="ph-item" data-purchase="${esc(id)}" ${receipt?'title="Find on receipt"':pressed}>
            ${receipt?'':mark}
            ${photo(line)}
            <span class="ph-label">${esc(line.name)}${meta?`<small>${esc(meta)}</small>`:''}</span>
            <span class="ph-qty">${esc(paid)}${qty?`<small>${esc(qty)}</small>`:''}</span>
        </button>${insights?.priceButton(line) || ''}</div>`;
    }
    const receiptBody=(group,trip)=>window.PurchaseReceipt.body(group,trip,icon('arrow'));
    function receiptStrip(receipt) {
        return `<button type="button" class="ph-strip" data-ph="receipt" data-id="${esc(receipt.group.group)}">
            ${icon('receipt')}<span>Possible duplicate receipt${total(receipt)?' · '+esc(total(receipt)):''}</span>
            <strong>Compare ${icon('arrow')}</strong></button>`;
    }
    function receiptSection(bucket) {
        const source=attachment(bucket), linked=bucket.linked?.group;
        if (!source && !linked) return '';
        if (!bucket.keys.length && !linked) return receiptBody(source);
        return `<div class="ph-proof">
            ${source ? `<details><summary>View receipt<span role="status"></span></summary>${receiptBody(source,bucket)}</details>` : '<span>Originals removed</span>'}
            ${linked?`<button type="button" class="shop-link" data-ph="receipt" data-id="${esc(linked.group)}"
                title="${esc(linked.match_reason || 'Linked receipt')}">Undo merge</button>`:''}
        </div>`;
    }
    const visible=()=>mode==='frequent'?[...matches]:current?.keys.filter(id=>matches.has(id)) || [];
    function drawDetail() {
        const {group,keys,linked}=current;
        const ids=visible(), cost=total(current);
        const receipts=linked?[]:buckets.filter(b=>!b.group.linked_to && !b.linked && b.group.matches?.includes(group.group));
        const sub=[day(group),summary(current),group.store && group.name!==group.store && group.name].filter(Boolean);
        list.innerHTML=`<header class="ph-heading">
                <div><h2 tabindex="-1">${esc(title(group))}</h2><p>${esc(sub.join(' · '))}</p></div>
                ${cost?`<strong>${esc(cost)}</strong>`:''}
            </header>
            ${breakdown(group)}
            ${receipts.map(receiptStrip).join('')}
            ${group.recipes?.length?`<div class="shop-history-recipes"><strong>Recipes</strong> ${group.recipes.map(r=>recipeLabel(r)).join(' · ')}</div>`:''}
            ${receiptSection(current)}
            ${group.incomplete && keys.length?'<small>Only recorded items are available for selection.</small>':''}
            ${keys.length?`<div class="ph-flex ph-items-heading"><h3>${ids.length===keys.length?'Purchased items':count(ids.length)+' matching'}</h3>
                <button type="button" class="shop-link" data-ph="all"></button></div>
                ${ids.map(itemHTML).join('')}`:''}`;
        const proof=list.querySelector('.ph-proof details');
        locateReceipt=proof && window.PurchaseReceipt.bind(proof,attachment(current),group.lines);
        list.scrollTop=0;
    }
    function activate(bucket,open=false) {
        current=bucket;
        anchor=null;
        for (const el of trips.querySelectorAll('[data-trip]')) {
            if (el.dataset.trip===bucket.group.group) el.setAttribute('aria-current','true');
            else el.removeAttribute('aria-current');
        }
        drawDetail();
        if (open) panes.classList.add('ph-open');
        sync();
        if (open && get('.ph-return').offsetWidth) get('.ph-return').focus({preventScroll:true});
    }
    function filter() {
        spendingRow=null;
        get('.ph-return span').textContent=mode==='prices'?'All products':'All purchases';
        matches.clear();
        const query=normalize(search.value);
        const results=[];
        let previous='', content='';
        for (const bucket of buckets) {
            const {group,storeKey,monthKey,context,keys}=bucket;
            if (linkedReceipt(group) || store.value && store.value!==storeKey || month.value && month.value!==monthKey) continue;
            // Receipt text can mention one item. It must not pull the whole basket into trends.
            const whole=mode==='trips' ? context.includes(query) || bucket.linked?.context.includes(query)
                : !query || storeKey.includes(query);
            const hits=whole?keys:keys.filter(id=>lines.get(id).query.includes(query));
            if (!whole && !hits.length) continue;
            hits.forEach(id=>matches.add(id));
            if (mode!=='trips') continue;
            results.push(bucket);
            if (previous!==monthKey) content+=`<h2>${esc(day(group,monthLabel))}</h2>`;
            previous=monthKey;
            content+=tripHTML(bucket);
        }
        if (mode!=='trips') return drawProducts();
        trips.innerHTML=content;
        trips.scrollTop=0;
        panes.hidden=!results.length;
        notice.hidden=!!results.length;
        if (results.length) {
            trips.prepend(addPurchase);
            const target=results.find(b=>b.group===focusTrip);
            focusTrip=null;
            activate(target || (results.includes(current)?current:results[0]));
            trips.querySelector('[aria-current]')?.scrollIntoView({block:'nearest'});
        } else {
            current=null;
            empty(buckets.length?'No matching purchases.':
                'No purchases yet. Completed shopping trips and saved receipts will appear here.');
            notice.prepend(addPurchase);
        }
    }
    function sync() {
        if (mode==='prices' || panes.hidden) return;
        const ids=visible();
        for (const row of list.querySelectorAll('[data-purchase][aria-pressed],[data-pick]'))
            row.setAttribute('aria-pressed',String(selected.has(row.dataset.purchase || row.dataset.pick)));
        const all=get('[data-ph=all]');
        if (all) {
            const whole=mode==='frequent' || ids.length===current?.keys.length;
            all.textContent=ids.every(id=>selected.has(id))?'Clear all':whole?'Select all':'Select matches';
        }
        const hidden=selected.size-ids.filter(id=>selected.has(id)).length;
        bar.hidden=!selected.size && !ids.length;
        const counter=get('[data-ph=review]');
        counter.textContent=count(selected.size)+' selected'+(hidden?' · '+hidden+' hidden':'');
        counter.disabled=!selected.size;
        get('[data-ph=cancel]').hidden=!selected.size;
        get('[data-ph=cart]').disabled=!selected.size;
        panes.classList.toggle('ph-picked',!!selected.size);
    }
    const set=(ids,on=true)=>{ for (const id of ids) on?selected.add(id):selected.delete(id); };
    function toggle(row,event) {
        const id=row.dataset.purchase || row.dataset.pick, order=visible();
        if (event?.shiftKey && order.includes(anchor)) {
            const a=order.indexOf(anchor), b=order.indexOf(id);
            set(order.slice(Math.min(a,b),Math.max(a,b)+1));
        } else {
            set([id],!selected.has(id));
            anchor=id;
        }
        sync();
    }
    function clear() {
        selected.clear();
        anchor=null;
        sync();
    }
    function matchesProduct(id) {
        const {productKey}=window.PurchaseInsights;
        const key=productKey(lines.get(id));
        return uid=>lines.has(uid) && productKey(lines.get(uid))===key;
    }
    function tripItemIds(trip,id) {
        // Include the entire purchase, even when a search hides some of its lines.
        return trip.keys.filter(matchesProduct(id));
    }
    function spendingMatches(id) {
        // Receipt totals include items without a saved price, which have no category row.
        const sameProduct=matchesProduct(id);
        const purchases=new Map();
        for (const {group,keys} of buckets) {
            const ids=keys.filter(sameProduct);
            if (ids.length) purchases.set(group.group,new Set(ids));
        }
        return purchases;
    }
    function syncTripItem(trip,id,view) {
        window.PurchaseReceipt.syncViewer(trip,tripItemIds(trip,id),view,id);
    }
    function syncProductReceipts(product,view) {
        if (!product) return;
        // Send each receipt its matching lines together so they share one scroll target.
        const byTrip=new Map();
        for (const {line} of product.rows) {
            if (!byTrip.has(line.group)) byTrip.set(line.group,[]);
            byTrip.get(line.group).push(line.uid);
        }
        for (const trip of buckets) {
            const ids=byTrip.get(trip.group);
            if (ids && attachment(trip)) window.PurchaseReceipt.syncViewer(trip,ids,view);
        }
    }
    function activateItem(row,event) {
        if (row.dataset.purchase && mode==='trips' && attachment(current) && !event?.shiftKey) {
            const id=row.dataset.purchase;
            const ids=tripItemIds(current,id);
            showReceipt(id,{ids});
            window.PurchaseReceipt.syncViewer(current,ids,'Trips',id);
        } else {
            toggle(row,event);
            if (mode==='frequent' && !event?.shiftKey) {
                syncProductReceipts(productList.find(p=>p.latest.uid===row.dataset.purchase),'Frequently purchased');
            }
        }
    }
    trips.onclick=e=>{
        const item=e.target.closest('[data-product]');
        if (item) {
            const product=productList.find(p=>p.latest.uid===item.dataset.product);
            showProduct(product,true);
            // Both price sections use the receipt line IDs from the selected product.
            syncProductReceipts(product,'Price history');
            return;
        }
        const trip=e.target.closest('[data-trip]');
        if (trip) activate(buckets.find(b=>b.group.group===trip.dataset.trip),true);
    };
    root.addEventListener('error',e=>{if(e.target.matches('.ph-photo img')) e.target.remove();},true);
    search.oninput=store.onchange=month.onchange=filter;
    window.RecipeSelection.bind(list,{
        host:root, scroller:list, cards:'[data-purchase]', links:'[data-purchase]',
        enabled:()=>!panel.open, active:()=>selected.size>0 && !panel.open,
        start:toggle, toggle:activateItem, range:row=>toggle(row,{shiftKey:true}), cancel:clear
    });
    list.addEventListener('click',e=>{
        const target=e.target.closest('[data-receipt-item]');
        if (target) return revealItem(current,target.dataset.receiptItem,Number(target.dataset.receiptPage));
        const row=e.target.closest('[data-purchase],[data-pick]');
        if (row) activateItem(row,e);
    });
    root.addEventListener('keydown',e=>{
        if (mode!=='prices' && !panes.hidden && !panel.open && (e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='a' && !e.target.matches('input,select')) {
            e.preventDefault();
            set(matches);
            sync();
        }
    });
    panel.oncancel=e=>{e.preventDefault();back();};
    function back() {
        if (saving) return;
        version++;
        panel.close();
        panel.replaceChildren();
    }
    function show(title,body,footer='') {
        panel.innerHTML=`<div class="ph-top"><button type="button" data-ph="back" class="shop-link">${icon('next')} Back</button><h3 id="phPanelTitle">${esc(title)}</h3></div>
            <div class="ph-body">${body}</div>
            <div class="ph-error" role="alert" hidden></div>${footer}`;
        if (!panel.open) panel.showModal();
        get('[data-ph=back]').focus({preventScroll:true});
        return ++version;
    }
    function compareReceipt(id) {
        const receipt=buckets.find(b=>b.group.group===id);
        const linked=current.linked===receipt;
        const group=receipt.group;
        const items=current.keys.map(key=>{
            const line=lines.get(key);
            return `<li>${esc(line.name)} <small>${esc(line.amount && line.measure?line.previous:'')}</small></li>`;
        }).join('');
        show(linked?'Linked receipt':'Compare receipt',`
            <strong>${esc(title(group))} · ${esc(day(group))}</strong>
            ${group.match_reason?`<p>${esc(group.match_reason)}</p>`:''}
            <div class="ph-comparison"><section><h4>Purchased items</h4><ul>${items}</ul></section>
            <section><h4>Receipt ${esc(total(receipt))}</h4>${receiptBody(group)}</section></div>
            <small>${linked?'Undoing this merge will show two separate purchases in history and spending.':'Merge only if these are the same purchase. You can undo this later.'} Your pantry and shopping list stay unchanged.</small>`,
            `<div class="ph-foot">${button('link',linked?'Undo merge':'Merge purchases','class="shop-primary"')}</div>`);
        get('[data-ph=link]').onclick=async()=>{
            if (saving) return;
            saving=true;
            panel.inert=true;
            try {
                const data=await window.shoppingWorkspace.selectionRequest({
                    action:'purchase_receipt_link', receipt:id, purchase:current.group.group, link:!linked
                });
                const active=current.group.group;
                indexGroups(data.history);
                focusTrip=buckets.find(b=>b.group.group===active)?.group;
                spending.update(data.spending);
                document.dispatchEvent(new Event("notifications:changed"));
                filter();
            } catch(e) {
                error(e.message);
                return;
            } finally {
                saving=false;
                panel.inert=false;
            }
            back();
            get('.ph-heading h2')?.focus({preventScroll:true});
        };
    }
    async function start() {
        notice.textContent='Loading purchases…';
        try {
            const data=await load();
            offers=data.offers;
            const openSpending=spending.init(data.budgets,data.spending);
            indexGroups(data.groups);
            const params=new URLSearchParams(location.search);
            const requested=params.get('purchase');
            window.PurchaseReceipt.visit=(purchase,receipt,id,page)=>{
                const trip=buckets.find(b=>b.group.group===purchase);
                if (saving || panel.open || !trip || attachment(trip)?.group!==receipt || !trip.keys.includes(id)) return false;
                if (mode==='frequent') {
                    if (focusFrequent(id)) return {view:'Frequently purchased'};
                    return {message:'Frequently purchased only shows items bought on two or more trips. Use View trip to see this item.'};
                }
                if (mode==='prices') {
                    if (focusPrice(trip,id)) return {view:'Price history'};
                    return {message:'This purchase isn’t listed in Price history. Use View trip to see it.'};
                }
                if (mode==='spending') {
                    if (get('.spb-dialog').open) return {message:'Close the budget editor to find this item in Spending.'};
                    const match=spending.focusItem(purchase,id,spendingMatches(id));
                    if (!match) return {message:'This item isn’t listed in Spending. Use View trip to see it.'};
                    if (match.purchaseOnly) {
                        const label=match.purchases>1?match.purchases+' purchases':'Purchase';
                        return {view:'Spending',message:label+' highlighted under By store. This item has no separate amount in Spending.'};
                    }
                    return {view:'Spending'};
                }
                revealItem(trip,id,page);
                return {view:'Trips'};
            };
            if (requested) {
                const source=buckets.find(b=>b.group.group===requested)?.group;
                focusTrip=buckets.find(b=>b.group.group===(source?.linked_to || requested))?.group;
                if (focusTrip && !openSpending) panes.classList.add('ph-open');
            }
            for (const control of [search,store,month,...views]) control.disabled=false;
            if (openSpending) {
                switchView('spending');
                spending.focusBudget();
            } else {
                filter();
                const id=params.get('line');
                if (requested && current?.group.group===requested && current.keys.includes(id))
                    showReceipt(id,{page:Number(params.get('page'))});
            }
        } catch(e) {
            notice.hidden=false;
            notice.innerHTML=`${esc(e.message)} ${button('retry','Try again')}`;
        }
    }
    start();
    function error(message) {
        const target=get('.ph-error');
        target.textContent=message;
        target.hidden=!message;
    }
    const request=(mode,ids,body={})=>window.shoppingWorkspace.selectionRequest({
        action:'purchase_history', stage:'review', mode, ids, ...body
    });
    function source(line) {
        return [day(line.group),line.store||line.group.store||line.group.name,line.amount && line.measure ? line.previous : "Quantity not recorded"].filter(Boolean).join(' · ');
    }
    function selectedItems(compare) {
        const body=[...selected].map(id=>{
            const line=lines.get(id);
            const choices=compare && line.offer?.package ? offers.filter(v=>!v.disabled && v.package===line.offer.package && v.cents!=null) : [];
            return `<article><strong>${esc(line.name)}</strong><small>${esc(source(line))}</small>
                ${compare ? (choices.length?choices.map(v=>`<div class="ph-flex"><span><store-logo class="store-inline" brand="${esc(v.store)}"></store-logo>${esc([v.label,v.size].filter(Boolean).join(' · '))}</span><b>${esc(price(v))}</b></div>`).join(''):'<small>No matching prices available.</small>') : button('remove','Deselect',`data-id="${esc(id)}" class="shop-link"`)}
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
            ${button('pantry','Add to Pantry',selected.size?'':'disabled')}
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
            if (current!==version) return;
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
            if (current===version) get('.ph-smart').textContent=e.message;
        }
    }
    function choose(ids) {
        if (!ids.length) return error('No purchases matched. Try another range or search.');
        set(ids);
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
            if (current!==version) return;
            const counts=new Map();
            for (const row of data.lines) counts.set(row.status,(counts.get(row.status)||0)+1);
            show(title,`<small>${cart?'Review quantities for your current shopping list. Free excludes expired and reserved stock.':'Create separate inventory batches. Verify the dates and the amount you still have.'}</small>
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
                save.textContent=(cart?'Add to shopping list':'Add to Pantry')+' ('+n+')';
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
                save.disabled=true;
                save.textContent='Saving…';
                try {
                    const result=await request(mode,ids,{stage:'apply',entries,token:data.token});
                    saving=false;
                    back();
                    clear();
                    saved(result,mode);
                } catch (e) {
                    update();
                    error(e.message);
                } finally {
                    saving=false;
                    panel.inert=false;
                }
            };
        } catch (e) {
            if (current===version) {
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
            case 'price-item': switchView('prices',el.dataset.id); break;
            case 'visit': switchView('trips',el.dataset.id); break;
            case 'open-purchase': openPurchase(el); break;
            case 'retry': start(); break;
            case 'reset':
                search.value=store.value=month.value='';
                filter();
                search.focus();
                break;
            case 'trips':
                if (spendingRow) return switchView('spending');
                panes.classList.remove('ph-open');
                trips.querySelector('[aria-current]')?.focus();
                break;
            case 'receipt': compareReceipt(el.dataset.id); break;
            case 'cancel': clear(); break;
            case 'all': {
                const ids=visible();
                set(ids,!ids.every(id=>selected.has(id)));
                sync();
                break;
            }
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
