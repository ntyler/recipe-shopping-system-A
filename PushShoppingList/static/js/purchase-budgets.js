'use strict';

window.PurchaseBudgets = function PurchaseBudgets({root,esc,money,cents,label,currencyName,onSaved}) {
    const dialog=root.parentElement.querySelector('.spb-dialog');
    let state;
    function status(limit,spent) {
        const balance=limit-spent;
        return `${money(Math.abs(balance))} ${balance<0?'over':'left'}`;
    }
    function meter(name,limit,spent) {
        const pct=limit?Math.min(100,spent*100/limit):spent?100:0;
        return `<div class="spb-meter${spent>limit?' spb-over':''}" data-budget-name="${esc(name)}">
            <div><strong>${esc(name)}</strong><b>${status(limit,spent)}</b></div>
            <div class="spb-track" aria-hidden="true"><i style="width:${pct}%"></i></div>
            <small>${money(spent)} of ${money(limit)} spent</small>
        </div>`;
    }
    function panel(snapshot,month,currency,rows,incomplete) {
        // The chart may be filtered to one store. Monthly limits always include every store.
        const plans=snapshot.plans.filter(p=>p.currency===currency);
        const plan=plans.find(p=>p.month===month);
        const previous=plans.filter(p=>p.month<month).sort((a,b)=>b.month.localeCompare(a.month))[0];
        const spent=new Map();
        let total=0;
        for (const row of rows) {
            total+=row.amount;
            for (const item of row.items) spent.set(item.category,(spent.get(item.category)||0)+item.amount);
        }
        state={month,currency,plan,previous,spent,total,categories:snapshot.categories};
        if (!plan) return '';
        const categories=Object.entries(plan.categories).map(([name,limit])=>meter(name,limit,spent.get(name)||0));
        const gap=spent.get('Unallocated')||0;
        return `<section class="spb-panel" aria-label="Monthly budget" aria-live="polite">
            <div class="spb-title"><h3>Monthly budget</h3><span>${esc(label(month))} · All stores</span></div>
            ${plan.overall!=null?meter('All groceries',plan.overall,total):''}
            ${categories.length?`<div class="spb-limits">${categories.join('')}</div>`:''}
            ${incomplete || gap?`<p>${incomplete?'Some prices are missing. Balances use recorded spending only. ':''}${gap?`${money(gap)} is included in overall spending but has no category.`:''}</p>`:''}
        </section>`;
    }
    function shortcut() {
        const {plan,total}=state;
        if (!plan) return '';
        return `<button type="button" class="spb-jump${total>plan.overall && plan.overall!=null?' spb-over':''}">
            ${plan.overall==null?'View category budgets':status(plan.overall,total)+' across all stores'}
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
        </button>`;
    }
    function edit() {
        const {month,currency,plan,previous,spent,total,categories}=state;
        const value=n=>n==null?'':(n/100).toFixed(currency==='JPY'?0:2);
        const field=(name,amount,limit)=>`<div class="spb-field">
            <div><strong>${esc(name||'Overall grocery budget')}</strong><small>${money(amount)} spent</small></div>
            <div><input type="text" inputmode="decimal" autocomplete="off" maxlength="14" placeholder="No limit"
                data-limit="${esc(name)}" aria-label="${esc(name?name+' budget':'Overall grocery budget')}" value="${value(limit)}">
                <small data-balance></small></div>
        </div>`;
        const active=categories.filter(name=>spent.has(name) || plan?.categories[name]!=null);
        const other=categories.filter(name=>!active.includes(name));
        const fields=names=>names.map(name=>field(name,spent.get(name)||0,plan?.categories[name])).join('');
        dialog.innerHTML=`<form novalidate>
            <header><div><h2 id="spb-title">${esc(label(month))} budget</h2>
                <p>All stores · ${esc(currencyName(currency))}</p></div>
                <button type="button" data-close aria-label="Close budget editor">
                    <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M6 6l12 12M6 18L18 6"/></svg>
                </button>
            </header>
            <div class="spb-body">
                ${previous && !plan?`<button type="button" class="shop-link" data-copy>Copy ${esc(label(previous.month))} limits</button>`:''}
                ${field('',total,plan?.overall)}
                <h3>Category budgets</h3>
                <p>Leave a field blank for no limit. Each purchase counts toward the overall budget once.</p>
                ${fields(active)}
                ${active.length && other.length?`<details><summary>More categories (${other.length})</summary>${fields(other)}</details>`:fields(other)}
            </div>
            <div class="spb-info" role="status"></div>
            <div class="spb-error" role="alert" hidden></div>
            <footer><button type="button" class="shop-link" data-close>Cancel</button>
                <button type="submit" class="shop-primary">Save budget</button></footer>
        </form>`;
        const form=dialog.querySelector('form');
        const inputs=[...form.querySelectorAll('input')];
        const error=form.querySelector('.spb-error'), submit=form.querySelector('[type=submit]');
        const info=form.querySelector('.spb-info');
        const parse=input=>{
            const text=input.value.trim().replace(',','.');
            if (!text) return null;
            const valid=currency==='JPY'?/^\d{1,9}$/:/^(?:\d{1,9}(?:\.\d{0,2})?|\.\d{1,2})$/;
            return valid.test(text)?cents(text.startsWith('.')?'0'+text:text):NaN;
        };
        function update() {
            error.hidden=true;
            const limits={};
            let overall=null, invalid;
            for (const input of inputs) {
                const n=parse(input), name=input.dataset.limit;
                const used=name?spent.get(name)||0:total;
                if (Number.isNaN(n)) invalid??=input;
                else if (!name) overall=n;
                else if (n!=null) limits[name]=n;
                input.setAttribute('aria-invalid',String(Number.isNaN(n)));
                const balance=input.nextElementSibling;
                balance.classList.toggle('spb-over',n!=null && used>n);
                balance.innerHTML=Number.isFinite(n)?status(n,used):'';
            }
            const allocated=Object.values(limits).reduce((a,b)=>a+b,0);
            info.innerHTML=overall!=null && allocated>overall?
                `Category limits exceed the overall budget by ${money(allocated-overall)}.`:
                `${money(allocated)} in category limits`;
            const blank=overall==null && !Object.keys(limits).length && !invalid;
            submit.textContent=blank && plan?'Remove budget':'Save budget';
            submit.disabled=blank && !plan;
            return {overall,categories:limits,invalid};
        }
        form.oninput=update;
        for (const close of form.querySelectorAll('[data-close]')) close.onclick=()=>dialog.close();
        const copy=form.querySelector('[data-copy]');
        if (copy) copy.onclick=()=>{
            for (const input of inputs) {
                const name=input.dataset.limit;
                input.value=value(name?previous.categories[name]:previous.overall);
                if (input.value && input.closest('details')) input.closest('details').open=true;
            }
            copy.hidden=true;
            update();
            inputs[0].focus();
        };
        dialog.oncancel=e=>{if (form.inert) e.preventDefault();};
        form.onsubmit=async e=>{
            e.preventDefault();
            const {overall,categories,invalid}=update();
            if (invalid) {
                error.textContent=currency==='JPY'?'Enter a nonnegative whole amount.':'Enter a nonnegative amount with up to two decimal places.';
                error.hidden=false;
                if (invalid.closest('details')) invalid.closest('details').open=true;
                invalid.focus();
                return;
            }
            form.inert=true;
            submit.textContent='Saving…';
            try {
                const result=await window.shoppingWorkspace.selectionRequest({
                    action:'purchase_budget',month,currency,overall,categories,budget_version:plan?.version
                });
                dialog.close();
                onSaved(result.budgets);
            } catch (err) {
                form.inert=false;
                update();
                error.textContent=err.message;
                error.hidden=false;
                submit.focus();
            }
        };
        update();
        dialog.showModal();
        inputs[0].focus({preventScroll:true});
    }
    return {panel,edit,shortcut};
};
