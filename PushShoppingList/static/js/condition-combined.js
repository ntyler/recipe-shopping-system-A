// All findings are resolved by the server. This panel never changes a condition or accepts metadata.
const combinedLabels={verified:"Verified",partial:"Partially verified",conflict:"Conflicting information",
    insufficient:"Insufficient evidence",technical:"Check incomplete",stale:"Review out of date",none:"Not reviewed"};

function createCombinedReview(dialog,{refs,current,data,refresh,request,checks,update}) {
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
        const links=[...claim.conflicts,...claim.support].map(link=>{
            const index=assessment.sources.findIndex(s=>s.reference_id===link.reference_id);
            const src=assessment.sources[index];
            const opposing=claim.conflicts.includes(link);
            const values=[...new Set(link.duration_evidence.map(d=>d.original))];
            return `<details class="hc-citation"><summary>${opposing?"Conflicts · ":""}Source ${index+1} · ${esc(src.publisher)} · ${esc(link.passage_ids.join(", "))}
                ${values.length?" · "+esc(values.join(", ")):""}</summary>
                ${link.verified_by==="backend"?"<p>Duration verified independently from the source text.</p>":""}
                ${original(src.destination,src.title)}
                ${passages(Object.fromEntries(link.passage_ids.map(pid=>[pid,src.passages[pid]])))}
            </details>`;
        }).join("");
        const state=claim.status;
        return `<div class="hc-combined-claim" data-claim-id="${attr(claim.claim_id)}"><strong data-state="${state}">${state==="supported"?"✓ Supported":
            state==="conflict"?"Conflicting":"Unconfirmed"}</strong>
            <span>${esc(claim.claim)}</span><div>${claim.needs_duration && assessment.overall==="partial"
                ?"The attached evidence doesn’t confirm how long this lasts.":links}</div></div>`;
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
            <details><summary>View supporting passages</summary>${passages(p.passages)}</details>
            <div class="hc-actions"><button type="button" class="hc-ai" data-combined-action="add_candidate">Add to Draft &amp; Validate</button>
            <button type="button" data-combined-action="dismiss_candidate">Dismiss</button></div>
        </article>`;
    }

    function render({assessment:a,proposals,configured},message) {
        const state=a.overall, gaps=a.unresolved.length;
        const outOfDate=state==="stale" && !a.contributing;
        const failures=a.sources.flatMap((s,i)=>Object.keys(s.failed_checks || {}).map(field=>
            `Source ${i+1} · ${checks[field]} check incomplete`));
        const warnings={stale:"Revalidate to check the current draft. Earlier results are still in review history.",technical:"Use Revalidate with AI to retry incomplete checks.",
            conflict:"Compare the opposing passages before editing.",insufficient:"More specific evidence is needed."};
        const canSearch=gaps && ["partial","insufficient"].includes(state) && a.sources.length<6 && !proposals.length;
        const details=Object.keys(checks).map(field=>[field,a.checks[field]]).sort(([,x],[,y])=>Number(x.status==="supported")-Number(y.status==="supported"))
            .map(([field,v])=>`<details data-combined-field="${attr(field)}" ${v.status!=="supported" && v.claims.length?"open":""}>
                <summary><span data-state="${v.status}">${({supported:"✓ Verified",conflict:"Conflicting",indirect:"Partial",
                    unknown:"Unconfirmed",not_applicable:"Not applicable"})[v.status]}</span>${esc(checks[field])}</summary>
                ${v.claims.map(c=>claimRow(a,c)).join("")}</details>`).join("");
        panel.innerHTML=`<div class="hc-summary"><strong>Combined assessment</strong>
            <strong data-combined-state="${state}" data-state="${state}">${combinedLabels[state]}</strong></div>
            ${state==="none"?"<p>Review the references below to check this condition.</p>":`
            ${outOfDate?"":`<div class="hc-coverage"><span>${a.supported} of ${a.total} core checks</span>
            <span>${a.claims_supported} of ${a.claims_total} claims supported</span>
            <span>${a.contributing} of ${a.sources.length} sources contributed</span></div>`}
            ${state==="verified" && a.contributing>1?"<p>Together these sources support every claim. Each reference below shows only what that article confirms.</p>":""}
            ${failures.map(message=>`<small>${esc(message)}</small>`).join("")}
            ${warnings[state]?`<p>${warnings[state]}</p>`:""}
            ${a.sources.some(s=>s.excluded)?"<p>Some evidence was excluded because its scope or citation could not be confirmed.</p>":""}
            ${a.sources.some(s=>s.truncated)?"<p>Review the full text of truncated references.</p>":""}
            ${a.sources.some(s=>s.state==="none")?"<p>Unreviewed sources are excluded.</p>":""}
            ${outOfDate?"":`<div class="hc-combined-fields">${details}</div>`}
            ${proposals.length?`<p class="hc-found">Supporting evidence found for ${gaps===1?"the remaining claim":"unconfirmed claims"}. Review the suggested reference before adding it.</p>`:""}
            ${proposals.map(proposal).join("")}
            <div class="hc-actions">
            ${canSearch && configured?'<button type="button" class="hc-ai" data-combined-action="discover">Find Supporting References</button>':""}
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
            key=signature();
            panel.hidden=true;
            clearTimeout(timer);
            timer=setTimeout(()=>{if (dialog.open) load();},300);
        }
        for (const button of panel.querySelectorAll("button")) button.disabled=running || busy;
        for (const link of dialog.querySelectorAll("[data-gap-link]")) {
            const target=panel.hidden || running || busy ? null : gapTarget(link);
            link.hidden=!target;
            if (target && link.textContent!==target.label) link.textContent=target.label;
        }
        for (const next of dialog.querySelectorAll("[data-next-step]")) {
            const gaps=next.parentElement.querySelectorAll("[data-gap-link]");
            next.hidden=gaps.length>0 && [...gaps].every(link=>!link.hidden);
        }
    }

    // A gap in one article can already be covered by a different reference in the draft.
    function gapTarget(link) {
        const field=link.closest("[data-finding]").dataset.finding;
        const a=response?.assessment;
        const claim=a?.checks[field]?.claims.find(c=>c.claim===link.dataset.gapLink);
        if (!claim || a.overall==="stale") return null;
        if (claim.status==="supported") {
            const index=a.sources.findIndex(s=>s.reference_id===claim.support[0].reference_id);
            const group=panel.querySelector(`[data-combined-field="${field}"]`);
            const details=group.querySelector(`[data-claim-id="${claim.claim_id}"] .hc-citation`);
            return {label:`Supported by source ${index+1}`,group,details};
        }
        const suggestion=response.proposals.find(p=>p.resolves.some(g=>g.field===field && g.claim_id===claim.claim_id));
        if (suggestion) return {label:"View suggested reference",
            details:panel.querySelector(`[data-candidate="${suggestion.id}"] details`)};
        const search=panel.querySelector('[data-combined-action="discover"]');
        if (claim.status==="unknown" && search) return {label:"Find supporting references",search};
        return null;
    }

    dialog.addEventListener("click",event=>{
        const link=event.target.closest("[data-gap-link]");
        if (!link || link.hidden || busy || panel.hidden || key!==signature()) return;
        const target=gapTarget(link);
        if (target?.search) {
            target.search.scrollIntoView({block:"center"});
            target.search.click();
        } else if (target?.details) {
            if (target.group) target.group.open=true;
            target.details.open=true;
            target.details.querySelector("summary").focus({preventScroll:true});
            (target.details.closest("[data-candidate]") || target.details).scrollIntoView({block:"center"});
        }
    });

    panel.addEventListener("click",async e=>{
        const button=e.target.closest("[data-combined-action]");
        if (!button || busy || !response || button.disabled || key!==signature()) return;
        const action=button.dataset.combinedAction;
        const preview=response.previews[action];
        if (preview) {
            const pricing=preview.cost==null?"Pricing unavailable.":`Estimated first pass $${preview.cost.toFixed(4)}. Retries may cost more.`;
            const purpose=action==="discover"?"Search approved sources and review candidates? Nothing will be added automatically.":
                "Recheck attached sources? Reviews that need the updated validator will run again. Other current reviews will be reused.";
            if (!window.confirm(`${purpose}\n${preview.model} · Up to ${preview.max_sources} sources and ${preview.max_calls} AI calls.\n${pricing}`)) return;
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
                if (action==="discover" && response && dialog.open && key===expected) {
                    const status=panel.querySelector('[role="status"]');
                    if (result.failures) {
                        const failed=result.failed_checks?.map(key=>checks[key]).join(", ");
                        status.textContent=failed?`Reference found, but validation could not be completed for ${failed}. Retry validation.`:
                            "Some sources could not be checked. Retry the search.";
                    } else if (!response.proposals.length) {
                        status.textContent=result.conflict?"A reference contains conflicting information. Review the source before making changes.":
                            result.inconclusive?"A relevant reference was found, but the remaining evidence could not be verified automatically.":
                            "No additional supporting evidence was found in the configured sources.";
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
    });
    return {load,sync,running:()=>busy,reset(){
        ++serial;
        busy=false;
        response=null;
        panel.replaceChildren();
        panel.hidden=false;
        load();
    }};
}
