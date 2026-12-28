/* Quick Edit writes to the same unscaled nutrition fields as the full editor. */
import {action, dialog, input, select, setInput, suggestions} from './recipe-preview-edit-controls.js';

const summaryGroup = 'Summary';
const [fats, carbs, minerals, other] = recipeNutritionGroups;
const nutrientOptions = [
    [summaryGroup, 'kcal', 'Calories'],
    [summaryGroup, 'g', 'Carbohydrates', 'Protein', 'Total fat'],
    [fats, 'g', 'Saturated fat', 'Trans fat', 'Polyunsaturated fat', 'Monounsaturated fat'],
    [fats, 'mg', 'Cholesterol'],
    [carbs, 'g', 'Fiber', 'Sugar', 'Added sugar', 'Starch'],
    [minerals, 'mg', 'Sodium', 'Potassium', 'Calcium', 'Iron', 'Magnesium', 'Zinc', 'Phosphorus',
        'Copper', 'Manganese', 'Niacin', 'Riboflavin', 'Thiamin', 'Vitamin C', 'Vitamin E', 'Vitamin B6'],
    [minerals, 'mcg', 'Vitamin A', 'Vitamin D', 'Vitamin K', 'Vitamin B12', 'Folate', 'Selenium'],
].flatMap(([category, unit, ...names]) => names.map(name => ({name, category, unit})));

const aliases = new Map(Object.entries({
    energy:'calories', carbs:'carbohydrates', carbohydrate:'carbohydrates', totalcarbohydrate:'carbohydrates',
    totalcarbohydrates:'carbohydrates', totalfat:'fat', dietaryfiber:'fiber', fibre:'fiber', dietaryfibre:'fiber',
    sugars:'sugar', totalsugars:'sugar', totalsugar:'sugar', addedsugars:'addedsugar', thiamine:'thiamin',
}));
function identity(name) {
    const key = name.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '').replace(/content$/, '');
    return aliases.get(key) || key;
}

const field = (row, key) => row.querySelector(`[data-field="${key}"]`);
const nameOf = row => field(row, 'key').value.trim();
const valueOf = row => field(row, 'value').value.trim();
const nutritionRows = () => [...document.querySelectorAll('#recipeEditNutrition .recipe-edit-nutrition-row')]
    .filter(row => nameOf(row) || valueOf(row));
const findRow = key => nutritionRows().find(row => identity(nameOf(row)) === identity(key));

const numeric = /^(\d+(?:\.\d+)?|\.\d+)$/;
const amountPattern = /^([<>≤≥]?)\s*((?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+))\s*([a-zµμ%]*)$/i;
const unitList = ['kcal', 'cal', 'kJ', 'g', 'mg', 'mcg', 'µg', 'IU', ''];
function unitOptions(unit) {
    return [...new Set([...unitList, unit])].map(value => [value, value || 'No unit']);
}

// The preview formats converted numbers for reading. Only invert an actual
// change, using decimal digits so repeated display toggles cannot round the draft.
function storageAmount(number, model, sourceMode) {
    // For whole-recipe nutrition multiply by the original count directly.
    // Dividing by the rounded decimal representation of 1/count loses precision.
    // The server's whole-recipe factor already includes the selected preview scale.
    const factor = sourceMode === 'per_weight' || model.nutrition_mode === 'whole_recipe'
        ? model.nutrition_display_factor : null;
    if (!sourceMode || (sourceMode === model.nutrition_mode && (!factor || Number(factor) === 1))) return number;
    const count = factor || String(model.base_servings).match(/\d+(?:\.\d+)?/)?.[0];
    if (!count || !(Number(count) > 0) || (!factor && model.nutrition_modes.length !== 2)) return null;
    const decimal = value => {
        const [whole, fraction = ''] = value.split('.');
        return [BigInt(whole + fraction), 10n ** BigInt(fraction.length)];
    };
    const [amount, scale] = decimal(number);
    const [servings, divisor] = decimal(count);
    const multiply = sourceMode === 'whole_recipe' && model.nutrition_mode === 'per_serving';
    const n = amount * (multiply ? servings : divisor);
    const d = scale * (multiply ? divisor : servings);
    // Keep small values significant even when the quotient starts with zeros.
    const places = 28 + Math.max(0, d.toString().length - n.toString().length);
    const digits = ((n * 10n ** BigInt(places) + d / 2n) / d).toString().padStart(places + 1, '0');
    return (digits.slice(0,-places) + '.' + digits.slice(-places)).replace(/\.?0+$/, '');
}

