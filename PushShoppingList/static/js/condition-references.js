// Reference inputs belong to the open condition draft. Only Apply transfers their values.
function createConditionReferences(dialog, {trusted, validText, today, refresh}) {
    const find=selector=>dialog.querySelector(selector);
    const list=find("[data-references]"), add=find("[data-add-ref]"), toggle=find("[data-toggle-all]");
    const menu=find("[data-ref-menu]");
    const cards=()=>[...list.children];
    const field=(card,name)=>card.querySelector(`[name="${name}"]`);
    const open=card=>!card.querySelector(".hc-source-fields").hidden;
    const publishers=[
        ["niddk.nih.gov","NIDDK"],["nih.gov","National Institutes of Health"],
        ["medlineplus.gov","MedlinePlus"],["cdc.gov","CDC"],["fda.gov","FDA"]
    ];
    let serial=0, anchor;
    function read(card) {
        const value=name=>field(card,name).value.trim();
        return {url:value("url"),title:value("title"),publisher:value("publisher"),
            notes:value("notes"), source_date:value("source_date"), dietary:value("dietary"),
            reviewed_at:value("ref-date") || null};
    }
    function tools() {
        const count=list.childElementCount;
        dialog.querySelectorAll("[data-count-refs]").forEach(el=>el.textContent="("+count+")");
        add.disabled=count>=6;
        find("[data-ref-limit]").hidden=!add.disabled;
        find("[data-ref-empty]").hidden=!!count;
        toggle.hidden=count<2;
        toggle.textContent=cards().every(open)?"Collapse all":"Expand all";
    }
    function expand(card,expanded) {
        card.querySelector(".hc-source-fields").hidden=!expanded;
        card.querySelector("[data-fold]").setAttribute("aria-expanded",String(expanded));
    }
    function append(url="",info={},expanded=true) {
        const card=find("#hcReference").content.firstElementChild.cloneNode(true);
        const fields=card.querySelector(".hc-source-fields");
        fields.id="hcSource"+(++serial);
        card.querySelector("[data-ref-error]").id=fields.id+"Error";
        card.querySelector("[data-fold]").setAttribute("aria-controls",fields.id);
        field(card,"url").value=url;
        for (const name of ["title","publisher","notes","source_date","dietary"]) field(card,name).value=info[name] || "";
        field(card,"ref-date").max=today;
        field(card,"ref-date").value=info.reviewed_at || "";
        // An administrator's review only applies to the URL they actually read.
        field(card,"url").oninput=()=>{ field(card,"ref-date").value=""; };
        expand(card,expanded);
        list.append(card);
        return card;
    }
    function addCard() {
        if (list.childElementCount>=6) return;
        const card=append();
        refresh();
        field(card,"url").focus();
    }
    function remove(card) {
        if (Object.values(read(card)).some(Boolean) && !window.confirm("Remove this reference from the draft?")) return;
        card.remove();
        refresh();
        add.focus();
    }
    async function copy(card) {
        const url=read(card).url, feedback=card.querySelector("[role=status]");
        if (!trusted(url)) return;
        try {
            await navigator.clipboard.writeText(url);
            feedback.textContent="URL copied";
        } catch {
            expand(card,true);
            tools();
            field(card,"url").select();
            feedback.textContent="URL selected. Use your device’s Copy command.";
        }
        setTimeout(()=>{feedback.textContent="";},3000);
    }
    function summary(card,record) {
        const get=s=>card.querySelector(s);
        const host=trusted(record.url)?new URL(record.url).hostname.replace(/^www\./,""):"";
        const publisher=publishers.find(([domain])=>host===domain || host.endsWith("."+domain))?.[1];
        const suggestion=get("[data-suggest]");
        suggestion.hidden=!!record.publisher || !publisher;
        suggestion.textContent=publisher?"Use "+publisher:"";
        suggestion.dataset.publisher=publisher || "";
        get("[data-publisher]").textContent=record.publisher || host || "New reference";
        get("[data-source-title]").textContent=record.title;
        get("[data-domain]").textContent=record.publisher?host:"";
        const date=get("[data-review]");
        date.classList.toggle("hc-unreviewed",!record.reviewed_at);
        date.textContent=record.reviewed_at ? "Admin reviewed "+record.reviewed_at : "No admin review";
        get("[data-notes] summary span").textContent=record.notes?"(1)":"";
        const link=get("[data-open-ref]");
        link.hidden=!host;
        field(card,"url").title=record.url;
        link.setAttribute("aria-label","Open "+(record.title || host)+" in a new tab");
        if (host) link.href=record.url;
        else link.removeAttribute("href");
        get("[data-copy]").disabled=!host;
    }
    function proposalError(name,value,limit) {
        if (name==="source_date") {
            const iso=value+"-01".repeat(Math.max(0,3-value.split("-").length));
            const parsed=new Date(iso);
            if (!/^(?!0000)\d{4}(-\d\d){0,2}$/.test(value) || isNaN(parsed) ||
                parsed.toISOString().slice(0,10)!==iso || iso>today) {
                return "Use a valid source date through today in YYYY, YYYY-MM or YYYY-MM-DD format.";
            }
        } else if (!validText(value,limit)) {
            return "Use plain text in the "+name+" field. Keep links in the URL field.";
        }
        return "";
    }
    function collect() {
        const references=[], metadata={};
        let error="";
        for (const card of cards()) {
            const record=read(card);
            const {url,...info}=record;
            summary(card,record);
            const errors=[];
            function fail(name,message) {
                field(card,name).setAttribute("aria-invalid","true");
                field(card,name).setAttribute("aria-describedby",card.querySelector("[data-ref-error]").id);
                errors.push(message);
            }
            card.querySelectorAll("[aria-invalid]").forEach(el=>{
                el.removeAttribute("aria-invalid");
                el.removeAttribute("aria-describedby");
            });
            if (!trusted(url)) fail("url","Use a direct HTTPS link from NIH, MedlinePlus, CDC or FDA.");
            else if (references.includes(url)) fail("url","Remove the duplicate URL or choose another source.");
            if (!field(card,"ref-date").validity.valid) fail("ref-date","Use a valid review date through today.");
            for (const name of ["source_date","title","publisher","notes","dietary"]) {
                const message=info[name] && proposalError(name,info[name],field(card,name).maxLength);
                if (message) {
                    fail(name,message);
                    if (name==="notes") card.querySelector("[data-notes]").open=true;
                    if (name==="dietary") card.querySelector("[data-dietary]").open=true;
                }
            }
            card.querySelector("[data-ref-error]").textContent=errors.join(" ");
            if (errors.length) {
                expand(card,true);
                error ||= errors[0];
            }
            references.push(url);
            if (Object.values(info).some(Boolean)) metadata[url]=info;
        }
        tools();
        if (!references.length) error="Add at least one trusted reference.";
        return {references,metadata,error};
    }
    function load(record,section) {
        list.replaceChildren();
        const adding=section==="new-ref" && record.references.length<6;
        const first=section==="unreviewed"
            ? Math.max(0,record.references.findIndex(url=>!record.reference_details?.[url]?.reviewed_at)) : 0;
        record.references.forEach((url,index)=>append(url,record.reference_details?.[url],!adding && index===first));
        if (adding || !record.references.length) append();
        find(".hc-ref-tools details").open=false;
        return field(adding?list.lastElementChild:list.children[first],"url");
    }
    function position() {
        if (anchor) MasterDataAliasEditor.positionPopover(menu,anchor);
    }
    menu.addEventListener("beforetoggle",event=>{
        if (event.newState==="closed") {
            anchor?.setAttribute("aria-expanded","false");
            anchor=null;
        }
    });
    window.masterEditor.listen(window, "resize",position);
    dialog.addEventListener("scroll",position,true);
    menu.onclick=e=>{
        const button=e.target.closest("button");
        if (!button || !anchor) return;
        const card=anchor.closest("article");
        anchor.focus({preventScroll:true});
        menu.hidePopover();
        if (button.hasAttribute("data-menu-copy")) copy(card);
        else remove(card);
    };
    list.onclick=e=>{
        const button=e.target.closest("button");
        if (!button) return;
        const card=button.closest("article");
        if (button.hasAttribute("data-fold")) {
            expand(card,!open(card));
            tools();
        } else if (button.hasAttribute("data-suggest")) {
            const input=field(card,"publisher");
            if (!input.value.trim()) input.value=button.dataset.publisher;
            input.focus();
            refresh();
        } else if (button.hasAttribute("data-copy")) copy(card);
        else if (button.hasAttribute("data-remove-ref")) remove(card);
        else if (button.hasAttribute("data-options")) {
            anchor=button;
            button.setAttribute("aria-expanded","true");
            find("[data-menu-copy]").disabled=!trusted(read(card).url);
            menu.showPopover();
            position();
            menu.querySelector("button:enabled").focus({preventScroll:true});
        }
    };
    toggle.onclick=()=>{
        const expandAll=!cards().every(open);
        for (const card of cards()) expand(card,expandAll);
        tools();
    };
    add.onclick=addCard;
    return {load,collect,expand,cards,read,proposalError,append};
}
