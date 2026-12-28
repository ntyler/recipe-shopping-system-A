// Small, explicitly opted-in field editors. Never snapshot a whole form or
// observe payment, login, password, file, hidden, search or credential fields.
(() => {
    const manager = window.workspaceHistory;
    if (!manager) return;
    const selectors = [
        ['[data-restaurant-edit-form]', '[data-restaurant-edit-field]', 'Restaurant source', '.recipe-edit-restaurant-form-actions'],
        ['.stores-dialog form', '[name=store_label],[name=store_url],[name=urlStoreSelector]', 'Store', '.app-dialog-header'],
        ['.menu-builder-form', 'input[name],textarea[name]', 'Menu'],
        ['[data-ingredient-master-row]', '[data-ingredient-row-name],[data-ingredient-row-section]', 'Ingredient'],
        ['[data-equipment-master-row]', '[data-equipment-row-name],[data-equipment-row-type]', 'Equipment'],
        ['[data-category-form]', '#unitCategoryName', 'Unit category', 'footer'],
        ['[data-type-master-row]', '[data-type-master-row-name],[data-visibility]', 'Ingredient type'],
        ['#settingsLanguagePanel', 'select', 'Language & formats'],
    ];
    const scopes = new WeakMap();
    let selected, replay = false, typing;
    const value = el => el.type==='checkbox'?el.checked:el.value;
    const show = state => {
        if (!state || !state.root.isConnected || !state.root.getClientRects().length) return;
        const history = state.history;
        return {
            title:state.title+' · Draft',active:!!(history.next('undo') || history.next('redo')),
            key:state.root.dataset.masterRecordId || state.root.dataset.typeId, exclusive:true,
            busy:!!state.root.closest('[inert],[aria-busy=true]'),
            undo:history.entries('undo'), redo:history.entries('redo'),
            move:dir=>step(state,dir)
        };
    };
    manager.register('fields',()=>show(selected));
    function refresh(state) {
        if (state.holder && !state.controls.isConnected) state.holder.prepend(state.controls);
        if (state.controls) {
            for (const btn of state.controls.children) {
                const item = state.history.next(btn.dataset.dir);
                btn.disabled = !item;
                btn.title = item ? btn.textContent+' '+item.label : 'Nothing to '+btn.dataset.dir;
            }
        }
        manager.update();
    }
    function step(state,dir) {
        const entry = state.history.next(dir);
        if (!entry || show(state)?.busy) return false;
        const el = entry.field;
        const expected = state.history.current[entry.key];
        if (!el.isConnected || el.disabled || value(el)!==expected) return false;
        const change = (dir==='undo'?entry.before:entry.after)[entry.key];
        if (el.tagName==='SELECT' && !Array.from(el.options).some(opt=>opt.value===change)) return false;
        replay = true;
        try {
            if (el.type==='checkbox') el.checked=change;
            else el.value=change;
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
            state.history.move(dir);
            state.before.set(el,change);
            refresh(state);
            return true;
        } finally { replay=false; }
    }
    function reset(state) {
        state.controls?.remove();
        state.observer.disconnect();
        scopes.delete(state.root);
        if (selected===state) selected=null;
        manager.update();
    }
    function init(root, label, toolbar) {
        const name = root.dataset.recordName || root.dataset.typeMasterSearchValue || root.querySelector('[data-r-name]')?.textContent;
        const state = {root,title:name ? label+' · '+name : label, history:createEditHistory({}),
            before:new WeakMap(), keys:new WeakMap(), count:0};
        const holder = toolbar && root.querySelector(toolbar);
        if (holder) {
            const controls = document.createElement('span');
            controls.className='eh-local';
            for (const dir of ['undo','redo']) {
                const btn=document.createElement('button');
                btn.type='button';
                btn.textContent=dir==='undo'?'Undo':'Redo';
                btn.dataset.dir=dir;
                btn.disabled=true;
                btn.onclick=()=>step(state,dir);
                controls.append(btn);
            }
            state.holder=holder;
            state.controls=controls;
        }
        const container = root.closest('dialog,[data-restaurant-edit-modal]') || root;
        state.observer = new MutationObserver(()=>{
            if (container.hidden || container.matches('dialog:not([open])') ||
                root.matches('[data-master-record-id]') && !root.querySelector('[data-ingredient-row-save]:not([hidden]),[data-equipment-row-save]:not([hidden])')) reset(state);
        });
        state.observer.observe(container,{attributes:true,subtree:root.matches('[data-master-record-id]'),
            attributeFilter:['open','hidden']});
        scopes.set(root,state);
        return state;
    }
    function inspect(event) {
        const el=event.target;
        if (replay || !el.matches?.('input,textarea,select') || el.disabled || el.readOnly ||
            ['password','hidden','file','search','radio','submit','button'].includes(el.type)) return;
        for (const [selector,fields,label,toolbar] of selectors) {
            if (!el.matches(fields)) continue;
            const root=el.closest(selector);
            if (!root) continue;
            const state=selected=scopes.get(root) || init(root,label,toolbar);
            const now=value(el);
            if (event.type==='focusin' || event.type==='pointerdown') {
                typing = {};
                state.before.set(el,now);
                manager.update();
                return;
            }
            const previous=state.before.get(el);
            if (previous===undefined || previous===now) return;
            if (!state.keys.has(el)) state.keys.set(el,String(++state.count));
            const key=state.keys.get(el), history=state.history;
            const name=(el.dataset.restaurantEditField || el.dataset.visibility || el.name || el.getAttribute('aria-label') || 'name')
                .replace(/^restaurant_/,'').replaceAll('_',' ');
            history.rebase({[key]:previous});
            const group = el.type==='checkbox' || el.tagName==='SELECT' ? null : typing;
            const entry=history.record({...history.current,[key]:now},'Edit '+name,group);
            if (entry) Object.assign(entry,{field:el,key});
            state.before.set(el,now);
            refresh(state);
            return;
        }
    }
    for (const type of ['focusin','pointerdown','input','change']) document.addEventListener(type,inspect,true);
    document.addEventListener('editor-history-reset',event=>{
        const state=scopes.get(event.target);
        if (state) reset(state);
    });
    document.addEventListener('click',e=>{
        if (selected && e.target.closest('[data-ingredient-row-cancel],[data-equipment-row-cancel],[data-type-master-row-cancel]')) reset(selected);
    },true);
    document.addEventListener('close',e=>{
        if (selected && e.target.contains(selected.root)) reset(selected);
    },true);
    window.addEventListener('preferences-saved',()=>{
        if (selected?.root.id==='settingsLanguagePanel') reset(selected);
    });
})();
