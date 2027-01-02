'use strict';

window.PurchaseSpending = function PurchaseSpending({root,esc,icon,storeMark,locale}) {
    const sum=rows=>rows.reduce((n,r)=>n+r.amount,0);
    const monthDate=month=>new Date(month+'-01T12:00:00');
    const monthLabel=new Intl.DateTimeFormat(locale,{month:'long',year:'numeric'});
    const shortMonth=new Intl.DateTimeFormat(locale,{month:'short'});
    const day=new Intl.DateTimeFormat(locale,{month:'short',day:'numeric',year:'numeric'});
    const label=month=>monthLabel.format(monthDate(month));
    const count=n=>`${n} purchase${n===1?'':'s'}`;
    const currencyName=c=>c || 'Currency not recorded';
    function offset(month,n) {
        const d=monthDate(month);
        d.setMonth(d.getMonth()+n);
        return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}`;
    }
    function cents(value) {
        const parts=String(value??'').trim().match(/^(\d+)(?:\.(\d*))?$/);
        if (!parts) return null;
        const fraction=(parts[2]||'').padEnd(3,'0');
        const amount=Number(parts[1])*100+Number(fraction.slice(0,2))+(Number(fraction[2])>=5?1:0);
        return Number.isSafeInteger(amount)?amount:null;
    }
    function groupBy(rows,field) {
        const groups=new Map();
        for (const row of rows) {
            if (!groups.has(row[field])) groups.set(row[field],[]);
            groups.get(row[field]).push(row);
        }
        return groups;
    }
    let data, currency, month, store, end, format;
    const money=amount=>esc(format.format(amount/100));
    const option=(value,text,selected)=>`<option value="${esc(value)}"${selected===value?' selected':''}>${esc(text)}</option>`;
    let budgets;
    const editor=window.PurchaseBudgets({root,esc,money,cents,label,currencyName,onSaved(snapshot) {
        budgets=snapshot;
        draw('[data-edit-budget]');
    }});
    function controls() {
        const recorded=[...groupBy(data.rows,'currency').keys()];
        const currencies=[...new Set([...recorded,...budgets.plans.map(p=>p.currency),
            ...(!recorded.length?budgets.currencies:[])])];
        if (!currencies.includes(currency)) currency=currencies[0];
        const rows=data.rows.filter(r=>r.currency===currency);
        const stores=groupBy(rows,'storeKey');
        if (!stores.has(store)) store='';
        const plans=budgets.plans.filter(p=>p.currency===currency);
        const current=budgets.current;
        const saved=plans.map(p=>p.month);
        const months=[...new Set([...groupBy(rows,'month').keys(),...saved])].sort().reverse();
        const latest=months[0]||current;
        // Offer planning months even if the shopper has never uploaded a receipt.
        const upcoming=[current,offset(current,1)];
        const extra=Array.from({length:24},(_,i)=>offset(current,12-i))
            .filter(m=>!months.includes(m) && !upcoming.includes(m));
        if (month!=='' && !months.includes(month) && !upcoming.includes(month) && !extra.includes(month)) {
            month=saved.includes(current)?current:months.find(m=>m<=current)||current;
        }
        if (!end || !month) end=latest;
        if (month && (month>end || month<offset(end,-5))) end=month>=offset(latest,-5) && month<=latest?latest:month;
        const settings=currency?{style:'currency',currency}:{minimumFractionDigits:2,maximumFractionDigits:2};
        format=new Intl.NumberFormat(window.interfaceFormats?.numberLocale,settings);
        const storeOptions=[...stores].sort(([a],[b])=>a.localeCompare(b))
            .map(([k,rows])=>option(k,rows[0].store,store)).join('');
        const monthOptions=values=>values.map(m=>option(m,label(m),month)).join('');
        const action=month?(saved.includes(month)?'Edit budget':'Set budget'):`Budget for ${esc(label(current))}`;
        return `<div class="sp-header">
            <h2>Spending overview</h2>
            <div class="sp-filters">
                ${currencies.length>1?`<select aria-label="Spending currency" data-sp="currency">${currencies.map(c=>option(c,currencyName(c),currency)).join('')}</select>`:''}
                ${stores.size?`<select aria-label="Spending store" data-sp="store">${option('','All stores',store)}${storeOptions}</select>`:''}
                <select aria-label="Spending month" data-sp="month">${option('','All months',month)}${monthOptions(upcoming)}${monthOptions(months.filter(m=>!upcoming.includes(m)))}
                    ${extra.length?`<optgroup label="Other months">${monthOptions(extra)}</optgroup>`:''}
                </select>
                <button type="button" data-edit-budget>
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 8H5a2 2 0 0 1 0-4h13v4M3 6v12a2 2 0 0 0 2 2h15V8M21 12h-5a2 2 0 0 0 0 4h5z"/></svg>
                    ${action}
                </button>
            </div>
        </div>`;
    }

    function timeline(months) {
        const dates=Array.from({length:6},(_,i)=>offset(end,i-5));
        const max=Math.max(1,...dates.map(m=>sum(months.get(m)||[])));
        const bars=dates.map(m=>{
            const values=months.get(m);
            const value=values?sum(values):0;
            const title=esc(label(m))+' · '+(values?money(value):'No recorded spending');
            return `<button type="button" data-sp-month="${m}" aria-pressed="${m===month}" aria-label="${title}" title="${title}" ${values?'':'disabled'}>
                <span class="sp-column"><b>${values?money(value):'—'}</b><i style="height:${100*value/max}%"></i></span>
                <span>${esc(shortMonth.format(monthDate(m)))}</span>
            </button>`;
        }).join('');
        const keys=[...months.keys()].sort();
        const prev=keys.filter(m=>m<dates[0]).at(-1);
        const next=keys.filter(m=>m>end)[0];
        const nextEnd=next && keys.filter(m=>m<=offset(next,5)).at(-1);
        return `<div class="sp-timeline">
            <div class="sp-period"><h3>Monthly spending</h3>
                <span>${esc(label(dates[0]))} – ${esc(label(end))}</span>
                ${prev || next ? `<button type="button" data-window="${prev||''}" aria-label="Earlier months" ${prev?'':'disabled'}>${icon('next')}</button>
                    <button type="button" data-window="${nextEnd||''}" aria-label="Later months" ${next?'':'disabled'}>${icon('next')}</button>`:''}
            </div>
            <div class="sp-bars">${bars}</div>
        </div>`;
    }
    function summary(rows,months,partial) {
        const amount=sum(rows);
        const previous=month && offset(month,-1);
        const comparison=months.get(previous);
        let change='';
        if (comparison && rows.length) {
            const delta=amount-sum(comparison);
            const text=delta?`${money(Math.abs(delta))} ${delta>0?'more':'less'}`:'No change';
            change=`<p class="${delta<0?'sp-lower':''}">${text} vs. ${esc(shortMonth.format(monthDate(previous)))}</p>`;
        }
        return `<section class="sp-summary">
            <div class="sp-stats" aria-live="polite">
                <h3>${month?esc(label(month)):'All months'} · ${esc(currencyName(currency))}</h3>
                <strong data-sp-total>${rows.length?money(amount):'—'}</strong>
                ${change}
                ${partial?'<small class="sp-partial">Some prices are missing</small>':''}
                ${rows.length?`<div>${count(rows.length)}<span>${money(amount/rows.length)} per purchase</span></div>`:''}
                ${month?editor.shortcut():''}
            </div>
            ${timeline(months)}
        </section>`;
    }
    function ranking(rows,field) {
        return [...groupBy(rows,field)].map(([id,values])=>({id,values,amount:sum(values)}))
            .sort((a,b)=>b.amount-a.amount || a.id.localeCompare(b.id));
    }
    function detail(row,byStore) {
        const date=day.format(new Date(row.date+'T12:00:00'));
        const name=byStore?date:row.name;
        const note=byStore?(row.receipt?'Receipt total':'Recorded items'):`${row.store} · ${date}`;
        const label=byStore?`View purchase at ${row.store}, ${date}, ${note}`:`View purchase for ${name}, ${note}`;
        return `<li><button type="button" data-ph="open-purchase" data-id="${esc(row.group)}"
            ${row.uid?`data-line="${esc(row.uid)}"`:''} aria-label="${esc(label)}, ${money(row.amount)}">
            <span>${esc(name)}<small>${esc(note)}</small></span><strong>${money(row.amount)}</strong>
            ${icon('next')}</button></li>`;
    }
    function byStore(rows) {
        const total=sum(rows);
        const stores=ranking(rows,'storeKey').map(({id,amount,values})=>{
            const name=values[0].store;
            const logo=storeMark({group:{store:name},keys:[],storeKey:id});
            return `<details data-store-key="${esc(id)}">
                <summary>${logo}
                    <span class="sp-merchant">${esc(name)}<i style="--share:${total?100*amount/total:0}%"></i></span>
                    <strong>${money(amount)}<small>${count(values.length)}</small></strong>${icon('next')}
                </summary>
                <ul>${values.map(r=>detail(r,true)).join('')}</ul>
            </details>`;
        }).join('');
        return `<section class="sp-panel sp-stores"><h3>By store</h3>${stores}</section>`;
    }
    function byCategory(rows) {
        const items=rows.flatMap(r=>r.items.map(item=>({...item,group:r.group,date:r.date,store:r.store})));
        const categories=ranking(items,'category');
        const positive=sum(categories.filter(c=>c.amount>0));
        const colors=['var(--ph-green)','#51adf1','#f4b75a','#ae91ed','#f38186','#46cbca','#e998cb','#94c969'];
        const segments=[];
        let start=0;
        const legend=categories.map(({id,values,amount},i)=>{
            const color=['Unallocated','Uncategorized','Adjustments'].includes(id)?'var(--ph-secondary)':colors[i%colors.length];
            const share=positive && amount>0?100*amount/positive:0;
            if (share) segments.push(`${color} ${start}% ${start+share}%`);
            start+=share;
            return `<details>
                <summary><i style="background:${color}"></i><span>${esc(id)}</span>
                    <small>${amount<0?'':Math.round(share)+'%'}</small><strong>${money(amount)}</strong>${icon('next')}
                </summary>
                <ul>${values.map(r=>detail(r,false)).join('')}</ul>
            </details>`;
        }).join('');
        const fill=segments.length?`conic-gradient(${segments.join(',')})`:'var(--ph-rule)';
        return `<section class="sp-panel sp-categories"><h3>By category</h3>
            <div class="sp-distribution">
                <div class="sp-ring" aria-hidden="true" style="background:${fill}"><span><b>${categories.length}</b>${categories.length===1?'category':'categories'}</span></div>
                <div>${legend}</div>
            </div>
            ${positive>sum(rows)?'<p>Shares are calculated before receipt adjustments.</p>':''}
        </section>`;
    }
    function coverage(rows,missing,partial) {
        const totals=rows.filter(r=>r.receipt).length;
        const ids=new Set(rows.map(r=>r.group));
        const possibleDuplicate=rows.some(r=>r.matches?.some(id=>ids.has(id)));
        const notes=[];
        if (totals) notes.push(`${totals} receipt total${totals===1?'':'s'}`);
        if (rows.length>totals) notes.push(`${rows.length-totals} item subtotal${rows.length-totals===1?'':'s'}`);
        if (partial) notes.push(`${partial} partial`);
        if (missing) notes.push(`${count(missing)} missing prices`);
        if (data.undated) notes.push(`${data.undated} undated across all purchases`);
        return `${possibleDuplicate?'<p class="sp-check">A separate receipt matches another purchase by store and date. Both are counted. If they cover the same purchase, merge them in Trips.</p>':''}
        <details class="sp-note"><summary>How totals work ${icon('next')}<span>${notes.join(' · ')}</span></summary>
            <p>Each purchase uses its receipt total, including any linked receipt, or the sum of saved item prices. Missing prices can leave a subtotal incomplete. Undated purchases are excluded.</p>
            <p>Categories use pantry sections. Unallocated covers receipt amounts without matching item prices, including possible taxes or fees. Adjustments reduce the total when item prices add up to more than the receipt.</p>
        </details>`;
    }
    function draw(focus) {
        const header=controls();
        const selected=data.rows.filter(r=>r.currency===currency && (!store || r.storeKey===store));
        const months=groupBy(selected,'month');
        const rows=month?months.get(month)||[]:selected;
        const partial=rows.filter(r=>r.partial).length;
        const missing=data.missing.filter(r=>(!month || r.month===month) && (!store || r.storeKey===store) &&
            (!r.currency || r.currency===currency)).length;
        const allStores=data.rows.filter(r=>r.currency===currency && r.month===month);
        const incomplete=allStores.some(r=>r.partial) || data.missing.some(r=>r.month===month && (!r.currency || r.currency===currency));
        const budget=month?editor.panel(budgets,month,currency,allStores,incomplete):'';
        const empty=data.rows.length?'No spending recorded for this store and month.':
            'No dated purchases with prices yet. Save a receipt with a purchase date and a total or item prices to start tracking spending.';
        root.innerHTML=header+(selected.length?summary(rows,months,partial || missing):'')+budget+(rows.length?
            `<div class="sp-breakdown">${byStore(rows)}${byCategory(rows)}</div>`:
            `<p class="sp-empty">${empty}</p>`)+coverage(rows,missing,partial);
        if (focus) root.querySelector(focus)?.focus({preventScroll:true});
    }
    function open(storeFilter,monthFilter) {
        root.scrollTop=0;
        if (storeFilter || store==null) store=storeFilter;
        if (monthFilter) month=monthFilter;
        draw();
    }
    function highlightRows(current,matches,marker) {
        for (const match of matches) {
            match.closest('details').open=true;
            match.classList.add(marker);
        }
        current.setAttribute('aria-current','true');
        if (matches.length>1) {
            const label=document.createElement('span');
            label.className='sp-match-count';
            label.textContent=matches.length+(marker==='sp-store-match'?' matching purchases':' matches');
            current.closest('.sp-panel').querySelector('h3').append(label);
        }
    }
    function scrollMatches(current,matches) {
        if (matches.length<2) return;
        // Fit the group below the pinned heading, or center the clicked row in a long list.
        const panel=current.closest('.sp-panel');
        const top=panel.querySelector('h3').getBoundingClientRect().bottom;
        const bottom=Math.min(panel.getBoundingClientRect().bottom,root.getBoundingClientRect().bottom);
        const first=matches[0].getBoundingClientRect().top;
        const last=matches.at(-1).getBoundingClientRect().bottom;
        if (last-first>bottom-top) {
            const row=current.getBoundingClientRect();
            panel.scrollTop+=(row.top+row.bottom-top-bottom)/2;
        } else if (last>bottom) panel.scrollTop+=Math.ceil(last-bottom);
        else if (first<top) panel.scrollTop-=Math.ceil(top-first);
    }
    function focusItem(purchase,id,productLines) {
        for (const previous of root.querySelectorAll('.sp-breakdown [aria-current]')) {
            previous.removeAttribute('aria-current');
        }
        for (const previous of root.querySelectorAll('.sp-category-match,.sp-store-match'))
            previous.classList.remove('sp-category-match','sp-store-match');
        for (const label of root.querySelectorAll('.sp-match-count')) label.remove();
        // A trip can span stores or currencies. Only fall back for an unambiguous purchase.
        const byPurchase=groupBy(data.rows,'group');
        const entries=byPurchase.get(purchase)||[];
        const row=entries.length===1?entries[0]:entries.find(r=>r.items.some(line=>line.uid===id));
        if (!row) return false;
        if (currency!==row.currency || (month && month!==row.month) || (store && store!==row.storeKey)) {
            currency=row.currency;
            if (month) month=row.month;
            if (store) store=row.storeKey;
            draw();
        }
        const group=`[data-id="${CSS.escape(purchase)}"]`;
        const transaction=root.querySelector(`.sp-stores [data-store-key="${CSS.escape(row.storeKey)}"] ${group}`);
        const item=root.querySelector(`.sp-categories ${group}[data-line="${CSS.escape(id)}"]`);
        if (!transaction) return false;
        // Use the rendered purchase rows so filters apply and repeated items count only once.
        const transactions=[...root.querySelectorAll('.sp-stores [data-id]')].filter(button=>{
            const ids=productLines.get(button.dataset.id);
            if (!ids) return false;
            const rows=byPurchase.get(button.dataset.id);
            if (rows.length===1) return true;
            const key=button.closest('details').dataset.storeKey;
            return rows.some(r=>r.storeKey===key && r.currency===currency && r.items.some(line=>ids.has(line.uid)));
        });
        const matches=item?[...root.querySelectorAll('.sp-categories [data-line]')].filter(el=>
            productLines.get(el.dataset.id)?.has(el.dataset.line)):[];
        highlightRows(transaction,transactions,'sp-store-match');
        if (item) highlightRows(item,matches,'sp-category-match');
        // Each panel can scroll independently, including when stacked on narrow screens.
        transaction.closest('.sp-breakdown').scrollIntoView({block:'center',inline:'nearest'});
        item?.scrollIntoView({block:'nearest',inline:'nearest'});
        transaction.scrollIntoView({block:'nearest',inline:'nearest'});
        scrollMatches(transaction,transactions);
        scrollMatches(item,matches);
        (item || transaction).focus({preventScroll:true});
        return {purchaseOnly:!item,purchases:transactions.length};
    }
    root.onchange=e=>{
        const field=e.target.dataset.sp;
        if (field==='month') month=e.target.value;
        if (field==='store') store=e.target.value;
        if (field==='currency') {
            currency=e.target.value;
            month=end=undefined;
            store='';
        }
        draw(`[data-sp="${field}"]`);
    };
    root.onclick=e=>{
        if (e.target.closest('.spb-jump')) {
            root.querySelector('.spb-panel').scrollIntoView({block:'start'});
            return;
        }
        if (e.target.closest('[data-edit-budget],[data-alert-edit]')) {
            if (!month) { month=budgets.current; draw(); }
            editor.edit(!!e.target.closest('[data-alert-edit]'));
            return;
        }
        const bar=e.target.closest('[data-sp-month],[data-window]');
        if (!bar || bar.disabled) return;
        if (bar.dataset.window) end=month=bar.dataset.window;
        else month=bar.dataset.spMonth;
        draw(`[data-sp-month="${month}"]`);
    };
    function init(snapshot,records) {
        budgets=snapshot;
        data=records;
        const params=new URLSearchParams(location.search);
        if (params.get('view')!=='spending') return false;
        const requested=params.get('currency');
        if (requested!=null && (budgets.plans.some(p=>p.currency===requested) || data.rows.some(r=>r.currency===requested))) {
            currency=requested;
        }
        month=params.get('month')||undefined;
        return true;
    }
    function focusBudget() {
        const name=new URLSearchParams(location.search).get('budget');
        const meter=[...root.querySelectorAll('[data-budget-name]')].find(el=>el.dataset.budgetName===name);
        if (meter) {
            meter.tabIndex=-1;
            meter.focus({preventScroll:true});
            meter.scrollIntoView({block:'center'});
        }
    }
    return {open,init,focusBudget,focusItem,update(records) {data=records;}};
};
