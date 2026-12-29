import {action, area, dialog, fitDialog, input, select, setInput, suggestions} from './recipe-preview-edit-controls.js';
import {bindViewer, imageUrl, openPhoto} from './recipe-preview-image.js';
import {masterId, openIngredientMaster} from './recipe-preview-ingredient.js';
import {openEquipmentMaster} from './recipe-preview-equipment.js';
import {sections, units, readMeasure, convertMeasure, formatMeasure, detectStepDetails, normalizedName} from './recipe-preview-step-detection.js';

const esc = recipePreviewEscapeHtml;
const attr = recipePreviewEscapeAttribute;
const label = {time:'Time', temperature:'Temperature', section:'Section', ingredient:'Ingredients', equipment:'Equipment'};
const keys = {ingredient:'ingredients_used', equipment:'equipment_used'};
const kinds = Object.keys(keys);
const names = (meta,kind) => (Array.isArray(meta[keys[kind]]) ? meta[keys[kind]] : []).filter(v => typeof v === 'string' && v);
const instruction = row => row.querySelector('[data-field="text"]');

// Keep the source representation until the user actually changes this field.
function stepField(key, current, steps) {
    const text = String(current ?? '');
    if (key === 'section') {
        const options = new Set([...sections, ...steps.map(row => row.recipeStepMetadata?.section).filter(Boolean)]);
        return input('Section',key,text,'list="quick-step-sections" autocomplete="off" placeholder="Choose or type"')
            + suggestions('quick-step-sections',[...options]);
    }
    const {unit, amount} = readMeasure(key,text);
    const selected = text ? unit : units[key][0];
    return `<div class="step-measure">${input(label[key],key,amount,'autocomplete="off" placeholder="Optional"')}
        ${select(label[key]+' unit',key+'Unit',selected,[...units[key].map(u=>[u,u]),['','Text']])}</div>`;
}

function bindMeasure(form,key) {
    const amount = form.elements[key], unit = form.elements[key+'Unit'];
    const initial = {amount:amount.value, unit:unit.value};
    let last = initial;
    amount.oninput = () => {
        amount.setCustomValidity('');
        last = {amount:amount.value,unit:unit.value};
    };
    unit.onchange = () => {
        amount.setCustomValidity('');
        const text = last.amount.trim();
        if (text && last.unit && !unit.value) {
            amount.value = formatMeasure(text,last.unit);
        } else if (!last.unit && text && unit.value) {
            const parsed = readMeasure(key, text);
            if (parsed.unit) amount.value = convertMeasure(parsed.amount, parsed.unit, unit.value);
        } else if (!text || readMeasure(key,formatMeasure(text,last.unit)).unit) {
            amount.value = convertMeasure(text,last.unit,unit.value);
        }
    };
    return {
        get:() => formatMeasure(amount.value,unit.value),
        set(value) {
            const parsed = readMeasure(key,value);
            amount.value = parsed.amount;
            unit.value = parsed.unit;
            amount.oninput();
        },
        read(original) {
            if (amount.value === initial.amount && unit.value === initial.unit) return original;
            const text = amount.value.trim();
            const formatted = formatMeasure(text,unit.value);
            if (unit.value && text && (!readMeasure(key,formatted).unit || (key === 'time' && text.startsWith('-')))) {
                amount.setCustomValidity('Enter a number or range, or select Text for a description.');
                amount.reportValidity();
                return false;
            }
            return formatted || null;
        },
    };
}

function bindFields(form,meta) {
    const fields = {};
    if (form.elements.section) {
        const section = form.elements.section;
        fields.section = {get:() => section.value.trim(), set:value => {section.value=value;},
            read:original => section.value === String(original ?? '') ? original : section.value.trim() || null};
    }
    for (const key of Object.keys(units)) if (form.elements[key]) fields[key] = bindMeasure(form,key);
    return {
        fields,
        read() {
            const updated = {...meta};
            for (const [key,field] of Object.entries(fields)) {
                const value = field.read(meta[key]);
                if (value === false) return null;
                if (value !== meta[key]) updated[key] = value;
            }
            return updated;
        },
    };
}

