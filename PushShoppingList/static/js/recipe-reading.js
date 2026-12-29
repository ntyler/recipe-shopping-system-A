/* Browser-only layout. The PDF renderer consumes the original recipe projection. */
function createRecipeReading(state, content) {
    const {page} = state;
    const one = selector => page.querySelector(selector);
    const make = (tag, cls, text) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text) node.textContent = text;
        return node;
    };
    const icon = recipePreviewIcon;
    const controller = new AbortController();
    const {signal} = controller;
    const phone = matchMedia('(max-width: 767px)');
    const toolbar = one('.recipe-preview-actions');
    const options = one('#recipePreviewOptions');
    const adjustments = one('.reading-adjustments');
    const meals = one('.recipe-preview-meal-planning');
    const recommendations = make('section','reading-related');
    const card = one('.recipe-preview-card');
    const edit = one('[data-preview-action="edit"]');
    const quickActions = [
        ['ingredients','Add Ingredient','.quick-ingredient-actions [aria-label="Add ingredient"]'],
        ['equipment','Add Equipment','.recipe-preview-equipment > [aria-label="Add equipment"]'],
        ['instructions','Add Step','.recipe-preview-instructions > [aria-label="Add step"]'],
        ['nutrition','Edit Nutrition','.recipe-preview-nutrition [aria-label="Edit nutrition"]'],
    ];
    const sections = [
        ['overview','Overview','image'], ['ingredients','Ingredients','list'],
        ['equipment','Equipment','cook'], ['instructions','Instructions','list'],
        ['nutrition','Nutrition','chart'], ['notes','Notes','note'],
        ['meal-planning','Meal Planning','calendar'], ['related','Related Recipes','servings']
    ];
    const nav = make('nav','reading-nav');
    nav.setAttribute('aria-label','Recipe sections');
    nav.innerHTML = `<strong></strong><button type="button" aria-expanded="false" aria-controls="reading-links">Jump to ${icon('chevronUp')}</button>
        <div id="reading-links">${sections.map(([id,label,symbol]) =>
            `<a href="#reading-${id}" data-jump="${id}">${icon(symbol)}${label}<span></span></a>`).join('')}</div>`;
    const jump = nav.querySelector('button');
    const links = [...nav.querySelectorAll('a')];
    const more = make('button','reading-more','More');
    more.type = 'button';
    more.setAttribute('aria-controls','reading-overflow');
    more.setAttribute('aria-expanded','false');
    more.insertAdjacentHTML('beforeend',icon('chevronUp'));
    const overflow = make('div');
    overflow.id = 'reading-overflow';
    nav.querySelector('#reading-links').append(more,overflow);
    overflow.append(...links.filter(link => ['meal-planning','related'].includes(link.dataset.jump)));
    more.onclick = () => more.setAttribute('aria-expanded',String(more.getAttribute('aria-expanded') !== 'true'));
    const top = make('button','reading-top','↑  Back to top');
    top.type = 'button';
    page.append(top);
    const motion = () => matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
    function closeJump() {
        jump.setAttribute('aria-expanded','false');
        more.setAttribute('aria-expanded','false');
    }
    jump.onclick = () => {
        const open = jump.getAttribute('aria-expanded') !== 'true';
        if (open) {
            const space = content.getBoundingClientRect().top + 12;
            content.scrollTop += nav.getBoundingClientRect().top - space;
        }
        jump.setAttribute('aria-expanded',String(open));
    };
    let shortcuts, shortcutToggle, shortcutPanel;
    function setShortcuts(open) {
        if (!shortcutPanel || shortcutPanel.hidden === !open) return;
        shortcutPanel.hidden = !open;
        shortcutToggle.setAttribute('aria-expanded',String(open));
    }
    function closeMenus(event) {
        if (!nav.contains(event.target)) closeJump();
        else if (!more.contains(event.target) && !overflow.contains(event.target)) more.setAttribute('aria-expanded','false');
        if (shortcuts && !shortcuts.contains(event.target)) setShortcuts(false);
    }
    document.addEventListener('pointerdown',closeMenus,{signal});
    document.addEventListener('focusin',closeMenus,{signal});
    page.addEventListener('keydown', event => {
        if (event.key !== 'Escape') return;
        if (jump.getAttribute('aria-expanded') === 'true') {
            event.preventDefault();
            closeJump();
            jump.focus({preventScroll:true});
        } else if (more.getAttribute('aria-expanded') === 'true') {
            event.preventDefault();
            closeJump();
            more.focus({preventScroll:true});
        }
    },{signal});
    let selected, frame, active, scrolled = false;
    function highlight(id) {
        if (id === active) return;
        active = id;
        for (const link of links) {
            if (link.dataset.jump === id) link.setAttribute('aria-current','location');
            else link.removeAttribute('aria-current');
        }
    }
    function track() {
        frame = 0;
        if (!nav.isConnected) return;
        if (content.scrollTop <= 1) return highlight('overview');
        const edge = content.getBoundingClientRect().top + nav.offsetHeight + 32;
        const targets = links.slice(1).filter(link => !link.hidden)
            .map(link => ({id:link.dataset.jump, y:one(link.hash).getBoundingClientRect().top}));
        const last = content.scrollTop > 0 && content.scrollTop + content.clientHeight >= content.scrollHeight - 2;
        const inView = targets.filter(item => item.y <= edge || last);
        const y = Math.max(...inView.map(item => item.y));
        const row = targets.filter(item => Math.abs(item.y - y) < 3);
        highlight(row.find(item => item.id === selected)?.id || row[0]?.id || 'overview');
    }
    // Direct previews start at Overview. Reading scrollTop while the first
    // card is being built forces a synchronous layout of the entire recipe.
    highlight('overview');
    function schedule() {
        if (!frame && (scrolled || state.scroll)) frame = requestAnimationFrame(track);
    }
    content.addEventListener('scroll',() => { scrolled = true; schedule(); },{passive:true,signal});
    const observer = new ResizeObserver(schedule);
    observer.observe(card);
    observer.observe(nav);
    function go(id) {
        closeJump();
        selected = id;
        if (id === 'overview') {
            content.scrollTo({top:0,behavior:motion()});
            one('[data-preview-action="back"]').focus({preventScroll:true});
            return;
        }
        const target = one('#reading-' + id);
        if (!target || target.hidden) return;
        target.focus({preventScroll:true});
        content.scrollTo({top:content.scrollTop + target.getBoundingClientRect().top -
            content.getBoundingClientRect().top - nav.offsetHeight - 24, behavior:motion()});
        highlight(id);
    }
    top.onclick = () => go('overview');
    nav.onclick = event => {
        const link = event.target.closest('a');
        if (!link) return;
        event.preventDefault(); // Leave the SPA's #recipe-preview history entry intact.
        go(link.dataset.jump);
    };

    // Reuse the actual controls, including their listeners and transient values.
    adjustments.remove();
    const labels = {show_image:'Image',print_bundle_info:'Bundle',print_substitutes:'Substitutes',print_notes:'Notes'};
    for (const input of options.querySelectorAll('[data-preview-option]')) {
        const label = input.closest('label');
        if (!labels[input.dataset.previewOption]) continue;
        input.setAttribute('aria-label',label.textContent.trim());
        label.title ||= label.textContent.trim();
        label.lastChild.textContent = labels[input.dataset.previewOption];
    }
    one('[data-preview-action="options"]').after(options);
    const ai = one('.recipe-edit-ai-tools');
    if (ai) {
        one('[data-preview-action="options"]').before(ai);
        ai.before(make('span','reading-break'));
    }
    if (edit) {
        const back = one('[data-preview-action="back"]');
        toolbar.prepend(back,edit);
        shortcuts = make('div','reading-shortcuts');
        shortcuts.innerHTML = `<button type="button" aria-label="Quick Edit actions" aria-expanded="false"
            aria-controls="reading-shortcut-actions">${icon('chevronUp')}</button>
            <div id="reading-shortcut-actions" role="group" aria-label="Quick Edit actions" hidden></div>`;
        shortcutToggle = shortcuts.querySelector('button');
        shortcutPanel = shortcuts.querySelector('div');
        for (const [,label,selector] of quickActions) {
            shortcutPanel.append(quickButton(label,selector));
        }
        // Only the arrow toggles. Close before any other toolbar action runs.
        toolbar.addEventListener('click', event => {
            setShortcuts(shortcutToggle.contains(event.target) && shortcutPanel.hidden);
        },{signal});
        document.addEventListener('keydown', event => {
            if (event.key !== 'Escape' || shortcutPanel.hidden) return;
            event.preventDefault();
            setShortcuts(false);
            shortcutToggle.focus({preventScroll:true});
        },{signal});
        matchMedia('(orientation: portrait)').addEventListener('change',()=>setShortcuts(false),{signal});
        // Both modes share one flex item, so switching controls cannot reflow the toolbar.
        const editSlot = make('div','reading-edit-slot');
        edit.before(editSlot);
        editSlot.append(edit,shortcuts);
    }
    function quickButton(label,selector) {
        const button = make('button','reading-quick');
        button.type = 'button';
        button.dataset.previewAction = 'quick-add';
        button.dataset.quickTarget = selector;
        button.innerHTML = (label.startsWith('Edit') ? recipeEditSvgIcon('edit') : icon('plus')) + label;
        return button;
    }
    const mobileTools = make('div','reading-mobile-tools');
    page.prepend(mobileTools);
    const moved = [...document.querySelectorAll('.app-topbar .app-header-search')].map(control => {
        const slot = document.createComment('Reading toolbar');
        control.before(slot);
        return {slot,control};
    });
    function resize() {
        closeJump();
        setShortcuts(false);
        for (const {slot,control} of moved) {
            if (phone.matches && !document.querySelector('[data-app-layout][data-product]')) mobileTools.append(control);
            else slot.after(control);
        }
        if (state.model) layoutAdjustments();
    }
    function layoutAdjustments() {
        const metrics = one('.recipe-preview-metrics');
        if (phone.matches) metrics.after(nav,adjustments);
        else {
            one('.recipe-preview-summary').append(adjustments);
            one('.recipe-preview-columns').before(nav);
        }
    }
    phone.addEventListener('change',resize,{signal});
    document.addEventListener('shopping:product',resize,{signal});
    let restorePosition;
    document.addEventListener('shopping:before-layout',()=>{
        if (card.getClientRects().length) restorePosition = state.captureReading?.();
    },{signal});
    document.addEventListener('shopping:after-layout',()=>{
        closeJump();
        restorePosition?.();
        restorePosition = null;
    },{signal});
    resize();

    const planning = make('div','reading-plan');
    const slots = window.MealPlanSchedule?.MEAL_TYPES || [];
    planning.innerHTML = `<label>Date<input type="date" required value="${recipePreviewToday()}"></label>
        <label>Meal<select>${slots.map(meal => `<option value="${meal}" ${meal === 'dinner' ? 'selected' : ''}>${meal[0].toUpperCase()+meal.slice(1)}</option>`).join('')}</select></label>
        <div><label for="reading-portions">Servings</label><div class="recipe-preview-segment">
        <button type="button" aria-label="Decrease meal servings">${icon('minus')}</button>
        <input type="number" id="reading-portions" min="0.01" step="any" required>
        <button type="button" aria-label="Increase meal servings">${icon('plus')}</button></div></div>`;
    const portions = planning.querySelector('#reading-portions');
    let customPortions = false;
    portions.oninput = () => { customPortions = true; };
    planning.querySelectorAll('button').forEach((button,i) => button.onclick = () => {
        customPortions = true;
        portions.value = Math.max(.01,Number(portions.value)+(i ? 1 : -1));
    });
    const mealHeader = meals.querySelector('.recipe-preview-section-heading');
    const planButton = mealHeader.querySelector('[data-preview-action="meal-plan"]');
    planButton.setAttribute('aria-describedby','reading-plan-hint');
    const hint = make('small','reading-basis','Review portions and additional meals before saving.');
    hint.id = 'reading-plan-hint';
    mealHeader.after(planning,planButton,hint,mealHeader.querySelector('a'));
    mealHeader.querySelector('h2').insertAdjacentHTML('afterbegin',icon('calendar'));
    function plan() {
        for (const input of planning.querySelectorAll('input')) if (!input.reportValidity()) return false;
        return {date:planning.querySelector('input').value,meal:planning.querySelector('select').value,servings:portions.valueAsNumber};
    }
    // Checking tags against the entire library shouldn't gate the recipe.
    // Observe once per preview, even when Quick Edit moves the section.
    function loadRelated(tags) {
        const viewer = document.body.dataset.viewerUserId;
        if (!viewer || !tags?.length) return related([]);
        related(undefined);
        async function load() {
            try {
                const response = await fetch('/api/recipe_preview/related?viewer_user_id=' + encodeURIComponent(viewer), {
                    method:'POST', signal, headers:{'Content-Type':'application/json'},
                    body:JSON.stringify({url:state.url, tags}),
                });
                const data = response.ok && await response.json();
                if (!signal.aborted) related(Array.isArray(data?.related) ? data.related : null);
            } catch {
                if (!signal.aborted) related(null);
            }
        }
        if (!window.IntersectionObserver) return void load();
        const nearby = new IntersectionObserver(entries => {
            if (!entries.some(entry => entry.isIntersecting)) return;
            nearby.disconnect();
            if (!signal.aborted) void load();
        }, {rootMargin:'160px'});
        nearby.observe(recommendations);
        signal.addEventListener('abort', () => nearby.disconnect(), {once:true});
    }
    function related(rows) {
        recommendations.innerHTML = `<div class="recipe-preview-section-heading"><h2>${icon('servings')}Related Recipes</h2></div>`;
        if (rows === undefined) {
            recommendations.append(make('p','recipe-preview-empty','Finding related recipes…'));
            return;
        }
        if (!rows?.length) {
            recommendations.append(make('p','recipe-preview-empty',rows === null ? 'Could not load related recipes.' :
                'No matching recipes in your library.'));
            return;
        }
        const list = make('div','reading-matches');
        function item(row) {
            const link = make('a');
            const url = new URL('/recipe/edit',location.origin);
            const {viewerUserId} = document.body.dataset;
            if (viewerUserId) url.searchParams.set('viewer_user_id',viewerUserId);
            url.searchParams.set('url',row.url);
            link.href = url.href + '#recipe-preview';
            const photo = make('span','reading-thumb');
            photo.innerHTML = icon('image');
            if (row.image && (row.image.startsWith('/') || recipePreviewWebUrl(row.image))) {
                const image = make('img');
                image.loading = 'lazy';
                image.alt = '';
                image.onerror = () => image.remove();
                image.src = row.image;
                photo.append(image);
            }
            const info = make('span');
            link.title = 'Shared tags · ' + row.matches.join(', ');
            info.append(make('strong','',row.title));
            const detail = make('small','',row.time || row.matches[0]);
            if (row.time) detail.insertAdjacentHTML('afterbegin',icon('clock'));
            info.append(detail);
            link.append(photo,info);
            const entry = make('div','reading-match');
            const favorite = make('button','recipe-favorite-button');
            favorite.type = 'button';
            favorite.innerHTML = icon('heart');
            favorite.dataset.recipeFavorite = '';
            favorite.dataset.recipeUrl = row.url;
            favorite.dataset.recipeName = row.title;
            setRecipeFavoriteButtonState(favorite,row.favorite);
            favorite.onclick = event => toggleRecipeFavorite(favorite,event);
            entry.append(link,favorite);
            return entry;
        }
        list.append(...rows.slice(0,4).map(item));
        recommendations.append(list);
        if (rows.length > 4) {
            const all = make('button','','View All');
            all.type = 'button';
            all.setAttribute('aria-expanded','false');
            all.onclick = () => {
                const expanded = all.getAttribute('aria-expanded') === 'true';
                if (list.childElementCount === 4) list.append(...rows.slice(4).map(item));
                for (const node of [...list.children].slice(4)) node.hidden = expanded;
                all.setAttribute('aria-expanded',String(!expanded));
                all.textContent = expanded ? 'View All' : 'Show less';
            };
            recommendations.firstChild.append(all);
        }
    }
    let coverButton;
    const photoActions = createRecipePhotoActions(state, edit, signal);
    function detachCoverViewer() {
        const box = document.getElementById('recipeImageLightbox');
        if (box && (box.recipeImageLightboxTrigger === photoActions.trigger ||
            (coverButton && box.recipeImageLightboxTrigger === coverButton))) {
            closeRecipeImageLightbox({restoreFocus:false});
        }
        photoActions.close();
        coverButton = null;
    }
    function layout() {
        detachCoverViewer();
        const lower = make('div','reading-lower');
        const notes = make('section','reading-notes');
        notes.append(one('[data-preview-notes]'));
        lower.append(one('[data-preview-nutrition]'),notes,meals,recommendations);
        one('.recipe-preview-columns').before(nav);
        one('.recipe-preview-columns').after(lower);
        nav.querySelector('strong').textContent = state.model.title;
        nav.querySelector('strong').title = state.model.title;
        one('[data-preview-breadcrumb]').title = state.model.title;
        for (const [id] of sections.slice(1)) {
            const node = one(['notes','related'].includes(id) ? '.reading-'+id : '.recipe-preview-'+id);
            node.id = 'reading-' + id;
            node.tabIndex = -1;
        }
        layoutAdjustments();
        if (!customPortions) portions.value = recipeEditServingsParts(state.model.servings).number || 1;
        schedule();
    }
    function sync() {
        if (state.quick) setShortcuts(false);
        adjustments.querySelector('#recipePreviewScale').value = state.options.scale;
        if (!state.model) return;
        const image = one('[data-preview-image]');
        const favorite = one('.recipe-preview-favorite');
        if (image.hidden) {
            photoActions.close();
            one('.recipe-preview-rating').append(favorite);
        } else if (!image.contains(favorite)) {
            (image.querySelector('.reading-photo-actions') || image).prepend(favorite);
        }
        links.find(link => link.dataset.jump === 'nutrition').hidden = !state.options.show_nutrition;
        if (shortcuts) shortcuts.querySelector('[data-quick-target*="nutrition"]').hidden = !state.options.show_nutrition;
        schedule();
    }
    function counts() {
        for (const id of ['ingredients','equipment']) {
            const n = id === 'equipment' ? state.model.equipment.length : recipePreviewCombined(state) ?
                state.model.combined_ingredients?.length ?? state.model.ingredients.length : state.model.ingredients.length;
            const suffix = ' (' + n + ')';
            const heading = one('#reading-'+id+' h2');
            if (!heading) continue;
            let count = heading.querySelector('.reading-count');
            if (!count) { count = make('span','reading-count'); heading.append(count); }
            count.textContent = suffix;
            nav.querySelector('[data-jump="'+id+'"] span').textContent = suffix;
        }
    }
    function nutrients() {
        const host = one('[data-preview-nutrition-values]');
        if (!host || state.quick || !state.model.nutrition?.length) return;
        const data = state.model.nutrition_summary.primary;
        const grams = data.slice(1).map(row => /^(\d+(?:\.\d+)?)\s*g$/i.exec(row.value)?.[1]).map(Number);
        const total = grams.reduce((sum,n) => sum+n,0);
        if (total > 0) {
            host.querySelectorAll('.recipe-preview-nutrient-grid > div').forEach((node,i) => {
                if (!i) return;
                const meter = make('meter');
                meter.max = total;
                meter.value = grams[i-1];
                meter.setAttribute('aria-label',data[i].label + ' share of listed macronutrient grams');
                node.append(meter);
            });
            host.querySelector('.recipe-preview-nutrient-grid').after(make('small','reading-basis','Share of listed macronutrients by weight'));
        }
        const more = make('button','reading-full','View full nutrition');
        more.type = 'button';
        more.setAttribute('aria-expanded','false');
        const details = host.querySelector('.recipe-preview-nutrient-details');
        const note = host.querySelector('.recipe-preview-nutrition-note');
        note.hidden = true;
        more.onclick = () => {
            note.hidden = !note.hidden;
            details.classList.toggle('is-expanded',!note.hidden);
            more.textContent = note.hidden ? 'View full nutrition' : 'Show summary';
            more.setAttribute('aria-expanded',String(!note.hidden));
        };
        host.append(more);
    }
    // The editor may have replaced the saved cover with a pending image.
    // Bind the actual displayed photo, without altering the PDF template.
    function bindCoverViewer() {
        const cover = one('[data-preview-image]');
        const image = cover.querySelector(':scope > img');
        photoActions.bind(cover, image);
        if (!image) return;
        const button = make('button','reading-expand-photo');
        coverButton = button;
        button.type = 'button';
        button.title = 'View full-size image';
        button.setAttribute('aria-label', button.title + ' — ' + image.alt);
        button.setAttribute('aria-haspopup','dialog');
        button.innerHTML = icon('expand');
        button.hidden = image.hidden || !image.naturalWidth;
        image.addEventListener('load', () => { button.hidden = false; });
        image.addEventListener('error', () => { button.hidden = true; });
        image.after(button);
        button.onclick = () => {
            if (button !== coverButton || !button.isConnected || button.hidden || image.hidden
                || image.closest('[hidden]') || document.querySelector('dialog:modal')) return;
            openRecipeImageLightbox(image, {
                trigger: button,
                title: state.draft.display_name || state.model.title,
            });
        };
    }
    function finish() {
        bindCoverViewer();
        counts();
        nutrients();
        const notes = one('[data-preview-notes]');
        const header = make('div','recipe-preview-section-heading');
        header.innerHTML = `<h2>${icon('note')}Recipe Notes</h2>`;
        const summaries = make('div','reading-note-copy');
        function drawNotes() {
            summaries.replaceChildren();
            const fields = [...notes.querySelectorAll('[data-preview-note-row]')];
            if (!fields.length) summaries.append(make('p','recipe-preview-empty','No notes yet.'));
            fields.forEach((row,i) => {
                const item = make('div');
                const pencil = make('button');
                pencil.type = 'button';
                pencil.setAttribute('aria-label','Edit note '+(i+1));
                pencil.innerHTML = recipeEditSvgIcon('edit');
                pencil.onclick = () => { notes.open = true; row.querySelector('textarea').focus(); };
                item.append(pencil,make('strong','',row.querySelector('input').value),make('p','',row.querySelector('textarea').value));
                summaries.append(item);
            });
        }
        drawNotes();
        const add = make('button','','Add Note');
        add.type = 'button';
        add.insertAdjacentHTML('afterbegin',icon('plus'));
        add.onclick = () => { notes.open = true; notes.querySelector('[data-preview-action="add-note"]').click(); };
        header.append(add);
        notes.before(header,summaries);
        notes.querySelector('summary').textContent = 'Edit notes';
        notes.addEventListener('toggle',() => {
            if (!notes.open && notes.isConnected) drawNotes();
        });
        one('[data-preview-nutrition] h2').insertAdjacentHTML('afterbegin',icon('chart'));
        if (edit && !state.quick) {
            for (const [id,label,selector] of quickActions) {
                const section = one('#reading-'+id);
                const action = quickButton(label,selector);
                if (id === 'nutrition') section.querySelector('h2').after(action);
                else section.append(action);
            }
        }
    }
    return {layout,finish,sync,counts,nutrients,loadRelated,plan,dispose() {
        detachCoverViewer();
        setShortcuts(false);
        controller.abort();
        observer.disconnect();
        cancelAnimationFrame(frame);
        for (const {slot,control} of moved) slot.replaceWith(control);
    }};
}

