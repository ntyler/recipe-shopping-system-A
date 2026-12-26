// Shopping totals are display decisions. Never send them to the recipe or package editors.
(() => {
    'use strict';
    const viewer = document.querySelector('#notificationBell')?.dataset.viewer;
    if (!viewer || !window.ShoppingTotals) return;
    const {esc,breakdown,references} = window.ShoppingTotals;
    const dialog = document.createElement('dialog');
    dialog.className = 'st-editor';
    dialog.setAttribute('aria-labelledby','st-title');
    document.body.append(dialog);
    const read = el => JSON.parse(el.dataset.quantityInfo);
    const unresolved = r => ['partial','review'].includes(r.primary.status);
    const selected = '[data-choice=accept],[data-choice=adjust],[data-choice=clear]';
    const rowsOf = root => [...root.querySelectorAll('[data-quantity-info]:not([data-quantity-info=""])')].map(read);
    const trigger = (action, text, attrs='') => `<button type="button" data-edit="${action}" ${attrs}>${esc(text)}</button>`;
    let session;

    function close() {
        if (!session) return;
        const {controller,opener,root} = session;
        const sessionRow = opener.dataset.estimate==='bulk' ? '' : session.rows[0].id;
        session = null;
        controller?.abort();
        dialog.close();
        dialog.replaceChildren();
        const replacement = root.querySelector(`[data-quantity-id="${sessionRow}"] .st-toggle`);
        const focus = opener.getClientRects().length ? opener : replacement || root.querySelector('[data-st-mode][aria-pressed=true]');
        focus?.focus({preventScroll:true});
    }
    function message(text, retry=false) {
        const alert = dialog.querySelector('[role=alert]');
        alert.innerHTML = esc(text)+(retry?' '+trigger('retry','Retry'):'');
        alert.hidden = !text;
    }
    function card(row, proposal, single) {
        const primary = row.primary;
        const value = proposal?.primary || primary;
        const known = row.totals.length ? 'Known amounts · '+row.totals.join(' + ') : 'No confirmed amount';
        const entry = value.entry || (primary.status==='partial'?primary.display:'');
        return `<section data-edit-id="${esc(row.id)}" aria-label="${esc(row.name)}">
            <div class="st-product"><strong>${esc(row.name)}</strong>
            ${proposal?`<b>${esc(value.display)}</b>`:''}</div>
            <div class="st-known">${esc(known)}</div>
            ${row.unresolved.length?'<p>'+esc(row.unresolved.join(' · '))+'</p>':''}
            <p>${esc(value.explanation)}</p>${references(value)}
            ${single?'':`<div class="st-options">
            ${proposal?trigger('accept','Accept','aria-pressed="false"'):''}
            ${trigger('adjust',proposal?'Adjust':'Set quantity','aria-pressed="false"')}
            ${trigger('skip','Skip','aria-pressed="false"')}</div>`}
            <label ${single?'':'hidden'}>Total to buy
                <input type="text" autocomplete="off" maxlength="60" placeholder="e.g. 2 each or 1 1/2 cups"
                    value="${esc(entry)}" aria-label="${esc(row.name)} total to buy">
            </label></section>`;
    }
    function select(section, action) {
        section.dataset.choice = action;
        section.querySelectorAll('[aria-pressed]').forEach(button=>{
            button.setAttribute('aria-pressed',String(button.dataset.edit===action));
        });
        const label = section.querySelector('label');
        label.hidden = action!=='adjust';
        const input = label.querySelector('input');
        input.required = !label.hidden;
        input.disabled = label.hidden;
        if (!label.hidden) input.focus();
        dialog.querySelector('button[type=submit]').disabled = !dialog.querySelector(selected);
    }
    function update(list, rows) {
        const changes = new Map(rows.map(row=>[row.quantity_id,row]));
        document.querySelectorAll('[data-st-list]').forEach(root=>{
            if (root.dataset.stList!==list) return;
            const scroll = root.scrollTop;
            root.querySelectorAll('[data-quantity-id]').forEach(el=>{
                const row = changes.get(el.dataset.quantityId);
                if (!row) return;
                const group = el.closest('.st-group');
                const {amount,details} = breakdown(row,list);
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
        window.dispatchEvent(new CustomEvent('shopping-quantities-applied',{detail:list}));
    }
    function current(s) {
        if (session!==s) return false;
        const versions = new Map(rowsOf(s.root).map(row=>[row.id,row.version]));
        if (!s.root.isConnected || s.root.dataset.stList!==s.list ||
                s.rows.some(row=>versions.get(row.id)!==row.version)) {
            close();
            return false;
        }
        return true;
    }
    async function request(s, action, changes) {
        if (s.busy) return;
        s.busy = true;
        const apply = action==='apply';
        const container = dialog.querySelector('.st-cards');
        const submit = dialog.querySelector('button[type=submit]');
        const status = dialog.querySelector('[role=status]');
        status.textContent = apply?'Saving quantities…':'Checking quantities…';
        message('');
        container.inert = true;
        submit.disabled = true;
        dialog.querySelector('[data-edit=cancel]').disabled = apply;
        s.controller = new AbortController();
        const timer = setTimeout(()=>s.controller.abort(),60000);
        try {
            const csrf = await window.shoppingQuantityToken();
            if (!current(s)) return;
            const versions = Object.fromEntries(s.rows.map(row=>[row.id,row.version]));
            const response = await fetch('/api/shopping/estimates?'+new URLSearchParams({viewer_user_id:viewer}),{
                method:'POST',cache:'no-store',signal:s.controller.signal,
                headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
                body:JSON.stringify({action,list:s.list,...(apply?{changes}:{versions})})
            });
            const data = await response.json();
            if (!current(s)) return;
            if (!response.ok || !data.ok || data.viewer!==viewer || data.list!==s.list) {
                message(data.error || 'Cannot load quantities. Reopen your list.',!apply && ![400,401,403,404,409].includes(response.status));
                return;
            }
            if (apply) {
                update(s.list,data.rows);
                close();
                return;
            }
            // A retry may follow a partially successful batch. Retain typed
            // totals and explicit decisions on other rows.
            const decisions = new Map([...container.querySelectorAll('[data-choice]')].map(section=>
                [section.dataset.editId, section]));
            s.proposals = {...s.proposals,...data.proposals};
            const sorted = [...s.rows].sort((a,b)=>Number(!!s.proposals[b.id])-Number(!!s.proposals[a.id]));
            container.innerHTML = sorted.map(row=>card(row,s.proposals[row.id],false)).join('');
            for (const section of container.querySelectorAll('section')) {
                const previous = decisions.get(section.dataset.editId);
                if (previous && previous.dataset.choice!=='accept') section.replaceWith(previous);
            }
            const count = Object.keys(s.proposals).length;
            status.textContent = count ? `${count} suggested · ${s.rows.length-count} need an amount` :
                'No reliable suggestions. Set any totals you know.';
            message(data.warning,!!data.warning);
        } catch {
            if (current(s)) message('Could not '+(apply?'save':'check')+' quantities. Please try again.',!apply);
        } finally {
            clearTimeout(timer);
            if (session===s) {
                s.busy = false;
                container.inert = false;
                dialog.querySelector('[data-edit=cancel]').disabled = false;
                if (status.textContent.endsWith('…')) status.textContent = '';
                submit.disabled = !dialog.querySelector(selected);
            }
        }
    }

    document.addEventListener('click',event=>{
        const opener = event.target.closest('[data-estimate]');
        if (!opener || session) return;
        const root = opener.closest('[data-st-list]');
        const bulk = opener.dataset.estimate==='bulk';
        const clear = opener.dataset.estimate==='clear';
        const rows = bulk ? rowsOf(root).filter(unresolved) : [read(opener.closest('.st-group').querySelector('[data-quantity-info]'))];
        if (!rows.length) return;
        const s = session = {root,opener,rows,list:root.dataset.stList,proposals:{}};
        dialog.innerHTML = `<form><header><h2 id="st-title">${bulk?'Estimate missing quantities':clear?'Clear shopping total?':'Set shopping quantity'}</h2>
            <p>${clear?'Restore the calculated amount for this item.':'Enter the entire amount to buy. Your recipes stay unchanged.'}</p>
            <div role="status"></div><div role="alert" hidden></div></header>
            <div class="st-cards">${rows.map(row=>card(row,null,!bulk)).join('')}</div>
            <footer>${trigger('cancel','Cancel')}<button type="submit" disabled>${bulk?'Apply selected':clear?'Clear total':'Save total'}</button></footer></form>`;
        dialog.showModal();
        if (bulk) request(s,'suggest');
        else select(dialog.querySelector('section'),clear?'clear':'adjust');
    });
    dialog.addEventListener('cancel',event=>{
        event.preventDefault();
        if (!dialog.querySelector('[data-edit=cancel]').disabled) close();
    });
    dialog.addEventListener('click',event=>{
        // A dialog lives outside the drawer. Its actions are not outside clicks.
        event.stopPropagation();
        const button = event.target.closest('[data-edit]');
        if (!button || !session) return;
        const action = button.dataset.edit;
        if (action==='cancel') close();
        else if (action==='retry') request(session,'suggest');
        else select(button.closest('section'),action);
    });
    dialog.addEventListener('submit',event=>{
        event.preventDefault();
        if (!session || session.busy || !current(session)) return;
        const changes = [];
        for (const section of dialog.querySelectorAll('[data-choice]')) {
            const choice = section.dataset.choice;
            if (choice==='skip') continue;
            const id = section.dataset.editId;
            const change = {id,version:session.rows.find(r=>r.id===id).version,kind:choice};
            if (choice==='adjust') {
                change.kind = 'manual';
                change.entry = section.querySelector('input').value;
            } else if (choice==='accept') change.proposal = session.proposals[id].token;
            changes.push(change);
        }
        if (changes.length) request(session,'apply',changes);
    });
})();

