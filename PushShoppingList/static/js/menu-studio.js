(() => {
    "use strict";
    const $ = id => document.getElementById("ms"+id);
    const root = document.getElementById("menuStudio");
    if (!root?.dataset.base) return;
    const {base,sprig} = root.dataset;
    const fromLinked = new URLSearchParams(location.search).get("from") === "linked";
    const {recipes,opened,reference,viewer} = JSON.parse($("Data").textContent);
    const timelineRoot = $("TimelineRoot");
    if (timelineRoot) {
        const covers = new WeakMap(), signal = new AbortController().signal;
        const panel = timelineRoot.querySelector(".ml-page-dialog");
        const view = createMenuViewer(panel,"studio:"+viewer+":",signal,covers,fromLinked);
        createMenuTimeline(timelineRoot,view,covers,signal);
        panel.querySelector("[data-close]").onclick = () => panel.close();
        let refreshOnClose = false;
        timelineRoot.addEventListener("menu-merged", ({detail}) => {
            if (detail?.replaced || detail?.backup) refreshOnClose = true;
        });
        timelineRoot.querySelector(".mh-drawer").addEventListener("close", () => {
            timelineRoot.hidden = true;
            if (!refreshOnClose) return;
            refreshOnClose = false;
            if (dirty()) {
                alertUser("The saved menu changed in version history. Your edits are still open. Save a copy to keep them, or reload to see the restored menu.");
            } else {
                location.reload();
            }
        });
        $("History").onclick = () => {
            timelineRoot.hidden = false;
            const detail = "/api/menus/"+encodeURIComponent(id)+"/versions?viewer_user_id="+encodeURIComponent(viewer);
            timelineRoot.dispatchEvent(new CustomEvent("menu-timeline",{detail}));
        };
    }
    const byId = new Map(recipes.map(row => [row.recipe,row]));
    const paper = window.MenuPaper;
    const designer = $("Design").querySelector("form");
    const dishForm = $("Dish").querySelector("form");
    const fields = dishForm.elements;
    const requestText = $("Refine").querySelector("textarea");
    const back = [], forward = [];
    let draft, id="", revision="", saved="", page=0, pages=[], zoom=null, scale=1, timer, selected;
    let look="", matchOnly=false, mergePlan, refined=false;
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
        location.assign(base + (fromLinked ? "?from=linked" : ""));
    };
    $("Free").onclick=() => { look=""; markTheme(designer,look); };
    function markTheme(area,theme) {
        if (area===designer) $("Free").setAttribute("aria-pressed",!theme);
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
            } else change(doc => Object.assign(doc,{theme,paper:"",ink:"",accent:"",font:"classic",ornament:true}));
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
            $("Scope").textContent=count ? count+" selected recipe"+(count===1 ? "" : "s") : "recipes";
        };
        $("Clear").onclick=() => {
            list.querySelectorAll(":checked").forEach(el => el.checked=false);
            list.onchange();
        };
    }
    root.querySelectorAll("[data-mode]").forEach(el => el.onclick = () => {
        const mode=el.dataset.mode;
        if (mode==="design") { selectRecipes(); $("Design").showModal(); }
        else if (mode==="recreate") showReference(false);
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
    function recipeSelection() {
        const selection=new FormData(designer).getAll("selection");
        return selection.length ? selection : null;
    }
    const briefField=designer.elements.brief;
    const undoSuggestion=$("UndoSuggestion");
    let previousBrief="";
    briefField.oninput=() => undoSuggestion.hidden=true;
    undoSuggestion.onclick=() => {
        briefField.value=previousBrief;
        undoSuggestion.hidden=true;
        briefField.focus();
    };
    $("Suggest").onclick=async () => {
        await run("Suggesting a dining experience…",async () => {
            const {brief}=await post(base+"/studio/suggest",{selection:recipeSelection()});
            previousBrief=briefField.value;
            briefField.value=brief;
            undoSuggestion.hidden=!previousBrief;
        });
        if (!$("Alert").open) {
            briefField.focus();
            briefField.setSelectionRange(0,0);
            briefField.scrollTop=0;
        }
    };
    designer.onsubmit=e => {
        e.preventDefault();
        generate("generate",{mode:"design",brief:briefField.value,theme:look,
            selection:recipeSelection()},"Designing your menu…");
    };
    if ($("Original")) $("Original").onclick=() => generate("original",{},"Restoring the original dishes…");
    const source=$("Recreate").querySelector("form");
    function showReference(only) {
        matchOnly=only;
        $("SourceTitle").textContent=only ? "Match restaurant branding" : "Recreate the original";
        $("SourceHint").textContent=only
            ? "Apply the restaurant’s artwork, colors, type and layout. Your dishes, prices and paper size stay the same."
            : "AI will read the dishes, prices and design, then match the dishes to this cookbook.";
        if ($("Original")) $("Original").hidden=only;
        if (source) {
            $("SourceAction").textContent=only ? "Apply branding" : "Recreate menu";
            if (!source.elements.photos.files.length && !source.elements.url.value) source.elements.url.value=reference || "";
        }
        $("Recreate").showModal();
    }
    if ($("Analyze")) $("Analyze").onclick=() => showReference(true);
    if (source) source.elements.photos.onchange=() => {
        if (source.elements.photos.files.length) source.elements.url.value="";
    };
    if (source) source.onsubmit=e => {
        e.preventDefault();
        const data=new FormData(source);
        const files=[...source.elements.photos.files];
        if (files.length>10 || files.reduce((sum,f) => sum+f.size,0)>20*1024*1024)
            return alertUser("Choose up to 10 files totaling at most 20 MB.");
        if (Boolean(data.get("url").trim())===Boolean(files.length))
            return alertUser("Provide either one website or a set of files.");
        if (matchOnly) return run("Analyzing the artwork, typography and layout…",async () => {
            const result=await post(base+"/studio/brand",data);
            change(doc => applyBrand(doc,result.brand));
            $("Recreate").close();
            toast("Branding applied. Your dishes and prices are unchanged.");
        });
        generate("import",data,"Reading dishes, matching recipes and analyzing branding…");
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
            refined=true;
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
        if (!pages.length || !draft) return;
        const gutter=innerWidth<=680 ? 20 : 36;
        const [width,height]=paper.dimensions(draft);
        scale=zoom ?? Math.min((viewport.clientWidth-gutter)/width,(viewport.clientHeight-24)/height,1.18);
        scale=Math.max(.05,scale);
        $("Size").style.width=Math.ceil(width*scale)+"px";
        $("Size").style.height=Math.ceil(height*scale)+"px";
        $("Sheets").style.transform="scale("+scale+")";
        $("Zoom").textContent=Math.round(scale*100)+"%";
        $("More").disabled=scale>=2;
        $("Less").disabled=scale<=.06;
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
    $("Less").onclick=() => {zoom=Math.max(.05,scale-.12); fit();};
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
    const paperForm=$("Paper").querySelector("form");
    const {width,height,preset,unit}=paperForm.elements;
    let units=1, inchSize=[];
    const round=v => Number(v.toFixed(5));
    const displayValue=v => Number((v*units).toFixed(units===1 ? 4 : 2));
    function renderDimensions() {
        units=({in:1,cm:2.54,mm:25.4})[draft.unit] || 1;
        unit.value=String(units);
        const size=[draft.width || 8.5,draft.height || 11];
        $("Dimensions").textContent=size.map(displayValue).join(" × ")+" "+({1:"in",2.54:"cm",25.4:"mm"})[units];
    }
    function showSize(values) {
        inchSize=values;
        [width,height].forEach((input,i) => {
            input.min=round(3.5*units);
            input.max=round(36*units);
            input.value=displayValue(values[i]);
        });
        preset.value=[...preset.options].find(o=>o.value===values.join(","))?.value || "custom";
        $("Limits").textContent="Each side can be "+width.min+" to "+width.max+" "+unit.selectedOptions[0].text.toLowerCase()+".";
    }
    $("Dimensions").onclick=() => {
        renderDimensions();
        showSize([draft.width || 8.5,draft.height || 11]);
        $("Paper").showModal();
    };
    [width,height].forEach((input,i)=>input.oninput=()=>{
        inchSize[i]=round(input.valueAsNumber/units);
        preset.value="custom";
    });
    preset.onchange=() => {
        if (preset.value==="custom") return width.focus();
        showSize(preset.value.split(",").map(Number));
    };
    $("Swap").onclick=() => showSize([...inchSize].reverse());
    unit.onchange=() => { units=Number(unit.value); showSize(inchSize); };
    paperForm.onsubmit=e => {
        e.preventDefault();
        zoom=null;
        page=0;
        change(doc => Object.assign(doc,{width:inchSize[0],height:inchSize[1],unit:({1:"in",2.54:"cm",25.4:"mm"})[units]}));
        renderDimensions();
        showPage(0);
        $("Paper").close();
    };

    const visual=root.querySelectorAll("[data-brand]");
    function customBrand(doc) {
        if (doc.brand?.body) return doc.brand;
        const [paperColor,ink,accent]=paper.colors(doc);
        return {source:"Custom design",heading:doc.font==="modern" ? "Segoe UI" : "Georgia",body:"Arial",
            fallback:"sans-serif",alignment:"center",flow:"columns",section:"rule",border:"none",price:"right",
            bold:true,separators:false,uppercase:false,size:17,gap:15,sectionSize:24,
            paper:paperColor,ink,accent,columns:doc.columns,showLogo:true,showBanner:true};
    }
    function applyBrand(doc,brand) {
        Object.assign(doc,{theme:"source",font:"source",compact:false,ornament:false,brand,
            paper:brand.paper,ink:brand.ink,accent:brand.accent,columns:brand.columns});
    }
    function activate(doc) {
        if (doc.theme!=="source") applyBrand(doc,customBrand(doc));
        return doc.brand;
    }
    $("Restore").onclick=() => change(doc=>applyBrand(doc,doc.brand));
    function renderBrand() {
        const brand=customBrand(draft);
        $("BrandResult").hidden=!draft.brand?.body;
        $("Restore").hidden=draft.theme==="source" && ["paper","ink","accent","columns"].every(k=>draft[k]===brand[k]);
        $("BrandName").textContent=brand.source;
        $("BrandSummary").textContent=brand.summary || "";
        $("Mark").hidden=!brand.logo && !brand.banner;
        if (!$("Mark").hidden) $("Mark").src=brand.logo || brand.banner;
        $("Togglelogo").hidden=!brand.logo;
        $("Togglebanner").hidden=!brand.banner;
        $("BannerText").hidden=!brand.banner || !brand.showBanner;
        $("FontNote").textContent="Unavailable fonts use a local substitute in preview and print.";
        visual.forEach(el=>{
            if (el.type==="checkbox") el.checked=brand[el.dataset.brand];
            else el.value=brand[el.dataset.brand];
        });
    }
    visual.forEach(el=>el.onchange=()=>{
        if (!el.reportValidity()) return;
        const value=el.type==="checkbox" ? el.checked : el.type==="number" ? el.valueAsNumber : el.value.trim();
        if (["heading","body"].includes(el.dataset.brand) && !/^[\p{L}\p{N} _.\-]{1,55}$/u.test(value)) {
            renderBrand();
            return alertUser("Use a single font family name such as Georgia.");
        }
        change(doc=>{
            activate(doc)[el.dataset.brand]=value;
            if (["heading","body"].includes(el.dataset.brand)) doc.font="source";
        });
    });
    root.querySelectorAll("[data-artwork]").forEach(el=>el.onchange=()=>{
        const file=el.files[0];
        if (!file) return;
        const role=el.dataset.artwork;
        el.value="";
        const body=new FormData();
        body.append("role",role);
        body.append("artwork",file);
        run("Preparing the "+role+"…",async ()=>{
            const result=await post(base+"/studio/artwork",body);
            change(doc=>{
                const b=activate(doc);
                b[role]=result.image;
                b[role==="logo" ? "showLogo" : "showBanner"]=true;
            });
        });
    });
    const category=$("Category");
    function showSection() {
        const info=draft.sectionDetails?.find(s=>s.name===category.value);
        $("Note").value=info?.note || "";
        $("SectionImage").hidden=$("DropImage").hidden=!info?.image;
        if (info?.image) $("SectionImage").src=info.image;
        else $("SectionImage").removeAttribute("src");
    }
    function chooseSection() {
        showSection();
        const index=draft.dishes.findIndex(r=>r.section===category.value);
        showPage(pages.findIndex(el=>el.querySelector('[data-index="'+index+'"]')));
    }
    category.onchange=chooseSection;
    function updateSection(values) {
        change(doc=>{
            doc.sectionDetails??=[];
            let info=doc.sectionDetails.find(s=>s.name===category.value);
            if (!info) {
                info={name:category.value,note:"",image:""};
                doc.sectionDetails.push(info);
            }
            Object.assign(info,values);
        });
        chooseSection();
    }
    $("Note").onchange=()=>updateSection({note:$("Note").value.trim()});
    $("DropImage").onclick=()=>updateSection({image:""});
    if ($("SectionUpload")) $("SectionUpload").onchange=()=>{
        const file=$("SectionUpload").files[0];
        if (!file) return;
        $("SectionUpload").value="";
        const body=new FormData();
        body.append("role","banner");
        body.append("artwork",file);
        run("Preparing the section photo…",async ()=>{
            const result=await post(base+"/studio/artwork",body);
            updateSection({image:result.image});
        });
    };
    const controls=root.querySelectorAll("[data-field]");
    controls.forEach(el => el.onchange=() => {
        let value=el.type==="checkbox" ? el.checked : el.value.trim();
        if (el.dataset.field==="restaurant" && !value) { el.value=draft.restaurant; return; }
        change(doc => {
            if (el.dataset.field==="font" && value==="source") activate(doc);
            doc[el.dataset.field]=el.dataset.field==="columns" ? Number(value) : value;
        });
    });
    function issue(row,hasMarkers) {
        return [!byId.has(row.recipe) && "Match recipe",row.check && "Check source",
            hasMarkers && !row.spicy && /\bspicy\b/i.test(row.name) && "Check chili marker",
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
        $("History").hidden=!id;
        $("Library").href="/menus/"+encodeURIComponent(id);
        $("Save").textContent=dirty() ? "Save menu" : "Saved";
        $("Save").disabled=!dirty();
        markTheme($("Editor"),draft.theme);
        renderBrand();
        renderDimensions();
        const current=category.value;
        const sections=[...new Set(draft.dishes.map(r=>r.section))];
        category.replaceChildren(...sections.map(s=>new Option(s,s)));
        if (sections.includes(current)) category.value=current;
        showSection();
        const colors=paper.colors(draft);
        controls.forEach(el => {
            const key=el.dataset.field;
            if (el.type==="checkbox") el.checked=draft[key];
            else if (el.type==="color") el.value=colors[["paper","ink","accent"].indexOf(key)];
            else el.value=draft[key] ?? "";
        });
        $("Dishes").replaceChildren();
        $("Checks").replaceChildren();
        const matched=draft.dishes.filter(r=>byId.has(r.recipe)).length;
        const info=document.createElement("small");
        info.textContent=matched+" of "+draft.dishes.length+" dishes linked to this cookbook.";
        $("Checks").append(info);
        const hasMarkers=draft.mode==="recreate" && draft.dishes.some(row=>row.spicy);
        let warnings=0;
        draft.dishes.forEach((row,i) => {
            $("Dishes").append(listItem(row,i,[row.code,row.section].filter(Boolean).join(" · ")));
            const warning=issue(row,hasMarkers);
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
            fields.code.value=item?.code || "";
            fields.spicy.checked=!!item?.spicy;
            fields.breakBefore.checked=!!item?.breakBefore;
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
            code:fields.code.value.trim(),spicy:fields.spicy.checked,breakBefore:fields.breakBefore.checked,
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
        const result=mergePlan
            ? await post(mergePlan.url,{...mergePlan.body,action:"studio-copy",draft})
            : await post(base+"/studio/save",{id:copy ? "" : id,parent:copy ? id : "",revision,draft,refined});
        mergePlan=null;
        refined=false;
        id=result.id;
        revision=result.revision;
        saved=JSON.stringify(draft);
        history.replaceState(null,"",base+"?menu="+encodeURIComponent(id)+(fromLinked ? "&from=linked" : ""));
        render();
        ActiveMenus.notify(result.activated || "",result.activated ? "activation" : "save");
    }
    $("Save").onclick=() => run("Saving menu…",async () => { await save(); toast("Menu saved"); });
    $("Copy").onclick=() => run("Saving a copy…",async () => { await save(true); toast("Copy saved"); });
    function download(url,extension) {
        const a=document.createElement("a");
        a.href=url;
        a.download=[draft.restaurant,draft.title].filter(Boolean).join(" ")+extension;
        document.body.append(a); a.click(); a.remove();
    }
    async function embeddedSprig() {
        const response=await fetch(sprig);
        if (!response.ok) throw Error("Could not load the menu ornament. Please retry.");
        const image=await response.blob();
        return new Promise((resolve,reject) => {
            const reader=new FileReader();
            reader.onload=() => resolve(reader.result);
            reader.onerror=() => reject(reader.error);
            reader.readAsDataURL(image);
        });
    }
    $("ExportHtml").onclick=() => run("Preparing your HTML menu…",async () => {
        await save();
        const css=$("PaperStyle").sheet;
        if (!css?.cssRules.length) throw Error("Could not load the menu styles. Refresh and try again.");
        const art=draft.ornament ? await embeddedSprig() : "";
        const doc=document.implementation.createHTMLDocument([draft.restaurant,draft.title].filter(Boolean).join(" · "));
        doc.documentElement.lang=document.documentElement.lang || "en";
        doc.head.insertAdjacentHTML("afterbegin", `<meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'">`);
        const style=doc.createElement("style");
        style.textContent=Array.from(css.cssRules,rule => rule.cssText).join("\n");
        doc.head.append(style);
        doc.body.id="top";
        doc.body.style.margin="0";
        doc.body.style.backgroundColor=paper.colors(draft)[0];
        doc.body.append(paper.webMenu(draft,art));
        const file=new Blob(["<!doctype html>\n",doc.documentElement.outerHTML],{type:"text/html;charset=utf-8"});
        const url=URL.createObjectURL(file);
        try { download(url,".html"); }
        finally { setTimeout(() => URL.revokeObjectURL(url),60000); }
        toast("HTML menu ready. The file opens offline.");
    });
    $("Export").onclick=() => run("Preparing your print PDF…",async () => {
        await save();
        const path="/menus/"+encodeURIComponent(id);
        const result=await post(path+"/export-pdf",{});
        if (!result.pdf_log_id) throw Error("Unable to create a PDF. Please retry.");
        download(path+"/pdf/"+encodeURIComponent(result.pdf_log_id),".pdf");
        toast("PDF ready in your menu history");
    });
    if (opened) {
        id=opened.id; revision=opened.revision; saved=JSON.stringify(opened.draft);
        open(opened.draft);
    } else if (/^#menu-merge-[a-f0-9-]+$/.test(location.hash)) {
        run("Opening merged draft…",async () => {
            const key=location.hash.slice(1);
            const plan=JSON.parse(sessionStorage.getItem(key) || "null");
            if (!plan || !/^\/api\/menus\/[\w-]+\/merge\?/.test(plan.url))
                throw Error("This draft expired. Reopen the menu comparison.");
            const data=await post(plan.url,{...plan.body,action:"preview"});
            if (new URL(data.studio,location.origin).pathname!==location.pathname)
                throw Error("Open this draft from the destination cookbook.");
            sessionStorage.removeItem(key);
            history.replaceState(null,"",location.pathname+location.search);
            mergePlan=plan;
            open(data.draft);
            toast("Merged draft · Save to create a new version");
        });
    }
})();
