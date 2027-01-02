// Recipe and pantry photos wait for explicit analysis. The rules camera can
// opt into reading a batch after the shopper pauses on a new view.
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

    const maxPhotos = 6;
    function photoError(files,kept) {
        if (kept.length + files.length > maxPhotos) return 'Use up to six photos per product.';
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

    // Compare small tiles in the middle of the preview. Use local contrast as well
    // as tone so differently printed panels on the same background can be distinct.
    const tileSize = 12;
    function packageView(video, ctx) {
        const {videoWidth:w,videoHeight:h} = video;
        const {width,height} = ctx.canvas;
        ctx.drawImage(video,w*.1,h*.1,w*.8,h*.8,0,0,width,height);
        const pixels = ctx.getImageData(0,0,width,height).data;
        const columns = width/tileSize, area = tileSize*tileSize;
        const tiles = new Float32Array(columns * (height/tileSize) * 2);
        let total = 0, edges = 0, sharp = 0;
        for (let y=0; y<height; y++) {
            for (let x=0; x<width; x++) {
                const i = (y*width+x)*4;
                const gray = (pixels[i]+2*pixels[i+1]+pixels[i+2]) / 4;
                pixels[i] = gray;
                const tile = (Math.floor(y/tileSize)*columns+Math.floor(x/tileSize))*2;
                tiles[tile] += gray / area;
                total += gray;
                const contrast = Math.max(x ? Math.abs(gray-pixels[i-4]) : 0,
                    y ? Math.abs(gray-pixels[i-4*width]) : 0);
                if (contrast > 12) edges++;
                if (contrast > 40) {
                    sharp++;
                    tiles[tile+1] += 255 / area;
                }
            }
        }
        const exposure = total/(width*height);
        // Ignore global changes from the camera's automatic exposure.
        for (let i=0; i<tiles.length; i+=2) tiles[i] -= exposure;
        const detail = sharp > width*height*.008 && sharp > edges*.16;
        return {tiles,detail,exposure};
    }

    function viewDifference(a,b) {
        let sum = 0;
        for (let i=0; i<a.length; i++) sum += Math.abs(a[i]-b[i]);
        return sum * 2 / a.length;
    }

    // A UPC may also be reported as an EAN with a leading zero.
    const sameBarcode = (a,b) => a.padStart(14,'0') === b.padStart(14,'0');

    function watchPackage({camera,video,heading,snap,done,photos,signatures,capture,signal,autoRead,speakHint,resetProduct}) {
        camera.classList.add('fl-auto');
        heading.textContent = 'Rotate the package slowly';
        const count = document.createElement('span');
        heading.append(count);
        const instructions = document.createElement('small');
        const prompt = 'Show the ingredients and warnings. Pause for the automatic rule check.';
        instructions.textContent = prompt;
        heading.after(instructions);
        const hint = document.createElement('div');
        hint.className = 'fl-guidance';
        hint.setAttribute('aria-live','polite');
        hint.textContent = 'Starting camera…';
        const strip = document.createElement('div');
        strip.className = 'fl-views';
        video.after(hint,strip);
        const canvas = document.createElement('canvas');
        canvas.width = 20*tileSize;
        canvas.height = 15*tileSize;
        const ctx = canvas.getContext('2d',{willReadFrequently:true});
        let previous, steady = 0, next = 0, pendingRead, reading;
        let waiting, dateScan, empty = 0, removed = false;
        // Sample the current condition instead of queuing speech. If a result
        // is still playing, only the hint that still applies can follow it.
        const announced = new Set();
        let candidate, due;
        function suggest(message,delay=1000) {
            if (!speakHint) return;
            const now = performance.now();
            if (message!==candidate) {
                candidate = message;
                due = now+delay;
            }
            if (message && now>=due && !announced.has(message) && speakHint(message))
                announced.add(message);
        }
        function resetHints() {
            candidate = null;
            announced.clear();
        }
        function startNext(delay=0) {
            finishDate();
            clearTimeout(pendingRead);
            pendingRead = null;
            reading?.abort();
            reading = null;
            snap.disabled = false;
            resetProduct();
            waiting = null;
            resetHints();
            camera.classList.remove('fl-next');
            heading.hidden = instructions.hidden = strip.hidden = false;
            instructions.textContent = prompt;
            hint.textContent = 'Hold steady for auto-capture…';
            snap.textContent = 'Capture photo';
            steady = 0;
            next = performance.now()+delay;
            render();
        }
        const ready = 'Ready for the next product.';
        function guideNext() {
            const message = removed ? 'Ready for the next product. Hold the label steady.' :
                'Move this package out of view briefly, then show the next label.';
            if (hint.textContent!==message) hint.textContent = message;
            if (!announced.has(ready)) {
                if (removed) suggest(ready,0);
                else suggest('Move this package out of view.');
            }
        }
        function waitForNext(product,panels) {
            waiting = {product,panels,retryAt:0};
            if (product.barcode && window.BarcodeDetector) {
                try { waiting.detector = new BarcodeDetector(); } catch { /* Use visual separation. */ }
            }
            camera.classList.add('fl-next');
            heading.hidden = instructions.hidden = strip.hidden = true;
            strip.replaceChildren();
            guideNext();
            snap.textContent = 'Next product';
            done.textContent = 'Done';
        }
        // A new angle alone isn't a reason to upload another photo. Look for
        // a different barcode locally, or a new panel after a break between items.
        async function checkNext(tiles) {
            const current = waiting;
            if (current.detecting || performance.now()<current.retryAt) return;
            if (current.detector) {
                current.detecting = true;
                current.retryAt = performance.now()+700;
                let codes;
                try {
                    const matches = await current.detector.detect(video);
                    codes = matches.filter(m => /^[0-9]{6,18}$/.test(m.rawValue));
                } catch { current.detector = null; }
                finally { current.detecting = false; }
                if (waiting!==current || dateScan || signal.aborted || document.hidden ||
                    steady<3 || viewDifference(tiles,previous)>=10) return;
                if (codes?.length) {
                    if (codes.length===1 && !sameBarcode(codes[0].rawValue,current.product.barcode))
                        return startNext();
                    removed = false;
                    return;
                }
            }
            if (!removed) return;
            if (current.panels.some(panel=>viewDifference(tiles,panel)<18)) removed = false;
            else startNext();
        }
        // A date close-up belongs to the checked item. Keep it separate from
        // the ingredient photos and suspend product switching until it settles.
        const closeCamera = done.onclick;
        const maxAutoDates = 3;
        function requestDate(read,announce,quantity,initial) {
            if (!waiting || dateScan || signal.aborted) return;
            return new Promise(resolve=>{
                dateScan = {read,announce,resolve,quantity,attempts:0};
                camera.classList.add('fl-date');
                done.onclick = () => dateScan.reviewing ? reviewDate() : finishDate({skipped:true});
                reviewDate(initial);
            });
        }
        // A dictated date takes precedence over any photo still being read.
        // Keep the preview live but pause new captures until the user answers.
        function reviewDate(input) {
            dateScan.controller?.abort();
            // A count mismatch has editable groups, but no validated batches yet.
            dateScan.pending = input?.date || input?.groups ? input : null;
            dateScan.reviewing = !!(input?.date || input?.split);
            dateScan.canSave = !!(input?.date || input?.batches);
            if (input?.quantity) dateScan.quantity = input.quantity;
            snap.disabled = false;
            snap.textContent = input?.batches ? 'Save dates' : input?.date ? 'Save date' : 'Capture date';
            done.textContent = dateScan.reviewing ? 'Try again' : 'Skip date';
            steady = 0;
            next = performance.now()+1000;
            const batch = dateScan.quantity>1 ? ' for all '+dateScan.quantity+' packages' : input?.quantity===1 ? ' for 1 package' : '';
            let message = input?.message;
            if (input?.batches) message = input.reviewLabel+'. Say “yes” to add all '+input.quantity+' to your pantry, or change a count, a date, or both.';
            else if (input?.date) message = input.label+batch+(dateScan.quantity>1 ?
                '. Say “yes” to save or tell me how many expire on each date.' : '. Say “yes” to save or “no” to try again.');
            else if (!message && batch) message = 'Show the expiration date'+batch+' or tell me how many expire on each date.';
            datePrompt(message || 'Show the expiration date or say it, like “next Friday”. Say “skip date” to save without one.');
        }
        function datePrompt(message,remember=true) {
            if (remember) dateScan.message = message;
            hint.textContent = message;
            dateScan.announce(message,!!dateScan.pending?.groups);
        }
        function finishDate(result) {
            if (!dateScan) return;
            const scan = dateScan;
            dateScan = null;
            scan.controller?.abort();
            camera.classList.remove('fl-date');
            done.onclick = closeCamera;
            done.textContent = 'Done';
            snap.textContent = 'Next product';
            snap.disabled = false;
            steady = 0;
            // A shopper can already have set the product aside while
            // confirming. Preserve a clear frame, not a gap during rotation.
            removed = empty>=3;
            next = performance.now()+1200;
            // It's still the same package. Don't repeat the move-away cue
            // over the next voice command, but allow a fresh removal cue.
            candidate = null;
            if (!removed) announced.delete(ready);
            guideNext();
            scan.resolve(result && {...result,quantity:scan.quantity});
        }
        async function captureDate() {
            const scan = dateScan;
            if (!scan || snap.disabled || signal.aborted || video.readyState<2) return;
            const controller = scan.controller = new AbortController();
            snap.disabled = true;
            hint.textContent = 'Reading the printed date…';
            if (previous) waiting.panels.push(previous);
            scan.attempts++;
            try {
                const file = await cameraPhoto(video);
                if (controller.signal.aborted) return;
                const result = await scan.read(file,controller.signal,hint);
                if (controller.signal.aborted) return;
                if (result.date) return scan.quantity>1 ? reviewDate(result) : finishDate(result);
                const retry = scan.attempts>=maxAutoDates ? ' Say the date, “capture date” or “skip date”.' :
                    ' Say the date or show a closer view.';
                datePrompt(result.message+retry);
            } catch {
                if (controller.signal.aborted) return;
                scan.attempts = maxAutoDates;
                datePrompt('Couldn’t read the date. Say the date, “capture date” or “skip date”.');
            } finally {
                if (!controller.signal.aborted) {
                    snap.disabled = false;
                    steady = 0;
                    next = performance.now()+1500;
                }
            }
        }
        function dateCommand(command,parseStamp) {
            if (!dateScan) return false;
            if (command==='skip date') finishDate({skipped:true});
            else if (command==='capture date') {
                if (dateScan.reviewing) reviewDate();
                captureDate();
            }
            else if (command==='repeat that') datePrompt(dateScan.message);
            else if (command==='cancel add') {
                dateScan.announce('Pantry addition canceled.');
                finishDate();
            }
            else if (dateScan.canSave && ['yes','confirm','save date','save dates','yes please'].includes(command))
                finishDate(dateScan.pending);
            else if (dateScan.reviewing && ['no','try again','change date'].includes(command)) reviewDate();
            else {
                const input = parseStamp(command,dateScan.quantity,dateScan.pending);
                if (!input) return false;
                if (input.keepDates) {
                    // Keep the proposal and its clean readback for “repeat that”.
                    datePrompt(input.message+' '+dateScan.message,false);
                } else reviewDate(input);
            }
            return true;
        }
        snap.onclick = () => {
            if (dateScan?.canSave) finishDate(dateScan.pending);
            else if (dateScan) captureDate();
            else if (waiting) startNext();
            else capture(previous);
        };
        // Allow a continuous turn to collect several views in one AI read. Hold
        // capture during the read so its result always describes the whole batch.
        async function readAfterPause() {
            pendingRead = null;
            if (signal.aborted || document.hidden || snap.disabled || reading) return;
            // A spoken skip cancels only this product, preserving the camera.
            const request = reading = new AbortController();
            snap.disabled = true;
            empty = 0;
            removed = false;
            hint.textContent = 'Reading the label…';
            try {
                const panels = photos.map(photo=>signatures.get(photo.file)).filter(Boolean);
                const product = await autoRead({signal:request.signal,progress:hint,instructions});
                if (product && !request.signal.aborted) waitForNext(product,panels);
            } finally {
                if (!request.signal.aborted) {
                    reading = null;
                    snap.disabled = false;
                    steady = 0;
                    next = performance.now()+1200;
                }
            }
        }
        function render() {
            count.textContent = photos.length+' of '+maxPhotos;
            done.textContent = photos.length ? 'Review manually' : 'Back';
            strip.replaceChildren();
            for (let i=0; i<maxPhotos; i++) {
                const slot = document.createElement('span');
                if (photos[i]) {
                    const img = document.createElement('img');
                    img.alt = 'Captured view '+(i+1);
                    img.src = photos[i].url;
                    slot.append(img);
                }
                strip.append(slot);
            }
        }
        render();
        function sample() {
            if (video.readyState < 2 || !video.videoWidth || document.hidden) return;
            const view = packageView(video,ctx);
            // The shopper can lift the first package away while its check runs.
            if (reading || waiting) {
                empty = !view.detail || view.exposure<25 ? empty+1 : 0;
                if (empty>=3) removed = true;
            }
            if (reading || snap.disabled) return;
            // A slow turn is fine. Wait for three similar samples after a fast
            // movement and require a larger change from every saved angle.
            steady = view.detail && previous && viewDifference(view.tiles,previous)<10 ? steady+1 : 0;
            previous = view.tiles;
            if (dateScan) {
                // Never keep uploading a stationary panel. Further attempts
                // after three new views require an explicit capture command.
                if (!dateScan.reviewing && dateScan.attempts<maxAutoDates && steady>=3 && view.exposure>=25 && performance.now()>=next &&
                    !waiting.panels.some(panel=>viewDifference(view.tiles,panel)<18)) captureDate();
                return;
            }
            if (waiting) {
                guideNext();
                if (!empty && steady>=3 && performance.now()>=next) checkNext(view.tiles);
                return;
            }
            if (performance.now() < next) return;
            const seen = photos.some(p=>{
                const saved = signatures.get(p.file);
                return saved && viewDifference(view.tiles,saved)<18;
            });
            let message, cue;
            if (view.exposure<25) message = cue = 'Move the label into better light.';
            else if (!view.detail) {
                message = 'Move closer or adjust the focus.';
                cue = 'Move the package closer and hold it steady.';
            } else if (seen) {
                message = 'Turn to another side or show the label closer.';
                if (steady>=2) cue = 'Rotate the package slowly to show another side.';
            } else if (steady<2) message = 'Hold steady for auto-capture…';
            else return capture(view.tiles);
            if (hint.textContent!==message) hint.textContent = message;
            // A pause may already give us a complete label. Wait for the read
            // before asking the shopper to change the view.
            if (!pendingRead) suggest(cue);
        }
        const timer = setInterval(()=>{
            try { sample(); } catch {
                clearInterval(timer);
                hint.textContent = 'Auto-capture unavailable. Take photos manually.';
            }
        },160);
        signal.addEventListener('abort',()=>{
            finishDate();
            clearInterval(timer);
            clearTimeout(pendingRead);
            reading?.abort();
        },{once:true});
        return {
            currentProduct:()=>waiting?.product,
            requestDate,dateCommand,
            nextProduct:()=>startNext(1500),
            added() {
                render();
                resetHints();
                steady = 0;
                next = performance.now()+1400;
                hint.textContent = 'Photo '+photos.length+' captured. Turn or pause to check.';
                clearTimeout(pendingRead);
                if (autoRead) pendingRead = setTimeout(readAfterPause,photos.length>=maxPhotos ? 0 : 2500);
            }
        };
    }

    async function cameraPhoto(video) {
        const canvas = document.createElement('canvas');
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext('2d').drawImage(video,0,0);
        const blob = await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',0.94));
        if (!blob) throw Error('Could not capture the photo. Try uploading an image.');
        return new File([blob],'label.jpg',{type:'image/jpeg'});
    }

    // One camera lifecycle for recipe evidence and pantry intake. A late permission
    // response must never restart the camera after the user leaves the dialog.
    function createCapture({root,viewport,show,addFiles,autoPhotos,autoRead,onCamera,speakHint,onLive,resetProduct}) {
        let stream, camera, cameraTrigger, session;
        const signatures = new WeakMap();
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
            session?.abort();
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
            file.onchange = () => {
                const before = autoPhotos?.length;
                addFiles(file.files, replace);
                if (capture && autoRead && autoPhotos.length>before) autoRead();
            };
            file.click();
        }
        async function startCamera(replace=-1) {
            if ((!autoPhotos && matchMedia('(pointer: coarse)').matches) || !navigator.mediaDevices?.getUserMedia)
                return picker(true,replace);
            stopCamera();
            session = new AbortController();
            const {signal} = session;
            const video = el('video');
            video.autoplay = video.muted = video.playsInline = true;
            video.setAttribute('aria-label','Live camera preview');
            camera = el('section');
            camera.className = 'fq-note fl-camera-view';
            let guide, productIndex = 0;
            const snap = action('Capture photo',()=>capture(),'fq-primary-btn');
            const done = action('Cancel camera',stopCamera);
            async function capture(tiles) {
                if (snap.disabled || signal.aborted) return;
                const index = productIndex;
                snap.disabled = true;
                try {
                    const file = await cameraPhoto(video);
                    if (signal.aborted || index!==productIndex) return;
                    if (!guide) {
                        stopCamera();
                        return addFiles([file],replace);
                    }
                    const problem = photoError([file],autoPhotos);
                    if (problem) {
                        stopCamera();
                        return show(problem,true);
                    }
                    if (tiles) signatures.set(file,tiles);
                    addFiles([file]);
                    if (!autoRead && autoPhotos.length >= maxPhotos) return stopCamera();
                    guide.added();
                    snap.disabled = false;
                } catch (error) {
                    if (signal.aborted || index!==productIndex) return;
                    stopCamera();
                    show(error.message,true);
                }
            }
            snap.disabled = true;
            video.onloadeddata = () => { snap.disabled = false; };
            const heading = el('strong'), buttons = el('div');
            heading.textContent = 'Keep the label flat and fill the frame';
            buttons.className = 'fq-actions';
            buttons.append(snap,done);
            camera.append(heading, video, buttons);
            if (autoPhotos) {
                onCamera?.(signal);
                guide = watchPackage({camera,video,heading,snap,done,photos:autoPhotos,signatures,capture,signal,autoRead,speakHint,resetProduct});
                document.addEventListener('visibilitychange',()=>{ if (document.hidden) stopCamera(); },{signal});
                window.addEventListener('pagehide',stopCamera,{signal});
            }
            cameraTrigger = document.activeElement;
            root.querySelector('.fl-page').hidden = true;
            if (autoPhotos) root.querySelector('.fl-page').before(camera);
            else root.prepend(camera);
            camera.querySelector('button:last-child').focus({preventScroll:true});
            viewport.scrollTop = 0;
            try {
                const media = await navigator.mediaDevices.getUserMedia({audio:false,
                    video:{facingMode:{ideal:'environment'},width:{ideal:2200},height:{ideal:1600}}});
                if (signal.aborted) return media.getTracks().forEach(t => t.stop());
                stream = media;
                for (const track of stream.getVideoTracks()) track.addEventListener('ended',stopCamera,{signal});
                video.srcObject = media;
                await video.play();
                if (signal.aborted) return;
                snap.focus({preventScroll:true});
                if (guide) onLive?.({camera,signal,stopCamera,currentProduct:guide.currentProduct,
                    requestDate:guide.requestDate,dateCommand:guide.dateCommand,nextProduct(){
                    productIndex++;
                    guide.nextProduct();
                }});
            } catch {
                if (signal.aborted) return;
                stopCamera();
                show('Camera unavailable. Allow camera access or upload a photo.',true);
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
    return {mount,cameraButton,createCapture,photoError,uploadPhotos,maxPhotos,sameBarcode};
})();
