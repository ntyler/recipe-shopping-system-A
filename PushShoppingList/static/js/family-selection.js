// Both directories keep selections by ID, but ranges and Ctrl+A only use filtered rows.
function bindFamilyDirectory({list, selector, links, scroller, key, cards, selected, available,
                              active, sync, cancel, blocked = () => RecipeSelection.overlayOpen()}) {
    let anchor;
    function toggle(row, range=false) {
        const id = key(row), ids = cards().map(key);
        const from = ids.indexOf(anchor), to = ids.indexOf(id);
        if (to < 0) return;
        if (range && from >= 0) {
            for (const item of ids.slice(Math.min(from,to),Math.max(from,to)+1)) selected.add(item);
        } else if (!selected.delete(id)) selected.add(id);
        anchor = id;
        sync();
    }
    RecipeSelection.bind(list, {
        cards:selector, links, enabled:available, active, start:toggle, toggle, range:row=>toggle(row,true),
        cancel, scroller, blocked,
    });
    document.addEventListener('keydown', event => {
        if (!active() || event.defaultPrevented || event.isComposing || blocked()) return;
        if (!(event.ctrlKey || event.metaKey) || event.altKey || event.key.toLowerCase()!=='a' ||
            event.target.closest('input,textarea,select,[contenteditable]')) return;
        event.preventDefault();
        for (const row of cards()) selected.add(key(row));
        sync();
    });
    return {clear() { selected.clear(); anchor = null; }, get anchor() { return anchor; }};
}

