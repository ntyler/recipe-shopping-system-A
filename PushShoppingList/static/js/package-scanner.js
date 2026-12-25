// Product spot checks live in one dialog above the current assessment.
// Photo numbers never identify a panel on the server. Use its private id throughout.
const states = {
    confirmed_conflict:'× Confirmed conflict', possible_conflict:'! Possible conflict',
    insufficient_information:'? Needs more information', no_evident_conflict:'✓ No evident conflict',
    preference_met:'★ Preference met', preference_not_met:'☆ Preference not met',
    preference_unverified:'☆ Preference unverified', not_applicable:'Not applicable'
};
const kinds = {ingredient:'Ingredient', subingredient:'Subingredient', additive:'Additive', contains:'Contains',
    may_contain:'May contain', equipment:'Shared equipment', facility:'Shared facility', claim:'Claim',
    certification:'Certification', uncertain:'Unclear'};
const modes = {once:'Use once', remember:'Remember this product', preferred:'Save as preferred product'};
const identity = {name:'Product name', brand:'Brand', variant:'Variant', size:'Size', barcode:'UPC or GTIN'};
const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b=>b.toString(16).padStart(2,'0')).join('');
const photoURL = id => '/api/food_rules/labels/'+encodeURIComponent(id);
function el(tag, text='', cls='') {
    const n = document.createElement(tag);
    n.textContent = text;
    n.className = cls;
    return n;
}
function button(text, fn, cls='') {
    const b = el('button',text,cls);
    b.type = 'button';
    b.onclick = fn;
    return b;
}
function field(name, value, update, choices) {
    const label = el('label',name);
    const input = el(choices ? 'select' : 'input');
    if (choices) for (const [id,title] of Object.entries(choices)) input.add(new Option(title,id));
    input.setAttribute('aria-label',name);
    input.value = value || '';
    input.oninput = () => update(input.value);
    label.append(input);
    return label;
}
function tick(name, value, change) {
    const label = el('label',name,'pkg-tick');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = value;
    input.onchange = () => change(input.checked);
    label.prepend(input);
    return label;
}
function fold(title) {
    const node = el('details');
    node.append(el('summary',title));
    return node;
}
function link(id, title) {
    const node = el('a',title);
    node.href = photoURL(id);
    node.target = '_blank';
    node.rel = 'noopener';
    return node;
}
function results(checks,photos) {
    const list = el('div','','pkg-results');
    for (const c of checks) {
        const card = el('article','','pkg-result');
        const rule = el('div');
        rule.append(el('strong',c.label),el('small',c.people));
        if (c.before) {
            const original = el('div');
            original.append(el('small','Recipe'),el('span',states[c.before]));
            original.append(el('small',c.prior));
            rule.append(original);
        }
        const detail = el('div');
        detail.append(el('strong',c.status==='no_evident_conflict'?'✓ No evident conflict on the reviewed label':states[c.status] || c.status,c.status),el('p',c.reason));
        for (const proof of c.citations)
            detail.append(link(proof.photo,'“'+proof.quote+'” · Photo '+(photos.indexOf(proof.photo)+1)+' ↗'));
        if (c.after) detail.append(el('small','Assessment · '+states[c.after]+
            (c.before===c.after?' (unchanged)':' (changed)'),'pkg-change'));
        card.append(rule,detail);
        list.append(card);
    }
    if (!checks.length) list.append(el('p','No active rules for this selection.'));
    return list;
}

