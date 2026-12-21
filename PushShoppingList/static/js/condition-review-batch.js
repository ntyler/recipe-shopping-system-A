function createReviewBatch(page,data,refreshReviews,openUnreviewed,openAiQueue,openFound) {
    const modal=page.querySelector(".hc-batch");
    const get=selector=>modal.querySelector(selector), trigger=page.querySelector("[data-batch]");
    const mode=get("[data-mode]"), scope=get("[data-scope]"), selection=get("[data-select-conditions]"), start=get("[data-start]");
    const estimate=get("[data-estimate]"), progress=get("[data-progress]"), error=get("[data-batch-error]");
    const esc=escapeHtml;
    const count=(n,label)=>n+" "+label+(n===1?"":"s");
    const timestamp=at=>new Date(at).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});
    const monitor=get(".hc-monitor");
    const controls=get("[data-gap-options]");
    const resolving=()=>mode.value==="resolve";
    const general=()=>mode.value==="general";
    const checking=()=>general() && scope.value==="food_ai_check";
    const classify=()=>mode.value==="classify";
    const supporting=()=>mode.value==="support_food";
    const completing=()=>mode.value==="complete_food" || supporting();
    const completionOptions=get("[data-completion-options]");
    const advanced=get("[data-food-advanced]"), modeLabel=mode.closest("label"), limit=get("[data-food-limit]");
    const modeAnchor=document.createComment("review mode"), limitAnchor=document.createComment("budget");
    modeLabel.before(modeAnchor);
    limit.before(limitAnchor);
    const food=()=>mode.value==="restrictions" || general() || classify() || completing();
    const classOptions=get("[data-class-options]");
    const approvalOptions=get("[data-ai-approval]"), autoApprove=get("[name=auto_approve_ai]");
    const foodUsd=get("[name=foodUsd]");
    const evidenceFood=get("[name=evidence_food]");
    const foodOptions=get("[data-food-options]");
    let proposalIds=null, focus=null, checkCondition;
    const localScan=()=>food() && scope.value==="food_matches";
    function foodSettings() {
        const options={general:general(),classify:classify()};
        if(focus?.ideaId) {
            options.evidence_idea_id=focus.ideaId;
            options.evidence_food=evidenceFood.value.trim();
        } else if(focus) options.restriction_id=focus.id;
        if(completing()) options.complete_food=true;
        if(supporting()) options.supporting=true;
        const names={food_match:"match",food_discover_more:"discover",food_protect:"preserve"};
        for (const input of (completing()?completionOptions:classify()?classOptions:foodOptions).querySelectorAll('input[type="checkbox"]')) {
            if(completing()) { options[names[input.name] || input.name]=input.checked; continue; }
            if(!general() || ["match","derivatives"].includes(input.name)) options[input.name.replace(/^food_/,"")]=input.checked;
        }
        if (foodUsd.value && !localScan() && !options.local_only) options.usd=foodUsd.valueAsNumber;
        if (checking()) Object.assign(options,{idea_ids:proposalIds,auto_approve_ai:autoApprove.checked});
        if (!general() && proposalIds && scope.value==="food_insufficient") options.proposal_ids=proposalIds;
        return options;
    }
    function foodPreview(info, cost) {
        const price=info.options.local_only?"No AI charges":info.options.usd==null?"No dollar cap":"Budget $"+info.options.usd.toFixed(2);
        const local=localScan();
        if (info.options.classify) {
            estimate.innerHTML=`<strong>${count(info.associations,"restriction")} across ${count(info.conditions,"condition")}</strong>
                <small>${esc(info.model)} · Up to ${count(info.max_calls,"AI call")} · ${cost} · ${price}</small>
                <small>AI receives condition and food names, library IDs, types and shared explanations. New results replace earlier suggestions for these links.</small>
                ${info.preserved?`<small>${info.preserved} protected and skipped · ${Object.entries(info.reasons).map(([k,v])=>esc(k)+" "+v).join(" · ")}</small>`:""}
                ${scope.value==="class_suspect"?"<small>Includes incomplete, stale or conflicting links, pending changes, unverified Avoid rules and food allergies without an Avoid rule.</small>":""}
                ${!info.total?"<small>No saved restrictions match these settings.</small>":""}
                ${info.cost==null && info.options.usd!=null?"<small>Set model pricing to enforce a budget.</small>":""}`;
            return;
        }
        if (info.options.checking) {
            estimate.innerHTML=`<strong>${count(info.associations,"suggestion")} across ${count(info.conditions,"condition")}</strong>
                <small>${esc(info.model)} · Up to ${count(info.max_calls,"AI call")} · ${cost} · ${price}</small>
                ${info.options.corrections?`<small>Includes ${count(info.options.corrections,"correction")} for a second check.</small>`:""}
                <small>AI receives condition and food names, types and explanations. ${info.options.auto_approve_ai?"Endorsed items will be saved as AI approved.":"Check only. You decide what to save."}</small>`;
            if(info.cost==null && info.options.usd!=null) estimate.innerHTML+="<small>Set model pricing to enforce a budget.</small>";
            return;
        }
        if (info.options.general) {
            estimate.innerHTML=`<strong>General AI · ${count(info.conditions,"condition")}</strong>
                <small>${esc(info.model)} · Up to ${count(info.max_calls,"AI call")} · ${cost} · ${price}</small>
                <small>Only the condition name and type go to AI. No articles are required. Saved restrictions stay unchanged.</small>`;
            if(scope.value==="food_missing") estimate.innerHTML+="<small>Skips conditions with saved restrictions or pending general AI suggestions.</small>";
            if(info.cost==null && info.options.usd!=null) estimate.innerHTML+="<small>Set model pricing to enforce a budget.</small>";
            return;
        }
        estimate.innerHTML=`<strong>${local?"Ingredient scan":"Review preview"} · ${info.conditions} of ${info.selected_count} conditions eligible</strong>
            <small>${local?"Local matching only · No AI calls":
                `${count(info.attached,"saved reference")} · up to ${count(info.discovery,"additional article")} · ${info.skipped} skipped<br>
                ${info.options.local_only?"Public articles only · No AI charges":`${esc(info.model)} · Up to ${count(info.max_calls,"AI call")} · ${cost} · ${price}`}`}</small>`;
        if(scope.value==="food_questions") {
            const ready=`${info.found} awaiting approval · ${count(info.manual,"manual passage")}`;
            const review=info.found?`<button type="button" data-review-found>Review found evidence (${info.found})</button>`:"";
            const summary=`<strong>${count(info.associations,"food")} marked ?</strong><small>${ready}</small>${review}`;
            if(!info.total) {
                estimate.innerHTML=summary+"<small>No missing passages to search for. No AI calls needed.</small>";
                return;
            }
            estimate.insertAdjacentHTML("afterbegin",summary);
        }
        if(info.candidate_sources) estimate.innerHTML+=`<small>${count(info.candidate_sources,"saved reference")} included for individual review. The condition review status stays unchanged.</small>`;
        if(info.context_only) estimate.innerHTML+=`<small>${count(info.context_only,"reference")} skipped for verification will be checked locally for allergen context only.</small>`;
        if(focus?.ideaId) estimate.innerHTML+=`<small>Searching for “${esc(evidenceFood.value.trim())}” only. The original suggestion stays unchanged until approval.</small>`;
        else if(info.options.complete_food) estimate.innerHTML+=`<small>Review suggested foods before saving. A pending type never excludes food.</small>`;
        if(info.targeted) estimate.innerHTML+=`<small>Searching only for stronger evidence for ${count(info.targeted,"suggestion")}. Results stay in the queue.</small>`;
        if(info.preserved) estimate.innerHTML+=`<small>Skipping ${count(info.preserved,"verified restriction")}.</small>`;
        if(!info.total) estimate.innerHTML+=`<small>${scope.value==="food_retry"?"No failed references in the last restriction batch.":
            local?"No saved restrictions need matching.":info.skipped?"Enable discovery or review a source below.":"No conditions match this scope."}</small>`;
        if(info.cost==null && info.options.usd!=null) estimate.innerHTML+='<small>Set model pricing in AI Model Management to enforce this budget.</small>';
        if(!info.skipped) return;
        estimate.innerHTML+=`<details><summary>Open skipped references</summary>
            ${Object.entries(info.reasons).map(([reason,n])=>`<small>${n} · ${esc(reason)}</small>`).join("")}
            <small>Read the article, enter Last administrator review, then Apply Changes and Save. The publisher’s date is separate.</small>
            <div data-skipped-refs></div></details>`;
        if (!page.querySelector(".hc-editor").open) {
            const rows=data.records.filter(row=>info.unreviewed[row.id]).sort((a,b)=>a.name.localeCompare(b.name));
            estimate.querySelector("[data-skipped-refs]").innerHTML=rows.map(row=>`<button type="button" data-unreviewed="${escapeAttribute(row.id)}">
                ${esc(row.name)} (${info.unreviewed[row.id]})</button>`).join("");
        }
    }
    function foodResults(active,done,titles) {
        const rows=batch.results || [], groups=new Map();
        const ingredientScan=rows[0]?.origin==="local";
        for(const r of rows) {
            if(!groups.has(r.id)) groups.set(r.id,[]);
            groups.get(r.id).push(r);
        }
        const sum=k=>rows.reduce((n,r)=>n+(r[k]||0),0);
        const rejected=rows.flatMap(r=>r.rejected||[]).length;
        const endorsed=rows.flatMap(r=>r.suggestions||[]).filter(p=>p.endorsed).length;
        const showSaved=batch.checking && batch.state==="complete" && sum("saved")>0 && sum("saved")===batch.suggestions && !batch.failed;
        const support=rows.flatMap(r=>r.suggestions||[]).filter(p=>p.status==="Awaiting administrator approval").length;
        const search=rows.find(r=>r.searched_food);
        const outcome=batch.state!=="complete"?titles[batch.state]:
            batch.failed===batch.total?(batch.complete_food?"Technical failure":"Review failed"):batch.failed||batch.partial?"Completed with warnings":
            batch.supporting?"Completed":
            search?.no_evidence?"No matching evidence found":
            batch.checking?"AI check complete":batch.classify?"Classification review complete":batch.general?"General AI complete":batch.complete_food?"Food verification complete":!batch.max_calls?"Ingredient scan complete":!support?"No directly supported restrictions found":"Review complete";
        const details=r=>`${r.url?`<a href="${escapeAttribute(r.url)}" rel="noopener noreferrer" target="_blank">Open source ↗</a>`:""}
            ${(r.issues||[]).map(t=>`<p>${esc(t)}</p>`).join("")}
            ${(r.suggestions||[]).map(p=>`<p><strong>${esc(p.name)}</strong> · ${esc(p.status)}</p><small>${esc(p.reason)}</small>
                ${!r.url && p.url?`<a href="${escapeAttribute(p.url)}" rel="noopener noreferrer" target="_blank">Review discovered article ↗</a>`:""}
                ${!p.pid || batch.general || batch.classify?"":`<blockquote>${esc(p.pid)} · ${esc(p.evidence)}</blockquote>`}`).join("")}
            ${r.unchanged?"<small>Unchanged evidence skipped. Existing proposals remain in the queue.</small>":""}
            ${r.kept?`<small>${r.kept} unchanged</small>`:""}
            ${(r.rejected||[]).map(p=>`<p><strong>${esc(p.name)}</strong> · Rejected</p><small>${esc(p.reason)}</small>
                ${p.evidence.map(t=>`<blockquote>${esc(t)}</blockquote>`).join("")}`).join("")}
            ${r.matches?`<small>${count(r.matches,"ingredient candidate")}</small>`:""}
            ${r.skipped?`<small>${r.skipped} duplicate or previously reviewed</small>`:""}
            ${!r.no_evidence&&!r.unchanged&&!batch.classify&&!r.suggestions?.length&&!r.issues?.length&&!r.matches&&!r.rejected?.length?`<small>${r.origin==="general"?"No new AI suggestions. This does not establish that a food is safe.":r.resolved?"No remaining targets for this task.":r.origin==="local"?"No matches in your library.":"No new restrictions found. Check a more specific dietary article."}</small>`:""}`;
        progress.innerHTML=`<small>${active?"Running":batch.id===started?"Latest results":"Previous results"} · Food restrictions · ${esc(timestamp(batch.at))}</small>
            <div class="hc-summary"><strong data-outcome="${batch.failed===batch.total?"error":batch.failed||batch.partial?"warning":"ok"}">${outcome}</strong>
            <span>${done} of ${count(batch.total,"task")}</span></div>
            <progress max="${batch.total}" value="${done}" aria-label="Review tasks processed"></progress>
            ${search?`<strong>${esc(search.name)} · ${esc(search.searched_food)}</strong>`:""}
            ${search?.no_evidence?"<div>These articles did not support a restriction for this food. Your suggestion remains open. Check the spelling or attach a more specific reference.</div>":""}
            ${batch.complete_food?`<div>${count(groups.size,"condition")} · ${count(sum("examined"),"reference")} examined · ${sum("skipped_sources")} skipped</div>
            <div>${count(sum("passages_found"),"supporting passage")} found · ${sum("new")} new associations · ${sum("improved")} existing with stronger evidence</div>
            <div>${batch.supporting?sum("awaiting"):sum("new")+sum("improved")} awaiting approval · ${sum("remaining")} unresolved · ${rows.filter(r=>r.unchanged).length} unchanged</div>`:
            batch.checking?`<div>${endorsed} endorsed · ${batch.suggestions-endorsed} for review · ${sum("saved")} saved as AI approved</div>`:
            batch.classify?`<div>${count(groups.size,"condition")} · ${sum("kept")} unchanged · ${count(batch.suggestions,"proposal")} · No saved links changed</div>`:
            `<div>${count(groups.size,"condition")} · ${batch.general?"General AI · No source verification":`${count(sum("examined"),"reference")} examined · ${sum("discovered")} discovered`}</div>
            <div>${count(batch.suggestions,"suggestion")} · ${batch.general?"Unverified":support+" directly supported"} · ${count(sum("matches"),"ingredient candidate")}</div>`}
            <div>${rejected} rejected · ${count(batch.failed,batch.complete_food?"technical failure":"failed task")} · ${batch.partial} partial</div>
            <small>${batch.calls} of ${count(batch.max_calls,"AI call")}${batch.tokens?" · "+batch.tokens+" tokens":""}${batch.usage_cost!=null?" · $"+batch.usage_cost.toFixed(4)+" estimated from usage":""} ${esc(batch.notice || "")}</small>
            ${active?`<strong>${esc(batch.current)}</strong><button type="button" data-stop>Cancel Review</button>`:
            `${[...groups.values()].map(group=>{
                const issues=group.some(r=>r.issues?.length || r.rejected?.length);
                const label=batch.max_calls || batch.complete_food?count(group.reduce((n,r)=>n+(r.suggestions?.length||0),0),"suggestion"):
                    count(group[0].matches||0,"ingredient candidate");
                const status=group[0].outcome || (issues?"Needs attention":"");
                return `<details ${issues?"open":""}><summary>${esc(group[0].name)} · ${label}${status?" · "+esc(status):""}</summary>
                    ${group.map(details).join("")}</details>`;
            }).join("")}
            <button type="button" data-food-results data-approval-history="${showSaved}">${ingredientScan?"Review ingredient matches":search?.no_evidence?"Return to AI suggestion":batch.checking?(showSaved?"View saved decisions":"Review AI decisions"):batch.classify?"Review Restriction Classifications":"Review Pending Restriction Suggestions"}</button>
            ${!batch.checking && batch.errors.length?'<button type="button" data-retry>Retry failed reviews</button>':""}`}`;
    }
    const scopes=new Set(["additional","unverified","partial","insufficient","technical","missing","older"]);
    const checkLabels=fields=>[...new Set(fields)].map(field=>esc(conditionCheckLabels[field] || field)).join(", ");
    function standardCost({first,retries}) {
        return "Estimated at standard rates · $"+first.toFixed(2)+" for one pass"+
            (retries==null?"":" · $"+retries.toFixed(2)+" with retries");
    }
    function evidencePreview(info) {
        const {details,pending,full,illustration}=info;
        const partial=details.filter(d=>d.status==="partial").length;
        const costs=illustration?`<strong>${standardCost(illustration)}</strong>
            <small>Assumes ${illustration.prompt_tokens} input and ${illustration.completion_tokens} output tokens per call. Account pricing is unavailable. Actual charges vary.</small>`:
            info.cost==null?"Pricing unavailable. Charges may apply.":
            `Estimated $${info.cost.toFixed(4)} for one pass${info.estimated_with_retry==null?"":" · $"+info.estimated_with_retry.toFixed(4)+" with retries"}`;
        return `<strong>${info.conditions} eligible · ${count(info.unresolved,"unresolved claim")}</strong>
            ${details.length?`<small>${details.length-partial} with insufficient evidence · ${partial} partially verified</small>
            ${info.options.evidence_only?"<small>Check saved evidence only. No AI calls or new searches.</small>":`
            <small>${info.attached} saved articles to recheck · Up to ${info.candidates} new articles</small>
            ${info.max_calls?`<small>${esc(info.model)}${info.secondary?" · Retry with "+esc(info.secondary):""} · ${info.max_calls} calls maximum</small>
                <div class="hc-review-cost">${costs}</div>`:"<small>No AI calls with these settings.</small>"}`}`:
            "<small>No additional searches are needed with these settings.</small>"}
            ${info.options.usd!=null && info.estimated_with_retry==null?"<small>Configure model pricing to use a dollar limit.</small>":""}
            ${pending?`<button type="button" data-show-queue>Review pending suggestions (${count(pending,"condition")})</button>`:""}
            ${full?`<small>${count(full,"condition")} at the six-reference limit. Review those sources individually.</small>`:""}
            ${details.length?`<details><summary>View conditions and missing checks</summary><div class="hc-check-list">
                ${details.map(d=>`<div>${esc(d.name)}<small>${checkLabels(d.fields)}</small></div>`).join("")}
                </div></details>`:""}`;
    }
    function chooseMode(value, next) {
        mode.value=value;
        if(completing()) {
            advanced.append(limit,modeLabel);
            advanced.open=false;
        } else {
            modeAnchor.after(modeLabel);
            limitAnchor.after(limit);
        }
        const aiCheck=general() && next==="food_ai_check";
        approvalOptions.hidden=!aiCheck;
        mode.closest("label").hidden=scope.closest("label").hidden=aiCheck;
        controls.hidden=!resolving();
        modal.classList.toggle("hc-resolving",resolving());
        get("[data-food-limit]").hidden=!food();
        foodOptions.hidden=!food() || classify() || aiCheck || completing();
        completionOptions.hidden=!completing();
        for(const name of ["fallback","food_protect"]) get(`[name=${name}]`).closest("label").hidden=supporting() || !!focus?.ideaId;
        classOptions.hidden=!classify();
        get("#batchTitle").textContent=aiCheck?"Check general AI suggestions":supporting()?"Find Missing Supporting Evidence with AI":completing()?"Find Food Restrictions with AI":food()?"Review food restrictions":"Review References with AI";
        get("section > p").textContent=aiCheck?"AI approval applies only to this admin library. It does not verify sources, change personal rules or exclude foods.":
            supporting()?"Find exact passages for saved foods. Review the source and proposed restriction before attaching evidence. Verified restrictions and personal food rules stay unchanged.":
            completing()?"Find foods linked to each condition. When the source identifies a food without giving dietary guidance, you can save the association with its type pending.":
            classify()?"Review existing condition and food links using general AI. Check the proposed changes before saving. Personal food rules stay unchanged.":
            general()?"Generate food ideas from general AI knowledge. Suggestions appear in the library for review. They are unverified and never change personal food rules.":
            food()?"Review public articles for dietary instructions. Check the supporting passages before approving any changes.":
            "Review the public sources of saved active conditions. Open a condition’s references to approve suggestions.";
        for (const opt of scope.options) opt.hidden=opt.value.startsWith("class_") || opt.value==="retry" || opt.value==="food_ai_check" ||
            (!["selected","all"].includes(opt.value) && (opt.value.startsWith("food_")!==food() ||
                scopes.has(opt.value)!==resolving()));
        if(general()) for (const opt of scope.options) opt.hidden=!["selected","all","food_missing"].includes(opt.value);
        for (const opt of scope.options) {
            const extra=["food_unverified","food_endorsed","food_partial","food_questions","food_passages","food_unsuccessful"].includes(opt.value);
            if(supporting()) opt.hidden=!["selected","all","food_questions","food_passages","food_unverified","food_endorsed","food_unsuccessful"].includes(opt.value);
            else if(completing()) opt.hidden=!["selected","all","food_missing","food_unverified"].includes(opt.value);
            else if(extra) opt.hidden=true;
        }
        if(classify()) for (const opt of scope.options) opt.hidden=!["selected","all"].includes(opt.value) && !opt.value.startsWith("class_");
        for (const input of foodOptions.querySelectorAll("input")) input.closest("label").hidden=general() && !["match","derivatives"].includes(input.name);
        foodOptions.querySelector("legend").textContent=general()?"Local ingredient matching":"Sources and matching";
        foodOptions.querySelector("small").hidden=general();
        scope.value=next || (supporting()?"food_questions":classify()?"class_existing":general()?"food_missing":food()?"all":resolving()?"additional":"none");
    }
    function gapOptions() {
        const values={};
        for (const input of controls.querySelectorAll("[name]")) {
            if(input.disabled) continue;
            if(input.type==="checkbox") values[input.name]=input.checked;
            else if(input.value) values[input.name==="batchUsd"?"usd":input.name]=Number(input.value);
        }
        return values;
    }
    async function settings(values) {
        const button=monitor.querySelector("button");
        button.disabled=true;
        get("[data-saved]").textContent="";
        try {
            const result=await healthReviewRequest("monitor",{settings:values});
            for (const [name,value] of Object.entries(result.settings)) {
                const control=monitor.elements.namedItem(name);
                if (name==="enabled") control.checked=value;
                else control.value=value ?? "";
            }
            get("[data-enabled]").textContent=result.settings.enabled?"On":"Off";
            get("[data-balance]").textContent=`${result.used} calls this month · $${result.reserved} reserved`+
                (result.priced?"":" · Model pricing unavailable");
            if (values) {
                get("[data-saved]").textContent="Settings saved";
                refreshReviews();
                if (!running()) calculate();
            }
        } catch(e) { get("[data-saved]").textContent=e.message; }
        finally { button.disabled=false; }
    }
    monitor.onsubmit=e=>{
        e.preventDefault();
        const values={enabled:monitor.elements.enabled.checked};
        for (const input of monitor.querySelectorAll("input[type=number]")) {
            values[input.name]=input.value===""?null:input.valueAsNumber;
        }
        settings(values);
    };
    monitor.oninput=()=>get("[data-saved]").textContent="";
    let batch, preview, serial=0, timer, started;
    const {signal} = window.masterEditor;
    window.masterEditor.onLeave(() => {
        serial++;
        clearTimeout(timer);
    });
    const running=()=>["running","stopping"].includes(batch?.state);
    const options=()=>({mode:food()?"restrictions":mode.value,scope:scope.value,selected:[...selection.querySelectorAll(":checked")].map(el=>el.value),
        job:batch?.id,...(resolving()?gapOptions():food()?foodSettings():{})});
    async function calculate() {
        const request=++serial;
        const free=completing() && get("[name=local_only]").checked;
        get("[data-food-limit]").hidden=!food() || localScan() || free;
        for (const name of ["passages","fallback"]) {
            const input=completionOptions.querySelector(`[name="${name}"]`);
            input.disabled=free;
            if(free) input.checked=name==="passages";
        }
        start.textContent=checking()?(autoApprove.checked?"Check and approve":"Check only"):classify()?"Review classifications":general()?"Generate suggestions":localScan()?"Find matches":"Start Review";
        for(const input of foodOptions.querySelectorAll("input")) {
            const revalidate=input.name==="skip_verified" && (scope.value==="food_validate" || !!focus);
            const forced=revalidate || input.name==="food_discover" && (scope.value==="food_discover" || (!!proposalIds && !checking()) || !!focus) || input.name==="match" && localScan();
            if (forced && input.dataset.before===undefined) { input.dataset.before=String(input.checked); input.checked=!revalidate; }
            if (!forced && input.dataset.before!==undefined) { input.checked=input.dataset.before==="true"; delete input.dataset.before; }
            input.disabled=forced || (localScan() && input.name!=="derivatives") ||
                (input.name==="derivatives" && !foodOptions.querySelector("[name=match]").checked);
        }
        const local=resolving() && get("[name=evidence_only]").checked;
        if (resolving()) {
            const all=scope.value==="additional";
            get("#batchTitle").textContent=all?"Review All with AI":"Resolve Verification Gaps";
            get("section > p").textContent=all?
                "Check every active condition with missing evidence, including rows outside your filters. Review proposed sources before adding them. Food restrictions stay unchanged.":
                "Review the public sources of saved active conditions. Open a condition’s references to approve suggestions.";
        }
        for (const key of ["attempts","batchUsd","preserve","recheck","discover","descriptions"]) {
            controls.querySelector(`[name=${key}]`).disabled=local;
        }
        start.disabled=true;
        selection.hidden=scope.value!=="selected" || !!focus;
        error.textContent="";
        estimate.textContent="Calculating scope…";
        preview=null;
        if(focus?.ideaId && (!evidenceFood.value.trim() || /\b(?:nsaids?|medications?|medicines?|drugs?)\b/i.test(evidenceFood.value))) {
            estimate.textContent="Enter a single food or nutrient. Leave out medicine names.";
            return;
        }
        if (checking() && (!proposalIds || batch?.id===started)) {
            estimate.textContent="See the results below. You can retry any failed checks from the review queue.";
            return;
        }
        if ((resolving() && !local && !get("[name=batchUsd]").validity.valid) || (food() && !localScan() && !free && !foodUsd.validity.valid)) {
            estimate.textContent="Enter a valid dollar amount or leave the budget blank.";
            return;
        }
        try {
            const info=await healthReviewRequest("preview",options());
            if (serial!==request) return;
            preview=info;
            const cost=info.cost===null?"Pricing unavailable":`Estimated $${info.cost.toFixed(4)} USD`;
            estimate.innerHTML=`<strong>${info.conditions} condition${info.conditions===1?"":"s"} · ${info.total} reference${info.total===1?"":"s"}</strong>
                <small>${info.mode==="metadata"?"Extract from source · No AI calls":esc(info.model)+" · "+cost+
                    " for one pass · Up to "+info.max_calls+" AI calls"+(info.secondary?" · Second attempt with "+esc(info.secondary):"")+
                    (info.estimated_with_retry==null?"":" · Estimated $"+info.estimated_with_retry.toFixed(4)+" with all attempts")}</small>`;
            if (resolving()) {
                for(const key of ["searches","attempts"]) {
                    const limit=info["max_"+key], select=get(`[name="${key}"]`);
                    select.options[0].textContent=`${limit} · Default`;
                    for(const option of select.options) option.disabled=Number(option.value)>limit;
                }
                estimate.innerHTML=`<strong>${info.conditions} eligible · ${info.unresolved} unresolved claims</strong>
                    <small>${info.verified} of ${info.active} active conditions verified</small>
                    <small>Up to ${info.attached} attached articles and ${info.candidates} candidates</small>
                    <small>Primary · ${esc(info.model)} &nbsp; Secondary · ${esc(info.secondary || "Off")}</small>
                    <small>Estimated up to ${info.estimated_calls} first attempts · ${info.max_calls} calls maximum</small>
                    <small>${cost}${info.cost==null?" · Call limits still apply":" for one pass"}${info.estimated_with_retry==null?"":" · Estimated $"+info.estimated_with_retry.toFixed(4)+" with retries"}</small>`;
            }
            if (local) estimate.innerHTML=`<strong>${info.conditions} eligible · ${info.unresolved} unresolved claims</strong>
                <small>Refetch up to ${info.attached} attached articles and check earlier suggestions against their original citations.</small>
                <small>No AI calls or new searches. Unresolved checks stay open.</small>`;
            if (info.details && resolving()) estimate.innerHTML=evidencePreview(info);
            if (food()) foodPreview(info,cost);
            start.disabled=running() || !info.total || (resolving() && info.options.usd!=null && info.estimated_with_retry==null)
                || (food() && info.options.usd!=null && info.cost==null);
        } catch(e) { if(request===serial) estimate.textContent=e.message; }
    }
    estimate.onclick=e=>{
        if (e.target.closest("[data-show-queue]") && !running()) {
            modal.close();
            return page.querySelector("[data-queue]").click();
        }
        if(e.target.closest("[data-review-found]") && !running()) {
            modal.close();
            return openFound();
        }
        const id=e.target.closest("[data-unreviewed]")?.dataset.unreviewed;
        if (!id || running()) return;
        try { openUnreviewed(id); } catch(err) { error.textContent=err.message; }
    };
    function draw() {
        clearTimeout(timer);
        const active=running();
        controls.disabled=active;
        controls.hidden=active || !resolving();
        selection.hidden=active || scope.value!=="selected" || !!focus;
        get("[data-background]").hidden=!active;
        mode.disabled=scope.disabled=active || !!proposalIds || !!focus;
        completionOptions.disabled=classOptions.disabled=foodOptions.disabled=foodUsd.disabled=active;
        evidenceFood.disabled=active;
        approvalOptions.disabled=active || (checking() && (!proposalIds || batch?.id===started));
        if (active && batch.checking) autoApprove.checked=batch.auto_approve_ai;
        if (!active && batch && ((focus?.ideaId && batch.id!==started) || food()!== (batch.mode==="restrictions") || general()!==!!batch.general || checking()!==!!batch.checking ||
            (checking() && proposalIds && batch.id!==started) || classify()!==!!batch.classify || completing()!==!!batch.complete_food || supporting()!==!!batch.supporting)) {
            progress.hidden=true;
            return;
        }
        selection.querySelectorAll("input").forEach(el=>el.disabled=active);
        if (!batch) {
            progress.hidden=true;
            return;
        }
        const {total,completed,errors,current,attention,suggestions,state}=batch;
        const partial=batch.partial || 0;
        const failed=batch.failed ?? (errors.length-partial);
        const done=completed+partial+failed;
        trigger.textContent=active?`Reviewing references · ${done}/${total}`:"✧ Review References with AI";
        const titles={limited:"Review limit reached",stopping:"Stopping after current source",running:"Review in progress",complete:"Review complete",
            cancelled:"Review cancelled",interrupted:"Review interrupted"};
        progress.hidden=false;
        progress.innerHTML=`<div class="hc-summary"><strong>${batch.scheduled?"Scheduled · ":""}${titles[state]}</strong>
                <span>${done} of ${total}</span></div>
            <progress max="${total}" value="${done}" aria-label="References processed"></progress>
            <div>${completed} completed · ${partial} partial · ${failed} failed · ${attention} ${attention===1?"needs":"need"} attention · ${suggestions} suggestion${suggestions===1?"":"s"}</div>
            ${current?`<small>Checking ${esc(current)}…</small>`:""}
            ${errors.length?`<details><summary>View errors</summary>${errors.map(item=>`<small>${esc(item.name)} · ${esc(item.message)}</small>`).join("")}</details>`:""}
            ${active?`<button type="button" data-stop ${state==="stopping"?"disabled":""}>Cancel Review</button>`:
                errors.length?'<button type="button" data-retry>Retry failed references</button>':""}`;
        if (batch.mode==="restrictions" && batch.results) foodResults(active,done,titles);
        if (!active && food() && batch.mode!=="resolve" && batch.id!==started) {
            const previous=document.createElement("details");
            const label=document.createElement("summary");
            label.textContent="Previous review · "+(batch.mode==="restrictions"?"Food restrictions":batch.mode==="resolve"?"Verification gaps":"Condition references")+" · "+timestamp(batch.at);
            previous.append(label,...progress.childNodes);
            progress.append(previous);
        }
        if (batch.mode==="resolve") {
            const rows=batch.results || [];
            progress.innerHTML=`<div class="hc-summary"><strong>${active?"Resolving verification gaps":titles[state]}</strong>
                <span>${done} of ${total} conditions</span></div>
                <progress max="${total}" value="${done}" aria-label="Conditions processed"></progress>
                <div>${batch.newly_verified} newly verified · ${batch.improved} improved · ${failed} technical errors</div>
                <div>${batch.candidates} references proposed · ${batch.descriptions} description suggestions</div>
                <div>${batch.awaiting} awaiting approval · ${batch.calls} of ${batch.max_calls} AI calls</div>
                ${current?`<strong>${esc(current)}</strong><small>${esc(batch.activity)}</small>`:""}
                ${batch.notice?`<small>${esc(batch.notice)}</small>`:""}
                ${active?`<button type="button" data-stop ${state==="stopping"?"disabled":""}>Cancel Review</button>`:
                `<details><summary>View results</summary>${rows.map(r=>`<div class="hc-gap-result"><strong>${esc(r.name)} · ${esc(combinedLabels[r.after])}</strong>
                    ${r.candidates?`<small>${count(r.candidates,"supporting reference")} awaiting approval</small>`:""}
                    ${(r.remaining || r.unresolved).length?`<small>Needs evidence · ${checkLabels((r.remaining || r.unresolved).map(c=>c.field))}</small>`:""}
                    ${[...r.notes,...r.errors].map(t=>`<small>${esc(t)}</small>`).join("")}</div>`).join("")}</details>
                <div class="hc-actions"><button type="button" data-show-queue>Review pending suggestions</button>
                ${errors.length?'<button type="button" data-retry>Retry technical errors</button>':""}</div>`}`;
        }
        if (active && !signal.aborted) {
            start.disabled=true;
            timer=setTimeout(()=>poll("progress",batch.id),1500);
        }
    }
    async function poll(action,job) {
        try {
            const result=await healthReviewRequest(action,{job});
            if (signal.aborted) return;
            batch=result.batch;
            if (running() && ["resolve","restrictions"].includes(batch.mode)) {
                if (batch.id!==started) chooseMode(batch.supporting?"support_food":batch.complete_food?"complete_food":batch.classify?"classify":batch.general?"general":batch.mode,batch.checking?"food_ai_check":undefined);
                estimate.textContent="Review in progress. You can close this window.";
            }
            if (!running()) await refreshReviews();
            draw();
            if (modal.open && !running()) calculate();
        } catch(e) {
            error.textContent=e.message;
            if (!signal.aborted && running()) timer=setTimeout(()=>poll("progress",job),6000);
        }
    }
    function openBatch(value="complete",id,defaults={},ids=null,association=null) {
        clearTimeout(timer);
        ++serial;
        estimate.textContent="Calculating scope…";
        progress.hidden=true;
        focus=association;
        get("[data-evidence-food]").hidden=!focus?.ideaId;
        evidenceFood.value=focus?.searchName || focus?.name || "";
        for(const name of ["fallback","food_protect","unchanged","passages","reclassify"]) {
            completionOptions.querySelector(`[name="${name}"]`).closest("label").hidden=!!focus?.ideaId;
        }
        proposalIds=ids;
        preview=null;
        selection.innerHTML=data.records.filter(r=>r.active).sort((a,b)=>a.name.localeCompare(b.name)).map(row=>
            `<label class="hc-check"><input type="checkbox" value="${escapeAttribute(row.id)}">${esc(row.name)}</label>`).join("");
        started=null;
        autoApprove.checked=true;
        checkCondition=ids && value==="general"?id:undefined;
        chooseMode(value,ids?(value==="general"?"food_ai_check":"food_insufficient"):id?"selected":undefined);
        if (focus) {
            get("#batchTitle").textContent=classify()?"Review classification":"Find supporting evidence";
            get("section > p").textContent=focus.conditionName+" · "+focus.name+
                (classify()?" · Review this saved link with general AI.":" · Check attached articles and discover dietary guidance for this food.");
            if(focus.ideaId) {
                get("section > p").textContent=focus.conditionName+" · Original suggestion · "+focus.name;
                for(const name of ["existing","food_discover_more"]) completionOptions.querySelector(`[name="${name}"]`).checked=true;
            }
        }
        if(ids && !checking()) {
            get("#batchTitle").textContent="Find stronger evidence";
            get("section > p").textContent="Review matching public articles and trusted dietary links for the selected suggestions. Check the budget before starting.";
        }
        for (const [key,checked] of Object.entries(defaults)) {
            const input=foodOptions.querySelector(`[name=${key}]`);
            delete input.dataset.before;
            input.checked=checked;
        }
        if (id) for (const box of selection.querySelectorAll("input")) box.checked=box.value===id;
        start.disabled=true;
        error.textContent="";
        modal.showModal();
        settings();
        poll("progress");
    };
    trigger.onclick=()=>openBatch();
    page.querySelector("[data-resolve]").onclick=()=>openBatch("resolve");
    page.querySelector("[data-find-evidence]").onclick=()=>openBatch("support_food");
    mode.onchange=()=>{chooseMode(mode.value);draw();calculate();};
    completionOptions.onchange=approvalOptions.onchange=classOptions.onchange=foodOptions.onchange=calculate;
    scope.onchange=selection.onchange=controls.onchange=calculate;
    get("[name=evidence_only]").onchange=e=>{
        for (const name of ["preserve","recheck","discover","descriptions"]) {
            const box=controls.querySelector(`[name=${name}]`);
            if(e.target.checked) {
                box.dataset.saved=String(box.checked);
                box.checked=["preserve","recheck"].includes(name);
            } else box.checked=box.dataset.saved==="true";
        }
    };
    get("[name=batchUsd]").oninput=calculate;
    foodUsd.oninput=calculate;
    evidenceFood.oninput=()=>{
        progress.hidden=true;
        started=null;
        calculate();
    };
    start.onclick=async()=>{
        if (!preview || running()) return;
        if (resolving() || (food() && !localScan())) {
            const question=preview.options.local_only?`Check public articles for ${count(preview.conditions,"condition")} with no AI calls?`:preview.options.evidence_only?
                `Recheck stored evidence for ${preview.conditions} conditions? This will refresh source pages without any AI calls.`:
                `Review ${count(preview.conditions,"condition")} with up to ${count(preview.max_calls,"AI call")}? ${preview.illustration?standardCost(preview.illustration)+". Actual charges vary.":preview.cost==null?"Pricing unavailable. Charges may apply.":"Estimated $"+preview.cost.toFixed(4)+" for one pass. Retries may add cost."}`;
            const effect=preview.options.auto_approve_ai?
                " Save only exact endorsements as AI approved in the admin library. No source verification or personal rule changes.":
                " No changes will be published.";
            if (!window.confirm(question+effect)) return;
        }
        start.disabled=true;
        error.textContent="";
        try {
            const result=await healthReviewRequest("start",{...options(),token:preview.token,confirmed:resolving() || food()});
            batch=result.batch;
            started=batch.id;
            draw();
            if (running()) progress.scrollIntoView({block:"nearest"});
            if (!running()) { await refreshReviews(); calculate(); }
        } catch(e) {
            await calculate();
            error.textContent=e.message;
        }
    };
    progress.onclick=e=>{
        if(e.target.matches("[data-food-results]")) {
            modal.close();
            if(batch.checking) return openAiQueue(checkCondition,e.target.dataset.approvalHistory==="true");
            if(batch.results?.[0]?.no_evidence) return openAiQueue(batch.results[0].id,false);
            if(batch.complete_food && batch.results?.length===1) return openAiQueue(batch.results[0].id,false,true);
            page.querySelector(batch.classify?"[data-review-class]":batch.results?.[0]?.origin==="local"?"[data-review-matches]":"[data-review-food]").click();
        }
        if(e.target.matches("[data-show-queue]")) { modal.close(); page.querySelector("[data-queue]").click(); }
        if (e.target.matches("[data-stop]")) poll("cancel",batch.id);
        if (e.target.matches("[data-retry]")) {
            if(batch.complete_food || batch.general || batch.classify || focus) {
                chooseMode(batch.supporting?"support_food":batch.complete_food?"complete_food":batch.classify?"classify":batch.general?"general":"restrictions","selected");
                for(const box of selection.querySelectorAll("input")) box.checked=batch.errors.some(r=>r.id===box.value);
            } else if(batch.mode==="restrictions") chooseMode("restrictions","food_retry");
            else if(batch.mode==="resolve") {
                chooseMode(batch.mode,"selected");
                for (const box of selection.querySelectorAll("input")) box.checked=batch.errors.some(r=>r.id===box.value);
            } else chooseMode(["content","metadata"].includes(batch.mode)?batch.mode:"complete","retry");
            calculate();
            scope.focus();
        }
    };
    get("[data-done]").onclick=()=>modal.close();
    get("[data-background] button").onclick=()=>modal.close();
    return (id,defaults,ids,mode,association)=>openBatch(mode || (!id && !ids?"general":"restrictions"),id,defaults,ids,association);
}
