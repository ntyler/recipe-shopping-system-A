/* Loaded only when a reader opens a cover. All measurements are in CSS pixels,
 * relative to the center of the fitted image, with 100% meaning fit to screen. */
const MAX_ZOOM = 5;
const clamp = (value, limit) => Math.max(-limit, Math.min(value, limit));
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const midpoint = (a, b) => ({x:(a.x + b.x) / 2, y:(a.y + b.y) / 2});

export function setupPhotoViewer(box, preview, source, title) {
    const content = box.querySelector('.recipe-image-lightbox-content');
    const stage = box.querySelector('.recipe-image-lightbox-media');
    const close = box.querySelector('.recipe-image-lightbox-close');
    box.classList.add('reading-photo-viewer');
    box.setAttribute('aria-labelledby', 'readingPhotoTitle');
    content.insertAdjacentHTML('afterbegin', '<h2 id="readingPhotoTitle"></h2>');
    content.querySelector('h2').textContent = title;
    close.textContent = '×';
    close.setAttribute('aria-label', 'Close image');
    content.insertAdjacentHTML('beforeend', `
        <div class="reading-zoom-controls" role="group" aria-label="Image zoom">
            <button type="button" data-out aria-label="Zoom out">−</button>
            <output aria-label="Zoom level">100%</output>
            <button type="button" data-in aria-label="Zoom in">+</button>
            <button type="button" data-fit>Fit to screen</button>
        </div>
        <div class="reading-photo-status" hidden><span role="status"></span>
            <button type="button" hidden>Retry</button>
        </div>`);
    const status = content.querySelector('.reading-photo-status');
    const retry = status.querySelector('button');
    const less = content.querySelector('[data-out]');
    const more = content.querySelector('[data-in]');
    const level = content.querySelector('output');
    const fit = content.querySelector('[data-fit]');
    let image = preview, width = 0, height = 0, zoom = 1, x = 0, y = 0;
    let stageWidth = 0, stageHeight = 0;

    function draw() {
        x = clamp(x, Math.max(0, (width * zoom - stageWidth) / 2));
        y = clamp(y, Math.max(0, (height * zoom - stageHeight) / 2));
        image.style.transform = `translate3d(${x}px, ${y}px, 0) scale(${zoom})`;
        stage.classList.toggle('zoomed', zoom > 1);
        const percent = Math.round(zoom * 100) + '%';
        if (level.textContent !== percent) level.textContent = percent;
        less.setAttribute('aria-disabled', String(zoom === 1));
        more.setAttribute('aria-disabled', String(zoom === MAX_ZOOM));
    }
    function measure() {
        stageWidth = stage.clientWidth;
        stageHeight = stage.clientHeight;
        const original = image.naturalWidth ? image : source;
        const scale = Math.min(stageWidth / original.naturalWidth, stageHeight / original.naturalHeight);
        width = original.naturalWidth * scale;
        height = original.naturalHeight * scale;
        image.style.width = width + 'px';
        image.style.height = height + 'px';
        draw();
    }
    // Keep the point beneath the cursor or the fingers stationary as zoom
    // changes. A moving pinch center also translates the photo.
    function change(amount, from = {x:0, y:0}, to = from) {
        const next = Math.min(MAX_ZOOM, Math.max(1, amount));
        x = to.x + (x - from.x) * next / zoom;
        y = to.y + (y - from.y) * next / zoom;
        zoom = next;
        draw();
    }
    const reset = () => change(1);
    less.onclick = () => change(zoom - 0.5);
    more.onclick = () => change(zoom + 0.5);
    fit.onclick = reset;
    const pointers = new Map();
    let tap, lastTap, backdrop;
    const observer = new ResizeObserver(() => {
        pointers.clear();
        tap = lastTap = backdrop = null;
        zoom = 1;
        measure();
    });
    observer.observe(stage);

    function point(event) {
        const rect = stage.getBoundingClientRect();
        return {x:event.clientX - rect.left - rect.width / 2, y:event.clientY - rect.top - rect.height / 2};
    }
    stage.addEventListener('wheel', event => {
        if (event.ctrlKey || event.metaKey || !event.deltaY) return;
        event.preventDefault();
        change(zoom - Math.sign(event.deltaY) * 0.25, point(event));
    }, {passive:false});
    stage.onpointerdown = event => {
        if (event.button !== 0 || pointers.size >= 2) return;
        const p = point(event);
        if (!pointers.size && event.target === stage) {
            backdrop = p;
            return;
        }
        backdrop = null;
        stage.setPointerCapture(event.pointerId);
        pointers.set(event.pointerId, p);
        tap = pointers.size === 1 ? p : null;
        if (!tap) lastTap = null;
    };
    stage.onpointermove = event => {
        const prev = pointers.get(event.pointerId);
        if (!prev) return;
        const p = point(event);
        if (tap && distance(tap, p) > 6) tap = null;
        pointers.set(event.pointerId, p);
        if (pointers.size === 2) {
            const other = [...pointers.values()].find(value => value !== p);
            change(zoom * distance(p, other) / Math.max(1, distance(prev, other)),
                midpoint(prev, other), midpoint(p, other));
        } else if (zoom > 1) {
            change(zoom, prev, p);
        }
    };
    stage.onpointerup = event => {
        if (!pointers.delete(event.pointerId)) return;
        const p = point(event);
        if (tap && distance(tap, p) <= 6) {
            if (lastTap && event.timeStamp - lastTap.time < 330 && distance(lastTap, p) < 24) {
                change(zoom > 1 ? 1 : 2, p);
                lastTap = null;
            } else lastTap = {...p, time:event.timeStamp};
        } else lastTap = null;
        tap = null;
    };
    stage.onlostpointercapture = stage.onpointercancel = event => {
        if (pointers.delete(event.pointerId)) tap = lastTap = null;
    };
    box.addEventListener('pointerdown', event => {
        if (event.target === box || event.target === content) backdrop = point(event);
        else if (event.target !== stage) backdrop = null;
    });
    box.addEventListener('click', event => {
        if (backdrop && [stage, content, box].includes(event.target) && distance(backdrop, point(event)) <= 6) {
            closeRecipeImageLightbox();
        }
        backdrop = null;
    });
    box.oncancel = event => {
        event.preventDefault();
        closeRecipeImageLightbox();
    };
    box.onkeydown = event => {
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (event.key === 'Tab') {
            const last = retry.hidden ? fit : retry;
            if (event.shiftKey && document.activeElement === close) last.focus();
            else if (!event.shiftKey && document.activeElement === last) close.focus();
            else return;
        } else if (event.key === 'Escape') closeRecipeImageLightbox();
        else if (event.key === '+' || event.key === '=') more.click();
        else if (event.key === '-') less.click();
        else if (event.key === '0') reset();
        else if (event.key.startsWith('Arrow') && zoom > 1) {
            x += event.key === 'ArrowLeft' ? 48 : event.key === 'ArrowRight' ? -48 : 0;
            y += event.key === 'ArrowUp' ? 48 : event.key === 'ArrowDown' ? -48 : 0;
            draw();
        } else return;
        event.preventDefault();
        event.stopPropagation();
    };

    const stopLoading = loadPhoto(source, preview, title, status, close, loaded => {
        image = loaded;
        measure();
    });
    return () => {
        observer.disconnect();
        stopLoading();
    };
}