export function reference(kind, item, row, change) {
    const name = item[kind] || item.original_text;
    // Use verified workspace records or explicit picker selections. Recipe
    // row IDs and display text alone cannot identify a master record.
    let master;
    if (kind === 'ingredient') {
        master = document.getElementById('recipeEditIngredients').ingredientMasters?.get(masterId(item));
    } else if (!row) master = item.equipment_master;
    else if (row.recipeEquipmentLinkedText === name) master = row.recipeEquipmentMaster;
    return {name,item,master:master?.id ? master : null,change};
}

export function referenceRows(kind,meta,rows,images = new Map()) {
    const source = kind === 'ingredient' ? collectRecipeIngredientRows() : collectRecipeEquipmentRows();
    const elements = rows(kind);
    const selected = names(meta,kind);
    // References identify parent requirements. Keep the bundles intact.
    const unique = new Map();
    source.forEach((item,index) => {
        const row = elements[index];
        const ref = reference(kind,item,row,images.get(row));
        ref.row = row;
        if (!ref.name || unique.has(ref.name)) return;
        ref.checked = selected.includes(ref.name);
        unique.set(ref.name,ref);
    });
    for (const name of selected) if (!unique.has(name)) unique.set(name,{name,checked:true,missing:true});
    return [...unique.values()];
}

function bindThumbnail(box,button,kind,ref) {
    const {item = {},master,change,name} = ref;
    const sources = new Set();
    if (change?.candidate) sources.add(change.candidate.image);
    if (change?.mode === 'upload' && change.file) {
        const url = URL.createObjectURL(change.file);
        sources.add(url);
        box.addEventListener('close', () => URL.revokeObjectURL(url), {once:true});
    }
    const local = imageUrl(kind === 'ingredient' ? recipeIngredientImageUrl(item) : item.equipment_image_url);
    if (change?.mode !== 'remove' && local) sources.add(local);
    const inherited = imageUrl(master?.image_url);
    if (inherited) sources.add(inherited);
    if (!sources.size) return;

    const image = new Image();
    image.alt = name;
    image.loading = 'lazy';
    image.referrerPolicy = 'no-referrer';
    const candidates = [...sources].flatMap(full => {
        const thumb = recipeImageVariantUrl(full,'thumb');
        return thumb === full ? [[full,full]] : [[thumb,full],[full,full]];
    });
    function loadNext() {
        const next = candidates.shift();
        if (!next) return image.remove();
        image.dataset.fullSrc = next[1];
        image.src = next[0];
    }
    image.onerror = loadNext;
    image.onload = () => {
        button.disabled = false;
        button.title = 'View full-size image';
        button.setAttribute('aria-label', 'View full size — ' + name);
        button.onclick = () => openPhoto(button,image,{title:name,context:kind === 'ingredient' ? 'Ingredient' : 'Equipment'});
    };
    button.prepend(image);
    loadNext();
}

export function referenceDetail(kind,{item = {},missing,pending,master}) {
    const food = kind === 'ingredient';
    const info = food ? [recipeIngredientViewAmount(item),item.preparation,
        recipeIngredientIsOptional(item) && 'Optional',item.substitutions?.length && 'Ingredient choice'] : [item.notes || item.category || master?.category];
    if (missing) info.push('Missing from recipe');
    if (pending) info.push('New');
    return info.filter(Boolean).join(' · ');
}

let nextReferenceId = 0;

