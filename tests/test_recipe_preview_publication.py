"""Saved-recipe publication recovery in the isolated, signed-in recipe editor."""

from test_recipe_preview_quick_edit import run_quick_edit


def test_saved_pdf_never_falls_back_to_a_temporary_preview(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(7000);
        let sessions = 0, publications = 0, temporary = 0;
        const status = preview.locator('.recipe-pdf-status');
        const open = async () => {
            await click('PDF actions');
            await preview.getByRole('menuitem', {name:'Open shared PDF',exact:true}).click();
        };
        const published = 'https://public.example.test/recipe-pdfs/saved.pdf';
        await page.addInitScript(() => { window.open = () => null; });
        await page.route(base + '/api/recipe_preview/pdf', route => {
            temporary++;
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        // Simulate an older projection without token or viewer metadata.
        // An older recipe endpoint also lacks the inline first projection.
        await page.route(base + '/api/recipe?*', route => {
            const url = new URL(route.request().url());
            url.searchParams.delete('preview');
            return route.continue({url: url.href});
        });
        await page.route(base + '/api/recipe_preview', async route => {
            const response = await route.fetch();
            const json = await response.json();
            assert(json.pdf_publication.viewer_user_id);
            delete json.pdf_publication;
            await route.fulfill({response, json});
        });
        await page.route(base + '/pdfs/publication/session', async route => {
            sessions++;
            if (sessions === 1) return route.fulfill({json:{viewer_user_id:'different-account', csrf:'wrong'}});
            return route.continue();
        });
        await page.route(base + '/pdfs/publication/link', route => {
            assert(route.request().headers()['x-csrf-token']);
            assert.deepEqual(route.request().postDataJSON(), {url:'https://example.test/quick-edit'});
            publications++;
            if (publications === 1) return route.fulfill({status:401, json:{error:'Session expired'}});
            if (publications === 2) return route.abort();
            return route.fulfill({json:{ok:true, reused:true, public_url:published}});
        });
        await page.route('**/js/pdf-publication.js*', route => route.abort(), {times:1});
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        await open();
        await status.filter({hasText:/Reload.*Preview PDF/}).waitFor();
        assert.equal(sessions,0);
        assert.equal(publications,0);
        assert.equal(temporary,0);
        assert(await preview.getByRole('button', {name:'Preview PDF',exact:true}).isVisible());

        // A blocked popup still needs a verified, permanent link. Never use
        // the other account's session token, even if both saved this URL.
        await page.setViewportSize({width:390,height:844});
        await page.reload();
        await ready();
        await click('Preview Options');
        const label = preview.locator('[data-preview-action=pdf] .recipe-preview-action-label');
        assert(await label.isVisible());
        await open();
        await status.filter({hasText:/Account changed/}).waitFor();
        assert.equal(publications,0);
        await click('Retry', status);
        await status.filter({hasText:/Sign in again/}).waitFor();
        await click('Retry', status);
        await status.filter({hasText:/Could not reach PDF storage/}).waitFor();
        await click('Retry', status);
        const fallback = page.locator('.rp-published-link');
        await fallback.waitFor();
        assert.equal(await fallback.locator('a').getAttribute('href'), published);
        await click('Close', fallback);
        assert.equal(publications,3);
        assert.equal(temporary,0);
        assert.equal(saves,0);
    """)
