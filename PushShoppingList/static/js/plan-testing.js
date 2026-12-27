(() => {
    const form = document.querySelector('#planTester');
    const badge = document.querySelector('[data-pt-badge]');
    const quick = document.querySelector('#ptQuick');
    if (!badge && !form) return;
    const admin = 'admin_unlimited';
    const field = key => form.elements.namedItem(key);
    const all = selector => document.querySelectorAll(selector);
    const names = {tokens:'AI tokens',budget:'AI budget',imports:'Recipe imports',scans:'Pantry scans (planned)'};
    const money = new Intl.NumberFormat('en-US', {style:'currency', currency:'USD'});
    const format = (key, n) => key === 'budget' ? money.format(n) : n.toLocaleString();
    let state, busy = false;

    function message(text) {
        all('[data-pt-message]').forEach(el => el.textContent = text);
    }
    function settings() {
        const plan = field('plan').value;
        const mode = plan === admin ? 'normal' : field('mode').value;
        const body = {plan, mode};
        if (mode !== 'normal') {
            body.limits = {tokens:field('tokensLimit').valueAsNumber, budget:field('budgetLimit').valueAsNumber};
            if (mode === 'custom') {
                body.used = Object.fromEntries(Object.keys(names).map(key => [key, field(key).valueAsNumber]));
            }
        }
        return body;
    }
    function controls() {
        const active = state.dashboard.plan_testing;
        all('[data-pt-restore]').forEach(btn => {
            btn.hidden = active.plan === admin;
            btn.disabled = busy;
        });
        if (!form) return;
        const {plan, mode, limits, used} = settings();
        form.querySelector('fieldset').disabled = busy;
        form.querySelector('[data-pt-hint]').hidden = plan !== admin;
        form.querySelector('[data-pt-simulator]').hidden = plan === admin;
        form.querySelector('[data-pt-reset]').disabled = active.mode === 'normal' && mode === 'normal';
        for (const [selector,show] of [['[data-pt-limits]',!!limits],['[data-pt-used]',!!used]]) {
            const group = form.querySelector(selector);
            group.hidden = !show;
            group.querySelectorAll('input').forEach(input => input.disabled = !show);
        }
        const same = (values, key) => Object.entries(values || {}).every(([k,v]) => active.meters[k][key] === v);
        form.querySelector('.pt-apply').disabled = active.plan === plan && mode === active.mode &&
            same(limits, 'limit') && same(used, 'used');
    }
    function display(active) {
        const testing = active.plan !== admin;
        const title = testing ? 'Testing ' + active.label : active.label;
        const simulated = active.mode !== 'normal';
        if (badge) {
            badge.hidden = false;
            badge.classList.toggle('pt-testing', testing);
            badge.title = title;
            badge.setAttribute('aria-label',title + ' · Switch testing plan');
            badge.querySelector('span').textContent = title;
        }
        all('[data-pt-current]').forEach(el => {
            el.classList.toggle('pt-testing', testing);
            el.textContent = title + (simulated ? ' · Simulated' : '');
        });
        all('[data-pt-explanation]').forEach(el => {
            el.textContent = simulated ? 'Simulated usage · Actual activity is recorded separately.'
                : testing ? 'Monthly allowances use recorded activity. Pantry scans are simulated only.'
                : 'No plan limits. Provider charges and technical limits still apply.';
        });
        all('[data-pt-meters]').forEach(row => {
            row.replaceChildren();
            for (const [key,name] of Object.entries(names)) {
                const {limit,used,remaining} = active.meters[key];
                const cell = document.createElement('div');
                const value = document.createElement('b');
                cell.append(name, value);
                value.textContent = limit == null ? testing ? 'No cap set' : '∞ Unlimited'
                    : format(key, remaining) + ' of ' + format(key,limit) + ' left';
                if (simulated) cell.append(format(key,used) + ' used');
                cell.classList.toggle('pt-depleted',remaining === 0);
                row.append(cell);
            }
        });
        document.documentElement.dataset.testingPlan = active.plan;
        lockFeatures(document, active);
    }
    function lockFeatures(root, active) {
        const testing = active.plan !== admin;
        root.querySelectorAll('[data-plan-feature]').forEach(node => {
            const locked = testing && !active.features.includes(node.dataset.planFeature);
            if (locked && !node.disabled && !node.dataset.planLocked) {
                node.setAttribute('aria-disabled','true');
                node.dataset.planLocked = 'true';
                node.dataset.planTitle = node.title;
                if (node.tagName === 'BUTTON') node.disabled = true;
                node.title = 'Unavailable while testing ' + active.label;
            } else if (!locked && node.dataset.planLocked) {
                node.removeAttribute('aria-disabled');
                if (node.tagName === 'BUTTON') node.disabled = false;
                node.title = node.dataset.planTitle;
                delete node.dataset.planLocked;
            }
        });
    }
    function fill() {
        const active = state.dashboard.plan_testing;
        if (form) {
            field('plan').replaceChildren(...Object.entries(state.plans).map(([value,label]) => new Option(label,value)));
            field('plan').value = active.plan;
            field('mode').value = active.mode;
            for (const [key,number] of Object.entries(state.defaults)) {
                field(key+'Limit').value = active.mode === 'normal' ? number : active.meters[key].limit;
            }
            for (const key of Object.keys(names)) field(key).value = active.mode === 'custom' ? active.meters[key].used : 0;
        }
        display(active);
        window.applyOpenAiUsageDashboard?.(state.dashboard);
    }
    async function update(body) {
        if (busy) return;
        busy = true;
        if (state) controls();
        try {
            const response = await fetch('/account/plan-testing', {
                cache:'no-store', method:body ? 'POST' : 'GET',
                headers:body ? {'X-CSRF-Token':state.csrf,'Content-Type':'application/json'} : {},
                body:body ? JSON.stringify(body) : undefined
            });
            const result = await response.json();
            if (!response.ok || !result.dashboard?.plan_testing) {
                if (response.status === 403) {
                    state = null;
                    if (badge) badge.hidden = true;
                    if (form) form.querySelector('fieldset').disabled = true;
                }
                throw Error(result.error || 'Refresh to check your access.');
            }
            state = result;
            fill();
            if (body) {
                message('Applied ' + result.dashboard.plan_testing.label + ' to this login.');
                quick?.hidePopover();
            }
        } catch (error) {
            message(error.message + ' Refresh to verify the active plan.');
        } finally {
            busy = false;
            if (state) controls();
        }
    }
    if (form) {
        form.oninput = () => { if (state) { message(''); controls(); } };
        form.onsubmit = event => { event.preventDefault(); update(settings()); };
        form.querySelector('[data-pt-reset]').onclick = () => {
            if (state.dashboard.plan_testing.mode === 'normal') {
                field('mode').value = 'normal';
                controls();
            } else update({plan:state.dashboard.plan_testing.plan});
        };
    }
    all('[data-pt-restore]').forEach(el => el.onclick = () => update({plan:admin}));
    document.addEventListener('click', event => {
        const locked = event.target.closest('a[data-plan-locked]');
        if (!locked) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        message(locked.title);
        if (quick && !quick.matches(':popover-open')) quick.showPopover();
    }, true);
    if (quick) {
        quick.querySelector('a').onclick = () => quick.hidePopover();
        quick.ontoggle = () => {
            if (!quick.matches(':popover-open')) return;
            const anchor = badge.closest('[data-profile-menu]')?.querySelector('[data-profile-menu-trigger]') || badge;
            const box = anchor.getBoundingClientRect();
            quick.style.top = box.bottom + 6 + 'px';
            quick.style.left = Math.max(8, box.right - quick.offsetWidth) + 'px';
        };
    }
    document.addEventListener('meal-planner-updated', event => {
        if (state) lockFeatures(event.target, state.dashboard.plan_testing);
    });
    document.addEventListener('plan:usage', event => {
        if (!state || busy) return;
        const active = state.dashboard.plan_testing;
        if (event.detail.plan !== active.plan || event.detail.mode !== active.mode) return void update();
        state.dashboard.plan_testing = event.detail;
        display(event.detail);
    });
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && (!form || !form.contains(document.activeElement))) update();
    });
    update();
})();
