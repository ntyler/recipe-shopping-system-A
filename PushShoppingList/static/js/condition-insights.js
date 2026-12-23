// Derived presentation only. A condition by itself never establishes support for a rule.
function createConditionInsights({draft,library,choices,titles,signal,root,healthView,render,button,uid}) {
    const esc=escapeHtml, attr=escapeAttribute, expanded=new Set();
    const stats=root.querySelector(".ci-stats"), expand=root.querySelector("[data-hc=expand-rules]");
    const statusFilter=root.querySelector("[data-filter=status]");
    const labels={linked:"Linked rules",unlinked:"Unlinked rules",verified:"Verified associations",
        ai:"AI suggestions",missing:"Missing evidence",preference:"Preferences",updates:"Library updates"};
    const filters=Object.fromEntries(Object.keys(labels).map(key=>[key,r=>facts(r)[key]]));
    const link=(url,text)=>`<a href="${attr(url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>`;
    const active=c=>c.master_id && !c.archived && library.get(c.master_id);
    const recommendations=row=>row?.restrictions || [];
    const entries=()=>draft.state().entries;
    const names=items=>items?.length?esc(items.join(", ")):"—";
    const type=t=>t==="Review"?"Individual consideration":t;
    const same=(a,b)=>a && b && ["name","type","url","explanation","qualification","terms"].every(
        key=>JSON.stringify(a[key])===JSON.stringify(b[key]));
    let rules=[], ready=false, catalogFailed=false, details=null, loading=false, failed=false, sequence=0;
    const cache=new Map(), indexByTerm=new Map();
    let visible=[];
    const metadata=(row,rec)=>details?.[row.id]?.version===row.library_version?details?.[row.id]?.details?.[rec.food_id]:null;
    function loaded(ok) {
        ready=ok;
        catalogFailed=!ok;
        indexByTerm.clear();
        if (ok) for (const row of library.search("")) for (const rec of recommendations(row)) {
            for (const term of splitFoodRestrictionTerms([rec.name,...rec.terms].join(", "))) {
                if (!indexByTerm.has(term)) indexByTerm.set(term,new Map());
                indexByTerm.get(term).set(row.id+"/"+rec.food_id,{row,rec});
            }
        }
        details=null;
        loading=failed=false;
        sequence++;
        sync();
        root.dispatchEvent(new Event("rule-catalog-ready"));
    }
    async function loadDetails() {
        if (!ready || loading || failed || details || healthView.hidden) return;
        const current=++sequence;
        loading=true;
        try {
            const response=await fetch("/api/food_rules/condition-insights",{signal,cache:"no-store"});
            if (!response.ok) throw new Error();
            const value=await response.json();
            if (!value || typeof value!=="object" || Array.isArray(value)) throw new Error();
            if (current===sequence) details=value;
        } catch {
            if (current===sequence) failed=true;
        } finally {
            if (current===sequence && !signal.aborted) {
                loading=false;
                sync();
                root.dispatchEvent(new Event("rule-evidence-ready"));
            }
        }
    }
    function index(items) {
        rules=items;
        cache.clear();
        if (healthView.hidden) expanded.clear();
        stats.hidden=healthView.hidden;
        root.querySelector(".fd-tools [data-hc=complete]").hidden=healthView.hidden;
        if (healthView.hidden) {
            stats.replaceChildren();
            for (const option of statusFilter.querySelectorAll("[data-ci-option]")) option.remove();
        } else if (!statusFilter.querySelector("[data-ci-option]")) {
            for (const [key,title] of Object.entries(labels)) {
                const option=new Option(title,"ci-"+key);
                option.dataset.ciOption="";
                statusFilter.add(option);
            }
        }
    }
    const qualified=r=>/\b(free|without|zero|low|reduced|less|non|no added|substitute|alternative|unsweetened)\b/i.test([r.label,...r.terms].join(" "));
    function candidates(r) {
        if (qualified(r)) return [];
        const pairs=new Map();
        for (const t of r.terms) for (const [key,item] of indexByTerm.get(t) || []) pairs.set(key,item);
        return [...pairs.values()];
    }
    function facts(r) {
        if (cache.has(r.id)) return cache.get(r.id);
        const related=r.conditions.map(c=>{
            const row=active(c), l=c.links.find(l=>l.rule_id===r.id);
            const rec=recommendations(row).find(rec=>l.library?rec.food_id===l.library.food_id:
                candidates(r).some(x=>x.rec===rec && x.row===row));
            const exact=rec && matchingConditionRules(conditionRule(rec),[entries()[r.id]]).exact.length;
            // The signed library match can cover a spelling or inflection that isn't itself
            // a published term. A subsequent edit must still be covered term by term.
            const parts=l.match?.method==="library"?[{...l.match,library:l.library},...(l.match.related || [])]:[];
            const current=parts.filter(p=>p.method==="library" && recommendations(row).some(food=>
                food.food_id===p.library?.food_id && same(food,p.library) && conditionRule(food).key===r.key));
            const covered=current.length && current.length===parts.length && r.terms.length &&
                r.terms.every(t=>current.some(p=>p.term===t || conditionRule(p.library).terms.includes(t)));
            const verified=!!(!qualified(r) && (exact || covered) && same(rec,l.library) && l.source!=="ai");
            return {c,row,l,rec,verified};
        });
        const linked=!!related.length;
        const action=!linked && draft.state().decisions[r.id]?.action;
        const preference=!linked && action==="preference";
        const verified=linked && related.every(item=>item.verified);
        const updates=ready && related.some(({c,l,rec})=>choices.update(c) || (l.library && !same(rec,l.library)));
        const ai=related.some(({l})=>l.source==="ai");
        // A private preference or an unexplained rule makes no medical claim.
        const missing=linked && !verified;
        const possible=!linked && !action?candidates(r).filter(({rec})=>conditionRule(rec).key===r.key):[];
        const attachable=related.some(item=>!item.verified && item.rec && !qualified(r) &&
            matchingConditionRules(conditionRule(item.rec),[entries()[r.id]]).exact.length);
        const value={related,linked,unlinked:!linked,verified,ai,preference,updates,missing,action,possible,attachable};
        cache.set(r.id,value);
        return value;
    }
    // Resolve one rule/condition pair. The condition's own assessment is independent
    // of its food recommendations. Only the current published foods carry proof.
    const sourceLabels={verified:"Verified",partial:"Partially verified",none:"Unverified",
        error:"Verification error",loading:"Checking sources…"};
    // Match the master library's food tooltip. Foods with the same guidance
    // can share a single explanation and source within this condition.
    function foodGroups(foods) {
        const groups=new Map();
        for (const rec of foods) {
            const key=JSON.stringify([rec.type,rec.explanation,rec.url]);
            if (!groups.has(key)) groups.set(key,{rec,foods:[],terms:new Set()});
            const group=groups.get(key);
            group.foods.push(rec.name);
            for (const term of rec.terms) group.terms.add(term);
        }
        return [...groups.values()];
    }
    function sources(r,c) {
        const linked=facts(r).related.find(item=>item.c.id===c.id);
        const row=linked?linked.row:library.get(c.master_id || c.id);
        const l=linked?.l, match=l?.match, ai=l?.source==="ai" || match?.method==="ai";
        const references=new Map(), explanations=new Set(), covered=new Set(), citedFoods=[], otherTypes=[];
        function result(state) {
            const label=ai?"AI suggestion · Unverified by sources":sourceLabels[state];
            const context=foodGroups(otherTypes).map(group=>({...group,
                note:`Unverified · Your rule uses ${titles[r.key]}. The library lists ${group.rec.type}.`}));
            const tooltip=[...foodGroups(citedFoods),...context].map(({rec,foods,terms,note})=>[
                type(rec.type)+" · "+foods.join(", "),note || (state==="verified"?"Food and type verified":label),
                [...terms].join(", "),rec.explanation,rec.url
            ].filter(Boolean).join("\n")).join("\n\n") || label;
            return {state,label,ai,tooltip,context,references:[...references.values()],explanations:[...explanations],covered};
        }
        if (healthView.hidden || c.archived) return result("none");
        if (!ready) return result(catalogFailed?"error":"loading");
        if (!row || !r.label.trim() || !r.terms.length || qualified(r)) return result("none");
        const validCitation=ref=>ref?.text && /^https:\/\//i.test(ref.url) && URL.canParse(ref.url);
        function collect(ref,reviewed) {
            if (!validCitation(ref)) return;
            if (!references.has(ref.url)) references.set(ref.url,{url:ref.url,title:ref.title,publisher:ref.publisher,
                dates:new Set(),passages:new Map()});
            const source=references.get(ref.url);
            if (reviewed) source.dates.add(reviewed);
            source.passages.set(JSON.stringify([ref.passage,ref.text]),ref);
        }
        // A saved AI or passage suggestion is context only, even with a quotation.
        if (ai || match?.method==="passage") {
            if (match?.condition===row.id && r.terms.includes(match.term) &&
                (match.type==="Avoid"?"avoid":"review")===r.key)
                for (const ref of match.citations || []) collect(ref);
            return result("none");
        }
        const parts=l?.library?[{library:l.library,term:match?.term,method:match?.method},...(match?.related || [])]:[];
        const foods=linked?recommendations(row).filter(food=>parts.some(p=>
            p.library?.food_id===food.food_id && same(food,p.library))):
            candidates(r).filter(item=>item.row===row).map(item=>item.rec);
        if (!foods.length) return result("none");
        if (failed || (details && details[row.id]?.version!==row.library_version)) return result("error");
        if (!details) return result("loading");
        for (const rec of foods) {
            const meta=metadata(row,rec);
            if (!meta?.citations?.some(validCitation)) continue;
            const {key,terms}=conditionRule(rec);
            const matched=r.terms.filter(t=>terms.includes(t) || rec.name.toLowerCase()===t ||
                parts.some(p=>p.method==="library" && p.library?.food_id===rec.food_id && p.term===t));
            if (!matched.length) continue;
            // A different published action explains the food match but cannot support this rule.
            if (key!==r.key) {
                otherTypes.push(rec);
                continue;
            }
            for (const ref of meta.citations) collect(ref,meta.reviewed);
            citedFoods.push(rec);
            if (rec.explanation) explanations.add(rec.explanation);
            for (const term of matched) covered.add(term);
        }
        if (!covered.size) return result("none");
        return result(covered.size===r.terms.length && (!linked || linked.verified)?"verified":"partial");
    }
    function sourceContent(c,info) {
        const {state,label,references,explanations,covered,context}=info;
        const messages={
            loading:"Loading supporting passages…",
            error:"Couldn’t check the current source records. Refresh the library and try again.",
            none:context.length?"":"No verified supporting evidence is currently available for this food restriction and health condition.",
            partial:"Only part of this association is supported. Review the matching ingredients and rule type."
        };
        return `<div class="fr-source-title"><strong>${esc(c.name)}</strong>
            <span data-source-state="${state}" role="status">${esc(label)}</span></div>
            ${messages[state]?`<p>${messages[state]}</p>`:""}
            ${context.map(({rec,foods,note})=>`<h4>Library guidance · ${names(foods)}</h4><p>${esc(note)}</p>
                <p>${esc(rec.explanation)}</p>${link(rec.url,"Open library source")}`).join("")}
            ${covered.size?`<h4>Relevant ingredients</h4><p>${names([...covered])}</p>`:""}
            ${explanations.length?`<h4>Why this rule is suggested</h4>${explanations.map(t=>`<p>${esc(t)}</p>`).join("")}`:""}
            ${references.length?`<h4>${state==="none"?"Saved references · Unverified":"Supporting references"} (${references.length})</h4>`:""}
            ${references.map(ref=>`<article>
                <strong>${esc(ref.publisher || new URL(ref.url).hostname)}</strong>
                ${ref.title?`<p>${esc(ref.title)}</p>`:""}
                <small>${state==="none"?"Unverified":"Verified source"}${ref.dates.size?" · Reviewed "+names([...ref.dates]):""}</small>
                <blockquote>${[...ref.passages.values()].map(p=>`<p>${p.passage?`<small>${esc(p.passage)}</small> `:""}${esc(p.text)}</p>`).join("")}</blockquote>
                ${link(ref.url,"Open original source")}
            </article>`).join("")}
            ${["none","partial"].includes(state)?`<button type="button" data-fr="find-source">Find supporting evidence</button>`:""}`;
    }
    function toolbar(items,status) {
        visible=items;
        expand.hidden=healthView.hidden || !items.length;
        if (healthView.hidden) return;
        const open=items.every(r=>expanded.has(r.id));
        expand.textContent=open?"Collapse all rules":"Expand all rules";
        expand.setAttribute("aria-expanded",String(open));
        const conditions=new Set(rules.flatMap(r=>r.conditions.map(c=>c.id)));
        stats.innerHTML=`<button type="button" data-ci-manage aria-haspopup="dialog"><b>${conditions.size}</b> Linked conditions</button>`+
            Object.entries(labels).map(([key,title])=>`<button type="button" data-ci-filter="ci-${key}" aria-pressed="${status==="ci-"+key}">
                <b>${rules.filter(filters[key]).length}</b> ${title}</button>`).join("");
        if (expanded.size) loadDetails();
    }
    function status(r) {
        const f=facts(r);
        if (r.conflict.length) return "Conflict";
        if (f.updates) return "Updates";
        if (f.attachable) return "Attach";
        if (f.verified) return "Verified";
        if (f.ai) return "AI only";
        if (f.preference) return "Preference";
        if (f.action==="dismiss" && !f.linked) return "Dismissed";
        if (f.possible.length) return "Possible ("+f.possible.length+")";
        return f.linked?"Check source":"Unlinked";
    }
    function badge(r) {
        const text=status(r);
        return `<button type="button" class="ci-badge" data-hc="expand-rule" data-cid="${r.id}"
            aria-expanded="${expanded.has(r.id)}" aria-label="${attr(text+" · Rule details for "+(r.label || "new rule"))}"
            data-state="${text==="Verified"?"good":["Updates","Conflict","Check source"].includes(text)?"warn":"neutral"}">${text}</button>`;
    }
    function hint(r) {
        const names=[...new Set(facts(r).possible.map(({row})=>row.name))];
        if (!names.length) return "";
        return `<button type="button" data-hc="possible" data-cid="${r.id}" title="${attr(names.join(", "))}"
            aria-expanded="${expanded.has(r.id)}">Possible · ${esc(names[0])}${names.length>1?" +"+(names.length-1):""}</button>`;
    }
    function food(row,rec) {
        const meta=metadata(row,rec);
        const refs=meta?.citations || [];
        const ingredients=meta?.ingredients || [];
        return `<strong>${esc(rec.name)} · ${esc(type(rec.type))}</strong>
            ${meta?.target?" · "+esc(meta.target):""}
            <p>${esc(rec.explanation)}</p>
            ${rec.qualification && rec.qualification!==rec.explanation?`<p>${esc(rec.qualification)}</p>`:""}
            <p>Library terms · ${names(rec.terms)}</p>
            <p>${link(rec.url,"View original reference")}${meta?.reviewed?" · Reviewed "+esc(meta.reviewed):""}</p>
            ${refs.map(ref=>`<details><summary>${esc(ref.publisher || "Source")} · ${esc(ref.passage)}</summary>
                ${link(ref.url,ref.title || "Open reference")}<blockquote>${esc(ref.text)}</blockquote></details>`).join("")}
            ${ingredients.map(item=>`<p>Verified ingredient · ${esc(item.name)} · Aliases · ${names(item.aliases)}</p>`).join("") ||
                `<small>${loading?"Loading ingredient matches…":failed?"Ingredient details unavailable.":"No verified ingredient match shown."}</small>`}`;
    }
    function about(row) {
        return `<p>${esc(row.category)} · ${esc(row.kind)} · Condition ${esc(row.condition_status==="none"?"not reviewed":row.condition_status || "not reviewed")}</p>
            <p>${esc(row.description || "")}</p>
            <p>Aliases · ${names(row.aliases)}<br>Abbreviations · ${names(row.abbreviations)}</p>
            ${row.references.map((url,i)=>link(url,"Reference "+(i+1))).join(" · ")}`;
    }
    function summary(row,entry) {
        const foods=recommendations(row);
        return `<details class="ci-preview"><summary>${esc(row.name)} · ${foods.length} published recommendations</summary>
            ${about(row)}${foods.map(rec=>{
                const {exact,conflicts}=matchingConditionRules(conditionRule(rec),Object.values(entries()),draft.state().conditions);
                return `<p>${esc(rec.name)} · ${esc(type(rec.type))} · ${conflicts.length?"Review overlap":exact.some(e=>e.id===entry.id)?"Matches this rule":exact.length?"Already in rules":"New rule"}</p>`;
            }).join("")}</details>`;
    }
    function detail(r) {
        if (healthView.hidden || !expanded.has(r.id)) return "";
        return `<tr class="ci-detail" data-ci-row="${r.id}"><td colspan="8">${content(r)}</td></tr>`;
    }
    function content(r) {
        if (healthView.hidden) return "";
        const f=facts(r);
        const related=f.related.map(({c,row,l,rec,verified})=>{
            const extra=recommendations(row).filter(item=>item!==rec &&
                !l.match?.related?.some(p=>p.library.food_id===item.food_id));
            return `<div><strong>${esc(c.name)}${c.archived?" · Archived":""}</strong>
                ${row?about(row):`<p>${esc(c.kind)} · ${esc(c.description || "")}</p>`}
                <p>Confirmed by you · ${esc(l.source)}${l.reviewed_at?" · "+esc(l.reviewed_at.slice(0,10)):""}</p>
                ${l.reason?`<p>${l.source==="manual"?"Private note":"Reason"} · ${esc(l.reason)}</p>`:""}${button("edit","Edit condition",c.id)}
                </div><div><strong>${verified?"Food and type verified":"Association needs review"}</strong>
                <p>Your rule · ${titles[r.key]}</p>${rec?food(row,rec):"<p>No matching published recommendation.</p>"}
                ${choices.context(l)}
                ${extra.length?`<details><summary>${extra.length} other recommendations</summary>
                ${extra.map(item=>summaryFood(item)).join("")}</details>`:""}
                ${row && (extra.length || choices.update(c))?button("recommendations",choices.update(c)?"Review library updates":"Add suggested restrictions",c.id):""}</div>`;
        }).join("");
        return `<div class="ci-grid">${related || `<div><strong>${f.preference?"Personal preference":"No condition linked"}</strong>
            <p>${esc(r.label)} · ${titles[r.key]} · ${names(r.terms)}</p>
            <p>${f.action?"Suggestions are paused.":"A food match alone cannot tell us which condition applies to you."}</p></div>
            <div>${f.possible.map(({row,rec})=>`<details><summary>${esc(row.name)} · ${esc(rec.name)} · Possible match</summary>
                ${about(row)}${food(row,rec)}</details>`).join("") || "<p>No supporting evidence attached.</p>"}</div>`}</div>
            ${["duplicate","conflict"].map(k=>r[k].length?`<p>Possible ${k} · ${names(r[k].map(other=>other.label))}</p>`:"").join("")}
            <div class="fd-actions">${button("row-link","Link Health Condition",r.id)}
            ${f.possible.length?button("auto","Review possible links",r.id):""}
            ${button("find-evidence",f.attachable?"Review supporting evidence":"Find Supporting Evidence",r.id)}${button("complete","✧ Review with AI",r.id)}
            ${f.linked?"":f.action?button("restore-link","Restore suggestions",r.id):
                button("keep","Keep as preference",r.id)+button("dismiss-link","Dismiss suggestions",r.id)}</div>`;
    }
    const summaryFood=rec=>`<p>${esc(rec.name)} · ${esc(type(rec.type))} · ${names(rec.terms)}</p>`;
    function sync() {
        cache.clear();
        if (healthView.hidden || !rules.length) return;
        const rows=new Map(rules.map(r=>[r.id,r]));
        toolbar(visible.map(r=>rows.get(r.id)).filter(Boolean),statusFilter.value);
        for (const el of root.querySelectorAll("tr[data-rid]")) {
            const r=rows.get(el.dataset.rid);
            if (!r) continue;
            const cell=el.querySelector('[data-column="evidence"]');
            if (cell) cell.innerHTML=badge(r);
            const possible=el.querySelector("[data-ci-possible]");
            if (possible) possible.innerHTML=hint(r);
        }
        for (const prior of root.querySelectorAll("[data-ci-row]")) {
            const r=rows.get(prior.dataset.ciRow);
            if (r) prior.outerHTML=detail(r);
        }
    }
    function toggle(id,b) {
        const ids=id?[id]:visible.map(r=>r.id);
        const close=ids.every(key=>expanded.has(key));
        for (const key of ids) if (close) expanded.delete(key); else expanded.add(key);
        const group=b?.closest("[data-group]")?.dataset.group;
        render(null,!id && !close);
        if (!id && !close) root.querySelector("[data-expand=all]")?.click();
        const target=group?root.querySelector('[data-group="'+group+'"]'):root;
        if (id) target?.querySelector('[data-hc=expand-rule][data-cid="'+id+'"]')?.focus({preventScroll:true});
    }
    function search(r) {
        return r.conditions.flatMap(c=>{
            const row=active(c);
            return row?[row.name,row.category,...row.aliases,...row.abbreviations]:[];
        });
    }
    return {index,toolbar,status,filters,badge,hint,detail,content,toggle,loaded,sync,summary,search,facts,food,metadata,loadDetails,uid,
        sources,sourceContent};
}

