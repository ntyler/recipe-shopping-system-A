"""Exercise the integrated reader against an isolated saved recipe."""
from pathlib import Path

import pytest

from PushShoppingList.routes import recipe_routes
from test_recipe_preview_quick_edit import run_quick_edit


def test_preview_cover_viewer(monkeypatch, tmp_path):
    monkeypatch.setattr(recipe_routes, "_preview_cover_url", lambda *args, **kwargs: "/static/viewer-card.png")
    scenario = Path(__file__).with_name("browser").joinpath("recipe_cover_viewer.cjs").read_text(encoding="utf-8")
    run_quick_edit(monkeypatch, tmp_path, scenario, recipe_title="Aguadito de Pollo",
                   servings="4 servings", direct_preview=True, has_touch=True,
                   ingredients=[{"ingredient": "chicken thighs", "amount": 2, "unit": "piece"},
                                {"ingredient": "rice", "amount": 1, "unit": "cup"}],
                   equipment=[{"equipment": "large pot"}, {"equipment": "cutting board"}],
                   instructions=[{"instruction": "Heat the oil in a large pot over medium heat."}],
                   cover_image={"url": "/static/viewer-original.png", "source": "structured_data"})


def test_preview_photo_menu_and_staged_removal(monkeypatch, tmp_path):
    monkeypatch.setattr(recipe_routes, "_preview_cover_url", lambda *args, **kwargs: "/static/viewer-card.png")
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        const fs = require('node:fs');
        const original = process.env.RECIPE_VIEWER_SAMPLE
            ? fs.readFileSync(process.env.RECIPE_VIEWER_SAMPLE)
            : Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64');
        await page.route('**/static/viewer-original.png', route => route.fulfill({contentType:'image/png', body:original}));
        await page.route('**/static/viewer-card.png', route => route.fulfill(process.env.RECIPE_VIEWER_SAMPLE
            ? {contentType:'image/png',body:original}
            : {contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"/>'}));
        const removals = [];
        await page.route('**/api/recipe_cover_image/remove', route => {
            removals.push(route.request().postDataJSON());
            return route.continue();
        });
        page.on('dialog', d => { errors.push('Unexpected dialog: '+d.message()); d.dismiss(); });
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        const open = preview.locator('.reading-expand-photo');
        const removed = preview.getByText('Image removed',{exact:true});
        const quick = preview.locator('[data-preview-action="edit"]');
        await open.waitFor();
        await coverOptions.press('ArrowDown');
        await page.waitForFunction(() => document.activeElement?.getAttribute('role') === 'menuitem');
        assert.equal(await page.locator(':focus').innerText(),'View full-size image');
        await page.keyboard.press('End');
        assert.equal(await page.locator(':focus').innerText(),'Remove image');
        await page.keyboard.press('Escape');
        assert(await coverOptions.evaluate(el => el === document.activeElement));
        await coverOptions.click();
        await coverMenu.waitFor();
        if (process.env.RECIPE_SCREENSHOTS) {
            await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + '/preview-desktop.png'});
        }
        await preview.locator('h1').first().click();
        assert(await coverMenu.isHidden());
        await coverAction('View full-size image');
        await page.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        await page.locator('#recipeImageLightbox.open').waitFor({state:'hidden'});
        const [file] = await Promise.all([page.waitForEvent('download'),coverAction('Download image')]);
        assert.equal(file.suggestedFilename(),'Aguadito de Pollo.png');
        assert.deepEqual(fs.readFileSync(await file.path()),original);
        await coverAction('Remove image');
        await click('Cancel',dialog);
        assert(await quick.isVisible());
        assert(await open.isVisible());
        await coverAction('Remove image');
        await click('Remove Image',dialog);
        await removed.waitFor();
        await render('Undo');
        await open.waitFor();
        await render('Redo');
        await removed.waitFor();
        assert.equal(removals.length,0);
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await quick.waitFor();
        await ready();
        assert.equal(saves,1);
        assert.equal(removals.length,1);
        assert.equal(removals[0].detach_only,true);
        assert(!await open.isVisible());
    """, direct_preview=True, recipe_title="Aguadito de Pollo", servings="4 servings",
        ingredients=[{"ingredient": "chicken thighs", "amount": 2, "unit": "piece"},
                     {"ingredient": "rice", "amount": 1, "unit": "cup"}],
        equipment=[{"equipment": "large pot"}, {"equipment": "cutting board"}],
        instructions=[{"instruction": "Heat the oil in a large pot over medium heat."}],
        cover_image={"url": "/static/viewer-original.png", "source": "structured_data"})
    assert not saved.get("cover_image")


@pytest.mark.parametrize("cover", [{}, {"url": "/static/broken-cover.png", "source": "uploaded_image"}])
def test_unavailable_cover_has_no_viewer(monkeypatch, tmp_path, cover):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.route('**/static/broken-cover.png', route => route.fulfill({contentType:'image/png',body:'invalid'}));
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        for (const quick of [false,true]) {
            if (quick) await render('Quick Edit');
            const image = preview.locator('[data-preview-image] img');
            if (await image.count()) await image.evaluate(img => img.decode().catch(() => {}));
            assert(!await preview.locator('.reading-expand-photo').isVisible());
            assert(await preview.locator('.recipe-preview-favorite').isVisible());
            assert.equal(await preview.locator('button.quick-photo').count(),0);
            await coverOptions.click();
            assert.deepEqual(await coverMenu.getByRole('menuitem').allInnerTexts(),['Add image','Generate image with AI']);
            await page.keyboard.press('Escape');
            await coverMenu.waitFor({state:'hidden'});
        }
        await coverAction('Add image');
        assert.equal(await dialog.locator('[name=mode]').inputValue(),'upload');
        await click('Cancel',dialog);
        assert.equal(saves, 0);
    """, direct_preview=True, cover_image=cover)