function sourceMode(model) {
    if ('nutrition_source_mode' in model) return model.nutrition_source_mode;
    // Older preview responses expose the available modes and the form basis.
    if (model.nutrition_modes.length < 2) return model.nutrition_mode;
    const basis = findRow('serving_basis');
    return basis && /recipe$/i.test(valueOf(basis)) ? 'whole_recipe' : 'per_serving';
}

function parsedAmount(value) {
    const parts = amountPattern.exec(value);
    return parts && {prefix: parts[1], number: parts[2].replaceAll(',',''), unit: parts[3]};
}

function amountToSave(number, unit, model, original = '', shown = null) {
    number = number.trim();
    if (!numeric.test(number) || !Number.isFinite(Number(number))) return null;
    number = number.replace(/^\./,'0.');
    const previous = parsedAmount(original);
    if (previous && shown && number === shown.number) {
        if (unit === shown.unit) return original;
        number = previous.number;
    } else {
        number = storageAmount(number, model, sourceMode(model));
        if (number == null) return null;
    }
    return (previous?.prefix || '') + number + (unit ? ' ' + unit : '');
}

function checkRows(pending) {
    const seen = new Set();
    for (const {key,value,row} of pending) {
        const id = identity(key);
        if (!id || !value) return 'Enter a name and value for each nutrient.';
        if (seen.has(id)) return `${key} already exists. Edit the existing nutrient instead.`;
        seen.add(id);
        if (id !== 'servingbasis' && (!row || valueOf(row) !== value) && !parsedAmount(value)) {
            return `Enter a non-negative amount and optional unit for ${key}.`;
        }
    }
    return '';
}

function editNutrition(refresh) {
    const list = nutritionRows().filter(row => !isUnusedNutritionPlaceholder(row));
    const html = `<div class="quick-nutrients"></div><button type="button" data-add>Add nutrient</button>`;
    dialog('Edit nutrition · Saved basis', html, (data, form) => {
        const pending = [...form.querySelectorAll('.quick-grid')].map(line => ({
            row: line.sourceRow, key: line.querySelector('input').value.trim(), value: line.querySelectorAll('input')[1].value.trim(),
        }));
        const error = checkRows(pending);
        if (error) return error;
        for (const row of list) if (!pending.some(item => item.row === row)) row.remove();
        for (const {row,key,value} of pending) {
            const placeholder = !row && findRow(key);
            if (placeholder && isUnusedNutritionPlaceholder(placeholder)) setInput(field(placeholder,'value'),value);
            else if (!row) addRecipeNutritionRow({key,value});
            else {
                setInput(field(row,'key'), key);
                setInput(field(row,'value'), value);
            }
        }
        refresh();
    }, form => {
        const add = (row, key = '') => {
            const line = document.createElement('div');
            line.className = 'quick-grid';
            line.sourceRow = row;
            line.innerHTML = input('Nutrient','name',row ? field(row,'key').value : key,'required')
                + input('Value','value',row ? field(row,'value').value : '', 'required list="quick-basis"');
            line.append(action('Remove nutrient', () => {
                if (!row || window.confirm('Remove this nutrition entry?')) line.remove();
            }, 'trash'));
            form.querySelector('.quick-nutrients').append(line);
            return line;
        };
        list.forEach(row => add(row));
        if (!list.some(row => field(row,'key').value === 'serving_basis')) {
            form.querySelector('[data-add]').after(action('Add serving basis', event => {
                add(null, 'serving_basis').querySelector('[name=value]').focus();
                event.currentTarget.remove();
            }));
        }
        form.insertAdjacentHTML('beforeend',suggestions('quick-basis',['per serving','whole recipe']));
        form.querySelector('[data-add]').onclick = () => add().querySelector('input').focus();
    });
}

