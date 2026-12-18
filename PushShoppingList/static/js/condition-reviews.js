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
    const metadataFields=["title","publisher","source_date"];
    const contentLabels={supported:"Supported",failed:"Validation failed",unavailable:"AI unavailable",
        conflict:"Conflicting information",insufficient:"Insufficient evidence",attention:"Needs review",
        pending:"Checking…",skipped:"Not requested"};
    const statusLabels={partial:"Partially reviewed",ai:"Reviewed by AI",metadata:"Metadata only",pending:"Review in progress",
        attention:"Needs review",unavailable:"Unavailable",blocked:"Blocked",broken:"Broken link",duplicate:"Duplicate source"};
    const label=field=>checks[field] || fieldNames[field] || ({article_title:"Reference title",suggestions:"Suggestions",
        content:"Content",url:"Source",suggested_category:"Suggested category"}[field] || field);
    function history(entries) {
        if (!entries?.length) return "";
        return `<details class="hc-history"><summary>Review history (${entries.length})</summary>
        ${entries.map(entry=>`<details><summary>${esc(time(entry.at))} · ${esc(entry.mode)} · ${esc(statusLabels[entry.status] || entry.status)}</summary>
            <small>${esc(entry.model || "Source check")} · v${esc(entry.version)}${entry.attempts!=null?` · ${entry.attempts} AI attempts`:""}</small>
            ${entry.error?esc(entry.error):""}
            ${(entry.diagnostics || []).map(d=>`<div>${esc(d.stage)} · Attempt ${d.attempt} · ${esc(label(d.field))} · ${esc(d.reason)}</div>`).join("")}
            ${Object.entries(entry.metadata || {}).map(([k,v])=>`<div>${fieldNames[k]} · ${esc(v.method || "Not found")} · ${esc(v.evidence || "")}</div>`).join("")}
            ${Object.entries(entry.checks || {}).map(([k,v])=>`<div>${checks[k]} · ${verdicts[v.status]} ${esc(v.evidence)}</div>`).join("")}
            ${(entry.suggestions || []).map((s,i)=>`<div><b>${fieldNames[s.field]}</b> · ${esc(s.value)}
                ${entry.decision?(entry.decision.accepted.includes(i)?" · Accepted for draft":" · Rejected"):""}</div>`).join("")}
        </details>`).join("")}</details>`;
    }
    function suggestion(card,item,i) {
        const {field,state:status}=item;
        const value=currentValue(card,field);
        const text=Array.isArray(value)?value.join(", "):value;
        const metadata=metadataFields.includes(field);
        const safe=metadata && !text && status==="proposed";
        const control=metadata?"input":"textarea";
        const input=`data-proposed maxlength="${limits[field]}" aria-label="Suggested ${attr(fieldNames[field])}"`;
        return `<div data-change="${i}" data-field-key="${field}" ${safe?"data-safe":""}>
            <label class="hc-check"><input type="checkbox" data-select-change ${safe?"checked":""}>${fieldNames[field]}</label>
            ${control==="input"?`<input ${input} value="${attr(item.value)}">`:`<textarea rows="2" ${input}>${esc(item.value)}</textarea>`}
            ${text?`<span data-before>${metadata?"Different from current value":"Current"} · ${esc(text)}</span>`:""}
            <small>${esc(item.method || "Article evidence")} · ${esc(item.evidence)}</small>
        </div>`;
    }
    function metadataPanel(card,result) {
        const changes=result.suggestions || [];
        const items=changes.map((s,i)=>metadataFields.includes(s.field)?suggestion(card,s,i):"").join("");
        if (!result.metadata && !items) return "";
        const summary={complete:"Complete",partial:"Partial",missing:"Missing",unable:"Unable to extract"};
        const unchanged=metadataFields.map(field=>{
            const item=result.metadata?.[field];
            if (item?.state==="verified") return `<small data-state="supported">✓ ${fieldNames[field]} verified · ${esc(item.value)}</small>`;
            if (item?.state==="missing") return `<small>${fieldNames[field]} · No verified value found</small>`;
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
        const changes=result.decision?[]:result.suggestions || [];
        const content=changes.map((s,i)=>metadataFields.includes(s.field)?"":suggestion(card,s,i)).filter(Boolean);
        const retry=["failed","unavailable"].includes(status);
        const checksHtml=Object.entries(result.checks || {}).map(([key,v])=>
            `<details><summary>${checks[key]} <span data-state="${v.status}">${verdicts[v.status]}</span></summary>
                ${esc(v.evidence || "No supporting excerpt found.")}</details>`).join("");
        const issues=Object.entries(result.problems || {}).map(([key,reason])=>
            `<div>${esc(label(key))} · ${esc(reason)}</div>`).join("");
        return `<div class="hc-validation">
            <div class="hc-summary"><strong>Content validation</strong>
                <span data-state="${retry?"partial":status}">${contentLabels[status]}</span></div>
            ${result.error?`<small>${esc(result.error)}</small>`:""}
            ${result.truncated?"<small>Only the first part of this article was analyzed.</small>":""}
            ${checksHtml || issues || content.length?`<details class="hc-verdicts"><summary>View evidence${content.length?` and ${content.length} suggested edit${content.length===1?"":"s"}`:""}</summary>
                ${issues}${checksHtml}${content.join("")}</details>`:""}
            ${retry?'<button type="button" data-retry-content>Retry Content Validation</button>':""}
        </div>`;
    }
    function selection(card) {
        const panel=report(card), accept=panel.querySelector("[data-accept]");
        if (!accept) return;
        const count=panel.querySelectorAll("[data-select-change]:checked").length;
        let message="";
        for (const line of panel.querySelectorAll("[data-change]")) {
            if (!line.querySelector("[data-select-change]").checked) continue;
            const input=line.querySelector("[data-proposed]");
            message=refs.proposalError(line.dataset.fieldKey,input.value.trim(),input.maxLength);
            if (message) break;
        }
        panel.querySelector("[data-proposal-error]").textContent=message;
        accept.disabled=!count || !!message || !!state.get(card)?.busy;
        panel.querySelector("[data-selection]").textContent=`${count} selected`;
    }
    function paint(card) {
        const item=state.get(card), {result,last_ai}=item;
        const panel=report(card);
        card.querySelector("[data-ai-date]").textContent=last_ai?"Last AI review "+time(last_ai):
            result?.status==="pending"?"Checking evidence…":"No completed AI review";
        let html="";
        if (result?.stale || item.stale) {
            html="Draft changed. Review again to compare the new values.";
        } else if (result && (!result.accessible || result.source_status==="duplicate")) {
            html=`<strong class="hc-issue">${esc(statusLabels[result.status] || "Source unavailable")} · ${esc(result.error || "Check this reference.")}</strong>`;
        } else if (result) {
            const pending=result.status==="pending";
            html=`<div class="hc-summary"><strong class="hc-review-label" data-state="${attr(result.status)}">${esc(statusLabels[result.status] || result.status)}</strong>
                <a target="_blank" rel="noopener noreferrer" href="${attr(result.destination)}">Source accessible ↗</a></div>
                ${result.changed?"<strong>Source content changed since the previous review.</strong>":""}
                ${result.retained?`<small>Includes pending ${esc(result.retained.stage)} suggestions from ${esc(time(result.retained.at))}.</small>`:""}
                <div data-comparison>${metadataPanel(card,result)}${contentPanel(card,result)}
                ${result.decision?`<small>${result.decision.accepted.length} accepted for draft · ${result.decision.rejected.length} rejected</small>`:
                   result.suggestions?.length?`<span data-proposal-error class="hc-issue"></span><div class="hc-actions">
                        <small data-selection></small>
                        <button type="button" data-dismiss ${pending?"disabled":""}>Dismiss</button>
                        <button type="button" class="hc-primary" data-accept disabled>Apply Selected</button></div>
                        <small>Only selected values go into your draft. Applying dismisses the rest.</small>`:""}
                </div>`;
        }
        // Keep the live inputs (including caret and unchecked choices) across the streamed update.
        const previous=panel.querySelector(".hc-metadata");
        const template=document.createElement("template");
        template.innerHTML=html+history(item.history);
        const next=template.content.querySelector(".hc-metadata");
        if (previous && next && item.pending && !result?.decision) {
            for (const line of previous.querySelectorAll("[data-field-key]")) {
                const target=next.querySelector(`[data-field-key="${line.dataset.fieldKey}"]`);
                if (!target || target.querySelector("[data-proposed]").defaultValue!==line.querySelector("[data-proposed]").defaultValue) continue;
                target.querySelector("[data-proposed]").value=line.querySelector("[data-proposed]").value;
                target.querySelector("[data-select-change]").checked=line.querySelector("[data-select-change]").checked;
            }
        }
        const focus=document.activeElement, key=focus?.closest("[data-field-key]")?.dataset.fieldKey;
        const restore=item.pending && key && panel.contains(focus);
        panel.replaceChildren(template.content);
        if (restore) {
            const input=panel.querySelector(`[data-field-key="${key}"] ${focus.matches("[data-proposed]")?"[data-proposed]":"[data-select-change]"}`);
            input?.focus({preventScroll:true});
            if (input && focus.selectionStart!=null) input.setSelectionRange(focus.selectionStart,focus.selectionEnd);
        }
        item.pending=result?.status==="pending";
        selection(card);
    }
    async function request(card,action,extra={}) {
        const item={busy:true,key:signature(card),pending:!!extra.retry_content};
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
            return true;
        } catch(error) {
            if (valid(card) && !item.stale) report(card).textContent=error.message;
        } finally {
            item.busy=false;
            if (valid(card)) { update(); selection(card); }
        }
    }
    async function review(cards,retry=false) {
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
            await request(card,"review",{retry_content:retry});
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
                const target=panel.querySelector(`[name="${field}"]`);
                target.value=text;
                target.classList.add("hc-applied");
                target.addEventListener("input",()=>target.classList.remove("hc-applied"),{once:true});
                if (["notes","dietary"].includes(field)) card.querySelector("[data-"+field+"]").open=true;
            }
        }
        if (accept) {
            if (!changesCondition) state.get(card).key=signature(card);
            refresh();
            const confirmation=document.createElement("strong");
            confirmation.textContent="Selected changes added. Apply Changes, then save the row to publish.";
            report(card).prepend(confirmation);
        }
    }
    all.onclick=()=>review(refs.cards());
    dialog.addEventListener("click",e=>{
        const card=e.target.closest(".hc-source"), button=e.target.closest("button");
        if (!card || !button) return;
        if (button.matches("[data-metadata],[data-clear-selection]")) {
            const select=button.matches("[data-metadata]");
            for (const line of card.querySelectorAll("[data-change]")) {
                line.querySelector("[data-select-change]").checked=select && line.hasAttribute("data-safe");
            }
            selection(card);
            return;
        }
        if (state.get(card)?.busy) return;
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
        for (const card of refs.cards()) {
            if (current().id && refs.read(card).url && !dialog.querySelector("[role=alert]").textContent) request(card,"details");
        }
    }};
}
