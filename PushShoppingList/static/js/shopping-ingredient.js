// The review owns temporary inputs. Only Save ingredient writes an unscaled
// correction, through the revision-checked single-ingredient recipe service.
const byId=id=>document.getElementById(id);
let opening;

async function editorFor(url,latest) {
    const until=Date.now()+30000;
    while (latest() && Date.now()<until) {
        const editor=byId('recipeEditForm');
        if (editor?.dataset.editRevision && !integratedRecipePreview && location.hash!=='#recipe-preview')
            await openIntegratedRecipePreview();
        const state=integratedRecipePreview;
        if (state?.projectionReady && state.url===url && !state.page.inert) {
            if (!state.quick) {
                const {startQuickEdit}=await import('./recipe-preview-edit.js');
                if (!latest()) return;
                if (!opening) opening=startQuickEdit(state).finally(()=>{opening=null;});
                await opening;
            }
            if (latest() && integratedRecipePreview===state && state.quick && state.projectionReady) return state;
        }
        await new Promise(resolve=>setTimeout(resolve,80));
    }
    if (latest()) throw Error('Recipe did not finish loading. Select the recipe to try again.');
}

function targetLine(state,item) {
    const group=state.model.ingredient_groups[item.index];
    const option=group?.options?.[item.option];
    const component=option?.items?.[item.component];
    if (!component || component.ingredient?.trim().toLowerCase()!==item.name.toLowerCase()) return;
    // A legacy requirement ID can be regenerated during editor normalization.
    // Its server-verified position is valid only for this exact recipe revision.
    const section=state.page.querySelector('.recipe-preview-ingredients');
    const matches=[...section.querySelectorAll('[data-preview-component]')].filter(line=>
        line.dataset.previewRequirementId===group.requirement_id &&
        line.dataset.previewOptionId===option.id && Number(line.dataset.previewComponent)===item.component);
    if (matches.length!==1) return;
    const line=matches[0];
    const details=line.closest('details');
    if (details) details.open=true;
    return line;
}