// Keep the image menu local to the reader. The recipe library has a different
// set of actions, and the shared printable card must never include these.
function createRecipePhotoActions(state, edit, signal) {
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.dataset.coverOptions = '';
    trigger.title = 'Recipe image options';
    trigger.setAttribute('aria-label', trigger.title);
    trigger.setAttribute('aria-haspopup', 'menu');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.innerHTML = recipePreviewIcon('more');

    const menu = document.createElement('div');
    menu.id = 'recipePhotoMenu';
    menu.popover = 'auto';
    menu.setAttribute('role','menu');
    menu.setAttribute('aria-label',trigger.title);
    trigger.popoverTargetElement = menu;
    trigger.setAttribute('aria-controls',menu.id);
    const item = (label, svg, mode = '') => {
        const button = document.createElement('button');
        button.type = 'button';
        button.tabIndex = -1;
        button.setAttribute('role','menuitem');
        button.innerHTML = svg;
        button.append(label);
        if (mode) {
            button.dataset.previewAction = 'cover-action';
            button.dataset.coverMode = mode;
        }
        menu.append(button);
        return button;
    };
    const view = item('View full-size image',recipePreviewIcon('expand'));
    const change = item('Change image',recipePreviewIcon('image'),'upload');
    const generate = item('Generate image with AI',recipeEditSvgIcon('sparkles'),'generate');
    const download = item('Download image',recipePreviewIcon('download'));
    const remove = item('Remove image',recipeEditSvgIcon('trash'),'remove');
    const isOpen = () => menu.matches(':popover-open');
    const close = () => { if (isOpen()) menu.hidePopover(); };
    const items = () => [...menu.querySelectorAll('button:not([hidden]):enabled')];
    let image, focusLast = false;

    function position() {
        if (!isOpen()) return;
        const rect = trigger.getBoundingClientRect();
        const viewport = window.visualViewport;
        const left = viewport?.offsetLeft || 0;
        const top = viewport?.offsetTop || 0;
        const right = left + (viewport?.width || document.documentElement.clientWidth);
        const bottom = top + (viewport?.height || innerHeight);
        if (rect.bottom <= top || rect.top >= bottom) return close();
        const width = Math.min(248,right-left-16);
        menu.style.width = width + 'px';
        menu.style.left = Math.max(left+8,Math.min(rect.right-width,right-width-8)) + 'px';
        const below = bottom - rect.bottom - 14;
        const above = rect.top - top - 14;
        const up = below < menu.scrollHeight+2 && above > below;
        menu.style.maxHeight = (up ? above : below) + 'px';
        menu.style.top = (up ? rect.top-6-menu.offsetHeight : rect.bottom+6) + 'px';
    }
    // Use the native popover invoker for light dismissal and repeated taps.
    // A second click must not reopen a menu dismissed by the same pointerdown.
    menu.addEventListener('beforetoggle', event => {
        trigger.setAttribute('aria-expanded',String(event.newState === 'open'));
        if (event.newState === 'open') requestAnimationFrame(position);
    });
    menu.addEventListener('toggle', () => {
        if (!isOpen()) return;
        position();
        items().at(focusLast ? -1 : 0)?.focus({preventScroll:true});
        focusLast = false;
    });
    window.addEventListener('resize',position,{signal});
    document.addEventListener('scroll',position,{capture:true,signal});
    window.visualViewport?.addEventListener('resize',position,{signal});
    window.visualViewport?.addEventListener('scroll',position,{signal});
    trigger.onkeydown = event => {
        if (!['ArrowDown','ArrowUp'].includes(event.key)) return;
        event.preventDefault();
        focusLast = event.key === 'ArrowUp';
        trigger.click();
    };
    menu.onkeydown = event => {
        const options = items();
        const index = options.indexOf(document.activeElement);
        const next = {ArrowDown:index+1,ArrowUp:index-1,Home:0,End:options.length-1}[event.key];
        if (next !== undefined) {
            event.preventDefault();
            options[(next+options.length)%options.length].focus();
        } else if (event.key === 'Escape' || event.key === 'Tab') {
            if (event.key === 'Escape') event.preventDefault();
            close();
            trigger.focus({preventScroll:true});
        } else return;
        event.stopPropagation();
    };
    menu.onclick = async event => {
        const button = event.target.closest('button');
        if (!button) return;
        close();
        trigger.focus({preventScroll:true});
        const title = state.draft.display_name || state.model.title;
        if (button === view) openRecipeImageLightbox(image,{trigger,title});
        else if (button === download) {
            download.disabled = true;
            try {
                await downloadRecipePhoto(image,title,signal);
            } catch {
                if (!signal.aborted) recipePreviewStatus('Could not download the recipe image. Please try again.',true);
            } finally {
                download.disabled = false;
            }
        }
        // Editing actions bubble to the existing Preview Quick Edit handler.
    };

    function bind(cover, photo) {
        image = photo;
        const actions = document.createElement('div');
        actions.className = 'reading-photo-actions';
        const favorite = cover.querySelector('.recipe-preview-favorite');
        if (favorite) actions.append(favorite);
        actions.append(trigger,menu);
        cover.append(actions);
        function sync() {
            if (photo !== image || !cover.isConnected) return;
            const ready = !!photo?.naturalWidth && !photo.hidden;
            view.hidden = download.hidden = !ready;
            change.hidden = generate.hidden = !edit;
            remove.hidden = !edit || !ready;
            trigger.hidden = !edit && !ready;
            change.lastChild.textContent = ready ? 'Change image' : 'Add image';
            if (photo?.hidden && !cover.querySelector('.recipe-preview-no-image')) {
                const empty = document.createElement('span');
                empty.className = 'recipe-preview-no-image';
                empty.textContent = 'Image unavailable';
                cover.prepend(empty);
            }
            position();
        }
        photo?.addEventListener('load',sync);
        photo?.addEventListener('error',sync);
        sync();
    }
    return {bind,trigger,close};
}

async function downloadRecipePhoto(image, title, signal) {
    const extensions = {'image/jpeg':'jpg','image/png':'png','image/gif':'gif','image/webp':'webp',
        'image/bmp':'bmp','image/avif':'avif','image/svg+xml':'svg'};
    const displayed = image.currentSrc || image.src;
    const original = image.dataset.fullSrc || displayed;
    const sources = new Set([new URL(original,document.baseURI).href,displayed]);
    for (const url of sources) {
        if (!/^(https?:|blob:|data:image\/)/i.test(url)) continue;
        try {
            const response = await fetch(url,{signal,credentials:'same-origin',referrerPolicy:'no-referrer'});
            if (!response.ok) continue;
            const blob = await response.blob();
            const ext = extensions[blob.type.split(';')[0]];
            if (!blob.size || !ext) continue;
            const name = title.replace(/[<>:"/\\|?*\x00-\x1f]/g,'').trim().slice(0,120).replace(/[. ]+$/,'') || 'Recipe';
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = name + '.' + ext;
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href),30000);
            return;
        } catch (error) {
            if (signal.aborted) throw error;
            // When the original is unavailable try the visible card image.
        }
    }
    throw new Error('Image unavailable');
}
