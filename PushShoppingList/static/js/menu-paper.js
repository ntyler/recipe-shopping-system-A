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
    function dimensions(doc) {
        return [doc.width || 8.5, doc.height || 11].map(inches => Math.floor(inches*96));
    }
    function family(name, fallback) {
        const substitute = {"sans-serif":"Verdana,Arial",serif:"Georgia",monospace:"Consolas",cursive:"cursive"};
        return JSON.stringify(name || "Arial") + "," + (substitute[fallback] || "Arial") + "," + (fallback || "sans-serif");
    }
    function artwork(src, cls) {
        const img = node("img",cls);
        img.alt = "";
        img.src = src;
        return img;
    }
    function brandedHeader(el,doc,first,height) {
        const b=doc.brand;
        for (const key of ["border","section","price","bold","separators","uppercase"]) el.dataset[key]=b[key];
        if (doc.font==="source") {
            el.style.setProperty("--face",family(b.heading,b.fallback));
            el.style.setProperty("--body",family(b.body,b.fallback));
        }
        el.style.setProperty("--item",b.size+"px");
        el.style.setProperty("--desc",Math.max(12,b.size-1)+"px");
        el.style.setProperty("--section",b.sectionSize+"px");
        el.style.setProperty("--gap",Math.round(b.gap*(doc.compact ? .58 : 1))+"px");
        const hero=first && b.showBanner && b.banner;
        if (hero) {
            const strip=node("div","mp-banner");
            strip.style.height=Math.min(180,height*.12)+"px";
            strip.append(artwork(b.banner,""));
            if (b.bannerText && doc.title) strip.append(node("span","",doc.title));
            el.append(strip);
        }
        const head=node("div","mp-identity");
        const wordmark=node("div","mp-wordmark");
        wordmark.style.textAlign=b.alignment;
        const name=node("div","mp-name",doc.restaurant);
        name.style.fontSize=Math.min(first ? 42 : 24,Math.max(19,900/doc.restaurant.length))+"px";
        wordmark.append(name);
        if (doc.title && !(hero && b.bannerText)) wordmark.append(node("div","mp-service",doc.title));
        const mark=first && b.showLogo && b.logo;
        if (mark) {
            const logo=artwork(b.logo,"mp-logo");
            logo.style.height=Math.min(height*.144,180)+"px";
            head.append(logo);
            if (b.alignment!=="right") logo.style.order=1;
        }
        head.append(wordmark);
        el.append(head);
    }
    function sheet(doc, sprig, first, count) {
        const [w,h]=dimensions(doc);
        // Reflow first. Only scale down when a small sheet cannot fit a legible column and header.
        const factor=Math.min(1,w/535,h/720);
        const page=node("div","mp-page");
        page.style.width=w+"px";
        page.style.height=h+"px";
        const el = node("article","mp-sheet");
        page.append(el);
        el.style.width=w/factor+"px";
        el.style.height=h/factor+"px";
        el.style.transform="scale("+factor+")";
        style(el,doc);
        el.classList.toggle("mp-compact",doc.compact);
        el.classList.toggle("mp-double",count > 1);
        el.classList.toggle("mp-triple",count === 3);
        if (doc.theme==="source" && doc.brand?.body) {
            brandedHeader(el,doc,first,h/factor);
            el.append(node("div","mp-columns"));
            return page;
        }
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
        return page;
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
        const [width]=dimensions(doc);
        const count=Math.min(doc.columns || 1, Math.max(1,Math.floor((width-65)/250)));
        const across=doc.theme==="source" && doc.brand?.flow==="rows";
        let area, col, previous;
        const pages = [];
        function nextColumn() {
            if (!area || across || area.childElementCount >= count) {
                const page = sheet(doc,sprig,!pages.length,count);
                root.append(page);
                pages.push(page);
                area=page.firstChild.lastChild;
                if (across) area.classList.add("mp-across");
                const head=area.previousSibling;
                if (area.clientHeight < 300) {
                    head.style.zoom=Math.max(.3,1-(300-area.clientHeight)/head.offsetHeight);
                }
            }
            col = node("div","mp-column");
            area.append(col);
            previous = null;
        }
        nextColumn();
        for (let i=0;i<doc.dishes.length;) {
            const row=doc.dishes[i];
            let item;
            if (across) {
                item=node("div","mp-grid");
                item.style.gridTemplateColumns="repeat("+count+",minmax(0,1fr))";
                while (item.childElementCount<count && doc.dishes[i]?.section===row.section) {
                    item.append(dish(doc,doc.dishes[i],i,interactive));
                    i++;
                }
            } else {
                item=dish(doc,row,i,interactive);
                i++;
            }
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
                if (col.scrollHeight>col.clientHeight+1) {
                    col.style.zoom=(col.clientHeight-3)/col.scrollHeight;
                }
            }
            previous = row.section;
        }
        // A final half sheet reads as an intentional centered list.
        if (doc.theme!=="source" && count===2 && area.childElementCount===1) {
            area.classList.add("mp-single-end");
        }
        pages.forEach((el,i) => {
            const number = pages.length > 1 ? (i+1)+" / "+pages.length : "";
            const footer = node("div","mp-foot");
            if (el.querySelector(".mp-star")) footer.append(node("span","","* Estimated price"));
            footer.append(node("span","",number));
            el.firstChild.append(footer);
        });
        return pages;
    }
    return {render, style, colors, dimensions};
})();
