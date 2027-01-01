// Shopping totals are display decisions. Never send them to the recipe or package editors.
(() => {
    'use strict';
    const viewer = document.querySelector('#notificationBell')?.dataset.viewer;
    if (!viewer || !window.ShoppingTotals) return;
    const {esc,breakdown,references,recipeUrl,sourceLink,sourceNotes} = window.ShoppingTotals;
    const dialog = document.createElement('aside');
    dialog.id='shoppingReview';
    dialog.className='shop-drawer st-editor';
    dialog.setAttribute('aria-labelledby','st-title');
    dialog.hidden=true;
    document.querySelector('[data-app-layout]').append(dialog);
    const read = el => JSON.parse(el.dataset.quantityInfo);
    const unresolved = r => ['partial','review'].includes(r.primary.status);
    const deepBatchSize = 12;
    // The server signs approvals for 30 minutes. Leave a little time for transit.
    const draftProposal = (proposal,row) => ({...proposal,version:row.version,expires:Date.now()+1790000});
    const selected = '[data-choice=accept],[data-choice=adjust],[data-choice=clear]';
    // Review every contribution, including unopened pages and pending rows.
    const reviewRow = r => ({
        name:r.name,master_ids:r.master_ids,recipe_images:r.recipe_images,id:r.quantity_id,
        version:r.quantity_version,primary:r.primary,totals:r.totals,
        combination:r.combination,missingDemand:r.missing_demand,sources:r.sources || []
    });
    const rowsOf = root => root.shoppingRows ? root.shoppingRows.filter(r=>r.quantity_version).map(reviewRow)
        : [...root.querySelectorAll('[data-quantity-info]:not([data-quantity-info=""])')].map(read);
    const trigger = (action, text, attrs='') => `<button type="button" data-edit="${action}" ${attrs}>${esc(text)}</button>`;
    const key='shopping-review-v1';
    const readCache=()=>{
        try {
            const cache=JSON.parse(sessionStorage.getItem(key));
            if (cache?.viewer===viewer) return cache;
            sessionStorage.removeItem(key);
        } catch { /* A malformed old session must not block the cart. */ }
        return {viewer,lists:{}};
    };
    let cache=readCache(), session;
    const listKey = id=>'list:'+id;
    function persist() {
        try {sessionStorage.setItem(key,JSON.stringify(cache));}
        catch {message('Cannot retain drafts in this tab. Finish your edits before leaving.');return false;}
        return true;
    }
    function remember() {
        if (!session) return;
        const {draft,rows}=session;
        const cards=dialog.querySelector('.st-cards');
        if (!cards || session.restoring || session.units) return;
        draft.scroll=cards.scrollTop;
        draft.open=cards.querySelector('.st-disclosure[aria-expanded=true]')?.closest('section').dataset.editId || '';
        draft.order=rows.map(r=>r.id);
        draft.choices={};
        for (const el of cards.querySelectorAll('[data-choice]')) {
            const id=el.dataset.editId;
            draft.choices[id]={choice:el.dataset.choice,value:el.querySelector('input')?.value,
                version:rows.find(r=>r.id===id)?.version};
        }
        draft.expanded=[...cards.querySelectorAll('[data-more][aria-expanded=true]')].map(b=>b.closest('section').dataset.editId);
        persist();
    }
    function stop() {
        session?.controller?.abort();
        session?.navigation?.abort();
        session=null;
        dialog.replaceChildren();
    }
    function close(back=true,discard=false) {
        if (!session || session.saving) return;
        remember();
        const {draft,opener,origin,list}=session;
        if (discard) {
            draft.choices={};draft.proposals={};draft.suggested=false;
        }
        delete draft.target;
        delete cache.active;
        persist();
        stop();
        window.shoppingWorkspace.review(false,back && (origin==='cart'||!opener?.isConnected),draft.cartScroll);
        if (back && origin==='plan' && opener?.isConnected) {
            const plan=opener.closest('dialog');
            if (plan && !plan.open) plan.showModal();
        } else if (back && !opener?.isConnected && list!=='current' && draft.origin==='plan') {
            window.shoppingWorkspace.close(false);
            window.shoppingWorkspace.openList(list);
        }
        if (back && opener?.isConnected && !opener.closest('[hidden]')) opener.focus({preventScroll:true});
    }
    function message(text, retry=false) {
        const alert = dialog.querySelector('[role=alert]');
        if (!alert) return;
        alert.innerHTML = esc(text)+(retry?' '+trigger(retry===true?'retry':retry,'Retry'):'');
        alert.hidden = !text;
    }
    const status=text=>{
        const el=dialog.querySelector('[role=status]');
        if (el) el.textContent=text;
    };
    const icons = {
        good:'<circle cx="12" cy="12" r="9"/><path d="m8 12 2.7 2.8L16 9.3"/>',
        alert:'<path d="M10.3 4.5a2 2 0 0 1 3.4 0L22 19a1.6 1.6 0 0 1-1.4 2H3.4A1.6 1.6 0 0 1 2 19Z"/><path d="M12 9v5m0 3.3v.1"/>',
        down:'<path d="m6 9 6 6 6-6"/>',
        info:'<circle cx="12" cy="12" r="9"/><path d="M12 16v-4m0-4v.1"/>'
    };
    const icon = name => `<svg aria-hidden="true" class="st-icon st-${name}" viewBox="0 0 24 24">${icons[name]}</svg>`;
    function artwork(name) {
        if (/\bsoda\b/i.test(name)) return 'soda';
        if (/\bgarlic\b/i.test(name)) return 'garlic';
        if (/\bonions?\b/i.test(name)) return 'onion';
        if (/\b(cilantro|parsley|herbs?)\b/i.test(name)) return 'herb';
        return 'basket';
    }
    function issue(source) {
        if (source.note==='Unit unspecified') return 'Missing unit';
        if (source.note==='Amount unspecified') return 'Missing amount';
        return source.note || (source.quantity || source.requirement ? '' : 'Missing amount');
    }
    function sourcesFor(row) {
        const groups = new Map();
        let recipesOnly = true;
        for (const source of row.sources || []) {
            // A title is not a recipe identifier. Never coalesce unlinked entries.
            const url = recipeUrl(source);
            if (!url) recipesOnly = false;
            const key = url || source;
            if (!groups.has(key)) groups.set(key,{entries:[],issues:new Set()});
            const group = groups.get(key);
            const problem = issue(source);
            if (problem) group.issues.add(problem);
            group.entries.push({source,problem});
        }
        const known = [], flagged = [];
        for (const group of groups.values()) {
            if (group.issues.size) {
                group.entries.sort((a,b)=>Number(!!b.problem)-Number(!!a.problem));
                flagged.push(group);
            } else known.push(group);
        }
        const noun = recipesOnly ? 'recipe' : 'source';
        const count = groups.size ? groups.size+' '+noun+(groups.size===1?'':'s') : 'No sources';
        const allPlanned = groups.size && row.sources.every(source=>source.kind==='meal_plan');
        return {known,flagged,count,allPlanned};
    }
    function sourceName(source) {
        if (source.kind==='manual') return 'Manual quantity';
        return source.kind==='meal_plan' ? source.label?.replace(/^Meal plan: /,'') : source.label;
    }
    function sourceSummary(row, flagged) {
        if (!row.sources?.length) return 'Source details unavailable';
        if (!flagged.length) {
            if (row.missingDemand || row.primary.status==='partial') return 'Additional amount unspecified';
            return esc(row.combination || (row.totals.length>1 ? 'Check units or product forms' : 'Known quantities'));
        }
        const problems = new Set(flagged.flatMap(group=>[...group.issues]));
        const reason = problems.size===1 ? [...problems][0] : 'Check amount or unit';
        const n = flagged.length;
        const name = sourceName(flagged[0].entries[0].source);
        const detail = n===1 && name ? esc(name)+' · ' : '';
        const text = reason==='Missing unit' ? `${n} missing unit${n===1?'':'s'}` :
            reason==='Missing amount' ? `${n} missing amount${n===1?'':'s'}` :
            reason==='Conflicting units' ? `${n} unit conflict${n===1?'':'s'}` : `${n} need${n===1?'s':''} attention`;
        return detail ? `<span class="st-brief">${detail}${esc(reason)}</span><span class="st-expanded">${text}</span>` : text;
    }
    function sourceRow(group, row, allPlanned) {
        const {entries}=group;
        return `<li class="st-origin${group.issues.size?' st-flagged':''}">`+entries.map(({source,problem},i)=>{
            const label=sourceName(source)||'Unknown source';
            const original=source.ingredient && source.ingredient.toLowerCase()!==row.name.toLowerCase();
            const context=[!allPlanned && source.kind==='meal_plan' && 'Meal plan',original && source.ingredient,
                sourceNotes(source)].filter(Boolean).join(' · ');
            const index=row.sources.indexOf(source);
            const link=recipeUrl(source);
            const entry=entries.length>1?' · '+(i+1)+' of '+entries.length:'';
            const title=link ? sourceLink({...source,label:label+entry}).replace('<a ',`<a aria-label="${esc(label+entry)}" data-source="${index}" ${problem?'data-problem':''} `) : esc(label);
            return `<div class="st-contribution${problem?' st-attention':''}">
                <div>${icon(problem?'alert':'good')}${title}</div>
                <small>${esc(source.quantity||source.requirement||'')}${problem && (source.quantity||source.requirement)?' · ':''}${problem && link?
                    `<button type="button" class="st-fix-issue" aria-label="Fix ${esc(problem)} in ${esc(label)}">${esc(problem)}</button>`:esc(problem||'')}</small>
                ${source.quantity && source.requirement && source.quantity!==source.requirement?`<small>Required · ${esc(source.requirement)}</small>`:''}
                ${context?`<small class="st-context">${esc(context)}</small>`:''}
            </div>`;
        }).join('')+'</li>';
    }
    function breakdownList(row, {flagged,known,allPlanned}, id) {
        if (!flagged.length && !known.length) return '';
        const render=group=>sourceRow(group,row,allPlanned);
        const noun=known.every(g=>recipeUrl(g.entries[0].source))?'recipe':'source';
        return `<div class="st-origins">
            <ul aria-label="Needs attention">${flagged.map(render).join('')}</ul>
            ${known.length?`<button type="button" data-more aria-expanded="false" aria-controls="${id}-more">
                ${icon('good')}<span class="st-brief">Show ${known.length} known ${noun}${known.length===1?'':'s'}</span>
                <span class="st-expanded">Hide known amounts</span>${icon('down')}</button>
                <ul id="${id}-more" hidden>${known.map(render).join('')}</ul>`:''}
        </div>`;
    }
    function basis(row, {flagged,allPlanned}) {
        const totals = row.totals.map(esc);
        const origin = allPlanned ? 'Meal plan · ' : '';
        if (!totals.length) return `<p>${origin}No confirmed amount</p>`;
        const label = origin+(totals.length>1 ? 'Known subtotals' : 'Known amount');
        const combined = totals.join(' + ');
        const detail = flagged.length && row.combination ? esc(row.combination)+' · ' : '';
        if (combined.length>65 || totals.length>3) {
            return `<details class="st-known"><summary>${detail}${label} (${totals.length})</summary>${combined}</details>`;
        }
        return `<p class="st-known">${detail}${label} · ${combined}</p>`;
    }
    function offer(value) {
        return `<div class="st-offer">
            ${value?`<div class="st-product" ${value.unlinked?'data-unlinked':''}>Suggested total <b>${esc(value.display)}</b></div>
            <p>${esc(value.explanation)}</p>${references(value)}`:''}
            <div class="st-options">
            ${value?trigger('accept','Accept','aria-pressed="false"'):''}
            ${trigger('adjust',value?'Adjust':'Set shopping total','aria-pressed="false"')}
            ${trigger('skip','Skip','aria-pressed="false"')}</div></div>`;
    }
    function card(row, index, mode) {
        const groups = sourcesFor(row);
        const {known,flagged,count} = groups;
        const id = 'st-ingredients-'+index;
        const primary = row.primary;
        const entry = primary.entry || (primary.status==='partial'?primary.display:'');
        const saved = ['accepted','manual'].includes(primary.status);
        const warning = flagged.length>0 || row.missingDemand || primary.status==='partial';
        return `<section data-edit-id="${esc(row.id)}" aria-label="${esc(row.name)}">
            <div class="st-heading">
                <span aria-hidden="true" class="st-art st-art-${artwork(row.name)}">${window.IngredientLinks?.markup(row.name,row,'image') || ''}</span>
                <strong>${window.IngredientLinks?.markup(row.name,row) || esc(row.name)}</strong>
                <button type="button" class="st-disclosure" aria-controls="${id}" aria-expanded="${index===0}"
                    aria-label="${esc(row.name)} · ${count} · ${known.length} known">
                    <span class="st-count">${count} ${icon('down')}</span>
                    ${row.sources?.length?`<span class="st-confirmed">${known.length?icon('good'):''}${known.length} known</span>`:''}
                </button>
                <button type="button" class="st-issue ${warning?'st-attention':'st-info-text'}" aria-controls="${id}">
                    ${icon(warning?'alert':'info')}<span>${sourceSummary(row,flagged)}</span></button>
                <span class="st-selection" hidden></span>
            </div>
            <div class="st-body" id="${id}" ${index===0?'':'hidden'}>
            ${window.IngredientLinks?.markup(row.name,row,'link') || ''}
            ${breakdownList(row,groups,id)}
            ${basis(row,groups)}
            ${mode==='bulk'?offer(null):''}
            ${saved?`<p>${esc(primary.explanation)}</p>${references(primary)}`:''}
            <label hidden>Total to buy
                <input type="text" data-unit-picker data-unit-amount autocomplete="off" maxlength="60" placeholder="e.g. 2 each or 1 1/2 cups"
                    value="${esc(entry)}" aria-label="${esc(row.name)} total to buy" disabled>
            </label></div></section>`;
    }
    function disclosure(button, open) {
        button.setAttribute('aria-expanded',String(open));
        document.getElementById(button.getAttribute('aria-controls')).hidden = !open;
    }
    function reveal(section, open=true) {
        const previous = dialog.querySelector('.st-disclosure[aria-expanded=true]');
        if (previous) disclosure(previous,false);
        const button = section.querySelector('.st-disclosure');
        disclosure(button,open);
        if (open && section.offsetHeight > section.parentElement.clientHeight) {
            button.scrollIntoView({block:'start'});
        } else section.scrollIntoView({block:'nearest'});
    }
    function selection(section) {
        const label = section.querySelector('.st-selection');
        const choice = section.dataset.choice;
        const amount = choice==='adjust' ? section.querySelector('input').value.trim() :
            section.querySelector('.st-product b')?.textContent;
        const suggested = section.querySelector('.st-product[data-unlinked]')?'Rough estimate':'Suggested';
        label.hidden = !choice && !amount;
        label.textContent = !choice ? suggested+' · '+amount : choice==='skip' ? 'Skipped' :
            amount ? 'Selected · '+amount : 'Enter a total';
    }
    function select(section, action, focus=true) {
        section.dataset.choice = action;
        section.querySelectorAll('[aria-pressed]').forEach(button=>{
            button.setAttribute('aria-pressed',String(button.dataset.edit===action));
        });
        const label = section.querySelector('label');
        label.hidden = action!=='adjust';
        const input = label.querySelector('input');
        input.required = !label.hidden;
        input.disabled = label.hidden;
        selection(section);
        if (!label.hidden && focus) input.focus();
        dialog.querySelector('button[type=submit]').disabled = session.busy || !dialog.querySelector(selected);
    }
    function update(list, rows) {
        // The workspace synchronously discards the hidden cart while the
        // review owns the dock. Don't rebuild its entire list just to drop it.
        window.dispatchEvent(new CustomEvent('shopping-quantities-applied',{detail:list}));
        const changes = new Map(rows.map(row=>[row.quantity_id,row]));
        document.querySelectorAll('[data-st-list]').forEach(root=>{
            if (root.dataset.stList!==list) return;
            for (const row of root.shoppingRows || []) {
                const updated = changes.get(row.quantity_id);
                if (updated) Object.assign(row,updated);
            }
            const scroll = root.scrollTop;
            root.querySelectorAll('[data-quantity-id]').forEach(el=>{
                const row = changes.get(el.dataset.quantityId);
                if (!row) return;
                const group = el.closest('.st-group');
                const {amount,details} = breakdown(row,list);
                group.querySelector('.pb-caption')?.remove();
                group.querySelector('.st-sources').outerHTML = details;
                el.outerHTML = amount;
            });
            const count = rowsOf(root).filter(unresolved).length;
            const button = root.querySelector('.st-estimate');
            if (button) {
                button.hidden = !count;
                button.querySelector('span').textContent = `Estimate missing quantities (${count})`;
            }
            root.scrollTop = scroll;
        });
    }
    async function jump(link) {
        const s=session;
        if (!s || s.saving || s.switching) return;
        const id=link.closest('section').dataset.editId;
        const row=s.rows.find(r=>r.id===id);
        const source=Number(link.dataset.source);
        const url=recipeUrl(row.sources[source]);
        if (!url) return;
        const target={id,source,url,version:row.version,origin:row.sources[source].editor||null};
        // Supersede any earlier in-flight lookup before navigating or changing focus.
        s.navigation?.abort();
        s.navigation=new AbortController();
        s.selection=target;
        const here=document.body.dataset.recipeEditUrl===url;
        const editor=document.querySelector('#recipeEditForm');
        const dirty=()=>editor && (recipeEditorHasUnsavedChanges(editor) || integratedRecipePreview?.quick?.dirty());
        const active=editor && integratedRecipePreview;
        const inPlace=!here && active?.projectionReady && recipeEditorStandalonePageIsActive()
            && editor.dataset.recipeEditDirty!=='true' && !editor.dataset.staleRecipe;
        const preferences=inPlace && prepareRecipePreviewPreferences();
        let located, context;
        if (!here) {
            // Fetch only the requested recipe. Never replace the current editor
            // before verifying both the account and the exact source revision.
            status('Checking recipe…');
            try {
                const signal=AbortSignal.any ? AbortSignal.any([s.navigation.signal,AbortSignal.timeout(30000)]) :
                    AbortSignal.timeout(30000);
                const query=new URLSearchParams({shopping_editor:'1',viewer_user_id:viewer,url});
                [located,context]=await Promise.all([
                    api({...target,action:'locate',list:s.list},signal),
                    inPlace && fetch('/api/recipe?'+query,{cache:'no-store',signal}).then(async response=>{
                        if (!response.ok) throw Error('Recipe unavailable. Select it to try again.');
                        return response.json();
                    })
                ]);
                if (inPlace && (!context.ok || context.viewer!==viewer || !context.impact ||
                    !located.revision || context.recipe?.edit_revision!==located.revision))
                    throw Object.assign(Error('Recipe changed. Refresh the review.'),{code:409});
            } catch (error) {
                if (s===session && s.selection===target) {
                    status('');
                    message(error.message || 'Recipe unavailable. Select it to try again.',error.code===409 && 'refresh');
                }
                return;
            }
            if (s!==session || s.selection!==target) return;
            status('');
        }
        const go=async(replace=false)=>{
            if (s!==session || s.selection!==target || s.saving) return;
            if (!here && editor && (editor.dataset.saving==='true' || integratedRecipePreview?.page.inert))
                return message('Finish saving the current recipe first.');
            s.draft.target=s.draft.cursor=target;
            if (link.closest('.st-body').hidden) {
                const current=dialog.querySelector('.st-disclosure[aria-expanded=true]');
                if (current) disclosure(current,false);
                disclosure(sectionFor(id).querySelector('.st-disclosure'),true);
            }
            if (document.activeElement!==link) link.scrollIntoView({block:'nearest',behavior:'instant'});
            remember();
            if (!persist()) return;
            if (here) return openSource(s,target);
            if (!replace || active!==integratedRecipePreview) return location.assign(link.href);
            s.switching=true;
            try {
                closeIntegratedRecipePreview({history:false,replacing:true});
                if (integratedRecipePreview) return message('Finish the current recipe action first.');
                status('Opening ingredient…');
                history.pushState({recipePreview:true,recipeEntry:true},'',link.href);
                document.body.dataset.recipeEditUrl=url;
                recipeAiImpact.reset(context.impact);
                const loaded=await openRecipeEditor({dataset:{recipeUrl:url}},{openPreview:true,shoppingEditor:context});
                if (!loaded) return location.replace(link.href);
                await openIntegratedRecipePreview({history:false,quick:true,preferences,editModule:s.editModule});
                if (!integratedRecipePreview) return location.replace(link.href);
            } catch {
                return location.replace(link.href);
            } finally {
                s.switching=false;
            }
            if (session===s && s.selection===target) return openSource(s,target,located);
        };
        if (!here && dirty()) {
            return window.recipeEditGuard.confirmLeave(()=>window.recipeEditGuard.discardAndNavigate(go),go);
        }
        return go(inPlace);
    }
    async function openSource(s,target,located) {
        if (session!==s || document.body.dataset.recipeEditUrl!==target.url) return;
        s.selection=target;
        const latest=()=>session===s && s.draft.target===target && s.selection===target;
        const row=s.rows.find(r=>r.id===target.id);
        const source=row?.sources[target.source];
        if (!source || source.url!==target.url || row.version!==target.version) {
            message('This entry changed. Select the current recipe link again.');
            return;
        }
        message('');
        status('Opening ingredient…');
        try {
            const {openCorrection}=await s.correctionModule || await import('./shopping-ingredient.js');
            const send=(action,values={})=>api({...target,action,list:s.list,...values},AbortSignal.timeout(30000));
            const data=located || await send('locate');
            if (!latest()) return;
            await openCorrection({data,source,problem:issue(source),target,latest,send,
                drafts:s.draft.edits,persist,
                ready(){
                    mark(target,'Editing');
                    status('');
                    if (innerWidth<1340) window.shoppingWorkspace.review(false);
                },
                busy(value){
                    s.saving=value;
                    if (session===s) dialog.querySelector('form').inert=value;
                },
                cancel(){
                    if (s.draft.target===target) delete s.draft.target;
                    persist();
                    if (session===s) {
                        mark(target,'');
                        resume();
                        sectionFor(target.id)?.querySelector(`[data-source="${target.source}"]`)?.focus();
                    }
                },
                async saved(result,review){
                    if (s.draft.target===target) delete s.draft.target;
                    persist();
                    const current=session;
                    if (!current || current.list!==s.list) {
                        window.shoppingWorkspace.refresh();
                        return;
                    }
                    if (current===s) resume();
                    await reload(current,result,current===s?review:null);
                }
            });
        } catch(error) {
            if (latest()) {
                status('');
                message(error.message || 'Could not open the ingredient. Select the recipe to try again.',error.code===409 && 'refresh');
            }
        }
    }
    function sectionFor(id) {
        return [...dialog.querySelectorAll('section[data-edit-id]')].find(el=>el.dataset.editId===id);
    }
    function renderPanel(rows,mode) {
        const clear=mode==='clear', bulk=mode==='bulk';
        const sparkle=document.querySelector('#shopIcons')?.content.querySelector('[data-icon=sparkles]')?.innerHTML || '';
        const cards=clear && rows.length ? `<section data-edit-id="${esc(rows[0].id)}" data-choice="clear">
            ${esc(rows[0].name)} · ${esc(rows[0].primary.display)}</section>` :
            rows.map((row,i)=>card(row,i,mode)).join('');
        dialog.innerHTML=`<form novalidate>
          <header>
            <div class="st-navigation">${trigger('back','← Shopping list')}${trigger('close','×','aria-label="Close panel"')}</div>
            <h2 id="st-title">${bulk?sparkle+'Estimate missing quantities':clear?'Clear shopping total?':'Set shopping quantity'}</h2>
            ${bulk?`<div class="st-options st-review-actions">${trigger('deep','Deep AI review','hidden')}
                ${trigger('units','Fix missing units')}</div>
                <p data-deep-hint hidden>Uses AI allowance. Unlinked items get rough estimates.</p>
                <div class="st-options" data-bulk-options hidden>${trigger('select-suggestions','Select suggestions')}
                ${trigger('deselect','Deselect estimates')}</div>`:''}
            ${clear?'<p>Restore the calculated amount for this item.</p>':''}
            <div role="status"></div><div role="alert" hidden></div>
          </header>
          <div class="st-cards">${cards}</div>
          <footer>
            ${bulk?`<div class="st-next"><span></span>${trigger('next','Next issue →')}</div>`:''}
            ${trigger('cancel','Cancel')}<button type="submit" ${clear?'':'disabled'}>${bulk?'Apply selected':clear?'Clear total':'Save total'}</button>
          </footer></form>`;
    }
    function mount(s, rows) {
        const {draft,mode}=s;
        const clear=mode==='clear', bulk=mode==='bulk';
        const previous=s.rows;
        s.rows=rows;
        // A correction usually changes one group. Keep the other recipe links,
        // disclosures, input controls and the panel scroll container mounted.
        const reuse=bulk && previous!==rows && rows.length && previous.length===rows.length &&
            rows.every((row,i)=>row.id===previous[i].id) &&
            dialog.querySelectorAll('section[data-edit-id]').length===rows.length;
        if (reuse) {
            dialog.querySelector('[data-edit=retry]')?.remove();
            message('');
            status('');
        } else renderPanel(rows,mode);
        if (clear) return;
        const sections=dialog.querySelectorAll('[data-edit-id]');
        const restoreOpen=bulk && (draft.open==='' || rows.some(row=>row.id===draft.open));
        let changed=false;
        rows.forEach((row,i)=>{
            let el=sections[i];
            if (reuse) {
                if (JSON.stringify(previous[i])===JSON.stringify(row)) return;
                const container=document.createElement('template');
                container.innerHTML=card(row,i,mode);
                const replacement=container.content.firstElementChild;
                el.replaceWith(replacement);
                el=replacement;
            }
            const old=draft.choices?.[row.id];
            const proposal=draft.proposals[row.id];
            if (proposal && (row.version!==proposal.version || proposal.expires<=Date.now())) delete draft.proposals[row.id];
            if (bulk && draft.proposals[row.id]) {
                el.querySelector('.st-offer').outerHTML=offer(proposal.primary);
                if (proposal.primary.entry) el.querySelector('input').value=proposal.primary.entry;
                selection(el);
            }
            if (!bulk && row.version) select(el,'adjust',false);
            if (old && row.version && old.version===row.version && (old.choice!=='accept'||draft.proposals[row.id])) {
                el.querySelector('input').value=old.value||'';
                select(el, old.choice,false);
            } else if (old && row.version) {
                changed=true;
                if (old.choice==='adjust') el.querySelector('input').value=old.value;
            }
            const toggle=el.querySelector('.st-disclosure');
            disclosure(toggle, restoreOpen?row.id===draft.open:i===0);
            const more=el.querySelector('[data-more]');
            if (more && draft.expanded?.includes(row.id)) disclosure(more,true);
            if (bulk && !unresolved(row)) el.querySelector('.st-offer')?.remove();
        });
        if (reuse) dialog.querySelector('button[type=submit]').disabled=!dialog.querySelector(selected);
        if (!bulk && rows.length && !rows[0].version) {
            dialog.querySelector('button[type=submit]').hidden=true;
            dialog.querySelector('#st-title').textContent='Shopping quantity';
        }
        if (bulk && draft.suggested && rows.some(unresolved) && !rows.some(r=>draft.proposals[r.id])) {
            dialog.querySelector('[role=status]').insertAdjacentHTML('afterend',trigger('retry','Retry suggestions'));
        }
        if (changed) message('Some quantities changed. Check those totals again before applying.');
        dialog.querySelector('.st-cards').scrollTop=draft.scroll||0;
        if (bulk) {
            const count=dialog.querySelectorAll('[data-problem]').length;
            const remaining=rows.filter(unresolved).length;
            dialog.querySelector('.st-next span').dataset.issues=count?count+' recipe '+(count===1?'issue':'issues'):
                remaining?'Check shopping totals':'Review complete';
            dialog.querySelector('[data-edit=next]').hidden=!count;
            reviewTools(s);
        }
    }
    function remaining(s) {
        return s.rows.filter(r=>unresolved(r) && !s.draft.proposals[r.id] && !s.draft.choices[r.id]);
    }
    function reviewTools(s) {
        if (s.mode!=='bulk' || s.units || session!==s) return;
        const deep=dialog.querySelector('[data-edit=deep]');
        const count=remaining(s).length;
        deep.hidden=!s.deep && !count;
        deep.disabled=s.busy && !s.deep;
        deep.textContent=s.deep?'Stop AI review':'Deep AI review ('+count+')';
        dialog.querySelector('[data-deep-hint]').hidden=deep.hidden || s.deep;
        const proposals=s.rows.filter(r=>unresolved(r) && s.draft.proposals[r.id]);
        const available=proposals.filter(r=>!s.draft.choices[r.id]).length;
        const accepted=proposals.some(r=>s.draft.choices[r.id]?.choice==='accept');
        const options=dialog.querySelector('[data-bulk-options]');
        options.hidden=(!available && !accepted) || s.busy;
        const selectAll=options.querySelector('[data-edit=select-suggestions]');
        selectAll.hidden=!available;
        selectAll.textContent='Select suggestions ('+available+')';
        options.querySelector('[data-edit=deselect]').hidden=!accepted;
        const chosen=dialog.querySelectorAll(selected).length;
        const summary=dialog.querySelector('.st-next span');
        summary.textContent=chosen?chosen+' selected':summary.dataset.issues;
    }
    function selectSuggestions(s,accept) {
        for (const el of dialog.querySelectorAll('section[data-edit-id]')) {
            if (!el.querySelector('[data-edit=accept]')) continue;
            if (accept && !el.dataset.choice) select(el,'accept',false);
            if (!accept && el.dataset.choice==='accept') {
                delete el.dataset.choice;
                el.querySelector('[data-edit=accept]').setAttribute('aria-pressed','false');
                selection(el);
            }
        }
        dialog.querySelector('[type=submit]').disabled=!dialog.querySelector(selected);
        remember();
        reviewTools(s);
    }
    async function api(payload,signal) {
        const token=await window.shoppingQuantityToken();
        const response=await fetch('/api/shopping/estimates?'+new URLSearchParams({viewer_user_id:viewer}),{
            method:'POST',cache:'no-store',signal,headers:{'Content-Type':'application/json','X-CSRF-Token':token},
            body:JSON.stringify(payload)
        });
        const data=await response.json();
        if ([401,403].includes(response.status)) window.shoppingReview.reset();
        if (!response.ok || !data.ok || data.viewer!==viewer || data.list!==payload.list)
            throw Object.assign(Error(data.error||'Refresh your shopping list.'),{id:data.quantity_id,code:response.status});
        return data;
    }
    function freshRows(s,rows) {
        const incoming=new Map(rows.map(r=>[r.quantity_id,reviewRow(r)]));
        const ids=s.mode==='bulk'?[...new Set([...(s.draft.order||[]),...rows.filter(r=>unresolved(r)).map(r=>r.quantity_id)])]:[s.item];
        return ids.map(id=>incoming.get(id)).filter(Boolean);
    }
    async function reload(s,saved=false,review=null) {
        const serial=++s.serial;
        try {
            const data=await (review || api({action:'review',list:s.list},AbortSignal.timeout(30000)));
            if (data.failure) throw data.failure;
            const {rows}=data;
            if (s!==session || serial!==s.serial || s.units) return;
            if (s.rows.length) remember();
            const next=freshRows(s,rows);
            if (s.mode!=='bulk' && !next.length) return close();
            s.restoring=false;
            s.refreshSaved=null;
            mount(s,next);
            if (saved) {
                update(s.list,rows);
                if (saved.meal_plan) {
                    status('Ingredient saved. Saved meal amounts stay unchanged. Update the meal and add it to this list again.');
                    const link=document.createElement('a');
                    link.href=document.querySelector('#notificationBell').dataset.home+'#mealPlannerPage';
                    link.textContent='Open Meal Planner';
                    dialog.querySelector('[role=status]').append(' ',link);
                } else status('Ingredient saved. Shopping quantities refreshed.');
                if (saved.warnings?.length) message('Ingredient saved. '+saved.warnings.join(' '),'refresh');
            }
            if (s.draft.cursor) mark(s.draft.cursor,saved && !saved.meal_plan?'Saved':'');
            remember();
            return true;
        } catch (error) {
            if (s===session && serial===s.serial) {
                s.refreshSaved=saved;
                message((saved?'Ingredient saved. Shopping refresh failed. ':'')+error.message,'refresh');
            }
        }
    }
    function suggestionStatus(s) {
        const pending=s.rows.filter(unresolved);
        const count=pending.filter(r=>s.draft.proposals[r.id]).length;
        return count?count+' suggested · '+(pending.length-count)+' without suggestions':
            'No reliable suggestions. Set any totals you know.';
    }
    async function deepReview(s) {
        if (s.deep) return s.controller.abort();
        if (s.busy || s.saving || s.restoring) return;
        remember();
        const queue=remaining(s);
        if (!queue.length) return;
        const controller=s.controller=new AbortController();
        const current=()=>session===s && !s.units && s.controller===controller;
        s.deep=s.busy=true;
        message('');
        dialog.querySelector('[type=submit]').disabled=true;
        reviewTools(s);
        let checked=0;
        try {
            while (checked<queue.length) {
                status('AI review · '+checked+' of '+queue.length+' checked');
                const batch=queue.slice(checked,checked+deepBatchSize);
                const versions=Object.fromEntries(batch.map(r=>[r.id,r.version]));
                const timer=setTimeout(()=>controller.abort('timeout'),60000);
                let data;
                try {
                    data=await api({action:'deep_suggest',list:s.list,versions},controller.signal);
                } finally {clearTimeout(timer);}
                if (!current()) return;
                remember();
                for (const row of batch) {
                    const proposal=data.proposals?.[row.id];
                    const el=sectionFor(row.id);
                    // Don't overwrite a manual choice, a skip, or a recipe correction
                    // made while the provider was working on this batch.
                    if (!proposal || !el || el.dataset.choice ||
                        !s.rows.some(r=>r.id===row.id && r.version===row.version)) continue;
                    s.draft.proposals[row.id]=draftProposal(proposal,row);
                    el.querySelector('.st-offer').outerHTML=offer(proposal.primary);
                    el.querySelector('input').value=proposal.primary.entry;
                    selection(el);
                }
                s.draft.suggested=true;
                persist();
                if (data.warning) {
                    message(data.warning);
                    break;
                }
                checked+=batch.length;
            }
            status(suggestionStatus(s));
        } catch(error) {
            if (!current()) return;
            status(suggestionStatus(s));
            if (controller.signal.aborted) {
                message(controller.signal.reason==='timeout'?'AI review timed out. Retry the remaining items.':
                    'Review stopped. Completed suggestions are still available.');
            } else message(error.message,error.code===409 && 'refresh');
        } finally {
            if (s.controller===controller) s.deep=s.busy=false;
            if (current()) {
                dialog.querySelector('[type=submit]').disabled=!dialog.querySelector(selected);
                reviewTools(s);
            }
        }
    }
    async function request(s,action,changes) {
        if (s.busy || s.saving) return;
        const apply=action==='apply';
        s.busy=true;
        s.saving=apply;
        reviewTools(s);
        const cards=dialog.querySelector('.st-cards');
        const submit=dialog.querySelector('[type=submit]');
        const controls=dialog.querySelectorAll('header button,footer button');
        status(apply?'Saving quantities…':'Checking quantities…');
        message('');
        cards.inert=apply;
        submit.disabled=true;
        if (apply) controls.forEach(b=>b.disabled=true);
        s.controller=new AbortController();
        const timer=setTimeout(()=>s.controller.abort(),60000);
        try {
            const versions=Object.fromEntries(s.rows.filter(unresolved).map(r=>[r.id,r.version]));
            const data=await api({action:apply?'apply':'suggest',list:s.list,...(apply?{changes}:{versions})},s.controller.signal);
            if (session!==s || s.units) return;
            if (apply) {
                s.saving=false;
                update(s.list,data.rows);
                if (s.mode!=='bulk') return close();
                const byId=new Map(data.rows.map(r=>[r.quantity_id,r]));
                remember();
                const rows=s.rows.map(r=>{
                    if (!byId.has(r.id)) return r;
                    delete s.draft.choices[r.id];
                    delete s.draft.proposals[r.id];
                    return freshRows(s,[byId.get(r.id)])[0]||r;
                });
                mount(s,rows);
                status('Shopping totals saved. Recipes unchanged.');
                remember();
                return;
            }
            remember();
            for (const row of s.rows) {
                const proposal=data.proposals?.[row.id];
                if (proposal && s.draft.choices[row.id]?.choice!=='accept')
                    s.draft.proposals[row.id]=draftProposal(proposal,row);
            }
            s.draft.suggested=true;
            const count=Object.keys(s.draft.proposals).length;
            if (count) {
                mount(s,s.rows);
                if (s.draft.target && document.querySelector('.st-correction')) mark(s.draft.target,'Editing');
            }
            status(suggestionStatus(s));
            message(data.warning,!!data.warning);
            remember();
        } catch(error) {
            if (session!==s || s.units) return;
            status('');
            message(error.message,error.code===409?'refresh':!apply);
            const invalid=sectionFor(error.id);
            if (invalid) {
                cards.inert=false;
                reveal(invalid);
                const input=invalid.querySelector('input:enabled');
                if (input) {
                    input.setAttribute('aria-invalid','true');
                    input.focus();
                }
            }
        } finally {
            clearTimeout(timer);
            if (session===s) {
                s.busy=s.saving=false;
                cards.inert=false;
                controls.forEach(b=>b.disabled=false);
                submit.disabled=!dialog.querySelector(selected);
                reviewTools(s);
            }
        }
    }
    function mark(target,label) {
        dialog.querySelectorAll('[data-editing]').forEach(node=>node.removeAttribute('data-editing'));
        const link=sectionFor(target.id)?.querySelector(`[data-source="${target.source}"]`);
        if (link && label) {
            link.closest('.st-contribution').dataset.editing=label;
            if (label==='Saved') {
                const known=link.closest('ul');
                if (known.hidden) {
                    // Pin only the corrected recipe. Keep the other known
                    // recipes collapsed even for very large shopping lists.
                    const more=known.previousElementSibling;
                    const recent=document.createElement('ul');
                    recent.setAttribute('aria-label','Just saved');
                    recent.append(link.closest('.st-origin'));
                    more.before(recent);
                    const rest=known.childElementCount;
                    if (rest) {
                        const noun=known.querySelector('.st-contribution:not(:has(a))')?'source':'recipe';
                        more.querySelector('.st-brief').textContent='Show '+rest+' other known '+noun+(rest===1?'':'s');
                    } else more.hidden=true;
                }
                if (link.getClientRects().length) link.scrollIntoView({block:'nearest'});
            }
        }
    }
    function resume() {
        if (!session) return false;
        if (dialog.hidden) window.shoppingWorkspace.review(true);
        dialog.querySelector('[data-edit=back], [data-unit-back]')?.focus();
        return true;
    }
    async function openUnits(s) {
        if (s.saving || s.units) return;
        if (s.mode==='bulk') remember();
        s.units=true;
        s.selection=null;
        ++s.serial;
        s.controller?.abort();
        persist();
        dialog.innerHTML='<form><header><div class="st-navigation">'+trigger('back','← Shopping list')+
            trigger('close','×','aria-label="Close panel"')+'</div><h2 id="st-title">Fix missing units</h2>'+
            '<div role="alert" hidden></div></header></form>';
        try {
            const {reviewUnits}=await import('./shopping-unit-review.js');
            if (session!==s) return;
            const saved=cache.lists[listKey(s.list)];
            reviewUnits({
                dialog, esc, api, list:s.list, saved, persist,
                estimates:s.mode==='bulk', busy:value=>{s.saving=value;},
                async refresh() {
                    const {rows}=await api({action:'review',list:s.list},AbortSignal.timeout(30000));
                    if (session===s) update(s.list,rows);
                },
                back() {
                    if (s.mode!=='bulk') return close();
                    s.units=false;
                    mount(s,s.rows);
                    dialog.querySelector('[data-edit=units]').focus();
                    reload(s);
                }
            });
        } catch (error) {
            message('Could not load the unit review. Reopen the panel to retry.');
        }
    }
    function start(list,mode,rows,opener,restoring=false) {
        const origin=opener?.closest('#shopCart')?'cart':opener?.closest('dialog')?'plan':'page';
        const fresh={proposals:{},choices:{},edits:{},origin};
        const stored=cache.lists[listKey(list)]??=fresh;
        const draft=mode==='bulk'?stored:{...fresh,choices:{},edits:stored.edits};
        if (!restoring) {
            draft.origin=origin;
            draft.cartScroll=opener?.closest('.shop-scroll')?.scrollTop||0;
        }
        cache.active={list,mode,item:rows[0]?.id||cache.active?.item};
        if (mode!=='bulk') {
            if (restoring) Object.assign(draft,cache.single,{edits:stored.edits});
            cache.single=draft;
        }
        const s=session={list,mode,rows,draft,opener,origin:draft.origin,serial:0,item:cache.active.item,restoring};
        opener?.closest('dialog[open]')?.close();
        window.shoppingWorkspace.review(true);
        if (mode==='units') return openUnits(s);
        if (document.body.dataset.recipeEditUrl) {
            // Prepare code and the unit menu while the shopper chooses a
            // source. Only a click can fetch the selected recipe or edit it.
            s.editModule=import('./recipe-preview-edit.js').catch(() => null);
            s.correctionModule=import('./shopping-ingredient.js').catch(() => null);
            if (!recipeIngredientUnitRegistry().units.some(unit=>unit.recipe_count!=null))
                refreshRecipeIngredientUnitRegistry();
        }
        mount(s,rows);
        if (restoring) {
            status('Restoring quantities…');
            reload(s).then(ok=>{
                if (ok && session===s && draft.target && draft.target.url===document.body.dataset.recipeEditUrl)
                    openSource(s,draft.target);
            });
        } else {
            remember();
            dialog.querySelector(mode==='edit'?'input':'[data-edit=back]')?.focus({preventScroll:true});
            if (mode==='bulk' && !draft.suggested) request(s,'suggest');
        }
    }
    window.shoppingReview={
        resume,
        reconcile(list,rows) {
            // Header-only refreshes lack contributions. A complete cart
            // projection can revalidate the pinned queue without an AI call.
            const s=session;
            if (!s || s.units || s.busy || s.saving || s.restoring || s.refreshSaved || s.list!==list || s.mode!=='bulk') return;
            const next=freshRows(s,rows.filter(row=>row.quantity_id && row.primary));
            if (s.rows.length===next.length && next.every((row,i)=>row.id===s.rows[i].id &&
                String(row.master_ids)===String(s.rows[i].master_ids) &&
                JSON.stringify(row.recipe_images)===JSON.stringify(s.rows[i].recipe_images) &&
                row.version===s.rows[i].version && (row.version || row.primary.display===s.rows[i].primary.display))) return;
            remember();
            mount(s,next);
            const target=s.draft.target;
            if (target && document.querySelector('.st-correction')) {
                if (next.some(row=>row.id===target.id && row.version===target.version)) mark(target,'Editing');
                else message('This quantity changed. Reopen the recipe entry to check your draft.');
            }
            remember();
        },
        restore() {
            if (!session && cache.active) start(cache.active.list,cache.active.mode,[],null,true);
        },
        reset() {
            stop();
            cache={viewer,lists:{}};
            sessionStorage.removeItem(key);
            sessionStorage.removeItem('shopping-disclosures:'+viewer);
            window.shoppingWorkspace.review(false);
            document.querySelector('.st-correction')?.remove();
        }
    };
    document.addEventListener('submit',event=>{
        if (event.target.matches('[data-firebase-sign-out-form]')) window.shoppingReview.reset();
    },true);
    document.addEventListener('click',event=>{
        if (event.target.closest('[href*="/logout"],[data-sign-out]')) window.shoppingReview.reset();
        const opener=event.target.closest('[data-st-list] [data-estimate]');
        if (!opener) return;
        if (session) return resume();
        const root=opener.closest('[data-st-list]');
        const mode=opener.dataset.estimate;
        if (mode==='units') return start(root.dataset.stList,mode,[],opener);
        const rows=mode==='bulk'?rowsOf(root).filter(unresolved):[read(opener.closest('.st-group').querySelector('[data-quantity-info]'))];
        if (rows.length) start(root.dataset.stList,mode,rows,opener);
    });
    window.addEventListener('pagehide',remember);
    window.addEventListener('pageshow',event=>{
        if (!event.persisted) return;
        if (session) window.shoppingWorkspace.review(false);
        stop();
        cache=readCache();
        window.shoppingReview.restore();
    });
    dialog.addEventListener('click',event=>{
        event.stopPropagation();
        const issue = event.target.closest('.st-issue,.st-fix-issue');
        if (issue) {
            const section = issue.closest('section');
            const source = issue.closest('.st-contribution')?.querySelector('[data-source]');
            const flagged = section.querySelectorAll('[data-source][data-problem]');
            reveal(section);
            remember();
            if (source) jump(source);
            else if (flagged.length===1) jump(flagged[0]);
            else section.querySelector('.st-body [data-source],.st-options button')?.focus();
            return;
        }
        const link=event.target.closest('[data-source]');
        if (link) {
            event.preventDefault();
            jump(link);
            return;
        }
        const toggle=event.target.closest('.st-disclosure,[data-more]');
        if (toggle) {
            const open=toggle.getAttribute('aria-expanded')!=='true';
            if (toggle.hasAttribute('data-more')) disclosure(toggle,open);
            else reveal(toggle.closest('section'),open);
            remember();
            return;
        }
        const button=event.target.closest('[data-edit]');
        if (!button || !session) return;
        const action=button.dataset.edit;
        if (action==='back'||action==='cancel'||action==='close') close(action!=='close',action==='cancel');
        else if (action==='units') openUnits(session);
        else if (action==='deep') deepReview(session);
        else if (action==='select-suggestions'||action==='deselect') selectSuggestions(session,action==='select-suggestions');
        else if (action==='retry') request(session,'retry');
        else if (action==='refresh') reload(session,session.refreshSaved);
        else if (action==='next') {
            const links=[...dialog.querySelectorAll('[data-source]')];
            const cursor=session.draft.cursor;
            const index=links.findIndex(l=>l.closest('section').dataset.editId===cursor?.id && +l.dataset.source===cursor.source);
            const next=links.slice(index+1).concat(links.slice(0,index+1)).find(l=>l.hasAttribute('data-problem'));
            if (next) jump(next);
        } else {
            select(button.closest('section'),action);
            remember();
            reviewTools(session);
        }
    });
    dialog.addEventListener('input',event=>{
        if (session?.units) return;
        event.target.removeAttribute('aria-invalid');
        selection(event.target.closest('section'));
        remember();
    });
    dialog.addEventListener('submit',event=>{
        event.preventDefault();
        if (!session || session.units || session.busy || session.saving) return;
        const invalid=dialog.querySelector('input:invalid');
        if (invalid) {
            reveal(invalid.closest('section'));
            invalid.reportValidity();
            return;
        }
        const changes=[];
        for (const section of dialog.querySelectorAll('[data-choice]')) {
            const choice=section.dataset.choice;
            if (choice==='skip') continue;
            const id=section.dataset.editId;
            const change={id,version:session.rows.find(r=>r.id===id).version,kind:choice};
            if (choice==='adjust') {change.kind='manual';change.entry=section.querySelector('input').value;}
            else if (choice==='accept') change.proposal=session.draft.proposals[id].token;
            changes.push(change);
        }
        if (changes.length) request(session,'apply',changes);
    });
})();

