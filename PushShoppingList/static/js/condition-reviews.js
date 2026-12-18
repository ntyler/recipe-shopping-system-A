async function healthReviewRequest(action, options={}) {
    const response=await fetch("/api/master-data/health-conditions/reviews",{
        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,...options})
    });
    const body=await response.json().catch(()=>({error:"Unable to load the review. Check your access and retry."}));
    if (!response.ok || body.error) throw new Error(body.error || "Review unavailable. Please retry.");
    return body;
}

function createConditionReviews(dialog,{refs,data,current,refresh,redrawTags}) {
    const esc=escapeHtml, attr=escapeAttribute;
    const all=dialog.querySelector("[data-review-all]");
    const fieldNames={title:"Reference title",publisher:"Publisher",source_date:"Source last reviewed",
        notes:"Administrative notes",dietary:"Educational dietary considerations",description:"Educational description",
        aliases:"Alias",abbreviations:"Abbreviation",category:"Category"};
    const checks={relevance:"Condition relevance",name:"Condition name",description:"Description",category:"Category"};
    const verdicts={supported:"Supported",unknown:"Insufficient evidence",conflict:"Conflicting information"};
    const limits={title:160,publisher:100,source_date:10,notes:400,dietary:400,description:240,aliases:80,abbreviations:80,category:60};
    const state=new WeakMap();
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
        let busy=false;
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
            card.querySelector("[data-review-one]").disabled=running || !refs.read(card).url;
        }
        all.disabled=busy || !refs.cards().length;
    }
    function history(entries) {
        if (!entries?.length) return "";
        return `<details class="hc-history"><summary>Review history (${entries.length})</summary>
        ${entries.map(entry=>`<details><summary>${esc(time(entry.at))} · ${esc(entry.mode)} · ${esc(entry.status)}</summary>
            <small>${esc(entry.model || "Source check")} · v${esc(entry.version)}</small>
            ${entry.error?esc(entry.error):""}
            ${Object.entries(entry.checks || {}).map(([k,v])=>`<div>${checks[k]} · ${verdicts[v.status]} ${esc(v.evidence)}</div>`).join("")}
            ${(entry.suggestions || []).map((s,i)=>`<div><b>${fieldNames[s.field]}</b> · ${esc(s.value)}
                ${entry.decision?(entry.decision.accepted.includes(i)?" · Accepted for draft":" · Rejected"):""}</div>`).join("")}
        </details>`).join("")}</details>`;
    }
    function comparison(card,changes) {
        const fields=changes.map((item,i)=>{
            const value=currentValue(card,item.field);
            const text=Array.isArray(value)?value.join(", "):value;
            return `<div data-change="${i}">
                <label class="hc-check"><input type="checkbox" data-select-change>${fieldNames[item.field]}</label>
                <span data-before>${esc(text || "Blank")}</span>
                <textarea rows="2" data-proposed maxlength="${limits[item.field]}" aria-label="Suggested ${attr(fieldNames[item.field])}">${esc(item.value)}</textarea>
                <small>${esc(item.evidence)}</small>
            </div>`;
        }).join("");
        return `<div data-comparison hidden>
            <button type="button" data-metadata>Select metadata</button>
            <div class="hc-compare-head"><b>Field</b><b>Current value</b><b>Suggested value</b></div>
            ${fields}
            <small>Evidence appears below each change. Unchecked suggestions will be rejected when you apply.</small>
            <button type="button" class="hc-primary" data-accept disabled>Apply Selected</button>
        </div>`;
    }
    function paint(card) {
        const item=state.get(card), {result,last_ai}=item;
        card.querySelector("[data-ai-date]").textContent=last_ai?"AI reviewed "+time(last_ai):"No AI review";
        let html="";
        if (result?.stale || item.stale) {
            html="Draft changed. Review again to compare the new values.";
        } else if (result?.error) {
            html=`<strong class="hc-issue">${result.accessible?"Source accessible · ":""}${esc(result.error)}</strong>`;
        } else if (result?.checks) {
            const count=result.suggestions.length;
            html=`<div class="hc-summary"><strong>AI reference review</strong>
                <span class="hc-review-label" data-state="${attr(result.status)}">${result.status==="ai"?"✓ Reviewed by AI":"Needs review"}</span></div>
                <small>✓ Accessible · Approved domain · <a target="_blank" rel="noopener noreferrer" href="${attr(result.destination)}">${esc(new URL(result.destination).hostname)} ↗</a></small>
                ${result.changed?"<strong>Source content changed since the previous review.</strong>":""}
                ${result.truncated?"<small>Only the first part of this article was analyzed.</small>":""}
                <div class="hc-verdicts">${Object.entries(checks).map(([k,label])=>{
                    const {status,evidence}=result.checks[k];
                    return `<details><summary>${label} <span data-state="${status}">${verdicts[status]}</span></summary>
                        ${esc(evidence || "No supporting excerpt found.")}</details>`;
                }).join("")}</div>
                <small>Source last reviewed · ${esc(result.source_date || "Unknown")} · Check the evidence before approving edits.</small>
                ${result.decision?`<small>${result.decision.accepted.length} accepted for draft · ${result.decision.rejected.length} rejected</small>`:
                    count?`<div class="hc-actions"><button type="button" data-view aria-expanded="false">View Changes (${count})</button>
                    <button type="button" data-dismiss>Dismiss</button></div>${comparison(card,result.suggestions)}`:"No changes suggested."}`;
        }
        report(card).innerHTML=html+history(item.history);
    }
    async function request(card,action,extra={}) {
        const item={busy:true,key:signature(card)};
        state.set(card,item);
        if (action==="review") {
            refs.expand(card,true);
            report(card).textContent="Checking the source and comparing evidence…";
        }
        update();
        try {
            const response=await healthReviewRequest(action,{...options(card),...extra});
            if (!valid(card) || item.key!==signature(card) || state.get(card)!==item || item.stale) return;
            Object.assign(item,response);
            paint(card);
            return true;
        } catch(error) {
            if (valid(card) && !item.stale) report(card).textContent=error.message;
        } finally {
            item.busy=false;
            if (valid(card)) update();
        }
    }
    async function review(cards) {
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
        for (const [i,card] of cards.entries()) {
            if (!valid(card) || signature(card)!==keys[i] || state.get(card)?.busy) break;
            await request(card,"review");
        }
    }
    async function decide(card,accept) {
        const item=state.get(card);
        if (!item || item.busy || item.key!==signature(card) || item.stale) return;
        const accepted=[], edits=[];
        for (const line of card.querySelectorAll("[data-change]")) {
            if (!accept || !line.querySelector("[data-select-change]").checked) continue;
            const index=Number(line.dataset.change), input=line.querySelector("[data-proposed]");
            if (!input.value.trim()) return input.focus();
            accepted.push(index);
            edits.push([item.result.suggestions[index].field,input.value.trim()]);
        }
        if (accept && !accepted.length) return;
        if (!await request(card,"decision",{accepted,id:item.result.id})) return;
        const changesCondition=edits.some(([name])=>["aliases","abbreviations","description","category"].includes(name));
        for (const [field,text] of edits) {
            if (["aliases","abbreviations"].includes(field)) {
                current()[field].push(text);
                redrawTags(field);
            } else {
                const panel=["category","description"].includes(field)?dialog:card;
                panel.querySelector(`[name="${field}"]`).value=text;
                if (["notes","dietary"].includes(field)) card.querySelector("[data-"+field+"]").open=true;
            }
        }
        if (accept) {
            if (!changesCondition) state.get(card).key=signature(card);
            refresh();
            report(card).textContent="Selected changes added. Apply Changes, then save the row to publish.";
        }
    }
    all.onclick=()=>review(refs.cards());
    dialog.addEventListener("click",e=>{
        const card=e.target.closest(".hc-source"), button=e.target.closest("button");
        if (!card || !button || state.get(card)?.busy) return;
        if (button.matches("[data-review-one]")) review([card]);
        if (button.matches("[data-view]")) {
            const panel=card.querySelector("[data-comparison]");
            panel.hidden=!panel.hidden;
            button.setAttribute("aria-expanded",String(!panel.hidden));
            if (!panel.hidden) panel.scrollIntoView({block:"nearest"});
        }
        if (button.matches("[data-metadata]")) {
            for (const line of card.querySelectorAll("[data-change]")) {
                const field=state.get(card).result.suggestions[line.dataset.change].field;
                if (["title","publisher","source_date"].includes(field)) line.querySelector("input").checked=true;
            }
            card.querySelector("[data-accept]").disabled=!card.querySelector("[data-select-change]:checked");
        }
        if (button.matches("[data-dismiss],[data-accept]")) decide(card,button.matches("[data-accept]"));
    });
    dialog.addEventListener("change",e=>{
        if (e.target.matches("[data-select-change]")) {
            const panel=e.target.closest("[data-comparison]");
            panel.querySelector("[data-accept]").disabled=!panel.querySelector(":checked");
        }
    });
    return {refresh:update,load() {
        for (const card of refs.cards()) {
            if (current().id && refs.read(card).url && !dialog.querySelector("[role=alert]").textContent) request(card,"details");
        }
    }};
}
