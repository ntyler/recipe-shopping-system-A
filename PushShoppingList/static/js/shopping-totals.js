// Shared presentation only. Never write combined quantities to a source record.
(() => {
    'use strict';
    const viewer = document.querySelector('#notificationBell')?.dataset.viewer || '';
    const esc = value => String(value ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
    const key = list => 'shopping-totals:' + JSON.stringify([viewer,list]);
    const mode = list => sessionStorage.getItem(key(list)) === 'detailed' ? 'detailed' : 'combined';
    const exceptionKey = 'shopping-disclosures:'+viewer;
    const exceptions = new Map();
    try {
        for (const [list,values] of JSON.parse(sessionStorage.getItem(exceptionKey)||'[]'))
            exceptions.set(list,new Map(values));
    } catch { exceptions.clear(); }
    function remember() {
        try {sessionStorage.setItem(exceptionKey, JSON.stringify([...exceptions].map(([list, values])=>[list,[...values]])));}
        catch { /* Keep disclosures in memory if tab storage is full. */ }
    }

    const modeIcons = {
        combined: '<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
        detailed: '<path d="M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1"/>'
    };
    const toolsKey = list => key(list)+':tools';
    function purchaseGuidance(rows) {
        const guide=rows.find(row=>row.shopping_guidance)?.shopping_guidance;
        if (!guide) return '';
        const {rice,overlaps=[]}=guide;
        const total=rice ? '≈ '+rice.dry+' dry rice' : '';
        const review=overlaps.length ? overlaps.length+' possible overlap'+(overlaps.length===1?'':'s') : '';
        return `<details class="st-purchase-guide">
            <summary>${esc([total,review].filter(Boolean).join(' · '))}</summary>
            <div class="st-guide-content">
            ${rice?`<strong>Dry rice for the whole list</strong>
                <p>Use about ${esc(rice.dry)} dry in place of these ${rice.lines.length} amounts after pantry deductions.
                One cup dry makes about ${esc(rice.yield_ratio)} cups cooked. Unmarked rice is counted as dry.</p>
                <ul>${rice.lines.map(r=>`<li>${esc(r.name)} (${esc(r.basis)}) · ${esc(r.dry)} dry</li>`).join('')}</ul>
                ${references(rice)}`:''}
            ${overlaps.length?`<strong>Check extra servings</strong>
                <p>Each recipe is counted separately. If a side supplies another dish, review the servings before buying both.</p>
                <ul>${overlaps.map(r=>`<li><b>${esc(r.recipe)}</b> · ${esc(r.reason)}<br>${esc(r.dishes.join(', '))}</li>`).join('')}</ul>`:''}
            </div></details>`;
    }
    // Ingredient rows are editable separately even when they share a purchase.
    function countSummary(ingredients, items, packages=0) {
        const label = (n, noun) => n+' '+noun+(n===1?'':'s');
        const shopping = label(items,'shopping item');
        if (!Number.isInteger(ingredients)) return shopping;
        const source = label(ingredients,'ingredient')+(packages?' + '+label(packages,'package'):'');
        return source+(ingredients+packages>items?' combined into ':' · ')+shopping;
    }
    function reviewLabel(count) {
        return 'Review quantities · Needs attention ('+count+')';
    }
    function switcher(list, rows, drawer=false) {
        const count = rows.filter(row=>['partial','review'].includes(row.primary?.status)).length;
        // Combined rows point to editable ingredients without a quantity ID of their own.
        const reviewable = rows.some(row=>row.quantity_version || (row.positions?.length && row.primary));
        const sparkle = document.querySelector('#shopIcons')?.content.querySelector('[data-icon=sparkles]')?.innerHTML || '';
        const selected = mode(list);
        const buttons = ['Combined','Detailed'].map(label=>{
            const value = label.toLowerCase();
            const icon = `<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true">${modeIcons[value]}</svg>`;
            return `<button type="button" data-st-mode="${value}" aria-pressed="${selected===value}" ${drawer?'class="shop-control"':''}>${icon}${label}</button>`;
        }).join('');
        const pantry=window.PantryShopping?.filter(list,rows,drawer)||'';
        const filter=pantry && window.PantryShopping.activeFilterLabel(list);
        const modes=`<div class="st-switch" role="group" aria-label="Shopping quantities">${buttons}</div>`;
        const tools=`<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M3 7h3M11 7h10M3 17h10M18 17h3"/>
                <circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>
            </svg>List tools`;
        const hint=pantry?'Pantry &amp; quantities':'Quantity tools';
        const repairCount = rows.reduce((n,row)=>n+(row.sources || []).filter(unlinked).length,0);
        const quantities=`
            ${list==='current'?`<button type="button" class="st-fix-units" data-shop="repair-links">
                Repair missing recipe links${repairCount?' ('+repairCount+')':''}</button>`:''}
            <button type="button" class="st-estimate" data-estimate="bulk" aria-controls="shoppingReview" ${reviewable?'':'hidden'}>
            ${sparkle}<span>${reviewLabel(count)}</span></button>
            <button type="button" class="st-fix-units" data-estimate="units" aria-controls="shoppingReview">Fix missing units</button>`;
        if (drawer) return `<div class="st-actions">${modes}
            <details class="le-tools" ${sessionStorage.getItem('shop-tools:'+viewer)==='open'?'open':''}>
                <summary class="shop-control">${tools}
                    <small${filter?' class="shop-active-filter"':''}>${filter||hint}</small>
                </summary>
                ${pantry}${pantry?'<strong class="shop-quantity-label">Quantity tools</strong>':''}
                ${quantities}
            </details>${purchaseGuidance(rows)}</div>`;
        const open=sessionStorage.getItem(toolsKey(list))==='open';
        const panel='st-tools-'+esc(list);
        return `<div class="st-actions">${modes}
            <button type="button" data-st-tools aria-expanded="${open}" aria-controls="${panel}">
                ${tools}<small data-st-hint="${hint}"${filter?' class="shop-active-filter"':''}>${filter||hint}</small>
            </button>
            ${pantry?`<button type="button" data-pb="finish">
                <svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></svg>
                Finish shopping</button>`:''}
            <div class="st-tool-panel" id="${panel}" ${open?'':'hidden'}>${pantry}${quantities}</div>
            ${purchaseGuidance(rows)}
        </div>`;
    }
    document.addEventListener('click',event=>{
        const button=event.target.closest('[data-st-tools]');
        if (!button) return;
        const panel=document.getElementById(button.getAttribute('aria-controls'));
        panel.hidden=!panel.hidden;
        button.setAttribute('aria-expanded',String(!panel.hidden));
        sessionStorage.setItem(toolsKey(button.closest('[data-st-list]').dataset.stList),panel.hidden?'closed':'open');
    });
    document.addEventListener('toggle',e=>{
        if(e.target.matches?.('.le-tools')) sessionStorage.setItem('shop-tools:'+viewer,e.target.open?'open':'closed');
    },true);
    function references(primary) {
        const links = (primary?.references||[]).filter(ref=>ref.url.startsWith('https://')).map(ref=>
            `<a target="_blank" rel="noopener noreferrer" href="${esc(ref.url)}">${esc(ref.label)}</a>`);
        return links.length ? `<div class="st-references">Sources · ${links.join(' · ')}</div>` : '';
    }
    // Only link to the app's viewer-scoped preview. URLs are ingredient data.
    function recipeUrl(source) {
        if (!source.url || source.kind==='manual') return '';
        try {
            const url = new URL(source.url);
            if (url.host && !url.username && !url.password &&
                ['http:', 'https:', 'manual:', 'uploaded:'].includes(url.protocol)) return source.url;
        } catch { /* Unlinked sources still have a readable label. */ }
        return '';
    }
    function sourceLink(source, newTab=false) {
        const url = recipeUrl(source);
        const label = esc(source.label || 'Unknown source');
        if (!url) return label;
        const target = new URLSearchParams({viewer_user_id:viewer,url});
        const attrs = newTab ? ' target="_blank" rel="noopener noreferrer"' : '';
        return `<a href="/recipe/edit?${esc(target)}#recipe-preview"${attrs}>${label}</a>`;
    }
    function sourceNotes(source) {
        return [source.optional && 'Optional',source.addition?.notes,source.size,source.package_size,source.preparation,source.variant,
            source.purchase && 'Buy as '+source.purchase].filter(Boolean).join(' · ');
    }
    function previousRecipes(refs) {
        if (!refs?.length) return '';
        const unit = refs.some(ref=>ref.unit_error);
        const heading = unit ? 'Unit saved as an ingredient' : 'Earlier recipe version'+(refs.length>1?'s':'');
        const links = refs.map(ref=>{
            const original=ref.originals?.length ? ' · '+esc(ref.originals.join(', ')) : '';
            return `<span>${sourceLink(ref,true)}${original}</span>`;
        });
        return `<span class="st-previous"><b>${heading}</b>${links.join('')}<small>Old amounts excluded from totals.</small></span>`;
    }
    const unlinked = source => !source.url && !source.kind && !source.plan_ref && !source.addition &&
        (source.missing || source.label==='Unknown source');
    // A legacy list can still say "fresh lemon juice" after a recipe has
    // separated "fresh" from "lemon juice". Show the live entries by reference
    // only. They already contribute to the other row's shopping and pantry totals.
    function withRecipeReferences(rows) {
        const key = name => name.trim().toLowerCase().replace(/\s+/g,' ');
        const missing = new Map();
        for (const row of rows) {
            if (!row.calculated && row.sources?.length===1 && !row.sources[0].quantity && unlinked(row.sources[0]))
                missing.set(key(row.name),row);
        }
        if (!missing.size) return rows;
        const related = new Map();
        for (const row of rows) {
            if (!row.pantry?.key) continue;
            for (const source of row.sources || []) {
                if (!source.ingredient || !recipeUrl(source)) continue;
                const form = [source.size,source.preparation].filter(Boolean).join(' ');
                // An explicit purchase name can point to a second, stale line.
                // Require the same recipe in its history and reuse the live editor.
                const purchase = source.purchase && missing.get(key(source.purchase));
                const confirmed = purchase && purchase.sources[0].previous_recipes?.some(
                    ref=>!ref.unit_error && ref.url===source.url);
                const match = confirmed ? purchase : form && missing.get(key(form+' '+source.ingredient));
                if (!match) continue;
                if (!related.has(match)) related.set(match,[]);
                related.get(match).push(recipeEntry(row,source,row.sources.indexOf(source)));
            }
        }
        return rows.map(row=>related.has(row) ? {...row,recipeReferences:related.get(row)} : row);
    }
    function recipeEntry(row,source,index) {
        const target=source.url && source.kind!=='manual' && source.kind!=='recipe_extra' ?
            {id:row.quantity_id,version:row.quantity_version,source:index,origin:source.editor || null,
                ingredient:source.ingredient,snapshot:source.snapshot,...source.native_target} : null;
        return {source,name:row.display_name || row.name,key:row.pantry?.key,target};
    }
    function recipeControl(source, name, group, target) {
        // Treat a recipe identifier as data here. Only sourceLink builds a URL.
        const url = source.kind==='manual' ? '' : source.url;
        const label = source.label?.replace(/^Meal plan: /,'') || 'Recipe';
        const value = source.requirement || source.quantity || '';
        // Saved recipes store canonical units even after scaling. Keep that
        // unit for the editor while displaying a natural shopping amount.
        const shown=source.display_quantity || value;
        const measure=url && String(shown).match(/^(\d+(?:\.\d+)?) (.+)$/);
        const text=esc(measure && Number(measure[1])>1 && typeof recipeIngredientPluralUnit==='function'
            ? measure[1]+' '+recipeIngredientPluralUnit(measure[2],measure[1],{includePieces:true}) : shown);
        if (!group || (!url && !(source.kind==='meal_plan' && source.plan_ref))) return text;
        const action = `Edit quantity and unit of ${name} for ${label}`;
        return `<button type="button" class="st-recipe-amount" data-shop="source-quantity"
            data-ingredient="${esc(group)}" data-url="${esc(url)}" data-plan="${esc(source.plan_ref)}"
            ${target?`data-recipe-target="${esc(JSON.stringify(target))}"`:''}
            data-kind="${esc(source.kind)}" data-value="${esc(value)}" aria-label="${esc(action)}" title="${esc(action)}">
            ${text || 'Set qty'}<svg class="app-icon-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4.5-1L21 6.5 17.5 3 5 15.5z"/></svg>
        </button>`;
    }
    function breakdown(row, list, deferDetails=false) {
        // Native retail package labels already contain the purchased count.
        if (!row.primary && !row.totals?.length && !row.qualification && !row.sources?.length && !row.amount) {
            return {amount:'', details:window.PantryShopping?.caption(row.pantry)||''};
        }
        const id = JSON.stringify([row.section, row.name, row.ids || (row.positions && row.members)]);
        const open = exceptions.get(list)?.get(id) ?? (mode(list)==='detailed');
        // Older summaries have subtotals only. Don't promote the first one
        // to a complete shopping quantity when others are present.
        const totals = row.totals || [];
        const legacy = totals.length > 1 ? '' : (totals[0] || row.amount);
        const {display,status,explanation} = row.primary || {
            display:legacy || 'Set quantity',
            status:!legacy ? 'review' : row.qualification ? 'partial' : 'exact',
            explanation:row.qualification
        };
        const warning = '<span class="st-warning" aria-hidden="true">⚠</span>';
        const state = {partial:'Incomplete quantity', estimated:'Estimated quantity', accepted:'Accepted estimate',manual:'Manual total'}[status];
        const pantry=row.pantry;
        const related=row.recipeReferences;
        const matches=related && new Set(related.map(r=>r.source.url)).size;
        const missing=list==='current' && row.sources?.some(unlinked) && !related;
        const quantity=matches ? (matches===1?'1 recipe match':matches+' recipe matches') :
            pantry?.buy ? (pantry.amount==='0'?'Enough in pantry':'Buy '+pantry.buy)+', need '+pantry.need : display;
        const rice=row.primary?.rice_purchase;
        // Pantry returns a buy label even when nothing was deducted. Never
        // present the full dry equivalent as the remaining amount to buy.
        const fullRice=rice && (!pantry?.buy || (pantry.amount && pantry.amount===pantry.required));
        const optional=row.sources?.some(s=>s.optional);
        const hint=optional ? (row.sources.every(s=>s.optional)?'Optional':'Includes optional') :
            fullRice ? '≈ '+rice.dry+' dry' : '';
        const label = [row.display_name || row.name,state,quantity,rice && 'cooked',hint,'quantity details'].filter(Boolean).join(', ');
        const indicator=pantry?.amount==='0'?'✓ Enough':pantry?.buy;
        const shown=fullRice ? rice.cooked+' cooked' :
            rice && indicator && pantry.amount!=='0' ? indicator+' cooked' : indicator||display;
        const amounts = related ? `<span class="st-lines"><b>${quantity}</b></span>` :
            `${pantry?.buy && pantry.amount!=='0'?'<small class="pb-buy">Buy</small>':''}<span class="st-lines">${status==='review'?warning:''}<b>${esc(missing && status==='review'?'Review source':shown)}${hint?`<small class="st-buy-hint">${esc(hint)}</small>`:''}</b>${status==='partial'?warning:''}</span>`;
        const caption=related ? '' : window.PantryShopping?.caption(pantry)||'';
        if (!row.sources?.length && !totals.length && !explanation) return {amount:amounts, details:caption};
        const approved = status==='accepted' || status==='manual';
        const edit = !missing && !related && status==='review' && row.quantity_version;
        const converted = row.primary?.method==='ingredient_weight';
        const info = row.quantity_version && (approved || converted || ['partial','review'].includes(status)) ? esc(JSON.stringify({name:row.display_name || row.name,id:row.quantity_id,
            master_ids:row.master_ids,recipe_images:row.recipe_images,version:row.quantity_version,
            primary:row.primary,calculated:row.calculated,totals,combination:row.combination,hint:row.review_hint,combined:row.combined_quantity,
            missingDemand:row.missing_demand,sources:row.sources || []})) : '';
        const amount = `<span class="st-quantity" data-quantity-id="${esc(row.quantity_id)}" data-quantity-info="${info}">
            ${edit?`<button type="button" class="st-set" data-estimate="edit" aria-controls="shoppingReview" aria-label="Set quantity for ${esc(row.display_name || row.name)}">${amounts}</button>`:''}
            <button type="button" class="st-toggle" aria-expanded="${open}" data-st-id="${esc(id)}"
            aria-label="${esc(label)}">${edit?'':amounts}</button></span>`;
        // The combined cart already carries the complete source data for the
        // review. Build hidden links and controls only when first expanded.
        if (deferDetails && !open && info && row.primary && !related) {
            const stored=pantry?esc(JSON.stringify(pantry)):'';
            return {amount, details:caption+`<div class="st-sources" data-pending-details="${stored}" hidden></div>`};
        }
        const subtotals = totals.length > 1 || (approved && totals.length) ? `<div class="st-basis">${totals.map(esc).join(' + ')}</div>` : '';
        const tools = info ? `<div class="st-decision">
            ${approved?`<strong>${status==='manual'?'Manual total':'Accepted estimate'}</strong>`:''}
            <button type="button" data-estimate="edit" aria-controls="shoppingReview">${approved?'Edit':related?'Set separate quantity':'Set quantity'}</button>
            ${approved?'<button type="button" data-estimate="clear">Clear</button>':''}</div>` : '';
        const reason = missing && status==='review' ? '' : related ? `<div class="st-basis">Recipe amounts already counted under ${[...new Set(related.map(r=>esc(r.name)))].join(', ')}.</div>` :
            explanation ? `<div class="st-basis">${esc(explanation)}${references(row.primary)}</div>` : '';
        const calculated = approved && row.calculated?.method==='ingredient_weight' && row.calculated.display!==display
            ? `<div class="st-basis">Calculated total · <strong>${esc(row.calculated.display)}</strong><br>${esc(row.calculated.explanation)}${references(row.calculated)}</div>` : '';
        const hasManual = row.sources?.some(s=>s.addition);
        const total = hasManual && row.sources.length>1 && (status==='exact' || converted)
            ? `<div class="st-purchase-total"><strong>Total</strong><strong>${esc(display)}</strong></div>` : '';
        const section = row.quantity_id ? `<button type="button" class="ic-action" data-classify-item="${esc(row.quantity_id)}"
            data-classify-list="${esc(list)}">Store section</button>` : '';
        const entries = related || (row.sources||[]).map((source,i)=>recipeEntry(row,source,i));
        const earlier = related && previousRecipes(row.sources[0].previous_recipes);
        const historyReview = earlier ? `<div class="st-unlinked">${earlier}
            <button type="button" class="st-recipe-amount" data-shop="repair-links"
                data-group="${esc(row.pantry?.key)}" aria-label="Review source for ${esc(row.name)}">Review source</button></div>` : '';
        const riceNote=rice ? `<div class="st-basis">${esc(rice.explanation)}${references(rice)}</div>` : '';
        const actions = section+tools+riceNote;
        const details = caption+`<div class="st-sources" ${open?'':'hidden'}>${related?'':actions}${subtotals}${reason}${calculated}<ul>${entries.map(({source,name,key,target})=>{
            if (unlinked(source)) {
                const member=source.ingredient || name;
                const connect = list==='current' && key ?
                    `<button type="button" class="st-recipe-amount" data-shop="link-recipe" data-ingredient="${esc(key)}"
                        data-member="${esc(member)}" aria-label="Link ${esc(member)} to a recipe">Link recipe</button>` : '';
                const review = list==='current' ? `<button type="button" class="st-recipe-amount" data-shop="repair-links"
                    data-group="${esc(key)}" aria-label="Review source for ${esc(member)}">Review source</button>` : '';
                const detail=[row.sources.length>1?member:'',source.display_quantity || source.quantity].filter(Boolean).join(' · ');
                const history=previousRecipes(source.previous_recipes);
                return `<li class="st-unlinked"><span>${history || (review?'Unknown source':'No linked recipe')}${detail?'<small>'+esc(detail)+'</small>':''}${review}</span>
                    <span>${connect}</span></li>`;
            }
            const prefix = source.kind==='meal_plan' && !/^Meal plan\b/i.test(source.label) ? 'Meal plan · ' : '';
            const link = source.addition?.standalone ? 'Standalone item' : source.addition?.purchase_lines ? 'Purchase History' : source.addition?.restock_key ? 'Pantry restocking' : source.addition ? 'Manual addition' : prefix+sourceLink(source);
            const editAddition = source.addition?.source ?
                `<button type="button" class="st-edit-addition" data-shop="edit-addition" data-source="${esc(source.addition.source)}" data-list="${esc(list)}"
                aria-label="Edit manual addition of ${esc(source.quantity)} ${esc(row.display_name || row.name)}">Edit</button>` : '';
            const original = !related && source.ingredient && source.ingredient.toLowerCase()!==row.name.toLowerCase();
            const notes = sourceNotes(related ? {...source,size:'',preparation:''} : source);
            const sourceKey = source.addition?.source || source.plan_ref || source.url || '';
            const unlink = source.addition?.detached && key && list==='current' ?
                `<button type="button" class="st-unlink" data-shop="link-recipe" data-ingredient="${esc(key)}"
                    data-relink="${esc(source.addition.source)}" aria-label="Link ${esc(source.ingredient || name)} to a recipe">Link recipe</button>` :
                source.url && key && !source.addition && source.kind!=='manual' ?
                `<span class="st-recipe-actions" data-recipe-binding="${esc(JSON.stringify({ingredient:key,member:source.ingredient || name,
                        url:source.url,kind:source.kind || '',plan:source.plan_ref,editor:source.editor,
                        quantity:source.requirement || source.quantity}))}">
                <button type="button" class="st-unlink" data-shop="move-recipe-item"
                    aria-label="Move ${esc(source.ingredient || name)} from ${esc(source.label)} to another recipe">Move</button>
                <button type="button" class="st-unlink" data-shop="unlink-recipe"
                    aria-label="Unlink ${esc(source.ingredient || name)} from ${esc(source.label)}">Unlink</button></span>` : '';
            const skip = source.optional && !related && list==='current' && target?.id && target.version ?
                `<button type="button" class="st-recipe-amount" data-skip-optional="${esc(JSON.stringify({id:target.id,version:target.version,skip_optional:target.source}))}"
                    aria-label="Skip optional ${esc(source.ingredient)} from ${esc(source.label)} on this list">Skip on this list</button>` : '';
            return `<li data-pick-ref="${esc(sourceKey)}"><span>${link}${source.recovered?'<small>Recipe link restored</small>':''}${editAddition}${original?`<small>${esc(source.ingredient)}</small>`:''}${skip}${unlink}</span>
                <span>${recipeControl(source,name,key,target)}${notes?`<small>${esc(notes)}</small>`:''}${source.note?`<em>${esc(source.note)}</em>`:''}</span></li>`;
        }).join('')}</ul>${total}${historyReview}${related?`<div class="st-related-actions">${actions}</div>`:''}${window.PantryShopping?.details(related || missing ? {...pantry,reason:''} : pantry)||''}</div>`;
        return {amount, details};
    }
    function expand(button, open) {
        button.setAttribute('aria-expanded',String(open));
        const group = button.closest('.st-group');
        let details = group.querySelector('.st-sources');
        if (open && details.hasAttribute('data-pending-details')) {
            const row = JSON.parse(button.closest('[data-quantity-info]').dataset.quantityInfo);
            const list = button.closest('[data-st-list]').dataset.stList;
            if (details.dataset.pendingDetails) {
                row.pantry=JSON.parse(details.dataset.pendingDetails);
                group.querySelector('.pb-caption')?.remove();
            }
            details.outerHTML = breakdown({...row,quantity_id:row.id,quantity_version:row.version},list).details;
            details = group.querySelector('.st-sources');
        }
        details.hidden = !open;
        const members = group.querySelector('.st-members');
        if (members) members.hidden = !open;
    }
    document.addEventListener('click', event=>{
        const button = event.target.closest('[data-st-mode],[data-st-id]');
        if (!button) return;
        const list = button.closest('[data-st-list]').dataset.stList;
        if (button.hasAttribute('data-st-id')) {
            const open = button.getAttribute('aria-expanded')!=='true';
            if (!exceptions.has(list)) exceptions.set(list,new Map());
            exceptions.get(list).set(button.dataset.stId,open);
            remember();
            expand(button,open);
            return;
        }
        const value = button.dataset.stMode;
        sessionStorage.setItem(key(list),value);
        exceptions.delete(list);
        remember();
        document.querySelectorAll('[data-st-list]').forEach(root=>{
            if (root.dataset.stList!==list) return;
            root.querySelectorAll('[data-st-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.stMode===value)));
            root.querySelectorAll('[data-st-id]').forEach(b=>expand(b,value==='detailed'));
        });
    });
    function status(group) {
        const label = group?.querySelector('[data-st-status]');
        if (!label) return;
        const checks = [...group.querySelectorAll('input[type=checkbox]')];
        const checked = checks.filter(c=>c.checked).length;
        const state = checked===checks.length ? 'Checked' : checked || checks.some(c=>c.indeterminate) ? 'Partly checked' : checks.length+' entries';
        label.textContent = state + (group.querySelector('.food-rule-marker,.pp-warning') ? ' · Food Review' : '');
    }
    document.addEventListener('change',event=>{
        if (event.target.matches('.item-check,[data-shopping-checked]')) status(event.target.closest('.st-group'));
    });
    function mountCurrent() {
        const root = document.getElementById('sectionView');
        if (!root?.hasAttribute('data-st-list') || root.dataset.stReady) return;
        root.dataset.stReady = '1';
        const groups = root.querySelectorAll('[data-st-group]');
        const rows = withRecipeReferences([...groups].map(g=>JSON.parse(g.dataset.stGroup)));
        root.shoppingRows=rows;
        root.querySelector('[data-st-switch]').innerHTML = switcher('current',rows);
        document.querySelectorAll('[data-shopping-count]').forEach(el=>{el.textContent=groups.length;});
        groups.forEach((group,index)=>{
            const row = rows[index];
            group.hidden = window.PantryShopping?.visible(row.pantry,'current')===false;
            const target = group.querySelector('.st-summary strong, .item-main-line .item-text');
            if(row.manual_added && target) {
                const mark=()=>target.insertAdjacentHTML('afterend',window.ShoppingSections.marker(row));
                if(window.ShoppingSections) mark();
                else document.addEventListener('DOMContentLoaded',mark,{once:true});
            }
            const {amount, details} = breakdown(row,'current');
            group.querySelector('[data-st-amount]').innerHTML = amount;
            group.querySelector('[data-st-details]').innerHTML = details;
            const button = group.querySelector('[data-st-id]');
            if (button) expand(button,button.getAttribute('aria-expanded')==='true');
            status(group);
        });
    }
    // Saved lists and the dock share a bounded paint queue. Never wait for
    // scrolling, and stop as soon as another list replaces this container.
    function stream(host, rows, html, mounted) {
        let index = 0;
        host.setAttribute('aria-busy','true');
        function append() {
            if (!host.isConnected) return;
            const end = performance.now()+4;
            const parts = [];
            while (index<rows.length && parts.length<24 && (!parts.length || performance.now()<end)) {
                parts.push(html(rows[index], index++));
            }
            host.insertAdjacentHTML('beforeend',parts.join(''));
            mounted?.(index);
            if (index<rows.length) requestAnimationFrame(append);
            else host.setAttribute('aria-busy','false');
        }
        append();
    }
    function saved(list, renderItem, root) {
        const groups = list.groups || [];
        const byId = new Map(list.items.map((item,i)=>[item.id,i]));
        const rows = list.items.flatMap((item,i)=>!list.groups || !item.sources?.length ? [i] : []).concat(groups);
        function html(row) {
            if (typeof row === 'number') return renderItem(list.items[row],row)+(window.PantryShopping?.caption(list.items[row].pantry)||'');
            const {amount,details} = breakdown(row,list.id,true);
            const store = row.preferred_store_label ? `<small>Preferred store · <store-logo class="store-inline" brand="${esc(row.store)}"></store-logo>${esc(row.preferred_store_label)}</small>` : '';
            const members = row.ids.map(id=>byId.get(id));
            const controls = members.map(i=>renderItem(members.length===1 ?
                {...list.items[i],master_ids:row.master_ids,has_linked:row.sources?.some(s=>!s.addition)} : list.items[i],i,true)).join('');
            if (members.length===1) return `<div class="st-group" data-pick-key="${esc(row.pantry?.key)}"><div class="st-summary">${controls}${amount}</div>${store}${details}</div>`;
            const checked = members.filter(i=>list.items[i].checked).length;
            return `<div class="st-group" data-pick-key="${esc(row.pantry?.key)}"><div class="st-summary"><strong>${window.IngredientLinks?.markup(row.display_name || row.name,row) || esc(row.display_name || row.name)}</strong>${window.ShoppingSections?.marker(row)||''}
                <small data-st-status>${checked===members.length?'Checked':checked || members.some(i=>list.items[i].mixed)?'Partly checked':members.length+' entries'}</small>${amount}</div>
                ${store}${details}<div class="st-members">${controls}</div></div>`;
        }
        const container = document.createElement('div');
        container.dataset.stList = list.id;
        container.shoppingRows = groups;
        container.recipeChecks = list.recipe_checks;
        const projected=row=>typeof row==='number'?list.items[row]:row;
        container.updateFinishAction=()=>container.toggleAttribute('data-ready-to-finish',rows.some(row=>{
            const pantry=projected(row).pantry;
            if (!pantry || pantry.purchased) return false;
            return typeof row==='number' ? list.items[row].checked : row.ids.every(id=>list.items[byId.get(id)].checked);
        }));
        container.updateFinishAction();
        container.innerHTML = switcher(list.id,rows.map(projected))+'<div class="meal-shopping-list-editor"></div>';
        root.append(container);
        const host = container.lastElementChild;
        function render() {
            const target=document.createElement('div');
            target.className=host.className;
            container.lastElementChild.replaceWith(target);
            const filtered=rows.filter(row=>window.PantryShopping?.visible(projected(row).pantry,list.id)!==false);
            if (filtered.length) stream(target,filtered,html,()=>{
                for (const input of target.querySelectorAll('[data-st-mixed]')) {
                    input.indeterminate=true;
                    input.removeAttribute('data-st-mixed');
                }
            });
            else target.textContent = rows.length?'No items match this filter.':'This list has no items.';
        }
        container.renderPantryFilter=render;
        render();
    }
    function recipeChecks(checks) {
        if (!checks?.length) return '';
        const count = checks.length;
        return `<details class="st-recipe-checks">
            <summary>Check ${count} recipe${count===1?'':'s'} against this list</summary>
            <p>Check the selected ingredients and servings. List-only edits can also cause differences. Your amounts are unchanged.</p>
            ${checks.map(c=>`<strong>${esc(c.recipe)}</strong><ul>${c.details.map(line=>`<li>${esc(line)}</li>`).join('')}</ul>`).join('')}
        </details>`;
    }
    window.ShoppingTotals = {mountCurrent, switcher, breakdown, saved, stream, status, esc, references, recipeChecks, countSummary, reviewLabel,
        recipeUrl, sourceLink, sourceNotes, previousRecipes, withRecipeReferences};
    mountCurrent();
})();

