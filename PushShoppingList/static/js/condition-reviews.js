async function healthReviewRequest(action, options={}, onPreview) {
    const response=await fetch("/api/master-data/health-conditions/reviews",{
        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,...options})
    });
    if (response.ok && response.headers.get("Content-Type")?.includes("application/x-ndjson")) {
        const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer="", result;
        while (true) {
            const {value,done}=await reader.read();
            if (done) break;
            const lines=(buffer+value).split("\n");
            buffer=lines.pop();
            for (const line of lines) {
                const update=JSON.parse(line);
                if (update.result?.status==="pending") onPreview(update);
                else result=update;
            }
        }
        if (!result) throw new Error("Review interrupted. Reopen the reference to check its history.");
        return result;
    }
    const body=await response.json().catch(()=>({error:"Unable to load the review. Check your access and retry."}));
    if (!response.ok || body.error) throw new Error(body.error || "Review unavailable. Please retry.");
    return body;
}

const healthReviewLabels = {
    verified:"Verified",enhanced:"Verified with optional enhancements",update:"Updates recommended",
    attention:"Administrator review required",conflict:"Conflicting information",insufficient:"Additional evidence needed",
    partial:"Partially reviewed",source_unavailable:"Source unavailable",ai_unavailable:"AI unavailable",
    pending:"Review in progress",none:"Not reviewed",metadata:"Metadata only",checked:"Source checked"
};

