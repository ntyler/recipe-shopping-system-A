// Selection belongs to this comparison only. Send IDs, never client-supplied patches.
window.createMenuMerge = function createMenuMerge(panel, panes, covers, ui) {
    "use strict";
    const find = selector => panel.querySelector(selector);
    const get = key => find("[data-mm-" + key + "]");
    const shell = find(".mv-shell"), start = find("[data-merge-mode]");
    const source = get("source"), bulk = get("bulk"), action = get("action");
    const pick = find(".mm-pick"), bottom = find(".mm-bottom"), error = find(".mm-error");
    const proof = find(".mm-proof"), paper = find(".mm-paper"), review = find(".mm-review");
    const resultBox = find(".mm-result"), total = find(".mm-total");
    const undo = [], redo = [];
    let editing = false, saved = false, saving = false, chosen = new Set(), repaint;
    let request, timer, preview, pages = [], page = 0, zoomed = false;
    const leftSource = () => source.value === "left";
    const destination = () => leftSource() ? 1 : 0;
    const title = i => panes[i].select.selectedOptions[0]?.text || panes[i].row.name;
    const short = i => panes[i].row.versionName || title(i);
    const relevant = () => ui.result().changes.map(orient);
    const selected = () => relevant().filter(c => chosen.has(c.id));
    const linked = !!panel.closest("[data-linked-library]");
    function orient(c) {
        // The comparison reads before → after. While selecting, show destination → proposed.
        if (!editing || !leftSource()) return c;
        const kind = ({added:"removed",removed:"added",increase:"decrease",decrease:"increase"})[c.kind] || c.kind;
        return {...c, kind, before:c.after, after:c.before, percent:c.reversePercent};
    }
    function showError(text) {
        error.hidden = !text;
        error.textContent = text;
    }
    function fields() {
        const opts = [["","Select in bulk…"],["visible","All currently shown"],["all","All changes"],
            ["prices","All price changes"],["increase","Price increases"],["decrease","Price decreases"],
            ["added","New dishes"],["removed","Removed dishes"],["description","Descriptions"],["design","Design changes"]];
        const group = document.createElement("optgroup");
        group.label = "By category";
        const categories = new Set(relevant().flatMap(c => c.categories).filter(Boolean));
        for (const name of [...categories].sort()) group.append(new Option(name,"section:"+name));
        bulk.replaceChildren(...opts.map(([value,text]) => new Option(text,value)));
        if (categories.size) bulk.append(group);
        bulk.options[0].disabled = true;
        bulk.value = "";
        const dest = destination();
        panes.forEach((p,i) => {
            p.element.dataset.transfer = i === dest ? "Destination" : "Source";
            p.select.disabled = true;
        });
        const direction = find(".mm-direction");
        direction.textContent = "From " + short(1-dest) + " to " + short(dest);
        direction.title = "From " + title(1-dest) + " to " + title(dest);
        get("name").value = (short(dest).slice(0,60) + " · Merged").slice(0,80);
        action.value = "copy";
        action.querySelector('[value="update"]').disabled = !ui.result().editable[dest] || ui.result().immutable?.[dest];
    }
    function sync(redraw) {
        repaint = redraw;
        if (!editing) return;
        for (const input of panel.querySelectorAll(".mm-choice input")) {
            input.checked = chosen.has(+input.value);
        }
        total.textContent = chosen.size + " selected across all pages";
        get("undo").disabled = undo.length === 0;
        get("redo").disabled = redo.length === 0;
        get("clear").disabled = get("apply").disabled = chosen.size === 0;
        get("preview").disabled = !chosen.size && proof.hidden;
    }
    function change(next, record = true) {
        if (!editing || !review.hidden || saved) return;
        if (record) {
            undo.push(chosen);
            if (undo.length > 100) undo.shift();
            redo.length = 0;
        }
        chosen = next;
        showError("");
        sync(repaint);
        repaint();
        if (!chosen.size) closeProof();
        else if (!proof.hidden) schedule();
    }
    function toggle(c) {
        const next = new Set(chosen);
        if (next.has(c.id)) next.delete(c.id);
        else next.add(c.id);
        change(next);
    }
    function wrap(button, change) {
        if (!editing) return button;
        const row = document.createElement("div"), input = document.createElement("input");
        row.className = "mm-choice";
        input.type = "checkbox";
        input.value = change.id;
        input.checked = chosen.has(change.id);
        input.setAttribute("aria-label", "Select " + ui.label(change));
        input.onchange = () => toggle(change);
        row.append(input, button);
        return row;
    }
    bulk.onchange = () => {
        const kind = bulk.value;
        bulk.value = "";
        const additions = kind === "visible" ? ui.changes() : relevant().filter(c => {
            if (kind === "all") return true;
            if (kind === "prices") return ["increase","decrease","price"].includes(c.kind);
            if (kind.startsWith("section:")) return c.categories.includes(kind.slice(8));
            return c.kind === kind;
        });
        if (!additions.length) {
            total.textContent = "No matching changes · " + chosen.size + " selected";
            return;
        }
        change(new Set([...chosen, ...additions.map(c => c.id)]));
    };
    get("clear").onclick = () => change(new Set());
    get("undo").onclick = () => { redo.push(chosen); change(undo.pop(),false); };
    get("redo").onclick = () => { undo.push(chosen); change(redo.pop(),false); };
    source.onchange = () => {
        fields();
        ui.render();
        showError("");
        if (!proof.hidden) schedule();
    };
    function edit(on) {
        editing = on;
        pick.hidden = bottom.hidden = !on;
        shell.classList.toggle("mm-selecting", on);
        start.setAttribute("aria-pressed",String(on));
        start.textContent = on ? "Cancel selection" : "Select changes";
        find("[data-swap]").disabled = on;
        if (on) {
            source.value = "right";
            fields();
            ui.showList(true);
        } else {
            for (const p of panes) {
                delete p.element.dataset.transfer;
                p.select.disabled = p.select.options.length <= 1;
            }
            chosen = new Set();
            undo.length = redo.length = 0;
            closeProof();
            showError("");
        }
    }
    start.onclick = () => { edit(!editing); ui.render(); };
    function plan() {
        return {other:panes[1].row.id.slice(5), snapshot:ui.result().snapshot,
            activationBook:panel.closest("[data-active-book]")?.dataset.activeBook,
            versions:panes.map(p => covers.get(p.row).version), selected:[...chosen], source:source.value};
    }
    async function post(body, signal) {
        const res = await fetch(ui.result().merge, {method:"POST",signal, cache:"no-store",
            headers:{"Content-Type":"application/json","X-Requested-With":"fetch","Accept":"application/json"},
            body:JSON.stringify(body)});
        const data = await res.json().catch(() => ({}));
        if (!res.ok || res.redirected || !data.studio) throw Error(data.error || "Couldn’t finish. Refresh the library and try again.");
        return data;
    }

    // Render the very same validated draft as Studio in an isolated print stylesheet.
    const shadow = paper.attachShadow({mode:"open"});
    const sheets = document.createElement("div");
    const css = document.createElement("link");
    let styled;
    function prepare() {
        if (styled) return styled;
        styled = new Promise((resolve,reject) => {
            css.rel = "stylesheet";
            css.onload = resolve;
            css.onerror = () => { styled = null; reject(Error("Couldn’t load menu styles. Please retry.")); };
            css.href = proof.dataset.styles;
            shadow.replaceChildren(css,sheets);
        });
        return styled;
    }
    function fit() {
        if (!pages.length || proof.hidden) return;
        page = Math.max(0,Math.min(page,pages.length-1));
        pages.forEach((el,i) => el.hidden = i !== page);
        const sheet = pages[page];
        const scale = Math.min((paper.clientWidth-28)/sheet.offsetWidth,(paper.clientHeight-28)/sheet.offsetHeight);
        sheets.style.zoom = zoomed ? Math.max(1,scale*1.5) : Math.max(.05,scale);
        find(".mm-page span").textContent = "Merged preview · " + (page+1) + " of " + pages.length;
        get("prev").disabled = page === 0;
        get("next").disabled = page === pages.length-1;
        get("zoom").textContent = zoomed ? "Fit page" : "Zoom in";
        get("zoom").setAttribute("aria-pressed", String(zoomed));
    }
    const observer = new ResizeObserver(fit);
    get("prev").onclick = () => { page--; fit(); paper.scrollTo(0,0); };
    get("next").onclick = () => { page++; fit(); paper.scrollTo(0,0); };
    get("zoom").onclick = () => { zoomed = !zoomed; fit(); };
    function closeProof() {
        clearTimeout(timer);
        request?.abort();
        observer.disconnect();
        proof.hidden = true;
        preview = null;
        pages = [];
        page = 0;
        zoomed = false;
        sheets.replaceChildren();
        shell.classList.remove("mm-previewing");
        get("preview").textContent = "Preview merge";
    }
    function schedule(reviewing = false) {
        clearTimeout(timer);
        request?.abort();
        request = new AbortController();
        const {signal} = request;
        preview = null;
        showError("");
        get("save").disabled = true;
        proof.hidden = false;
        shell.classList.add("mm-previewing");
        pages = [];
        sheets.replaceChildren();
        find(".mm-page span").textContent = "Building preview…";
        get("prev").disabled = get("next").disabled = get("zoom").disabled = true;
        get("preview").textContent = "Compare pages";
        timer = setTimeout(async () => {
            try {
                const [data] = await Promise.all([post({...plan(), action:"preview"}, signal),prepare()]);
                if (signal.aborted) return;
                sheets.style.zoom = 1;
                pages = window.MenuPaper.render(sheets,data.draft,proof.dataset.sprig);
                preview = data;
                observer.observe(paper);
                get("zoom").disabled = false;
                fit();
                if (reviewing) openReview();
            } catch (err) {
                if (signal.aborted) return;
                closeProof();
                showError(err.message);
            }
        },reviewing ? 0 : 120);
    }
    get("preview").onclick = () => { if (proof.hidden) schedule(); else closeProof(); };
    get("apply").onclick = () => { if (preview) openReview(); else schedule(true); };

    function confirmation(key, required, text) {
        const box = get(key);
        box.checked = false;
        box.parentElement.hidden = !required;
        box.nextElementSibling.textContent = text;
    }
    function readyToSave() {
        get("save").disabled = saving || !preview || ["update","matches","removals"].some(key =>
            !get(key).parentElement.hidden && !get(key).checked);
    }
    function options() {
        const update = action.value === "update", studio = action.value === "studio";
        get("name").parentElement.hidden = update;
        get("save").textContent = update ? "Update version" : studio ? "Open in Studio" : "Save new version";
        get("hint").textContent = update ? "A backup of the destination will appear in both libraries." :
            studio ? "Continue with an unsaved draft. Saving in Studio creates a new version." :
            "Both originals will stay in your library. The new version inherits the destination’s cookbook links.";
        if (ui.result().immutable?.[destination()]) {
            get("hint").textContent += " Historical snapshots are read-only.";
        } else if (!ui.result().editable[destination()]) {
            get("hint").textContent += " This import has no Studio layout. The preview uses Classic and the PDF stays unchanged.";
        }
        confirmation("update",update,"Update " + short(destination()) + " and keep a backup.");
        readyToSave();
    }
    action.onchange = options;
    for (const key of ["update","matches","removals"]) get(key).onchange = readyToSave;
    function openReview() {
        get("activate").checked = false;
        get("activate").parentElement.hidden=!preview.activation;
        if (preview.activation) get("activate").nextElementSibling.textContent =
            "Set as active in "+preview.activation.name+" after merging (fixed version)";
        shell.classList.add("mm-reviewing");
        review.hidden = false;
        start.disabled = true;
        showError("");
        const items = selected();
        get("summary").textContent = find(".mm-direction").textContent + " · " + items.length +
            (items.length === 1 ? " change" : " changes") + " · " + preview.draft.dishes.length + " dishes";
        review.querySelector("ul").replaceChildren(...items.map(c => {
            const li = document.createElement("li");
            li.textContent = ui.label(c);
            return li;
        }));
        confirmation("removals",preview.removals.length,"Remove " + preview.removals.join(", ") + ".");
        confirmation("matches",preview.reviews.length,"I verified these matches and want to copy their dish details. " +
            preview.reviews.join(", "));
        options();
        review.scrollTop = 0;
        review.querySelector("summary").focus({preventScroll:true});
        fit();
    }
    function leaveReview() {
        review.hidden = resultBox.hidden = true;
        shell.classList.remove("mm-reviewing");
        start.disabled = false;
        showError("");
    }
    get("back").onclick = () => { leaveReview(); get("apply").focus(); };
    function studioUrl(url) {
        const dest = new URL(url,location.origin);
        if (linked) dest.searchParams.set("from","linked");
        return dest;
    }
    function busy(value) {
        saving = value;
        action.disabled = get("back").disabled = get("name").disabled = value;
        for (const key of ["removals","matches","update"]) get(key).disabled = value;
        find("[data-close]").disabled = find("[data-compare]").disabled = value;
        readyToSave();
    }
    panel.addEventListener("cancel", e => { if (saving) e.preventDefault(); });
    get("save").onclick = async () => {
        if (saving || !preview || get("save").disabled) return;
        const body = {...plan(),action:action.value,name:get("name").value.trim(),
            activationToken:get("activate").checked ? preview.activation?.token : undefined,
            confirmRemovals:get("removals").checked,confirmMatches:get("matches").checked,
            confirmUpdate:get("update").checked};
        showError("");
        if (action.value === "studio") {
            // Only the selection travels through this tab. Studio revalidates both snapshots on open and save.
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            const key = "menu-merge-" + Array.from(bytes,n=>n.toString(16).padStart(2,"0")).join("");
            try {
                sessionStorage.setItem(key,JSON.stringify({url:ui.result().merge,body}));
                const dest = studioUrl(preview.studio);
                dest.hash = key;
                location.assign(dest);
            } catch {
                showError("Allow tab storage to continue in Studio, or save a new version here.");
            }
            return;
        }
        const current = request;
        busy(true);
        try {
            const data = await post(body);
            panel.dispatchEvent(new CustomEvent("menu-merged",{bubbles:true,detail:data}));
            if (current !== request || !panel.open) return;
            saved = true;
            review.hidden = true;
            resultBox.hidden = false;
            resultBox.querySelector("strong").textContent = data.backup ? "Version updated" : "New version saved";
            resultBox.querySelector("p").textContent = data.backup ?
                short(destination()) + " was updated. Your backup is saved as “" + data.backupName + "”." :
                "“" + data.versionName + "” is in your library. Both originals are unchanged.";
            get("open").href = studioUrl(data.studio);
            get("backup").hidden = !data.backup;
            if (data.backup) get("backup").href = studioUrl(data.backupUrl);
            get("done").focus();
            if (data.activated) resultBox.querySelector("p").textContent+=" Active in "+preview.activation.name+".";
        } catch (err) {
            if (current === request) showError(err.message);
        } finally { busy(false); }
    };
    get("done").onclick = () => panel.close();
    function reset() {
        leaveReview();
        edit(false);
        request = null;
        saved = false;
        start.disabled = true;
    }
    return {orient, toggle, wrap, sync, reset, checked:c => chosen.has(c.id), enabled:() => editing,
        ready() { start.disabled = !ui.result().merge || !ui.result().changes.length; }};
};
