import {dialog,fitDialog} from './recipe-preview-edit-controls.js';
import {editorRows,addStepItem} from './recipe-preview-edit.js';
import {reference,referenceRows} from './recipe-preview-step-editor.js';
import {fields,kinds,metadata,suggestions,selectedChanges,applyChanges,existing} from './recipe-step-suggestions.js';
import {normalizedName} from './recipe-preview-step-detection.js';
import {renderReview} from './recipe-step-review.js';

const esc = recipePreviewEscapeHtml;
const title = 'Auto-Fill Step Details';
const instructions = () => editorRows('step').sort((a,b) =>
    Number(a.querySelector('[data-field=step_number]')?.value) - Number(b.querySelector('[data-field=step_number]')?.value));

function describe(ref,kind) {
    const {item,master,row,name} = ref;
    const aliases = [item.purchasable_item,master?.name,...(master?.aliases || [])];
    const groups = kind === 'ingredient' && row ? recipeChoiceGroups(row) : [];
    const selected = groups.length && (recipeChoiceDefault(row,groups) || groups[0].id);
    const members = group => group.values.map(v => [v.ingredient,v.preparation,
        recipeIngredientIsOptional(v) ? '(optional)' : ''].filter(Boolean).join(' ')).join(' + ');
    for (const group of groups) {
        // A selected bundle's components resolve to the parent, never separate recipe rows.
        if (group.id === selected) for (const value of group.values) aliases.push(value.ingredient);
    }
    return {name,aliases:[...new Set(aliases.filter(Boolean))],masterId:master?.id,
        preparation:item.preparation,optional:recipeIngredientIsOptional(item),
        choices:groups.map(members),selected:groups.filter(g => g.id === selected).map(members)};
}

function readStep(row,local) {
    const meta = row?.recipeStepMetadata || {};
    const step = {text:local ? local.form.elements.instruction.value.trim() : row.querySelector('[data-field=text]').value.trim()};
    for (const key of ['section','time','temperature']) step[key] = local ? local.fields[key].get() : String(meta[key] || '');
    for (const kind of kinds) {
        const current = meta[metadata[kind]];
        step[kind] = local ? local.panels[kind].items.filter(ref => ref.checked).map(ref => ref.name)
            : Array.isArray(current) ? current.filter(value => typeof value === 'string') : [];
    }
    return step;
}

function capture(target) {
    const local = target?.form ? target : null;
    const rows = instructions();
    if (local && !local.row) rows.push(null);
    const number = target ? rows.indexOf(target.row || null) + 1 : 0;
    const {recipe} = collectRecipeEditorPayload();
    const draft = {title:recipe.display_name || recipe.recipe_title, description:recipe.description,
        steps:rows.map(row => readStep(row,local && row === (local.row || null) ? local : null))};
    // Keep rows, images and master records local to the review, outside the AI request.
    const references = {};
    for (const kind of kinds) {
        const refs = local ? local.panels[kind].items : referenceRows(kind,{},editorRows);
        references[kind] = refs.filter(ref => !ref.missing);
        draft[kind] = references[kind].map(ref => describe(ref,kind));
    }
    return {draft,rows,number,local,references};
}

function configuration({draft,number}) {
    if (!draft.steps.length) return '<p>Add an instruction before analyzing step details.</p>';
    const options = draft.steps.map(({text},i) => `<option value="${i+1}" ${i+1===number?'selected':''}>Step ${i+1} · ${esc(text.slice(0,65))}</option>`);
    return `<p>Analyze the current instructions, then review suggestions before changing your draft.</p>
        <fieldset class="analysis-modes"><legend>Analysis mode</legend>
        ${[['fill','Fill Missing Details','Keep existing values and fill gaps.'],
            ['review','Reanalyze All Steps','Review possible changes to existing values.'],
            ['single','Analyze This Step','Review one step in context.']].map(([key,name,help]) =>
            number && key !== 'single' ? '' : `<label><input type="radio" name="mode" value="${key}"
                ${key === (number ? 'single' : 'fill') ? 'checked' : ''}>
                <span><strong>${name}</strong>${key==='fill' ? '<em>Recommended</em>' : ''}<small>${help}</small></span></label>`).join('')}
        <select aria-label="Instruction" name="step" ${number?'disabled':'hidden'}>${options.join('')}</select></fieldset>
        <fieldset><legend>Details to check</legend><div class="analysis-fields">
            ${Object.entries(fields).map(([key,name]) => `<label class="quick-check">
                <input type="checkbox" name="fields" value="${key}" checked>${name}</label>`).join('')}
        </div></fieldset>
        <small>AI suggestions may use your plan’s allowance. Times and temperatures are detected locally.</small>`;
}

