// A drawer shared by the two libraries and Studio. Revision documents stay on the server.
window.createMenuTimeline = function createMenuTimeline(root, view, covers, lifetime) {
    "use strict";
    const dialog = root.querySelector(".mh-drawer");
    const get = key => dialog.querySelector("[data-mh-"+key+"]");
    const list = get("scroll"), sub = get("sub"), detail = get("detail");
    const search = get("search"), filter = get("filter");
    const wide = matchMedia("(min-width:840px)");
    const names = {existing:"Existing version",create:"Created",edit:"Edited",copy:"Copy",import:"Imported",
        website:"Website update",design:"Redesigned",merge:"Merged",backup:"Backup",restore:"Restored",ai:"AI refinement",pdf:"PDF exported",
        activated:"Activated",deactivated:"Deactivated",scheduled:"Scheduled",cancelled:"Schedule cancelled",
        schedule_created:"Schedule created",schedule_updated:"Schedule updated",automatic:"Automatic activation",
        suggestions_applied:"Suggested hours applied",undo_suggestions:"Previous schedule restored",
        service_end:"Service ended",synced:"Auto-synced",override:"Temporary override",end_override:"Override ended",
        pause:"Schedule paused",resume:"Schedule resumed",remove:"Schedule removed"};
    const kinds = {added:"Added",removed:"Removed",increase:"Price up",decrease:"Price down",price:"Price",
        renamed:"Renamed",category:"Category",code:"Item code",spicy:"Spicy label",description:"Description",
        details:"Details",design:"Design",review:"Check match",estimate:"Estimate",hours:"Service hours"};
    const fmt = (r,options) => r.at ? new Date(r.at).toLocaleString(undefined,options) : "Date unknown";
    const day = r => fmt(r,{month:"long",day:"numeric",year:"numeric"});
    const time = r => fmt(r,{hour:"numeric",minute:"2-digit"});
    const date = r => fmt(r,{month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"});
    const labels = r => [r.title, names[r.kind], date(r)].join(" · ");
    const node = (tag, cls, text) => {
        const item = document.createElement(tag);
        if (cls) item.className = cls;
        if (text != null) item.textContent = text;
        return item;
    };
    const button = (text, fn, cls) => {
        const el = node("button", cls, text);
        el.type = "button";
        el.onclick = fn;
        return el;
    };
    let endpoint, data, rows, byKey, current, session, observer, pending = false, ticket = 0;
    const images = new WeakMap();
    function message(text, problem = false) {
        get("message").textContent = text;
        get("message").hidden = !text;
        get("message").classList.toggle("mh-error",problem);
    }
    async function api(url, body, signal = session.signal) {
        const response = await fetch(url,{method:body ? "POST" : "GET", cache:"no-store",signal,
            headers:{"Accept":"application/json","X-Requested-With":"fetch","Content-Type":"application/json"},
            body:body ? JSON.stringify(body) : undefined});
        const result = await response.json().catch(()=>null);
        if (!response.ok || !result || response.redirected) throw Error(result?.error || "Couldn’t open this version.");
        return result;
    }
    function problem(err) { if (err.name !== "AbortError") message(err.message,true); }
    function back() {
        ticket++;
        sub.hidden = true;
        dialog.classList.remove("mh-detail");
        detail.replaceChildren();
        message("");
    }
    function page(title, row) {
        ticket++;
        message("");
        dialog.classList.add("mh-detail");
        sub.hidden = false;
        sub.scrollTop = 0;
        detail.replaceChildren(node("h3","",title));
        if (row) detail.append(node("p","mh-caption",labels(row)));
        get("back").focus({preventScroll:true});
        return ticket;
    }
    function preview(row) {
        if (covers.has(row)) return Promise.resolve(covers.get(row));
        if (images.has(row)) return images.get(row);
        const load = api(row.preview).then(({preview}) => {
            if (!preview) throw Error("No printable preview is available for this version.");
            covers.set(row,preview);
            return preview;
        }).finally(()=>images.delete(row));
        images.set(row,load);
        return load;
    }
    async function openViewer(a,b=null,select=false) {
        if (b && !wide.matches) return message("Use a window at least 840 pixels wide to compare versions.");
        const task = ++ticket;
        message(b ? "Preparing both versions…" : "Preparing preview…");
        try {
            await Promise.all([preview(a),b && preview(b)]);
            if (task !== ticket || !dialog.open) return;
            message("");
            view(a,b ? [a,b] : rows,b,select);
        } catch(err) { if (task === ticket) problem(err); }
    }
    function summary(row) {
        const count = {};
        for (const c of row.changes) {
            const key = ["price","increase","decrease"].includes(c.kind) ? "price changes" :
                ({description:"descriptions",renamed:"renamed",category:"moved",design:"design edits",
                    added:"added",removed:"removed"})[c.kind] || "other edits";
            count[key] = (count[key] || 0)+1;
        }
        return Object.entries(count).map(([k,n])=>n+" "+(n===1?k.replace(/s$/,""):k)).join(" · ") ||
            (row.count + (row.count===1 ? " dish" : " dishes") + (row.imported ? " · Reconstructed layout" : ""));
    }
    // Paginate in the existing tab for thumbnails. Full print proofs are only
    // requested when a user opens a preview or a comparison.
    const thumbs = new WeakMap();
    let paperStyles;
    function stylesheet() {
        return paperStyles ||= fetch(dialog.dataset.paper).then(res=>{
            if (!res.ok) throw Error("Couldn’t load the menu stylesheet.");
            return res.text();
        }).catch(err=>{paperStyles=null; throw err;});
    }
    async function paint(el, row) {
        if (thumbs.has(row)) return el.replaceChildren(thumbs.get(row));
        const url = new URL(row.preview,location.origin);
        url.searchParams.set("draft","1");
        const [{draft},styles] = await Promise.all([api(url),stylesheet()]);
        if (!el.isConnected) return;
        if (!draft) { el.textContent="Preview"; return; }
        const host = node("div","mh-sheet");
        host.setAttribute("aria-hidden","true");
        const shadow = host.attachShadow({mode:"open"});
        const paper = node("div");
        shadow.append(node("style","",styles),paper);
        el.replaceChildren(host);
        const [w,h] = MenuPaper.dimensions(draft);
        Object.assign(paper.style,{position:"absolute",width:w+"px",height:h+"px"});
        const sheets = MenuPaper.render(paper,draft,dialog.dataset.sprig);
        if (!sheets.length) { el.textContent="Preview"; return; }
        paper.replaceChildren(sheets[0]);
        Object.assign(paper.style,{top:"50%",left:"50%",
            transform:"translate(-50%,-50%) scale("+Math.min((el.clientWidth-8)/w,(el.clientHeight-8)/h)+")"});
        thumbs.set(row,host);
        host.dataset.ready = "true";
    }
    function thumbnail(row) {
        const el = button("",()=>openViewer(row),"mh-thumb");
        el.setAttribute("aria-label","Preview "+row.title);
        el.append(node("span","", "Loading…"));
        el.dataset.key = row.key;
        observer.observe(el);
        return el;
    }
    function changes(section, items) {
        for (const c of items) {
            const line = node("div","mh-change");
            line.dataset.kind = c.kind;
            line.append(node("small","",kinds[c.kind] || c.kind),node("strong","",c.name),
                node("span","",(c.before || "—")+" → "+(c.after || "—")+(c.percent ? " ("+c.percent+")" : "")));
            section.append(line);
        }
    }
    function lineage(row) {
        page("Version details",row);
        const links = node("div","mh-parents");
        const parent = byKey.get(row.base), source = byKey.get(row.source);
        for (const [role,p] of [[row.kind==="merge" ? "Destination" : "Based on",parent],
            [row.kind==="restore" ? "Restored from" : "Merge source",source]]) {
            if (!p || (role==="Based on" && source===p)) continue;
            links.append(button(role+" · "+labels(p),()=>lineage(p),"mh-parent"));
        }
        if (links.children.length) detail.append(links);
        if (parent && source && source !== parent && wide.matches) {
            detail.append(button("Compare parent versions",()=>openViewer(parent,source)));
        }
        detail.append(button("Preview this version",()=>openViewer(row)));
        if (row.note) detail.append(node("p","mh-note",row.note));
        if (row.origin) detail.append(node("p","mh-caption",row.origin));
        if (row.decisions.length) {
            for (const yes of [true,false]) {
                const chosen = row.decisions.filter(c => c.applied === yes);
                const box = node("details","mh-decisions");
                box.open = yes;
                box.append(node("summary","",(yes ? "Selected" : "Skipped")+" · "+chosen.length));
                changes(box,chosen);
                detail.append(box);
            }
        }
        detail.append(node("h4","",row.changes.length ? "Changes in the saved version" :
            row.base ? "No dish or design changes" : "No recorded earlier revision"));
        changes(detail,row.changes);
        detail.append(button("Explore dish prices",()=>prices(row)));
    }
    function compare(row) {
        page("Compare two versions");
        const pick = (label,selected) => {
            const element = node("label","mh-field",label), box = node("select");
            box.setAttribute("aria-label",label);
            for (const r of rows) box.append(new Option(labels(r),r.key));
            box.value = selected.key;
            element.append(box);
            detail.append(element);
            return box;
        };
        const previous = byKey.get(row.base) || rows[rows.indexOf(row)+1] || rows.find(r => r !== row);
        const a = pick("Left version",previous), b = pick("Right version",row);
        const launch = button("Compare versions",()=>openViewer(byKey.get(a.value),byKey.get(b.value)),"ml-main");
        a.onchange = b.onchange = () => launch.disabled = a.value === b.value;
        detail.append(launch,node("h4","","Compare "+row.title+" with"));
        const pdf = data.exports.filter(e=>e.mid===row.mid && byKey.has(e.base)).sort(newest)[0];
        let earliest = row;
        const visited = new Set();
        while (byKey.has(earliest.base) && !visited.has(earliest.key)) {
            visited.add(earliest.key);
            earliest = byKey.get(earliest.base);
        }
        const options = [["Current version",current],[row.base ? "Previous version" : "Other saved menu",previous],
            [row.base ? "Original version" : "Earliest saved menu",row.base ? earliest : rows.at(-1)],
            [row.kind==="restore" ? "Restored version" : "Merge source",byKey.get(row.source)],
            ["Last PDF export",byKey.get(pdf?.base)]];
        for (const [title,r] of options) {
            if (r && r!==row) detail.append(button(title+" · "+r.title,()=>openViewer(r,row),"mh-shortcut"));
        }
    }
    function field(text,value="",max=80) {
        const label = node("label","mh-field",text);
        const input = node(max>500 ? "textarea" : "input");
        input.setAttribute("aria-label",text);
        input.value = value;
        input.maxLength = max;
        label.append(input);
        detail.append(label);
        return input;
    }
    function check(text, state=false) {
        const label = node("label","mh-check");
        const input = node("input");
        input.type="checkbox";
        input.checked=state;
        label.append(input,node("span","",text));
        detail.append(label);
        return input;
    }
    async function save(row, props) {
        if (pending) return;
        pending = true;
        detail.inert = true;
        message("Saving…");
        try {
            const response = await api(endpoint,{key:row.key,current:data.current,...props});
            root.dispatchEvent(new CustomEvent("menu-merged",{bubbles:true,detail:response}));
            if (props.action==="organize") await load();
            else {
                search.value = "";
                filter.value = "all";
                await load();
                message(response.replaced ? "Restored. Your previous revision is still available." :
                    "Saved “"+response.name+"” as a new version.");
            }
        } catch(err) { problem(err); }
        finally { pending=false; detail.inert=false; }
    }
    function organize(row) {
        page("Organize version",row);
        const title = field("Version name",row.title);
        const tags = field("Tags, separated by commas",row.tags.join(", "),430);
        const note = field("Change notes",row.note,1000);
        const pin = check("Pin this version",row.pinned);
        const lock = check("Protect this version from deletion",row.protected);
        const archive = check("Archive this revision",row.archived);
        archive.disabled = row.current && !row.archived;
        detail.append(button("Save details",()=>save(row,{action:"organize",name:title.value,note:note.value,
            tags:tags.value,pinned:pin.checked,protected:lock.checked,archived:archive.checked}),"ml-main"));
    }
    function restore(row) {
        page("Restore version",row);
        detail.append(node("p","mh-caption","Create a separate menu with the original dishes, recipe links and cookbook associations. Existing versions and PDFs stay unchanged."));
        const title = field("New version name",(row.title.slice(0,62)+" · Restored"));
        detail.append(button("Restore as new version",()=>save(row,{action:"copy",name:title.value}),"ml-main"));
        if (!row.current && wide.matches) {
            detail.append(node("h4","","Recover individual changes"),
                node("p","mh-caption","Compare this revision with "+current.title+" and select only the fields you want."),
                button("Restore selected changes",()=>openViewer(data.target,row,true)));
        }
        if (row.canUpdate) {
            detail.append(node("h4","","Restore in place"),node("p","mh-caption",
                "Make this revision current in every linked cookbook. The present state stays in history."));
            const confirm = check("Replace the current revision of "+current.title);
            const replace = button("Restore in place",()=>save(row,{action:"restore",confirmed:confirm.checked}));
            replace.disabled = true;
            confirm.onchange = () => replace.disabled = !confirm.checked;
            detail.append(replace);
        }
    }
    async function prices(row) {
        const task = page("Price history",row);
        const url = new URL(endpoint,location.origin);
        url.searchParams.set("key",row.key);
        try {
            const info = await api(url);
            if (task!==ticket) return;
            const label = node("label","mh-field","Dish"), select = node("select"), table = node("div","mh-prices");
            select.setAttribute("aria-label","Dish");
            info.dishes.forEach((dish,i)=>select.append(new Option(dish.name+" · "+dish.section,i)));
            label.append(select);
            detail.append(label,table);
            if (!info.dishes.length) return;
            select.onchange = async () => {
                const which = select.value;
                url.searchParams.set("dish",which);
                try {
                    const result = await api(url);
                    if (task!==ticket || which!==select.value) return;
                    const delta = result.delta ? "Overall change "+result.delta+(result.total ? " ("+result.total+")" : "") : "Recorded prices";
                    table.replaceChildren(node("h4","",delta),
                        node("p","mh-caption","Across matching versions, oldest first. Uncertain matches are omitted."));
                    for (const record of result.prices) {
                        const r = byKey.get(record.key);
                        const line = button("",()=>lineage(r),"mh-price");
                        line.append(node("strong","",r.title),node("span","",record.price || "—"),
                            node("small","",date(r)+" · "+record.name),node("small","",record.percent || ""));
                        table.append(line);
                    }
                } catch(err) { problem(err); }
            };
            select.onchange();
        } catch(err) { problem(err); }
    }
    function card(row) {
        const event = node("article","mh-event");
        event.dataset.kind = row.kind;
        event.dataset.version = row.key;
        const body = node("div","mh-body"), line = node("div","mh-meta");
        const badge = text => line.append(node("span","mh-badge",text));
        if (row.current) badge("Current");
        for(const a of row.activations || []) badge(ActiveMenus.badge(a)+" · "+a.name);
        if (row.pinned) badge("Pinned");
        if (row.protected) badge("Protected");
        if (row.archived) badge("Archived");
        const actor = row.actor===data.viewer && row.actor ? "You" : row.actor;
        line.append(node("small","",[names[row.kind],time(row),actor].filter(Boolean).join(" · ")));
        body.append(line,node("h4","",row.title));
        const actions = node("div","mh-actions");
        if (row.book) {
            event.append(node("span","mh-file",row.kind==="activated"?"✓":"•"));
            body.append(node("p","mh-caption",[row.book,row.mode==="fixed"?"Fixed version":"Auto-sync",
                row.due && new Date(row.due).toLocaleString()].filter(Boolean).join(" · ")));
            const r=byKey.get(row.base);
            if (r) actions.append(button("View revision",()=>lineage(r)));
        } else if (row.kind==="pdf") {
            const pdf = node("span","mh-file","PDF");
            event.append(pdf);
            if (row.href) {
                const link = node("a","ml-button","Open PDF");
                link.href=row.href; link.target="_blank"; link.rel="noopener";
                actions.append(link);
            }
            const r = byKey.get(row.base);
            if (r) {
                actions.append(button("View revision",()=>lineage(r)));
                if (r !== current && wide.matches) actions.append(button("Compare with current",()=>openViewer(r,current)));
            } else body.append(node("p","mh-caption","No recorded revision for this export."));
        } else {
            event.append(thumbnail(row));
            if (row.source || row.base && row.kind==="copy") {
                const source = byKey.get(row.source || row.base);
                if (source) body.append(node("p","mh-parent-label",
                    (row.kind==="merge" ? "Merged from " : row.kind==="restore" ? "Restored from " : "Copied from ")+source.title));
            }
            body.append(node("p","mh-caption",summary(row)));
            if (row.note) body.append(node("p","mh-note",row.note));
            if (row.tags.length) body.append(node("p","mh-tags",row.tags.map(t=>"#"+t).join("  ")));
            actions.append(button("Details",()=>lineage(row)));
            if (rows.length>1 && wide.matches) actions.append(button("Compare",()=>compare(row)));
            actions.append(button("Restore",()=>restore(row)),button("Manage",()=>organize(row)));
            const active=row.activations?.some(a=>a.kind==="active" && (!root.dataset.activeBook || a.book===root.dataset.activeBook));
            actions.append(button(active?"Manage active":"Set active",()=>ActiveMenus.fromRow(root,row)));
        }
        body.append(actions);
        event.append(body);
        return event;
    }
    const newest = (a,b) => (b.at || "").localeCompare(a.at || "") || (b.order || 0)-(a.order || 0);
    function render() {
        if (!data) return;
        observer.disconnect();
        const term = search.value.toLocaleLowerCase().trim(), f = filter.value;
        const shown = [...rows,...data.exports,...(data.events || [])].filter(r => {
            if (f==="activation" && !r.book) return false;
            if (f === "archived" ? !r.archived : r.archived && !r.current && f!=="pinned") return false;
            if (f==="pinned" && !r.pinned || f==="branch" && r.mid!==current.mid ||
                f==="changes" && !["edit","design","ai"].includes(r.kind) ||
                ["restore","pdf","merge"].includes(f) && r.kind!==f) return false;
            if (!term) return true;
            return [r.title,r.restaurant,r.book,r.note,r.tags,r.dishNames,names[r.kind],r.origin,day(r),byKey.get(r.source)?.title,
                ...(r.changes || []).map(c=>[c.name,c.before,c.after])].join(" ").toLocaleLowerCase().includes(term);
        }).sort((a,b)=>Number(!!b.pinned)-Number(!!a.pinned) || newest(a,b));
        get("count").textContent = shown.length+(shown.length===1 ? " event" : " events");
        get("pair").hidden = rows.length<2 || !wide.matches;
        list.replaceChildren();
        if (!shown.length) list.append(node("p","mh-empty","No matching versions. Try another search or filter."));
        let prior = "", batch;
        for (const row of shown) {
            const group = row.pinned ? "Pinned · "+day(row) : day(row);
            if (group !== prior) {
                list.append(node("h3","mh-day",group));
                batch=null;
                prior=group;
            }
            const frequent = !term && !row.pinned && !row.protected && !row.note && !row.customName &&
                !row.tags?.length && ["edit","design"].includes(row.kind);
            if (frequent && batch && batch.last.base===row.key && Date.parse(batch.last.at)-Date.parse(row.at)<300000) {
                batch.count++;
                batch.box.firstChild.textContent = batch.count+" earlier "+(batch.count===1?"save":"saves");
                batch.box.append(card(row));
                if (batch.count===1) list.append(batch.box);
                batch.last=row;
            } else {
                list.append(card(row));
                batch=null;
                if (frequent) {
                    const box=node("details","mh-group");
                    box.append(node("summary"));
                    batch={box,count:0,last:row};
                }
            }
        }
    }
    async function load() {
        const task = ++ticket;
        message("Loading history…");
        const result = await api(endpoint);
        if (ticket!==task || !dialog.open) return;
        data = result;
        rows = data.entries.map((r,order)=>({...r,order,historical:true,name:r.restaurant || data.target.name,customName:r.name,
            created:Date.parse(r.at)||0,updated:Date.parse(r.at)||0,
            versionName:r.title+" · "+names[r.kind]})).sort(newest);
        byKey = new Map(rows.map(r=>[r.key,r]));
        current = byKey.get(data.current);
        data.target.historical = true;
        get("title").textContent = data.target.name;
        back();
        render();
    }
    function close() {
        session?.abort();
        observer?.disconnect();
        ticket++;
        data = rows = current = byKey = null;
        list.replaceChildren();
        detail.replaceChildren();
    }
    function show(url,options) {
        if (dialog.open) return;
        session = new AbortController();
        endpoint = url;
        observer = new IntersectionObserver(entries => {
            for (const e of entries) {
                if (!e.isIntersecting) continue;
                observer.unobserve(e.target);
                const r = byKey.get(e.target.dataset.key);
                if (!r) continue;
                paint(e.target,r).catch(()=>e.target.textContent="Preview");
            }
        },{root:list, rootMargin:"100px"});
        search.value = "";
        filter.value = "all";
        back();
        dialog.showModal();
        load().then(()=>{
            if (!options.compare || !dialog.open || !current) return;
            if (rows.length>1 && wide.matches) compare(byKey.get(options.key) || current);
            else message("Save another version to compare.");
        }).catch(problem);
    }
    get("close").onclick = () => { if (!pending) dialog.close(); };
    dialog.oncancel = e => { if (pending) e.preventDefault(); else if (!sub.hidden) { e.preventDefault(); back(); } };
    dialog.onclose = close;
    get("back").onclick = () => { if (!pending) back(); };
    get("price").onclick = () => { if (current) prices(current); };
    get("pair").onclick = () => { if (current && rows.length>1) compare(current); };
    search.oninput = filter.onchange = render;
    wide.addEventListener("change",()=>{if (dialog.open && sub.hidden) render();},{signal:lifetime});
    root.addEventListener("menu-timeline",e => show(e.detail.url || e.detail,e.detail),{signal:lifetime});
    window.addEventListener(ActiveMenus.events,e=>{
        if (e.detail.source==="activation" && dialog.open) load().catch(problem);
    },{signal:lifetime});
    root.addEventListener("menu-merged",e => {
        if (dialog.open && e.target!==root) load().catch(problem);
    },{signal:lifetime});
    lifetime.addEventListener("abort",close,{once:true});
};
