        page.setDefaultTimeout(7000);
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        await page.emulateMedia({reducedMotion:'reduce'});
        const dir = process.env.RECIPE_SCREENSHOTS;
        const shot = async name => {
            if (dir) await page.screenshot({path:dir + '/' + name + '.png'});
        };
        const picture = (width, height) => ({contentType:'image/svg+xml',body:
            `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">
              <rect width="100%" height="100%" fill="#228855"/><circle cx="50%" cy="50%" r="25%" fill="#ffc756"/>
            </svg>`});
        const original = process.env.RECIPE_VIEWER_SAMPLE
            ? {path:process.env.RECIPE_VIEWER_SAMPLE} : picture(3000, 2000);
        const card = process.env.RECIPE_VIEWER_SAMPLE ? original : picture(300, 200);
        await page.route('**/static/viewer-card.png', route => route.fulfill(card));
        let requests = 0;
        await page.route('**/static/viewer-original.png', route => {
            requests++;
            return route.fulfill(original);
        });
        page.on('console', msg => {
            if (['warning','error'].includes(msg.type())) errors.push(msg.text());
        });
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(), /Aguadito de Pollo/);
        assert.equal(new URL(page.url()).pathname, '/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        const cover = preview.locator('[data-preview-image]');
        const open = cover.getByRole('button',{name:/View full-size image/});
        const viewer = page.getByRole('dialog',{name:'Aguadito de Pollo'});
        const photo = viewer.locator('#recipeImageLightboxImage');
        const zoom = viewer.locator('output');
        const close = viewer.getByRole('button',{name:'Close image'});
        const loaded = async () => {
            await viewer.waitFor();
            await viewer.locator('.reading-photo-status').waitFor({state:'hidden'});
            await photo.evaluate(img => img.decode());
            await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        };
        const closed = async () => {
            await viewer.waitFor({state:'detached'});
            assert(await open.evaluate(el => document.activeElement === el));
            assert.equal(await page.locator('body.image-lightbox-open').count(), 0);
        };
        await open.waitFor();
        assert.equal(requests, 0);
        await page.route(base + '/api/recipe_favorite', route =>
            route.fulfill({json:{ok:true, favorite:route.request().postDataJSON().favorite}}));
        await cover.locator('.recipe-preview-favorite').click();
        await cover.locator('.recipe-preview-favorite[aria-pressed=true]').waitFor();
        assert(!await viewer.isVisible());
        const checklist = preview.locator('.recipe-preview-ingredients input[type=checkbox]').first();
        await checklist.check();
        const scroll = () => page.locator('#appContent').evaluate(el => el.scrollTop);
        await page.locator('#appContent').evaluate(el => el.scrollTop = 80);
        const startScroll = await scroll();
        await open.press('Enter');
        await loaded();
        assert.equal(requests, 1);
        assert.match(await photo.getAttribute('src'), /viewer-original/);
        assert(await close.evaluate(el => el === document.activeElement));
        await page.keyboard.press('Shift+Tab');
        assert.equal(await page.evaluate(() => document.activeElement.innerText), 'Fit to screen');
        await page.keyboard.press('Tab');
        await shot('desktop');
        await page.keyboard.press('=');
        assert.equal(await zoom.innerText(), '150%');
        await page.keyboard.press('0');
        await photo.dblclick();
        assert.equal(await zoom.innerText(), '200%');
        await shot('zoom');
        const center = await photo.boundingBox();
        await page.keyboard.press('ArrowDown');
        assert((await photo.boundingBox()).y < center.y);
        await page.mouse.move(720,475);
        await page.mouse.down();
        await page.mouse.move(720,950,{steps:5});
        await page.mouse.up();
        assert((await photo.boundingBox()).y > center.y);
        for (let i=0;i<8;i++) await page.keyboard.press('+');
        assert.equal(await zoom.innerText(), '500%');
        await click('Fit to screen', viewer);
        await page.mouse.move(720,430);
        await page.mouse.wheel(0,-100);
        await viewer.getByText('125%').waitFor();
        await page.keyboard.press('-');
        assert.equal(await zoom.innerText(), '100%');
        await page.keyboard.press('Escape');
        await closed();
        assert.equal(await cover.locator('.recipe-preview-favorite').getAttribute('aria-pressed'), 'true');
        assert(await checklist.isChecked());
        assert.equal(await scroll(),startScroll);
        await open.press('Space');
        await loaded();
        await page.mouse.click(12,410);
        await closed();

        // A corrupt original must leave the card image usable and retryable.
        const setOriginal = url => cover.locator('img').evaluate((el, value) => el.dataset.fullSrc = value, url);
        await setOriginal('/static/viewer-retry.png');
        await page.route('**/static/viewer-retry.png', route => route.fulfill(original));
        await page.route('**/static/viewer-retry.png', route => route.fulfill({contentType:'image/png',body:'bad'}), {times:1});
        await open.click();
        await viewer.getByText(/Showing preview/).waitFor();
        assert.match(await photo.getAttribute('src'),/viewer-card/);
        await click('Retry',viewer);
        await loaded();
        assert.match(await photo.getAttribute('src'),/viewer-retry/);
        await close.click();
        await closed();
        // Dismissing a loading photo must not affect another viewing session.
        let release;
        const slow = new Promise(resolve => {release = resolve;});
        await setOriginal('/static/viewer-slow.png');
        await page.route('**/static/viewer-slow.png', async route => {
            await slow;
            await route.fulfill(picture(20,80));
        }, {times:1});
        await open.click();
        await viewer.getByText(/Loading full-size/).waitFor();
        assert.match(await photo.getAttribute('src'),/viewer-card/);
        await close.click();
        await closed();
        release();
        await render('2x');
        await render('Quick Edit');
        assert.equal(await preview.locator('#recipePreviewScale').inputValue(), '2');
        await open.waitFor();
        const initial = await open.boundingBox();
        assert(initial.width > 0 && initial.height > 0);
        const before = await snapshot();
        for (const width of [320,375,390,430,768,1024,1366,1440,1920]) {
            const height = width < 768 ? 844 : 950;
            await page.setViewportSize({width,height});
            await page.evaluate(w => document.documentElement.dataset.publicAuthTheme = w === 1024 ? 'light' : 'dark', width);
            const heart = cover.locator('.recipe-preview-favorite');
            for (const control of [open,coverOptions,heart]) {
                await control.click({trial:true});
            }
            const icon = await open.locator('svg').boundingBox();
            const dots = await coverOptions.boundingBox(), fav = await heart.boundingBox();
            assert(dots.x > fav.x + fav.width && dots.y === fav.y && icon.y >= dots.y + dots.height,
                JSON.stringify({width,icon,dots,fav}));
            await coverOptions.tap();
            await coverMenu.waitFor();
            const actions = coverMenu.getByRole('menuitem');
            assert.deepEqual(await actions.allInnerTexts(),['View full-size image','Change image',
                'Generate image with AI','Download image','Remove image']);
            await page.waitForFunction(()=>document.getElementById('recipePhotoMenu').style.left !== '');
            const popup = await coverMenu.boundingBox();
            assert(popup.x>=0 && popup.y>=0 && popup.x+popup.width<=width && popup.y+popup.height<=height,
                JSON.stringify({width,popup}));
            if (width === 1440) await shot('cover');
            if (width === 390) await shot('mobile-cover');
            await coverOptions.tap();
            await coverMenu.waitFor({state:'hidden'});
            assert.equal(await coverOptions.getAttribute('aria-expanded'),'false');
            assert(!await viewer.isVisible());
            await open.tap();
            await loaded();
            const rect = await photo.boundingBox();
            assert(rect.x >= -1 && rect.y >= 0 && rect.x + rect.width <= width + 1 && rect.y + rect.height <= height,
                JSON.stringify({width,rect}));
            assert(Math.abs(rect.width/rect.height - await photo.evaluate(img => img.naturalWidth / img.naturalHeight)) < .01);
            for (const b of await viewer.locator('button:visible').all()) {
                const r = await b.boundingBox();
                assert(r.x >= 0 && r.y >= 0 && r.x + r.width <= width && r.y + r.height <= height, JSON.stringify({width,r}));
            }
            if (width === 390) {
                await shot('mobile');
                // Use the measured center so a second layout check cannot delay the double tap.
                const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
                await page.touchscreen.tap(x,y);
                await page.touchscreen.tap(x,y);
                assert.equal(await zoom.innerText(), '200%');
                await click('Fit to screen',viewer);
                const session = await page.context().newCDPSession(page);
                const touch = (type, spread) => session.send('Input.dispatchTouchEvent',{type,
                    touchPoints:spread ? [1,-1].map((n,id) => ({id,x:195+n*spread,y:400})) : []});
                await touch('touchStart',35);
                await touch('touchMove',70);
                await touch('touchEnd');
                await session.detach();
                assert(parseInt(await zoom.innerText()) > 150);
                await page.setViewportSize({width:844,height:390});
                await viewer.getByText('100%').waitFor();
                await page.emulateMedia({media:'print'});
                assert(!await viewer.isVisible());
                assert(!await open.isVisible());
                await page.emulateMedia({media:'screen'});
            }
            await close.tap();
            await closed();
            if (width === 390) {
                await coverOptions.tap();
                await coverMenu.waitFor();
                await page.keyboard.press('End');
                const last = await actions.last().boundingBox();
                assert(last.y >= 0 && last.y + last.height <= 390);
                await page.keyboard.press('Escape');
                await coverMenu.waitFor({state:'hidden'});
            }
        }
        assert.deepEqual(await snapshot(), before);
        assert.equal(await preview.locator('#recipePreviewScale').inputValue(), '2');
        await coverAction('Change image');
        await dialog.locator('[data-current] img').waitFor();
        assert.equal(await viewer.count(), 0);
        await dialog.locator('.quick-photo-view').first().click();
        await page.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        assert(await dialog.isVisible());
        assert.equal(await dialog.locator('[name=mode]').inputValue(),'upload');
        const upload = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');
        const downloadPending = async () => {
            const [file] = await Promise.all([page.waitForEvent('download'),coverAction('Download image')]);
            assert.equal(file.suggestedFilename(),'Aguadito de Pollo.png');
            assert.deepEqual(require('node:fs').readFileSync(await file.path()),upload);
        };
        await dialog.locator('input[type=file]').setInputFiles({name:'upload.png',mimeType:'image/png',buffer:upload});
        await dialog.locator('[data-replacement] img').waitFor();
        await render('Done',dialog);
        await downloadPending();
        await open.click();
        await loaded();
        assert.match(await photo.getAttribute('src'),/^blob:/);
        await close.click();
        await closed();
        await coverAction('Generate image with AI');
        assert.equal(await dialog.locator('[name=mode]').inputValue(),'generate');
        await generatePreview(dialog);
        await render('Done',dialog);
        await downloadPending();
        await open.click();
        await loaded();
        assert.match(await photo.getAttribute('src'),/^data:image\/png/);
        await close.click();
        await closed();
        await coverAction('Remove image');
        await click('Cancel',dialog);
        await open.waitFor();
        await coverAction('Remove image');
        await render('Remove Image',dialog);
        assert(!await open.isVisible());
        await render('Cancel');
        await open.waitFor();
        assert.match(await cover.locator('img').getAttribute('src'), /viewer-card/);
        assert.equal(saves, 0);
