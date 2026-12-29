// Locked rows never enter an editing host. Filters are projections of the same
// manual text, and only native input events from those hosts can change it.
(() => {
    'use strict';
    const {esc,sourceLink,sourceNotes}=window.ShoppingTotals;
    const {icon,highlight}=window.ShoppingFreehand;
    const key=s=>s.trim().replace(/\s+/g,' ').toLowerCase();
    const reasons={
        Package:'This is a packaged product.',
        Checked:'This item is checked or partly checked.',
        Adjusted:'This item has an adjusted quantity.',
        Combined:'This item has multiple sources.',
        'Has notes':'This item has notes. Edit it individually to keep them.',
        'Duplicate choice':'This item has a pending duplicate decision.',
    };
    const heading=/^[ \t]*===[ \t]*([^=\n]+?)[ \t]*===[ \t]*$/gm;
    function sections(view,linkedOnly) {
        const groups=[];
        const bySection=new Map();
        function group(title,raw='') {
            const section={title,raw,locked:[],slots:new Map()};
            groups.push(section);
            if(title && !bySection.has(key(title))) bySection.set(key(title),section);
            return section;
        }
        if(!linkedOnly) {
            // A section typed into a native region is re-grouped only on the
            // next projection. Never rebuild an input while the user is typing.
            const headers=[...view.raw.matchAll(heading)];
            const leading=view.raw.slice(0,headers[0]?.index);
            if(leading.trim()) group('',leading.replace(/\n{1,2}$/,''));
            headers.forEach((m,i)=>{
                const piece=view.raw.slice(m.index,headers[i+1]?.index);
                const block=group(m[1],i===headers.length-1?piece:piece.replace(/\n{1,2}$/,''));
                block.header=m[0];
            });
        }
        view.locked.forEach((row,i)=>{
            if(linkedOnly && !row.linked) return;
            const block=bySection.get(key(row.section)) || group(row.section);
            block.locked.push(i);
        });
        for(const block of groups) {
            if(block.locked.length && block.header) {
                block.raw=block.raw.slice(block.header.length).replace(/^\n/,'');
            }
        }
        // A leading, unsectioned line must never inherit the last heading on edit.
        const rank=b=>b.title?(view.sectionOrder.get(key(b.title))??Infinity):-1;
        return groups.sort((a,b)=>rank(a)-rank(b));
    }
    function sourceDetails(lock) {
        const {item,description,reason,linked}=lock;
        const explanation=reasons[reason] || (linked?'Quantity calculated from linked sources.':'This entry is managed in By item.');
        const sources=(item.sources||[]).map(s=>{
            const label=s.kind==='meal_plan'?(/^meal plan\b/i.test(s.label)?'':'Meal plan'):s.url?'Recipe':'';
            const notes=[sourceNotes(s),s.quantity && s.note].filter(Boolean).join(' · ');
            return `<li><div>${label?`<small>${label}</small>`:''}${sourceLink(s,true)}
                ${notes?`<small>${esc(notes)}</small>`:''}</div><strong>${esc(s.quantity||'Unspecified')}</strong></li>`;
        }).join('');
        const details=[item.variant,item.size,item.label,item.notes,linked && item.primary?.explanation].filter(Boolean);
        return `<header><h3 id="le-source-title">${esc(description)}</h3>
            <button type="button" aria-label="Close item details" data-source-close>×</button></header>
            <p>${esc(explanation)}</p>
            ${details.length?`<small>${esc(details.join(' · '))}</small>`:''}
            ${sources?`<ul>${sources}</ul>`:''}`;
    }

    window.ShoppingFreehand.mount=({root,view,input,openItem,cursor,line})=>{
        const pane=root.querySelector('.le-paper');
        const select=root.querySelector('#le-filter');
        const help=root.querySelector('.le-help');
        const message=root.querySelector('#le-feedback');
        const controller=new AbortController();
        const {signal}=controller;
        const stops=[];
        let trigger, popup, blocks, lastArea, mode, activeLock;
        const linked=view.locked.filter(e=>e.linked).length;
        const positions=view.positions ||= {};
        const insertions=view.insertions ||= new Map();
        const resize=new ResizeObserver(()=>{for(const a of pane.querySelectorAll('textarea')) fit(a);});
        function counts() {
            const manual=view.raw.split('\n').filter(s=>s.trim() && !s.trim().startsWith('===')).length;
            const total=manual+view.locked.length;
            [`All items (${total})`,`Editable only (${manual})`,`Linked only (${linked})`].forEach((s,i)=>{
                if(select.options[i].text!==s) select.options[i].text=s;
            });
            root.querySelector('.le-context small').textContent=total+(total===1?' item':' items');
        }
        function fit(area) {
            if(!area.isConnected || !area.clientWidth) return;
            const top=pane.scrollTop;
            area.style.height='0';
            area.style.height=area.scrollHeight+'px';
            pane.scrollTop=top;
        }
        function region(value,label,after,placeholder='') {
            const box=document.createElement('div');
            box.className='le-run';
            box.innerHTML='<textarea rows="1" autocapitalize="off" spellcheck="false" aria-describedby="le-feedback"></textarea><div aria-hidden="true" class="le-headings"></div>';
            if(after) after.after(box);
            else pane.append(box);
            const area=box.firstElementChild;
            area.setAttribute('aria-label',label);
            area.setAttribute('aria-description','Editable items are manually added.');
            area.placeholder=placeholder;
            area.value=value;
            area.addEventListener('focus',()=>{lastArea=area;});
            fit(area);
            stops.push(highlight(area,fit));
            return area;
        }
        function read() {
            if(mode==='editable') return pane.querySelector('textarea').value;
            return blocks.map(block=>{
                if(!block.locked.length) return block.area.value;
                const lines=[...block.locked.map(i=>block.slots.get(i)?.value),block.area.value].filter(Boolean);
                if(!lines.length) return '';
                const title=block.header || '=== '+block.title.toUpperCase()+' ===';
                return title+'\n'+lines.join('\n');
            }).filter(Boolean).join('\n\n');
        }
        function bookmark() {
            const areas=[...pane.querySelectorAll('textarea')];
            return {mode,top:pane.scrollTop,index:areas.indexOf(lastArea),start:lastArea?.selectionStart,
                end:lastArea?.selectionEnd,direction:lastArea?.selectionDirection};
        }
        function close(restore=true) {
            if(!popup) return false;
            popup.remove();
            popup=null;
            trigger.setAttribute('aria-expanded','false');
            if(restore) trigger.focus({preventScroll:true});
            trigger=null;
            return true;
        }
        function position() {
            if(!popup) return;
            const box=root.getBoundingClientRect(), anchor=trigger.getBoundingClientRect();
            const viewport=window.visualViewport;
            const h=Math.min(box.bottom,(viewport?.height||innerHeight)+(viewport?.offsetTop||0))-box.top;
            const small=innerWidth<=600 || h<480;
            popup.classList.toggle('le-sheet',small);
            popup.style.maxHeight=Math.max(60,h-24)+'px';
            const height=popup.offsetHeight, below=anchor.bottom-box.top+6, above=anchor.top-box.top-height-6;
            const y=small ? h-height-8 : below+height<h-8 ? below : Math.max(8,above);
            popup.style.top=Math.max(0,Math.min(h-height-8,y))+'px';
        }
        function insertArea(block,i,row,value='') {
            const area=region(value,`Add an item in ${block.title}`,row,'Type an item…');
            area.addEventListener('input',()=>insertions.set(i,area.value));
            block.slots.set(i,area);
            return area;
        }
        function insert() {
            const row=trigger.closest('.le-locked'), i=activeLock;
            const block=blocks.find(b=>b.locked.includes(i));
            close(false);
            if(i===block.locked.at(-1)) {
                block.area.focus();
                block.area.setSelectionRange(0,0);
                return;
            }
            const area=block.slots.get(i) || insertArea(block,i,row);
            area.focus();
        }
        function show(btn) {
            const same=trigger===btn;
            close(false);
            if(same) return;
            trigger=btn;
            activeLock=Number(btn.dataset.lock);
            const lock=view.locked[activeLock];
            popup=document.createElement('div');
            popup.className='le-source';
            popup.setAttribute('role','dialog');
            popup.setAttribute('aria-labelledby','le-source-title');
            popup.innerHTML=sourceDetails(lock)+`<footer>
                ${mode==='all'?'<button type="button" data-insert-below>Insert below</button>':''}
                <button type="button" class="le-accent" data-open-item>Open in By item →</button></footer>`;
            root.append(popup);
            trigger.setAttribute('aria-expanded','true');
            position();
            popup.querySelector('[data-source-close]').focus({preventScroll:true});
            popup.querySelector('[data-source-close]').onclick=()=>close();
            popup.querySelector('[data-open-item]').onclick=()=>{close(false);openItem(lock);};
            if(mode==='all') popup.querySelector('[data-insert-below]').onclick=insert;
        }
        function showFilter(next,restore,focusLine) {
            close(false);
            stops.splice(0).forEach(stop=>stop());
            if(mode) positions[mode]=bookmark();
            mode=view.mode=select.value=next;
            lastArea=null;
            pane.replaceChildren();
            help.textContent=mode==='linked'?'Select a lock to see the contributing sources.':'Type or paste one item per line.';
            if(mode!=='linked') help.insertAdjacentHTML('beforeend',window.ShoppingSections.marker({},true,true)+' Manual');
            const hint=root.querySelector('.le-protected');
            if(hint) {
                hint.hidden=mode==='linked';
                hint.querySelector('span').textContent=mode==='editable'?'Locked items are hidden in this view.':
                    'Select a lock for details and editing options.';
            }
            counts();
            if(mode==='editable') {
                region(view.raw,'Editable shopping items',null,'=== PRODUCE ===\n5 lemons\n1 cup fresh lemon juice');
            } else {
                blocks=sections(view,mode==='linked');
                for(const block of blocks) {
                    if(block.locked.length) {
                        const title=document.createElement('div');
                        title.className='le-section';
                        title.textContent='=== '+block.title.toUpperCase()+' ===';
                        pane.append(title);
                        for(const i of block.locked) {
                            const lock=view.locked[i];
                            const row=document.createElement('div');
                            row.className='le-locked';
                            row.innerHTML=`<span>${esc(lock.description)}${window.ShoppingSections.marker(lock.item,lock.index==null,true)}</span>
                                <button type="button" data-lock="${i}" aria-label="Details for ${esc(window.ShoppingSections.name(lock.item))}"
                                aria-haspopup="dialog" aria-expanded="false" aria-description="Read-only in Freehand"
                                title="View sources and editing options">${icon('lock')}</button>`;
                            pane.append(row);
                            // Raw text remains authoritative. Restore an insertion point
                            // only when its lines are still in the same section and order.
                            const value=insertions.get(i);
                            if(mode==='all' && value && (block.raw===value || block.raw.startsWith(value+'\n'))) {
                                insertArea(block,i,row,value);
                                block.raw=block.raw.slice(value.length+1);
                            }
                        }
                    }
                    if(mode==='all') {
                        block.area=region(block.raw,'Edit items in '+(block.title||'your list'),null,
                            block.locked.length?'Add an item…':'');
                    }
                }
                if(!blocks.length) {
                    if(mode==='linked') pane.innerHTML='<p>No linked items on this list.</p>';
                    else blocks.push({area:region('','Shopping items',null,'5 lemons\nGreek yogurt'),locked:[]});
                }
            }
            const areas=pane.querySelectorAll('textarea');
            if(areas.length) areas[0].id='le-text';
            const point=restore || positions[next];
            if(focusLine) {
                const a=areas[0], lines=a.value.split('\n');
                const start=lines.slice(0,focusLine-1).reduce((n,s)=>n+s.length+1,0);
                a.focus({preventScroll:true});
                a.setSelectionRange(start,start+lines[focusLine-1].length);
                pane.scrollTop=Math.max(0,(focusLine-2)*parseFloat(getComputedStyle(a).lineHeight));
            } else {
                lastArea=areas[point?.index];
                if(lastArea) {
                    lastArea.setSelectionRange(point.start,point.end,point.direction);
                    if(restore) lastArea.focus({preventScroll:true});
                }
                pane.scrollTop=point?.top||0;
            }
        }
        select.addEventListener('change',()=>showFilter(select.value));
        pane.addEventListener('click',e=>{
            const btn=e.target.closest('[data-lock]');
            if(btn) show(btn);
            else if(e.target===pane) pane.querySelector('.le-run:last-child textarea')?.focus();
        });
        function changed(event) {
            if(event.target.tagName!=='TEXTAREA' || mode==='linked') return;
            input(read(),event.isComposing);
            counts();
        }
        pane.addEventListener('input',changed);
        pane.addEventListener('compositionend',changed);
        // Dropping an internal selection must never move a protected DOM node.
        pane.addEventListener('drop',e=>{
            if(e.target.tagName!=='TEXTAREA') {
                e.preventDefault();
                const hint='Drop text on an editable line.';
                if(message.textContent===hint) return;
                const previous=message.textContent;
                message.textContent=hint;
                root.addEventListener('focusin',()=>{
                    if(message.textContent===hint) message.textContent=previous;
                },{once:true,signal});
            }
        });
        document.addEventListener('pointerdown',e=>{
            if(popup && !popup.contains(e.target) && !trigger.contains(e.target)) close(false);
        },{capture:true,signal});
        document.addEventListener('focusin',e=>{
            if(popup && !popup.contains(e.target) && !trigger.contains(e.target)) close(false);
        },{signal});
        window.addEventListener('resize',position,{signal});
        window.visualViewport?.addEventListener('resize',position,{signal});
        pane.addEventListener('scroll',position);
        resize.observe(pane);
        showFilter(line?'editable':cursor?.mode || view.mode || 'all',cursor,line);
        return {bookmark,close,destroy(){
            close(false);
            controller.abort();
            resize.disconnect();
            stops.forEach(stop=>stop());
        }};
    };
})();