function suggested(name) {
    return nutrientOptions.find(item => identity(item.name) === identity(name));
}

function addNutrient(category, model, refresh) {
    const categories = [summaryGroup, ...recipeNutritionGroups];
    const basis = model.nutrition_basis || 'Saved amount';
    dialog('Add nutrient',
        select('Category','category', category, categories.map(label => [label,label]))
        + input('Nutrient name','nutrient','','required list="quick-nutrient-names" autocomplete="off"')
        + suggestions('quick-nutrient-names', [])
        + '<div class="quick-grid">' + input(basis,'amount','','required inputmode="decimal" maxlength="40"')
        + select('Unit','unit','mg',unitOptions('mg')) + '</div>',
    data => {
        const name = data.nutrient.trim();
        const id = identity(name);
        if (!id || id === 'servingbasis') return 'Enter a nutrient name. Edit the serving basis in Edit nutrition.';
        const existing = findRow(name);
        if (existing && valueOf(existing)) return `${name} already exists. Edit the existing nutrient instead.`;
        const known = suggested(name);
        const summary = model.nutrition_summary.primary.find(row => row.key === id);
        if (!summary && data.category === summaryGroup) return 'Choose Calories, Carbohydrates, Protein or Total fat, or select a detail category.';
        const value = amountToSave(data.amount, data.unit, model);
        if (value == null) return 'Enter a non-negative number.';
        const key = summary?.key || (known ? normalizeNutritionKey(known.name) : name);
        if (existing) setInput(field(existing, 'value'), value);
        else addRecipeNutritionRow({key, value, nutrition_group: summary ? '' : data.category});
        refresh();
    }, form => {
        const controls = form.elements;
        const names = form.querySelector('datalist');
        const available = nutrientOptions.filter(item => {
            const row = findRow(item.name);
            return !row || !valueOf(row);
        });
        function updateList() {
            const options = available.filter(item => item.category === controls.category.value);
            names.replaceChildren(...options.map(item => new Option(item.name)));
            if (!controls.nutrient.value) controls.unit.value = options[0]?.unit || 'mg';
        }
        controls.nutrient.oninput = () => {
            const match = suggested(controls.nutrient.value);
            if (!match) return;
            controls.category.value = match.category;
            controls.unit.value = match.unit;
        };
        controls.category.onchange = updateList;
        updateList();
    });
}

