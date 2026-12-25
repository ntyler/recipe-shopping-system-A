/* The preview scrolls inside the app shell. Measure relative to the sticky
 * section links once they reach the top of the scrolling panel. */
const regions = [
    ['.recipe-preview-summary', 'h1, .recipe-preview-rating, .recipe-preview-tags, .recipe-preview-assignment, .recipe-preview-source, .recipe-preview-description'],
    ['.recipe-preview-metrics', ':scope > div'],
    ['.recipe-preview-ingredients', 'h2, summary, .recipe-preview-option-heading, li.recipe-task-row, li.recipe-preview-option-item'],
    ['.recipe-preview-equipment', 'h2, li'],
    ['.recipe-preview-instructions', 'h2, ol > li'],
    ['.recipe-preview-nutrition', 'h2, .recipe-preview-nutrient-grid > div, h3, dl > div'],
    ['[data-preview-notes]', 'summary, [data-preview-note-row]'],
    ['.quick-reflections', 'summary, :scope > div'],
    ['.recipe-preview-meal-planning', 'h2'],
];

// The same form nodes survive reordering even for rows without persisted IDs.
export const quickRowSources = new WeakMap();
// Two columns can line up after rendering. Keep the same row through the
// reverse transition if the reader hasn't moved since the last render.
const lastRestored = new WeakMap();

function identity(node) {
    if (node.matches('h1,h2,h3')) return node.localName + node.textContent;
    if (node.matches('.recipe-preview-metrics > div, .recipe-preview-nutrient-grid > div')) {
        return node.querySelector(':scope > span > span')?.textContent;
    }
    if (node.matches('summary')) {
        const details = node.parentElement;
        return details.dataset.previewChoice || details.querySelector('[data-task-key]')?.dataset.taskKey || 'summary';
    }
    if (node.matches('.recipe-preview-option-heading')) return node.querySelector('input').value;
    if (node.matches('li')) {
        const key = node.querySelector(':scope > [data-task-key]')?.dataset.taskKey;
        if (key) return key;
        return node.dataset.previewStepId || node.querySelector('div')?.textContent;
    }
    return node.querySelector('dt')?.textContent || node.classList[0] || node.localName;
}

function landmarks(page, section) {
    const result = [];
    for (const [selector, items] of regions) {
        if (section && selector !== section) continue;
        const region = page.querySelector(selector);
        if (!region) continue;
        const occurrences = new Map();
        for (const node of region.querySelectorAll(items)) {
            const rect = node.getBoundingClientRect();
            if (!rect.height) continue;
            const id = identity(node);
            const count = occurrences.get(id) || 0;
            occurrences.set(id, count + 1);
            result.push({selector, node, top:rect.top, bottom:rect.bottom,
                key:id + '|' + count, source:quickRowSources.get(node)});
        }
    }
    return result;
}

export function captureReadingPosition(page) {
    const panel = page.closest('#appContent');
    const scroll = panel.scrollTop;
    if (scroll <= 0) return () => { panel.scrollTop = 0; };
    const heading = page.querySelector('.recipe-preview-heading');
    const nav = page.querySelector('.reading-nav');
    const top = panel.getBoundingClientRect().top;
    const edge = nav ? top + (nav.getBoundingClientRect().top <= top + 16 ? nav.offsetHeight + 12 : 0)
        : heading.getBoundingClientRect().bottom;
    const bottom = Math.min(panel.getBoundingClientRect().bottom, window.innerHeight);
    const before = landmarks(page);
    // In adjacent columns, prefer the row starting about half a line below
    // the toolbar. Ignore clipped rows unless no other row starts in view.
    const card = page.querySelector('.recipe-preview-card');
    const readingLine = edge + parseFloat(getComputedStyle(card).fontSize) * 0.6;
    const visible = before.filter(item => item.bottom > edge && item.top < bottom);
    const distance = item => Math.abs(item.top - readingLine);
    visible.sort((a,b) => distance(a) - distance(b));
    const last = lastRestored.get(page);
    const anchor = (last?.scroll === scroll && visible.find(item => item.node === last.node))
        || visible.find(item => item.top >= edge - 1) || visible[0];
    if (!anchor) return () => { panel.scrollTop = scroll; };

    return () => {
        const after = landmarks(page, anchor.selector);
        const siblings = before.filter(item => item.selector === anchor.selector);
        const index = siblings.indexOf(anchor);
        const match = item => {
            if (item.source && after.some(next => next.source)) {
                const sameRow = after.find(next => next.source === item.source);
                if (sameRow || after.length < siblings.length) return sameRow;
            }
            return after.find(next => next.key === item.key);
        };
        let target = match(anchor);
        // An edit can change the only identifying text of a legacy row.
        if (!target && siblings.length === after.length) target = after[index];
        for (let i = 1; !target && i < siblings.length; ++i) {
            if (siblings[index+i]) target = match(siblings[index+i]);
            if (!target && siblings[index-i]) target = match(siblings[index-i]);
        }
        target ||= after[0];
        if (!target) {
            panel.scrollTop = scroll;
            return;
        }
        const delta = target.top - anchor.top;
        if (Math.abs(delta) > 0.5) panel.scrollTop += delta;
        lastRestored.set(page, {node:target.node, scroll:panel.scrollTop});
    };
}

// Run after normal reading-position restoration so the two adjustments never
// fight. An oversized group should start below the sticky section links.
export function revealRecipeChoice(page, requirementId) {
    const details = page.querySelector(`details[data-preview-choice="${CSS.escape(requirementId)}"]`);
    const panel = page.closest('#appContent');
    if (!details || !panel) return;
    const group = details.closest('.recipe-preview-choice-group');
    group.classList.add('choice-created');
    group.addEventListener('animationend', () => group.classList.remove('choice-created'), {once:true});
    if (document.activeElement === document.body) details.querySelector('summary').focus({preventScroll:true});

    const bounds = group.getBoundingClientRect();
    const top = panel.getBoundingClientRect().top + (page.querySelector('.reading-nav')?.offsetHeight || 0) + 18;
    let bottom = Math.min(panel.getBoundingClientRect().bottom, window.innerHeight) - 6;
    const notice = document.querySelector('#recipeQuantityUpdateOverlay.visible')?.getBoundingClientRect();
    if (notice && notice.left < bounds.right && notice.right > bounds.left && notice.top > top) {
        bottom = Math.min(bottom, notice.top - 6);
    }
    if (bounds.top < top || bounds.height > bottom - top) panel.scrollTop += bounds.top - top;
    else if (bounds.bottom > bottom) panel.scrollTop += bounds.bottom - bottom;
}
