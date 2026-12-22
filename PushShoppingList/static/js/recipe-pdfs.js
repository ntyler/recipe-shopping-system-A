(() => {
    "use strict";
    const root = document.getElementById("recipePdfs");
    if (!root) return;
    const page = root.closest("#recipesPage");
    const scroller = page.closest("[data-app-content]");
    const find = selector => root.querySelector(selector);
    const results = find(".rp-results");
    const search = find("[type=search]");
    const order = find(".rp-order select");
    const from = find("[data-from]"), to = find("[data-to]");
    const site = find("[data-site]"), storage = find("[data-storage]"), kind = find("[data-kind]");
    const filterFields = [from, to, site, storage, kind];
    const dialog = find("dialog"), body = find(".rp-body"), error = find(".rp-error");
    const notice = find("[data-notice]");
    const collator = new Intl.Collator(undefined, {numeric:true, sensitivity:"base"});
    const headers = {"X-Requested-With":"fetch"};
    const text = value => String(value || "").toLowerCase().normalize("NFD").replace(/\p{M}/gu,"").trim();
    let rows = [], state = "all", busy = false, requestId = 0, timer, expiryTimer;
    let lastScroll = 0, pdfScroll = 0, focusRow;

    function node(tag, value, cls) {
        const el = document.createElement(tag);
        if (value != null) el.textContent = value;
        if (cls) el.className = cls;
        return el;
    }

    function icon(key) {
        return find('[data-icon="' + key + '"]').content.cloneNode(true);
    }

    function button(title, click, glyph, cls) {
        const control = node("button", title, cls);
        control.type = "button";
        if (glyph) control.prepend(icon(glyph));
        control.onclick = click;
        return control;
    }

    function link(title, url, glyph) {
        const anchor = node("a", title);
        anchor.href = url;
        anchor.rel = "noopener noreferrer";
        anchor.target = "_blank";
        anchor.prepend(icon(glyph));
        return anchor;
    }

    function localDate(value) {
        if (!value) return null;
        const date = new Date(value);
        return Number.isFinite(+date) ? date : null;
    }

    function dayKey(date) {
        return date && [date.getFullYear(), String(date.getMonth()+1).padStart(2,"0"),
            String(date.getDate()).padStart(2,"0")].join("-");
    }

    function stamp(value) {
        const date = localDate(value);
        const fmt = window.interfaceFormats;
        if (!date) return "";
        return fmt ? fmt.date(date) + " at " + fmt.time(date) : date.toLocaleString();
    }

    function size(bytes) {
        if (!bytes) return "";
        const unit = Math.min(3,Math.floor(Math.log(bytes) / Math.log(1024)));
        const amount = (bytes / 1024 ** unit).toLocaleString(window.interfaceFormats?.numberLocale,
            {maximumFractionDigits:1});
        return amount + " " + ["B","KB","MB","GB"][unit];
    }

    function prepare(row) {
        let host = "";
        try {
            const url = new URL(row.recipe);
            if (["http:","https:"].includes(url.protocol)) host = url.hostname.replace(/^www\./,"");
        } catch { /* Local recipes can have no source website. */ }
        row.site = host;
        row.search = text([row.title,row.filename,host,row.recipe].join(" "));
        row.date = localDate(row.modified);
        return row;
    }

    function active(row) {
        return row.link && Date.parse(row.link.expires_at) > Date.now() ? row.link : null;
    }

    function status(row) {
        if (!row.view) return "Unavailable";
        if (row.public_url || active(row)) return "Shared";
        return row.expired || row.link ? "Expired" : "Private";
    }

    function badge(row) {
        const label = status(row);
        const mark = node("span", label, "rp-badge");
        mark.dataset.status = label;
        mark.prepend(icon(label === "Shared" ? "link" : label === "Expired" ? "clock" : "lock"));
        return mark;
    }

    function notify(message) {
        clearTimeout(timer);
        notice.textContent = message;
        timer = setTimeout(() => { notice.textContent = ""; }, 3500);
    }

    function compare(a,b) {
        const mode = order.value;
        if (mode === "az" || mode === "za") return (mode === "az" ? 1 : -1) * collator.compare(a.title,b.title);
        const bySize = ["large","small"].includes(mode);
        const left = bySize ? a.size : a.date, right = bySize ? b.size : b.date;
        if (left == null || right == null) return Number(left == null) - Number(right == null);
        return (["new","large"].includes(mode) ? -1 : 1) * (left - right) || collator.compare(a.title,b.title);
    }

    function card(row) {
        const item = node("article", "", "rp-card");
        const graphic = node("div","","rp-file");
        graphic.setAttribute("aria-hidden","true");
        graphic.append(icon("document"),node("span","PDF"));
        const main = node("div","","rp-text");
        const metadata = [row.site, stamp(row.modified), size(row.size)].filter(Boolean);
        main.append(node("h3",row.title), node("p",metadata.join(" · ")));
        const actions = node("div","","rp-actions");
        if (row.view) {
            actions.append(link("Open PDF",row.view,"external-link"));
            actions.append(status(row) === "Shared"
                ? button("Copy Link", () => copy(row), "link","rp-accent")
                : button("Create Share Link", () => manage(row), "link","rp-accent"));
        }
        const more = button("", () => options(row),"more","rp-more");
        more.setAttribute("aria-label","Actions for " + row.title);
        more.setAttribute("aria-haspopup","dialog");
        actions.append(more);
        item.append(graphic,main,badge(row),actions);
        row.trigger = more;
        return item;
    }

    function empty(message, action, callback) {
        const box = node("div","","rp-empty");
        box.append(icon("document"),node("h3",message));
        if (!rows.length && action === "Browse Recipes") {
            box.append(node("p","Generate a PDF from one of your saved recipes to access it here."));
        }
        if (action) box.append(button(action,callback));
        results.replaceChildren(box);
    }

    function render() {
        const query = text(search.value);
        const selected = filterFields.filter(field => field.value).length;
        const count = find("[data-filters] span");
        count.hidden = !selected;
        count.textContent = selected;
        find("[data-clear]").hidden = !selected && !query && state === "all";
        find("[data-total]").textContent = rows.length;
        const matching = rows.filter(row => {
            if (query && !row.search.includes(query)) return false;
            if (site.value && site.value !== row.site) return false;
            if (storage.value === "local" && row.storage === "cloud" || storage.value === "cloud" && !row.public_url) return false;
            if (kind.value === "link" && !active(row) || kind.value === "public" && !row.public_url ||
                    kind.value === "expired" && status(row) !== "Expired") return false;
            const day = dayKey(row.date);
            return (!from.value || day && day >= from.value) && (!to.value || day && day <= to.value);
        });
        const inState = (row,key) => key === "all" || status(row).toLowerCase() === key;
        for (const tab of root.querySelectorAll("[data-state]")) {
            tab.setAttribute("aria-pressed", String(tab.dataset.state === state));
            tab.querySelector("span").textContent = matching.filter(row => inState(row,tab.dataset.state)).length;
        }
        const visible = matching.filter(row => inState(row,state)).sort(compare);
        results.replaceChildren(...visible.map(card));
        if (!rows.length) empty("No recipe PDFs yet","Browse Recipes",() => back("all"));
        else if (!visible.length) empty(from.value && to.value && from.value > to.value ?
            "Choose an end date on or after the start date." : "No matching PDFs found.","Clear Filters",clear);
        clearTimeout(expiryTimer);
        const next = Math.min(...rows.filter(active).map(row => Date.parse(row.link.expires_at)));
        if (Number.isFinite(next)) expiryTimer = setTimeout(render, Math.min(2147483647,next-Date.now()+100));
    }

    function clear() {
        for (const field of [search,...filterFields]) field.value = "";
        state = "all";
        render();
        search.focus();
    }

    function show(title,row) {
        focusRow = row;
        find("#rpDialogTitle").textContent = title;
        error.hidden = true;
        body.replaceChildren(node("h4",row.title));
        if (!dialog.open) dialog.showModal();
        dialog.scrollTop = 0;
        find("[data-close]").focus({preventScroll:true});
    }

    function facts(fields) {
        const dl = node("dl");
        for (const [key,value] of Object.entries(fields)) {
            if (value) dl.append(node("dt",key),node("dd",value));
        }
        return dl;
    }

    function footer(...actions) {
        const bar = node("footer");
        bar.append(button(actions.length ? "Cancel" : "Done", () => dialog.close()), ...actions);
        body.append(bar);
    }

    function options(row) {
        show("PDF actions", row);
        const actions = node("div","","rp-menu");
        if (row.storage !== "cloud" && row.view) {
            const download = link("Download PDF",row.view + "&download=1","download");
            download.download = row.filename;
            actions.append(download);
        }
        if (row.recipe) actions.append(link("View Recipe",recipeEditPageUrl(row.recipe),"recipes"));
        if (row.site) actions.append(link("View Original Source",row.recipe,"external-link"));
        actions.append(button("PDF Details", () => details(row),"document"),
            button("Manage Sharing", () => manage(row),"link"));
        if (!row.public_url && row.can_publish) {
            actions.append(button("Create Public Link", () => publish(row),"cloud-upload"));
        }
        if (active(row)) actions.append(button("Revoke Share Link", () => revoke(row),"lock","rp-danger"));
        body.append(actions);
    }

    function details(row) {
        show("PDF Details",row);
        body.append(badge(row), facts({
            "Original filename":row.filename, "Size":size(row.size),
            "Last modified":row.storage !== "cloud" && stamp(row.modified), "Uploaded":stamp(row.uploaded),
            "Source":row.site, "Storage":row.storage === "cloud" ? "Cloudflare R2" :
                row.public_url ? "Server and Cloudflare R2" : "Server",
            "Link created":stamp(row.link?.created_at), "Link expires":stamp(row.link?.expires_at)
        }));
        footer();
    }

    async function copy(row, url = active(row)?.share_url || row.public_url) {
        if (!url) return manage(row);
        try {
            await navigator.clipboard.writeText(url);
            if (dialog.open) dialog.close();
            notify("PDF link copied.");
        } catch {
            show("Copy link",row);
            const input = node("input");
            input.readOnly = true;
            input.value = url;
            input.setAttribute("aria-label","Share link");
            body.append(node("p","Select and copy the link below."),input);
            footer();
            input.select();
        }
    }

    function linkField(row, label, url) {
        const group = node("div","","rp-link");
        const input = node("input");
        input.readOnly = true;
        input.value = url;
        input.setAttribute("aria-label",label);
        group.append(input,button("Copy", () => copy(row,url)));
        body.append(node("strong",label),group);
    }

    function manage(row) {
        show("Manage Sharing", row);
        const token = active(row);
        body.append(badge(row));
        if (token) {
            linkField(row,"AI Pantry link",token.share_url);
            body.append(facts({"Created":stamp(token.created_at),"Expires":stamp(token.expires_at),
                "Download option":token.allow_download ? "Enabled" : "Disabled"}));
        }
        if (row.public_url) {
            linkField(row,"Public Cloudflare link",row.public_url);
            body.append(node("p","Anyone with this URL can access the public copy. AI Pantry expiration and revocation only apply to the app link."));
        }
        if (token || row.public_url) {
            if (token) body.append(button("Revoke Share Link", () => revoke(row),"lock","rp-danger"));
            footer();
            return;
        }
        const days = node("select");
        for (const n of [1,7,30]) days.add(new Option(n + (n === 1 ? " day" : " days"),n));
        days.value = "30";
        const expiration = node("label","Link expiration");
        expiration.append(days);
        const allow = node("input");
        allow.type = "checkbox";
        allow.checked = true;
        const downloads = node("label","","rp-check");
        downloads.append(allow,"Enable download link");
        body.append(node("p","Anyone with this link can view the PDF until it expires or you revoke it."),
            expiration,downloads,node("p","People who can view a PDF may still save a copy from their browser."));
        footer(button("Create Share Link", () => post(row,"share",{expires_days:Number(days.value),
            allow_download:allow.checked},"Creating link…"),"link","rp-primary"));
    }

    function publish(row) {
        show("Create public link?",row);
        body.append(node("p","This uploads the PDF to Cloudflare R2. Anyone with the public URL can open it. The public URL has no automatic expiration and cannot be revoked here."));
        footer(button("Upload and publish", () => post(row,"cloudflare_upload",{},"Uploading PDF…"),"cloud-upload","rp-primary"));
    }

    function revoke(row) {
        show("Revoke share link?",row);
        body.append(node("p","The AI Pantry link will stop working for everyone who received it."));
        if (row.public_url) body.append(node("strong","The public Cloudflare URL will remain accessible."));
        footer(button("Revoke Share Link", () => post(row,"share/revoke",{token:row.link.token},"Revoking link…"),"lock","rp-danger"));
    }

    async function post(row, action, fields, progress) {
        if (busy) return;
        busy = true;
        body.inert = true;
        find("[data-close]").disabled = true;
        error.hidden = true;
        const pending = node("p",progress);
        pending.setAttribute("role","status");
        body.after(pending);
        try {
            const response = await fetch("/pdfs/" + action, {
                method:"POST", headers:{...headers,"Content-Type":"application/json"},
                body:JSON.stringify({pdf_filename:row.filename,storage:row.storage,...fields}),
            });
            const data = await response.json();
            if (!response.ok || !data.ok) throw new Error(data.error || "Could not update sharing.");
            if (action === "share") {
                row.link = data;
                row.expired = false;
                manage(row);
            } else if (action === "cloudflare_upload") {
                row.public_url = data.pdf_public_url;
                row.uploaded = data.uploaded_at;
                manage(row);
            } else {
                row.link = null;
                row.expired = false;
                dialog.close();
                notify(row.public_url ? "App link revoked. The public URL still works." : "Share link revoked.");
            }
            render();
        } catch (err) {
            error.hidden = false;
            error.textContent = err instanceof SyntaxError ? "Check your connection and reopen Recipe PDFs to verify the change." : err.message;
        } finally {
            pending.remove();
            body.inert = false;
            busy = false;
            find("[data-close]").disabled = false;
            if (dialog.open) find("[data-close]").focus();
        }
    }

    async function load() {
        const current = ++requestId;
        results.setAttribute("aria-busy","true");
        results.replaceChildren(node("p","Loading recipe PDFs…","rp-empty"));
        for (const group of root.querySelectorAll(".rp-tools,#rpFilters,.rp-choices")) group.inert = true;
        try {
            const response = await fetch(root.dataset.url, {headers,cache:"no-store"});
            if (!response.ok || response.redirected) throw new Error();
            const data = await response.json();
            if (current !== requestId) return;
            rows = data.pdfs.map(prepare);
            const selected = site.value;
            site.options.length = 1;
            for (const name of [...new Set(rows.map(row => row.site).filter(Boolean))].sort(collator.compare)) {
                site.add(new Option(name,name));
            }
            site.value = selected;
            if (site.selectedIndex < 0) site.selectedIndex = 0;
            render();
            for (const group of root.querySelectorAll(".rp-tools,#rpFilters,.rp-choices")) group.inert = false;
            if (!page.hidden) scroller.scrollTop = pdfScroll;
        } catch {
            if (current === requestId) empty("Couldn’t load recipe PDFs.","Try again",load);
        } finally {
            if (current === requestId) results.removeAttribute("aria-busy");
        }
    }

    async function open() {
        if (page.classList.contains("rp-mode") && !root.hidden && results.getAttribute("aria-busy")) return;
        if (root.hidden) lastScroll = scroller.scrollTop;
        page.classList.add("rp-mode");
        root.hidden = false;
        find("#rpTitle").focus({preventScroll:true});
        clearTimeout(expiryTimer);
        await load();
    }

    async function leave() {
        ++requestId;
        clearTimeout(expiryTimer);
        pdfScroll = scroller.scrollTop;
        root.hidden = true;
        page.classList.remove("rp-mode");
        if (dialog.open) dialog.close();
        if (window.mobileRecipeBrowser?.active()) await window.mobileRecipeBrowser.open();
        if (!page.hidden && root.hidden) {
            scroller.scrollTop = lastScroll;
            const trigger = [...page.querySelectorAll("[data-open-pdfs]")].find(el => el.getClientRects().length);
            trigger?.focus({preventScroll:true});
        }
    }

    async function back(key) {
        appShellUpdateHash("recipesPage");
        await leave();
        const keyName = window.mobileRecipeBrowser?.active() ? "data-mr-tab" : "data-recipe-tab";
        const tab = page.querySelector("[" + keyName + '="' + key + '"]');
        if (tab && tab.getAttribute("aria-pressed") !== "true") {
            tab.click();
            scroller.scrollTop = 0;
        }
        tab?.focus({preventScroll:true});
    }

    for (const field of [search,order,...filterFields]) field.oninput = render;
    for (const tab of root.querySelectorAll("[data-state]")) {
        tab.onclick = () => { state = tab.dataset.state; render(); };
    }
    for (const tab of root.querySelectorAll("[data-back]")) tab.onclick = () => back(tab.dataset.back);
    find("[data-current]").onclick = () => search.focus();
    find("[data-clear]").onclick = clear;
    find("[data-filters]").onclick = event => {
        const group = find("#rpFilters");
        group.hidden = !group.hidden;
        event.currentTarget.setAttribute("aria-expanded",String(!group.hidden));
    };
    find("[data-close]").onclick = () => dialog.close();
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    dialog.onclose = () => {
        if (!root.hidden && !page.hidden) (focusRow?.trigger?.isConnected ? focusRow.trigger : search).focus({preventScroll:true});
    };
    window.recipePdfs = {open,leave};
})();