// A selection belongs to the current directory, including rows hidden by its filters.
function createFamilySelection(options) {
    'use strict';
    const {root, list, region, groupDialog, dismissOverlays, state, saveBatch} = options;
    const start = root.querySelector('[data-family-select]');
    const bar = root.querySelector('.fm-batch-bar');
    const dialog = root.querySelector('#familySelection');
    const body = dialog.querySelector('.fm-body');
    const footer = dialog.querySelector('footer');
    const title = dialog.querySelector('h2');
    const nav = document.querySelector('.app-mobile-bottom-nav');
    const scroller = region || document.scrollingElement;
    const selected = new Set();
    let picking = false, draft, choices = [];
    const key = row => row.dataset.familyMemberId;
    const cards = () => [...list.children];
    const chosen = () => state().members.filter(m => selected.has(m.id));
    const available = () => state().shown && !root.hidden && !state().busy;
    const active = () => available() && picking;
    const esc = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
    const names = rows => rows.map(m => esc(m.name)).join(', ');
    const button = (action, label, disabled=false, primary=false) =>
        `<button type="button" data-fm-action="${action}" class="${primary?'fm-primary':''}" ${disabled?'disabled':''}>${label}</button>`;
    const control = action => bar.querySelector(`[data-fm-action="${action}"]`);
    // Keep the fixed bar outside the Settings scroll container.
    document.body.append(bar);
    function position() {
        if (bar.hidden) return;
        const inset = nav?.getClientRects().length ? Math.max(0, innerHeight-nav.getBoundingClientRect().top) : 0;
        bar.style.setProperty('--fm-nav', inset+'px');
        root.style.setProperty('--fm-gap', Math.ceil(innerHeight-bar.getBoundingClientRect().top+14)+'px');
    }
    const resize = new ResizeObserver(position);
    resize.observe(bar);
    if (nav) resize.observe(nav);
    window.addEventListener('resize', position);

    function visible() {
        const rect = scroller.getBoundingClientRect();
        const top = Math.max(0, rect.top);
        const bottom = Math.min(innerHeight, rect.bottom, bar.hidden ? Infinity : bar.getBoundingClientRect().top);
        return cards().filter(row => {
            const b = row.getBoundingClientRect();
            return b.bottom > top && b.top < bottom;
        });
    }
    // Keep the first visible card anchored, falling back to a neighbor if it leaves the filter.
    function preserve(change) {
        const rows = cards(), first = visible()[0], index = rows.indexOf(first);
        const order = rows.slice(index).concat(rows.slice(0,index).reverse()).map(key);
        const y = first?.getBoundingClientRect().top, old = scroller.scrollTop;
        change();
        if (!state().shown || root.hidden) return;
        const now = new Map(cards().map(row => [key(row), row]));
        const next = first && order.map(id => now.get(id)).find(Boolean);
        const top = next ? scroller.scrollTop + next.getBoundingClientRect().top - y : old;
        const missing = top - (scroller.scrollHeight - scroller.clientHeight);
        if (missing > 0 && !picking) root.style.setProperty('--fm-gap', Math.ceil(missing)+'px');
        scroller.scrollTo({top, behavior:'instant'});
    }
    scroller.addEventListener('scroll', () => {
        const gap = parseFloat(root.style.getPropertyValue('--fm-gap'));
        if (!picking && gap && scroller.scrollHeight-scroller.clientHeight-scroller.scrollTop >= gap)
            root.style.removeProperty('--fm-gap');
    }, {passive:true});

    function sync() {
        const {members, busy, shown} = state();
        const ids = new Set(members.map(m => m.id));
        for (const id of selected) if (!ids.has(id)) selected.delete(id);
        if (!members.length) picking = false;
        start.disabled = busy || !members.length;
        start.setAttribute('aria-pressed', String(picking));
        root.classList.toggle('fm-picking', picking);
        let hidden = selected.size;
        for (const row of cards()) {
            const checked = selected.has(key(row));
            if (checked) hidden--;
            const box = row.querySelector('[data-family-pick]');
            const name = row.querySelector('[data-family-name]');
            box.hidden = !picking;
            box.setAttribute('aria-checked', String(checked));
            box.setAttribute('aria-label', 'Select '+name.textContent);
            name.setAttribute('aria-label', (picking ? (checked?'Deselect ':'Select ') : 'Edit ')+name.textContent);
            if (picking) name.removeAttribute('aria-haspopup');
            else name.setAttribute('aria-haspopup','dialog');
            row.classList.toggle('fm-selected', checked);
        }
        bar.hidden = !picking || !shown || root.hidden;
        if (bar.hidden) return;
        bar.querySelector('strong').textContent = selected.size+' selected'+(hidden?' · '+hidden+' hidden':'');
        bar.inert = busy;
        const allArchived = selected.size && chosen().every(m => m.archived);
        const main = bar.querySelector('.fm-primary');
        main.dataset.fmAction = allArchived ? 'restore' : 'groups';
        main.textContent = allArchived ? 'Restore Members' : 'Manage Groups';
        main.disabled = !selected.size;
        control('portions').disabled = !selected.size || !!allArchived;
        position();
    }
    function finish(change) {
        const focus = visible().find(row => key(row)===directory.anchor) || visible()[0];
        preserve(() => {
            directory.clear();
            picking = false;
            draft = null;
            root.style.removeProperty('--fm-gap');
            if (change) change();
            sync();
        });
        if (state().shown) {
            const row = focus && cards().find(item => key(item)===key(focus));
            (row?.querySelector('[data-family-name]') || start).focus({preventScroll:true});
        }
    }
    start.addEventListener('click', () => {
        if (!available()) return;
        if (picking) return finish();
        preserve(() => { picking=true; sync(); });
    });
    const directory = bindFamilyDirectory({
        list, selector:'[data-family-member-id]', links:'[data-family-name],[data-family-pick]',
        key, cards, selected, available, active, scroller, cancel:()=>finish(),
        sync() { picking=true; sync(); },
    });

    function show(label, content, actions) {
        dismissOverlays();
        title.textContent = label;
        body.innerHTML = content+'<p class="fm-error" role="alert" hidden></p>';
        footer.innerHTML = actions;
        if (!dialog.open) dialog.showModal();
        body.scrollTop = 0;
        title.focus({preventScroll:true});
        window.workspaceHistory?.update();
    }
    const cancel = '<button type="button" data-fm-close>Cancel</button>';
    function menu(smart) {
        const {members, groups} = state();
        const rows = chosen(), count = rows.filter(m => !m.archived).length;
        choices = [];
        function option(label, ids) {
            const action = 'pick-'+choices.push(ids);
            return button(action, `${esc(label)} <span class="fm-count">${ids.length}</span>`,!ids.length);
        }
        const match = (label, test) => option(label,members.filter(test).map(m => m.id));
        if (smart) {
            show('Smart Selection', `<p>Add matching members across all filters. Existing selections stay checked.</p>
                <div class="fm-batch-options">
                ${match('Active members',m=>!m.archived)}${match('Archived members',m=>m.archived)}
                ${match('Without a group',m=>!m.group_ids.length)}
                ${match('With scheduled meals',m=>m.meal_count>0)}${match('Without scheduled meals',m=>!m.meal_count)}
                ${match('Custom portions',m=>m.default_portion!==1)}</div>
                ${groups.length?`<strong>By group</strong><div class="fm-batch-options">${groups.map(g=>
                    match(g.name+(g.archived?' (Archived)':''),m=>m.group_ids.includes(g.id))).join('')}</div>`:''}`,
                button('more','Back'));
            return;
        }
        show('Member actions', `<strong>${count} active · ${rows.length-count} archived selected</strong>
            <div class="fm-batch-options">
            ${button('groups','Manage Groups',!count)}${button('portions','Adjust Default Portions',!count)}
            ${button('archive','Archive Selected Members',!count)}
            ${button('restore','Restore Selected Members',count===rows.length)}</div>
            <strong>Selection tools</strong>
            <div class="fm-batch-options">
            ${option('Select All',members.map(m=>m.id))}${option('Select Visible',visible().map(key))}
            ${option('Select Filtered',cards().map(key))}${button('smart','Smart Selection')}
            ${button('clear','Clear Selection',!rows.length)}</div>
            <p>All includes archived members and hidden results. Visible selects cards on screen. Filtered includes every match.</p>`,cancel);
    }

    const actionLabel = {groups:'Manage Groups', portions:'Adjust Portions', archive:'Archive Members', restore:'Restore Members'};
    const reviewButton = () => cancel+button('review','Review Changes',false,true);
    function begin(action) {
        const rows = chosen();
        const eligible = rows.filter(m => m.archived === (action==='restore'));
        if (!eligible.length) return;
        draft = {action, rows, eligible, dirty:false, mode:'add', groupChanges:new Map(), query:'',
            portions:eligible.map(m=>String(m.default_portion)), common:'1'};
        if (action==='groups') editGroups();
        else if (action==='portions') editPortions();
        else review();
    }
    function editGroups() {
        const {eligible, groupChanges, mode, query} = draft;
        const groups = state().groups.filter(g => !g.archived);
        show('Manage Groups', `<p>${names(eligible)}</p>
            <label>Membership action<select data-fm-mode>
                <option value="add">Add to Groups</option>
                <option value="remove">Remove from Groups</option>
                <option value="replace">Replace Group Memberships</option>
            </select></label>
            <p>${mode==='replace'?'Checked groups apply to everyone. Uncheck to remove. Mixed groups stay unchanged until edited.':
                mode==='add'?'Check groups to add missing memberships.':'Uncheck groups to remove memberships.'}
                Archived groups stay unchanged.</p>
            <input type="search" placeholder="Search groups" aria-label="Search groups">
            <div class="fm-batch-options">${groups.map((g,i)=>{
                const count = eligible.filter(m => m.group_ids.includes(g.id)).length;
                return `<label><input type="checkbox" data-group-index="${i}" data-count="${count}">
                    <span>${esc(g.name)}</span><small>${count} of ${eligible.length}</small></label>`;
            }).join('')}</div>
            <p data-no-groups>No matching active groups.</p>
            <button type="button" data-family-manage-groups>＋ Create or manage groups</button>`,reviewButton());
        const select = body.querySelector('select');
        select.value = mode;
        select.onchange = () => {
            if (draft.dirty && !window.confirm('Discard the pending group changes and switch actions?')) {
                select.value = draft.mode;
                return;
            }
            draft.mode = select.value;
            groupChanges.clear();
            draft.dirty = false;
            editGroups();
        };
        const boxes = [...body.querySelectorAll('[data-group-index]')];
        const update = () => {
            draft.dirty = groups.some(g => groupChanges.has(g.id));
            footer.querySelector('[data-fm-action=review]').disabled = !draft.dirty;
        };
        for (const box of boxes) {
            const g = groups[box.dataset.groupIndex], count = Number(box.dataset.count);
            const mixed = count>0 && count<eligible.length;
            const initial = mode==='remove' ? count>0 : count===eligible.length;
            box.checked = groupChanges.get(g.id) ?? initial;
            box.indeterminate = mixed && !groupChanges.has(g.id);
            box.disabled = mode==='add' && count===eligible.length || mode==='remove' && count===0;
            box.onchange = () => {
                if (box.checked===initial && (mode!=='replace' || !mixed)) {
                    groupChanges.delete(g.id);
                    box.indeterminate = mixed;
                } else groupChanges.set(g.id,box.checked);
                update();
            };
        }
        update();
        const search = body.querySelector('input[type=search]');
        search.value = query;
        search.oninput = () => {
            draft.query = search.value;
            for (const box of boxes) box.parentElement.hidden = !groups[box.dataset.groupIndex].name
                .toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase());
            body.querySelector('[data-no-groups]').hidden = boxes.some(box=>!box.parentElement.hidden);
        };
        search.oninput();
    }
    groupDialog.addEventListener('close', () => {
        if (dialog.open && draft?.action==='groups' && body.querySelector('[data-fm-mode]')) {
            editGroups();
            body.querySelector('[data-family-manage-groups]').focus({preventScroll:true});
        }
    });

    const display = n => Number(n.toPrecision(14));
    const sum = values => display(values.reduce((a,b)=>a+Number(b),0));
    const valid = value => Number.isFinite(Number(value)) && Number(value)>0;
    const stepper = index => `<div class="fm-stepper">
        <button type="button" data-step="-0.25" aria-label="Decrease portion">−</button>
        <input type="number" min="0" step="any" inputmode="decimal" data-portion-index="${index}">
        <button type="button" data-step="0.25" aria-label="Increase portion">+</button></div>`;
    function editPortions() {
        const {eligible, portions} = draft;
        const previous = sum(eligible.map(m=>m.default_portion));
        show('Adjust Portions', `<p>Default servings apply to future meal plans. Existing scheduled portions stay unchanged.</p>
            <div class="fm-portion-line">${stepper(-1)}${button('all-portions','Apply to All')}</div>
            ${eligible.map((m,i)=>`<div class="fm-portion-line"><div><strong>${esc(m.name)}</strong>
                <p>Current · ${m.default_portion}</p></div>${stepper(i)}</div>`).join('')}
            <strong data-portion-total role="status"></strong>`,reviewButton());
        const inputs = [...body.querySelectorAll('[data-portion-index]')];
        const applyAll = body.querySelector('[data-fm-action=all-portions]');
        function update() {
            const ready = portions.every(valid) && Number.isFinite(sum(portions));
            applyAll.disabled = !valid(draft.common);
            draft.dirty = eligible.some((m,i)=>Number(portions[i])!==m.default_portion);
            footer.querySelector('[data-fm-action=review]').disabled = !ready || !draft.dirty;
            body.querySelector('[data-portion-total]').textContent = ready ?
                `Total servings · ${previous} → ${sum(portions)}` : 'Enter a positive portion for everyone.';
        }
        for (const input of inputs) {
            const index = Number(input.dataset.portionIndex);
            input.value = index<0 ? draft.common : portions[index];
            input.setAttribute('aria-label',index<0?'Shared default portion':'Proposed portion for '+eligible[index].name);
            input.parentElement.setAttribute('role','group');
            input.parentElement.setAttribute('aria-label',input.getAttribute('aria-label'));
            input.oninput = () => {
                if (index<0) draft.common = input.value;
                else portions[index] = input.value;
                input.setAttribute('aria-invalid',String(!valid(input.value)));
                update();
            };
            for (const step of input.parentElement.querySelectorAll('button')) step.onclick = () => {
                const current = Number(input.value);
                const next = current+Number(step.dataset.step);
                if (next>0) {
                    input.value = display(next);
                    input.oninput();
                }
            };
        }
        applyAll.onclick = () => {
            for (const input of inputs.slice(1)) input.value = draft.common;
            portions.fill(draft.common);
            for (const input of inputs) input.removeAttribute('aria-invalid');
            update();
        };
        update();
    }

    function review() {
        const {action, eligible, rows, portions, mode, groupChanges} = draft;
        const {groups} = state();
        const activeGroups = groups.filter(g=>!g.archived);
        const memberships = ids => names(groups.filter(g=>ids.includes(g.id))) || 'No groups';
        const field = {groups:'group_ids', portions:'default_portion'}[action] || 'archived';
        const changes = [], unchanged = [];
        const skipped = rows.filter(m=>!eligible.includes(m));
        const items = eligible.map((m,i)=>{
            const expected = m[field];
            let value, info;
            if (action==='groups') {
                const added = activeGroups.filter(g=>groupChanges.get(g.id)===true && !expected.includes(g.id));
                const removed = activeGroups.filter(g=>groupChanges.get(g.id)===false && expected.includes(g.id));
                value = expected.filter(id=>!removed.some(g=>g.id===id)).concat(added.map(g=>g.id));
                if (added.length || removed.length) {
                    info = `<p>${memberships(expected)} → ${memberships(value)}</p>`;
                }
            } else if (action==='portions') {
                value = Number(portions[i]);
                info = `<p>${expected} → ${value} servings</p>`;
            } else {
                value = action==='archive';
                info = value?'<p>Active → Archived</p>':'<p>Archived → Active</p>';
            }
            if (expected===value || !info) { unchanged.push(m); return ''; }
            changes.push({id:m.id,expected,value});
            return `<div class="fm-impact"><strong>${esc(m.name)}</strong>${info}</div>`;
        }).join('');
        const confirm = action==='archive' || mode==='replace';
        const label = action==='groups' ? {add:'Add to Groups',remove:'Remove from Groups',
            replace:'Replace Group Memberships'}[mode] : actionLabel[action];
        const hidden = rows.length-cards().filter(row=>selected.has(key(row))).length;
        show('Review Changes', `<strong>${label} · ${rows.length} selected${hidden?' · '+hidden+' hidden':''}</strong>
            <p>${changes.length} changing · ${unchanged.length} unchanged · ${skipped.length} skipped</p>
            <div>${items}</div>
            ${unchanged.length?`<p>Unchanged · ${names(unchanged)}</p>`:''}
            ${skipped.length?`<p>Skipped · ${names(skipped)} (${action==='restore'?'already active':'archived'})</p>`:''}
            ${action==='portions'?`<strong>Total servings · ${sum(eligible.map(m=>m.default_portion))} → ${sum(portions)}</strong>`:''}
            <p>Existing meals and scheduled portions will stay unchanged.${action==='archive'?' Archived members can be restored for future meals.':''}</p>
            ${confirm?`<label class="fm-confirm"><input type="checkbox" required>
                ${action==='archive'?'Confirm archiving the listed members':'Confirm replacing these group memberships'}</label>`:''}`,
            button('back',field==='archived'?'Back':'Back to Editing')+button('save','Save Changes',confirm || !changes.length,true));
        const save = footer.querySelector('[data-fm-action=save]');
        const box = body.querySelector('input');
        if (box) box.onchange = () => save.disabled = !changes.length || !box.checked;
        save.onclick = async () => {
            if (save.disabled || !available()) return;
            try {
                await saveBatch({field, changes});
            } catch (error) {
                const alert = body.querySelector('.fm-error');
                alert.textContent = error.message;
                alert.hidden = false;
                alert.scrollIntoView({block:'nearest'});
            }
        };
    }

    function action(event) {
        const cmd = event.target.closest('[data-fm-action]')?.dataset.fmAction;
        if (!cmd || !active()) return;
        if (cmd==='cancel') return finish();
        if (cmd==='more' || cmd==='smart') return menu(cmd==='smart');
        if (cmd==='clear' || cmd.startsWith('pick-')) {
            if (cmd==='clear') {
                directory.clear();
            } else for (const id of choices[Number(cmd.slice(5))-1]) selected.add(id);
            dialog.close();
            sync();
            return;
        }
        if (actionLabel[cmd]) return begin(cmd);
        if (cmd==='review') return review();
        if (cmd==='back') {
            if (draft.action==='groups') return editGroups();
            if (draft.action==='portions') return editPortions();
            dialog.close();
        }
    }
    for (const el of [dialog,bar]) el.addEventListener('click',action);
    dialog.addEventListener('close', () => {
        if (state().shown && !dialog.open) {
            draft = null;
            body.replaceChildren();
            footer.replaceChildren();
        }
        window.workspaceHistory?.update();
    });
    function hide() {
        bar.hidden = true;
        if (picking && !dialog.open) finish();
        root.style.removeProperty('--fm-gap');
        window.workspaceHistory?.update();
    }
    return {sync, finish, preserve, hide, dialog, get dirty() { return !!draft?.dirty; }};
}
