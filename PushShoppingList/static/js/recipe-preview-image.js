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
    // The nested viewer owns its own keyboard navigation and Escape.
    box.addEventListener('close', () => {
        if (box.querySelector('#recipeImageLightbox.open')) closeRecipeImageLightbox({restoreFocus:false});
    }, {once:true});
}

export function openPhoto(button, image, caption = {}) {
    openRecipeImageLightbox(image, {trigger:button, ...caption});
}

export function showPhoto(container, url, alt, empty = 'No image available', captionForViewer) {
    const status = document.createElement('span');
    status.className = 'quick-photo-status';
    status.setAttribute('role', 'status');
    status.textContent = url ? 'Loading image…' : empty;
    container.replaceChildren(status);
    if (!url) return;

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quick-photo-view';
    button.title = 'View full-size image';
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
    button.onclick = () => openPhoto(button, image, captionForViewer?.());
    container.append(button);
    image.src = url;
}

// Render both thumbnails through the same viewer. Replacing a pending image
// detaches its handlers from the visible row even if it finishes loading later.
export function ingredientPhoto(container) {
    let currentUrl, currentName;
    return (item, record) => {
        const url = imageUrl(item && recipeIngredientImageUrl(item)) || imageUrl(record?.image_url);
        const name = item?.ingredient || record?.name;
        const label = url === record?.image_url ? 'Master ingredient' : sourceName(item?.ingredient_image_source);
        if (url === currentUrl && name === currentName) {
            const caption = container.querySelector('small');
            if (caption && caption.textContent !== label) {
                caption.textContent = label;
                const image = container.querySelector('img');
                image.alt = name + ' · ' + label;
                image.parentElement.setAttribute('aria-label','View full size — '+image.alt);
            }
            return;
        }
        currentUrl = url;
        currentName = name;
        container.replaceChildren();
        container.hidden = !url;
        if (!url) return;
        const buy = container.classList.contains('quick-buy-photo');
        showPhoto(container, url, name + ' · ' + label, undefined, () => ({
            title: container.closest('form')?.elements[buy ? 'purchasable_item' : 'ingredient']?.value.trim() || name,
            context: buy ? 'Buy As' : 'Ingredient',
        }));
        const image = container.querySelector('img');
        image.addEventListener('error', () => {
            if (container.contains(image)) container.hidden = true;
        }, {once:true});
        const caption = document.createElement('small');
        caption.textContent = label;
        container.append(caption);
    };
}

