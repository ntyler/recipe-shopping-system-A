// A separate, deterministic recipe edit. No suggestions or shopping overrides.
export function reviewUnits({dialog,esc,api,list,saved,persist,estimates,busy,back,refresh}) {
    const form=dialog.querySelector('form');
    form.className='st-unit-review';
    const find=selector=>form.querySelector(selector);
    const prev=find('[data-edit=back]');
    prev.removeAttribute('data-edit');
    prev.dataset.unitBack='';
    if (estimates) prev.textContent='← Review quantities';
    prev.onclick=back;
    find('header').insertAdjacentHTML('beforeend',`
        <div class="st-unit-scope" role="group" aria-label="Recipes to review">
            <button type="button" data-scope="list">This list</button>
            <button type="button" data-scope="library">Entire library</button>
        </div>
        <div role="status"></div>`);
    form.insertAdjacentHTML('beforeend',`
        <div class="st-cards" tabindex="0" aria-label="Unit corrections"></div>
        <footer><button type="button" data-unit-cancel>Cancel</button>
            <button type="button" data-unit-apply disabled>Apply corrections</button></footer>`);
    const cards=find('.st-cards');
    const apply=find('[data-unit-apply]');
    const report=text=>{find('[role=status]').textContent=text;};
    const warn=text=>{
        const alert=find('[role=alert]');
        alert.textContent=text;
        alert.hidden=!text;
    };
    const selected=()=>[...cards.querySelectorAll('[data-unit-entry]:checked')].map(el=>el.value);
    let scope='list', preview, sequence=0, saving=false;
    const countLabel=n=>n+' correction'+(n===1?'':'s');
    const sync=()=>{
        const n=selected().length;
        const all=find('[data-unit-all]');
        if (all) {
            all.checked=n===cards.querySelectorAll('[data-unit-entry]').length;
            all.indeterminate=n>0 && !all.checked;
        }
        apply.disabled=!n || saving;
        apply.textContent='Apply '+countLabel(n);
    };
    function entry(row) {
        const label=[row.name,row.preparation].filter(Boolean).join(' · ');
        const before=[row.amount,row.unit].filter(Boolean).join(' ') || 'No amount';
        const safe=row.kind==='safe';
        return `<div class="st-unit-line">
            <label class="st-unit-entry">
                ${safe?`<input data-unit-entry type="checkbox" checked value="${esc(row.id)}">`:''}
                <span><strong>${esc(label)}</strong><small>${esc(row.recipe)}</small></span>
                <b>${esc(before)}${safe?' each':''}</b>
            </label>
            ${window.IngredientLinks?.markup(row.name,row,'icon') || ''}
        </div>`;
    }
    function undoButton() {
        const last=saved.unitUndo;
        if (!last || last.expires<Date.now()) return '';
        return `<button type="button" data-unit-undo>↶ Undo ${countLabel(last.count)} · ${last.scope==='library'?'Library':'This list'}</button>`;
    }
    async function load(which,notice='',warning='') {
        scope=which;
        const id=++sequence;
        for (const b of form.querySelectorAll('[data-scope]')) b.setAttribute('aria-pressed',String(b.dataset.scope===scope));
        preview=null;
        cards.innerHTML=undoButton();
        sync();
        report(notice || 'Checking saved recipes…');
        warn(warning);
        try {
            const data=await api({action:'unit_review',list,scope},AbortSignal.timeout(120000));
            if (id!==sequence || !form.isConnected) return;
            preview=data;
            const groups=[
                ['safe','Safe to assign each'],['review','Needs manual review'],['conflict','Conflicting units']
            ];
            const groupsHtml=groups.map(([kind,title])=>{
                const matches=data.items.filter(r=>r.kind===kind);
                return `<details data-kind="${kind}" ${kind==='safe' && matches.length?'open':''}>
                    <summary>${title}<b>${matches.length}</b></summary>
                    ${kind==='safe' && matches.length?'<label class="st-unit-all"><input type="checkbox" data-unit-all checked>Select all</label>':''}
                    ${matches.map(entry).join('') || '<p>No matching ingredients.</p>'}
                </details>`;
            }).join('');
            cards.innerHTML=undoButton()+`<p class="st-unit-note">${scope==='list'?
                'Updates the original recipes on this list. Saved meal snapshots and manual items stay unchanged.':
                'Updates saved recipes across your library, including recipes outside this list.'}</p>`+
                (data.unavailable?`<p>${data.unavailable} unavailable recipes skipped.</p>`:'')+groupsHtml;
            cards.scrollTop=0;
            report(notice || (data.items.length?'':'No missing units found.'));
            sync();
        } catch(e) {
            if (id!==sequence || !form.isConnected) return;
            report(notice);
            warn([warning,e.message].filter(Boolean).join(' '));
            cards.innerHTML=undoButton()+'<button type="button" data-unit-retry>Check again</button>';
        }
    }
    function hasDraft() {
        const editor=document.getElementById('recipeEditForm');
        return editor && (editor.dataset.saving==='true' || window.recipeEditorHasUnsavedChanges?.(editor)
            || (typeof integratedRecipePreview!=='undefined' && integratedRecipePreview?.quick?.dirty())
            || document.querySelector('.st-correction'));
    }
    async function save(undo) {
        if (saving || (!undo && (!preview || !selected().length))) return;
        if (hasDraft()) {
            warn('Finish or cancel your open recipe edit first. Your selections are still here.');
            return;
        }
        const body=undo?{action:'unit_undo',...saved.unitUndo}:{action:'unit_apply',scope,token:preview.token,selected:selected()};
        ++sequence;
        saving=true;
        busy(true);
        form.inert=true;
        form.setAttribute('aria-busy','true');
        apply.disabled=true;
        apply.textContent=undo?'Undoing…':'Saving…';
        const page=document.getElementById('recipePreviewPage');
        const locked=page && !page.inert;
        if (locked) page.inert=true;
        let result;
        try {
            result=await api({...body,list},AbortSignal.timeout(240000));
            if (!form.isConnected) return;
            if (result.undo) {
                saved.unitUndo={scope:body.scope,token:result.undo,count:undo?saved.unitUndo.count-result.count:result.count,
                    expires:undo?saved.unitUndo.expires:Date.now()+86400000};
            } else if (undo) delete saved.unitUndo;
            persist();
            const notice=countLabel(result.count)+(undo?' undone.':' applied.');
            const warnings=[result.warning];
            if (result.failed.length) warnings.push(result.failed.length+' recipes changed or could not be updated. Check them again.');
            if (result.count) {
                for (const url of result.changed) window.invalidateRecipeEditorCache?.(url);
                try {
                    await refresh();
                    if (result.changed.includes(document.body.dataset.recipeEditUrl)) {
                        delete saved.target;
                        persist();
                        await refreshRecipe();
                    }
                } catch {
                    warnings.push('Changes were saved. Refresh the page to see updated quantities.');
                }
            }
            await load(scope,notice,warnings.filter(Boolean).join(' '));
        } catch(e) {
            if (form.isConnected) warn(result?'Changes saved. Refresh to check the list.':e.message+' Check the list before retrying.');
        } finally {
            if (locked) page.inert=false;
            saving=false;
            busy(false);
            form.inert=false;
            form.removeAttribute('aria-busy');
            sync();
            (find('[data-unit-undo]') || prev).focus({preventScroll:true});
        }
    }
    async function refreshRecipe() {
        const url=document.body.dataset.recipeEditUrl;
        const editor=document.getElementById('recipeEditForm');
        if (!editor || hasDraft()) return;
        const recipe=await fetchRecipeEditorData(url,{useCache:false});
        if (hasDraft()) return;
        const state=integratedRecipePreview;
        if (state?.quick && !state.quick.leave()) return;
        globalThis.recipeEditGuard.accepted(editor,recipe);
        populateRecipeEditor(recipe,url);
        if (state) {
            state.draft=recipePreviewDraft();
            state.selections=undefined;
            await refreshIntegratedRecipePreview({statusMessage:'Ingredient units updated.'});
        }
    }
    for (const button of form.querySelectorAll('[data-scope]')) button.onclick=()=>load(button.dataset.scope);
    find('[data-unit-cancel]').onclick=back;
    apply.onclick=()=>save(false);
    cards.onclick=event=>{
        if (event.target.closest('[data-unit-undo]')) save(true);
        if (event.target.closest('[data-unit-retry]')) load(scope);
    };
    cards.onchange=event=>{
        if (event.target.matches('[data-unit-all]')) {
            for (const input of cards.querySelectorAll('[data-unit-entry]')) input.checked=event.target.checked;
        }
        sync();
    };
    prev.focus();
    load(scope);
}
