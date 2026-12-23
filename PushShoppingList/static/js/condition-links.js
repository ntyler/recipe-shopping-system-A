// Auto-Link previews private, explanatory links. No edits to product matching or profile membership.
function createConditionLinks({draft,library,choices,dialog,find,page,error,titles,signal,ruleScope,commit,render,insights,admin}) {
    const esc=escapeHtml, attr=escapeAttribute;
    const btn=(key,text)=>`<button type="button" data-al="${key}">${text}</button>`;
    const count=(n,word)=>n+" "+word+(n===1?"":"s");
    const blocks={
        preference:"Personal preference. No condition inferred.",
        qualified:"This rule describes a product claim or a modified food. Check the label and link manually if needed.",
        incomplete:"Finish the rule label and matching terms first.",
        unsuitable:"A generic term or medicine cannot identify a food restriction."
    };
    const buckets={all:"All rules",verified:"Verified matches",ai:"AI suggestions",passage:"Supporting passages",
        multiple:"Multiple matches",linked:"Already linked",preference:"Preferences",none:"No match",
        conflict:"Conflicts",dismiss:"Dismissed"};
    let controller;
    const cancel=()=>controller?.abort();
    dialog.addEventListener("close",cancel,{signal});
    signal.addEventListener("abort",cancel);

    function open(single,returnToLink,mode="") {
        const combined=!!dialog.closest(".pp-combined");
        const scopeName=dialog.closest(".dp-private")?.querySelector('[data-person="switch"]')?.textContent.replace(/ ▾$/,"");
        const state=draft.state(), scopeInfo=ruleScope(), filtered=new Set(scopeInfo.filtered);
        const existing=id=>state.conditions.filter(c=>c.links.some(l=>l.rule_id===id));
        const rows=Object.values(state.entries).filter(r=>!single || r.id===single);
        const unlinked=rows.filter(r=>!existing(r.id).length);
        const picked=new Set(), selected=new Set(), expanded=new Set();
        const unified=!!mode;
        const complete=createRuleCompletion({state,insights,choices,scopeInfo,selected,titles});
        const title=unified?"AI Review & Complete":"Auto-Link Health Conditions";
        const research=createConditionResearch({page,find,error,valid,request,run,show,admin,merge});
        const aiCache=new Map();
        const decisions={...state.decisions};
        let scope=single?"single":unified?"all":unlinked.length?"unlinked":"all", results=[], filter="all", note="";
        let snapshot, total, stale=false;
        const scoped=()=>scope==="unlinked"?unlinked:scope==="filtered"?rows.filter(r=>filtered.has(r.id)):
            scope==="selected"?rows.filter(r=>picked.has(r.id)):complete.scopes[scope]?rows.filter(complete.scopes[scope][1]):rows;
        function valid() {return !stale && draft.state()===state && snapshot.every(row=>library.get(row.id)===row);}
        const warn=()=>error("Rules or library records changed. Close and start a new scan.");
        const choice=(key,label,n)=>`<option value="${key}" ${scope===key?"selected":""}>${label} (${n})</option>`;
        function start() {
            page(title,`<div class="al-panel">
                ${scopeName?`<strong>Shopping for ${esc(scopeName)}</strong>`:""}
                ${combined?"<p>Preview only. Switch to a single person to save private health links.</p>":""}
                <p>${unified?"Check existing rules against the library. Review links, sources and proposed changes together before applying them to your private draft.":"Find possible reasons for your current rules across the active library. You can start without adding any conditions."}</p>
                <label>Rules to check<select data-al-scope>
                    ${choice("unlinked","Unlinked rules",unlinked.length)}${choice("all","All rules",rows.length)}
                    ${choice("filtered","Filtered rules",rows.filter(r=>filtered.has(r.id)).length)}
                    ${choice("selected","Selected rules",picked.size)}
                    ${unified?Object.entries(complete.scopes).map(([key,[name,test]])=>choice(key,name,rows.filter(test).length)).join(""):""}</select></label>
                <div data-al-picks class="al-picks">${rows.map(r=>`<label class="hc-check">
                    <input type="checkbox" value="${r.id}" ${picked.has(r.id)?"checked":""}>${esc(r.label || "New rule")} · ${esc(titles[r.key])}</label>`).join("")}</div>
                ${unified && !combined?'<section class="rq-scope" data-rq-scope></section>':""}
                ${unified?complete.settings():`<section><strong>Free library check</strong>
                <p>Compare matching terms with published recommendations and verified ingredient matches. Review any links before adding them to your private draft.</p>
                <p>Optional AI review has a separate cost and sharing preview. A food rule cannot establish a diagnosis.</p></section>`}
                ${unified?`<details class="fr-shortcuts"><summary>Other AI tools</summary>
                    <div class="fd-actions">
                        <button type="button" data-fr-tool="auto" data-dp-tip="action"
                            aria-description="Find health conditions that may relate to your existing food rules. Choose which links to keep.">Auto-link health conditions</button>
                        <button type="button" data-fr-tool="ask" data-dp-tip="action"
                            aria-description="Enter an allergy, a health condition, or a food you want to avoid. Ask AI for rule suggestions.">Ask AI about a rule</button>
                        <button type="button" data-fr-tool="organize" data-dp-tip="action"
                            aria-description="Get suggestions for grouping related food rules into dietary profiles. Review the groups before saving.">Organize profiles</button>
                    </div></details>`:""}
                </div>`,"Find Matches",scan);
            for (const button of dialog.querySelectorAll("[data-fr-tool]")) button.onclick=()=>{
                const mode=button.dataset.frTool;
                dialog.addEventListener("close",()=>{
                    if (signal.aborted) return;
                    if (mode==="auto") return open();
                    const panel=dialog.closest(".dp-private");
                    panel.querySelector(mode==="ask"?".fd-tools [data-ask]":".fd-tools [data-profile-command=organize]").click();
                },{once:true});
                dialog.close();
            };
            const update=()=>{
                scope=find("[data-al-scope]").value;
                find("[data-al-picks]").hidden=scope!=="selected";
                find('[value="selected"]').textContent="Selected rules ("+picked.size+")";
                if (unified && !combined) scopeInfo.quality.review(find("[data-rq-scope]"),scoped(),dialog,state);
                const n=scoped().length, submit=find("button[type=submit]");
                submit.disabled=!n || !complete.enabled.size;
                submit.textContent=(unified?"Review Rules":"Find Matches")+" ("+n+")";
                error(!n?"Choose at least one rule to scan.":!complete.enabled.size?"Choose at least one check.":"");
            };
            for (const box of dialog.querySelectorAll("input[data-ci-option]")) box.onchange=()=>{
                if (box.checked) complete.enabled.add(box.dataset.ciOption); else complete.enabled.delete(box.dataset.ciOption);
                update();
            };
            find("[data-al-scope]").onchange=update;
            find("[data-al-picks]").onchange=({target:t})=>{
                if (t.checked) picked.add(t.value); else picked.delete(t.value);
                update();
            };
            update();
        }
        async function request(action,items,extra={},path="condition-links") {
            const rules=items.map(({id,key,label,terms})=>({id,key,label,terms:splitFoodRestrictionTerms(terms)}));
            const response=await fetch("/api/food_rules/"+path,{method:"POST",signal:controller.signal,
                headers:{"Content-Type":"application/json"},body:JSON.stringify({action,rules,...extra})});
            const result=await response.json();
            if (!response.ok) throw new Error(result.error || "Unable to review these rules.");
            return result;
        }
        async function run(message,task,back) {
            cancel();
            const pending=controller=new AbortController();
            page(title,`<p role="status" data-ci-progress>${esc(message)}</p><progress aria-label="Checking rules"></progress>`,
                null,null,back?()=>{pending.abort();back();}:null);
            const current=()=>!pending.signal.aborted && dialog.open && !signal.aborted;
            try { await task(current); }
            catch(e) {
                if (!current()) return;
                if (results.length) {show();error(e.message);}
                else page("Couldn’t check rules",`<p>${esc(e.message)}</p><p>Your draft is unchanged.</p>`,"Try Again",scan,back);
            }
        }
        function scan() {
            const items=scoped();
            if (!items.length) return;
            selected.clear(); expanded.clear(); results=[]; filter="all"; note="";
            complete.suggestions.clear();
            run("Checking "+count(items.length,"rule")+" against the active library…",async current=>{
                if (!await library.load()) throw new Error("The condition library is unavailable.");
                if (!current()) return;
                snapshot=library.search("");
                if (unified) await insights.loadDetails();
                if (!current()) return;
                const data=await request("scan",items);
                if (!current()) return;
                total=data.count;
                stale=total!==snapshot.length;
                results=data.results.map(v=>{
                    const info=scopeInfo.byId.get(v.id);
                    const local=unified && !combined && scopeInfo.quality.findings(info)[0];
                    const warning=local?local.title:info.conflict.length?"Conflicting food rules":info.duplicate.length?"Duplicate rule":
                        !info.active?"Inactive rule":"";
                    return {...v,row:state.entries[v.id],links:existing(v.id),warning,matches:[]};
                });
                if (!unified || complete.enabled.has("links")) merge(data);
                for (const r of results) {
                    if (aiCache.has(r.id)) {
                        r.reviewed=true;
                        merge({results:[aiCache.get(r.id)]});
                    }
                    research.restore(r);
                }
                if (unified) {
                    const r=results[0];
                    if (mode==="keep" || mode==="dismiss-link" || mode==="restore-link") {
                        if (mode==="restore-link") delete decisions[r.id];
                        else decisions[r.id]={version:r.version,action:mode==="keep"?"preference":"dismiss"};
                        return confirm();
                    }
                    const unresolvedRows=results.filter(unresolved);
                    if (complete.enabled.has("evidence") && unresolvedRows.length) {
                        try {
                            const found=await request("evidence",unresolvedRows.map(r=>r.row));
                            if (!current()) return;
                            merge(found);
                            unresolvedRows.forEach(r=>r.checked=true);
                        } catch {
                            if (!current()) return;
                            note="The saved article check failed. Retry with Find supporting evidence.";
                        }
                    }
                    if (complete.enabled.has("research")) return research.preview(researchable(results));
                }
                show();
            },single?returnToLink:start);
        }
        function merge(data) {
            for (const v of data.results) {
                const result=results.find(r=>r.id===v.id);
                for (const m of v.matches) {
                    const row=library.get(m.cid);
                    if (!row) {stale=true;continue;}
                    const prior=choices.existing(row);
                    const linked=prior?.links.find(link=>link.rule_id===v.id);
                    if (linked) {
                        // Explicitly allow a passage to fill an empty manual link. Existing
                        // evidence and the exact guidance refresh have their own review path.
                        if (!unified || !complete.enabled.has("evidence") || prior.master_id!==row.id ||
                            linked.library || linked.match || linked.source!=="manual" || m.conflict ||
                            (m.library && matchingConditionRules(conditionRule(m.library),[result.row]).exact.length)) continue;
                    }
                    const id=v.id+"/"+row.id;
                    const previous=result.matches.find(x=>x.id===id);
                    if (previous) {
                        if (m.evidence.method==="ai" && previous.kind==="verified") previous.aiReviewed=true;
                        continue;
                    }
                    const kind=m.conflict || prior?.archived?"conflict":
                        ["library","ingredient"].includes(m.evidence.method)?"verified":m.evidence.method;
                    result.matches.push({...m,row,prior,kind,id,linked});
                }
            }
        }
        const decision=r=>decisions[r.id]?.version===r.version?decisions[r.id].action:"";
        const status=r=>{
            if (decision(r)) return [decision(r)];
            const flags=r.links.length?["linked"]:[];
            if (r.matches.length>1) flags.push("multiple");
            for (const m of r.matches) {
                flags.push(m.kind);
                if (m.aiReviewed) flags.push("ai");
            }
            if (r.block==="preference") flags.push("preference");
            if (r.block==="qualified" || r.warning) flags.push("conflict");
            return flags.length?flags:["none"];
        };
        const priority=r=>!decision(r) && r.matches.some(m=>m.kind!=="conflict")?0:1;
        const visible=()=>results.filter(r=>filter==="all" || status(r).includes(filter)).sort((a,b)=>priority(a)-priority(b));
        const bulk=r=>!r.warning && !decision(r) && !r.links.length && r.matches.length===1 && r.matches[0].kind==="verified"
            && r.matches[0].complete && (!r.matches[0].prior || r.matches[0].prior.master_id);
        const missing=r=>{const f=insights.facts(scopeInfo.byId.get(r.id));return f.missing && !f.attachable;};
        const unresolved=r=>!decision(r) && !r.block && (!r.links.length || unified && missing(r))
            && !r.matches.length && ["avoid","review"].includes(r.row.key);
        const researchable=items=>items.filter(r=>!decision(r) && !r.block && ["avoid","review"].includes(r.row.key) &&
            (!r.links.length || missing(r)) && !bulk(r) && !research.done(r));
        const forAI=r=>!r.reviewed && !r.screened && !research.done(r) && (unresolved(r) || (!decision(r) && !r.links.length &&
            r.matches.length>1 && r.matches.some(m=>m.kind==="verified")));
        const changed=()=>rows.filter(r=>JSON.stringify(state.decisions[r.id])!==JSON.stringify(decisions[r.id]));
        function card(r,m) {
            const {row,prior,kind,evidence:e,library:rec}=m;
            const method={library:"Published food",ingredient:"Verified ingredient",ai:"AI suggestion · Unverified",
                passage:"Supporting passage · Review individually"}[e.method];
            const reason=prior?.archived?"Archived condition. Restore it first.":m.conflict?
                "Different rule type. Review the rule manually.":method;
            const label=(m.linked?"Attach evidence to existing link · ":"")+row.name+
                (prior && prior.name!==row.name?" ("+prior.name+")":"");
            return `<div class="al-match">
                <label class="hc-check"><input type="checkbox" data-al-match="${attr(m.id)}" ${kind==="conflict"?"disabled":""}
                    ${selected.has(m.id)?"checked":""}><b>${esc(label)}</b></label>
                <div class="al-detail"><span class="al-${kind}">${esc(reason)}</span>
                ${m.aiReviewed?"<p>AI also matched this term. Choose only if this condition applies.</p>":""}
                ${kind==="verified" && !m.complete?"<p>Partial or multiple foods · Check each term before linking.</p>":""}
                ${kind==="verified" && m.complete?"<p>Matches all terms · Link only if this applies to you.</p>":""}
                ${[{term:e.term,library:rec},...(e.related || [])].map(({term,library:food})=>
                    `<p>${esc(term)}${food && food.name.toLowerCase()!==term?" → "+esc(food.name):""} · ${(food?.type || e.type)==="Review"?"Individual consideration":esc(food?.type || e.type)}</p>`).join("")}
                ${prior && !prior.master_id?"<p>Will connect your existing custom condition to the library.</p>":""}
                ${kind==="ai"?"<p>Confirm this match yourself. The source may cover only the library food.</p>":""}
                <details data-al-detail="${attr(m.id)}" ${expanded.has(m.id)?"open":""}><summary>View supporting evidence</summary>
                ${choices.evidence(e,rec)}
                </details></div></div>`;
        }
        function result(r) {
            const held=decision(r);
            const text=held==="dismiss"?"Dismissed until the rule or matching evidence changes.":held?
                "Kept as a personal preference.":blocks[r.block] || (r.links.length?"No additional matches.":
                    r.checked?"No supporting match found.":"No published match.");
            return `<section data-al-id="${r.id}">
                <div class="al-rule"><strong>${esc(r.row.label || "New rule")}</strong>
                <p>${esc(titles[r.row.key])} · ${esc(r.row.terms)}</p>
                ${r.warning?`<span class="al-conflict">${r.warning} · Review individually</span>`:""}
                ${r.links.length?`<p>Linked · ${esc(r.links.map(c=>c.name).join(", "))}</p>`:""}</div>
                <div class="al-options">
                ${held || !r.matches.length?unified && r.links.length && !held?"":`<p>${esc(text)}</p>`:
                    (r.matches.length>1?"<strong>Multiple matches · Choose individually</strong>":"")+r.matches.map(m=>card(r,m)).join("")}
                ${!held && unified?complete.build(r):""}
                ${!held?research.card(r):""}
                <div class="al-actions">${held?btn("restore","Restore suggestions"):
                    (unresolved(r) && !r.checked?btn("evidence","Find supporting evidence"):"")+
                    (r.links.length?"":btn("preference","Keep as preference")+btn("dismiss","Don’t suggest again"))}</div></div>
                </section>`;
        }
        function show() {
            page(unified?"Review proposed changes":"Review Health Condition Links",`<div class="al-panel">
                <div class="hc-line"><strong>${count(results.length,"rule")} checked · ${count(total,"active condition")}</strong>
                    <small>${unified?"Local check · Private draft":"Private draft · No product changes"}</small></div>
                ${unified?`<small>${results.filter(bulk).length} eligible links · ${results.filter(r=>r.warning).length} warnings · ${results.filter(unresolved).length} unresolved · ${results.filter(r=>r.checked).length} checked against saved articles</small>`:""}
                <div class="al-bar">
                    <select data-al-filter aria-label="Filter matches"></select>
                    ${btn("bulk","Select verified matches")}${btn("clear","Clear selection")}${btn("expand","Expand all")}</div>
                <div class="al-bar" data-al-research>${btn("search","Find supporting evidence")}${btn("ai","✧ Review with AI")}
                    ${btn("deep","Additional AI research")}
                    <small>Check unresolved or ambiguous rules in this view.</small></div>
                <small data-ci-report role="status">${esc(research.report())}</small>
                <p data-al-note role="status"></p>
                <div class="al-list"></div></div>`,"Review Selection",confirm,single?returnToLink:start);
            const panel=find(".al-panel");
            panel.onchange=e=>{
                const el=e.target;
                if (el.hasAttribute("data-al-filter")) {filter=el.value;draw();return;}
                if (el.hasAttribute("data-al-match")) {
                    if (el.checked) selected.add(el.dataset.alMatch); else selected.delete(el.dataset.alMatch);
                    update();
                }
            };
            panel.addEventListener("toggle",e=>{
                const id=e.target.dataset.alDetail;
                if (!id || !e.target.isConnected) return;
                if (e.target.open) expanded.add(id); else expanded.delete(id);
                update();
            },true);
            panel.onclick=e=>{
                const b=e.target.closest("[data-al]");
                if (!b) return;
                const action=b.dataset.al;
                const shown=visible(), available=shown.filter(unresolved);
                if (action==="deep") return research.preview(researchable(shown));
                if (action==="refer") return research.refer(b);
                if (action==="ai") return preview(shown.filter(forAI).slice(0,20));
                if (action==="search") return evidence(available.filter(r=>!r.checked));
                if (action==="bulk") shown.filter(bulk).forEach(r=>selected.add(r.matches[0].id));
                if (action==="clear") selected.clear();
                if (action==="expand") {
                    const all=[...panel.querySelectorAll(".al-list details")];
                    const close=all.every(el=>el.open);
                    for (const el of all) el.open=!close;
                    return update();
                }
                const id=b.closest("[data-al-id]")?.dataset.alId;
                if (id) {
                    const r=results.find(item=>item.id===id);
                    if (action==="evidence") return evidence([r]);
                    if (action==="restore") delete decisions[id];
                    else {
                        decisions[id]={action,version:r.version};
                        for (const key of selected) if (key.startsWith(id+"/") || key.startsWith(id+":")) selected.delete(key);
                    }
                }
                draw();
            };
            draw();
        }
        function update() {
            const submit=find("button[type=submit]"), shown=visible();
            const matches=shown.filter(r=>!decision(r)).flatMap(r=>r.matches);
            const eligible=shown.filter(bulk);
            find('[data-al="bulk"]').disabled=eligible.every(r=>selected.has(r.matches[0].id));
            find('[data-al="bulk"]').textContent="Select verified matches";
            find('[data-al="clear"]').disabled=!selected.size;
            const details=[...dialog.querySelectorAll(".al-list details")];
            find('[data-al="expand"]').hidden=!details.length;
            find('[data-al="expand"]').textContent=details.every(el=>el.open)?"Collapse all":"Expand all";
            const n=changed().length;
            submit.disabled=combined || (!selected.size && !n) || !valid();
            submit.textContent="Review Selection ("+(selected.size+n)+")";
            find("[data-al-note]").textContent=[note,count(matches.filter(m=>!m.conflict).length,"possible link")+" in view",
                count(selected.size,unified?"change":"link")+" selected in total",n?count(n,"preference")+" changed":"",
                "Bulk selection skips partial and ambiguous matches."].filter(Boolean).join(" · ");
            if (!valid()) warn();
            if (combined) {
                submit.textContent="Preview only";
                find("[data-al-note]").textContent="Combined review · Switch to a person to save changes.";
                for (const el of dialog.querySelectorAll('.al-list input, [data-al="bulk"], [data-al="clear"], .al-list [data-al="preference"], .al-list [data-al="dismiss"]')) el.disabled=true;
            }
        }
        function draw() {
            const select=find("[data-al-filter]");
            select.innerHTML=Object.entries(buckets).map(([id,name])=>{
                const n=id==="all"?results.length:results.filter(r=>status(r).includes(id)).length;
                return `<option value="${id}" ${filter===id?"selected":""}>${name} (${n})</option>`;
            }).join("");
            const shown=visible(), available=shown.filter(unresolved);
            const search=available.filter(r=>!r.checked).length, ai=Math.min(20,shown.filter(forAI).length);
            const deep=researchable(shown).length;
            find("[data-al-research]").hidden=!ai && !search && !deep;
            find("[data-al=deep]").hidden=!deep;
            find("[data-al=deep]").textContent="Additional AI research ("+deep+")";
            find("[data-al=search]").hidden=!search;
            find("[data-al=search]").textContent="Find supporting evidence ("+search+")";
            find("[data-al=ai]").hidden=!ai;
            find("[data-al=ai]").textContent="✧ Review with AI ("+ai+")";
            find(".al-list").innerHTML=shown.map(result).join("") || "<p>No rules in this view.</p>";
            update();
        }
        function evidence(items) {
            if (!valid()) return warn();
            run("Searching current public passages for "+count(items.length,"rule")+"…",async current=>{
                const data=await request("evidence",items.map(r=>r.row));
                if (!current()) return;
                merge(data);
                items.forEach(r=>r.checked=true);
                note="Checked saved articles for "+count(items.length,"rule")+". "+count(data.results.filter(v=>v.matches.length).length,"rule")+" with evidence.";
                filter="all";
                show();
            },show);
        }
        function preview(items) {
            if (!valid()) return warn();
            const rows=items.map(r=>r.row);
            run("Preparing AI cost and sharing preview…",async current=>{
                const quote=await request("preview",rows);
                if (!current()) return;
                if (!quote.options) {
                    items.forEach(r=>r.screened=true);
                    note="No matching source or known alias to check. No AI call was made. Use Additional AI research to search public articles.";
                    return show();
                }
                const price=quote.price==null?"Pricing unavailable. This call may incur a charge.":"Estimated cost up to $"+quote.price.toFixed(5);
                page("Review AI cost and sharing",`<div class="al-panel"><strong>1 AI call · ${esc(quote.model)} · ${esc(price)}</strong>
                    <p>Up to ${quote.budget} input and ${quote.output} output tokens.</p>
                    <p>OpenAI will compare the following terms and rule types with ${quote.options} public options, including ${quote.passages} article passages.</p>
                    <section>${quote.terms.map(t=>esc(t.term)+" ("+esc(titles[t.rule_type])+")").join(", ")}</section>
                    ${quote.skipped?`<p>Skipped ${count(quote.skipped,"rule")} without a matching source or known alias.</p>`:""}
                    <p>AI can check a food association. Only you can say which condition applies to you.</p>
                    <p>Personal condition names, profiles, rule labels and notes stay private. Check the terms above for sensitive details. AI suggestions are unverified and require individual selection.</p>
                    <label class="hc-check"><input type="checkbox" data-al-consent>I agree to share these terms and types with OpenAI for this review.</label></div>`,
                    "Start AI Review",()=>{
                        if (!valid()) return warn();
                        if (!find("[data-al-consent]").checked) return error("Confirm sharing first.");
                        run("Checking possible matches. Closing stops this preview, but an AI call already sent may still be billed.",async active=>{
                            const data=await request("review",rows,{confirmed:true,token:quote.token});
                            if (!active()) return;
                            merge(data);
                            for (const v of data.results) {
                                const r=results.find(r=>r.id===v.id);
                                if (data.sent.includes(v.id)) {r.reviewed=true;aiCache.set(v.id,v);}
                                else r.screened=true;
                            }
                            note="AI returned "+count(data.results.reduce((n,r)=>n+r.matches.length,0),"suggestion")+
                                " · "+data.sent.length+" sent · "+(items.length-data.sent.length)+" skipped.";
                            filter="all";
                            show();
                        },show);
                    },show);
            },show);
        }
        function confirm() {
            if (combined) return;
            if (!valid()) return warn();
            const next=state.conditions.slice(), ids=new Set(), lines=[];
            for (const r of results) for (const m of r.matches) {
                if (!selected.has(m.id) || m.kind==="conflict" || decision(r)) continue;
                const existing=choices.existing(m.row,next);
                const c=existing?{...existing,links:existing.links.slice()}:choices.newCondition(m.row);
                const index=c.links.findIndex(l=>l.rule_id===r.id);
                if (c.archived || (m.linked?c.links[index]!==m.linked:index!==-1)) return warn();
                c.master_id=m.row.id;
                if (existing) next[next.indexOf(existing)]=c;
                else {
                    c.library_version=m.row.library_version;
                    next.push(c);
                }
                const why=m.kind==="ai"?"Possible AI match. Confirmed for personal context only.":
                    m.kind==="passage"?"Matched a dietary passage. Confirmed for personal context only.":
                    "Matched a published food recommendation.";
                const link=healthRuleLink(r.id,m.kind==="ai"?"ai":"library",m.linked?.reason || why,m.linked?.reference);
                if (m.library) link.library=m.library;
                c.links[index<0?c.links.length:index]={...link,match:m.evidence,ticket:m.ticket};
                ids.add(m.row.id);
                lines.push(`<p>${esc(r.row.label)} → <strong>${esc(c.name)}</strong> · ${m.linked?"Attach evidence · ":""}${m.kind==="ai"?"AI · Unverified":m.kind==="passage"?"Passage for review":"Library match"}</p>`);
            }
            if (next.length>100) return error("Select fewer new conditions. The private limit is 100.");
            const changes=changed();
            let plan;
            try {plan=complete.plan(next);}
            catch(e) {return error(e.message);}
            if (plan.additions.some(row=>next.some(c=>c.links.some(l=>l.rule_id===row.id && l.ticket))))
                return error("Review term changes separately and check the evidence again for the updated terms.");
            const links=lines.length;
            lines.push(...plan.lines);
            if (!changes.length && !lines.length) return;
            page(unified?"Confirm draft changes":"Confirm Health Condition Links",`<strong>${count(links,"link")} · ${count(next.length-state.conditions.length,"new condition")} · ${count(changes.length,"preference change")}${plan.lines.length?" · "+count(plan.lines.length,"rule change"):""}</strong>
                <section>${lines.join("")}${changes.map(r=>`<p>${esc(r.label)} · ${({preference:"Keep as preference",dismiss:"Don’t suggest again"})[decisions[r.id]?.action] || "Restore suggestions"}</p>`).join("")}</section>
                <p>${plan.lines.length?"New rules, added terms and profile assignments may change which products qualify after saving.":"Links alone do not change shopping or product checks."} Use Undo to reverse the batch or Save Changes to keep it.</p>
                ${ids.size?'<label class="hc-check"><input type="checkbox" data-al-additional>Review additional food restrictions separately after applying</label>':""}`,
                "Apply to Draft",()=>{
                    if (!valid()) return warn();
                    const title=unified?"Apply reviewed changes":"Apply health condition links";
                    if (!find("[data-al-additional]")?.checked) return commit(next,title,single,plan.additions,decisions,plan.profiles);
                    draft.setConditions(next,title,plan.additions,decisions,plan.profiles);
                    render();
                    choices.open(null,[...ids]);
                },show);
        }
        if (single) scan(); else start();
    }
    return {open};
}