// Compute suggestions against a fixed draft. Recheck overlaps across the entire batch on apply.
function createRuleCompletion({state,insights,choices,scopeInfo,selected,titles}) {
    const esc=escapeHtml, attr=escapeAttribute;
    const options={links:"Health condition links",foods:"Missing food restrictions",evidence:"Saved supporting evidence",
        ingredients:"Ingredient relationships and aliases",terms:"Matching terms",profiles:"Dietary profile assignments",
        types:"Rule classifications",conflicts:"Duplicates and conflicts",preferences:"Personal preferences",
        updates:"Library updates",research:"Additional AI research (optional)"};
    const enabled=new Set(Object.keys(options).filter(k=>k!=="research"));
    const all=Object.values(state.entries);
    const info=r=>scopeInfo.byId.get(r.id);
    const scopes={missing:["Missing evidence",r=>insights.facts(info(r)).missing],
        incomplete:["Incomplete rules",r=>!r.label.trim() || !info(r).terms.length || !info(r).owners.length],
        conflicts:["Conflicts and duplicates",r=>info(r).conflict.length || info(r).duplicate.length],
        updates:["Library updates",r=>insights.facts(info(r)).updates]};
    const settings=()=>`<strong>What should we check?</strong><div class="ci-options">
        ${Object.entries(options).map(([key,text])=>`<label class="hc-check"><input type="checkbox"
        data-ci-option="${key}" ${enabled.has(key)?"checked":""}>${text}</label>`).join("")}</div>
        <p>The first pass is local. External searches and AI calls require a separate preview and confirmation.</p>`;
    const suggestions=new Map();
    function suggest(r,key,title,reason,apply,detail="") {
        const id=r.id+":"+key;
        if (apply) suggestions.set(id,{title,apply,r});
        return `<div class="ci-suggestion">${apply?`<label class="hc-check"><input data-al-match="${attr(id)}" type="checkbox"
            ${selected.has(id)?"checked":""}>${esc(title)}</label>`:`<strong>${esc(title)}</strong>`}
            <p>${esc(reason)}</p>${detail}</div>`;
    }
    function build(r) {
        const row=info(r), f=insights.facts(row), output=[];
        const add=(...args)=>output.push(suggest(r,...args));
        if (enabled.has("terms") || enabled.has("types")) {
            ruleQuality.checkClaims(row,(_level,title,text,fix)=>{
                const change=fix?` Consider replacing “${fix.term}” with “${fix.base}” in the rule editor.`:"";
                add("claim",title,text+change);
            });
        }
        if (enabled.has("conflicts")) for (const kind of ["conflict","duplicate"]) {
            if (row[kind].length) add(kind,"Potential "+kind,row[kind].map(other=>other.label).join(", ")+" · Review individually.");
        }
        if (enabled.has("preferences") && !f.linked && (r.block==="preference" || ["require","prefer"].includes(row.key)))
            add("preference","Possible preference","Keep this independent if it reflects a personal choice.");
        if (enabled.has("profiles") && !row.owners.length) {
            const names=new Set([...row.terms,...f.related.map(({row})=>row?.category).filter(Boolean)].map(ConditionLibrary.key));
            const profiles=state.profiles.filter(p=>names.has(ConditionLibrary.key(p.name)));
            if (profiles.length===1) {
                const p=profiles[0];
                add("profile","Assign to "+p.name,"Profile name matches a term or linked category. "+(p.enabled?"Enabled":"Disabled")+" · Keeps the independent setting.",
                    plan=>{plan.profiles=plan.profiles.map(other=>other.id===p.id?{...other,rule_ids:[...other.rule_ids,r.id]}:other);});
            }
        }
        for (const {c,row:master,rec,l,verified} of f.related) {
            if (!master) continue;
            if (enabled.has("updates") && l.library && !rec)
                add("removed","Guidance no longer published",l.library.name+" · Your saved rule stays unchanged.");
            if (rec) {
                const desired=conditionRule(rec);
                const exact=matchingConditionRules(desired,[r.row]).exact.length;
                const meta=insights.metadata(master,rec);
                const evidence=`<details data-al-detail="food-${r.id}-${c.id}"><summary>${esc(c.name)} · View supporting evidence</summary>${insights.food(master,rec)}</details>`;
                if (enabled.has("types") && row.key!==desired.key)
                    add("type","Compare rule types",titles[row.key]+" → "+titles[desired.key]+" suggested. Review this difference in the rule editor.",null,evidence);
                if (enabled.has("ingredients") && meta?.ingredients.length)
                    add("ingredient","Verified ingredient matches",meta.ingredients.map(i=>[i.name,...i.aliases].join(", ")).join(" · "));
                if (enabled.has("terms") && row.key===desired.key && !exact && !r.block && !l.match?.method) {
                    const extra=desired.terms.filter(t=>!row.terms.includes(t));
                    if (extra.length && row.terms.every(t=>desired.terms.includes(t))) {
                        add("terms-"+c.id,"Add terms to "+row.label+" · "+extra.join(", "),"Broadens product matching. Your current terms are kept.",plan=>{
                            plan.edit({...r.row,terms:[...row.terms,...extra].join(", ")});
                        },evidence);
                    }
                }
                if (exact && !r.block && !verified && (enabled.has("evidence") || enabled.has("updates"))) {
                    add("attach-"+c.id,"Attach guidance for "+c.name+" · "+rec.name,
                        (l.library?"Previous guidance · "+l.library.explanation+" → ":"")+rec.explanation+" · No product changes.",
                        plan=>plan.attach(c,rec,r.id),evidence);
                } else if (enabled.has("evidence") && verified) output.push(evidence);
            }
            if (enabled.has("foods") || enabled.has("updates") && choices.update(c)) {
                for (const food of master.restrictions || []) {
                    if (food===rec || c.links.some(link=>link.library?.food_id===food.food_id ||
                        link.match?.related?.some(part=>part.library?.food_id===food.food_id))) continue;
                    const target=conditionRule(food);
                    const {exact,conflicts}=matchingConditionRules(target,all,state.conditions);
                    const blocked=exact.length>1 || conflicts.length;
                    const action=blocked?"Review overlap":exact.length?"Reuse existing rule":"Add independent rule";
                    add("add-"+c.id+"-"+food.food_id,action+" · "+food.name+" · "+titles[target.key],
                        c.name+" · "+target.terms.join(", ")+(blocked?" · Compare in library updates.":exact.length?" · Link only.":
                        target.key==="avoid"?" · Excludes matching products.":" · Flags products for review."),
                        blocked?null:plan=>plan.add(c,food),
                        `<details data-al-detail="add-${r.id}-${c.id}-${food.food_id}"><summary>Source verified · Details</summary>${insights.food(master,food)}</details>`);
                }
            }
        }
        return output.join("");
    }
    function plan(next) {
        const additions=[], lines=[], rows=all.slice(), touched=new Set();
        const result={profiles:state.profiles,additions,lines,edit,attach,add};
        function edit(row) {
            const others=rows.filter(item=>item.id!==row.id);
            const {exact,conflicts}=matchingConditionRules({...row,terms:splitFoodRestrictionTerms(row.terms)},others);
            if (exact.length || conflicts.length || additions.some(item=>item.id===row.id))
                throw new Error("Overlapping term changes for "+row.label+". Review one change at a time.");
            rows[rows.findIndex(item=>item.id===row.id)]=row;
            additions.push(row);
        }
        function attach(c,food,id) {
            const i=next.findIndex(item=>item.id===c.id);
            const links=next[i].links.slice();
            const prior=links.findIndex(l=>l.rule_id===id);
            if (prior<0) links.push({...healthRuleLink(id,"guidance"),library:food});
            else {
                if (links[prior].library && links[prior].library.food_id!==food.food_id)
                    throw new Error("Two recommendations would replace the same saved link. Review separately.");
                const previous=links[prior];
                links[prior]=previous.source==="ai"?
                    {...healthRuleLink(id,"guidance",previous.reason,previous.reference),library:food}:choices.attach(previous,food);
            }
            next[i]={...next[i],links};
            touched.add(i);
        }
        function add(c,food) {
            const target=conditionRule(food);
            const {exact,conflicts}=matchingConditionRules(target,rows,next);
            if (exact.length>1 || conflicts.length) throw new Error("Check overlapping rules for "+food.name+" before adding.");
            const row=exact[0] || {id:insights.uid(),key:target.key,label:target.label,terms:target.terms.join(", "),independent:true,origin:"guidance"};
            if (!exact.length) {rows.push(row); additions.push(row);}
            attach(c,food,row.id);
        }
        for (const key of selected) {
            const item=suggestions.get(key);
            if (!item) continue;
            item.apply(result);
            lines.push(`<p>${esc(item.r.row.label)} → <strong>${esc(item.title)}</strong></p>`);
        }
        for (const i of touched) {
            const master=choices.master(next[i]);
            if ((master.restrictions || []).every(rec=>next[i].links.some(l=>l.library===rec ||
                JSON.stringify(l.library)===JSON.stringify(rec)))) next[i].library_version=master.library_version;
        }
        return result;
    }
    return {options,enabled,scopes,settings,build,plan,suggestions};
}