export function openScanner({box, matrix, row, button:origin, session, preview, refresh}) {
    const modal = el('dialog','','pkg-dialog');
    modal.setAttribute('aria-label','Check product labels');
    const header = el('header');
    const title = el('div');
    title.append(el('h2',row ? 'Check product' : 'Scan products'),
        el('small',[row?.ingredient,'Shopping for '+matrix.scope].filter(Boolean).join(' · ')));
    const close = button('×',()=>modal.close(),'pkg-close');
    close.setAttribute('aria-label','Close scanner');
    header.append(title,close);
    const steps = el('ol','','pkg-steps');
    const notice = el('div','','pkg-message');
    notice.setAttribute('role','status');
    const body = el('div','','pkg-body');
    const footer = el('footer');
    modal.append(header,steps,notice,body,footer);
    const controller = new AbortController();
    const {signal} = controller;
    const batch = uid();
    const rows = matrix.rows.filter(r=>(r.position || r.package_parent) && (!r.alternative || r===row));
    const choices = {'':'Choose ingredient'};
    for (const r of rows) choices[r.id] = (r.alternative ? 'Alternative · ' : '')+
        r.ingredient + (r.path ? ' · '+r.path : '')+' · row '+((r.position || r.parent_position)[0]+1)+'.'+((r.position || r.parent_position)[2]+1);
    const pages = [], groups = [];
    let busy=false, stage=0, records=[], serial=0, replacing, response, proposals;
    let chunkSize, previousServer=false, setupError='';
    const setMessage = (text,error=false)=>{
        notice.textContent = text;
        notice.classList.toggle('is-error',error);
    };
    async function request(action,extra={},file) {
        const draft = preview();
        const payload = {action:'package_'+action, session, batch, url:draft.url, ...extra};
        if (!['stage','extract','remove','progress'].includes(action)) {
            payload.version = matrix.product_version;
            payload.preview = draft;
        }
        if (action==='progress') payload.action = action;
        const options = {method:'POST',signal};
        if (file) {
            options.body = new FormData();
            options.body.append('payload',JSON.stringify(payload));
            options.body.append('photos',file);
        } else {
            options.headers = {'Content-Type':'application/json'};
            options.body = JSON.stringify(payload);
        }
        const res = await fetch('/api/food_rules/questions',options);
        const result = await res.json().catch(()=>({}));
        if (!res.ok || !result.ok) throw Error(result.error || 'Could not check this product. Try again.');
        return result;
    }
    async function run(fn, message='Checking…') {
        if (busy || signal.aborted) return;
        busy = body.inert = footer.inert = true;
        modal.setAttribute('aria-busy','true');
        setMessage(message);
        try {
            const msg = await fn();
            if (modal.open) setMessage(msg || '');
        } catch (e) {
            if (!signal.aborted) setMessage(e.message,true);
        } finally {
            busy = body.inert = footer.inert = false;
            modal.setAttribute('aria-busy','false');
        }
    }
    async function loadChecks() {
        try {
            const data=await request('list');
            // A long-running server may serve updated JS while still using the original
            // ten-photo API. That API requires explicit text and findings for every panel.
            const previous=data.vision_chunk_size===undefined;
            const size=previous ? 10 : data.vision_chunk_size;
            if (!Array.isArray(data.records) || !Number.isSafeInteger(size) || size<1)
                throw Error('Scanner settings are unavailable. Check the running app version.');
            previousServer=previous;
            chunkSize=size;
            records=data.records;
            setupError='';
        } catch (error) {
            if (signal.aborted) return;
            setupError=error.message;
            chunkSize=undefined;
            previousServer=false;
        }
        draw();
    }
    function finish() {
        modal.close();
        refresh();
    }
    function manage(action, record, params={}) {
        run(async()=>{
            await request(action,{id:record.id,revision:record.revision,...params});
            finish();
        });
    }
    function history() {
        const list = fold('Saved and current checks ('+records.length+')');
        list.className = 'pkg-library';
        for (const r of records) {
            const line = fold(r.title+' · '+(r.expired?'Expired':r.applied.length?'In use':modes[r.mode]));
            line.append(el('p',[r.label.barcode, r.source, r.date, modes[r.mode],
                r.expired ? 'Rescan required' : r.mode==='once' ? 'Current session only' : 'Recheck after 90 days'].filter(Boolean).join(' · ')));
            const photos = el('div','','pkg-actions');
            r.photos.forEach((id,i)=>photos.append(link(id,'Photo '+(i+1)+' ↗')));
            const actions = el('div','','pkg-actions');
            if (r.applied.length) actions.append(button('Remove from assessment',()=>manage('detach',r)));
            if (!r.expired && r.mode!=='once') {
                let target = row?.id || '';
                actions.append(field('Use for',target,v=>target=v,choices),button('Use saved label',()=>{
                    if (!target) return setMessage('Select an ingredient for this product.',true);
                    if (confirm('Confirm the exact brand, barcode, variant and unchanged formulation for '+choices[target]+'?'))
                        manage('reuse',r,{target,confirm:true});
                }));
            }
            if (r.mode==='preferred') actions.append(button('Remove preference',()=>manage('unprefer',r)));
            actions.append(button('Rescan & replace',()=>{
                replacing = r;
                draw();
                setMessage('Select a replacement package. The previous scan stays until you confirm.');
            }),button('Delete scan',()=>{
                if (confirm('Delete this scan and its product preference everywhere in your account?')) manage('delete',r);
            }));
            const transcript = fold('Reviewed and original text');
            r.label.panels.forEach((panel,i)=>{
                transcript.append(el('strong','Photo '+(i+1)),el('p',panel.text));
                const source = r.originals[i]?.panels[0].text;
                if (source && source!==panel.text) transcript.append(el('small','Original · '+source));
                for (const f of r.originals[i]?.findings || [])
                    transcript.append(el('small','Read · '+kinds[f.kind]+' · '+f.value+' · “'+f.quote+'”'));
                for (const f of r.label.findings.filter(f=>f.photo===i+1))
                    transcript.append(el('small',(f.accepted?'Included':'Excluded')+' · '+kinds[f.kind]+' · '+f.value+' · “'+f.quote+'”'));
            });
            line.append(photos,transcript,actions,results(r.findings,r.photos));
            list.append(line);
        }
        return list;
    }
    const groupName = g => 'Product '+g.number+(g.name ? ' · '+g.name : '');
    const members = g=>pages.filter(p=>p.group===g && !p.duplicate && p.id);
    function newGroup() {
        const g = {number:++serial, target:row?.id || '', mode:'once', reason:'Choose the matching recipe ingredient.'};
        groups.push(g);
        return g;
    }
    function picker(camera=false,replace) {
        const input = el('input');
        input.type='file';
        input.accept='image/jpeg,image/png,image/webp,image/heic,image/heif';
        input.multiple=!camera && !replace;
        if (camera) input.setAttribute('capture','environment');
        input.onchange=()=>run(async()=>{
            const selected = Array.from(input.files);
            if (!selected.length) return;
            if (replace) await remove(replace);
            for (const file of selected) pages.push({file,src:URL.createObjectURL(file),rotation:0});
            draw();
        });
        input.click();
    }
    async function release(p) {
        if (p.id && !p.duplicate) await request('remove',{photos:[p.id]});
        if (!p.duplicate) for (const other of pages) {
            if (other.duplicate && other.id===p.id) { delete other.duplicate; delete other.id; }
        }
        for (const key of ['id','duplicate','job','source','findings','text','group','error']) delete p[key];
    }
    async function remove(p) {
        await release(p);
        URL.revokeObjectURL(p.src);
        pages.splice(pages.indexOf(p),1);
        draw();
    }
    function thumbnail(p,i,editable) {
        const tile = el('article','','pkg-tile');
        const image = el('img');
        image.loading='lazy';
        image.src = p.src;
        image.alt = 'Package photo '+(i+1);
        image.style.transform='rotate('+p.rotation+'deg)';
        const wrap = el('a');
        wrap.href = p.src;
        wrap.target = '_blank';
        wrap.rel = 'noopener';
        wrap.append(image);
        const problem=['mixed','unreadable','conflicting'].includes(p.source?.quality);
        const label = p.duplicate?'Duplicate':p.error || (problem ? 'Retake · '+p.source.quality : p.source?.name || p.file.name);
        tile.append(wrap,el('small',(i+1)+' · '+label,problem||p.duplicate||p.error?'is-error':''));
        if (editable) {
            const actions = el('div','','pkg-actions');
            actions.append(button('Rotate',()=>run(async()=>{
                await release(p);
                p.rotation=(p.rotation+90)%360;
                draw();
            })),button('Retake',()=>picker(true,p)),button('Remove',()=>run(()=>remove(p))));
            tile.append(actions);
        } else if (!p.duplicate && p.id) {
            const destinations = {'':'Unmatched',...Object.fromEntries(groups.map(g=>[g.number,g.number+' · '+(g.name || 'New product')])),new:'＋ New product'};
            tile.append(field('Photo '+(i+1)+' belongs to',p.group?.number,v=>{
                const old=p.group;
                p.group=v==='new'?newGroup():groups.find(g=>String(g.number)===v);
                for (const g of [p.group,old].filter(Boolean)) {
                    g.edited=true;
                    g.warn=true;
                    g.reason='Photos changed. Check the package identity and ingredient again.';
                    if (!g.name && p.source) for (const key in identity) g[key]=p.source[key];
                }
                draw(true);
            },destinations));
        }
        if (!editable && !p.group && !p.duplicate && p.source?.guidance) tile.append(el('small',p.source.guidance));
        return tile;
    }
    function gallery(editable) {
        const grid = el('div','','pkg-gallery');
        pages.forEach((p,i)=>grid.append(thumbnail(p,i,editable)));
        return grid;
    }
    async function stagePhotos() {
        if (!pages.length) throw Error('Take or choose at least one photo.');
        for (const [index,p] of pages.entries()) {
            if (p.id) continue;
            setMessage('Preparing photo '+(index+1)+' of '+pages.length+'…');
            try {
                const result = await request('stage',{rotation:p.rotation},p.file);
                p.id=result.id;
                p.duplicate=pages.some(other=>other!==p && other.id===p.id && !other.duplicate);
                delete p.error;
            } catch(e) { p.error=e.message; }
        }
        if (pages.some(p=>!p.id)) {
            draw();
            throw Error('Some photos need attention. Retake or remove them, or retry. Valid photos are kept.');
        }
    }
    // Model group numbers are local to a request. Only reconcile distinct reads
    // when the package identity agrees and the complete panels do not disagree.
    function samePackage(a,b) {
        const normal = v=>(v || '').trim().toLowerCase().replace(/\s+/g,' ');
        const code = v=>(v || '').replace(/[\s-]/g,'');
        if (a.barcode && b.barcode && code(a.barcode)!==code(b.barcode)) return false;
        for (const k of ['name','brand','size','variant'])
            if (a[k] && b[k] && normal(a[k])!==normal(b[k])) return false;
        const identified = (code(a.barcode) && code(a.barcode)===code(b.barcode)) ||
            (a.brand && a.name && b.brand && b.name && normal(a.variant)===normal(b.variant) &&
             normal(a.size)===normal(b.size) && (a.variant || a.size));
        if (!identified) return false;
        const lists = new Set(pages.filter(p=>(p.group===a || p.group===b) && p.source?.quality==='complete')
            .map(p=>p.source.findings.filter(f=>['ingredient','subingredient','additive'].includes(f.kind))
                .map(f=>normal(f.value)).join('|')).filter(Boolean));
        return lists.size<=1;
    }
    async function readPart(part, previous) {
        let task=await request('extract',{photos:part.map(p=>p.id),consent:true});
        const job=task.job;
        for (let i=0;task.status!=='completed';i++) {
            if (i>180 || !['pending','queued','running','started','processing'].includes(task.status))
                throw Error(task.error || 'Reading unavailable. Retry or review manually.');
            await new Promise(resolve=>setTimeout(resolve,1000));
            task=await request('progress',{job});
        }
        const local = new Map();
        for (const reading of task.result.pages) {
            const p = part.find(f=>f.id===reading.id);
            if (!reading.label) { p.error=reading.error; continue; }
            p.job=job;
            p.source=reading.label;
            p.text=p.source.panels[0].text;
            p.findings=p.source.findings.map(f=>({...f,accepted:true}));
            delete p.error;
            delete p.group;
            if (!reading.group || ['mixed','conflicting'].includes(p.source.quality)) continue;
            if (!local.has(reading.group)) local.set(reading.group,newGroup());
            p.group=local.get(reading.group);
            for (const key in identity) p.group[key] ||= p.source[key];
        }
        const candidates=[...local.values()];
        const added=[];
        for (const g of candidates) {
            const matches=previous.filter(other=>samePackage(g,other));
            const match=matches.length===1 && matches[0];
            if (match && candidates.filter(other=>samePackage(other,match)).length===1) {
                for (const p of members(g)) p.group=match;
                for (const key in identity) match[key] ||= g[key];
                groups.splice(groups.indexOf(g),1);
            } else added.push(g);
        }
        previous.push(...added);
        if (added.length) {
            const report=await request('match',{labels:added.map(({name,variant})=>({name,variant}))});
            added.forEach((g,i)=>{
                const match=report.matches[i];
                g.target=row?.id || match.row;
                g.warn=!match.row || (row && row.id!==match.row);
                g.reason=g.warn?'Check this match. '+(match.row?'Suggested '+choices[match.row]+'. ':'')+match.reason:match.reason;
            });
        }
    }
    async function organize(ai) {
        if (ai && !chunkSize) throw Error('Retry loading scanner settings before reading photos.');
        await stagePhotos();
        const fresh = pages.filter(p=>!p.duplicate && !p.job);
        if (ai && fresh.length) {
            const previous=groups.filter(g=>!g.manual && !g.edited && !g.skip && members(g).length);
            for (let i=0;i<fresh.length;i+=chunkSize) {
                const part=fresh.slice(i,i+chunkSize);
                setMessage('Reading photos '+(i+1)+'–'+(i+part.length)+' of '+fresh.length+'…');
                try {
                    await readPart(part,previous);
                } catch(error) {
                    if (signal.aborted) return;
                    for (const p of part) if (!p.job) p.error='Reading incomplete';
                    draw();
                    throw Error(error.message+' Completed readings are kept. Retry unread photos or review manually.');
                }
            }
        }
        for (const p of pages) {
            if (p.duplicate || p.job) continue;
            p.text ||= '';
            p.findings ||= [];
            if (!ai && !p.group) p.group=groups.find(g=>g.manual) || Object.assign(newGroup(),{manual:true});
        }
        stage=1;
        draw();
    }

    function editor(p) {
        const foldout = fold('Photo '+(pages.indexOf(p)+1)+' · '+(p.source?.quality || 'Enter label text'));
        if (p.source?.guidance) foldout.append(el('p',p.source.guidance));
        const original = p.source?.panels[0];
        if (original) {
            const copy = fold('Original transcription');
            copy.append(el('p',original.text));
            if (original.english) copy.append(el('p',original.english));
            p.source.findings.forEach(f=>copy.append(el('small',kinds[f.kind]+' · '+f.value+' · “'+f.quote+'”')));
            foldout.append(copy);
        }
        const box = el('label','Reviewed label text');
        const text = el('textarea');
        text.rows=4;
        text.value=p.text;
        text.oninput=()=>p.text=text.value;
        box.append(text);
        foldout.append(link(p.id,'View photo ↗'),box,el('small','Include exact quotes. Unchecked or uncertain findings keep the label incomplete.'));
        const facts = el('div');
        function add(f) {
            const line = el('div','','pkg-fact');
            line.append(tick('Include',f.accepted,v=>f.accepted=v),
                field('Type',f.kind,v=>f.kind=v,kinds),field('Term',f.value,v=>f.value=v),
                field('Exact quote',f.quote,v=>f.quote=v));
            facts.append(line);
        }
        p.findings.forEach(add);
        foldout.append(facts,button('＋ Add finding',()=>{
            const fact={accepted:true,kind:'ingredient',value:'',quote:''};
            p.findings.push(fact);
            add(fact);
            facts.lastChild.querySelector('select').focus();
        }));
        foldout.open=!original;
        return foldout;
    }
    function groupCard(g) {
        const card = el('section','','pkg-product');
        const photos = members(g);
        const head = el('div','','pkg-group-head');
        head.append(el('h3',groupName(g)),el('small','Photos '+photos.map(p=>pages.indexOf(p)+1).join(', ')));
        card.append(head);
        const previews = el('div','','pkg-panels');
        for (const p of photos) {
            const panel = link(p.id,'');
            const img=el('img');
            img.loading='lazy';
            img.src=photoURL(p.id);
            img.alt='View photo '+(pages.indexOf(p)+1);
            panel.append(img);
            previews.append(panel);
        }
        card.append(previews);
        const grid = el('div','','pkg-fields');
        const reason = el('p',g.reason,g.warn?'pkg-flag':'pkg-hint');
        const target = field('Recipe ingredient',g.target,v=>{
            g.edited=true;
            g.target=v;
            g.reason='Manual match. Verify this package belongs to the selected ingredient.';
            reason.textContent=g.reason;
        },choices);
        const mode = field('Apply to',g.mode,v=>g.mode=v,modes);
        grid.append(target,mode);
        card.append(grid,reason);
        const identityFields = el('div','','pkg-identity');
        for (const [key,label] of Object.entries(identity))
            identityFields.append(field(label,g[key],v=>{g.edited=true;g[key]=v;head.firstChild.textContent=groupName(g);}));
        card.append(identityFields);
        card.append(el('small','Only remember an exact product with a confirmed barcode and brand. Check the variant and package size.'));
        for (const p of photos) card.append(editor(p));
        card.append(tick('Skip this product',g.skip,v=>g.skip=v));
        return card;
    }
    function reviewPage(p) {
        const ref={id:p.id,job:p.job};
        if (!previousServer && p.source && p.text===p.source.panels[0].text &&
            JSON.stringify(p.findings)===JSON.stringify(p.source.findings.map(f=>({...f,accepted:true}))))
            return {...ref,unchanged:true};
        return {...ref,text:p.text,findings:p.findings};
    }
    async function compare() {
        const included = groups.filter(g=>members(g).length && !g.skip);
        if (!included.length || included.some(g=>!g.target || !g.name?.trim()))
            throw Error('Choose a recipe ingredient and enter a product name for each included group.');
        if (replacing && included.length!==1) throw Error('Include only one replacement product.');
        proposals=included.map(g=>({
            ...Object.fromEntries(Object.keys(identity).map(k=>[k,g[k] || ''])),
            mode:g.mode, target:g.target, pages:members(g).map(reviewPage),
            replace:replacing && {id:replacing.id,revision:replacing.revision}
        }));
        response=await request('review',{products:proposals});
        stage=2;
        draw();
    }
    function draw(keep=false) {
        const scroll = body.scrollTop;
        if (stage<2) response=proposals=undefined;
        steps.replaceChildren(...['Photos','Match products','Review checks'].map((s,i)=>{
            const step=el('li',(i+1)+'  '+s);
            if (stage===i) step.setAttribute('aria-current','step');
            return step;
        }));
        body.replaceChildren();
        footer.replaceChildren();
        setMessage('');
        const cancel=button('Cancel',()=>modal.close());
        if (stage===0) {
            const needsUpdate=previousServer && pages.length>chunkSize;
            if (setupError || needsUpdate) {
                const warning=el('div','','pkg-flag');
                warning.setAttribute('role','alert');
                warning.append(el('p',setupError ||
                    'This server is still running the previous scanner. Restart AI Pantry and retry here to process all the photos.'),
                    button('Retry connection',()=>run(loadChecks,'Loading scanner settings…')));
                body.append(warning);
            }
            if (replacing) body.append(el('p','Replacing '+replacing.title+' after confirmation.'),button('Cancel replacement',()=>{replacing=null;draw();}));
            const hero = el('section','','pkg-intake');
            hero.append(el('h3',pages.length+(pages.length===1?' photo':' photos')),el('p',
                'Photograph the front, ingredients and allergen warnings. Different packages can be in any order.'));
            const actions = el('div','','pkg-actions');
            actions.append(button('Take photo',()=>picker(true),'pkg-primary'),button('Upload photos',()=>picker()));
            hero.append(actions,el('small','JPEG, PNG or WebP · up to 10 MB each. Convert unsupported HEIC images to JPEG.'));
            body.append(hero,gallery(true));
            const analyze = button('Read with AI',()=>run(()=>organize(true)),'pkg-primary');
            analyze.disabled=true;
            const unread=pages.filter(p=>!p.job && !p.duplicate).length;
            const requests=chunkSize ? Math.ceil(unread/chunkSize) : 0;
            const estimate=requests>1?' Up to '+requests+' requests for this scan.':'';
            body.append(tick('Send these package photos for AI reading. Uses my AI allowance.'+estimate,
                false,v=>analyze.disabled=!v || !chunkSize || needsUpdate));
            if (pages.some(p=>p.error))
                body.append(el('p','Retry reads only failed or new photos. Existing readings stay in this batch.','pkg-flag'));
            if (records.length) body.append(history());
            footer.append(cancel,button('Review manually',()=>run(()=>organize(false))),analyze);
        } else if (stage===1) {
            const totals = el('div','','pkg-meta');
            const duplicate=pages.filter(p=>p.duplicate).length;
            const unmatched=pages.filter(p=>!p.group && !p.duplicate).length;
            totals.append(el('span',groups.filter(g=>members(g).length).length+' products'),
                el('span',unmatched+' unmatched',unmatched?'pkg-flag':''),
                el('span',duplicate+' duplicate'+(duplicate===1?'':'')));
            body.append(el('h3','Check the photo groups'),totals,
                el('p','Move a photo to another product or choose New product to split a group. Unmatched and duplicate photos are skipped.'),
                gallery(false));
            for (const g of groups) if (members(g).length) body.append(groupCard(g));
            footer.append(button('‹ Photos',()=>{stage=0;draw();}),button('Check against rules',()=>run(compare),'pkg-primary'));
        } else {
            body.append(el('h3','Review before applying'),el('p',
                'These checks cover the photographed packages only. Preparation and other ingredients can change the result. “Not listed” does not establish absence.'));
            const skipped = pages.length-proposals.reduce((n,g)=>n+g.pages.length,0);
            if (skipped) body.append(el('p',skipped+' photos will be skipped.','pkg-hint'));
            for (const product of response.products) {
                const card=el('section','','pkg-product');
                card.append(el('h3',product.title),
                    el('small',[(product.alternative?'Alternative · ':'')+product.ingredient,modes[product.mode],
                        product.quality==='complete'?'Panel read':'Incomplete label'].join(' · ')),results(product.findings,pages.map(p=>p.id)));
                body.append(card);
            }
            const apply=button('Apply & recheck',()=>run(async()=>{
                await request('apply',{products:proposals,signature:response.signature,confirm:true});
                finish();
            },'Applying reviewed evidence…'),'pkg-primary');
            apply.disabled=true;
            body.append(tick('I checked the product matches and included findings against these photos.',false,v=>apply.disabled=!v));
            footer.append(button('‹ Edit matches',()=>{stage=1;draw();}),apply);
        }
        body.scrollTop=keep?scroll:0;
    }
    modal.addEventListener('close',()=>{
        controller.abort();
        pages.forEach(p=>URL.revokeObjectURL(p.src));
        modal.remove();
        if (origin.isConnected && box.open) origin.focus({preventScroll:true});
    },{once:true});
    box.addEventListener('close',()=>modal.close(),{once:true,signal});
    modal.onkeydown=e=>e.stopPropagation();
    document.body.append(modal);
    draw();
    modal.showModal();
    run(loadChecks,'Loading private checks…');
}
