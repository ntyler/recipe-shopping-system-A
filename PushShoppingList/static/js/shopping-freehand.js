// A text projection of the manual part of a shopping draft. Only the editor commits.
(() => {
    'use strict';
    const key = value => value.trim().replace(/\s+/g,' ').toLowerCase();
    const identity = item => item.match || key(item.name);
    const text = item => [item.amount, item.unit==='each'?'':item.unit, item.name].filter(Boolean).join(' ');
    const paths = {
        items:'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
        text:'M3 6h18M3 12h14M3 18h8',
        lock:'M6 10h12v10H6zM8 10V7a4 4 0 0 1 8 0v3M12 14v2',
    };
    const icon = name => `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
    const same = (a,b) => ['name','amount','unit','section'].every(k=>(a[k]||'')===(b[k]||''));
    const section = item => item.section || 'Added by you';

    // Tint only the headings. The textarea always paints its own text and owns
    // selection, caret, IME, copy/paste and native undo, even without this layer.
    function highlight(area) {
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
            let start=0;
            for(const m of raw.matchAll(/^[ \t]*===[^=\n]+===[ \t]*$/gm)) {
                const heading=document.createElement('span');
                heading.textContent=m[0];
                fragment.append(raw.slice(start,m.index),heading);
                start=m.index+m[0].length;
            }
            fragment.append(raw.slice(start)+'\u200b');
            layer.replaceChildren(fragment);
            align();
        }
        area.addEventListener('input',paint);
        area.addEventListener('scroll',()=>{layer.scrollTop=area.scrollTop;});
        const resize=new ResizeObserver(align);
        resize.observe(area);
        paint();
        return ()=>resize.disconnect();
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
            const description=index==null ? text(item) : [amount==='Set quantity'?'':amount,item.name].filter(Boolean).join(' ');
            locked.push({item,index,reason,linked,section:label,description});
            if(!item.id) remember(label);
            taken.add(identity(item));
            restricted.add(identity(item));
            lockedText.set(key(description),identity(item));
            lockedText.set(key(item.name),identity(item));
        }
        rows.forEach((row,i)=>{
            const change=draft.changes[row.quantity_id || row.id];
            if(hiddenBy(row,change)) return;
            const item=row.sources?.[0]?.addition;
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
        const originals=new Map(entries.map(e=>[text(e.item).trim().replace(/\s+/g,' '),e]));
        const byName=new Map(entries.map(e=>[e.item.name,e]));

        function reconcile(raw, parsed, choices) {
            const lines=raw.split('\n');
            const errors=[], duplicates=[], order=[], matched=new Map(), unused=new Set(entries);
            const proposed={...draft,changes:{...draft.changes},additions:[],freehand:true};
            const clean=parsed.map(({line,name,amount,unit,section,match,error})=>{
                const original=lines[line-1].trim().replace(/\s+/g,' ');
                const label=labels.get(key(section||'Added by you'))||section;
                return {line,original,error,item:{name,amount,unit,section:label,match,notes:''}};
            });
            // Match original lines first, then changed quantities. This also round-trips
            // ambiguous names like "12 grain bread" even when the parser sees a number.
            for(const exact of [true,false]) {
                for(const line of clean) {
                    if(matched.has(line)) continue;
                    const e=exact?originals.get(line.original):!line.error && byName.get(line.item.name);
                    if(!e || !unused.has(e)) continue;
                    unused.delete(e);
                    matched.set(line,e);
                    if(exact) {
                        line.error='';
                        line.item={...e.item,section:line.item.section};
                    }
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