async function analyze(recipe, controller) {
    const detected = suggestions(recipe);
    const missing = {};
    for (const kind of kinds) missing[kind] = [...new Set(detected.flatMap(card =>
        card.changes.filter(c => c.key === kind && c.status === 'Missing').map(c => c.value)))];
    if (recipe.fields.every(key => ['time','temperature'].includes(key))) return {cards:detected};
    const timeout = setTimeout(() => controller.abort(),45000);
    try {
        const response = await fetch('/api/recipe/analyze_steps',{
            method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'fetch'},
            body:JSON.stringify({...recipe,missing}, (key,value) => key === 'masterId' ? undefined : value),
            signal:controller.signal,
        });
        const data = await response.json();
        syncOpenAiUsageDashboardFromResponse(data);
        if (!response.ok || !data.ok) {
            return {cards:detected,notice:data.error || 'AI analysis is unavailable.'};
        }
        return {cards:suggestions(recipe,data),notice:data.status === 'unavailable' ? 'AI analysis is unavailable.' : ''};
    } catch {
        return {cards:detected,notice:controller.signal.aborted ? 'AI analysis timed out.' : 'AI analysis is unavailable.'};
    } finally {
        clearTimeout(timeout);
    }
}

// The review owns new items until Apply. Only include those used by accepted links.
function apply(context,changes) {
    const {local,rows} = context;
    const pending = new Set(changes.map(change => change.ref).filter(ref => ref?.staged));
    for (const {kind,item} of pending) {
        if (local) local.panels[kind].stage(item);
        else if (kind === 'ingredient') addRecipeIngredientRow(item);
        else addRecipeEquipmentRow(item);
    }
    if (local) {
        for (const change of changes) {
            const {key,value} = change;
            if (metadata[key]) local.panels[key].select(value,!change.remove);
            else local.fields[key].set(value);
        }
        local.form.querySelector('.step-review').hidden = true;
        return;
    }
    rows.forEach((row,i) => {
        const accepted = changes.filter(c => c.number === i+1);
        if (!accepted.length) return;
        row.recipeStepMetadata = applyChanges(row.recipeStepMetadata,accepted);
        updateRecipeInstructionReadSummary(row);
    });
    updateRecipeEditorDirtyState();
}

