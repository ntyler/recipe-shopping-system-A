import {detectStepDetails, normalizedName, readMeasure} from './recipe-preview-step-detection.js';

export const fields = {
    section:'Sections', time:'Cooking times', temperature:'Temperatures', ingredient:'Ingredients',
    equipment:'Equipment', missingIngredient:'Detect missing ingredients', missingEquipment:'Detect missing equipment',
};
export const kinds = ['ingredient','equipment'];
export const metadata = {ingredient:'ingredients_used',equipment:'equipment_used'};
const missing = {ingredient:'missingIngredient',equipment:'missingEquipment'};
const same = (a,b) => normalizedName(a) === normalizedName(b);
const mixture = /^(?:(?:the|dry|wet|liquid|remaining|prepared|combined|other|all) )*(?:mixture|batter|dough|ingredients?)s?$/i;

export function existing(items, name) {
    const exact = items.filter(item => same(item.name, name));
    return exact.length ? exact : items.filter(item => item.aliases.some(alias => same(alias,name)));
}

// All recommendations refer to the one-based order of this particular draft.
// Never expose server IDs, write arbitrary model fields, or expand a choice group.
export function suggestions(recipe, result = {}) {
    const cards = [];
    const enabled = key => recipe.fields.includes(key);
    let oven, bakeware;
    for (const [index,step] of recipe.steps.entries()) {
        const number = index + 1;
        const text = step.text;
        const local = detectStepDetails(text,recipe,true);
        const temperature = local.find(item => item.key === 'temperature');
        const baking = /\b(?:bake|roast)\b/i.test(text);
        if (/\b(preheat|oven|bake|roast|broil)\w*\b/i.test(text)) {
            if (!temperature && !step.temperature && oven && baking) {
                local.push({...oven, inherited:true});
            }
            if (temperature || step.temperature || /\b(?:preheat|turn off|switch off)\b/i.test(text)) {
                const value = step.temperature || temperature?.value;
                oven = value && readMeasure('temperature',value).unit
                    ? {key:'temperature',value,proof:'Oven temperature from Step ' + number + ' · ' + value} : null;
            }
        }
        // A previously prepared dish is a possibility, never an automatic link.
        const vessels = local.filter(hit => hit.kind === 'equipment' && /\b(dish|pan|tin|sheet)s?\b/i.test(hit.proof));
        if (vessels.length) {
            bakeware = vessels.length === 1 && /\b(?:grease|prepare|line|pour|transfer)\b/i.test(text)
                ? {...vessels[0], inherited:true, proof:'Prepared in Step ' + number + ' · ' + vessels[0].proof} : null;
        } else if (baking && bakeware) {
            local.push(bakeware);
            bakeware = null;
        }
        if (!recipe.targets.includes(number)) continue;
        const ai = result.steps?.find(row => row.step === number) || {};
        const changes = [];
        const assigned = [];
        const add = change => {
            if (changes.some(c => c.key === change.key && c.value === change.value)) return;
            changes.push({...change,checked:!!change.clear});
        };
        for (const key of ['section','time','temperature']) {
            if (!enabled(key)) continue;
            const previous = step[key];
            const detected = local.find(item => item.key === key);
            const inferred = key === 'section' && ai.section && ai.section !== detected?.value;
            const value = inferred ? ai.section : detected?.value;
            if (previous) assigned.push(previous);
            if ((!value && !detected?.choices) || (previous && (recipe.mode !== 'review' || (value &&
                previous.toLowerCase() === value.toLowerCase())))) continue;
            const status = previous ? 'Replace' : inferred ? 'AI suggested' : detected.inherited ? 'Inherited'
                : detected.choices ? 'Choose one' : 'Detected';
            add({key,previous,value,choices:detected?.choices,status,clear:status === 'Detected',
                proof:inferred ? text : detected.proof, origin:inferred ? 'AI suggested' : detected?.inherited ? 'Inherited' : ''});
        }
        for (const kind of kinds) {
            const items = recipe[kind];
            const current = step[kind];
            if (enabled(kind)) assigned.push(...current);
            const linked = name => current.some(value => same(value,name));
            const link = (name,proof,origin = '',remove = false) => {
                if (!enabled(kind) || linked(name) !== remove) return;
                const item = items.find(entry => entry.name === name);
                const cautious = origin || !!item?.optional || !!current.length;
                add({key:kind,value:name,proof,remove,clear:!cautious,
                    status:remove ? 'Remove link' : origin || (item?.optional ? 'Optional'
                        : current.length ? 'Add link' : 'Detected')});
            };
            function unresolved(name,proof,candidates) {
                const ambiguous = !!candidates.length;
                if (ambiguous ? !enabled(kind) : !enabled(missing[kind])) return;
                if (linked(name) || candidates.some(linked) || mixture.test(name)) return;
                const hint = result.hints?.[kind]?.find(match => same(match.name,name));
                const masterMatches = hint ? existing(items,hint.master) : [];
                if (masterMatches.length === 1) return link(masterMatches[0].name,proof,'Master match');
                add({key:kind,value:name,proof,unresolved:true,candidates,hint:hint?.master,
                    status:ambiguous ? 'Ambiguous' : 'Missing'});
            }
            for (const hit of local.filter(item => item.kind === kind)) {
                const proof = hit.proof;
                if (hit.candidates.length === 1) link(hit.name,proof,hit.inherited ? 'Inherited' : '');
                else unresolved(hit.name,proof,hit.candidates);
            }
            for (const hit of ai[kind] || []) {
                const item = items[hit.item - 1];
                if (!item || local.some(m => m.kind === kind && m.candidates.length > 1 && m.candidates.includes(item.name))) continue;
                link(item.name,hit.evidence,'AI suggested',!!hit.remove);
            }
            for (const hit of ai[missing[kind]] || []) {
                const matches = existing(items,hit.name);
                if (matches.length === 1) link(matches[0].name,hit.evidence,'AI suggested');
                else if (!changes.some(c => c.key === kind && same(c.value,hit.name))) {
                    unresolved(hit.name,hit.evidence,matches.map(m => m.name));
                }
            }
        }
        cards.push({number,text,changes,assigned});
    }
    return cards;
}