function createConditionReviews(dialog,{refs,data,current,refresh,redrawTags,dirty}) {
    const esc=escapeHtml, attr=escapeAttribute;
    const all=dialog.querySelector("[data-review-all]");
    const fieldNames={title:"Reference title",publisher:"Publisher",source_date:"Source last reviewed",
        notes:"Administrative notes",dietary:"Educational dietary considerations",description:"Educational description",
        aliases:"Alias",abbreviations:"Abbreviation",category:"Category"};
    const checks={relevance:"Condition relevance",name:"Condition name",description:"Description",category:"Category"};
    const verdicts={supported:"Verified",indirect:"Indirectly supported",not_applicable:"Not applicable",unknown:"Insufficient evidence",conflict:"Conflicting information",
        unverified:"Verification error",skipped:"Not evaluated"};
    const liveVerdict=state=>["indirect","unknown"].includes(state)?"Additional evidence needed":verdicts[state];
    const limits={title:160,publisher:100,source_date:10,notes:400,dietary:400,description:240,aliases:80,abbreviations:80,category:60};
    const state=new WeakMap();
    const combined=createCombinedReview(dialog,{refs,current,data,refresh,request,checks,update,dirty});
    const currentValue=(card,field)=>refs.read(card)[field] ?? current()[field];
    const signature=card=>{
        const row=current();
        return JSON.stringify([row.id,row.name,row.description,row.kind,row.category,row.aliases,row.abbreviations,refs.read(card)]);
    };
    const valid=card=>dialog.open && dialog.contains(card);
    const report=card=>card.querySelector("[data-report]");
    const options=card=>({record:current(),revision:data.revision,url:refs.read(card).url,draft_key:current().draftKey});
    const time=at=>new Date(at).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});
    function update() {
        let busy=combined.running();
        for (const card of refs.cards()) {
            const item=state.get(card);
            const stale=item && item.key!==signature(card);
            if (stale && !item.stale) {
                item.stale=true;
                report(card).textContent="Draft changed. Review again to compare the new values.";
                card.querySelector("[data-ai-date]").textContent="Review out of date";
            }
            const running=!!item?.busy;
            busy ||= running;
            card.querySelector("[data-review-one]").disabled=running || combined.running() || !refs.read(card).url;
        }
        all.disabled=busy || !refs.cards().length;
        combined.sync(busy);
        for (const card of refs.cards()) {
            const item=state.get(card);
            if (item?.result && !item.stale) syncCoverage(card,item);
        }
        for (const link of dialog.querySelectorAll("[data-gap-link]")) link.disabled=busy;
    }
    const metadataFields=["title","publisher","source_date"];
    const contentLabels={supported:"Verified",partial:"Partially verified",failed:"Verification error",
        unavailable:"AI unavailable",conflict:"Conflicting information",insufficient:"Additional evidence needed",unverified:"Verification error",
        attention:"Administrator review required",pending:"Review in progress",skipped:"Not evaluated"};
    const statusLabels={partial:"Partially reviewed",ai:"Reviewed by AI",metadata:"Metadata only",pending:"Review in progress",
        attention:"Needs review",unavailable:"Unavailable",blocked:"Blocked",broken:"Broken link",duplicate:"Duplicate source"};
    const reviewLabel=entry=>healthReviewLabels[entry.overall] || statusLabels[entry.status] || entry.status;
    const label=field=>field.startsWith("suggested_")?"Suggested "+(fieldNames[field.slice(10)] || "change"):
        checks[field] || fieldNames[field] || ({article_title:"Reference title",suggestions:"Suggestions",
        content:"Content",url:"Source"}[field] || field);
    const evidenceTypes={
        exact_match:"Direct wording",known_alias:"Recorded alias",abbreviation:"Recorded abbreviation",
        semantic_equivalence:"Equivalent wording",explicit_relationship:"Explicit relationship",
        classification_relationship:"Classification",contextual_support:"Related context",
        partial_support:"Partial support",contradiction:"Contradiction",
        insufficient_evidence:"Insufficient evidence",not_applicable:"Not applicable"
    };
    function findingDetails(check,field,coverage) {
        if (!check) return "";
        const type=evidenceTypes[check.evidence_type];
        const supported=check.supported_claims || [], gaps=check.unsupported_claims || [];
        const conflicts=check.conflicting_claims || [];
        const total=supported.length+gaps.length+conflicts.length;
        const durations=supported.flatMap(c=>c.duration_evidence || []);
        const claimRow=(state,label,claim,ids=[],buttons="")=>`<div class="hc-claim"><strong data-claim="${state}">${label}</strong>
            <span>${esc(claim)}</span>${buttons?`<div class="hc-gap-links">${buttons}</div>`:`<small>${esc(ids.join(", "))}</small>`}</div>`;
        const covered=[], remaining=[];
        const gapRows=gaps.map((claim,i)=>{
            const id=check.unsupported_claim_ids?.[i], numbers=coverage?.elsewhere[id];
            (numbers?covered:remaining).push(claim);
            const buttons=field?combined.gapActions(field,id,claim,numbers):"";
            return numbers?claimRow("supported","✓ Verified elsewhere",claim,[],buttons):
                claimRow("indirect","Unconfirmed here",claim,[],buttons);
        }).join("");
        const limitation=covered.length?`<details class="hc-limitations"><summary>Reference coverage details</summary>
            <div>${supported.length?"This article supports · "+esc(supported.map(c=>c.claim).join(", ")):"This article does not directly establish this field."}</div>
            <div>Confirmed by other references · ${esc(covered.join(", "))}</div>
            ${remaining.length?`<div>Still unconfirmed · ${esc(remaining.join(", "))}</div>`:""}
        </details>`:"";
        return `<div class="hc-finding-details">
            ${type && !covered.length?`<small>Evidence · ${esc(type)}</small>`:""}
            ${covered.length?limitation:total>1 && check.status==="supported" ? `<strong>All ${total} claims are supported.</strong>`
                : check.explanation?`<div>${esc(check.explanation)}</div>`:""}
            ${total>1?supported.map(c=>claimRow("supported","✓ Supported",c.claim,c.passage_ids)).join(""):""}
            ${supported.some(c=>c.verified_by==="backend")?'<strong data-state="supported">Duration verified independently from the source text.</strong>':""}
            ${durations.map(d=>`<small>Duration · ${esc(d.finding)} · ${esc(d.original)} (${esc(d.passage_ids.join(", "))})</small>`).join("")}
            ${conflicts.map(c=>claimRow("conflict","× Conflicting",c.claim,c.passage_ids)).join("")}
            ${gapRows}
            ${check.recommended_action && !coverage?.complete?`<div data-next-step><strong>Next step</strong> · ${covered.length?
                "Find evidence for "+esc(remaining.join(", "))+".":esc(check.recommended_action)}</div>`:""}
        </div>`;
    }
    function evidence(result,item) {
        const cited=new Set(item.status==="indirect"?item.supported_claims?.flatMap(c=>c.passage_ids):[]);
        const context=[];
        const links=(item.passage_ids || []).map(pid=>{
            const passage=result.citations?.[pid];
            if (!passage || passage.source_hash!==result.source_hash || passage.url!==result.destination) return "";
            const block=`<blockquote data-passage="${attr(pid)}">
                <strong>${esc(pid)} · ${esc(passage.section || (passage.kind==="h1"?"Article title":"Article"))}</strong>
                <p>${esc(passage.text)}</p>
            </blockquote>`;
            if (!cited.size || cited.has(pid)) return block;
            context.push(block);
            return "";
        }).join("");
        if (!links) return item.evidence?`<p>${esc(item.evidence)}</p>`:"";
        return `${links}${context.length?`<details><summary>Additional context</summary>${context.join("")}</details>`:""}
            <a href="${attr(result.destination)}" target="_blank" rel="noopener noreferrer">
            ${esc(result.publisher || "Publisher")} · Open original reference ↗</a>`;
    }
    function diagnostics(entry) {
        if (!entry || entry.status==="pending") return "";
        const calls=(entry.calls || []).map(c=>`<div>Attempt ${esc(c.attempt)} · ${esc(c.model)}
            · ${c.secondary?"Secondary":"Primary"}${c.independent?" · Independent assessment":""}
            · ${c.estimated_usd==null?"Pricing unavailable":"Estimated $"+Number(c.estimated_usd).toFixed(5)}</div>`).join("");
        const comparisons=(entry.assessments || []).map(d=>`<li>
            <strong>${esc(label(d.field))}</strong> · ${d.independent?"Independent review":"Attempt "+esc(d.attempt)}
            · ${esc(d.model)}<div>AI · ${esc(d.provider)} → Validator · ${esc(d.validated)}
            · ${esc(d.classification.replaceAll("_"," "))} ${esc(d.passage_ids.join(", "))}</div>
            ${Object.entries(d.claim_citations || {}).map(([id,ids])=>`<div>${esc(id)} · ${esc(ids.join(", "))}</div>`).join("")}
            ${d.missing?.length?`<div>Unconfirmed · ${esc(d.missing.join(", "))}</div>`:""}
            ${d.conflicting?.length?`<div>Conflict · ${esc(d.conflicting.join(", "))}</div>`:""}</li>`).join("");
        const rows=(entry.diagnostics || []).map(d=>`<li>
            <strong>${esc(label(d.field))}</strong>${d.excluded?" · Unsupported suggestion excluded":""} · ${esc(d.stage)}${d.attempt?" · Attempt "+esc(d.attempt):""}
            ${d.passage_ids?.length?" · "+esc(d.passage_ids.join(", ")):""}
            ${d.stage==="reconciliation"?`<div>Original citations · ${esc(d.original_ids.join(", ") || "None")}</div>
                <div>Reconciled citations · ${esc(d.passage_ids.join(", ") || "None")}</div>`:""}
            ${d.stage==="verification"?`<div>${d.previous_review?"Previous check":"AI verdict"} · ${esc(d.verdict)} · ${esc(d.claim_ids.join(", "))}</div>`:""}
            <div>${d.model?esc(d.model)+" · ":""}${esc(d.reason)}</div></li>`).join("");
        return `<details class="hc-diagnostics"><summary>Technical diagnostics</summary>
            <div>${esc(time(entry.at))} · ${esc(entry.model || "Source check")} · v${esc(entry.version || "1")}</div>
            ${entry.validator_revision?`<div>Validator ${esc(entry.validator_revision)}${entry.claim_schema?" · Claim format "+esc(entry.claim_schema):""}</div>`:""}
            ${calls}
            <div>${entry.passage_count!=null?`${entry.passage_count} passages · `:""}${entry.attempts ?? "—"} AI ${entry.attempts===1?"attempt":"attempts"}</div>
            <div>${esc(entry.destination || entry.source_url || "")}</div>
            ${entry.source_hash?`<div>Source hash · ${esc(entry.source_hash)}</div>`:""}
            ${rows || comparisons?`<ol>${rows}${comparisons}</ol>`:""}
        </details>`;
    }
    function history(entries) {
        if (!entries?.length) return "";
        return `<details class="hc-history"><summary>Review history (${entries.length})</summary>
        ${entries.map(entry=>`<details><summary>${esc(time(entry.at))} · ${esc(entry.mode.replaceAll("_"," "))} · ${esc(reviewLabel(entry))}</summary>
            ${entry.error?esc(entry.error):""}
            ${entry.decision?.changes?`<small>Draft decision · ${esc(time(entry.decision.at))} · Separate from library save</small>`:""}
            ${entry.decision?.changes?.map(change=>`<div class="hc-audit">
                <strong>${esc(fieldNames[change.field])} · ${esc(actions[change.action])}</strong>
                <div>Current at review · ${esc(displayValue(change.previous))}</div>
                <div>Proposed · ${esc(displayValue(change.proposed))}</div>
                <div>Recommendation · ${esc(recommended[change.recommendation])}</div>
                <div>Draft decision · ${esc(displayValue(change.final))}</div>
                <small>${esc(provenance[change.validation])} ${esc(change.passage_ids.join(", "))}</small>
                ${change.passage_ids.length?`<details><summary>Supporting passages for proposal</summary>${evidence(entry,change)}</details>`:""}
            </div>`).join("") || ""}
            ${entry.excluded?.map(d=>`<div>Unsupported suggestion excluded · ${esc(label(d.field))} · ${esc(d.reason)}</div>`).join("") || ""}
            ${Object.entries(entry.metadata || {}).map(([k,v])=>`<div>${fieldNames[k]} · ${esc(v.method || "Not found")} · ${esc(v.evidence || v.explanation || "")}</div>`).join("")}
            ${Object.entries(entry.checks || {}).map(([k,v])=>`<details><summary>${esc(checks[k] || fieldNames[k] || k)} · ${esc(verdicts[v.status] || v.status)}</summary>${findingDetails(v)}${evidence(entry,v)}</details>`).join("")}
            ${(entry.decision?.changes?[]:entry.suggestions || []).map((s,i)=>`<div><b>${fieldNames[s.field]}</b> · ${esc(s.value)}
                ${entry.decision?(entry.decision.accepted.includes(i)?" · Accepted for draft":" · Rejected"):""}
                ${s.passage_ids?`<details><summary>Supporting passages</summary>${evidence(entry,s)}</details>`:""}</div>`).join("")}
            ${diagnostics(entry)}
        </details>`).join("")}</details>`;
    }
    const recommended={missing:"Missing information",enhancement:"Enhancement available",add:"Enhancement available",
        update:"Update recommended",correction:"Correction required",metadata:"Different source value",compare:"Review suggested"};
    const provenance={source:"Source metadata",excerpt:"Verbatim source excerpt",summary:"AI summary · Check the cited text",
        term:"Name found in the source",combined:"Combined source excerpts",recheck:"Manual edit · Requires revalidation",
        unchanged:"Current value retained"};
    const actions={replace:"Replace",add:"Add",merge:"Merge",manual:"Edit manually",keep:"Keep current"};
    const displayValue=value=>Array.isArray(value)?value.join(", "):value || "Blank";
    function suggestion(card,item,i) {
        const {field,state:status}=item;
        const value=currentValue(card,field);
        const metadata=metadataFields.includes(field);
        const safe=metadata && !value && status==="proposed";
        const input=`data-proposed maxlength="${limits[field]}" aria-label="Suggested ${attr(fieldNames[field])}"`;
        const key=`data-change="${i}" data-field-key="${field}"`;
        if (metadata) {
            return `<div ${key} ${safe?"data-safe":""}>
                <label class="hc-check"><input type="checkbox" data-select-change ${safe?"checked":""}>${fieldNames[field]}</label>
                <input ${input} value="${attr(item.value)}">
                ${value?`<span data-before>Current · ${esc(value)}</span>`:""}
                <small>${safe?"Missing information":"Different source value"} · ${esc(item.method || "Source")} · ${esc(item.evidence)}</small>
                <small data-manual hidden>Manual edit · Requires revalidation</small>
            </div>`;
        }
        const adding=["aliases","abbreviations"].includes(field);
        const allowed=adding?["keep","add"]:["keep","replace",...(item.merge?["merge"]:[]),"manual"];
        return `<div class="hc-reconcile" ${key} data-choice="keep">
            <input type="checkbox" data-select-change hidden>
            <div class="hc-reason">${esc(item.reason || "Compare the proposal with the source.")}</div>
            <div class="hc-side-by-side">
                <div><strong>Current</strong><div>${esc(displayValue(value))}</div></div>
                <div><strong>Proposed</strong><div>${esc(item.value)}</div>
                    <small>${esc(provenance[item.validation] || "AI suggestion")}</small></div>
            </div>
            <div class="hc-actions" role="group" aria-label="${attr(fieldNames[field])} decision">
                ${allowed.map(action=>`<button type="button" data-choose="${action}" aria-pressed="${action==="keep"}">${actions[action]}</button>`).join("")}
            </div>
            ${item.merge_error?`<small>${esc(item.merge_error)}</small>`:""}
            <div data-preview hidden>
                <strong data-preview-title></strong>
                <textarea rows="3" ${input} readonly>${esc(item.value)}</textarea>
                <small data-preview-note></small>
            </div>
        </div>`;
    }
    function choose(line,action,item,restore) {
        const input=line.querySelector("[data-proposed]");
        const manual=action==="manual", merge=action==="merge";
        if (line.dataset.choice==="manual") line.dataset.manual=input.value;
        line.dataset.choice=action;
        line.querySelector("[data-select-change]").checked=action!=="keep";
        for (const b of line.querySelectorAll("[data-choose]")) b.setAttribute("aria-pressed",String(b.dataset.choose===action));
        line.querySelector("[data-preview]").hidden=!(merge || manual);
        line.querySelector("[data-preview-title]").textContent=merge?"Merge preview":"Edit proposed text";
        line.querySelector("[data-preview-note]").textContent=merge?
            "Complete source excerpts · "+item.merge.passage_ids.join(", "):provenance.recheck;
        input.readOnly=!manual;
        input.value=restore ?? (merge?item.merge.value:manual?line.dataset.manual ?? item.value:item.value);
        if (manual && restore==null) input.focus({preventScroll:true});
    }
    function metadataMatches(card,field,item) {
        if (!item?.value) return false;
        return item.state==="verified" || currentValue(card,field)===item.value;
    }
    function overview(card,result,coverage) {
        if (result.status==="pending") return "";
        const items=result.suggestions || [], findings=result.checks || {};
        const summary=result.summary, counts=summary?.core;
        const count=counts?.supported ?? Object.values(findings).filter(v=>v.status==="supported").length;
        const excluded=result.excluded?.length || 0;
        const enhancements=items.filter(s=>["enhancement","add"].includes(s.recommendation)).length;
        const missing=items.filter(s=>s.recommendation==="missing" && !currentValue(card,s.field)).length;
        const pieces=[];
        if (result.metadata) {
            const verified=metadataFields.filter(k=>metadataMatches(card,k,result.metadata[k])).length;
            const available=summary?.metadata_available ?? metadataFields.filter(k=>result.metadata[k]?.value).length;
            pieces.push(verified===3?"✓ Reference metadata verified":available+" of 3 metadata fields available");
        }
        const shared=coverage?.status==="contributing";
        const linked=Object.keys(coverage?.fields || {}).length>0;
        if (result.content_status!=="skipped" && !shared) {
            const total=summary?.total ?? Object.keys(checks).length;
            pieces.push((count===total?"✓ ":"")+count+" of "+total+" core checks supported");
            if (counts?.indirect && !linked) pieces.push(counts.indirect+" indirectly supported");
            if (counts?.unknown && !linked) pieces.push(counts.unknown+" with insufficient evidence");
            if (counts?.not_applicable) pieces.push(counts.not_applicable+" not applicable");
            if (counts?.conflict) pieces.push(counts.conflict+" conflicting");
            if (summary?.technical) pieces.push(summary.technical+" technical issue"+(summary.technical===1?"":"s"));
        }
        if (missing && !result.decision) pieces.push(missing+" suggested "+(missing===1?"addition":"additions"));
        if (enhancements && !result.decision) pieces.push("↑ "+enhancements+" optional enhancement"+(enhancements===1?"":"s"));
        if (excluded) pieces.push("ⓘ "+excluded+" unsupported suggestion"+(excluded===1?"":"s")+" excluded");
        if (result.handled?.length) pieces.push(result.handled.length+" previous decision"+(result.handled.length===1?"":"s")+" retained");
        return `<div class="hc-overview">${pieces.map(text=>`<span>${esc(text)}</span>`).join("")}</div>
            ${result.reused?"<small>Article and draft unchanged. Previous decisions retained. Run a fresh review to reconsider them.</small>":""}
            ${shared?'<p class="hc-next-step">This article supports part of the condition information. Other attached references confirm the remaining details.</p>':
                summary?.action && !linked?`<p class="hc-next-step">${esc(summary.action)}</p>`:""}
            ${enhancements && !result.decision?'<button type="button" data-enhancements>Review enhancements</button>':""}`;
    }
    function metadataPanel(card,result) {
        const changes=result.suggestions || [];
        const items=changes.map((s,i)=>metadataFields.includes(s.field)?suggestion(card,s,i):"").join("");
        if (!result.metadata && !items) return "";
        const summary={complete:"Complete",partial:"Partial",missing:"Missing",unable:"Unable to extract"};
        const unchanged=metadataFields.map(field=>{
            const item=result.metadata?.[field];
            if (metadataMatches(card,field,item)) return `<small data-state="supported">✓ ${fieldNames[field]} verified · ${esc(item.value)}</small>`;
            if (item?.state==="missing") return `<small>${fieldNames[field]} · ${esc(item.explanation || "No verified value found")}</small>`;
            return "";
        }).join("");
        return `<div class="hc-metadata">
            <div class="hc-summary"><strong>Reference metadata</strong><span>${summary[result.metadata_status] || ""}</span></div>
            ${!result.decision && items?`<div class="hc-actions">
                <button type="button" data-metadata>Select missing</button><button type="button" data-clear-selection>Clear all</button>
            </div>${items}`:""}${unchanged}</div>`;
    }
    function contentPanel(card,result) {
        const status=result.content_status || (result.checks?"attention":"unavailable");
        if (status==="skipped") return "";
        const pending=status==="pending", problems=result.problems || {};
        const retry=["failed","unavailable","unverified"].includes(status) || Object.keys(problems).length>0;
        const priority=key=>({conflict:0,unverified:1,indirect:2,unknown:2,supported:3,not_applicable:4})[
            result.checks?.[key]?.status || "unverified"] ?? 4;
        const findings=Object.entries(checks).sort(([a],[b])=>priority(a)-priority(b)).map(([key,title])=>{
            const check=result.checks?.[key], problem=problems[key];
            const state=check?.status || (problem || retry?"unverified":status==="insufficient"?"unknown":"skipped");
            const value=currentValue(card,key==="relevance"?"name":key);
            const expanded=["unknown","indirect","conflict"].includes(state) || !!problem;
            return `<details data-finding="${key}"${expanded?" open":""}><summary>${title}
                <span data-state="${state}">${liveVerdict(state)}</span></summary>
                <div>Current · ${esc(value || "Blank")}</div>
                ${findingDetails(check,key)}
                ${problem?`<p>We couldn’t validate the AI response for this field. Retry the failed checks. The original finding is in Technical diagnostics.</p>`:""}
                ${check?.passage_ids?.length?`<strong>${state==="conflict"?"Cited passages":"Supporting passages"}</strong>`:""}
                ${check?evidence(result,check):""}
                ${!check?.passage_ids?.length && !problem && state==="unknown"?
                    `<a href="${attr(result.destination)}" target="_blank" rel="noopener noreferrer">Check original reference ↗</a>`:""}
            </details>`;
        }).join("");
        const existing=(result.supplementary || []).map(item=>`<details data-existing><summary>
            ${item.status==="not_applicable"?esc(fieldNames[item.field]):"Existing "+esc(fieldNames[item.field].toLowerCase())}${item.term?" · "+esc(item.term):""}
            <span data-state="${attr(item.status)}">${item.status==="unknown"?"No exact match":verdicts[item.status]}</span></summary>
            ${item.explanation?esc(item.explanation):item.status==="supported"?evidence(result,item):item.status==="unknown"?
                "This wording was absent from the passages checked. No change is needed.":
                "The review could not establish that this article covers the condition. Existing information stays unchanged."}
        </details>`).join("");
        const changes=(result.suggestions || []).map((s,i)=>{
            if (metadataFields.includes(s.field)) return "";
            return `<details data-edit-finding="${s.field}"><summary>${fieldNames[s.field]}
                <span data-state="${attr(s.recommendation || "compare")}">${result.decision?.deferred?.includes(i)?"Pending review":result.decision?(result.decision.accepted.includes(i)?"Accepted for draft":"Kept current"):recommended[s.recommendation] || "Review alternative"}</span></summary>
                ${result.decision?`<p>Suggested · ${esc(s.value)}</p>`:suggestion(card,s,i)}
                <details class="hc-evidence"><summary>Supporting passages</summary>
                ${evidence(result,s.merge || s)}</details></details>`;
        }).join("");
        const issues=Object.keys(problems).filter(key=>!checks[key]).map(key=>
            `<details><summary>${esc(label(key))}<span data-state="unverified">Verification error</span></summary>
            Retry this check or open Technical diagnostics for details.</details>`).join("");
        return `<div class="hc-validation">
            <div class="hc-summary"><strong>Content validation · This reference</strong>
                <span data-state="${attr(status)}">${contentLabels[status]}</span></div>
            ${result.error || result.notice?`<small>${esc(result.error || result.notice)}</small>`:""}
            ${result.truncated?"<small>Only part of the article was available for analysis.</small>":""}
            ${pending?"":`
                <div class="hc-verdicts">${findings}${changes}${issues}${existing}</div>
                <div class="hc-actions">
                    <button type="button" data-toggle-evidence>View Supporting Evidence</button>
                    ${result.opinion_fields?.length?'<button type="button" data-opinion>Request Second Opinion</button>':""}
                    ${retry?'<button type="button" data-retry-content>Retry Failed Checks</button>':""}
                </div>`}
        </div>`;
    }
    const coverageLabels={
        full:["supported","✓ Fully supporting reference"],
        contributing:["supported","✓ Contributing evidence"],
        partial:["partial","Partially supporting reference"],
        insufficient:["unknown","No supporting evidence"],
        conflict:["conflict","Conflicting information"],
        incomplete:["unverified","Verification error"],
        excluded:["attention","Administrator review required"]
    };
    // Refresh presentation only. Never replace the form, selected proposals, or history.
    function syncCoverage(card,item) {
        const {result}=item, view=combined.coverage(result);
        if (item.coverage===view) return;
        item.coverage=view;
        const panel=report(card), label=coverageLabels[view?.status];
        const opinion=panel.querySelector("[data-opinion]");
        if (opinion) opinion.hidden=!view || !result.opinion_fields.some(key=>!view.fields[key]?.complete);
        const content=panel.querySelector(".hc-validation > .hc-summary > span");
        if (!content) return;
        const heading=panel.querySelector(".hc-review-label");
        const ancillary=["enhanced","attention","update"].includes(result.overall);
        if (!ancillary) {
            heading.dataset.state=label?.[0] || result.overall || result.status;
            heading.textContent=label?.[1] || reviewLabel(result);
        }
        content.dataset.state=label?.[0] || result.content_status;
        content.textContent=label?.[1] || contentLabels[result.content_status];
        panel.querySelector("[data-overview]").innerHTML=overview(card,result,view);
        for (const details of panel.querySelectorAll("[data-finding]")) {
            const key=details.dataset.finding, check=result.checks?.[key];
            if (!check?.unsupported_claims?.length) continue;
            const field=view?.fields[key];
            const badge=details.querySelector("summary span");
            badge.dataset.state=field?.complete?"supported":check.status;
            badge.textContent=field?.complete?"Verified across references":liveVerdict(check.status);
            details.querySelector(".hc-finding-details").outerHTML=findingDetails(check,key,field);
        }
    }
    function selection(card) {
        const panel=report(card), accept=panel.querySelector("[data-accept]");
        if (!accept) return;
        const names=[];
        let missingOnly=true;
        let message="";
        for (const line of panel.querySelectorAll("[data-change]")) {
            const input=line.querySelector("[data-proposed]");
            if (line.querySelector("[data-manual]")) line.querySelector("[data-manual]").hidden=input.value===input.defaultValue;
            if (!line.querySelector("[data-select-change]").checked) continue;
            if (!line.hasAttribute("data-safe") || input.value!==input.defaultValue) missingOnly=false;
            names.push(fieldNames[line.dataset.fieldKey] + (line.dataset.choice?" · "+actions[line.dataset.choice]:""));
            message ||= refs.proposalError(line.dataset.fieldKey,input.value.trim(),input.maxLength);
        }
        panel.querySelector("[data-proposal-error]").textContent=message;
        const count=names.length;
        accept.textContent=count && missingOnly?"Apply Missing Metadata":"Apply Selected Changes";
        accept.disabled=!count || !!message || !!state.get(card)?.busy;
        panel.querySelector("[data-selection]").textContent=`${count} selected`+(count?" · "+names.join(", "):"");
    }
    function paint(card) {
        const item=state.get(card), {result,last_ai}=item;
        const panel=report(card);
        card.querySelector("[data-ai-date]").textContent=last_ai?"Last AI review "+time(last_ai):
            result?.status==="pending"?"Checking evidence…":"No completed AI review";
        let html="";
        if (result?.stale || item.stale) {
            html="This review is out of date. Review the current article again before applying suggestions.";
        } else if (result && (!result.accessible || result.source_status==="duplicate")) {
            html=`<strong class="hc-issue">${result.source_status==="duplicate"?"Duplicate source":"Reference unavailable"} · ${esc(result.error || "Check this reference.")}</strong>`;
        } else if (result) {
            const pending=result.status==="pending";
            html=`<div class="hc-summary"><strong class="hc-review-label" data-state="${attr(result.overall || result.status)}">${esc(reviewLabel(result))}</strong>
                <a target="_blank" rel="noopener noreferrer" href="${attr(result.destination)}">Source accessible ↗</a></div>
                <div data-overview>${overview(card,result)}</div>
                ${result.changed?"<strong>Source content changed since the previous review.</strong>":""}
                ${result.retained?`<small>Includes pending ${esc(result.retained.stage)} suggestions from ${esc(time(result.retained.at))}.</small>`:""}
                <div data-comparison>${metadataPanel(card,result)}${contentPanel(card,result)}
                ${result.decision?`<small>${result.decision.accepted.length} accepted for draft · ${result.decision.rejected.length} kept current${result.decision.deferred?.length?` · ${result.decision.deferred.length} pending review`:""}</small>`:
                   result.suggestions?.length?`<span data-proposal-error class="hc-issue"></span><div class="hc-actions">
                        <small data-selection></small>
                        <button type="button" data-dismiss ${pending?"disabled":""}>Keep All Current Values</button>
                        <button type="button" class="hc-primary" data-accept disabled>Apply Selected</button></div>
                        <small>Only selected changes enter the draft. All other fields keep their current values.</small>`:""}
                </div>`;
        }
        // Keep the live inputs (including caret and unchecked choices) across the streamed update.
        const template=document.createElement("template");
        if (result && result.status!=="pending") html+='<button type="button" data-fresh>Run Fresh Review</button>';
        template.innerHTML=html+history(item.history)+diagnostics(result);
        // The metadata preview temporarily omits all content edits. Keep choices only
        // for identical suggestions from the same source, including multiple aliases.
        if (item.pending && item.hash && item.hash===result?.source_hash && !result.decision) {
            const keyFor=line=>JSON.stringify([line.dataset.fieldKey,line.querySelector("[data-proposed]").defaultValue]);
            item.edits ??= new Map();
            for (const line of panel.querySelectorAll("[data-field-key]")) {
                item.edits.set(keyFor(line),{value:line.querySelector("[data-proposed]").value,
                    choice:line.dataset.choice, selected:line.querySelector("[data-select-change]").checked,
                    open:line.closest("details[data-edit-finding]")?.open});
            }
            for (const target of template.content.querySelectorAll("[data-field-key]")) {
                const previous=item.edits.get(keyFor(target));
                if (!previous) continue;
                if (previous.choice) {
                    const next=result.suggestions[Number(target.dataset.change)];
                    if (previous.choice==="merge" && previous.value!==next.merge?.value) continue;
                    choose(target,previous.choice,next,previous.value);
                } else target.querySelector("[data-proposed]").value=previous.value;
                target.querySelector("[data-select-change]").checked=previous.selected;
                if (previous.open) target.closest("details[data-edit-finding]").open=true;
            }
        }
        const focus=document.activeElement, key=focus?.closest("[data-field-key]")?.dataset.fieldKey;
        const restore=item.pending && key && panel.contains(focus);
        panel.replaceChildren(template.content);
        item.coverage=undefined;
        syncCoverage(card,item);
        if (restore) {
            const input=panel.querySelector(`[data-field-key="${key}"] ${focus.matches("[data-proposed]")?"[data-proposed]":"[data-select-change]"}`);
            input?.focus({preventScroll:true});
            if (input && focus.selectionStart!=null) input.setSelectionRange(focus.selectionStart,focus.selectionEnd);
        }
        item.pending=result?.status==="pending";
        item.hash=result?.source_hash;
        if (!item.pending) delete item.edits;
        selection(card);
    }
    async function request(card,action,extra={}) {
        const item={busy:true,key:signature(card),pending:!!extra.retry_content,hash:state.get(card)?.hash};
        state.set(card,item);
        if (action==="review") {
            refs.expand(card,true);
            extra.stream=true;
            if (!extra.retry_content) report(card).textContent="Checking the source…";
            else card.querySelector("[data-retry-content]").textContent="Retrying…";
        }
        update();
        try {
            const response=await healthReviewRequest(action,{...options(card),...extra},preview=>{
                if (!valid(card) || item.key!==signature(card) || state.get(card)!==item || item.stale) return;
                Object.assign(item,preview);
                paint(card);
            });
            if (!valid(card) || item.key!==signature(card) || state.get(card)!==item || item.stale) return;
            Object.assign(item,response);
            paint(card);
            if (action!=="details") await combined.load();
            return true;
        } catch(error) {
            if (valid(card) && !item.stale) report(card).textContent=error.message;
        } finally {
            item.busy=false;
            if (valid(card)) { update(); selection(card); }
        }
    }
    async function review(cards,retry=false,fresh=false) {
        refresh();
        const problem=dialog.querySelector("[role=alert]").textContent;
        const invalid=dialog.querySelectorAll('[aria-invalid="true"]');
        const missingDescription=invalid.length===1 && invalid[0].name==="description" && !current().description;
        if (problem && !missingDescription) {
            report(cards[0]).textContent=problem;
            refs.expand(cards[0],true);
            return;
        }
        const keys=cards.map(signature);
        const approval=await combined.authorize(cards.length);
        if (!approval) return;
        for (const [i,card] of cards.entries()) {
            if (!valid(card) || signature(card)!==keys[i] || state.get(card)?.busy) return;
            if (!await request(card,"review",{retry_content:retry,fresh})) return;
        }
        await combined.finishReview(approval);
    }
    async function decide(card,accept) {
        const item=state.get(card);
        if (!item || item.busy || item.key!==signature(card) || item.stale) return;
        const accepted=[], choices={};
        for (const line of card.querySelectorAll("[data-change]")) {
            if (!accept || !line.querySelector("[data-select-change]").checked) continue;
            const index=Number(line.dataset.change), input=line.querySelector("[data-proposed]");
            if (!input.value.trim()) return input.focus();
            accepted.push(index);
            const proposal=item.result.suggestions[index];
            const value=input.value.trim();
            choices[index]={action:line.dataset.choice || (value===proposal.value?"replace":"manual"),value};
        }
        if (accept && !accepted.length) return;
        if (!await request(card,"decision",{accepted,choices,id:item.result.id})) return;
        const decisions=state.get(card).result.decision?.changes || [];
        const edits=decisions.filter(c=>c.action!=="keep").map(c=>[c.field,c.action==="add"?c.proposed:c.final]);
        for (const [field,text] of edits) {
            if (["aliases","abbreviations"].includes(field)) {
                current()[field].push(text);
                redrawTags(field);
            } else {
                const panel=["category","description"].includes(field)?dialog:card;
                const target=panel.querySelector(`[name="${field}"]`);
                target.value=text;
                target.classList.add("hc-applied");
                target.addEventListener("input",()=>target.classList.remove("hc-applied"),{once:true});
                if (["notes","dietary"].includes(field)) card.querySelector("[data-"+field+"]").open=true;
            }
        }
        if (accept) {
            state.get(card).key=signature(card);
            refresh();
            if (decisions.some(c=>c.validation==="recheck" || (c.action!=="keep" && ["description","category","aliases","abbreviations"].includes(c.field)))) {
                state.get(card).result.stale=true;
            }
            paint(card);
            const confirmation=document.createElement("strong");
            confirmation.textContent="Selected changes added. Apply Changes, then save the row to publish."+
                (decisions.some(c=>c.validation==="recheck")?" Manual edits require revalidation.":"");
            report(card).prepend(confirmation);
        }
    }
    all.onclick=()=>review(refs.cards());
    dialog.addEventListener("toggle",e=>{
        if (!e.target.matches(".hc-verdicts > details")) return;
        const panel=e.target.closest(".hc-validation");
        const button=panel.querySelector("[data-toggle-evidence]");
        button.textContent=panel.querySelector(".hc-verdicts > details:not([open])")?"View Supporting Evidence":"Collapse Evidence";
    },true);
    dialog.addEventListener("click",e=>{
        const card=e.target.closest(".hc-source"), button=e.target.closest("button");
        if (!card || !button) return;
        if (button.matches("[data-metadata],[data-clear-selection]")) {
            const select=button.matches("[data-metadata]");
            for (const line of card.querySelectorAll("[data-change]")) {
                if (line.dataset.choice) choose(line,"keep",state.get(card).result.suggestions[Number(line.dataset.change)]);
                else line.querySelector("[data-select-change]").checked=select && line.hasAttribute("data-safe") &&
                    line.querySelector("[data-proposed]").value===line.querySelector("[data-proposed]").defaultValue;
            }
            selection(card);
            return;
        }
        if (state.get(card)?.busy || combined.running()) return;
        if (button.matches("[data-toggle-evidence]")) {
            const findings=[...card.querySelectorAll(".hc-verdicts > details")];
            const open=findings.some(el=>!el.open);
            findings.forEach(el=>el.open=open);
            if (open) findings[0]?.scrollIntoView({block:"nearest"});
        }
        if (button.matches("[data-fresh]")) review([card],false,true);
        if (button.matches("[data-opinion]")) {
            const model=combined.opinionModel();
            if (model) request(card,"opinion",{model,id:state.get(card).result.id});
        }
        if (button.matches("[data-enhancements]")) {
            const finding=report(card).querySelector('[data-edit-finding]:has([data-state=enhancement],[data-state=add])');
            if (finding) {
                finding.open=true;
                finding.querySelector("summary").focus({preventScroll:true});
                finding.scrollIntoView({block:"center"});
            }
        }
        if (button.matches("[data-choose]")) {
            const line=button.closest("[data-change]");
            choose(line,button.dataset.choose,state.get(card).result.suggestions[Number(line.dataset.change)]);
            selection(card);
        }
        if (button.matches("[data-review-one]")) review([card]);
        if (button.matches("[data-retry-content]")) review([card],true);
        if (button.matches("[data-dismiss],[data-accept]")) decide(card,button.matches("[data-accept]"));
    });
    dialog.addEventListener("keydown",e=>{
        if (e.key==="Enter" && e.target.matches("input[data-proposed]")) e.preventDefault();
    });
    dialog.addEventListener("input",e=>{
        if (e.target.matches("[data-proposed]")) selection(e.target.closest(".hc-source"));
    });
    dialog.addEventListener("change",e=>{
        if (e.target.matches("[data-select-change]")) {
            selection(e.target.closest(".hc-source"));
        }
    });
    return {refresh:update,load() {
        combined.reset();
        for (const card of refs.cards()) {
            if (current().id && refs.read(card).url && !dialog.querySelector("[role=alert]").textContent) request(card,"details");
        }
    }};
}
