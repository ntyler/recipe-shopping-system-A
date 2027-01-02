// One website monitor follows a saved menu across all of its linked cookbooks.
window.MenuMonitor = (()=>{
    "use strict";
    const topics={added:"Added dishes",removed:"Removed dishes",prices:"Prices",hours:"Service hours",details:"Dish details",issues:"Check issues"};
    const kinds={added:"New dish",removed:"Removed",increase:"Price up",decrease:"Price down",price:"Price",
        description:"Description",category:"Category",renamed:"Name",hours:"Service hours",review:"Check match"};
    const channels={restaurant:"Restaurant",pickup:"Online ordering",delivery:"Delivery"};
    const stamp=value=>value?new Date(value).toLocaleString(undefined,{month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"}):"Never";
    const el=(tag,text="",cls="")=>{
        const n=document.createElement(tag);
        if (cls) n.className=cls;
        if (text) n.textContent=text;
        return n;
    };
    const line=(...kids)=>{
        const n=el("div","","mm-line");
        n.append(...kids);
        return n;
    };
    const button=(name,press,cls="")=>{
        const n=el("button",name,cls);
        n.type="button";
        n.onclick=press;
        return n;
    };
    const label=(name,control)=>{
        const n=el("label",name,"mm-label");
        control.setAttribute("aria-label",name);
        n.append(control);
        return n;
    };
    const select=(choices,value)=>{
        const n=el("select");
        for(const [k,v] of Object.entries(choices)) n.append(new Option(v,k));
        n.value=value;
        return n;
    };
    const checkbox=(name,on=false)=>{
        const n=el("input");
        n.type="checkbox";
        n.checked=on;
        n.setAttribute("aria-label",name);
        return n;
    };
    const summary=m=>m?.checking?"Checking website…":m?.count?m.count+" "+(m.count===1?"change":"changes"):
        m?.issue?"Check issue":!m?.frequency?"Set up":!m.enabled?"Paused":m.frequency==="manual"?"Manual":"Monitoring";
    function matches({monitor:m},filter) {
        return ({enabled:m?.enabled,updates:m?.count,prices:m?.counts?.prices,hours:m?.counts?.hours,
            issues:m?.issue,never:!m?.checked})[filter];
    }
    function card(row,open) {
        const m=row.monitor;
        const main=button(summary(m),()=>open(row),"mm-indicator");
        main.setAttribute("aria-label",(m.count?"Review website changes":"Manage monitoring")+" · "+row.name);
        const box=line(main);
        box.classList.add("mm-strip");
        box.dataset.state=m.issue?"issue":m.count?"updated":m.enabled?"on":"off";
        if(m.enabled) {
            const check=button("Check now",()=>open(row,true));
            check.disabled=m.checking;
            box.append(check);
        }
        const changes={added:"added",removed:"removed",prices:"price change",hours:"service change",details:"dish edit"};
        const stats=Object.entries(m.counts || {}).map(([k,v])=>v+" "+changes[k]+
            (v>1 && k!=="added" && k!=="removed"?"s":"")).join(" · ");
        box.append(el("small",[m.enabled?"":"Paused",stats,m.checked?"Checked "+stamp(m.checked):"Never checked"].filter(Boolean).join(" · ")));
        return box;
    }

    function open(rows,chosen,book,checkNow=false) {
        const host=el("div","","ml"), dialog=el("dialog","","mm-panel");
        dialog.setAttribute("aria-label","Smart Menu Monitoring");
        const heading=el("header"), tabs=el("nav"), main=el("section"), footer=el("footer"), alert=el("div","","mm-alert");
        alert.setAttribute("role","status");
        dialog.append(heading,tabs,main,alert,footer);
        host.append(dialog);
        (document.fullscreenElement || document.body).append(host);
        dialog.showModal();
        let model, row=chosen, busy=false, tab="", dirty=false;
        const abandon=()=>!busy && (!dirty || confirm("Discard your unsaved selections?"));
        const close=button("×",()=>{if(abandon()) dialog.close();},"mm-close");
        close.setAttribute("aria-label","Close monitoring");
        dialog.oncancel=e=>{if(!abandon())e.preventDefault();};
        dialog.onclose=()=>host.remove();
        function message(value="",error=false) {
            alert.hidden=!value;
            alert.textContent=value;
            alert.classList.toggle("mm-error",error);
        }
        function reset() {
            for(const block of [heading,tabs,main,footer]) block.replaceChildren();
            dirty=false;
            main.scrollTop=0;
            message();
        }
        function overview() {
            reset();
            heading.append(el("h2","Smart Menu Monitoring"),close);
            const search=el("input");
            search.type="search";
            search.placeholder="Search menus and versions";
            search.setAttribute("aria-label",search.placeholder);
            const filter=select({"":"All menus",updates:"Updates available",enabled:"Monitoring enabled",
                prices:"Price changes",hours:"Service hours",issues:"Monitoring issues",never:"Never checked"},"");
            filter.setAttribute("aria-label","Filter monitored menus");
            tabs.append(search,filter);
            const sorted=rows.filter(r=>r.monitorUrl).sort((a,b)=>Number(!!b.monitor?.count)-Number(!!a.monitor?.count) ||
                Number(!!b.monitor?.issue)-Number(!!a.monitor?.issue) || Number(!!b.monitor?.enabled)-Number(!!a.monitor?.enabled));
            function show(){
                main.replaceChildren();
                for(const r of sorted){
                    const name=[r.name,r.versionName].filter(Boolean).join(" · ");
                    if ((filter.value && !matches(r,filter.value)) || !name.toLowerCase().includes(search.value.toLowerCase())) continue;
                    const choose=button("",()=>{row=r;request("get");},"mm-choice");
                    const info=el("span");
                    info.append(el("strong",name),el("small",r.monitor?.frequency?
                        [channels[r.monitor.channel],r.monitor.frequency,"Checked "+stamp(r.monitor.checked)].join(" · "):
                        [r.restaurant!==r.name?r.restaurant:"",r.book,r.count+" dishes"].filter(Boolean).join(" · ")));
                    choose.append(info,el("b",summary(r.monitor)+"  ›",r.monitor?.issue?"mm-warn":""));
                    main.append(choose);
                }
                if(!main.childElementCount) main.append(el("p","No menus match those filters."));
            }
            filter.onchange=search.oninput=show;
            show();
            footer.append(el("small","One check per menu, shared across its linked cookbooks."),button("Done",()=>dialog.close()));
        }
        async function request(action,extra={},destination="") {
            if (busy) return;
            busy=true;
            for (const block of [heading,tabs,main,footer]) block.inert=true;
            message(action==="get"?"Loading menu…":action==="check"?"Checking the restaurant website…":"Saving…");
            try {
                const url=new URL(row.monitorUrl,location.href);
                url.searchParams.set("key",row.id);
                const response=await fetch(url,{cache:"no-store",method:action==="get"?"GET":"POST",
                    headers:{Accept:"application/json","Content-Type":"application/json","X-Requested-With":"fetch"},
                    body:action==="get"?undefined:JSON.stringify({key:row.id,token:model?.token,action,...extra})});
                const result=await response.json();
                if(!response.ok) throw Error(result.error || "Could not load the website check.");
                model=result;
                // The collection may replace this card on refresh. Keep the dialog's private overview current.
                if(row.id!==model.key)row={...row,id:model.key};
                row.monitor=model.status;
                if(action!=="get"){
                    ActiveMenus.notify(book,"save");
                    document.dispatchEvent(new Event("notifications:changed"));
                }
                render(destination || (model.status.frequency?"review":"settings"));
                if(model.saved) {
                    const saved=model.saved;
                    message(saved.copy?"New menu saved. The original is unchanged.":"Selected changes saved to version history.");
                    if(saved.hours) {
                        alert.append(button("Review schedule",()=>{
                            dialog.close();
                            MenuSchedule.open(book,true,saved.id);
                        },"ml-main"));
                    }
                } else if (action==="snooze") message("Reminder set for "+stamp(model.snooze)+".");
                else if(action==="dismiss") message("Notification dismissed. Your changes are still available.");
                else if(action==="ignore") message("Kept your saved values. A new website change will appear again.");
                else if(action==="save") message("Monitoring saved. Your menu stays unchanged until you approve updates.");
                return true;
            } catch(err) {
                message(err.message,true);
                if(action==="get") heading.replaceChildren(el("h2","Menu monitoring"),close);
            } finally {
                busy=false;
                for(const block of [heading,tabs,main,footer]) block.inert=false;
            }
            return false;
        }
        function render(view) {
            reset();
            tab=view;
            const title=el("div");
            title.append(el("small","Smart Menu Monitoring"),el("h2",[model.name,row.versionName].filter(Boolean).join(" · ")));
            heading.append(button("‹ Menus",()=>{if(abandon())overview();}),title,close);
            for (const [key,name] of Object.entries({review:"Changes",settings:"Monitoring",history:"History"})) {
                const pick=button(name+(key==="review" && model.changes.length?" · "+model.changes.length:""),()=>{
                    if(key!==tab && abandon()) render(key);
                });
                pick.setAttribute("aria-pressed",String(view===key));
                tabs.append(pick);
            }
            if(model.status.enabled) {
                const check=button("Check now",()=>{if(abandon())request("check");},"mm-now");
                check.disabled=!!model.status.checking;
                tabs.append(check);
            }
            if(view==="settings") settings();
            else if(view==="review") review();
            else history();
        }
        function settings() {
            const s=model.settings;
            const url=el("input");
            url.type="url";url.value=s.url;url.placeholder="https://restaurant.example/menu";
            const channel=select(channels,s.channel);
            const frequency=select({daily:"Daily",weekly:"Weekly",monthly:"Monthly · 30 days",manual:"Manual only"},s.frequency);
            const mode=select({all:"All changes",selected:"Selected changes",favorites:"Favorite dishes and check issues",digest:"Daily digest"},s.mode);
            main.append(el("h3","Website source"),label("Public menu link",url));
            if(model.sources.length){
                const options=line();
                model.sources.forEach((v,i)=>{
                    const link=button(new URL(v).hostname+(model.sources.length>1?" · "+(i+1):""),()=>{url.value=v;dirty=true;});
                    link.title=v;
                    options.append(link);
                });
                main.append(options);
            }
            main.append(el("small","Use a public menu, ordering page or searchable PDF. Checks use HTTPS and run while the server is running."),
                line(label("Source type",channel),label("Check frequency",frequency)),el("h3","In-app notifications"),label("Notify me about",mode));
            const options=line(), choices={};
            for(const [k,name] of Object.entries(topics)){
                choices[k]=checkbox(name,s.topics.includes(k));
                const item=el("label");
                item.append(choices[k],el("span",name));
                options.append(item);
            }
            const note=el("small");
            mode.onchange=()=>{
                options.hidden=mode.value!=="selected";
                note.textContent=mode.value==="digest"?"Pending updates are grouped after midnight UTC.":"Open the notification bell to review updates.";
            };
            mode.onchange();
            main.append(options,note);
            const watch=el("details","","mm-favorites");
            const title=el("summary"), find=el("input"), dishes=el("div");
            find.type="search";
            find.placeholder="Find a favorite dish";
            find.setAttribute("aria-label",find.placeholder);
            const favorites=new Set(s.favorites);
            function list() {
                title.textContent="Favorite dish alerts · "+favorites.size;
                dishes.replaceChildren();
                for(const name of new Set([...(s.favorites || []),...(model.dishes || [])])) {
                    if(!name.toLowerCase().includes(find.value.toLowerCase())) continue;
                    const box=checkbox(name,favorites.has(name)), row=el("label");
                    box.onchange=()=>{
                        if(box.checked)favorites.add(name);else favorites.delete(name);
                        title.textContent="Favorite dish alerts · "+favorites.size;
                    };
                    row.append(box,el("span",name));
                    dishes.append(row);
                }
            }
            find.oninput=list;
            watch.ontoggle=()=>{if(watch.open) list();};
            title.textContent="Favorite dish alerts · "+favorites.size;
            watch.append(title,el("small","Watch for price drops, removals and returns, even when you keep your own prices."),find,dishes);
            watch.open=mode.value==="favorites";
            mode.addEventListener("change",()=>{if(mode.value==="favorites")watch.open=true;});
            main.append(watch);
            main.oninput=()=>{if(tab==="settings")dirty=true;};
            if(model.status.frequency) {
                main.append(el("h3","Manage this monitor"));
                const actions=line();
                if(s.enabled) actions.append(button("Pause monitoring",()=>{if(abandon())request("pause",{},"settings");}));
                if(model.ignored) actions.append(button("Show ignored ("+model.ignored+")",()=>{if(abandon())request("reset");}));
                actions.append(button("Remove monitor",()=>{
                    if(confirm("Remove this monitor, its check history and pending alerts? Your saved menu will stay.")) request("forget");
                },"ml-danger"));
                main.append(actions);
            }
            async function save(run) {
                const changed=!!model.status.frequency && (s.url!==url.value.trim() || s.channel!==channel.value);
                if(changed && !confirm("Start a new source history? Previous website results, alerts and price observations will be cleared."))return;
                const selected=Object.keys(choices).filter(k=>choices[k].checked);
                if(await request("save",{reset:changed, settings:{url:url.value.trim(),frequency:frequency.value,
                    channel:channel.value,mode:mode.value,topics:selected,favorites:[...favorites]}}) && run) await request("check");
            }
            footer.append(button(!s.enabled && model.status.frequency?"Resume monitoring":"Save settings",()=>save(false)),
                button("Save & check now",()=>save(true),"ml-main"));
        }
        function sourceInfo(){
            const s=model.status;
            const info=el("div","","mm-source");
            const link=el("a",[channels[model.settings.channel],new URL(model.resolved || model.settings.url).hostname,"↗"].join(" · "));
            link.href=model.resolved || model.settings.url;
            link.target="_blank";link.rel="noopener noreferrer";
            info.append(link,el("small",[model.method,s.enabled?s.frequency:"Paused","Checked "+stamp(s.checked),
                s.next?"Next "+stamp(s.next):""].filter(Boolean).join(" · ")));
            main.append(info);
        }
        function review(restore=[]) {
            if(!model.status.frequency) {
                main.append(el("h3","Monitor this restaurant"),el("p","Choose a website to compare new dishes, prices and service hours with your saved menu."),
                    button("Set up monitoring",()=>render("settings"),"ml-main"));
                return;
            }
            sourceInfo();
            if(model.error) main.append(el("div",model.error+(model.lastSuccess?" Showing results from "+stamp(model.lastSuccess)+".":""),"mm-warning"));
            for(const note of model.warnings) main.append(el("div",note,"mm-warning"));
            for(const note of model.watched || []) main.append(el("div",note,"mm-stat"));
            const selected=new Set(restore), groups=line(), changes=model.changes;
            for(const s of model.stats) main.append(el("div","Total for "+s.count+" matched dishes · "+s.currency+s.before+" → "+
                s.currency+s.after+" "+(s.percent?"("+s.percent+")":""),"mm-stat"));
            const alertActions=line();
            if(model.status.enabled && (changes.length || model.error || model.warnings.length)) {
                alertActions.append(button("Remind tomorrow",()=>{if(abandon()) request("snooze");}),
                    button("Dismiss alert",()=>{if(abandon()) request("dismiss");}));
            }
            if(!changes.length) {
                main.append(el("h3",model.error?"Check needs attention":!model.status.checked?"Ready for the first check":"No new changes to review"),
                    el("p","Your saved dishes and recurring schedule are unchanged."));
                footer.append(alertActions,button("Done",()=>dialog.close()));
                return;
            }
            const apply=button("",()=>confirmChanges(false),"ml-main");
            const copy=button("Save as copy",()=>confirmChanges(true),model.copyOnly?"ml-main":"");
            const ignore=button("Ignore selected",()=>request("ignore",{ids:[...selected]}));
            const count=el("strong");
            const list=el("div","","mm-list");
            const all=button("Select all",()=>{for(const c of changes) selected.add(c.id);update();});
            const clear=button("Clear",()=>{selected.clear();update();});
            const boxes=[];
            function update(){
                dirty=selected.size>0;
                count.textContent=selected.size+" of "+changes.length+" selected";
                apply.textContent="Apply selected ("+selected.size+")";
                ignore.disabled=!selected.size;
                apply.disabled=copy.disabled=!selected.size || !!model.error;
                for(const [id,box] of boxes) box.checked=selected.has(id);
            }
            groups.append(all,clear);
            for(const [group,name] of Object.entries(topics)) {
                const batch=changes.filter(c=>c.group===group);
                if(!batch.length)continue;
                groups.append(button(name+" · "+batch.length,()=>{
                    const deselect=batch.every(c=>selected.has(c.id));
                    batch.forEach(c=>deselect?selected.delete(c.id):selected.add(c.id));
                    update();
                }));
            }
            const head=el("div","","mm-columns");
            head.append(el("span","Change"),el("span","Saved menu"),el("span","Website"));
            list.append(head);
            for(const c of changes){
                const tile=el("label","","mm-row");
                tile.dataset.kind=c.kind;
                const box=checkbox(kinds[c.kind]+" · "+c.name);
                box.onchange=()=>{if(box.checked)selected.add(c.id);else selected.delete(c.id);update();};
                boxes.push([c.id,box]);
                const name=el("span");
                name.append(el("b",c.name),el("small",kinds[c.kind]+(c.percent?" · "+c.percent:"")));
                const prev=el("span",c.before || "—","mm-before"), next=el("span",c.after || "—","mm-after");
                tile.append(box,name,prev,next);
                const notes=[c.confidence!=="high"?c.confidence+" confidence":"",...(c.evidence || []).map(e=>
                    (e.page?"Page "+e.page+" · ":"")+e.text)].filter(Boolean);
                if(notes.length) tile.append(el("small",notes.join(" · "),"mm-evidence"));
                list.append(tile);
            }
            main.append(groups,list,alertActions);
            footer.append(count,ignore,copy);
            if(!model.copyOnly)footer.append(apply);
            update();
            function confirmChanges(asCopy){
                const ids=[...selected];
                const chosen=changes.filter(c=>selected.has(c.id));
                const uncertain=chosen.some(c=>c.kind==="review");
                const name=el("input");
                name.value="Website update"; name.maxLength=80;
                main.replaceChildren(el("h3",asCopy?"Save a separate menu?":"Update this saved menu?"),
                    el("p",asCopy?"The original menu and schedule will stay unchanged.":"This creates a restorable revision. Auto-sync menus will reflect the edits. Fixed revisions stay pinned."));
                if(asCopy) main.append(label("Version name",name));
                if(chosen.some(c=>c.kind==="hours"))main.append(el("div","New hours become suggestions. Review the recurring schedule separately.","mm-stat"));
                if(uncertain)main.append(el("div","Check that the uncertain matches below refer to the same dishes. Confirming accepts the website name, description and price.","mm-warning"));
                for(const c of chosen)main.append(el("div",c.name+" · "+(c.before||"—")+" → "+(c.after||"—"),"mm-confirm"));
                main.scrollTop=0;
                footer.replaceChildren(button("Back to changes",()=>{main.replaceChildren();footer.replaceChildren();review(ids);}),
                    button(asCopy?"Confirm copy":"Confirm update",()=>request(asCopy?"copy":"apply",{ids,name:name.value,confirmed:true,matched:uncertain}),"ml-main"));
            }
        }
        function history() {
            if(model.status.frequency) sourceInfo();
            main.append(el("h3","Price history"));
            if(!model.prices.length) main.append(el("p","Price movements will appear after a website change."));
            else {
                const search=el("input"), results=el("div");
                search.type="search";search.placeholder="Find a dish";search.setAttribute("aria-label","Find a dish");
                search.oninput=()=>{
                    results.replaceChildren();
                    for(const p of model.prices){
                        if(!p.name.toLowerCase().includes(search.value.toLowerCase()))continue;
                        results.append(line(el("strong",p.name),el("span",p.before+" → "+p.after+" "+(p.percent||"")),el("small",stamp(p.at))));
                    }
                };
                search.oninput();
                main.append(search,results);
            }
            main.append(el("h3","Check history"));
            if(!model.history.length) main.append(el("p","No checks yet."));
            for (const h of model.history) main.append(line(el("small",stamp(h.at)),el("span",h.message)));
            footer.append(button("Done",()=>dialog.close()));
        }
        if(row)request("get").then(ok=>{if(ok && checkNow)request("check");});
        else overview();
    }
    return {open,card,matches};
})();