export function referenceElement(box,kind,ref,preview = false) {
    const {name,checked,master} = ref;
    const food = kind === 'ingredient';
    const detail = referenceDetail(kind,ref);
    const id = 'step-reference-' + ++nextReferenceId;
    const row = document.createElement('div');
    row.className = 'step-choice';
    if (!preview) row.innerHTML = `<input type="checkbox" id="${id}" name="${keys[kind]}" value="${attr(name)}"
        aria-label="${attr(name)}" ${checked ? 'checked' : ''}>`;
    const tag = preview ? 'div' : 'label';
    row.insertAdjacentHTML('beforeend',`<button type="button" class="step-thumbnail" disabled aria-label="No image for ${attr(name)}">
            ${recipeEditSvgIcon(food ? 'basket' : 'whisk')}</button>
        <${tag} ${preview ? '' : 'for="'+id+'"'}><strong>${esc(name)}</strong>${detail ? `<small id="${id}-detail">${esc(detail)}</small>` : ''}</${tag}>`);
    if (detail && !preview) row.querySelector('input').setAttribute('aria-describedby', id + '-detail');
    bindThumbnail(box,row.querySelector('.step-thumbnail'),kind,ref);
    if (master) {
        const caption = 'Open master ' + kind;
        const open = action(caption + ' — ' + name, () => {
            if (food) openIngredientMaster(master.id,master.name || name);
            else openEquipmentMaster(master.id);
        }, 'external');
        open.title = caption;
        open.classList.add('step-master');
        row.append(open);
    }
    return row;
}

function referencePanel(kind) {
    return `<fieldset class="step-references" data-kind="${kind}">
        <legend>${label[kind]} <span aria-live="polite"></span></legend>
        <div class="step-list-actions"><button type="button" data-all>Select All</button>
            <button type="button" data-clear>Clear All</button>
            <button type="button" data-add>${recipeEditSvgIcon('plus')} Add ${kind === 'ingredient' ? 'Ingredient' : 'Equipment'}</button></div>
        <div class="step-search" hidden><input type="search" placeholder="Search ${label[kind].toLowerCase()}…" aria-label="Search ${label[kind]}">
            <button type="button" data-reset aria-label="Clear search" hidden>×</button></div>
        <div class="step-options">
            <small class="step-filter-hint" role="status" hidden></small>
            <div class="step-rows"></div>
            <small class="step-no-results" role="status" hidden></small>
        </div></fieldset>`;
}

