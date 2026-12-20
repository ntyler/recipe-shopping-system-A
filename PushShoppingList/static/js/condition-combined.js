// All findings are resolved by the server. This panel never changes a condition or accepts metadata.
const combinedLabels={verified:"Verified",partial:"Partially verified",conflict:"Conflicting information",
    insufficient:"Additional evidence needed",technical:"Verification error",stale:"Review out of date",none:"Not reviewed"};
const conditionCheckLabels={relevance:"Condition relevance",name:"Condition name",description:"Description",category:"Category"};

function createCombinedReview(dialog,{refs,current,data,refresh,request,checks,update,dirty}) {
    const panel=dialog.querySelector("[data-combined]");
    const esc=escapeHtml, attr=escapeAttribute;
    const options=()=>({record:current(),revision:data.revision,draft_key:current().draftKey});
    const signature=()=>JSON.stringify(options());
    let serial=0, key="", timer, response, busy=false;
    const live=(id,expected)=>dialog.open && id===serial && expected===signature();
    const original=(url,label)=>`<a href="${attr(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`;
    const passages=items=>Object.entries(items).map(([pid,p])=>`<blockquote>
        <strong>${esc(pid)} · ${esc(p.section || "Article")}</strong><p>${esc(p.text)}</p></blockquote>`).join("");

    function claimRow(assessment,claim) {
        const reasons={allergy_named:"The article specifically describes this allergy.",
            allergy_listed:"The source identifies this food as an allergen.",
            allergy_definition:"This passage explains the immune response to food proteins.",
            allergy_crustaceans:"The FDA list specifies crustacean shellfish."};
        const links=[...claim.conflicts,...claim.support].map(link=>{
            const index=assessment.sources.findIndex(s=>s.reference_id===link.reference_id);
            const src=assessment.sources[index];
            const opposing=claim.conflicts.includes(link);
            const values=[...new Set(link.duration_evidence.map(d=>d.original))];
            return `<details class="hc-citation" data-source="${index+1}"><summary>${opposing?"Conflicts · ":""}Source ${index+1} · ${esc(src.publisher)} · ${esc(link.passage_ids.join(", "))}
                ${values.length?" · "+esc(values.join(", ")):""}</summary>
                ${link.verified_by==="backend"?"<p>Duration verified independently from the source text.</p>":""}
                ${reasons[link.verified_by]?"<p>"+esc(reasons[link.verified_by])+"</p>":""}
                ${original(src.destination,src.title)}
                ${passages(Object.fromEntries(link.passage_ids.map(pid=>[pid,src.passages[pid]])))}
            </details>`;
        }).join("");
        const state=claim.status;
        return `<div class="hc-combined-claim" data-claim-id="${attr(claim.claim_id)}"><strong data-state="${state}">${state==="supported"?"✓ Supported":
            state==="conflict"?"Conflicting":"Unconfirmed"}</strong>
            <span>${esc(claim.claim)}</span><div>${claim.needs_duration && assessment.overall==="partial"
                ?"The attached evidence doesn’t confirm how long this lasts.":
                (claim.support.some(link=>link.paired)?"<small>Based on the named allergen and the food allergy definition together.</small>":"")+links}</div></div>`;
    }

    function proposal(p) {
        return `<article class="hc-candidate" data-candidate="${p.id}">
            <strong>Suggested reference</strong>
            ${original(p.url,p.title)}
            <small>${esc(p.publisher)} · ${p.source_date?"Last reviewed "+esc(p.source_date):"Review date unavailable"}</small>
            <small>${esc(p.url)}</small>
            <div>Evidence for ${esc(p.resolves.map(c=>"“"+c.claim+"” ("+checks[c.field]+")").join(", "))}</div>
            ${(p.duration_evidence || []).map(d=>`<small>Duration verified independently. The article links
                “${esc(d.original)}” to “${esc(d.finding)}” (${esc(d.passage_ids.join(", "))}).</small>`).join("")}
            <details><summary>Review Suggested Reference</summary>${passages(p.passages)}</details>
            <div class="hc-actions"><button type="button" class="hc-ai" data-combined-action="add_candidate">Add to Draft &amp; Validate</button>
            <button type="button" data-combined-action="dismiss_candidate">Dismiss</button></div>
        </article>`;
    }

    function render({assessment:a,proposals,configured},message) {
        const state=a.overall, verified=state==="verified";
        const outOfDate=state==="stale" && !a.contributing;
        const failures=a.sources.flatMap((s,i)=>Object.keys(s.failed_checks || {}).map(field=>
            `Source ${i+1} · ${checks[field]} check incomplete`));
        const warnings={stale:"Revalidate to check the current draft. Earlier results are still in review history.",technical:"Use Revalidate with AI to retry incomplete checks.",
            conflict:"Compare the opposing passages before editing."};
        const missing=a.unresolved.filter(g=>!suggestionFor(g.field,g.claim_id));
        const needsEvidence=missing.length>0 && ["partial","insufficient"].includes(state);
        const needsDuration=missing.some(g=>a.checks[g.field].claims.some(c=>c.claim_id===g.claim_id && c.needs_duration));
        const canSearch=needsEvidence && a.sources.length<6 && !proposals.length;
        const details=Object.keys(checks).map(field=>[field,a.checks[field]]).sort(([,x],[,y])=>Number(x.status==="supported")-Number(y.status==="supported"))
            .map(([field,v])=>`<details data-combined-field="${attr(field)}" ${v.status!=="supported" && v.claims.length?"open":""}>
                <summary><span data-state="${v.status}">${({supported:"✓ Verified",conflict:"Conflicting",indirect:"Partial",
                    unknown:"Unconfirmed",not_applicable:"Not applicable"})[v.status]}</span>${esc(checks[field])}</summary>
                ${v.claims.map(c=>claimRow(a,c)).join("")}</details>`).join("");
        panel.innerHTML=`<div class="hc-summary"><strong>Combined assessment · ${dirty()?"Unsaved draft":"Saved record"}</strong>
            <strong data-combined-state="${state}" data-state="${state}">${verified?"✓ Fully Verified":combinedLabels[state]}</strong></div>
            ${state==="none"?"<p>Review the references below to check this condition.</p>":`
            ${verified?`<p class="hc-complete">${a.contributing===1?"One reference supports all required information.":"Together, the references support all required information."} No additional evidence is required.</p>`:""}
            ${outOfDate?"":`<div class="hc-coverage"><span>${a.supported} of ${a.total} core checks verified</span>
            <span>${a.claims_supported} of ${a.claims_total} claims supported</span>
            <span>${a.contributing} of ${a.sources.length} ${a.sources.length===1?"reference":"references"} contributing</span></div>`}
            ${needsEvidence?`<div class="hc-gap"><strong data-state="partial">Additional evidence needed</strong>
                <div>Unverified · ${[...new Set(missing.map(g=>esc(g.claim)))].join(", ")}</div>
                ${needsDuration?"Find a reference that specifies how long the finding persists.":
                    configured?"Search the publisher’s related articles for these details.":"Add a reference that states these details."}
                ${!dirty()?`<div class="hc-actions"><button type="button" class="hc-ai" data-review-gaps>✧ Review All with AI</button>
                    <small>Preview missing evidence across all active conditions</small></div>`:""}</div>`:""}
            ${failures.map(message=>`<small>${esc(message)}</small>`).join("")}
            ${warnings[state]?`<p>${warnings[state]}</p>`:""}
            ${a.sources.some(s=>s.excluded)?"<p>Some evidence was excluded because its scope or citation could not be confirmed.</p>":""}
            ${a.sources.some(s=>s.truncated)?"<p>Review the full text of truncated references.</p>":""}
            ${a.sources.some(s=>s.needs_recheck)?"<small>Earlier review rules were used. Revalidate with AI to apply the updated checks.</small>":""}
            ${a.sources.some(s=>s.state==="none")?"<p>Unreviewed sources are excluded.</p>":""}
            ${outOfDate?"":`<div class="hc-combined-fields">${details}</div>`}
            ${proposals.length?`<div class="hc-found"><strong>Supporting reference available</strong>
                <div>Review the suggested evidence below. It counts only after you add the reference to this draft.</div></div>`:""}
            ${proposals.map(proposal).join("")}
            <div class="hc-actions">
            ${canSearch && configured?'<button type="button" class="hc-ai" data-combined-action="discover">Find Supporting References</button>':""}
            ${needsEvidence && a.sources.length<6?'<button type="button" data-combined-action="add">Add Reference</button>':""}
            <button type="button" data-combined-action="revalidate">Revalidate with AI</button></div>
            ${canSearch && !configured?'<small>Reference search is not configured. Use Add Reference to enter a trusted link.</small>':""}`}
            <p role="status">${esc(message || "")}</p>`;
        update();
    }

    async function load(message="") {
        clearTimeout(timer);
        const id=++serial, expected=key=signature();
        response=null;
        panel.hidden=!!dialog.querySelector("[role=alert]").textContent;
        if (panel.hidden) return;
        try {
            const result=await healthReviewRequest("combined",options());
            if (!live(id,expected)) return;
            response=result;
            render(result,message);
        } catch(error) {
            if (live(id,expected)) {
                panel.textContent=error.message;
                update();
            }
        }
    }

    function sync(running) {
        if (!dialog.open) return;
        if (key!==signature()) {
            ++serial;
            busy=false;
            response=null;
            key=signature();
            panel.hidden=true;
            panel.replaceChildren();
            clearTimeout(timer);
            timer=setTimeout(()=>{if (dialog.open) load();},300);
        }
        for (const button of panel.querySelectorAll("button")) button.disabled=running || busy;
    }

    // Streamed article results and the combined assessment can arrive in either order.
    function coverage(result) {
        if (panel.hidden || !response || !result || result.stale) return;
        return response.assessment.sources.find(s=>s.review_id===result.id && s.source_hash===result.source_hash &&
            s.url===result.source_url && s.destination===result.destination)?.coverage;
    }

    function suggestionFor(field,id) {
        return response.proposals.find(p=>p.resolves.some(g=>g.field===field && g.claim_id===id));
    }

    function gapActions(field,id,text,numbers) {
        if (!response || !id) return "";
        const button=(label,target)=>`<button type="button" data-gap-link="${attr(text)}" data-target-claim="${attr(id)}" ${target}>${label}</button>`;
        if (numbers?.length) return numbers.map(n=>button(`View Source ${n} ↗`,`data-target-source="${n}"`)).join("");
        const unresolved=response.assessment.unresolved.some(g=>g.field===field && g.claim_id===id && g.claim===text);
        if (!unresolved) return "";
        const p=suggestionFor(field,id);
        if (p) return button("Review Suggested Reference",`data-target-candidate="${p.id}"`);
        return panel.querySelector('[data-combined-action="discover"]')?button("Find supporting references","data-find"):"";
    }

    dialog.addEventListener("click",event=>{
        const link=event.target.closest("[data-gap-link]");
        if (!link || !response || busy || panel.hidden || key!==signature()) return;
        if (link.hasAttribute("data-find")) return panel.querySelector('[data-combined-action="discover"]')?.click();
        const {targetClaim,targetSource,targetCandidate}=link.dataset;
        const field=link.closest("[data-finding]").dataset.finding;
        const group=panel.querySelector(`[data-combined-field="${field}"]`);
        const details=targetCandidate?panel.querySelector(`[data-candidate="${targetCandidate}"] details`):
            group?.querySelector(`[data-claim-id="${CSS.escape(targetClaim)}"] .hc-citation[data-source="${targetSource}"]`);
        if (!details) return;
        if (targetSource) group.open=true;
        details.open=true;
        details.querySelector("summary").focus({preventScroll:true});
        (details.closest("[data-candidate]") || details).scrollIntoView({block:"nearest"});
    });

    // Consent covers just this editor action. Never search on load or start a recursive search.
    async function authorize(count, revalidate=false) {
        if (!response) await load();
        if (!response || key!==signature()) return false;
        const {automatic,budget}=response;
        const extra=automatic?Math.min(budget.searches,6-response.assessment.sources.length):0;
        if (!extra && !budget.secondary && !revalidate) return {};
        const estimate=budget.estimated_with_retry, total=(count+extra)*budget.attempts;
        const pricing=estimate==null?"Pricing unavailable.":`Estimated $${(estimate*(count+extra)).toFixed(4)} with all attempts.`;
        const purpose=revalidate?"Recheck attached references and reuse current results?":"Review the selected references?";
        const discovery=extra?`\nSearch for missing evidence and review up to ${extra} additional articles. You choose which to add.`:"";
        const models=budget.model+(budget.secondary?` · Second attempt with ${budget.secondary}`:"");
        if (!window.confirm(`${purpose}${discovery}\n${models} · Up to ${total} AI calls.\n${pricing}`)) return false;
        return {search:extra>0, budget:JSON.stringify(budget), draft:signature()};
    }

    async function finishReview(approval) {
        if (!approval?.search || !dialog.open || approval.draft!==signature()) return;
        await load();
        if (!response?.automatic || approval.budget!==JSON.stringify(response.budget) ||
            approval.draft!==signature() || !dialog.open || response.proposals.length) return;
        await act(panel.querySelector('[data-combined-action="discover"]'),true);
    }

    panel.addEventListener("click",e=>act(e.target.closest("[data-combined-action]")));
    async function act(button,preapproved=false) {
        if (!button || busy || !response || button.disabled || key!==signature()) return;
        const action=button.dataset.combinedAction;
        if (action==="add") return dialog.querySelector("[data-add-ref]").click();
        const preview=response.previews[action];
        let approval;
        if (action==="revalidate") {
            approval=await authorize(preview.max_sources,true);
            if (!approval) return;
        } else if (preview && !preapproved) {
            const pricing=preview.estimated_with_retry==null?"Pricing unavailable.":`Estimated $${preview.estimated_with_retry.toFixed(4)} with all attempts.`;
            const models=preview.model+(preview.secondary?" · Second attempt with "+preview.secondary:"");
            if (!window.confirm(`Search approved articles? You choose which to add.\n${models} · Up to ${preview.max_sources} sources and ${preview.max_calls} AI calls.\n${pricing}`)) return;
        }
        const id=++serial, expected=key;
        busy=true;
        update();
        const notice=panel.querySelector('[role="status"]');
        notice.textContent=action==="discover"?"Searching and checking approved articles…":"Checking references…";
        try {
            const result=await healthReviewRequest(action,{...options(),token:preview?.token,
                id:Number(button.closest("[data-candidate]")?.dataset.candidate)});
            if (!live(id,expected)) return;
            busy=false;
            if (result.added) {
                const card=refs.append(result.url);
                refresh();
                request(card,"details");
                await load("Reference added to this draft. Review its metadata below, then apply and save the row.");
            } else {
                if (action==="revalidate") for (const card of refs.cards()) request(card,"details");
                const message=action==="revalidate"?`${result.reused} reused · ${result.attempts} AI calls · ${result.failures} failed.`:
                    action==="discover"?"":"Suggestion dismissed.";
                await load(message);
                if (approval?.search && !result.failures) await finishReview(approval);
                if (action==="discover" && response && dialog.open && key===expected) {
                    const status=panel.querySelector('[role="status"]');
                    if (result.failures) {
                        const failed=result.failed_checks?.map(key=>checks[key]).join(", ");
                        status.textContent=failed?`Reference found, but validation could not be completed for ${failed}. Retry validation.`:
                            "Some sources could not be checked. Retry the search.";
                    } else if (!response.proposals.length) {
                        status.textContent=result.conflict?"A reference contains conflicting information. Review the source before making changes.":
                            result.inconclusive?"A relevant reference was found, but the remaining evidence could not be verified automatically.":
                            "No matching evidence was found in the articles checked. Add a more specific reference.";
                    }
                    if (status.textContent) status.dataset.searchNotice="";
                    if (response.proposals.length) panel.querySelector("[data-candidate]").scrollIntoView({block:"nearest"});
                }
            }
        } catch(error) {
            if (live(id,expected)) notice.textContent=error.message;
        } finally {
            if (id===serial) busy=false;
            if (dialog.open) update();
        }
    }
    function opinionModel() {
        const budget=response?.budget;
        if (!budget || key!==signature()) return;
        const model=budget.secondary || budget.model;
        if (window.confirm(`Request an independent assessment of disputed fields? One AI call with ${model}.`)) return model;
    }
    return {load,sync,coverage,gapActions,authorize,finishReview,opinionModel,running:()=>busy,reset(){
        ++serial;
        busy=false;
        response=null;
        panel.replaceChildren();
        panel.hidden=false;
        load();
    }};
}
