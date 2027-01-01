// Both libraries and Restaurant Menu edit the same private cookbook schedule.
window.MenuSchedule = (() => {
    "use strict";
    const week = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
    const all = week.map((_,i)=>i);
    const templates = {
        Breakfast:["07:00","11:00",all], Lunch:["11:00","16:00",all], Dinner:["16:00","22:00",all],
        Brunch:["09:00","14:00",[5,6]], "Happy hour":["15:00","17:00",all.slice(0,5)],
        Custom:["12:00","14:00",all]
    };
    const palette = ["#e49b31","#249c8a","#8681ec","#e47490","#42a4d9"];
    const color = (row,index) => palette[(Object.keys(templates).indexOf(row.label)+1 ||
        (index%palette.length+1))-1] || palette[0];
    const pad = v=>String(v).padStart(2,"0");
    const minutes = value => Number(value.slice(0,2))*60+Number(value.slice(3));
    const clock = value => pad(Math.floor(value/60)%24)+":"+pad(value%60);
    const short = value => {
        const h=Math.floor(value/60)%24, m=value%60;
        return (h%12 || 12)+(m?":"+pad(m):"")+(h<12?"am":"pm");
    };
    const toDay = iso=>new Date(iso+"T12:00:00Z");
    const dayName = (iso,opts={month:"short",day:"numeric"})=>toDay(iso).toLocaleDateString(undefined,{...opts,timeZone:"UTC"});
    const shift = (iso,days)=>new Date(toDay(iso).getTime()+days*86400000).toISOString().slice(0,10);
    const daysLabel = days => {
        const key = days.slice().sort().join("");
        return key==="0123456"?"Every day":key==="01234"?"Weekdays":key==="56"?"Weekends":days.map(i=>week[i]).join(", ");
    };
    function el(tag,cls="",text="") {
        const item = document.createElement(tag);
        if (cls) item.className = cls;
        if (text) item.textContent = text;
        return item;
    }
    const group = (...nodes)=>{
        const row=el("div","msch-line");
        row.append(...nodes);
        return row;
    };
    function btn(text,run,cls="") {
        const item=el("button",cls,text);
        item.type="button";
        item.onclick=run;
        return item;
    }
    function label(name,field) {
        const item=el("label","",name);
        field.setAttribute("aria-label",name);
        item.append(field);
        return item;
    }
    function input(type,value) {
        const control=el("input");
        control.type=type;
        control.value=value || "";
        return control;
    }
    function select(options,value,onChange) {
        const control=el("select");
        for (const [id,text] of options) control.append(new Option(text,id));
        control.value=value;
        if (onChange) control.onchange=()=>onChange(control.value);
        return control;
    }
    const panel = title=>{
        const dialog=el("dialog","msch");
        dialog.setAttribute("aria-label",title);
        return dialog;
    };
    function open(book="",detect=false,focus="",linkedOnly=false) {
        const host=el("div","ml ma-stack"), dialog=panel("Manage schedule");
        const body=el("div","msch-body"), heading=el("div","msch-head"), footer=el("div","msch-foot");
        const notice=el("div","msch-message");
        notice.setAttribute("role","status");
        dialog.append(heading,body,notice,footer);
        host.append(dialog);
        (document.fullscreenElement || document.body).append(host);
        dialog.showModal();
        const api = ActiveMenus.scheduleApi;
        let model, draft, simulation, at="", dirty=false, busy=false, ticket=0;
        const abandon = ()=>!busy && (!dirty || confirm("Discard your unsaved schedule changes?"));
        const close=btn("×",()=>{if(abandon()) dialog.close();},"msch-close");
        close.setAttribute("aria-label","Close schedule");
        dialog.oncancel=e=>{if(!abandon())e.preventDefault();};
        dialog.onclose=()=>{ticket++;host.remove();};
        function message(value="",error=false) {
            notice.hidden=!value;
            notice.textContent=value;
            notice.classList.toggle("msch-error",error);
        }
        function lock(value) {
            busy=body.inert=footer.inert=heading.inert=value;
        }
        function modal(title) {
            const form=panel(title);
            form.classList.add("msch-modal");
            const close=btn("×",()=>form.close(),"msch-close");
            close.setAttribute("aria-label","Cancel");
            form.append(group(el("h3","",title),close));
            host.append(form);
            form.onclose=()=>form.remove();
            return form;
        }
        async function load(id) {
            const request=++ticket;
            lock(true);
            heading.replaceChildren(el("h2","","Manage schedule"),close);
            message("Loading menu versions…");
            try {
                const data=await api({book:id,menu:focus,zone:Intl.DateTimeFormat().resolvedOptions().timeZone});
                if (request!==ticket) return;
                model=data;
                book=model.book;
                model.menus.sort((a,b)=>Number(b.linked.includes(book))-Number(a.linked.includes(book)) ||
                    a.title.localeCompare(b.title));
                draft=structuredClone(model.plan || {zone:model.zone,rules:[],fallback:null});
                at=""; dirty=false;
                if (await simulate(draft,false) && detect) {
                    detect=false;
                    review(focus);
                }
            } catch(e) {message(e.message,true);}
            finally {lock(false);}
        }
        async function simulate(candidate,changed=true,when=at,errorBox=null) {
            const request=++ticket;
            lock(true);
            message("Checking service times…");
            try {
                const data=await api({book,action:"preview",plan:candidate,at:when},true);
                if (request!==ticket) return false;
                draft=candidate;
                simulation=data;
                at=when;
                dirty ||= changed;
                message();
                render();
                return true;
            } catch(e) {
                if (errorBox) {
                    message();
                    errorBox.textContent=e.message;
                } else message(e.message,true);
                return false;
            } finally {lock(false);}
        }
        async function publish(action) {
            if (busy) return;
            if (action==="remove" && !confirm("Remove this schedule and keep the current selection?")) return;
            if (action==="pause" && !confirm("Pause automatic switching and keep the current selection?")) return;
            if (action==="undo_suggestions" && !confirm("Restore the schedule and menu selection from before the last suggested changes?")) return;
            if (action==="save") {
                const ids=new Set([draft.fallback,...draft.rules.map(row=>row.target)].filter(Boolean).map(t=>t.id));
                const extra=model.menus.filter(m=>ids.has(m.id) && !m.linked.includes(book));
                if (model.menus.some(m=>ids.has(m.id) && m.virtual) &&
                    !confirm("Save a fixed copy of the selected cookbook dishes as a menu for this schedule?")) return;
                if (extra.length && !confirm("Also link these menus to this cookbook? "+extra.map(m=>m.title).join(", "))) return;
            }
            lock(true);
            message("Updating Restaurant Menu…");
            try {
                await api({book,action,token:model.token,plan:action==="save"?draft:undefined},true);
                dirty=false;
                dialog.close();
                ActiveMenus.notify(book);
            } catch(e) {message(e.message,true);}
            finally {lock(false);}
        }
        function targetLabel(target) {
            const m=model.menus.find(row=>row.id===target?.id);
            if (!m) return "Closed";
            if (target.mode==="auto") return m.title+" · Auto-sync";
            const i=m.versions.findIndex(row=>row.key===target.key);
            return i<=0 ? m.title : m.title+" · v"+(m.versions.length-i);
        }
        function targetPicker(title,initial) {
            const wrap=el("div","msch-target");
            const labels=model.menus.map(m=>[m.title,m.name!==m.title?m.name:"",m.owner].filter(Boolean).join(" · "));
            const options=model.menus.map((m,i)=>[m.id,[labels[i],
                labels.indexOf(labels[i])!==labels.lastIndexOf(labels[i]) && m.versions[0].at?
                    new Date(m.versions[0].at).toLocaleString():"",
                !m.linked.includes(book)?"Will link":""].filter(Boolean).join(" · ")]);
            const source=select([["","Closed"],...options],initial?.id || "",()=>revisions(null));
            const versions=el("div");
            let revision,scope;
            function revisions(chosen) {
                const m=model.menus.find(row=>row.id===source.value);
                versions.replaceChildren();
                versions.hidden=!m;
                if (!m) return;
                const list=m.versions.map((row,i)=>[row.key,(i?"v"+(m.versions.length-i):"Current")+" · "+row.title+
                    (row.at?" · "+new Date(row.at).toLocaleString():"")]);
                const mode=chosen?.mode==="auto"?"auto":chosen?.key || list[0][0];
                revision=select([...list,["auto","Auto-sync future edits"]],mode);
                versions.append(label("Version",revision));
                const subset=el("details");
                function changeCategories() {
                    const r=m.versions.find(r=>r.key===revision.value);
                    scope=categories(r?.sections || [],r?.key===chosen?.key?chosen?.sections:[]);
                    subset.hidden=!r || !r.sections || r.sections.length<2;
                    const summary=el("summary");
                    const refresh=()=>{summary.textContent="Categories · "+scope.choices.querySelectorAll(":checked").length+
                        " of "+(r?.sections.length || 0);};
                    scope.choices.onchange=refresh;
                    refresh();
                    subset.replaceChildren(summary,scope.choices);
                }
                revision.onchange=changeCategories;
                changeCategories();
                versions.append(subset);
            }
            wrap.append(label(title,source),versions);
            revisions(initial);
            return {wrap,value:()=>!source.value?null:revision.value==="auto"?{id:source.value,mode:"auto"}:
                {id:source.value,mode:"fixed",key:revision.value,sections:scope.value()}};
        }
        function weekdays(chosen) {
            const picked=new Set(chosen), controls=el("div","msch-days");
            const refresh=()=>[...controls.children].forEach((node,i)=>node.setAttribute("aria-pressed",String(picked.has(i))));
            const replace=days=>{picked.clear();days.forEach(i=>picked.add(i));refresh();};
            week.forEach((name,i)=>controls.append(btn(name,()=>{
                if(picked.has(i))picked.delete(i);else picked.add(i);
                refresh();
            })));
            refresh();
            return {controls,replace,value:()=>[...picked].sort()};
        }
        function editor(index=-1,template="Breakfast",special=false) {
            const existing=draft.rules[index];
            const first=model.menus.find(m=>m.title.toLowerCase().includes(template.toLowerCase())) ||
                model.menus.find(m=>m.linked.includes(book));
            const [begin,finish,days]=templates[template];
            const row=existing || {label:special?"Holiday":template,start:special?"00:00":begin,end:special?"00:00":finish,
                days,date:special?simulation.local.slice(0,10):"",
                target:!special && first?{id:first.id,key:first.versions[0].key,mode:"fixed"}:null};
            const form=modal(existing?"Edit service":"Add service");
            const name=input("text",row.label), start=input("time",row.start), end=input("time",row.end);
            name.maxLength=60;
            const menu=targetPicker("Menu",row.target);
            const repeat=select([["weekly","Weekly"],["once","One date · exception"]],row.date?"once":"weekly");
            const date=input("date",row.date || simulation.local.slice(0,10));
            const once=el("div","msch-fields"), recurring=el("div","msch-fields");
            once.append(label("Service date",date),el("small","","This exception replaces weekly service only during these hours."));
            const from=input("date",row.from), through=input("date",row.through);
            const chosen=weekdays(row.date?all:row.days);
            const presets=group(...Object.keys(templates).map(key=>btn(key,()=>{
                const [a,b,d]=templates[key];
                name.value=key;
                start.value=a;end.value=b;
                chosen.replace(d);
                timeHint();
            })));
            presets.classList.add("msch-presets");
            const season=el("details");
            season.append(el("summary","","Seasonal dates"),group(label("From",from),label("Through",through)));
            season.open=!!(row.from || row.through);
            recurring.append(group(btn("Every day",()=>chosen.replace(all)),btn("Weekdays",()=>chosen.replace(all.slice(0,5))),
                btn("Weekends",()=>chosen.replace([5,6]))),chosen.controls,season);
            repeat.onchange=()=>{recurring.hidden=repeat.value==="once";once.hidden=!recurring.hidden;};
            repeat.onchange();
            const hint=el("small");
            function timeHint() {
                hint.textContent=start.value==="00:00" && end.value==="00:00"?"All day":end.value<start.value?
                    "Ends the following day. Select the day service starts.":"Times in "+draft.zone;
            }
            timeHint();
            start.onchange=end.onchange=timeHint;
            const error=el("div","msch-error");
            error.setAttribute("role","alert");
            async function apply(remove=false) {
                if (busy) return;
                const copy=structuredClone(draft);
                if (remove) copy.rules.splice(index,1);
                else {
                    if (!once.hidden && !date.value) {error.textContent="Choose a service date.";return;}
                    let target;
                    try {target=menu.value();} catch(err) {error.textContent=err.message;return;}
                    const item={label:name.value.trim(),start:start.value,end:end.value,days:chosen.value(),
                        date:once.hidden?"":date.value,from:from.value,through:through.value,target};
                    if (target?.id===existing?.target?.id && target?.key===existing?.target?.key && existing?.detected)
                        item.detected=existing.detected;
                    if(existing)copy.rules[index]=item;else copy.rules.push(item);
                }
                form.inert=true;
                if(await simulate(copy,true,once.hidden?at:date.value+"T"+(start.value || "12:00"),error))form.close();
                form.inert=false;
            }
            const actions=group();
            if (existing) actions.append(btn("Remove service",()=>apply(true),"msch-danger"));
            actions.append(btn(existing?"Update service":"Add to week",()=>apply(),"ml-main"));
            form.append(presets,group(label("Service name",name),label("Repeats",repeat)),menu.wrap,
                group(label("Starts",start),label("Ends",end)),hint,once,recurring,error,actions);
            form.showModal();
        }
        function options() {
            const form=modal("Schedule settings");
            const zone=input("text",draft.zone);
            const zones=el("datalist");
            zones.id="msch-zones-"+Math.random().toString(36).slice(2);
            zone.setAttribute("list",zones.id);
            for(const id of ["UTC",...(Intl.supportedValuesOf?.("timeZone") || [])]) zones.append(new Option(id,id));
            const fallback=targetPicker("Outside service hours",draft.fallback);
            const error=el("div","msch-error");
            const save=btn("Apply settings",async()=>{
                form.inert=true;
                try {
                    if(await simulate({...draft,zone:zone.value.trim(),fallback:fallback.value()},true,"",error)) form.close();
                } catch(err) {error.textContent=err.message;}
                form.inert=false;
            },"ml-main");
            form.append(label("Restaurant time zone",zone),zones,
                el("small","","All services follow this local clock, including daylight saving changes."),
                fallback.wrap,el("small","","Closed keeps the Restaurant Menu tab visible and hides its dishes."),
                el("small","","Temporary overrides take priority, followed by date exceptions, weekly services and the fallback."),error,save);
            if (model.plan) {
                const remove=btn("Remove schedule",()=>{form.close();publish("remove");},"msch-danger");
                remove.disabled=dirty;
                form.append(remove);
            }
            form.showModal();
        }
        function copyServices() {
            const form=modal("Copy services");
            const source=select(week.map((d,i)=>[i,d]),0);
            const chosen=weekdays([]);
            const error=el("div","msch-error");
            const others=model.books.filter(b=>b.scheduled && b.id!==book);
            const copy=btn("Copy day",async()=>{
                const destinations=chosen.value().filter(i=>i!==Number(source.value));
                if (!destinations.length) {error.textContent="Choose a different destination day.";return;}
                const next=structuredClone(draft);
                const from=next.rules.filter(r=>!r.date && r.days.includes(Number(source.value)));
                if (!from.length) {error.textContent="No weekly services on that day.";return;}
                for(const row of from)row.days=[...new Set([...row.days,...destinations])].sort();
                if (await simulate(next,true,at,error))form.close();
            },"ml-main");
            form.append(label("Copy weekly services from",source),el("small","","Add to these days"),chosen.controls,copy);
            if(others.length) {
                const picker=select(others.map(b=>[b.id,b.name]),others[0].id);
                form.append(label("Or copy a schedule from",picker),
                    el("small","","Replace the draft with that cookbook’s services and fallback. Keep this restaurant’s time zone."),
                    btn("Copy schedule",async()=>{
                        if (busy) return;
                        form.inert=true;
                        try {
                            const {plan}=await api({book:picker.value});
                            if (!plan) throw Error("This cookbook no longer has a schedule.");
                            for (const rule of plan.rules) delete rule.detected;
                            if(await simulate({...draft,rules:plan.rules,fallback:plan.fallback},true,at,error))form.close();
                        } catch(e) {error.textContent=e.message;}
                        finally {form.inert=false;}
                    }));
            }
            form.append(error);
            form.showModal();
        }
        function hours() {
            const form=modal("Use restaurant hours");
            const list=el("div","msch-fields");
            const ranges=new Map();
            week.forEach((name,i)=>{
                const day=Object.entries(model.hours).find(([key])=>key.startsWith(name.toLowerCase()))?.[1];
                if (!day) return;
                list.append(el("span","",name+" · "+(day.closed?"Closed":day.ranges.map(r=>r.opens+" – "+r.closes).join(", "))));
                for (const {opens,closes} of day.ranges) {
                    const key=opens+"-"+closes;
                    if (!ranges.has(key)) ranges.set(key,{label:"Service",start:opens,end:closes==="24:00"?"00:00":closes,days:[]});
                    ranges.get(key).days.push(i);
                }
            });
            const first=model.menus.find(m=>m.linked.includes(book));
            const target=targetPicker("Menu during open hours",first?{id:first.id}:null);
            const error=el("div","msch-error");
            form.append(list,target.wrap,error,btn("Add opening hours",async()=>{
                if (!ranges.size) {error.textContent="No opening times saved.";return;}
                let selection;
                try {selection=target.value();} catch(err) {error.textContent=err.message;return;}
                const more=[...ranges.values()].map(r=>({...r,target:selection}));
                if (await simulate({...draft,rules:[...draft.rules,...more]},true,at,error))form.close();
            },"ml-main"));
            form.showModal();
        }
        // Move a repeated block to change only that weekday. Resizing edits
        // its shared hours. The service editor is the keyboard equivalent.
        function draggable(block,track,day,slot,row) {
            if (minutes(row.start)!==slot.start || (minutes(row.end)||1440)!==slot.end) return;
            const grip=el("span","msch-grip");
            grip.title="Drag to resize service";
            block.append(grip);
            block.onpointerdown=e=>{
                if (e.button!==0 || e.pointerType==="touch") return;
                const resize=e.target===grip;
                const {clientX:x,clientY:y}=e, {width,height}=track.getBoundingClientRect();
                const from=simulation.week.indexOf(day);
                let moved=false, to=from, delta=0;
                block.setPointerCapture(e.pointerId);
                block.onpointermove=ev=>{
                    const dx=ev.clientX-x, dy=ev.clientY-y;
                    if (!moved && Math.hypot(dx,dy)<5) return;
                    moved=true;
                    block.classList.add("msch-drag");
                    delta=Math.round(dy/height*96)*15;
                    delta=Math.max(resize?slot.start+15-slot.end:-slot.start,Math.min(1440-slot.end,delta));
                    if(resize) block.style.height=(slot.end+delta-slot.start)/14.4+"%";
                    else {
                        to=Math.min(6,Math.max(0,from+Math.round(dx/width)));
                        block.style.transform="translate("+((to-from)*width)+"px,"+(delta*height/1440)+"px)";
                    }
                    block.firstChild.textContent=clock(slot.start+(resize?0:delta))+" – "+clock(slot.end+delta);
                };
                block.onpointercancel=()=>render();
                block.onpointerup=async()=>{
                    block.onpointermove=null;
                    if(!moved) return;
                    block.onclick=null;
                    const copy=structuredClone(draft);
                    const item=copy.rules[slot.index];
                    if(!resize && !item.date && item.days.length>1) {
                        item.days=item.days.filter(i=>i!==from);
                        copy.rules.push({...item,days:[to],start:clock(slot.start+delta),end:clock(slot.end+delta)});
                    } else {
                        if (!resize) {
                            if (item.date)item.date=simulation.week[to].date;else item.days=[to];
                            item.start=clock(slot.start+delta);
                        }
                        item.end=clock(slot.end+delta);
                    }
                    if (!await simulate(copy))render();
                };
            };
        }
        function weekGrid() {
            const wrap=el("div","msch-scroll"), grid=el("div","msch-grid");
            const axis=el("div","msch-axis");
            grid.append(axis);
            for(let h=0;h<24;h+=2) {
                const text=el("span","",short(h*60));
                text.style.top=h/24*100+"%";
                axis.append(text);
            }
            const selected=simulation.local.slice(0,10);
            simulation.week.forEach((day,i)=>{
                const head=btn(week[i]+" "+Number(day.date.slice(-2)),()=>simulate(draft,false,day.date+simulation.local.slice(10)));
                head.setAttribute("aria-pressed",String(day.date===selected));
                head.style.gridColumn=i+2;
                head.style.gridRow=1;
                const track=el("div","msch-track");
                track.style.gridColumn=i+2;
                track.style.gridRow=2;
                grid.append(head,track);
                for (const slot of day.blocks) {
                    const item=draft.rules[slot.index];
                    if (!item) continue;
                    const block=btn("",()=>editor(slot.index),"msch-block");
                    if(staged(item)) block.classList.add("smart-staged");
                    if (slot.end-slot.start<180) block.classList.add("msch-compact");
                    const range=short(slot.start)+" – "+short(slot.end);
                    block.title=item.label+" · "+range+" · "+targetLabel(item.target);
                    block.setAttribute("aria-label",week[i]+" "+block.title);
                    block.style.setProperty("--service",color(item,slot.index));
                    block.style.top=slot.start/14.4+"%";
                    block.style.height=(slot.end-slot.start)/14.4+"%";
                    block.append(el("strong","",item.label),el("span","",range),el("span","",targetLabel(item.target)));
                    if(item.date)block.classList.add("msch-special");
                    track.append(block);
                    draggable(block,track,day,slot,item);
                }
                if (day.date===selected) {
                    const mark=el("div","msch-marker");
                    mark.style.top=minutes(simulation.local.slice(11))/14.4+"%";
                    track.append(mark);
                }
            });
            wrap.append(grid);
            return wrap;
        }
        function pending(menu) {
            if (!menu.linked.includes(book) && (linkedOnly || (menu.id!==focus && menu.linked.length))) return [];
            return (menu.suggestions || []).filter(s=>!draft.rules.some(r=>r.detected===s.id));
        }
        const staged = row => row.detected && !model.plan?.rules.some(r=>r.detected===row.detected);

        function categories(names,selected=[]) {
            const choices=el("div","smart-categories");
            const boxes=names.map(name=>{
                const box=input("checkbox");
                box.checked=!selected.length || selected.includes(name);
                const wrap=el("label");
                wrap.append(box,el("span","",name));
                choices.append(wrap);
                return box;
            });
            function value() {
                const checked=names.filter((_,i)=>boxes[i].checked);
                if (names.length && !checked.length) throw Error("Select at least one category.");
                return checked.length===names.length?[]:checked;
            }
            return {choices,value};
        }
        function review(preferred="") {
            const form=modal("Smart schedule detection");
            form.classList.add("smart-review");
            const sources=model.menus.filter(m=>pending(m).length);
            const bookPicker=select(model.books.map(b=>[b.id,b.name]),book,async id=>{
                if (!abandon()) {bookPicker.value=book;return;}
                form.close();
                detect=true;
                await load(id);
            });
            const menu=sources.find(m=>m.id===preferred) || sources[0];
            const picker=select(sources.map(m=>{
                const duplicate=sources.some(other=>other.id!==m.id && other.title===m.title);
                const date=m.versions[0].at;
                const suffix=duplicate && date?" · "+new Date(date).toLocaleString():"";
                return [m.id,m.title+suffix+(!m.linked.includes(book)?" · Will link":"")];
            }),menu?.id || "",id=>{form.close();review(id);});
            const filters=group(label("Cookbook",bookPicker));
            if (menu) filters.append(label("Imported menu",picker));
            const error=el("div","msch-error");
            error.setAttribute("role","alert");
            form.append(filters);
            const reset=btn("Show dismissed",()=>feedback("reset_dismissed",[]));
            reset.hidden=!model.ignored;
            async function feedback(action,ids) {
                form.inert=true;
                try {
                    const response=await api({book,action,token:model.token,ids},true);
                    model.token=response.token;
                    form.close();
                    ActiveMenus.notify(book);
                    if(action==="reset_dismissed") {
                        detect=true;
                        await load(book);
                    } else {
                        model.ignored=true;
                        menu.suggestions=menu.suggestions.filter(p=>!ids.includes(p.id));
                        render();
                        if (pending(menu).length) review(menu.id);
                        else message("Suggestions dismissed for this cookbook. Its hours are unchanged.");
                    }
                } catch(err) {error.textContent=err.message;}
                finally {form.inert=false;}
            }
            reset.disabled=dirty;
            if (!menu) {
                form.append(el("p","","No new meal hours to review. Try another cookbook or add a service manually."),
                    error,group(reset,btn("Back to schedule",()=>form.close(),"ml-main")));
                form.showModal();
                return;
            }
            focus=menu.id;
            const proposals=pending(menu), rows=[];
            const caption=el("small","smart-hint","Review menu text and hours in "+draft.zone+
                ". Save schedule pins the reviewed revision.");
            if (menu.virtual) caption.textContent+=" Saving creates a fixed menu copy from the imported recipes.";
            const allReady=btn("Select complete hours",()=>{
                for (const row of rows) row.choose.checked=!!(row.start.value && row.end.value && (!row.prior || row.replace.checked));
                update();
            });
            const list=el("div","smart-list");
            const apply=btn("Apply reviewed",()=>stage(rows.filter(row=>row.choose.checked)),"ml-main");
            const dismiss=btn("Dismiss all",()=>feedback("dismiss",proposals.map(p=>p.id)));
            const status=el("small");
            const update=()=>{
                const n=rows.filter(row=>row.choose.checked).length;
                apply.disabled=!n;
                apply.textContent="Apply reviewed ("+n+")";
                status.textContent=n+" of "+rows.length+" selected";
            };
            async function stage(chosen) {
                if(!chosen.length || busy) return;
                const copy=structuredClone(draft), replaced=new Set();
                try {
                    for(const {item,start,end,days,scope,prior,replace} of chosen) {
                        const {label,id}=item;
                        if(!start.value || !end.value || !days.value().length) throw Error("Complete the days and hours for "+label+".");
                        const target={id:menu.id,key:menu.versions[0].key,mode:"fixed",sections:scope.value()};
                        const rule={label,days:days.value(),start:start.value,end:end.value,target,detected:id};
                        if (prior && replace.checked) {
                            const i=draft.rules.indexOf(prior);
                            if (replaced.has(i)) throw Error("Choose only one replacement for "+label+".");
                            replaced.add(i);
                            copy.rules[i]={...prior,...rule};
                        } else copy.rules.push(rule);
                    }
                    form.inert=true;
                    if (await simulate(copy,true,at,error)) {
                        form.close();
                        message("Dashed services are in your draft. Review the week, then save to activate.");
                    }
                } catch(err) {error.textContent=err.message;}
                finally {form.inert=false;}
            }
            for (const item of proposals) {
                const tile=el("article","smart-row");
                const choose=input("checkbox"), title=el("label","smart-name");
                choose.setAttribute("aria-label","Review "+item.label);
                choose.onchange=update;
                title.append(choose,el("strong","",item.label));
                const badge=el("span","smart-confidence "+item.confidence,
                    item.confidence[0].toUpperCase()+item.confidence.slice(1)+" confidence");
                const intro=group(title,badge);
                const ref=item.evidence;
                const proof=el("div","smart-proof");
                proof.append(el("span","",ref.source+(ref.page?" · Page "+ref.page:"")),el("q","",ref.text));
                const main=el("div","smart-main");
                main.append(intro,proof);
                const start=input("time",item.start),end=input("time",item.end),days=weekdays(item.days);
                const controls=el("div","smart-times");
                controls.append(label("Starts",start),label("Ends",end));
                const prior=item.previous===null?null:draft.rules.find(r=>
                    JSON.stringify(r)===JSON.stringify(model.plan?.rules[item.previous]));
                const replace=input("checkbox");
                if (prior) {
                    const current=el("label","smart-previous");
                    replace.onchange=()=>{choose.checked=replace.checked;update();};
                    current.append(replace,el("span","","Replace "+daysLabel(prior.days)+" · "+prior.start+" – "+prior.end+
                        " · "+targetLabel(prior.target)));
                    main.append(current);
                }
                const buttons=group(btn(prior?"Keep current":"Dismiss",()=>feedback("dismiss",[item.id])),
                    btn("Add to draft",()=>stage([row]),"msch-add"));
                const scope=categories(menu.versions[0].sections,item.sections);
                const options=el("details","smart-options");
                const summary=el("summary");
                const updateDays=()=>{
                    summary.textContent=(days.value().length?daysLabel(days.value()):"Choose days")+" · "+
                        (scope.choices.querySelectorAll(":checked").length===menu.versions[0].sections.length?
                            "All categories":scope.choices.querySelectorAll(":checked").length+" categories");
                };
                days.controls.addEventListener("click",updateDays);
                scope.choices.onchange=updateDays;
                updateDays();
                options.append(summary,days.controls,el("small","","Included categories · fixed revision"),scope.choices);
                const row={item,start,end,days,scope,choose,prior,replace};
                rows.push(row);
                main.append(options);
                if(item.notes.length) main.append(el("small","smart-notes",item.notes.join(" ")));
                const actions=el("div","smart-row-actions");
                actions.append(controls,buttons);
                tile.append(main,actions);
                list.append(tile);
            }
            update();
            form.append(caption,group(status,allReady),list,error,group(dismiss,reset,apply));
            form.showModal();
        }
        function services() {
            const side=el("section","msch-side");
            const count=model.menus.reduce((n,m)=>n+pending(m).length,0);
            side.append(btn("Detect schedules"+(count?" · "+count+" suggested":""),()=>review(focus),"smart-open"));
            side.append(group(el("h3","","Services"),btn("+ Add service",()=>editor(-1,"Custom"),"msch-add")));
            const list=el("div","msch-list");
            const ordered=draft.rules.map((row,i)=>({row,i})).sort((a,b)=>
                (a.row.date || "").localeCompare(b.row.date || "") || a.row.start.localeCompare(b.row.start));
            for(const {row,i} of ordered) {
                const item=btn("",()=>editor(i),"msch-item");
                if (staged(row)) item.classList.add("smart-staged");
                item.style.setProperty("--service",color(row,i));
                const title=group(el("strong","",row.label),el("span","",short(minutes(row.start))+" – "+short(minutes(row.end))));
                const dates=row.date?"Exception · "+row.date:[daysLabel(row.days),row.from,row.through].filter(Boolean).join(" · ");
                item.append(title,el("small","",dates),el("span","",targetLabel(row.target)));
                if(row.target?.sections?.length) item.append(el("small","",row.target.sections.join(" · ")));
                list.append(item);
            }
            if(!ordered.length) list.append(el("small","","Choose a template, then assign its hours and menu version."));
            const presets=group(...Object.keys(templates).slice(0,-1).map(key=>btn("+ "+key,()=>editor(-1,key))));
            presets.classList.add("msch-presets");
            side.append(list,el("small","msch-sub","Quick add"),presets,
                group(btn("Date exception",()=>editor(-1,"Custom",true)),btn("Copy…",copyServices)));
            if (Object.keys(model.hours).length) side.append(btn("Use restaurant hours",hours));
            return side;
        }
        function render() {
            const scrolled=body.querySelector(".msch-scroll")?.scrollLeft || 0;
            const picker=select(model.books.map(b=>[b.id,b.name]),book,id=>{
                if (abandon()) load(id);else picker.value=book;
            });
            picker.setAttribute("aria-label","Cookbook");
            const badge=el("span","msch-badge",dirty?"Draft":model.plan?.paused?"Paused":model.plan?"Running":"New");
            heading.replaceChildren(el("h2","","Manage schedule"),badge,picker,close);
            const {week:days,result,local}=simulation;
            const main=el("section","msch-main");
            const calendar=el("div","msch-calendar");
            const date=input("datetime-local",local);
            date.setAttribute("aria-label","Preview date and time");
            const jump=n=>simulate(draft,false,shift(local.slice(0,10),n)+local.slice(10));
            const prev=btn("‹",()=>jump(-7)),next=btn("›",()=>jump(7));
            prev.setAttribute("aria-label","Previous week");
            next.setAttribute("aria-label","Next week");
            const navigation=group(prev,next,el("strong","",dayName(days[0].date)+" – "+dayName(days[6].date)),btn("Now",()=>simulate(draft,false,"")));
            const toolbar=group(navigation,group(date,btn("Preview",()=>{
                if (!date.value) return message("Choose a date and time to preview.",true);
                simulate(draft,false,date.value);
            })));
            toolbar.classList.add("msch-toolbar");
            const grid=weekGrid();
            calendar.append(toolbar,grid);
            const gaps=days.some(day=>day.blocks.some(b=>b.index===null));
            const between=new Set(days.flatMap(day=>day.blocks.filter(b=>b.index===null && b.start>0 && b.end<1440)
                .map(b=>short(b.start)+"–"+short(b.end))));
            if (between.size) calendar.append(el("small","smart-gap","Gaps between services · "+[...between].join(", ")));
            calendar.append(el("small","msch-caption",gaps?"Unassigned hours · "+targetLabel(draft.fallback)+
                ". Select a block to edit, drag to move or pull the lower edge to resize.":"Every hour is assigned. Select a block to edit its service."));
            main.append(calendar,services());
            const summary=group();
            summary.classList.add("msch-summary");
            const description=el("div");
            const when=at || model.plan?.paused?"Preview":"Now";
            const title=result.target?result.label+" · "+result.target.title:result.label==="Closed"?"Closed":result.label+" · Closed";
            const upcoming=result.opening || result.next;
            const format=stamp=>new Date(stamp).toLocaleString(undefined,{weekday:"short",month:"short",day:"numeric",
                hour:"numeric",minute:"2-digit",timeZone:draft.zone});
            description.append(el("strong","",when+" · "+title),el("small","",upcoming?"Next · "+upcoming.label+
                " · "+format(upcoming.at):"No upcoming changes this week"));
            summary.append(description);
            if(result.target)summary.append(btn("Preview menu",async e=>{
                const control=e.currentTarget;
                control.disabled=true;
                message("Preparing menu preview…");
                try {await ActiveMenus.preview(result.target,book,dialog);message();}
                catch(err) {message(err.message,true);}
                finally {control.disabled=false;}
            }));
            const settings=btn(draft.zone+" · Settings",options,"msch-settings");
            settings.setAttribute("aria-label","Schedule settings");
            summary.append(settings);
            body.replaceChildren(summary,main);
            grid.scrollLeft=scrolled;
            if(grid.scrollWidth>grid.clientWidth && at) {
                const index=days.findIndex(d=>d.date===local.slice(0,10));
                grid.scrollLeft=grid.scrollWidth*(index/7);
            }
            const remove=dirty && model.plan && !draft.rules.length;
            const save=btn(remove?"Remove schedule":"Save schedule",()=>publish(remove?"remove":"save"),"ml-main");
            save.disabled=!dirty || (!remove && !draft.rules.length) || !!model.oneTime;
            const actions=group();
            if(model.plan) {
                if(model.canUndo && !dirty) actions.append(btn("Undo suggested changes",()=>publish("undo_suggestions")));
                const paused=model.plan.paused;
                const pause=btn(paused?"Resume":"Pause",()=>publish(paused?"resume":"pause"));
                pause.disabled=dirty;
                actions.append(pause);
                if (model.plan.override) {
                    const end=btn("End override",()=>publish("end_override"));
                    end.disabled=dirty;
                    actions.append(end);
                }
            }
            actions.append(btn("Cancel",close.onclick),save);
            const detail=!model.menus.length?"Save a menu in Restaurant Menu Studio before assigning services.":
                model.oneTime?"Cancel the one-time switch in Active menu first.":
                model.plan?.paused?"Preview only. Resume to switch automatically.":dirty?"Review the week before saving. Changes apply immediately.":
                model.plan?"Automatic switching is on.":"Add a service to start automatic switching.";
            footer.replaceChildren(el("small","",detail),actions);
        }
        load(book);
    }
    return {open};
})();
