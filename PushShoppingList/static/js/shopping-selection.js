// Selection is transient. Purchased checkmarks remain independent shopping state.
window.ShoppingSelection = (() => {
    'use strict';
    const esc = value => window.ShoppingTotals.esc(String(value ?? ''));
    const norm = value => value.trim().toLowerCase().replace(/\s+/g,' ');
    const viewer = document.querySelector('#notificationBell')?.dataset.viewer;
    const storeKey = key => 'item-checked:'+norm(key);
    const partialKey = key => 'shopping-partial:'+viewer+':'+norm(key);
    const read = key => localStorage.getItem(key) || '';
    const partial = name => read(partialKey(name)).split(',');
    const checked = p => read(storeKey(p.member)) === '1' || partial(p.member).includes(p.id);
    const labels = {check:'Mark purchased',uncheck:'Mark unpurchased',move:'Move to list',
        section:'Change section',store:'Assign store',quantity:'Adjust quantities',pantry:'Move to pantry',remove:'Remove from list'};
    const button = (cmd,text,attr='') => `<button type="button" data-pick="${cmd}" ${attr}>${text}</button>`;
    const option = (value,label) => `<option value="${esc(value)}">${esc(label)}</option>`;
    const startButton = '<button type="button" class="pick-start" aria-pressed="false" data-pick="start">Select</button>';
    const dialog = document.createElement('dialog');
    dialog.className = 'pick-dialog';
    dialog.setAttribute('aria-labelledby','pickHeading');
    let session, history;

    function replay(changes, undo=false) {
        if (changes.some(([key,old,next])=>read(key)!==(undo?next:old))) return false;
        for (const [key,old,next] of changes) {
            const value=undo?old:next;
            if (value) localStorage.setItem(key,value);
            else localStorage.removeItem(key);
        }
        window.shoppingList?.syncPurchased?.();
        window.dispatchEvent(new Event('shopping-check-changed'));
        return true;
    }
    function record(values,label) {
        const changes = [...values].map(([key,value])=>[key,read(key),value]).filter(([,a,b])=>a!==b);
        if (!changes.length || !replay(changes)) return;
        if (!window.workspaceHistory) return;
        history ||= createEditHistory({});
        history.recordAction({label,changes});
        window.workspaceHistory.register('checks',()=>({
            active:!!(history.next('undo') || history.next('redo')), title:'Shopping list · Checkmarks',
            undo:history.entries('undo'), redo:history.entries('redo'),
            move(direction,entry) {
                if (!replay(entry.action.changes, direction==='undo')) return false;
                history.move(direction);
                return true;
            }
        }));
    }
    function single(key,name,flag) {
        record([[storeKey(key),flag?'1':'0'],[partialKey(key),'']],(flag?'Check ':'Uncheck ')+name);
    }
    function bulkCheck(s, flag) {
        const values = new Map();
        const keys = new Set(chosen(s).map(p=>norm(p.member)));
        for (const name of keys) {
            const all = s.members.get(name);
            const on = all.filter(p=>s.ids.has(p.id)?flag:checked(p));
            const full = all.length===on.length;
            values.set(storeKey(name),full?'1':'0');
            values.set(partialKey(name),full?'':on.map(p=>p.id).join(','));
        }
        const label = labels[flag?'check':'uncheck']+' · '+count(s)+' selected';
        cancel();
        record(values,label);
        window.shoppingWorkspace.selectionMessage(label);
    }
    const chosen = s => [...s.ids].map(id=>s.parts.get(id));
    const count = s => new Set(chosen(s).map(p=>p.group)).size;
    const scoped = (s,el) => {
        if (el.hasAttribute('data-pick-ref')) {
            const ref=el.dataset.pickRef;
            const parent=el.closest(s.config.cards);
            const candidates=parent ? scoped(s,parent).filter(p=>ref?p.origin===ref||p.url===ref:p.manual) : [];
            // A single meal can have several requirements. Change them together.
            return candidates.length===1?candidates:[];
        }
        if (el.dataset.pickKey) return s.groups.get(el.dataset.pickKey)?.parts || [];
        if (el.dataset.pickItem) return s.saved.get(el.dataset.pickItem) || [];
        const url = el.closest('[data-recipe-view-card]')?.dataset.recipeViewUrl;
        const keys = el.dataset.key ? [el.dataset.key] : [...el.querySelectorAll('.row[data-key]')].map(r=>r.dataset.key);
        const parts = keys.flatMap(key=>s.members.get(norm(key)) || []);
        return url ? parts.filter(p=>p.url===url) : parts;
    };
    function matches(s) {
        const rows = s.config.matches?.();
        if (rows) return rows.flatMap(row=>row.members || [row.name]).flatMap(n=>s.members.get(norm(n)) || []);
        if (s.config.filtered) return s.data.groups.filter(g=>s.config.filtered(g.key)).flatMap(g=>g.parts);
        return [...s.root.querySelectorAll(s.config.cards)].filter(el=>!el.closest('[hidden]')).flatMap(el=>scoped(s,el));
    }
    function toggle(s,parts) {
        const remove = parts.every(p=>s.ids.has(p.id));
        for (const p of parts) remove?s.ids.delete(p.id):s.ids.add(p.id);
        paint(s);
    }
    function paintRow(s,el,parts,heading=false) {
        let box = el.querySelector(':scope > .pick-box');
        if (!parts.length) { box?.remove(); el.classList.remove('pick-row','pick-on'); return; }
        if (!box) {
            box = document.createElement('button');
            box.type='button';
            box.className='pick-box';
            box.setAttribute('role','checkbox');
            box.dataset.pick='row';
            el.prepend(box);
        }
        const ref=el.hasAttribute('data-pick-ref')?' from '+parts[0].label:'';
        box.setAttribute('aria-label','Select '+(heading?el.textContent.trim():parts[0].group.name+ref));
        const n=parts.filter(p=>s.ids.has(p.id)).length;
        box.setAttribute('aria-checked',!n?'false':n===parts.length?'true':'mixed');
        box.parts=parts;
        s.decorated.add(el);
        el.classList.add('pick-row');
        el.classList.toggle('pick-on',!!n && !heading);
    }
    function paint(s) {
        if (session!==s || !s.data) return;
        const {root,bar,config}=s;
        const all = matches(s);
        const allowed = new Set(all.map(p=>p.id));
        for (const id of s.ids) if (!allowed.has(id)) s.ids.delete(id);
        if (!bar.isConnected) config.mount(bar);
        const visible = [];
        // Batch visibility reads before style writes, particularly on continuous lists.
        const rows = [...root.querySelectorAll(config.cards+', .shop-category, [data-pick-dept]')];
        const shown = new Set(rows.filter(el=>el.getClientRects().length));
        let heading, section;
        const finish = () => { if (heading) paintRow(s,heading,section,true); };
        for (const el of rows) {
            if (el.matches('.shop-category,[data-pick-dept]')) {
                finish();
                heading = el;
                section = [];
                continue;
            }
            const parts=scoped(s,el);
            if (section) section.push(...parts);
            paintRow(s,el,parts);
            if (parts.length>1) {
                for (const child of el.querySelectorAll('[data-pick-ref]'))
                    paintRow(s,child,scoped(s,child));
            }
            if (shown.has(el)) visible.push(...parts);
        }
        finish();
        s.visible=visible;
        s.all=all;
        const n=count(s);
        const marked=!!n && chosen(s).every(p=>s.list==='current'?checked(p):p.checked);
        bar.querySelector('strong').textContent=n+' selected';
        const primary=bar.querySelector('.pick-primary');
        primary.dataset.pick=marked?'uncheck':'check';
        primary.textContent=labels[primary.dataset.pick];
        bar.querySelectorAll('.pick-actions button').forEach(b=>b.disabled=!n);
        root.querySelector('[data-pick=start]')?.setAttribute('aria-pressed','true');
    }
    function cancel(restore=true) {
        const s=session;
        if (!s || s.busy) return;
        session=null;
        if (dialog.open) dialog.close();
        s.observer?.disconnect();
        s.root.classList.remove('picking');
        for (const el of s.decorated) {
            el.classList.remove('pick-row','pick-on');
            el.querySelector(':scope > .pick-box')?.remove();
        }
        s.root.querySelector('[data-pick=start]')?.setAttribute('aria-pressed','false');
        s.bar.remove();
        if (restore) {
            const from=s.trigger?.isConnected && s.trigger;
            const target=from && (from.matches('button,a,[tabindex]')?from:from.querySelector('button,a,[tabindex]'));
            (target||s.root.querySelector('[data-pick=start]'))?.focus({preventScroll:true});
        }
    }
    async function start(root,config,el) {
        if (session?.busy) return;
        if (session?.root===root) {
            if (!el) return cancel();
            if (session.data) selectRow(session,el);
            return;
        }
        cancel(false);
        const bar=document.createElement('section');
        bar.className='pick-bar';
        bar.setAttribute('aria-label','Shopping list selection');
        bar.innerHTML=`<div><strong role="status">Selecting…</strong>${button('more','••• More','disabled') }${button('cancel','Cancel')}</div>
            <div class="pick-actions">${button('check',labels.check,'class="pick-primary" disabled')}${button('move',labels.move,'disabled')}</div>`;
        const s=session={root,config,list:config.list(),bar,trigger:el || document.activeElement,ids:new Set(),
            decorated:new Set(),members:new Map(),saved:new Map(),groups:new Map(),parts:new Map()};
        window.shoppingWorkspace.selectionMessage('');
        root.classList.add('picking');
        config.mount(bar);
        try {
            const data=await window.shoppingWorkspace.selectionRequest({action:'selection_index',list:s.list});
            if (session!==s) return;
            if (s.list!==config.list()) return cancel(false);
            s.data=data;
            for (const group of data.groups) {
                s.groups.set(group.key,group);
                for (const part of group.parts) {
                    part.group=group;
                    s.parts.set(part.id,part);
                    for(const [map,key] of [[s.members,norm(part.member)],[s.saved,part.item]]) {
                        if (!map.has(key)) map.set(key,[]);
                        map.get(key).push(part);
                    }
                }
            }
            bar.querySelector('[data-pick=more]').disabled=false;
            if (el) {
                const parts=scoped(s,el);
                if (!parts.length) throw Error('This item is unavailable. Refresh the shopping list.');
                parts.forEach(p=>s.ids.add(p.id));
            }
            const top=el?.getBoundingClientRect().top;
            paint(s);
            if (el?.isConnected) {
                const scroll=config.scroller || el.closest('.shop-scroll, dialog');
                scroll?.scrollBy({top:el.getBoundingClientRect().top-top,behavior:'instant'});
            }
            s.observer=new MutationObserver(records=>{
                if (session!==s) return;
                if (!root.getClientRects().length || s.list!==config.list()) return cancel(false);
                if (records.some(r=>r.type==='attributes'||[...r.addedNodes].some(n=>n.nodeType===1 && !n.matches('.pick-box'))))
                    schedule(root);
            });
            s.observer.observe(root,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden']});
            if (!el) bar.querySelector('[data-pick=more]').focus({preventScroll:true});
        } catch(e) {
            if (session===s) {
                cancel();
                window.shoppingWorkspace.selectionMessage(e.message);
            }
        }
    }
    function schedule(root) {
        const s=session;
        if (!s || root!==s.root || !s.data || s.frame) return;
        s.frame=requestAnimationFrame(()=>{s.frame=null;paint(s);});
    }

    function frame(title,content,footer='') {
        dialog.innerHTML=`<header><h2 id="pickHeading">${esc(title)}</h2>${button('dismiss','×','aria-label="Close"')}</header>
            <div class="pick-body">${content}</div><div role="alert"></div>${footer?'<footer>'+footer+'</footer>':''}`;
        if (!dialog.isConnected) document.body.append(dialog);
        if (!dialog.open) dialog.showModal();
        else dialog.querySelector('button').focus({preventScroll:true});
    }
    function more(s) {
        const select = (key,text,parts) => {
            const n=new Set(parts.map(p=>p.group)).size;
            s.choices[key]=parts;
            return button(key,text+' ('+n+')',n?'':'disabled');
        };
        s.choices={};
        const bySection=new Map();
        for (const p of s.all) {
            const name=p.group.section || 'Other';
            if (!bySection.has(name)) bySection.set(name,[]);
            bySection.get(name).push(p);
        }
        const scopes=`<div class="pick-grid">
            ${select('visible','Select visible',s.visible)}
            ${select('all','All matching',s.all)}
            ${select('missing','Missing from pantry',s.all.filter(p=>p.group.filters.includes('missing')))}
            ${select('manual','Manual items',s.all.filter(p=>p.manual))}
            ${select('blank','Missing quantity',s.all.filter(p=>!p.quantity))}
            ${button('clear','Clear selection')}</div>
            <details><summary>Select a section</summary><div class="pick-grid">${[...bySection].map(([name,parts],i)=>select('section'+i,esc(name),parts)).join('')}</div></details>`;
        const commands=['sources','check','uncheck','move','section','store','quantity','pantry','remove'];
        const actions=`<div class="pick-grid">${commands.map(op=>button(op,labels[op]||'Choose sources',!s.ids.size?'disabled':'')).join('')}</div>`;
        frame(count(s)+' selected',s.ids.size?actions+'<h3>Select items</h3>'+scopes:scopes);
    }
    function options(s,op) {
        if (op==='move') return `<label>Destination<select name="destination">
            ${s.data.lists.filter(r=>r.id!==s.list).map(r=>option(r.id,r.name)).join('')}
            ${option('new','New shopping list…')}</select></label>
            <label data-new-list>List name<input name="name" maxlength="80" autocomplete="off"></label>
            <label>Matching items<select name="duplicates">${option('skip','Skip matches')+option('combine','Combine and keep sources')}</select></label>`;
        if (op==='store') return s.data.stores.length?`<label>Preferred store<select name="store">
            ${s.data.stores.map(r=>option(r.key,r.label)).join('')}</select></label>`:'<p>Enable a store first.</p>';
        if (op==='section') return `<label>Search sections<input type="search" name="filter"></label>
            <label>Store section<select name="section">${s.data.sections.map(r=>option(r.key,r.label)).join('')}</select></label>
            <p>Only this shopping list will change.</p>`;
        if (op==='quantity') return `<label>Adjust each selected source<select name="mode">
            ${option('set','Set amount')+option('increase','Increase by')+option('decrease','Decrease by')+option('multiply','Multiply by')+option('individual','Edit individually')}
            </select></label><label data-common>Amount<input name="value" maxlength="60" placeholder="e.g. 2 or ½ cup"></label>
            <p>Enter a number to keep the original unit. Only shopping amounts will change.</p>`;
        if (op==='remove') return '<p>Remove only the selected shopping entries. Recipes, planned meals and pantry stock will stay intact.</p>';
        return '';
    }
    function configure(s,op,draft) {
        s.op=op;
        const parts=chosen(s);
        const entries=parts.map(p=>`<div class="pick-entry"><label>
            ${op==='sources'?'<input type="checkbox" name="part" checked value="'+p.id+'">':''}
            <span>${esc(p.group.name)}<small>${esc(p.label)} · ${esc(p.quantity||'Set quantity')}</small></span></label>
            ${op==='quantity'?`<input hidden data-value="${p.id}" aria-label="Amount for ${esc(p.group.name)}" value="${esc(p.quantity)}" maxlength="60">`:''}</div>`).join('');
        const expanded=op==='sources';
        const affected=new Set(parts.map(p=>p.group));
        const varied=[...affected].some(g=>g.parts.length>1);
        const sourceTools=expanded?`<div class="pick-grid">${button('every','All sources')+button('only','Manual only')}</div>`:
            varied?button('sources','Choose sources'):'';
        frame(labels[op]||'Choose sources',options(s,op)+sourceTools+`<h3>${affected.size} items · ${parts.length} sources</h3>${entries}`,
            button('dismiss','Cancel')+button(expanded?'keep':'review',expanded?'Use selection':'Review changes','class="pick-primary"'));
        if (draft) {
            for (const el of dialog.querySelectorAll('[name]')) {
                if (Object.hasOwn(draft,el.name)) el.value=draft[el.name];
            }
            for (const el of dialog.querySelectorAll('[data-value]')) {
                if (draft.values) el.value=draft.values[el.dataset.value];
            }
        }
        syncForm(s);
    }
    function syncForm(s) {
        const get=name=>dialog.querySelector('[name="'+name+'"]');
        if (get('destination')) dialog.querySelector('[data-new-list]').hidden=get('destination').value!=='new';
        if (get('mode')) {
            const separate=get('mode').value==='individual';
            dialog.querySelector('[data-common]').hidden=separate;
            dialog.querySelectorAll('[data-value]').forEach(el=>el.hidden=!separate);
        }
        if (get('filter')) {
            const q=norm(get('filter').value);
            const menu=get('section'), previous=menu.value;
            const sections=s.data.sections.filter(r=>norm(r.label).includes(q));
            menu.innerHTML=sections.map(r=>option(r.key,r.label)).join('');
            if (sections.some(r=>r.key===previous)) menu.value=previous;
        }
    }
    function busy(s,value) {
        s.busy=value;
        dialog.setAttribute('aria-busy',String(value));
        dialog.querySelectorAll('input,select,button').forEach(el=>el.disabled=value);
    }
    async function request(s,apply) {
        if (!apply) {
            const options=Object.fromEntries([...dialog.querySelectorAll('[name]')].map(el=>[el.name,el.value.trim()]));
            if (options.mode==='individual') options.values=Object.fromEntries(
                [...dialog.querySelectorAll('[data-value]')].map(el=>[el.dataset.value,el.value]));
            s.request={list:s.list,version:s.data.version,ids:[...s.ids],operation:s.op,options};
        }
        busy(s,true);
        try {
            const data=await window.shoppingWorkspace.selectionRequest({...s.request,action:apply?'selection_apply':'selection_review'});
            if (session!==s) return;
            if (!apply) {
                s.request.token=data.token;
                frame('Review changes',`<p>${esc(labels[s.op])} · ${count(s)} selected</p>`+
                    data.preview.map(r=>`<div class="pick-entry"><span>${esc(r.name)}<small>${esc(r.source)} · ${esc(r.before||'No quantity')}</small></span>
                    <b>${esc(r.after)}</b></div>`).join(''),
                    button('back','Back')+button('apply',s.op==='remove'?'Confirm removal':'Apply changes','class="pick-primary"'));
            } else {
                s.busy=false;
                cancel();
                window.shoppingWorkspace.selectionSaved(data);
                s.config.refresh?.();
            }
        } finally { busy(s,false); }
    }
    function act(s,cmd) {
        if (cmd==='cancel') return cancel();
        if (cmd==='more') return more(s);
        if (cmd==='dismiss') return dialog.close();
        if (cmd==='back') return configure(s,s.op,s.request.options);
        if (cmd==='clear'||s.choices?.[cmd]) {
            s.ids=new Set((s.choices?.[cmd]||[]).map(p=>p.id));
        } else if (cmd==='every'||cmd==='only') {
            for (const input of dialog.querySelectorAll('[name=part]'))
                input.checked=cmd==='every'||s.parts.get(input.value).manual;
            return;
        } else if (cmd==='keep') {
            s.ids=new Set([...dialog.querySelectorAll('[name=part]:checked')].map(i=>i.value));
        } else if (cmd==='pantry') {
            const groups=[...new Set(chosen(s).map(p=>p.group))];
            if (groups.some(g=>g.parts.some(p=>!s.ids.has(p.id)))) {
                dialog.querySelector('[role=alert]').textContent='Select the whole item, then confirm how much you bought in the pantry review.';
                return;
            }
            dialog.close();
            window.PantryShopping.finish(s.list,groups.map(g=>g.key));
            return;
        } else if (cmd==='review'||cmd==='apply') {
            request(s,cmd==='apply').catch(e=>dialog.querySelector('[role=alert]').textContent=e.message);
            return;
        } else if (['check','uncheck'].includes(cmd) && s.list==='current') {
            return bulkCheck(s,cmd==='check');
        } else return configure(s,cmd);
        dialog.close();
        paint(s);
    }
    dialog.addEventListener('cancel',e=>{if(session?.busy)e.preventDefault();});
    dialog.addEventListener('input',()=>syncForm(session));
    dialog.addEventListener('click',e=>{
        e.stopPropagation();
        const cmd=e.target.closest('[data-pick]')?.dataset.pick;
        if (session && cmd && !session.busy) act(session,cmd);
    });
    function selectRow(s,el) {
        const parts=scoped(s,el);
        if (parts.length) toggle(s,parts);
        else window.shoppingWorkspace.selectionMessage('Select the item and use More to choose individual sources.');
    }
    function attach(root,config) {
        const active=()=>session?.root===root;
        const links='[data-im-name] a, [data-im-name] button, .shop-line-name [data-shop=product]';
        window.RecipeSelection.bind(root,{cards:config.cards+', [data-pick-ref]',links,host:config.modal||root,
            enabled:el=>el.isConnected && !session?.busy && !el.closest('[hidden]'),active,
            start:el=>start(root,config,el),toggle:el=>{if(session.data)selectRow(session,el);},
            cancel,scroller:config.scroller});
        root.addEventListener('click',event=>{
            const btn=event.target.closest('[data-pick]');
            if (!btn || session?.busy) return;
            event.stopPropagation();
            event.preventDefault();
            if (btn.dataset.pick==='start') return start(root,config);
            if (!active()) return;
            if (btn.parts) toggle(session,btn.parts);
            else act(session,btn.dataset.pick);
        },true);
        root.addEventListener('keydown',e=>{
            if (active() && e.target.matches('.item-text') && [' ','Enter'].includes(e.key)) {
                e.preventDefault();
                e.stopPropagation();
                if (!e.repeat) e.target.click();
            }
        },true);
        return {active,cancel:()=>{if(active())cancel(false);},render:()=>schedule(root)};
    }
    window.addEventListener('hashchange',()=>cancel(false));
    window.addEventListener('shopping-selection-purchased',()=>cancel(false));
    return {attach,startButton,single,mixed:key=>!!read(partialKey(key)),clear:key=>localStorage.removeItem(partialKey(key))};
})();
