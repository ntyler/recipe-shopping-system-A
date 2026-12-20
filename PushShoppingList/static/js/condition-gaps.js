// Only published records contribute to the dashboard. Queue approval creates a draft.
function createGapQueue(page, data, filterLibrary, openRow, saveDrafts) {
    const find=s=>page.querySelector(s), dlg=find(".hc-queue"), esc=escapeHtml, attr=escapeAttribute;
    const button=find("[data-queue]"), list=find("[data-queue-items]"), message=find("[data-queue-message]");
    const approve=find("[data-approve]"), acceptAll=find("[data-accept-all]"), filter=find("[data-queue-filter]");
    const acceptDrafts=find("[data-accept-drafts]"), close=find("[data-close-queue]");
    const state=row=>data.combined?.[row.id] || "none";
    const choices=new Map();
    let result, version=0, pending=false;
    const labels={title:"Reference title",publisher:"Publisher",source_date:"Source review date",
        description:"Educational description",aliases:"Alias",abbreviations:"Abbreviation",category:"Category"};
    const types={title:"metadata",publisher:"metadata",source_date:"metadata",aliases:"names",abbreviations:"names"};
    const display=value=>esc((Array.isArray(value)?value.join(", "):value) || "Missing");
    function dashboard() {
        const rows=data.records.filter(r=>r.active), counts={verified:0,partial:0,insufficient:0,technical:0};
        for (const row of rows) counts[state(row)]=(counts[state(row)] || 0)+1;
        const pct=rows.length?Math.round(100*counts.verified/rows.length):0;
        find("[data-gap-coverage]").innerHTML=`<strong>${pct}% verified</strong> · ${rows.length} active
            <progress value="${pct}" max="100" aria-label="Verification coverage"></progress>`;
        const names={...combinedLabels,insufficient:"Insufficient evidence",technical:"Verification errors"};
        find("[data-gap-counts]").innerHTML=Object.entries(counts).map(([k,n])=>
            `<button type="button" data-gap-filter="${attr(k)}"><strong data-state="${attr(k)}">${n}</strong> ${esc(names[k])}</button>`).join("");
    }
    find("[data-gap-counts]").onclick=e=>{
        const target=e.target.closest("[data-gap-filter]");
        if(target) filterLibrary(target.dataset.gapFilter);
    };
    function evidence(passages) {
        return Object.keys(passages).length?`<details><summary>Review evidence</summary>${Object.entries(passages).map(([id,p])=>
            `<blockquote><strong>${esc(id)} · ${esc(p.section || "Article")}</strong><p>${esc(p.text)}</p></blockquote>`).join("")}</details>`:"";
    }
    function suggestion(field) {
        const desc=field.field==="description";
        return `<div class="hc-proposed-value"><label class="hc-check">
            <input type="checkbox" data-pick value="${field.index}">${desc?"Accept suggested description":labels[field.field]}</label>
            <p>Current · ${display(field.current)}</p>
            <strong>Suggested · ${display(field.value)}</strong>
            <small>${esc(field.reason)} ${esc(field.evidence || "")}</small>
            ${desc?`<small>Supported by this article · ${esc(field.supported.join(" · "))}</small>
                ${field.changed.length?`<small>Changed or removed · ${esc(field.changed.join(" · "))}</small>`:""}
                <small>${esc(field.projected)}. Manual edits need a new evidence check.</small>
                <details><summary>Edit suggestion</summary>
                <textarea maxlength="240" aria-label="Edit suggested description">${esc(field.value)}</textarea></details>
                <button type="button" data-keep>Keep current description</button>`:""}
            ${evidence(field.passages)}</div>`;
    }
    function proposal(p) {
        const ref=p.kind==="reference", kind=filter.value;
        const fields=ref?[]:p.fields.filter(s=>!kind || (types[s.field]||s.field)===kind);
        if(ref?kind && kind!=="reference":!fields.length) return "";
        return `<article data-proposal="${p.id}" data-kind="${p.kind}">
            <a href="${attr(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.title)} ↗</a>
            <small>${esc(p.url)} · ${esc(new Date(p.discovered).toLocaleString())}</small>
            ${ref?`<small>${esc(p.publisher)} · ${esc(p.source_date || "Review date unavailable")}</small>
                <strong>Projected · ${esc(p.projected)}</strong>
                <p>Resolves · ${esc(p.resolves.map(c=>c.claim).join(" · "))}</p>${evidence(p.passages)}
                ${p.ready?'<label class="hc-check"><input type="checkbox" data-pick>Approve reference</label>':
                `<p>${p.expired?"Expired suggestion":"Review context changed"} · Revalidate before approval.</p>`}
                <button type="button" data-refresh-candidate>Revalidate suggestion</button>`:
                fields.map(suggestion).join("")}
            <button type="button" data-dismiss>Dismiss ${ref?"reference":"all suggestions for this reference"}</button>
        </article>`;
    }
    function draw() {
        // Filtering rebuilds the cards. Keep selections and edited text local
        // to this open dialog and the original suggestion IDs.
        const key=input=>input.closest("[data-proposal]").dataset.proposal+"/"+input.value;
        for(const input of list.querySelectorAll("[data-pick]")) {
            const text=input.closest(".hc-proposed-value")?.querySelector("textarea");
            choices.set(key(input),{checked:input.checked,kept:input.hasAttribute("data-kept"),text:text?.value});
        }
        const type=filter.value;
        const rows=result.items.map(item=>{
            const edits=item.changes, problems=item.conflicts;
            const proposals=edits?"":item.proposals.map(proposal).join("");
            if(!proposals && !(edits && (!type || type==="draft")) && !(problems.length && (!type || type==="conflict"))) return "";
            return `<details data-condition="${attr(item.id)}" ${item.status==="conflict" || problems.length?"data-conflict":""} ${edits?"open":""}>
                <summary>${esc(item.name)} · ${edits?"Draft ready":esc(combinedLabels[item.status])}</summary>
                ${problems.length?`<p>Conflicting evidence · ${esc(problems.join(", "))}</p>`:""}
                ${edits?`<p>Changes ready for review · ${esc(Object.keys(edits).join(", ").replaceAll("_"," "))}</p>`:""}
                <div class="hc-actions"><button type="button" data-open-row>${edits?"Open approved draft":"View assessment"}</button>
                ${edits?'<button type="button" data-discard>Discard draft</button>':""}</div>${proposals}</details>`;
        }).join("");
        list.innerHTML=rows || "<p>No suggestions or drafts in this view.</p>";
        for(const input of list.querySelectorAll("[data-pick]")) {
            const choice=choices.get(key(input));
            if(!choice) continue;
            input.checked=choice.checked;
            input.toggleAttribute("data-kept",choice.kept);
            if(choice.text!==undefined) input.closest(".hc-proposed-value").querySelector("textarea").value=choice.text;
        }
        selection();
    }
    // Expand the current filter logically, including collapsed rows. A manual
    // "Keep current" or a conflict needs an explicit individual choice.
    const eligible="[data-condition]:not([data-conflict]) [data-pick]:enabled:not([data-kept])";
    function selection() {
        const n=list.querySelectorAll("[data-pick]:checked").length;
        const total=list.querySelectorAll(eligible).length;
        const drafts=list.querySelectorAll("[data-discard]").length;
        acceptDrafts.hidden=!drafts || (filter.value!=="" && filter.value!=="draft");
        acceptDrafts.disabled=pending || acceptDrafts.hidden;
        acceptDrafts.textContent=`Accept all drafts (${drafts})`;
        acceptAll.hidden=approve.hidden=!list.querySelector("[data-pick]");
        acceptAll.disabled=pending || !total;
        acceptAll.textContent=total?`Accept all suggestions (${total})`:"Accept all suggestions";
        approve.disabled=pending || !n;
        approve.textContent=n?`Approve selected (${n})`:"Approve selected";
    }
    async function refresh() {
        dashboard();
        const current=++version;
        try {
            const info=await healthReviewRequest("queue");
            if(current!==version) return;
            if(info.revision!==data.revision) throw new Error("The library changed. Reload before reviewing suggestions.");
            result=info;
            const drafts=info.items.filter(i=>i.changes).length+data.food.queue.filter(p=>p.draft).length;
            const n=info.items.filter(i=>!i.changes && i.proposals.length).length+data.food.queue.filter(p=>!p.draft).length+
                data.food.matches.filter(m=>m.status!=="Verified relationship").length+data.food.classifications.length;
            button.textContent=`Review queue · ${n} pending${drafts?" · "+drafts+" drafts":""}`;
            if(dlg.open) draw();
        } catch(e) {
            if(current!==version) return;
            result=null;
            button.textContent="Review queue";
            if(dlg.open) { list.textContent=e.message; selection(); }
        }
    }
    button.onclick=()=>{
        if (data.food.classifications.length && result && !result.items.length && !data.food.queue.length) {
            find("[data-review-class]").click();
            return;
        }
        if ((data.food.queue.length || data.food.matches.some(m=>m.status!=="Verified relationship")) && result && !result.items.length) {
            find(data.food.queue.length?"[data-review-food]":"[data-review-matches]").click();
            return;
        }
        find("[data-review-content]").click();
        choices.clear();
        filter.value="";
        list.textContent="Loading suggestions…";
        message.textContent="";
        selection();
        dlg.showModal();
        refresh();
    };
    close.onclick=()=>dlg.close();
    dlg.oncancel=e=>{ if(close.disabled) e.preventDefault(); };
    filter.onchange=()=>{
        message.textContent="";
        if(result) draw();
    };
    list.onchange=e=>{
        message.textContent="";
        if(e.target.matches("[data-pick]")) delete e.target.dataset.kept;
        selection();
    };
    list.oninput=e=>{
        if(e.target.tagName==="TEXTAREA") {
            message.textContent="";
            const input=e.target.closest(".hc-proposed-value").querySelector("input");
            input.checked=true;
            delete input.dataset.kept;
            selection();
        }
    };
    async function perform(work,saving=false) {
        if(pending || !result) return;
        pending=approve.disabled=acceptAll.disabled=acceptDrafts.disabled=filter.disabled=true;
        close.disabled=saving;
        list.inert=true;
        message.textContent=saving?"Saving approved drafts…":"Checking the selected proposals…";
        let outcome;
        try {outcome=await work();}
        catch(e) {outcome=e.message;}
        finally {
            await refresh();
            pending=filter.disabled=close.disabled=list.inert=false;
            message.textContent=outcome;
            selection();
            dlg.scrollTop=0;
        }
    }
    list.onclick=e=>{
        const action=e.target.closest("button");
        if(!action || pending || !result) return;
        const condition=action.closest("[data-condition]").dataset.condition;
        const card=action.closest("[data-proposal]");
        const values={condition,revision:data.revision,id:Number(card?.dataset.proposal),reference:card?.dataset.kind==="reference"};
        if(action.hasAttribute("data-open-row")) {
            try {openRow(condition,result.items.find(i=>i.id===condition).changes);}
            catch(e) {message.textContent=e.message; dlg.scrollTop=0;}
        } else if(action.hasAttribute("data-discard")) {
            if(confirm("Discard this draft? The decision stays in review history.")) perform(async()=>{
                await healthReviewRequest("discard_stage",values);
                return "Draft discarded.";
            });
        } else if(action.hasAttribute("data-keep")) {
            const group=action.closest(".hc-proposed-value");
            const input=group.querySelector("input");
            input.checked=false;
            input.dataset.kept="";
            group.querySelector("textarea").value=group.querySelector("textarea").defaultValue;
            selection();
            message.textContent="Current description kept. Approve other selected values or dismiss this reference’s suggestions.";
        } else if(action.hasAttribute("data-refresh-candidate")) {
            perform(async()=>{
                await healthReviewRequest("refresh_candidate",values);
                return "Reference checked. Review the evidence before approval.";
            });
        } else if(action.hasAttribute("data-dismiss") && confirm("Dismiss the proposals on this card?")) {
            perform(async()=>{await healthReviewRequest("dismiss_proposal",values);return "Dismissed.";});
        }
    };
    function stage(all) {
        if(pending || !result) return;
        const groups=new Map();
        const picks=list.querySelectorAll(all?eligible:"[data-pick]:checked");
        for(const input of picks) {
            const id=input.closest("[data-condition]").dataset.condition;
            const card=input.closest("[data-proposal]");
            if(!groups.has(id)) groups.set(id,new Map());
            const entries=groups.get(id);
            if(!entries.has(card)) entries.set(card,{id:Number(card.dataset.proposal),indices:[]});
            if(card.dataset.kind!=="edit") continue;
            const entry=entries.get(card);
            entry.indices.push(Number(input.value));
            if(all || filter.value) entry.defer_others=true;
            const text=input.closest(".hc-proposed-value").querySelector("textarea");
            if(text && text.value!==text.defaultValue) entry.description=text.value;
        }
        if(!groups.size) return;
        const count=groups.size, scope=filter.selectedOptions[0].textContent;
        const question=all?
            `Accept all ${picks.length} eligible suggestion${picks.length===1?"":"s"} for ${count} condition${count===1?"":"s"} in “${scope}”? This includes collapsed rows. Each article is rechecked. Conflicting edits, expired references and descriptions marked to keep are skipped.`:
            "Create drafts for the selected values? "+(filter.value?"Other edits will be left for review.":"Unselected edits on each included card will be declined.");
        if(!confirm(question+" This creates drafts for you to save.")) return;
        const revision=data.revision;
        perform(async()=>{
            const notices=[];
            let done=0, staged=0;
            for(const [condition,entries] of groups) {
                const name=data.records.find(row=>row.id===condition)?.name || condition;
                message.textContent=`Checking ${name} (${++done} of ${count})…`;
                try {
                    const response=await healthReviewRequest("stage",{revision,condition,bulk:all,entries:[...entries.values()]});
                    if(response.staged) staged++;
                    for(const reason of response.skipped || []) notices.push(`${name} — Skipped an edit. ${reason}`);
                } catch(e) {
                    notices.push(`${name} — ${e.message}`);
                }
            }
            if(staged===count) filter.value="draft";
            return [`${staged} draft${staged===1?"":"s"} ready. Saved records are unchanged.`,...notices].join(" ");
        });
    }
    approve.onclick=()=>stage(false);
    acceptAll.onclick=()=>stage(true);
    acceptDrafts.onclick=()=>{
        if(pending || !result || acceptDrafts.disabled) return;
        const drafts=result.items.filter(item=>item.changes);
        const count=drafts.length;
        const warning=drafts.some(item=>Object.keys(item.changes).some(k=>!["references","reference_details"].includes(k)))
            ?" Changed claims may need revalidation.":"";
        if(!confirm(`Save all ${count} approved draft${count===1?"":"s"} to the Health Conditions Master Library? This includes collapsed rows. Pending suggestions stay unapproved.${warning}`)) return;
        perform(async()=>{
            const saved=await saveDrafts(result.draft_revision);
            filter.value="";
            return saved;
        },true);
    };
    return {refresh};
}