// Keep the thumbnail visible until the original loads. Swap in that exact
// Image so a private URL doesn't need another fetch.
function loadPhoto(source, preview, title, status, close, onReady) {
    let pending;
    const retry = status.querySelector('button');
    const message = status.querySelector('span');
    const url = source.currentSrc || source.src;
    const full = source.dataset.fullSrc || url;
    function loadFailed() {
        status.hidden = retry.hidden = false;
        message.textContent = preview.naturalWidth
            ? 'Full-size image unavailable. Showing preview.' : 'Image unavailable.';
    }
    function loadOriginal() {
        status.hidden = false;
        retry.hidden = true;
        message.textContent = 'Loading full-size image…';
        const next = pending = new Image();
        next.alt = title;
        next.draggable = false;
        next.onload = () => {
            if (pending !== next) return;
            pending = null;
            preview.onload = preview.onerror = null;
            next.id = preview.id;
            preview.replaceWith(next);
            message.textContent = '';
            status.hidden = true;
            onReady(next);
        };
        next.onerror = () => {
            if (pending !== next) return;
            pending = null;
            loadFailed();
        };
        next.src = full;
    }
    retry.onclick = () => {
        close.focus();
        loadOriginal();
    };
    preview.draggable = false;
    preview.alt = title;
    preview.onload = () => {
        onReady(preview);
        if (!retry.hidden) loadFailed();
    };
    preview.onerror = () => {
        if (!pending) loadFailed();
    };
    preview.src = url;
    if (full !== url && full !== source.getAttribute('src')) loadOriginal();

    // Event handlers are scoped to the transient dialog. Stop outstanding
    // loads and resize callbacks even when navigating away mid-request.
    return () => {
        preview.onload = preview.onerror = null;
        if (pending) {
            pending.onload = pending.onerror = null;
            pending.removeAttribute('src');
            pending = null;
        }
    };
}