// Keep pending items outside the editor until Done. Closing this dialog discards
// them along with the checkbox changes, including after a nested Add dialog.
function bindReferences(form,kind,meta,{addItem,appendEquipment,rows,images}) {
    const box = form.closest('dialog');
    const panel = form.querySelector(`[data-kind="${kind}"]`);
    const search = panel.querySelector('[type=search]');
    const results = panel.querySelector('.step-options');
    const list = results.querySelector('.step-rows');
    const reset = panel.querySelector('[data-reset]');
    const hint = panel.querySelector('.step-filter-hint');
    const items = referenceRows(kind,meta,rows,images);
    function update() {
        const term = search.value.toLowerCase().trim();
        // Keep the centered dialog and search field still as matches disappear.
        if (term && !results.style.height) results.style.height = results.getBoundingClientRect().height + 'px';
        if (!term) results.style.height = '';
        let shown = 0;
        items.forEach((ref,i) => {
            const terms = [ref.name,ref.item?.purchasable_item,ref.master?.name,...(ref.master?.aliases || [])];
            const show = !term || terms.some(value => value?.toLowerCase().includes(term));
            list.children[i].hidden = !show;
            if (show) shown++;
        });
        panel.querySelector('legend span').textContent = `(${items.filter(item => item.checked).length} of ${items.length})`;
        const empty = panel.querySelector('.step-no-results');
        empty.hidden = Boolean(shown);
        empty.textContent = items.length ? 'No ' + label[kind].toLowerCase() + ' match your search.' : 'None added yet';
        search.parentElement.hidden = items.length < 6;
        reset.hidden = !search.value;
        hint.hidden = !term || !shown;
        hint.textContent = hint.hidden ? '' : 'Select All and Clear All apply to matching items only.';
        panel.querySelector('[data-all]').disabled = !shown;
        panel.querySelector('[data-clear]').disabled = !shown;
    }
    function toggle(checked) {
        items.forEach((ref,i) => {
            if (list.children[i].hidden || (checked && ref.missing)) return;
            ref.checked = checked;
            list.children[i].querySelector('input').checked = checked;
        });
        update();
    }
    function stage(item) {
        const ref = reference(kind,item,null,item.imageChange);
        const match = items.find(other => normalizedName(other.name) === normalizedName(ref.name)
            || (ref.master && String(ref.master.id) === String(other.master?.id)));
        if (match && !match.missing) return 'This item is already in the recipe. Select it from the list.';
        ref.checked = ref.pending = true;
        const element = referenceElement(box,kind,ref);
        if (match) {
            const index = items.indexOf(match);
            items[index] = ref;
            list.children[index].replaceWith(element);
        } else {
            items.push(ref);
            list.append(element);
        }
        search.value = '';
        update();
        element.scrollIntoView({block:'nearest'});
    }
    function add(name = '', after) {
        addItem(kind,name,item => {
            const error = stage(item);
            if (error) return error;
            after?.();
        });
    }
    panel.querySelector('[data-all]').onclick = () => toggle(true);
    panel.querySelector('[data-clear]').onclick = () => toggle(false);
    panel.querySelector('[data-add]').onclick = () => add();
    search.oninput = () => { update(); results.scrollTop = 0; };
    reset.onclick = () => {
        search.value = '';
        search.oninput();
        search.focus({preventScroll:true});
    };
    search.onkeydown = event => { if (event.key === 'Enter') event.preventDefault(); };
    list.onchange = event => {
        const ref = items.find(ref => ref.name === event.target.value);
        ref.checked = event.target.checked;
        update();
    };
    list.replaceChildren(...items.map(ref=>referenceElement(box,kind,ref)));
    update();
    return {
        items,add,stage,
        select(name,checked = true) {
            const index = items.findIndex(ref => ref.name === name);
            if (index < 0) return;
            items[index].checked = checked;
            list.children[index].querySelector('input').checked = checked;
            update();
        },
        apply(updated) {
            const key = keys[kind];
            const original = names(meta,kind);
            const selected = items.filter(ref => ref.checked).map(ref => ref.name);
            const changed = selected.length !== original.length || original.some(name => !selected.includes(name));
            if (changed) {
                const previous = Array.isArray(meta[key]) ? meta[key] : [];
                updated[key] = [...previous.filter(v=>typeof v !== 'string'),...selected];
                if (kind === 'equipment') updated.equipment_used_manual = true;
            }
            for (const ref of items.filter(ref => ref.pending && ref.checked)) {
                if (kind === 'ingredient') addRecipeIngredientRow(ref.item);
                else appendEquipment(ref.item);
            }
        },
    };
}

