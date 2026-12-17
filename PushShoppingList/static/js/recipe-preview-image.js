import {dialog, input, select} from './recipe-preview-edit-controls.js';

// Only object URLs created by this dialog can be used for pending files.
export function imageUrl(value) {
    const src = String(value || '').trim();
    if (/^\/(?![\/\\])/.test(src) || recipePreviewWebUrl(src)
        || /^data:image\/(png|jpeg|gif|webp|avif|bmp);base64,/i.test(src)) return src;
    return '';
}

function sourceName(source) {
    switch (source) {
        case 'uploaded_image': return 'Uploaded image';
        case 'ai_generated_image': return 'AI-generated image';
        case 'structured_data':
        case 'og_image':
        case 'twitter_image': return 'Imported image';
        default: return 'Recipe image';
    }
}

export function bindViewer(box) {
    // The shared viewer lives inside the active modal. Escape should dismiss
    // it first, leaving the draft and the dialog's focus trap in place.
    box.addEventListener('keydown', event => {
        if (!box.querySelector('#recipeImageLightbox.open')) return;
        if (event.key === 'Escape') closeRecipeImageLightboxOnEscape(event);
        if (event.key === 'Tab') event.preventDefault();
    }, true);
    box.addEventListener('close', () => {
        if (box.querySelector('#recipeImageLightbox.open')) closeRecipeImageLightbox({restoreFocus:false});
    }, {once:true, capture:true});
}

export function showPhoto(container, url, alt, empty = 'No image available') {
    const status = document.createElement('span');
    status.className = 'quick-photo-status';
    status.setAttribute('role', 'status');
    status.textContent = url ? 'Loading image…' : empty;
    container.replaceChildren(status);
    if (!url) return;

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quick-photo-view';
    button.setAttribute('aria-label', 'View full size — ' + alt);
    button.hidden = true;
    const image = new Image();
    image.alt = alt;
    image.referrerPolicy = 'no-referrer';
    image.onload = () => {
        status.hidden = true;
        button.hidden = false;
    };
    image.onerror = () => {
        status.textContent = 'Image could not be loaded.';
        status.hidden = false;
        button.hidden = true;
    };
    button.append(image);
    const caption = document.createElement('span');
    caption.textContent = 'View full size';
    button.append(caption);
    button.onclick = () => {
        openRecipeImageLightbox(image);
        document.getElementById('recipeImageLightbox').recipeImageLightboxTrigger = button;
    };
    container.append(button);
    image.src = url;
}

// The ingredient picker already owns the link and the master selection.
// Images are read-only here, including for alternative bundle components.
export function ingredientPhoto(form, signal) {
    const photo = document.createElement('div');
    photo.className = 'quick-ingredient-photo';
    form.querySelector('[data-ingredient-hint]').after(photo);
    bindViewer(form.closest('dialog'));
    let version = 0;
    return async (item, id) => {
        const request = ++version;
        const local = item && recipeIngredientImageUrl(item);
        photo.hidden = !local && !id;
        photo.replaceChildren();
        if (photo.hidden) return;
        let master;
        if (id) {
            try {
                const response = await fetch(masterDataViewerUrl('/api/master-data/ingredients/' + id + '/editor'), {signal});
                const data = await response.json();
                if (response.ok && data.ok && String(data.record?.id) === id) master = data.record.image_url;
            } catch { /* A local image is still useful when the registry is offline. */ }
        }
        if (signal.aborted || request !== version) return;
        const url = local || master;
        photo.hidden = !url;
        if (!url) return;
        const label = master && url === master ? 'Master ingredient' : sourceName(item.ingredient_image_source);
        showPhoto(photo, imageUrl(url), item.ingredient + ' · ' + label, 'Image unavailable');
        const caption = document.createElement('small');
        caption.textContent = label;
        photo.append(caption);
    };
}

async function equipmentSource(row, signal) {
    const position = row.dataset.sourcePosition;
    const field = row.querySelector('[data-field=text]');
    const name = field.value.trim();
    if (row.recipeEquipmentMaster && row.recipeEquipmentLinkedText === name) {
        return row.recipeEquipmentMaster;
    }
    if (!position || !name || name !== field.defaultValue.trim()) return null;
    const response = await fetch(masterDataViewerUrl('/api/recipe_preview/equipment-image',
        {url:recipeEditorCurrentUrl(), position}), {signal});
    if (!response.ok) throw new Error('Could not load equipment record');
    const {source} = await response.json();
    return source?.id && source.equipment === name ? source : null;
}

