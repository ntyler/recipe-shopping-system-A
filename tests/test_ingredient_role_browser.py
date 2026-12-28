from test_recipe_preview_quick_edit import run_quick_edit


def test_quick_buy_as_size_type_and_aisle(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch,tmp_path,r"""
        page.setDefaultTimeout(7000);
        await click('Edit ingredient', row('ingredient'));
        const field = name => dialog.locator('[name='+name+']');
        await field('section').fill('gar');
        await field('section').press('Enter');
        assert.equal(await field('section').inputValue(), 'Garnish');
        await field('store_section').fill('dair');
        await dialog.getByRole('option',{name:/Dairy/}).first().click();
        await field('purchasable_item').fill('white corn');
        await dialog.getByRole('option',{name:/white cornmeal/i}).click();
        assert.equal(await field('ingredient').inputValue(),'yellow cornmeal');
        await field('size').fill('large');
        await click('Advanced Edit', dialog);
        const advanced = page.locator('.quick-ingredient-stage [data-recipe-ingredient-edit-panel][open]');
        await advanced.locator('[data-field=size]').first().fill('small');
        await click('Apply Changes',advanced);
        await advanced.waitFor({state:'hidden'});
        assert.equal(await field('size').inputValue(),'small');
        assert.equal(await field('purchasable_item').inputValue(),'white cornmeal');
        assert.equal(await field('section').inputValue(),'Garnish');
        assert.match(await field('store_section').inputValue(),/Dairy/);
        await render('Done', dialog);
        assert.match(await row('ingredient').innerText(), /Buy as: white cornmeal/i);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
    """,master_ingredients=['yellow cornmeal','white cornmeal'])
    first = saved['ingredients'][0]
    assert first["ingredient"] == "yellow cornmeal"
    assert first["size"] == "small"
    assert first["purchasable_item"] == "white cornmeal"
    assert first["section"] == "garnish"
    assert first["store_section"].lower().startswith("dairy")


def test_type_review_dialog(monkeypatch,tmp_path):
    run_quick_edit(monkeypatch,tmp_path,r"""
        page.setDefaultTimeout(8000);
        await page.goto(base+'/test-quick-edit#recipe-preview');
        await ready();
        await page.route(base+'/api/master-data/types/**',route=>route.continue());
        await page.goto(base+'/admin/master-data/types');
        const first = page.locator('[data-type-master-row][data-type-id=main]');
        await first.locator('[data-visibility=show_in_recipe]').check();
        await first.locator('[data-type-master-row-save]').click();
        await first.locator('button[data-type-master-row-save]:disabled').waitFor();
        await page.reload();
        assert(await first.locator('[data-visibility=show_in_recipe]').isChecked());
        await page.setViewportSize({width:390,height:844});
        await page.locator('[data-review-types]').click();
        const review = page.locator('dialog.type-review');
        await review.locator('select[data-review-scope]').selectOption('library');
        await review.locator('[data-review-scan]').click();
        const entry = review.locator('.type-review-item').first();
        await entry.waitFor();
        const [tab] = await Promise.all([page.waitForEvent('popup'),entry.locator('a').click()]);
        tab.setDefaultTimeout(10000);
        await tab.locator('dialog.quick-ingredient[open]').waitFor();
        assert.equal(await tab.locator('dialog.quick-ingredient [name=ingredient]').inputValue(),'carrots');
        await tab.close();
        await entry.locator('input').check();
        page.on('dialog',d => d.accept());
        await review.locator('[data-review-apply]').click();
        await review.locator('[role=status]').filter({hasText:'1 ingredient updated'}).waitFor();
        await review.locator('[data-review-undo]').click();
        await review.locator('[role=status]').filter({hasText:'1 change undone'}).waitFor();
    """,ingredients=[dict(ingredient='carrots',section='misc',unit='each',quantity='2')],direct_preview=True)
