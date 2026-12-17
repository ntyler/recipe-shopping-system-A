"""Exercise real cookbook writes against an isolated Recipe Preview account."""
from PushShoppingList.services import cookbook_service
from test_recipe_preview_quick_edit import run_quick_edit


COOKBOOK = r"""
        page.setDefaultTimeout(10000);
        const assignment = preview.locator('.recipe-preview-assignment');
        const source = new URL(page.url()).searchParams.get('url');
        const savedBook = async () => {
            const response = await page.request.get(base + '/api/recipe', {params:{url:source}});
            return (await response.json()).recipe.cookbook_name;
        };
        const open = () => click('Edit cookbook assignment');
        const expand = () => click('New Cookbook', dialog);
        const book = dialog.locator('select[name=book]');
        const name = dialog.locator('input[name=newBook]');
        const selected = () => book.locator('option:checked').textContent();
        const created = () => dialog.locator('.quick-cookbook-success').waitFor();
        const calls = [];
        await page.route(base + '/api/cookbooks**', route => {
            calls.push(new URL(route.request().url()).pathname);
            return route.continue();
        });
        assert.equal(await savedBook(), 'Weeknight Dinners');
"""


def test_quick_cookbook_created_now_assigned_on_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, COOKBOOK + r"""
        await page.setViewportSize({width:393, height:852});
        await open();
        const top = () => page.locator('#appContent').evaluate(el => el.scrollTop);
        const before = await top();
        await dialog.locator('[name=section]').fill('Family sides');
        await dialog.locator('[name=price]').fill('4.50');
        await dialog.locator('[name=currency]').selectOption('EUR');
        await expand();
        assert(await name.evaluate(el => document.activeElement === el));
        // Simulate the smaller viewport available above a phone keyboard.
        await page.setViewportSize({width:393, height:365});
        await page.waitForFunction(() => {
            const panel = document.querySelector('#quick-new-book');
            const area = panel.closest('.quick-fields').getBoundingClientRect();
            return !panel.getAnimations().length && area.bottom <= innerHeight
                && panel.querySelector('input').getBoundingClientRect().top >= area.top
                && panel.querySelector('[data-create-book]').getBoundingClientRect().bottom <= area.bottom;
        });
        await page.setViewportSize({width:393, height:852});
        await name.fill('  Family Favorites  ');
        await name.press('Enter');
        await created();
        assert.equal(await top(), before);
        assert.equal(await selected(), 'Family Favorites');
        assert.equal(await dialog.locator('[name=section]').inputValue(), 'Family sides');
        assert.equal(await dialog.locator('[name=price]').inputValue(), '4.50');
        assert.equal(await dialog.locator('[name=currency]').inputValue(), 'EUR');
        assert.equal(await dialog.locator('#quick-sections option').count(), 0);
        assert.equal(await page.locator('[data-recipe-edit-cookbook-option][data-cookbook-name="Family Favorites"]').count(), 1);
        assert.equal(await snapshot(), draft);
        await render('Done', dialog);
        assert.match(await assignment.innerText(), /Family Favorites/);
        assert.match(await assignment.innerText(), /Family sides/);
        assert.equal(await savedBook(), 'Weeknight Dinners');
        assert.deepEqual(calls, ['/api/cookbooks']);
        assert.equal(saves, 0);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert.equal(calls.filter(url => url.endsWith('/move_recipes')).length, 1);
        assert.equal(await savedBook(), 'Family Favorites');
        assert.match(await assignment.innerText(), /Family Favorites/);
        await page.goto(base + '/test-quick-edit');
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor();
        assert.equal(await page.locator('#recipeEditCookbookName').textContent(), 'Family Favorites');
        await render('Preview Recipe', page);
        assert.match(await assignment.innerText(), /Family Favorites/);
        assert.match(await assignment.innerText(), /Family sides/);
    """, initial_cookbook="Weeknight Dinners")
    assert saved["description"] == "Earlier editor draft"


def test_quick_cookbook_cancel_duplicate_and_retry(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, COOKBOOK + r"""
        await open();
        await expand();
        const message = dialog.locator('#quick-book-message');
        for (const invalid of ['   ', 'a'.repeat(121), 'a\u0001b']) {
            await name.fill(invalid);
            await click('Create', dialog);
            assert.equal(await name.getAttribute('aria-invalid'), 'true');
        }
        await name.press('Escape');
        assert(await dialog.isVisible());
        assert.equal(await selected(), 'Weeknight Dinners');
        await expand();
        await click('Cancel', dialog.locator('.quick-cookbook-panel'));
        assert.equal(await selected(), 'Weeknight Dinners');
        assert.deepEqual(calls, []);

        await expand();
        await name.fill('Sunday Lunch');
        for (const status of [401, 500, 0]) {
            await page.route(base + '/api/cookbooks', route => status
                ? route.fulfill({status, json:{ok:false, error:'private server details'}})
                : route.abort(), {times:1});
            await click('Create', dialog);
            await message.filter({hasText:status === 401 ? /sign in/ : /try again/}).waitFor();
            assert.equal(await name.inputValue(), 'Sunday Lunch');
            assert.doesNotMatch(await dialog.innerText(), /private server details/);
        }
        await dialog.locator('[data-create-book]').evaluate(button => { button.click(); button.click(); });
        await created();
        assert.deepEqual(calls, ['/api/cookbooks']);
        await click('Cancel', dialog.locator('footer'));
        await open();
        assert.equal(await selected(), 'Weeknight Dinners');
        await expand();
        await name.fill('  sunday   LUNCH ');
        await click('Create', dialog);
        assert.match(await message.innerText(), /already exists/);
        await click('Select Existing Cookbook', dialog);
        assert.equal(await selected(), 'Sunday Lunch');
        await render('Done', dialog);
        await open();
        await expand();
        await name.fill('Baking & Desserts');
        await click('Create', dialog);
        await created();
        await click('Cancel', dialog.locator('footer'));
        assert.match(await assignment.innerText(), /Sunday Lunch/);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.match(await assignment.innerText(), /Weeknight Dinners/);
        assert.equal(await snapshot(), draft);
        assert.equal(await savedBook(), 'Weeknight Dinners');
        assert.deepEqual(calls, ['/api/cookbooks', '/api/cookbooks']);
        assert.equal(saves, 0);
    """, initial_cookbook="Weeknight Dinners")
    names = [book["name"] for book in cookbook_service.load_cookbooks()["cookbooks"]]
    assert names.count("Sunday Lunch") == 1
    assert "Baking & Desserts" in names


def test_quick_cookbook_created_in_another_tab(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, COOKBOOK + r"""
        await open();
        const elsewhere = await page.request.post(base + '/api/cookbooks', {form:{name:'Summer Recipes'}});
        const existing = (await elsewhere.json()).cookbook;
        await expand();
        await name.fill('summer recipes');
        await click('Create', dialog);
        await click('Select Existing Cookbook', dialog);
        await created();
        assert.equal(await book.inputValue(), existing.id);
        assert.equal(await selected(), 'Summer Recipes');
        await render('Done', dialog);
        await open();
        assert.equal(await book.inputValue(), existing.id);
        assert.equal(await savedBook(), 'Weeknight Dinners');
        assert.equal(saves, 0);
    """, initial_cookbook="Weeknight Dinners")
    names = [book["name"].lower() for book in cookbook_service.load_cookbooks()["cookbooks"]]
    assert names.count("summer recipes") == 1