export async function openCorrection({data,source,problem,target,latest,send,drafts,persist,ready,busy,cancel,saved}) {
    const state=await editorFor(target.url,latest);
    if (!latest()) return;
    const editor=byId('recipeEditForm');
    const changed=()=>editor.dataset.editRevision!==data.revision || editor.dataset.staleRecipe;
    if (changed()) throw Error('A newer recipe is available. Reload before editing.');
    if (state.quick.dirty() || recipeEditorHasUnsavedChanges(editor)) throw Error('Finish your existing recipe edits before correcting a quantity.');
    state.quick.detailedForChoice=true;
    syncRecipePreviewIngredientView(state);
    const page=state.page;
    page.querySelector('.st-correction')?.remove();
    page.querySelector('.st-target')?.classList.remove('st-target');
    const box=document.createElement('li');
    box.className='st-correction';
    const focus=field=>{
        ready();
        requestAnimationFrame(()=>{
            if (!box.isConnected || !latest()) return;
            box.scrollIntoView({block:'center',behavior:'instant'});
            // Jump directly to the problem without covering the new recipe
            // with a list of every unit. Click, arrows and typing still search.
            field.focusWithoutPicker = true;
            try { field.focus({preventScroll:true}); }
            finally { delete field.focusWithoutPicker; }
            field.select?.();
        });
    };
    function edit(item) {
        const line=targetLine(state,item);
        if (!line) throw Error('The exact ingredient is unavailable. Check its recipe options.');
        line.classList.add('st-target');
        line.after(box);
        const key=JSON.stringify([target.url,item.ref]);
        const conflict=problem==='Conflicting units';
        const fraction=item.amount.match(/^(?:\d+\s+)?(?:\d+\/\d+|[¼½¾⅓⅔⅛⅜⅝⅞]|\d+(?:\.\d+)?)/);
        const initial={amount:conflict ? fraction?.[0]||'' : item.amount,
            unit:conflict||problem==='Missing unit'?'':item.unit,preparation:item.preparation};
        const draft=drafts[key];
        box.innerHTML=`<strong></strong><p></p>
            <div class="st-fields">
                <label>Amount<input name="amount" maxlength="60" required autocomplete="off"></label>
                <label>Unit<input name="unit" placeholder="Choose unit" maxlength="60" required data-confirm-unit autocomplete="off"></label>
                <label>Preparation<input name="preparation" maxlength="500" placeholder="Optional" autocomplete="off"></label>
            </div>
            <div role="alert" hidden></div>
            <div class="st-save"><button type="button" data-correct>Save ingredient</button>
                <button type="button" data-abort>Cancel</button>
                <button type="button" data-return>Review quantities</button></div>`;
        const get=selector=>box.querySelector(selector);
        if (window.IngredientLinks) get('strong').innerHTML='Edit '+window.IngredientLinks.markup(item.name,item);
        else get('strong').textContent='Edit '+item.name;
        get('p').textContent=[problem,[item.amount,item.unit].filter(Boolean).join(' '),
            source.kind==='meal_plan'?'Saved meal quantities stay unchanged.':'',
            source.snapshot?'Saving replaces the shopping preview with the saved recipe.':''].filter(Boolean).join(' · ');
        const fields=Object.fromEntries([...box.querySelectorAll('input')].map(el=>[el.name,el]));
        for (const name in fields) fields[name].value=draft?.fields[name]??initial[name];
        bindRecipeIngredientUnitPickerTrigger(fields.unit);
        const values=()=>Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.value.trim()]));
        function error(text) {
            get('[role=alert]').textContent=text;
            get('[role=alert]').hidden=false;
        }
        if (draft && draft.revision!==data.revision) error('The recipe changed since this draft. Check these values before saving.');
        box.oninput=()=>{
            if (save.dataset.state==='failed') {
                delete save.dataset.state;
                save.textContent='Save ingredient';
            }
            drafts[key]={fields:values(),revision:data.revision};
            get('[role=alert]').hidden=true;
            persist();
        };
        get('[data-return]').onclick=()=>window.shoppingReview.resume();
        get('[data-abort]').onclick=()=>{
            delete drafts[key];
            box.remove();
            line.classList.remove('st-target');
            cancel();
        };
        const save=get('[data-correct]');
        save.onclick=async()=>{
            if (save.disabled || !box.isConnected) return;
            for (const field of Object.values(fields)) if (!field.reportValidity()) return;
            if (changed() || state.quick?.dirty() || recipeEditorHasUnsavedChanges(editor))
                return error('Finish or reload the current recipe edits first. Your correction is preserved.');
            busy(true);
            save.disabled=true;
            page.inert=true;
            save.dataset.state='saving';
            save.setAttribute('aria-busy','true');
            save.textContent='Saving…';
            let result, review;
            try {
                result=await send('correct',{revision:data.revision,ref:item.ref,fields:values()});
                // Review is read-only. Overlap it with loading the committed
                // recipe, preserving the independent retry path on failure.
                review=send('review').catch(failure=>({failure}));
                delete drafts[key];
                persist();
                save.dataset.state='saved';
                save.removeAttribute('aria-busy');
                save.textContent='✓ Saved';
                invalidateRecipeEditorCache(target.url);
                const recipe=await fetchRecipeEditorData(target.url,{useCache:false});
                if (integratedRecipePreview!==state) return;
                state.quick.leave({replacing:true});
                globalThis.recipeEditGuard.accepted(editor,recipe);
                populateRecipeEditor(recipe,target.url,{correctedIndex:item.index,deferIngredientControls:true});
                state.draft=recipePreviewDraft();
                state.selections=undefined;
                await refreshIntegratedRecipePreview({statusMessage:'Ingredient saved.'});
                recipePreviewStatus('Ingredient saved.');
            } catch(e) {
                if (result) {
                    error('Ingredient saved. Reload to see the updated recipe.');
                    editor.dataset.staleRecipe='true';
                } else error(e.message||'Unable to save. Try again.');
            } finally {
                busy(false);
                page.inert=false;
                save.disabled=!!result;
                save.removeAttribute('aria-busy');
                save.dataset.state=result?'saved':'failed';
                save.textContent=result?'✓ Saved':'Retry save';
                if (result) await saved(result,review);
            }
        };
        focus(problem==='Missing amount'||!fields.amount.value ? fields.amount:fields.unit);
    }
    if (!data.confirm) return edit(data.options[0]);
    // A shopping snapshot may no longer have a one-to-one link to live rows.
    box.innerHTML='<strong>Choose the original ingredient</strong><p>Confirm the recipe row for this snapshot. A shopping total can be set separately.</p>';
    for (const item of data.options) {
        const button=document.createElement('button');
        button.type='button';
        button.textContent=[item.name,'Row '+(item.index+1),item.label,'Part '+(item.component+1),item.amount,item.unit,item.preparation].filter(Boolean).join(' · ');
        button.onclick=()=>{
            try {edit(item);}
            catch(e) {box.querySelector('p').textContent=e.message;}
        };
        box.append(button);
    }
    page.querySelector('.recipe-preview-ingredients > ul').prepend(box);
    focus(box.querySelector('button'));
}
