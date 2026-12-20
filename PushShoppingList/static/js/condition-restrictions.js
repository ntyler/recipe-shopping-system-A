// The shared catalog, condition edit and review queue have separate save boundaries.
function createConditionRestrictions({page,data,dropdown,foodBatch,begin,sync,render,openDetails,announceLibraryChange,
                                      draft,locked,queueChanged,isExpanded}) {
    const find=s=>page.querySelector(s), esc=escapeHtml, attr=escapeAttribute;
    const editor=find(".hc-editor"), panel=find("[data-food-panel]"), manager=find("#foodManager");
    const definition=find("#foodDefinition"), queue=find(".hc-queue"), list=find("[data-food-queue]");
    const catalog=()=>data.food.definitions, links=row=>row?.foodLinks || data.food.links[row?.id] || [];
    const terms=row=>links(row).flatMap(({id})=>[catalog()[id].name,...catalog()[id].terms,
        ...forLink(row.id,id).filter(m=>m.status==="Verified relationship").map(m=>m.name)])
        .concat(pending(row.id).filter(p=>p.general).map(p=>p.name));
    const values=row=>links(row).map(({id,type,target="Ingredient",url,passage,explanation})=>({id,type,target,url,passage,explanation}));
    const pending=id=>data.food.queue.filter(p=>p.condition===id);
    const label=t=>t==="Review"?"Individual consideration":t==="Pending"?"Type pending":t;
    const aiLabel="AI approved · Unverified by sources";
    function linkStatus(l) {
        if(l.evidence_state==="found") return "Evidence found · Awaiting approval";
        if(l.evidence_state==="manual") return "Manual passage · "+l.status;
        if(l.status==="Verified") return "Food and type verified";
        if(l.association_verified) {
            const problem=["Review out of date","Conflicting evidence"].includes(l.status);
            return "Food verified · "+(problem?l.status:l.type==="Pending"?"Type pending":l.ai_approved?"Type AI approved":"Type unverified");
        }
        return l.ai_approved?aiLabel+(l.status==="General AI · Unverified"?"":" · "+l.status):l.status;
    }
    const types=["Avoid","Limit","Review"];
    const kinds=type=>(type==="Pending"?'<option selected value="Pending">Type pending</option>':types.includes(type)?"":'<option disabled selected value="">Choose a type</option>')+
        types.map(t=>`<option value="${t}" ${t===type?"selected":""}>${label(t)}</option>`).join("");
    const active=()=>Object.values(catalog()).sort((a,b)=>a.name.localeCompare(b.name));
    const editable=()=>{
        const row=draft();
        if (!row.foodLinks) row.foodLinks=structuredClone(links(row));
        return row.foodLinks;
    };
    function matches(row,filter) {
        const items=links(row);
        const byClass=classes.matches(row,filter);
        if (byClass!==undefined) return byClass;
        if (filter==="unverified") return items.some(l=>l.status!=="Verified");
        if (filter==="pending") return pending(row.id).some(p=>!p.draft);
        return !filter || items.some(l=>l.type===filter);
    }
    function edit(row,previous) {
        if (JSON.stringify(values(row))===JSON.stringify(values(previous))) return;
        return {revision:data.food.revision,links:values(row)};
    }
    async function request(action,props={},afterSave=false) {
        const baseline=data.food.revision;
        const result=await fetch("/api/master-data/health-conditions/restrictions",action==="list"?{cache:"no-store"}:{
            method:"POST", headers:{"Content-Type":"application/json"},
            body:JSON.stringify({...props,revision:baseline,action})
        });
        if (!result.headers.get("content-type")?.includes("application/json")) throw new Error("Check your administrator access.");
        const next=await result.json();
        if (!result.ok || !next.revision) throw new Error(next.error || "Could not update restrictions.");
        if (baseline!==data.food.revision) return;
        if (action==="list" && !afterSave && draft()?.foodLinks &&
            JSON.stringify(data.food.links[draft().id])!==JSON.stringify(next.links[draft().id])) {
            throw new Error("Restrictions changed elsewhere. Reload before saving this row.");
        }
        data.food=next;
        if (action!=="list") {
            queueChanged();
            announceLibraryChange();
        }
        updateCount();
    }
    function repaint() {
        if (!locked() && !manager.open && !definition.open) return render();
        for (const tr of page.querySelectorAll(".hc-records tr")) {
            const row=tr.dataset.id===draft()?.id ? draft() : data.records.find(r=>r.id===tr.dataset.id);
            if (row) tr.querySelector("[data-food-list]").innerHTML=tags(row,isExpanded(row,"food"));
        }
        if (editor.open && !editor.querySelector("[data-unsaved]")?.hidden) return;
        if (editor.open) details();
    }
    async function refresh(draw=true) {
        try {
            await request("list",{},!draw);
            if (draw) repaint();
        } catch(e) { find("[data-error]").textContent=e.message; }
    }

    const visibleFoods=2;
    const hasMore=row=>links(row).length>visibleFoods;
    function tags(row,expanded=false) {
        const items=links(row), shown=expanded?items:items.slice(0,visibleFoods);
        const chips=shown.map(link=>{
            const d=catalog()[link.id], name=d.name+(d.archived?" (archived)":"");
            const marker=link.association_verified?"✓":link.ai_approved?"AI✓":link.origin==="general"?"AI":
                link.evidence_state==="found"?"Found":link.evidence_state==="manual"?"Manual":link.evidence_state==="missing"?"?":"–";
            const title=[label(link.type)+" · "+name,linkStatus(link),d.terms.join(", "),link.classification_reason,link.explanation,
                link.ai_check && "AI review · "+link.ai_check.reason,link.url].filter(Boolean).join("\n");
            return `<span class="hc-tag" data-food-type="${attr(link.type)}" title="${attr(title)}">
                <button type="button" data-food-open="${d.id}" aria-label="${attr(title)}">
                    <span data-proof="${!!link.association_verified}" data-ai-approved="${!!link.ai_approved}" data-evidence="${attr(link.evidence_state||"")}" aria-label="${attr(linkStatus(link))}">${marker}</span>
                    ${esc(name)}</button>
                <button type="button" data-food-remove="${d.id}" aria-label="Remove restriction ${attr(name)}">×</button></span>`;
        }).join("");
        const ideas=pending(row.id).filter(p=>p.general), proposals=pending(row.id).filter(p=>!p.general), ready=proposals.filter(p=>p.eligible).length;
        const n=classes.changed(row.id).length;
        const pendingLabel=ready?`${ready} ready to approve`:`${proposals.length} need${proposals.length===1?"s":""} review`;
        const errors=data.food.verification_errors?.[row.id];
        return (chips || (proposals.length || ideas.length?"":'<span class="unit-master-no-aliases">No saved restrictions</span>'))+
            (errors?`<details class="hc-food-reason"><summary>Check source</summary>${esc(errors.join(" "))}</details>`:"")+
            (ideas.length?`<button type="button" class="hc-link" data-food-pending="${attr(row.id)}" data-ai-ideas
                title="${attr(ideas.map(i=>i.name).join(", "))}">${ideas.length} AI suggestion${ideas.length===1?"":"s"}</button>`:"")+
            (hasMore(row)?`<button type="button" class="hc-link" data-food-expand aria-expanded="${expanded}">${expanded?"Less":"+"+(items.length-visibleFoods)+" more"}</button>`:"")+
            (n?`<button type="button" data-food-pending="${attr(row.id)}" data-class-pending class="hc-link">${n} proposed change${n===1?"":"s"}</button>`:"")+
            (proposals.length?`<button type="button" class="hc-link" data-food-pending="${attr(row.id)}" data-ready="${!!ready}"
                aria-label="${attr(row.name)} food restrictions · ${pendingLabel}">${pendingLabel}</button>`:"");
    }
    function chips(row,expanded=false) {
        return `<div class="unit-master-aliases" data-food-chips>
            <span class="unit-master-alias-chip-list" data-food-list>${tags(row,expanded)}</span>
            <span class="unit-master-alias-actions"><button type="button" data-food-add
                aria-label="Add food restriction for ${attr(row.name)}" title="Add food restriction">+</button></span></div>`;
    }
    function toggle(id,control) {
        const items=editable(), index=items.findIndex(l=>l.id===id);
        if (index!==-1) items.splice(index,1);
        else {
            const previous=data.food.links[draft().id]?.find(l=>l.id===id);
            items.push(previous?structuredClone(previous):{id,type:"Pending",target:"Ingredient",url:"",explanation:"",passage:"",status:"Not reviewed",approved:false});
        }
        const group=control.closest("[data-food-chips]");
        group.querySelector("[data-food-list]").innerHTML=tags(draft(),true);
        if (editor.open) fields();
        sync();
    }
    function bind(root) {
        for (const control of root.querySelectorAll("[data-food-add]")) {
            dropdown.bind(control,{
                label:"Food restrictions",search:"Search existing restrictions",pinActions:true,
                onOpen:()=>editor.open || begin(control.closest("tr")),
                options:()=>active().filter(d=>!d.archived).map(d=>({key:d.id,label:d.name,search:[d.name,...d.terms].join(" ")})),
                checked:id=>links(draft()).some(l=>l.id===id),select:id=>toggle(id,control),
                actions:[["+ Add food restriction",()=>editDefinition(null,control)],["Manage food restrictions…",showManager]]
            });
        }
    }
    function click(button,row=draft()) {
        if (button.hasAttribute("data-class-pending")) return classes.show(button.dataset.foodPending);
        if (button.dataset.foodPending) {
            const show=panel.contains(button)?reviewFromEditor:openQueue;
            return show(button.dataset.foodPending,button.hasAttribute("data-ai-ideas")?"ai":"all");
        }
        if (button.hasAttribute("data-food-expand")) {
            const group=button.closest("[data-food-list]");
            group.innerHTML=tags(row,button.getAttribute("aria-expanded")!=="true");
            group.querySelector("[data-food-expand]").focus({preventScroll:true});
        } else if (button.dataset.foodRemove) {
            const add=button.closest("[data-food-chips]").querySelector("[data-food-add]");
            toggle(button.dataset.foodRemove,button);
            add.focus({preventScroll:true});
        } else if (button.dataset.foodOpen) {
            if (!editor.open) openDetails("food");
            const card=panel.querySelector(`[data-food-item="${button.dataset.foodOpen}"]`);
            card.open=true;
            const preview=card.querySelector("[data-passage-preview]");
            const reading=preview || card.querySelector("[data-excerpt]");
            if (reading) {
                reading.focus({preventScroll:true});
                reading.scrollIntoView({block:"center"});
            } else card.querySelector("select").focus();
        }
    }

    function showManager() {
        manager.querySelector("[role=alert]").textContent="";
        manager.querySelector("tbody").innerHTML=active().map(d=>{
            const used=data.records.filter(row=>data.food.links[row.id]?.some(l=>l.id===d.id));
            return `<tr><td>${esc(d.name)}${d.archived?" · Archived":""}<small>${esc(d.terms.join(", "))}</small></td>
                <td>${esc(used.map(r=>r.name).join(", ") || "No conditions")}</td>
                <td><button type="button" data-rename="${d.id}">Edit</button>
                <button type="button" data-archive-food="${d.id}">${d.archived?"Restore":"Archive"}</button></td></tr>`;
        }).join("") || '<tr><td colspan="3">No definitions yet.</td></tr>';
        if (!manager.open) manager.showModal();
    }
    for (const modal of [manager,definition]) modal.querySelector("[data-food-close]").onclick=()=>modal.close();
    manager.onclick=async e=>{
        const b=e.target.closest("button");
        if (!b) return;
        if (b.dataset.rename || b.hasAttribute("data-create-food")) return editDefinition(catalog()[b.dataset.rename]);
        const d=catalog()[b.dataset.archiveFood];
        if (!d || !confirm(`${d.archived?"Restore":"Archive"} ${d.name} across the library? Existing links will be retained.`)) return;
        b.disabled=true;
        try {
            await request("definition",{...d,archived:!d.archived});
            showManager();
            repaint();
        } catch(error) { manager.querySelector("[role=alert]").textContent=error.message; }
        finally { b.disabled=false; }
    };
    function editDefinition(current,control) {
        const form=definition.querySelector("form"), error=form.querySelector("[role=alert]");
        definition.querySelector("h2").textContent=current?"Edit food restriction":"Add food restriction";
        error.textContent="";
        form.elements.foodName.value=current?.name || "";
        form.elements.terms.value=current?.terms.join("\n") || "";
        form.onsubmit=async e=>{
            e.preventDefault();
            const before=catalog();
            const submit=form.querySelector("[type=submit]");
            submit.disabled=true;
            try {
                await request("definition",{id:current?.id,name:form.elements.foodName.value.trim(),archived:!!current?.archived,
                    terms:form.elements.terms.value.split(/\n/).map(s=>s.trim()).filter(Boolean)});
                definition.close();
                if (manager.open) showManager();
                if (control) {
                    const id=Object.keys(catalog()).find(id=>!before[id]);
                    if (id && control.isConnected) toggle(id,control);
                } else repaint();
            } catch(err) { error.textContent=err.message; }
            finally { submit.disabled=false; }
        };
        definition.showModal();
    }

    const targetTypes=["Ingredient","Ingredient group","Food category","Allergen","Nutrient","Chemical compound","Food additive"];
    const targets=value=>(targetTypes.includes(value)?"":'<option disabled selected value="">Choose a target</option>')+targetTypes
        .map(t=>`<option ${t===value?"selected":""}>${t}</option>`).join("");
    const forLink=(cid,id)=>data.food.matches.filter(m=>m.condition===cid && m.restriction===id);
    const pendingMatches=()=>data.food.matches.filter(m=>m.pending);
    const ingredientLink=m=>`<a href="/admin/master-data/ingredients?search=${encodeURIComponent(m.name)}#ingredientOrder-${m.ingredient}"
        target="_blank" rel="noopener noreferrer">${esc(m.name)} ↗</a>`;
    function ingredientMatch(m,link) {
        const approved=m.status==="Verified relationship", stale=m.status==="Review out of date";
        const kept=!m.pending && !approved;
        const needsSource=link && link.status!=="Verified" && !catalog()[link.id].archived &&
            data.records.some(r=>r.id===m.condition && r.active);
        return `<div data-match-row data-cid="${attr(m.condition)}" data-rid="${attr(m.restriction)}" data-iid="${m.ingredient}">
            <strong>${ingredientLink(m)}</strong>
            <small>${esc(m.status)}${m.pending?"":" · "+esc(m.kind)}</small>
            ${m.ai_reason?`<small>AI review · ${esc(m.ai_reason)}</small>`:""}
            ${m.evidence?`<blockquote>${esc(m.evidence)}</blockquote>`:""}
            ${!m.eligible && m.pending?`<small>${stale?(m.can_refresh?"Recheck this match against the current ingredient.":"The current ingredient no longer matches."):
                needsSource && ["Exact match","Alias match"].includes(m.kind)?"Verify the saved restriction before approving this match.":
                "Approval requires a verified restriction and evidence naming this ingredient."}</small>`:""}
            <div class="hc-actions">${m.eligible?'<button type="button" data-match="match_approve">Approve match</button>':""}
            ${m.can_refresh?'<button type="button" data-match="match_refresh">Recheck match</button>':""}
            ${m.can_keep?'<button type="button" data-match="match_keep">Keep as admin only</button>':""}
            ${kept?'<button type="button" data-match="match_reopen">Reopen match</button>':""}
            ${needsSource?`<button type="button" data-match="evidence" ${locked()?'disabled title="'+attr(lockedMessage)+'"':""}>Find supporting evidence</button>`:""}
            <button type="button" data-match="${!m.pending||stale?"match_remove":"match_dismiss"}">${!m.pending||stale?"Remove link":"Dismiss"}</button></div>
            <small role="alert"></small></div>`;
    }
    function matchesPanel(row,link) {
        if(!data.food.links[row.id]?.some(l=>l.id===link.id)) return "<small>Save the restriction first to match ingredients.</small>";
        const matches=forLink(row.id,link.id);
        return `<details data-match-panel data-cid="${attr(row.id)}" data-rid="${attr(link.id)}">
            <summary>Associated ingredients · ${matches.length || "No match"}</summary>
            <small>These decisions apply immediately to your ingredient library. They never change shopping rules.</small>
            ${matches.map(m=>ingredientMatch(m)).join("")}
            <button type="button" data-match="match_scan">Find matches and possible derivatives</button>
            <label>Search your ingredients<input type="search" placeholder="Name or alias" maxlength="80" data-match-search></label>
            <div data-match-results></div><small role="alert"></small>
            </details>`;
    }
    function matchQueue(message) {
        const items=pendingMatches().sort((a,b)=>Number(b.eligible)-Number(a.eligible));
        const verified=data.food.matches.filter(m=>m.status==="Verified relationship");
        const kept=data.food.matches.filter(m=>!m.pending && m.status!=="Verified relationship");
        const ready=items.filter(m=>m.eligible).length, bulk=items.filter(m=>m.bulk).length;
        const heading=m=>esc(data.records.find(r=>r.id===m.condition)?.name)+" · "+esc(catalog()[m.restriction].name);
        return `<section data-match-queue>
            <strong>${ready} ready to approve · ${items.length-ready} need review · ${verified.length} verified · ${kept.length} admin only</strong>
            <small>Admin-only matches stay unverified and private. Ingredient matches leave personal food rules unchanged.</small>
            <div data-food-message role="status" aria-live="polite">${esc(message)}</div>
            ${bulk?`<button type="button" data-match="match_all">Approve eligible matches (${bulk})</button>`:""}
            <small role="alert"></small>
            ${items.length?"":"<p>No pending ingredient matches.</p>"}
            ${items.map(m=>{
                const link=data.food.links[m.condition].find(l=>l.id===m.restriction);
                return `<article><strong>${heading(m)}</strong>
                    <small>${esc(label(link.type))} · ${esc(linkStatus(link))}</small>
                    <p>${esc(link.explanation)}</p>
                    ${link.url?`<a href="${attr(link.url)}" target="_blank" rel="noopener noreferrer">Review source ↗</a>`:""}
                    ${ingredientMatch(m,link)}</article>`;
            }).join("")}
            ${kept.length?`<details data-kept-matches><summary>Admin-only matches (${kept.length}) · Unverified</summary>
                ${kept.map(m=>`<article><strong>${heading(m)}</strong>${ingredientMatch(m)}</article>`).join("")}</details>`:""}
            ${verified.length?`<details><summary>Verified matches (${verified.length})</summary>
                ${verified.map(m=>`<p>${heading(m)} → ${ingredientLink(m)}${m.ai_reason?`<small>AI review · ${esc(m.ai_reason)}</small>`:""}</p>`).join("")}</details>`:""}
            </section>`;
    }
    let searchTimer;
    panel.addEventListener("input",e=>{
        if(!e.target.matches("[data-match-search]")) return;
        const input=e.target, query=input.value.trim(), output=input.closest("details").querySelector("[data-match-results]");
        clearTimeout(searchTimer);
        output.textContent="";
        if (!query) return;
        searchTimer=setTimeout(async()=>{
            try {
                const response=await fetch("/api/master-data/health-conditions/restrictions",{
                    method:"POST",headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({action:"ingredient_search",query})
                });
                const info=await response.json();
                if(query!==input.value.trim()) return;
                if(!response.ok || info.ingredient_revision!==data.food.ingredient_revision)
                    throw new Error(info.error || "Ingredient library changed. Reload before editing.");
                output.innerHTML=info.results.map(i=>`<button type="button" data-match="match_add" data-iid="${i.id}">+ ${esc(i.name)}</button>`).join("") || "No matching ingredient.";
            } catch(err) { output.textContent=err.message; }
        },220);
    });
    async function matchAction(button) {
        const zone=button.closest("[data-match-row],[data-match-panel],[data-match-queue]");
        const status=zone.querySelector(":scope > [role=alert]");
        if(saving) return;
        if(editor.open && (edit(draft(),data.records.find(r=>r.id===draft().id)) || !editor.querySelector("[data-unsaved]").hidden)) {
            status.textContent="Apply and save your condition changes before changing ingredient links.";
            return;
        }
        const action=button.dataset.match;
        if(action==="evidence") {
            if(locked()) return;
            const {cid,rid}=zone.dataset;
            queue.close();
            findEvidence(data.records.find(r=>r.id===cid),rid);
            return;
        }
        if(action==="match_all" && !confirm("Approve "+data.food.matches.filter(m=>m.bulk).length+" eligible ingredient matches? Other matches remain pending.")) return;
        saving=button.disabled=true;
        try {
            const {cid,rid,iid}=zone.dataset;
            await request(action,{condition:cid,restriction:rid,ingredient:Number(button.dataset.iid || iid),
                confirmed:true,ingredient_revision:data.food.ingredient_revision});
            if (queue.open) drawQueue("Ingredient matches updated.");
            if (editor.open && !queue.open) {
                const group=zone.closest("[data-match-panel]");
                const link=links(draft()).find(l=>l.id===rid);
                group.outerHTML=matchesPanel(draft(),link);
                const reopened=panel.querySelector(`[data-food-item="${rid}"] [data-match-panel]`);
                reopened.open=true;
                reopened.querySelector("[data-match=match_scan]").focus({preventScroll:true});
            }
        } catch(err) { status.textContent=err.message; }
        finally { saving=button.disabled=false; }
    }

    function passagePreview(row,link,definition) {
        if (definition.archived || !row.active) return "";
        if (row.foodLinks) {
            const saved=data.food.links[row.id]?.find(l=>l.id===link.id);
            if(!saved || ["type","target","url","passage","explanation"].some(key=>link[key]!==saved[key])) return "";
        }
        const choices=pending(row.id).filter(p=>!p.general && p.current?.id===link.id && p.citations?.length);
        const proposed=choices.find(p=>p.eligible) || choices[0];
        if(!proposed && (link.passage || link.approved)) return "";
        const context=data.food.passage_previews?.[row.id]?.[link.id];
        const evidence=proposed || context;
        if (!evidence) return "";
        const guide=evidence.guidance;
        const reference=(p,label)=>`<a href="${attr(p.url)}" target="_blank" rel="noopener noreferrer">${label} · ${esc(p.publisher)} ↗</a>`;
        return `<div class="hc-food-option" tabindex="-1" data-citation data-passage-preview>
            <strong>${proposed?.eligible?"Supporting passage found · Awaiting approval":"Source context · Unverified"}</strong>
            ${proposed?`<small>Proposed · ${esc(label(proposed.type))} · ${esc(proposed.target)}</small>
                ${!proposed.eligible?`<p>${esc(proposed.blocked_reason || proposed.reason)}</p>`:""}`:""}
            ${reference(evidence,"Food")}
            ${proposed?.eligible?`<label>Supporting passage · ${esc(proposed.citations.map(b=>b.pid).join(", "))}
                <textarea data-found-passage readonly rows="5">${esc(proposed.passage)}</textarea></label>`:
                evidence.citations.map(b=>`<p>${esc(b.pid)} · ${esc(b.text)}</p>`).join("")}
            ${guide?`${reference(guide,"Dietary guidance")}<p>${esc(guide.pid)} · ${esc(guide.passage)}</p>`:""}
            ${proposed?`<button type="button" class="btn btn-outline" data-review-passage="${attr(proposed.id)}">Review evidence</button>`:
                `<small>${evidence.truncated?"The reader could only load part of the article. Choose a complete reference.":
                "This excerpt is for context only. Check the source and its administrator review date before rechecking the restriction."}</small>`}
        </div>`;
    }
    function fields() {
        const row=draft(), container=panel.querySelector("[data-food-fields]");
        container.innerHTML=links(row).map(l=>{
            const d=catalog()[l.id];
            const refs=[...new Set([...row.references,l.url].filter(Boolean))].filter(url=>/^https:\/\//i.test(url));
            const excerpt=l.excerpt, source=excerpt?.url || l.url;
            const caption=excerpt?.kind==="conflict"?"Source cautions against blanket avoidance":
                excerpt?.kind==="context"?"Background only":"Qualified guidance";
            const manual=excerpt && !row.reference_details?.[l.url]?.reviewed_at;
            const preview=passagePreview(row,l,d);
            const found=preview && l.evidence_state==="found" && !l.passage;
            return `<details data-food-item="${d.id}"><summary>${esc(d.name)} · ${esc(label(l.type))} · ${esc(linkStatus(l))}</summary>
                <small>${esc(d.terms.join(", "))} · ${l.ai_approved || l.type==="Pending"?"Admin library only":l.approved?"Approved":"Not approved"} · ${esc(l.ai_approved?l.ai_check.at.slice(0,10):l.last_reviewed || "No review date")}</small>
                ${l.association_proof?`<details><summary>Food association evidence</summary>
                    <a href="${attr(l.association_proof.url)}" target="_blank" rel="noopener noreferrer">${esc(l.association_proof.publisher)} ↗</a>
                    ${l.association_proof.citations.map(b=>`<p>${esc(b.pid)} · ${esc(b.text)}</p>`).join("")}
                    <small>This supports the food association. Dietary instructions are checked separately.</small></details>`:""}
                ${l.ai_approved?`<small data-ai-review>AI check · ${esc(l.ai_check.model)} · ${esc(l.ai_check.reason)}</small>`:""}
                <label>Restriction type<select data-link="type">${kinds(l.type)}</select></label>
                <label>Target type<select data-link="target">${targets(l.target)}</select></label>
                <label>Educational explanation<textarea data-link="explanation" maxlength="400" rows="2">${esc(l.explanation)}</textarea></label>
                <label>Supporting reference<select data-link="url"><option value="">${excerpt && !l.url?esc(excerpt.publisher)+" · Manual reference":"Choose a saved reference"}</option>
                    ${refs.map(url=>`<option value="${attr(url)}" ${l.url===url?"selected":""}>${esc(row.reference_details?.[url]?.title || url)}</option>`).join("")}</select></label>
                ${/^https:\/\//i.test(source)?`<a data-food-url href="${attr(source)}" target="_blank" rel="noopener noreferrer">${esc(excerpt?.title || l.proof?.publisher || "Open reference")} ↗</a>`:""}
                ${preview}
                ${found?"<details data-manual-passage><summary>Enter a different passage</summary>":""}
                <label>${found?"Manual passage":"Supporting passage"} <span data-citation>${esc(l.proof?.citations?.map(b=>b.pid).join(", ") || l.proof?.pid || "")}</span><textarea rows="${excerpt?5:3}" maxlength="8010" data-link="passage" placeholder="Paste an exact passage or attach reviewed evidence.">${esc(l.passage)}</textarea></label>
                ${excerpt?`<div class="hc-food-option" tabindex="-1" data-citation data-excerpt="${attr(excerpt.kind)}">
                    <strong>${caption} · Unverified</strong>
                    <p>${esc(excerpt.note)}</p>
                    ${/^https:\/\//i.test(excerpt.related)?`<a href="${attr(excerpt.related)}" target="_blank" rel="noopener noreferrer">Related guidance ↗</a>`:""}
                    ${excerpt.related_passage?`<p>${esc(excerpt.related_passage)}</p>`:""}
                    ${manual?"<small>For manual review only. Automatic checks require a reviewed reference.</small>":""}
                </div>`:""}
                ${l.proof?.qualification?`<small data-citation>Conditions and exceptions · ${esc(l.proof.qualification)}</small>`:""}
                ${l.proof?.guidance?`<a data-citation href="${attr(l.proof.guidance.url)}" target="_blank" rel="noopener noreferrer">Dietary instruction · ${esc(l.proof.guidance.publisher)} · ${esc(l.proof.guidance.pid)} ↗</a>`:""}
                ${row.active && l.status!=="Verified" && !d.archived && data.food.links[row.id]?.some(link=>link.id===l.id)?`<button type="button" data-attach-food="${attr(l.id)}">Attach Supporting Evidence</button>`:""}
                <small data-food-note ${manual?"hidden":""}>${!l.passage && l.target==="Allergen" && !l.approved?"Search saved references for the named allergen and any separate dietary guidance.":"For a free check, use one exact sentence from a reference with an administrator review date. Save the row first."}</small>
                <button type="button" data-check-saved="${d.id}" ${manual?"hidden":""}>${!l.passage && l.target==="Allergen" && !l.approved?"Find passages without AI":"Check saved passage"}</button>
                <small data-check-message aria-live="polite"></small>
                ${found?"</details>":""}
                ${matchesPanel(row,l)}
            </details>`;
        }).join("");
    }
    function details() {
        const row=draft(), items=pending(row.id);
        panel.innerHTML=`Food Restrictions${chips(row,true)}<div data-food-fields></div>
            <p>Open a food to check its type and evidence. Foods with a pending type stay in the admin library.</p>
            <div class="hc-actions"><button type="button" data-suggest-food ${!row.id || !row.active?"disabled":""}>Find Food Restrictions with AI</button>
            <button type="button" data-panel-queue>Review suggestions (${items.length})</button></div>`;
        fields();
        bind(panel);
    }
    panel.oninput=e=>{
        const input=e.target;
        if (!input.dataset.link) return;
        const card=input.closest("[data-food-item]"), l=editable().find(l=>l.id===card.dataset.foodItem);
        l[input.dataset.link]=input.value;
        l.approved=false;
        l.association_verified=!!l.association_proof && l.association_verified;
        l.ai_approved=false;
        delete l.evidence_state;
        const manual=card.querySelector("[data-manual-passage]");
        if(manual) manual.open=true;
        delete l.ai_check;
        card.querySelector("[data-ai-review]")?.remove();
        l.status="Additional evidence needed";
        card.querySelector("summary").textContent=catalog()[l.id].name+" · "+label(l.type)+" · "+l.status;
        card.querySelector("small").textContent="Edited draft · Needs review";
        card.querySelector("[data-passage-preview]")?.remove();
        if (["url","passage"].includes(input.dataset.link)) {
            if(l.excerpt) {
                delete l.excerpt;
                card.querySelector('[data-link="url"] option').textContent="Choose a saved reference";
                card.querySelectorAll("[data-check-saved],[data-food-note]").forEach(el=>el.hidden=false);
                card.querySelector("[data-food-url]")?.remove();
            }
            delete l.proof;
            card.querySelectorAll("[data-citation]").forEach(el=>el.remove());
        }
        if (input.dataset.link==="url") {
            card.querySelector("[data-food-url]")?.remove();
            l.passage=card.querySelector('[data-link="passage"]').value="";
        }
        panel.querySelector("[data-food-list]").innerHTML=tags(draft(),true);
    };
    function findEvidence(row,id) {
        foodBatch(row.id,{},null,"complete_food",{id,conditionName:row.name,name:catalog()[id].name});
    }
    function reviewFromEditor(id,initial="all") {
        // A clean editor would otherwise keep approval locked behind the queue.
        if (editor.querySelector("[data-unsaved]").hidden && !edit(draft(),data.records.find(r=>r.id===id))) {
            editor.querySelector("[data-cancel-details]").click();
        }
        openQueue(id,initial);
    }
    panel.onclick=async e=>{
        const button=e.target.closest("button");
        if (!button) return;
        if (button.hasAttribute("data-match")) return matchAction(button);
        const review=button.dataset.reviewPassage || (button.dataset.attachFood &&
            button.closest("[data-food-item]").querySelector("[data-review-passage]")?.dataset.reviewPassage);
        if (review) {
            reviewFromEditor(draft().id,pending(draft().id).some(p=>p.id===review && p.eligible)?"ready":"all");
            list.querySelector(`[data-food-proposal="${CSS.escape(review)}"]`)?.scrollIntoView({block:"nearest"});
        } else if (button.dataset.attachFood) {
            const row=draft(), id=button.dataset.attachFood;
            if(!editor.querySelector("[data-unsaved]").hidden || edit(row,data.records.find(r=>r.id===row.id))) {
                button.parentElement.querySelector("[data-check-message]").textContent="Apply changes and save this row first.";
                return;
            }
            editor.querySelector("[data-cancel-details]").click();
            findEvidence(row,id);
        } else if (button.dataset.checkSaved) {
            const row=draft(), message=button.nextElementSibling;
            if (!row.id || edit(row,data.records.find(r=>r.id===row.id))) {
                message.textContent="Apply changes and save this row before checking the passage.";
                return;
            }
            button.disabled=true;
            message.textContent="Checking the original article…";
            try {
                await request("check_saved",{id:button.dataset.checkSaved,condition:row.id});
                if (editor.open && draft()===row) {
                    const rid=button.dataset.checkSaved, card=button.closest("[data-food-item]");
                    if (pending(row.id).some(p=>p.current?.id===rid && !p.general)) reviewFromEditor(row.id);
                    else if (data.food.passage_previews?.[row.id]?.[rid]) {
                        const current=editable().find(l=>l.id===rid);
                        card.querySelector("[data-passage-preview]")?.remove();
                        card.querySelector('[data-link=passage]').closest("label").insertAdjacentHTML("beforebegin",passagePreview(row,current,catalog()[rid]));
                        card.querySelector("[data-passage-preview]")?.scrollIntoView({block:"nearest"});
                        message.textContent="Source context found. Review the excerpt above.";
                    } else message.textContent="No matching passage found. Check the source or choose another reference.";
                }
            } catch(error) { message.textContent=error.message; }
            finally { button.disabled=false; }
        } else if (button.hasAttribute("data-suggest-food")) foodBatch(draft().id,{},null,"complete_food");
        else if (button.hasAttribute("data-panel-queue")) reviewFromEditor(draft().id);
        else if (button.closest("[data-food-chips]")) click(button);
    };

    const content=find("[data-content-queue]"), foodButton=find("[data-review-food]"), contentButton=find("[data-review-content]");
    const matchButton=find("[data-review-matches]");
    const classButton=find("[data-review-class]"), classifications=find("[data-class-queue]");
    const classes=createRestrictionClassifications({page,data,request,repaint,foodBatch,locked,kinds,targets,
        types,targetTypes,label,switchQueue});
    let scope="", saving=false;
    function updateCount() {
        classButton.textContent=`Restriction Classifications (${data.food.classifications.length})`;
        foodButton.textContent=`Food restrictions (${data.food.queue.length} open)`;
        matchButton.textContent=`Ingredient matches (${pendingMatches().length} pending)`;
    }
    function switchQueue(showFood) {
        content.hidden=!!showFood;
        list.hidden=showFood!==true && showFood!=="matches";
        matchButton.setAttribute("aria-pressed",String(showFood==="matches"));
        find("[data-allergen-results]").hidden=showFood!=="allergens";
        find("[data-review-allergens]").setAttribute("aria-pressed",String(showFood==="allergens"));
        classifications.hidden=showFood!=="class";
        classButton.setAttribute("aria-pressed",String(showFood==="class"));
        foodButton.setAttribute("aria-pressed",String(showFood===true));
        contentButton.setAttribute("aria-pressed",String(!showFood));
    }
    function openQueue(id="",initial="all") {
        scope=id;
        filter=initial;
        evidenceFor=null;
        collapsed.clear();
        queue.scrollTop=0;
        contentButton.hidden=editor.open;
        switchQueue(initial==="matches"?"matches":true);
        drawQueue();
        if (!queue.open) queue.showModal();
    }
    let filter="all", evidenceFor=null;
    const collapsed=new Set();
    const filters={
        all:["All open",p=>!p.closed],
        ai:["General AI suggestions",p=>p.general && !p.closed],
        aiSaved:["AI approval history",p=>p.general && p.closed==="saved" && p.ai_approved],
        reviewed:["AI review decisions",p=>p.closed && p.ai_resolution],
        linked:["Already linked",p=>p.closed==="linked"],
        ready:["Ready to approve",p=>p.eligible],
        found:["Found evidence awaiting approval",p=>p.eligible && p.citations?.length && p.current?.evidence_state==="found"],
        flags:["Can change to Individual consideration",p=>p.review_option],
        individual:["Review individually",p=>!p.general && !p.closed && !p.eligible && !p.can_resolve],
        missing:["Additional evidence needed",p=>p.status==="Additional evidence needed" && !p.duplicate && !p.preserved],
        conflict:["Conflicting evidence",p=>p.status==="Conflicting evidence"],
        drafts:["Drafts",p=>p.draft],
        approvedDrafts:["Approved drafts",p=>p.approved_draft],
        stale:["Out of date",p=>p.status==="Review out of date"],
        issues:["Remaining issues",p=>!p.general && !p.closed && !p.eligible],
        saved:["Saved in library",p=>p.closed==="saved"],
        dismissed:["Dismissed",p=>p.closed==="dismissed"]
    };
    const allItems=()=>[...data.food.queue,...(data.food.history || [])].filter(p=>!scope || p.condition===scope);
    // Only navigate to evidence already visible to this administrator. Never
    // broaden a queue action to other conditions or similarly named foods.
    const relatedEvidence=idea=>pending(idea.condition).filter(p=>!p.general &&
        ConditionLibrary.key(p.name)===idea.blocked_food_key);
    const inView=()=>evidenceFor?relatedEvidence(evidenceFor):allItems().filter(filters[filter][1]);
    const actions={
        accept_all:["Accept All Eligible",p=>p.eligible&&!p.review_sources,"No restrictions eligible for bulk approval in this view."],
        save_all:["Save All as Draft",p=>p.can_draft,"No new suggestions can be drafted in this view."],
        publish_all:["Accept All Approved Drafts",p=>p.approved_draft&&!p.review_sources,"Choose Approve for Later on a verified suggestion first."],
        revalidate_all:["Revalidate All Suggestions",p=>p.can_recheck,"No current suggestions to recheck."],
        resolve_all:["Resolve All Evidence Gaps",p=>p.can_resolve,"No searchable evidence gaps in this view."]
    };
    const lockedMessage="Save or cancel row edits and close the condition editor before publishing.";
    function button(action,label,reason="",primary=false) {
        return `<button type="button" data-act="${action}" ${primary?'class="hc-primary"':""}
            ${reason?`disabled title="${attr(reason)}" aria-description="${attr(reason)}"`:""}>${esc(label)}</button>`;
    }
    function aiProposal(p,reason,original=false) {
        const check=p.ai_check, revision=check?.revision, second=p.revision_check;
        const correction=second?.revision || revision || p;
        const pendingDecision=second && second.decision!=="Endorse";
        const evidence=!p.closed && p.blocked_food_key?relatedEvidence(p):[];
        const saved=p.linked_id && data.food.links[p.condition]?.find(l=>l.id===p.linked_id);
        const verdict={Endorse:"AI endorsed unchanged", Revise:"AI suggests a revision", Uncertain:"AI is uncertain"};
        const save=p.can_revise_ai?button("save_ai_revision",p.can_approve_ai?"Save AI-approved correction":"Save revision as unverified",reason):
            p.can_save_ai?button("save_ai",p.can_approve_ai?"Save as AI approved":"Save as unverified",reason):"";
        return `<article data-food-proposal="${attr(p.id)}">
            ${saved?`<div class="hc-food-option"><strong>Already saved · ${esc(catalog()[saved.id].name)} · ${esc(label(saved.type))} · ${esc(saved.target)}</strong>
                <p>${esc(saved.explanation)}</p><small>${esc(linkStatus(saved))}. No action needed on this suggestion.</small></div>
                <details><summary>Original AI suggestion · Not applied</summary>`:""}
            <div class="hc-food-heading"><strong>${esc(p.name)} · ${esc(label(p.type))}</strong>
                <span>${p.kept_correction?"Admin correction · Unverified":p.ai_approved?aiLabel:"General AI · Unverified"}${original?"":p.closed==="saved"?" · Saved":p.closed==="dismissed"?" · Dismissed":""}</span></div>
            <small>${esc(p.target)} · ${p.edited_from?"Administrator correction":esc(p.model)}</small><p>${esc(p.explanation)}</p>
            ${p.kept_correction?`<p>You kept your correction. No further action is needed.</p>
                <details><summary>AI review history · Changes not applied</summary>`:""}
            ${check?`<div class="hc-food-option"><strong>${verdict[check.decision]}</strong>
                <p>${esc(check.reason)}</p>
                ${revision?`<strong>${p.saved_revision?"Saved revision":"Proposed revision"} · ${esc(label(revision.type))} · ${esc(revision.target)}</strong>
                    <p>${esc(revision.explanation)}</p>`:""}
                ${check.decision==="Uncertain"?"<small>Seek supporting evidence before saving this restriction.</small>":""}
            </div>`:""}
            ${second?`<div class="hc-food-option" data-second-check="${pendingDecision?"review":"endorsed"}">
                <strong>${pendingDecision?"Second check · Needs individual review":"Second check · Correction endorsed"}</strong>
                <p>${esc(second.reason)}</p>
                ${second.revision?`<strong>Further change requested · ${esc(label(second.revision.type))} · ${esc(second.revision.target)}</strong>
                    <p>${esc(second.revision.explanation)}</p>`:""}
                ${pendingDecision && !p.closed && p.search_name && !reason?"<small>AI did not endorse the correction. You can edit it for a fresh check or look for supporting references.</small>":""}
            </div>`:""}
            ${p.kept_correction?"</details>":""}
            ${p.can_keep_correction?`<div class="hc-food-option" data-keep-correction>
                <strong>${p.repeated_classification?"AI checks disagree":"Keep your correction without another AI check"}</strong>
                ${p.repeated_classification?`<p>AI switched between ${esc(label(revision.type))} and ${esc(label(p.type))}. We paused further checks for this version.</p>`:""}
                <p>Keep <strong>${esc(p.name)} · ${esc(label(p.type))}</strong> with your wording as unverified in the admin library. This closes the suggestion without changing personal food rules.</p>
                ${button("keep_correction","Keep my correction",reason,true)}
            </div>`:""}
            ${p.search_name && !p.repeated_classification?`<details data-edit-idea><summary>Correct suggestion</summary>
                <label>Food or nutrient<input data-proposed-name maxlength="80" value="${attr(p.search_name)}"></label>
                <label>Classification<select data-proposed-type>${kinds(correction.type)}</select></label>
                <label>Target type<select data-proposed-target>${targets(correction.target)}</select></label>
                <label>Explanation<textarea rows="3" maxlength="400">${esc(correction.explanation)}</textarea></label>
                <small>Review the suggested wording. Saving puts your correction in the queue for a new check. No AI call or approval yet.</small>
                ${button("correct_ai","Save correction for review",reason)}
            </details>`:""}
            ${p.candidates?.length?`<small>Possible ingredient matches · ${esc(p.candidates.map(i=>i.name).join(", "))}</small>`:""}
            ${saved?"</details>":""}
            ${p.closed?"":`${reason?`<p class="hc-food-reason">${esc(reason)}</p>`:""}
            <div class="hc-food-buttons">
                ${evidence.length?button("related_evidence","Review supporting evidence","",true):""}
                ${p.can_check_revision?button("check_ai_revision","Check correction with AI",reason,!p.can_keep_correction):""}${save}
                ${p.search_name?button("ai_evidence","Find dietary references",reason):""}
                ${button("dismiss_ai","Dismiss suggestion")}</div>`}
        </article>`;
    }
    function proposal(p) {
        if (p.closed && p.ai_resolution) {
            const decision=p.ai_resolution, kept=decision.action==="kept";
            const status=kept?"Saved · Unverified · Admin only":
                decision.action==="duplicate"?"Dismissed · Duplicate":"Dismissed · Unsupported";
            const original=originalProposal(p,true);
            return `<article data-ai-resolution="${attr(decision.action)}">
                <div class="hc-food-heading"><strong>${esc(p.name)} · ${esc(label(kept?decision.type:p.type))}</strong>
                    <span>${status}</span></div>
                <p>${esc(decision.reason)}</p>
                <details><summary>Original suggestion</summary>${original}</details></article>`;
        }
        return originalProposal(p,false);
    }
    function originalProposal(p,original) {
        const reason=p.blocked_reason || (locked()?lockedMessage:"");
        if(p.general) return aiProposal(p,reason,original);
        const status=original?"Original proposal":p.closed?(p.closed==="saved"?"Approved and saved":"Dismissed"):
            p.preserved?"Already saved":p.duplicate?"Duplicate":p.eligible?
            (p.approved_draft?"Approved draft":p.draft?"Draft · Ready to approve":"Ready to approve"):
            (p.draft?"Draft · ":"")+p.status;
        const evidence=`<details class="hc-food-proof" ${p.review_sources&&!p.closed?"open":""}><summary>View Supporting Evidence</summary>
            <a href="${attr(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.publisher)} · ${esc(p.title || p.url)} ↗</a>
            ${(p.citations || [{pid:p.pid,text:p.passage}]).map(b=>`<blockquote>${esc(b.pid)} · ${esc(b.text)}</blockquote>`).join("")}
            ${p.guidance?`<a href="${attr(p.guidance.url)}" target="_blank" rel="noopener noreferrer">Dietary instruction · ${esc(p.guidance.publisher)} · ${esc(p.guidance.title)} ↗</a>
                <blockquote>${esc(p.guidance.pid)} · ${esc(p.guidance.passage)}</blockquote>`:""}
            ${p.conflict_evidence?`<a href="${attr(p.conflict_evidence.url)}" target="_blank" rel="noopener noreferrer">Conflicting passage ↗</a>
                <blockquote>${esc(p.conflict_evidence.pid)} · ${esc(p.conflict_evidence.passage)}</blockquote>`:""}
            ${p.original && p.original.explanation!==p.explanation?`<small>Previous evidence · ${esc(p.original.explanation)}</small>`:""}
            </details>`;
        const info=`<div class="hc-food-heading"><strong>${esc(p.name)} · ${esc(label(p.type))}</strong>
            <span data-ready="${!!(p.eligible || (!original && p.closed==="saved"))}">${esc(status)}</span></div>
            <small>${esc(p.target || "Ingredient")}${p.basis && !p.review_option?" · "+esc(p.basis):""} · ${esc(p.publisher)} · ${esc(p.pid)}</small>`;
        if(p.closed) return `<article>${info}<p>${esc(p.explanation)}</p>${evidence}</article>`;
        return `<article data-food-proposal="${attr(p.id)}">
            ${info}
            ${p.normalization?`<small>${esc(p.normalization)}</small>`:""}
            ${p.eligible?`<small>Supporting reference identified · ${esc(p.reason)}</small>`:""}
            ${p.review_sources?`<p>Review each cited passage before attaching this evidence.${p.can_attach?"":" This restriction needs individual approval."}</p>`:""}
            ${p.current?`<small>Current · ${esc(label(p.current.type))} · ${esc(p.current.target || "Ingredient")} · ${esc(p.current.explanation || "Already associated")}</small>`:""}
            <p class="hc-food-quote">${esc(p.explanation)}</p>
            ${p.qualification && p.qualification!==p.explanation?`<details><summary>Full guidance</summary><p>${esc(p.qualification)}</p></details>`:""}
            ${p.review_option?`<div class="hc-food-option"><p>${esc(p.review_option)} The passage does not establish a general ${esc(label(p.type))} rule.</p>
                ${button("review_flag","Change to Individual consideration")}<small>Flags matches for review. No automatic exclusion or publication.</small></div>`:
                p.blocked_reason?`<p class="hc-food-reason">${esc(p.blocked_reason)}</p>`:""}
            ${p.eligible && p.type==="Review"?"<p>Individual consideration only flags matches. It does not exclude foods.</p>":""}
            ${p.origin==="discovered"?"<p>New dietary source. Review the article before approving this restriction.</p>":""}
            ${evidence}
            <small>Matching terms · ${esc(p.terms.join(", "))} · ${p.model?"AI suggestion":"Source evidence check"}</small>
            ${p.candidates?.length?`<small>Possible ingredient matches · ${esc(p.candidates.map(i=>i.name+" ("+i.kind+")").join(", "))}. Approve matches separately.</small>`:""}
            ${p.approved_draft || p.guidance || p.status==="Review out of date"?"":`<details><summary>Edit Suggestion</summary>
                <label>Restriction name<input data-proposed-name value="${attr(p.name)}" maxlength="80"></label>
                <label>Classification<select data-proposed-type>${kinds(p.type)}</select></label>
                <label>Target type<select data-proposed-target>${targets(p.target)}</select></label>
                <label>Exact supporting sentence<textarea data-proposed-text maxlength="400">${esc(p.explanation)}</textarea></label>
                ${button("edit","Check and Update Suggestion")}</details>`}
            <div class="hc-food-buttons">
                ${button("accept",p.current && p.eligible?"Attach Supporting Evidence":"Accept and Save",reason,p.eligible)}
                ${p.current && !p.eligible?button("review_ai","Review with General AI",locked()?lockedMessage:""):""}
                ${p.can_draft?button("save_draft","Save as Draft"):""}
                ${p.eligible&&!p.approved_draft&&!p.review_sources?button("stage","Approve for Later"):""}
                ${p.can_recheck?button("revalidate","Revalidate"):""}
                ${p.can_resolve?button("resolve","Find Stronger Evidence"):""}
                ${p.draft?button("unstage","Return to Suggestions"):""}
                ${button("dismiss","Dismiss")}
            </div>
        </article>`;
    }
    function reviewAttachments(items) {
        const selected=items.filter(p=>p.can_attach);
        if(!selected.length || locked()) return;
        // Share only identical passages from the same version of the same page.
        const sourceKey=ref=>ref && [ref.url,ref.source_hash,ref.citations.map(b=>[b.pid,b.text])];
        const groups=new Map();
        const pages=new Set();
        for(const p of selected) {
            pages.add(p.url);
            if(p.guidance) pages.add(p.guidance.url);
            const key=JSON.stringify([sourceKey(p),sourceKey(p.guidance),p.explanation,p.qualification]);
            if(!groups.has(key)) groups.set(key,[]);
            groups.get(key).push(p);
        }
        const guide=selected[0].guidance;
        const shared=guide && selected.every(p=>JSON.stringify(sourceKey(p.guidance))===JSON.stringify(sourceKey(guide)));
        const passage=ref=>`<a href="${attr(ref.url)}" target="_blank" rel="noopener noreferrer">${esc(ref.publisher)} · ${esc(ref.title || ref.url)} ↗</a>
            ${ref.citations.map(b=>`<blockquote>${esc(b.pid)} · ${esc(b.text)}</blockquote>`).join("")}`;
        const choice=p=>`<label class="hc-check"><input type="checkbox" checked data-attach-id="${attr(p.id)}">
            <span><strong>${esc(data.records.find(r=>r.id===p.condition).name)}</strong> · ${esc(p.name)} · ${esc(label(p.type))} · ${esc(p.target || "Ingredient")}</span></label>`;
        list.innerHTML=`<div class="hc-food-heading">
            <strong>Review supporting evidence · ${selected.length} restriction${selected.length===1?"":"s"} · ${pages.size} source${pages.size===1?"":"s"}</strong>
            ${button("back_to_queue","Back to queue")}</div>
            <p>This includes collapsed groups in “${esc(filters[filter][0])}”. Uncheck any restriction to leave it pending.</p>
            ${shared?`<div class="hc-food-option" data-shared-guidance><strong>Dietary guidance for all selected foods</strong>${passage(guide)}</div>`:""}
            ${[...groups.values()].map(group=>{
                const p=group[0];
                return `<article data-attach-group>${group.map(choice).join("")}
                    ${passage(p)}
                    ${p.guidance && !shared?`<strong>Dietary guidance</strong>${passage(p.guidance)}`:""}
                    ${p.explanation && !(p.guidance || p).passage?.includes(p.explanation)?`<p>${esc(p.explanation)}</p>`:""}
                    ${p.qualification && p.qualification!==p.explanation?`<p>${esc(p.qualification)}</p>`:""}
                </article>`;
            }).join("")}
            <div data-attach-confirm="${attr(data.food.revision)}">
                <p>By approving, you confirm you reviewed the selected passages. We’ll recheck each source and save the evidence and cited explanations to the shared library. Ingredient matches require separate approval. Personal rules stay unchanged.</p>
                <div class="hc-food-buttons">${button("attach_all",`Approve and attach (${selected.length})`,"",true)}${button("back_to_queue","Cancel")}</div>
            </div>
            <div data-food-message role="status" aria-live="polite"></div>`;
        queue.scrollTop=0;
        list.querySelector('[data-act="back_to_queue"]').focus({preventScroll:true});
    }
    function drawQueue(message="") {
        if(filter==="matches") {
            list.innerHTML=matchQueue(message);
            return;
        }
        if(evidenceFor) {
            const related=relatedEvidence(evidenceFor);
            if(related.length) {
                const condition=data.records.find(r=>r.id===evidenceFor.condition)?.name;
                list.innerHTML=`<div class="hc-food-heading"><strong>${esc(condition)} · ${esc(evidenceFor.name)}</strong>
                    ${button("back_to_idea","Back to suggestions")}</div>
                    <p>Review the source separately from the AI suggestion. Changing the draft leaves it unpublished until you accept and save it.</p>
                    <div data-food-message role="status" aria-live="polite">${esc(message)}</div>
                    ${related.map(proposal).join("")}`;
                return;
            }
            evidenceFor=null;
        }
        const all=allItems(), items=inView(), open=all.filter(filters.all[1]);
        const groups=new Map();
        for(const item of items) {
            if(!groups.has(item.condition)) groups.set(item.condition,[]);
            groups.get(item.condition).push(item);
        }
        const ready=items.filter(filters.ready[1]).length, issues=items.filter(filters.issues[1]).length;
        const attachable=items.filter(p=>p.can_attach).length;
        const ideas=items.filter(filters.ai[1]), unchecked=ideas.filter(p=>p.can_check_ai).length;
        const savable=ideas.filter(p=>p.can_check_ai && p.can_save_ai).length;
        const endorsed=ideas.filter(p=>p.can_approve_ai).length;
        const corrections=ideas.filter(p=>p.can_check_revision).length;
        const manual=ideas.length-endorsed-unchecked-corrections;
        const saveReason=locked()?lockedMessage:"";
        const fresh=items.some(p=>p.can_recheck && !p.rechecked), flags=items.filter(filters.flags[1]).length;
        const individual=items.filter(filters.individual[1]).length;
        const gaps=items.filter(p=>p.can_resolve && !p.review_option).length;
        const guidance=fresh?"Revalidate to check the saved evidence with the latest rules. Drafts remain private until approved.":
            flags?`${flags} can change to Individual consideration. This flags foods for discussion without excluding them.${gaps?` ${gaps} more ${gaps===1?"needs":"need"} stronger evidence.`:""}`:
            items.some(p=>p.can_resolve)?"The saved passages were checked. Find stronger evidence, edit the suggestion or dismiss it.":
            "Check the reason on each card. Dismissing a suggestion leaves saved restrictions unchanged.";
        const history=["saved","dismissed","aiSaved","linked","reviewed"].includes(filter);
        const buttons=Object.entries(actions).map(([key,[label,test,empty]])=>{
            const n=items.filter(test).length;
            if(!n) return "";
            const reason=!n?empty:locked() && ["accept_all","publish_all"].includes(key)?lockedMessage:"";
            return button(key,`${label} (${n})`,reason,ready?key==="accept_all":fresh?key==="revalidate_all":!flags && key==="resolve_all");
        });
        list.innerHTML=`<div class="hc-food-heading">
            <div>${history || filter==="ai"?`<strong>${filters[filter][0]} (${items.length})</strong>`:
                `<strong>${ready} ready to approve</strong> · ${issues} ${issues===1?"needs":"need"} review`}
                ${ideas.length && filter!=="ai"?` · ${ideas.length} AI suggestions`:""}
                <small>Queue total · ${open.length} open · ${open.filter(filters.drafts[1]).length} drafts · ${open.filter(filters.approvedDrafts[1]).length} approved drafts</small></div>
            <label>Show<select data-food-filter>${Object.entries(filters).map(([key,[label,test]])=>
                `<option value="${key}" ${key===filter?"selected":""}>${label} (${all.filter(test).length})</option>`).join("")}</select></label>
            </div>
            ${ideas.length?`<div class="hc-food-option"><strong>General AI · Admin library only</strong>
                <p>AI revisions need a second check for AI approval. This does not verify sources or change personal food rules.</p>
                ${filter==="ai"?`<div class="hc-food-buttons">
                    ${endorsed?button("approve_ai_all",`Save AI approved (${endorsed})`,saveReason,true):""}
                    ${unchecked?button("check_ai_all",`Check and approve with AI (${unchecked})`,saveReason,!endorsed):""}
                    ${corrections>1?button("check_revisions_all",`Check all corrections (${corrections})`,saveReason,!endorsed && !unchecked):""}
                    ${savable?button("save_ai_all",`Save unchecked as unverified (${savable})`,saveReason):""}
                </div>
                ${manual?`<small>${manual} ${manual===1?"item needs":"items need"} individual review. See the reasons below.</small>`:""}
                ${saveReason?`<small>${saveReason}</small>`:""}`:
                    button("ai",`Review AI suggestions (${ideas.length})`,"",true)}</div>`:""}
            ${!open.length || history || filter==="ai" || (ideas.length && ideas.length===items.length)?"":`<div class="hc-food-tools">
                <div class="hc-food-buttons">
                    ${attachable?button("preview_attach",`Attach Supporting Evidence for All (${attachable})`,saveReason,true):""}
                    ${buttons[0]}
                    ${individual && individual<items.length?button("individual",`Review Individually (${individual})`):""}
                    ${buttons.slice(1).some(Boolean)?`<details data-food-tools><summary>Drafts and evidence</summary>
                        <div class="hc-food-buttons">${buttons.slice(1).join("")}</div>
                        <small>Rechecking saved passages is free. Evidence searches show a cost preview.</small></details>`:""}
                </div>
                ${attachable?"<small>Review the passages and choose which existing restrictions to approve, including collapsed groups in this view.</small>":
                    ready?"<small>Approval includes eligible items in collapsed groups in this view.</small>":""}
                ${locked()?`<small>${lockedMessage}</small>`:""}
                </div>
            ${!ready && issues?`<p>${guidance}</p>`:""}
            <div class="hc-food-buttons">
                ${flags && filter!=="flags"?button("flags",`Show individual options (${flags})`,"",!ready && !fresh):""}
                ${flags && filter==="flags"?button("review_flag_all",`Change All to Individual consideration (${flags})`,"",true):""}
            </div>
            ${flags && filter==="flags"?"<small>Prepares private drafts for these suggestions, including collapsed groups. Review them before saving to the library.</small>":""}
            <details class="hc-food-help"><summary>How drafts and approvals work</summary>
                <p>Save as Draft keeps a suggestion private, even while it needs evidence. Approve for Later prepares a verified draft for Accept All Approved Drafts.</p>
                <p>Accept and Save, Attach Supporting Evidence and Accept All Eligible save to the shared library after a source check. Personal rules stay unchanged.</p>
                ${Object.values(actions).filter(([,test])=>!items.some(test)).map(([label,,why])=>`<small>${label} · ${why}</small>`).join("")}
            </details>`}
            <div data-food-message role="status" aria-live="polite">${esc(message)}</div>
            ${!ready && !history && open.some(filters.ready[1])?button("ready",`Show Ready to Approve (${open.filter(filters.ready[1]).length})`):""}
            ${(filter==="all" || message) && filter!=="issues" && open.some(filters.issues[1])?button("issues",`View Remaining Issues (${open.filter(filters.issues[1]).length})`):""}
            ${!open.length && filter==="all" && all.some(filters.reviewed[1])?
                `<p>All food restriction suggestions have been reviewed. Saved AI decisions remain unverified in the admin library.</p>
                ${button("reviewed","View AI review decisions")}`:
                items.length?"":"<p>No food restriction suggestions or drafts in this view.</p>"}
            ${[...groups].map(([cid,rows])=>`<details data-food-group="${attr(cid)}" ${collapsed.has(cid)?"":"open"}>
                <summary>${esc(data.records.find(row=>row.id===cid)?.name || "Inactive condition")} (${rows.length})</summary>
                ${rows.map(proposal).join("")}</details>`).join("")}`;
    }
    list.addEventListener("toggle",e=>{
        const id=e.target.dataset.foodGroup;
        if(id) e.target.open?collapsed.delete(id):collapsed.add(id);
    },true);
    list.onchange=e=>{
        if(e.target.matches("[data-attach-id]")) {
            const count=list.querySelectorAll("[data-attach-id]:checked").length;
            const submit=list.querySelector('[data-act="attach_all"]');
            submit.textContent=`Approve and attach (${count})`;
            submit.disabled=!count;
            return;
        }
        if(!e.target.matches("[data-food-filter]")) return;
        filter=e.target.value;
        drawQueue();
        list.querySelector("[data-food-filter]").focus();
    };
    list.onclick=async e=>{
        const match=e.target.closest("[data-match]");
        if (match && !saving) return matchAction(match);
        const b=e.target.closest("[data-act]");
        if (!b || saving) return;
        const action=b.dataset.act, card=b.closest("[data-food-proposal]");
        if(action==="preview_attach") return reviewAttachments(inView());
        if(action==="back_to_queue") {
            drawQueue();
            queue.scrollTop=0;
            list.querySelector('[data-act="preview_attach"]')?.focus({preventScroll:true});
            return;
        }
        if(action==="back_to_idea") {
            const id=evidenceFor.id;
            evidenceFor=null;
            drawQueue();
            const prior=list.querySelector(`[data-food-proposal="${CSS.escape(id)}"]`);
            (prior?.querySelector('[data-act="related_evidence"]') || list.querySelector("[data-food-filter]")).focus();
            return;
        }
        if(["issues","ready","flags","individual","ai","reviewed"].includes(action)) { filter=action; collapsed.clear(); drawQueue(); queue.scrollTop=0; return; }
        const attaching=action==="attach_all";
        const checked=attaching && new Set([...list.querySelectorAll("[data-attach-id]:checked")].map(el=>el.dataset.attachId));
        if(attaching && (locked() || data.food.revision!==b.closest("[data-attach-confirm]").dataset.attachConfirm)) {
            drawQueue(locked()?lockedMessage:"The queue changed. Review the current passages before approving.");
            queue.scrollTop=0;
            return;
        }
        const bulk=attaching?["",p=>p.can_attach && checked.has(p.id)]:
            action==="approve_ai_all"?["",p=>p.can_approve_ai]:
            action==="check_revisions_all"?["",p=>p.can_check_revision]:
            ["save_ai_all","check_ai_all"].includes(action)?["",p=>p.can_check_ai && (action==="check_ai_all" || p.can_save_ai)]:
            action==="review_flag_all"?filters.flags:actions[action], items=inView();
        const selected=bulk?items.filter(bulk[1]):items.filter(p=>p.id===card?.dataset.foodProposal);
        const ids=selected.map(p=>p.id);
        if (!ids.length) return;
        if(action==="related_evidence") {
            evidenceFor=selected[0];
            drawQueue();
            queue.scrollTop=0;
            list.querySelector('[data-act="back_to_idea"]').focus({preventScroll:true});
            return;
        }
        if(action==="review_ai") {
            queue.close();
            const item=selected[0];
            foodBatch(item.condition,{},null,"classify",{id:item.current.id,conditionName:data.records.find(r=>r.id===item.condition).name,name:item.name});
            return;
        }
        if(action==="ai_evidence") {
            const item=selected[0];
            queue.close();
            foodBatch(item.condition,{},null,"complete_food",{ideaId:item.id,name:item.name,
                searchName:item.search_name,conditionName:data.records.find(r=>r.id===item.condition).name});
            return;
        }
        if(["check_ai_all","check_ai_revision","check_revisions_all"].includes(action)) {
            queue.close();
            foodBatch(scope,{},ids,"general");
            return;
        }
        const publish=["accept","accept_all","publish_all"].includes(action);
        const resolve=["resolve","resolve_all"].includes(action);
        const count=ids.length+" restriction"+(ids.length===1?"":"s");
        const range=bulk?` This includes collapsed groups in “${filters[filter][0]}”. ${items.length-ids.length} skipped.`:"";
        const reviewSources=publish && selected.some(p=>p.review_sources);
        const question=reviewSources?"Have you reviewed each cited passage and approved this evidence for the saved restriction?":
            `Recheck sources and save ${count} to the shared library?${range}`;
        if(publish && (locked() || !confirm(question+" Ingredient matches require separate approval. Personal rules stay unchanged."))) return;
        if(action==="save_all" && !confirm(`Keep ${count} as private drafts?${range} Nothing will be published.`)) return;
        const saveAI=["save_ai","save_ai_all","approve_ai_all","save_ai_revision"].includes(action);
        const keep=action==="keep_correction";
        if(keep) {
            const p=selected[0], condition=data.records.find(r=>r.id===p.condition).name;
            if(locked() || !confirm(`Keep your correction for ${condition} and close this suggestion?\n\n${p.name} · ${label(p.type)} · ${p.target}\n${p.explanation}\n\nSaved as unverified in the admin library only. No AI call, approval or personal rule changes.`)) return;
        }
        const aiChoice=action==="save_ai_revision"?"the proposed revision":count;
        const aiStatus=saveAI && selected.every(p=>p.can_approve_ai)?"AI approved":"unverified";
        if(saveAI && (locked() || !confirm(`Save ${aiChoice} as ${aiStatus} in the admin library?${range} No source verification or personal rule changes.`))) return;
        if((action==="dismiss" || action==="dismiss_ai") && !confirm("Dismiss this suggestion? It will move to Dismissed.")) return;
        if(action==="review_flag" && !confirm(`Change “${selected[0].name}” from ${selected[0].type} to Individual consideration? This creates a private discussion flag. It does not exclude any foods or publish anything.`)) return;
        if(action==="review_flag_all") {
            const conditions=new Set(selected.map(p=>p.condition)).size;
            if(!confirm(`Change ${count} across ${conditions} condition${conditions===1?"":"s"} to Individual consideration?${range} These will be private drafts. Nothing will be excluded, approved or published.`)) return;
        }
        const props=bulk?{ids,confirmed:true}:{id:ids[0],confirmed:true};
        if(reviewSources || attaching) props.reviewed_sources=true;
        if (action==="edit" || action==="correct_ai") Object.assign(props,{name:card.querySelector("[data-proposed-name]").value,
            type:card.querySelector("[data-proposed-type]").value,target:card.querySelector("[data-proposed-target]").value,explanation:card.querySelector("textarea").value});
        const status=list.querySelector("[data-food-message]");
        saving=list.inert=true;
        status.textContent=keep?"Saving your correction…":"Checking evidence…";
        try {
            if(resolve) await request("revalidate_all",{ids,confirmed:true});
            else await request(action,props);
            repaint();
            const {processed,changed,saved,skipped}=data.food.summary;
            const updated=data.food.queue.filter(p=>ids.includes(p.id));
            // Never expand a bulk action to unrelated ready drafts on the next click.
            if(action==="review_flag_all" && updated.every(p=>p.eligible) &&
               !allItems().some(p=>p.eligible && !ids.includes(p.id))) {
                filter="ready";
                collapsed.clear();
            }
            if(resolve) {
                const remaining=updated.filter(p=>p.can_resolve).map(p=>p.id);
                if(remaining.length) {
                    queue.close();
                    foodBatch(null,{},remaining);
                    return;
                }
            }
            if(action==="correct_ai") filter="ai";
            const summary=action==="correct_ai"?"Correction queued. Choose Check and approve with AI to preview a fresh check.":
                keep?`Saved ${selected[0].name} · ${label(selected[0].type)} as unverified. Suggestion closed. No AI call.`:
                saveAI?`Saved ${saved} as ${aiStatus}. Personal food rules are unchanged.`:
                attaching?`Attached evidence to ${saved} restriction${saved===1?"":"s"}.${skipped.length?` ${skipped.length} skipped.`:""}`:
                publish?`Saved ${saved} to the shared library.`:
                action==="review_flag_all"?`Changed ${changed} to Individual consideration. Check the private drafts before saving. Nothing was published.`:
                action==="review_flag"?"Changed to Individual consideration. Check the draft before accepting and saving.":
                resolve || action.startsWith("revalidate")?`Rechecked ${processed} · ${changed} updated · ${updated.filter(p=>p.eligible).length} ready to approve. No AI calls.`:
                action.startsWith("save")?`${processed} saved as private drafts.`:
                action==="stage"?"Approved draft ready. Review before saving.":"Queue updated.";
            drawQueue([summary,...skipped].join(" "));
            list.querySelector("[data-food-message]").scrollIntoView({block:"center"});
        } catch(error) { status.textContent=error.message; status.scrollIntoView({block:"center"}); }
        finally { saving=list.inert=false; }
    };
    foodButton.onclick=()=>openQueue();
    matchButton.onclick=()=>openQueue("","matches");
    createAllergenScan({page,ingredientLink,switchQueue,startDraft(group) {
        if(locked()) throw new Error("Save or cancel the current edit before starting another draft.");
        if(data.records.some(row=>[row.name,...row.aliases].some(n=>ConditionLibrary.key(n)===ConditionLibrary.key(group.name))))
            throw new Error("This name already exists. Check aliases and archived conditions.");
        if(!begin(null)) return;
        queue.close();
        openDetails("description",{name:group.name,kind:"Food allergy",category:"Food allergens",
            references:group.draft_url?[group.draft_url]:[]});
    }});
    contentButton.onclick=()=>switchQueue(false);
    queue.addEventListener("close",()=>{ switchQueue(false); contentButton.hidden=false; });
    find("[data-food-batch]").onclick=()=>foodBatch(null,{},null,"complete_food");
    updateCount();
    return {links,terms,values,matches,chips,hasMore,bind,edit,details,click,refresh,openQueue,dashboard:classes.dashboard};
}
