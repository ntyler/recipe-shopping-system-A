/* Family Members uses the same scoped records as the Meal Planner. */
(() => {
    'use strict';
    const root = document.querySelector('[data-family-members-page]');
    if (!root) return;
    const find = selector => root.querySelector(selector);
    const clone = selector => find(selector).content.firstElementChild.cloneNode(true);
    const search = find('[data-family-search]');
    const groupFilter = find('[data-family-group-filter]');
    const list = find('[data-family-rows]');
    const editor = find('#familyEditor');
    const bulk = find('#familyBulk');
    const groupDialog = find('#familyGroups');
    const createGroup = find('[data-family-group-create]');
    const groupRows = find('[data-family-groups]');
    const bulkRows = find('[data-family-bulk-rows]');
    const tabs = [...root.querySelectorAll('[data-family-filter]')];
    const hint = find('#familyMealHelp');
    const clean = value => String(value ?? '').trim().replace(/\s+/g, ' ');
    const initialStatus = new URLSearchParams(location.search).get('status');
    let filter = ['active', 'all', 'archived'].includes(initialStatus) ? initialStatus : 'active';
    let members = [], groups = [], editing, opener, hintAnchor;
    let initialized = false, stale = false, busy = false, loadFailed = false;
    let suspended = [];
    const accountSync = root.hasAttribute('data-family-sync');
    const channel = accountSync && typeof BroadcastChannel === 'function'
        ? new BroadcastChannel('ai-pantry-family-members') : null;
    let shown = false, refreshing = false, refreshPending = false, generation = 0;
    const profile = member => ({
        name: member?.name || '', first_name: member?.first_name || '', last_name: member?.last_name || '',
        default_portion: member?.default_portion ?? 1,
    });

    function message(node, value = '', error = false) {
        node.textContent = value;
        node.hidden = !value;
        node.classList.toggle('is-error', error);
        if (error) node.scrollIntoView({block: 'nearest'});
    }
    const status = (value, error) => message(find('[data-family-status]'), value, error);

    function renderCard(member) {
        const card = clone('#familyMemberCard');
        card.dataset.familyMemberId = member.id;
        const full = clean([member.first_name, member.last_name].filter(Boolean).join(' '));
        const words = (full || clean(member.name)).split(' ');
        const initials = words.length > 1 ? [words[0], words.at(-1)] : words;
        card.querySelector('.fm-avatar').textContent = initials.map(word => [...word][0]).join('').toLocaleUpperCase();
        const name = card.querySelector('[data-family-name]');
        name.textContent = member.name;
        name.setAttribute('aria-label', 'Edit ' + member.name);
        const detail = card.querySelector('.fm-full-name');
        detail.hidden = !full || full.toLocaleLowerCase() === clean(member.name).toLocaleLowerCase();
        detail.textContent = full;
        card.querySelector('.fm-actions').setAttribute('aria-label', 'Actions for ' + member.name);
        setBadge(card, member.archived);
        const chips = card.querySelector('.fm-chips');
        for (const group of groups.filter(g => member.group_ids?.includes(g.id))) {
            const chip = document.createElement('span');
            chip.className = 'family-members-group-chip';
            chip.textContent = group.name + (group.archived ? ' (Archived)' : '');
            chips.append(chip);
        }
        chips.hidden = !chips.childElementCount;
        const portion = member.default_portion ?? 1, meals = member.meal_count || 0;
        card.querySelector('[data-portion]').textContent = portion + (portion === 1 ? ' serving' : ' servings');
        card.querySelector('[data-meals]').textContent = meals + (meals === 1 ? ' scheduled meal' : ' scheduled meals');
        return card;
    }

    function setBadge(row, archived) {
        const badge = row.querySelector('.fm-badge');
        badge.textContent = archived ? 'Archived' : 'Active';
        badge.classList.toggle('is-archived', !!archived);
    }

    function render() {
        dismissOverlays();
        const active = members.filter(m => !m.archived).length;
        find('[data-family-total]').textContent = members.length;
        find('[data-family-active]').textContent = active;
        find('[data-family-archived]').textContent = members.length - active;
        for (const tab of tabs) tab.setAttribute('aria-pressed', String(tab.dataset.familyFilter === filter));

        const query = clean(search.value).toLocaleLowerCase();
        const group = groupFilter.value;
        const filtered = !!query || group !== 'all';
        find('[data-family-clear]').hidden = !filtered;
        const visible = members.filter(member => {
            if (filter !== 'all' && !!member.archived !== (filter === 'archived')) return false;
            if (group === 'ungrouped' ? member.group_ids?.length : group !== 'all' && !member.group_ids?.includes(group)) return false;
            return clean([member.name, member.first_name, member.last_name].join(' ')).toLocaleLowerCase().includes(query);
        });
        list.replaceChildren(...visible.map(renderCard));
        list.hidden = !visible.length;
        selection.sync();
        const empty = find('[data-family-empty]');
        empty.hidden = visible.length > 0 || busy || (loadFailed && !members.length);
        if (empty.hidden) return;
        const [copy, action, label] = filtered
            ? ['No family members match your search.', 'clear', 'Clear filters']
            : filter === 'archived' ? ['You have no archived family members.', 'all', 'View all members']
            : members.length ? ['All family members are archived.', 'archived', 'View archived members']
            : ['Add your first family member to start planning household meals.', 'add', 'Add Member'];
        empty.querySelector('p').textContent = copy;
        const button = empty.querySelector('button');
        button.textContent = label;
        button.dataset.familyEmptyAction = action;
        if (filtered) find('[data-family-clear]').hidden = true;
    }

    function syncGroups() {
        const selected = groupFilter.value;
        groupFilter.replaceChildren(new Option('All groups', 'all'), new Option('Ungrouped', 'ungrouped'),
            ...groups.map(g => new Option(g.name + (g.archived ? ' (Archived)' : ''), g.id)));
        if ([...groupFilter.options].some(item => item.value === selected)) groupFilter.value = selected;
        find('[data-family-group-count]').textContent = groups.length;
    }

    function resetFilters(next = filter) {
        search.value = '';
        groupFilter.value = 'all';
        filter = next;
    }

    function invalidatePlanner() {
        const planner = document.querySelector('#mealPlannerPage');
        if (planner) planner.dataset.mealPlannerStale = '1';
    }

    async function request(suffix = '', options = {}, forGroups = false) {
        const raw = (forGroups ? root.dataset.groupsApiUrl : root.dataset.apiUrl) + suffix;
        const url = window.withCanonicalViewerUserId?.(raw) || raw;
        const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', ...options});
        const data = await response.json().catch(() => null);
        if (response.status === 409) {
            requestRefresh();
            throw new Error('Another device changed these details. Close and reopen the editor to review the latest values.');
        }
        if (!response.ok || !data?.ok) throw new Error(data?.error || 'Couldn’t update family members. Please try again.');
        if (options.method) {
            invalidatePlanner();
            channel?.postMessage('changed');
        }
        return data;
    }

    // A background read must never replace an editor, steal focus, or undo a newer save.
    function canRefresh() {
        return shown && !document.hidden && !root.hidden && !busy && !suspended.length &&
            !root.querySelector('dialog[open], .fm-menu:popover-open');
    }

    function requestRefresh() {
        if (!accountSync || !initialized) return;
        refreshPending = true;
        refreshIfReady();
    }

    async function refreshIfReady() {
        if (!refreshPending || refreshing || !canRefresh()) return;
        refreshing = true;
        refreshPending = false;
        const started = generation;
        try {
            const data = await request('?include_archived=true');
            if (!canRefresh() || generation !== started) {
                refreshPending = true;
                return;
            }
            if (!Array.isArray(data.members) || !Array.isArray(data.groups)) return;
            if (!loadFailed && JSON.stringify(members) === JSON.stringify(data.members) &&
                JSON.stringify(groups) === JSON.stringify(data.groups)) return;
            const focused = document.activeElement;
            const id = focused.closest('[data-family-member-id]')?.dataset.familyMemberId;
            members = data.members;
            groups = data.groups;
            stale = loadFailed = false;
            invalidatePlanner();
            selection.preserve(() => {
                syncGroups();
                status('Family members refreshed.');
                render();
            });
            if (id) {
                const card = [...list.children].find(row => row.dataset.familyMemberId === id);
                const selector = focused.matches('[data-family-pick]') ? '[data-family-pick]' :
                    focused.matches('.fm-actions') ? '.fm-actions' : '[data-family-name]';
                (card?.querySelector(selector) || search).focus({preventScroll: true});
            }
        } catch {
            // Keep the last working list during a connection interruption.
        } finally {
            refreshing = false;
            if (refreshPending) refreshIfReady();
        }
    }

    function setBusy(value, dialog) {
        busy = value;
        if (value) generation++;
        else if (refreshPending) queueMicrotask(refreshIfReady);
        list.setAttribute('aria-busy', String(value));
        selection.sync();
        for (const button of root.querySelectorAll('[data-family-add], [data-family-refresh], [data-family-add-bulk], .fm-manage')) {
            button.disabled = value;
        }
        if (dialog) {
            dialog.setAttribute('aria-busy', String(value));
            dialog.querySelector('.fm-body').inert = value;
            dialog.querySelectorAll('header button, footer button').forEach(button => { button.disabled = value; });
        }
    }

    async function load(initial = false) {
        if (busy || hasChanges()) return;
        setBusy(true);
        find('[data-family-empty]').hidden = true;
        status('Loading family members…');
        try {
            const data = await request('?include_archived=true');
            if (!Array.isArray(data.members)) throw new Error('Unable to load family members. Please try again.');
            members = data.members;
            if (Array.isArray(data.groups)) groups = data.groups;
            stale = loadFailed = false;
            status(initial ? '' : 'Family members refreshed.');
        } catch (error) {
            stale = loadFailed = true;
            status(error.message, true);
        } finally {
            setBusy(false);
            syncGroups();
            render();
        }
    }

    async function save({id, body, dialog, errorNode, forGroups, bulkAdd}, onSuccess) {
        if (busy) return;
        if (errorNode) message(errorNode);
        status('');
        const focused = document.activeElement;
        setBusy(true, dialog);
        const suffix = bulkAdd ? '/bulk' : id ? '/' + encodeURIComponent(id) : '';
        if (id) {
            const original = (forGroups ? groups : members).find(item => item.id === id);
            const expected = Object.fromEntries(Object.keys(body).map(key => [key, original[key]]));
            body = {...body, expected};
        }
        let data;
        try {
            data = await request(suffix, {
                method: id ? 'PATCH' : 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            }, forGroups);
        } catch (error) {
            if (errorNode) message(errorNode, error.message, true);
            else status(error.message, true);
        } finally {
            setBusy(false, dialog);
        }
        if (!data) {
            focused?.focus({preventScroll: true});
            return;
        }
        onSuccess(data);
        render();
        if (!root.hidden && !root.querySelector('dialog[open]')) {
            const row = [...list.children].find(el => el.dataset.familyMemberId === id);
            const target = id ? row?.querySelector('[data-family-name]') || find('[aria-pressed="true"]') : find('[data-family-add]');
            target.focus({preventScroll: true});
            target.scrollIntoView({block: 'nearest'});
        }
    }

    // Keep edits in the dialog controls. Filtering and refreshing the directory never rebuild a draft.
    const values = parent => Object.fromEntries([...parent.querySelectorAll('.fm-fields input')].map(input => [
        input.name, input.type === 'number' ? Number(input.value) : clean(input.value),
    ]));
    const chosen = dialog => [...dialog.querySelectorAll('[data-family-choices] input:checked')].map(el => el.value);

    function groupChoices(dialog, selected) {
        const options = dialog.querySelector('[data-family-choices]');
        options.replaceChildren();
        for (const group of groups) {
            if (group.archived && !editing?.group_ids?.includes(group.id)) continue;
            const label = document.createElement('label');
            const input = document.createElement('input');
            input.type = 'checkbox';
            input.value = group.id;
            input.checked = selected.includes(group.id);
            label.append(input, group.name + (group.archived ? ' (Archived)' : ''));
            options.append(label);
        }
        if (!options.childElementCount) options.textContent = 'No active groups yet.';
    }

    function memberPatch() {
        const previous = profile(editing);
        const patch = values(editor);
        const selected = chosen(editor);
        const original = editing?.group_ids || [];
        if (!editing || selected.length !== original.length || selected.some(id => !original.includes(id))) {
            patch.group_ids = selected;
        }
        if (editing) {
            for (const key of Object.keys(previous)) if (patch[key] === previous[key]) delete patch[key];
        }
        return patch;
    }

    function changed(dialog) {
        if (dialog === selection.dialog) return selection.dirty;
        if (dialog === groupSelection.dialog) return groupSelection.dirty;
        if (dialog === groupDialog) return [...dialog.querySelectorAll('form input[name=name]')]
            .some(input => input.value !== input.defaultValue);
        if (dialog === editor && editing) return Object.keys(memberPatch()).length > 0;
        return [...dialog.querySelectorAll('input')].some(input =>
            input.type === 'checkbox' ? input.checked : input.value !== input.defaultValue);
    }
    function hasChanges() {
        return busy || [...root.querySelectorAll('dialog[open]'), ...suspended].some(changed);
    }

    function close(dialog, saved = false) {
        if (busy || (!saved && changed(dialog) && !window.confirm('Discard unsaved changes?'))) return;
        suspended = suspended.filter(item => item !== dialog);
        dialog.close();
        if (dialog === editor) editing = null;
    }

    function syncForm(dialog) {
        const valid = [...dialog.querySelectorAll('.fm-fields')].every(row =>
            clean(row.querySelector('[name=name]').value) && Number(row.querySelector('[name=default_portion]').value) > 0);
        dialog.querySelector('button[type=submit]').disabled = busy || !valid || !changed(dialog);
    }

    function openEditor(member, field = 'name') {
        editing = member;
        const form = find('#familyMemberForm');
        for (const [key, value] of Object.entries(profile(member))) {
            const input = form.elements.namedItem(key);
            input.value = value;
            input.removeAttribute('aria-invalid');
        }
        form.querySelectorAll('.fm-field-error').forEach(node => node.remove());
        find('#familyEditorTitle').textContent = member ? 'Edit Member' : 'Add Member';
        find('[data-family-save]').textContent = member ? 'Save Changes' : 'Add Member';
        groupChoices(editor, member?.group_ids || []);
        message(editor.querySelector('.fm-error'));
        syncForm(editor);
        editor.showModal();
        const target = field === 'groups' ? editor.querySelector('.fm-picker input, .fm-picker button') : form.elements.namedItem(field);
        target.focus();
        if (field === 'default_portion') target.select();
    }

    function saveMembers(dialog) {
        const bulkAdd = dialog === bulk;
        if (dialog.querySelector('button[type=submit]').disabled) return;
        const body = bulkAdd ? {members: [...bulkRows.children].map(values), group_ids: chosen(bulk)} : memberPatch();
        const id = editing?.id;
        save({id, body, dialog, bulkAdd, errorNode: dialog.querySelector('.fm-error')}, data => {
            close(dialog, true);
            if (id) {
                members = members.map(item => item.id === id ? {...item, ...data.member} : item);
                status(data.member.name + ' saved.');
            } else {
                const added = bulkAdd ? data.members : [data.member];
                members.push(...added);
                resetFilters('active');
                status(added.length === 1 ? added[0].name + ' added.' : added.length + ' people added.');
            }
        });
    }

    function archiveMember(member) {
        const archived = !member.archived;
        if (archived && !window.confirm('Archive ' + member.name + '? Existing scheduled meals and portions will stay unchanged. You can restore this member later.')) return;
        save({id: member.id, body: {archived}}, data => {
            Object.assign(member, data.member);
            status(member.name + (archived ? ' archived.' : ' restored.'));
        });
    }

    function syncBulk() {
        const count = bulkRows.childElementCount;
        [...bulkRows.children].forEach((person, index) => {
            person.querySelector('strong').textContent = 'Person ' + (index + 1);
            const remove = person.querySelector('button');
            remove.setAttribute('aria-label', 'Remove person ' + (index + 1));
            remove.disabled = count <= 1;
        });
        find('[data-family-bulk-add-row]').disabled = count >= 100;
        find('[data-family-bulk-submit]').textContent = 'Add ' + count + (count === 1 ? ' person' : ' people');
        syncForm(bulk);
    }

    function openBulk() {
        editing = null;
        bulkRows.replaceChildren(clone('#familyBulkRow'), clone('#familyBulkRow'));
        groupChoices(bulk, []);
        message(bulk.querySelector('.fm-error'));
        syncBulk();
        bulk.showModal();
        bulkRows.querySelector('input').focus();
    }

    function groupRow(group) {
        const row = clone('#familyGroupRow');
        row.dataset.familyGroupId = group.id;
        const input = row.querySelector('input');
        input.defaultValue = group.name;
        input.setAttribute('aria-label', 'Group name for ' + group.name);
        setBadge(row, group.archived);
        row.querySelector('[data-family-group-archive]').textContent = group.archived ? 'Restore' : 'Archive';
        return row;
    }

    function openGroups() {
        createGroup.reset();
        message(groupDialog.querySelector('.fm-error'));
        message(groupDialog.querySelector('[role=status]'));
        groupRows.replaceChildren(...groups.map(groupRow));
        if (!groups.length) groupRows.textContent = 'Create a group to organize your household members.';
        groupSelection.reset();
        groupDialog.showModal();
        (groups.length ? find('#familyGroupsTitle') : createGroup.querySelector('input')).focus({preventScroll:true});
        window.workspaceHistory?.update();
    }

    function refreshGroupChoices() {
        syncGroups();
        for (const dialog of [editor, bulk]) {
            if (!dialog.open && !suspended.includes(dialog)) continue;
            groupChoices(dialog, chosen(dialog));
            syncForm(dialog);
        }
    }

    function updateGroup(row, archive = false) {
        const id = row.dataset.familyGroupId;
        const group = groups.find(item => item.id === id);
        const input = row.querySelector('input');
        const name = clean(input.value);
        const errorNode = id ? row.querySelector('.fm-error') : groupDialog.querySelector('.fm-error');
        if (!archive && !name) {
            message(errorNode, 'Enter a group name.', true);
            return input.focus();
        }
        if (!archive && name === group?.name) return;
        if (archive && !group.archived && !window.confirm('Archive ' + group.name + '? Existing memberships and scheduled meals will stay unchanged.')) return;
        const body = archive ? {archived: !group.archived} : {name};
        save({id, body, dialog: groupDialog, errorNode, forGroups: true}, data => {
            if (group) {
                Object.assign(group, data.group);
                const next = groupRow(group);
                if (archive) {
                    next.querySelector('input').value = input.value;
                    next.querySelector('[data-family-group-save]').disabled = !name || name === group.name;
                }
                row.replaceWith(next);
                next.querySelector(archive ? '[data-family-group-archive]' : 'input').focus();
            } else {
                if (!groups.length) groupRows.replaceChildren();
                groups.push(data.group);
                groupRows.append(groupRow(data.group));
                createGroup.reset();
                input.focus();
            }
            const result = archive ? (body.archived ? ' archived.' : ' restored.') : group ? ' saved.' : ' created.';
            message(groupDialog.querySelector('[role=status]'), data.group.name + result);
            if (group) groupSelection.sync();
            else groupSelection.reset();
            refreshGroupChoices();
        });
    }

    // Use the browser's top layer so menus escape the Settings scroll container.
    function position(box, anchor) {
        const rect = anchor.getBoundingClientRect();
        const bar = document.querySelector('.app-mobile-bottom-nav')?.getBoundingClientRect();
        const bottom = (bar?.height ? bar.top : innerHeight) - 8;
        const above = rect.top - 12, below = bottom - rect.bottom - 4;
        box.style.maxHeight = Math.max(44, above, below) + 'px';
        const top = below >= box.offsetHeight ? rect.bottom + 4 : rect.top - box.offsetHeight - 4;
        box.style.top = Math.max(8, top) + 'px';
        box.style.left = Math.max(8, Math.min(rect.right, innerWidth - 8) - box.offsetWidth) + 'px';
    }

    function openMenu(button) {
        const menu = document.getElementById(button.dataset.fmMenu);
        if (menu.matches(':popover-open')) return menu.hidePopover();
        opener = button;
        if (menu.id === 'familyActions') {
            const archived = memberFor(button).archived;
            const action = find('[data-family-archive]');
            action.textContent = archived ? 'Restore Member' : 'Archive Member';
            action.classList.toggle('fm-danger', !archived);
        }
        menu.showPopover({source: button});
        button.setAttribute('aria-expanded', 'true');
        position(menu, button);
        menu.querySelector('[role=menuitem]:not(:disabled)').focus({preventScroll: true});
    }
    for (const menu of root.querySelectorAll('.fm-menu')) {
        menu.addEventListener('beforetoggle', event => {
            if (event.newState === 'closed') opener?.setAttribute('aria-expanded', 'false');
        });
        menu.addEventListener('keydown', event => {
            const items = [...menu.querySelectorAll('[role=menuitem]:not(:disabled)')];
            const index = items.indexOf(document.activeElement);
            const next = {ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: items.length - 1}[event.key];
            if (next !== undefined) {
                event.preventDefault();
                items[(next + items.length) % items.length].focus();
            }
            if (event.key === 'Tab' || event.key === 'Escape') {
                if (event.key === 'Escape') event.preventDefault();
                menu.hidePopover();
                opener.focus({preventScroll: true});
            }
        });
    }

    function hideHint() {
        if (hint.matches(':popover-open')) hint.hidePopover();
        hintAnchor = null;
    }
    function showHint(anchor) {
        if (!anchor || hintAnchor === anchor) return;
        hideHint();
        hintAnchor = anchor;
        hint.showPopover();
        position(hint, anchor);
    }
    let hintTimeout;
    root.addEventListener('pointerover', event => {
        if (event.pointerType !== 'mouse') return;
        const anchor = event.target.closest('[data-fm-hint]');
        if (anchor || hint.contains(event.target)) clearTimeout(hintTimeout);
        if (anchor) showHint(anchor);
    });
    root.addEventListener('pointerout', event => {
        if (event.pointerType === 'mouse' && hintAnchor && !hintAnchor.contains(event.relatedTarget) &&
            !hint.contains(event.relatedTarget) && document.activeElement !== hintAnchor) {
            hintTimeout = setTimeout(hideHint, 160);
        }
    });
    root.addEventListener('focusin', event => {
        if (event.target.matches('[data-fm-hint]:focus-visible')) showHint(event.target);
    });
    root.addEventListener('focusout', event => { if (event.target === hintAnchor) hideHint(); });
    root.addEventListener('keydown', event => { if (event.key === 'Escape') hideHint(); });
    document.addEventListener('pointerdown', event => {
        if (hintAnchor && !hintAnchor.contains(event.target) && !hint.contains(event.target)) hideHint();
    });
    function dismissOverlays() {
        hideHint();
        find('.fm-menu:popover-open')?.hidePopover();
    }
    const region = document.querySelector('[data-app-content]');
    const groupSelection = createFamilyGroupSelection({
        root, host:groupDialog, list:groupRows, state:()=>({members,groups,shown,busy}),
        async save(payload, forGroups) {
            const dialog = groupSelection.dialog;
            setBusy(true, dialog);
            try {
                const result = await request('/bulk', {
                    method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload),
                },forGroups);
                // Preserve unsaved group names and any unrelated fields in a parent member editor.
                if (forGroups) {
                    for (const saved of result.groups) {
                        const group = groups.find(g=>g.id===saved.id);
                        group.archived = saved.archived;
                        const row = [...groupRows.children].find(r=>r.dataset.familyGroupId===group.id);
                        setBadge(row,group.archived);
                        row.querySelector('[data-family-group-archive]').textContent = group.archived?'Restore':'Archive';
                    }
                } else {
                    for (const saved of result.members) {
                        const member = members.find(m=>m.id===saved.id);
                        if (member===editing) {
                            for (const box of editor.querySelectorAll('[data-family-choices] input')) {
                                const checked = saved.group_ids.includes(box.value);
                                if (member.group_ids.includes(box.value)!==checked) box.checked = checked;
                            }
                        }
                        member.group_ids = saved.group_ids;
                    }
                }
                refreshGroupChoices();
                selection.preserve(render);
                message(groupDialog.querySelector('[role=status]'),forGroups ?
                    (payload.archived?'Groups archived.':'Groups restored.') : 'Memberships updated.');
            } finally {
                setBusy(false,dialog);
            }
        },
    });
    const selection = createFamilySelection({
        root, list, region, groupDialog, dismissOverlays,
        state: () => ({members, groups, busy, shown}),
        async saveBatch(body) {
            if (busy) return;
            const dialog = selection.dialog;
            setBusy(true, dialog);
            try {
                const result = await request('/bulk', {
                    method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
                });
                const saved = new Map(result.members.map(m => [m.id, m]));
                members = members.map(m => saved.get(m.id) || m);
                setBusy(false, dialog);
                close(dialog, true);
                selection.finish(() => {
                    status(saved.size === 1 ? '1 member updated.' : saved.size + ' members updated.');
                    render();
                });
            } finally {
                if (busy) setBusy(false, dialog);
            }
        },
    });
    function reposition() {
        const menu = find('.fm-menu:popover-open');
        const anchor = menu ? opener : hintAnchor;
        if (!anchor) return;
        const rect = anchor.getBoundingClientRect();
        const viewport = region?.getBoundingClientRect() || {top: 0, bottom: innerHeight};
        if (!anchor.isConnected || rect.bottom <= viewport.top || rect.top >= viewport.bottom) {
            dismissOverlays();
        } else {
            position(menu || hint, anchor);
        }
    }
    region?.addEventListener('scroll', reposition, {passive: true});
    window.addEventListener('resize', reposition);

    function memberFor(button) {
        const id = button.closest('[data-family-member-id]')?.dataset.familyMemberId;
        return members.find(member => member.id === id);
    }

    root.addEventListener('click', event => {
        const button = event.target.closest('button, a');
        if (!button || button.disabled) return;
        const menu = button.closest('.fm-menu');
        if (menu) {
            menu.hidePopover();
            opener.focus({preventScroll: true});
        }
        if (button.matches('[data-fm-hint]')) {
            if (hintAnchor === button) hideHint();
            else showHint(button);
            return;
        }
        if (button.dataset.fmMenu) return openMenu(button);
        const action = button.dataset.familyEmptyAction;
        if (button.dataset.familyFilter || ['all', 'archived'].includes(action)) {
            filter = action || button.dataset.familyFilter;
            status('');
            render();
            if (action) find('[aria-pressed=true]').focus();
            return;
        }
        if (button.matches('[data-family-clear]') || action === 'clear') {
            resetFilters();
            render();
            return search.focus();
        }
        if (busy) return;
        if (button.matches('[data-fm-close]')) return close(button.closest('dialog'));
        if (button.matches('[data-family-refresh]')) return load();
        if (button.matches('[data-family-manage-groups]')) return openGroups();
        if (button.matches('[data-family-group-archive]')) return updateGroup(button.form, true);
        if (button.matches('[data-family-add]') || action === 'add') return openEditor(null);
        if (button.matches('[data-family-add-bulk]')) return openBulk();
        if (button.matches('[data-family-bulk-add-row]')) {
            bulkRows.append(clone('#familyBulkRow'));
            syncBulk();
            return bulkRows.lastElementChild.querySelector('input').focus();
        }
        if (button.matches('[data-family-bulk-remove]')) {
            const person = button.closest('.fm-person');
            if (changed(person) && !window.confirm('Remove this person from the draft?')) return;
            person.remove();
            syncBulk();
            return find('[data-family-bulk-add-row]').focus();
        }
        if (button.matches('[data-family-name]')) return openEditor(memberFor(button));
        if (button.dataset.edit) return openEditor(memberFor(opener), button.dataset.edit);
        if (button.matches('[data-family-archive]')) archiveMember(memberFor(opener));
    });

    search.addEventListener('input', () => { status(''); render(); });
    groupFilter.addEventListener('change', () => { status(''); render(); });
    root.addEventListener('input', event => {
        const input = event.target;
        const dialog = input.closest('dialog');
        if (!dialog || dialog === selection.dialog || dialog === groupSelection.dialog) return;
        if (dialog === groupDialog) {
            const row = input.closest('form');
            if (!row) return;
            message(groupDialog.querySelector('[role=status]'));
            message(row.querySelector('.fm-error') || groupDialog.querySelector('.fm-error'));
            if (row !== createGroup) {
                row.querySelector('[data-family-group-save]').disabled = !clean(input.value) || clean(input.value) === input.defaultValue;
            }
            return;
        }
        message(dialog.querySelector('.fm-error'));
        if (input.matches('.fm-fields input:required')) {
            const invalid = input.type === 'number' ? !(Number(input.value) > 0) : !clean(input.value);
            input.setAttribute('aria-invalid', String(invalid));
            input.parentElement.querySelector('.fm-field-error')?.remove();
            if (invalid) {
                const detail = document.createElement('small');
                detail.setAttribute('role', 'alert');
                detail.className = 'fm-field-error';
                detail.textContent = input.type === 'number' ? 'Default portions must be greater than zero.' : 'Enter a display name.';
                input.after(detail);
            }
        }
        syncForm(dialog);
    });
    root.addEventListener('submit', event => {
        event.preventDefault();
        if (busy) return;
        const dialog = event.target.closest('dialog');
        if (dialog === groupDialog) updateGroup(event.target);
        else saveMembers(dialog);
    });
    for (const dialog of root.querySelectorAll('dialog')) {
        dialog.addEventListener('close', refreshIfReady);
        dialog.addEventListener('cancel', event => {
            event.preventDefault();
            close(dialog);
        });
    }

    if (accountSync) {
        channel?.addEventListener('message', () => {
            invalidatePlanner();
            requestRefresh();
        });
        root.addEventListener('toggle', refreshIfReady, true);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) requestRefresh(); });
        window.addEventListener('pageshow', event => { if (event.persisted) requestRefresh(); });
        window.addEventListener('online', requestRefresh);
        setInterval(() => { if (shown && !document.hidden) requestRefresh(); }, 60000);
    }

    // Back/Forward can switch panels even while a modal is open. Keep its draft in place.
    window.familyMembersSettings = {
        show() {
            if (root.hidden) return;
            const entering = !shown;
            shown = true;
            selection.sync();
            window.workspaceHistory?.update();
            document.title = 'Family Members · AI Pantry';
            for (const dialog of suspended) dialog.showModal();
            suspended = [];
            if (initialized) {
                if (stale && !root.querySelector('dialog[open]')) load(true);
                else if (entering && !root.querySelector('dialog[open]')) requestRefresh();
                return;
            }
            initialized = true;
            try {
                const data = JSON.parse(find('#familyMembersData')?.textContent || 'null');
                const catalog = JSON.parse(find('#familyGroupsData')?.textContent || 'null');
                if (Array.isArray(data) && Array.isArray(catalog)) {
                    members = data;
                    groups = catalog;
                    syncGroups();
                    list.setAttribute('aria-busy', 'false');
                    render();
                    return;
                }
            } catch { /* Refresh from the scoped API if the embedded data is incomplete. */ }
            load(true);
        },
        invalidate() { stale = true; },
        historyChanged() {
            generation++;
            invalidatePlanner();
            channel?.postMessage('changed');
            refreshPending = true;
            return refreshIfReady();
        },
        hide() {
            shown = false;
            dismissOverlays();
            const dialogs = [...root.querySelectorAll('dialog[open]')];
            selection.hide();
            if (dialogs.length && !suspended.length) {
                suspended = dialogs;
                for (const dialog of [...dialogs].reverse()) dialog.close();
            }
            if (document.title === 'Family Members · AI Pantry') document.title = 'Shopping List';
        },
    };
    window.addEventListener('beforeunload', event => {
        if (!hasChanges()) return;
        event.preventDefault();
        event.returnValue = '';
    });
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', window.familyMembersSettings.show);
    else window.familyMembersSettings.show();
})();
