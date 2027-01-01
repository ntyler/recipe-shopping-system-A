// A check never changes inventory. Only a reviewed package can be handed to the add form.
window.pantryLabel = (() => {
    const markup = `
        <div class="fl-page">
            <div class="pp-photo-tools">
                <button type="button" data-camera>Scan with camera</button>
                <button type="button" data-upload>Upload photo</button>
            </div>
            <p id="ppBarcodeHint">Photograph the barcode, ingredients or date on one package.</p>
            <div class="pp-analysis" hidden>
                <div class="pp-photos"></div>
                <small>Reading photos sends them to the AI provider and uses your allowance. Photos are cached privately for up to 7 days.</small>
                <button type="button" data-read>Read photos with AI</button>
            </div>
            <div class="pp-scan-note" aria-live="polite"></div>
            <div class="pp-intake" hidden>
                <label>Item name<input name="product_name" type="text" maxlength="240" autocomplete="off"
                    placeholder="Name on the package"></label>
                <div class="pp-stamp">
                    <label>Date type<select name="expiration_date_type">
                        <option value="use_by">Use by</option><option value="best_by">Best by</option>
                        <option value="expires">Expires</option>
                    </select></label>
                    <label>Printed date (optional)<input type="date" name="expiration_date" max="9999-12-31"></label>
                </div>
                <div class="pp-date-tools">
                    <button type="button" data-date>Scan date</button>
                    <small>Check the stamp on this package. Leave blank to skip.</small>
                </div>
            </div>
            <div class="pp-code-row">
                <label>Barcode<input type="text" inputmode="numeric" name="barcode" maxlength="18" pattern="[0-9]{6,18}"
                    placeholder="6–18 digits" aria-describedby="ppBarcodeHint"></label>
            </div>
            <label>Ingredients and label claims<textarea name="label" rows="3" maxlength="12000"
                placeholder="Type or paste the text from the package"></textarea></label>
            <div role="status"></div>
        </div>
        <div class="pp-reading" aria-live="polite" hidden>Reading photos…</div>`;

    function mount({dialog,viewer,review,run,check}) {
        const scanner = window.foodLabelScanner;
        const controller = new AbortController(), {signal} = controller;
        const form = dialog.querySelector('form'), fields = form.elements;
        const find = selector => form.querySelector(selector);
        const root = find('.pp-body'), footer = find('footer'), submit = find('[type=submit]');
        const results = find('[role=status]'), note = find('.pp-scan-note'), alert = find('[role=alert]');
        const code = fields.barcode, label = fields.label, name = fields.product_name;
        const day = fields.expiration_date, kind = fields.expiration_date_type;
        const photos = [], reading = find('.pp-reading');
        let adding = false, analyzed = false, partial = false, lookup;
        const show = message => { alert.textContent = message; };
        const camera = scanner.createCapture({root,viewport:root,show,addFiles});
        const add = document.createElement('button');
        add.type = 'button';
        add.textContent = 'Add to pantry';
        submit.before(add);
        add.onclick = () => run(async () => {
            if (code.value && !code.validity.valid) throw Error('Enter a barcode with 6–18 digits.');
            if (code.value && !lookup && !name.value) await checkLabel();
            mode(true);
        });
        const clearResults = () => {
            results.replaceChildren();
            lookup = null;
            show('');
        };
        code.oninput = () => {
            if (lookup && name.value === lookup.name) name.value = '';
            clearResults();
        };
        label.oninput = clearResults;
        day.oninput = kind.onchange = () => {
            // A corrected date must replace the earlier suggestion everywhere.
            note.textContent = partial ? 'Partial ingredient list. Verify it against the package.' : '';
            show('');
        };

        function mode(value) {
            adding = value;
            find('.pp-intake').hidden = !adding;
            name.required = adding && !review;
            add.hidden = adding;
            submit.textContent = adding ? (review ? 'Use details' : 'Save item') : 'Check rules';
            find('#ppTitle').lastChild.textContent = adding ? (review ? 'Scan package' : 'Add to pantry') : 'Check product label';
            show('');
            root.scrollTop = 0;
        }
        if (review) {
            name.value = review.product_name || '';
            code.value = review.barcode || '';
            label.value = review.ingredients || '';
            day.value = review.expiration_date || '';
            kind.value = review.expiration_date_type || 'use_by';
            analyzed = review.analyzed === '1';
            mode(true);
        }

        async function checkLabel() {
            lookup = await check(partial);
            if (!name.value && lookup.ingredient_name) name.value = lookup.name;
        }
        function dispose() {
            controller.abort();
            camera.stopCamera();
            photos.forEach(photo => URL.revokeObjectURL(photo.url));
            photos.length = 0;
        }
        function back() {
            if (camera.active) return camera.stopCamera();
            if (adding && !review) return mode(false);
            dispose();
            if (review) dialog.close();
            else return false;
        }
        dialog.addEventListener('close',dispose,{once:true,signal});
        dialog.addEventListener('cancel',event => {
            if (camera.active) {
                event.preventDefault();
                camera.stopCamera();
            }
        },{signal});
        scanner.cameraButton(find('[data-camera]')).onclick = () => camera.startCamera();
        find('[data-upload]').onclick = () => camera.picker();
        scanner.cameraButton(find('[data-date]')).onclick = () => camera.startCamera();
        find('[data-read]').onclick = readPhotos;

        function drawPhotos() {
            find('.pp-analysis').hidden = !photos.length;
            const strip = find('.pp-photos');
            strip.replaceChildren();
            for (const photo of photos) {
                const remove = document.createElement('button'), image = document.createElement('img');
                image.src = photo.url;
                image.alt = '';
                remove.type = 'button';
                remove.setAttribute('aria-label','Remove photo ' + (strip.childElementCount+1));
                remove.append(image,'×');
                remove.onclick = () => {
                    photos.splice(photos.indexOf(photo),1);
                    URL.revokeObjectURL(photo.url);
                    show('');
                    if (!photos.length) note.textContent = '';
                    drawPhotos();
                };
                strip.append(remove);
            }
        }
        async function addFiles(files) {
            if (signal.aborted || !files.length) return;
            const problem = scanner.photoError(files,photos);
            if (problem) return show(problem);
            show('');
            const incoming = Array.from(files,file => ({file,url:URL.createObjectURL(file)}));
            photos.push(...incoming);
            drawPhotos();
            root.scrollTop = 0;
            note.textContent = 'Read the photos to fill in the label and any visible date.';
            if (!window.BarcodeDetector || code.value) return;
            for (const photo of incoming) {
                let bitmap;
                try {
                    bitmap = await createImageBitmap(photo.file);
                    const matches = await new BarcodeDetector().detect(bitmap);
                    const match = matches.find(m => /^[0-9]{6,18}$/.test(m.rawValue));
                    if (!match || !photos.includes(photo) || code.value || signal.aborted || !reading.hidden) continue;
                    code.value = match.rawValue;
                    clearResults();
                    note.textContent = 'Barcode found. Check rules now or read the photos for ingredients and dates.';
                    return;
                } catch {
                    // Unsupported image formats and browsers still have the photo reader.
                } finally { bitmap?.close(); }
            }
        }

        async function readPhotos() {
            if (!photos.length || !reading.hidden) return;
            show('');
            reading.hidden = false;
            find('.fl-page').hidden = footer.hidden = true;
            try {
                const job = await scanner.uploadPhotos({action:'pantry_label',viewer,consent:true,
                    photos:photos.map(() => ({rotation:0}))},photos,signal);
                const {result} = await window.foodQuestions.waitForResult(job,
                    {signal,box:dialog,show,cancelHost:reading});
                if (signal.aborted) return;
                if (result.quality === 'mixed' || (result.barcode && code.value && result.barcode !== code.value))
                    throw Error('The photos may show different products. Check the barcode and use one package.');
                if (result.quality === 'unreadable') throw Error('Couldn’t read this photo. Try a closer photo or enter the details.');
                if (result.barcode && !code.value) {
                    code.value = result.barcode;
                    clearResults();
                }
                if (result.name && !name.value) name.value = result.name;
                if (result.ingredients && (!label.value || label.value === result.ingredients ||
                        confirm('Replace the current ingredients with the new label text?'))) {
                    label.value = result.ingredients;
                    partial = result.quality !== 'complete';
                    clearResults();
                }
                if (result.expiration_date && (!day.value || day.value === result.expiration_date ||
                        confirm('Replace the current date with ' + result.expiration_date + '?'))) {
                    day.value = result.expiration_date;
                    kind.value = result.expiration_date_type;
                }
                analyzed = true;
                for (const photo of photos.splice(0)) URL.revokeObjectURL(photo.url);
                drawPhotos();
                const message = [];
                if (day.value && result.expiration_date === day.value) {
                    message.push(kind.selectedOptions[0].text + ' ' + day.value + '.');
                } else if (day.value) message.push('Kept the date already entered.');
                else if (result.printed_date) message.push('Check “' + result.printed_date + '” and enter the date manually.');
                else message.push('No clear date found. Try a close-up of the stamp.');
                if (partial) message.push('Partial ingredient list. Verify it against the package.');
                else message.push('Review the details before saving.');
                note.textContent = message.join(' ');
            } catch (error) {
                if (!signal.aborted) show(error.message);
            } finally {
                reading.hidden = true;
                find('.fl-page').hidden = footer.hidden = false;
                root.scrollTop = 0;
            }
        }

        async function submitLabel() {
            if (camera.active || !reading.hidden) return;
            if (!adding) return checkLabel();
            if (!review && !name.value.trim()) throw Error('Enter an item name.');
            if (photos.length && !confirm('These photos haven’t been read with AI. Continue with only the values shown?')) return;
            const values = {from_label:'1', viewer, analyzed:analyzed ? '1' : '0',
                product_name:name.value.trim(), barcode:code.value.trim(), ingredients:label.value.trim(),
                expiration_date:day.value, expiration_date_type:kind.value};
            if (review) {
                review.apply(values);
                dialog.close();
                return;
            }
            const payload = new FormData();
            for (const [key,value] of Object.entries(values)) payload.set(key,value);
            payload.set('ingredient_name', lookup?.ingredient_name || values.product_name);
            payload.set('quantity','1');
            const response = await fetch('/pantry/items/add',{method:'POST',body:payload,
                headers:{'X-Pantry-Workspace':'1','X-Requested-With':'fetch'}});
            const saved = await response.json().catch(() => null);
            if (!response.ok || !saved?.ok) throw Error(saved?.error || saved?.message ||
                'Couldn’t confirm the save. Check your pantry before retrying.');
            dispose();
            const success = document.createElement('p');
            success.setAttribute('role','status');
            success.textContent = values.product_name + ' added to pantry.' + (day.value ?
                ' ' + kind.selectedOptions[0].text + ' ' + day.value + '.' : ' No date saved.');
            root.replaceChildren(success);
            footer.remove();
            find('#ppTitle').lastChild.textContent = 'Item added';
            window.dispatchEvent(new Event('pantry-updated'));
            if (window.pantryWorkspace?.active()) window.pantryWorkspace.refresh();
        }
        return {back,submit:submitLabel};
    }
    return {markup,mount};
})();