// Keep the candidate in this dialog until Use Image and Done. The signed
// bytes can travel with the existing row-based draft and its history.
export function bindGeneration(form, {kind, name, pending, target, onChange}) {
    const box = form.closest('dialog');
    const mode = form.elements.mode;
    const done = form.querySelector('button[type=submit]');
    const panel = document.createElement('div');
    panel.className = 'quick-generation';
    panel.hidden = true;
    panel.innerHTML = `<div class="generation-card">
        <div data-candidate></div>
        <div class="generation-copy">
            <strong role="status" aria-live="polite"></strong>
            <small data-instructions></small>
            <a href="/?account_panel=chatgpt_models#chatGptModelsSection" target="_blank" rel="noopener" hidden>Open AI Model Management ↗</a>
            <button type="button" data-generate>${recipeEditSvgIcon('sparkles')}<span></span></button>
        </div>
        </div>
        <div class="generation-actions" hidden>
            <button type="button" data-discard>Discard</button>
            <button type="button" class="is-primary" data-use>Use Image</button>
        </div>
        <small>Each generation may use your AI allowance. Save Changes keeps the image on this recipe only.</small>`;
    form.querySelector('[data-message]').after(panel);
    const find = selector => panel.querySelector(selector);
    const photo = find('[data-candidate]');
    const generate = find('[data-generate]');
    const use = find('[data-use]');
    const discard = find('[data-discard]');
    const instructions = find('[data-instructions]');
    const alert = form.querySelector('[role=alert]');
    const subject = () => target?.() || {name, item:{}};
    const identity = () => {
        const {name,item} = subject();
        return JSON.stringify([name,item.master_equipment_id || item.ingredient_id || item.master_ingredient_id || '']);
    };
    let key = identity();
    let selected = pending?.candidate || null;
    let candidate = selected, request, failure = '';
    function paint() {
        const active = mode.value === 'generate';
        panel.hidden = !active;
        const busy = Boolean(request);
        mode.disabled = busy;
        done.disabled = busy;
        if (!active) return;
        panel.classList.toggle('has-candidate',Boolean(candidate));
        panel.classList.toggle('is-selected',Boolean(selected && selected === candidate));
        generate.disabled = busy;
        find('a').hidden = !failure || !find('a').hasAttribute('data-admin');
        generate.setAttribute('aria-busy',String(busy));
        use.disabled = discard.disabled = busy;
        find('.generation-actions').hidden = !candidate;
        use.hidden = candidate === selected;
        find('strong').textContent = busy ? 'Generating image for ' + subject().name + '…'
            : failure ? 'Generation failed' : !candidate ? 'Generate an image for ' + (subject().name || 'this ' + kind)
            : candidate === selected ? 'Image selected' : 'Generated preview';
        instructions.textContent = busy ? 'You can close this dialog. The request may still count toward your allowance.'
            : failure || (!candidate ? 'Review the result before applying it to your recipe.'
            : selected === candidate ? 'Click Done to apply it to your draft.' : 'Review this image before using it.');
        generate.lastElementChild.textContent = busy ? 'Generating…' : failure ? 'Retry' : candidate ? 'Regenerate' : 'Generate Image';
        if (candidate && photo.querySelector('img')?.getAttribute('src') !== candidate.image) {
            showPhoto(photo,candidate.image,'Generated preview for ' + subject().name, undefined,
                () => ({title: subject().name, context:'AI-generated preview'}));
        } else if (!candidate) photo.replaceChildren();
        onChange?.('generate',Boolean(selected && candidate === selected));
    }
    function cancelRequest() {
        request?.abort();
        request = null;
    }
    function sync() {
        const next = identity();
        if (key !== next) {
            key = next;
            cancelRequest();
            candidate = selected = null;
            failure = alert.textContent = '';
        }
        paint();
    }
    box.addEventListener('close',cancelRequest,{once:true});
    generate.onclick = async () => {
        if (request || mode.value !== 'generate') return;
        sync();
        alert.textContent = '';
        const {name:label,item,position} = subject();
        if (!label.trim()) {
            alert.textContent = 'Enter a valid ' + kind + ' name first.';
            return;
        }
        const controller = new AbortController();
        request = controller;
        const original = key;
        const timeout = setTimeout(() => controller.abort(), 180000);
        failure = '';
        paint();
        try {
            const {display_name,description,servings,ingredients,equipment} = integratedRecipePreview.draft;
            const response = await fetch('/api/recipe_preview/generate-image', {
                method:'POST', headers:{'Content-Type':'application/json'},signal:controller.signal,
                body:JSON.stringify({url:recipeEditorCurrentUrl(),kind,item,position,
                    context:{display_name,description,servings,ingredients,equipment},...recipeImageProviderPayload()}),
            });
            const data = await response.json().catch(() => null);
            if (request !== controller || !box.open) return;
            if (data?.openai_usage_dashboard) syncOpenAiUsageDashboardFromResponse(data);
            find('a').toggleAttribute('data-admin', Boolean(data?.model_settings));
            if (!response.ok || !data?.ok) throw new Error(data?.error || 'Image generation is unavailable. Please retry.');
            if (!data.proof || !data.image?.startsWith('data:image/png;base64,')) throw new Error('The generated image is missing. Please retry.');
            const image = new Image();
            image.src = data.image;
            await image.decode().catch(() => { throw new Error('The generated image could not be opened. Please retry.'); });
            if (request !== controller || original !== identity() || !box.open) return;
            candidate = {image:data.image,proof:data.proof};
        } catch (error) {
            if (request !== controller || !box.open) return;
            failure = controller.signal.aborted ? 'Image generation timed out. Please retry.'
                : error instanceof TypeError ? 'Unable to reach the image service. Check your connection and retry.' : error.message;
        } finally {
            clearTimeout(timeout);
            if (request === controller && box.open) {
                request = null;
                sync();
                (candidate && !failure ? use : generate).focus({preventScroll:true});
                panel.scrollIntoView({block:'nearest'});
            }
        }
    };
    use.onclick = () => {
        selected = candidate;
        failure = alert.textContent = '';
        paint();
        done.focus({preventScroll:true});
    };
    discard.onclick = () => {
        if (candidate === selected) selected = null;
        candidate = selected;
        failure = alert.textContent = '';
        if (!candidate) {
            mode.value = 'keep';
            mode.dispatchEvent(new Event('change',{bubbles:true}));
            mode.focus({preventScroll:true});
        } else {
            paint();
            generate.focus({preventScroll:true});
        }
    };
    return {
        sync,
        read() {
            sync();
            if (request) return {error:'Wait for generation to finish or cancel.'};
            if (!candidate || candidate !== selected) {
                return {error:candidate ? 'Choose Use Image or Discard before clicking Done.'
                    : 'Generate and select an image or choose a different image action.'};
            }
            return {change:pending?.candidate === selected ? pending : {
                kind, mode:'generate', candidate:selected, instruction:subject().item.instruction,
            }};
        },
    };
}

