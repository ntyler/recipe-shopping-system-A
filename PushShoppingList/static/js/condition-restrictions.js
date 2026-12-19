// The shared catalog, condition edit and review queue have separate save boundaries.
function createConditionRestrictions({page,data,dropdown,foodBatch,begin,sync,render,openDetails,announceLibraryChange,
                                      draft,locked,queueChanged}) {
    const find=s=>page.querySelector(s), esc=escapeHtml, attr=escapeAttribute;
    const editor=find(".hc-editor"), panel=find("[data-food-panel]"), manager=find("#foodManager");
    const definition=find("#foodDefinition"), queue=find(".hc-queue"), list=find("[data-food-queue]");
    const catalog=()=>data.food.definitions, links=row=>row?.foodLinks || data.food.links[row?.id] || [];
    const terms=row=>links(row).flatMap(({id})=>[catalog()[id].name,...catalog()[id].terms,
        ...forLink(row.id,id).filter(m=>m.status==="Verified relationship").map(m=>m.name)]);
    const values=row=>links(row).map(({id,type,target="Ingredient",url,passage,explanation})=>({id,type,target,url,passage,explanation}));
    const pending=id=>data.food.queue.filter(p=>p.condition===id);
    const kinds=type=>["Avoid","Limit","Review"].map(t=>`<option ${t===type?"selected":""}>${t}</option>`).join("");
    const active=()=>Object.values(catalog()).sort((a,b)=>a.name.localeCompare(b.name));
    const editable=()=>{
        const row=draft();
        if (!row.foodLinks) row.foodLinks=structuredClone(links(row));
        return row.foodLinks;
    };
    function matches(row,filter) {
        const items=links(row);
        if (filter==="empty") return !items.length;
        if (filter==="has") return !!items.length;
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
            if (row) tr.querySelector("[data-food-list]").innerHTML=tags(row);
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

    function tags(row,expanded=false) {
        const items=links(row), shown=expanded?items:items.slice(0,2);
        const chips=shown.map(link=>{
            const d=catalog()[link.id], name=d.name+(d.archived?" (archived)":"");
            const title=[link.type+" · "+name,link.status,d.terms.join(", "),link.explanation,link.url].filter(Boolean).join("\n");
            return `<span class="hc-tag" data-food-type="${link.type}" title="${attr(title)}">
                <button type="button" data-food-open="${d.id}"><span data-proof="${link.status==="Verified"}" aria-label="${attr(link.status)}">${link.status==="Verified"?"✓":"?"} </span><span>${link.type} · </span>${esc(name)}</button>
                <button type="button" data-food-remove="${d.id}" aria-label="Remove restriction ${attr(name)}">×</button></span>`;
        }).join("");
        return (chips || '<span class="unit-master-no-aliases">No restrictions</span>')+
            (items.length>2?`<button type="button" class="hc-link" data-food-expand aria-expanded="${expanded}">${expanded?"Less":"+"+(items.length-2)+" more"}</button>`:"");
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
            items.push(previous?structuredClone(previous):{id,type:"Review",target:"Ingredient",url:"",explanation:"",passage:"",status:"Not reviewed",approved:false});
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
    function click(button) {
        if (button.hasAttribute("data-food-expand")) {
            const group=button.closest("[data-food-list]");
            group.innerHTML=tags(draft(),button.getAttribute("aria-expanded")!=="true");
            group.querySelector("[data-food-expand]").focus();
        } else if (button.dataset.foodRemove) {
            const add=button.closest("[data-food-chips]").querySelector("[data-food-add]");
            toggle(button.dataset.foodRemove,button);
            add.focus({preventScroll:true});
        } else if (button.dataset.foodOpen) {
            if (!editor.open) openDetails("food");
            const card=panel.querySelector(`[data-food-item="${button.dataset.foodOpen}"]`);
            card.open=true;
            card.querySelector("select").focus();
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

    const targets=value=>["Ingredient","Ingredient group","Food category","Allergen","Nutrient","Chemical compound","Food additive"]
        .map(t=>`<option ${t===value?"selected":""}>${t}</option>`).join("");
    const forLink=(cid,id)=>data.food.matches.filter(m=>m.condition===cid && m.restriction===id);
    const ingredientLink=m=>`<a href="/admin/master-data/ingredients?search=${encodeURIComponent(m.name)}#ingredientOrder-${m.ingredient}"
        target="_blank" rel="noopener noreferrer">${esc(m.name)} ↗</a>`;
    function ingredientMatch(m) {
        const approved=m.status==="Verified relationship", stale=m.status==="Review out of date";
        return `<div data-match-row data-cid="${attr(m.condition)}" data-rid="${attr(m.restriction)}" data-iid="${m.ingredient}">
            <strong>${ingredientLink(m)}</strong>
            <small>${esc(m.status)}${approved?" · "+esc(m.kind):""}</small>
            ${m.evidence?`<blockquote>${esc(m.evidence)}</blockquote>`:""}
            ${!m.eligible && !approved?`<small>${stale?"Recheck this match against the current ingredient.":"Approval requires a verified restriction and evidence naming this ingredient."}</small>`:""}
            <div class="hc-actions">${m.eligible?'<button type="button" data-match="match_approve">Approve match</button>':""}
            <button type="button" data-match="${approved||stale?"match_remove":"match_dismiss"}">${approved||stale?"Remove link":"Dismiss"}</button></div>
            <small role="alert"></small></div>`;
    }
    function matchesPanel(row,link) {
        if(!data.food.links[row.id]?.some(l=>l.id===link.id)) return "<small>Save the restriction first to match ingredients.</small>";
        const matches=forLink(row.id,link.id);
        return `<details data-match-panel data-cid="${attr(row.id)}" data-rid="${attr(link.id)}">
            <summary>Associated ingredients · ${matches.length || "No match"}</summary>
            <small>These decisions apply immediately to your ingredient library. They never change shopping rules.</small>
            ${matches.map(ingredientMatch).join("")}
            <button type="button" data-match="match_scan">Find matches and possible derivatives</button>
            <label>Search your ingredients<input type="search" placeholder="Name or alias" maxlength="80" data-match-search></label>
            <div data-match-results></div><small role="alert"></small>
            </details>`;
    }
    function matchQueue() {
        const items=data.food.matches.filter(m=>m.status!=="Verified relationship" && (!scope || m.condition===scope));
        if(!items.length) return "";
        const ready=items.filter(m=>m.bulk).length;
        return `<section data-match-queue><strong>Ingredient matches (${items.length})</strong>
            <small>${ready} eligible for bulk approval · ${items.length-ready} for individual review. Only unique exact and alias matches qualify for bulk approval.</small>
            ${scope || !ready?"":`<button type="button" data-match="match_all">Approve eligible matches (${ready})</button>`}
            <small role="alert"></small>
            ${items.map(m=>{
                const link=data.food.links[m.condition].find(l=>l.id===m.restriction);
                return `<article><strong>${esc(data.records.find(r=>r.id===m.condition)?.name)} · ${esc(catalog()[m.restriction].name)}</strong>
                    <p>${esc(link.type)} · ${esc(link.explanation)}</p>
                    ${link.url?`<a href="${attr(link.url)}" target="_blank" rel="noopener noreferrer">Review source ↗</a>`:""}
                    ${ingredientMatch(m)}</article>`;
            }).join("")}</section>`;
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

    function fields() {
        const row=draft(), container=panel.querySelector("[data-food-fields]");
        container.innerHTML=links(row).map(l=>{
            const d=catalog()[l.id];
            const refs=[...new Set([...row.references,l.url].filter(Boolean))].filter(url=>/^https:\/\//i.test(url));
            return `<details data-food-item="${d.id}"><summary>${esc(d.name)} · ${esc(l.type)} · ${esc(l.status)}</summary>
                <small>${esc(d.terms.join(", "))} · ${l.approved?"Approved":"Not approved"} · ${esc(l.last_reviewed || "No review date")}</small>
                <label>Restriction type<select data-link="type">${kinds(l.type)}</select></label>
                <label>Target type<select data-link="target">${targets(l.target)}</select></label>
                <label>Educational explanation<textarea data-link="explanation" maxlength="400" rows="2">${esc(l.explanation)}</textarea></label>
                <label>Supporting reference<select data-link="url"><option value="">Choose a saved reference</option>
                    ${refs.map(url=>`<option value="${attr(url)}" ${l.url===url?"selected":""}>${esc(row.reference_details?.[url]?.title || url)}</option>`).join("")}</select></label>
                ${l.url?`<a data-food-url href="${attr(l.url)}" target="_blank" rel="noopener noreferrer">${esc(l.proof?.publisher || "Open reference")} ↗</a>`:""}
                <label>Supporting passage <span data-citation>${esc(l.proof?.citations?.map(b=>b.pid).join(", ") || l.proof?.pid || "")}</span><textarea rows="3" maxlength="8010" data-link="passage">${esc(l.passage)}</textarea></label>
                ${l.proof?.qualification?`<small data-citation>Conditions and exceptions · ${esc(l.proof.qualification)}</small>`:""}
                <small data-food-note>For a free check, use one exact sentence from a reference with an administrator review date. Save the row first.</small>
                <button type="button" data-check-saved="${d.id}">Check saved passage</button>
                <small data-check-message aria-live="polite"></small>
                ${matchesPanel(row,l)}
            </details>`;
        }).join("");
    }
    function details() {
        const row=draft(), items=pending(row.id);
        panel.innerHTML=`Food Restrictions${chips(row,true)}<div data-food-fields></div>
            <p>Save your changes before validating. A restriction needs its own supporting passage and approval.</p>
            <div class="hc-actions"><button type="button" data-suggest-food ${!row.id || !row.active?"disabled":""}>Suggest Food Restrictions with AI</button>
            <button type="button" data-discover-food ${!row.id || !row.active?"disabled":""}>Find dietary references</button>
            <button type="button" data-validate-food ${!row.active || !links(row).length?"disabled":""}>Revalidate restrictions</button>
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
        l.status="Additional evidence needed";
        card.querySelector("summary").textContent=catalog()[l.id].name+" · "+l.type+" · "+l.status;
        card.querySelector("small").textContent="Edited draft · Needs review";
        if (["url","passage"].includes(input.dataset.link)) {
            delete l.proof;
            card.querySelectorAll("[data-citation]").forEach(el=>el.remove());
        }
        if (input.dataset.link==="url") {
            card.querySelector("[data-food-url]")?.remove();
            l.passage=card.querySelector('[data-link="passage"]').value="";
        }
        panel.querySelector("[data-food-list]").innerHTML=tags(draft(),true);
    };
    panel.onclick=async e=>{
        const button=e.target.closest("button");
        if (!button) return;
        if (button.hasAttribute("data-match")) return matchAction(button);
        if (button.dataset.checkSaved) {
            const row=draft(), message=button.nextElementSibling;
            if (!row.id || edit(row,data.records.find(r=>r.id===row.id))) {
                message.textContent="Apply changes and save this row before checking the passage.";
                return;
            }
            button.disabled=true;
            message.textContent="Checking the original article…";
            try {
                await request("check_saved",{id:button.dataset.checkSaved,condition:row.id});
                if (editor.open && draft()===row) openQueue(row.id);
            } catch(error) { message.textContent=error.message; }
            finally { button.disabled=false; }
        } else if (button.hasAttribute("data-suggest-food")) foodBatch(draft().id);
        else if (button.hasAttribute("data-discover-food")) foodBatch(draft().id,{food_discover:true});
        else if (button.hasAttribute("data-validate-food")) foodBatch(draft().id,{skip_verified:false});
        else if (button.hasAttribute("data-panel-queue")) openQueue(draft().id);
        else if (button.closest("[data-food-chips]")) click(button);
    };

    const content=find("[data-content-queue]"), foodButton=find("[data-review-food]"), contentButton=find("[data-review-content]");
    let scope="", saving=false;
    function updateCount() {
        foodButton.textContent=`Food restrictions (${data.food.queue.length+data.food.matches.filter(m=>m.status!=="Verified relationship").length})`;
    }
    function switchQueue(showFood) {
        content.hidden=showFood;
        list.hidden=!showFood;
        foodButton.setAttribute("aria-pressed",String(showFood));
        contentButton.setAttribute("aria-pressed",String(!showFood));
    }
    function openQueue(id="") {
        scope=id;
        contentButton.hidden=editor.open;
        switchQueue(true);
        drawQueue();
        if (!queue.open) queue.showModal();
    }
    function drawQueue(message="") {
        const items=scope?pending(scope):data.food.queue;
        const count=items.filter(i=>i.eligible && !i.draft).length;
        const approved=items.filter(i=>i.eligible && i.draft).length;
        const excluded=items.length-count-approved, matches=matchQueue();
        list.innerHTML=`<p>${items.length?"Accepting a suggestion creates a draft. Saving an approved draft adds the shared definition and condition link.":"Ingredient approvals apply to your ingredient library."} Personal rules stay unchanged.</p>
            ${excluded?`<p>${excluded} excluded from bulk approval. Check for duplicates, preserved links, conflicts or missing evidence.</p>`:""}
            ${items.length && locked()?"<p>Close the condition editor and save or cancel any row edits before publishing drafts.</p>":""}
            ${scope || !items.length?"":`<div class="hc-actions"><button type="button" data-act="stage_all" ${count?"":"disabled"}>Accept all eligible suggestions (${count})</button>
                <button type="button" class="hc-primary" data-act="publish_all" ${!approved || locked()?"disabled":""}>Accept all approved drafts (${approved})</button></div>`}
            <div aria-live="polite" data-food-message>${esc(message)}</div>
            ${items.length || matches?"":"<p>No food restriction suggestions or drafts in this view.</p>"}
            ${items.map(p=>`<article data-food-proposal="${p.id}">
                <strong>${esc(data.records.find(row=>row.id===p.condition)?.name)} · ${esc(p.name)}</strong>
                <p>${esc(p.draft && p.eligible?"Approved draft":p.status)}${p.duplicate?" · Duplicate":""}${p.preserved?" · Preserving verified restriction":""}</p>
                <p>${p.current?"Current · "+esc(p.current.type)+" · "+esc(p.current.explanation || "Already associated"):"No current association"}</p>
                <div><strong>Proposed · ${esc(p.target || "Ingredient")} · ${esc(p.type)} · ${esc(p.name)}</strong></div>
                <small>Matching terms · ${esc(p.terms.join(", "))} · ${p.model?"AI suggestion":"Manual evidence check"}</small>
                <p>${esc(p.explanation)}</p>
                ${p.reason && p.status===p.verdict?`<small>${esc(p.reason)}</small>`:""}
                ${p.origin==="discovered"?"<p>New dietary source. Review this article before approving the restriction.</p>":""}
                ${p.candidates?.length?`<p>Possible ingredient matches · ${esc(p.candidates.map(i=>i.name+" ("+i.kind+")").join(", "))}. Approve matches separately.</p>`:""}
                <a href="${attr(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.publisher)} · ${esc(p.title || p.url)} ↗</a>
                ${(p.citations || [{pid:p.pid,text:p.passage}]).map(b=>`<blockquote>${esc(b.pid)} · ${esc(b.text)}</blockquote>`).join("")}
                ${p.draft?"":`<details><summary>Edit suggestion</summary>
                    <label>Restriction name<input data-proposed-name value="${attr(p.name)}" maxlength="80"></label>
                    <label>Classification<select data-proposed-type>${kinds(p.type)}</select></label>
                    <label>Target type<select data-proposed-target>${targets(p.target)}</select></label>
                    <label>Exact supporting sentence<textarea data-proposed-text maxlength="400">${esc(p.explanation)}</textarea></label>
                    <button type="button" data-act="edit">Check and update suggestion</button></details>`}
                ${p.draft?`<button type="button" data-act="publish" ${p.eligible && !locked()?"":"disabled"}>Save approved draft</button>
                    <button type="button" data-act="unstage">Discard draft</button>`:
                    `<button type="button" data-act="stage" ${p.eligible?"":"disabled"}>Accept suggestion</button>
                    <button type="button" data-act="dismiss">Dismiss suggestion</button>`}
            </article>`).join("")}${matches}`;
    }
    list.onclick=async e=>{
        const match=e.target.closest("[data-match]");
        if (match) return matchAction(match);
        const b=e.target.closest("[data-act]");
        if (!b || saving) return;
        const action=b.dataset.act, card=b.closest("article");
        const excluded=data.food.queue.filter(p=>!p.eligible).length;
        if (action.startsWith("publish") && !confirm("Recheck the sources and save "+(card?"this draft":"all eligible approved drafts ("+excluded+" excluded)")+" to the shared library?")) return;
        if (action==="stage_all" && !confirm("Accept all eligible food restrictions as drafts? "+excluded+" excluded. Duplicates, stale or unsupported statements and conflicts are skipped.")) return;
        const props={id:card?.dataset.foodProposal,confirmed:true};
        if (action==="edit") Object.assign(props,{name:card.querySelector("[data-proposed-name]").value,
            type:card.querySelector("[data-proposed-type]").value,target:card.querySelector("[data-proposed-target]").value,explanation:card.querySelector("textarea").value});
        const status=list.querySelector("[data-food-message]");
        saving=list.inert=true;
        status.textContent="Checking evidence…";
        try {
            await request(action,props);
            drawQueue(action.startsWith("publish")?"Approved drafts saved. "+(data.food.skipped || []).join(" "):action.startsWith("stage")?"Draft ready. Review before saving.":"Queue updated.");
            repaint();
        } catch(error) { status.textContent=error.message; status.scrollIntoView({block:"nearest"}); }
        finally { saving=list.inert=false; }
    };
    foodButton.onclick=()=>openQueue();
    contentButton.onclick=()=>switchQueue(false);
    queue.addEventListener("close",()=>{ switchQueue(false); contentButton.hidden=false; });
    find("[data-food-batch]").onclick=()=>foodBatch();
    updateCount();
    return {links,terms,values,matches,chips,bind,edit,details,click,refresh};
}