function bindDetection(form,fields,panels) {
    const review = form.querySelector('.step-review');
    const instruction = form.elements.instruction;
    const detect = action('Detect Step Details',run,'sparkles','Detect Step Details');
    form.querySelector('header [data-dismiss]').before(detect);
    function run() {
        const available = {};
        for (const kind of kinds) available[kind] = panels[kind].items.filter(item => !item.missing).map(item => item.name);
        const suggestions = detectStepDetails(instruction.value,available).filter(({key,value,kind,candidates}) =>
            key ? fields[key].get().toLowerCase() !== value.toLowerCase()
                : candidates.length !== 1 || !panels[kind].items.some(item => item.checked && candidates.includes(item.name)));
        function render() {
            review.replaceChildren();
            review.hidden = false;
            const title = document.createElement('strong');
            title.textContent = suggestions.length ? 'Review suggestions' : 'No new matches. Your current details are unchanged.';
            const header = document.createElement('div');
            header.className = 'step-review-heading';
            const clear = () => { review.hidden = true; };
            const acceptSafe = [];
            const all = action('Accept All',() => {
                for (const accept of acceptSafe) accept();
                finish();
            });
            all.title = 'Apply clear matches only. Review conflicts and missing items separately.';
            header.append(title);
            if (suggestions.length) header.append(all);
            header.append(action(suggestions.length ? 'Dismiss All' : 'Close suggestions',clear));
            review.append(header);
            function finish() {
                if (suggestions.length) render();
                else clear();
                detect.focus({preventScroll:true});
            }
            for (const item of suggestions) {
                const {key,value,kind,name,candidates} = item;
                const row = document.createElement('div');
                row.className = 'step-suggestion';
                const text = document.createElement('span');
                row.append(text);
                const remove = () => suggestions.splice(suggestions.indexOf(item),1);
                const skip = () => { remove(); finish(); };
                const accept = chosen => {
                    if (key) fields[key].set(value);
                    else panels[kind].select(chosen);
                    remove();
                };
                if (key) {
                    const previous = fields[key].get();
                    text.textContent = previous ? `${label[key]} · ${previous} → ${value}` : `${label[key]} · ${value}`;
                    row.append(action((previous ? 'Replace ' : 'Accept ') + label[key],() => { accept(); finish(); },'',previous ? 'Replace' : 'Accept'));
                    if (!previous) acceptSafe.push(() => accept());
                } else if (!candidates.length) {
                    text.textContent = `${name} · Missing ${kind}`;
                    row.append(action('Add '+name,() => panels[kind].add(name,skip),'','Add…'));
                } else if (candidates.length > 1) {
                    text.textContent = `${name} · Choose a match`;
                    for (const option of candidates) row.append(action('Use '+option,() => {accept(option);finish();},'',option));
                } else {
                    text.textContent = `${label[kind]} · ${name}`;
                    row.append(action('Accept '+name,() => {accept(name);finish();},'','Accept'));
                    acceptSafe.push(() => accept(name));
                }
                row.append(action('Dismiss '+(label[key] || name),skip,'x'));
                review.append(row);
            }
            all.disabled = !acceptSafe.length;
            if (suggestions.length > acceptSafe.length) {
                const help = document.createElement('small');
                help.textContent = 'Accept All applies clear matches only. Review replacements and missing items individually.';
                header.after(help);
            }
        }
        render();
        review.scrollIntoView({block:'nearest'});
    }
    // A manual change makes the old review stale. Re-run before proposing a replacement.
    form.addEventListener('input',event => {
        if (!event.target.matches('[type=search]')) review.hidden = true;
    });
}