// Image actions are staged until the containing dialog accepts its draft.
// Replacement URLs belong to one dialog, even when the File survives reopening.
export function imageFields(local, pending, initialMode) {
    const choices = [['keep',local ? 'Keep current image' : 'No change'],['upload','Upload an image'],
        ['generate',local ? 'Regenerate image' : 'Generate image']];
    if (local) choices.push(['remove','Remove recipe image']);
    return select('Image action','mode',initialMode || pending?.mode || 'keep',choices)
        + input('Image file','image','', 'type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp,image/avif"')
        + '<small data-message role="status"></small>';
}

export function bindImageFields(form, {kind, name, local, pending, onChange, target}) {
    const mode = form.elements.mode;
    const upload = form.elements.image;
    const replacement = form.querySelector('[data-replacement]');
    const message = form.querySelector('[data-message]');
    const generation = bindGeneration(form,{kind,name,pending,onChange,target});
    let file = pending?.file;
    let objectUrl, inherited;
    function updateAction() {
        const uploading = mode.value === 'upload';
        upload.parentNode.hidden = !uploading;
        replacement.parentElement.hidden = !(uploading && file);
        let text = 'Image changes apply when you save the recipe.';
        message.hidden = mode.value === 'generate';
        if (mode.value === 'remove') text = inherited
            ? 'Saving will remove the recipe image and show the master image.'
            : 'Saving will remove the image from this recipe.';
        if (uploading && file) text = file.name + ' will be applied when you save the recipe.';
        message.textContent = text;
        if (!message.hidden) onChange?.(mode.value);
        generation.sync();
    }
    function updateFile() {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        if (file) {
            objectUrl = URL.createObjectURL(file);
            showPhoto(replacement, objectUrl, 'Replacement for ' + (name || kind), undefined,
                () => ({title: target?.().name || name, context:'Pending upload'}));
        }
        updateAction();
    }
    mode.onchange = () => {
        form.querySelector('[role=alert]').textContent = '';
        updateAction();
        if (mode.value === 'generate') form.querySelector('.quick-generation').scrollIntoView({block:'nearest'});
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
            if (mode.value === 'generate') return generation.read();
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

export function confirmCoverRemoval() {
    return new Promise(resolve => {
        const box = dialog('Remove recipe image?', '<p>This will remove the image from this recipe.</p>',
            () => { resolve(true); }, form => {
                form.querySelector('footer [data-dismiss]').autofocus = true;
                const remove = form.querySelector('[type=submit]');
                remove.textContent = 'Remove Image';
                remove.className = 'quick-remove-cover';
            });
        box.addEventListener('close', () => resolve(false), {once:true});
    });
}

export function editImage(images, row, kind, refresh, initialMode) {
    const cover = kind === 'cover';
    const title = cover ? 'Recipe' : 'Step';
    const name = cover ? document.getElementById('recipeEditDisplayName').value
        : 'Step ' + row.querySelector('[data-field=step_number]').value;
    const coverImage = cover && document.getElementById('recipeEditCoverImage');
    const saved = cover ? collectRecipeEditorCoverImage() : null;
    const local = cover ? saved.url || coverImage.dataset.fullSrc || coverImage.getAttribute('src')
        : row.querySelector('[data-field=step_image_url]').value;
    const source = cover ? saved.source : row.dataset.imageSource;
    const pending = images.get(row);
    if (cover && initialMode === 'remove') {
        // Removing a new, unsaved cover simply discards that pending addition.
        if (saved.url || saved.path) images.set(null, {kind, mode:'remove', confirmed:true});
        else images.delete(null);
        return refresh('Remove recipe image');
    }
    const html = '<div class="quick-image-heading"><strong></strong></div>'
        + '<div class="quick-photos"><figure><figcaption>Current image</figcaption><div data-current></div></figure>'
        + '<figure hidden><figcaption>Replacement</figcaption><div data-replacement></div></figure></div>'
        + '<small data-origin role="status"></small>' + imageFields(local,pending,initialMode);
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
        fields = bindImageFields(form, {kind,name,local,pending,
            target:() => cover ? {name:name || title,item:{}} : {
                name, item:{instruction:row.querySelector('[data-field=text]').value.trim()},
                position:Number(row.querySelector('[data-field=step_number]').value) || 1,
            },
        });
        form.querySelector('.quick-image-heading strong').textContent = name || title;
        showPhoto(form.querySelector('[data-current]'), imageUrl(local), name, local ? 'Image unavailable' : 'No image available',
            () => ({title: cover ? name : recipeInstructionImageTitle(row), context: cover ? 'Recipe' : 'Instruction'}));
        if (local) form.querySelector('[data-origin]').textContent = 'Source · ' + sourceName(source);
    });
}
