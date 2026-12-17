// Deliberately local. A mention is a suggestion, never a change to the recipe.
export const sections = ['Preparation', 'Mixing', 'Cooking', 'Baking', 'Resting', 'Assembly', 'Finishing', 'Serving'];
export const units = {time: ['min', 'sec', 'hr'], temperature: ['°F', '°C']};

const span = String.raw`(-?\d+(?:\.\d+)?(?:\s*(?:[-–—]|to)\s*-?\d+(?:\.\d+)?)?)`;
const patterns = {
    time: new RegExp(span + String.raw`\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b`, 'i'),
    temperature: new RegExp(span + String.raw`\s*(?:°|degrees?)?\s*(fahrenheit|celsius|[fc])\b`, 'i'),
};
const durations = {sec: 1, min: 60, hr: 3600};

export function readMeasure(key, text) {
    const match = patterns[key].exec(text.trim());
    if (!match || match[0] !== text.trim()) return {amount:text, unit:''};
    const unit = key === 'time' ? {s:'sec', m:'min', h:'hr'}[match[2][0].toLowerCase()] : '°' + match[2][0].toUpperCase();
    return {amount:match[1], unit};
}

export function convertMeasure(amount, from, to) {
    if (!from || !to || from === to || !amount.trim()) return amount;
    return amount.split(/(?<=\d)\s*(?:[-–—]|to)\s*(?=-?\d)/i).map(part => {
        const n = Number(part);
        const value = durations[from] ? n * durations[from] / durations[to]
            : from === '°F' ? (n - 32) * 5 / 9 : n * 9 / 5 + 32;
        return String(Number(value.toFixed(durations[from] ? 6 : 2)));
    }).join('–');
}

export function formatMeasure(amount, unit) {
    return amount.trim() + (unit && amount.trim() ? (unit.startsWith('°') ? '' : ' ') + unit : '');
}

const sectionTerms = [
    [0, /\b(?:preheat|grease|prepare|peel|chop|dice|slice|rinse|line a)\b/i],
    [3, /\b(?:bake|roast|broil)\b/i],
    [2, /\b(?:cook|fry|boil|simmer|grill|sauté|saute|steam)\b/i],
    [4, /\b(?:rest|let cool|cool for|chill|refrigerate)\b/i],
    [1, /\b(?:mix|whisk|stir|combine|blend|fold|beat)\b/i],
    [5, /\b(?:assemble|layer|arrange)\b/i],
    [6, /\b(?:garnish|drizzle|sprinkle)\b/i],
    [7, /\b(?:serve|plate)\b/i],
];

// Exact recipe names work even for ingredients and tools outside this vocabulary.
// Only flag common, explicit names as missing. Never infer a quantity or duration.
const terms = {
    ingredient: ['flour','salt','pepper','sugar','brown sugar','baking powder','baking soda','cornmeal','egg',
        'corn','sour cream','cream','milk','butter','peanut butter','oil','olive oil','cheese','onion','garlic',
        'tomato','potato','carrot','lemon juice','water','vanilla','vanilla extract','chocolate','honey','cinnamon',
        'broth','rice','pasta','yogurt','vinegar','yeast','cocoa powder','chocolate chip','parsley','basil'],
    equipment: ['oven','baking dish','mixing bowl','bowl','whisk','baking sheet','sheet pan','muffin tin','pan',
        'skillet','saucepan','pot','knife','cutting board','spatula','wooden spoon','mixer','blender',
        'food processor','wire rack','rolling pin','thermometer','colander','measuring cup','measuring spoon','toothpick'],
};
const synonyms = new Map([['bowl','mixing bowl'],['sheet pan','baking sheet'],['frying pan','skillet'],
    ['muffin pan','muffin tin'],['casserole dish','baking dish']]);
const singular = word => {
    if (/(?:potatoes|tomatoes|dishes|boxes|peaches)$/.test(word)) return word.slice(0,-2);
    if (word.endsWith('ies')) return word.slice(0,-3) + 'y';
    return word.length > 3 && !/(?:ss|us|is)$/.test(word) ? word.replace(/s$/, '') : word;
};
export const normalizedName = name => (name.toLowerCase().match(/[\p{L}\p{N}]+/gu) || []).map(singular).join(' ');

function detectMentions(text, items, kind) {
    const names = items.map(item => {
        const name = typeof item === 'string' ? item : item.name;
        const key = normalizedName(name);
        const aliases = (item.aliases || []).map(normalizedName).filter(Boolean);
        // Keep the full food name together when the instruction drops a packaging qualifier.
        if (kind === 'ingredient') aliases.push(key.replace(/^(?:canned|jarred|packaged|boxed) /,''));
        return {name,key,aliases};
    });
    const phrases = new Set([...terms[kind], ...names.flatMap(item => [item.key,...item.aliases])]);
    if (kind === 'equipment') for (const key of synonyms.keys()) phrases.add(key);
    const hits = new Map();
    const tokens = [...text.matchAll(/[\p{L}\p{N}]+/gu)];
    const words = tokens.map(token => singular(token[0].toLowerCase()));
    const maxLength = Math.max(...[...phrases].map(phrase => phrase.split(' ').length));
    for (let i = 0; i < words.length; i++) {
        for (let size = Math.min(words.length - i,maxLength); size; size--) {
            const phrase = words.slice(i,i+size).join(' ');
            if (!phrases.has(phrase)) continue;
            const last = tokens[i + size - 1];
            const proof = text.slice(tokens[i].index,last.index + last[0].length);
            i += size - 1;
            const alias = synonyms.get(phrase) || phrase;
            const exact = names.filter(item => item.key === phrase);
            const aliases = names.filter(item => item.aliases.includes(phrase));
            const matches = exact.length ? exact : aliases.length ? aliases : names.filter(({key}) =>
                (synonyms.get(key) || key) === alias || key.endsWith(' ' + phrase)
                || (kind === 'ingredient' && phrase.startsWith(key + ' ')));
            const candidates = matches.map(item => item.name);
            const name = candidates.length === 1 ? candidates[0] : phrase;
            hits.set(name, {kind,name,candidates,proof});
            break;
        }
    }
    return [...hits.values()];
}

export function detectStepDetails(text, items, review = false) {
    const results = [];
    const section = sectionTerms.find(([,pattern]) => pattern.test(text));
    if (section) results.push({key:'section', value:sections[section[0]], proof:text.match(section[1])[0]});
    for (const key of Object.keys(patterns)) {
        const values = new Map();
        for (const match of text.matchAll(new RegExp(patterns[key], 'gi'))) {
            // Do not truncate mixed fractions, compound times or ranges.
            if (/[\/\d]\s*$/.test(text.slice(0,match.index))) continue;
            const {amount, unit} = readMeasure(key,match[0]);
            if (key !== 'time' || !amount.startsWith('-')) values.set(formatMeasure(amount, unit), match[0]);
        }
        if (review && key === 'temperature') {
            for (const [heat] of text.matchAll(/\b(?:medium(?:[- ](?:low|high))?|low|high|gentle) heat\b/gi)) {
                values.set(heat.toLowerCase(),heat);
            }
        }
        if (values.size === 1) results.push({key,value:[...values.keys()][0],proof:[...values.values()][0]});
        else if (review && values.size > 1) results.push({key,choices:[...values.keys()],proof:[...values.values()].join(' · ')});
    }
    for (const kind of ['equipment','ingredient']) results.push(...detectMentions(text, items[kind], kind));
    return results;
}
