'use strict';

// Locate the original checkout line, independently of edits to pantry names or quantities.
window.PurchaseReceipt = (() => {
    const normalize=value=>String(value || '').normalize('NFKC').toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu,' ').trim();
    const raw=line=>normalize(line.source_receipt_line);
    const product=line=>normalize(line.product_name || line.name);
    const price=line=>line.purchase_price==null?'':Number(line.purchase_price).toFixed(2);
    const layouts=new WeakMap();
    const fileUrl=source=>source.receipt?'/pantry/receipts/'+encodeURIComponent(source.receipt)+'/file':'';
    const user=document.body.dataset.viewerUserId;
    const channel=user && typeof BroadcastChannel==='function'
        ? new BroadcastChannel('ai-pantry-receipt:'+user) : null;

    // Only live viewers receive item clicks. Never open a tab or persist the selection.
    function syncViewer(trip,selection,view='Trips',focusId) {
        const ids=Array.isArray(selection)?selection:undefined;
        const id=focusId || (ids?ids[0]:selection);
        channel?.postMessage({purchase:trip.group.group,receipt:attachment(trip).group,id,view,ids,focusId});
    }

    function attachment({group,linked}) {
        if (group.receipt) return group;
        if (linked?.group.receipt) return linked.group;
        return group.text ? group : linked?.group.text ? linked.group : null;
    }

    function body(group,trip,arrow,label='Open original receipt') {
        const esc=value=>{
            const node=document.createElement('span');
            node.textContent=value;
            return node.innerHTML;
        };
        const url=fileUrl(group);
        const viewer=trip?'/purchase-history?'+new URLSearchParams({
            view:'receipt',purchase:trip.group.group,receipt:group.group
        }):'';
        const link=viewer || url;
        let preview='';
        if (url && group.photo_count>1)
            preview=Array.from({length:group.photo_count},(_,i)=>
                `<a href="${viewer?esc(viewer)+'&amp;page=':url+'?photo='}${i+1}" target="_blank" rel="${viewer?'opener':'noopener'}"><img loading="lazy" src="${url}?photo=${i+1}" alt="Receipt photo ${i+1} of ${group.photo_count}"></a>`).join('');
        else if (url && ['png','jpg','jpeg','gif','webp','avif','bmp'].includes(group.file_type))
            preview=`<img src="${url}" alt="Scanned receipt">`;
        else if (url && group.file_type==='pdf')
            preview=`<iframe loading="lazy" src="${url}" title="Receipt PDF"></iframe>`;
        return `<div class="ph-receipt">
            ${link?`<a class="shop-link" href="${esc(link)}" target="_blank" ${viewer?'rel="opener" data-receipt-viewer':'rel="noopener"'}>${label} ${arrow}</a>`:''}
            <div class="ph-paper">${preview}${group.text?`<pre>${esc(group.text)}</pre>`:''}
            ${!url && !group.text?'<p>No receipt file or text was saved.</p>':''}</div></div>`;
    }

    function index(values,key) {
        const groups=new Map();
        for (const value of values) {
            const k=key(value);
            if (!groups.has(k)) groups.set(k,[]);
            groups.get(k).push(value);
        }
        return groups;
    }

    // Both directions use one mapping for the whole purchase, even when search hides rows.
    function connect(rows,items,photos=false) {
        const byRaw=index(rows,row=>normalize(row.text));
        const byName=index(rows,row=>normalize(row.text.replace(/^\s*\*?\d{4,}\s+/,'').replace(/\s+[FT]\s*$/i,'')
            .replace(/[$€£₹]?\s*\d+[.,]\d{2}\b/g,' ').replace(/^\s*\d+\s*[xX]\s+/,'')));
        const originals=index(items,raw), products=index(items,product);
        function locate(item) {
            // Repeated lines must have the same count and order on both sides.
            function occurrence(hits,peers) {
                if (hits.length===peers.length) return [hits[peers.indexOf(item)]];
            }
            const label=raw(item);
            if (label && byRaw.has(label)) {
                const hits=byRaw.get(label), peers=originals.get(label);
                // Adjacent receipt photos can both show the same imported checkout line.
                if (photos && peers.length===1 && hits.length===2 && hits[1].page===hits[0].page+1)
                    return hits;
                return occurrence(hits,peers);
            }
            const name=product(item);
            if (!name || !byName.has(name)) return;
            const hits=byName.get(name), peers=products.get(name), paid=price(item);
            const priced=hits.filter(row=>row.text.match(/\b\d+[.,]\d{2}\b/g)?.some(n=>n.replace(',','.')===paid));
            if (priced.length) return occurrence(priced,peers.filter(line=>price(line)===paid));
            if (paid && hits.some(row=>/\b\d+[.,]\d{2}\b/.test(row.text))) return;
            return occurrence(hits,peers);
        }
        const owners=new Map();
        for (const item of items) {
            // If two different descriptions resolve to the same line, don't guess.
            for (const hit of locate(item) || []) owners.set(hit,owners.has(hit)?null:item);
        }
        for (const [row,item] of owners) if (item) row.item=item;
        // The first match should follow the printed receipt, regardless of inventory order.
        return rows.filter(row=>row.item);
    }

    function lineButton(row) {
        const button=document.createElement('button');
        button.type='button';
        button.className='ph-receipt-line';
        button.dataset.receiptItem=row.item.uid;
        button.title='Show '+row.item.name+(viewer?' in Purchase history':' in Purchased items');
        button.setAttribute('aria-label',button.title+' · '+row.text);
        if (row.page) {
            button.dataset.receiptPage=row.page;
            button.style.top=(100*row.top)+'%';
            button.style.height=(100*(row.bottom-row.top))+'%';
        } else button.textContent=row.text;
        return button;
    }

    function renderText(paper,rows) {
        const pre=document.createElement('pre');
        for (const [i,row] of rows.entries()) {
            if (i) pre.append('\n');
            pre.append(row.item?lineButton(row):row.text);
        }
        paper.replaceChildren(pre);
    }

    function renderPage(content,rows) {
        const page=document.createElement('div');
        page.className='ph-paper-page';
        page.append(content);
        for (const row of rows) if (row.item) page.append(lineButton(row));
        return page;
    }

    function markLine(paper,row) {
        const page=row.page?'[data-receipt-page="'+row.page+'"]':'';
        const button=paper.querySelector('[data-receipt-item="'+CSS.escape(row.item.uid)+'"]'+page);
        const mark=document.createElement('mark');
        if (row.page) mark.setAttribute('aria-label',row.text);
        else mark.textContent=row.text;
        button.replaceChildren(mark);
        return mark;
    }

    function highlight(paper,rows,target) {
        const selected=markLine(paper,target);
        for (const row of rows) if (row!==target) markLine(paper,row);
        const box=selected.getBoundingClientRect(), view=paper.getBoundingClientRect();
        paper.scrollTop+=box.top-view.top-(view.height-box.height)/2;
    }

    async function read(url,type) {
        const response=await fetch(url,{cache:'no-store',credentials:'same-origin'});
        if (!response.ok || response.redirected) throw new Error('Receipt unavailable');
        return type==='text'?response.text():response.json();
    }

    function pager(paper,count,turn) {
        const nav=document.createElement('span');
        nav.className='ph-page-nav';
        nav.innerHTML='<button type="button" aria-label="Previous receipt page">‹</button>'+
            '<span aria-live="polite"></span><button type="button" aria-label="Next receipt page">›</button>';
        const [prev,label,next]=nav.children;
        paper.before(nav);
        return number=>{
            label.textContent=number+' / '+count;
            prev.disabled=number===1;
            next.disabled=number===count;
            prev.onclick=()=>turn(number-1);
            next.onclick=()=>turn(number+1);
        };
    }

    function bind(proof,source,items,onGroupMatch) {
        const paper=proof.querySelector('.ph-paper');
        const url=fileUrl(source);
        const status=proof.querySelector('[role=status]');
        const viewerLink=proof.querySelector('[data-receipt-viewer]');
        const pdf=source.file_type==='pdf';
        const textOnly=!paper.querySelector('iframe,img');
        let targets,pages,updatePager,activeSelection,page=0,version=0;

        async function show(selection,number) {
            const request=++version;
            const current=()=>paper.isConnected && request===version;
            const group=selection?.ids;
            activeSelection=selection;
            for (const mark of paper.querySelectorAll('mark')) mark.replaceWith(mark.textContent);
            status.textContent='';
            try {
                if (!targets) {
                    let data=source.text;
                    if (!textOnly || !data) {
                        if (!url || (textOnly && !['txt','csv'].includes(source.file_type))) return;
                        if (!layouts.has(source)) layouts.set(source,textOnly?read(url,'text'):read(url+'?preview=lines','json'));
                        data=await layouts.get(source);
                        if (!current()) return;
                    }
                    if (textOnly) {
                        const rows=data.split(/\r\n?|\n/).map(text=>({text}));
                        targets=connect(rows,items);
                        renderText(paper,rows);
                    } else {
                        pages=data.pages.map((lines,i)=>lines.map(line=>({...line,page:i+1})));
                        targets=connect(pages.flat(),items,source.photo_count>1);
                        if (!pdf && targets.length) {
                            const photos=[...paper.querySelectorAll('img')];
                            paper.replaceChildren(...photos.map((img,i)=>renderPage(img.closest('a') || img,pages[i] || [])));
                        }
                    }
                    const hint=proof.querySelector('.ph-original-hint span');
                    if (hint && !group) hint.textContent=targets.length ?
                        'Select a receipt item to find it in Purchase history.' : 'No items could be matched to this receipt.';
                }
                if (!Number.isInteger(number) || number<1 || !pages?.[number-1]) number=0;
                const matches=group?targets.filter(row=>group.has(row.item.uid)):
                    targets.filter(row=>row.item.uid===selection && (!number || pdf || row.page===number)).slice(0,1);
                // Spending identifies a specific occurrence within the group of printed lines.
                const row=matches.find(match=>match.item.uid===selection?.focusId) || matches[0];
                if (pdf && targets.length) {
                    const requested=number || row?.page || page || 1;
                    if (page!==requested) {
                        const img=new Image();
                        img.alt='Original receipt · Page '+requested+' of '+pages.length;
                        img.src=url+'?preview=page&page='+requested;
                        await img.decode();
                        if (!current()) return;
                        if (pages.length>1 && !updatePager)
                            updatePager=pager(paper,pages.length,n=>show(activeSelection,n));
                        page=requested;
                        updatePager?.(page);
                        paper.replaceChildren(renderPage(img,pages[page-1]));
                        paper.scrollTop=0;
                    }
                }
                if (viewerLink) {
                    const link=new URL(viewerLink.href);
                    if (row && (!pdf || row.page===page)) link.searchParams.set('line',row.item.uid);
                    else link.searchParams.delete('line');
                    if (page || row?.page) link.searchParams.set('page',page || row.page);
                    viewerLink.href=link.href;
                }
                if (!selection && number && !pdf) {
                    const photo=paper.querySelectorAll('img')[number-1];
                    photo?.scrollIntoView({block:'start'});
                }
                if (selection && !row) status.textContent=' · Line not found';
                if (!row) return;
                const visible=pdf?matches.filter(match=>match.page===page):matches;
                if (group && matches.length>1) {
                    status.textContent=' · '+matches.length+' matches';
                    if (pdf && visible.length!==matches.length) status.textContent+=' ('+visible.length+' on this page)';
                }
                if (!visible.length) return;
                const target=visible.includes(row)?row:visible[0];
                if (group) onGroupMatch?.(target.item.uid,target.page);
                if (!textOnly && !pdf) {
                    // Earlier photos contribute to the scroll offset of this line.
                    const images=[...paper.querySelectorAll('img')].slice(0,row.page);
                    await Promise.all(images.map(img=>{
                        img.loading='eager';
                        return img.decode();
                    }));
                    if (!current()) return;
                }
                highlight(paper,visible,target);
            } catch {
                // Keep the original-file link and regular preview available on failure.
                layouts.delete(source);
                if (current()) status.textContent=' · Preview unavailable';
            }
        }
        // Defer file reads and OCR until the user actually opens this receipt.
        proof.addEventListener('toggle',()=>{
            if (proof.open && !version) show();
        });
        return show;
    }

    async function openViewer(viewer) {
        const params=new URLSearchParams(location.search);
        const hint=viewer.querySelector('.ph-original-hint span');
        const query=new URLSearchParams({view:'history',viewer_user_id:user});
        const data=await read('/api/shopping/workspace?'+query,'json');
        if (!data.ok || data.viewer!==user) throw new Error('Account changed');
        const trip=data.history.find(group=>group.group===params.get('purchase'));
        const linked=trip && data.history.find(group=>group.linked_to===trip.group && group.matches?.includes(trip.group));
        const source=trip && attachment({group:trip,linked:linked && {group:linked}});
        if (!source || source.group!==params.get('receipt') || !trip.lines.length) {
            hint.textContent='This receipt is no longer attached to the purchase.';
            return;
        }
        const store=trip.store || trip.name || 'Shopping trip';
        document.title=store+' receipt · AI Pantry';
        viewer.querySelector('h1').textContent=store;
        const date=new Date(trip.date+'T12:00:00');
        if (!isNaN(date)) viewer.querySelector('header p').textContent=date.toLocaleDateString(undefined,{dateStyle:'full'});
        hint.textContent='Matching receipt items…';
        viewer.querySelector('.ph-original-content').insertAdjacentHTML('beforeend',body(source,null,'↗','Open file'));
        const show=bind(viewer,source,trip.lines,updateTripLink);
        const link=viewer.querySelector('header a');
        function updateTripLink(id,page) {
            const query=new URLSearchParams({purchase:trip.group});
            if (id) query.set('line',id);
            if (page) query.set('page',page);
            link.href='/purchase-history?'+query;
        }
        function selectLine(id,page) {
            updateTripLink(id,page);
            show(id,page);
        }
        const line=trip.lines.find(item=>item.uid===params.get('line'));
        selectLine(line?.uid,Number(params.get('page')));
        viewer.addEventListener('click',event=>{
            const button=event.target.closest('[data-receipt-item]');
            if (!button) return;
            const id=button.dataset.receiptItem, number=Number(button.dataset.receiptPage);
            selectLine(id,number);
            // Only the same user's original history tab may receive this navigation.
            const parent=window.opener;
            try {
                const sameUser=parent && !parent.closed && parent.location.origin===location.origin &&
                    parent.document.body.dataset.viewerUserId===document.body.dataset.viewerUserId;
                const result=sameUser && parent.PurchaseReceipt?.visit?.(trip.group,source.group,id,number);
                if (result) {
                    hint.textContent=result.message || trip.lines.find(item=>item.uid===id).name+' highlighted in '+result.view+'.';
                    if (result.view) parent.focus();
                    return;
                }
            } catch {
                // The opening tab may have navigated to another origin.
            }
            location.assign(link.href);
        });
        return message=>{
            if (message?.purchase!==trip.group || message.receipt!==source.group) return;
            const item=trip.lines.find(line=>line.uid===message.id);
            if (!item) return;
            if (Array.isArray(message.ids)) {
                hint.textContent=message.view+' · '+item.name;
                updateTripLink(item.uid);
                show({ids:new Set(message.ids),focusId:message.focusId});
            } else {
                hint.textContent=item.name+' selected in Trips.';
                selectLine(item.uid);
            }
        };
    }

    const viewer=document.querySelector('main.ph-original');
    if (viewer) {
        const ready=openViewer(viewer).catch(()=>{
            viewer.querySelector('.ph-original-hint span').textContent='Unable to load this receipt. Refresh the page to try again.';
        });
        // A click may arrive before this tab has finished loading the purchase.
        if (channel) channel.onmessage=async event=>{
            const select=await ready;
            select?.(event.data);
        };
    }
    return {bind,attachment,body,syncViewer};
})();
