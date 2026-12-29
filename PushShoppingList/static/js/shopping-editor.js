// A list-scoped draft. Never turn the rendered list into a replacement document.
(() => {
    'use strict';
    const esc = window.ShoppingTotals.esc;
    const sections=window.ShoppingSections;
    const button = (action, text, css='', attrs='') =>
        `<button type="button" class="${css}" data-le="${action}" ${attrs}>${text}</button>`;
    const back = button('back','←','le-back','aria-label="Back"');
    const cancel = button('back','Cancel');
    const key = name => name.trim().replace(/\s+/g,' ').toLowerCase();
    const id = row => row.quantity_id || row.id;
    const amount = row => row.id ? row.quantity+' pkg' : row.primary?.display || 'Set quantity';
    const entryText = item => [item.amount,item.unit].filter(Boolean).join(' ');
    const manual = row => (row.sources || []).map(s=>s.addition).filter(Boolean)
        .map(item=>row.display_name ? {...item,display_name:row.display_name} : item);
    const hiddenBy = (row,change) => change?.kind==='remove' || change?.kind==='manual_remove' ||
        (change?.kind==='remove_additions' && change.sources.length===row.sources.length);
    const blank = () => ({changes:{}, additions:[], clear:false});
    const count = draft => Number(Boolean(draft.order?.length))+Number(draft.clear)+draft.additions.length+Object.keys(draft.changes).length;
    const field = (label,name,value='',attrs='') =>
        `<label>${label}<input name="${name}" value="${esc(value)}" autocomplete="off" ${attrs}></label>`;
    const unit = value => field('Unit','unit',value,'data-unit-picker data-confirm-unit maxlength="30" placeholder="Optional"');
    const fields = item => `${field('Item name','name',sections.name(item),'required list="le-items" maxlength="140" placeholder="e.g. Paper towels"')}
        <div class="le-pair">${field('Quantity','amount',item.amount,'maxlength="30" placeholder="Optional"') }${unit(item.unit)}</div>
        <div data-assignment>${field('Store section','section',item.section,'list="le-sections" maxlength="60" placeholder="Automatic"')}
        <small>${item.section?sections.hint(item):'Suggested from the item name'}</small></div>
        ${field('Notes','notes',item.notes,'maxlength="300" placeholder="Optional"')}`;
    const modeSelect = (mode,line,restricted=false) => `<select name="mode" aria-label="${line?'Duplicate on line '+line:'Duplicate action'}">
        ${line?'<option value="">Choose an action</option>':''}
        ${[['skip','Skip'],['combine','Combine'],['separate','Keep separate']].filter(([v])=>v!=='combine'||!restricted).map(([v,l])=>
        `<option value="${v}" ${v===mode?'selected':''}>${l}</option>`).join('')}</select>
        <small class="le-separate-help">Keep separate preserves the entry in Detailed. Combined totals compatible quantities.</small>`;

    function splitAmount(value) {
        const m = value.match(/^((?:\d+\s+)?\d+\/\d+|\d*[.]\d+|\d*[¼½¾⅓⅔⅛⅜⅝⅞]|\d+)\s*(.*)$/);
        return m ? [m[1],m[2]] : ['',''];
    }
    function step(raw, delta) {
        const value = raw.replace(/[¼½¾⅓⅔⅛⅜⅝⅞]/g,g=>' '+['1/4','1/2','3/4','1/3','2/3','1/8','3/8','5/8','7/8']['¼½¾⅓⅔⅛⅜⅝⅞'.indexOf(g)]).trim();
        const m = value.match(/^(?:(\d+)\s+)?(\d+)\/(\d+)$/);
        if (m && Number(m[3])) {
            const n = (Number(m[1]||0)+delta)*Number(m[3])+Number(m[2]);
            if (n<=0) return raw;
            const whole = Math.floor(n/m[3]);
            return [whole||'', n%m[3] ? (n%m[3])+'/'+m[3] : ''].join(' ').trim();
        }
        const next = Number(value)+delta;
        return Number.isFinite(next) && next>0 ? String(next) : raw;
    }

    window.createShoppingEditor = ({cart, state, quick, freehand, editSource, checkedState, preview, reviewSections, commit, leave, observed}) => {
        const root=document.createElement('div');
        root.className='le-panel';
        cart.append(root);
        cart.classList.add('le-active');
        const list=state.lists.find(l=>l.id===state.active);
        let rows=state.rows, loaded=state.cartLoaded, catalog=state.sections||[];
        sections.bindPickers(root,()=>catalog);
        async function classify(text,name) {
            const data=await preview(text,name);
            if(data.sections) catalog=data.sections;
            return data;
        }
        const undo=[], redo=[];
        const release = window.workspaceHistory?.register('shopping',()=>({
            active:root.isConnected && !cart.hidden, exclusive:true,
            title:list.name+' · Draft', key:list.id, busy:pending || stale || screen!=='edit' || !!find('.le-inline'),
            undo:undo.slice().reverse(), redo:redo.slice().reverse(), move:stepHistory,
        }));
        let draft=blank(), screen=quick?'add':'edit', search='', top=0, pending=false, stale=false;
        let changedField=false, index=-1, original=null, batch=[], reviewText='', editingBatch=-1;
        const free=window.ShoppingFreehand;
        let textView, plan, cursor, startFreehand=freehand, savedView, paper;
        let requestId=0, timer, previous, discard, waitingRow, jumpTo;
        const find = s=>root.querySelector(s);
        const status = text=>{find('[role=alert]').textContent=text;};
        const dirty = ()=>Boolean(count(draft)||changedField||reviewText.trim() ||
            (textView && textView.raw!==textView.initial));
        const unload = e=>{if(dirty()){e.preventDefault();e.returnValue='';}};
        window.addEventListener('beforeunload',unload);
        // Mobile keyboards can shrink the visual viewport without resizing the layout.
        const viewport=window.visualViewport;
        function fitKeyboard() {
            const gap=viewport && viewport.scale===1 ? innerHeight-viewport.height-viewport.offsetTop : 0;
            cart.style.setProperty('--le-keyboard',Math.max(0,gap)+'px');
        }
        viewport?.addEventListener('resize',fitKeyboard);
        viewport?.addEventListener('scroll',fitKeyboard);
        fitKeyboard();
        function destroy() {
            paper?.destroy();
            release?.();
            clearTimeout(timer);
            requestId++;
            window.removeEventListener('beforeunload',unload);
            viewport?.removeEventListener('resize',fitKeyboard);
            viewport?.removeEventListener('scroll',fitKeyboard);
            cart.style.removeProperty('--le-keyboard');
            root.remove();
            cart.classList.remove('le-active','le-wide');
        }
        function snapshot(label,bulk=false) {
            savedView=null;
            undo.push({draft:structuredClone(draft), label, time:Date.now(), bulk});
            if (undo.length>50) undo.shift();
            redo.length=0;
        }
        function stepHistory(direction) {
            const source=direction==='undo'?undo:redo;
            if (pending || stale || !source.length || screen!=='edit') return false;
            const entry=source.pop();
            (direction==='undo'?redo:undo).push({...entry,draft});
            savedView=null;
            draft=entry.draft;
            edit();
            return true;
        }
        const rowChange = (row,kind,props={})=> {
            draft.changes[id(row)]={id:id(row),version:row.quantity_version,kind,...props};
        };
        function names() {
            const values=rows.filter(r=>!r.id && !hiddenBy(r,draft.changes[id(r)]));
            return new Set([...values,...draft.additions].map(r=>r.match||key(r.name)));
        }
        function frame(title,content,footer,menu='') {
            paper?.destroy();
            paper=null;
            window.workspaceHistory?.update();
            changedField=false;
            waitingRow=null;
            cart.classList.toggle('le-wide',['freehand','review','organize'].includes(screen));
            root.dataset.screen=screen;
            root.innerHTML=`<div class="shop-heading">${back}<h2 tabindex="-1">${title}</h2>${menu}</div>
                <div class="shop-scroll"><div class="le-context"><b>${esc(list.name)}</b><small>${rows.length} ${rows.length===1?'item':'items'}</small></div>${content}</div>
                <div class="shop-foot"><div role="alert"></div><div class="le-actions">${footer}</div></div>`;
            if(stale) status('This list changed elsewhere. Cancel and reopen it to see the latest items.');
            find('h2').focus({preventScroll:true});
        }
        function updateSave() {
            const save=find('[data-le=save]');
            const confirmSave=find('[data-le=commit]');
            if(confirmSave) {
                confirmSave.disabled=!!plan.blocked || !count(plan.proposed) || stale || pending;
                confirmSave.textContent=pending?'Saving...':'Save changes';
            }
            if(!save) return;
            const n=count(draft);
            save.disabled=!n||stale||pending;
            if(draft.freehand) {
                save.textContent='Review changes';
                return;
            }
            save.textContent=pending?'Saving…':n?'Save changes ('+n+')':'Save changes';
        }
        function confirm(title,description,action,label) {
            const old = [...root.children];
            previous=document.activeElement;
            for(const node of old) node.hidden=true;
            const prompt = document.createElement('div');
            prompt.className='le-confirm';
            prompt.innerHTML=`<h2>${title}</h2><p>${esc(description)}</p>
                ${button('keep','Keep editing') }${button('confirm',label,'le-danger')}`;
            root.append(prompt);
            prompt.querySelector('button').focus();
            discard = accept=>{
                prompt.remove();
                for(const node of old) node.hidden=false;
                previous?.focus({preventScroll:true});
                discard=null;
                if(accept) action();
            };
        }
        function exit(closing=false) {
            if(pending) return false;
            if(discard) {discard(false);return false;}
            const end=()=>{destroy();leave(closing);};
            if(dirty()) confirm('Discard changes?','Your saved shopping list will stay as it is.',end,'Discard changes');
            else end();
            return false;
        }
        function goBack() {
            if(pending) return;
            if(paper?.close()) return;
            if(discard) return discard(false);
            if(screen==='review'||screen==='organize') return textView ? renderFreehand() : edit();
            if(screen==='edit'||screen==='freehand'||quick) return exit();
            const backToList=()=>{
                requestId++;
                clearTimeout(timer);
                reviewText='';
                edit();
            };
            if(changedField||reviewText.trim()) confirm('Discard this entry?','Your other draft changes will be kept.',backToList,'Discard entry');
            else backToList();
        }
        function modes() {
            const writing=screen==='freehand';
            return `<div class="le-modes" role="group" aria-label="Editing mode">
                ${button('by-item',free.icon('items')+'By item','',`aria-pressed="${!writing}"`)}
                ${button('freehand',free.icon('text')+'Freehand','',`aria-pressed="${writing}" ${loaded?'':'disabled'}`)}
            </div>`;
        }
        function moreActions() {
            return `<details class="le-menu"><summary aria-label="More list actions">&#8226;&#8226;&#8226;</summary><div>
                ${button('organize','Reorganize by Store Section','',!loaded||!rows.length||draft.clear?'disabled':'')}
                ${button('clear','Clear this list&hellip;','le-danger',!loaded||!rows.length||draft.clear?'disabled':'')}</div></details>`;
        }
        async function organize() {
            find('.le-menu').open=false;
            if(dirty()) return status('Save or discard your draft before reorganizing this list.');
            if(stale || pending) return;
            if(paper) cursor=paper.bookmark();
            else top=find('.shop-scroll').scrollTop;
            const ticket=++requestId;
            status('Checking store sections...');
            try {
                const result=await reviewSections();
                if(ticket!==requestId || !root.isConnected || dirty() || stale || discard || !find('.le-menu')) return;
                catalog=result.sections;
                screen='organize';
                frame('Reorganize by Store Section','<div data-moves></div>',
                    cancel+'<button class="shop-primary" type="button" data-apply-moves></button>');
                find('.le-actions').insertAdjacentHTML('beforebegin','<small data-move-count role="status"></small>');
                sections.organize(root,result,moves=>save({...blank(),section_moves:moves}),()=>pending || stale);
            } catch(error) {
                if(root.isConnected && ticket===requestId) status(error.message);
            }
        }
        function edit() {
            screen='edit';
            textView=null;
            plan=null;
            if(draft.order) {
                const names=new Set(draft.additions.filter(e=>!e.mode && !e.notes).map(e=>e.name));
                for(const row of rows) {
                    const change=draft.changes[id(row)];
                    if(!change || change.kind==='manual') names.add(row.name);
                }
                draft.order=draft.order.filter(name=>names.has(name));
            }
            const controls=`<div class="le-pair">${button('add','＋ Add item','le-accent') }${button('paste','Paste items','le-accent')}</div>
                <input type="search" aria-label="Search all items" placeholder="Search all items" value="${esc(search)}">`;
            frame('Edit shopping list',`${draft.clear?'':modes()+controls}
                ${undo.length?button('undo','↶ Undo last change','shop-link'):''}
                ${redo.length?button('redo','↷ Redo','shop-link'):''}
                <div data-le-items></div>`,cancel+button('save','Save changes','shop-primary'),moreActions());
            updateSave();
            if(jumpTo) {
                const lock=jumpTo;
                jumpTo=null;
                search='';
                top=0;
                find('input[type=search]').value='';
                if(lock.index==null) {
                    const pos=draft.additions.indexOf(lock.item);
                    if(pos>=0) return add(pos);
                } else waitingRow=lock.index;
            }
            renderRows(true);
        }
        function renderRows(restore=false) {
            const host=document.createElement('div');
            host.dataset.leItems='';
            find('[data-le-items]').replaceWith(host);
            if(draft.clear){
                host.innerHTML='<p>List ready to clear. Save changes to confirm, or undo to keep your items.</p>';
                return;
            }
            const result=[];
            draft.additions.forEach((entry,i)=>{
                if(key(entry.name).includes(key(search))) result.push({entry,i});
            });
            rows.forEach((row,i)=>{
                if(!hiddenBy(row,draft.changes[id(row)]) && key(row.name).includes(key(search))) result.push({row,i});
            });
            if(draft.freehand) {
                // Keep original row and addition indexes as edit targets, even when
                // a staged section move or reorder changes the display order.
                const sections=new Map();
                const rank=new Map((draft.order||[]).map((name,i)=>[name,i]));
                for(const slot of result) {
                    const {entry,row}=slot;
                    const item=entry || draft.changes[id(row)]?.item || row;
                    const group=key(item.section || (row?.id?'Products':'Shopping items'));
                    if(!sections.has(group)) sections.set(group,sections.size);
                    slot.group=sections.get(group);
                    slot.rank=rank.get(item.name)??Infinity;
                }
                result.sort((a,b)=>a.group-b.group || a.rank-b.rank);
            }
            if(!result.length) host.textContent=search?'No matching items.':'Your list is empty.';
            let section='';
            const pane=find('.shop-scroll');
            const stop=()=>{restore=false;};
            for(const e of ['pointerdown','wheel','keydown','touchstart']) pane.addEventListener(e,stop,{once:true,passive:true});
            window.ShoppingTotals.stream(host,result,({row,entry,i})=>{
                const change=row && draft.changes[id(row)];
                const shown=change?.kind==='manual' ? entryText(change.item)||'No quantity' :
                    entry ? entryText(entry)||'No quantity' : change?.entry ||
                    (change?.kind==='restore'?row.calculated?.display:null) ||
                    (change?.kind==='package'?change.quantity+' pkg':!loaded&&!row.id?'…':amount(row));
                const label=entry?(draft.freehand && entry.section || 'New items'):change?.item?.section || row.section || (row.id?'Products':'Shopping items');
                const heading=section===label?'':`<h3>${esc(label)}</h3>`;
                section=label;
                const note=entry ? entry.notes : [row.variant,row.size,row.label].filter(Boolean).join(' · ');
                return heading+`<div data-le-row="${i}" class="${change||entry?'le-edited':''}">
                    ${button(entry?'draft':'row',`<span>${esc(sections.name(entry||row))}${sections.marker(entry||row,!!entry,true)}${note?'<small>'+esc(note)+'</small>':''}</span>
                    <b>${esc(shown)}</b><span aria-hidden="true">›</span>`,'le-line','aria-expanded="false"')}</div>`;
            },()=>{
                if(restore) pane.scrollTop=top;
                if(loaded && waitingRow!=null) {
                    const waiting=host.querySelector('[data-le-row="'+waitingRow+'"] [data-le=row]');
                    if(waiting) {
                        waitingRow=null;
                        restore=false;
                        waiting.focus({preventScroll:true});
                        waiting.click();
                    }
                }
            });
        }
        function datalists() {
            const options=values=>[...new Set(values.filter(Boolean))].map(v=>`<option value="${esc(v)}"></option>`).join('');
            return `<datalist id="le-items">${options(rows.map(sections.name))}</datalist>
                <datalist id="le-sections">${options([...catalog.map(s=>s.key),...rows.map(r=>r.section)])}</datalist>`;
        }
        function add(i=-1,existing=null) {
            screen='add';
            index=i;
            original=existing;
            const item=existing?.entry||draft.additions[i]||{};
            const extra=item.pantry_intent?item.pantry_intent==='extra':
                item.buy_extra||item.extra_number||item.display_name||existing?.row?.sources?.length>1;
            frame(i<0&&!existing?'Add item':'Edit item',`<form class="le-form">${fields(item)}${datalists()}
                ${existing?`<label>Pantry<select name="pantry_intent"><option value="stock">Use available pantry inventory</option>
                    <option value="extra" ${extra?'selected':''}>Buy extra</option></select></label>`:''}
                <div data-duplicate></div><small>A number without a unit means each. Leave the quantity blank if unknown.</small></form>`,
                cancel+button('insert',quick?'Add to list':i>=0||existing?'Done':'Add item','shop-primary'));
            find('form').dataset.placement=item.placement || (item.section?'manual':'automatic');
            if(i>=0||existing) find('form').insertAdjacentHTML('beforeend',button('drop-entry','Remove item','le-danger'));
            find('[name=name]').focus({preventScroll:true});
            checkDuplicate();
        }
        // Keep support for custom headings in the editable datalist.
        function suggest(form) {
            const field=form.elements.section, input=form.elements.name;
            const note=form.querySelector('[data-assignment] small');
            if(form.dataset.override && field.value.trim()) return;
            form.dataset.placement='automatic';
            field.value='';
            note.textContent='Suggested from the item name';
            clearTimeout(timer);
            if(!input.value.trim()) return;
            const name=input.value, ticket=++requestId;
            timer=setTimeout(async()=>{
                try {
                    const data=await classify('',name);
                    if(ticket!==requestId || !form.isConnected || name!==input.value || form.dataset.placement!=='automatic') return;
                    field.value=data.suggestion.section;
                    note.textContent=sections.hint(data);
                    const choices=find('#le-sections');
                    if(choices) for(const s of catalog) {
                        if(![...choices.options].some(o=>o.value===s.key)) choices.append(new Option(s.label,s.key));
                    }
                } catch(error) {
                    if(ticket===requestId && form.isConnected && name===input.value) note.textContent=error.message;
                }
            },250);
        }
        async function resolveForm(form) {
            clearTimeout(timer);
            const data=Object.fromEntries(new FormData(form));
            const initial=JSON.stringify(data);
            const placement=form.dataset.placement;
            const ticket=++requestId;
            try {
                const result=await classify('',data.name);
                if(ticket!==requestId || !form.isConnected || initial!==JSON.stringify(Object.fromEntries(new FormData(form)))) return;
                data.match=result.match;
                data.suggestion=result.suggestion;
                data.placement=placement || (data.section?'manual':'automatic');
                if(data.placement==='automatic') data.section=result.suggestion.section;
                return data;
            } catch(error) {
                if(ticket===requestId) status(error.message);
            }
        }
        function checkDuplicate() {
            const box=find('[data-duplicate]');
            const name=key(find('[name=name]').value);
            const self=original?.entry||draft.additions[index];
            const duplicate=name && key(self?sections.name(self):'')!==name && names().has(name);
            box.innerHTML=duplicate?'Already on your list. '+modeSelect('skip'):'';
        }
        function removeEntry() {
            if(original){
                const {row,entry}=original;
                const prev=draft.changes[id(row)]?.sources||[];
                rowChange(row,'remove_additions',{sources:[...prev,entry.source]});
            } else if(index>=0) draft.additions.splice(index,1);
        }
        async function insert() {
            const form=find('form');
            if(!form.reportValidity()) return;
            if(!form.elements.name.value.trim() || form.elements.mode?.value==='skip') return status('Enter a new name or choose how to handle the duplicate.');
            if(pending || stale) return;
            const submit=find('[data-le=insert]');
            submit.disabled=true;
            const data=await resolveForm(form);
            submit.disabled=false;
            if(!data) return;
            const self=original?.entry||draft.additions[index];
            if(!data.mode && names().has(data.match) && key(self?sections.name(self):'')!==key(data.name)) {
                find('[data-duplicate]').innerHTML='Already on your list. '+modeSelect('skip');
                return;
            }
            if(self?.display_name && data.name===self.display_name) {
                data.display_name=self.display_name;
                data.name=self.name;
                data.match=key(self.name);
            }
            if(!data.mode) data.mode=original?'combine':draft.additions[index]?.mode;
            if(quick) return save({...draft,additions:[data]});
            snapshot((original?'Edit ':'Add ')+sections.name(data));
            const row=original?.row;
            // Use the same versioned, in-place update as Freehand for eligible
            // manual entries. A quantity change must not replace the source.
            if(row && data.name===row.name && row.sources.length===1 && !self.notes && !data.notes &&
                !row.calculated && !row.checked && !row.mixed && !(row.ids?.length>1 || row.members?.length>1)) {
                rowChange(row,'manual',{source:self.source,item:{...self,...data}});
            } else {
                removeEntry();
                draft.additions.push(data);
            }
            search='';
            top=0;
            edit();
        }
        function expand(node,i) {
            if(!loaded) {
                waitingRow=i;
                return status('Loading quantities…');
            }
            const current=find('.le-inline');
            if(current && changedField) return status('Choose Done or Cancel for the open item.');
            const same=current?.parentNode===node;
            current?.previousElementSibling.setAttribute('aria-expanded','false');
            current?.remove();
            if(same) return;
            index=i;
            const row=rows[i], change=draft.changes[id(row)];
            const entries=change?.kind==='manual'?[change.item]:manual(row);
            const linked=(row.sources||[]).filter(s=>!s.addition);
            const primary=row.calculated||row.primary;
            const [n,u]=splitAmount(change?.item ? entryText(change.item) : change?.entry || (row.id ? String(change?.quantity||row.quantity) :
                (change?.kind==='restore'?primary?.display:row.primary?.entry||amount(row))) || '');
            const detail=primary?.status==='review'?'Quantity needs attention':primary?.display;
            node.querySelector('button').setAttribute('aria-expanded','true');
            node.insertAdjacentHTML('beforeend',`<form class="le-inline le-form">
                ${row.id?'':`<small>${linked.length && !entries.length && linked.every(s=>s.url)?'Recipes need':'Calculated'} ${esc(detail)}
                · Changes apply to this list only.</small>`}
                ${!row.quantity_id?'':`<button type="button" class="ic-action" data-classify-list="${esc(list.id)}"
                    data-classify-item="${esc(row.quantity_id)}">Store section · ${esc(sections.label(catalog,row.section))}</button>`}
                ${entries.map((entry,j)=>change?.sources?.includes(entry.source)?'':
                    button('manual','Edit addition · '+esc(entryText(entry)||sections.name(entry))+' '+esc(entry.notes),'shop-link','data-entry="'+j+'"')).join('')}
                ${change?.kind==='remove_additions'?'':`<label for="le-buy">${row.id?'Packages':'Amount to buy'}</label>
                <div class="le-step">${button('minus','−','','aria-label="Decrease"')}
                <input id="le-buy" name="amount" value="${esc(n)}" maxlength="30" required>
                ${button('plus','+','','aria-label="Increase"')}</div>
                ${row.id?'':unit(u)}
                ${row.calculated||change?button('restore','Restore calculated','shop-link'):''}`}
                <div class="le-actions">${button('collapse','Cancel') }${button('done','Done','shop-primary')}</div>
                ${button('remove','Remove from list','le-danger')}</form>`);
            node.scrollIntoView({block:'nearest'});
            const placement=node.querySelector('[data-classify-item]');
            if(placement) {
                placement.onclick=event=>{
                    if(stale || changedField || count(draft)) {
                        event.stopPropagation();
                        status('Finish your list edits before changing store sections.');
                    }
                };
                placement.addEventListener('section-saved',()=>exit());
            }
        }
        function finishRow(action) {
            const form=find('.le-inline'), row=rows[index];
            if(action==='done' && changedField) {
                if(!form.reportValidity()) return;
                const qty=form.elements.amount.value.trim(),unit=form.elements.unit?.value.trim();
                if(!qty || (row.id && (!/^\d+$/.test(qty) || Number(qty)<1))) return status('Enter a positive quantity.');
                snapshot('Change quantity · '+sections.name(row));
                if(row.id) rowChange(row,'package',{quantity:Number(qty)});
                else if(draft.changes[id(row)]?.kind==='manual') {
                    Object.assign(draft.changes[id(row)].item,{amount:qty,unit:unit||'each'});
                } else rowChange(row,'total',{entry:[qty,unit||'each'].join(' ')});
            } else if(action==='remove'||action==='restore') {
                snapshot((action==='restore'?'Restore ':'Remove ')+sections.name(row));
                if(action==='restore' && !row.calculated) delete draft.changes[id(row)];
                else rowChange(row,action);
            }
            top=find('.shop-scroll').scrollTop;
            edit();
        }
        function paste() {
            screen='paste';
            batch=[];
            reviewText='';
            frame('Paste items',`<label>One item per line
                <textarea maxlength="60000" rows="6" placeholder="2 avocados&#10;Dish soap"></textarea></label>
                <small>Sections are suggested automatically. To choose your own, paste headings like === PRODUCE ===.</small>
                ${datalists()}<div data-preview aria-live="polite"></div>`,
                cancel+button('include','Add items','shop-primary','disabled'));
            find('textarea').focus();
        }
        async function parse() {
            const token=++requestId;
            batch=[];
            const host=find('[data-preview]');
            find('[data-le=include]').disabled=true;
            host.textContent='Checking items…';
            try {
                const entries=reviewText.trim()?(await classify(reviewText)).entries:[];
                if(token!==requestId) return;
                batch=entries;
                editingBatch=-1;
                drawPreview();
            } catch(error) {
                if(token===requestId) host.textContent=error.message;
            }
        }
        function review() {
            const available=names();
            return batch.filter(item=>{
                const k=item.match||key(item.name);
                item.duplicate=available.has(k);
                if(item.error || (item.duplicate && (!item.mode||item.mode==='skip'))) return false;
                available.add(k);
                return true;
            });
        }
        function drawPreview() {
            const additions=review();
            const host=find('[data-preview]');
            const submit=find('[data-le=include]');
            submit.disabled=editingBatch>=0 || !additions.length;
            submit.textContent='Add items ('+additions.length+')';
            host.innerHTML=`<h3>Preview</h3>${batch.map((item,i)=>`<div class="le-preview" data-index="${i}">
                ${editingBatch===i?`<form class="le-form">${fields(item)}${button('correct','Done','le-accent')}</form>`:
                `${button('revise',esc([item.name||'Check item',entryText(item)].filter(Boolean).join(' · ')),'shop-link')}
                ${item.error?'<small>'+esc(item.error)+'</small>':sections.marker(item,true)}
                ${item.duplicate?'<small>Already listed</small>':''}
                ${item.error || item.mode==='combine'?'':sectionField(item,i)}
                ${item.duplicate && !item.error?modeSelect(item.mode):''}
                ${item.error?button('skip','Skip'):''}`}</div>`).join('')}`;
        }
        function include() {
            const additions=review();
            snapshot('Edit multiple items',true);
            draft.additions.push(...additions.map(({name,amount,unit,section,notes,mode,match,placement,suggestion})=>({name,amount,unit,section,notes,mode,match,placement,suggestion})));
            reviewText='';
            top=0;
            search='';
            edit();
        }
        function beginFreehand() {
            if(changedField) return status('Choose Done or Cancel for the open item first.');
            if(!loaded || draft.clear) return;
            startFreehand=false;
            jumpTo=null;
            top=find('.shop-scroll')?.scrollTop || 0;
            const projection=free.project(rows,draft,checkedState,hiddenBy);
            const restore=savedView && projection.initial===savedView.initial;
            textView={...projection,raw:restore?savedView.raw:projection.initial,choices:new Map(),overrides:new Map(),
                insertions:restore?savedView.insertions:undefined};
            cursor=restore?savedView.cursor:null;
            renderFreehand();
        }
        function renderFreehand(line) {
            screen='freehand';
            frame('Edit shopping list',modes()+`
                <select id="le-filter" aria-label="Visible shopping items">
                    <option value="all">All items</option>
                    <option value="editable">Editable only</option>
                    <option value="linked">Linked only</option>
                </select>
                <p class="le-help"></p>
                <div class="le-paper" role="group" aria-label="Freehand shopping list"></div>
                <small id="le-feedback" role="status"></small>
                ${textView.locked.length?`<div class="le-protected">${free.icon('lock')}<span></span></div>`:''}`,
                cancel+button('review','Review changes','shop-primary'),moreActions());
            paper=free.mount({root,view:textView,input:textChanged,cursor,line,openItem(lock){
                jumpTo=lock;
                checkText('switch');
            }});
            find('[data-le=review]').disabled=stale || (!count(draft) && textView.raw===textView.initial);
            if(plan) feedback();
        }
        function textChanged(raw,composing) {
            clearTimeout(timer);
            requestId++;
            plan=null;
            textView.raw=raw;
            textView.choices.clear();
            delete textView.parsed;
            delete textView.request;
            find('[data-le=review]').disabled=stale || (!count(draft) && raw===textView.initial);
            find('#le-feedback').textContent='';
            find('.le-paper').removeAttribute('aria-invalid');
            if(!composing && raw!==textView.initial) timer=setTimeout(()=>checkText(),300);
        }
        function reconcile() {
            plan=textView.reconcile(textView.raw,textView.parsed,textView.choices,textView.overrides);
        }
        function feedback() {
            const errors=plan.errors.length, duplicates=plan.duplicates.length;
            find('#le-feedback').textContent=plan.empty?'Use Clear this list in the menu to remove everything.':
                errors?`Line ${plan.errors[0].line} - ${plan.errors[0].error}`:
                duplicates?`${duplicates} duplicate${duplicates===1?'':'s'} to review.`:
                !count(plan.proposed)?'No changes to save.':'';
            find('.le-paper').setAttribute('aria-invalid',String(Boolean(errors || plan.empty)));
        }
        async function checkText(action) {
            if(screen!=='freehand' || pending) return;
            clearTimeout(timer);
            const ticket=++requestId;
            const area=find('.le-paper');
            if(action) cursor=paper.bookmark();
            if(textView.raw===textView.initial) {
                if(action==='switch') return edit();
                plan={proposed:draft,errors:[],duplicates:[]};
            } else if(!textView.parsed) {
                try {
                    if(action) find('#le-feedback').textContent='Checking items...';
                    if(!textView.request && textView.raw.trim()) textView.request=classify(textView.raw);
                    const result=textView.request ? await textView.request : {entries:[]};
                    if(ticket!==requestId || !area.isConnected || discard) return;
                    textView.parsed=result.entries;
                    reconcile();
                } catch(error) {
                    if(ticket===requestId && area.isConnected) {
                        delete textView.request;
                        find('#le-feedback').textContent=error.message;
                    }
                    return;
                }
            }
            feedback();
            if(!action || plan.empty || discard) return;
            if(action==='switch' && !plan.blocked) {
                if(!count(plan.proposed) && !count(draft)) return edit();
                snapshot('Edit shopping list',true);
                draft=plan.proposed;
                if(!plan.duplicates.length) savedView={
                    initial:free.project(rows,draft,checkedState,hiddenBy).initial,
                    raw:textView.raw,insertions:textView.insertions,cursor,
                };
                search='';
                top=0;
                return edit();
            }
            jumpTo=null;
            renderReview();
        }
        function reviewDraft() {
            plan={proposed:draft,errors:[],duplicates:[]};
            renderReview();
        }
        function sectionField(item,i) {
            const bulk=screen==='paste'?batch.length>30:plan.bulk;
            return sections.picker(catalog,item,'data-assignment-index="'+i+'"',sections.hint(item),bulk);
        }
        function renderReview(focusLine) {
            screen='review';
            const oldTop=focusLine?find('.shop-scroll').scrollTop:0;
            const {proposed,errors,duplicates}=plan;
            const removed=[], updated=[], added=[];
            plan.fields=[];
            plan.bulk=count(proposed)>30;
            const describe=(item,editable=false)=>{
                const title=esc(free.text(item))+sections.marker(item,true);
                const assignment=editable && item.mode!=='combine' ? sectionField(item,plan.fields.push(item)-1) :
                    item.mode==='combine'?'':'<small>'+esc(item.section)+'</small>';
                return title+assignment+(item.notes?'<small>'+esc(item.notes)+'</small>':'');
            };
            for(const item of proposed.additions) {
                added.push(describe(item,true)+(item.mode?`<small>${item.mode==='combine'?'Combine':'Keep separate'}</small>`:''));
            }
            for(const row of rows) {
                const change=proposed.changes[id(row)];
                if(!change) continue;
                if(hiddenBy(row,change)) {
                    removed.push(change.kind==='manual_remove'?describe(manual(row)[0]):esc(sections.name(row)+' · '+amount(row)));
                } else if(change.kind==='manual') {
                    updated.push(`<s>${describe(manual(row)[0])}</s>${describe(change.item,true)}`);
                } else {
                    const next=change.kind==='restore'?'Restore calculated':change.kind==='remove_additions'?'Remove manual addition':
                        change.kind==='package'?change.quantity+' pkg':change.entry;
                    updated.push(esc(sections.name(row))+`<small>${esc(amount(row))} &rarr; ${esc(next)}</small>`);
                }
            }
            if(proposed.order?.length) updated.push('Reorder manual items within sections');
            const group=(label,items,cls='')=>items.length?`<section class="le-diff ${cls}"><h3>${label} (${items.length})</h3>
                <ul>${items.map(s=>`<li>${s}</li>`).join('')}</ul></section>`:'';
            const problems=errors.map(d=>button('line','Line '+d.line+' &middot; '+esc(d.original),'shop-link',`data-line="${d.line}"`)+
                `<small>${esc(d.error)}</small>`);
            const choices=duplicates.map(d=>`<div data-line="${d.line}">Line ${d.line} &middot; ${esc(d.original)}
                ${d.restricted?'<small>Use By item to change a protected item.</small>':''}
                ${modeSelect(d.item.mode,d.line,d.restricted)}</div>`);
            const summary=group('Check lines',problems,'le-warning')+group('Duplicates',choices)+
                (errors.length?'':group('Additions',added)+group('Updates',updated)+group('Removals',removed,'le-warning'));
            const linked=(textView || free.project(rows,draft,checkedState,hiddenBy)).locked.filter(e=>e.linked).length;
            const preserved=linked?`<div class="le-protected">${free.icon('lock')}${linked} linked item${linked===1?'':'s'} preserved</div>`:'';
            frame('Review changes',(summary||'<p>No changes to save.</p>')+preserved,
                button('back','Back to editing')+button('commit','Save changes','shop-primary'));
            if(focusLine) {
                find('.shop-scroll').scrollTop=oldTop;
                find(`[data-line="${focusLine}"] select`)?.focus({preventScroll:true});
            }
            plan.removals=removed.length;
            updateSave();
        }
        function saveReviewed() {
            if(stale || pending || plan.blocked || !count(plan.proposed)) return;
            const n=plan.removals;
            if(n && (n>=5 || n*2>=rows.length)) {
                return confirm(`Remove ${n} item${n===1?'':'s'}?`,
                    `This will remove ${n} of ${rows.length} items from ${list.name} and save the other changes.`,
                    ()=>save(plan.proposed),'Remove and save');
            }
            return save(plan.proposed);
        }
        async function save(data) {
            if(pending||stale) return;
            const combined=new Set(data.additions.filter(a=>a.mode==='combine').map(a=>a.match||key(a.name)));
            if(data.freehand && rows.some(row=>{
                const kind=data.changes[id(row)]?.kind;
                if(kind!=='manual' && kind!=='manual_remove' && !data.order?.includes(row.name)
                    && !combined.has(row.match||key(row.name))) return false;
                const status=checkedState(row);
                return status.checked || status.mixed;
            })) {
                stale=true;
                updateSave();
                return status('An item was checked while editing. Reopen this list to see the current items.');
            }
            pending=true;
            root.inert=true;
            updateSave();
            try {
                const changes=Object.values(data.changes);
                // A shared draft with explicit By item operations uses the structured
                // transaction. Manual changes always have their own server-side checks.
                const freehand=data.freehand && changes.every(c=>['manual','manual_remove'].includes(c.kind)) &&
                    !data.additions.some(a=>a.notes);
                const body={action:'edit',list:list.id,revision:state.revision,changes,
                    additions:data.additions,section_moves:data.section_moves,freehand,manual_order:data.order,clear:data.clear,confirm:data.clear?list.id:undefined};
                const response=await commit(body);
                destroy();
                leave(false,response,body);
            } catch(error) {
                pending=false;
                root.inert=false;
                if(error.status===409) stale=true;
                status(stale?'This list changed elsewhere. Copy your edits and reopen the list before saving.':error.message);
                updateSave();
            }
        }
        async function act(control) {
            const action=control.dataset.le;
            if(action==='back') return goBack();
            if(action==='keep'||action==='confirm') return discard(action==='confirm');
            if(action==='freehand' && screen==='edit') return beginFreehand();
            if(action==='by-item' && screen==='freehand') {
                jumpTo=null;
                return checkText('switch');
            }
            if(action==='review') return checkText('review');
            if(action==='commit') return saveReviewed();
            if(action==='line') return renderFreehand(Number(control.dataset.line));
            if(action==='organize') return organize();
            if(action==='clear') {
                find('details').open=false;
                return confirm('Clear this list?',`Remove everything from ${list.name}? You can undo this before saving. Your recipes and meal plans will stay intact.`,
                    ()=>{clearTimeout(timer);requestId++;snapshot('Clear list',true);draft={...blank(),clear:true};edit();},'Clear this list');
            }
            if(action==='undo'||action==='redo') return stepHistory(action);
            if(action==='save') {
                if(changedField) return status('Choose Done for the open item before saving.');
                if(draft.freehand) return reviewDraft();
                return save(draft);
            }
            if(['paste','add','draft','manual'].includes(action)) {
                if(changedField) return status('Choose Done or Cancel for the open item first.');
                top=find('.shop-scroll').scrollTop;
                if(action==='paste') return paste();
                if(action==='manual') {
                    const row=rows[index], change=draft.changes[id(row)];
                    const entry=manual(row)[Number(control.dataset.entry)];
                    return add(-1,{row,entry:{...entry,section:row.section||entry.section,...change?.item}});
                }
                return add(action==='draft'?Number(control.closest('[data-le-row]').dataset.leRow):-1);
            }
            if(action==='insert') return insert();
            if(action==='drop-entry'){snapshot('Remove item');removeEntry();return edit();}
            if(action==='row') {
                const node=control.closest('[data-le-row]');
                return expand(node,Number(node.dataset.leRow));
            }
            if(['done','remove','collapse','restore'].includes(action)) return finishRow(action);
            if(action==='plus'||action==='minus') {
                const input=find('#le-buy');
                input.value=step(input.value,action==='plus'?1:-1);
                changedField=true;
            }
            if(action==='include') return include();
            const slot=control.closest('[data-index]');
            if(slot) {
                const i=Number(slot.dataset.index);
                if(action==='revise') editingBatch=i;
                if(action==='skip') batch.splice(i,1);
                if(action==='correct'){
                    const form=slot.querySelector('form');
                    if(!form.reportValidity()) return;
                    const data=await resolveForm(form);
                    if(!data) return;
                    batch[i]=data;
                    editingBatch=-1;
                }
                drawPreview();
            }
        }
        root.addEventListener('click',event=>{
            const control=event.target.closest('[data-le]');
            if(!control||pending) return;
            event.preventDefault();
            event.stopPropagation();
            act(control);
        });
        root.addEventListener('submit',e=>{
            e.preventDefault();
            e.target.querySelector('[data-le=done],[data-le=correct]')?.click();
            if(screen==='add' && !pending) insert();
        });
        root.addEventListener('input',event=>{
            const target=event.target;
            if(screen==='review' || screen==='organize' || target.hasAttribute('data-assignment-index')) return;
            if(target.name==='name') suggest(target.form);
            if(target.name==='section') {
                requestId++;
                const form=target.form;
                form.dataset.override=target.value.trim()?'yes':'';
                form.dataset.placement='manual';
                form.querySelector('[data-assignment] small').textContent='Your selection';
                if(!form.dataset.override) suggest(form);
            }
            if(screen==='freehand') return;
            if(target.type==='search') {
                if(changedField) {
                    target.value=search;
                    return status('Choose Done or Cancel for the open item before searching.');
                }
                waitingRow=null;
                search=target.value;
                renderRows();
                return;
            }
            changedField=true;
            if(target.tagName==='TEXTAREA'){
                reviewText=target.value;
                requestId++;
                clearTimeout(timer);
                find('[data-le=include]').disabled=true;
                find('[data-preview]').textContent='Checking items…';
                timer=setTimeout(parse,200);
            }
            if(screen==='add'&&target.name==='name') checkDuplicate();
        });
        root.addEventListener('change',event=>{
            const target=event.target;
            if(target.hasAttribute('data-assignment-index')) {
                const i=Number(target.dataset.assignmentIndex);
                const item=screen==='review'?plan.fields[i]:batch[i];
                item.section=target.value;
                item.placement='manual';
                if(textView && item.slot) textView.overrides.set(item.slot,target.value);
                target.closest('.le-placement').outerHTML=sectionField(item,i);
                find('[data-assignment-index="'+i+'"]').focus({preventScroll:true});
                return;
            }
            if(screen==='review' && target.name==='mode') {
                const line=Number(target.closest('[data-line]').dataset.line);
                textView.choices.set(line,target.value);
                reconcile();
                return renderReview(line);
            }
            if(target.name==='mode' && screen!=='add') {
                batch[Number(target.closest('[data-index]').dataset.index)].mode=target.value;
                drawPreview();
            }
        });
        function openAddition() {
            for(const row of rows) {
                const entry=manual(row).find(item=>item.source===editSource);
                if(entry) return add(-1,{row,entry:{...entry,section:row.section||entry.section}});
            }
            edit();
            status('This addition is no longer available. Check the latest list.');
        }
        if(editSource && loaded) openAddition();
        else if(quick) add();
        else if(startFreehand && loaded) beginFreehand();
        else {
            edit();
            if(startFreehand) status('Loading item details...');
        }
        return {exit,back:goBack,destroy,failed:status,check(data){
            observed(data);
            if(data.revision!==state.revision || data.active!==state.active) {
                stale=true;
                status('This list changed elsewhere. Cancel and reopen it before saving.');
                updateSave();
            } else if(!loaded && data.cartLoaded) {
                // Header rows can be searched while quantities are still in flight.
                const payload=data.rows;
                if(rows.length!==payload.length || rows.some((r,i)=>r.name!==payload[i].name)) {
                    stale=true;
                    status('The list changed. Reopen it to load the current items.');
                    updateSave();
                    return;
                }
                if(data.sections) catalog=data.sections;
                rows=payload;
                loaded=true;
                if(screen==='edit' && !discard) {
                    if(editSource) return openAddition();
                    top=find('.shop-scroll').scrollTop;
                    if(startFreehand) return beginFreehand();
                    find('[data-le=freehand]').disabled=false;
                    find('[data-le=clear]').disabled=!rows.length;
                    find('[data-le=organize]').disabled=!rows.length;
                    status('');
                    renderRows(true);
                }
            }
        }};
    };
})();
