// Shared, local-only index for the saved collection. Ignore generic request words
// only when another searchable term remains.
function recipeSearchText(value) {
    return String(value || "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function recipeSearchIndex(row) {
    return recipeSearchText([row.name, row.book, row.category, row.cuisine, row.profiles,
        row.search_terms].filter(Boolean).join(" "));
}

function recipeSearchMatches(index, query) {
    const tokens = recipeSearchText(query).split(" ");
    const meaningful = tokens.filter(word => !/^(a|the|with|and|of|for|food|recipes?|dishes?|cuisine|show|me|find|some|explore)$/.test(word));
    let words;
    return (meaningful.length ? meaningful : tokens).every(term => {
        if (index.includes(term)) return true;
        if (term.length < 5) return false;
        words ||= index.split(" ");
        return words.some(word => {
            if (Math.abs(word.length - term.length) > 1) return false;
            let i = 0;
            while (i < term.length && word[i] === term[i]) i++;
            if (word.length !== term.length)
                return word.slice(i + (word.length > term.length)) === term.slice(i + (term.length > word.length));
            return word.slice(i + 1) === term.slice(i + 1) ||
                (word[i] === term[i + 1] && word[i + 1] === term[i] && word.slice(i + 2) === term.slice(i + 2));
        });
    });
}

async function savedRecipeCards() {
    const response = await fetch("/sections/current-recipes?view=cards", {headers: {"X-Requested-With": "fetch"}});
    if (!response.ok || response.redirected) throw new Error("Couldn’t load saved recipes.");
    return (await response.json()).cards;
}

// Reuse the desktop card markup. Fetch the complete index only when the
// filter is opened, leaving Home's initial eight-recipe payload unchanged.
async function loadDesktopRecipeSearch() {
    const panel = document.getElementById("recipeBrowseFilters");
    if (!panel || panel.dataset.loading) return;
    const status = panel.querySelector("[data-recipe-browse-status]");
    panel.dataset.loading = "true";
    status.textContent = "Loading collection…";
    try {
        const rows = await savedRecipeCards();
        const cards = new Map(recipeBrowseCards().map(card => [card.dataset.recipeUrl, card]));
        const grid = document.querySelector("#recipesPage .app-recipes-grid");
        const urls = new Set(rows.map(row => row.url));
        for (const [url, card] of cards) if (!urls.has(url)) card.remove();
        for (const [index, row] of rows.entries()) {
            let card = cards.get(row.url);
            if (!card) {
                card = document.createElement("article");
                card.className = "app-recipe-card" + (row.image ? " app-recipe-card-with-image" : "");
                card.dataset.recipePreviewCard = "";
                card.dataset.recipeUrl = row.url;
                card.dataset.recipeName = row.name;
                const media = document.createElement("div");
                media.className = "app-recipe-card-media";
                if (row.image) {
                    const image = new Image();
                    image.alt = "";
                    image.loading = "lazy";
                    image.src = row.image;
                    media.append(image);
                } else {
                    media.innerHTML = '<span class="app-recipe-card-fallback">' + recipePreviewIcon("image") + '</span>';
                }
                const favorite = document.querySelector("#mobileRecipes [data-mr-card]").content.querySelector(".mr-heart").cloneNode(true);
                favorite.className = "app-recipe-favorite";
                favorite.dataset.recipeUrl = row.url;
                favorite.dataset.recipeName = row.name;
                favorite.setAttribute("aria-pressed", String(row.favorite));
                favorite.setAttribute("aria-label", "Toggle favorite for " + row.name);
                favorite.onclick = event => toggleRecipeFavorite(favorite, event);
                media.append(favorite);
                const content = document.createElement("div");
                content.className = "app-recipe-card-body";
                const h3 = document.createElement("h3");
                const title = document.createElement("a");
                title.href = recipeEditPageUrl(row.url);
                title.dataset.recipeUrl = row.url;
                title.textContent = row.name;
                title.onclick = event => openRecipeEditPageFromMenu(title, event);
                h3.append(title);
                const info = document.createElement("div");
                info.className = "app-recipe-card-metadata";
                info.textContent = [row.rating ? row.rating + " ★" : "", row.time, row.energy, row.book, row.category].filter(Boolean).join(" · ");
                content.append(h3, info);
                card.append(media, content);
                grid.append(card);
            }
            card.dataset.searchIndex = recipeSearchIndex(row);
            card.dataset.recipeOriginalIndex = index + 1;
            card.dataset.recipeCookbook ||= row.book || "Unclassified";
        }
        if (rows.length) grid.querySelector(".app-recipes-empty-card")?.remove();
        const footer = grid.nextElementSibling?.querySelector("span");
        if (footer) footer.textContent = rows.length + " recipes in collection";
        applyRecipeBrowseFilters();
    } catch {
        status.textContent = "Couldn’t load the full collection. Reopen filters to retry.";
    } finally {
        delete panel.dataset.loading;
    }
}

const desktopRecipeSearch = document.querySelector("[data-recipe-browse-search]");
let desktopSearchTimer;
desktopRecipeSearch?.addEventListener("input", () => {
    clearTimeout(desktopSearchTimer);
    desktopSearchTimer = setTimeout(applyRecipeBrowseFilters, 180);
});
document.querySelectorAll("[data-local-recipes]").forEach(button => {
    button.onclick = () => button.closest("form, #recipeBrowseFilters").querySelector("input[type=search]").focus();
});

function openRecipeDiscovery(query = "") {
    document.getElementById("recipeDiscovery")?.dispatchEvent(new CustomEvent("discover", {detail: query}));
}

function initRecipeDiscovery(dialog) {
    if (!dialog) return;
    document.querySelectorAll("[data-global-search-form]").forEach(el => el.dataset.discoverRecipes = "1");
    const get = selector => dialog.querySelector(selector);
    const button = action => get('[data-rd="' + action + '"]');
    const scroller = get(".rd-scroll");
    const form = get("#rdForm");
    const fields = form.elements;
    const results = get("#rdResults");
    const preview = get("#rdPreview");
    const grid = get(".rd-grid");
    const conflicts = get("[data-conflicts]");
    const flagged = get("[data-conflicts] .rd-grid");
    const status = get("[role=status]");
    const book = get("[data-book] select");
    const bookName = get("[data-book] input");
    const endpoint = "/api/recipe-discovery";
    let view = "form", settings = {books: []}, lastSearch, detail, currentRequest;
    let pages = [], scroll = 0, lastFocus, localSheet;
    const esc = recipePreviewEscapeHtml;

    async function api(path = "", body) {
        const response = await fetch(endpoint + path, {
            method: body ? "POST" : "GET",
            headers: {"Content-Type": "application/json", "X-Requested-With": "fetch"},
            body: body ? JSON.stringify(body) : undefined,
        });
        const data = await response.json().catch(() => null);
        if (data?.error) throw new Error(data.error);
        if (!response.ok || !data) throw new Error("Discovery unavailable. Please try again.");
        return data;
    }

    function controls() {
        const busy = !!currentRequest;
        scroller.inert = busy;
        button("cancel").hidden = !currentRequest?.ai;
        button("back").hidden = busy || view === "form";
        button("close").disabled = busy && !currentRequest.ai;
        for (const name of ["reset", "submit"]) button(name).hidden = busy || view !== "form";
        for (const name of ["plan", "save"]) button(name).hidden = busy || view !== "preview";
        get("footer").hidden = view === "results" && !busy && !status.textContent;
    }

    function show(next, y = 0) {
        view = next;
        form.hidden = next !== "form";
        results.hidden = next !== "results";
        preview.hidden = next !== "preview";
        status.textContent = "";
        button("retry").hidden = true;
        dialog.dataset.view = view;
        get("h2").textContent = {form: "Discover recipes", results: "Recipe ideas", preview: "Recipe preview"}[view];
        scroller.scrollTop = y;
        controls();
        get("h2").focus({preventScroll: true});
    }

    function cancelJob(id) {
        if (!id) return;
        fetch("/api/jobs/" + encodeURIComponent(id) + "/cancel", {
            method: "POST", headers: {"X-Requested-With": "fetch", "Content-Type": "application/json"}, body: "{}"
        }).catch(() => {});
    }

    function cancel() {
        if (!currentRequest?.ai) return;
        cancelJob(currentRequest.id);
        currentRequest = null;
        status.textContent = "Stopped. AI usage may still apply.";
        controls();
    }

    async function run(label, task, ai = false) {
        if (currentRequest) return;
        const request = currentRequest = {ai};
        status.textContent = label;
        button("retry").hidden = true;
        controls();
        try {
            await task(request);
            if (status.textContent === label) status.textContent = "";
        } catch (error) {
            if (request !== currentRequest) return;
            status.textContent = error.message || "Connection unavailable.";
            button("retry").hidden = false;
            button("retry").onclick = () => run(label, task, ai);
        } finally {
            if (currentRequest === request) {
                currentRequest = null;
                controls();
            }
        }
    }

    function generate(payload, label, done) {
        return run(label, async request => {
            let data = await api("", {...payload, consent: true});
            request.id = data.job;
            if (request !== currentRequest) return cancelJob(data.job);
            if (data.local) data = await api("/" + data.job, {action: "run"});
            while (["queued", "running"].includes(data.status)) {
                await new Promise(resolve => setTimeout(resolve, 1100));
                if (request !== currentRequest) return;
                data = await api("/" + data.job);
            }
            if (request !== currentRequest) return;
            if (data.status !== "completed") throw new Error("Discovery stopped. Please retry.");
            done(data);
        }, true);
    }

    function searchData() {
        const data = {query: fields.query.value.trim()};
        for (const el of fields) {
            if (!el.name) continue;
            if (el.type === "checkbox") data[el.name] = el.checked;
            else if (el.value.trim()) data[el.name] = el.type === "number" ? Number(el.value) : el.value.trim();
        }
        return data;
    }

    function search(payload, more = false) {
        if (!payload.query) return fields.query.focus();
        const request = more ? {...payload, more: pages.at(-1).job} : payload;
        generate(request, "Finding recipe ideas…", data => {
            if (!more) {
                pages = [];
                grid.replaceChildren();
                flagged.replaceChildren();
                conflicts.open = false;
                get("[data-saved]").replaceChildren();
                lastSearch = payload;
                show("results");
                if (!payload.exclude_saved) showSaved(payload);
            }
            addResults(data);
        });
    }

    async function showSaved(payload, selectedUrl) {
        const rows = await savedRecipeCards().catch(() => []);
        if (lastSearch !== payload) return;
        const selected = rows.find(row => row.url === selectedUrl);
        if (selected) addSaved(selected.name, selected.url);
        if (payload.exclude_saved) return;
        for (const row of rows.filter(r => recipeSearchMatches(recipeSearchIndex(r), payload.query)).slice(0, 3)) {
            addSaved(row.name, row.url);
        }
    }

    function addSaved(name, url) {
        if ([...get("[data-saved]").children].some(link => link.dataset.url === url)) return;
        const item = document.createElement("div");
        item.dataset.url = url;
        const link = document.createElement("button");
        link.textContent = "Saved Recipe · " + name;
        link.onclick = () => openSaved(url);
        item.append(link);
        if (recipePreviewWebUrl(url)) {
            const source = document.createElement("a");
            source.href = url;
            source.target = "_blank";
            source.rel = "noopener noreferrer";
            source.textContent = "View source ↗";
            item.append(source);
        }
        get("[data-saved]").append(item);
    }

    function badges(item) {
        const warning = [
            item.conflicts.length && "Conflicts with “" + item.conflicts.join("”, “") + "”",
            item.review.length && "Check " + item.review.join(", ")
        ].filter(Boolean).join(". ");
        const state = item.conflicts.length ? "Potential conflict" : item.review.length ? "Needs review" :
            item.checked ? "No conflicts found" : "No active rules";
        return '<div class="rd-tags"><span>' + (item.restaurant_inspired ? "Restaurant Inspired · AI Generated" : "AI Generated") +
            '</span><span>' + item.matched + ' in pantry · ' + item.missing.length + ' missing</span>' +
            '<span class="' + (warning ? 'rd-warning' : '') + '">' + state + '</span></div>' +
            (warning ? '<p class="rd-warning">' + esc(warning) + '</p>' : '');
    }

    function addResults(data) {
        pages.push(data);
        get("[data-query]").textContent = [lastSearch.query, lastSearch.refinement].filter(Boolean).join(" · ");
        get("[data-guidance]").textContent = "Checked for " + data.scope + ". " +
            (lastSearch.rules ? "Closer dietary matches first. " : "") +
            "Check ingredients and labels. Preview generates steps using AI.";
        const existing = new Set([...results.querySelectorAll("h4")].map(n => recipeSearchText(n.textContent)));
        for (const item of data.ideas) {
            if (item.saved_url) {
                addSaved(item.title, item.saved_url);
                continue;
            }
            if (existing.has(recipeSearchText(item.title))) continue;
            const article = document.createElement("article");
            article.className = "rd-card";
            const metrics = [item.prep_minutes != null && item.prep_minutes + " min prep",
                item.cook_minutes != null && item.cook_minutes + " min cook", item.servings && "Serves " + item.servings,
                item.estimated_kcal && "≈ " + item.estimated_kcal + " kcal/serving"].filter(Boolean);
            article.innerHTML = '<div class="rd-card-heading"><span aria-hidden="true">' + recipePreviewIcon("cook") +
                '</span><div><small>' + esc([item.cuisine, item.category].filter(Boolean).join(" · ")) +
                '</small><h4>' + esc(item.title) + '</h4></div></div>' +
                '<p>' + esc(item.description) + '</p><small>' + esc(metrics.join(" · ")) + '</small>' + badges(item) +
                (item.reason ? '<p><strong>Why this fits</strong> ' + esc(item.reason) + '</p>' : '') +
                '<div class="rd-actions"><button type="button">Find similar</button><button class="rd-primary" type="button">' +
                'Preview recipe</button></div>';
            article.querySelector("button").onclick = () => similar(item);
            article.querySelector(".rd-primary").onclick = event => {
                lastFocus = event.currentTarget;
                scroll = scroller.scrollTop;
                generate({action: "preview", job: data.job, index: item.index}, "Preparing your preview…", showDetail);
            };
            (lastSearch.rules && item.conflicts.length ? flagged : grid).append(article);
        }
        conflicts.hidden = !flagged.childElementCount;
        conflicts.querySelector("summary").textContent = "Review potential conflicts (" + flagged.childElementCount + ")";
        button("more").hidden = !data.has_batch;
        if (!grid.childElementCount && !flagged.childElementCount && !get("[data-saved]").childElementCount) {
            status.textContent = "No new matches. Edit your search or include saved recipes.";
        } else if (button("more").hidden) {
            status.textContent = "No more ideas. Try refining your search.";
        }
    }

    function similar(item) {
        fields.query.value = "Recipes similar to " + item.title;
        show("form");
        fields.query.focus();
    }

    function showDetail(data) {
        detail = data;
        const item = detail.ideas[0];
        get("[data-review]").innerHTML = badges(item) + '<p class="rd-notice">Checked for ' + esc(data.scope) +
            '. Review AI-generated quantities, steps and labels before cooking.</p>';
        const card = get(".recipe-preview-card");
        card.innerHTML = recipePreviewCardHtml({...item.preview, combined_ingredients: null});
        card.querySelectorAll("[data-preview-image], .recipe-preview-rating, .recipe-preview-assignment, .recipe-preview-equipment, " +
            "[data-preview-nutrition], [data-preview-notes], [data-preview-action], [data-preview-print-notes]").forEach(el => el.remove());
        const missing = get("[data-missing]");
        missing.replaceChildren();
        if (item.missing.length) {
            const list = document.createElement("p");
            list.textContent = "Missing from pantry · " + item.missing.join(", ");
            const add = document.createElement("button");
            add.textContent = "Add missing to shopping list";
            add.onclick = () => run("Adding missing ingredients…", async () => {
                const response = await api("/" + data.job, {action: "shopping"});
                add.disabled = true;
                status.textContent = response.added + " added to your list." + (response.needs_selection ? " Some items need a selection." : "");
            });
            missing.append(list, add);
        }
        book.replaceChildren(new Option("Unclassified", ""));
        for (const b of settings.books) book.add(new Option(b.name, b.id));
        book.add(new Option("+ Create new cookbook", "__new"));
        bookName.value = "";
        book.onchange();
        get("[data-book]").hidden = !!item.saved_url;
        button("save").textContent = item.saved_url ? "Open saved recipe" : "Save recipe";
        button("plan").textContent = item.saved_url ? "Add to meal plan" : "Save & plan";
        show("preview");
    }

    function openSaved(url, plan = false) {
        const state = {owner: dialog.dataset.owner, jobs: pages.map(p => p.job), search: lastSearch, selectedUrl: url,
            scroll: view === "preview" ? scroll : scroller.scrollTop};
        history.replaceState({...history.state, discovery: state}, "");
        location.assign(recipeEditPageUrl(url) + (plan ? "&plan_discovery=1" : "") + "#recipe-preview");
    }

    function save(plan) {
        const item = detail.ideas[0];
        if (item.saved_url) return openSaved(item.saved_url, plan);
        const creating = book.value === "__new";
        if (creating && !bookName.value.trim()) {
            status.textContent = "Enter a cookbook name.";
            bookName.focus();
            return;
        }
        run("Saving recipe…", async () => {
            const response = await api("/" + detail.job, {
                action: "save", book: creating ? "" : book.value, new_book: creating ? bookName.value.trim() : ""
            });
            window.mobileRecipeBrowser?.invalidate();
            openSaved(response.url, plan);
        });
    }

    function updateScope() {
        get("[data-scope]").textContent = "Shopping for " + (fields.household.checked ? "Entire Household" : settings?.scope || "…");
    }

    async function loadSettings() {
        try {
            settings = await api();
        } catch (error) {
            settings = {books: [], scope: error.message};
        }
        updateScope();
    }

    // On phones the keyboard can shrink the visual viewport without changing 100dvh.
    function fitViewport() {
        const viewport = window.visualViewport;
        if (!dialog.open || !viewport) return;
        dialog.style.setProperty("--rd-height", viewport.height + "px");
        dialog.style.setProperty("--rd-bottom", Math.max(0, innerHeight - viewport.height - viewport.offsetTop) + "px");
    }
    dialog.addEventListener("discover", event => {
        if (dialog.open) return;
        localSheet = null;
        dialog.showModal();
        fitViewport();
        if (event.detail || !lastSearch) {
            fields.query.value = event.detail || "";
            show("form");
        } else {
            show("results", scroll);
        }
        loadSettings();
    });
    document.querySelectorAll("[data-discover]").forEach(trigger => {
        trigger.onclick = () => {
            const input = trigger.closest("dialog, #recipeBrowseFilters")?.querySelector("input[type=search]");
            trigger.closest("dialog")?.close();
            openRecipeDiscovery(input?.value || "");
            localSheet = trigger.closest("dialog");
        };
    });
    fields.household.onchange = updateScope;
    book.onchange = () => { bookName.parentElement.hidden = book.value !== "__new"; };
    form.onsubmit = event => { event.preventDefault(); search(searchData()); };
    form.addEventListener("invalid", event => {
        if (event.target.closest(".rd-more")) get(".rd-more").open = true;
    }, true);
    get("#rdRefine").onsubmit = event => {
        event.preventDefault();
        const refinement = event.target.elements.refinement;
        search({...lastSearch, refinement: [lastSearch.refinement, refinement.value.trim()].filter(Boolean).join(". ").slice(-160)});
        refinement.value = "";
    };
    form.querySelectorAll("[data-idea]").forEach((chip, i) => {
        chip.onclick = () => {
            fields.query.value = chip.dataset.idea;
            if (i === 1) fields.pantry.checked = true;
            if (i === 2) fields.minutes.value = 30;
            if (i === 3) {
                fields.favorites.checked = true;
                get(".rd-more").open = true;
            }
        };
    });
    button("local").onclick = async () => {
        dialog.close();
        if (!desktopRecipeSearch) return location.assign("/#recipesPage");
        if (document.getElementById("recipesPage").hidden) await openAppPage("recipesPage");
        if (localSheet && matchMedia("(max-width: 1099px)").matches) return localSheet.showModal();
        if (matchMedia("(max-width: 1099px)").matches)
            return document.querySelector('#mobileRecipes [data-mr-panel="filters"]').click();
        if (document.getElementById("recipeBrowseFilters").hidden)
            document.querySelector('[aria-controls="recipeBrowseFilters"]').click();
        desktopRecipeSearch.focus();
    };
    button("edit").onclick = () => show("form");
    button("focus").onclick = () => fields.query.focus();
    button("reset").onclick = () => { form.reset(); updateScope(); };
    button("more").onclick = () => search(lastSearch, true);
    button("similar").onclick = () => similar(detail.ideas[0]);
    button("regenerate").onclick = () => generate({action: "regenerate", job: detail.job, index: 0}, "Writing new steps…", showDetail);
    button("save").onclick = () => save(false);
    button("plan").onclick = () => save(true);
    button("back").onclick = () => {
        if (view === "results") return show("form");
        show("results", scroll);
        lastFocus?.focus({preventScroll: true});
    };
    button("close").onclick = () => dialog.close();
    button("cancel").onclick = cancel;
    dialog.oncancel = event => {
        if (currentRequest || view === "preview") {
            event.preventDefault();
            if (currentRequest) cancel();
            else button("back").click();
        }
    };
    dialog.onclose = () => {
        cancel();
        if (view === "results") scroll = scroller.scrollTop;
    };
    window.visualViewport?.addEventListener("resize", fitViewport);
    window.visualViewport?.addEventListener("scroll", fitViewport);

    window.addEventListener("pageshow", event => {
        const {discovery: state, ...other} = history.state || {};
        if (!state || state.owner !== dialog.dataset.owner) return;
        history.replaceState(other, "");
        if (!event.persisted && performance.getEntriesByType("navigation")[0]?.type !== "back_forward") return;
        if (!dialog.open) dialog.showModal();
        fitViewport();
        lastSearch = state.search;
        for (const [name, value] of Object.entries(lastSearch)) {
            const el = fields[name];
            if (el) el.type === "checkbox" ? el.checked = value : el.value = value;
        }
        show("results");
        run("Restoring your results…", async () => {
            settings = await api();
            updateScope();
            const restored = await Promise.all(state.jobs.map(id => api("/" + id)));
            pages = [];
            grid.replaceChildren();
            flagged.replaceChildren();
            get("[data-saved]").replaceChildren();
            await showSaved(lastSearch, state.selectedUrl);
            restored.forEach(addResults);
            show("results", state.scroll);
        });
    });
}
initRecipeDiscovery(document.getElementById("recipeDiscovery"));
