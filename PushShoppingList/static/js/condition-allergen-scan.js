// The scan reads the current account on every open. Only the server's public passages reach AI.
function createAllergenScan({page, ingredientLink, switchQueue, startDraft}) {
    const panel=page.querySelector("[data-allergen-results]"), dialog=panel.closest("dialog");
    const esc=escapeHtml, attr=escapeAttribute;
    let scan, preview, findings=[], generation=0, mode="existing", busy=false;
    const find=s=>panel.querySelector(s);
    const link=(url,title)=>`<a href="${attr(url)}" target="_blank" rel="noopener noreferrer">${esc(title)} ↗</a>`;
    async function request(action,options={}) {
        const response=await fetch("/api/master-data/health-conditions/restrictions",{
            method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,...options})
        });
        const result=await response.json();
        if(!response.ok) throw new Error(result.error || "Unable to check the library.");
        return result;
    }
    function results() {
        const word=find("[data-allergen-search]").value.toLowerCase().trim();
        const groups=mode==="existing"?scan.groups:scan.missing;
        const rows=[];
        for (const [index,group] of groups.entries()) {
            if(mode==="missing" && !group.hits.length || mode==="more" && group.hits.length) continue;
            const hits=group.hits.filter(h=>!word || [group.name,h.name,h.term].some(s=>s.toLowerCase().includes(word)));
            if(!hits.length && (group.hits.length || !group.name.toLowerCase().includes(word))) continue;
            const line=(title,items)=>!items.length?"":`<div class="hc-scan-line"><small>${title}</small>
                <div>${items.map(h=>ingredientLink(h)).join(" · ")}</div></div>`;
            rows.push(`<article><div class="hc-food-heading"><strong>${esc(group.name)}${hits.length?" ("+hits.length+")":""}</strong>
                <div class="hc-actions">${group.source?link(group.source,"Reference"):""}
                ${mode==="existing"?"":`<button type="button" data-allergy-draft="${index}">Start draft</button>`}</div></div>
                ${line("Name or derivative",hits.filter(h=>!h.possible))}
                ${line("Check label",hits.filter(h=>h.possible))}</article>`);
        }
        find("[data-allergen-list]").innerHTML=rows.join("") || "<p>No matching topics in this view.</p>";
        find("[data-allergen-note]").textContent=mode==="existing"?
            "Ingredient names can match more than one group. Check labels for possible sources, alternatives and cross-contact.":
            "These are optional topics without a separate active record. A broader allergy may already cover them. References are starting points for review.";
        panel.querySelectorAll("[data-scan-mode]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.scanMode===mode)));
    }
    function render() {
        const missing=scan.missing.filter(g=>g.hits.length).length;
        panel.innerHTML=`<div class="hc-food-heading"><div><strong>${scan.total} ingredients scanned · ${scan.allergies} active allergies</strong>
            <small>${scan.flagged} ingredients matched at least one topic. No approvals or rule changes.</small></div>
            <div class="hc-actions"><button type="button" data-rescan>Rescan</button>
            <button type="button" class="hc-ai" data-scan-preview>✧ Find more with AI</button></div></div>
            <div data-scan-status role="status" aria-live="polite"></div>
            ${scan.unverified.length?`<small class="hc-scan-gap">Avoid rule needs supporting evidence · ${esc(scan.unverified.join(", "))}</small>`:""}
            <div class="hc-actions">
            <button type="button" data-scan-mode="existing">Matched allergies (${scan.groups.length})</button>
            <button type="button" data-scan-mode="missing">Suggested additions (${missing})</button>
            <button type="button" data-scan-mode="more">Other topics (${scan.missing.length-missing})</button>
            </div>
            <div role="alert" data-scan-alert></div>
            <input type="search" data-allergen-search placeholder="Search allergens or ingredients" aria-label="Search allergens or ingredients">
            <small data-allergen-note></small>
            <div data-allergen-list></div>`;
        results();
    }
    async function open() {
        switchQueue("allergens");
        if(!dialog.open) dialog.showModal();
        dialog.scrollTop=0;
        if(busy) return;
        const id=++generation;
        preview=null;
        findings=[];
        mode="existing";
        panel.innerHTML='<p role="status">Checking your ingredient names and aliases…</p>';
        try {
            const result=await request("allergen_scan");
            if(id!==generation) return;
            scan=result;
            render();
        } catch(error) {
            if(id===generation) panel.innerHTML=`<p role="alert">${esc(error.message)}</p><button type="button" data-rescan>Retry</button>`;
        }
    }
    panel.addEventListener("input",e=>{if(e.target.matches("[data-allergen-search]")) results();});
    panel.addEventListener("click",async e=>{
        const b=e.target.closest("button");
        if(!b) return;
        if(b.dataset.scanMode) { mode=b.dataset.scanMode; results(); return; }
        if(b.hasAttribute("data-allergy-draft") || b.hasAttribute("data-ai-draft")) {
            const entry=findings[b.dataset.aiDraft];
            try {
                startDraft(entry?{name:entry.food[0].toUpperCase()+entry.food.slice(1)+" Allergy",draft_url:entry.source}
                    :scan.missing[Number(b.dataset.allergyDraft)]);
            }
            catch(error) { find("[data-scan-alert]").textContent=error.message; }
            return;
        }
        if(b.hasAttribute("data-rescan")) { findings=[]; return open(); }
        const status=find("[data-scan-status]");
        if(b.hasAttribute("data-scan-cancel")) { preview=null; status.textContent=""; return; }
        if(busy) return;
        const run=b.hasAttribute("data-scan-run");
        if(run && !preview) return;
        busy=true;
        find("[data-rescan]").disabled=find("[data-scan-preview]").disabled=true;
        status.textContent=run?"Reviewing public passages…":"Preparing the cost preview…";
        try {
            if(!run) {
                preview=await request("allergen_preview");
                const price=preview.cost==null?"Pricing unavailable. This call may incur a charge.":"Estimated cost up to $"+preview.cost.toFixed(5);
                status.innerHTML=`<div class="hc-food-option"><strong>1 AI call · ${esc(preview.model)} · ${esc(price)}</strong>
                    <p>Check ${preview.passages} saved passages from ${preview.articles} public articles for additional allergens. Ingredient names and personal rules stay local. Suggestions appear in this view only.</p>
                    <div class="hc-actions"><button type="button" class="hc-ai" data-scan-run>Start AI review</button>
                    <button type="button" data-scan-cancel>Cancel</button></div></div>`;
            } else {
                const response=await request("allergen_review",{token:preview.token,confirmed:true});
                preview=null;
                findings=response.findings;
                status.innerHTML=findings.length?`<strong>AI suggestions for review (${response.findings.length})</strong>
                    <small>Check each cited passage. These suggestions are unverified and do not change your rules.</small>
                    ${findings.map((g,index)=>`<details><summary>${esc(g.food)}${g.parent?" · "+esc(g.parent):""} · ${g.hits.length} ingredient matches</summary>
                    <blockquote>${esc(g.text)}</blockquote>${link(g.source,"Source "+g.pid)}
                    <button type="button" data-ai-draft="${index}">Start draft</button>
                    <div>${g.hits.map(ingredientLink).join(" · ")}</div></details>`).join("")}`:
                    "No additional names were found in the reviewed passages.";
            }
        } catch(error) { status.textContent=error.message; }
        finally { busy=false; find("[data-rescan]").disabled=find("[data-scan-preview]").disabled=false; }
    });
    page.querySelector("[data-open-allergens]").onclick=page.querySelector("[data-review-allergens]").onclick=open;
}

