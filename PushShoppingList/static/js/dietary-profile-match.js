// Profile names, IDs and links never leave the user's draft for matching.
// Only the optional, server-validated grocery topic comes from the model.
function dietaryProfileKey(text) {
    return text.normalize("NFKC").toLowerCase().replace(/['’]s\b/g,"")
        .replace(/[^\p{L}\p{N}]+/gu," ").trim().split(/\s+/)
        .filter(word=>word!=="and")
        .map(word=>/^(diabetes|thyroiditis)$/.test(word) ? word
            : word.replace(/ies$/,"y").replace(/([^sui])s$/,"$1")).join(" ");
}

function sameDietaryTerms(left,right) {
    const key = values=>JSON.stringify([...new Set(values.map(dietaryComparisonTerm))].sort());
    return left.length>0 && key(left)===key(right);
}

function recommendDietaryProfile({entry,context,item,profiles,profile,rules,health}) {
    const key = dietaryProfileKey;
    const request = key(entry.text).replace(/^(?:avoid|no|prefer|exclude|check for|without|require|review) /,"")
        .replace(/ only$/,"");
    const candidates = profiles.filter(p=>!health(p.kind,p.name) || (context.medical && key(p.name)===request));
    const owners = new Set();
    const similar = new Set();
    const linked = rules[item.category] || [];
    for (const row of linked) {
        if (sameDietaryTerms(row.terms,item.terms)) {
            for (const p of row.owners) owners.add(p.id);
        } else if (row.terms.some(term=>item.terms.some(t=>dietaryComparisonTerm(t)===dietaryComparisonTerm(term)))) {
            for (const p of row.owners) similar.add(p.id);
        }
    }
    const alternatives = new Set();
    function result(source, reason, target, confidence="high") {
        return {type:!target ? "independent" : target.id ? "existing" : "new",
            id:target?.id, name:target?.name, kind:target?.kind || context.kind, source, reason, confidence,
            additional:[...alternatives].filter(id=>id!==target?.id && !owners.has(id))};
    }
    const selected = profiles.find(p=>p.id===profile);
    const exact = candidates.filter(p=>request && key(p.name)===request);
    const ambiguous = ()=>result("independent","Several profiles could fit. Choose a profile or keep this rule independent.",null,"low");

    // Do not infer a condition from a food, an association, or an AI topic.
    if (context.medical) {
        if (selected) return result("context","You opened Ask AI from this profile.",selected);
        if (exact.length===1) return result("existing","This profile matches the preference you entered.",exact[0]);
        const conditionKey = text=>text.match(/^(hashimoto|diabetes)(?: disease| thyroiditis)?$/)?.[1];
        const condition = conditionKey(request);
        if (!condition || exact.length) return result("independent","Choose a profile if you want to store this association.",null,"low");
        const matches = profiles.filter(p=>conditionKey(key(p.name))===condition);
        if (matches.length>1) return ambiguous();
        if (matches.length) return result("existing","This profile matches the condition you entered.",matches[0]);
        return result("new","Based on the condition you entered. You can use a private name.",
            {name:condition==="hashimoto" ? "Hashimoto’s Disease" : "Diabetes",kind:context.kind});
    }

    // Starting vocabulary for common aliases. Custom names, term associations and
    // neutral model topics can also match without any entry in this list.
    const topics = [
        ["Gluten-Free",/\b(?:gluten free|free (?:from|of) gluten)\b/],
        ["Organic",/\borganic\b/],
        ["Low Sodium",/\b(?:low|reduced|less) (?:salt|sodium)\b/],
        ["Sweeteners & Sugars",/\b(?:corn syrup|hfcs|sweetener|sweetening|syrup|sugar)\b/],
        ["Artificial Colors",/\b(?:dye|colou?r(?:ing)?|red 40|allura red)\b/],
        ["Preservatives & Additives",/\b(?:additive|preservative|preservation|nitrate|nitrite|bha|bht)\b/],
        ["Oils & Processing",/\b(?:hydrogenated|oil|oil processing)\b/],
        ["Flavor & Seasoning",/\b(?:flavou?r(?:ing)?|seasoning|msg|monosodium glutamate)\b/],
    ];
    const input = key([item.label,...item.terms].join(" "));
    if (!selected && !exact.length && /\bnon ?organic\b/.test(input+" "+request))
        return result("independent","Choose the profile that fits this preference.",null,"low");
    const detected = topics.filter(([,pattern])=>pattern.test(input));
    const relevant = detected.length ? detected : topics.filter(([,pattern])=>pattern.test(request));
    const topic = relevant.length===1 ? relevant[0] : null;
    const tokens = new Set(key(request+" "+input).split(" ").filter(t=>t.length>2));
    const rank = candidates.map(p=>{
        const name = key(p.name);
        const distinctive = name.split(" ").filter(t=>!/^(?:food|item|product|ingredient|label|check|review|restriction|preference|general|only|avoid|free|low)$/.test(t));
        let score = 0;
        if (owners.has(p.id)) score=5;
        else if (name===key(item.label) || name===key(topic?.[0] || "")) score=4;
        else if (distinctive.length && distinctive.every(t=>tokens.has(t))) score=3;
        else if (topic?.[1].test(name) || similar.has(p.id)) score=2;
        if (score) alternatives.add(p.id);
        return {p,score};
    }).filter(r=>r.score).sort((a,b)=>b.score-a.score);
    if (selected) return result("context","You opened Ask AI from this profile.",selected);
    if (exact.length===1) return result("existing","This profile matches your request.",exact[0]);
    if (exact.length>1) return ambiguous();
    if (rank.length && rank[0].score!==rank[1]?.score) {
        const {p,score} = rank[0];
        return result("existing",score===5 ? "The equivalent rule already belongs to this profile." :
            "This profile matches the restriction or related ingredients.",p,score>=4 ? "high" : "medium");
    }
    const hint = item.profile_hint;
    if (hint) {
        const matches = candidates.filter(p=>key(p.name)===key(hint.name));
        if (matches.length===1 && (!rank.length || rank.some(r=>r.p===matches[0] && r.score===rank[0].score)))
            return result("ai",hint.reason,matches[0],hint.confidence);
    }
    if (rank.length || relevant.length>1) return ambiguous();
    if (topic) return result("new","Suggested from your request and matching terms.",
        {name:topic[0],kind:context.kind},"medium");
    if (hint?.confidence==="high" && !profiles.some(p=>key(p.name)===key(hint.name)))
        return result("ai",hint.reason,{name:hint.name,kind:hint.kind});
    return result("independent","No clear profile match. You can choose or create one.",null,"low");
}
