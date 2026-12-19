function createReviewBatch(page,data,refreshReviews) {
    const modal=page.querySelector(".hc-batch");
    const get=selector=>modal.querySelector(selector), trigger=page.querySelector("[data-batch]");
    const mode=get("[data-mode]"), scope=get("[data-scope]"), selection=get("[data-select-conditions]"), start=get("[data-start]");
    const estimate=get("[data-estimate]"), progress=get("[data-progress]"), error=get("[data-batch-error]");
    const esc=escapeHtml;
    const monitor=get(".hc-monitor");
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
    let batch, preview, serial=0, timer;
    const running=()=>["running","stopping"].includes(batch?.state);
    const options=()=>({mode:mode.value,scope:scope.value,selected:[...selection.querySelectorAll(":checked")].map(el=>el.value),
        job:batch?.id});
    async function calculate() {
        const request=++serial;
        start.disabled=true;
        selection.hidden=scope.value!=="selected";
        error.textContent="";
        estimate.textContent="Calculating scope…";
        try {
            const info=await healthReviewRequest("preview",options());
            if (serial!==request) return;
            preview=info;
            const cost=info.cost===null?"Pricing unavailable":`Estimated $${info.cost.toFixed(4)} USD`;
            estimate.innerHTML=`<strong>${info.conditions} condition${info.conditions===1?"":"s"} · ${info.total} reference${info.total===1?"":"s"}</strong>
                <small>${info.mode==="metadata"?"Extract from source · No AI calls":esc(info.model)+" · "+cost+
                    " for one pass · Up to "+info.max_calls+" AI calls"+(info.secondary?" · Second attempt with "+esc(info.secondary):"")+
                    (info.estimated_with_retry==null?"":" · Estimated $"+info.estimated_with_retry.toFixed(4)+" with all attempts")}</small>`;
            start.disabled=running() || !info.total;
        } catch(e) { estimate.textContent=e.message; }
    }
    function draw() {
        clearTimeout(timer);
        const active=running();
        mode.disabled=scope.disabled=active;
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
        const titles={stopping:"Stopping after current source",running:"Review in progress",complete:"Review complete",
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
        if (active) {
            start.disabled=true;
            timer=setTimeout(()=>poll("progress",batch.id),1500);
        }
    }
    async function poll(action,job) {
        try {
            const result=await healthReviewRequest(action,{job});
            batch=result.batch;
            draw();
            if (!running()) refreshReviews();
            if (modal.open && !running()) calculate();
        } catch(e) {
            error.textContent=e.message;
            if (running()) timer=setTimeout(()=>poll("progress",job),6000);
        }
    }
    trigger.onclick=()=>{
        clearTimeout(timer);
        selection.innerHTML=data.records.filter(r=>r.active).sort((a,b)=>a.name.localeCompare(b.name)).map(row=>
            `<label class="hc-check"><input type="checkbox" value="${escapeAttribute(row.id)}">${esc(row.name)}</label>`).join("");
        scope.value="none";
        mode.value="complete";
        start.disabled=true;
        error.textContent="";
        modal.showModal();
        settings();
        poll("progress");
    };
    mode.onchange=scope.onchange=selection.onchange=calculate;
    start.onclick=async()=>{
        start.disabled=true;
        error.textContent="";
        try {
            const result=await healthReviewRequest("start",{...options(),token:preview.token});
            batch=result.batch;
            draw();
            if (!running()) { refreshReviews(); calculate(); }
        } catch(e) {
            await calculate();
            error.textContent=e.message;
        }
    };
    progress.onclick=e=>{
        if (e.target.matches("[data-stop]")) poll("cancel",batch.id);
        if (e.target.matches("[data-retry]")) {
            scope.value="retry";
            mode.value=["content","metadata"].includes(batch.mode)?batch.mode:"complete";
            calculate();
            scope.focus();
        }
    };
    get("[data-done]").onclick=()=>modal.close();
}