// Count the same operations we will apply. Several detections can point at
// one recipe item, but each step only needs one link to that item.
export function reviewSelection(cards) {
    const selected = new Map();
    const links = new Map();
    const linkKey = (number,kind,name) => number + '/' + kind + '/' + normalizedName(name);
    function duplicate(number,change,ref) {
        const owner = links.get(linkKey(number,change.key,ref.name));
        return !!owner && owner !== change;
    }
    for (const card of cards) {
        // A manual match must never displace an already checked direct link.
        const ordered = [...card.changes.filter(c => !c.unresolved),...card.changes.filter(c => c.unresolved)];
        for (const change of ordered) {
            const value = change.unresolved ? change.ref?.name : change.value;
            if (!change.checked || !value || change.ignored || change.assigned) continue;
            if (metadata[change.key]) {
                const key = linkKey(card.number,change.key,value);
                if (links.has(key)) continue;
                links.set(key,change);
            }
            selected.set(change,{...change,number:card.number,value});
        }
    }
    return {selected,duplicate};
}

export function selectedChanges(cards) {
    return [...reviewSelection(cards).selected.values()];
}

export function applyChanges(original, changes) {
    const next = {...original};
    for (const {key,value,remove} of changes) {
        const field = metadata[key];
        if (!field) {
            next[key] = value;
            continue;
        }
        const links = Array.isArray(next[field]) ? next[field] : [];
        if (remove) next[field] = links.filter(entry => entry !== value);
        else if (!links.includes(value)) next[field] = [...links,value];
        if (key === 'equipment') next.equipment_used_manual = true;
    }
    return next;
}
