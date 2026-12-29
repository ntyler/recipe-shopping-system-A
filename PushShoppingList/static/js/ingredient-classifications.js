// The same server owns list placement, master repair suggestions and their revision checks.
(() => {
    'use strict';
    const {esc}=window.ShoppingTotals;
    const {label}=window.ShoppingSections;
    const account=document.querySelector('[data-edit-history]')?.dataset;
    if(!account?.viewer) return;

    async function request(action,data={}) {
        const response=await fetch('/api/master-data/ingredients/classifications',{
            method:'POST',headers:{'Content-Type':'application/json','X-Viewer-User-Id':account.viewer,
                'X-CSRF-Token':account.token},body:JSON.stringify({action,...data})
        });
        const result=await response.json();
        if(!response.ok || !result.ok) throw new Error(result.error || 'Could not review ingredients. Please refresh.');
        return result;
    }
    function options(sections,value) {
        return sections.map(s=>`<option value="${esc(s.key)}" ${s.key===value?'selected':''}>${esc(s.label)}</option>`).join('');
    }
    function itemView(dialog,data) {
        const {result,sections,master,automatic}=data;
        const source={recipe:'Recipe override',list:'List override',master:'Ingredient Master Data',group:'Grouped items'};
        const current=source[result.source] || 'Automatic';
        const modes=[
            ['master','Use Ingredient Master Data'],
            ['automatic','Automatically determine section'],
            ['override','Override for this shopping list'],
            ['update','Update Ingredient Master Data']
        ];
        const body=dialog.querySelector('main');
        body.innerHTML=`<h3>${esc(data.name)}</h3>
            <p>${esc(label(sections,data.current))} · ${current}</p>
            <p>${esc(result.reason)}</p>
            <fieldset>${modes.filter(([key])=>key!=='update'||master).map(([key,text])=>
                `<label><input type="radio" name="mode" value="${key}" ${data.mode===key?'checked':''}>${text}</label>`).join('')}</fieldset>
            <label class="ic-select">Store section<select>${options(sections,data.current)}</select></label>
            <p data-help></p>`;
        const mode=()=>body.querySelector('input:checked').value;
        const field=body.querySelector('select');
        const save=dialog.querySelector('[data-save]');
        function update() {
            const selected=mode();
            const manual=['override','update'].includes(selected);
            field.parentElement.hidden=!manual;
            const effective=result.source==='recipe'?result.section:selected==='master'&&master?master:automatic.section;
            body.querySelector('[data-help]').textContent=selected==='update'?
                'Updates this ingredient across your recipes and lists. Explicit overrides stay in place.':
                selected==='override'?'Only this list will change.':
                'Section after saving · '+label(sections,effective)+(result.source==='recipe'?' (recipe override)':'');
            save.textContent=selected==='update'?'Update master':'Save section';
            save.disabled=false;
        }
        body.onchange=update;
        update();
        return ()=>({mode:mode(),section:field.value});
    }
    function reviewView(dialog,data) {
        const {counts,sections,issues}=data;
        const save=dialog.querySelector('[data-save]');
        const body=dialog.querySelector('main');
        const summary={scanned:'Scanned',sections:'Section fixes',names:'Name fixes',mismatches:'Mismatches',
            duplicates:'Possible duplicates',review:'Needs review',protected:'Protected'};
        body.innerHTML=`<div class="ic-stats">${Object.entries(summary).map(([k,v])=>
            `<span><b>${counts[k]}</b> ${v}</span>`).join('')}</div>
            <p>Choose the corrections to apply. Name changes require separate approval. List and recipe overrides stay in place.</p>
            ${issues.length?`<div class="ic-tools">
                <button data-pick="high">Select high confidence</button><button data-pick="all">Select all</button>
                <button data-pick="none">Deselect all</button></div>`:'<p>No issues found.</p>'}
            <div class="ic-cards"></div>`;
        const cards=body.querySelector('.ic-cards');
        const selected=new Set();
        const values=issues.map(i=>({id:i.id,section:i.section,rename:false}));
        const possible=i=>values[i].rename || values[i].section!==issues[i].current || issues[i].mismatch;
        const count=()=>{
            save.disabled=!selected.size;
            save.textContent=selected.size?'Apply selected ('+selected.size+')':'Apply selected';
        };
        function render(r,i) {
            const name=esc(r.name);
            const changeName=r.proposed_name && !r.duplicate;
            return `<article data-index="${i}">
                <div class="ic-head"><label><input data-approve type="checkbox" ${possible(i)?'':'disabled'}>
                    <strong>${name}</strong></label>
                <small>${r.high?'High confidence':r.confidence?'Review · '+Math.round(r.confidence*100)+'% rule match':'Needs review'}</small></div>
                <p>${esc(r.reason)}</p>
                ${changeName?`<label class="ic-rename"><input data-rename type="checkbox">Rename to “${esc(r.proposed_name)}”</label>`:''}
                ${r.duplicate?`<button data-duplicate>Review duplicate · ${esc(r.proposed_name)}</button>`:''}
                <div class="ic-pair"><div><small>Current section</small>${esc(label(sections,r.current))}</div>
                <label class="ic-select"><small>${r.locked?'Confirmed section':'Proposed section'}</small>
                    <select aria-label="Proposed section for ${name}" ${r.locked?'disabled':''}>${options(sections,r.section)}</select></label></div>
                ${r.originals.length?`<p>Original · ${esc(r.originals.join(' · '))}</p>`:''}
                ${r.recipes.length||r.lists.length?`<details><summary>Recipes (${r.recipes.length}) · Lists (${r.lists.length})</summary>
                    ${r.recipes.map(link=>`<a href="${esc(link.href)}" target="_blank" rel="noopener">${esc(link.name)} ↗</a>`).join('')}
                    ${r.lists.map(l=>`<p>${esc(l.name)} · ${esc(label(sections,l.section))}${l.protected?' · Protected':''}</p>`).join('')}
                </details>`:''}
            </article>`;
        }
        // Render a page at a time to keep large accounts responsive.
        let shown=0;
        const more=document.createElement('button');
        more.textContent='Show more';
        body.append(more);
        function showMore() {
            const batch=issues.slice(shown,shown+30);
            cards.insertAdjacentHTML('beforeend',batch.map((r,i)=>render(r,i+shown)).join(''));
            shown+=batch.length;
            more.hidden=shown===issues.length;
            sync();
        }
        function sync() {
            for(const card of cards.children) {
                const i=Number(card.dataset.index);
                const box=card.querySelector('[data-approve]');
                box.disabled=!possible(i);
                box.checked=selected.has(i);
            }
            count();
        }
        more.onclick=showMore;
        showMore();
        body.onchange=e=>{
            const i=Number(e.target.closest('article').dataset.index);
            if(e.target.matches('select')) values[i].section=e.target.value;
            if(e.target.matches('[data-rename]')) values[i].rename=e.target.checked;
            if(possible(i) && (!e.target.matches('[data-approve]')||e.target.checked)) selected.add(i);
            else selected.delete(i);
            sync();
        };
        body.onclick=e=>{
            const pick=e.target.dataset.pick;
            if(pick) {
                selected.clear();
                issues.forEach((r,i)=>{if(possible(i) && (pick==='all'||pick==='high'&&r.high)) selected.add(i);});
                sync();
            }
            if(e.target.matches('[data-duplicate]')) {
                const issue=issues[Number(e.target.closest('article').dataset.index)];
                const button=document.querySelector(`[data-master-merge-open][data-source-id="${issue.id}"]`);
                if(button && !button.disabled) {
                    dialog.close();
                    button.click();
                } else {
                    const url=new URL(location.href);
                    url.searchParams.set('search',issue.name);
                    url.searchParams.delete('page');
                    window.open(url,'_blank','noopener');
                }
            }
        };
        return ()=>({changes:[...selected].map(i=>values[i])});
    }

    async function open(trigger) {
        const item=trigger.dataset.classifyItem;
        const lookup=item?{item,list:trigger.dataset.classifyList}:{};
        const dialog=document.createElement('dialog');
        dialog.id='ic-dialog';
        dialog.classList.toggle('ic-single',!!item);
        dialog.setAttribute('aria-labelledby','ic-title');
        dialog.innerHTML=`<header><h2 id="ic-title">${item?'Store section':'Review Ingredient Classifications'}</h2>
            <button data-close aria-label="Close">×</button></header>
            <main>Reviewing ingredients…</main><div role="alert"></div>
            <footer><button data-close>Cancel</button><button data-save disabled>Apply selected</button></footer>`;
        document.body.append(dialog);
        dialog.onclose=()=>{dialog.remove(); if(trigger.isConnected) trigger.focus({preventScroll:true});};
        const error=dialog.querySelector('[role=alert]');
        const save=dialog.querySelector('[data-save]');
        let busy=false;
        dialog.oncancel=e=>{if(busy) e.preventDefault();};
        dialog.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>{if(!busy) dialog.close();});
        dialog.showModal();
        try {
            const data=await request(item?'item':'preview',lookup);
            if(!dialog.open) return;
            const payload=item?itemView(dialog,data):reviewView(dialog,data);
            save.onclick=async()=>{
                if(busy) return;
                busy=true;
                save.disabled=true;
                const main=dialog.querySelector('main');
                main.inert=true;
                try {
                    await request(item?'place':'apply',{...lookup,revision:data.revision,...payload()});
                } catch(e) {
                    error.textContent=e.message;
                    busy=false;
                    main.inert=false;
                    save.disabled=false;
                    return;
                }
                dialog.close();
                trigger.dispatchEvent(new Event('section-saved'));
                window.dispatchEvent(new Event('pantry-updated'));
                if(!item || payload().mode==='update') {
                    await window.MasterDataRegistryRefresh?.();
                    const status=document.querySelector('[data-classification-status]');
                    if(status) status.textContent='Changes saved. Use History to undo this update.';
                }
            };
        } catch(e) {
            dialog.querySelector('main').textContent='';
            error.textContent=e.message;
        }
    }
    document.addEventListener('click',e=>{
        const trigger=e.target.closest('[data-classification-review],[data-classify-item]');
        if(trigger && !document.getElementById('ic-dialog')) open(trigger);
    });
})();
