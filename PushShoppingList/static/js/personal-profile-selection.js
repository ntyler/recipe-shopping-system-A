// Keep directory selection local to this dialog. The Shopping for picker has its own draft.
function bindProfileSelection({dialog,data,state,signal,esc,request,subpage,run,hasDraft,
                               available,rulePicker,refresh}) {
    const form=dialog.querySelector("form");
    const find=q=>form.querySelector(q);
    const list=find(".pp-directory"), scroller=find(".pp-body");
    const people=new Map(data.people.map(p=>[p.id,p]));
    const chosen=new Set((state.ids||[]).filter(id=>people.has(id)));
    const rows=[...list.children], key=row=>row.dataset.profileId;
    const visible=()=>rows.filter(row=>!row.hidden);
    const selected=()=>data.people.filter(p=>chosen.has(p.id));
    const active=()=>selected().filter(p=>!p.archived);
    const names=group=>group.map(p=>esc(p.name)).join(", ");
    const search=find("[type=search]"), status=find("select");
    const ready=()=>available() && form.isConnected && !signal.aborted;
    const action=(cmd,label)=>`<button type="button" data-pp-action="${cmd}">${label}</button>`;
    const control=cmd=>find('[data-pp-action="'+cmd+'"]');
    let picking=!!chosen.size, anchor, held;
    form.classList.add("pp-manage");
    find("header button").insertAdjacentHTML("beforebegin",action("select","Select"));
    const footer=find("footer");
    footer.insertAdjacentHTML("afterbegin",`<div class="pp-history" hidden>${action("undo","Undo")}${action("redo","Redo")}</div>`);
    footer.insertAdjacentHTML("afterend",`<div class="pp-batch" role="region" aria-label="Profile actions" hidden>
        <div class="pp-batch-top"><strong aria-live="polite"></strong>${action("more","••• More")}${action("cancel","Cancel")}</div>
        <div class="pp-batch-main">${action("shop","Shopping for")}${action("rules","Share rules")}</div>
        <div class="pp-options" id="ppOptions" role="group" aria-label="More actions" hidden>
            ${action("pin","Pin to shopping list")}${action("archive","Archive selected")}${action("restore","Restore selected")}
            ${action("active","Select all active profiles")}${action("visible","Select all visible profiles")}
            ${action("clear","Clear selection")}
        </div></div>`);
    const bar=find(".pp-batch"), menu=find(".pp-options");
    control("more").setAttribute("aria-controls",menu.id);
    search.value=state.query||"";
    status.value=state.filter||"all";
    const nav=document.querySelector(".app-mobile-bottom-nav");
    function fit() {
        const bottom=nav?.getClientRects().length ? Math.max(0,innerHeight-nav.getBoundingClientRect().top) : 0;
        form.style.setProperty("--pp-nav",bottom+"px");
    }
    fit();
    window.addEventListener("resize",fit,{signal});
    function options(open) {
        menu.hidden=!open;
        control("more").setAttribute("aria-expanded",String(open));
        if (open) menu.querySelector("button:enabled")?.focus({preventScroll:true});
    }
    function sync() {
        const q=search.value.trim().toLocaleLowerCase();
        form.classList.toggle("pp-picking",picking);
        footer.hidden=picking;
        bar.hidden=!picking;
        control("select").setAttribute("aria-pressed",String(picking));
        let hidden=0;
        for (const row of rows) {
            const id=key(row), p=people.get(id), checked=chosen.has(id);
            row.hidden=!(p.name+" "+(p.relationship||"")).toLocaleLowerCase().includes(q)
                || (status.value!=="all" && p.archived!==(status.value==="archived"));
            if (row.hidden && checked) hidden++;
            row.classList.toggle("pp-selected",checked);
            const box=row.querySelector("[data-pp-pick]");
            box.hidden=!picking;
            box.setAttribute("aria-checked",String(checked));
        }
        find("[data-pp-empty]").hidden=!!visible().length;
        bar.querySelector("strong").textContent=chosen.size+" selected"+(hidden?" · "+hidden+" hidden":"");
        const eligible=active();
        control("shop").disabled=control("pin").disabled=!eligible.length;
        control("rules").disabled=!data.people.some(p=>!p.archived && eligible.some(t=>t.id!==p.id)
            && data.records.some(r=>r.owner===p.id));
        control("archive").disabled=!eligible.some(p=>p.id!=="me");
        control("restore").disabled=!selected().some(p=>p.archived);
        control("clear").disabled=!chosen.size;
        control("visible").disabled=!visible().length;
        options(false);
    }
    // Keep the same card under the user's eyes when actions expand or collapse.
    function changeMode(next) {
        const {top,bottom}=scroller.getBoundingClientRect();
        const first=visible().find(el=>el.getBoundingClientRect().bottom>top);
        const rect=held?.getBoundingClientRect();
        const row=rect && rect.top>=top && rect.top<bottom ? held : scroller.scrollTop ? first : null;
        const y=row?.getBoundingClientRect().top;
        picking=next;
        if (!next) { chosen.clear(); anchor=held=null; }
        sync();
        if (row) scroller.scrollTop+=row.getBoundingClientRect().top-y;
        control("select").focus({preventScroll:true});
    }
    function toggle(row,range=false) {
        const id=key(row), cards=visible(), from=cards.indexOf(anchor), to=cards.indexOf(row);
        if (range && from>=0) {
            for (const item of cards.slice(Math.min(from,to),Math.max(from,to)+1)) chosen.add(key(item));
        } else if (!chosen.delete(id)) chosen.add(id);
        anchor=row;
        if (!picking) held=row;
        picking=true;
        sync();
    }
    function gestures() {
        if (signal.aborted) return;
        window.RecipeSelection.bind(list,{
            cards:"[data-profile-id]",links:"[data-pp-pick]",enabled:ready,
            active:()=>ready() && picking,host:dialog,scroller,signal,
            start:toggle,toggle,range:row=>toggle(row,true),cancel:()=>changeMode(false),
            blocked:()=>!ready() || !menu.hidden
        });
    }
    if (window.RecipeSelection) gestures();
    else import(document.querySelector("[data-profile-gestures]").dataset.profileGestures).then(gestures)
        .catch(()=>find("[role=alert]").textContent="Couldn’t load selection controls. Reopen this page.");
    form.addEventListener("keydown",e=>{
        if (!ready() || !picking || e.isComposing) return;
        if (e.key==="Escape" && !menu.hidden) {
            e.preventDefault();
            options(false);
            control("more").focus({preventScroll:true});
        } else if ((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==="a" && !e.target.matches("input,select")) {
            e.preventDefault();
            add(visible().map(key));
        }
    });
    function add(ids) {
        for (const id of ids) chosen.add(id);
        sync();
        control("more").focus({preventScroll:true});
    }
    search.oninput=status.onchange=sync;
    form.onsubmit=e=>e.preventDefault();
    sync();
    scroller.scrollTop=state.top||0;
    let savedTop=scroller.scrollTop;
    scroller.addEventListener("scroll",()=>{if (form.isConnected) savedTop=scroller.scrollTop;});
    const position=()=>({top:form.isConnected?scroller.scrollTop:savedTop,query:search.value,filter:status.value});
    const snapshot=()=>({...position(),ids:[...chosen]});

    async function history() {
        const entries=await window.workspaceHistory?.profileHistory?.();
        if (!entries || signal.aborted) return;
        for (const dir of ["undo","redo"]) {
            const entry=entries[dir][0], btn=control(dir);
            btn.disabled=!entry;
            if (!entry) continue;
            btn.title=btn.textContent+" "+entry.label;
            btn.onclick=()=>run(async()=>{
                if (hasDraft()) throw Error("Finish or discard your rule edits first.");
                if (!window.confirm(btn.title+"?")) return;
                const {result}=await window.workspaceHistory.profileHistory(dir,entry);
                await refresh(position(),dir==="undo"?"Change undone.":"Change restored.",result.operation);
            });
        }
        find(".pp-history").hidden=!entries.undo.length && !entries.redo.length;
    }
    history().catch(()=>find("[role=alert]").textContent="Profile history is unavailable.");

    async function send(payload) {
        if (hasDraft()) throw Error("Finish or discard your rule edits first.");
        try {
            return await request({...payload,revision:data.revision});
        } catch (error) {
            if (error.status!==409) throw error;
            await refresh(snapshot(),"Profiles changed. Check your selection and preview again.");
        }
    }
    async function review(operation, fields={}) {
        const payload={action:"batch",operation,people:[...chosen],...fields};
        const response=await send(payload);
        if (!response) return;
        const p=response.preview;
        const skipped=p.people.length-p.count;
        const lines=items=>`<ul>${items.map(line=>`<li>${esc(line)}</li>`).join("")}</ul>`;
        subpage("Review changes",`<h3>${esc(p.title)}</h3>
            <p>${p.people.length} selected${skipped?" · "+skipped+" skipped":""} · ${esc(p.selected)}</p>
            <p>${esc(p.message)}</p>
            ${p.owner?`<p>Rule owner · ${esc(p.owner)}</p>`:""}
            <strong>${p.changed?"Applies to "+p.count+" · "+esc(p.affected):"Nothing to change"}</strong>
            ${lines(p.details)}
            ${p.skipped.length?`<strong class="pp-warning">Skipped</strong>${lines(p.skipped)}`:""}`,
            "Confirm changes",p.changed?async()=>{
                const saved=await send({...payload,confirm:p});
                if (!saved) return;
                const message="Saved · "+saved.message+(saved.historyUnavailable?" · Undo unavailable":"");
                await refresh(position(),message,operation);
            }:null);
    }
    function share() {
        const targets=active();
        const sources=data.people.filter(p=>!p.archived && targets.some(t=>t.id!==p.id)
            && data.records.some(r=>r.owner===p.id));
        subpage("Share or copy rules",`<label>Rule owner<select name="owner">
            ${sources.map(p=>`<option value="${esc(p.id)}" ${p.id===data.single?"selected":""}>${esc(p.name)}</option>`).join("")}
            </select></label><p data-pp-to></p>
            <label>Action<select name="mode"><option value="share">Share the same rules</option>
            <option value="copy">Copy as independent rules</option></select></label>
            <p data-pp-mode></p><p>Health details and private notes stay with the owner.</p><div data-pp-rules></div>`,
            "Review changes",()=>review(mode.value,{owner:owner.value,
                rules:[...dialog.querySelectorAll("[name=rules]:checked")].map(el=>el.value)}));
        const owner=dialog.querySelector("[name=owner]"), mode=dialog.querySelector("[name=mode]");
        owner.onchange=()=>{
            dialog.querySelector("[data-pp-to]").innerHTML="Recipients · "+names(targets.filter(p=>p.id!==owner.value));
            dialog.querySelector("[data-pp-rules]").innerHTML=rulePicker(owner.value,[]);
        };
        mode.onchange=()=>dialog.querySelector("[data-pp-mode]").textContent=mode.value==="share"
            ?"Future edits stay synchronized. Existing recipients keep their rules."
            :"Copies are always active and can be edited independently.";
        owner.onchange();
        mode.onchange();
    }
    async function pin() {
        const {plans}=await request(null,"?lists=1");
        subpage("Pin to shopping list",`<p>Use ${names(active())} for this list only.</p>
            <label>Shopping list<select name="list">${plans.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}</select></label>`,
            "Review changes",()=>review("pin",{list:dialog.querySelector("[name=list]").value}));
    }
    form.addEventListener("click",e=>{
        if (!ready()) return;
        const cmd=e.target.closest("[data-pp-action]")?.dataset.ppAction;
        if (cmd==="more") return options(menu.hidden);
        if (!menu.hidden) options(false);
        if (cmd==="select") return changeMode(!picking);
        if (!picking) return;
        if (cmd==="cancel") return changeMode(false);
        if (cmd==="active") return add(data.people.filter(p=>!p.archived).map(p=>p.id));
        if (cmd==="visible") return add(visible().map(key));
        if (cmd==="clear") {chosen.clear();anchor=null;return add([]);}
        if (cmd==="rules") return share();
        if (cmd==="pin") return run(pin);
        if (["shop","archive","restore"].includes(cmd)) run(()=>review(cmd==="shop"?"select":cmd));
    });
}
