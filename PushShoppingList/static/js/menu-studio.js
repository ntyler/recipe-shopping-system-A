(() => {
    "use strict";
    const $ = id => document.getElementById("ms"+id);
    const root = document.getElementById("menuStudio");
    if (!root?.dataset.base) return;
    const {base,sprig} = root.dataset;
    const {recipes,opened} = JSON.parse($("Data").textContent);
    const byId = new Map(recipes.map(row => [row.recipe,row]));
    const paper = window.MenuPaper;
    const designer = $("Design").querySelector("form");
    const dishForm = $("Dish").querySelector("form");
    const fields = dishForm.elements;
    const requestText = $("Refine").querySelector("textarea");
    const back = [], forward = [];
    let draft, id="", revision="", saved="", page=0, pages=[], zoom=null, scale=1, timer, selected;
    let look="forest";
    const dirty = () => draft && JSON.stringify(draft) !== saved;

    function alertUser(message) {
        $("Message").textContent = message;
        $("Alert").showModal();
    }
    function toast(message) {
        $("Toast").textContent = message;
        $("Toast").hidden=false;
        clearTimeout(timer);
        timer=setTimeout(() => $("Toast").hidden=true,4000);
    }
    async function post(url, body) {
        const form = body instanceof FormData;
        const headers = {"X-Requested-With":"fetch", Accept:"application/json"};
        if (!form) headers["Content-Type"]="application/json";
        const res = await fetch(url, {method:"POST",headers,body:form ? body : JSON.stringify(body)});
        const result = await res.json().catch(() => null);
        if (!res.ok || !result) throw Error(result?.error || "Could not reach the studio. Check your connection and try again.");
        return result;
    }
    async function run(message, fn) {
        if ($("Busy").open) return;
        $("Progress").textContent=message;
        $("Busy").showModal();
        try { await fn(); }
        catch (error) { $("Busy").close(); alertUser(error.message); }
        finally { $("Busy").close(); }
    }
    $("Busy").oncancel = e => e.preventDefault();
    root.querySelectorAll("[data-close]").forEach(el => el.onclick = () => el.closest("dialog").close());
    $("Picker").onchange = e => location.assign(e.target.value);
    window.addEventListener("beforeunload",e => {
        if (dirty()) { e.preventDefault(); e.returnValue=""; }
    });
    $("Back").onclick = () => {
        if (dirty() && !confirm("Discard unsaved changes and return to the studio?")) return;
        draft=null;
        location.assign(base);
    };
    function markTheme(area,theme) {
        area.querySelectorAll("[data-look]").forEach(el => {
            el.setAttribute("aria-pressed",el.dataset.look===theme);
        });
    }
    root.querySelectorAll("[data-look]").forEach(el => {
        const theme=el.dataset.look;
        paper.style(el,{theme});
        el.onclick = () => {
            if (designer.contains(el)) {
                look=look===theme ? "" : theme;
                markTheme(designer,look);
            } else change(doc => Object.assign(doc,{theme,paper:"",ink:"",accent:""}));
        };
    });
    markTheme(designer,look);
    function selectRecipes() {
        const filter=designer.querySelector("[type=search]");
        const list=designer.querySelector(".ms-select");
        if (list.childElementCount) return;
        const labels=recipes.map(row => {
            const item=document.createElement("label");
            const check=document.createElement("input");
            check.type="checkbox"; check.value=row.recipe; check.name="selection";
            item.append(check,document.createTextNode(row.name));
            item.dataset.key=(row.name+" "+row.section).toLowerCase();
            return item;
        });
        list.append(...labels);
        filter.oninput=() => labels.forEach(label => label.hidden=!label.dataset.key.includes(filter.value.toLowerCase()));
        list.onchange=() => {
            const count=list.querySelectorAll(":checked").length;
            designer.querySelector("summary small").textContent=count ? count+" selected" : "All available";
        };
        $("Clear").onclick=() => {
            list.querySelectorAll(":checked").forEach(el => el.checked=false);
            list.onchange();
        };
    }
    root.querySelectorAll("[data-mode]").forEach(el => el.onclick = () => {
        const mode=el.dataset.mode;
        if (mode==="design") { selectRecipes(); $("Design").showModal(); }
        else if (mode==="recreate") $("Recreate").showModal();
        else generate("generate",{mode},"Curating dishes and designing your menu…");
    });
    function generate(action,body,label) {
        return run(label,async () => {
            const result=await post(base+"/studio/"+action, body);
            $("Design").close();
            $("Recreate").close();
            open(result.draft);
        });
    }
    designer.onsubmit=e => {
        e.preventDefault();
        const values=new FormData(designer);
        const selection=values.getAll("selection");
        generate("generate",{mode:"design",brief:values.get("brief"),theme:look,
            selection:selection.length ? selection : null},"Designing your menu…");
    };
    if ($("Original")) $("Original").onclick=() => generate("original",{},"Restoring the original dishes…");
    const source=$("Recreate").querySelector("form");
    if (source) source.onsubmit=e => {
        e.preventDefault();
        const data=new FormData(source);
        const files=[...source.elements.photos.files];
        if (files.length>10 || files.reduce((sum,f) => sum+f.size,0)>20*1024*1024)
            return alertUser("Choose up to 10 files totaling at most 20 MB.");
        if (Boolean(data.get("url").trim())===Boolean(files.length))
            return alertUser("Provide either one website or a set of files.");
        generate("import",data,"Reading the menu and matching recipes…");
    };
    function open(doc) {
        draft=doc;
        $("Start").hidden=true;
        $("Editor").hidden=false;
        resizeDesk();
        render();
        if (draft.mode==="recreate") $("Review").open=true;
    }
    function change(fn) {
        const next=structuredClone(draft);
        fn(next);
        if (JSON.stringify(next)===JSON.stringify(draft)) return;
        back.push(draft);
        if (back.length>35) back.shift();
        forward.length=0;
        draft=next;
        render();
    }
    function historyStep(from,to) {
        if (!from.length) return;
        to.push(draft);
        draft=from.pop();
        render();
    }
    $("Undo").onclick=() => historyStep(back,forward);
    $("Redo").onclick=() => historyStep(forward,back);
    $("Refine").onsubmit=e => {
        e.preventDefault();
        const brief=requestText.value.trim();
        if (!brief) return;
        run("Applying your changes…",async () => {
            const result=await post(base+"/studio/generate",{mode:"refine",draft,brief});
            change(doc => Object.assign(doc,result.draft));
            requestText.value="";
            toast("Menu updated. Use Undo to revert.");
        });
    };
    root.querySelectorAll(".ms-hints button").forEach(el => el.onclick=() => {
        requestText.value=el.textContent;
        $("Refine").requestSubmit();
    });
    requestText.onkeydown=e => {
        if (e.key==="Enter" && !e.shiftKey && !e.isComposing) {
            e.preventDefault();
            $("Refine").requestSubmit();
        }
    };
    function resizeDesk() {
        const top=root.querySelector(".ms-desk").getBoundingClientRect().top;
        root.style.setProperty("--available",(window.innerHeight-Math.max(0,top))+"px");
    }
    const viewport=$("Viewport");
    function fit() {
        if (!pages.length) return;
        const gutter=innerWidth<=680 ? 20 : 36;
        scale=zoom ?? Math.min((viewport.clientWidth-gutter)/816,(viewport.clientHeight-24)/1056,1.18);
        scale=Math.max(.22,scale);
        $("Size").style.width=Math.ceil(816*scale)+"px";
        $("Size").style.height=Math.ceil(1056*scale)+"px";
        $("Sheets").style.transform="scale("+scale+")";
        $("Zoom").textContent=Math.round(scale*100)+"%";
        $("More").disabled=scale>=2;
        $("Less").disabled=scale<=.25;
    }
    function showPage(index) {
        page=Math.max(0,Math.min(index,pages.length-1));
        pages.forEach((sheet,i) => sheet.hidden=i!==page);
        $("Page").value=(page+1)+" / "+pages.length;
        $("Prev").disabled=page===0;
        $("Next").disabled=page===pages.length-1;
        viewport.scrollTo(0,0);
        fit();
    }
    new ResizeObserver(fit).observe(viewport);
    window.addEventListener("resize",resizeDesk);
    $("Prev").onclick=() => showPage(page-1);
    $("Next").onclick=() => showPage(page+1);
    $("More").onclick=() => {zoom=Math.min(2,scale+.12); fit();};
    $("Less").onclick=() => {zoom=Math.max(.25,scale-.12); fit();};
    $("Zoom").onclick=() => {zoom=null; fit();};
    document.addEventListener("keydown",e => {
        if (!draft || root.querySelector("dialog[open]") || e.target.matches("input,select,textarea,[contenteditable]")) return;
        if (e.key==="ArrowRight") showPage(page+1);
        if (e.key==="ArrowLeft") showPage(page-1);
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==="z") {
            e.preventDefault(); $(e.shiftKey ? "Redo" : "Undo").click();
        }
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==="s") {
            e.preventDefault(); $("Save").click();
        }
    });
    const controls=root.querySelectorAll("[data-field]");
    controls.forEach(el => el.onchange=() => {
        let value=el.type==="checkbox" ? el.checked : el.value.trim();
        if (el.dataset.field==="restaurant" && !value) { el.value=draft.restaurant; return; }
        change(doc => doc[el.dataset.field]=el.dataset.field==="columns" ? Number(value) : value);
    });
    function issue(row) {
        return [!byId.has(row.recipe) && "Match recipe",row.check && "Check source",
            !row.price ? "No price" : row.origin==="estimate" && "Estimate",
            !row.description && "No description"].filter(Boolean).join(" · ");
    }
    function listItem(row,i,note) {
        const button=document.createElement("button");
        const small=document.createElement("small");
        small.textContent=note;
        button.append(document.createTextNode(row.name),small);
        button.onclick=() => editDish(i);
        return button;
    }
    function render() {
        $("Name").textContent=draft.restaurant;
        $("Undo").disabled=!back.length;
        $("Redo").disabled=!forward.length;
        $("Model").textContent=draft.model ? "Model · "+draft.model : "";
        $("Library").hidden=!id;
        $("Library").href="/menus/"+encodeURIComponent(id);
        $("Save").textContent=dirty() ? "Save menu" : "Saved";
        $("Save").disabled=!dirty();
        markTheme($("Editor"),draft.theme);
        const colors=paper.colors(draft);
        controls.forEach(el => {
            const key=el.dataset.field;
            if (el.type==="checkbox") el.checked=draft[key];
            else if (el.type==="color") el.value=colors[["paper","ink","accent"].indexOf(key)];
            else el.value=draft[key];
        });
        $("Dishes").replaceChildren();
        $("Checks").replaceChildren();
        const matched=draft.dishes.filter(r=>byId.has(r.recipe)).length;
        const info=document.createElement("small");
        info.textContent=matched+" of "+draft.dishes.length+" dishes linked to this cookbook.";
        $("Checks").append(info);
        let warnings=0;
        draft.dishes.forEach((row,i) => {
            $("Dishes").append(listItem(row,i,row.section));
            const warning=issue(row);
            if (warning) {
                warnings++;
                $("Checks").append(listItem(row,i,warning));
            }
        });
        $("Review").querySelector("small").textContent=warnings ? warnings+" to check" : "";
        pages=paper.render($("Sheets"),draft,sprig,true);
        showPage(page);
    }
    function editDish(i) {
        selected=i;
        const row=draft.dishes[i];
        const create=!row;
        const options=recipes.map(r => new Option([r.name,r.section,r.price].filter(Boolean).join(" · "),r.recipe));
        options.unshift(new Option(draft.mode==="recreate" ? "Unmatched" : "Choose a recipe",""));
        fields.recipe.replaceChildren(...options);
        fields.recipe.required=create || draft.mode!=="recreate";
        fields.recipe.value=byId.has(row?.recipe) ? row.recipe : "";
        $("DishTitle").textContent=create ? "Add dish" : "Edit dish";
        $("Remove").hidden=create || draft.dishes.length===1;
        $("Sections").replaceChildren(...Array.from(new Set(draft.dishes.map(r=>r.section)),s=>new Option(s,s)));
        function populate(item) {
            fields.dish.value=item?.name || "";
            fields.section.value=item?.section || draft.dishes.at(-1).section;
            fields.description.value=item?.description || "";
            fields.price.value=item?.price || "";
            fields.estimate.checked=item?.origin==="estimate";
        }
        function link() {
            const r=byId.get(fields.recipe.value);
            $("Recipe").hidden=!r;
            $("Recipe").href=r?.edit || "";
            return r;
        }
        fields.recipe.onchange=() => {
            const r=link();
            if (create) populate(r);
        };
        populate(row);
        link();
        if (!create) showPage(pages.findIndex(el=>el.querySelector('[data-index="'+i+'"]')));
        $("Dish").showModal();
    }
    $("Sheets").onclick=e => {
        const item=e.target.closest(".mp-dish");
        if (item) editDish(Number(item.dataset.index));
    };
    $("Add").onclick=() => editDish(-1);
    $("Remove").onclick=() => {
        change(doc => doc.dishes.splice(selected,1));
        $("Dish").close();
    };
    dishForm.onsubmit=e => {
        e.preventDefault();
        const old=draft.dishes[selected];
        const price=fields.price.value.trim(), recipe=fields.recipe.value;
        const row={name:fields.dish.value.trim(),section:fields.section.value.trim(),price,recipe,
            description:fields.description.value.trim(),check:false,origin:!price ? "" :
            fields.estimate.checked ? "estimate" :
            (old?.price===price && old.origin==="source") || byId.get(recipe)?.price===price ? "source" : "manual"};
        if (!row.name || !row.section) return alertUser("Enter a dish name and section.");
        change(doc => {
            if (old?.section===row.section) doc.dishes[selected]=row;
            else {
                if (old) doc.dishes.splice(selected,1);
                const last=doc.dishes.findLastIndex(d => d.section===row.section);
                doc.dishes.splice(last<0 ? doc.dishes.length : last+1,0,row);
            }
        });
        showPage(pages.findIndex(el=>el.querySelector('[data-index="'+draft.dishes.indexOf(row)+'"]')));
        $("Dish").close();
    };
    async function save(copy=false) {
        if (!copy && !dirty()) return;
        const result=await post(base+"/studio/save",{id:copy ? "" : id,revision,draft});
        id=result.id;
        revision=result.revision;
        saved=JSON.stringify(draft);
        history.replaceState(null,"",base+"?menu="+encodeURIComponent(id));
        render();
    }
    $("Save").onclick=() => run("Saving menu…",async () => { await save(); toast("Menu saved"); });
    $("Copy").onclick=() => run("Saving a copy…",async () => { await save(true); toast("Copy saved"); });
    $("Export").onclick=() => run("Preparing your print PDF…",async () => {
        await save();
        const path="/menus/"+encodeURIComponent(id);
        const result=await post(path+"/export-pdf",{});
        if (!result.pdf_log_id) throw Error("Unable to create a PDF. Please retry.");
        const a=document.createElement("a");
        a.href=path+"/pdf/"+encodeURIComponent(result.pdf_log_id);
        a.download=[draft.restaurant,draft.title].filter(Boolean).join(" ")+".pdf";
        document.body.append(a); a.click(); a.remove();
        toast("PDF ready in your menu history");
    });
    if (opened) {
        id=opened.id; revision=opened.revision; saved=JSON.stringify(opened.draft);
        open(opened.draft);
    }
})();
