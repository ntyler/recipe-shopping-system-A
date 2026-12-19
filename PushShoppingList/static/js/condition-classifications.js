// Classifications change a saved association. Evidence approval is a separate workflow.
function createRestrictionClassifications({page,data,request,repaint,foodBatch,locked,kinds,targets,
                                           types,targetTypes,label,switchQueue}) {
    const find=s=>page.querySelector(s), esc=escapeHtml, attr=escapeAttribute;
    const queue=find(".hc-queue"), tab=find("[data-review-class]"), panel=find("[data-class-queue]");
    const dashboardPanel=find("[data-class-summary]");
    const name=id=>data.records.find(row=>row.id===id)?.name || "Unavailable condition";
    const open=()=>data.food.classifications;
    const activeLinks=row=>(data.food.links[row.id] || []).filter(l=>!data.food.definitions[l.id].archived);
    const issues=(row,state)=>new Set([
        ...activeLinks(row).filter(l=>l.status===state).map(l=>l.id),
        ...data.food.queue.filter(p=>p.condition===row.id && p.status===state).map(p=>p.current?.id || p.name)
    ]).size;
    const cards={
        active:["Active conditions",row=>Number(row.active)],
        linked:["With foods",row=>Number(activeLinks(row).length>0)],
        empty:["Missing foods",row=>Number(!activeLinks(row).length)],
        has:["Food associations",row=>activeLinks(row).length],
        verified:["Source verified",row=>activeLinks(row).filter(l=>l.association_verified).length],
        ai_approved:["AI approved",row=>activeLinks(row).filter(l=>l.ai_approved).length],
        needs_review:["Need review",row=>new Set([
            ...activeLinks(row).filter(l=>l.status!=="Verified" && (!l.ai_approved || ["Review out of date","Conflicting evidence"].includes(l.status))).map(l=>l.id),
            ...data.food.queue.filter(p=>p.condition===row.id).map(p=>p.current?.id || p.name)
        ]).size],
        Avoid:["Avoid"],Limit:["Limit"],Review:[label("Review")],
        missing:["Missing type",row=>activeLinks(row).filter(l=>!types.includes(l.type) || !targetTypes.includes(l.target)).length],
        changes:["Suggested changes",row=>open().filter(p=>p.condition===row.id).length],
        approval:["Pending approval",row=>data.food.queue.filter(p=>p.condition===row.id && p.eligible && !p.approved_draft).length],
        unverified:["Unverified by sources",row=>activeLinks(row).filter(l=>!l.association_verified).length],
        evidence_needed:["Additional evidence needed",row=>issues(row,"Additional evidence needed")],
        evidence_conflict:["Conflicting evidence",row=>issues(row,"Conflicting evidence")],
        evidence_stale:["Review out of date",row=>issues(row,"Review out of date")],
        evidence_error:["Verification errors",row=>Number(!!data.food.verification_errors?.[row.id])],
        ai:["AI without approval",row=>activeLinks(row).filter(l=>l.origin==="general" && !l.ai_approved && l.status!=="Verified").length]
    };
    function count(row,key) {
        return cards[key][1]?.(row) ?? activeLinks(row).filter(l=>l.type===key).length;
    }
    function dashboard(selected) {
        const rows=data.records.filter(r=>r.active);
        const more=[], expanded=dashboardPanel.querySelector("details")?.open;
        const counts=Object.entries(cards).map(([key,[text]])=>{
            const n=rows.reduce((total,row)=>total+count(row,key),0);
            const caption=n===1 && key==="needs_review"?"Needs review":
                n===1 && (key==="changes" || key==="has")?text.slice(0,-1):text;
            const hint=key==="needs_review"?"Pending types, unverified foods and open suggestions":text;
            const button=`<button type="button" data-class-filter="${key}" aria-pressed="${key===selected}"
                title="Filter conditions · ${attr(hint)}"><strong>${n}</strong> ${esc(caption)}</button>`;
            if(key===selected || ["active","linked","empty","has","verified","ai_approved","needs_review"].includes(key)) return button;
            more.push(button);
            return "";
        }).join("");
        dashboardPanel.innerHTML=counts+`<details ${expanded?"open":""}><summary>More filters and tools</summary>
            ${more.join(" ")} <button type="button" class="hc-ai" data-class-start>Reclassify with AI</button></details>`;
        find("[data-class-start]").onclick=()=>foodBatch(null,{},null,"classify");
    }
    const changed=id=>open().filter(p=>p.condition===id);
    const filters={
        all:["All open",()=>true], eligible:["Eligible changes",p=>p.eligible],
        type:["Type or target change",p=>p.action==="Reclassify"],
        explanation:["Explanation only",p=>p.action==="Update explanation"],
        individual:["Check individually",p=>!!p.skip], removal:["Removal proposals",p=>p.action==="Recommend removal"],
        history:["History",()=>true]
    };
    let filter="all", condition="", confirming=null;
    const selected=new Set(), collapsed=new Set();
    const items=()=>filter==="history"?data.food.classification_history:open();
    const visible=()=>items().filter(p=>(!condition || p.condition===condition) && filters[filter][1](p));
    const typeText=t=>esc(label(t) || "Missing");
    const btn=(action,text,disabled=false,primary=false)=>`<button type="button" data-class-act="${action}"
        ${primary?'class="hc-primary"':""} ${disabled?"disabled":""}>${esc(text)}</button>`;
    const transition=p=>`<span class="hc-class-values"><span>${typeText(p.current.type)}</span>
        <span aria-hidden="true">→</span><strong>${typeText(p.proposed.type)}</strong></span>`;
    const comparison=p=>`<div class="hc-class-compare">${[["Current",p.current],["Proposed",p.proposed]].map(([caption,value])=>
        `<div><small>${caption} · ${esc(value.target || "Missing target")}</small>
        <strong>${typeText(value.type)}</strong><p>${esc(value.explanation || "No explanation")}</p></div>`).join("")}</div>`;

    function article(p) {
        const link=data.food.links[p.condition]?.find(l=>l.id===p.restriction);
        const removal=p.action==="Recommend removal";
        const manual=p.action==="Review association";
        const canChoose=p.eligible && !locked();
        return `<article data-class-item="${attr(p.id)}">
            <div class="hc-food-heading">
                <label class="hc-check">${!p.closed && canChoose?`<input type="checkbox" data-class-pick ${selected.has(p.id)?"checked":""}
                    aria-label="Select ${attr(name(p.condition))} · ${attr(p.name)}">`:""}<strong>${esc(p.name)}</strong></label>
                ${transition(p)}<span>${esc(p.action)}${p.edited_at?" · Edited":""}</span>
            </div>
            <p>${esc(p.reason)}</p>
            ${p.closed?`<small>${esc(p.closed)} · ${esc(new Date(p.closed_at).toLocaleString())}</small>`:
                p.skip?`<p class="hc-food-reason">${esc(p.skip)}</p>`:""}
            <details><summary>Compare details and evidence</summary>
                ${comparison(p)}
                <small>Original status · ${esc(p.status)} · ${esc(p.model)} · ${esc(p.confidence)} confidence · ${p.conditional?"Conditional":"General guidance"}</small>
                <small>${p.needs_evidence?"AI recommends further evidence. ":""}AI suggestions are unverified.</small>
                ${!p.closed && link?.url && /^https:\/\//i.test(link.url)?`<a target="_blank" rel="noopener noreferrer"
                    href="${attr(link.url)}">Saved source · ${esc(link.proof?.publisher || link.url)} ↗</a>`:""}
                ${!p.closed && link?.passage?`<blockquote>${esc(link.passage)}</blockquote>`:""}
            </details>
            ${p.closed?"":`${!p.blocked && !removal?`<details><summary>Edit suggestion</summary>
                <label>Restriction type<select data-class-type>${kinds(p.proposed.type)}</select></label>
                <label>Target type<select data-class-target>${targets(p.proposed.target)}</select></label>
                <label>Educational explanation<textarea rows="3" maxlength="400">${esc(p.proposed.explanation)}</textarea></label>
                ${btn("edit","Update suggestion",locked())}</details>`:""}
            <div class="hc-food-buttons">
                ${removal?btn("remove","Remove association",locked() || !!p.blocked):
                    manual?"":btn("accept","Accept suggested classification",locked() || !!p.blocked)}
                ${btn("keep","Keep current",locked())}${btn("dismiss","Dismiss",locked())}
                ${link?btn("retry","Reclassify with AI",locked())+btn("evidence","Find supporting evidence",locked()):""}
            </div>`}
        </article>`;
    }

    function draw(message="") {
        confirming=null;
        const rows=visible(), groups=new Map();
        for(const p of rows) {
            if(!groups.has(p.condition)) groups.set(p.condition,[]);
            groups.get(p.condition).push(p);
        }
        const ids=[...new Set(items().map(p=>p.condition))].sort((a,b)=>name(a).localeCompare(name(b)));
        const eligible=rows.filter(p=>p.eligible).length;
        panel.innerHTML=`<p>Review proposed changes to saved restrictions. Accepted changes stay unverified until supported by evidence. Personal rules stay unchanged.</p>
            <div class="hc-class-select">
                <label>Show<select data-class-view>${Object.entries(filters).map(([key,[text]])=>
                    `<option value="${key}" ${filter===key?"selected":""}>${esc(text)}</option>`).join("")}</select></label>
                <label>Condition<select data-class-condition><option value="">All conditions</option>${ids.map(id=>
                    `<option value="${attr(id)}" ${condition===id?"selected":""}>${esc(name(id))}</option>`).join("")}</select></label>
            </div>
            ${locked()?"<p>Save or cancel your row edits and close the condition editor before making decisions.</p>":""}
            ${filter==="history"?"":`<div class="hc-food-buttons">
                ${btn("all",`Accept all eligible (${eligible})`,locked() || !eligible,true)}
                ${btn("selected",`Accept selected (${selected.size})`,locked() || !selected.size)}
                <small>${rows.length-eligible} for individual review · Includes collapsed groups in this view</small></div>`}
            <p data-class-message aria-live="polite">${esc(message)}</p>
            ${[...groups].map(([id,group])=>`<details data-class-group="${attr(id)}" ${collapsed.has(id)?"":"open"}>
                <summary>${esc(name(id))} (${group.length})</summary>${group.map(article).join("")}</details>`).join("") ||
                `<p>${open().length?"No results in this view.":"No pending classifications. See History for previous decisions and unchanged items."}</p>`}`;
        for (const group of panel.querySelectorAll("[data-class-group]")) group.ontoggle=()=>{
            if(group.isConnected) collapsed[group.open?"delete":"add"](group.dataset.classGroup);
        };
    }
    function show(id="") {
        switchQueue("class");
        filter=open().length || !data.food.classification_history.length?"all":"history";
        condition=id;
        selected.clear();
        collapsed.clear();
        draw();
        queue.scrollTop=0;
        if(!queue.open) queue.showModal();
    }
    function preview(action,entries) {
        const bulk=["all","selected"].includes(action);
        const apply=entries.filter(p=>!bulk || p.eligible);
        if(!apply.length) return;
        const skipped=bulk?entries.filter(p=>!p.eligible):[];
        const removal=action==="remove";
        const protectedItem=apply.some(p=>p.protected);
        confirming={revision:data.food.revision,action:bulk?"class_bulk":"class_"+action,
            props:bulk?{ids:apply.map(p=>p.id)}:{id:apply[0].id,replace_protected:protectedItem,confirm_removal:removal}};
        panel.innerHTML=`<h3>${removal?"Remove this association?":`Save ${apply.length} classification change${apply.length===1?"":"s"}?`}</h3>
            <p>${removal?"Only this condition link will be removed. The shared food definition stays available.":
                "These changes save directly to the library as unverified. Personal food rules stay unchanged."}</p>
            ${protectedItem?'<p class="hc-food-reason">This replaces an approved association and invalidates its prior verification.</p>':""}
            ${skipped.length?`<details><summary>${skipped.length} skipped · See reasons</summary>${skipped.map(p=>
                `<p>${esc(name(p.condition))} · ${esc(p.name)} · ${esc(p.skip)}</p>`).join("")}</details>`:""}
            ${apply.map(p=>`<article><strong>${esc(name(p.condition))} · ${esc(p.name)}</strong>${comparison(p)}</article>`).join("")}
            <p data-class-message aria-live="polite"></p>
            <div class="hc-food-buttons hc-class-confirm">${btn("back","Back to review")}${btn("confirm",removal?"Confirm removal":"Confirm and save",false,true)}</div>`;
        queue.scrollTop=0;
        panel.querySelector("[data-class-act=back]").focus({preventScroll:true});
    }
    panel.onchange=e=>{
        if(e.target.matches("[data-class-pick]")) {
            const id=e.target.closest("article").dataset.classItem;
            selected[e.target.checked?"add":"delete"](id);
            const submit=panel.querySelector("[data-class-act=selected]");
            submit.textContent=`Accept selected (${selected.size})`;
            submit.disabled=!selected.size;
        } else if(e.target.matches("[data-class-view],[data-class-condition]")) {
            filter=panel.querySelector("[data-class-view]").value;
            condition=panel.querySelector("[data-class-condition]").value;
            if(!items().some(p=>p.condition===condition)) condition="";
            selected.clear();
            collapsed.clear();
            draw();
        }
    };
    panel.onclick=async e=>{
        const key=e.target.closest("[data-class-act]")?.dataset.classAct;
        if(!key || panel.inert || locked()) return;
        const card=e.target.closest("article"), rows=visible();
        const p=rows.find(item=>item.id===card?.dataset.classItem);
        if(key==="back") return draw();
        if(key==="all" || key==="selected") return preview(key,key==="all"?rows:rows.filter(item=>selected.has(item.id)));
        if(key==="accept" || key==="remove") return preview(key,[p]);
        if(key==="retry" || key==="evidence") {
            queue.close();
            return foodBatch(p.condition,key==="evidence"?{skip_verified:false}: {},null,
                key==="retry"?"classify":"restrictions",{id:p.restriction,conditionName:name(p.condition),name:p.name});
        }
        const status=panel.querySelector("[data-class-message]");
        let action="class_"+key, props={id:p?.id};
        if(key==="confirm") {
            if(!confirming || confirming.revision!==data.food.revision) return draw("The library changed. Review the changes again.");
            ({action,props}=confirming);
        }
        if(key==="edit") Object.assign(props,{type:card.querySelector("[data-class-type]").value,
            target:card.querySelector("[data-class-target]").value,explanation:card.querySelector("textarea").value});
        panel.inert=true;
        try {
            await request(action,{...props,confirmed:true});
            selected.clear();
            repaint();
            const {saved,skipped}=data.food.summary;
            if(!items().some(item=>item.condition===condition)) condition="";
            draw([key==="edit"?"Suggestion updated. Review it before saving.":action==="class_remove"?
                "Association removed.":saved?`Saved ${saved} as unverified. Personal rules are unchanged.`:"Current classification unchanged.",...skipped].join(" "));
            queue.scrollTop=0;
        } catch(err) { status.textContent=err.message; status.scrollIntoView({block:"nearest"}); }
        finally { panel.inert=false; }
    };
    tab.onclick=()=>show();
    return {dashboard,show,changed,matches:(row,key)=>Object.hasOwn(cards,key)?count(row,key)>0:undefined};
}