export function setupNutritionEditing(state, {sync, refresh, cancel, save, signal}) {
    const {page} = state;
    let active;
    let focusKey;

    function edit(host, entry, row, button) {
        const model = state.model;
        const original = row ? valueOf(row) : '';
        const shown = parsedAmount(entry.value);
        const unit = shown?.unit ?? parsedAmount(original)?.unit ?? suggested(entry.label)?.unit ?? '';
        const form = document.createElement('form');
        form.className = 'quick-nutrient-editor';
        form.noValidate = true;
        form.innerHTML = input(entry.label, 'amount', shown?.number || '', 'inputmode="decimal" maxlength="40"')
            + select('Unit','unit',unit,unitOptions(unit)) + '<small role="alert"></small>';
        const amount = form.elements.amount;
        const error = form.querySelector('small');
        const close = (restoreFocus = true) => {
            form.remove();
            active = null;
            if (restoreFocus) button.focus({preventScroll:true});
        };
        const apply = (redraw = true) => {
            const value = amountToSave(amount.value, form.elements.unit.value, model, original, shown);
            if (value == null) {
                error.textContent = 'Enter a non-negative number.';
                amount.setAttribute('aria-invalid','true');
                amount.focus({preventScroll:true});
                return false;
            }
            close(redraw);
            if (value === original) return true;
            if (row) setInput(field(row,'value'), value);
            else addRecipeNutritionRow({key:entry.key, value});
            if (redraw) {
                focusKey = entry.key;
                return refresh();
            }
            sync();
            return true;
        };
        const done = action('Confirm ' + entry.label, () => {}, 'check');
        done.type = 'submit';
        const discard = action('Cancel ' + entry.label, close, '', '×');
        error.before(done, discard);
        form.onsubmit = event => { event.preventDefault(); apply(); };
        form.onkeydown = event => {
            if (event.key === 'Escape') {
                event.stopPropagation();
                event.preventDefault();
                close();
            }
        };
        (host.querySelector('dd') || host).append(form);
        active = {form, key:entry.key, apply, close};
        amount.focus({preventScroll:true});
        amount.select();
    }

    // Flush a pending edit before Save, switching the display basis or opening
    // the bulk editor. Cancel and Back retain the existing discard semantics.
    page.addEventListener('click', event => {
        if (!active || active.form.contains(event.target) || cancel.contains(event.target)
            || event.target.closest('[data-preview-action="back"]')) return;
        if (!active.form.elements.amount.value.trim() && !active.form.elements.amount.defaultValue) {
            active.close(!event.target.closest('[data-preview-nutrition-mode]'));
            return;
        }
        const applied = active.apply(!save.contains(event.target) && !event.target.closest('[data-preview-nutrition-mode]'));
        if (!applied) {
            event.preventDefault();
            event.stopImmediatePropagation();
        } else if (event.target.closest('[data-preview-action="print"]') && applied instanceof Promise) {
            // Printing reads the rendered page, so wait for the new totals.
            event.preventDefault();
            event.stopImmediatePropagation();
            applied.then(() => {
                if (!signal.aborted && state.projectionReady) printRecipePreview(state);
            });
        }
    }, {capture:true, signal});

    function decorateItem(host, entry, primary) {
        const value = host.querySelector(primary ? 'strong' : 'dd');
        // Alias keys such as energy and total_fat must retain their original IDs.
        const row = primary ? findRow(entry.key) : nutritionRows().find(row => nameOf(row) === entry.key);
        const tools = document.createElement('div');
        tools.className = 'quick-row-tools quick-nutrient-tools';
        const pencil = action('Edit ' + entry.label, () => edit(host,entry,row,pencil), 'edit');
        tools.append(pencil);
        const text = primary ? value : document.createElement('span');
        if (!primary) {
            text.textContent = value.textContent;
            value.replaceChildren(text);
        }
        text.title = pencil.title;
        text.addEventListener('click', () => edit(host,entry,row,pencil));
        if (row && valueOf(row)) {
            tools.append(action('Delete ' + entry.label, () => {
                if (!window.confirm(`Remove ${entry.label} from nutrition?`)) return;
                row.remove();
                focusKey = primary ? entry.key : 'add';
                refresh();
            }, 'trash'));
        }
        host.classList.add('quick-nutrient');
        if (primary) host.append(tools);
        else value.append(tools);
        if (focusKey === entry.key) pencil.focus({preventScroll:true});
        if (active?.key === entry.key) {
            (host.querySelector('dd') || host).append(active.form);
            active.form.elements.amount.focus({preventScroll:true});
        }
    }

    function decorate(section) {
        const heading = section.querySelector('.recipe-preview-section-heading');
        const add = action('Add nutrient', () => addNutrient(other,state.model,refresh),'plus','Add Nutrient');
        heading.append(add, action('Edit nutrition', () => editNutrition(refresh),'edit','Edit nutrition'));
        if (focusKey === 'add') add.focus({preventScroll:true});
        decorateValues(section);
    }

    function decorateValues(section) {
        const model = state.model;
        const summary = model.nutrition_summary;
        section.querySelectorAll('.recipe-preview-nutrient-grid > div').forEach((host,i) => {
            decorateItem(host, summary.primary[i], true);
        });
        section.querySelectorAll('.recipe-preview-nutrient-group').forEach((group,i) => {
            const {label,rows} = summary.groups[i];
            group.querySelectorAll('dl > div').forEach((host,j) => decorateItem(host,rows[j],false));
            group.append(action('Add nutrient to ' + label, () => addNutrient(label,model,refresh),'plus','Add Nutrient'));
        });
        focusKey = null;
    }
    return {decorate, decorateValues};
}

