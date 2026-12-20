// All selections live in the dialog until the user applies one undoable change.
function conditionRule(rec) {
    return {key:rec.type==="Avoid"?"avoid":"review", label:rec.name, food_id:rec.food_id,
        terms:splitFoodRestrictionTerms(rec.terms.join(", "))};
}

function matchingConditionRules(rule, rows, conditions=[]) {
    // The broader comparison (e.g. "milk products" and "milk") flags conflicts
    // but must never silently reuse a rule with different label matching semantics.
    const signature=terms=>JSON.stringify([...new Set(terms.map(t=>t.replace(/[\s‐‑–-]+/g," ")))].sort());
    // A renamed definition may have changed every term. Still surface the
    // previously imported rule for review, even under another condition.
    const related=new Set();
    if (rule.food_id) for (const c of conditions) for (const l of c.links) {
        if (l.library?.food_id===rule.food_id) related.add(l.rule_id);
    }
    const exact=[], conflicts=[];
    for (const row of rows) {
        const terms=splitFoodRestrictionTerms(row.terms);
        if (rule.key===row.key && signature(rule.terms)===signature(terms)) exact.push(row);
        else if (related.has(row.id) || dietaryConflict(rule,{...row,terms})) conflicts.push(row);
    }
    return {exact, conflicts};
}

