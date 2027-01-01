// Shared by Menus, Linked Menus, Studio and the cookbook's Restaurant Menu.
window.ActiveMenus = (() => {
    "use strict";
    const el = (tag,text,cls) => {
        const item = document.createElement(tag);
        if (text) item.textContent = text;
        if (cls) item.className = cls;
        return item;
    };
    const button = (text,run,cls) => {
        const item = el("button",text,cls);
        item.type = "button";
        item.onclick = run;
        return item;
    };
    const date = value => value ? new Date(value).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}) : "";
    const mode = item => item.mode === "auto" ? "Auto-sync" : item.mode === "fixed" ? "Fixed version" : "";
    const title = item => [item?.title, item && mode(item)].filter(Boolean).join(" · ");
    const user = () => document.body.dataset.viewerUserId || document.body.dataset.userId ||
        document.querySelector("[data-active-user]")?.dataset.activeUser;
    const wide = () => matchMedia("(min-width:840px)").matches;
    const events = "active-menu-change";
    const markup=document.querySelector("#cbLinkedLibrary")?.content || document;
    const viewerTemplate=markup.querySelector(".ml-page-dialog")?.cloneNode(true);
    const historyTemplate=markup.querySelector(".mh-drawer")?.cloneNode(true);
    document.addEventListener("menu-merged",e=>{
        if (e.detail?.activated) notify(e.detail.activated);
        else if (e.detail?.backup || e.detail?.replaced) notify("","save");
    });
    const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("pantry-menu-changes") : null;
    function notify(book="",source="activation") {
        const detail = {book,source,user:user()};
        window.dispatchEvent(new CustomEvent(events,{detail}));
        channel?.postMessage(detail);
    }
    if (channel) channel.onmessage = ({data}) => {
        if (data.user===user()) window.dispatchEvent(new CustomEvent(events,{detail:data}));
    };
    function timer(at,callback,serverTime) {
        if (!at) return ()=>{};
        const offset = serverTime ? Date.parse(serverTime)-Date.now() : 0;
        let pending;
        function tick() {
            const ms = Date.parse(at)-Date.now()-offset;
            if (ms<=0) callback();
            else pending = setTimeout(tick,Math.min(ms+500,2147483647));
        }
        pending = setTimeout(tick,1000);
        return ()=>clearTimeout(pending);
    }
    async function api(params,post=false,path="/api/active-menus") {
        const url = new URL(path,location.origin);
        url.searchParams.set("viewer_user_id",user());
        if (!post) for (const [name,value] of Object.entries(params)) if (value) url.searchParams.set(name,value);
        const response = await fetch(url,{method:post?"POST":"GET",cache:"no-store",
            headers:{"X-Requested-With":"fetch",Accept:"application/json","Content-Type":"application/json"},
            body:post?JSON.stringify(params):undefined});
        const result = await response.json().catch(()=>null);
        if (response.redirected || !result || !response.ok) throw Error(result?.error || "Couldn’t load this cookbook. Refresh and try again.");
        return result;
    }

    // Isolate the shared viewer when it is opened on top of a different preview or tab.
    function stack(book) {
        const host = el("div",null,"ml ma-stack");
        host.dataset.activeBook = book;
        const panel = viewerTemplate.cloneNode(true);
        const drawer = historyTemplate.cloneNode(true);
        const suffix = "-"+Math.random().toString(36).slice(2);
        for (const dialog of [panel,drawer]) {
            dialog.removeAttribute("open");
            dialog.querySelectorAll("[id]").forEach(item=>item.id+=suffix);
            for (const elem of [dialog,...dialog.querySelectorAll("[aria-controls]")]) {
                for (const key of ["aria-controls","aria-labelledby"]) if(elem.hasAttribute(key)) elem.setAttribute(key,elem.getAttribute(key)+suffix);
            }
        }
        host.append(panel,drawer);
        (document.fullscreenElement || document.body).append(host);
        const life = new AbortController(), covers = new WeakMap();
        const view = createMenuViewer(panel,"active:"+user()+":",life.signal,covers,true);
        createMenuTimeline(host,view,covers,life.signal);
        panel.querySelector("[data-close]").onclick = ()=>panel.close();
        function dispose() {
            if (!panel.open && !drawer.open) { life.abort(); host.remove(); }
        }
        panel.addEventListener("close",dispose);
        drawer.addEventListener("close",dispose);
        return {host,covers,view,dispose};
    }
    function history(book, active, compare=false) {
        const {host} = stack(book);
        host.dispatchEvent(new CustomEvent("menu-timeline",{detail:{url:active.history, compare, key:active.key}}));
    }
    async function compareVersions(info,dialog) {
        const versions = [info.active,info.selected].filter(Boolean).map(r=>({...r,mid:r.id.slice(5),id:"menu:"+r.key,
            versionName:r.title,created:Date.parse(r.updated),updated:Date.parse(r.updated),historical:true}));
        const results = await Promise.all(versions.map(async r=>{
            const response = await fetch(r.preview,{cache:"no-store"});
            const value = await response.json().catch(()=>null);
            if (!response.ok || !value?.preview) throw Error("This version has no printable preview.");
            return value.preview;
        }));
        if (dialog && !dialog.open) return;
        const {covers,view} = stack(info.book);
        if (info.active) versions[0].activations = [{book:info.book,kind:"active"}];
        versions.forEach((r,i)=>covers.set(r,results[i]));
        view(versions[0],versions,versions[1]);
    }

    function open({menu="",book="",key="",compare=false}={}) {
        const host = el("div",null,"ml ma-stack");
        const dialog = el("dialog",null,"ma-dialog");
        dialog.setAttribute("aria-label","Active menu");
        const header = el("div",null,"ma-line"), body = el("div",null,"ma-body");
        const close = button("×",()=>dialog.close(),"ma-close");
        close.setAttribute("aria-label","Close active menu");
        header.append(el("h2","Active menu"),close);
        const message = el("p",null,"ma-notice");
        message.setAttribute("role","status");
        dialog.append(header,body,message);
        host.append(dialog);
        (document.fullscreenElement || document.body).append(host);
        dialog.showModal();
        let ticket=0, saving=false, model;
        dialog.onclose = () => { ticket++; host.remove(); };
        dialog.oncancel = event=>{if(saving) event.preventDefault();};
        function notice(text="",error=false) {
            message.hidden = !text;
            message.textContent=text;
            message.classList.toggle("ma-error",error);
        }
        async function load() {
            const task=++ticket;
            body.inert=true;
            notice("Loading menu versions…");
            try {
                const data=await api({book,menu,key});
                if (task !== ticket) return;
                model=data;
                book=data.book;
                menu=data.selected?.id || "";
                key=data.selected?.key || "";
                notice();
                render(data);
                if (compare && data.active?.key && data.active.key!==key && key && wide()) {
                    compare=false;
                    await compareNow();
                }
            } catch(e) { if(task===ticket) notice(e.message,true); }
            finally { if(task===ticket) body.inert=false; }
        }
        async function compareNow() {
            const task=++ticket;
            notice("Preparing both menu previews…");
            body.inert=true;
            try {
                await compareVersions(model,dialog);
                if (task===ticket) notice();
            } catch(e) { if(task===ticket) notice(e.message,true); }
            finally { if(task===ticket) body.inert=false; }
        }
        async function save(action,mode,at,until) {
            if (saving) return;
            saving=body.inert=close.disabled=true;
            notice("Saving…");
            try {
                await api({action,book,menu,key,token:model.token,mode,at,until},true);
                dialog.close();
                notify(book);
            } catch(e) {
                notice(e.message,true);
            } finally { saving=body.inert=close.disabled=false; }
        }
        function select(label,items,value,change) {
            const wrap=el("label",label), box=el("select");
            box.setAttribute("aria-label",label);
            for (const [id,text] of items) box.append(new Option(text,id));
            box.value=value;
            box.onchange=()=>change(box.value);
            wrap.append(box);
            return wrap;
        }
        function render(data) {
            body.replaceChildren();
            const {active,selected,scheduled,previous} = data;
            const rotating = data.schedule && !data.schedule.paused;
            const current = el("section",null,"ma-current");
            current.append(el("small",active?.key ? "Active in "+data.name : "Restaurant Menu · "+data.name),
                el("strong",active?.key ? title(active) : active?.title || "No saved menu selected"));
            if(active?.newer) current.append(el("span","Newer version available"));
            if (scheduled) {
                current.append(el("strong","Scheduled · "+scheduled.target.title),
                    el("span",date(scheduled.at)+" · "+mode(scheduled.target)),
                    button("Cancel scheduled switch",()=>save("cancel")));
            }
            if (rotating) current.append(el("small",data.schedule.label+" · "+data.schedule.zone));
            current.append(button("Manage schedule",()=>{dialog.close();MenuSchedule.open(book);},"ma-link"));
            body.append(select("Cookbook",data.books.map(b=>[b.id,b.name]),book,value=>{book=value;load();}),current);
            if (!selected) {
                body.append(el("p","Link a saved menu to this cookbook first."));
                return;
            }
            body.append(select("Menu",data.menus.map(m=>[m.id,m.title+(m.date?" · "+date(m.date):"")]),menu,value=>{
                menu=value; key="";load();
            }));
            body.append(select("Revision",selected.versions.map((r,i)=>[r.key,
                (i ? "Revision "+(selected.versions.length-i) : "Current")+" · "+r.title+" · "+date(r.at)]),key,
                value=>{key=value;load();}));
            if (!selected.linked) body.append(el("p","This will also link the menu to "+data.name+".","ma-note"));
            const preview = el("details",null,"ma-review");
            const same = active?.key===key;
            const diffs = data.changes;
            const rows = diffs.length ? diffs : selected.sample;
            const phrase = same ? "Already active" : active?.key ? diffs.length+(diffs.length===1?" change":" changes") : "Preview dishes";
            preview.append(el("summary",phrase+" · "+selected.count+(selected.count===1?" dish":" dishes")));
            const labels={added:"Added",removed:"Removed",design:"Design",review:"Check match",
                renamed:"Renamed",category:"Category",description:"Description",increase:"Price up",decrease:"Price down",
                price:"Price",spicy:"Spicy label",code:"Code"};
            const changes = el("div",null,"ma-diffs");
            for (const row of rows) {
                const item=el("div");
                item.append(el("strong",row.name),el("span",row.kind ?
                    (labels[row.kind] || "Edit")+
                    " · "+(row.before || "—")+" → "+(row.after || "—") : row.price));
                changes.append(item);
            }
            preview.append(changes);
            body.append(preview);
            if (!same && active?.key && wide()) body.append(button("Compare with active",compareNow,"ma-link"));
            if (scheduled) return;
            const modes = [["fixed","Fixed version"],["auto","Auto-sync"]];
            const controls=el("div",null,"ma-modes");
            const hint=el("p",null,"ma-note");
            const dateField=el("label",rotating?"End time · "+data.schedule.zone:"Switch on · local time"), when=el("input");
            when.type="datetime-local";
            dateField.append(when);
            dateField.hidden=true;
            const later=el("input"); later.type="checkbox";
            const label=el("label",null,"ma-later");
            label.hidden=!!data.schedule?.paused;
            label.append(later,el("span",rotating?"Choose a different end time":"Schedule this switch"));
            function temporary(action) {
                if (later.checked && !when.value) return notice("Choose an end time.",true);
                save(action,choice,undefined,later.checked?when.value:undefined);
            }
            const apply=button("Set as active menu",()=>{
                if (rotating) return temporary("activate");
                if (!later.checked) return save("activate",choice);
                if (!when.value || !Number.isFinite(when.valueAsNumber)) return notice("Choose a date and time.",true);
                save("schedule",choice,new Date(when.value).toISOString());
            },"ml-main");
            let choice=same && !selected.newer ? active.mode : "fixed";
            function update() {
                for (const btn of controls.children) btn.setAttribute("aria-pressed",String(btn.dataset.mode===choice));
                hint.textContent=choice==="fixed" ? "Keep this revision on Restaurant Menu until you switch." :
                    "Saved edits, merges and restores of this menu will appear automatically.";
                if (selected.newer) hint.textContent+=" Auto-sync is available on the current revision.";
                dateField.hidden=!later.checked;
                apply.disabled=same && choice===active.mode;
                apply.textContent=later.checked?"Schedule activation":same?"Update sync mode":"Set as active menu";
                if (rotating) {
                    apply.disabled=false;
                    apply.textContent="Override temporarily";
                    hint.textContent="The schedule resumes "+(later.checked?"at the chosen time.":"at the next scheduled switch.");
                }
            }
            later.onchange=update;
            for(const [id,text] of modes) {
                const btn=button(text,()=>{choice=id;update();});
                btn.dataset.mode=id;
                btn.disabled=id==="auto" && selected.newer;
                controls.append(btn);
            }
            update();
            body.append(controls,hint,label,dateField,apply);
            if (rotating) {
                if (active?.key) body.append(button("Close temporarily",()=>temporary("clear"),"ma-link"));
                return;
            }
            const actions=el("div",null,"ma-line");
            if (previous) actions.append(button("Roll back to "+previous.title,()=>save("rollback"),"ma-link"));
            if (active?.key) actions.append(button("Deactivate",()=>{
                actions.replaceChildren(el("span","Hide Restaurant Menu for "+data.name+"?"),
                    button("Confirm deactivation",()=>save("clear")),button("Cancel",()=>render(data)));
            },"ma-link"));
            if(actions.childElementCount) body.append(actions);
        }
        load();
    }
    function fromRow(root,row,compare=false) {
        const book=root.closest("[data-active-book]")?.dataset.activeBook ||
            (row.activations || []).find(a=>a.kind==="active")?.book || "";
        open({menu:row.mid?"menu:"+row.mid:row.id,book,key:row.key || "",compare});
    }
    function bar(record, fallback) {
        const {book,active,scheduled,previous} = record;
        const holder=el("section",null,"ml ma-bar");
        const info=el("div",null,"ma-info");
        holder.append(info);
        const controls=el("div",null,"ma-tools");
        const exists=!!active?.key;
        const rotation = record.schedule;
        const running = rotation && !rotation.paused;
        info.append(el("strong",record.closed?"Closed now":exists?(running?"Active now · ":"Active · ")+active.title:fallback || "Original menu"));
        if (exists) info.append(el("small",[mode(active),active.count+" dishes",date(active.updated),
            active.newer?"Newer version available":""].filter(Boolean).join(" · ")));
        if (scheduled) info.append(el("small","Scheduled · "+scheduled.target.title+" · "+date(scheduled.at)));
        controls.append(button("Switch version",()=>open({book})));
        controls.append(button(rotation?"View schedule":"Manage schedule",()=>MenuSchedule.open(book)));
        if (running) {
            const format = at=>new Date(at).toLocaleString(undefined,{weekday:"short",hour:"numeric",minute:"2-digit",timeZone:rotation.zone});
            const next = rotation.opening || rotation.next;
            const countdown=el("small");
            const offset=Date.parse(record.serverTime)-Date.now();
            function tick() {
                const mins=Math.max(0,Math.ceil((Date.parse(rotation.until)-Date.now()-offset)/60000));
                countdown.textContent=rotation.label+(rotation.until?" until "+format(rotation.until)+" · "+
                    (mins>=60?Math.floor(mins/60)+"h ":"")+(mins%60)+"m left":"")+" · "+rotation.zone;
                setTimeout(()=>{if(holder.isConnected)tick();},15000);
            }
            tick();
            info.append(countdown);
            if (next?.target) {
                info.append(el("small","Up next · "+next.label+" · "+next.target.title+" · "+format(next.at)));
                controls.append(button("Preview next",async e=>{
                    const btn=e.currentTarget;
                    btn.disabled=true;
                    try {await preview(next.target,book);}
                    catch(error) { info.append(el("small",error.message)); }
                    finally {btn.disabled=false;}
                }));
            }
        } else if (rotation) info.append(el("small","Schedule paused"));
        if (exists) {
            if(wide()) controls.append(button("Compare",()=>history(book,active,true)));
            controls.append(button("Version history",()=>history(book,active)));
            const edit=el("a",active.newer?"Edit current":"Edit","ml-button");
            edit.href=active.edit;
            controls.append(edit);
        }
        if (previous && !scheduled && !running) {
            const rollback=button("Roll back",async()=>{
                rollback.disabled=true;
                try {
                    const data=await api({book});
                    if (data.active?.key!==active?.key || data.previous?.id!==previous.id ||
                        data.previous?.key!==previous.key) throw Error("Selection changed. Refresh before rolling back.");
                    await api({book,action:"rollback",token:data.token},true);
                    notify(book);
                } catch(e) { info.append(el("small",e.message)); rollback.disabled=false; }
            });
            rollback.title="Roll back to "+previous.title;
            controls.append(rollback);
        }
        holder.append(controls);
        return holder;
    }
    function badge(a) {
        if (a.temporary) return "Temporary override";
        if (a.kind==="active") return "Active now";
        if (a.kind==="scheduled") return "Scheduled";
        return a.paused ? "Schedule paused" : a.at ? "Up next" : "Recurring";
    }
    async function preview(selected,book,dialog) {
        if (!selected.sections?.length && !selected.dishes) return compareVersions({selected,book},dialog);
        const rows=selected.dishes || (await scheduleApi({book,action:"dishes",target:selected},true)).dishes;
        if (dialog && !dialog.open) return;
        const host=el("div",null,"ml ma-stack"), panel=el("dialog",null,"ma-dialog");
        panel.setAttribute("aria-label","Service preview");
        const heading=el("div",null,"ma-line");
        heading.append(el("h2",selected.title),button("Close",()=>panel.close()));
        panel.append(heading);
        for (const row of rows) {
            panel.append(el("h3",row.name));
            for (const dish of row.dishes) {
                const line=el("div",null,"ma-line");
                line.append(el("span",dish.name),el("strong",dish.price));
                panel.append(line);
            }
        }
        host.append(panel);
        document.body.append(host);
        panel.onclose=()=>host.remove();
        panel.showModal();
    }
    const scheduleApi = (params,post=false)=>api(params,post,"/api/menu-schedules");
    return {open,fromRow,bar,notify,timer,events,badge,preview,scheduleApi,watch:book=>api({watch:book})};
})();
