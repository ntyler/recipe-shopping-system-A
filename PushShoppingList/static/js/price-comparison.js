// A comparison is a projection of the active shopping list. Selection never edits the list.
(() => {
    'use strict';
    function init() {
        const page = document.getElementById('priceComparisonPage');
        const root = page?.querySelector('[data-price-root]');
        if (!root || root.dataset.bound) return;
        root.dataset.bound = 'true';
        const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
            ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        const button = (action, label, attrs='') =>
            `<button type="button" data-pc="${action}" ${attrs}>${esc(label)}</button>`;
        const option = (id,label) => `<option value="${esc(id)}">${esc(label)}</option>`;
        const primary = 'class="pick-primary"';
        const $ = selector => root.querySelector(selector);
        const dialog = document.createElement('dialog');
        dialog.className='pick-dialog pc-dialog';
        const bar = document.createElement('div');
        bar.className='pick-bar pc-bar';
        bar.hidden=true;
        bar.setAttribute('role','group');
        bar.setAttribute('aria-label','Selected shopping items');
        bar.innerHTML=`<div><strong aria-live="polite"></strong>${button('all','Select all')}
            ${button('more','More') }${button('cancel','Cancel')}</div>
            <div class="pick-actions">${button('compare','Compare prices',primary)}${button('review','Review choices')}</div>`;
        document.body.append(bar,dialog);
        const selected=new Set();
        let data, rows=new Map(), matches=[], picking=false, anchor, limit=40, generation=0;
        let currency, draft, busy=false, stale=false, previousFocus;
        let scope = null;
        const lookupStores = () => data.stores.filter(s => s.refreshable !== false);
        const money = cents => cents==null ? '—' : new Intl.NumberFormat(undefined,
            {style:'currency',currency,minimumFractionDigits:2,maximumFractionDigits:2}).format(cents/100);
        const request = (action,extra={}) => window.shoppingWorkspace.selectionRequest({
            action, list:data?.active, version:data?.version, ...extra,
            ...(scope ? {store_keys:scope.keys} : {})
        });
        const chosen = () => [...selected].map(key=>rows.get(key)).filter(Boolean);
        const eligible = (r,v) => v && !v.disabled && !r.checked && v.currency===currency;
        const clean = (r,v) => eligible(r,v) && !v.warnings.length;
        const current = r => r.offers.find(v=>v.id===r.current);
        const best = (r,store='') => r.offers.find(v=>clean(r,v) && (!store || v.store===store));
        const price = v => v && v.cents * Math.max(v.saved_count||0,v.count);
        function proposal(r,store='') {
            const saved=current(r);
            if (r.manual) return clean(r,saved) && (!store || saved.store===store) ? saved : null;
            return best(r,store);
        }
        const sum = (items,fn) => items.reduce((s,r)=>s+fn(r),0);
        const stores = k => data.stores.find(v=>v.key===k)?.label || k;
        const causes = r => r.checked || r.purchased ? 'Checked' : r.covered ? 'In pantry' :
            !r.amount ? 'Check quantity' : !r.offers.length ? 'No saved price' :
            r.offers.find(v=>v.currency===currency)?.disabled || 'Review needed';
        const savings = r => clean(r,current(r)) && best(r) ? price(current(r))-best(r).total : 0;
        function filters(r) {
            const f=$('[data-filter]').value, q=$('[data-search]').value.trim().toLowerCase();
            if (q && ![r.name,r.target,...r.sources,...r.offers.flatMap(v=>[v.name,v.brand,v.label])]
                .join(' ').toLowerCase().includes(q)) return false;
            if (f==='savings') return savings(r)>0;
            if (f==='missing-price') return !r.offers.some(v=>v.cents && v.currency===currency);
            if (f==='stale') return r.offers.some(v=>['outdated','undated'].includes(v.age));
            if (f==='unavailable') return r.offers.some(v=>v.disabled.startsWith('Unavailable'));
            if (f==='verify') return !best(r) && !r.checked && !r.covered && !r.purchased;
            if (f==='partial') return r.filters.includes('buy') && r.filters.includes('in');
            return !f || r.filters.includes(f);
        }

        function drawRow(r) {
            const offer=best(r), saving=savings(r);
            const detail=r.checked || r.purchased || r.covered ? 'Need '+r.need :
                r.buy ? 'Buy '+r.buy : r.need || 'Check amount';
            return `<button type="button" class="pc-row" data-price-key="${r.key}">
                <span class="pc-mark" aria-hidden="true"></span>
                <span><b>${esc(r.name)}</b><small>${esc(detail)}${r.manual?' · Pinned':''}</small></span>
                <span class="pc-cost">${offer ? `<b>${money(offer.total)}</b><small>${esc(offer.label)} · ${offer.count} × ${esc(offer.size)}${offer.sale?' · Sale':''}</small>`
                    : `<small class="pc-state">${esc(causes(r))}</small>`}</span>
                <span class="pc-save">${saving>0?'Save '+money(saving):''}</span>
                <span aria-hidden="true" class="pc-arrow">›</span></button>`;
        }
        function render() {
            const order=$('[data-sort]').value;
            matches=data.items.filter(filters);
            if (order==='name') matches.sort((a,b)=>a.name.localeCompare(b.name));
            if (order==='savings') matches.sort((a,b)=>savings(b)-savings(a));
            $('[data-result]').textContent=matches.length+' of '+rows.size+' items';
            let section=null;
            $('[data-price-list]').innerHTML=matches.slice(0,limit).map(r=>{
                let heading='';
                if (!order && r.section!==section) {
                    section=r.section;
                    heading=`<h3>${esc(section)}</h3>`;
                }
                return heading+drawRow(r);
            }).join('') || `<p>${rows.size?'No matching items. Try another search or filter.':'Add items to your shopping list to compare prices.'}</p>`;
            $('[data-pc=load]').hidden=matches.length<=limit;
            sync();
        }

        function metrics(scope) {
            const needed=scope.filter(r=>!r.covered && !r.purchased && !r.checked);
            const priced=needed.filter(r=>proposal(r));
            const comparable=priced.filter(r=>clean(r,current(r)));
            const split=sum(priced,r=>price(proposal(r)));
            const baseline=sum(comparable,r=>price(current(r)));
            const saved=baseline-sum(comparable,r=>price(proposal(r)));
            // Offers are cheapest first. Count one eligible package choice per
            // item and store, without rescanning every item for every store.
            const totals=new Map(data.stores.map(s=>[s.key,{...s,n:0,total:0}]));
            for (const row of needed) {
                const seen=new Set();
                for (const offer of row.offers) {
                    if (seen.has(offer.store) || !clean(row,offer) || (row.manual && row.current!==offer.id)) continue;
                    seen.add(offer.store);
                    const entry=totals.get(offer.store);
                    entry.n++;
                    entry.total+=price(offer);
                }
            }
            const coverage=[...totals.values()].sort((a,b)=>b.n-a.n || a.total-b.total);
            const single=coverage.find(s=>s.n && s.n===needed.length);
            const count=new Set(priced.map(r=>proposal(r).store)).size;
            return {needed,priced,comparable,split,baseline,saved,coverage,single,count};
        }
        function summary(scope,full=false) {
            const m=metrics(scope);
            const n=m.needed.length, p=m.priced.length, c=m.comparable.length;
            const line=(label,value)=>`<div class="pc-stat"><span>${esc(label)}</span><b>${esc(value)}</b></div>`;
            return `<h3>${picking?'Selected items':'Matching items'}</h3>
                <strong class="pc-total">${p?money(m.split):'—'}</strong>
                <small>${p} of ${n} needed items priced · ${m.count} store${m.count===1?'':'s'}</small>
                ${scope.length>n?`<small>${scope.length-n} covered or checked</small>`:''}
                ${p<n?`<small class="pc-state">${n-p} missing prices or needing review</small>`:''}
                ${line('One store',m.single?money(m.single.total):'No full match')}
                ${m.single?`<small>${esc(m.single.label)}${m.single.total>m.split?' · Split saves '+money(m.single.total-m.split):''}</small>`:''}
                ${c?line('Current · '+c+' comparable',money(m.baseline))+line('Potential savings',money(m.saved)):''}
                <small>Whole packages, keeping pinned choices. Taxes, fees and travel excluded.</small>
                <details ${full?'open':''}><summary>Store coverage</summary>
                ${m.coverage.map(s=>line(s.label+' · '+s.n+'/'+n,s.n?money(s.total):'—')).join('')||'Enable a store in Settings.'}
                <small>Partial totals cover different items.</small></details>`;
        }
        function sync() {
            const controls=[...root.querySelectorAll('[data-price-key]')];
            let visible=0;
            for (const el of controls) {
                const on=selected.has(el.dataset.priceKey);
                if (on) visible++;
                if (picking) el.setAttribute('aria-pressed',String(on));
                else el.removeAttribute('aria-pressed');
            }
            const pick=$('[data-pc=select]');
            pick.textContent=picking?'Done':'Select';
            pick.setAttribute('aria-pressed',String(picking));
            pick.disabled=!rows.size;
            bar.hidden=!picking || page.hidden;
            const hidden=selected.size-visible;
            bar.querySelector('strong').textContent=selected.size+' selected'+(hidden?' · '+hidden+' hidden':'');
            const all=bar.querySelector('[data-pc=all]');
            all.disabled=!matches.length;
            all.textContent=(matches.length && matches.every(r=>selected.has(r.key))?'Clear ':'Select ')+(matches.length===rows.size?'all':'matches');
            const scope=picking?chosen():matches;
            for (const b of bar.querySelectorAll('.pick-actions button')) b.disabled=!selected.size;
            $('[data-summary]').innerHTML=summary(scope);
            $('[data-pc=summary]').textContent=picking?'Selection summary':'Comparison summary';
        }
        function clear() {
            const restore=bar.contains(document.activeElement);
            selected.clear();
            picking=false;
            anchor=null;
            sync();
            if (restore) (previousFocus?.isConnected?previousFocus:$('[data-pc=select]')).focus({preventScroll:true});
            previousFocus=null;
        }
        function toggle(el,range=false) {
            const key=el.dataset.priceKey;
            previousFocus=el;
            const a=matches.findIndex(r=>r.key===anchor), b=matches.findIndex(r=>r.key===key);
            if (range && a>=0 && a<limit && b>=0) {
                for (const r of matches.slice(Math.min(a,b),Math.max(a,b)+1)) selected.add(r.key);
            } else {
                if (selected.has(key)) selected.delete(key);
                else selected.add(key);
                anchor=key;
            }
            picking=!!selected.size;
            sync();
        }
        function bulk(scope,on=true) {
            for (const r of scope) on ? selected.add(r.key) : selected.delete(r.key);
            picking=true;
            anchor=null;
            sync();
        }

        function panel(title,content,actions='') {
            dialog.setAttribute('aria-label',title);
            dialog.innerHTML=`<header><h2>${esc(title)}</h2>${button('close','×','aria-label="Close"')}</header>
                <div class="pick-body">${content}</div><div role="alert"></div>
                <footer>${actions || button('close','Done',primary)}</footer>`;
            if (!dialog.open) dialog.showModal();
            else dialog.querySelector('header button').focus({preventScroll:true});
        }

        function more() {
            const groups=new Map();
            for (const r of matches) {
                const add=label=>{
                    if (!groups.has(label)) groups.set(label,[]);
                    groups.get(label).push(r);
                };
                add('Section · '+r.section);
                if (r.preferred) add('Preferred · '+stores(r.preferred));
                if (best(r)) add('Best price · '+best(r).label);
                for (const source of r.sources) add('From · '+source);
                if (r.filters.includes('buy')) add('Still needed');
                if (r.filters.includes('missing')) add('Missing from pantry');
                if (savings(r)>0) add('Potential savings');
                if (!best(r) && !r.covered && !r.checked && !r.purchased) add('Needs review');
                if (r.manual) add('Pinned choices');
            }
            panel('Selection options',`<p>Add items from the current results.</p>
                <div class="pick-grid">${button('visible','Select visible') }${button('matches','All results ('+matches.length+')')}</div>
                <h3>By group</h3><div class="pc-groups">${[...groups].map(([k,v],i)=>
                    button('group',k+' ('+v.length+')','data-group="'+i+'"')).join('')}</div>`,
                button('clear','Clear selection')+button('close','Done',primary));
            dialog.querySelectorAll('[data-group]').forEach((b,i)=>{
                b.onclick=()=>{bulk([...groups.values()][i]);dialog.close();};
            });
        }
        function details(r) {
            return `<b>${esc(r.name)}</b><small>${esc(['Need '+r.need,'Have '+r.have,r.reserved && r.reserved+' reserved',
                r.buy && 'Buy '+r.buy].filter(Boolean).join(' · '))}</small>
                ${r.reason?`<small>${esc(r.reason)}</small>`:''}
                ${r.preferred?`<small>Preferred store · ${esc(stores(r.preferred))}</small>`:''}`;
        }
        function info(r,v) {
            const per=v.cents && v.per_number ? money(v.cents/v.per_number)+' per '+r.unit : '';
            const date=Date.parse(v.updated);
            const meta=[v.brand,v.name,v.variant].filter(Boolean).join(' ');
            return `<div class="pc-product">
                ${v.image?`<img loading="lazy" referrerpolicy="no-referrer" alt="" src="${esc(v.image)}">`:''}
                <div><b>${esc(v.label)}</b> · ${esc(meta)}
                <small>${esc([v.address,v.age,Number.isFinite(date) && new Date(date).toLocaleDateString()].filter(Boolean).join(' · '))}</small>
                <small>${esc([v.multiplier>1 && v.multiplier+' ×',v.size,v.cents && money(v.cents)+' each',per,v.sale && 'Sale'].filter(Boolean).join(' · '))}</small>
                ${v.disabled||v.warnings.length?`<small class="pc-state">${esc(v.disabled||v.warnings.join(' · '))}</small>`:''}</div></div>`;
        }
        function compare(scope) {
            const saved=scope.map(r=>{
                const offers=r.offers.filter(v=>v.currency===currency || !v.currency);
                return `<details class="pc-item" ${scope.length===1?'open':''}><summary>${esc(r.name)} · ${best(r)?money(best(r).total):esc(causes(r))}</summary>
                    ${details(r)}${offers.map(v=>`<div class="pc-offer">${info(r,v)}
                    <b>${esc([r.current===v.id && (r.manual?'Pinned':'Current'),v.count && v.total && v.count+' × '+money(v.cents)+' = '+money(v.total)].filter(Boolean).join(' · '))}</b></div>`).join('')||'<p>No saved offers in this currency.</p>'}</details>`;
            }).join('');
            const canReview=scope.some(r=>r.offers.some(v=>eligible(r,v)));
            panel('Compare prices',summary(scope,true)+'<h3>Item breakdown</h3>'+saved,
                button('refresh','Refresh prices',!scope.some(r=>!r.checked && !r.purchased && !r.covered) || !lookupStores().length?'disabled':'')+
                button('review','Review choices',primary+(canReview?'':' disabled')));
            dialog.querySelector('[data-pc=review]').onclick=e=>{ e.stopPropagation();review(scope); };
            dialog.querySelector('[data-pc=refresh]').onclick=e=>{ e.stopPropagation();refreshPrices(scope); };
        }

        function review(scope,restore) {
            const m=metrics(scope);
            const available=scope.filter(r=>r.offers.some(v=>eligible(r,v)));
            if (!available.length) return compare(scope);
            let strategy=restore?.strategy || '';
            panel('Review price choices',`<label>Shopping strategy<select data-strategy>
                ${option('','Lowest total across stores')}
                ${m.single?option('single','One store · '+m.single.label+' · '+money(m.single.total)):''}
                ${m.coverage.map(s=>option('store:'+s.key,s.label+' first · '+s.n+'/'+m.needed.length+' priced')).join('')}
                </select></label>
                <small>Store first uses other stores for missing items. Pinned products stay selected unless you change them.</small>
                <div data-draft></div>
                ${scope.length>available.length?`<details><summary>${scope.length-available.length} left unchanged</summary>
                    ${scope.filter(r=>!available.includes(r)).map(r=>`<p>${esc(r.name)} · ${esc(causes(r))}</p>`).join('')}</details>`:''}`,
                '<strong data-total></strong>'+button('close','Cancel')+button('confirm','Review',primary));
            const rebuild=previous=>{
                const store=strategy==='single'?m.single.key:strategy.slice(6);
                draft=new Map();
                for (const r of available) {
                    const offer=proposal(r,store) || (strategy==='single'?null:proposal(r));
                    draft.set(r.key,previous?.get(r.key) || {r,offer,count:offer?Math.max(offer.saved_count||0,offer.count):0,confirm:false});
                }
                let group;
                dialog.querySelector('[data-draft]').innerHTML=[...draft.values()].sort((a,b)=>
                    (a.offer?.label||'~~~~').localeCompare(b.offer?.label||'~~~~')).map(d=>{
                    const label=d.offer?.label||'Choose manually';
                    const header=label!==group?`<h3>${esc(label)}</h3>`:'';
                    group=label;
                    return header+`<div class="pc-edit" data-edit="${d.r.key}">${details(d.r)}
                        <select aria-label="Product for ${esc(d.r.name)}">${option('','Leave unchanged')}
                        ${d.r.offers.filter(v=>eligible(d.r,v)).map(v=>option(v.id,
                        [v.label,v.brand,v.name,v.size,money(v.total),v.warnings.length?'Verify':''].filter(Boolean).join(' · '))).join('')}</select>
                        <div data-adjust></div></div>`;
                }).join('');
                for (const el of dialog.querySelectorAll('[data-edit]')) {
                    const d=draft.get(el.dataset.edit);
                    const select=el.querySelector('select');
                    select.value=d.offer?.id||'';
                    select.onchange=()=>{
                        d.offer=d.r.offers.find(v=>v.id===select.value);
                        d.count=d.offer?.count||0;
                        d.confirm=false;
                        // A store change can move this item into another group.
                        const y=el.getBoundingClientRect().top;
                        rebuild(draft);
                        const next=dialog.querySelector('[data-edit="'+d.r.key+'"] select');
                        next.focus({preventScroll:true});
                        const body=dialog.querySelector('.pick-body');
                        body.scrollTop+=next.parentElement.getBoundingClientRect().top-y;
                    };
                    adjust(el,d);
                }
                updateTotal();
            };
            const strategySelect=dialog.querySelector('[data-strategy]');
            strategySelect.value=strategy;
            strategySelect.onchange=e=>{strategy=e.target.value;rebuild();};
            rebuild(restore?.draft);
            dialog.querySelector('[data-pc=confirm]').onclick=()=>check(scope,strategy);
        }
        function adjust(el,d) {
            const wrap=el.querySelector('[data-adjust]'), v=d.offer;
            const replace=v && d.r.manual && v.id!==d.r.current;
            wrap.innerHTML=!v?'':`${info(d.r,v)}<label>Packages · minimum ${v.count}
                <input type="number" inputmode="numeric" min="${v.count}" step="1" max="9999" value="${d.count}"></label>
                ${replace || v.warnings.length ? `<label><input type="checkbox"> ${replace?'Replace pinned choice for this list':'I verified this offer'}${replace && v.warnings.length?' and confirm the warnings':''}</label>`:''}`;
            if (v) {
                wrap.querySelector('[type=number]').oninput=e=>{ d.count=e.target.valueAsNumber; updateTotal(); };
                const verify=wrap.querySelector('[type=checkbox]');
                if (verify) {
                    verify.checked=d.confirm;
                    verify.onchange=()=>{d.confirm=verify.checked;updateTotal();};
                }
            }
        }
        function included() {
            return [...draft.values()].filter(d=>d.offer);
        }
        function updateTotal() {
            const lines=included();
            const valid=lines.length && lines.every(d=>Number.isInteger(d.count) && d.count>=d.offer.count && d.count<=9999);
            dialog.querySelector('[data-total]').textContent=valid?money(sum(lines,d=>d.count*d.offer.cents)):'—';
            dialog.querySelector('[data-pc=confirm]').disabled=!valid || busy ||
                [...dialog.querySelectorAll('[data-adjust] [type=checkbox]')].some(c=>!c.checked);
        }
        async function run(task) {
            if (busy) return;
            busy=true;
            const alert=dialog.querySelector('[role=alert]');
            alert.textContent='Working…';
            dialog.querySelectorAll('header,.pick-body,footer').forEach(el=>el.inert=true);
            try {
                await task();
            } catch (err) {
                alert.textContent=err.message;
                if (err.status===409) alert.insertAdjacentHTML('beforeend',button('reload','Reload list'));
            } finally {
                busy=false;
                dialog.querySelectorAll('[inert]').forEach(el=>el.inert=false);
                if (stale && !dialog.open) reload();
            }
        }
        function check(scope,strategy) {
            const entries=included().map(d=>({key:d.r.key,offer:d.offer.id,count:d.count,confirm:d.confirm}));
            run(async()=>{
                const result=await request('price_review',{entries});
                const groups=new Map();
                for (const l of result.lines) {
                    if (!groups.has(l.store)) groups.set(l.store,[]);
                    groups.get(l.store).push(l);
                }
                panel('Save price choices?',`<p>${esc(data.list_name)} · ${result.lines.length} of ${scope.length} items</p>
                    ${[...groups.values()].map(lines=>`<h3>${esc(lines[0].label)} · ${money(sum(lines,l=>l.total))}</h3>
                        ${lines.map(l=>`<div class="pc-stat"><span>${esc(l.name)}<small>${l.count} × ${esc(l.product)} ${esc(l.size)}</small></span><b>${money(l.total)}</b></div>`).join('')}`).join('')}
                    <h3>Estimated total · ${money(result.total)}</h3>
                    ${result.lines.some(l=>l.temporary_store) ? '<p>A disabled store will be used for these items only. Your enabled stores stay the same.</p>' : ''}
                    <p>Save the package and store choices on this shopping list. Recipe amounts, pantry stock and checked items stay unchanged. No order will be placed.</p>`,
                    button('back','Back')+button('save','Save choices',primary));
                dialog.querySelector('[data-pc=back]').onclick=()=>review(scope,{strategy,draft});
                dialog.querySelector('[data-pc=save]').onclick=()=>run(async()=>{
                    const saved=await request('price_apply',{entries,token:result.token});
                    dialog.close();
                    clear();
                    stale=true;
                    await window.shoppingWorkspace.selectionSaved(saved);
                });
            });
        }
        function refreshPrices(scope) {
            scope=scope.filter(r=>!r.checked && !r.purchased && !r.covered);
            const lookup = lookupStores();
            if (!scope.length || !lookup.length) {
                panel('Refresh prices', !scope.length ? 'No items still need to be purchased.' : 'No selected stores support price lookups.');
                return;
            }
            panel('Refresh prices?',`<p>Look up ${scope.length} needed item(s) at ${lookup.length} ${data.scoped?'selected':'enabled'} store(s). This may use AI credits and take a few minutes. Your product selections stay unchanged.</p>
                ${data.scoped ? `<p>${esc(lookup.map(s=>s.label).join(', '))}</p>` : ''}`,
                button('close','Cancel')+button('lookup','Refresh prices',primary));
            dialog.querySelector('[data-pc=lookup]').onclick=()=>run(async()=>{
                const result=await request('price_refresh',{keys:scope.map(r=>r.key),confirm:true});
                stale=true;
                panel('Price refresh',`<p>${esc(result.message)}</p>`,button('reload','View results',primary));
            });
        }

        function renderStores() {
            const el = $('[data-pc-scope]');
            el.hidden = !data.scoped;
            if (!data.scoped) { el.replaceChildren(); return; }
            const chips = data.stores.map((s,i) => {
                const notes = [!s.enabled && 'Disabled', !s.refreshable && 'No lookup',
                    !s.available && 'No usable prices'].filter(Boolean);
                const label = [s.label,...notes].join(' · ');
                return button('removeStore', label + ' ×',
                    `data-index="${i}" aria-label="Remove ${esc(s.label)} from comparison"`);
            });
            el.innerHTML = `<strong>Selected stores (${chips.length})</strong>
                <small>Only for this comparison. Your saved settings stay the same.</small>
                <div class="pc-store-chips">${chips.join('')}</div>
                <div>${button('changeStores','Change stores') + button('allStores','Use all enabled')}</div>`;
        }

        function setStores(keys) {
            scope = keys.length ? {...scope, keys} : null;
            reload();
        }

        function mount(snapshot) {
            if (data && (data.active!==snapshot.active || data.viewer!==snapshot.viewer)) {
                selected.clear();
                picking=false;
                limit=40;
            }
            data=snapshot;
            if (data.active==='current') {
                for (const r of data.items) r.checked ||= r.members.some(name=>
                    localStorage.getItem('item-checked:'+name.trim().toLowerCase().replace(/\s+/g,' '))==='1' ||
                    window.ShoppingSelection.mixed(name));
            }
            rows=new Map(data.items.map(r=>[r.key,r]));
            for (const id of selected) if (!rows.has(id)) selected.delete(id);
            anchor=null;
            const currencies=[...new Set(data.items.flatMap(r=>r.offers.map(v=>v.currency)).filter(c=>/^[A-Z]{3}$/.test(c)))];
            if (!currencies.includes(currency)) currency=currencies[0]||'USD';
            if (!$('[data-search]')) root.innerHTML=`<div class="pc-main">
                <div class="pc-head"><div><h3 data-list-title></h3><small data-method></small></div>
                ${button('select','Select')}</div>
                <section data-pc-scope hidden aria-label="Comparison stores"></section>
                <div class="pc-tools">
                    <input data-search type="search" aria-label="Search shopping items" placeholder="Search items or stores">
                    <select aria-label="Filter items" data-filter>
                    ${[['','All items'],['buy','Need to buy'],['missing','Missing from pantry'],['partial','Partly covered'],
                        ['enough','In pantry'],['check','Check amount'],['savings','Potential savings'],['missing-price','Missing price'],
                        ['stale','Old or undated'],['unavailable','Unavailable offers'],['verify','Needs review']].map(v=>option(...v)).join('')}</select>
                    <select aria-label="Sort items" data-sort>${option('','By section')+option('name','Name')+option('savings','Most savings')}</select>
                </div>
                <div class="pc-head"><small data-result role="status"></small>
                <select aria-label="Currency" data-currency></select>${button('summary','Comparison summary')}</div>
                <div data-price-list></div>${button('load','Show more')}
                </div>
                <aside><div data-summary></div><small>Saved prices only. Select items to refresh or review offers.</small>
                    ${button('reload','Reload list')}</aside>`;
            $('[data-currency]').hidden=currencies.length<=1;
            $('[data-currency]').innerHTML=currencies.map(k=>option(k,k)).join('');
            $('[data-currency]').value=currency;
            $('[data-list-title]').textContent=data.list_name;
            $('[data-method]').textContent=data.stores.length+(data.scoped?' selected':' enabled')+
                (data.stores.length===1?' store':' stores')+' · '+data.method+' · Saved prices';
            renderStores();
            render();
            if (scope?.refresh) {
                scope.refresh = false;
                refreshPrices(data.items);
            }
        }
        async function reload() {
            if (page.hidden) return;
            if (busy || dialog.open) { stale=true;return; }
            const transfer = window.StoreSelection?.takeComparison();
            if (transfer) scope = transfer;
            const id=++generation;
            root.inert=true;
            bar.inert=true;
            stale=false;
            root.setAttribute('aria-busy','true');
            try {
                const snapshot=await request('price_index');
                if (generation!==id || page.hidden) return;
                if (dialog.open) {stale=true;return;}
                mount(snapshot);
            } catch (err) {
                if (generation!==id) return;
                bar.hidden=true;
                root.innerHTML=`<div role="alert">${esc(err.message)} ${button('reload','Retry')}
                    ${scope ? button('allStores','Use all enabled') : ''}</div>`;
            } finally {
                if (generation===id) {
                    root.inert=bar.inert=false;
                    root.setAttribute('aria-busy','false');
                }
            }
        }
        window.PriceComparison={reload};
        const active=()=>picking && !page.hidden && !dialog.open && !bar.hidden;
        window.RecipeSelection.bind(root,{
            cards:'[data-price-key]', links:'[data-price-key]', enabled:()=>!page.hidden && !dialog.open,
            active, start:toggle, toggle, range:el=>toggle(el,true), cancel:clear
        });
        document.addEventListener('keydown',e=>{
            if (!active() || e.defaultPrevented || !e.target.closest('#priceComparisonPage,.pc-bar') ||
                e.target.closest('input,textarea,select,[contenteditable]')) return;
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==='a') {
                e.preventDefault();
                bulk(matches);
            }
        });
        root.addEventListener('input',e=>{
            if (e.target.matches('[data-currency]')) currency=e.target.value;
            anchor=null;
            limit=40;
            render();
        });
        const actions={
            changeStores:()=>window.storesWorkspace.choose(scope.keys,scope.saved),
            allStores:()=>setStores([]),
            removeStore:el=>setStores(scope.keys.filter((k,i)=>i!==Number(el.dataset.index))),
            select:()=>{if (picking) clear();else { picking=true;sync(); }},
            all:()=>bulk(matches,!matches.every(r=>selected.has(r.key))),
            visible:()=>{bulk(matches.slice(0,limit));dialog.close();},
            matches:()=>{bulk(matches);dialog.close();},
            clear:()=>{dialog.close();clear();},cancel:clear,more,
            compare:()=>compare(chosen()),review:()=>review(chosen()),
            summary:()=>panel('Comparison summary',summary(picking?chosen():matches,true)),
            load:()=>{limit+=40;render();},
            reload:()=>{if(dialog.open) dialog.close();reload();},
            close:()=>dialog.close()
        };
        const handle=e=>{
            const row=e.target.closest('[data-price-key]');
            if (row) {
                if (e.shiftKey || e.ctrlKey || e.metaKey) toggle(row,e.shiftKey);
                else compare([rows.get(row.dataset.priceKey)]);
                return;
            }
            const control=e.target.closest('[data-pc]');
            if (control && !busy) actions[control.dataset.pc]?.(control);
        };
        for (const el of [root,bar,dialog]) el.addEventListener('click',handle);
        dialog.addEventListener('cancel',e=>{if (busy) e.preventDefault();});
        dialog.addEventListener('close',()=>{if(stale) reload();});
        new MutationObserver(()=>{
            if (page.hidden) {
                ++generation;
                scope=null;
                root.replaceChildren();
                dialog.close();
                bar.hidden=true;
                picking=false;
                selected.clear();
                anchor=null;
            } else reload();
        }).observe(page,{attributes:true,attributeFilter:['hidden']});
        for (const event of ['pantry-updated','shopping-check-changed','shopping-snapshot-changed'])
            window.addEventListener(event,reload);
        reload();
    }
    if (document.readyState==='loading') document.addEventListener('DOMContentLoaded',init,{once:true});
    else init();
})();
