// Keep internal item keys out of labels. Only server-identified extras have a display name.
(() => {
    'use strict';
    const {esc}=window.ShoppingTotals;
    const name=item=>item.display_name || item.name;
    const pencil='<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m4 16-1 5 5-1L21 7a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L4 16Zm10-10 4 4"/></svg>';
    function marker(row,pending=false,compact=false) {
        if(!pending && !row.manual_added && !row.sources?.some(s=>s.addition)) return '';
        const mixed=row.manual_added && row.has_linked || (row.sources?.some(s=>!s.addition) && row.sources.some(s=>s.addition));
        const title=mixed?'Includes a manually added quantity.':'Manually added';
        return `<span class="sl-manual" role="img" title="${esc(title)}" aria-label="${esc(title)}">${pencil}${compact?'':`<span class="sl-manual-label">${mixed?'+ Manual':'Manual'}</span>`}</span>`;
    }
    function label(options,section) {
        return options.find(o=>o.key===section)?.label || section || 'Unassigned';
    }
    // For bulk reviews keep a single option until the native control is used.
    // This avoids constructing thousands of offscreen <option> nodes per edit.
    function bindPickers(root,options) {
        const fill=({target})=>{
            if(!target.matches('select[data-load-sections]')) return;
            const value=target.value;
            delete target.dataset.loadSections;
            for(const section of options()) {
                if(section.key!==value) target.add(new Option(section.label,section.key));
            }
        };
        root.addEventListener('focusin',fill);
        root.addEventListener('pointerdown',fill,true);
    }
    function picker(options,item,attrs,caption='',defer=false) {
        const selected=options.find(o=>o.key===item.section) || {key:item.section,label:item.section};
        const iconHtml=window.recipeIngredientStoreSectionIconHtml?.(selected.key,selected.icon)||'';
        const badge=window.StoreSectionBadge?.markup({section:selected.key,label:selected.label,iconName:selected.icon,iconHtml}) || esc(selected.label);
        const values=defer?[selected]:options.includes(selected)?options:[selected,...options];
        return `<div class="le-placement">
            <div class="le-destination">${badge}<span aria-hidden="true">⌄</span>
            <select aria-label="Store section for ${esc(name(item))}" ${attrs} ${defer?'data-load-sections':''}>${values.map(o=>
                `<option value="${esc(o.key)}" ${o===selected?'selected':''}>${esc(o.label)}</option>`).join('')}</select></div>
            ${caption?`<small>${esc(caption)}</small>`:''}</div>`;
    }
    function hint(item) {
        if(item.placement==='manual') return 'Your selection';
        if(!item.suggestion) return 'Current section';
        if(item.suggestion.source==='master') return item.suggestion.reason || 'Ingredient Master Data';
        return item.suggestion.confidence>=0.9?'Automatically classified':'Check section';
    }
    function organize(root,plan,save,blocked) {
        const find=s=>root.querySelector(s);
        const entries=plan.moves.map(move=>({...move,suggested:move.section}));
        const selected=()=>entries.filter(m=>m.selected);
        function update() {
            const n=selected().length;
            const apply=find('[data-apply-moves]');
            apply.disabled=!n || blocked();
            apply.textContent=n?'Move '+n+' item'+(n===1?'':'s'):'Apply changes';
            find('[data-move-count]').textContent=`${n} selected · ${plan.total-n} unchanged`;
        }
        const from=move=>'From '+label(plan.sections,move.current);
        const field=(move,i)=>picker(plan.sections,move,'data-place="'+i+'"','',entries.length>30);
        find('[data-moves]').innerHTML=`<p>${entries.length?
            'Review suggested moves for this list. Quantities and recipe links stay the same.':'No section changes suggested.'}</p>
            ${plan.confirmed?`<small>${plan.confirmed} confirmed placement${plan.confirmed===1?'':'s'} preserved.</small>`:''}
            ${plan.skipped?`<small>${plan.skipped} grouped or packaged item${plan.skipped===1?'':'s'} left in place.</small>`:''}
            ${entries.length?`<div class="le-bulk"><button type="button" data-all>Select all</button>
            <button type="button" data-none>Deselect all</button></div>`:''}
            ${entries.map((move,i)=>`<div class="le-move">
                <label><input type="checkbox" data-move="${i}" ${move.selected?'checked':''}>
                <span>${esc(move.name)}${marker(move)}</span></label>
                <small>${esc(from(move))} · ${esc(move.reason || hint({suggestion:move}))}</small>
                ${field(move,i)}</div>`).join('')}`;
        const container=find('[data-moves]');
        container.onclick=event=>{
            if(!event.target.matches('[data-all],[data-none]')) return;
            container.querySelectorAll('[data-move]').forEach(box=>{
                entries[box.dataset.move].selected=box.checked=event.target.hasAttribute('data-all') && !box.disabled;
            });
            update();
        };
        container.onchange=({target})=>{
            if(target.matches('[data-move]')) entries[target.dataset.move].selected=target.checked;
            if(target.matches('[data-place]')) {
                const i=target.dataset.place, move=entries[i], row=target.closest('.le-move');
                move.section=target.value;
                const box=row.querySelector('input');
                box.disabled=move.section.toLowerCase()===move.current.toLowerCase();
                move.selected=box.checked=!box.disabled;
                row.querySelector('small').textContent=from(move)+' · '+(box.disabled?'Unchanged':'Your selection');
                target.closest('.le-placement').outerHTML=field(move,i);
                row.querySelector('select').focus({preventScroll:true});
            }
            update();
        };
        find('[data-apply-moves]').onclick=()=>{
            if(!blocked() && selected().length) save(selected().map(({id,section,suggested})=>({id,section,suggested})));
        };
        update();
    }
    window.ShoppingSections={name,label,marker,picker,hint,organize,bindPickers};
})();
