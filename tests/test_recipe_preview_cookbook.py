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


PICKERS = COOKBOOK + r"""
        const section = dialog.getByRole('combobox',{name:'Section',exact:true});
        const currency = dialog.getByRole('combobox',{name:'Currency',exact:true});
        const price = dialog.locator('[name=price]');
        const sections = dialog.getByRole('listbox',{name:'Cookbook Sections'});
        const currencies = dialog.getByRole('listbox',{name:'Currencies'});
        const cancel = () => click('Cancel',dialog.locator('footer'));
        await open();
"""


def test_assignment_picker_filtering_and_keyboard(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, PICKERS + r"""
        const layout = () => dialog.evaluate(el => [
            ...[el,...el.querySelectorAll('header,input,select,footer button')].map(e=>e.getBoundingClientRect().toJSON()),
            el.querySelector('.quick-fields').scrollTop, document.querySelector('#appContent').scrollTop,
        ]);
        for (const [width,height] of [[1440,950],[390,844],[320,568]]) {
            await page.setViewportSize({width,height});
            await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
            const before = await layout();
            for (const field of [section,currency]) {
                await field.click();
                assert.equal(await dialog.locator('[aria-expanded=true][role=combobox]').count(),1);
                const m = await dialog.locator('.quick-picker-menu:visible').boundingBox();
                const f = await field.boundingBox();
                assert(m.y>=0 && m.y+m.height<=height && m.x>=0 && m.x+m.width<=width);
                assert(m.y+m.height<f.y || m.y>f.y+f.height);
                assert.deepEqual(await layout(),before);
                await field.press('ArrowDown');
                assert(await field.getAttribute('aria-activedescendant'));
                await field.press('Escape');
                assert.equal(await field.getAttribute('aria-expanded'),'false');
                assert.deepEqual(await layout(),before);
            }
        }
        await section.click();
        assert.equal(await sections.getByRole('option').count(),3);
        assert.equal(await sections.getByRole('option',{name:/Miscellaneous/}).count(),1);
        await section.fill('  dEsS ');
        assert.equal(await sections.getByRole('option').count(),1);
        assert.match(await sections.innerText(),/3 recipes/);
        await section.press('Enter');
        assert.equal(await section.inputValue(),'Desserts');
        await section.click();
        assert.match(await sections.locator('[aria-selected=true]').innerText(),/Desserts/);
        await section.press('Tab');
        assert(await price.evaluate(e=>e===document.activeElement));
        assert(!await sections.isVisible());
        await book.selectOption({label:'Morning Meals'});
        await section.click();
        assert.equal(await sections.getByRole('option').count(),1);
        assert.match(await sections.innerText(),/Breakfast/);
        await currency.click();
        assert(!await sections.isVisible());
        assert.match(await currencies.locator('[aria-selected=true]').innerText(),/USD/);
        await currency.fill('Euro');
        await currency.press('Enter');
        assert.equal(await currency.inputValue(),'EUR');
        await currency.click();
        await currency.fill('XYZ123');
        assert.match(await dialog.innerText(),/No matching currencies/);
        await dialog.locator('h2').click();
        assert.equal(await currency.inputValue(),'EUR');
        assert(!await currencies.isVisible());
        await currency.fill('usd');
        await currency.press('Escape');
        await currency.click();
        assert.match(await currencies.locator('[aria-selected=true]').innerText(),/EUR/);
        await currency.fill('£');
        await currencies.getByRole('option',{name:/GBP/}).click();
        assert.equal(await currency.inputValue(),'GBP');
        await cancel();
        assert.equal(await snapshot(),draft);
        assert.equal(saves,0);
        assert.deepEqual(calls,[]);
    """, initial_cookbook="Weeknight Dinners", cookbook_sections={
        "Weeknight Dinners": ["Miscellaneous", "Miscellaneous", "Desserts", "desserts", " Desserts ", "Soup"],
        "Morning Meals": ["Breakfast"],
    })


def test_assignment_create_section_draft_cancel_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, PICKERS + r"""
        await section.click();
        await click('Create New Section',dialog);
        const nested = page.locator('dialog.preview-edit-dialog[open]:not(.quick-assignment)');
        await nested.locator('input').fill('  Family Sides  ');
        await click('Done',nested);
        assert.equal(await section.inputValue(),'Family Sides');
        await section.click();
        assert.equal(await sections.getByRole('option',{name:'Family Sides'}).count(),1);
        await section.fill('  family SIDES ');
        await section.press('Tab');
        assert.equal(await section.inputValue(),'Family Sides');
        await cancel();
        assert.equal(await snapshot(),draft);
        await open();
        await section.click();
        assert.equal(await sections.getByRole('option',{name:'Family Sides'}).count(),0);
        await section.fill('Holiday Specials');
        await click('Create New Section',dialog);
        await price.fill('12.50');
        await currency.fill('cad');
        await currency.press('Enter');
        assert.equal(await currency.inputValue(),'CAD');
        assert.equal(await price.inputValue(),'12.50');
        assert.equal(await snapshot(),draft);
        await render('Done',dialog);
        assert.match(await assignment.innerText(),/Holiday Specials/);
        assert.equal(saves,0);
        assert.deepEqual(calls,[]);
        await render('Cancel',preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(),draft);
        await render('Quick Edit');
        await open();
        await section.click();
        assert.equal(await sections.getByRole('option',{name:'Holiday Specials'}).count(),0);
        await section.fill('Family Sides');
        await price.fill('12.50');
        await currency.fill('cad');
        await currency.press('Enter');
        await render('Done',dialog);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        await page.goto(base + '/test-quick-edit');
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor();
        await render('Preview Recipe',page);
        await render('Quick Edit');
        await open();
        assert.equal(await section.inputValue(),'Family Sides');
        assert.equal(await currency.inputValue(),'CAD');
        assert.equal(await price.inputValue(),'12.50');
        await cancel();
    """, initial_cookbook="Weeknight Dinners")
    assert saved["menu_price_currency"] == "CAD"
    assert saved["menu_price_amount"] == "12.50"
    metadata = cookbook_service.recipe_category_metadata_for_editor("https://example.test/quick-edit")
    assert metadata["menu_section"] == "Family Sides"


def test_assignment_currency_without_optional_price(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, PICKERS + r"""
        assert.equal(await price.inputValue(),'');
        await currency.fill('eur');
        await currency.press('Tab');
        await render('Done',dialog);
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        await page.reload();
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor({state:'attached'});
        assert.equal(await page.locator('#recipeEditMenuPriceCurrency').inputValue(),'EUR');
        assert.equal(await page.locator('#recipeEditMenuPrice').inputValue(),'');
    """, initial_cookbook="Weeknight Dinners")
    assert saved["menu_price_currency"] == "EUR"
    assert not saved.get("menu_price")
    assert "restaurant_name" not in saved


def test_quick_cookbook_created_now_assigned_on_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, COOKBOOK + r"""
        await page.setViewportSize({width:393, height:852});
        await open();
        const top = () => page.locator('#appContent').evaluate(el => el.scrollTop);
        const before = await top();
        await dialog.locator('[name=section]').fill('Family sides');
        await dialog.locator('[name=price]').fill('4.50');
        await dialog.locator('[name=currency]').fill('EUR');
        await dialog.locator('[name=currency]').press('Enter');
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
        await dialog.locator('[name=section]').click();
        assert.equal(await dialog.locator('.quick-section-menu [role=option]').count(), 0);
        await dialog.locator('[name=section]').press('Escape');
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
