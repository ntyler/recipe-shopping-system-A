/* One recipe template for the live preview, browser Print, and Open PDF.
 * Pure markup helpers deliberately have no dependency on the mounted editor.
 * The PDF service executes this trusted asset with its validated preview model.
 */
function recipePreviewEscapeHtml(value) {
    return String(value || '').replace(/[&<>]/g, character => ({'&':'&amp;', '<':'&lt;', '>':'&gt;'}[character]));
}

function recipePreviewEscapeAttribute(value) {
    return recipePreviewEscapeHtml(value).replace(/"/g, '&quot;');
}

function recipePreviewWebUrl(value) {
    try {
        const url = new URL(String(value || '').trim());
        return ['http:', 'https:'].includes(url.protocol) && Boolean(url.hostname);
    } catch (_) { return false; }
}

function recipePreviewIcon(name) {
    const paths = {
        more: '<path d="M5 12h.1M12 12h.1M19 12h.1" stroke-width="2.6"/>',
        download: '<path d="M12 3v12m-4.5-4.5 4.5 4.5 4.5-4.5M5 20h14"/>',
        expand: '<path d="M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5"/>',
        back: '<path d="m12 5-7 7 7 7M5 12h15"/>',
        sliders: '<path d="M3 6h3m4 0h11M3 12h11m4 0h3M3 18h5m4 0h9"/><circle cx="8" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>',
        chevronUp: '<path d="m6 15 6-6 6 6"/>',
        print: '<path d="M6 9V3h12v6M6 18H3V9h18v9h-3M6 14h12v7H6z"/><path d="M17 12h1"/>',
        pdf: '<path d="M14 2H5v20h14V7zM14 2v6h5M8 12h8M8 16h8"/>',
        external: '<path d="M6 18 18 6M7 6h11v11"/>',
        restaurant: '<path d="M3 10h18l-2-6H5l-2 6Zm2 0v10h14V10M9 20v-6h6v6M9 4l-1 6m7-6 1 6"/>',
        website: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3q-8 9 0 18 8-9 0-18Z"/>',
        creator: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
        cookbook: '<path d="M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14"/>',
        store: '<path d="M2 4h3l3 12h11l3-9H6"/><circle cx="9" cy="20" r="1"/><circle cx="18" cy="20" r="1"/>',
        plus: '<path d="M12 5v14M5 12h14"/>',
        chain: '<path d="m10 14 4-4m-6 2-2 2a4 4 0 0 0 6 6l3-3m1-5 2-2a4 4 0 0 0-6-6L9 7"/>',
        unlink: '<path d="m8 12-2 2a4 4 0 0 0 6 6l3-3m1-5 2-2a4 4 0 0 0-6-6L9 7M3 3l18 18"/>',
        minus: '<path d="M5 12h14"/>',
        clock: '<circle cx="12" cy="13" r="8"/><path d="M12 9v5l3 2M9 2h6M12 2v3"/>',
        cook: '<path d="M5 10h14v10H5zM3 10h18M8 6h8M12 3v3M2 13h3M19 13h3"/>',
        servings: '<path d="M4 3v6a3 3 0 0 0 6 0V3M7 3v18M19 3v18M19 3c-5 3-5 10 0 10"/>',
        image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8" cy="8" r="1"/><path d="m3 17 5-5 4 4 4-7 5 8"/>',
        heart: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z"/>',
        calories: '<path d="M12 2c1 6 6 7 6 13a6 6 0 0 1-12 0c0-3 2-5 3-7 0 4 2 5 3 5 2-3 2-6 0-11Z"/>',
        list: '<path d="M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1"/>',
        calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4m8-4v4"/>',
        chart: '<path d="M5 20V10M12 20V3M19 20V7" stroke-width="3"/>',
        note: '<path d="M5 2h10l5 5v15H5zM14 2v6h6M9 12h7M9 16h7"/>',
        carbs: '<path d="M20 3C8 2 2 8 6 15s15 3 14-12ZM4 21 15 9"/>',
        protein: '<path d="M6 8h12v8H6M3 5h3v14H3zM18 5h3v14h-3zM1 9v6M23 9v6"/>',
        fat: '<path d="M12 2 6 12a7 7 0 1 0 12 0ZM8 15c0 3 2 4 4 4"/>',
    };
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.clock}</svg>`;
}

function recipePreviewCuisineHtml(item) {
    const icon = item.image_url ? `<img src="${recipePreviewEscapeAttribute(item.image_url)}" alt="" aria-hidden="true">`
        : item.glyph ? `${recipePreviewEscapeHtml(item.glyph)} ` : '';
    return `<span class="recipe-preview-cuisine">${icon}${recipePreviewEscapeHtml(item.label)}</span>`;
}

function recipePreviewNoteEditorHtml(section) {
    return `<div data-preview-note-row><label>Section heading<input data-preview-note-field="heading" value="${recipePreviewEscapeAttribute(section.heading || '')}"></label>
        <label>Notes (one per line)<textarea data-preview-note-field="items" rows="3">${recipePreviewEscapeHtml((section.items || []).join('\n'))}</textarea></label>
        <button type="button" data-preview-action="remove-note">Remove section</button></div>`;
}

function recipePreviewSavedNotesHtml(sections) {
    return sections.map(section => `${section.heading ? `<h3>${recipePreviewEscapeHtml(section.heading)}</h3>` : ''}<ul>${section.items.map(item => `<li>${recipePreviewEscapeHtml(item)}</li>`).join('')}</ul>`).join('');
}

function recipePreviewIngredientTaskKey(url, requirementId, optionId, index) {
    return `ingredient|${url}|${requirementId}|${optionId || ''}|${index}`;
}

// One formatter for Quick Edit (base amounts), advanced editing, preview and
// PDF (already scaled amounts). Never interpret numbers inside a custom name.
function recipeChoiceAmount(item) {
    const quantity = String(item.quantity ?? '').trim();
    const unit = String(item.unit || '').trim();
    if (!quantity) return unit;
    const forms = {
        cup:'cups', tablespoon:'tablespoons', teaspoon:'teaspoons', pint:'pints', quart:'quarts',
        gallon:'gallons', ounce:'ounces', pound:'pounds', gram:'grams', kilogram:'kilograms',
        liter:'liters', milliliter:'milliliters', clove:'cloves', piece:'pieces', can:'cans',
        package:'packages', leaf:'leaves', slice:'slices', pinch:'pinches', dash:'dashes',
        link:'links', sprig:'sprigs', stalk:'stalks', bunch:'bunches', head:'heads',
        packet:'packets', jar:'jars', bottle:'bottles', box:'boxes', bag:'bags', container:'containers',
    };
    const key = unit.toLowerCase();
    const singular = Object.keys(forms).find(name => key === name || key === forms[name]);
    if (!singular) return [quantity, unit].filter(Boolean).join(' ');
    const [n, d] = quantity.split('/').map(Number);
    const plural = d ? n > d || quantity.includes(' ') : parseFloat(quantity) > 1;
    return quantity + ' ' + (plural ? forms[singular] : singular);
}

function recipeAutomaticChoiceLabel(options) {
    const clean = value => String(value || '').trim().replace(/\s+/g, ' ');
    const join = values => values.length > 2
        ? values.slice(0, -1).join(', ') + ', or ' + values.at(-1)
        : values.join(' or ');
    const groups = options.map(option => option.items.map(item => {
        const measure = recipePreviewMeasure(item);
        const amount = measure.amount;
        let name = clean(measure.name);
        // Normalize common sentence capitals without lowercasing brands, acronyms
        // or names such as Dijon mustard and Parmesan.
        if (amount) {
            name = name.replace(/^(?:of )?(Fish|Water|Butter|Milk|Oil|Chicken|Beef|Vegetable|Broth|Stock|Fresh|Frozen|Dried|Canned|Salt|Pepper)\b/, word => word.toLowerCase());
            name = name.replace(/^(fish|chicken|beef|vegetable) (Broth|Stock)$/, word => word.toLowerCase());
        }
        let prep = clean(item.preparation);
        if (prep && name.toLowerCase().includes(prep.toLowerCase())) prep = '';
        if (/^(fresh|frozen|dried|canned|raw|cooked)$/i.test(prep)) {
            name = prep + ' ' + name;
            prep = '';
        }
        return {amount, name, prep};
    }).filter(item => item.name)).filter(group => group.length);
    if (!groups.length) return '';
    const first = groups[0][0];
    if (groups.every(g => g.length === 1 && g[0].amount === first.amount && g[0].prep === first.prep)) {
        const names = groups.map(g => g[0].name);
        const forms = names.map(n => n.match(/^(fresh|frozen|dried|canned|raw|cooked) (.+)$/i));
        const wording = forms.every(m => m && m[2] === forms[0][2])
            ? join(forms.map(m => m[1])) + ' ' + forms[0][2] : join(names);
        return [first.amount, wording].filter(Boolean).join(' ') + (first.prep ? ', ' + first.prep : '');
    }
    return join(groups.map(group => group.map(({amount, name, prep}) =>
        [amount, name].filter(Boolean).join(' ') + (prep ? ', ' + prep : '')).join(' + ')));
}

function recipePreviewChoiceName(group) {
    const automatic = group.choice_label_mode === 'auto' && recipeAutomaticChoiceLabel(group.options);
    return automatic || group.print_heading || group.requirement_label || group.source_text || recipeAutomaticChoiceLabel(group.options);
}

function recipePreviewOptionHeading(option, {forSwap = false} = {}) {
    if (!option) return 'Choose an option';
    const names = option.items.map(item => item.ingredient?.trim()).filter(Boolean);
    const joined = names.join(' + ');
    const label = option.label?.trim();
    // Unnamed options can arrive as "Original" or a generated list of names.
    if (label && label !== 'Original' && label !== joined) return label;
    // Keep each alternative identifiable even when several start with the same ingredient.
    if (forSwap) return joined || 'this combination';
    if (names.length > 2) return names[0] + ' + ' + (names.length - 1) + ' more';
    return joined || 'Ingredient choice';
}

// Quantities have already been scaled by the preview service. Only change
// their presentation here, leaving the authored and shopping rows intact.
function recipePreviewUnitRule(item) {
    const unit = String(item.unit || '').trim();
    const id = item.displayRule?.id;
    const each = id === 'count_each' || /^each$/i.test(unit);
    const piece = id === 'count_piece' || /^(?:pieces?|pcs?|count)$/i.test(unit);
    const mode = item.displayRule?.mode || (each || piece ? 'automatic' : 'always');
    // Quick Edit exposes stored units, except when a quantity already conveys
    // an automatic count. The ingredient dialog still shows the actual unit.
    const showStored = item.showStoredUnits && !(each && String(item.quantity ?? '').trim());
    const hidden = !showStored && (mode === 'hidden' || (mode === 'automatic' && (each || (piece && item.size))));
    return {hidden, each, piece};
}

function recipePreviewMeasure(item) {
    const quantity = String(item.quantity ?? '').trim();
    let name = String(item.ingredient || '').trim();
    const size = String(item.size || '').trim();
    const {hidden, each, piece} = recipePreviewUnitRule(item);
    const qualifier = /^(to taste|as needed)$/i;
    const suffix = qualifier.test(quantity) ? quantity : !hidden && qualifier.test(item.unit) ? item.unit : '';
    let amount = hidden ? quantity : recipeChoiceAmount(item);
    if (suffix) {
        amount = '';
        name = name.charAt(0).toUpperCase() + name.slice(1);
        if (!name.toLowerCase().endsWith(suffix.toLowerCase())) name += ', ' + suffix.toLowerCase();
    } else if (size && !name.toLowerCase().startsWith(size.toLowerCase() + ' ')) {
        if (each || (piece && hidden)) amount = [amount, size].filter(Boolean).join(' ');
        else name = size + ' ' + name;
    }
    if (piece && !hidden && !/^of\b/i.test(name) && (size || /^(chocolate|bread|toast|cheese|cake|butter|fruit)$/i.test(name))) {
        amount += ' of';
    }
    // Inflect only explicit counts. Leave mass measurements, product
    // names containing numbers, and nouns already in the plural alone.
    const fraction = quantity.match(/^(\d+)\s*\/\s*(\d+)$/);
    const plural = fraction ? Number(fraction[1]) > Number(fraction[2])
        : Number(quantity) > 1 || /^[1-9]\d* \d+\/\d+$/.test(quantity);
    const mass = /\b(?:flour|milk|oil|sugar|butter|salt|water|rice|cheese|chocolate|bread|fruit|fish|chicken|beef|juice|garlic|honey|cream|pepper powder)$/i;
    if ((each || (piece && hidden)) && plural && /^[a-z ]+$/i.test(name) && !/s$/i.test(name) && !mass.test(name)) {
        if (/[^aeiou]y$/i.test(name)) name = name.slice(0,-1) + 'ies';
        else name += /(?:x|z|ch|sh|tomato|potato)$/i.test(name) ? 'es' : 's';
    }
    const seen = new Set([quantity, name].map(text => text.toLowerCase()));
    const notes = [item.preparation, item.notes].map(v => String(v || '').trim()).filter(value => {
        const key = value.toLowerCase().replace(/\.$/,'');
        if (!key || seen.has(key) || (qualifier.test(key) && name.toLowerCase().endsWith(key))) return false;
        seen.add(key);
        return true;
    });
    return {amount, name, notes:notes.join(' · '), noteParts:notes};
}

function recipePreviewAlternative(option, selected) {
    const sameMeasure = selected.length === 1 && option.items.length === 1
        ? recipePreviewMeasure(selected[0]).amount : '';
    const parts = option.items.map(item => {
        const {amount, name, notes} = recipePreviewMeasure(item);
        const text = [amount === sameMeasure ? '' : amount, name].filter(Boolean).join(' ');
        // Keep concise preparation qualifiers. Instructions belong to the
        // selected row and will follow it when the user switches back.
        return notes && !/[.!?]$/.test(notes) ? text + ' (' + notes + ')' : text;
    });
    return parts.join(' + ');
}

function recipePreviewSubstitutes(group, prefix = ' or ', selected = group.items) {
    const others = group.options.filter(o => o.id !== group.selected_option_id);
    const labels = others.map(o => recipePreviewAlternative(o, selected)).filter(Boolean);
    if (!labels.length) return '';
    return '<span class="recipe-print-substitutes">' +
        recipePreviewEscapeHtml(prefix + labels.join(' or ')) + '</span>';
}

function recipePreviewTotalsHtml(recipe, ingredientRow, choices) {
    const esc = recipePreviewEscapeHtml;
    const origins = new Map();
    for (const group of choices.values()) {
        if (group.items.length === 1) continue;
        const selected = group.options.find(o => o.id === group.selected_option_id);
        const name = selected?.label && selected.label !== 'Original'
            ? selected.print_label || selected.label : recipePreviewOptionHeading(selected);
        origins.set(group.requirement_id, `${name} bundle`);
    }
    // A substitute for one contribution must never appear to replace the
    // entire combined quantity. Qualify it with its own amount.
    const printed = new Set();
    return recipe.combined_ingredients.map(summary => {
        const first = summary.sources[0].index;
        const original = recipe.ingredients[first];
        // The legacy total omits 'each'. Resolve the final unit after any
        // promotion (e.g. teaspoons to tablespoons), before applying visibility.
        const total = recipeDisplayRow({...summary, size:original.size, unit:summary.unit || original.unit}, recipe);
        // Combined rows already inflect count labels on the server. For
        // "each", start from authored names so the same mass-noun rules apply.
        if (recipePreviewUnitRule(total).each) total.ingredient = original.ingredient;
        const substitutes = total.sources.map(({index}) => {
            const group = choices.get(recipe.ingredients[index].requirement_id);
            if (!group || printed.has(group.requirement_id)) return '';
            printed.add(group.requirement_id);
            if (group.items.length === 1 && total.sources.length === 1) return recipePreviewSubstitutes(group);
            return recipePreviewSubstitutes(group, ' Instead of ' + recipePreviewAlternative(group, []) + ', use ', []);
        }).join('');
        if (total.sources.length === 1) {
            return ingredientRow({...original, ...total}, first, true, origins.get(original.requirement_id), substitutes);
        }
        const measure = recipePreviewMeasure(total);
        const amount = [measure.amount, measure.name].filter(Boolean).join(' ');
        const quantity = measure.amount ? `<span class="recipe-preview-amount">${esc(measure.amount)}</span> ` : '';
        const part = text => {
            const number = text.match(/^(?:\d+ )?\d+(?:\/\d+|\.\d+)?/);
            return number ? recipePreviewMeasure({...total, quantity:number[0], size:''}).amount : text;
        };
        const split = total.optional_amount
            ? `<small class="recipe-total-split">${esc(part(total.required_amount))} required + ${esc(part(total.optional_amount))} optional</small>` : '';
        const optional = total.optional ? '<span class="recipe-preview-ingredient-type">Optional</span>' : '';
        // Source rows are interactive on screen only. Carry their cooking guidance
        // onto the printed total once, without repeating amounts or source names.
        const guidance = new Map();
        const sources = total.sources.map(source => {
            const sourceRow = recipe.ingredients[source.index];
            const item = {...sourceRow, ...source};
            if (recipePreviewUnitRule(item).each) item.ingredient = sourceRow.ingredient;
            for (const part of recipePreviewMeasure(item).noteParts) {
                const key = part.toLowerCase().replace(/\s+/g, ' ').replace(/\.$/, '');
                if (!guidance.has(key)) guidance.set(key, part);
            }
            return ingredientRow(item, source.index, true, origins.get(item.requirement_id) || 'Standard ingredient');
        }).join('');
        const notes = guidance.size
            ? `<small class="recipe-ingredient-note" data-print-only>${esc([...guidance.values()].join(' · '))}</small>` : '';
        const buyAs = total.buy_as_label
            ? `<small class="recipe-preview-buy-as">Buy as: ${esc(total.buy_as_label)}</small>` : '';
        return `<li class="recipe-preview-choice-group recipe-preview-total">
            <input type="checkbox" data-preview-choice-check aria-label="Mark all ${recipePreviewEscapeAttribute(amount)} as prepared">
            <details data-preview-total>
                <summary><span class="recipe-preview-choice-title">${quantity}${esc(measure.name)}${optional}${split}${buyAs}${substitutes}${notes}</span>
                    <span class="recipe-preview-choice-chevron" aria-hidden="true">›</span></summary>
                <ul data-screen-only>${sources}</ul>
            </details></li>`;
    }).join('') || '<li>No ingredients specified.</li>';
}

// The editor manages every option. The cooking checklist has just one active
// list, with separate buttons for the remaining options in authored order.
function recipePreviewDisclosure(option) {
    if (!option || typeof recipeChoiceDisclosure !== 'function') return '';
    const note = recipeChoiceDisclosure(option.label, option.items);
    return note ? `<small class="recipe-choice-disclosure" data-screen-only>${recipePreviewEscapeHtml(note)}</small>` : '';
}

function recipePreviewSwaps(group, alternatives, ingredientRow) {
    const esc = recipePreviewEscapeHtml;
    return alternatives.map(option => {
        const multiple = option.items.length > 1;
        const compact = !multiple && group.items.length === 1;
        const measure = multiple ? null : recipePreviewMeasure(option.items[0]);
        const name = multiple ? recipePreviewOptionHeading(option, {forSwap:true}) : compact
            ? recipePreviewAlternative(option, group.items) : measure.name;
        const rows = option.items.map((item, i) => ingredientRow(item, i, false)).join('');
        const detail = multiple ? recipePreviewAlternative(option, []) : compact ? '' : measure.amount;
        const description = 'Use ' + name + (detail && /[^+\s]/.test(detail) ? ', ' + detail : '');
        return `<div class="recipe-preview-choice-option${compact ? ' recipe-swap-compact' : ''}" data-selected="false">
            <button type="button" class="recipe-swap-label" data-preview-swap value="${recipePreviewEscapeAttribute(option.id)}"
                aria-label="${recipePreviewEscapeAttribute(description)}">Use ${esc(name)}</button>
            ${recipePreviewDisclosure(option)}<ul>${rows}</ul></div>`;
    }).join('');
}

function recipeDisplayRow(item, recipe) {
    const key = String(item.unit || '').trim().toLowerCase();
    return {...item, displayRule:recipe.unit_display?.[key], showStoredUnits:recipe.showStoredUnits};
}

function recipePreviewIngredientsHtml(model, url, expandedChoices = new Set(), combined = false, editing = false) {
    // Use transient copies. Quick Edit, print and cooking can share a model.
    const recipe = {...model, showStoredUnits:editing};
    const prepare = item => recipeDisplayRow(item, recipe);
    recipe.ingredients = (model.ingredients || []).map(prepare);
    recipe.ingredient_groups = (model.ingredient_groups || []).map(group => ({
        ...group, items:group.items.map(prepare),
        options:(group.options || []).map(option => ({...option, items:option.items.map(prepare)}))
    }));
    const choices = new Map((recipe.ingredient_groups || []).filter(g => g.is_choice).map(g => [g.requirement_id,g]));
    const ingredientRow = (item, index, active = true, origin = '', substitutes = '') => {
        const {amount, name, notes} = recipePreviewMeasure(item);
        const key = recipePreviewIngredientTaskKey(url, item.requirement_id || index, item.option_id, item.component_index ?? index);
        const typeKey = item.ingredient_type_key || String(item.section || item.ingredient_type || (item.optional ? 'optional' : 'main')).trim().toLowerCase().replace(/[_-]+/g, ' ').replace(/\s+/g, ' ');
        const type = item.ingredient_type_label || item.section || item.ingredient_type || typeKey;
        const fallback = !['main','misc'].includes(typeKey);
        const screen = item.type_in_recipe ?? fallback, print = item.type_in_pdf ?? fallback;
        const visibility = screen && print ? '' : screen ? ' data-screen-only' : ' data-print-only';
        let typeBadge = screen || print ? `<span class="recipe-preview-ingredient-type"${visibility} aria-label="Type: ${recipePreviewEscapeAttribute(type)}">${recipePreviewEscapeHtml(type)}</span>` : '';
        if (typeKey === 'optional' || item.optional === true) {
            const optional = typeKey === 'optional';
            const only = !optional || (!screen && !print) ? '' : screen ? ' data-print-only' : ' data-screen-only';
            if (!optional || !screen || !print) typeBadge += `<small class="recipe-optional-note"${only}> (Optional)</small>`;
        }
        const buyAs = item.buy_as_label ? `<small class="recipe-preview-buy-as">(Buy as: ${recipePreviewEscapeHtml(item.buy_as_label)})</small>` : '';
        const source = origin ? `<small class="recipe-total-source" data-screen-only>${recipePreviewEscapeHtml(origin)}</small>` : '';
        const sourceIndex = combined ? ` data-preview-source-index="${index}"` : '';
        const note = notes ? `<small class="recipe-ingredient-note">${recipePreviewEscapeHtml(notes)}</small>` : '';
        const description = recipePreviewEscapeHtml(name) + buyAs + typeBadge + substitutes + note;
        return `<li${sourceIndex} data-preview-requirement-id="${recipePreviewEscapeAttribute(item.requirement_id || '')}" data-preview-option-id="${recipePreviewEscapeAttribute(item.option_id || '')}" data-preview-component="${Number(item.component_index ?? 0)}" class="${active ? 'recipe-task-row' : 'recipe-preview-option-item'}" data-preview-ingredient-type="${recipePreviewEscapeAttribute(typeKey)}">
            ${active ? `<input type="checkbox" class="recipe-task-check" aria-label="Mark ${recipePreviewEscapeAttribute(item.ingredient)} as prepared" data-task-key="${recipePreviewEscapeAttribute(key)}">` : ''}
            <div class="${active ? 'recipe-task-text' : 'recipe-preview-option-text'}"><span class="recipe-preview-amount">${recipePreviewEscapeHtml(amount)}</span>${amount && source ? '&nbsp;' : ' '}<span>${active ? description : `<span class="recipe-option-description">${description}</span>`}</span>${source}</div></li>`;
    };
    if (combined && recipe.combined_ingredients) return recipePreviewTotalsHtml(recipe, ingredientRow, choices);
    return (recipe.ingredient_groups || []).map(group => {
        const alternatives = group.is_choice ? group.options.filter(o => o.id !== group.selected_option_id) : [];
        if (!alternatives.length) {
            const warning = recipePreviewDisclosure(group.options?.find(o=>o.id===group.selected_option_id));
            return (warning?`<li data-screen-only>${warning}</li>`:'') + group.items.map((item,index) => ingredientRow(item,index)).join('');
        }
        const single = group.items.length === 1;
        const chosen = group.options.find(option => option.id === group.selected_option_id);
        const selection = recipePreviewOptionHeading(chosen);
        const substitutes = single ? recipePreviewSubstitutes(group) : '';
        const active = group.items.map((item, i) => ingredientRow(item, i, true, '', substitutes)).join('');
        const kind = group.options.some(o => o.items.length > 1) ? 'bundle' : 'option';
        const options = editing ? group.options.map(option => {
            const selected = option.id === group.selected_option_id;
            const label = recipePreviewOptionHeading(option);
            const rows = selected ? active : option.items.map((item, i) => ingredientRow(item, i, false)).join('');
            return `<div class="recipe-preview-choice-option" data-selected="${selected}">
                <label class="recipe-preview-option-heading" title="Choose this ${kind} as the recipe default">
                    <input type="radio" name="preview-choice-${recipePreviewEscapeAttribute(group.requirement_id)}" value="${recipePreviewEscapeAttribute(option.id)}" data-preview-choice-option data-preview-requirement="${recipePreviewEscapeAttribute(group.requirement_id)}" ${selected ? 'checked' : ''}>
                    <span class="recipe-choice-label">${recipePreviewEscapeHtml(label)}</span>${option.is_default ? '<small class="recipe-preview-option-selected">Default</small>' : ''}
                </label>${recipePreviewDisclosure(option)}<ul>${rows}</ul></div>`;
        }).join('') : recipePreviewSwaps(group, alternatives, ingredientRow);
        // The radio group describes the requirement. Swap always identifies the current selection.
        const groupLabel = editing ? 'Choose one ' + kind + ' for ' + recipePreviewChoiceName(group) : 'Alternatives to ' + selection;
        return `<li class="recipe-preview-choice-group recipe-preview-bundle${single ? ' recipe-preview-single' : ''}${editing ? '' : ' recipe-swap-group'}">
            <details data-preview-choice="${recipePreviewEscapeAttribute(group.requirement_id)}" ${editing ? '' : 'name="recipe-ingredient-swap"'} ${expandedChoices.has(group.requirement_id) ? 'open' : ''}>
            <summary aria-label="Swap ${recipePreviewEscapeAttribute(selection)}">
                <span class="recipe-preview-choice-chevron" aria-hidden="true">›</span>
                ${editing || !single ? `<span class="recipe-preview-selection">${recipePreviewEscapeHtml(selection)}</span>` : ''}
                <span class="recipe-swap">Swap ${recipePreviewIcon('chevronUp')}</span>
            </summary>
            <div class="recipe-preview-choice-options" role="${editing ? 'radiogroup' : 'group'}" aria-label="${recipePreviewEscapeAttribute(groupLabel)}">${options}</div></details>
            ${editing ? '' : `${recipePreviewDisclosure(chosen)}<ul>${active}</ul>`}
            ${single ? '' : recipePreviewSubstitutes(group, 'Alternatively, use ')}</li>`;
    }).join('') || '<li>No ingredients specified.</li>';
}

function recipePreviewEquipmentHtml(recipe, url) {
    if (!recipe.equipment?.length) return '<p class="recipe-preview-empty">No equipment specified.</p>';
    return `<ul>${recipe.equipment.map(item => `<li class="recipe-task-row"><input type="checkbox" class="recipe-task-check" aria-label="Mark ${recipePreviewEscapeAttribute(item.name)} as ready" data-task-key="${recipePreviewEscapeAttribute(`equipment|${url}|${item.id}`)}"><span class="recipe-task-text">${recipePreviewEscapeHtml(item.name)}</span></li>`).join('')}</ul>`;
}

function recipePreviewInstructionMetadata(step) {
    const names = list => Array.isArray(list) ? list.filter(value => typeof value === 'string').join(', ') : '';
    const equipment = names(step.equipment_used), ingredients = names(step.ingredients_used);
    const values = [step.time ? `Time: ${step.time}` : '', step.temperature ? `Temp: ${step.temperature}` : '',
        ingredients ? `Ingredients: ${ingredients}` : '', equipment ? `Uses: ${equipment}` : ''].filter(Boolean);
    return values.length ? `<small class="recipe-preview-step-meta">${recipePreviewEscapeHtml(values.join(' · '))}</small>` : '';
}

function recipePreviewNutritionHtml(recipe, editing) {
    if (!recipe.nutrition?.length && !editing) return '<p class="recipe-preview-empty">Nutrition is not available for this recipe.</p>';
    const summary = recipe.nutrition_summary, esc = recipePreviewEscapeHtml;
    const printRows = [...summary.primary.filter(row => row.value), ...summary.groups.flatMap(group => group.rows)];
    return `<div class="recipe-preview-nutrient-grid">${summary.primary.map(row => `<div>${recipePreviewIcon(row.icon)}<span><strong>${esc(row.value || 'Not provided')}</strong><span>${esc(row.label)}</span></span></div>`).join('')}</div>
        <div class="recipe-preview-nutrient-details">${summary.groups.map(group => `<section class="recipe-preview-nutrient-group"><h3>${esc(group.label)}</h3><dl>${group.rows.map(row => `<div><dt>${esc(row.label)}</dt><dd>${esc(row.value)}</dd></div>`).join('')}</dl></section>`).join('')}</div>
        <p class="recipe-preview-print-nutrition">${printRows.map(row => `<span>${esc(row.label)}: ${esc(row.value)}</span>`).join(' | ')}</p>
        <p class="recipe-preview-nutrition-note">${esc(summary.note)}</p>`;
}

function recipePreviewPrintRatingHtml(rating) {
    const score = Number.isInteger(rating) && rating >= 1 && rating <= 5 ? rating : 0;
    const stars = [1, 2, 3, 4, 5].map(value => `
        <svg viewBox="0 0 24 24" aria-hidden="true" stroke-width="1.7" stroke-linejoin="round"
             ${value <= score ? 'fill="#178458" stroke="#178458"' : 'fill="none" stroke="#72777b"'}>
            <path d="M12 2 15 8.5 22 9.4 17 14.4 18.2 21.5 12 18 5.8 21.5 7 14.4 2 9.4 9 8.5Z"/>
        </svg>`).join('');
    return score ? `${stars}<span>${score}/5</span>` : stars;
}

// The shared renderer only emits public attribution and web links. Internal
// navigation is added by the live editor after this markup is mounted.
function recipePreviewSourceHtml(r, restaurant, author) {
    const esc = recipePreviewEscapeHtml;
    const attribution = r.source_attribution || {};
    let {kind, name} = attribution;
    if (restaurant) {
        kind = 'restaurant';
        name = restaurant;
    } else if (restaurant === '' && kind === 'restaurant') {
        kind = name = '';
    }
    const raw = attribution.url ?? r.source_url;
    const url = recipePreviewWebUrl(raw) ? raw : '';
    const host = url && new URL(url).hostname.replace(/^www\./, '');
    const same = (a,b) => String(a || '').trim().toLowerCase() === String(b || '').trim().toLowerCase();
    const labels = {restaurant:'Restaurant', store:'Store', website:'Website', cookbook:'Cookbook', creator:'Created by', source:'Source'};
    const parts = [];
    const justHost = !name || (kind === 'website' && same(name,host));
    if (!justHost) {
        const duplicate = kind === 'cookbook' && same(name,r.cookbook_name);
        const icon = kind === 'source' ? 'website' : kind;
        parts.push(`<span class="preview-source-identity preview-source-${recipePreviewEscapeAttribute(kind)}"${duplicate ? ' data-print-only' : ''}>${recipePreviewIcon(icon)}<span>${esc(labels[kind] || 'Source')}:</span> <strong>${esc(name)}</strong></span>`);
    }
    if (author && !same(author,name)) {
        parts.push(`<span class="recipe-preview-source-author">By ${esc(author)}</span>`);
    }
    if (url) {
        const prefix = justHost ? recipePreviewIcon('website') + 'Website: ' : '';
        parts.push(`<span class="preview-source-web">${prefix}<a href="${recipePreviewEscapeAttribute(url)}" target="_blank" rel="noopener noreferrer">${esc(host)}${recipePreviewIcon('external')}</a></span>`);
    }
    return parts.length ? `<p class="recipe-preview-source${!url && !name ? ' recipe-preview-author-only' : ''}">${parts.join(' ')}</p>` : '';
}

function recipePreviewCardHtml(r, context = {}) {
    const esc = recipePreviewEscapeHtml;
    const url = context.url || r.source_url || '';
    const notesOpen = Boolean(context.notesOpen), favorite = Boolean(context.favorite ?? r.favorite);
    const rating = context.rating ?? r.rating ?? 0;
    const expandedChoices = context.expandedChoices || new Set();
    const author = r.author && typeof r.author === 'object' ? r.author.name : r.author;
    const metrics = [['prep_time','Prep Time','clock'],['cook_time','Cook Time','cook'],['total_time','Total Time','clock'],['servings','Servings','servings']];
    if (r.inactive_time) metrics.splice(2,0,['inactive_time','Inactive Time','clock']);
    const printMetadata = [['course','Course'],['cuisine','Cuisine'],['dietary_preferences','Dietary Preferences'],
        ['main_ingredient','Main Ingredient'],['cooking_method','Cooking Method'],['occasion','Occasion'],
        ['custom_tags','Custom Tags'],['prep_time_group','Prep Time Group'],['author','Author']]
        .filter(([key]) => r[key] && !(key === 'author' && r.source_attribution?.kind === 'creator' && author === r.source_attribution.name))
        .map(([key,label]) => `<div class="recipe-preview-metadata-field" data-field="${key}"><span class="recipe-preview-metadata-label">${label}</span><span class="recipe-preview-metadata-value">${key === 'cuisine' && r.cuisine_items?.length ? r.cuisine_items.map(recipePreviewCuisineHtml).join(', ') : esc(r[key])}</span></div>`).join('');
    return `
        <header class="recipe-preview-summary">
            <div class="recipe-preview-photo" data-preview-image>${r.image_url ? `<img src="${recipePreviewEscapeAttribute(r.image_url)}" alt="${recipePreviewEscapeAttribute(r.title)}">` : `<span class="recipe-preview-no-image">${recipePreviewIcon('image')}No recipe image</span>`}
                <button type="button" class="recipe-favorite-button recipe-preview-favorite" data-recipe-favorite data-recipe-url="${recipePreviewEscapeAttribute(url)}" data-recipe-name="${recipePreviewEscapeAttribute(r.title)}" aria-label="${favorite ? 'Remove from' : 'Add to'} favorites" aria-pressed="${favorite}" data-preview-action="favorite">${recipePreviewIcon('heart')}</button></div>
            <div class="recipe-preview-summary-text">
                <span class="recipe-preview-print-heart" role="img" aria-label="${favorite ? 'Favorite' : 'Not a favorite'}">${recipePreviewIcon('heart')}</span>
                <h1>${esc(r.title)}</h1>
                <div class="recipe-preview-print-rating">${recipePreviewPrintRatingHtml(rating)}</div>
                <div class="recipe-preview-rating" data-shared-rating-control data-rating-mode="recipe" role="radiogroup" aria-label="Recipe rating: ${rating} out of 5">${[1,2,3,4,5].map(value => `<button type="button" class="recipe-edit-rating-star" data-rating-value="${value}" data-preview-rating="${value}" role="radio" aria-label="${value} star${value === 1 ? '' : 's'}" aria-checked="${rating === value}">${value <= rating ? '★' : '☆'}</button>`).join('')}<button type="button" class="recipe-preview-clear-rating" data-preview-rating="0" aria-label="Clear rating" ${rating ? '' : 'hidden'}>Clear</button></div>
                <div class="recipe-preview-tags">${(r.tags || []).map(tag => {
                    const cuisine = r.cuisine_items?.find(item => item.source_label === tag || item.label === tag);
                    return `<span>${cuisine ? recipePreviewCuisineHtml(cuisine) : esc(tag)}</span>`;
                }).join('')}</div>
                <dl class="recipe-preview-assignment">${[['Cookbook',r.cookbook_name || 'Unassigned'],['Section',r.menu_section || 'Not specified'],['Menu Price (optional)',r.menu_price || 'Not set']].map(([label,value]) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
                ${recipePreviewSourceHtml(r, context.restaurant, author)}
                ${r.description ? `<p class="recipe-preview-description">${esc(r.description)}</p>` : ''}</div>
        </header>
        <div class="recipe-preview-metrics">${metrics.map(([key,label,icon]) => `<div data-preview-metric="${key}">${recipePreviewIcon(icon)}<span><span>${label}</span><strong>${esc(String(r[key] || 'Not specified'))}</strong></span></div>`).join('')}</div>
        ${printMetadata ? `<div class="recipe-preview-print-metadata">${printMetadata}</div>` : ''}
        <div class="recipe-preview-columns">
            <section class="recipe-preview-ingredients">
                <div class="recipe-preview-section-heading"><h2>Ingredients</h2>
                    ${!r.combined_ingredients ? '' : `<div class="recipe-preview-segment recipe-ingredient-toggle" role="group" aria-label="Ingredient view">
                        <button type="button" data-ingredient-view="detailed" aria-pressed="${!context.combined}">Detailed</button>
                        <button type="button" data-ingredient-view="combined" aria-pressed="${Boolean(context.combined)}">Combined</button>
                    </div>`}
                    <button type="button" data-preview-action="shopping" aria-label="Add to shopping list">${recipePreviewIcon('plus')}Add to list</button>
                </div>
                <ul>${recipePreviewIngredientsHtml(r, url, expandedChoices, context.combined, context.editing)}</ul>
            </section>
            <section class="recipe-preview-equipment"><div class="recipe-preview-section-heading"><h2>Equipment</h2></div>${recipePreviewEquipmentHtml(r, url)}</section>
        <section class="recipe-preview-instructions"><h2>Instructions</h2><ol>${(r.instructions || []).map((step,index) => `<li data-preview-step-id="${recipePreviewEscapeAttribute(step.instruction_id || step.step_id || step.row_id || step.id || '')}"><span class="recipe-preview-step-number" aria-hidden="true">${index+1}</span><div>${step.section ? `<strong class="recipe-preview-step-section">${esc(step.section)}</strong>` : ''}${esc(step.instruction || step.text || '')}${recipePreviewInstructionMetadata(step)}</div></li>`).join('') || '<li>No instructions specified.</li>'}</ol></section>
        </div>
        <section class="recipe-preview-nutrition" data-preview-nutrition><div class="recipe-preview-section-heading"><h2>Nutrition</h2>
            <div class="recipe-preview-segment recipe-preview-nutrition-toggle" role="group" aria-label="Nutrition display">${[['per_serving','Per serving'],['whole_recipe','Whole recipe']].map(([mode,label]) => `<button type="button" data-preview-nutrition-mode="${mode}" aria-pressed="${r.nutrition_mode === mode}" ${r.nutrition_modes.includes(mode) ? '' : 'disabled'}>${label}</button>`).join('')}</div>
            <span class="recipe-preview-nutrition-yield" aria-live="polite">${esc(r.nutrition_context)}</span></div>
            ${r.nutrition_notice ? `<p class="recipe-preview-nutrition-note">${esc(r.nutrition_basis)}. ${esc(r.nutrition_notice)}</p>` : ''}
            <div data-preview-nutrition-values>${recipePreviewNutritionHtml(r, context.editing)}</div></section>
        <details class="recipe-preview-notes" data-preview-notes ${notesOpen ? 'open' : ''}><summary>Recipe Notes</summary>
                <p>Permanent recipe notes shared with the editor. Save Notes before printing.</p>
                <fieldset ${context.notesBusy ? 'disabled' : ''}><div data-preview-note-rows>${(context.recipeNotes || r.recipe_notes || []).map(recipePreviewNoteEditorHtml).join('')}</div>
                <div class="recipe-preview-note-actions"><button type="button" data-preview-action="add-note">Add note section</button><button type="button" data-preview-action="save-notes">Save Notes</button></div></fieldset>
                <p data-preview-notes-status role="status" aria-live="polite"></p>
        </details>
        <section class="recipe-preview-print-notes" data-preview-print-notes><h2>Recipe Notes</h2>${recipePreviewSavedNotesHtml(r.saved_recipe_notes || [])}</section>`;
}

function recipePreviewPrintBundleInfo(options) {
    return !options.combine_ingredients && options.print_bundle_info !== false;
}

function recipePreviewApplyPrintOptions(page, options, model) {
    page.querySelector('[data-preview-image]')?.toggleAttribute('hidden', !options.show_image);
    page.querySelector('[data-preview-nutrition]')?.toggleAttribute('hidden', !options.show_nutrition);
    page.querySelector('.recipe-preview-summary')?.classList.toggle('without-image', !options.show_image);
    const card = page.querySelector('.recipe-preview-card');
    card.dataset.textSize = options.text_size;
    card.dataset.printBundleInfo = recipePreviewPrintBundleInfo(options);
    card.dataset.printSubstitutes = options.print_substitutes === true;
    card.dataset.printFavoritesRating = options.show_favorites_rating !== false;
    page.querySelector('[data-preview-print-notes]')?.toggleAttribute('hidden', !options.print_notes || !model?.saved_recipe_notes?.length);
}
