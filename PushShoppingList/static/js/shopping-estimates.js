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
    const recheckable = r => r.primary.status==='accepted' && (['partial','review'].includes(r.calculated?.status) ||
        r.calculated?.method==='ingredient_weight' || r.calculated?.recheck_purchase===true);
    const reviewRank = row => unresolved(row)?0:recheckable(row)?1:2;
    const deepBatchSize = 12;
    // The server signs approvals for 30 minutes. Leave a little time for transit.
    const draftProposal = (proposal,row) => ({...proposal,version:row.version,expires:Date.now()+1790000});
    const selected = '[data-choice=accept],[data-choice=adjust],[data-choice=clear],[data-choice=combine],[data-choice=separate]';
    // Review every contribution, including unopened pages and pending rows.
    const reviewRow = r => ({
        name:r.display_name || r.name,hint:r.review_hint,combined:r.combined_quantity,master_ids:r.master_ids,recipe_images:r.recipe_images,id:r.quantity_id,
        version:r.quantity_version,group:r.quantity_group,shoppingItem:r.shopping_item_id || r.quantity_id,
        primary:r.primary,calculated:r.calculated,totals:r.totals,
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
            draft.choices[id]={choice:el.dataset.choice,value:el.querySelector('[data-unit-amount]')?.value,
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
            draft.choices={};draft.proposals={};draft.reasons={};draft.checks={};delete draft.audit;draft.entire=false;draft.scope='all';draft.lines={};draft.suggested=false;
        }
        delete draft.target;
        delete cache.active;
        persist();
        stop();
        window.shoppingWorkspace.review(false,back && (origin==='cart'||!opener?.isConnected),draft.cartScroll);
        if (back && origin==='plan' && opener?.isConnected) {
            const plan=opener.closest('dialog');
            if (draft.refreshPlan) {
                delete draft.refreshPlan;
                window.MealPlanShopping.openList(list);
            } else if (plan && !plan.open) plan.showModal();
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
            const title=link ? sourceLink({...source,label:label+entry}).replace('<a ',`<a title="Edit original recipe" aria-label="${esc(label+entry)}" data-source="${index}" ${problem?'data-problem':''} `) : esc(label);
            return `<div data-line="${index}" class="st-contribution${problem?' st-attention':''}">
                <div>${icon(problem?'alert':'good')}${title}</div>
                <small>${esc(source.quantity||source.requirement||'')}${problem && (source.quantity||source.requirement)?' · ':''}${problem && link?
                    `<button type="button" class="st-fix-issue" aria-label="Fix ${esc(problem)} for ${esc(label)}">${esc(problem)}</button>`:esc(problem||'')}</small>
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
    const buckets={all:'All items',high:'High confidence',medium:'Medium confidence',low:'Low confidence',
        combine:'Review combined totals',cleanup:'Clean up labels',manual:'Needs manual review',pending:'Not yet reviewed'};
    function bucket(row,draft) {
        const proposal=draft.proposals[row.id];
        if(proposal) return proposal.primary.confidence || 'low';
        const kind=draft.reasons[row.id]?.kind || row.hint?.kind;
        if (kind==='cleanup'||kind==='combine') return kind;
        if (kind==='count' && !draft.reasons[row.id]) return 'pending';
        return kind?'manual':'pending';
    }
    function matchesReview(row,draft) {
        return !draft.scope || draft.scope==='all' || bucket(row,draft)===draft.scope;
    }
    function cleanupOptions(row) {
        if (!row.hint?.can_replace) return '';
        const alternatives=(row.hint.alternatives||[]).map(n=>trigger('alternative',n)).join('');
        return `<div class="st-cleanup"><div class="st-options">${alternatives}</div>
            <label>Correct ingredient name<input data-replacement maxlength="100" placeholder="Ingredient name" autocomplete="off"></label>
            ${trigger('rename','Save name on this list')}</div>`;
    }
    function showReason(section,row,draft) {
        const note=section.querySelector('.st-review-reason');
        const label=section.querySelector('.st-selection');
        const reason=draft.reasons[row.id] || row.hint;
        note.hidden=!reason || !!draft.proposals[row.id] || (!unresolved(row) && !draft.reasons[row.id]);
        if (note.hidden) { note.textContent=''; return; }
        const title={cleanup:'Clean up label',count:'Likely count',combine:'Review combined total',
            separate:'Check product forms',rejected:'Conversion rejected',omitted:'No AI answer',
            duplicate:'Conflicting answers',interrupted:'Review interrupted',quick:'Quick review',skipped:'AI skipped'}[reason.kind] || 'Manual review';
        note.textContent=title+' · '+reason.reason;
        if (!section.dataset.choice && !draft.lines[row.id]) {
            label.hidden=false;
            label.textContent=title+(reason.kind==='combine'?' · '+row.combined:reason.kind==='count'?' · '+row.hint.display:'');
        }
    }
    function captureReason(s,row,reason) {
        if (!reason || s.draft.proposals[row.id] || s.draft.lines[row.id] || s.draft.choices[row.id]) return;
        s.draft.reasons[row.id]={...reason, version:row.version};
        const section=sectionFor(row.id);
        if(section) showReason(section,row,s.draft);
    }
    function scopeOptions(s) {
        const select=dialog.querySelector('[data-review-scope]');
        const counts={all:0};
        for (const row of s.rows.filter(unresolved)) {
            const key=bucket(row,s.draft);
            counts.all++;
            counts[key]=(counts[key]||0)+1;
        }
        if (!counts[s.draft.scope]) s.draft.scope='all';
        select.innerHTML=Object.entries(buckets).filter(([k])=>counts[k]).map(([k,label])=>
            `<option value="${k}">${label} (${counts[k]})</option>`).join('');
        select.value=s.draft.scope;
        select.hidden=s.draft.filter==='resolved'||(!s.draft.suggested && Object.keys(counts).length<=2);
        select.disabled=s.busy;
    }
    function confidenceDetail(value) {
        if (value.confidence_reason) return value.confidence_reason;
        if (value.unlinked) return 'An amount has no linked recipe to verify it against.';
        if (value.confidence==='low') return 'An amount or assumption needs your confirmation.';
        if (value.method==='package') return 'Every package has a labeled size in compatible units.';
        if (value.method==='produce') return 'Produce sizes vary. The whole count includes a shopping allowance.';
        if (value.method==='rice') return 'The dry quantity depends on recipe directions or cooked yield.';
        if (value.method==='ai') return 'This estimate depends on AI assumptions about missing amounts or conversions.';
        return '';
    }
    function confidenceLabel(level, subject) {
        return esc((buckets[level]||buckets.low).replace(' confidence', ' '+subject+' confidence'));
    }
    function yieldDetails(value) {
        if (!value.sizes?.length) return '';
        return `<details class="st-yields"><summary>Compare onion sizes</summary>
            <table><thead><tr><th>Size</th><th>Cups per onion</th><th>Buy</th></tr></thead>
            <tbody>${value.sizes.map(row=>`<tr><th scope="row">${esc(row.size)}</th><td>${esc(row.cups)}</td><td>${esc(row.count)}</td></tr>`).join('')}</tbody></table>
            <p>These ranges assume raw chopped onions. Size labels vary by store.</p></details>`;
    }
    function confidenceHeader(value) {
        const level = value.confidence || 'low';
        const methods = {package:'Package size',count:'Inferred count',interpretation:'Recipe wording',
            recipe:'Recipe calculation',rice:'Dry rice estimate',produce:'Whole produce estimate',purchase:'Shopping estimate'};
        const requirement = value.requirement?
            `<div class="st-requirement">Recipe needs <b>${esc(value.requirement)}</b></div>`:'';
        if (!value.recipe_confidence) {
            return `<div class="st-confidence" data-level="${esc(level)}">${esc(buckets[level])} · ${esc(methods[value.method]||'AI estimate')}</div>${requirement}`;
        }
        return `<div class="st-recipe-confidence" data-level="${esc(value.recipe_confidence)}">${confidenceLabel(value.recipe_confidence,'recipe')}</div>
            ${requirement}
            <p>${esc(value.recipe_reason)}</p>
            <div class="st-confidence" data-level="${esc(level)}">${confidenceLabel(level,'purchase')}</div>`;
    }
    function offer(value) {
        return `<div class="st-offer">
            ${value?`${confidenceHeader(value)}
            <div class="st-product" ${value.unlinked?'data-unlinked':''}>Suggested total <b>${esc(value.display)}</b></div>
            ${value.purchase?`<div class="st-purchase">If buying sticks <b>${esc(value.purchase)}</b></div>`:''}
            <p>${esc(value.explanation)}</p>
            ${confidenceDetail(value)?`<p class="st-confidence-detail"><strong>${value.yield_range?esc(value.yield_range)+'.':'Why '+esc(value.confidence)+' confidence?'}</strong> ${esc(confidenceDetail(value))}</p>`:''}
            ${value.weight_tip?`<p class="st-weight-tip">${esc(value.weight_tip)}</p>`:''}
            ${yieldDetails(value)}
            ${references(value)}`:''}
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
        const warning = unresolved(row) && (flagged.length>0 || row.missingDemand || primary.status==='partial');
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
                    ${icon(warning?'alert':'info')}<span>${mode==='bulk' && !unresolved(row)?(recheckable(row)?'Saved · ':'')+esc(primary.display):sourceSummary(row,flagged)}</span></button>
                <span class="st-result" hidden></span><span class="st-selection" hidden></span>
            </div>
            <div class="st-body" id="${id}" ${index===0?'':'hidden'}>
            ${mode==='bulk'?'<p class="st-list-scope">Changes here apply to this list only.</p>':''}
            ${mode==='bulk'?'<div class="st-verdict" hidden></div><p class="st-review-reason" hidden></p>'+cleanupOptions(row):''}
            ${window.IngredientLinks?.markup(row.name,row,'link') || ''}
            ${breakdownList(row,groups,id)}
            ${mode==='bulk' && !row.totals.length?'':basis(row,groups)}
            ${mode==='bulk'?`<div class="st-save-lines st-options" hidden>
                ${trigger('save-lines','Save changes')}${trigger('discard-lines','Reset')}</div>
                ${row.combination && !flagged.length && !row.missingDemand?`<div class="st-combine st-options">
                    ${row.combined?trigger('combine','Combine · '+row.combined,'aria-pressed="false"'):''}
                    ${trigger('separate','Keep separate','aria-pressed="false"')}</div>`:''}
                ${offer(null)}`:''}
            ${mode==='bulk' && recheckable(row)?
                `<details class="st-saved"><summary>Saved estimate · ${esc(primary.display)} · ${esc(buckets[primary.confidence]||'Previously accepted')}</summary>
                 <p>${esc(primary.explanation)}</p>${references(primary)}</details>`:
                (saved || primary.method==='ingredient_weight')?`<p>${esc(primary.explanation)}</p>${references(primary)}`:''}
            <label class="st-total-input" hidden>Total to buy
                <input type="text" data-unit-picker data-unit-amount autocomplete="off" maxlength="60" placeholder="e.g. 2 each or 1 1/2 cups"
                    value="${esc(entry)}" aria-label="${esc(row.name)} total to buy" disabled>
            </label>
            ${mode==='bulk'?`<div class="st-removal">
                ${trigger('remove','Remove from list')}
                <div hidden>Remove ${esc(row.name)} from this list? Saved recipes stay unchanged.
                    <div class="st-options">${trigger('confirm-remove','Remove item')}${trigger('cancel-remove','Cancel')}</div>
                </div></div>`:''}</div></section>`;
    }
    // Defer field creation until the shopper opens the row.
    function measure(source) {
        const raw=(source.requirement || source.quantity || '').trim();
        const parts=raw.match(/^(\d+\s+\d+\/\d+|\d+\/\d+|\d*\s*[¼½¾⅐-⅞]|\d*\.\d+|\d+)\s*([^\d/+–-]*)$/u);
        const amount=parts?.[1]?.trim() || '';
        const portion=source.ingredient?.match(/\b(clove|slice)s?$/i)?.[1];
        const implicit=amount && !issue(source) ? portion || 'each' : '';
        const unit=parts?.[2] || implicit || (!/[\d+]/.test(raw) && source.note==='Amount unspecified'?raw:'');
        return {amount,unit};
    }
    function lineFields(section,row) {
        if (session?.mode!=='bulk' || !row || section.dataset.ready) return;
        section.dataset.ready='1';
        const pending=session.draft.lines[row.id]?.values || {};
        const units=new Set(row.sources.filter(src=>!issue(src)).map(src=>measure(src).unit).filter(Boolean));
        const hint=units.size===1?[...units][0]:'';
        for(const el of section.querySelectorAll('[data-line]')) {
            const index=Number(el.dataset.line);
            const source=row.sources[index], label=sourceName(source) || row.name;
            const {amount,unit}=measure(source);
            const suggestion=!unit && issue(source) ? row.hint?.unit || source.suggested_unit || hint : '';
            el.insertAdjacentHTML('beforeend',`<div class="st-fields">
                <label>Qty<input data-qty maxlength="29" autocomplete="off" aria-label="Quantity for ${esc(label)}"
                    placeholder="Qty" value="${esc(amount)}"></label>
                <label>Unit<input data-line-unit data-unit-picker maxlength="30" autocomplete="off"
                    aria-label="Unit for ${esc(label)}" placeholder="Choose unit" value="${esc(unit)}"></label>
                ${row.sources.length>1?trigger('exclude','×',`aria-label="Exclude ${esc(label)} from this shopping total" title="Exclude from this list"`):''}
            </div>
            ${suggestion?trigger('hint','Use '+suggestion,`data-unit="${esc(suggestion)}"`):''}
            <div class="st-excluded" hidden>Excluded from this total ${trigger('restore-line','Undo')}</div>`);
            const current=pending[index];
            if (current) {
                el.querySelector('[data-qty]').value=current.amount;
                el.querySelector('[data-line-unit]').value=current.unit;
            }
            showLine(el,current?.exclude || false);
        }
        lineState(section,row);
    }
    function showLine(el,excluded) {
        el.querySelector('.st-fields').hidden=excluded;
        el.querySelector('.st-excluded').hidden=!excluded;
        const hint=el.querySelector('[data-edit=hint]');
        if (hint) hint.hidden=excluded || !!el.querySelector('[data-line-unit]').value.trim();
    }
    function lineState(section,row) {
        const values={};
        for(const el of section.querySelectorAll('[data-line]')) {
            const qty=el.querySelector('[data-qty]'), field=el.querySelector('[data-line-unit]');
            const amount=qty.value.trim(), unit=field.value.trim(), exclude=el.querySelector('.st-fields').hidden;
            if (exclude || amount!==qty.defaultValue || unit!==field.defaultValue)
                values[el.dataset.line]={amount,unit,exclude};
        }
        const changed=Object.keys(values).length>0;
        if (changed) session.draft.lines[row.id]={values,version:row.version};
        else delete session.draft.lines[row.id];
        section.querySelector('.st-save-lines').hidden=!changed;
        section.querySelector('.st-offer').hidden=changed;
        section.querySelector('.st-combine')?.toggleAttribute('hidden',changed);
        if (changed && section.dataset.choice) {
            delete section.dataset.choice;
            section.querySelectorAll('.st-options [aria-pressed]').forEach(b=>b.setAttribute('aria-pressed','false'));
            section.querySelector('.st-total-input').hidden=true;
            section.querySelector('[data-unit-amount]').disabled=true;
            section.querySelector('[data-unit-amount]').required=false;
            selection(section);
        }
        const title=section.querySelector('.st-selection');
        if (changed) {
            title.hidden=false;
            title.textContent='Unsaved changes';
        } else selection(section);
    }
    function lineChanged(el) {
        const section=el.closest('section');
        showLine(el,el.querySelector('.st-fields').hidden);
        lineState(section,session.rows.find(r=>r.id===section.dataset.editId));
        remember();
        reviewTools(session);
    }
    function filterRows(s,filter,focus=false) {
        const need=s.rows.filter(unresolved).length;
        s.draft.filter=filter || (need || s.restoring?'needs':'resolved');
        const needs=s.draft.filter==='needs';
        scopeOptions(s);
        const cards=dialog.querySelector('.st-cards');
        const sections=cards.querySelectorAll('[data-edit-id]');
        const open=s.draft.open;
        let active;
        sections.forEach((el,i)=>{
            el.hidden=unresolved(s.rows[i])!==needs || (needs && !matchesReview(s.rows[i],s.draft));
            if (!el.hidden && el.dataset.editId===open) active=el;
            if ((el.hidden || focus && el.dataset.editId!==open) && el.querySelector('.st-disclosure').getAttribute('aria-expanded')==='true')
                disclosure(el.querySelector('.st-disclosure'),false);
        });
        for(const b of dialog.querySelectorAll('[data-filter]')) {
            const pending=b.dataset.filter==='needs';
            b.setAttribute('aria-pressed',String(pending===needs));
            b.textContent=(pending?'Needs attention':'Resolved')+' ('+(pending?need:s.rows.length-need)+')';
        }
        const first=cards.querySelector('section:not([hidden])');
        const empty=cards.querySelector('.st-empty');
        empty.hidden=!!first;
        empty.textContent=needs?'All quantities reviewed.':'No resolved quantities yet.';
        const target=active || (focus || open!=='' ? first : null);
        if (target) {
            const toggle=target.querySelector('.st-disclosure');
            disclosure(toggle,true);
            if (focus) {
                toggle.focus({preventScroll:true});
                scrollCard(target,true);
            }
        }
        if (focus && !target) cards.scrollTop=0;
        dialog.querySelector('[data-edit=next]').hidden=!needs || !need;
        const shown=cards.querySelectorAll('section:not([hidden])[data-edit-id]').length;
        dialog.querySelector('.st-next span').dataset.issues=!needs?'Resolved':!need?'Review complete':
            shown===need?need+' to review':shown+' of '+need+' shown';
    }
    function advance(s,id,position) {
        const pos=position ?? s.rows.findIndex(row=>row.id===id);
        const ordered=s.rows.slice(pos+1).concat(s.rows.slice(0,pos+1));
        const visible=ordered.filter(row=>unresolved(row) && matchesReview(row,s.draft));
        const next=visible.find(row=>!s.draft.choices[row.id]) || visible[0];
        s.draft.open=next?.id || '';
        filterRows(s,'needs',true);
        remember();
        reviewTools(s);
    }
    async function saveLines(section,remove=false,replacement) {
        const s=session, id=section.dataset.editId;
        if (!s || s.saving || s.restoring) return;
        if (s.busy) return message(s.deep?'Stop AI review before saving these changes.':'Wait for suggestions to finish, then save changes.');
        const row=s.rows.find(r=>r.id===id);
        const edits=[];
        if (!remove && replacement===undefined) {
            for (const [key,value] of Object.entries(s.draft.lines[id]?.values || {})) {
                const {amount,unit,exclude}=value;
                if (!exclude && (!amount || !unit)) {
                    const el=section.querySelector('[data-line="'+key+'"]');
                    if (el.closest('ul').hidden) disclosure(section.querySelector('[data-more]'),true);
                    const input=el.querySelector(amount?'[data-line-unit]':'[data-qty]');
                    input.setAttribute('aria-invalid','true');
                    input.focus();
                    return message('Enter a quantity and a unit. Use each for a count.');
                }
                edits.push({index:Number(key),exclude,entry:amount+' '+unit});
            }
            if (edits.length===row.sources.length && edits.every(e=>e.exclude))
                return message('To exclude every contribution, choose Remove from list.');
            if (!edits.length) return;
        }
        remember();
        s.saving=true;
        ++s.serial;
        const form=dialog.querySelector('form');
        form.inert=true;
        message('');
        status(remove?'Removing item…':'Saving changes…');
        try {
            const saved=await api({action:'review_sources',list:s.list,id,version:row.version,remove,edits,replacement},AbortSignal.timeout(60000));
            if (session!==s) return;
            delete s.draft.lines[id];
            delete s.draft.choices[id];
            delete s.draft.proposals[id];
            delete s.draft.reasons[id];
            delete section.dataset.choice;
            persist();
            const position=s.rows.indexOf(row);
            // Show Undo after reloading so it cannot race the initial refresh.
            s.draft.refreshPlan ||= s.origin==='plan';
            const ok=await reload(s);
            window.shoppingWorkspace.selectionSaved(saved);
            if (!ok || session!==s) {
                if (session===s) message('Changes saved. Refresh the list to see updated quantities.','refresh');
                return;
            }
            const changed=s.rows.find(r=>r.id===id);
            if (s.draft.filter==='needs') {
                if (changed && unresolved(changed)) {
                    s.draft.open=id;
                    filterRows(s,'needs',true);
                } else advance(s,id,changed?position:position-1);
            } else {
                filterRows(s,'resolved',true);
            }
            status(replacement?'Name corrected on this list.':remove?'Item removed from this list.':changed?'Saved · '+(changed.primary.status==='review'?changed.totals.join(' + ')||'Check amounts':changed.primary.display):'Shopping list updated.');
            remember();
        } catch(error) {
            if (session===s) {
                status('');
                message(error.message,error.code===409?'refresh':false);
            }
        } finally {
            s.saving=false;
            form.inert=false;
        }
    }
    function disclosure(button, open) {
        if (open && button.matches('.st-disclosure') && session?.mode==='bulk') {
            const section=button.closest('section');
            lineFields(section,session.rows.find(r=>r.id===section.dataset.editId));
        }
        button.setAttribute('aria-expanded',String(open));
        document.getElementById(button.getAttribute('aria-controls')).hidden = !open;
    }
    function scrollCard(section, align=false) {
        // Keep the drawer and shopping page in place, even for a tall card.
        const cards=section.parentElement;
        const box=section.getBoundingClientRect(), view=cards.getBoundingClientRect();
        if (align || box.top<view.top || box.bottom>view.bottom) {
            cards.scrollTop+=Math.floor(box.top-view.top);
        }
    }
    function reveal(section, open=true) {
        const previous = dialog.querySelector('.st-disclosure[aria-expanded=true]');
        if (previous) disclosure(previous,false);
        const button = section.querySelector('.st-disclosure');
        disclosure(button,open);
        scrollCard(section);
    }
    function selection(section) {
        const label = section.querySelector('.st-selection');
        const choice = section.dataset.choice;
        const amount = choice==='adjust' ? section.querySelector('[data-unit-amount]').value.trim() :
            section.querySelector('.st-product b')?.textContent;
        const level=section.querySelector('.st-confidence')?.dataset.level;
        label.dataset.level=choice?'':level||'';
        const suggested = section.querySelector('.st-recipe-confidence') && level?
            buckets[level].replace(' confidence',' purchase confidence'):level==='low'?'Rough estimate · Low confidence':level?'Suggested · '+buckets[level]:'Suggested';
        if (!choice && !amount && session?.mode==='bulk' && !section.querySelector('.st-review-reason').hidden) {
            showReason(section,session.rows.find(r=>r.id===section.dataset.editId),session.draft);
            return;
        }
        label.hidden = !choice && !amount;
        label.textContent = choice==='combine'?'Combine amounts':choice==='separate'?'Keep separate':!choice ? suggested+' · '+amount : choice==='skip' ? 'Skipped' :
            amount ? 'Selected · '+amount : 'Enter a total';
    }
    function select(section, action, focus=true) {
        section.dataset.choice = action;
        section.querySelectorAll('[aria-pressed]').forEach(button=>{
            button.setAttribute('aria-pressed',String(button.dataset.edit===action));
        });
        const label = section.querySelector('.st-total-input');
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
                button.hidden = !rowsOf(root).length;
                button.querySelector('span').textContent = window.ShoppingTotals.reviewLabel(count);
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
    function renderPanel(rows,mode,checks) {
        const clear=mode==='clear', bulk=mode==='bulk';
        const sparkle=document.querySelector('#shopIcons')?.content.querySelector('[data-icon=sparkles]')?.innerHTML || '';
        const cards=clear && rows.length ? `<section data-edit-id="${esc(rows[0].id)}" data-choice="clear">
            ${esc(rows[0].name)} · ${esc(rows[0].primary.display)}</section>` :
            rows.map((row,i)=>card(row,i,mode)).join('');
        dialog.innerHTML=`<form novalidate>
          <header>
            <div class="st-navigation">${trigger('back','← Shopping list')}${trigger('close','×','aria-label="Close panel"')}</div>
            <div class="st-title-row"><h2 id="st-title">${bulk?sparkle+'Review quantities':clear?'Clear shopping total?':'Set shopping quantity'}</h2>
                ${bulk?trigger('units','Fix missing units'):''}</div>
            ${bulk?`<div class="shop-count-summary"></div>
                <div class="st-filters" role="group" aria-label="Review status">
                <button type="button" data-filter="needs">Needs attention</button>
                <button type="button" data-filter="resolved">Resolved</button></div>
                <select data-review-scope aria-label="Filter review results" hidden></select>
                <label class="st-entire"><input type="checkbox" data-entire> <span>Review entire shopping list</span></label>
                <div class="st-options st-review-actions">${trigger('quick','Quick review')}${trigger('deep','Deep AI review')}</div>
                <p data-deep-hint></p>
                <details class="st-usage" hidden><summary></summary><div></div></details>
                ${trigger('flag','Next discrepancy','hidden')}${trigger('yield','Check yield','hidden')}${trigger('another','New review','hidden')}
                <div class="st-interpret" hidden>${trigger('suggest','AI suggestions','title="Interpret missing ingredient units and quantities with AI"')}<span>Interpret missing units with AI</span></div>
                <div class="st-options" data-bulk-options hidden>${trigger('select-suggestions','Select suggestions')}
                ${trigger('deselect','Deselect estimates')}</div>`:''}
            ${clear?'<p>Restore the calculated amount for this item.</p>':''}
            <div role="status"></div><div role="alert" hidden></div>
          </header>
          <div class="st-cards">${bulk?window.ShoppingTotals.recipeChecks?.(checks)||'':''}${cards}<p class="st-empty" hidden></p></div>
          <footer>
            ${bulk?`<div class="st-next"><span></span>${trigger('next','Next issue →')}</div>`:''}
            ${trigger('cancel','Cancel')}<button type="submit" ${clear?'':'disabled'}>${bulk?'Apply selected':clear?'Clear total':'Save total'}</button>
          </footer></form>`;
    }
    function mount(s, rows) {
        const {draft,mode}=s;
        draft.lines??={};
        draft.reasons??={};
        draft.checks??={};
        const changedChecks=Object.entries(draft.checks).some(([id,c])=>!rows.some(r=>r.id===id && r.version===c.version));
        if (changedChecks) {
            draft.checks={};
            delete draft.audit;
        }
        for (const [id,p] of Object.entries(draft.proposals)) {
            if (!p.primary?.confidence || p.expires<=Date.now()) {
                delete draft.proposals[id];
                if (draft.choices[id]?.choice==='accept') delete draft.choices[id];
                draft.suggested=false;
            }
        }
        const clear=mode==='clear', bulk=mode==='bulk';
        const previous=s.rows;
        s.rows=rows;
        // A correction usually changes one group. Keep the other recipe links,
        // disclosures, input controls and the panel scroll container mounted.
        const reuse=bulk && !changedChecks && previous!==rows && rows.length && previous.length===rows.length &&
            rows.every((row,i)=>row.id===previous[i].id) &&
            dialog.querySelectorAll('section[data-edit-id]').length===rows.length;
        if (reuse) {
            dialog.querySelector('[data-edit=retry]')?.remove();
            message('');
            status('');
        } else renderPanel(rows,mode,s.checks);
        if (clear) return;
        if (bulk) {
            const items=new Set(rows.map(row=>row.shoppingItem || row.id)).size;
            dialog.querySelector('.shop-count-summary').textContent=s.restoring?'':
                window.ShoppingTotals.countSummary(rows.length,items);
        }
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
            if (draft.reasons[row.id]?.version!==row.version) delete draft.reasons[row.id];
            const pending=draft.lines[row.id];
            if (pending && pending.version!==row.version) {
                delete draft.lines[row.id];
                changed=true;
            }
            const old=draft.choices?.[row.id];
            const proposal=draft.proposals[row.id];
            if (proposal && (row.version!==proposal.version || proposal.expires<=Date.now())) delete draft.proposals[row.id];
            if (pending?.version===row.version) {
                const title=el.querySelector('.st-selection');
                title.textContent='Unsaved changes';
                title.hidden=false;
            }
            if (bulk) {
                showReason(el,row,draft);
                drawCheck(s,row,el);
            }
            if (bulk && draft.proposals[row.id]) {
                el.querySelector('.st-offer').outerHTML=offer(proposal.primary);
                if (proposal.primary.entry) el.querySelector('[data-unit-amount]').value=proposal.primary.entry;
                if (!draft.lines[row.id]) selection(el);
            }
            if (!bulk && row.version) select(el,'adjust',false);
            if (old && row.version && old.version===row.version && (old.choice!=='accept'||draft.proposals[row.id])) {
                el.querySelector('[data-unit-amount]').value=old.value||'';
                select(el, old.choice,false);
            } else if (old && row.version) {
                changed=true;
                if (old.choice==='adjust') el.querySelector('[data-unit-amount]').value=old.value;
            }
            const toggle=el.querySelector('.st-disclosure');
            disclosure(toggle, restoreOpen?row.id===draft.open:i===0);
            const more=el.querySelector('[data-more]');
            if (more && draft.expanded?.includes(row.id)) disclosure(more,true);
            if (bulk && more && !recheckable(row) && !draft.expanded && !row.sources.some(issue) && row.sources.length<=6)
                disclosure(more,true);
        });
        if (reuse) dialog.querySelector('button[type=submit]').disabled=!dialog.querySelector(selected);
        if (!bulk && rows.length && !rows[0].version) {
            dialog.querySelector('button[type=submit]').hidden=true;
            dialog.querySelector('#st-title').textContent='Shopping quantity';
        }
        if (bulk && !draft.audit && draft.suggested && rows.some(unresolved) && !rows.some(r=>draft.proposals[r.id]||draft.reasons[r.id]) && draft.filter!=='resolved') {
            dialog.querySelector('[role=status]').insertAdjacentHTML('afterend',trigger('retry','Retry suggestions'));
        }
        if (changed) message('Some quantities changed. Check those totals again before applying.');
        dialog.querySelector('.st-cards').scrollTop=draft.scroll||0;
        if (bulk) {
            filterRows(s,draft.filter);
            reviewTools(s);
        }
    }
    const auditLabels={verified:'AI-verified',estimated:'AI-estimated',calculated:'Calculated',
        manual:'Manual total',local_review:'Needs review',difference:'Quantity discrepancy',unsure:'Needs confirmation',
        rounding:'Rounding only',purchase:'Purchase estimate',conversion:'Check yield',standalone:'Standalone purchase'};
    function purchaseRows(s) {
        return s.rows.filter(r=>!r.group || r.group[0]===r.id);
    }
    function reviewQueue(s,paid) {
        const d=s.draft;
        const list=d.entire?purchaseRows(s):s.rows.filter(r=>
            (d.filter==='resolved'?recheckable(r):unresolved(r)) && !d.choices[r.id] && !d.lines[r.id]);
        return list.filter(r=>{
            const result=d.checks?.[r.id];
            if (d.newReview) return true;
            if (!d.entire && !result && d.proposals[r.id]) return false;
            return !result || (paid && !result.paid) || (d.entire && (!d.audit?.entire || result.run!==d.audit?.id));
        });
    }
    function drawCheck(s,row,el) {
        const check=s.draft.checks?.[row.id];
        const tag=el.querySelector('.st-result');
        const detail=el.querySelector('.st-verdict');
        if (!tag) return;
        tag.hidden=detail.hidden=!check;
        if (!check) return;
        tag.dataset.kind=check.kind;
        const confidence=check.confidence?' · '+check.confidence+' confidence':'';
        tag.textContent=auditLabels[check.kind]+confidence+(check.combined?' · combined':'');
        const line=check.combined?'Combined '+check.combined+' · '+check.target+' — ':'';
        detail.textContent=line+check.reason+(row.primary.status==='manual'?' Manual total protected.':'');
        if (check.shared) {
            const shared=document.createElement('p');
            shared.textContent=check.shared;
            detail.append(shared);
        }
        if (check.model?.conflict) {
            const warning=document.createElement('p');
            warning.textContent=check.model.conflict;
            detail.append(warning);
        }
        if (check.model && check.reason!==check.model.reason) {
            const raw=document.createElement('details');
            const summary=document.createElement('summary');
            const label={verified:'match',difference:'difference',unsure:'unsure'}[check.model.kind];
            summary.textContent=(check.model.conflict?'Unverified AI response':'Original AI response')+' · '+label;
            raw.append(summary,document.createTextNode(check.model.reason));
            detail.append(raw);
        }
    }
    function flags(s,kind='difference') {
        return s.rows.filter(r=>{
            const check=s.draft.checks?.[r.id];
            return check?.run===s.draft.audit?.id && check?.kind===kind && check.members[0]===r.id;
        });
    }
    function drawReceipt(s) {
        const a=s.draft.audit;
        const receipt=dialog.querySelector('.st-usage');
        const next=dialog.querySelector('[data-edit=flag]');
        const yields=dialog.querySelector('[data-edit=yield]');
        next.hidden=yields.hidden=true;
        receipt.hidden=!a;
        if (!a) return;
        const counts={};
        for (const [id,r] of Object.entries(s.draft.checks)) {
            if (r.run===a.id && r.members[0]===id) counts[r.kind]=(counts[r.kind]||0)+1;
        }
        const done=Object.values(counts).reduce((n,x)=>n+x,0);
        const title=(a.paid?'Deep AI':'Quick')+' · '+done+' of '+a.total+' checked';
        const issues=counts.difference||0;
        receipt.querySelector('summary').textContent=title+' · '+issues+' discrepanc'+(issues===1?'y':'ies');
        if (counts.conversion) {
            receipt.querySelector('summary').textContent+=' · '+counts.conversion+' to confirm';
            yields.hidden=!!s.busy;
            yields.textContent='Check yield ('+counts.conversion+')';
        }
        const details=receipt.querySelector('div');
        const cost=a.cost===null?'Price unavailable':'$'+a.cost.toFixed(4);
        const labels=Object.entries(counts).map(([k,n])=>n+' '+auditLabels[k].toLowerCase()).join(' · ');
        const usage=a.requests===a.records?a.tokens.toLocaleString()+' tokens · '+cost:
            a.tokens.toLocaleString()+' recorded tokens · usage incomplete';
        details.textContent=[labels,a.sent+' sent to AI · '+a.requests+' API request'+(a.requests===1?'':'s'),
            a.paid?usage:'Free · 0 tokens',a.models.join(', '),a.interrupted?'A batch was interrupted. Usage may be incomplete.':'',
            'Saved totals unchanged.'].filter(Boolean).join('\n');
        next.hidden=!issues || !!s.busy;
        next.textContent='Next discrepancy ('+issues+')';
    }
    function nextFlag(s,kind) {
        const found=flags(s,kind);
        if (!found.length) return;
        remember();
        const row=found[(found.findIndex(r=>r.id===s.draft.open)+1)%found.length];
        s.draft.open=row.id;
        s.draft.scope='all';
        filterRows(s,unresolved(row)?'needs':'resolved',true);
        reviewTools(s);
        remember();
    }
    function mergeUsage(a,u) {
        if (!u) return;
        for (const k of ['sent','requests','tokens','records']) a[k]+=u[k];
        a.cost=a.cost===null || u.cost===null?null:a.cost+u.cost;
        a.models=[...new Set([...a.models,...u.models])];
    }
    function bulkEligible(draft,id) {
        const p=draft.proposals[id];
        return p && (p.primary.confidence!=='low' || draft.scope==='low');
    }
    function reviewTools(s) {
        if (s.mode!=='bulk' || s.units || session!==s) return;
        const deep=dialog.querySelector('[data-edit=deep]');
        const quick=dialog.querySelector('[data-edit=quick]');
        const all=dialog.querySelector('[data-entire]');
        const recheck=s.draft.filter==='resolved';
        const entire=s.draft.entire===true;
        const groups=purchaseRows(s);
        all.checked=entire;
        all.disabled=s.busy || !groups.length;
        // Review batches can check two recipe forms independently for one purchase.
        all.nextElementSibling.textContent='Review entire shopping list';
        const count=reviewQueue(s,true).length;
        const free=reviewQueue(s,false).length;
        const suggest=dialog.querySelector('[data-edit=suggest]');
        suggest.parentElement.hidden=entire || s.deep || s.draft.suggested || recheck || !count;
        suggest.disabled=s.busy;
        deep.hidden=!!s.quick || (!s.deep && !count);
        deep.disabled=s.busy && !s.deep;
        const checks=entire && groups.length!==s.rows.length ? (count===1?' check':' checks') : '';
        deep.textContent=s.deep?'Stop AI review':'Deep AI review ('+count+checks+')';
        quick.hidden=!!s.deep || (!s.quick && !free) || (s.busy && !s.quick);
        quick.disabled=s.busy && !s.quick;
        quick.textContent=s.quick?'Stop quick review':'Quick review';
        dialog.querySelector('[data-edit=another]').hidden=s.busy || !s.draft.audit || !deep.hidden || !quick.hidden ||
            (!entire && !s.rows.some(recheck?recheckable:unresolved));
        const hint=dialog.querySelector('[data-deep-hint]');
        const scope=entire?'Checks exact and manual totals by ingredient. Extra amounts are combined.':recheck?'Recheck accepted estimates only.':'Review unresolved amounts.';
        hint.textContent=scope+' Quick is free. Deep uses AI allowance. Nothing saves automatically.';
        hint.hidden=!!s.deep || !!s.quick || (deep.hidden && quick.hidden);
        drawReceipt(s);
        dialog.querySelector('[data-review-scope]').disabled=s.busy;
        const proposals=s.rows.filter(r=>unresolved(r) && s.draft.proposals[r.id] && matchesReview(r,s.draft));
        const available=proposals.filter(r=>bulkEligible(s.draft,r.id) && !s.draft.choices[r.id] && !s.draft.lines[r.id]).length;
        const accepted=proposals.some(r=>s.draft.choices[r.id]?.choice==='accept');
        const options=dialog.querySelector('[data-bulk-options]');
        options.hidden=(!available && !accepted) || s.busy || s.draft.filter==='resolved';
        const selectAll=options.querySelector('[data-edit=select-suggestions]');
        selectAll.hidden=!available;
        selectAll.textContent=(s.draft.scope==='low'?'Select low confidence':s.draft.scope==='all' &&
            proposals.some(r=>!bulkEligible(s.draft,r.id))?'Select high & medium':'Select suggestions')+' ('+available+')';
        options.querySelector('[data-edit=deselect]').hidden=!accepted;
        const chosen=[...dialog.querySelectorAll(selected)].filter(el=>!el.hidden).length;
        dialog.querySelector('[type=submit]').disabled=s.busy || !chosen;
        const summary=dialog.querySelector('.st-next span');
        summary.textContent=chosen?chosen+' selected':summary.dataset.issues;
        dialog.querySelector('[data-edit=next]').textContent=chosen?'Next →':'Next issue →';
    }
    function selectSuggestions(s,accept) {
        for (const el of dialog.querySelectorAll('section[data-edit-id]')) {
            if (el.hidden || !el.querySelector('[data-edit=accept]') || (accept && !bulkEligible(s.draft,el.dataset.editId))) continue;
            if (accept && !el.dataset.choice && !s.draft.lines[el.dataset.editId]) select(el,'accept',false);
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
        let response,data;
        try {
            const token=await window.shoppingQuantityToken();
            response=await fetch('/api/shopping/estimates?'+new URLSearchParams({viewer_user_id:viewer}),{
                method:'POST',cache:'no-store',signal,headers:{'Content-Type':'application/json','X-CSRF-Token':token},
                body:JSON.stringify(payload)
            });
            data=await response.json();
        } catch(error) {
            // A DOMException has a numeric code too. Keep transport failures
            // distinct from HTTP responses, even if the body was interrupted.
            if (signal?.aborted || error.name==='TimeoutError' || error.name==='AbortError')
                throw Object.assign(Error('Shopping request timed out. Check the list and try again.'),{timedOut:true});
            if (error instanceof TypeError || error.name==='NetworkError')
                throw Object.assign(Error('Could not reach your shopping list. Check your connection and try again.'),{network:true});
            if (!response) throw error;
            data={error:'Could not read the shopping response. Try again.'};
        }
        if (payload.action==='review_sources') data.marker=response.headers.get('X-Edit-History');
        if ([401,403].includes(response.status)) window.shoppingReview.reset();
        if (!response.ok || !data.ok || data.viewer!==viewer || data.list!==payload.list)
            throw Object.assign(Error(data.error||'Refresh your shopping list.'),{id:data.quantity_id,code:response.status});
        return data;
    }
    function freshRows(s,rows) {
        const incoming=new Map(rows.map(r=>[r.quantity_id,reviewRow(r)]));
        const ids=s.mode==='bulk'?[...new Set([...(s.draft.order||[]),...rows.map(r=>r.quantity_id)])]:[s.item];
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
    async function runReview(s,paid,requested=null) {
        if (s.deep || s.quick) return s.controller.abort();
        if (s.busy || s.saving || s.restoring) return;
        remember();
        const d=s.draft;
        const entire=!!d.entire && !requested;
        const recheck=!entire && !requested && d.filter==='resolved';
        const queue=reviewQueue(s,paid).filter(r=>!requested || requested.has(r.id));
        if (!queue.length) return;
        const byId=new Map(s.rows.map(r=>[r.id,r]));
        const group=r=>entire && r.group?r.group:[r.id];
        const scope=entire?'entire':recheck?'resolved':'needs';
        const retry=!d.newReview && d.audit?.pending && d.audit.paid===paid && d.audit.scope===scope;
        if (!retry) d.audit={id:crypto.randomUUID?.() || String(Date.now()),paid,entire,scope,total:queue.length,
            sent:0,requests:0,records:0,tokens:0,cost:0,models:[],pending:true};
        d.newReview=false;
        const a=d.audit;
        const controller=s.controller=new AbortController();
        const current=()=>session===s && s.controller===controller && !s.units;
        s.deep=paid;
        s.quick=!paid;
        s.busy=true;
        d.scope='all';
        if (recheck) d.open=queue[0].id;
        filterRows(s,d.filter,recheck);
        message('');
        status('Checking saved quantities…');
        reviewTools(s);
        try {
            for (let index=0;index<queue.length;index+=deepBatchSize) {
                const batch=queue.slice(index,index+deepBatchSize);
                const versions=Object.fromEntries(batch.flatMap(group).map(id=>[id,byId.get(id)?.version]));
                const groups=entire?Object.fromEntries(batch.map(r=>[r.id,group(r)])):undefined;
                const timer=setTimeout(()=>controller.abort('timeout'),120000);
                let data;
                try {
                    data=await api({action:paid?'deep_suggest':'quick_review',verify:paid,entire,groups,
                        review_id:a.id,list:s.list,versions},controller.signal);
                } finally {clearTimeout(timer);}
                if (!current()) return;
                mergeUsage(a,data.usage);
                remember();
                for (const row of batch) {
                    const check=data.checks?.[row.id];
                    if (!check) continue;
                    for (const id of group(row)) {
                        const r=byId.get(id);
                        const el=sectionFor(id);
                        if (!el || !r || r.version!==versions[id]) continue;
                        d.checks[id]={...check,paid,run:a.id,version:r.version};
                        drawCheck(s,r,el);
                        // A flag is read-only. Never turn it into a selectable change.
                        if (el.dataset.choice || d.lines[id] || d.choices[id]) continue;
                        const proposal=data.proposals?.[id];
                        delete d.reasons[id];
                        delete d.proposals[id];
                        el.querySelector('.st-review-reason').hidden=true;
                        el.querySelector('.st-offer').outerHTML=offer(proposal?.primary);
                        if (proposal) {
                            d.proposals[id]=draftProposal(proposal,r);
                            el.querySelector('[data-unit-amount]').value=proposal.primary.entry||'';
                        } else if (data.reasons?.[id]) captureReason(s,r,data.reasons[id]);
                        selection(el);
                    }
                }
                if (!recheck && !entire) d.suggested=true;
                drawReceipt(s);
                persist();
                if (data.warning) {
                    message(data.warning);
                    break;
                }
                if (batch.some(r=>!data.checks?.[r.id])) throw Error('Incomplete review');
                if (index+batch.length>=queue.length) a.pending=false;
            }
            status(a.pending?'Review paused. Completed results kept.':entire || recheck?
                'Saved totals unchanged.':suggestionStatus(s));
        } catch(error) {
            if (!current()) return;
            a.interrupted=true;
            if (controller.signal.aborted) {
                message(controller.signal.reason==='timeout'?'Review timed out. Retry the remaining items.':
                    'Review stopped. Completed results are still available.');
            } else message(error.code?error.message:'Review interrupted. Retry the remaining items.',error.code===409 && 'refresh');
            status('');
        } finally {
            if (s.controller===controller) s.deep=s.quick=s.busy=false;
            if (current()) {
                filterRows(s,d.filter);
                reviewTools(s);
                remember();
                if (!a.pending && !requested) {
                    const receipt=dialog.querySelector('.st-usage');
                    receipt.open=true;
                    receipt.scrollIntoView({block:'nearest'});
                }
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
        status(apply?'Saving quantities…':'Checking recipe amounts, servings and directions…');
        let followup;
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
                advance(s,changes.at(-1).id);
                status('Shopping totals saved. Recipes unchanged.');
                remember();
                return;
            }
            remember();
            for (const row of s.rows) {
                const proposal=data.proposals?.[row.id];
                if (!proposal && !row.hint && !data.warning && unresolved(row)) captureReason(s,row,data.reasons?.[row.id]);
                if (proposal && !s.draft.lines[row.id] && !s.draft.choices[row.id])
                    s.draft.proposals[row.id]=draftProposal(proposal,row);
            }
            s.draft.suggested=true;
            const count=Object.keys(s.draft.proposals).length;
            if (count || !data.warning) {
                mount(s,s.rows);
                if (s.draft.target && document.querySelector('.st-correction')) mark(s.draft.target,'Editing');
            }
            status(suggestionStatus(s));
            message(data.warning,!!data.warning);
            if (!data.warning && data.followup?.length) followup=new Set(data.followup);
            remember();
        } catch(error) {
            if (session!==s || s.units) return;
            status('');
            let reason=error.message;
            if (!apply && error.timedOut) reason='AI suggestions timed out. You can still enter quantities.';
            if (!apply && error.network) reason='AI suggestions unavailable. You can still enter quantities.';
            message(reason,error.code===409?'refresh':!apply);
            const invalid=sectionFor(error.id);
            if (invalid) {
                cards.inert=false;
                if (invalid.hidden) {
                    s.draft.open=invalid.dataset.editId;
                    filterRows(s,s.draft.filter==='needs'?'resolved':'needs',true);
                }
                reveal(invalid);
                const input=invalid.querySelector('[data-unit-amount]:enabled');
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
        if (followup && session===s && !s.units) await runReview(s,true,followup);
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
            if (mode==='bulk') draft.filter=rows.some(unresolved)?'needs':'resolved';
            draft.cartScroll=opener?.closest('.shop-scroll')?.scrollTop||0;
        }
        cache.active={list,mode,item:rows[0]?.id||cache.active?.item};
        if (mode!=='bulk') {
            if (restoring) Object.assign(draft,cache.single,{edits:stored.edits});
            cache.single=draft;
        }
        const checks=opener?.closest('[data-st-list]')?.recipeChecks;
        const s=session={list,mode,rows,draft,opener,checks,origin:draft.origin,serial:0,item:cache.active.item,restoring};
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
            // Suggestions are explicitly requested. Manual entry needs no AI service.
        }
    }
    window.shoppingReview={
        resume,
        // Detailed view uses the same account, CSRF and revision checks as the correction queue.
        recipeRequest:(payload)=>api(payload,AbortSignal.timeout(45000)),
        reconcile(list,rows) {
            // Header-only refreshes lack contributions. A complete cart
            // projection can revalidate the pinned queue without an AI call.
            const s=session;
            if (!s || s.units || s.busy || s.saving || s.restoring || s.refreshSaved || s.list!==list || s.mode!=='bulk') return;
            const next=freshRows(s,rows.filter(row=>row.quantity_id && row.primary));
            if (s.rows.length===next.length && next.every((row,i)=>row.id===s.rows[i].id &&
                row.shoppingItem===s.rows[i].shoppingItem &&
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
    document.addEventListener('click',async event=>{
        if (event.target.closest('[href*="/logout"],[data-sign-out]')) window.shoppingReview.reset();
        const skip=event.target.closest('[data-st-list="current"] [data-skip-optional]');
        if (skip) {
            if (session) return resume();
            skip.disabled=true;
            try {
                const saved=await api({...JSON.parse(skip.dataset.skipOptional),list:'current',action:'review_sources'},
                    AbortSignal.timeout(60000));
                await window.shoppingWorkspace.selectionSaved(saved);
            } catch(error) {
                window.shoppingWorkspace.selectionMessage(error.message);
            } finally {
                skip.disabled=false;
            }
            return;
        }
        const opener=event.target.closest('[data-st-list] [data-estimate]');
        if (!opener) return;
        if (session) return resume();
        const root=opener.closest('[data-st-list]');
        const mode=opener.dataset.estimate;
        if (mode==='units') return start(root.dataset.stList,mode,[],opener);
        // A full-list page can contain purchase summaries in place of the
        // editable rows. Fetch the same ingredient list used by the dock.
        if (mode==='bulk' && root.shoppingRows?.some(r=>r.positions?.length))
            return start(root.dataset.stList,mode,[],opener,true);
        const rows=mode==='bulk'?rowsOf(root).sort((a,b)=>reviewRank(a)-reviewRank(b)):[read(opener.closest('.st-group').querySelector('[data-quantity-info]'))];
        if (rows.length) start(root.dataset.stList,mode,rows,opener);
    });
    window.addEventListener('shopping-selection-restored',()=>{
        if (session?.mode==='bulk' && !session.units && !session.saving) reload(session);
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
            if (session.mode==='bulk') {
                const target=issue.closest('[data-line]') || section.querySelector('.st-flagged [data-line]');
                const input=target?.querySelector('[data-qty]');
                if (input) (input.value?target.querySelector('[data-line-unit]'):input).focus();
                else section.querySelector('[data-more],.st-options button')?.focus();
            } else if (source) jump(source);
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
        const filter=event.target.closest('[data-filter]');
        if (filter) {
            remember();
            session.draft.open=undefined;
            filterRows(session,filter.dataset.filter,true);
            remember();
            reviewTools(session);
            return;
        }
        const button=event.target.closest('[data-edit]');
        if (!button || !session) return;
        const action=button.dataset.edit;
        const section=button.closest('section');
        const line=button.closest('[data-line]');
        if (action==='alternative') {
            const field=section.querySelector('[data-replacement]');
            field.value=button.textContent;
            field.focus();
            return;
        }
        if (action==='rename') return saveLines(section,false,section.querySelector('[data-replacement]').value.trim());
        if (action==='save-lines') return saveLines(section);
        if (action==='discard-lines') {
            for(const el of section.querySelectorAll('[data-line]')) {
                for(const field of el.querySelectorAll('input')) field.value=field.defaultValue;
                showLine(el,false);
            }
            message('');
            return lineChanged(section.querySelector('[data-line]'));
        }
        if (action==='exclude' || action==='restore-line' || action==='hint') {
            if (action==='hint') line.querySelector('[data-line-unit]').value=button.dataset.unit;
            showLine(line,action==='exclude');
            return lineChanged(line);
        }
        if (action==='remove'||action==='cancel-remove') {
            const box=button.closest('.st-removal');
            const asking=action==='remove';
            box.firstElementChild.hidden=asking;
            box.lastElementChild.hidden=!asking;
            box.querySelector(asking?'[data-edit=cancel-remove]':'[data-edit=remove]').focus();
            return;
        }
        if (action==='confirm-remove') return saveLines(section,true);
        if (action==='suggest') return request(session,'suggest');
        if (action==='back'||action==='cancel'||action==='close') close(action!=='close',action==='cancel');
        else if (action==='units') openUnits(session);
        else if (action==='deep' || action==='quick') runReview(session,action==='deep');
        else if (action==='flag') nextFlag(session);
        else if (action==='yield') nextFlag(session,'conversion');
        else if (action==='another') {
            session.draft.newReview=true;
            reviewTools(session);
            remember();
        }
        else if (action==='select-suggestions'||action==='deselect') selectSuggestions(session,action==='select-suggestions');
        else if (action==='retry') request(session,'retry');
        else if (action==='refresh') reload(session,session.refreshSaved);
        else if (action==='next') {
            if (!session.draft.target && !document.querySelector('.st-correction')) {
                return advance(session,session.draft.open);
            }
            const links=[...dialog.querySelectorAll('section:not([hidden]) [data-source]')];
            const cursor=session.draft.cursor;
            const index=links.findIndex(l=>l.closest('section').dataset.editId===cursor?.id && +l.dataset.source===cursor.source);
            const next=links.slice(index+1).concat(links.slice(0,index+1)).find(l=>l.hasAttribute('data-problem'));
            if (next) jump(next);
        } else {
            select(section,action);
            remember();
            if (action==='skip') return advance(session,section.dataset.editId);
            reviewTools(session);
        }
    });
    dialog.addEventListener('change',event=>{
        if (event.target.matches('[data-entire]') && session && !session.units) {
            session.draft.entire=event.target.checked;
            remember();
            reviewTools(session);
            return;
        }
        if (!event.target.matches('[data-review-scope]') || !session || session.units) return;
        remember();
        session.draft.scope=event.target.value;
        session.draft.open=undefined;
        filterRows(session,'needs',true);
        reviewTools(session);
        remember();
    });
    dialog.addEventListener('input',event=>{
        if (session?.units || event.target.matches('[data-entire],[data-review-scope],[data-replacement]')) return;
        event.target.removeAttribute('aria-invalid');
        const line=event.target.closest('[data-line]');
        if (line) return lineChanged(line);
        selection(event.target.closest('section'));
        remember();
    });
    dialog.addEventListener('submit',event=>{
        event.preventDefault();
        if (!session || session.units || session.busy || session.saving) return;
        if (document.activeElement.matches('[data-replacement]')) return;
        const editing=document.activeElement.closest('[data-line]');
        if (editing) return saveLines(editing.closest('section'));
        const invalid=dialog.querySelector('section:not([hidden]) [data-unit-amount]:invalid');
        if (invalid) {
            const section=invalid.closest('section');
            if (section.hidden) {
                session.draft.open=section.dataset.editId;
                filterRows(session,session.draft.filter==='needs'?'resolved':'needs',true);
                reviewTools(session);
            }
            reveal(section);
            invalid.reportValidity();
            return;
        }
        const changes=[];
        for (const section of dialog.querySelectorAll('section:not([hidden])[data-choice]')) {
            const choice=section.dataset.choice;
            if (choice==='skip') continue;
            const id=section.dataset.editId;
            const change={id,version:session.rows.find(r=>r.id===id).version,kind:choice};
            if (choice==='adjust') {change.kind='manual';change.entry=section.querySelector('[data-unit-amount]').value;}
            else if (choice==='accept') change.proposal=session.draft.proposals[id].token;
            changes.push(change);
        }
        if (changes.length) request(session,'apply',changes);
    });
})();

