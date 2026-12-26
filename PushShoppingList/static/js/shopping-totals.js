// Shared presentation only. Never write combined quantities to a source record.
(() => {
    'use strict';
    const viewer = document.querySelector('#notificationBell')?.dataset.viewer || '';
    const esc = value => String(value ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
    const key = list => 'shopping-totals:' + JSON.stringify([viewer,list]);
    const mode = list => sessionStorage.getItem(key(list)) === 'detailed' ? 'detailed' : 'combined';
    const exceptions = new Map();

    function switcher(list) {
        return `<div class="st-switch" role="group" aria-label="Shopping quantities">
            ${['Combined','Detailed'].map(text => `<button type="button" data-st-mode="${text.toLowerCase()}"
            aria-pressed="${mode(list)===text.toLowerCase()}">${text}</button>`).join('')}</div>`;
    }
    function breakdown(row, list) {
        // Native retail package labels already contain the purchased count.
        if (!row.primary && !row.totals?.length && !row.qualification && !row.sources?.length && !row.amount) {
            return {amount:'', details:''};
        }
        const id = JSON.stringify([row.section, row.name, row.ids]);
        const open = exceptions.get(list)?.get(id) ?? (mode(list)==='detailed');
        // Older summaries have subtotals only. Don't promote the first one
        // to a complete shopping quantity when others are present.
        const totals = row.totals || [];
        const legacy = totals.length > 1 ? '' : (totals[0] || row.amount);
        const {display,status,explanation} = row.primary || {
            display:legacy || 'Review',
            status:!legacy ? 'review' : row.qualification ? 'partial' : 'exact',
            explanation:row.qualification
        };
        const warning = '<span class="st-warning" aria-hidden="true">⚠</span>';
        const state = {partial:'Incomplete quantity', estimated:'Estimated quantity'}[status];
        const label = [row.name,state,display,'quantity details'].filter(Boolean).join(', ');
        const amounts = `<span class="st-lines">${status==='review'?warning:''}<b>${esc(display)}</b>${status==='partial'?warning:''}</span>`;
        if (!row.sources?.length && !totals.length && !explanation) return {amount:amounts, details:''};
        const amount = `<button type="button" class="st-toggle" aria-expanded="${open}" data-st-id="${esc(id)}"
            aria-label="${esc(label)}">${amounts}</button>`;
        const subtotals = totals.length > 1 ? `<div class="st-basis">${totals.map(esc).join(' + ')}</div>` : '';
        const reason = explanation ? `<div class="st-basis">${esc(explanation)}</div>` : '';
        const details = `<div class="st-sources" ${open?'':'hidden'}>${subtotals}${reason}<ul>${(row.sources||[]).map(source=>{
            const label = esc(source.label);
            const target = new URLSearchParams({viewer_user_id:viewer,url:source.url});
            const link = source.url ? `<a href="/recipe/edit?${esc(target)}#recipe-preview">${label}</a>` : label;
            const original = source.ingredient && source.ingredient.toLowerCase()!==row.name.toLowerCase();
            const notes = [source.size,source.package_size,source.preparation,source.variant,
                source.purchase && 'Buy as '+source.purchase].filter(Boolean).join(' · ');
            return `<li><span>${link}${original?`<small>${esc(source.ingredient)}</small>`:''}</span>
                <span>${esc(source.quantity)}${notes?`<small>${esc(notes)}</small>`:''}${source.note?`<em>${esc(source.note)}</em>`:''}</span></li>`;
        }).join('')}</ul></div>`;
        return {amount, details};
    }
    function expand(button, open) {
        button.setAttribute('aria-expanded',String(open));
        const group = button.closest('.st-group');
        group.querySelector('.st-sources').hidden = !open;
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
            expand(button,open);
            return;
        }
        const value = button.dataset.stMode;
        sessionStorage.setItem(key(list),value);
        exceptions.delete(list);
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
        const state = checked===checks.length ? 'Checked' : checked ? 'Partly checked' : checks.length+' entries';
        label.textContent = state + (group.querySelector('.food-rule-marker,.pp-warning') ? ' · Food Review' : '');
    }
    document.addEventListener('change',event=>{
        if (event.target.matches('.item-check,[data-shopping-checked]')) status(event.target.closest('.st-group'));
    });
    function mountCurrent() {
        const root = document.getElementById('sectionView');
        if (!root?.hasAttribute('data-st-list') || root.dataset.stReady) return;
        root.dataset.stReady = '1';
        root.querySelector('[data-st-switch]').innerHTML = switcher('current');
        const groups = root.querySelectorAll('[data-st-group]');
        document.querySelectorAll('[data-shopping-count]').forEach(el=>{el.textContent=groups.length;});
        groups.forEach(group=>{
            const row = JSON.parse(group.dataset.stGroup);
            const {amount, details} = breakdown(row,'current');
            group.querySelector('[data-st-amount]').innerHTML = amount;
            group.querySelector('[data-st-details]').innerHTML = details;
            const button = group.querySelector('[data-st-id]');
            if (button) expand(button,button.getAttribute('aria-expanded')==='true');
            status(group);
        });
    }
    function saved(list, renderItem) {
        const byId = new Map(list.items.map((item,i)=>[item.id,i]));
        const packages = list.items.map((item,i)=>item.sources?.length?'':renderItem(item,i)).join('');
        const groups = list.groups.map(row=>{
            const {amount,details} = breakdown(row,list.id);
            const members = row.ids.map(id=>byId.get(id));
            const controls = members.map(i=>renderItem(list.items[i],i,true)).join('');
            if (members.length===1) return `<div class="st-group"><div class="st-summary">${controls}${amount}</div>${details}</div>`;
            return `<div class="st-group"><div class="st-summary"><strong>${esc(row.name)}</strong>
                <small data-st-status>${row.mixed?'Partly checked':row.checked?'Checked':members.length+' entries'}</small>${amount}</div>
                ${details}<div class="st-members">${controls}</div></div>`;
        }).join('');
        return `<div data-st-list="${esc(list.id)}">${switcher(list.id)}<div class="meal-shopping-list-editor">
            ${packages+groups || '<p class="meal-shopping-empty">This list has no items.</p>'}</div></div>`;
    }
    window.ShoppingTotals = {mountCurrent, switcher, breakdown, saved, status};
    mountCurrent();
})();