export function editImage(images, row, kind, refresh) {
    const cover = kind === 'cover';
    const equipment = kind === 'equipment';
    const title = cover ? 'Recipe' : equipment ? 'Equipment' : 'Step';
    const name = cover ? document.getElementById('recipeEditDisplayName').value
        : equipment ? row.querySelector('[data-field=text]').value
        : 'Step ' + row.querySelector('[data-field=step_number]').value;
    const coverImage = cover && document.getElementById('recipeEditCoverImage');
    const local = cover ? coverImage.dataset.fullSrc || coverImage.getAttribute('src')
        : row.querySelector('[data-field="' + kind + '_image_url"]').value;
    const source = cover ? collectRecipeEditorCoverImage()?.source : row.dataset.imageSource;
    const pending = images.get(row);
    const choices = [['keep',local ? 'Keep current image' : 'No change'],['upload','Upload an image'],
        ['generate',local ? 'Regenerate image' : 'Generate image']];
    if (local) choices.push(['remove','Remove recipe image']);
    let file = pending?.file;
    const html = '<div class="quick-image-heading"><strong></strong><a hidden target="_blank" rel="noopener noreferrer">View source record ↗</a></div>'
        + '<div class="quick-photos"><figure><figcaption>Current image</figcaption><div data-current></div></figure>'
        + '<figure hidden><figcaption>Replacement</figcaption><div data-replacement></div></figure></div>'
        + '<small data-origin role="status"></small>'
        + '<details hidden><summary>View master image</summary><div data-master></div></details>'
        + select('Image action','mode',pending?.mode || 'keep',choices)
        + input('Image file','image','', 'type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp,image/avif"')
        + '<small data-message role="status"></small>';

    dialog(title + ' image', html, (data, form) => {
        if (data.mode === 'upload') {
            if (!file) return 'Choose an image to upload.';
            const preview = form.querySelector('[data-replacement] img');
            if (!preview?.complete) return 'Wait for the replacement preview to load.';
            if (!preview.naturalWidth) return 'Choose a valid image file.';
        }
        if (data.mode === 'keep') images.delete(row);
        else images.set(row, {kind, mode:data.mode, file:data.mode === 'upload' ? file : null});
        refresh();
    }, form => {
        const box = form.closest('dialog');
        box.classList.add('quick-image-dialog');
        bindViewer(box);
        const controller = new AbortController();
        const find = selector => form.querySelector(selector);
        find('.quick-image-heading strong').textContent = name || title;
        const current = find('[data-current]');
        const replacement = find('[data-replacement]');
        const origin = find('[data-origin]');
        const mode = form.elements.mode;
        const upload = form.elements.image;
        let objectUrl, inherited;
        box.addEventListener('close', () => {
            controller.abort();
            if (objectUrl) URL.revokeObjectURL(objectUrl);
        }, {once:true});

        function updateAction() {
            const uploading = mode.value === 'upload';
            upload.parentNode.hidden = !uploading;
            replacement.parentElement.hidden = !(uploading && file);
            let message = 'Image changes apply when you save the recipe.';
            if (mode.value === 'generate') message = 'A new image will be generated when you save the recipe.';
            if (mode.value === 'remove') message = inherited
                ? 'Saving will remove the recipe image and show the master image.'
                : 'Saving will remove the image from this recipe.';
            if (uploading && file) message = file.name + ' will be applied when you save the recipe.';
            find('[data-message]').textContent = message;
        }
        function updateFile() {
            if (objectUrl) URL.revokeObjectURL(objectUrl);
            if (file) {
                objectUrl = URL.createObjectURL(file);
                showPhoto(replacement, objectUrl, 'Replacement for ' + name);
            }
            updateAction();
        }
        mode.onchange = () => {
            find('[role=alert]').textContent = '';
            updateAction();
        };
        upload.onchange = () => {
            find('[role=alert]').textContent = '';
            file = upload.files[0] || pending?.file;
            updateFile();
        };
        updateFile();
        if (local) {
            showPhoto(current, imageUrl(local), name, 'Image unavailable');
            origin.textContent = 'Source · ' + sourceName(source);
        } else {
            showPhoto(current, '', name, equipment ? 'Checking for a master image…' : 'No image available');
        }
        if (!equipment) return;
        equipmentSource(row, controller.signal).then(record => {
            if (controller.signal.aborted) return;
            if (!record) {
                if (!local) showPhoto(current, '', name);
                return;
            }
            const link = find('.quick-image-heading a');
            link.href = masterDataViewerUrl('/admin/master-data/equipment', {edit_equipment_id:record.id});
            link.hidden = false;
            inherited = imageUrl(record.image_url);
            if (!local) {
                showPhoto(current, inherited, name, record.image_url ? 'Image unavailable' : 'No image available');
                if (inherited) {
                    mode.options[0].text = 'Keep current image';
                    origin.textContent = 'Source · Master equipment' + (record.name === name ? '' : ' · ' + record.name);
                }
            } else if (inherited && local !== inherited) {
                origin.textContent = source ? 'Recipe override · ' + sourceName(source) : 'Source · Recipe override';
                find('details').hidden = false;
                showPhoto(find('[data-master]'), inherited, 'Master image for ' + record.name);
            }
            updateAction();
        }).catch(() => {
            if (controller.signal.aborted) return;
            if (!local) showPhoto(current, '', name, 'Master image unavailable');
            origin.textContent = (local ? sourceName(source) + ' · ' : '') + 'Could not check the master record.';
        });
    });
}
