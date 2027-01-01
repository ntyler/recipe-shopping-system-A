// A scanner is a view within the existing question dialog. Files stay in this view until Analyze.
window.foodLabelScanner = (() => {
    const kinds = {ingredient:'Ingredient', subingredient:'Subingredient', additive:'Additive',
        contains:'Contains', may_contain:'May contain', equipment:'Shared equipment', facility:'Shared facility',
        claim:'Package claim', certification:'Certification', uncertain:'Unclear'};
    const metadata = {name:'Product name',brand:'Brand',variant:'Variant',manufacturer:'Manufacturer',
        size:'Package size',barcode:'Barcode',language:'Label language'};
    const quality = {complete:'Panel read',partial:'Partial label',unreadable:'Unreadable label',
        mixed:'Different products detected',conflicting:'Conflicting panels'};
    const blocked = label => ['unreadable','mixed','conflicting'].includes(label.quality);
    const photoUrl = id => '/api/food_rules/labels/'+encodeURIComponent(id);
    const cameraButton = button => {
        const icon = document.createElement('span');
        icon.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3 6h4l2-3h6l2 3h4a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="4"/></svg>';
        icon.className = 'fl-camera';
        button.prepend(icon);
        return button;
    };

    function photoError(files,kept) {
        if (kept.length + files.length > 6) return 'Use up to six photos per product.';
        if ([...files].some(f => !/\.(png|jpe?g|webp|heic|heif)$/i.test(f.name) || !f.size || f.size > 10485760))
            return 'Use JPEG, PNG, WebP or HEIC images up to 10 MB each.';
        if ([...files,...kept.map(p=>p.file).filter(Boolean)].reduce((n,f) => n+f.size,0) > 24*1048576)
            return 'Choose up to 24 MB per product.';
    }

    async function uploadPhotos(payload,photos,signal) {
        const form = new FormData();
        form.append('payload',JSON.stringify(payload));
        for (const pic of photos) if (pic.file) form.append('photos',pic.file);
        const response = await fetch('/api/food_rules/questions',{method:'POST',body:form,signal});
        const data = await response.json().catch(()=>null);
        if (!response.ok || !data) throw Error(data?.error || 'Upload failed. Check the photos and retry.');
        return data;
    }

    // One camera lifecycle for recipe evidence and pantry intake. A late permission
    // response must never restart the camera after the user leaves the dialog.
    function createCapture({root,viewport,show,addFiles}) {
        let stream, camera, cameraTrigger, revision = 0;
        const el = tag => document.createElement(tag);
        const action = (text,handler,cls='') => {
            const button = el('button');
            button.type = 'button';
            button.className = cls;
            button.textContent = text;
            button.onclick = handler;
            return button;
        };
        function stopCamera() {
            revision++;
            stream?.getTracks().forEach(t => t.stop());
            stream = null;
            camera?.remove();
            camera = null;
            if (cameraTrigger) {
                root.querySelector('.fl-page').hidden = false;
                cameraTrigger.focus({preventScroll:true});
                cameraTrigger = null;
            }
        }
        function picker(capture=false, replace=-1) {
            const file = document.createElement('input');
            file.type = 'file';
            file.accept = 'image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif';
            file.multiple = !capture && replace < 0;
            if (capture) file.setAttribute('capture','environment');
            file.onchange = () => addFiles(file.files, replace);
            file.click();
        }
        async function startCamera(replace=-1) {
            if (matchMedia('(pointer: coarse)').matches || !navigator.mediaDevices?.getUserMedia)
                return picker(true,replace);
            stopCamera();
            const token = revision;
            const video = el('video');
            video.autoplay = video.muted = video.playsInline = true;
            video.setAttribute('aria-label','Live camera preview');
            camera = el('section');
            camera.className = 'fq-note fl-camera-view';
            const snap = action('Capture photo',() => {
                const canvas = el('canvas');
                canvas.width = video.videoWidth;
                canvas.height = video.videoHeight;
                canvas.getContext('2d').drawImage(video,0,0);
                snap.disabled = true;
                canvas.toBlob(blob => {
                    if (token !== revision) return;
                    stopCamera();
                    if (!blob) return show('Could not capture the photo. Try Upload Image.',true);
                    addFiles([new File([blob],'label.jpg',{type:'image/jpeg'})],replace);
                },'image/jpeg',0.94);
            },'fq-primary-btn');
            snap.disabled = true;
            video.onloadeddata = () => { snap.disabled = false; };
            const heading = el('strong'), buttons = el('div');
            heading.textContent = 'Keep the label flat and fill the frame';
            buttons.className = 'fq-actions';
            buttons.append(snap,action('Cancel camera',stopCamera));
            camera.append(heading, video, buttons);
            cameraTrigger = document.activeElement;
            root.querySelector('.fl-page').hidden = true;
            root.prepend(camera);
            camera.querySelector('button:last-child').focus({preventScroll:true});
            viewport.scrollTop = 0;
            try {
                const media = await navigator.mediaDevices.getUserMedia({audio:false,
                    video:{facingMode:{ideal:'environment'},width:{ideal:2200},height:{ideal:1600}}});
                if (token !== revision) return media.getTracks().forEach(t => t.stop());
                stream = media;
                video.srcObject = media;
                await video.play();
                if (token === revision) snap.focus({preventScroll:true});
            } catch {
                if (token !== revision) return;
                stopCamera();
                show('Camera unavailable. Allow camera access or choose Upload Image.',true);
            }
        }
        return {startCamera,stopCamera,picker,get active() { return Boolean(camera); }};
    }

    function mount({el,action,field,input,select,details,main,viewport,show,run,ai,request,back,
                    report,item,record,mode,draft,restoreDraft,saved}) {
        const controller = new AbortController(), {signal} = controller;
        const scope = {target:item.key, id:record.id, revision:record.revision};
        const today = new Date();
        const info = {date:record.date || draft.date || new Date(today - today.getTimezoneOffset()*60000).toISOString().slice(0,10),
            business:record.business || draft.business || report.business, location:record.location || draft.location || report.location,
            notes:record.notes || ''};
        const products = record.scan?.products.map(p => ({
            job:p.job, label:structuredClone(p.label), original:p.original, model:p.model,
            photos:p.photos.map(id => ({id,url:photoUrl(id),rotation:0}))
        })) || [{photos:[]}];
        const actions = (...buttons) => {
            const bar = el('div','','fq-actions');
            bar.append(...buttons);
            return bar;
        };
        const root = el('section','','fl-root');
        main.append(root);
        let active = products[0], zoom, selectedPhoto = 0;
        let confirmed = false, save, consent;
        const capture = createCapture({root,viewport,show,addFiles});
        const {startCamera,stopCamera,picker} = capture;
        function dispose() {
            controller.abort();
            stopCamera();
            for (const p of products) p.photos.forEach(release);
        }
        function release(pic) {
            if (pic.file) URL.revokeObjectURL(pic.url);
        }
        function goBack() {
            if (zoom) return closeZoom();
            if (capture.active) return stopCamera();
            back();
        }
        function switchProduct(p) {
            active = p;
            selectedPhoto = 0;
            draw();
            viewport.scrollTop = 0;
            if (p.label && !p.report) recheck();
        }
        function updateSave() {
            if (!save) return;
            save.disabled = !confirmed || products.some(p => !p.report || blocked(p.label) ||
                !(p.label.name.trim() || p.label.brand.trim())) || !info.business.trim() || !info.date;
        }
        function invalidate() {
            confirmed = false;
            if (consent) consent.checked = false;
            updateSave();
        }
        function changedPhotos() {
            active.label = active.job = active.original = active.report = null;
            selectedPhoto = 0;
            invalidate();
            stopCamera();
            draw();
        }
        function addFiles(files, replace=-1) {
            if (main.disabled || signal.aborted || !files.length || zoom) return;
            const kept = active.photos.filter((_,i) => i !== replace);
            const problem = photoError(files,kept);
            if (problem) return show(problem,true);
            if (active.label && !confirm('Changing photos requires new analysis and resets edits for this product. Continue?')) return;
            const pics = [...files].map(file => ({file, url:URL.createObjectURL(file), rotation:0}));
            if (replace >= 0) {
                release(active.photos[replace]);
                active.photos.splice(replace,1,...pics);
            } else active.photos.push(...pics);
            show('');
            changedPhotos();
        }
        root.addEventListener('dragover',e => e.preventDefault());
        root.addEventListener('drop',e => {
            e.preventDefault();
            e.stopPropagation();
            addFiles(e.dataTransfer.files);
        });
        main.closest('dialog').addEventListener('paste',e => {
            if (e.clipboardData.files.length) {
                e.preventDefault();
                e.stopPropagation();
                addFiles(e.clipboardData.files);
            }
        },{signal});

        function preview(pic,i) {
            const image = el('img');
            image.src = pic.url;
            image.alt = 'Label photo '+(i+1);
            image.style.transform = 'rotate('+pic.rotation+'deg)';
            image.onerror = () => {
                image.alt = 'Preview unavailable';
                show('Preview unavailable. For HEIC, try analysis or convert to JPEG.',true);
            };
            return image;
        }
        function closeZoom() {
            if (!zoom) return;
            zoom.viewer.remove();
            zoom.page.hidden = false;
            viewport.scrollTop = zoom.scroll;
            zoom.trigger?.focus({preventScroll:true});
            zoom = null;
        }
        function enlarge(i) {
            stopCamera();
            selectedPhoto = i;
            const pic = active.photos[i], viewer = el('div','','fl-viewer'), area = el('div','','fl-zoom');
            const image = preview(pic,i);
            const toggle = action('Zoom in',() => {
                toggle.textContent = area.classList.toggle('fl-expanded') ? 'Fit photo' : 'Zoom in';
            });
            const close = action('Back to label',closeZoom);
            area.append(image);
            viewer.append(actions(close,toggle,el('small','Photo '+(i+1))),area);
            zoom = {viewer,page:root.firstElementChild,trigger:document.activeElement,scroll:viewport.scrollTop};
            zoom.page.hidden = true;
            root.append(viewer);
            viewport.scrollTop = 0;
            close.focus();
        }
        function photoCard(pic, i) {
            const card = el('div','','fl-photo');
            const view = action('',()=>enlarge(i),'fl-thumb');
            view.setAttribute('aria-label','Enlarge photo '+(i+1));
            view.append(preview(pic,i),el('span',String(i+1)));
            const rotate = action('Rotate', () => {
                if (active.label && !confirm('Rotate and reset this product for new analysis?')) return;
                pic.rotation = (pic.rotation+90)%360;
                changedPhotos();
            });
            const remove = action('Remove',() => {
                if (active.label && !confirm('Remove the photo and reset this product for new analysis?')) return;
                release(active.photos.splice(i,1)[0]);
                changedPhotos();
            });
            card.append(view,actions(rotate,action('Retake',()=>startCamera(i)),remove));
            return card;
        }
        function photoSection(page) {
            const panel = el('div','','fl-capture');
            const buttons = actions(cameraButton(action('Take Photo',()=>startCamera())),action('Upload Image',()=>picker()));
            const count = active.photos.length;
            if (!count) panel.append(el('strong','Photograph the ingredients panel'),
                el('small','Include the full list and allergen warnings. Add the front for brand and product details. Avoid glare and use overlapping shots for curved containers.'));
            if (count < 6) panel.append(buttons,el('small','Or drop or paste images · JPEG, PNG, WebP or HEIC · 10 MB each'));
            if (count) {
                const strip = el('div','','fl-strip');
                active.photos.forEach((pic,i) => strip.append(photoCard(pic,i)));
                panel.append(strip);
            }
            if (active.label) {
                const edit = details('Photos · '+count+' of 6');
                edit.append(panel);
                page.append(edit);
            } else {
                const analyze = action('Analyze Label with AI',analyzeLabel,'fq-primary-btn');
                analyze.disabled = !count;
                page.append(panel,el('small','Analysis sends only these photos to the AI provider and uses your allowance. Avoid personal details. Location metadata is stripped. Unsaved scans are cached privately for up to 7 days. Saved photos stay with your private answer until deleted.'),analyze);
            }
        }
        function productPayload(p) { return {job:p.job,label:p.label}; }
        async function checkProduct(p) {
            p.report = await request('review_label',{...scope,product:productPayload(p)});
            p.model = p.report.model;
        }
        function recheck() {
            run(async () => {
                await checkProduct(active);
                if (!signal.aborted) draw();
                return 'Checked all active rules locally.';
            },'Rechecking dietary rules…');
        }
        function analyzeLabel() {
            stopCamera();
            const p = active;
            run(async () => {
                const specs = p.photos.map(({id,rotation}) => ({id,rotation}));
                const result = await ai('label',{target:scope.target,photos:specs},signal,
                    payload => uploadPhotos(payload,p.photos,signal));
                p.job = result.job;
                p.original = result.result.label;
                p.label = structuredClone(p.original);
                for (const row of p.label.findings) row.accepted = row.kind !== 'uncertain';
                if (!p.label.brand && !p.label.name && draft.product) p.label.name = draft.product;
                p.photos.forEach(release);
                p.photos = result.result.photos.map(id => ({id,url:photoUrl(id),rotation:0}));
                if (!info.business) info.business = (p.label.manufacturer || p.label.brand).slice(0,150);
                draw();
                if (blocked(p.label)) {
                    viewport.scrollTop = 0;
                    return 'Review the photos and try again.';
                }
                await checkProduct(p);
                if (!signal.aborted) {
                    draw();
                    viewport.scrollTop = 0;
                }
                return result.cached ? 'Reused this label. No new AI charge.' : 'Compare the results with the package before saving.';
            },'Reading the product label…');
        }
        function showChecks(panel) {
            const result = active.report;
            panel.replaceChildren();
            if (!result) {
                panel.append(el('small','Review your changes against the current profile before saving.'),
                    action('Recheck dietary rules',recheck));
                return;
            }
            const hits = result.checks.filter(c => c.matches.length);
            const remaining = result.checks.filter(c => !c.matches.length);
            panel.append(el('strong',result.checks.length ?
                hits.length+' of '+result.checks.length+' dietary checks have matches' : 'No active dietary rules'),
                el('small',result.profile+' · Missing or unclear wording cannot establish safety.'));
            const checkRow = check => {
                const match = check.matches[0];
                const term = active.label.findings[match.index].value;
                const row = details(check.label+' · '+match.status.toLowerCase()+' “'+term+'”'+
                    (check.matches.length > 1 ? ' +'+(check.matches.length-1) : ''));
                row.className = 'fl-check';
                row.append(el('small',check.people+' · '+check.category));
                for (const match of check.matches) {
                    const f = active.label.findings[match.index];
                    row.append(el('strong',[f.parent,f.value].filter(Boolean).join(' → ')),
                        el('p',kinds[f.kind]+' · “'+f.quote+'”'),
                        actions(action('Photo '+f.photo,()=>enlarge(f.photo-1)),el('small',match.reason)));
                }
                return row;
            };
            for (const check of hits.slice(0,3)) panel.append(checkRow(check));
            if (remaining.length || hits.length > 3) {
                const more = details('View all '+result.checks.length+' dietary checks');
                for (const check of hits.slice(3)) more.append(checkRow(check));
                for (const check of remaining) {
                    const row = el('div','','fq-line');
                    row.append(el('span',check.label),el('small',check.status));
                    more.append(row);
                }
                panel.append(more);
            }
        }
        function reviewSection(page) {
            const p = active, label = p.label;
            const summary = el('div','','fl-summary');
            const name = el('strong'), qualityLine = el('small');
            function summarize() {
                name.textContent = [label.brand,label.name,label.variant].filter(Boolean).join(' ') || 'Enter a product name or brand';
                const incomplete = label.findings.some(r=>!r.accepted || r.kind==='uncertain');
                qualityLine.textContent = [incomplete && label.quality==='complete' ? 'Partial review' : quality[label.quality],label.language,
                    label.findings.filter(f=>f.accepted).length+' of '+label.findings.length+' included'].filter(Boolean).join(' · ');
            }
            summarize();
            const cover = action('',()=>enlarge(0),'fl-thumb');
            cover.append(preview(p.photos[0],0));
            const caption = el('div');
            caption.append(name,qualityLine);
            summary.append(cover,caption);
            page.append(summary);
            if (label.guidance || label.quality !== 'complete') {
                const note = el('div','','fq-note');
                note.append(el('strong',quality[label.quality]),el('small',label.guidance || 'Add a clear photo of the complete panel.'),
                    action('Add or retake photos',()=>{
                        const photos = page.querySelector('details');
                        photos.open = true;
                        photos.scrollIntoView({block:'start'});
                    }));
                page.append(note);
                if (blocked(label)) return;
            }
            const checks = el('section','','fl-checks');
            const editor = details('Product details & label text');
            editor.className = 'fl-editor';
            const fields = el('div','','fq-fields');
            const dirty = () => {
                p.report = null;
                invalidate();
                showChecks(checks);
                summarize();
            };
            for (const [key, title] of Object.entries(metadata)) {
                const node = field(fields,title,input('text',180),label[key]);
                node.oninput = () => { label[key] = node.value; summarize(); invalidate(); };
            }
            editor.append(fields);
            editor.open = !label.name && !label.brand;
            label.panels.forEach((panel,i) => {
                editor.append(action('Enlarge photo '+(i+1),()=>enlarge(i)));
                const text = field(editor,'Label text · Photo '+(i+1),input('textarea',10000),panel.text);
                text.rows = 4;
                text.oninput = () => { panel.text = text.value; dirty(); };
                if (panel.english) {
                    const english = field(editor,'English translation · Photo '+(i+1),input('textarea',10000),panel.english);
                    english.rows = 3;
                    english.oninput = () => { panel.english = english.value; invalidate(); };
                }
                const original = details('Original AI transcription · Photo '+(i+1));
                original.append(el('p',p.original.panels[i].text));
                editor.append(original);
            });
            const findings = details('Review ingredients & warnings ('+label.findings.length+')');
            findings.className = 'fl-findings';
            findings.append(el('small','Include only what you can verify in the photos. Expand a finding to correct its wording, source or type.'));
            const list = el('div');
            const photoChoices = Object.fromEntries(p.photos.map((pic,i) => [i+1,'Photo '+(i+1)]));
            function finding(row) {
                const line = el('div','','fl-finding');
                const accepted = field(line,row.value || 'New finding',input('checkbox'),row.accepted);
                const edit = details(kinds[row.kind]);
                const source = action('Photo '+row.photo,()=>enlarge(row.photo-1));
                const inputs = el('div','','fq-fields');
                const type = field(inputs,'Finding type',select(kinds),row.kind);
                const value = field(inputs,'English term',input('text',100),row.value);
                const parent = field(inputs,'Part of (optional)',input('text',200),row.parent);
                const number = field(inputs,'Evidence photo',select(photoChoices),row.photo);
                const quote = field(edit,'Exact label quote',input('textarea',500),row.quote);
                edit.append(inputs,source);
                const sync = () => {
                    Object.assign(row,{kind:type.value,value:value.value,quote:quote.value,
                        parent:parent.value,photo:Number(number.value),accepted:accepted.checked});
                    source.textContent = 'Photo '+row.photo;
                    accepted.parentNode.lastChild.textContent = row.value || 'New finding';
                    edit.firstChild.textContent = kinds[row.kind];
                    dirty();
                };
                line.oninput = sync;
                if (!row.value) edit.append(action('Remove finding',()=>{
                    label.findings.splice(label.findings.indexOf(row),1);
                    findings.firstChild.textContent = 'Review ingredients & warnings ('+label.findings.length+')';
                    line.remove();
                    dirty();
                }));
                edit.ontoggle = () => line.classList.toggle('is-open',edit.open);
                line.append(edit);
                list.append(line);
                return edit;
            }
            label.findings.forEach(finding);
            findings.append(list,action('Add finding',()=>{
                const row = {kind:'ingredient',value:'',quote:'',parent:'',photo:selectedPhoto+1,accepted:true};
                label.findings.push(row);
                const edit = finding(row);
                edit.open = true;
                edit.querySelector('input').focus();
                findings.firstChild.textContent = 'Review ingredients & warnings ('+label.findings.length+')';
                dirty();
            }));
            page.append(editor);
            if (label.findings.length) {
                const text = el('div','','fl-list');
                for (const [key,title] of Object.entries(kinds)) {
                    const rows = label.findings.filter(r=>r.kind===key && r.accepted);
                    if (!rows.length) continue;
                    const line = el('div');
                    line.append(el('strong',title+' · '),rows.map(r=>r.parent ? r.parent+' → '+r.value : r.value).join(', '));
                    text.append(line);
                }
                const all = details('What’s on this label?');
                all.append(text);
                all.open = label.findings.length <= 6 && !matchMedia('(max-width: 600px)').matches;
                page.append(all);
                findings.addEventListener('input',()=>{ all.open = false; all.hidden = true; });
            }
            showChecks(checks);
            page.append(findings,checks);
            const provenance = details('Scan information');
            provenance.append(el('small',[p.model,record.confirmed_at && 'Last reviewed '+record.date,
                'Scanned product label','Only included findings are used. Claims stay separate from ingredients.'].filter(Boolean).join(' · ')));
            page.append(provenance);
        }
        function saveSection(page) {
            const section = details('Source & date · '+(info.business || 'Add source')+' · '+info.date);
            section.open = !info.business;
            const fields = el('div','','fq-fields');
            for (const [key,name] of Object.entries({business:'Source or business', location:'Location (optional)',date:'Label date',notes:'Private label notes'})) {
                const node = field(fields,name,input(key === 'date' ? 'date' : 'text',key==='notes'?1000:key==='location'?200:150),info[key]);
                node.oninput = () => {
                    info[key] = node.value;
                    section.firstChild.textContent = 'Source & date · '+(info.business || 'Add source')+' · '+info.date;
                    invalidate();
                };
            }
            section.append(fields);
            page.append(section,el('small','Saves privately for this source and ingredient. Recheck after 90 days.'+
                (restoreDraft ? ' Your typed answer stays separate.' : '')));
            consent = field(page,'I checked the included findings against the photos.',input('checkbox'),confirmed);
            consent.onchange = () => { confirmed = consent.checked; updateSave(); };
            save = action('Save and recheck',()=>run(async () => {
                const updated = await request('save',{...scope,...info,confirm:confirmed,products:products.map(productPayload)});
                if (!signal.aborted) saved(updated);
                return 'Label saved and Food Review updated.';
            },'Saving reviewed label evidence…'),'fq-primary-btn');
            updateSave();
            if (products.some(p => p !== active && (!p.report || blocked(p.label))))
                page.append(el('small','Review each product before saving.'));
            page.append(save);
        }
        function draw() {
            stopCamera();
            const page = el('div','','fl-page');
            const top = el('div','','fq-line');
            top.append(action('Back',back),el('strong',item.name));
            page.append(top);
            if (report.items.length > 1 && !restoreDraft && !record.id) {
                const target = field(page,'Applies to',select(Object.fromEntries(report.items.map(r=>[r.key,r.name]))),item.key);
                target.disabled = products.some(p=>p.photos.length);
                target.onchange = () => {
                    scope.target = target.value;
                    item = report.items.find(r=>r.key===target.value);
                    draw();
                };
            }
            const tabs = actions();
            products.forEach((p,i) => {
                const tab = action('Product '+(i+1),()=>switchProduct(p));
                tab.setAttribute('aria-pressed',String(p===active));
                tabs.append(tab);
            });
            if (products.length < 6) tabs.append(action('+ Add product',()=>{
                const p = {photos:[]};
                products.push(p);
                invalidate();
                switchProduct(p);
            }));
            if (products.length > 1) tabs.append(action('Remove product',()=>{
                if (active.photos.length && !confirm('Remove this product from the scan?')) return;
                products.splice(products.indexOf(active),1);
                active.photos.forEach(release);
                invalidate();
                switchProduct(products[0]);
            }));
            page.append(tabs);
            if (!active.label) page.append(el('small','Group photos of the same package here. Add a product for each separate container.'));
            photoSection(page);
            if (active.label) {
                reviewSection(page);
                if (!blocked(active.label)) saveSection(page);
            }
            root.replaceChildren(page);
        }
        draw();
        root.querySelector('button').focus({preventScroll:true});
        if (mode === 'upload') picker();
        if (mode === 'camera') startCamera();
        if (record.scan) recheck();
        return {dispose,back:goBack};
    }
    return {mount,cameraButton,createCapture,photoError,uploadPhotos};
})();
