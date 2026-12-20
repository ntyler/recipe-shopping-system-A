// External lookup is always explicit. Keep completed results for the lifetime of this review only.
function createConditionResearch({page,find,error,valid,request,run,show,admin,merge}) {
    const esc=escapeHtml, attr=escapeAttribute, checked=new Map(), proposed=new Set();
    let message="";
    const done=r=>checked.has(r.id) && !checked.get(r.id).failures.length;
    const report=()=>message;
    const support={direct:"Direct instruction · AI suggestion, unverified",limited:"Limited evidence · No link",
        safety:"General safety information · No link",conflict:"Conflicting evidence · Review individually"};
    function card(r) {
        const result=checked.get(r.id);
        if (!result) return "";
        return `<div class="ci-research"><strong>${result.sent?"Reviewed by AI":"Research"} · ${result.passages} passages</strong>
            ${result.failures.map(text=>`<p class="al-conflict">${esc(text)}</p>`).join("")}
            ${result.reports.map(({condition,term,ref,support:key,proposal},i)=>`<details data-al-detail="research-${r.id}-${i}">
                <summary>${esc(term)}${condition?" · "+esc(condition):""} · ${support[key]}</summary>
                <a href="${attr(ref.url)}" target="_blank" rel="noopener noreferrer">${esc(ref.title || ref.url)} ↗</a>
                <blockquote>${esc(ref.passage)} · ${esc(ref.text)}</blockquote>
                ${proposal && admin?proposed.has(proposal)?"Sent to your admin review queue":
                    `<button type="button" data-al="refer" data-index="${i}">Send this passage to my admin review queue</button>`:""}
            </details>`).join("") || (result.failures.length?"":result.sent?"<p>No supported condition identified.</p>":"<p>No matching passage found. No AI request sent.</p>")}</div>`;
    }
    async function refer(button) {
        const row=checked.get(button.closest("[data-al-id]").dataset.alId);
        const token=row.reports[button.dataset.index].proposal;
        if (!admin || !token || !valid()) return;
        button.disabled=true;
        try {
            const response=await fetch("/api/master-data/health-conditions/research",{method:"POST",
                headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"propose",token})});
            if (!response.ok) throw new Error();
            proposed.add(token);
            button.textContent="Sent to your admin review queue";
        } catch {
            button.disabled=false;
            button.textContent="Couldn’t submit. Retry";
        }
    }
    function preview(items) {
        if (!valid()) return error("Rules or evidence changed. Reopen the review.");
        if (!items.length) {message="No unresolved terms eligible for external research.";return show();}
        const batch=items.slice(0,20);
        run("Preparing a cost and sharing preview. No terms have been shared.",async active=>{
            const quote=await request("preview",batch.map(r=>r.row),{},"condition-research");
            if (!active()) return;
            const {plans,skipped,price}=quote;
            if (!plans.length) {
                message="No eligible food terms. No external searches or AI calls made.";
                return show();
            }
            const cost=price==null?"Pricing unavailable. Calls may incur charges.":"Estimated up to $"+price.toFixed(5);
            page("Additional AI research",`<div class="al-panel"><strong>${esc(quote.model)} · Up to ${plans.length} AI calls · ${esc(cost)}</strong>
                <p>Up to ${quote.budget} input and ${quote.output} output tokens. ${skipped} rules skipped · ${items.length-batch.length} left for another batch.</p>
                <section><strong>Review the terms before sharing</strong>
                ${plans.map(p=>`<p>${esc(p.terms.join(", "))} · ${esc(p.type)}${p.omitted?" · "+p.omitted+" terms excluded":""}</p>`).join("")}</section>
                <p>PubMed receives the listed terms. OpenAI receives terms, rule types and matching public passages only when sources are found.
                Profiles, notes and your condition list stay private. This search includes additives without a library match.</p>
                <p>Research can miss evidence. AI findings are unverified. Only you can confirm a link.
                Closing stops future requests. A call in progress may still be billed.</p>
                <label class="hc-check"><input type="checkbox" data-ci-consent>I agree to the searches and AI charges shown above for this batch.</label></div>`,
                "Start Research",()=>{
                    if (!valid()) return error("Rules or evidence changed. Reopen the review.");
                    if (!find("[data-ci-consent]").checked) return error("Confirm sharing first.");
                    run("Starting research…",async current=>{
                        let completed=0,sent=0,failed=0;
                        const progress=()=>{message=`${completed} of ${plans.length} researched · ${sent} confirmed AI calls · ${skipped} excluded · ${failed} partial or failed`;};
                        for (const plan of plans) {
                            if (!current() || !valid()) break;
                            find("[data-ci-progress]").textContent="Researching "+(completed+1)+" of "+plans.length+" · "+plan.terms.join(", ");
                            find("progress").max=plans.length;
                            find("progress").value=completed;
                            find("[data-hc=back]").textContent="Stop and review";
                            let result;
                            try {
                                const row=batch.find(r=>r.id===plan.id).row;
                                result=await request("review",[row],{confirmed:true,token:plan.token},"condition-research");
                            } catch(e) {
                                result={id:plan.id,passages:0,reports:[],matches:[],failures:[e.message]};
                            }
                            if (!current()) return;
                            checked.set(plan.id,result);
                            merge({results:[result]});
                            completed++;
                            if (result.sent) sent++;
                            if (result.failures.length) failed++;
                            progress();
                        }
                        if (current()) {
                            if (failed) message+=" · Choose Additional AI research to retry incomplete items.";
                            show();
                        }
                    },()=>{message+=" · Stopped. A call in progress may still be billed.";show();});
                },show);
        },show);
    }
    function restore(r) {
        if (checked.has(r.id)) merge({results:[checked.get(r.id)]});
    }
    return {preview,done,report,card,refer,restore};
}
