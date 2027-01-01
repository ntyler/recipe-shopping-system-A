// Shared by the Studio canvas, PDF print document and standalone HTML menu.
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
    function contact(parent,doc) {
        if (doc.cuisine) parent.append(node("div","mp-cuisine",doc.cuisine));
        if (doc.address) parent.append(node("div","mp-contact",doc.address));
        if (doc.phone) parent.append(node("div","mp-contact",doc.phone));
    }
    function brandedHeader(el,doc,first,width,height) {
        const b=doc.brand;
        for (const key of ["border","section","price","bold","separators","uppercase"]) el.dataset[key]=b[key];
        if (doc.font==="source") {
            el.style.setProperty("--face",family(b.heading,b.fallback));
            el.style.setProperty("--body",family(b.body,b.fallback));
        }
        el.style.setProperty("--item",b.size+"px");
        // Keep small source text at the original size in the standard layout.
        const detailSize=doc.compact || b.size>14 ? b.size-1 : b.size;
        el.style.setProperty("--desc",Math.max(12,detailSize)+"px");
        el.style.setProperty("--section",b.sectionSize+"px");
        el.style.setProperty("--gap",Math.round(b.gap*(doc.compact ? .58 : 1))+"px");
        if (!first) {
            const running=node("div","mp-running");
            running.append(node("span","",doc.restaurant),node("span","",doc.title));
            el.append(running);
            return;
        }
        const hero=b.showBanner && b.banner;
        if (hero) {
            const strip=node("div","mp-banner");
            // A shallow masthead follows the paper width. Let long titles wrap.
            strip.style.minHeight=Math.max(64,Math.min(144,width*.08,height*.12))+"px";
            strip.append(artwork(b.banner,""));
            if (b.bannerText && doc.title) strip.append(node("span","",doc.title));
            el.append(strip);
        }
        const head=node("div","mp-identity");
        const wordmark=node("div","mp-wordmark");
        const local=doc.cuisine || doc.phone || doc.address;
        wordmark.style.textAlign=local && b.alignment==="center" ? "left" : b.alignment;
        const name=node("div","mp-name",doc.restaurant);
        name.style.fontSize=Math.min(local ? 32 : 42,Math.max(19,900/doc.restaurant.length))+"px";
        wordmark.append(name);
        if (doc.title && !(hero && b.bannerText)) wordmark.append(node("div","mp-service",doc.title));
        contact(wordmark,doc);
        const mark=b.showLogo && b.logo;
        if (mark) {
            const logo=artwork(b.logo,"mp-logo");
            logo.style.height=Math.min(height*(hero ? .13 : .144),180)+"px";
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
        design(el,doc,sprig,first,count,w/factor,h/factor);
        el.append(node("div","mp-columns"));
        return page;
    }
    function design(el,doc,sprig,first,count,width,height) {
        style(el,doc);
        el.classList.toggle("mp-compact",!!doc.compact);
        el.classList.toggle("mp-double",count > 1);
        el.classList.toggle("mp-triple",count === 3);
        if (doc.theme==="source" && doc.brand?.body) {
            brandedHeader(el,doc,first,width,height);
            return;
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
        if (first) contact(header,doc);
        el.append(header);
    }
    function dish(doc,row,i,interactive) {
        const item = node(interactive ? "button" : "div","mp-dish");
        item.dataset.index = i;
        if (interactive) item.type = "button";
        const heading = node("span","mp-heading");
        const name=node("span","mp-dish-name");
        if (row.spicy) {
            const chili=artwork(pepper,"mp-chili");
            chili.alt="Spicy";
            chili.title="Spicy";
            name.append(chili);
        }
        if (row.code) name.append(node("span","mp-code",row.code+" "));
        name.append(document.createTextNode(row.name));
        heading.append(name);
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
    // Pack complete rows at their measured print sizes. Prefer a section boundary
    // over a split and penalize pages with only one row from a longer section.
    function planColumns(rows,first,regular,slots) {
        const n=rows.length;
        function choices(capacity,following) {
            const best=Array(n+1);
            best[n]={cost:0,end:n};
            for (let start=n-1;start>=0;start--) {
                let used=0;
                for (let j=start;j<n;j++) {
                    const r=rows[j];
                    used+=r.height+(j===start ? r.intro : r.space+(r.first ? r.intro : 0));
                    if (used>capacity && j>start) break;
                    const next=rows[j+1];
                    const split=next && !next.first && !next.divider;
                    const lone=split && (j===start || r.first || !rows[j+2] || rows[j+2].first);
                    const waste=Math.max(0,1-used/capacity);
                    const cost=1 + 1.8*waste*waste + (split ? .47 : 0) + (lone ? .85 : 0)
                        + (following || best)[j+1].cost;
                    if (!best[start] || cost<best[start].cost) best[start]={cost,end:j+1,spare:capacity-used};
                }
            }
            return best;
        }
        const standard=choices(regular);
        const front=[];
        for (let i=slots-1;i>=0;i--) front[i]=choices(first,front[i+1] || standard);
        const breaks=[];
        for (let i=0;i<n;) {
            const choice=(front[breaks.length] || standard)[i];
            breaks.push(choice);
            i=choice.end;
        }
        return breaks;
    }
    const pepper="data:image/svg+xml,"+encodeURIComponent(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'+
        '<path fill="#dc341e" d="M1 21c8-1 10-6 13-13 2-4 9-1 7 4-3 6-10 11-20 10z"/>'+
        '<path fill="#397344" d="M13 9q3-5 6-3l2-5 2 1-2 5q2 2 0 6l-2-4-2 1-1-2z"/>'+
        '<path stroke="#ffb587" fill="none" d="M14 13q-2 4-7 7"/></svg>');
    function sectionHeader(name,info,continued,tag="div") {
        const block=node("div","mp-intro");
        const title=node(tag,"mp-section");
        const label=node("span","",name);
        if (continued) label.append(node("span","mp-continued"," (continued)"));
        title.append(label);
        block.append(title);
        if (info?.image) block.append(artwork(info.image,"mp-section-photo"));
        if (info?.note) block.append(node("div","mp-note",info.note));
        return block;
    }
    function render(root,doc,sprig,interactive=false) {
        root.replaceChildren();
        if (!doc.dishes.length) return [];
        const [width]=dimensions(doc);
        const count=Math.min(doc.columns || 1,Math.max(1,Math.floor((width-65)/250)));
        const across=doc.theme==="source" && doc.brand?.flow==="rows";
        const slots=across ? 1 : count;
        const pages=[];
        const details=new Map((doc.sectionDetails || []).map(s=>[s.name,s]));
        function addPage() {
            const page=sheet(doc,sprig,!pages.length,count);
            const area=page.firstChild.lastChild;
            if (across) area.classList.add("mp-across");
            for (let i=0;i<slots;i++) area.append(node("div","mp-column"));
            root.append(page);
            pages.push(page);
            const head=area.previousSibling;
            if (area.clientHeight<300 && head.offsetHeight) {
                head.style.zoom=Math.max(.25,1-(300-area.clientHeight)/head.offsetHeight);
            }
            return area.firstChild;
        }
        const first=addPage(), probe=addPage();
        const gap=parseFloat(getComputedStyle(probe).getPropertyValue("--gap")) || 15;
        const photoHeight=Math.round(Math.min(175,probe.clientWidth*.237,first.clientHeight*.27));
        root.style.setProperty("--photo-height",photoHeight+"px");
        const rows=[];
        let previous;
        for (let i=0;i<doc.dishes.length;) {
            const row=doc.dishes[i], start=i;
            const firstInGroup=previous!==row.section;
            const divider=!firstInGroup && row.breakBefore;
            // Measure continuation headers too, since the cue can wrap in narrow columns.
            const label=sectionHeader(row.section,firstInGroup ? details.get(row.section) : null,!firstInGroup);
            const block=node("div","mp-grid");
            const size=across ? count : 1;
            block.style.gridTemplateColumns="repeat("+size+",minmax(0,1fr))";
            do {
                block.append(dish(doc,doc.dishes[i],i,interactive));
                i++;
            } while (i-start<size && doc.dishes[i]?.section===row.section && !doc.dishes[i].breakBefore);
            probe.append(label,block);
            rows.push({block,label,first:firstInGroup,divider,
                space:Math.round(gap*(firstInGroup ? 1.65 : divider ? 2.05 : 1))});
            previous=row.section;
        }
        // Batch all DOM reads so editing a long menu doesn't reflow it once per dish.
        for (const row of rows) {
            row.intro=row.label.offsetHeight;
            row.height=row.block.offsetHeight;
        }
        const plan=planColumns(rows,first.clientHeight-3,probe.clientHeight-3,slots);
        probe.replaceChildren();
        if (plan.length<=slots) pages.pop().remove();
        let start=0;
        plan.forEach(({end,spare},k)=>{
            const pageIndex=Math.floor(k/slots);
            if (!pages[pageIndex]) addPage();
            const col=pages[pageIndex].firstChild.lastChild.children[k%slots];
            // Give full-width rows a little more room after pagination. Keep a
            // pixel per row in reserve for rounding and never stretch compact menus.
            const extra=across && !doc.compact ? Math.max(0,Math.min(6,Math.floor(spare/(end-start))-1)) : 0;
            for (let j=start;j<end;j++) {
                const row=rows[j];
                const header=j===start || row.first;
                if (header) col.append(row.label);
                if (j>start) (header ? row.label : row.block).style.marginTop=(row.space+extra)+"px";
                col.append(row.block);
            }
            start=end;
        });
        if (doc.theme!=="source" && slots===2 && plan.length%slots===1) {
            const last=pages.at(-1).firstChild.lastChild;
            last.lastChild.remove();
            last.classList.add("mp-single-end");
        }
        pages.forEach((page,i)=>{
            const el=page.firstChild;
            for (const col of el.lastChild.children) {
                if (col.scrollHeight>col.clientHeight+1) {
                    // Very small formats or unusually long transcriptions.
                    col.style.zoom=(col.clientHeight-3)/col.scrollHeight;
                }
            }
            const footer=node("div","mp-foot");
            if (el.querySelector(".mp-star")) footer.append(node("span","","* Estimated price"));
            footer.append(node("span","",pages.length>1 ? (i+1)+" / "+pages.length : ""));
            el.append(footer);
        });
        return pages;
    }
    // Build only public menu content. No editor markup, recipe IDs or draft JSON
    // are needed to read the file, and printed page breaks have no effect here.
    function webMenu(doc,sprig) {
        const main=node("main","mp-sheet mp-web");
        const count=doc.columns || 1;
        design(main,doc,sprig,true,count,...dimensions(doc));
        const name=main.querySelector(".mp-name");
        name.setAttribute("role","heading");
        name.setAttribute("aria-level","1");
        const details=new Map((doc.sectionDetails || []).map(s=>[s.name,s]));
        const nav=node("nav","mp-contents");
        nav.setAttribute("aria-label","Menu sections");
        main.append(nav);
        let section, list;
        doc.dishes.forEach((row,i) => {
            if (!section || row.section!==doc.dishes[i-1].section) {
                section=node("section","mp-category");
                section.id="section-"+(nav.childElementCount+1);
                const link=node("a","",row.section);
                link.setAttribute("href","#"+section.id);
                nav.append(link);
                section.append(sectionHeader(row.section,details.get(row.section),false,"h2"));
                main.append(section);
                list=null;
            }
            if (!list || row.breakBefore) {
                list=node("div",doc.theme==="source" && doc.brand?.flow==="rows" ? "mp-grid" : "mp-flow");
                section.append(list);
            }
            const item=dish(doc,row,i,false);
            item.removeAttribute("data-index");
            list.append(item);
        });
        if (nav.childElementCount<3) nav.remove();
        else if (nav.childElementCount>6) {
            const index=node("details","mp-index");
            nav.replaceWith(index);
            index.append(node("summary","","Jump to a section"),nav);
        }
        if (main.querySelector(".mp-star")) main.append(node("p","mp-estimate","* Estimated price"));
        if (nav.parentNode) {
            const top=node("a","mp-top","Back to top");
            top.setAttribute("href","#top");
            main.append(top);
        }
        return main;
    }
    return {render, webMenu, style, colors, dimensions};
})();
