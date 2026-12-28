// A list-scoped draft. Never turn the rendered list into a replacement document.
(() => {
    'use strict';
    const esc = window.ShoppingTotals.esc;
    const button = (action, text, css='', attrs='') =>
        `<button type="button" class="${css}" data-le="${action}" ${attrs}>${text}</button>`;
    const back = button('back','←','le-back','aria-label="Back"');
    const cancel = button('back','Cancel');
    const key = name => name.trim().replace(/\s+/g,' ').toLowerCase();
    const id = row => row.quantity_id || row.id;
    const amount = row => row.id ? row.quantity+' pkg' : row.primary?.display || 'Set quantity';
    const entryText = item => [item.amount,item.unit].filter(Boolean).join(' ');
    const manual = row => (row.sources || []).map(s=>s.addition).filter(Boolean);
    const hiddenBy = (row,change) => change?.kind==='remove' ||
        (change?.kind==='remove_additions' && change.sources.length===row.sources.length);
    const blank = () => ({changes:{}, additions:[], clear:false});
    const count = draft => Number(draft.clear)+draft.additions.length+Object.keys(draft.changes).length;
    const field = (label,name,value='',attrs='') =>
        `<label>${label}<input name="${name}" value="${esc(value)}" autocomplete="off" ${attrs}></label>`;
    const unit = value => field('Unit','unit',value,'data-unit-picker data-confirm-unit maxlength="30" placeholder="Optional"');
    const fields = item => `${field('Item name','name',item.name,'required list="le-items" maxlength="140" placeholder="e.g. Paper towels"')}
        <div class="le-pair">${field('Quantity','amount',item.amount,'maxlength="30" placeholder="Optional"') }${unit(item.unit)}</div>
        ${field('Section','section',item.section,'list="le-sections" maxlength="60" placeholder="Added by you"')}
        ${field('Notes','notes',item.notes,'maxlength="300" placeholder="Optional"')}`;
    const modeSelect = mode => `<select name="mode" aria-label="Duplicate action">
        ${[['skip','Skip'],['combine','Combine'],['separate','Keep separate']].map(([v,l])=>
        `<option value="${v}" ${v===mode?'selected':''}>${l}</option>`).join('')}</select>`;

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

    window.createShoppingEditor = ({cart, state, quick, preview, commit, leave, observed}) => {
        const root=document.createElement('div');
        root.className='le-panel';
        cart.append(root);
        cart.classList.add('le-active');
        const list=state.lists.find(l=>l.id===state.active);
        let rows=state.rows, loaded=state.cartLoaded;
        const undo=[], redo=[];
        const release = window.workspaceHistory?.register('shopping',()=>({
            active:root.isConnected && !cart.hidden, exclusive:true,
            title:list.name+' · Draft', key:list.id, busy:pending || stale || screen!=='edit' || !!find('.le-inline'),
            undo:undo.slice().reverse(), redo:redo.slice().reverse(), move:stepHistory,
        }));
        let draft=blank(), screen=quick?'add':'edit', search='', top=0, pending=false, stale=false;
        let changedField=false, index=-1, original=null, batch=[], reviewText='', editingBatch=-1;
        let requestId=0, timer, previous, discard, waitingRow;
        const find = s=>root.querySelector(s);
        const status = text=>{find('[role=alert]').textContent=text;};
        const dirty = ()=>Boolean(count(draft)||changedField||reviewText.trim());
        const unload = e=>{if(dirty()){e.preventDefault();e.returnValue='';}};
        window.addEventListener('beforeunload',unload);
        function destroy() {
            release?.();
            clearTimeout(timer);
            requestId++;
            window.removeEventListener('beforeunload',unload);
            root.remove();
            cart.classList.remove('le-active');
        }
        function snapshot(label,bulk=false) {
            undo.push({draft:structuredClone(draft), label, time:Date.now(), bulk});
            if (undo.length>50) undo.shift();
            redo.length=0;
        }
        function stepHistory(direction) {
            const source=direction==='undo'?undo:redo;
            if (pending || stale || !source.length || screen!=='edit') return false;
            const entry=source.pop();
            (direction==='undo'?redo:undo).push({...entry,draft});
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
            window.workspaceHistory?.update();
            changedField=false;
            waitingRow=null;
            root.innerHTML=`<div class="shop-heading">${back}<h2 tabindex="-1">${title}</h2>${menu}</div>
                <div class="shop-scroll"><div class="le-context"><b>${esc(list.name)}</b><small>${rows.length} ${rows.length===1?'item':'items'}</small></div>${content}</div>
                <div class="shop-foot"><div role="alert"></div><div class="le-actions">${footer}</div></div>`;
            if(stale) status('This list changed elsewhere. Cancel and reopen it to see the latest items.');
            find('h2').focus({preventScroll:true});
        }
        function updateSave() {
            const save=find('[data-le=save]');
            if(!save) return;
            const n=count(draft);
            save.disabled=!n||stale||pending;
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
            if(discard) return discard(false);
            if(screen==='edit'||quick) return exit();
            const backToList=()=>{
                requestId++;
                clearTimeout(timer);
                reviewText='';
                edit();
            };
            if(changedField||reviewText.trim()) confirm('Discard this entry?','Your other draft changes will be kept.',backToList,'Discard entry');
            else backToList();
        }
        function edit() {
            screen='edit';
            const menu=`<details class="le-menu"><summary aria-label="More list actions">•••</summary><div>
                ${button('advanced','Edit manual items as text','',count(draft)||!loaded?'disabled':'')}
                ${button('clear','Clear this list…','le-danger',!loaded||!rows.length||draft.clear?'disabled':'')}</div></details>`;
            const controls=`<div class="le-pair">${button('add','＋ Add item','le-accent') }${button('paste','Paste items','le-accent')}</div>
                <input type="search" aria-label="Search all items" placeholder="Search all items" value="${esc(search)}">`;
            frame('Edit shopping list',`${draft.clear?'':controls}
                ${undo.length?button('undo','↶ Undo last change','shop-link'):''}
                ${redo.length?button('redo','↷ Redo','shop-link'):''}
                <div data-le-items></div>`,cancel+button('save','Save changes','shop-primary'),menu);
            updateSave();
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
            if(!result.length) host.textContent=search?'No matching items.':'Your list is empty.';
            let section='';
            const pane=find('.shop-scroll');
            const stop=()=>{restore=false;};
            for(const e of ['pointerdown','wheel','keydown','touchstart']) pane.addEventListener(e,stop,{once:true,passive:true});
            window.ShoppingTotals.stream(host,result,({row,entry,i})=>{
                const change=row && draft.changes[id(row)];
                const shown=entry ? entryText(entry)||'No quantity' : change?.entry ||
                    (change?.kind==='restore'?row.calculated?.display:null) ||
                    (change?.kind==='package'?change.quantity+' pkg':!loaded&&!row.id?'…':amount(row));
                const label=entry?'New items':row.section || (row.id?'Products':'Shopping items');
                const heading=section===label?'':`<h3>${esc(label)}</h3>`;
                section=label;
                const note=entry ? entry.notes : [row.variant,row.size,row.label].filter(Boolean).join(' · ');
                return heading+`<div data-le-row="${i}" class="${change||entry?'le-edited':''}">
                    ${button(entry?'draft':'row',`<span>${esc(entry?.name||row.name)}${note?'<small>'+esc(note)+'</small>':''}</span>
                    <b>${esc(shown)}</b><span aria-hidden="true">›</span>`,'le-line','aria-expanded="false"')}</div>`;
            },()=>{
                if(restore) pane.scrollTop=top;
                if(loaded && waitingRow!=null) {
                    const waiting=host.querySelector('[data-le-row="'+waitingRow+'"] [data-le=row]');
                    if(waiting) {
                        waitingRow=null;
                        restore=false;
                        waiting.click();
                    }
                }
            });
        }
        function datalists() {
            const options=values=>[...new Set(values.filter(Boolean))].map(v=>`<option value="${esc(v)}"></option>`).join('');
            return `<datalist id="le-items">${options(rows.map(r=>r.name))}</datalist>
                <datalist id="le-sections">${options(rows.map(r=>r.section))}</datalist>`;
        }
        function add(i=-1,existing=null) {
            screen='add';
            index=i;
            original=existing;
            const item=existing?.entry||draft.additions[i]||{};
            frame(i<0&&!existing?'Add item':'Edit item',`<form class="le-form">${fields(item)}${datalists()}
                <div data-duplicate></div><small>A number without a unit means each. Leave the quantity blank if unknown.</small></form>`,
                cancel+button('insert',quick?'Add to list':i>=0||existing?'Done':'Add item','shop-primary'));
            if(i>=0||existing) find('form').insertAdjacentHTML('beforeend',button('drop-entry','Remove item','le-danger'));
            find('[name=name]').focus({preventScroll:true});
            checkDuplicate();
        }
        function checkDuplicate() {
            const box=find('[data-duplicate]');
            const name=key(find('[name=name]').value);
            const self=original?.entry||draft.additions[index];
            const duplicate=name && key(self?.name||'')!==name && names().has(name);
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
            const data=Object.fromEntries(new FormData(form));
            if(!data.name.trim() || data.mode==='skip') return status('Enter a new name or choose how to handle the duplicate.');
            if(pending || stale) return;
            const initial=JSON.stringify(data);
            const ticket=++requestId;
            const submit=find('[data-le=insert]');
            submit.disabled=true;
            try {
                data.match=(await preview('',data.name)).match;
            } catch(error) {
                if(ticket===requestId) status(error.message);
                return;
            } finally { submit.disabled=false; }
            if(ticket!==requestId || !form.isConnected || initial!==JSON.stringify(Object.fromEntries(new FormData(form)))) return;
            const self=original?.entry||draft.additions[index];
            if(!data.mode && names().has(data.match) && key(self?.name||'')!==key(data.name)) {
                find('[data-duplicate]').innerHTML='Already on your list. '+modeSelect('skip');
                return;
            }
            if(!data.mode) data.mode=original?'combine':draft.additions[index]?.mode;
            if(quick) return save({...draft,additions:[data]});
            snapshot((original?'Edit ':'Add ')+data.name);
            removeEntry();
            draft.additions.push(data);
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
            const entries=manual(row);
            const linked=(row.sources||[]).filter(s=>!s.addition);
            const primary=row.calculated||row.primary;
            const [n,u]=splitAmount(change?.entry || (row.id ? String(change?.quantity||row.quantity) :
                (change?.kind==='restore'?primary?.display:row.primary?.entry||amount(row))) || '');
            const detail=primary?.status==='review'?'Quantity needs attention':primary?.display;
            node.querySelector('button').setAttribute('aria-expanded','true');
            node.insertAdjacentHTML('beforeend',`<form class="le-inline le-form">
                ${row.id?'':`<small>${linked.length && !entries.length && linked.every(s=>s.url)?'Recipes need':'Calculated'} ${esc(detail)}
                · Changes apply to this list only.</small>`}
                ${entries.map((entry,j)=>change?.sources?.includes(entry.source)?'':
                    button('manual','Edit addition · '+esc(entryText(entry)||entry.name)+' '+esc(entry.notes),'shop-link','data-entry="'+j+'"')).join('')}
                ${change?.kind==='remove_additions'?'':`<label for="le-buy">${row.id?'Packages':'Amount to buy'}</label>
                <div class="le-step">${button('minus','−','','aria-label="Decrease"')}
                <input id="le-buy" name="amount" value="${esc(n)}" maxlength="30" required>
                ${button('plus','+','','aria-label="Increase"')}</div>
                ${row.id?'':unit(u)}
                ${row.calculated||change?button('restore','Restore calculated','shop-link'):''}`}
                <div class="le-actions">${button('collapse','Cancel') }${button('done','Done','shop-primary')}</div>
                ${button('remove','Remove from list','le-danger')}</form>`);
            node.scrollIntoView({block:'nearest'});
        }
        function finishRow(action) {
            const form=find('.le-inline'), row=rows[index];
            if(action==='done' && changedField) {
                if(!form.reportValidity()) return;
                const qty=form.elements.amount.value.trim(),unit=form.elements.unit?.value.trim();
                if(!qty || (row.id && (!/^\d+$/.test(qty) || Number(qty)<1))) return status('Enter a positive quantity.');
                snapshot('Change quantity · '+row.name);
                if(row.id) rowChange(row,'package',{quantity:Number(qty)});
                else rowChange(row,'total',{entry:[qty,unit||'each'].join(' ')});
            } else if(action==='remove'||action==='restore') {
                snapshot((action==='restore'?'Restore ':'Remove ')+row.name);
                if(action==='restore' && !row.calculated) delete draft.changes[id(row)];
                else rowChange(row,action);
            }
            top=find('.shop-scroll').scrollTop;
            edit();
        }
        function paste(advanced) {
            screen=advanced?'advanced':'paste';
            batch=[];
            // Only standalone manual lines can be edited as text. Leave contributions
            // on mixed rows, checked items and lines with notes under structured editing.
            const editable=rows.filter(r=>r.sources?.length===1 && manual(r).length===1 &&
                !r.checked && !r.calculated && !manual(r)[0].notes);
            const lines=[];
            let section='';
            if(advanced) for(const row of editable){
                const entry=manual(row)[0];
                if(section!==entry.section) {
                    section=entry.section;
                    lines.push('=== '+section+' ===');
                }
                lines.push([entryText(entry),entry.name].filter(Boolean).join(' '));
            }
            reviewText=lines.join('\n');
            frame(advanced?'Edit manual items':'Paste items',`<label>One item per line
                <textarea maxlength="60000" rows="6" placeholder="2 avocados&#10;Dish soap">${esc(reviewText)}</textarea></label>
                <small>${advanced?'Only standalone manual items without notes or adjustments are shown. Removed lines will be listed below.':
                'New items go under Added by you. You can paste section headings like === PRODUCE ===.'}</small>
                <div data-preview aria-live="polite"></div>`,
                cancel+button('include',advanced?'Update draft':'Add items','shop-primary','disabled'));
            find('textarea').focus();
            if(advanced) parse();
        }
        async function parse() {
            const token=++requestId;
            batch=[];
            const host=find('[data-preview]');
            find('[data-le=include]').disabled=true;
            host.textContent='Checking items…';
            try {
                const entries=reviewText.trim()?(await preview(reviewText)).entries:[];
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
            const removed=new Map();
            if(screen==='advanced') for(const row of rows) {
                const item=manual(row)[0];
                if(item && row.sources.length===1 && !item.notes && !row.checked && !row.calculated) {
                    removed.set(key(row.name),row);
                    available.delete(row.match||key(row.name));
                }
            }
            const additions=[];
            for(const item of batch) {
                const k=item.match||key(item.name), saved=removed.get(key(item.name)), was=saved && manual(saved)[0];
                item.unchanged=was && ['name','amount','unit','section','notes'].every(field=>item[field]===was[field]);
                item.duplicate=available.has(k);
                if(item.unchanged) {removed.delete(key(item.name));available.add(k);}
                if(item.error||item.unchanged||(item.duplicate && (!item.mode||item.mode==='skip'))) continue;
                available.add(k);
                additions.push(item);
            }
            return {removed,additions};
        }
        function drawPreview() {
            const {removed,additions}=review();
            const host=find('[data-preview]');
            const errors=batch.some(item=>item.error);
            const submit=find('[data-le=include]');
            submit.disabled=editingBatch>=0 || (!additions.length&&!removed.size) || (screen==='advanced' && errors);
            submit.textContent=screen==='advanced'?'Update draft':'Add items ('+additions.length+')';
            host.innerHTML=`<h3>Preview</h3>${batch.map((item,i)=>`<div class="le-preview" data-index="${i}">
                ${editingBatch===i?`<form class="le-form">${fields(item)}${button('correct','Done','le-accent')}</form>`:
                `${button('revise',esc([item.name||'Check item',entryText(item)].filter(Boolean).join(' · ')),'shop-link')}
                <small>${esc(item.error|| (item.unchanged?'Unchanged':item.duplicate?'Already listed':item.section||'Added by you'))}</small>
                ${item.duplicate && !item.error?modeSelect(item.mode):''}
                ${item.error?button('skip','Skip'):''}`}</div>`).join('')}
                ${[...removed.values()].map(r=>`<p>Remove · ${esc(r.name)}</p>`).join('')}`;
        }
        function include() {
            const {removed,additions}=review();
            snapshot('Edit multiple items',true);
            for(const row of removed.values()) rowChange(row,'remove');
            draft.additions.push(...additions.map(({name,amount,unit,section,notes,mode,match})=>({name,amount,unit,section,notes,mode,match})));
            reviewText='';
            top=0;
            search='';
            edit();
        }
        async function save(data) {
            if(pending||stale) return;
            pending=true;
            root.inert=true;
            updateSave();
            try {
                const body={action:'edit',list:list.id,revision:state.revision,changes:Object.values(data.changes),
                    additions:data.additions,clear:data.clear,confirm:data.clear?list.id:undefined};
                const response=await commit(body);
                destroy();
                leave(false,response,body);
            } catch(error) {
                pending=false;
                root.inert=false;
                status(error.message);
                updateSave();
            }
        }
        function act(control) {
            const action=control.dataset.le;
            if(action==='back') return goBack();
            if(action==='keep'||action==='confirm') return discard(action==='confirm');
            if(action==='clear') {
                find('details').open=false;
                return confirm('Clear this list?',`Remove everything from ${list.name}? You can undo this before saving. Your recipes and meal plans will stay intact.`,
                    ()=>{snapshot('Clear list',true);draft={...blank(),clear:true};edit();},'Clear this list');
            }
            if(action==='undo'||action==='redo') return stepHistory(action);
            if(action==='save') {
                if(changedField) return status('Choose Done for the open item before saving.');
                return save(draft);
            }
            if(['paste','advanced','add','draft','manual'].includes(action)) {
                if(changedField) return status('Choose Done or Cancel for the open item first.');
                top=find('.shop-scroll').scrollTop;
                if(action==='paste'||action==='advanced') return paste(action==='advanced');
                if(action==='manual') return add(-1,{row:rows[index],entry:manual(rows[index])[Number(control.dataset.entry)]});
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
                    batch[i]=Object.fromEntries(new FormData(form));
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
            if(target.name==='mode' && screen!=='add') {
                batch[Number(target.closest('[data-index]').dataset.index)].mode=target.value;
                drawPreview();
            }
        });
        if(quick) add(); else edit();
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
                rows=payload;
                loaded=true;
                if(screen==='edit' && !discard) {
                    top=find('.shop-scroll').scrollTop;
                    find('[data-le=advanced]').disabled=!!count(draft);
                    find('[data-le=clear]').disabled=!rows.length;
                    status('');
                    renderRows(true);
                }
            }
        }};
    };
})();
