// Shopping projections are suggestions. All stock changes are reviewed against fresh server data.
(() => {
    'use strict';
    const viewer = document.getElementById('notificationBell')?.dataset.viewer;
    if (!viewer) return;
    const esc = value => String(value ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
    const choices = {all:'All items',buy:'Need to buy',in:'In pantry',missing:'Missing',enough:'Have enough',check:'Check amount'};
    const pref = id => 'pantry-filter:'+JSON.stringify([viewer,id]);
    const amountsKey = 'pantry-show-amounts:'+viewer;
    let showAmounts = true;
    try { showAmounts = localStorage.getItem(amountsKey)!=='0'; } catch { /* Use the default. */ }
    function syncAmounts(show) {
        showAmounts=show;
        for (const box of document.querySelectorAll('[data-pb-amounts]')) box.checked=show;
    }
    window.addEventListener('storage',event=>{
        if (event.key===amountsKey) syncAmounts(event.newValue!=='0');
    });
    function selected(id) {
        const value=localStorage.getItem(pref(id));
        return Object.hasOwn(choices,value)?value:'all';
    }
    const visible = (p,id) => !p || p.filters.includes(selected(id));
    function activeFilterLabel(list) {
        const value=selected(list);
        return value==='all'?'':choices[value];
    }
    const action = (op,title,attrs='',cls='') =>
        `<button type="button" data-pb="${op}" class="${cls}" ${attrs}>${esc(title)}</button>`;
    const option = (key,label,active) => `<option value="${esc(key)}" ${active?'selected':''}>${esc(label)}</option>`;
    const matchesIcon=`<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5M7.5 10.5l2 2 4-4"/>
    </svg>`;
    function filter(list,rows,drawer) {
        const counts=Object.fromEntries(Object.keys(choices).map(k=>[k,0]));
        for (const row of rows) for (const k of row.pantry?.filters||[]) counts[k]++;
        if (!counts.all) return '';
        const val=selected(list);
        const icon=document.querySelector('#shopIcons')?.content.querySelector('[data-icon=pantry]')?.innerHTML || '';
        const matches='Check pantry matches ('+counts.check+')';
        const verify=`<button type="button" class="${drawer?'shop-control':'pb-link'}" data-pb="verify">${matchesIcon}<span>${matches}</span></button>`;
        return `<div class="pb-options"><label${drawer?' class="shop-pantry-filter shop-control"':''}>${icon}Pantry<select data-pb-filter aria-label="Pantry filter">
            ${Object.entries(choices).map(([k,v])=>option(k,v+' ('+counts[k]+')',k===val)).join('')}</select></label>
            <div class="pb-display">
                <label>
                    <input type="checkbox" data-pb-amounts ${showAmounts?'checked':''}>
                    <span>Show <span>Have / Need</span></span>
                </label>
                ${counts.check?verify:''}
            </div>
        </div>`;
    }
    function caption(p) {
        if (!p) return '';
        const check=p.filters.includes('check');
        const text=p.separate?'Buy each listed amount':check?'Check amount'+(p.lots.length?' · Pantry match':''):
            `Have ${p.have} · Need ${p.need}${p.reserved?' · '+p.reserved+' reserved':''}${p.packages!=null?' · Buy '+p.packages+' pkg':''}`;
        return `<div class="pb-caption${check?'':' pb-comparison'}">${action('adjust',text,`data-key="${esc(p.key)}" aria-label="${esc(p.name+' · '+text+' · Review pantry')}"`,
            check?'pb-check':p.amount==='0'?'pb-good':'')}</div>`;
    }
    function details(p) {
        if (!p) return '';
        const field=(name,value)=>value?`<div><span>${name}</span><b>${esc(value)}</b></div>`:'';
        return `<div class="pb-break">${p.excluded?esc(p.excluded):''}${p.separate?esc(p.reason):p.buy?field('Available',p.available)+field('From pantry',p.allocated)+
            field('Manual extra',p.extra)+field('Already bought',p.paid)+field('To purchase',p.buy):esc(p.reason)}
            ${action('adjust','Review pantry',`data-key="${esc(p.key)}"`)}</div>`;
    }
    document.addEventListener('change',event=>{
        if(event.target.matches('[data-pb-amounts]')) {
            syncAmounts(event.target.checked);
            try { localStorage.setItem(amountsKey,showAmounts?'1':'0'); } catch { /* Retain this page's choice. */ }
            return;
        }
        if(!event.target.matches('[data-pb-filter]')) return;
        const list=event.target.closest('[data-st-list]').dataset.stList;
        localStorage.setItem(pref(list),event.target.value);
        for(const root of document.querySelectorAll('[data-st-list]')) {
            if(root.dataset.stList!==list)continue;
            const select=root.querySelector('[data-pb-filter]');
            if(select) select.value=selected(list);
            const hint=root.querySelector('[data-st-hint]');
            if (hint && select) {
                const filter=activeFilterLabel(list);
                hint.textContent=filter||hint.dataset.stHint;
                hint.classList.toggle('shop-active-filter',!!filter);
            }
            root.renderPantryFilter?.();
            for(const group of root.querySelectorAll('[data-st-group]'))
                group.hidden=!visible(JSON.parse(group.dataset.stGroup).pantry,list);
        }
        window.dispatchEvent(new CustomEvent('pantry-filter',{detail:list}));
    });
    const dialog=document.createElement('dialog');
    dialog.id='pantryReconcile';
    dialog.setAttribute('aria-labelledby','pbHeading');
    document.body.append(dialog);
    let state, ticket=0;
    const find=s=>dialog.querySelector(s);
    const checked = name => localStorage.getItem('item-checked:'+name.trim().toLowerCase().replace(/\s+/g,' '))==='1';
    const rowChecked = row=>!row.purchased && (state.context.selected || (state.context.list==='current'
        ? row.retail ? !!row.package_member && checked(row.package_member) : row.members.every(checked) : row.checked));
    function frame(title,content,buttons='',sub=state.data?.title||'') {
        dialog.innerHTML=`<header><div><h2 id="pbHeading">${esc(title)}</h2><small>${esc(sub)}</small></div>
            ${action('close','×','aria-label="Close"')}</header>
            <div class="pb-body">${content}</div><p role="alert" hidden></p>
            <footer>${buttons||action('close','Cancel')}</footer>`;
        if (!dialog.open) dialog.showModal();
        else find('header button').focus({preventScroll:true});
    }
    const cancel=action('close','Cancel');
    const primary=(key,title)=>action(key,title,'','pb-main');
    function error(message) {
        const el=find('[role=alert]');
        el.textContent=message;
        el.hidden=false;
    }
    async function api(body) {
        const csrf=await window.shoppingQuantityToken();
        const res=await fetch('/api/shopping/pantry',{method:'POST',headers:{'Content-Type':'application/json',
            'X-Viewer-User-Id':viewer,'X-CSRF-Token':csrf},body:JSON.stringify(body)});
        const data=await res.json().catch(()=>null);
        if(!data?.ok)throw Error(data?.error||'Could not verify pantry amounts. Reopen the review.');
        const marker=res.headers.get('X-Edit-History');
        if(marker?.startsWith('[')) data.historyId=JSON.parse(marker)[2];
        return data;
    }
    async function open(context,screen,key) {
        const id=++ticket;
        state={context,screen,key};
        frame(screen==='cook'?'I cooked this':screen==='finish'?'Finish shopping':'Review pantry matches',
              '<p role="status">Checking amounts…</p>');
        try {
            const data=await api({action:'review',context});
            if(!dialog.open||id!==ticket)return;
            state.data=data;
            if(screen==='cook') return cookScreen();
            if(screen==='finish') return finishScreen();
            if(screen==='verify') return verify();
            adjust(key);
        } catch(e) {
            if(id===ticket && dialog.open) frame('Pantry review',`<p role="alert">${esc(e.message)}</p>`,action('close','Close'));
        }
    }
    function verify() {
        const rows=state.data.lines.filter(r=>r.filters.includes('check'));
        const content=rows.map(r=>action('row',r.name+' · '+r.need,`data-key="${r.key}"`,'pb-review')).join('');
        frame('Review pantry matches',content||'<p>All quantities verified.</p>',action('close','Done'),
              state.data.lines.length+' items · '+rows.length+' to check');
    }
    const units=['each','tbsp','tsp','cup','fl oz','oz','lb','g','kg','ml','L','clove','bulb','slice','bottle','can','bag','box','package'];
    const amountInput=(name,value,title,unit='')=>`<label>${esc(title)}<input name="${name}" value="${esc(value)}"
        autocomplete="off" maxlength="32" placeholder="${esc(unit||'Amount')}" inputmode="text"></label>`;
    function unitInput(unit) {
        return `<label>Unit<input list="pbUnits" name="unit" maxlength="40" value="${esc(unit)}" placeholder="Unit"></label>`;
    }
    const datalist=`<datalist id="pbUnits">${units.map(u=>option(u,u,false)).join('')}</datalist>`;
    const locations=()=>`<label>Location<select name="location">${option('','Auto',true)}${state.data.locations.map(l=>option(l.value,l.label)).join('')}</select></label>`;
    const batchTitle=lot=>[lot.name,lot.amount+' '+lot.unit,lot.location,lot.expiry?'Use by '+lot.expiry:'',lot.expired?'Review date':''].filter(Boolean).join(' · ');
    function adjust(key) {
        const p=state.data.lines.find(r=>r.key===key);
        if(!p) throw Error('This list changed. Review the latest quantities.');
        state.row=p;
        const batches=p.lots.map(id=>state.data.lots[id]);
        frame(p.name,`<div class="pb-meta">${esc(p.reserved?'Reserved for other meals · '+p.reserved:'')}
            ${p.excluded?esc(p.excluded):''}${p.buy?`<strong>${esc(p.override?'Buy full amount':p.amount==='0'?'Enough in pantry':'Buy '+p.buy)}</strong>`:
            esc(p.reason)}${p.extra?`<small>${esc(p.extra)} requested as extra</small>`:''}</div>
            ${batches.length?`<label>Pantry batch<select name="batch">${batches.map((lot,i)=>option(lot.id,batchTitle(lot),!i)).join('')}</select></label>`:''}
            <div data-batch-editor></div>${datalist}
            ${p.buy && (p.lots.length||p.override)?action('override',p.override?'Use pantry again':'Buy full amount anyway','','pb-link'):''}`,
            (state.screen==='verify'?action('verify','Back'):cancel)+primary('correct','Update pantry'),
            (p.lots.length?'Have '+p.have:'No match in pantry')+' · Need '+p.need);
        batchFields();
    }
    function batchFields() {
        const lot=state.data.lots[find('[name=batch]')?.value];
        find('[data-batch-editor]').innerHTML=`<div class="pb-fields">${amountInput('amount',lot?.amount||'','Actual amount on hand')}
            ${unitInput(lot?.unit||state.row.unit)}</div>
            ${lot?`<div class="pb-actions">${action('used','Used up')}${action('waste','Threw away')}</div>`:locations()}`;
    }
    function removal(kind) {
        const lot=state.data.lots[find('[name=batch]').value];
        state.lot=lot;
        const waste=kind==='waste';
        frame(waste?'Record waste':'Record usage',amountInput('amount',lot.amount,
            (waste?'Discarded':'Used')+' amount · '+(lot.unit||'units')),
            action('row','Back',`data-key="${state.row.key}"`)+primary('confirm-'+kind,waste?'Confirm waste':'Confirm usage'),batchTitle(lot));
    }
    const num = value=>{
        const m=/^(?:(\d+)\s+)?(\d+)\/(\d+)$/.exec(String(value).trim());
        return m ? Number(m[1]||0)+Number(m[2])/Number(m[3]):Number(value);
    };
    const short=n=>String(+n.toFixed(4));
    const unitLabel=u=>({tablespoon:'tbsp',teaspoon:'tsp',ounce:'oz','fluid ounce':'fl oz',
        gram:'g',kilogram:'kg',milliliter:'ml',liter:'L',pound:'lb'})[u]||u;
    function estimate(el) {
        const get=name=>el.querySelector('[name="'+name+'"]')?.value;
        const p=state.byKey.get(el.dataset.key);
        const result=el.querySelector('output');
        const cooking=state.screen==='cook', id=get('id');
        const unit=get('unit');
        const lot=state.data.lots[id];
        if(!cooking && state.data.lots[get('receipt')]?.receipt) {
            result.textContent='Already in pantry. Linking this receipt will leave stock unchanged.';
            return;
        }
        const qty=num(get('amount'))*(num(get('packages')||1));
        const have=lot?num(lot.amount):num(p.physical);
        const total=have+(cooking?-qty:qty);
        const basis=lot?.unit||p.unit;
        result.textContent=!get('amount')||!unit||unit!==basis||!Number.isFinite(total)||get('receipt')||(!lot&&p.reason)?
            'Review amount':total<0?'Insufficient stock':`${short(have)} → ${short(total)} ${unitLabel(unit)} on hand`;
        if(cooking && !el.querySelector('[name=allow_reserved]').checked && qty>(lot?have-num(lot.held):num(p.free)))
            result.textContent='Review available stock';
    }
    function editor(r,cook) {
        const lots=state.data.lots;
        const amount=cook ? (r.entry_amount || r.required) : (r.per_package || r.entry_amount || r.amount);
        const receipts=!cook && [...r.lots.filter(id=>lots[id].receipt).map(id=>[id,'Already added · '+batchTitle(lots[id])]),
            ...state.data.receipts.map(rec=>[rec.key,rec.date+' · '+rec.name])];
        const html=cook?`<label>Use from<select name="id">${option('','Matched batches · earliest expiry first')}
            ${r.lots.map(id=>option(id,batchTitle(lots[id]))).join('')}</select></label>
            ${action('substitute','Substitute ingredient','','pb-link')}
            <label class="pb-pick" data-reserved ${r.reserved?'':'hidden'}><input type="checkbox" name="allow_reserved" value="yes">Use stock reserved for other meals</label>`:
            `<details><summary>Packages, location &amp; receipt</summary>
            <div class="pb-fields">${amountInput('packages',r.packages||1,'Packages')}${locations()}</div>
            ${receipts.length?`<label>Match receipt line<select name="receipt">${option('','New purchase')}${receipts.map(([id,text])=>option(id,text)).join('')}</select></label>`:''}
            ${r.barcode?`<small>Barcode ${esc(r.barcode)}</small>`:''}</details>`;
        return `<div class="pb-fields">
            ${amountInput('amount',amount,cook?'Used':'Amount per package')}${unitInput(r.unit)}</div>${html}
            <output aria-live="polite"></output>`;
    }
    function reviewLine(r,cook,selected) {
        const hint=cook?'Recipe '+r.need:r.buy?'To buy '+r.buy:'Check amount';
        return `<section class="pb-line" data-key="${r.key}">
            <label class="pb-pick"><input type="checkbox" name="include" ${selected?'checked':''}>
            <span>${esc(r.name)}<small>${esc([hint,r.lots.length?'Have '+r.have:'',r.reserved?r.reserved+' reserved':'',r.mixed?'Partly checked':'',r.package,r.packages>1?r.packages+' packages':'',r.purchased?'Purchase recorded':''].filter(Boolean).join(' · '))}</small></span></label>
            <div class="pb-edit" ${selected?'':'hidden'}>${selected?editor(r,cook):''}</div></section>`;
    }
    function mountInputs() {
        state.byKey=new Map(state.data.lines.map(r=>[r.key,r]));
        for(const el of dialog.querySelectorAll('.pb-line:has(input:checked)'))estimate(el);
    }
    function finishScreen() {
        const rows=state.data.lines.filter(r=>r.amount!=='0'||rowChecked(r));
        const n=rows.filter(rowChecked).length;
        const content=rows.map(r=>reviewLine(r,false,rowChecked(r))).join('');
        frame('Finish shopping',`<p>${n?'Review checked purchases.':'Select the items you bought.'} Confirm actual amounts before adding to the pantry.</p>
            ${content||'<p>No outstanding purchases.</p>'}${datalist}`,cancel+(rows.length?primary('purchase','Add purchases to pantry'):''));
        mountInputs();
    }
    function cookScreen() {
        const data=state.data;
        const plan=state.context.recipe && data.planned.length ?
            `<label>Cooking event<select name="ref">${option('','Separate cooking event')}
            ${data.planned.map(p=>option(p.id,p.date+' · '+p.title)).join('')}</select></label>`:'';
        frame('I cooked this',`${plan}<div class="pb-fields">${amountInput('servings',data.servings,'Servings prepared')}
            ${action('scale','Recalculate')}</div><p>Confirm what you used. Unchecked ingredients will be skipped.</p>
            ${data.lines.map(r=>reviewLine(r,true,!r.filters.includes('check') && !!r.required && !!r.usable.length && num(r.free)>=num(r.required))).join('')}${datalist}`,
            cancel+primary('cook','Confirm amounts used'),data.title+(state.context.ref?.startsWith('batch:')?' · Entire prep batch':''));
        mountInputs();
    }
    function entries() {
        const result=[];
        for(const el of dialog.querySelectorAll('.pb-line')) {
            if(!el.querySelector('[name=include]').checked) continue;
            const fields=Object.fromEntries([...el.querySelectorAll('input:not([type=checkbox]),select,input:checked')].map(n=>[n.name,n.value.trim()]));
            if(fields.amount==='0')continue;
            if(!fields.amount||!fields.unit)throw Error('Enter the amount and unit for '+state.byKey.get(el.dataset.key).name+'.');
            result.push({...fields,key:el.dataset.key});
        }
        if(!result.length)throw Error('Select at least one item with a positive amount.');
        return result;
    }
    function updated() {
        window.dispatchEvent(new Event('pantry-updated'));
        if(window.pantryWorkspace?.active()) window.pantryWorkspace.refresh();
        window.workspaceHistory?.update();
    }
    async function commit(kind,entries) {
        if(state.busy)return;
        const s=state;
        s.operation ||= Array.from(crypto.getRandomValues(new Uint8Array(16)), b=>b.toString(16).padStart(2,'0')).join('');
        const request={action:kind,entries,context:s.context,revision:s.data.revision,operation:s.operation};
        s.busy=true;
        dialog.setAttribute('aria-busy','true');
        try {
            const result=await api(request);
            updated();
            const event=result.event;
            if (s.context.selected) window.dispatchEvent(new Event('shopping-selection-purchased'));
            if(s!==state||!dialog.open)return;
            const label={purchase:'Purchases added',cook:'Cooking recorded',correct:'Pantry updated',waste:'Waste recorded',used:'Usage recorded',policy:'Preference updated'}[kind];
            const lines=event.lines.map(item=>`<div class="pb-result"><strong>${esc(item.name)}</strong><span>${esc(item.policy?
                (item.policy==='full'?'Buy full amount':'Use pantry stock'):item.after?item.before+' → '+item.after:
                item.quantity+' '+unitLabel(item.unit))}${item.linked?'<small>Already in pantry</small>':''}</span></div>`).join('');
            s.historyId=result.historyId;
            frame(label,lines,(s.historyId?action('undo','Undo'):'')+(s.screen==='verify'?primary('verify','Review remaining'):primary('close','Done')),s.data.title);
        } finally {
            s.busy=false;
            dialog.removeAttribute('aria-busy');
        }
    }
    async function reverse(direction) {
        const endpoint='/api/edit-history?area=pantry';
        const headers={'X-Viewer-User-Id':viewer,'X-CSRF-Token':await window.shoppingQuantityToken(),'Content-Type':'application/json'};
        const history=await (await fetch(endpoint,{headers})).json();
        if (!state.historyId||history[direction]?.[0]?.id!==state.historyId)
            throw Error('Pantry history changed. Review the latest changes in Pantry.');
        const response=await fetch(endpoint,{headers,method:'POST',body:JSON.stringify({direction,record:'',id:state.historyId})});
        const result=await response.json();
        if(!result.ok)throw Error(result.error||'Could not restore the last change.');
        updated();
        const next=direction==='undo'?'redo':'undo';
        frame(direction==='undo'?'Change undone':'Change restored','',action(next,next==='redo'?'Redo':'Undo')+primary('close','Done'));
    }
    const value=name=>find('[name="'+name+'"]')?.value?.trim()||'';
    async function act(button) {
        if(state?.busy)return;
        const op=button.dataset.pb;
        if(op==='close'){dialog.close();return;}
        if(op==='undo'||op==='redo')return reverse(op);
        if(op==='verify')return open(state.context,'verify');
        if(op==='row')return adjust(button.dataset.key);
        if(op==='substitute'){
            const el=button.closest('.pb-line'),sel=el.querySelector('[name=id]');
            sel.innerHTML=option('','Choose a substitute')+Object.values(state.data.lots).filter(l=>!l.expired).map(l=>option(l.id,batchTitle(l))).join('');
            button.hidden=true;
            sel.focus();return;
        }
        if(op==='scale')return open({...state.context,servings:value('servings')},'cook');
        if(op==='cook'&&num(value('servings'))!==state.data.servings)throw Error('Recalculate amounts for the new serving count first.');
        if(op==='purchase'||op==='cook')return commit(op,entries());
        const key=state.row.key;
        if(op==='used'||op==='waste')return removal(op);
        if(op.startsWith('confirm-'))return commit(op.slice(8),[{key,id:state.lot.id,amount:value('amount')}]);
        if(op==='correct')return commit(op,[{key,id:value('batch'),amount:value('amount'),unit:value('unit'),location:value('location')}]);
        if(op==='override')return commit('policy',[{key,value:state.row.override?'stock':'full'}]);
    }
    dialog.addEventListener('input',e=>{
        const el=e.target.closest('.pb-line');
        if(!el)return;
        if(e.target.name==='include'){
            const panel=el.querySelector('.pb-edit');
            panel.hidden=!e.target.checked;
            if(panel.hidden)return;
            if(!panel.childElementCount)panel.innerHTML=editor(state.byKey.get(el.dataset.key),state.screen==='cook');
        }
        if(e.target.name==='id'){
            const lot=state.data.lots[e.target.value];
            el.querySelector('[name=unit]').value=lot?.unit||state.byKey.get(el.dataset.key).unit;
            el.querySelector('[data-reserved]').hidden=lot?!num(lot.held):!state.byKey.get(el.dataset.key).reserved;
            el.querySelector('[name=allow_reserved]').checked=false;
            el.querySelector('[name=amount]').value='';
        }
        if(e.target.name==='receipt'){
            const imported=state.data.lots[e.target.value];
            const amount=el.querySelector('[name=amount]'),unit=el.querySelector('[name=unit]');
            const packages=el.querySelector('[name=packages]');
            if(imported?.receipt && imported.unit){
                for(const input of [amount,unit,packages])input.dataset.original ??= input.value;
                amount.value=imported.amount;
                unit.value=imported.unit;
                packages.value='1';
            } else {
                for(const input of [amount,unit,packages]){
                    if(input.dataset.original===undefined)continue;
                    input.value=input.dataset.original;
                    delete input.dataset.original;
                }
            }
        }
        estimate(el);
    });
    dialog.addEventListener('change',e=>{
        if(e.target.name==='batch')batchFields();
        if(e.target.name==='ref' && e.target.value)open({ref:e.target.value},'cook');
    });
    dialog.addEventListener('click',e=>{
        e.stopPropagation();
        const btn=e.target.closest('[data-pb]');
        if(btn)act(btn).catch(err=>error(err.message));
    });
    dialog.addEventListener('cancel',e=>{if(state?.busy)e.preventDefault();});
    document.addEventListener('click',e=>{
        const btn=e.target.closest('[data-pb]');
        if(!btn)return;
        const {pb,ref,key}=btn.dataset;
        if(pb==='cook'){
            const menu=btn.closest('[data-meal-card-menu]');
            if(menu)window.closeMealPlannerCardMenu?.(menu,true);
            open({ref},'cook');return;
        }
        const list=btn.dataset.list||btn.closest('[data-st-list]')?.dataset.stList;
        if(list)open({list},pb,key);
    });
    window.PantryShopping={filter,activeFilterLabel,visible,caption,details,cook:ctx=>open(ctx,'cook'),finish:(list,selected)=>open({list,selected},'finish')};
})();