export function createStepEditor({rows,reindex,refresh,sync,addItem,appendEquipment,images,page,signal,cancel}) {
    let active;

    function open(row, only) {
        const meta = row?.recipeStepMetadata || {};
        const steps = rows('step');
        const number = row ? steps.indexOf(row)+1 : steps.length+1;
        const fields = only ? '' : area('Instruction','instruction',row ? instruction(row).value : '')
            + '<div class="step-review" aria-live="polite" hidden></div>'
            + '<div class="step-fields">'+ ['section','time','temperature'].map(key=>stepField(key,meta[key],steps)).join('') + '</div>';
        const include = only ? [only] : ['equipment','ingredient'];
        const title = `Step ${number} ${only ? label[only] : 'Details'}`;
        let editor;
        const panels = {};
        return dialog(title,fields+'<div class="step-lists">'+include.map(referencePanel).join('')+'</div>',data => {
            const text = only ? instruction(row).value : data.instruction.trim();
            if (!text.trim()) return 'Enter an instruction.';
            const updated = editor.read();
            if (!updated) return 'Check the highlighted step details.';
            for (const panel of Object.values(panels)) panel.apply(updated);
            const target = row || addRecipeInstructionRow(text);
            if (!row || instruction(row).value !== text) {
                updated.equipment_used ??= [];
                updated.equipment_used_manual = true;
            }
            setInput(instruction(target), text);
            target.recipeStepMetadata = updated;
            reindex('step');
            refresh();
        }, form => {
            const box = form.closest('dialog');
            box.classList.add(only ? 'step-picker' : 'step-dialog');
            if (only) form.querySelector('[data-dismiss]').autofocus = true;
            fitDialog(box);
            bindViewer(box);
            editor = bindFields(form,meta);
            for (const kind of include) panels[kind] = bindReferences(form,kind,meta,{addItem,appendEquipment,rows,images});
            if (!only) {
                bindDetection(form,editor.fields,panels);
                const analyze = action('Analyze This Step', async () => {
                    if (!form.reportValidity()) return;
                    const tool = await import('./recipe-step-analysis.js');
                    if (box.open) tool.openStepAnalysis({row,form,panels,fields:editor.fields});
                },'sparkles','Analyze This Step');
                form.querySelector('header [data-dismiss]').before(analyze);
            }
        });
    }

    function editField(row,body,key,button) {
        const form = document.createElement('form');
        form.className = 'step-inline-editor';
        form.innerHTML = stepField(key,row.recipeStepMetadata[key],rows('step'));
        const editor = bindFields(form,row.recipeStepMetadata);
        const done = action('Confirm step '+key,()=>{},'check');
        done.type = 'submit';
        const close = () => {
            active = null;
            form.remove();
            button.hidden = false;
            button.focus({preventScroll:true});
        };
        form.append(done,action('Cancel step '+key,close,'x'));
        const apply = () => {
            const updated = editor.read();
            if (!updated) return false;
            close();
            row.recipeStepMetadata = updated;
            updateRecipeInstructionReadSummary(row);
            sync();
            decorate(body,row);
            return true;
        };
        form.onsubmit = event => {event.preventDefault();apply();};
        form.onkeydown = event => {
            if (event.key === 'Escape') {event.preventDefault();event.stopPropagation();close();}
        };
        active = {form,apply};
        button.hidden = true;
        button.after(form);
        form.elements[key].focus({preventScroll:true});
        form.elements[key].select();
    }

    page.addEventListener('click',event => {
        if (!active || active.form.contains(event.target) || cancel.contains(event.target) ||
            event.target.closest('[data-preview-action="back"]')) return;
        if (!active.apply()) { event.preventDefault(); event.stopImmediatePropagation(); }
    },{capture:true,signal});

    function decorate(body,row) {
        const meta = row.recipeStepMetadata;
        body.querySelectorAll('.recipe-preview-step-section,.recipe-preview-step-meta').forEach(el=>el.remove());
        // Plain text remains available to print without any editing controls.
        if (meta.section) body.insertAdjacentHTML('afterbegin',`<strong class="recipe-preview-step-section">${esc(meta.section)}</strong>`);
        body.insertAdjacentHTML('beforeend',recipePreviewInstructionMetadata(meta));
        const details = body.querySelector('.step-quick-details') || document.createElement('div');
        details.className = 'step-quick-details';
        for (const key of ['section','time','temperature',...kinds]) {
            const group = Boolean(keys[key]);
            const text = group ? names(meta,key).join(', ') : meta[key];
            const caption = text ? `${label[key]} · ${text}` : 'Add ' + label[key].toLowerCase();
            // Keep the next click target and keyboard focus intact during an inline edit.
            const existing = details.querySelector(`[data-step-field="${key}"]`);
            if (existing) {
                existing.lastChild.textContent = caption;
                continue;
            }
            const button = action('Edit step '+key+(key==='ingredient' ? 's' : ''),() => {
                if (group) open(row,key);
                else editField(row,body,key,button);
            },'edit',caption);
            button.dataset.stepField = key;
            details.append(button);
        }
        if (!details.isConnected) body.append(details);
    }

    return {open,decorate};
}
