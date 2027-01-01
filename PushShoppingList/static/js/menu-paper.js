// Shared by the studio canvas and the isolated Chrome PDF print document.
window.MenuPaper = (() => {
    const palettes = {
        forest: ["#06261a", "#fff3d8", "#efcb78"],
        parchment: ["#faf1de", "#302720", "#80512d"],
        midnight: ["#0c2039", "#f9f3e5", "#efc683"],
        wine: ["#4e1725", "#fff2df", "#f3c485"]
    };
    function node(type, cls, text) {
        const el = document.createElement(type);
        el.className = cls;
        if (text) el.textContent = text;
        return el;
    }
    function colors(doc) {
        const defaults = palettes[doc.theme] || palettes.forest;
        return ["paper", "ink", "accent"].map((key,i) => doc[key] || defaults[i]);
    }
    function style(el, doc) {
        colors(doc).forEach((color,i) => el.style.setProperty(["--paper","--ink","--gold"][i],color));
        el.dataset.theme = doc.theme;
        el.dataset.font = doc.font;
    }
    function sheet(doc, sprig) {
        const el = node("article","mp-sheet");
        style(el,doc);
        el.classList.toggle("mp-compact",doc.compact);
        el.classList.toggle("mp-double",doc.columns === 2);
        const header = node("div","mp-head");
        if (doc.ornament) {
            const img = node(doc.accent ? "div" : "img","mp-ornament");
            if (doc.accent) img.style.maskImage = 'url("' + sprig + '")';
            else {
                img.src = sprig;
                img.alt = "";
            }
            header.append(img);
        }
        const name = node("div","mp-name",doc.restaurant);
        name.style.fontSize = Math.max(28,Math.min(doc.compact ? 48 : 70, 1370 / Math.max(1,doc.restaurant.length)))+"px";
        header.append(name);
        if (doc.title) header.append(node("div","mp-title",doc.title));
        el.append(header,node("div","mp-columns"));
        return el;
    }
    function dish(doc,row,i,interactive) {
        const item = node(interactive ? "button" : "div","mp-dish");
        item.dataset.index = i;
        if (interactive) item.type = "button";
        const heading = node("span","mp-heading");
        heading.append(node("span","mp-dish-name",row.name));
        if (doc.prices && row.price) {
            const price = node("span","mp-price",row.price);
            if (row.origin === "estimate") {
                price.append(node("sup","mp-star","*"));
                price.title = "Estimated price";
            }
            heading.append(price);
        }
        item.append(heading);
        if (doc.descriptions && row.description) item.append(node("span","mp-desc",row.description));
        return item;
    }
    // Measure at print scale. Never separate a heading from its first dish.
    function render(root,doc,sprig,interactive=false) {
        root.replaceChildren();
        let page, col, previous;
        const pages = [];
        function nextColumn() {
            if (!page || page.lastChild.childElementCount >= doc.columns) {
                page = sheet(doc,sprig);
                root.append(page);
                pages.push(page);
            }
            col = node("div","mp-column");
            page.lastChild.append(col);
            previous = null;
        }
        nextColumn();
        for (const [i,row] of doc.dishes.entries()) {
            const item = dish(doc,row,i,interactive);
            const label = node("div","mp-section");
            label.append(node("span","",row.section));
            const hadRows = col.childElementCount > 0;
            if (row.section !== previous) col.append(label);
            col.append(item);
            if (col.scrollHeight > col.clientHeight + 1 && hadRows) {
                item.remove();
                label.remove();
                nextColumn();
                col.append(label,item);
            }
            if (col.scrollHeight > col.clientHeight + 1) {
                // Exceptionally long names, price variants or transcriptions.
                item.classList.add("mp-small");
            }
            previous = row.section;
        }
        // A final half sheet reads as an intentional centered list.
        if (doc.columns === 2 && page.lastChild.childElementCount === 1) {
            page.lastChild.classList.add("mp-single-end");
        }
        pages.forEach((el,i) => {
            const number = pages.length > 1 ? (i+1)+" / "+pages.length : "";
            const footer = node("div","mp-foot");
            if (el.querySelector(".mp-star")) footer.append(node("span","","* Estimated price"));
            footer.append(node("span","",number));
            el.append(footer);
        });
        return pages;
    }
    return {render, style, colors};
})();