export function openStepAnalysis(target = null) {
    if (recipeAiGenerationPending) return;
    const preview = recipeAiPreview();
    const context = capture(target);
    const {rows,draft,number,local} = context;
    const content = document.getElementById('appContent');
    const scroll = content.scrollTop;
    const snapshot = recipeEditorCurrentSaveSnapshot();
    const unchanged = () => {
        if (!snapshot || snapshot !== recipeEditorCurrentSaveSnapshot() || recipeAiPreview() !== preview) return false;
        if (local && !local.form.closest('dialog')?.open) return false;
        const current = capture(target);
        return current.rows.length === rows.length && rows.every((row,i) => row === current.rows[i])
            && JSON.stringify(current.draft) === JSON.stringify(draft);
    };
    let cards,request;
    const box = dialog(title,configuration(context),() => {},form => {
        const container = form.closest('dialog');
        container.classList.add('step-analysis');
        fitDialog(container);
        form.querySelector('[data-dismiss]').autofocus = true;
        form.querySelector('[type=submit]').textContent = 'Analyze';
    });
    const form = box.querySelector('form');
    const body = form.querySelector('.quick-fields');
    const submit = form.querySelector('[type=submit]');
    const error = form.querySelector('[role=alert]');
    const stop = () => {
        request?.abort();
        if (request) setRecipeAiGenerationBusy(false);
        request = null;
    };
    box.addEventListener('close',() => {stop();content.scrollTop = scroll;},{once:true});
    if (!rows.length || (target && !number)) {
        submit.hidden = true;
        body.textContent = 'Add an instruction before analyzing step details.';
        return;
    }
    form.onchange = () => {
        if (cards) return;
        form.elements.step.hidden = form.elements.mode.value !== 'single';
        submit.disabled = !form.querySelector('[name=fields]:checked');
    };
    function add(change,done,editing) {
        const kind = change.key;
        const refs = context.references[kind];
        const nested = addStepItem(kind,editing?.name || change.hint || change.value,item => {
            const next = reference(kind,item);
            const id = next.master?.id || item.ingredient_id || item.master_ingredient_id;
            const duplicate = existing(draft[kind],item[kind]).length ||
                refs.some(other => other !== editing && (normalizedName(other.name) === normalizedName(next.name)
                    || (id && String(other.master?.id || other.id) === String(id))));
            if (duplicate) return 'Already in this recipe or review. Choose Match existing ' + kind + ' to link it.';
            // One reference can be used by several steps. Edit it only after Done.
            const ref = Object.assign(editing || {},next,{kind,id,staged:true});
            if (!editing) refs.push(ref);
            done(ref);
        },editing?.item);
        // This workflow only stages recipe references. Image operations belong to the recipe editor.
        if (kind === 'equipment') nested.querySelector('.quick-equipment-images').hidden = true;
    }
    form.onsubmit = async event => {
        event.preventDefault();
        if (request || submit.disabled) return;
        if (!unchanged()) {
            error.textContent = 'The recipe changed. Close this review and analyze the latest draft.';
            submit.disabled = true;
            return;
        }
        if (cards) {
            const changes = selectedChanges(cards);
            if (!changes.length) return;
            const label = 'Auto-Fill Step Details — ' + changes.length + (changes.length === 1 ? ' change' : ' changes');
            const change = () => {
                if (!unchanged()) return false;
                apply(context,changes);
                return true;
            };
            submit.disabled = true;
            if (local || !preview) {
                change();
                if (!local) globalThis.recipeEditHistory?.record(label);
                if (!local) setRecipeEditStatus('Step details updated in your draft. Choose Save Recipe to keep them.');
            } else if (!await preview.apply(change,label)) {
                error.textContent = 'Unable to update the draft. Close this review and analyze again.';
                return;
            }
            box.close();
            return;
        }
        const mode = form.elements.mode.value;
        const recipe = {...draft,fields:new FormData(form).getAll('fields'),mode:mode==='fill'?'fill':'review',
            targets:mode === 'single' ? [Number(form.elements.step.value)] : rows.map((_,i) => i+1)};
        request = new AbortController();
        setRecipeAiGenerationBusy(true);
        submit.disabled = true;
        submit.textContent = 'Analyzing…';
        body.inert = true;
        body.setAttribute('aria-busy','true');
        const result = await analyze(recipe,request);
        if (!box.open) return;
        stop();
        body.inert = false;
        body.removeAttribute('aria-busy');
        if (!unchanged()) {
            body.textContent = 'The recipe changed during analysis. Close and analyze the latest draft.';
            submit.hidden = true;
            return;
        }
        cards = result.cards;
        box.querySelector('h2').textContent = 'Review Step Suggestions';
        box.classList.add('is-review');
        renderReview(form,recipe,cards,result.notice,add,local,context.references);
        body.scrollTop = 0;
        box.querySelector('[data-dismiss]').focus({preventScroll:true});
    };
    return box;
}
