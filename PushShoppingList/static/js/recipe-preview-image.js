import {dialog, input, select} from './recipe-preview-edit-controls.js';

// Only object URLs created by this dialog can be used for pending files.
export function imageUrl(value) {
    const src = String(value || '').trim();
    if (/^\/(?![\/\\])/.test(src) || recipePreviewWebUrl(src)
        || /^data:image\/(png|jpeg|gif|webp|avif|bmp);base64,/i.test(src)) return src;
    return '';
}

export function sourceName(source) {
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

export function openPhoto(button, image) {
    openRecipeImageLightbox(image);
    document.getElementById('recipeImageLightbox').recipeImageLightboxTrigger = button;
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
    button.onclick = () => openPhoto(button, image);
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

// Image actions are staged until the containing dialog accepts its draft.
// Replacement URLs belong to one dialog, even when the File survives reopening.
export function imageFields(local, pending) {
    const choices = [['keep',local ? 'Keep current image' : 'No change'],['upload','Upload an image'],
        ['generate',local ? 'Regenerate image' : 'Generate image']];
    if (local) choices.push(['remove','Remove recipe image']);
    return select('Image action','mode',pending?.mode || 'keep',choices)
        + input('Image file','image','', 'type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp,image/avif"')
        + '<small data-message role="status"></small>';
}

export function bindImageFields(form, {kind, name, local, pending, onChange}) {
    const mode = form.elements.mode;
    const upload = form.elements.image;
    const replacement = form.querySelector('[data-replacement]');
    const message = form.querySelector('[data-message]');
    let file = pending?.file;
    let objectUrl, inherited;
    function updateAction() {
        const uploading = mode.value === 'upload';
        upload.parentNode.hidden = !uploading;
        replacement.parentElement.hidden = !(uploading && file);
        let text = 'Image changes apply when you save the recipe.';
        if (mode.value === 'generate') text = 'A new image will be generated when you save the recipe.';
        if (mode.value === 'remove') text = inherited
            ? 'Saving will remove the recipe image and show the master image.'
            : 'Saving will remove the image from this recipe.';
        if (uploading && file) text = file.name + ' will be applied when you save the recipe.';
        message.textContent = text;
        onChange?.(mode.value);
    }
    function updateFile() {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        if (file) {
            objectUrl = URL.createObjectURL(file);
            showPhoto(replacement, objectUrl, 'Replacement for ' + (name || kind));
        }
        updateAction();
    }
    mode.onchange = () => {
        form.querySelector('[role=alert]').textContent = '';
        updateAction();
    };
    upload.onchange = () => {
        form.querySelector('[role=alert]').textContent = '';
        file = upload.files[0] || pending?.file;
        updateFile();
    };
    form.closest('dialog').addEventListener('close', () => {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
    }, {once:true});
    updateFile();
    return {
        setMaster(url) {
            inherited = url;
            mode.options[0].text = local || inherited ? 'Keep current image' : 'No change';
            updateAction();
        },
        read() {
            if (mode.value === 'upload') {
                if (!file) return {error:'Choose an image to upload.'};
                const preview = replacement.querySelector('img');
                if (!preview?.complete) return {error:'Wait for the replacement preview to load.'};
                if (!preview.naturalWidth) return {error:'Choose a valid image file.'};
            }
            const change = mode.value === 'keep' ? null : {kind, mode:mode.value, file:mode.value === 'upload' ? file : null};
            return {change};
        },
    };
}

export function editImage(images, row, kind, refresh) {
    const cover = kind === 'cover';
    const title = cover ? 'Recipe' : 'Step';
    const name = cover ? document.getElementById('recipeEditDisplayName').value
        : 'Step ' + row.querySelector('[data-field=step_number]').value;
    const coverImage = cover && document.getElementById('recipeEditCoverImage');
    const local = cover ? coverImage.dataset.fullSrc || coverImage.getAttribute('src')
        : row.querySelector('[data-field=step_image_url]').value;
    const source = cover ? collectRecipeEditorCoverImage()?.source : row.dataset.imageSource;
    const pending = images.get(row);
    const html = '<div class="quick-image-heading"><strong></strong></div>'
        + '<div class="quick-photos"><figure><figcaption>Current image</figcaption><div data-current></div></figure>'
        + '<figure hidden><figcaption>Replacement</figcaption><div data-replacement></div></figure></div>'
        + '<small data-origin role="status"></small>' + imageFields(local,pending);
    let fields;
    dialog(title + ' image', html, () => {
        const {change,error} = fields.read();
        if (error) return error;
        if (change) images.set(row,change);
        else images.delete(row);
        refresh();
    }, form => {
        const box = form.closest('dialog');
        box.classList.add('quick-image-dialog');
        bindViewer(box);
        fields = bindImageFields(form, {kind,name,local,pending});
        form.querySelector('.quick-image-heading strong').textContent = name || title;
        showPhoto(form.querySelector('[data-current]'), imageUrl(local), name, local ? 'Image unavailable' : 'No image available');
        if (local) form.querySelector('[data-origin]').textContent = 'Source · ' + sourceName(source);
    });
}
