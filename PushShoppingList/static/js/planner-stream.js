// Week keys are local calendar dates. UTC arithmetic keeps a week seven days
// long across daylight saving changes without converting local dates to UTC.
(function (global) {
    'use strict';
    const dateOf = day => new Date(day + 'T00:00:00Z');
    function shift(day, days) {
        const d = dateOf(day);
        d.setUTCDate(d.getUTCDate() + days);
        return d.toISOString().slice(0,10);
    }
    function monday(day) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(+dateOf(day))) return '';
        return shift(day, -((dateOf(day).getUTCDay() + 6) % 7));
    }
    const range = day => {
        const fmt = new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',timeZone:'UTC'});
        const end = dateOf(shift(day,6));
        return fmt.format(dateOf(day)) + ' - ' + fmt.format(end) + ', ' + end.getUTCFullYear();
    };
    const canonical = path => global.withCanonicalViewerUserId(path);
    function preference(key, value) {
        try {
            if (value === undefined) return localStorage.getItem(key);
            localStorage.setItem(key,value);
        } catch (_) { /* Storage can be disabled. */ }
    }
    const maxWeeks = 5;
    function block(week, child) {
        const section = document.createElement('section');
        section.className = 'planner-week-block';
        section.dataset.start = week;
        const heading = document.createElement('h3');
        heading.textContent = child?.dataset.range || range(week);
        section.setAttribute('aria-label',heading.textContent);
        section.append(heading);
        if (child) section.append(child);
        return section;
    }
    // Keep one set of real meal controls. Reading order follows the layout
    // (by day on a narrow timeline, by meal type on a weekly grid).
    function arrangeDays(section, stacked) {
        const grid = section.querySelector('.app-meal-planner-grid');
        if (!grid || grid.classList.contains('planner-days') === stacked) return;
        const days = [...grid.querySelectorAll('.app-meal-planner-day')];
        const labels = [...grid.querySelectorAll('.app-meal-planner-row-label')];
        const rows = labels.map(label => {
            const type = label.textContent.trim().toLowerCase();
            return [...grid.querySelectorAll(type === 'prep' ? '[data-meal-prep-date]' : '[data-meal-plan-type="' + type + '"]')];
        });
        if (rows.some(row => row.length !== days.length)) return;
        const elements = [grid.querySelector('.app-meal-planner-corner')];
        if (stacked) {
            elements.push(...labels);
            days.forEach((day,i) => {
                elements.push(day);
                rows.forEach((row,j) => {
                    row[i].dataset.slot = labels[j].textContent;
                    elements.push(row[i]);
                });
            });
        } else {
            elements.push(...days);
            rows.forEach((row,i) => elements.push(labels[i],...row));
        }
        grid.classList.toggle('planner-days',stacked);
        grid.replaceChildren(...elements);
    }
    function preserveCells(before, after) {
        const old = before.querySelectorAll('.app-meal-planner-cell');
        after.querySelectorAll('.app-meal-planner-cell').forEach((cell,index) => {
            const previous = old[index];
            if (previous?.isEqualNode(cell)) cell.replaceWith(previous);
        });
    }
    function create(page, api) {
        const find = selector => page.querySelector(selector);
        const initial = find('[data-planner-week]');
        const display = find('[data-planner-display]');
        const nav = find('.planner-navigation');
        const status = find('[data-meal-planner-refresh-status]');
        const shell = page.closest('[data-app-content]');
        const scroller = shell && /(auto|scroll)/.test(getComputedStyle(shell).overflowY) ? shell : document.scrollingElement;
        const scrollTarget = scroller === document.scrollingElement ? document : scroller;
        const visible = () => page.isConnected && !page.hidden && !page.inert;
        const viewer = document.body.dataset.viewerUserId || document.body.dataset.userId || 'guest';
        const storageKey = 'ai-pantry.planner.display.' + viewer;
        const badgeKey = 'ai-pantry.planner.hide-ai-inferred-badge.' + viewer;
        const hideBadges = find('[data-planner-ai-inferred-toggle]');
        hideBadges.checked = preference(badgeKey) !== '0';
        hideBadges.onchange = () => preference(badgeKey, hideBadges.checked ? '1' : '0');
        let view = 'meals', week = initial.dataset.plannerWeek;
        let panel = find('[data-planner-panel="meals"]');
        let generation = 0, pendingWeek, extending = false, scrollFrame, lastTop = 0, left = false;
        let controller = new AbortController(), homeRequest, loading = false;
        const cache = new Map(), pending = new Map();
        const initialBlock = initial.closest('.planner-week-block');
        cache.set(view + week,initialBlock);
        const continuous = () => display.value === 'continuous';
        const weeks = () => [...panel.querySelectorAll('.planner-week-block')];
        const current = () => panel.querySelector('[data-start="' + week + '"]');
        function today() {
            return monday(global.syncAppLocalCalendarDate?.() || page.dataset.localDay);
        }
        const phone = matchMedia('(max-width: 760px)');
        function fit(node) {
            if (view === 'meals') arrangeDays(node,continuous() && phone.matches);
        }
        function responsive() {
            [...display.options].forEach(option => {
                const title = option.value === 'continuous' ? 'Continuous' : 'Weekly';
                option.textContent = title + (phone.matches ? '' : ' View');
            });
            weeks().forEach(fit);
        }
        function updateBar() {
            page.dataset.mealWeek = week;
            nav.querySelector('strong').textContent = current()?.querySelector('h3')?.textContent || range(week);
            const links = nav.querySelectorAll('[data-planner-week-link]');
            [shift(week,-7),shift(week,7),today()].forEach((day,i) => {
                const url = new URL(location.href);
                url.searchParams.set('planner_view', view);
                url.searchParams.set('meal_week',day);
                url.hash = 'mealPlannerPage';
                links[i].href = url;
            });
        }
        function remember(push = false) {
            if (!visible() || left || (!document.body.hasAttribute('data-planner-document') && location.hash !== '#mealPlannerPage')) return;
            const url = new URL(location.href);
            url.searchParams.set('meal_week',week);
            url.searchParams.set('planner_view',view);
            const grid = current()?.querySelector('.app-meal-planner-grid');
            const state = {...history.state,planner:{week,view,top:scroller.scrollTop,
                offset:current()?.getBoundingClientRect().top, x:grid?.scrollLeft || 0, mode:display.value,
                expanded:[...panel.querySelectorAll('[data-meal-family-details][open]')].map(el => el.dataset.mealFamilyDetails)}};
            history[push && url.href !== location.href ? 'pushState' : 'replaceState'](state,'',url);
        }
        function cancel() {
            ++generation;
            controller.abort();
            controller = new AbortController();
            pending.clear();
            extending = false;
            loading = false;
            pendingWeek = null;
            cancelAnimationFrame(scrollFrame);
            scrollFrame = null;
            panel.removeAttribute('aria-busy');
        }
        function message(text = '', retry) {
            status.hidden = !text;
            status.textContent = text;
            status.classList.toggle('error',!!retry);
            if (retry) {
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = 'Retry';
                button.onclick = retry;
                status.append(' ',button);
            }
        }
        async function fetchWeek(key, tab, day, signal) {
            let node;
            if (tab === 'meals') {
                const response = await fetch(canonical('/api/meal-plan/calendar?meal_week=' + day), {cache:'no-store',signal});
                if (!response.ok || response.redirected) throw new Error('Calendar unavailable');
                const fragment = document.createElement('template');
                fragment.innerHTML = await response.text();
                const content = fragment.content.querySelector('[data-planner-week]');
                if (content?.dataset.plannerWeek !== day) throw new Error('Wrong calendar week');
                node = block(day,content);
            } else {
                const data = await api.request('/api/planning/week?week_start=' + day + '&view=' + tab,undefined,'GET',signal);
                if (data.week_start !== day) throw new Error('Wrong planner week');
                const content = document.createElement('div');
                api.render(content,data,tab);
                node = block(day,content);
            }
            if (signal.aborted) throw new DOMException('Canceled','AbortError');
            cache.set(key,node);
            while (cache.size > maxWeeks + 4) cache.delete(cache.keys().next().value);
            return node;
        }
        function load(day) {
            const key = view + day;
            if (cache.has(key)) {
                const node = cache.get(key);
                cache.delete(key);
                cache.set(key,node);
                return Promise.resolve(node);
            }
            if (!pending.has(key)) {
                const signal = controller.signal;
                pending.set(key,fetchWeek(key,view,day,signal).finally(() => {
                    if (!signal.aborted) pending.delete(key);
                }));
            }
            return pending.get(key);
        }
        function setScroll(top) {
            scroller.scrollTop = Math.max(0,top);
            lastTop = scroller.scrollTop;
        }
        function restore(saved) {
            if (saved?.week !== week || saved.view !== view || saved.mode !== display.value) return;
            const anchor = current();
            const grid = anchor?.querySelector('.app-meal-planner-grid');
            if (grid) grid.scrollLeft = saved.x || 0;
            anchor?.querySelectorAll('[data-meal-family-details]').forEach(el => {
                el.open = saved.expanded?.includes(el.dataset.mealFamilyDetails);
            });
            if (continuous() && saved.offset != null && anchor) {
                setScroll(scroller.scrollTop + anchor.getBoundingClientRect().top - saved.offset);
            } else setScroll(saved.top);
        }
        function anchorAt(node, top) {
            if (node?.isConnected) setScroll(scroller.scrollTop + node.getBoundingClientRect().top - top);
        }
        async function extend(direction, force = false) {
            if (extending || loading || !visible() || left || !continuous()) return;
            const token = generation;
            const list = weeks(), edge = direction < 0 ? list[0] : list.at(-1);
            if (!edge || (!force && list.length >= maxWeeks && (direction < 0 ? list.at(-1) : list[0]).contains(document.activeElement))) return;
            const day = shift(edge.dataset.start,7 * direction);
            extending = true;
            try {
                const node = await load(day);
                if (token !== generation || !visible() || left) return;
                const top = edge.getBoundingClientRect().top;
                fit(node);
                if (direction < 0) edge.before(node);
                else edge.after(node);
                if (list.length >= maxWeeks) (direction < 0 ? list.at(-1) : list[0]).remove();
                // Keep the same pixel under the user's finger when the DOM above changes.
                anchorAt(edge,top);
                if (force) {
                    setScroll(scroller.scrollTop + node.getBoundingClientRect().top - nav.getBoundingClientRect().bottom);
                    week = day;
                    updateBar();
                }
                message();
                remember();
            } catch (_) {
                if (token === generation) message('Could not load the next dates.',() => extend(direction,force));
            } finally {if (token === generation) extending = false;}
        }
        function background() {
            const token = generation;
            const run = () => {
                if (token !== generation || !visible() || left || document.hidden || navigator.connection?.saveData) return;
                if (continuous() && weeks().length < 2) void extend(1);
                else for (const days of [7,-7]) load(shift(week,days)).catch(() => {});
            };
            if (global.requestIdleCallback) global.requestIdleCallback(run,{timeout:850});
            else setTimeout(run,180);
        }
        function edgeButton(direction) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'planner-extend';
            button.textContent = direction < 0 ? '↑ Earlier week' : 'Later week ↓';
            button.onclick = () => extend(direction,true);
            return button;
        }
        function onScroll() {
            if (scrollFrame || !visible() || left || loading) return;
            scrollFrame = requestAnimationFrame(() => {
                scrollFrame = null;
                if (loading || left || !visible()) return;
                const heading = find('.app-page-heading-row');
                nav.classList.toggle('is-stuck',heading.getBoundingClientRect().bottom < nav.getBoundingClientRect().top - 28);
                const movement = scroller.scrollTop - lastTop;
                lastTop = scroller.scrollTop;
                if (continuous() && movement) {
                    const list = weeks(), top = nav.getBoundingClientRect().bottom;
                    const focus = list.find(node => node.getBoundingClientRect().bottom > top + 45);
                    if (focus && focus.dataset.start !== week) {
                        week = focus.dataset.start;
                        updateBar();
                    }
                    if (movement < 0 && list[0]?.getBoundingClientRect().top > top - 300) void extend(-1);
                    if (movement > 0 && list.at(-1)?.getBoundingClientRect().bottom < innerHeight + 450) void extend(1);
                }
                remember();
            });
        }
        async function go(day, tab = view, {push = true, saved, fresh = false} = {}) {
            if (page.querySelector('dialog[open]')) return false;
            if (push && !loading) remember();
            const same = day === week && tab === view;
            const previous = same ? current() : null;
            const retained = same && continuous() && fresh ? weeks() : [];
            const oldPanel = panel;
            cancel();
            if (fresh) cache.clear();
            const token = generation;
            loading = true;
            pendingWeek = day;
            view = tab;
            api.show(tab);
            panel = find('[data-planner-panel="' + tab + '"]');
            if (oldPanel !== panel) oldPanel.replaceChildren();
            page.classList.toggle('planner-continuous',continuous());
            panel.setAttribute('aria-busy','true');
            if (!cache.has(tab + day)) message('Loading week…');
            try {
                const node = await load(day);
                if (token !== generation) return false;
                fit(node);
                const x = previous?.querySelector('.app-meal-planner-grid')?.scrollLeft;
                if (fresh && previous && previous !== node) preserveCells(previous,node);
                if (retained.length > 1) {
                    previous.replaceWith(node);
                    // A batch edit can span dates. Keep neighbors and their heights
                    // until each refreshed week can replace the previous content.
                    retained.filter(item => item !== previous).forEach(async item => {
                        try {
                            const replacement = await load(item.dataset.start);
                            if (token !== generation || !item.isConnected) return;
                            const top = node.getBoundingClientRect().top;
                            fit(replacement);
                            preserveCells(item,replacement);
                            item.replaceWith(replacement);
                            anchorAt(node,top);
                        } catch (_) {
                            if (token === generation) message('Some weeks may be out of date.',() => refresh());
                        }
                    });
                }
                else if (node.parentElement === panel) {
                    // Avoid detaching a server-rendered week and restarting its
                    // thumbnail requests on the first paint or a mode switch.
                    for (const sibling of [...panel.children]) if (sibling !== node) sibling.remove();
                    if (continuous()) {
                        node.before(edgeButton(-1));
                        node.after(edgeButton(1));
                    }
                } else if (continuous()) panel.replaceChildren(edgeButton(-1),node,edgeButton(1));
                else panel.replaceChildren(node);
                week = day;
                updateBar();
                message();
                if (x) node.querySelector('.app-meal-planner-grid').scrollLeft = x;
                if (!saved && visible()) setScroll(0);
                restore(saved);
                // On desktop a short first week can clamp scrollTop until the
                // following week exists. Restore once more after that insertion.
                if (continuous() && saved?.week === week && saved.view === view && saved.offset != null
                    && node.getBoundingClientRect().top > saved.offset + 1 && !node.nextElementSibling?.dataset.start) {
                    const start = scroller.scrollTop;
                    try {
                        const next = await load(shift(week,7));
                        if (token !== generation) return false;
                        fit(next);
                        node.after(next);
                        if (scroller.scrollTop === start) restore(saved);
                    } catch (_) {if (token !== generation) return false;}
                }
                remember(push);
                if (retained.length < 2) background();
                if (fresh) {
                    delete page.dataset.mealPendingWeek;
                    delete page.dataset.mealPlannerStale;
                    page.dispatchEvent(new Event('meal-planner-updated',{bubbles:true}));
                }
                return true;
            } catch (_) {
                if (token === generation) message('Could not load this week.',() => go(day,tab,{push,saved,fresh}));
                return false;
            } finally {
                if (token === generation) {
                    pendingWeek = null;
                    loading = false;
                    panel.removeAttribute('aria-busy');
                }
            }
        }
        function resume() {
            if (!visible()) return;
            left = false;
            const params = new URL(location.href).searchParams;
            const saved = history.state?.planner;
            const tab = params.get('planner_view');
            const day = monday(params.get('meal_week')) || week;
            if (saved) display.value = saved.mode;
            const next = ['meals','prep','shopping'].includes(tab) ? tab : view;
            if (day === week && next === view && loading && day === pendingWeek) return;
            return go(day,next,{push:false,saved});
        }
        async function refreshHome() {
            const preview = document.querySelector('[data-home-section=meals]');
            if (!preview) return;
            homeRequest?.abort();
            const signal = (homeRequest = new AbortController()).signal;
            try {
                const response = await fetch(canonical('/api/meal-plan/workspace?preview=1'),{cache:'no-store',signal});
                const next = new DOMParser().parseFromString(await response.text(),'text/html').querySelector('[data-home-section=meals]');
                if (!next || !response.ok) throw new Error();
                if (!signal.aborted && preview.isConnected) {
                    preview.replaceWith(next);
                    next.dispatchEvent(new Event('home-meals-updated',{bubbles:true}));
                }
            } catch (_) {
                if (!signal.aborted) delete preview.dataset.calendarDate;
            }
        }
        function refresh(date, tab = view) {
            if (tab !== 'shopping') void refreshHome();
            const day = monday(date) || week;
            if (visible()) remember();
            return go(day,tab,{push:false,fresh:true,saved:day === week ? history.state?.planner : null});
        }
        function step(batchId,stepId,checked) {
            // A task appears in Meals and Meal Prep. Update both without replacing
            // the checkbox the user is interacting with.
            for (const node of new Set([...cache.values(),...weeks()])) {
                node.querySelectorAll('[data-step-id]').forEach(input => {
                    if (input.dataset.batchId !== batchId || input.dataset.stepId !== stepId) return;
                    input.checked = checked;
                    input.closest('[data-meal-prep-step]')?.classList.toggle('is-complete',checked);
                });
            }
        }
        function leave() {
            if (!left && !loading && location.hash === '#mealPlannerPage') remember();
            left = true;
            cancel();
        }
        const lifetime = new AbortController();
        const options = {signal:lifetime.signal};
        global.PlannerSelection?.(page, {signal:lifetime.signal, scroller, refresh, shift, monday, dateOf});
        display.value = preference(storageKey) === 'continuous' ? 'continuous' : 'weekly';
        responsive();
        phone.addEventListener('change',responsive,options);
        display.onchange = () => {
            preference(storageKey,display.value);
            void go(week,view,{push:false});
        };
        nav.querySelectorAll('[data-planner-week-link]').forEach((link,index) => {
            link.onclick = event => {
                if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
                event.preventDefault();
                void go(index === 2 ? today() : shift(pendingWeek || week,index ? 7 : -7));
            };
        });
        scrollTarget.addEventListener('scroll',onScroll,{...options,passive:true});
        page.addEventListener('scroll',onScroll,{...options,passive:true,capture:true});
        page.addEventListener('toggle',event => {
            if (event.target.matches('[data-meal-family-details]')) remember();
        },{...options,capture:true});
        global.addEventListener('pagehide',() => remember(),options);
        global.addEventListener('popstate',() => {
            if (location.hash === '#mealPlannerPage' || document.body.hasAttribute('data-planner-document')) void resume();
        },options);
        document.addEventListener('visibilitychange',() => {
            if (!document.hidden && visible() && today() !== monday(page.dataset.localDay)) {
                page.dataset.localDay = global.syncAppLocalCalendarDate();
                void refresh();
            }
        },options);
        return {page, leave, resume, step, refresh, select:tab => go(week,tab),
            destroy() {cancel(); homeRequest?.abort(); lifetime.abort();}};
    }
    let planner;
    global.PlannerStream = {
        owns:page => !!page && planner?.page === page,
        mount(page,api) {
            if (planner?.page === page && page.querySelector('.planner-week-block')) return;
            planner?.destroy();
            planner = create(page,api);
            void planner.resume();
        },
        leave(page) {if (planner?.page === page) planner.leave();},
        resume(page) {if (planner?.page === page) return planner.resume();},
        select:tab => planner.select(tab),
        refresh:(...args) => planner.refresh(...args),
        step:(...args) => planner?.step(...args)
    };
})(window);
