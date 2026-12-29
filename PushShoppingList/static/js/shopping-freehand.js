// A text projection of the manual part of a shopping draft. Only the editor commits.
(() => {
    'use strict';
    const key = value => value.trim().replace(/\s+/g,' ').toLowerCase();
    const identity = item => item.match || key(item.name);
    const display = window.ShoppingSections.name;
    const shortUnit = unit => unit==='each'?'':unit==='tablespoon'?'tbsp':unit==='teaspoon'?'tsp':unit;
    const text = item => [item.amount, shortUnit(item.unit), display(item)].filter(Boolean).join(' ');
    const paths = {
        items:'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
        text:'M3 6h18M3 12h14M3 18h8',
        lock:'M6 10h12v10H6zM8 10V7a4 4 0 0 1 8 0v3M12 14v2',
    };
    const icon = name => `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
    const same = (a,b) => ['name','amount','unit','section'].every(k=>(a[k]||'')===(b[k]||''));
    const section = item => item.section || 'Added by you';

    // Paint heading color and manual markers outside the editable text. The textarea always paints its own text and owns
    // selection, caret, IME, copy/paste and native undo, even without this layer.
    function highlight(area,fit) {
        const layer=area.nextElementSibling;
        function align() {
            // Mobile form controls can have a platform-specific type size.
            const style=getComputedStyle(area);
            layer.style.font=style.font;
            layer.style.lineHeight=style.lineHeight;
            layer.style.padding=style.padding;
            layer.style.letterSpacing=style.letterSpacing;
            layer.style.width=area.clientWidth+'px';
            layer.style.height=area.clientHeight+'px';
            layer.scrollTop=area.scrollTop;
            const rendered=getComputedStyle(layer);
            layer.style.visibility=style.fontSize===rendered.fontSize && style.lineHeight===rendered.lineHeight &&
                Math.abs(area.scrollHeight-layer.scrollHeight)<=1?'visible':'hidden';
        }
        function paint() {
            const fragment=document.createDocumentFragment();
            const raw=area.value;
            raw.split('\n').forEach((line,i)=>{
                if(i) fragment.append('\n');
                if(!line.trim()) return fragment.append(line);
                const span=document.createElement('span');
                span.className=/^\s*===[^=]+===\s*$/.test(line)?'le-heading':'le-hand';
                span.textContent=line;
                fragment.append(span);
            });
            fragment.append('\u200b');
            layer.replaceChildren(fragment);
            align();
        }
        // Mobile paste and IME input can fire a separate event for each line.
        // Measure and repaint only once per frame. The draft updates immediately.
        let frame;
        area.addEventListener('input',()=>{
            if(frame) return;
            frame=requestAnimationFrame(()=>{
                frame=null;
                fit(area);
                paint();
            });
        });
        area.addEventListener('scroll',()=>{layer.scrollTop=area.scrollTop;});
        const resize=new ResizeObserver(align);
        resize.observe(area);
        paint();
        return ()=>{cancelAnimationFrame(frame);resize.disconnect();};
    }

    function project(rows, draft, checkedState, hiddenBy) {
        const locked=[], editable=[], retained=[], taken=new Set(), restricted=new Set();
        const sectionOrder=new Map(), lockedText=new Map();
        function remember(label) {
            if(!sectionOrder.has(key(label))) sectionOrder.set(key(label),sectionOrder.size);
        }
        function protect(item, reason, index, change) {
            const sources=item.sources || [];
            const linked=sources.some(s=>!s.addition && (s.kind==='meal_plan' || s.url || s.editor || s.snapshot));
            const label=item.section || (item.id?'Products':index==null?'Added by you':'Shopping items');
            const amount=change?.kind==='total' ? change.entry :
                change?.kind==='restore' ? item.calculated?.display :
                item.id ? (change?.quantity||item.quantity)+' pkg' :
                item.primary?.display || item.amount || item.quantity;
            const description=index==null ? text(item) : [amount==='Set quantity'?'':amount,display(item)].filter(Boolean).join(' ');
            locked.push({item,index,reason,linked,section:label,description});
            if(!item.id) remember(label);
            taken.add(identity(item));
            restricted.add(identity(item));
            lockedText.set(key(description),identity(item));
            lockedText.set(key(display(item)),identity(item));
        }
        rows.forEach((row,i)=>{
            const change=draft.changes[row.quantity_id || row.id];
            if(hiddenBy(row,change)) return;
            const addition=row.sources?.[0]?.addition;
            const item=addition && {...addition,display_name:row.display_name || addition.display_name,section:row.section || addition.section};
            const status=checkedState(row);
            const reason=row.id?'Package':status.checked || status.mixed?'Checked':
                row.calculated || (change && change.kind!=='manual')?'Adjusted':
                row.sources?.length>1 || row.members?.length>1 || row.ids?.length>1?'Combined':
                !item || !item.source || row.name!==item.name?'Source':
                item.notes?'Has notes':'';
            if(reason) protect(row,reason,i,change);
            else {
                remember(section(change?.item||item));
                editable.push({row, saved:item, item:change?.item || item});
            }
        });
        for(const item of draft.additions) {
            if(item.notes || item.mode==='combine' || item.mode==='separate') {
                retained.push(item);
                protect(item,item.notes?'Has notes':'Duplicate choice');
            } else {
                remember(section(item));
                editable.push({item});
            }
        }
        const sections=new Map();
        const rank=new Map((draft.order||[]).map((n,i)=>[n,i]));
        for(const entry of editable) {
            const k=key(section(entry.item));
            if(!sections.has(k)) sections.set(k,[]);
            sections.get(k).push(entry);
        }
        const groups=[...sections.values()];
        const initial=groups.map(group=>{
            group.sort((a,b)=>(rank.get(a.item.name)??Infinity)-(rank.get(b.item.name)??Infinity));
            return ['=== '+section(group[0].item).toUpperCase()+' ===', ...group.map(e=>text(e.item))].join('\n');
        }).join('\n\n');
        const entries=groups.flat();
        const labels=new Map([...rows,...draft.additions,...entries.map(e=>e.item)].map(e=>[key(section(e)),section(e)]));
        for(const lock of locked) labels.set(key(lock.section),lock.section);
        const normalize=s=>s.trim().replace(/\s+/g,' ');
        // Extra copies can have identical display names. Consume each raw identity once.
        const originals=entries.map(e=>({e,line:normalize(text(e.item)),name:display(e.item)}));

        function reconcile(raw, parsed, choices, overrides=new Map()) {
            const lines=raw.split('\n');
            const errors=[], duplicates=[], order=[], matched=new Map(), unused=new Set(entries);
            const proposed={...draft,changes:{...draft.changes},additions:[],freehand:true};
            const occurrences=new Map();
            const clean=parsed.map(({line,name,amount,unit,section,match,error,heading,suggestion})=>{
                const original=lines[line-1].trim().replace(/\s+/g,' ');
                const label=labels.get(key(section||'Added by you'))||section;
                const k=key(name);
                occurrences.set(k,(occurrences.get(k)||0)+1);
                const slot=JSON.stringify([k,occurrences.get(k)]);
                // Existing headings also surround insertion points below locked rows.
                // A new, deliberately typed heading remains a list-only override.
                const explicit=heading && !labels.has(key(section));
                return {line,original,error,slot,explicit,item:{name,amount,unit,section:label,match,notes:'',suggestion}};
            });
            // Match original lines first, then changed quantities. This also round-trips
            // ambiguous names like "12 grain bread" even when the parser sees a number.
            for(const exact of [true,false]) {
                for(const line of clean) {
                    if(matched.has(line)) continue;
                    const e=originals.find(o=>unused.has(o.e) && (exact?o.line===line.original:!line.error && o.name===line.item.name))?.e;
                    if(!e) continue;
                    unused.delete(e);
                    matched.set(line,e);
                    const different=key(line.item.section)!==key(e.item.section);
                    const section=different && (e.row || line.explicit) ? line.item.section : e.item.section;
                    const quantity=exact?{}:{amount:line.item.amount,unit:line.item.unit};
                    if(exact) line.error='';
                    line.item={...e.item,...quantity,section};
                    if(section!==e.item.section) line.item.placement='manual';
                }
            }
            const used=new Set(taken);
            for(const e of matched.values()) used.add(identity(e.row||e.item));
            for(const e of unused) {
                if(e.row) proposed.changes[e.row.quantity_id]={
                    id:e.row.quantity_id, version:e.row.quantity_version, source:e.saved.source,kind:'manual_remove'
                };
            }
            for(const line of clean) {
                const {item}=line, e=matched.get(line);
                if(line.error) {
                    errors.push(line);
                    continue;
                }
                item.slot=line.slot;
                if(!e) {
                    item.placement=line.explicit?'manual':'automatic';
                    if(!line.explicit) item.section=item.suggestion.section;
                }
                if(overrides.has(line.slot)) {
                    item.section=overrides.get(line.slot);
                    item.placement='manual';
                }
                if(e?.row) {
                    const row=e.row;
                    if(same(item,e.saved)) delete proposed.changes[row.quantity_id];
                    else proposed.changes[row.quantity_id]={
                        id:row.quantity_id,version:row.quantity_version,kind:'manual',source:e.saved.source,item
                    };
                } else {
                    // A pasted formatted total can contain an estimated quantity or
                    // package label which the manual parser treats as part of the name.
                    const k=lockedText.get(key(line.original)) || lockedText.get(key(item.name)) || identity(item);
                    if(!e && used.has(k)) {
                        line.restricted=restricted.has(k);
                        item.mode=choices.get(line.line);
                        if(line.restricted && item.mode==='combine') item.mode='';
                        duplicates.push(line);
                        if(!item.mode || item.mode==='skip') continue;
                    }
                    used.add(k);
                    proposed.additions.push(item);
                }
                if(!item.mode) order.push(item);
            }
            // Resolve newly typed base items before additions which depend on them.
            proposed.additions.push(...retained.filter(e=>e.mode));
            proposed.additions.unshift(...retained.filter(e=>!e.mode));
            const empty=entries.length && !clean.length;
            const positions=new Map(entries.map((e,i)=>[e.item.name,i]));
            const last=new Map();
            let reordered=false;
            for(const item of order) {
                const name=key(section(item));
                const pos=positions.get(item.name)??Infinity;
                if(last.get(name)>pos) reordered=true;
                last.set(name,pos);
            }
            if(reordered || draft.order) {
                proposed.order=order.map(item=>item.name);
            }
            return {proposed,errors,duplicates,empty,blocked:empty || errors.length || duplicates.some(d=>!d.item.mode)};
        }
        return {initial,locked,sectionOrder,reconcile};
    }
    window.ShoppingFreehand={project,icon,text,highlight};
})();