function createConditionChoices({library,conditions,entries,uid,admin,dialog,find,page,commit,button,
                                 titles,signal,profiles,error}) {
    const esc=escapeHtml, attr=escapeAttribute;
    const type=t=>t==="Review"?"Individual consideration":t;
    const link=(url,text)=>`<a href="${attr(url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>`;
    function source(rec) {
        const text=rec.qualification?.includes(rec.explanation)?rec.qualification:rec.explanation;
        return `<p>${esc(text)} ${link(rec.url,"Source")}</p>
            ${rec.qualification && rec.qualification!==text?`<p>${esc(rec.qualification)}</p>`:""}
            <small>Matching terms · ${esc(rec.terms.join(", "))}</small>`;
    }
    const recKey=r=>JSON.stringify([r.name,r.type,r.terms,r.explanation,r.qualification,r.url]);
    const sameFood=(a,b)=>a.food_id && b.food_id ? a.food_id===b.food_id :
        ConditionLibrary.key(a.name)===ConditionLibrary.key(b.name);
    const existing=(row,list=conditions())=>library.duplicate(list,row.name,row.id);
    const master=c=>c.master_id?library.get(c.master_id):library.exact(c.name);
    const newCondition=row=>({id:uid(),master_id:row.id,name:row.name,kind:row.kind,description:row.description,
        archived:false,links:[]});
    const update=c=>{
        const row=library.get(c.master_id);
        if (c.archived || !c.master_id) return false;
        if (!row) return true;
        return c.library_version ? c.library_version!==row.library_version :
            (row.restrictions || []).some(rec=>!applied(c,rec));
    };
    function applied(c,rec) {
        return c?.links.some(l=>l.library && sameFood(l.library,rec) && recKey(l.library)===recKey(rec) &&
            matchingConditionRules(conditionRule(rec),[entries()[l.rule_id]]).exact.length);
    }
    function evidence(match,rec) {
        const foods=[rec,...(match.related || []).map(item=>item.library)].filter(Boolean);
        const citations=[...match.citations,...(match.related || []).flatMap(item=>item.citations)];
        const unique=new Map(citations.map(ref=>[ref.url+"#"+ref.passage,ref]));
        return foods.map(food=>source(food)).join("")+
            [...unique.values()].map(ref=>`<p>${link(ref.url,ref.passage)} ${esc(ref.text)}</p>`).join("");
    }
    function attach(l,rec) {
        // Refreshing the guidance explicitly replaces the signed evidence snapshot.
        if (l.match && (!l.library || recKey(l.library)!==recKey(rec) || !sameFood(l.library,rec)))
            return {...healthRuleLink(l.rule_id,"guidance",l.reason,l.reference),library:rec};
        return {...l,library:rec};
    }
    function context(l) {
        const rec=l.library;
        if (l.match) return `<details class="hc-evidence"><summary>${l.source==="ai"?"AI suggestion · Unverified":l.match.method==="passage"?"Passage for review":"Library match"} · ${esc(l.match.term)}</summary>
            <p>${l.reviewed_at?"Confirmed "+esc(l.reviewed_at.slice(0,10)):"Private draft"} · Evidence at time of linking</p>
            ${evidence(l.match,rec)}</details>`;
        return rec?`<details class="hc-evidence"><summary>Saved guidance · ${esc(type(rec.type))} · ${esc(rec.name)}</summary>
            ${source(rec)}</details>`:"";
    }
    function tabs(active) {
        return `<div class="hc-nav" role="group" aria-label="Health condition views">
            ${[["browse","Browse Health Conditions"],["mine","My Health Conditions ("+conditions().length+")"],
               ["custom","Custom Health Conditions"]].map(([id,name])=>
                `<button type="button" data-view-hc="${id}" aria-pressed="${id===active}">${name}</button>`).join("")}
            ${button("new","＋ New Health Condition")}</div>`;
    }
    const words=row=>[row.name,...row.aliases,...row.abbreviations,
        ...(row.restrictions || []).flatMap(rec=>[rec.name,...rec.terms])].map(ConditionLibrary.key);
    const searchable=(row,query)=>words(row).some(t=>t.includes(ConditionLibrary.key(query)));
    const badge=(s,cls="")=>`<span class="hc-badge ${cls}">${esc(s)}</span>`;
    const statuses={verified:"Verified",partial:"Partially verified",none:"Not reviewed",technical:"Review unavailable",
        stale:"Review out of date",conflict:"Conflicting evidence",insufficient:"Additional evidence needed"};
    function locked(row) {
        const counts=row.review_counts;
        return counts ? [counts.ai?badge(counts.ai+" AI approved but unverified","warn"):"",
            counts.evidence?badge(counts.evidence+" · Additional evidence needed","warn"):""].join(" ") : "";
    }
    function unavailable(c,row) {
        return (c?.links || []).filter(l=>l.library && !(row.restrictions || []).some(r=>sameFood(r,l.library)));
    }
    let selected, expanded, filters, records, skipped, replacements, aiResults, pendingLink;
    function fresh(row, linkDraft=null) {
        pendingLink=linkDraft;
        selected=new Map();
        expanded=new Set();
        filters={q:"",kind:"",category:"",selected:false};
        records=library.search("");
        skipped=new Set();
        replacements=new Set();
        aiResults=null;
        if (pendingLink) {
            const ids=new Set(pendingLink.linked.filter(c=>!c.archived).map(c=>master(c)?.id));
            records=records.filter(r=>ids.has(r.id));
            records.forEach(select);
        } else if (row) {
            select(row);
            filters.selected=true;
        }
    }
    function select(row) {
        const c=existing(row);
        if (c?.archived) return;
        selected.set(row.id,new Set((row.restrictions || []).filter(rec=>!applied(c,rec))));
        expanded.add(row.id);
    }
    function reviewLinks(linkDraft) {
        fresh(null,linkDraft);
        browse();
    }
    async function open(c,additionalIds=[]) {
        page("Add Health Conditions",tabs("browse")+'<p data-hc-loading role="status">Loading the shared library…</p>');
        const loading=find("[data-hc-loading]");
        const ready=await library.load();
        if (!loading.isConnected || signal.aborted) return;
        if (!ready) {
            loading.innerHTML='Library unavailable. <button type="button" data-view-hc="browse">Retry</button>';
            return;
        }
        fresh(c && master(c));
        if (additionalIds.length) {
            records.filter(r=>additionalIds.includes(r.id)).forEach(select);
            filters.selected=true;
        }
        browse();
    }
    function card(row) {
        const c=existing(row), recs=row.restrictions || [], choice=selected.get(row.id);
        const open=expanded.has(row.id);
        const status=statuses[row.condition_status] || "Not reviewed";
        const names=recs.slice(0,2).map(rec=>rec.name).join(", ");
        return `<section class="hc-choice" data-topic="${attr(row.id)}">
            <div class="hc-line">
                ${pendingLink?`<strong>${esc(row.name)}</strong>`:
                    `<label class="hc-check"><input type="checkbox" data-pick ${choice?"checked":""} ${c?.archived?"disabled":""}>
                        <strong>${esc(row.name)}</strong></label>`}
                ${c?badge(c.archived?"Archived":"Already added"):""}${c && update(c)?badge("Updates available","warn"):""}
                <button type="button" data-disclose aria-expanded="${open}">${open?"Collapse":recs.length>2?"+"+(recs.length-2)+" more":"Details"}</button>
            </div>
            <small>${esc(row.category)} · ${esc(row.kind)} · Condition ${esc(status.toLowerCase())}</small>
            ${!open && names?`<div class="hc-summary">${esc(names)} · ${recs.length} source verified</div>`:""}
            ${open?`<div class="hc-topic-body">
                <p>${esc(row.description)}</p>
                <div>${row.references.map((url,i)=>link(url,"Reference "+(i+1))).join(" · ")}</div>
                ${c?.archived?"<p>Restore this condition in My Health Conditions first.</p>":""}
                ${recs.length?"":"<p>No source-verified recommendations are available for import.</p>"}
                ${recs.map((rec,i)=>{
                    const done=applied(c,rec);
                    const rule=conditionRule(rec);
                    const {exact,conflicts}=matchingConditionRules(rule,Object.values(entries()),conditions());
                    const conflict=conflicts.length || exact.length>1;
                    const match=done?"Already applied":conflict?"Check conflict":
                        exact.length?"Use existing rule · "+exact[0].label:"New rule";
                    return `<div class="hc-link"><label class="hc-check">
                        <input type="checkbox" data-rec="${i}" ${done || choice?.has(rec)?"checked":""} ${done || c?.archived?"disabled":""}>
                        <b>${esc(rec.name)} · ${esc(type(rec.type))}${rule.key==="review"?" → Review":""}</b>
                        ${badge("Source verified","good")}${badge(match,!done && conflict?"warn":"")}</label>
                        ${source(rec)}</div>`;
                }).join("")}
                <div>${locked(row)}</div>
                ${unavailable(c,row).map(l=>`<p>Previously saved · ${esc(l.library.name)} is no longer offered. Your rule stays unchanged.</p>`).join("")}
            </div>`:""}
        </section>`;
    }
    function current() {
        return records.filter(row=>(!filters.selected || selected.has(row.id)) &&
            (!filters.kind || row.kind===filters.kind) && (!filters.category || row.category===filters.category)
            && searchable(row,filters.q));
    }
    function draw() {
        const rows=current();
        const list=find("[data-hc-list]");
        list.innerHTML=rows.map(card).join("") || '<p>No conditions match these filters.</p>';
        const total=find("[data-total]");
        if (total) total.textContent=rows.length+" of "+records.length+" conditions";
        const count=[...selected.values()].reduce((n,set)=>n+set.size,0);
        find("[data-choice-count]").textContent=selected.size+" selected · "+count+" recommendation"+(count===1?"":"s");
        find("button[type=submit]").disabled=!selected.size;
        find("[data-ai-preview]").disabled=!selected.size || selected.size>8;
        find("[data-ai-limit]").hidden=selected.size<=8;
        const expand=find("[data-all-topics]");
        if (expand) expand.textContent=rows.length && rows.every(row=>expanded.has(row.id))?"Collapse All":"Expand All";
    }
    function linkSummary() {
        if (!pendingLink) return "";
        const {rid,linked}=pendingLink;
        const removed=conditions().filter(c=>c.links.some(l=>l.rule_id===rid) && !linked.some(item=>item.id===c.id));
        const names=list=>list.map(c=>esc(c.name)).join(", ");
        return `<div class="hc-preview">
            <strong>${esc(entries()[rid].label || "New rule")}</strong>
            <p>Linked after applying · ${names(linked)}</p>
            ${removed.length?`<p>Unlink · ${names(removed)}</p>`:""}
        </div>`;
    }
    function browse() {
        const field=(name,label)=>`<select data-field="${name}" aria-label="${label}">
            <option value="">All ${name==="category"?"categories":"types"}</option>
            ${[...new Set(records.map(row=>row[name]))].sort().map(v=>
                `<option ${filters[name]===v?"selected":""}>${esc(v)}</option>`).join("")}</select>`;
        page(pendingLink?"Review Additional Food Restrictions":"Add Health Conditions",`${pendingLink?linkSummary():tabs("browse")}
            <div class="hc-chooser">
                <p>${pendingLink?"Choose the recommendations to include with your links. Go back to change the conditions.":
                    "Choose conditions and check the suggested rules. You can change each selection before saving."}</p>
                <div class="hc-find" ${pendingLink && records.length<=3?"hidden":""}>
                    <input type="search" aria-label="Search the library" placeholder="Condition, alias, abbreviation or food" data-field="q" value="${attr(filters.q)}">
                    ${field("category","Category")}${field("kind","Condition type")}
                </div>
                ${pendingLink && records.length===1?"":`<div class="hc-line">
                    ${pendingLink?"":`<label class="hc-check"><input type="checkbox" data-only-selected ${filters.selected?"checked":""}>Selected only</label>`}
                    <small data-total></small><button type="button" data-all-topics>Expand All</button>
                </div>`}
            </div>
            <div data-hc-list></div>
            ${admin?'<a href="/admin/master-data/health-conditions" target="_blank" rel="noopener noreferrer">Health Conditions Master Library ↗</a>':""}`,
            "Review Selected Conditions",preview,pendingLink?.back);
        const body=find(".hc-body");
        const footer=find("footer");
        footer.insertAdjacentHTML("afterbegin",`<div class="hc-choice-actions">
            <strong data-choice-count aria-live="polite"></strong>
            <button type="button" data-ai-preview>✧ Suggest Missing Restrictions with AI</button>
            <small data-ai-limit hidden>Choose up to eight conditions for AI.</small></div>`);
        find("[data-ai-preview]").onclick=aiPreview;
        body.oninput=e=>{
            if (!e.target.dataset.field) return;
            filters[e.target.dataset.field]=e.target.value;
            draw();
            body.scrollTop=0;
        };
        body.onchange=e=>{
            const el=e.target;
            if (el.hasAttribute("data-only-selected")) {
                filters.selected=el.checked;
                return draw();
            }
            const id=el.closest("[data-topic]")?.dataset.topic;
            if (!id) return;
            const row=records.find(r=>r.id===id);
            skipped.clear();
            replacements.clear();
            aiResults=null;
            if (el.hasAttribute("data-pick")) {
                if (el.checked) select(row);
                else {
                    selected.delete(id);
                    expanded.delete(id);
                }
            } else {
                if (!selected.has(id)) selected.set(id,new Set());
                const rec=row.restrictions[el.dataset.rec];
                if (el.checked) selected.get(id).add(rec);
                else selected.get(id).delete(rec);
            }
            const selector=el.hasAttribute("data-pick")?"[data-pick]":`[data-rec="${el.dataset.rec}"]`;
            draw();
            find(`[data-topic="${CSS.escape(id)}"] ${selector}`)?.focus({preventScroll:true});
        };
        body.onclick=e=>{
            const b=e.target.closest("button");
            if (!b) return;
            if (b.hasAttribute("data-all-topics")) {
                const rows=current(), all=rows.every(row=>expanded.has(row.id));
                rows.forEach(row=>all?expanded.delete(row.id):expanded.add(row.id));
                draw();
            } else if (b.hasAttribute("data-disclose")) {
                const id=b.closest("[data-topic]").dataset.topic;
                if (expanded.has(id)) expanded.delete(id); else expanded.add(id);
                draw();
                find(`[data-topic="${CSS.escape(id)}"] [data-disclose]`)?.focus({preventScroll:true});
            }
        };
        draw();
    }
    function plan() {
        const next=(pendingLink?.next || conditions()).slice(), rules=Object.values(entries()), additions=[], groups=[];
        let reused=0, linked=0, conflicts=0, changed=0, created=0, review=0;
        const linkedExisting=new Set();
        if (pendingLink) linked=pendingLink.linked.filter(c=>
            !conditions().some(orig=>orig.id===c.id && orig.links.some(l=>l.rule_id===pendingLink.rid))).length;
        if (linked) linkedExisting.add(pendingLink.rid);
        for (const [id, choices] of selected) {
            const row=records.find(r=>r.id===id);
            const before=existing(row,next);
            const c=before?{...before,links:before.links.slice()}:newCondition(row);
            const lines=[];
            if (!existing(row)) created++;
            if (before) next[next.indexOf(before)]=c;
            else next.push(c);
            c.master_id=id;
            c.library_version=row.library_version;
            for (const rec of choices) {
                const token=id+"-"+row.restrictions.indexOf(rec);
                const desired=conditionRule(rec);
                const previous=c.links.find(l=>l.library && sameFood(l.library,rec));
                const old=previous && entries()[previous.rule_id];
                const {exact,conflicts:overlap}=matchingConditionRules(desired,rules,next);
                const blocked=new Set(overlap);
                if (exact.length>1) exact.forEach(rule=>blocked.add(rule));
                if (old && !exact.includes(old)) blocked.add(old);
                // Only a sole, unchanged, previously imported independent rule can be replaced here.
                const replaceable=old && blocked.has(old) && blocked.size===1 && !exact.length &&
                    old.independent && old.origin==="guidance" && old.label===previous.library.name &&
                    !profiles().some(p=>p.rule_ids.includes(old.id)) &&
                    next.filter(other=>other.links.some(l=>l.rule_id===old.id)).length===1 &&
                    matchingConditionRules(conditionRule(previous.library),[old]).exact.length;
                const replace=replaceable && replacements.has(token);
                const proposed=`<div><strong>${esc(rec.name)}</strong> · ${esc(type(rec.type))}${rec.type==="Avoid"?"":" → Review"}</div>
                    <p>Matching terms · ${esc(desired.terms.join(", "))}</p>`;
                if (blocked.size) {
                    if (!replace && !skipped.has(token)) conflicts++;
                    lines.push(`<div class="hc-link">${proposed}
                        <strong class="hc-warn">Conflicting rules</strong>
                        ${[...blocked].map(r=>`<p>${esc(r.label)} · ${titles[r.key]} · ${esc(r.terms)}</p>`).join("")}
                        <select data-resolve="${attr(token)}" aria-label="Resolve ${attr(rec.name)} for ${attr(row.name)}">
                            <option value="">Choose how to resolve</option>
                            <option value="skip" ${skipped.has(token)?"selected":""}>Keep existing rules and skip this recommendation</option>
                            ${replaceable?`<option value="replace" ${replace?"selected":""}>Update this imported rule with the proposed terms and type</option>`:""}
                        </select></div>`);
                    if (!replace) continue;
                }
                let target=exact[0], action;
                if (!target) {
                    target={id:replace?old.id:uid(),key:desired.key,label:desired.label,terms:desired.terms.join(", "),
                        independent:true,origin:"guidance"};
                    if (replace) {
                        if (old.paused) target.paused=true;
                        rules[rules.indexOf(old)]=target;
                        changed++;
                    } else rules.push(target);
                    additions.push(target);
                    action=replace?"Update imported rule":"New independent rule";
                } else {
                    reused++;
                    const active=!target.paused && (target.independent || profiles().some(p=>p.enabled && p.rule_ids.includes(target.id)));
                    action=(entries()[target.id]?"Reuse":"Share")+" “"+target.label+"”"+(active?"":" · Remains inactive");
                }
                const prior=c.links.find(l=>l.rule_id===target.id);
                if (prior) {
                    c.links[c.links.indexOf(prior)]=attach(prior,rec);
                    action+=prior.library?" · Refresh guidance":" · Attach guidance";
                } else {
                    c.links.push({...healthRuleLink(target.id,"guidance"),library:rec});
                    action+=" · Link to condition";
                    linked++;
                    if (entries()[target.id]) linkedExisting.add(target.id);
                }
                lines.push(`<div class="hc-link">${proposed}<span class="hc-good">${esc(action)}</span></div>`);
            }
            const removed=unavailable(c,row);
            const pending=(row.review_counts?.ai || 0)+(row.review_counts?.evidence || 0);
            review+=pending+removed.length;
            groups.push(`<section><div class="hc-line"><b>${esc(c.name)}</b>${badge(existing(row)?"Already added":"Add condition")}</div>
                ${lines.join("") || "<p>No new rules selected.</p>"}
                ${pending?`<p>Excluded from import · ${locked(row)}</p>`:""}
                ${removed.map(l=>`<p>Review separately · ${esc(l.library.name)} is no longer offered. The saved rule stays unchanged.</p>`).join("")}</section>`);
        }
        const updated=next.filter((c,i)=>JSON.stringify(c)!==JSON.stringify(conditions()[i])).length;
        return {next,additions,groups,created,reused,linked,existingRows:linkedExisting.size,review,conflicts,changed,total:updated+additions.length};
    }
    function stale() {
        return [...selected.keys()].some(id=>JSON.stringify(library.get(id))!==JSON.stringify(records.find(r=>r.id===id)));
    }
    function preview() {
        const p=plan();
        const count=(n,what)=>n+" "+what+(n===1?"":"s");
        page("Review Selected Conditions",`<div class="hc-preview">
                <strong>${count(selected.size,"condition")} selected · ${count(p.existingRows,"existing rule")} linked</strong>
                <p>${count(p.created,"new condition")} · ${count(p.additions.length-p.changed,"new rule")} · ${count(p.changed,"updated rule")} · ${count(p.linked,"new link")}</p>
                <p>${count(p.reused,"duplicate")} prevented · ${count(p.conflicts,"unresolved conflict")} · ${p.review} for separate review</p>
            </div>
            <p>After Save Changes, Avoid excludes matches. Review flags matches, including Limit and Individual consideration.
               Independent rules apply even with profiles off. Existing profile assignments stay in place.</p>
            ${linkSummary()}${p.groups.join("")}`,"Apply Selected Conditions",()=>{
            if (stale()) return error("The library changed. Reopen the library to review the latest recommendations.");
            if (p.conflicts || !p.total) return;
            commit(p.next,"Apply selected conditions",pendingLink?.rid,p.additions);
        },browse);
        const apply=find("button[type=submit]");
        apply.disabled=!!p.conflicts || !p.total;
        apply.insertAdjacentHTML("beforebegin",button("close","Cancel"));
        if (p.conflicts) error("Resolve each conflict or go back to adjust your selections.");
        else if (!p.total) error("These selections are already in your draft.");
        find(".hc-body").onchange=e=>{
            const token=e.target.dataset.resolve;
            if (!token) return;
            const y=find(".hc-body").scrollTop;
            skipped.delete(token);
            replacements.delete(token);
            if (e.target.value==="skip") skipped.add(token);
            if (e.target.value==="replace") replacements.add(token);
            preview();
            find(".hc-body").scrollTop=y;
            find(`[data-resolve="${CSS.escape(token)}"]`)?.focus({preventScroll:true});
        };
    }

    async function aiRequest(action,extra={}) {
        const response=await fetch("/api/food_rules/condition-suggestions",{
            method:"POST",headers:{"Content-Type":"application/json"},signal,
            body:JSON.stringify({action,ids:[...selected.keys()],...extra})
        });
        const result=await response.json();
        if (!response.ok) throw new Error(result.error || "Unable to check the sources.");
        return result;
    }
    async function aiPreview() {
        if (aiResults) return showAI();
        if (stale()) return error("Reopen the library to review its latest changes.");
        page("Suggest Missing Restrictions with AI",'<p role="status">Checking saved public passages…</p>',null,null,browse);
        const status=find('[role="status"]');
        try {
            const data=await aiRequest("preview");
            if (!status.isConnected) return;
            const names=ids=>esc(ids.map(id=>library.get(id)?.name || "Unavailable").join(", "));
            const omitted=[...selected.keys()].filter(id=>!data.included.includes(id));
            const price=data.price==null?"Pricing unavailable. This call may incur a charge.":"Estimated cost up to $"+data.price.toFixed(5);
            page("Review AI cost and sharing",`<strong>1 AI call · ${esc(data.model)} · ${esc(price)}</strong>
                <p>Up to ${data.budget} input and ${data.output} output tokens.</p>
                <p>Share these selected condition names, published foods and ${data.passages} public passages with OpenAI?</p>
                <strong>${names(data.included)}</strong>
                ${omitted.length?`<p>No current dietary passages · ${names(omitted)}</p>`:""}
                <p>Private names, notes and personal rules stay local. Suggestions are unverified and cannot be imported.</p>`,
                "Start AI review",async()=>{
                    const form=find("form");
                    const submit=find("button[type=submit]");
                    if (submit.disabled) return;
                    submit.disabled=true;
                    submit.textContent="Reviewing…";
                    try {
                        const result=await aiRequest("review",{token:data.token,confirmed:true});
                        if (!form.isConnected) return;
                        aiResults=result.findings;
                        showAI();
                    } catch (e) {
                        if (form.isConnected) error(e.message);
                    }
                },browse);
        } catch(e) {
            if (status.isConnected) status.textContent=e.message;
        }
    }
    function showAI() {
        page("AI suggestions for review",`<p>Unverified · Review the cited passages. These findings stay separate from your draft.</p>
            ${aiResults.map(item=>{
                const rule=conditionRule({type:"Review",name:item.name,terms:[item.name,...item.terms]});
                const matches=matchingConditionRules(rule,Object.values(entries()));
                return `<section><strong>${esc(library.get(item.topic)?.name || "")} · ${esc(item.name)}</strong>
                    ${item.terms.length?`<p>Possible related terms · ${esc(item.terms.join(", "))}</p>`:""}
                    ${[...matches.exact,...matches.conflicts].map(r=>`<p>Possible duplicate · ${esc(r.label)}</p>`).join("")}
                    <p>${esc(item.text)}</p>${link(item.url,"Source "+item.passage)}</section>`;
            }).join("") || "<p>No additional foods were identified in these passages.</p>"}`,null,null,browse);
    }
    dialog.addEventListener("close",()=>{
        records=selected=expanded=filters=skipped=replacements=aiResults=pendingLink=null;
    },{signal});
    return {open,reviewLinks,tabs,update,context,evidence,attach,master,newCondition,existing,searchable};
}
