// Group selection edits the same member group_ids as Family Members.
function createFamilyGroupSelection({root, host, list, state, save}) {
    const start = host.querySelector('[data-fg-select]');
    const search = host.querySelector('[data-fg-search]');
    const filter = host.querySelector('[data-fg-filter]');
    const scroller = host.querySelector('.fm-body');
    const bar = host.querySelector('.fg-bar');
    const dialog = root.querySelector('#familyGroupSelection');
    const title = dialog.querySelector('h2');
    const body = dialog.querySelector('.fm-body');
    const footer = dialog.querySelector('footer');
    const selected = new Set();
    const key = row => row.dataset.familyGroupId;
    const rows = () => [...list.children];
    const cards = () => rows().filter(row => !row.hidden);
    const chosen = () => state().groups.filter(group => selected.has(group.id));
    const canChange = adding => {
        const groups = chosen().filter(g=>!g.archived);
        return state().members.some(m=>!m.archived && groups.some(g=>m.group_ids.includes(g.id)!==adding));
    };
    const quantity = (n, noun) => n+' '+noun+(n===1?'':'s');
    const available = () => host.open && !dialog.open && state().shown && !state().busy;
    const active = () => picking && available();
    let picking = false, draft, choices;
    const directory = bindFamilyDirectory({
        list, selector:'[data-family-group-id]', links:'[data-fg-pick]', selected, cards, key, scroller,
        // An editor or member selection dialog can remain open beneath Manage Groups.
        blocked: () => !available(), active, available, cancel:finish,
        sync: () => { picking = true; sync(); },
    });

    // Native mobile keyboards can shrink the visual viewport without resizing the document.
    function fit() {
        if (!host.open) return;
        const viewport = window.visualViewport;
        const top = viewport?.offsetTop || 0;
        const nav = document.querySelector('.app-mobile-bottom-nav');
        const bottom = nav?.getClientRects().length ? nav.getBoundingClientRect().top : innerHeight;
        root.style.setProperty('--fg-top',top+'px');
        root.style.setProperty('--fg-bottom',
            Math.max(0,innerHeight-bottom,innerHeight-top-(viewport?.height || innerHeight))+'px');
    }
    host.addEventListener('toggle',fit);
    window.addEventListener('resize',fit);
    window.visualViewport?.addEventListener('resize',fit);
    window.visualViewport?.addEventListener('scroll',fit);
    function visible() {
        const view = scroller.getBoundingClientRect();
        return cards().filter(row => {
            const box = row.getBoundingClientRect();
            return box.bottom > view.top && box.top < view.bottom;
        });
    }
    function sync() {
        const {groups, members} = state();
        const counts = new Map();
        for (const member of members) {
            for (const id of member.group_ids) counts.set(id, (counts.get(id) || 0)+1);
        }
        const query = search.value.trim().toLocaleLowerCase();
        const lookup = new Map(groups.map(g=>[g.id,g]));
        let hidden = selected.size, matches = 0;
        for (const row of rows()) {
            const group = lookup.get(key(row)), checked = selected.has(group.id);
            row.hidden = !group.name.toLocaleLowerCase().includes(query) ||
                (filter.value !== 'all' && group.archived !== (filter.value === 'archived'));
            if (!row.hidden) {
                matches++;
                if (checked) hidden--;
            }
            const count = counts.get(group.id) || 0;
            row.querySelector('[data-fg-count]').textContent = quantity(count,'member');
            row.classList.toggle('fm-selected',checked);
            const box = row.querySelector('[data-fg-pick]');
            box.hidden = !picking;
            box.setAttribute('aria-checked',String(checked));
            box.setAttribute('aria-label','Select '+group.name);
            const name = row.querySelector('.fg-name');
            name.textContent = group.name;
            name.hidden = !picking;
            row.querySelector('.fg-edit').inert = picking;
        }
        host.querySelector('[data-fg-empty]').hidden = !groups.length || !!matches;
        host.querySelector('.fg-filters').hidden = !groups.length;
        start.disabled = !groups.length || state().busy;
        start.setAttribute('aria-pressed',String(picking));
        host.classList.toggle('fg-picking',picking);
        host.querySelector('footer').hidden = picking;
        bar.hidden = !picking;
        if (!picking) return;
        bar.querySelector('strong').textContent = selected.size+' selected'+(hidden?' · '+hidden+' hidden':'');
        const archivedOnly = selected.size && chosen().every(g=>g.archived);
        const main = bar.querySelector('.fm-primary');
        main.dataset.fg = archivedOnly ? 'restore' : 'add';
        main.textContent = archivedOnly ? 'Restore Groups' : 'Add Members';
        main.disabled = !archivedOnly && !canChange(true);
        bar.querySelector('[data-fg=remove]').disabled = !canChange(false);
    }
    function reset() {
        picking = false;
        draft = null;
        directory.clear();
        search.value = '';
        filter.value = 'all';
        scroller.style.removeProperty('--fg-tail');
        sync();
        scroller.scrollTop = 0;
    }
    function finish() {
        const anchor = visible().find(row=>key(row)===directory.anchor) || visible()[0];
        const top = anchor?.getBoundingClientRect().top;
        directory.clear();
        picking = false;
        sync();
        // When the footer shrinks at the end of the list, retain enough space to avoid a jump.
        scroller.style.removeProperty('--fg-tail');
        const y = scroller.scrollTop + (anchor ? anchor.getBoundingClientRect().top-top : 0);
        const gap = Math.ceil(y + scroller.clientHeight - scroller.scrollHeight);
        if (gap>0) scroller.style.setProperty('--fg-tail',gap+'px');
        scroller.scrollTop = y;
        start.focus({preventScroll:true});
    }
    scroller.addEventListener('scroll',()=>{
        const tail = parseFloat(scroller.style.getPropertyValue('--fg-tail'));
        if (tail && scroller.scrollHeight-scroller.clientHeight-scroller.scrollTop >= tail)
            scroller.style.removeProperty('--fg-tail');
    },{passive:true});
    start.onclick = () => {
        if (!available()) return;
        if (picking) return finish();
        picking = true;
        sync();
    };
    search.oninput = filter.onchange = () => {
        scroller.style.removeProperty('--fg-tail');
        sync();
    };

    const esc = value => value.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
    const names = items => items.map(item=>esc(item.name)).join(', ');
    const button = (cmd,label,disabled=false,primary=false) =>
        `<button type="button" data-fg="${cmd}" class="${primary?'fm-primary':''}" ${disabled?'disabled':''}>${label}</button>`;
    const cancel = '<button type="button" data-fm-close>Cancel</button>';
    function show(heading,content,actions) {
        title.textContent = heading;
        body.innerHTML = content+'<p class="fm-error" role="alert" hidden></p>';
        footer.innerHTML = actions;
        if (!dialog.open) dialog.showModal();
        body.scrollTop = 0;
        title.focus({preventScroll:true});
    }
    const labels = {add:'Add Members',remove:'Remove Members',archive:'Archive Groups',restore:'Restore Groups'};
    function more(smart=false) {
        const {groups,members} = state();
        const count = chosen().filter(g=>!g.archived).length;
        choices = [];
        const option = (label,ids) => button('pick-'+choices.push(ids),
            `${label} <span class="fm-count">${ids.length}</span>`,!ids.length);
        if (smart) {
            const occupied = new Set(members.flatMap(m=>m.group_ids));
            const match = (label,test) => option(label,groups.filter(test).map(g=>g.id));
            show('Smart Selection',`<p>Add groups across all filters. Existing selections stay checked.</p>
                <div class="fm-batch-options">
                ${match('Active Groups',g=>!g.archived)}${match('Archived Groups',g=>g.archived)}
                ${match('Empty Groups',g=>!occupied.has(g.id))}${match('Groups With Members',g=>occupied.has(g.id))}
                </div><p>Member counts include archived members.</p>`,button('more','Back'));
        } else {
            show('Group actions',`<strong>${count} active · ${selected.size-count} archived selected</strong>
                <div class="fm-batch-options">
                ${button('add',labels.add,!canChange(true))}${button('remove',labels.remove,!canChange(false))}
                ${button('archive','Archive Selected Groups',!count)}
                ${button('restore','Restore Selected Groups',count===selected.size)}</div>
                <strong>Selection tools</strong><div class="fm-batch-options">
                ${option('Select All',groups.map(g=>g.id))}${option('Select Visible',visible().map(key))}
                ${option('Select Filtered',cards().map(key))}${button('smart','Smart Selection')}
                ${button('clear','Clear Selection',!selected.size)}</div>
                <p>All includes hidden and archived groups. Visible selects rows on screen. Filtered includes every match.</p>`,cancel);
        }
    }

    function begin(action) {
        const groups = chosen(), eligible = groups.filter(g=>g.archived === (action==='restore'));
        if (!eligible.length) return;
        draft = {action,groups,eligible,touched:new Set(),query:''};
        if (action==='archive' || action==='restore') return review();
        const adding = action==='add';
        draft.people = state().members.map(member=>{
            const count = eligible.filter(g=>member.group_ids.includes(g.id)).length;
            const enabled = !member.archived && (adding ? count<eligible.length : count>0);
            return {member,count,enabled};
        });
        picker();
    }
    function picker() {
        const {action,people,eligible,touched} = draft, adding = action==='add';
        const archived = draft.groups.length-eligible.length;
        const options = people.map(({member,count,enabled},i)=>{
            const initials = member.name.trim().split(/\s+/).slice(0,2).map(n=>[...n][0]).join('').toUpperCase();
            return `<label class="fg-person">
                <span class="fm-avatar" aria-hidden="true">${esc(initials)}</span>
                <span>${esc(member.name)}<small>${member.archived?'Archived · ':''}${count} of ${quantity(eligible.length,'group')}</small></span>
                <input type="checkbox" data-fg-person="${i}" ${enabled?'':'disabled'}>
            </label>`;
        }).join('');
        show(labels[action],`<strong>${names(eligible)}</strong>
            <p>${adding?'Check a member to add missing memberships.':'Uncheck a member to remove existing memberships.'}
            Mixed memberships stay unchanged until edited.${archived?' Skipping '+quantity(archived,'archived group')+'.':''}</p>
            <input type="search" aria-label="Search members" placeholder="Search members">
            <div class="fg-tools">${button('eligible','Select All Eligible') }${button('reset','Clear Selection')}</div>
            <div class="fg-people">${options}</div>
            <p data-fg-none>${people.length?'No matching members.':'Add family members before assigning groups.'}</p>
            <p role="status" data-fg-summary></p>`,cancel+button('review','Review Changes',true,true));
        const boxes = [...body.querySelectorAll('[data-fg-person]')];
        const searchPeople = body.querySelector('input[type=search]');
        searchPeople.value = draft.query;
        function update() {
            let visibleCount=0, hiddenCount=0;
            boxes.forEach((box,i)=>{
                const {member,count}=people[i];
                const changed = touched.has(member.id);
                box.checked = changed ? adding : (adding ? count===eligible.length : count>0);
                box.indeterminate = !changed && count>0 && count<eligible.length;
                const label = box.closest('label');
                label.classList.toggle('fm-selected',changed);
                label.hidden = !member.name.toLocaleLowerCase().includes(draft.query.trim().toLocaleLowerCase());
                if (!label.hidden) visibleCount++;
                else if (changed) hiddenCount++;
            });
            body.querySelector('[data-fg-none]').hidden = !!visibleCount;
            body.querySelector('[data-fg-summary]').textContent = touched.size+' changing'+(hiddenCount?' · '+hiddenCount+' hidden':'');
            footer.querySelector('[data-fg=review]').disabled = !touched.size;
            body.querySelector('[data-fg=reset]').disabled = !touched.size;
            body.querySelector('[data-fg=eligible]').disabled = !people.some(p=>p.enabled && !touched.has(p.member.id));
        }
        for (const box of boxes) box.onchange = () => {
            const {member} = people[box.dataset.fgPerson];
            if (box.checked===adding) touched.add(member.id);
            else touched.delete(member.id);
            update();
        };
        searchPeople.oninput = () => { draft.query = searchPeople.value; update(); };
        body.querySelector('[data-fg=eligible]').onclick = () => {
            for (const p of people) if (p.enabled) touched.add(p.member.id);
            update();
        };
        body.querySelector('[data-fg=reset]').onclick = () => { touched.clear(); update(); };
        update();
    }

    function review() {
        const {action,groups,eligible,touched,people}=draft;
        const archive = action==='archive', adding = action==='add';
        const skipped = groups.filter(g=>!eligible.includes(g));
        const hidden = groups.length-cards().filter(row=>selected.has(key(row))).length;
        const reviewed = eligible.map(({id,name})=>({id,name}));
        let details, payload;
        if (people) {
            const changing = people.filter(p=>touched.has(p.member.id)).map(p=>p.member);
            const ids = new Set(eligible.map(g=>g.id));
            const changes = changing.map(({id,group_ids:expected})=>({
                id, expected, value:adding ? [...new Set([...expected,...ids])] : expected.filter(x=>!ids.has(x)),
            }));
            payload = {field:'group_ids',changes,reviewed_groups:reviewed};
            let total=0;
            const impacts = eligible.map(group=>{
                const existing = state().members.filter(m=>m.group_ids.includes(group.id));
                const affected = changing.filter(m=>m.group_ids.includes(group.id)!==adding);
                total += affected.length;
                const after = existing.length + (adding?1:-1)*affected.length;
                return `<div class="fm-impact"><strong>${esc(group.name)}</strong>
                    <p>${existing.length} → ${quantity(after,'member')}</p>
                    ${affected.length?`<p>${adding?'＋':'−'} ${names(affected)}</p>`:'<p>Unchanged</p>'}</div>`;
            }).join('');
            const archived = people.filter(p=>p.member.archived).map(p=>p.member);
            const unchanged = changing.length*eligible.length-total;
            details = `<p>${quantity(changes.length,'member')} changing · ${quantity(total,'membership')} ${adding?'added':'removed'}
                · ${unchanged} unchanged</p>${impacts}
                ${archived.length?`<p>Skipped archived members · ${names(archived)}</p>`:''}
                <p>All other memberships stay unchanged.</p>`;
        } else {
            payload = {archived:archive,changes:reviewed};
            const affected = state().members.filter(m=>eligible.some(g=>m.group_ids.includes(g.id)));
            details = `<p>${quantity(eligible.length,'group')} changing · memberships preserved for ${quantity(affected.length,'member')}</p>
                ${eligible.map(g=>`<div class="fm-impact"><strong>${esc(g.name)}</strong>
                <p>${archive?'Active → Archived':'Archived → Active'}</p></div>`).join('')}
                <p>${archive?'Archived groups will be hidden from new meal plans.':'Restored groups will be available for new meal plans.'}</p>`;
        }
        show('Review Changes',`<strong>${labels[action]} · ${groups.length} selected${hidden?' · '+hidden+' hidden':''}</strong>
            ${details}
            ${skipped.length?`<p>Skipped (${action==='restore'?'already active':'archived'}) · ${names(skipped)}</p>`:''}
            <p>Existing scheduled meals and portions will stay unchanged.</p>
            ${archive?'<label class="fm-confirm"><input type="checkbox">Confirm archiving these groups</label>':''}`,
            button('back',people?'Back to Editing':'Back')+button('save','Save Changes',archive,true));
        const submit = footer.querySelector('[data-fg=save]');
        const confirm = body.querySelector('.fm-confirm input');
        if (confirm) confirm.onchange = () => submit.disabled = !confirm.checked;
        submit.onclick = async () => {
            if (state().busy || submit.disabled) return;
            const alert = body.querySelector('.fm-error');
            alert.hidden = true;
            try {
                await save(payload, !people);
                dialog.close();
                finish();
            } catch (error) {
                alert.textContent = error.message;
                alert.hidden = false;
                alert.scrollIntoView({block:'nearest'});
                submit.focus({preventScroll:true});
            }
        };
    }

    function handle(event) {
        const cmd = event.target.closest('[data-fg]')?.dataset.fg;
        if (!cmd || state().busy || !picking) return;
        if (cmd==='cancel') return finish();
        if (cmd==='more' || cmd==='smart') return more(cmd==='smart');
        if (cmd==='clear' || cmd.startsWith('pick-')) {
            if (cmd==='clear') directory.clear();
            else for (const id of choices[Number(cmd.slice(5))-1]) selected.add(id);
            dialog.close();
            sync();
        } else if (Object.hasOwn(labels,cmd)) begin(cmd);
        else if (cmd==='review') review();
        else if (cmd==='back') {
            if (draft.people) return picker();
            draft = null;
            more();
        }
    }
    for (const el of [bar,dialog]) el.addEventListener('click',handle);
    dialog.addEventListener('close',()=>{
        if (state().shown && !dialog.open) {
            draft=null;
            body.replaceChildren();
            footer.replaceChildren();
        }
    });
    host.addEventListener('close',()=>window.workspaceHistory?.update());
    return {dialog,reset,sync,get dirty() { return !!draft?.touched.size; }};
}
