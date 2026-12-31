"""Exercise Preview Quick Edit against the same isolated recipe as the full editor."""
import json
from pathlib import Path
from urllib.parse import urlencode

from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import cookbook_service, recipe_edit_service, recipe_master_data_service
from PushShoppingList.services.ingredient_option_service import ingredient_requirement, resolve_ingredient_requirements
from test_ingredient_image_lightbox import run_browser
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage, seed_recipe


def run_quick_edit(monkeypatch, tmp_path, scenario, nutrition=None, url="https://example.test/quick-edit",
                   instructions=None, equipment=None, ingredients=None, initial_cookbook=None, master_ingredients=None,
                   cover_image=None, master_equipment=None, cookbook_sections=None, direct_preview=False, setup_masters=None,
                   recipe_title="Corn Spoon Bread", servings="12 servings", has_touch=False, classifications=None):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    if master_equipment:
        recipe_master_data_service.sync_recipe_master_records(
            url, user_id=RECIPE_SAVE_TEST_USER_ID, recipe_data={"equipment": master_equipment},
        )
    if master_ingredients:
        recipe_master_data_service.sync_recipe_master_records(
            "https://example.test/ingredient-options", user_id=RECIPE_SAVE_TEST_USER_ID,
            recipe_data={"ingredients": [
                item if isinstance(item, dict) else {"ingredient": item, "store_section": "Produce"}
                for item in master_ingredients
            ]},
        )
    if setup_masters:
        setup_masters()
    if initial_cookbook:
        monkeypatch.setattr(cookbook_service, "COOKBOOKS_FILE", tmp_path / "cookbooks.json")
        monkeypatch.setattr(recipe_edit_service, "cookbook_recipe_assignment_for_url",
                            cookbook_service.cookbook_recipe_assignment_for_url)
        book = cookbook_service.create_cookbook(initial_cookbook)
        cookbook_service.move_recipes_to_cookbook(book["id"], [url])
        if classifications:
            cookbook_service.update_cookbook_recipe_categories(book["id"], url, classifications)
        for name, sections in (cookbook_sections or {}).items():
            target = book if name == initial_cookbook else cookbook_service.create_cookbook(name)
            rows = [{"name": f"Recipe {i}", "url": f"https://example.test/{target['id']}/{i}",
                     "menu_section": section} for i, section in enumerate(sections)]
            cookbook_service.move_recipes_to_cookbook(target["id"], [row["url"] for row in rows], rows)
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    if ingredients is None:
        ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    seed_recipe(url, recipe_title=recipe_title, description="Original", servings=servings,
                ingredients=ingredients, nutrition=nutrition or {}, cover_image=cover_image or {},
                equipment=equipment or [{"equipment": "oven"}, {"equipment": "whisk"}],
                instructions=instructions or [{"instruction": "Preheat oven.", "time": "5 min", "equipment_used": ["oven"]},
                                              {"instruction": "Mix ingredients."}], prep_time="5 min", cook_time="40 min",
                **(classifications or {}))
    app = create_app({"TESTING": True})

    @app.get("/test-quick-edit")
    def start():
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/recipe/edit?" + urlencode({"viewer_user_id": RECIPE_SAVE_TEST_USER_ID, "url": url}))

    start = BROWSER_SETUP if direct_preview else START
    assert run_browser(app, start + scenario + END, {"hasTouch": has_touch}) == []
    return recipe_edit_service.load_recipe_output(url)


IMAGE_FIXTURE = r"""
        const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');
        await page.route('**/static/test-*.png', route => route.fulfill({contentType:'image/png',body:png}));
"""


CLASSIFICATIONS = dict(cuisine="Peruvian", cuisine_tags=["Peruvian"], dietary_preferences=["🍽️ Flexible"],
                       meal_type="🥟 Appetizer", main_ingredient="🥔 Potatoes", cooking_method="🍲 Stovetop / Boiled",
                       dietary_preference="🍽️ Flexible", custom_categories=["Creamy", "Spicy", "Potato Dish"])


def test_quick_classification_layout(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(5000);
        assert.match(page.url(), /\/recipe\/edit/);
        assert(await page.title());
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        await click('Edit classification and tags');
        const picker = dialog.locator('[data-tags=cuisine]');
        const trigger = picker.getByRole('button',{name:'Add cuisine'});
        const menu = picker.locator('[data-recipe-edit-multiselect-popover]');
        const results = picker.getByRole('listbox');
        assert.equal(await dialog.getByText('Add tag', {exact:true}).count(), 0);
        assert.equal(await picker.locator('.recipe-edit-tag-chip .recipe-edit-cuisine-icon').count(), 1);
        const shot = async name => {
            if (process.env.CLASSIFICATION_SHOTS) await page.screenshot({animations:'disabled',
                path:require('node:path').join(process.env.CLASSIFICATION_SHOTS, name + '.png')
            });
        };
        const painted = () => page.evaluate(() => new Promise(done =>
            requestAnimationFrame(() => requestAnimationFrame(done))));
        for (const width of [320,375,390,430,768,1024,1440]) {
            await page.setViewportSize({width, height:width===320 ? 568 : width<500 ? 844 : 900});
            for (const theme of ['dark','light']) {
                await page.evaluate(value => {
                    window.aiPantryTheme.setPreference(value);
                    document.getSelection()?.removeAllRanges();
                }, theme);
                await painted();
                await shot(`closed-${width}-${theme}`);
                assert(await dialog.evaluate(el => el.querySelector('form').clientWidth >= el.clientWidth - 1 &&
                    [el,el.querySelector('.quick-fields')].every(box => box.scrollWidth <= box.clientWidth + 1)));
                await trigger.tap();
                await results.waitFor();
                await painted();
                await shot(`open-${width}-${theme}`);
                assert(await menu.evaluate(el => {
                    const rect = el.getBoundingClientRect();
                    const footer = el.closest('form').querySelector('footer').getBoundingClientRect();
                    const list = el.querySelector('[role=listbox]').getBoundingClientRect();
                    return rect.top >= 0 && rect.left >= 0 && rect.right <= innerWidth + 1 &&
                        rect.bottom <= footer.top + 1 && footer.bottom <= innerHeight + 1 &&
                        list.height >= 36 && el.scrollWidth <= el.clientWidth + 1;
                }), `Check dropdown bounds at ${width} ${theme}`);
                assert.equal(await results.getByRole('option',{name:/Peruvian/,selected:true}).count(),1);
                await trigger.tap();
                assert(await menu.isHidden());
            }
        }
        await page.setViewportSize({width:390,height:370});
        await trigger.tap();
        await painted();
        await shot('keyboard');
        assert(await picker.getByRole('combobox').isVisible());
        await picker.getByRole('combobox').fill('mex');
        await results.getByRole('option',{name:'Mexican'}).tap();
        await picker.getByRole('button',{name:'Done'}).tap();
        await click('Cancel',dialog);
        assert.equal(await snapshot(),draft);
        assert.equal(saves,0);
    """, classifications=CLASSIFICATIONS, has_touch=True, initial_cookbook="Dinner")


def test_quick_classification_draft_history_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(5500);
        const open = () => click('Edit classification and tags');
        const group = kind => dialog.locator('[data-tags=' + kind + ']');
        const cuisine = group('cuisine'), dietary = group('dietary'), custom = group('custom');
        const add = root => root.locator('[data-recipe-edit-multiselect-trigger]').click();
        const chips = root => root.locator('.recipe-edit-tag-chip-label').allTextContents();
        const search = root => root.getByRole('combobox');
        const labels = preview.locator('.recipe-preview-tags');
        const choose = async (root, name) => {
            await search(root).fill(name);
            await root.getByRole('option',{name:new RegExp(name,'i')}).first().click();
        };
        await open();
        assert.deepEqual(await chips(custom), ['Creamy','Spicy','Potato Dish']);
        await add(cuisine);
        await search(cuisine).fill('unmatched cuisine');
        assert(await cuisine.getByText('No matching cuisines').isVisible());
        await search(cuisine).press('Escape');
        assert(await dialog.isVisible() && await search(cuisine).isHidden());
        assert(await cuisine.locator('[aria-expanded=false]:focus').count());
        await add(cuisine);
        await search(cuisine).fill('mex');
        await search(cuisine).press('ArrowDown');
        await page.keyboard.press('Enter');
        assert.deepEqual(await chips(cuisine), ['Peruvian','Mexican']);
        assert.equal(await cuisine.getByRole('option',{selected:true}).count(),2);
        await search(cuisine).fill('  MEXICAN ');
        await search(cuisine).press('Enter');
        assert.deepEqual(await chips(cuisine), ['Peruvian','Mexican']);
        await click('Remove cuisine category Mexican',cuisine);
        await choose(cuisine,'Italian');
        await dietary.getByText('Dietary preferences', {exact:true}).click();
        assert(await search(cuisine).isHidden());
        await add(custom);
        await search(custom).fill('Dinner');
        await custom.getByRole('option',{name:/Use .* in Meal Type/}).click();
        assert.match(await dialog.locator('[name=meal_type]').inputValue(),/Dinner/);
        await add(custom);
        await search(custom).fill('Mexican');
        await custom.getByRole('option',{name:/Use .* in Cuisine Categories/}).click();
        assert.deepEqual(await chips(cuisine), ['Peruvian','Italian','Mexican']);
        assert.equal(await dialog.getByRole('listbox').count(),1);
        await click('Done',cuisine);
        assert.equal(await snapshot(), draft);
        await click('Close',dialog);
        assert.equal(await snapshot(), draft);
        await open();
        assert.deepEqual(await chips(cuisine), ['Peruvian']);
        assert.match(await dialog.locator('[name=meal_type]').inputValue(),/Appetizer/);
        await add(cuisine);
        await choose(cuisine,'Mexican');
        await click('Done',cuisine);
        await add(dietary);
        await choose(dietary,'Vegetarian');
        assert.equal(await dietary.getByRole('option',{selected:true}).count(),2);
        await click('Done',dietary);
        await add(custom);
        await search(custom).fill('invalid;tag');
        await search(custom).press('Enter');
        assert.equal((await chips(custom)).length,3);
        await search(custom).fill('comfort food');
        await custom.getByRole('option',{name:/Create .*Comfort Food/}).click();
        await search(custom).fill('COMFORT  FOOD');
        await search(custom).press('Enter');
        assert.deepEqual(await chips(custom),['Creamy','Spicy','Potato Dish','Comfort Food']);
        await click('Remove custom tag Spicy', custom);
        await click('Done',custom);
        assert.equal(await snapshot(),draft);
        await render('Done',dialog);
        const updated = await snapshot();
        assert.notEqual(updated,draft);
        assert.equal(await labels.locator('.recipe-preview-cuisine').count(),2);
        assert.match(await labels.innerText(),/Vegetarian/);
        assert.match(await labels.innerText(),/Comfort Food/);
        assert.equal(await page.locator('#recipeEditCategoryCuisine').inputValue(),'Peruvian');
        await render('Undo');
        assert.equal(await snapshot(),draft);
        await render('Redo');
        assert.equal(await snapshot(),updated);
        assert.equal(saves,0);
        // Cookbook metadata is a separate write, only permitted at explicit save.
        let categoryWrites = 0;
        await page.route('**/api/cookbooks/*/recipe_categories*', route => {
            assert.equal(route.request().method(), 'POST');
            categoryWrites++;
            return route.continue();
        });
        page.on('dialog', prompt => prompt.accept());
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        assert(categoryWrites > 0);
        await page.reload();
        await ready();
        await render('Quick Edit');
        await open();
        assert.deepEqual(await chips(cuisine),['Peruvian','Mexican']);
        assert.deepEqual(await chips(custom),['Creamy','Potato Dish','Comfort Food']);
        assert.equal((await chips(dietary)).length,2);
    """, classifications=CLASSIFICATIONS, initial_cookbook="Dinner")
    assert saved["cuisine_tags"] == ["Peruvian", "Mexican"]
    assert saved["description"] == "Earlier editor draft"


def test_classification_editor_and_registry_refresh(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        const logs = [];
        const quickEditScripts = [];
        page.on('response', response => {
            if (new URL(response.url()).pathname === '/static/js/recipe-preview-edit.js') {
                quickEditScripts.push(response);
            }
        });
        page.on('console', msg => {
            if (['error','warning'].includes(msg.type())) logs.push(msg.text());
        });
        await page.goto(base + '/test-quick-edit#recipe-editor');
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor();
        await page.locator('[data-recipe-edit-tab=recipeinformation]').click();
        const editor = page.locator('[data-recipe-edit-multiselect-field=cuisine]');
        const editorValues = page.locator('#recipeEditCuisineTags');
        await click('Add cuisine',editor);
        await editor.getByRole('option',{name:'Italian'}).click();
        assert.equal(await editorValues.inputValue(), 'Peruvian, Italian');
        await click('Done',editor);
        await render('Preview Recipe', page);
        await render('Quick Edit');
        // The server only marks the current content-versioned URL immutable.
        assert.equal(quickEditScripts.length, 1);
        assert.match(quickEditScripts[0].headers()['cache-control'], /immutable/);
        const original = await snapshot();
        await click('Edit classification and tags');
        const picker = dialog.locator('[data-tags=cuisine]');
        await click('Add cuisine',picker);
        await picker.getByRole('option',{name:'Mexican'}).click();
        const manage = picker.getByRole('link',{name:/Manage Cuisine Categories/});
        assert.equal(await manage.getAttribute('href'),await editor.locator('a').getAttribute('href'));
        assert.equal(await manage.getAttribute('target'),'_blank');
        const [tab] = await Promise.all([page.waitForEvent('popup'),manage.click()]);
        await tab.waitForURL('**/admin/master-data/cuisine-categories**');
        await tab.close();
        await page.bringToFront();
        // Simulate a registry addition without modifying a workspace.
        await page.route('**/api/master-data/cuisine-categories*', route => route.fulfill({
            json:{categories:[{value:'Peruvian',icon:'flag:pe'},{value:'Italian',icon:'flag:it'},
                {value:'Mexican',icon:'flag:mx'},{value:'New cuisine',icon:'flag:jp'}]}
        }));
        await page.evaluate(async () => {
            await refreshRecipeEditCuisineCategoryRegistry();
            window.dispatchEvent(new Event('focus'));
        });
        if (!await picker.getByRole('listbox').isVisible()) await click('Add cuisine',picker);
        await picker.getByRole('option',{name:'New cuisine'}).waitFor();
        assert.equal(await picker.getByRole('option',{selected:true}).count(),3);
        assert.equal(await snapshot(),original);
        await click('Cancel',dialog);
        assert.equal(await snapshot(),original);
        assert.equal(saves,0);
        assert.deepEqual(logs,[]);
    """, direct_preview=True, classifications=CLASSIFICATIONS, initial_cookbook="Dinner")


def test_equipment_picker_floats_without_moving_the_dialog(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(7000);
        const field = dialog.locator('[name=value]');
        const menu = dialog.locator('.quick-equipment-menu');
        const list = menu.getByRole('listbox');
        const layout = () => dialog.evaluate(box => {
            const controls = box.querySelectorAll('header, [name=value], .quick-open-master, .quick-equipment-details, '
                + '.quick-equipment-images, [name=mode], footer button');
            return [box,...controls].map(el => {
                const {x,y,width,height} = el.getBoundingClientRect();
                return [x,y,width,height];
            }).concat([box.querySelector('.quick-fields').scrollTop, document.querySelector('#appContent').scrollTop]);
        });
        async function checkPopup(above = false) {
            await menu.evaluate(el => Promise.all(el.getAnimations().map(a => a.finished)));
            const m = await menu.boundingBox(), f = await field.boundingBox();
            const lookup = await dialog.locator('.quick-ingredient-lookup').boundingBox();
            const done = await dialog.locator('[type=submit]').boundingBox();
            assert.equal(await menu.evaluate(el => getComputedStyle(el).position), 'fixed');
            assert(Math.abs(m.x - f.x) < 1 && Math.abs(m.width - lookup.width) < 1);
            assert(m.y >= 0 && m.y + m.height <= done.y, JSON.stringify({m,f,done}));
            assert(above ? m.y + m.height < f.y : m.y > f.y + f.height);
        }
        const records = Array.from({length:20}, (_,i) => ({
            name:'bowl ' + i, id:String(i+1), equipment_section:'Bowls', usage_count:i,
        }));
        let release;
        const pending = new Promise(resolve => { release = resolve; });
        await page.route('**/api/master-data/equipment/options*', async route => {
            const query = new URL(route.request().url()).searchParams.get('search');
            if (query === 'mixing bowl') await pending;
            const equipment = query === 'none' ? [] : query === 'one' ? records.slice(0,1) : records;
            await route.fulfill({json:{ok:true,equipment}});
        });
        await click('Edit equipment image',row('equipment'));
        await dialog.locator('[data-current] img').evaluate(img => img.decode());
        const desktop = await layout();
        await field.click();
        await menu.getByText(/Searching equipment/).waitFor();
        assert.deepEqual(await layout(),desktop);
        release();
        await list.getByRole('option').last().waitFor();
        await checkPopup();
        for (let i=0; i<12; i++) await field.press('ArrowDown');
        assert(await list.evaluate(el => el.scrollTop > 0));
        assert.deepEqual(await layout(),desktop);
        await field.press('Escape');
        await menu.waitFor({state:'hidden'});
        assert.equal(await field.getAttribute('aria-expanded'),'false');
        assert.equal(await field.getAttribute('aria-activedescendant'),null);
        assert.deepEqual(await layout(),desktop);
        await field.fill('one');
        await list.getByRole('option',{name:/bowl 0/}).waitFor();
        assert.deepEqual(await layout(),desktop);
        await field.fill('none');
        await menu.getByText(/No matching/).waitFor();
        assert.deepEqual(await layout(),desktop);
        await dialog.locator('h2').click();
        await menu.waitFor({state:'hidden'});
        assert.deepEqual(await layout(),desktop);
        await page.setViewportSize({width:390,height:844});
        await page.emulateMedia({reducedMotion:'reduce'});
        const phone = await layout();
        await field.fill('bowl');
        await list.getByRole('option').last().waitFor();
        await checkPopup();
        assert.deepEqual(await layout(),phone);
        await page.setViewportSize({width:390,height:370});
        await page.waitForFunction(() => document.querySelector('dialog.quick-equipment').offsetHeight < 370);
        await checkPopup();
        assert(await list.evaluate(el => el.scrollHeight > el.clientHeight));
        await field.press('Escape');
        assert(await dialog.isVisible());
        await field.press('Escape');
        await dialog.waitFor({state:'hidden'});
        await page.setViewportSize({width:390,height:844});
        await click('Add equipment');
        const add = await layout();
        await field.click();
        await list.getByRole('option').last().waitFor();
        await checkPopup(true);
        assert.deepEqual(await layout(),add);
        await field.press('Tab');
        assert(await menu.locator('a').evaluate(el => el === document.activeElement));
        await page.keyboard.press('Escape');
        await menu.waitFor({state:'hidden'});
        assert(await field.evaluate(el => el === document.activeElement));
        await click('Cancel',dialog);
        assert.deepEqual(await snapshot(),draft);
        assert.equal(saves,0);
    """, equipment=[{"equipment":"mixing bowl"},{"equipment":"oven"}],
        master_equipment=[{"equipment":"mixing bowl","equipment_image_url":"/static/test-bowl.png"}])


def test_equipment_picker_link_refresh_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(7000);
        const add = () => click('Add equipment');
        const field = dialog.getByRole('combobox', {name:'Equipment'});
        const master = dialog.getByRole('button', {name:'Open master equipment'});
        const active = page.locator('.quick-equipment-menu:visible');
        const exact = active.getByRole('option', {name:/mixing bowl/i});
        await add();
        await field.fill('mixing');
        await exact.waitFor();
        assert(await master.isDisabled());
        await field.press('ArrowDown');
        assert.equal(await field.getAttribute('aria-activedescendant'), await exact.getAttribute('id'));
        await field.press('Enter');
        assert(await master.isEnabled());
        assert.equal(await field.inputValue(), 'Mixing bowl');
        await dialog.locator('.quick-equipment-details img').waitFor();
        await dialog.locator('.quick-photo-view').click();
        await page.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        assert(await dialog.isVisible());
        await field.click();
        await exact.waitFor();
        assert.equal(await exact.getAttribute('aria-selected'),'true');
        await field.press('Escape');
        assert(await dialog.isVisible());
        const [tab] = await Promise.all([page.waitForEvent('popup'), master.click()]);
        const record = tab.locator('[data-equipment-master-row]');
        await record.waitFor();
        const id = new URL(tab.url()).searchParams.get('edit_equipment_id');
        assert(id && id === await record.getAttribute('data-master-record-id'));
        await record.locator('[data-equipment-row-name]').fill('Large ceramic bowl');
        await record.locator('[data-equipment-row-save]').click();
        await page.waitForFunction(() => document.querySelector('dialog[open] [name=value]').value === 'Large ceramic bowl');
        await tab.close();
        assert.equal(saves,0);
        await render('Done',dialog);
        const item = row('equipment',2);
        assert.match(await item.innerText(), /Large ceramic bowl/);
        await click('Edit equipment image',item);
        await dialog.locator('[data-current] img').waitFor();
        await click('Cancel',dialog);
        await render('Move equipment up',item);
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        await page.reload();
        await ready();
        await render('Quick Edit');
        const reopened = row('equipment',1);
        await click('Edit Equipment',reopened);
        assert.equal(await field.inputValue(),'Large ceramic bowl');
        assert(await master.isEnabled());
        assert.equal(String(await page.evaluate(()=>collectRecipeEquipmentRows()[1].master_equipment_id)),id);
        await field.fill('Different utensil');
        assert(await master.isDisabled());
        assert.equal(await dialog.locator('.quick-equipment-details img').count(),0);
        await field.press('Escape');
        await click('Cancel',dialog);
        assert.match(await reopened.innerText(), /Large ceramic bowl/);
        assert.equal(saves,1);
    """, equipment=[{"equipment":"oven"}, {"equipment":"whisk", "equipment_image_url":"/static/test-whisk.png"}],
        master_equipment=[{"equipment":"oven"}, {"equipment":"whisk"},
                          {"equipment":"Mixing bowl", "equipment_image_url":"/static/test-bowl.png"}])
    assert saved["equipment"][1]["equipment"] == "Large ceramic bowl"
    assert not saved["equipment"][1].get("equipment_image_url")
    assert saved["equipment"][2]["equipment_image_url"] == "/static/test-whisk.png"
    assert len(recipe_master_data_service.list_equipment(user_id=RECIPE_SAVE_TEST_USER_ID)) == 3


def test_equipment_picker_custom_cancel_and_failure(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(6500);
        await page.setViewportSize({width:390,height:844});
        const first = row('equipment');
        await click('Edit Equipment',first);
        const field = dialog.getByRole('combobox',{name:'Equipment',exact:true});
        const menu = page.locator('.quick-equipment-menu:visible');
        await field.fill('mix');
        await menu.getByRole('option',{name:/mixing bowl/i}).click();
        assert.equal(await field.inputValue(),'Mixing bowl');
        await dialog.locator('[data-current] img').waitFor();
        assert.equal(await dialog.locator('[data-current] img').getAttribute('src'), '/static/test-local.png');
        await click('Done',dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(), /Confirm the image/);
        await dialog.getByLabel('Keep the recipe image for Mixing bowl.').check();
        await render('Done',dialog);
        assert.deepEqual(await page.evaluate(()=>collectRecipeInstructionRows()[0].equipment_used), ['Mixing bowl']);
        await click('Add equipment');
        const add = dialog.getByRole('combobox');
        await add.fill('no such pan');
        await dialog.getByText(/No matching equipment/).waitFor();
        const [registry] = await Promise.all([page.waitForEvent('popup'),dialog.getByText('Manage Master Equipment').click()]);
        await registry.waitForURL('**/admin/master-data/equipment*');
        await registry.close();
        assert.equal(await add.inputValue(),'no such pan');
        await click('Close',dialog);
        await page.route('**/api/master-data/equipment/options*', route=>route.fulfill({status:503,json:{ok:false}}));
        await click('Add equipment');
        await add.fill('Custom pan');
        await dialog.getByText(/Search unavailable/).waitFor();
        await render('Done',dialog);
        assert.match(await row('equipment',2).innerText(), /Custom pan/);
        assert.equal(await page.evaluate(()=>collectRecipeEquipmentRows()[2].master_equipment_id),undefined);
        await render('Cancel',preview.locator('.recipe-preview-heading'));
        assert.deepEqual(await snapshot(), draft);
        assert.equal(saves,0);
    """, equipment=[{"equipment":"oven", "equipment_image_url":"/static/test-local.png"}, {"equipment":"whisk"}],
        master_equipment=[{"equipment":"oven"}, {"equipment":"whisk"},
                          {"equipment":"Mixing bowl", "equipment_image_url":"/static/test-bowl.png"}])


def test_unified_equipment_editor_retains_only_confirmed_image_actions(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(7000);
        const box = page.locator('dialog.quick-equipment[open]');
        const field = box.getByRole('combobox',{name:'Equipment',exact:true});
        const mode = box.locator('select[name=mode]');
        const toggle = box.getByRole('button',{name:/Image management/});
        const master = box.getByRole('button',{name:'Open master equipment'});
        const steps = page.locator('dialog.step-dialog[open]');
        async function addBowl() {
            assert.equal(await toggle.getAttribute('aria-expanded'),'false');
            assert(!await mode.isVisible());
            await field.fill('mixing');
            await box.getByRole('option',{name:/mixing bowl/i}).click();
            assert(await master.isEnabled());
            await box.locator('[data-current] img').waitFor();
            await toggle.click();
            await mode.selectOption('upload');
            await box.locator('input[type=file]').setInputFiles({name:'bowl.png',mimeType:'image/png',buffer:png});
            await box.locator('[data-replacement] img').waitFor();
        }
        await click('Edit step',row('step'));
        await click('Add Equipment',steps);
        await addBowl();
        await click('Done',box);
        await click('Cancel',steps);
        assert.equal(await row('equipment',2).count(),0);
        assert.equal(await page.evaluate(()=>integratedRecipePreview.quick.hasPendingImage('equipment')),false);
        await click('Add equipment');
        await addBowl();
        await render('Done',box);
        const bowl = row('equipment',2);
        await bowl.locator('.recipe-task-text > span').click();
        assert.equal(await box.locator('h2').innerText(),'Edit equipment');
        assert.equal(await toggle.getAttribute('aria-expanded'),'false');
        assert.equal(await field.inputValue(),'mixing bowl');
        assert(await master.isEnabled());
        await box.locator('[data-replacement] img').waitFor();
        assert.equal(await mode.inputValue(),'upload');
        await field.fill('whisk');
        await box.getByRole('option',{name:/whisk/i}).click();
        assert.equal(await box.locator('[data-current] img').getAttribute('src'),'/static/test-whisk.png');
        assert(await box.getByLabel('Keep the pending upload for whisk.').isVisible());
        await click('Close',box);
        await click('Edit equipment image',bowl);
        assert.equal(await toggle.getAttribute('aria-expanded'),'true');
        assert.equal(await field.inputValue(),'mixing bowl');
        assert.equal(await mode.inputValue(),'upload');
        await mode.selectOption('keep');
        await toggle.click();
        await render('Done',box);
        assert.equal(await page.evaluate(()=>integratedRecipePreview.quick.hasPendingImage('equipment')),false);
        await click('Edit Equipment',bowl);
        assert.equal(await toggle.getAttribute('aria-expanded'),'false');
        await toggle.click();
        await mode.selectOption('generate');
        await generatePreview(box);
        await render('Done',box);
        assert.equal(await page.evaluate(()=>integratedRecipePreview.quick.hasPendingImage('equipment')),true);
        await render('Cancel',preview.locator('.recipe-preview-heading'));
        assert.deepEqual(await snapshot(),draft);
        assert.equal(saves,0);
    """, master_equipment=[{"equipment":"oven"}, {"equipment":"whisk","equipment_image_url":"/static/test-whisk.png"},
                          {"equipment":"mixing bowl","equipment_image_url":"/static/test-bowl.png"}])


def test_equipment_added_in_step_saves_only_recipe_photo(monkeypatch, tmp_path):
    monkeypatch.setattr(recipe_edit_service, "save_uploaded_recipe_detail_image_file",
                        lambda *_args: "/static/test-override.png")
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(9000);
        const writes = [];
        await page.route('**/api/recipe_detail_image', route => {
            writes.push(route.request().method());
            return route.continue();
        });
        const step = page.locator('dialog.step-dialog[open]');
        const box = page.locator('dialog.quick-equipment[open]');
        await click('Edit step',row('step'));
        await click('Add Equipment',step);
        await box.locator('input[name=value]').fill('bowl');
        await box.getByRole('option',{name:/mixing bowl/i}).click();
        await click('Image management',box);
        await box.locator('select[name=mode]').selectOption('upload');
        await box.locator('input[type=file]').setInputFiles({name:'my-bowl.png', mimeType:'image/png', buffer:png});
        await box.locator('[data-replacement] img').waitFor();
        await click('Done',box);
        await render('Done',step);
        await click('Edit equipment image',row('equipment',2));
        assert.equal(await box.locator('select[name=mode]').inputValue(),'upload');
        await click('Cancel',box);
        assert.equal(saves,0);
        assert.deepEqual(writes,[]);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        assert.deepEqual(writes,['POST']);
    """, master_equipment=[{"equipment":"oven"}, {"equipment":"whisk"},
                          {"equipment":"mixing bowl", "equipment_image_url":"/static/test-master.png"}])
    assert "mixing bowl" in saved["instructions"][0]["equipment_used"]
    assert saved["equipment"][2]["equipment_image_url"] == "/static/test-override.png"
    master = recipe_master_data_service.master_record_for_name("equipment", RECIPE_SAVE_TEST_USER_ID, "mixing bowl")
    assert master["image_url"] == "/static/test-master.png"


def test_editor_image_viewer_keeps_recipe_draft(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        // Use a landscape image to catch stretching and cropping at the initial fit.
        await page.route('**/static/test-bowl.png', route => route.fulfill({contentType:'image/svg+xml',
            body:'<svg xmlns="http://www.w3.org/2000/svg" width="520" height="380">'
                +'<rect width="520" height="380" fill="#e3f4f0"/>'
                +'<text x="260" y="275" text-anchor="middle" font-size="240">🥣</text></svg>'}));
        await page.goto(base + '/test-quick-edit#recipe-editor');
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(1\)/}).waitFor();
        await page.locator('[data-recipe-edit-tab=recipeinformation]').click();
        await page.locator('#recipeEditDescription').fill('Pending description');
        const before = await snapshot();
        const viewer = page.locator('#recipeImageLightbox.open');
        page.setDefaultTimeout(6500);
        for (const [tab,selector,title] of [
            ['equipment','.recipe-equipment-image',/mixing bowl/i],
            ['instructions','[data-step-image-panel] .recipe-step-image',/^Step 1/],
            ['ingredients','.recipe-ingredient-image',/lemon/i]
        ]) {
            await page.locator('[data-recipe-edit-tab='+tab+']').click();
            const thumbnail = page.locator(selector+':visible').first();
            await thumbnail.scrollIntoViewIfNeeded();
            await page.locator(selector+'[aria-haspopup=dialog]:visible').first().waitFor();
            await thumbnail.click();
            assert.match(await viewer.locator('h2 span').innerText(),title);
            if (tab === 'equipment') {
                await viewer.locator('[data-in]').waitFor();
                const rect = await viewer.locator('img').boundingBox();
                assert(Math.abs(rect.width / rect.height - 520 / 380) < 0.01);
                if (process.env.VIEWER_SHOTS) await page.screenshot({path:process.env.VIEWER_SHOTS+'/equipment-desktop.png'});
            }
            await viewer.locator('[data-in]').click();
            assert.equal(await viewer.locator('output').innerText(),'150%');
            await page.keyboard.press('Escape');
            assert(await thumbnail.evaluate(img => img === document.activeElement));
            assert.deepEqual(await snapshot(),before);
        }
        assert.equal(saves,0);
    """, direct_preview=True,
        ingredients=[dict(ingredient="lemon", quantity="1", unit="each", ingredient_image_url="/static/test-lemon.png")],
        equipment=[dict(equipment="mixing bowl", equipment_image_url="/static/test-bowl.png")],
        instructions=[dict(instruction="Stir.", step_image_url="/static/test-step.png")])


def test_quick_equipment_source_and_pending_images(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(5500);
        const open = (n = 0) => click('Edit equipment image', row('equipment',n));
        const image = dialog.locator('[data-current] img');
        const mode = dialog.locator('select[name=mode]');
        const master = dialog.getByRole('button', {name:'Open master equipment'});
        await open();
        await image.waitFor();
        assert.equal(await dialog.locator('.quick-equipment-details strong').first().innerText(), 'mixing bowl');
        assert.match(await dialog.locator('[data-origin]').innerText(), /Master equipment/i);
        assert.equal(await image.getAttribute('src'), '/static/test-master.png');
        assert.equal(await mode.locator('option[value=remove]').count(), 0);
        await image.click();
        const viewer = dialog.locator('#recipeImageLightbox.open');
        await viewer.waitFor();
        assert.equal(await viewer.locator('h2 span').innerText(), 'mixing bowl');
        assert.equal(await viewer.locator('h2 small').textContent(), 'Equipment');
        await viewer.locator('[data-in]').click();
        assert.equal(await viewer.locator('output').innerText(), '150%');
        await page.keyboard.press('Escape');
        assert(await dialog.isVisible());
        assert(await dialog.locator('[data-current] button').evaluate(el => document.activeElement === el));
        const [tab] = await Promise.all([page.waitForEvent('popup'), master.click()]);
        const record = tab.locator('[data-equipment-master-row]');
        await record.waitFor();
        assert.equal(await record.getAttribute('data-master-record-id'), new URL(tab.url()).searchParams.get('edit_equipment_id'));
        assert.equal(await record.locator('[data-equipment-row-name]').inputValue(), 'mixing bowl');
        await tab.setViewportSize({width:390, height:844});
        await tab.reload();
        await record.locator('[data-equipment-row-name]').waitFor({timeout:5500});
        assert.equal(await record.locator('[data-equipment-mobile-toggle]').getAttribute('aria-expanded'), 'true');
        await tab.close();
        await mode.selectOption('upload');
        await dialog.locator('input[type=file]').setInputFiles({name:'bowl.png', mimeType:'image/png', buffer:png});
        await dialog.locator('[data-replacement] img').waitFor();
        assert(await image.isVisible());
        await dialog.locator('[data-replacement] img').click();
        assert.equal(await viewer.locator('h2 small').textContent(), 'Pending upload');
        assert.equal(await viewer.locator('output').innerText(), '100%');
        assert.match(await viewer.locator('img').getAttribute('src'), /^blob:/);
        await viewer.getByRole('button', {name:'Close image'}).click();
        assert.equal(await mode.inputValue(), 'upload');
        await render('Done', dialog);
        await open();
        await dialog.locator('[data-replacement] img').waitFor();
        assert.equal(await mode.inputValue(), 'upload');
        await mode.selectOption('generate');
        assert.match(await dialog.innerText(), /Review the result/);
        await click('Cancel', dialog);
        await open();
        assert.equal(await mode.inputValue(), 'upload');
        await mode.selectOption('keep');
        await render('Done', dialog);
        await open(1);
        await master.waitFor();
        assert.equal(await image.getAttribute('src'), '/static/test-local.png');
        await dialog.locator('summary').click();
        await dialog.locator('[data-master] img').waitFor();
        await mode.selectOption('remove');
        assert.match(await dialog.innerText(), /show the master image/);
        await click('Close', dialog);
        await open(2);
        await dialog.getByText('No image available').waitFor();
        assert(await master.isDisabled());
        await page.keyboard.press('Escape');
        await open(3);
        await dialog.getByText('Image could not be loaded.').waitFor();
        await click('Cancel', dialog);
        await click('Edit step image', row('step'));
        await image.waitFor();
        assert.match(await dialog.innerText(), /Step 1/);
        await image.click();
        assert.match(await viewer.locator('h2 span').innerText(), /^Step 1/);
        await page.keyboard.press('Escape');
        await click('Cancel', dialog);
        await coverAction(/^(Change|Add) image$/);
        assert.equal(await mode.inputValue(),'upload');
        await image.waitFor();
        assert.match(await dialog.innerText(), /Corn Spoon Bread/);
        await click('Cancel', dialog);
        assert.equal(saves, 0);
        await render('Cancel');
        assert.deepEqual(await snapshot(), draft);
    """, equipment=[{"equipment": "mixing bowl"}, {"equipment": "oven", "equipment_image_url": "/static/test-local.png"},
                    {"equipment": "whisk"}, {"equipment": "pan", "equipment_image_url": "/static/missing.png"}],
        master_equipment=[{"equipment": "mixing bowl", "equipment_image_url": "/static/test-master.png"},
                          {"equipment": "oven", "equipment_image_url": "/static/test-oven.png"}],
        instructions=[{"instruction": "Stir.", "step_image_url": "/static/test-step.png"}],
        cover_image={"url": "/static/test-cover.png", "source": "structured_data"})
    assert not saved["equipment"][0].get("equipment_image_url")


def test_quick_image_save_follows_reordered_equipment(monkeypatch, tmp_path):
    monkeypatch.setattr(recipe_edit_service, "save_uploaded_recipe_detail_image_file",
                        lambda *_args: "/static/test-override.png")
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(8000);
        const writes = [];
        await page.route('**/api/recipe_detail_image', route => {
            writes.push(route.request().method());
            return route.continue();
        });
        await click('Edit equipment image', row('equipment'));
        await dialog.locator('select[name=mode]').selectOption('upload');
        const file = dialog.locator('input[type=file]');
        await file.setInputFiles({name:'bad.png', mimeType:'image/png', buffer:Buffer.from('broken')});
        await dialog.getByText('Image could not be loaded.').waitFor();
        await click('Done',dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(), /valid image/);
        await file.setInputFiles({name:'oven.png', mimeType:'image/png', buffer:png});
        await dialog.locator('[data-replacement] img').waitFor();
        await render('Done',dialog);
        await render('Move equipment down',row('equipment'));
        const open = () => click('Edit equipment image', row('equipment',1));
        await open();
        const current = dialog.locator('[data-current] img');
        await current.waitFor();
        assert.equal(await current.getAttribute('src'),'/static/test-master.png');
        await dialog.locator('[data-replacement] img').waitFor();
        await click('Cancel',dialog);
        assert.deepEqual(writes,[]);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.deepEqual(writes,['POST']);
        await render('Quick Edit');
        await open();
        await current.waitFor();
        await dialog.locator('summary').waitFor();
        assert.equal(await current.getAttribute('src'),'/static/test-override.png');
        assert.match(await dialog.innerText(), /Uploaded image/);
        await click('Cancel',dialog);
    """, master_equipment=[{"equipment": "oven", "equipment_image_url": "/static/test-master.png"}])
    assert [row["equipment"] for row in saved["equipment"]] == ["whisk", "oven"]
    assert saved["equipment"][1]["equipment_image_url"] == "/static/test-override.png"


def test_direct_preview_loads_rows_only_when_editing(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        const count = () => page.evaluate(() => recipeEditIngredientRows().length);
        const recipe = () => page.evaluate(() => {
            const model = integratedRecipePreview.model;
            return [model.title, model.servings, model.ingredients.map(i => [i.ingredient, i.quantity, i.unit]),
                model.ingredient_groups.map(g => [g.requirement_id, g.selected_option_id]), model.equipment,
                model.instructions.map(step => [step.instruction, step.step_number, step.time, step.equipment_used,
                    step.ingredients_used, step.step_image_url, step.instruction_id || step.id || '']),
                model.nutrition, model.recipe_notes];
        });
        const initial = await recipe();
        assert.equal(await count(), 0);
        await render('2x');
        assert.equal(await count(), 0);
        const undo = page.locator('[data-history-step=undo]');
        await Promise.all([page.waitForResponse(r => r.url() === base + '/api/recipe_preview'), undo.click()]);
        await ready();
        assert.deepEqual(await recipe(), initial);
        assert.equal(await count(), 0);
        await render('Quick Edit');
        assert.equal(await count(), 10);
        assert.deepEqual(await recipe(), initial);
        assert.equal(await page.evaluate(() => recipeEditorHasUnsavedChanges()), false);
        await click('Edit ingredient', row('ingredient'));
        await dialog.locator('[name=quantity]').fill('1/2');
        await render('Done', dialog);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        await page.reload();
        await ready();
        assert.equal(await count(), 0);
        assert.match(await preview.locator('.recipe-preview-ingredients li').first().innerText(), /^1\/2/);
    """, direct_preview=True)
    assert saved["ingredients"][0]["quantity"] == "1/2"
    assert len(saved["ingredients"]) == 10
    assert saved["instructions"][0]["instruction"] == "Preheat oven."
    assert len(saved["equipment"]) == 2


def test_direct_preview_recovers_from_interrupted_food_checks(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.route(base + '/api/recipe?*', async route => {
            const response = await route.fetch();
            const [first] = (await response.text()).split('\n');
            assert(JSON.parse(first).preview.ok);
            await route.fulfill({contentType:'application/x-ndjson', body:first + '\n'});
        }, {times:1});
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        const checks = preview.locator('.reading-checks');
        await checks.filter({hasText:'Food rule check failed. Retry'}).waitFor();
        assert.equal(await page.evaluate(() => recipeEditIngredientRows().length), 0);
        await page.evaluate(() => integratedRecipePreview.foodReview.recheck());
        await checks.filter({hasText:'Ingredient checks'}).waitFor();
        assert.equal(await page.evaluate(() => recipeEditIngredientRows().length), 0);
    """, direct_preview=True)


def test_direct_quick_edit_keeps_saved_pdf_scale(monkeypatch, tmp_path):
    from PushShoppingList.services import recipe_pdf_settings, recipe_preview_service

    def saved_settings(recipe):
        return {"options": recipe_preview_service.preview_options({"scale": 3}),
                "ingredient_option_selections": {}}

    monkeypatch.setattr(recipe_pdf_settings, "saved_settings", saved_settings)
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.goto(base + '/test-quick-edit#recipe-editor');
        await page.locator('#recipeEditIngredientCount').filter({hasText: /\(10\)/}).waitFor();
        await page.evaluate(() => openIntegratedRecipePreview({quick:true}));
        await ready();
        const servings = preview.locator('#recipePreviewServings');
        const scale = preview.locator('#recipePreviewScale');
        assert.equal(await servings.inputValue(), '36');
        assert.equal(await scale.inputValue(), '3');
        assert(await scale.isEnabled());
        assert.match(await row('ingredient').innerText(), /2 1\/4/);
        await render('Cancel');
        assert.equal(await scale.inputValue(), '3');
        assert.equal(await servings.inputValue(), '36');
        assert.equal(saves, 0);
    """, direct_preview=True)


def test_quick_edit_actions_fit_viewport(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(7000);
        await page.emulateMedia({reducedMotion:'reduce'});
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        page.on('console', msg => {
            if (['warning','error'].includes(msg.type())) errors.push(msg.text());
        });
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(), /Papas a la Huanca/);
        assert.equal(new URL(page.url()).pathname, '/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        const menu = preview.locator('.reading-shortcuts');
        const toggle = menu.locator('button[aria-controls="reading-shortcut-actions"]');
        const panel = menu.locator('#reading-shortcut-actions');
        const folder = process.env.AI_PANTRY_SHORTCUT_SCREENSHOTS;
        const assertClosed = async () => {
            assert.equal(await toggle.getAttribute('aria-expanded'), 'false');
            assert(await panel.evaluate(el => getComputedStyle(el).display === 'none' && !el.getClientRects().length));
            assert.equal(await panel.getByRole('button').count(), 0);
        };
        await render('Quick Edit');
        await render('Cancel');
        for (const [width,height] of [[390,844],[320,568],[360,740],[375,812],[430,932],[768,1024],[1024,768],[1440,950],[1920,1080],
                                     [844,390],[667,375],[568,320]]) {
            await page.setViewportSize({width,height});
            await page.evaluate(theme => window.aiPantryTheme.setPreference(theme), width===430?'light':'dark');
            await page.locator('#appContent').evaluate(el => el.scrollTop = 0);
            const activate = () => width < 1100 ? toggle.tap() : toggle.click();
            const capture = async label => {
                if (folder && width === 390) await page.screenshot({path:folder+'/quick-'+label+'.png',
                    animations:'disabled',clip:{x:0,y:0,width,height:504}});
            };
            await assertClosed();
            await capture('before');
            const target = await toggle.boundingBox();
            if (width < 1100) assert(target.width >= 44 && target.height >= 44);
            await activate();
            await panel.waitFor();
            assert.equal(await toggle.getAttribute('aria-expanded'), 'true');
            await capture('open');
            if (folder) await page.screenshot({path:folder+'/shortcuts-'+width+'.png', animations:'disabled'});
            const bounds = await panel.boundingBox();
            assert(bounds.x >= 0 && bounds.x + bounds.width <= width, width + ': ' + JSON.stringify(bounds));
            const buttons = panel.locator('button:visible');
            assert.deepEqual(await buttons.allInnerTexts(), ['Add Ingredient','Add Equipment','Add Step','Edit Nutrition']);
            for (const button of await buttons.all()) {
                assert(await button.evaluate(el => {
                    const box = el.getBoundingClientRect();
                    const visible = [box.top+2, box.bottom-2].every(y =>
                        el.contains(document.elementFromPoint(box.x + box.width/2, y)));
                    return visible && el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight;
                }), width + ': ' + await button.innerText());
            }
            await activate();
            await assertClosed();
            await capture('after');
            assert(await panel.evaluate((el,box) => !el.contains(document.elementFromPoint(
                box.x + box.width/2, box.y + box.height/2)), bounds));
        }
        await page.setViewportSize({width:390,height:844});
        const {x,y,width,height} = await toggle.boundingBox();
        for (let i=0; i<10; i++) {
            await page.touchscreen.tap(x+width/2,y+height/2);
            assert.equal(await toggle.getAttribute('aria-expanded'),String(i%2 === 0));
            assert.equal(await panel.isVisible(),i%2 === 0);
        }
        await toggle.press('Enter');
        await page.keyboard.press('Tab');
        assert(await panel.locator('button').first().evaluate(el => el === document.activeElement));
        await page.keyboard.press('Escape');
        await assertClosed();
        assert(await toggle.evaluate(el => el === document.activeElement));
        await toggle.tap();
        await preview.locator('h1').tap();
        await assertClosed();
        for (const selector of ['[data-pdf-menu-toggle]', '#recipeEditAiToolsButton', '[data-preview-action=options]']) {
            await toggle.tap();
            const other = preview.locator(selector);
            await other.tap();
            await assertClosed();
            assert.equal(await other.getAttribute('aria-expanded'),'true');
            await page.keyboard.press('Escape');
        }
        await toggle.tap();
        await page.setViewportSize({width:844,height:390});
        await panel.waitFor({state:'hidden'});
        await assertClosed();
        await page.setViewportSize({width:390,height:844});
        // An activation without pointer or focus events must also reset the menu.
        await toggle.tap();
        await Promise.all([
            page.waitForResponse(base + '/api/recipe_preview'),
            preview.locator('[data-preview-action=edit]').evaluate(button => button.click()),
        ]);
        await ready();
        await assertClosed();
        const heading = preview.locator('.recipe-preview-heading');
        await render('Cancel',heading);
        for (const [name,field] of [['Add Ingredient','[name=ingredient]'],['Add Equipment','[name=value]'],
                                    ['Add Step','[name=instruction]'],['Edit Nutrition','.quick-grid [name=value]']]) {
            await toggle.tap();
            await panel.getByRole('button', {name,exact:true}).tap();
            await dialog.locator(field).first().waitFor();
            await assertClosed();
            await click('Cancel',dialog);
            await render('Cancel',heading);
            await assertClosed();
        }
        await toggle.press('Space');
        await panel.waitFor();
        await click('Back to Editor',heading);
        await page.waitForURL(u => u.hash === '#recipe-editor');
        await render('Preview Recipe',page);
        await assertClosed();
        assert.equal(saves, 0);
    """, direct_preview=True, recipe_title="Papas a la Huancaína", servings="4 servings", has_touch=True,
        nutrition={"serving_basis": "per serving", "calories": "240 kcal"})


def test_servings_and_scale_stay_available_during_quick_edit(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(7000);
        await page.emulateMedia({reducedMotion:'reduce'});
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        page.on('console', msg => {
            if (['warning','error'].includes(msg.type())) errors.push(msg.text());
        });
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(), /Aguadito de Pollo/);
        assert.equal(new URL(page.url()).pathname, '/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        const panel = preview.locator('.reading-adjustments');
        const servings = panel.getByRole('spinbutton', {name:'Servings', exact:true});
        const scale = panel.getByRole('spinbutton', {name:'Custom scale multiplier', exact:true});
        assert.equal(await panel.locator('.reading-scale-label').innerText(), 'Scale');
        assert.equal(await servings.inputValue(), '4');
        await render('2x');
        assert.equal(await servings.inputValue(), '8');
        await render('Quick Edit');
        assert.equal(await servings.inputValue(), '8');
        assert.equal(await scale.inputValue(), '2');
        assert.equal(await panel.getByRole('button', {name:'About Servings'}).count(), 0);
        const original = await snapshot();
        await render('3x');
        assert.equal(await servings.inputValue(), '12');
        assert.match(await row('ingredient').innerText(), /3 cups? rice/);
        await render('Undo');
        assert.equal(await servings.inputValue(), '8');
        await render('Redo');
        assert.equal(await servings.inputValue(), '12');
        await scale.fill('1.5');
        await Promise.all([page.waitForResponse(base + '/api/recipe_preview'), scale.press('Enter')]);
        await ready();
        assert.equal(await servings.inputValue(), '6');
        await render('Increase servings');
        assert.equal(await servings.inputValue(), '7');
        assert.equal(await scale.inputValue(), '1.75');
        await render('1x');
        assert.equal(await servings.inputValue(), '4');
        for (const [width,height] of [[1920,1080],[1440,950],[1024,768],[768,1024],[430,932],[390,844],[360,740]]) {
            await page.setViewportSize({width,height});
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),width===430?'light':'dark');
            await panel.evaluate(el => el.scrollIntoView({block:'center', behavior:'instant'}));
            assert(await scale.isEnabled());
            assert.equal(await panel.locator('.reading-scale-label').innerText(), 'Scale');
            assert.equal(await panel.locator('[data-preview-scale]:enabled').count(),3);
            assert(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
            const folder = process.env.AI_PANTRY_SERVINGS_SCREENSHOTS;
            if (folder) await panel.screenshot({path:folder+'/scale-'+width+'.png', animations:'disabled'});
        }
        await Promise.all([page.waitForResponse(base + '/api/recipe_preview'), panel.getByRole('button',{name:'2x'}).tap()]);
        await ready();
        assert.equal(await servings.inputValue(), '8');
        assert.equal(await snapshot(), original);
        await render('Cancel');
        assert.equal(await servings.inputValue(), '8');
        assert.equal(await scale.inputValue(), '2');
        assert.equal(saves, 0);
    """, direct_preview=True, recipe_title="Aguadito de Pollo", servings="4 servings", has_touch=True,
        ingredients=[{"ingredient": "rice", "quantity": "1", "unit": "cup"}],
        equipment=[{"equipment": "large pot"}], instructions=[{"instruction": "Add the rice."}])


def test_quick_base_servings_history_save_cancel_and_scale(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        const heading = preview.locator('.recipe-preview-heading');
        const servings = preview.locator('#recipePreviewServings');
        const scale = preview.locator('#recipePreviewScale');
        const setNumber = async (field, value) => {
            await field.fill(value);
            await Promise.all([page.waitForResponse(base+'/api/recipe_preview'), field.press('Tab')]);
            await ready();
        };
        assert.equal(await servings.inputValue(), '24');
        await render('1x');
        assert.equal(await servings.inputValue(), '12');
        assert.equal(await scale.inputValue(), '1');
        assert(await scale.isEnabled());
        assert.equal(await preview.locator('[data-preview-scale="1"]').getAttribute('aria-pressed'), 'true');
        assert.equal(await preview.locator('[data-preview-metric=servings]:visible').count(), 0);
        assert(await preview.locator('[data-preview-metric=level]').isVisible());
        assert.equal(await snapshot(), draft);
        const more = preview.locator('[data-preview-action=more]');
        await more.focus();
        await Promise.all([page.waitForResponse(base+'/api/recipe_preview'), more.press('Space')]);
        await ready();
        assert(await more.evaluate(el => document.activeElement === el));
        assert.equal(await servings.inputValue(), '13');
        assert.equal(await page.locator('#recipeEditServings').inputValue(), '13 servings');
        await render('Undo', heading);
        assert.equal(await servings.inputValue(), '12');
        await render('Redo', heading);
        assert.equal(await servings.inputValue(), '13');
        await render('Decrease servings');
        await setNumber(servings, '1');
        assert(await preview.locator('[data-preview-action=less]').isDisabled());
        for (const invalid of ['', '0', '-1']) {
            await servings.fill(invalid);
            await servings.press('Enter');
            assert.equal(await servings.inputValue(), '1');
        }
        assert.match(await row('ingredient').innerText(), /3\/4/);
        await render('2x');
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
        assert.equal(await scale.inputValue(), '2');
        assert.equal(await servings.inputValue(), '24');
        await setNumber(scale, '1.5');
        assert.equal(await servings.inputValue(), '18');
        await render('Quick Edit');
        assert.equal(await servings.inputValue(), '18');
        await render('1x');
        await setNumber(servings, '8');
        assert.match(await row('ingredient').innerText(), /3\/4/);
        await setNumber(scale, '1.5');
        assert.equal(await servings.inputValue(), '12');
        await preview.locator('[data-preview-size=larger]').click();
        assert.equal(await preview.locator('[data-preview-size=larger]').getAttribute('aria-pressed'), 'true');
        await page.emulateMedia({media:'print'});
        assert(await preview.locator('[data-preview-metric=servings]').isVisible());
        assert(await preview.locator('.reading-adjustments').isHidden());
        await page.emulateMedia({media:'screen'});
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert(await scale.isEnabled());
        assert.equal(await scale.inputValue(), '1.5');
        assert.equal(await servings.inputValue(), '12');
        await render('1x');
        assert.equal(await servings.inputValue(), '8');
        assert.match(await preview.locator('.recipe-preview-ingredients li').first().innerText(), /3\/4/);
    """)
    assert saved["servings"] == "8 servings"


def test_preview_quick_edit_cancel_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, SCENARIO)
    assert saved["description"] == "Earlier editor draft"
    assert saved["ingredients"][0]["quantity"] == "1/2"
    assert saved["instructions"][1]["instruction"] == "Preheat oven."
    assert saved["instructions"][1]["time"] == "5 min"
    assert saved["instructions"][1]["equipment_used"] == ["oven", "whisk"]
    assert saved["instructions"][1]["ingredients_used"] == ["yellow cornmeal"]
    assert saved["recipe_notes"][0]["items"] == ["Serve warm."]


def test_preview_ingredient_readability(monkeypatch, tmp_path):
    from test_rules_editor import data_dir

    # An unverified preference belongs in Ingredient Checks, not on every row.
    folder = data_dir(tmp_path, RECIPE_SAVE_TEST_USER_ID)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "food_rules.json").write_text(json.dumps({
        "prefer": [{"label": "Organic", "terms": ["organic"]}], "avoid": [], "require": [], "review": [],
    }), encoding="utf-8")
    ingredients = [
        dict(ingredient="chicken thighs", quantity="2", unit="piece", preparation="cut into bite-sized pieces"),
        dict(ingredient="rice", quantity="1", unit="cup", preparation="washed and rinsed"),
        dict(ingredient="carrots", quantity="2", unit="each", size="large", purchasable_item="large carrots", preparation="sliced"),
        dict(ingredient="onion", quantity="1", unit="each", size="medium", purchasable_item="medium onion", preparation="chopped"),
        dict(ingredient="water", quantity="3", unit="cup"),
        dict(ingredient="olive oil", quantity="2", unit="tablespoon", purchasable_item="extra virgin olive oil"),
        dict(ingredient="cumin", quantity="1", unit="teaspoon"),
        dict(ingredient="coriander", quantity="1/2", unit="teaspoon"),
        dict(ingredient="cilantro leaves", quantity="1", unit="cup", preparation="chopped"),
    ]
    run_quick_edit(monkeypatch, tmp_path, r"""
        const folder = process.env.AI_PANTRY_INGREDIENT_SCREENSHOTS;
        const list = preview.locator('.recipe-preview-ingredients');
        await page.emulateMedia({reducedMotion:'reduce'});
        page.setDefaultTimeout(7000);
        page.on('console', msg => {
            if (['warning','error'].includes(msg.type())) errors.push(msg.text());
        });
        await page.route('**/static/js/firebase-auth.js',route=>route.fulfill({body:''}));
        let lookups = 0;
        page.on('request',req=>{
            if (req.url().endsWith('/api/master-data/ingredients/links')) lookups++;
        });
        await page.goto(base+'/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(),/Aguadito de Pollo/);
        assert.equal(new URL(page.url()).pathname,'/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        if (folder) {
            const ms = [];
            for(let i=0; i<5; i++) {
                await page.reload();
                await ready();
                ms.push(await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>
                    requestAnimationFrame(()=>resolve(performance.now()))))));
            }
            require('node:fs').writeFileSync(folder+'/ingredients-qa.json',JSON.stringify({base,ms,lookups}));
        }
        const showIngredients = async (width,height,mode) => {
            await page.setViewportSize({width,height});
            const jump = preview.locator('.reading-nav button[aria-controls=reading-links]');
            if (await jump.isVisible() && await jump.getAttribute('aria-expanded')==='false') await jump.click();
            await preview.locator('a[data-jump=ingredients]').click();
            const fits = await list.evaluate(el=>[el,...el.querySelectorAll('.recipe-task-row,.recipe-task-text')]
                .every(row=>row.scrollWidth<=row.clientWidth+1));
            assert(fits, 'Ingredient overflow at '+width);
            if (folder && [1920,390,430].includes(width)) {
                await page.mouse.move(0,0);
                await page.screenshot({path:folder+'/ingredients-'+mode+'-'+width+'.png',animations:'disabled'});
            }
        };
        const checkList = async () => {
            await preview.locator('.reading-checks').filter({hasText:'Unverified preference'}).waitFor();
            assert.equal(await list.locator('a, [data-im-name], .im-link, .fra-row-action').count(),0);
            const items = list.locator('.recipe-task-text');
            assert.equal(await items.count(),9);
            assert.match(await items.nth(2).innerText(),/^2 large carrots\s+sliced$/);
            assert.match(await items.nth(3).innerText(),/^1 medium onion\s+chopped$/);
            assert.deepEqual(await list.locator('.recipe-preview-buy-as').allInnerTexts(),['(Buy as: extra virgin olive oil)']);
        };
        await checkList();
        assert.equal(await list.locator('.quick-row-tools').count(),0);
        await showIngredients(390,844,'reading');
        await showIngredients(1920,1080,'reading');
        const box = list.locator('.recipe-task-check').first();
        await box.check();
        assert.equal(await list.locator('.recipe-task-text').first().getAttribute('aria-pressed'),'true');
        await click('Combined');
        await checkList();
        assert(await box.isChecked());
        await box.uncheck();
        await click('Detailed');
        assert(!await box.isChecked());
        await render('Quick Edit');
        await checkList();
        for (const [width,height] of [[1920,1080],[1440,950],[1024,768],[768,1024],[430,932],[390,844],[360,740]]) {
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),width===430?'light':'dark');
            await showIngredients(width,height,'edit');
        }
        await click('Combined');
        await checkList();
        assert.equal(lookups,0);
        await click('Edit ingredient', row('ingredient',2));
        assert.equal(await dialog.locator('[name=unit]').inputValue(),'each');
        assert.equal(await dialog.locator('[name=purchasable_item]').inputValue(),'large carrots');
        await click('Cancel',dialog);
        assert(!await list.locator('.recipe-task-check').nth(2).isChecked());
        assert.equal(saves,0);
    """, ingredients=ingredients, master_ingredients=[i["ingredient"] for i in ingredients],
        direct_preview=True, recipe_title="Aguadito de Pollo",
        equipment=[{"equipment": name} for name in ("large pot", "cutting board", "knife")],
        instructions=[{"instruction": "Heat the olive oil in a large pot and sauté the onion."},
                      {"instruction": "Add the chicken, carrots, cumin and coriander."},
                      {"instruction": "Add the rice and water. Simmer and stir in the cilantro."}])


def test_quick_ingredient_master_link_and_advanced_draft(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        await click('Edit ingredient', row('ingredient'));
        const name = dialog.locator('[name=ingredient]');
        const open = dialog.getByRole('button', {name:'Open master ingredient'});
        const picker = dialog.locator('#recipeIngredientMasterMenu');
        await name.click();
        await picker.getByRole('option', {name:/yellow cornmeal/i}).waitFor();
        await name.fill('white corn');
        assert(await open.isDisabled());
        await picker.getByRole('option', {name:/white cornmeal/i}).waitFor();
        await name.press('ArrowDown');
        await name.press('Enter');
        assert.equal(await name.inputValue(), 'white cornmeal');
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '3/4');
        await dialog.locator('[name=quantity]').fill('3');
        const [tab] = await Promise.all([page.waitForEvent('popup'), open.click()]);
        const record = tab.locator('[data-ingredient-master-row]');
        await record.waitFor();
        const id = new URL(tab.url()).searchParams.get('edit_ingredient_id');
        assert(id);
        assert.equal(await record.getAttribute('data-master-record-id'), id);
        assert.equal(await record.locator('[data-ingredient-row-name]').inputValue(), 'white cornmeal');
        await tab.setViewportSize({width:390, height:844});
        await tab.reload();
        await record.locator('[data-ingredient-row-name]').fill('fine white cornmeal');
        const refresh = page.waitForResponse(r => new URL(r.url()).pathname === '/api/master-data/ingredients/links'
            && r.request().postDataJSON().details && r.request().postDataJSON().items[0].ids[0]===id);
        await record.locator('[data-ingredient-row-save]').click();
        assert((await refresh).ok());
        await page.waitForFunction(() =>
            document.querySelector('dialog.preview-edit-dialog [name=ingredient]').value === 'fine white cornmeal');
        await tab.close();
        await click('Advanced Edit', dialog);
        const advanced = page.locator('.quick-ingredient-stage [data-recipe-ingredient-edit-panel][open]');
        await advanced.locator('[data-field=size]').first().fill('large');
        await advanced.locator('[data-field=notes]').first().fill('Leave to cool');
        await click('Apply Changes', advanced);
        await advanced.waitFor({state:'hidden'});
        assert.equal(await dialog.locator('[name=notes]').inputValue(), 'Leave to cool');
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '3');
        assert.deepEqual(await snapshot(), draft);
        await render('Done', dialog);
        assert.match(await row('ingredient').innerText(), /white cornmeal/);
        assert.equal(saves, 0);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        await page.reload();
        await ready();
        await render('Quick Edit');
        await click('Edit ingredient', row('ingredient'));
        assert.equal(await name.evaluate(field => field.recipeIngredientDraft.id()), id);
    """, master_ingredients=['yellow cornmeal', 'white cornmeal'])
    first = saved['ingredients'][0]
    assert first['ingredient'] == 'fine white cornmeal'
    assert first['quantity'] == '3'
    assert first['size'] == 'large'
    assert first['notes'] == 'Leave to cool'
    assert saved['description'] == 'Earlier editor draft'


def test_quick_unit_picker_aliases_master_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        const powder = row('ingredient', 3);
        const unit = dialog.getByRole('combobox', {name:'Unit', exact:true});
        const quantity = dialog.locator('[name=quantity]');
        const options = dialog.getByRole('listbox', {name:'Units'});
        const open = dialog.getByRole('button', {name:'Open master unit'});
        await click('Edit ingredient', powder);
        assert.equal(await unit.inputValue(), 'teaspoon');
        await unit.click();
        assert(await options.getByRole('option').count() > 3);
        assert.match(await options.locator('[aria-selected=true]').innerText(), /teaspoon\s+tsp\s+Volume/);
        await unit.press('Escape');
        assert(await dialog.isVisible() && !await options.isVisible());
        assert.equal(await snapshot(), draft);
        await unit.click();
        for (const [alias, name] of Object.entries({tsp:'teaspoon', cups:'cup', 'fl oz':'fluid ounce',
            oz:'ounce', lb:'pound', g:'gram', kg:'kilogram', ml:'milliliter', tbsp:'tablespoon'})) {
            await unit.fill(alias);
            const active = options.locator('.is-active');
            assert.equal(await active.locator('strong').innerText(), name);
            assert.equal(await unit.getAttribute('aria-activedescendant'), await active.getAttribute('id'));
        }
        await unit.press('Enter');
        assert(!await options.isVisible());
        assert.equal(await unit.inputValue(), 'tablespoon');
        assert.equal(await quantity.inputValue(), '2');
        await dialog.locator('[name=notes]').fill('Keep the draft');
        const [tab] = await Promise.all([page.waitForEvent('popup'), open.click()]);
        await tab.waitForURL('**/admin/master-data/units?edit_unit_id=volume_tablespoon');
        const record = tab.locator('[data-unit-master-row].is-inline-editing [data-unit-row-name]');
        await record.waitFor({timeout:6000});
        assert.equal(await record.inputValue(), 'tablespoon');
        await tab.setViewportSize({width:390,height:844});
        await tab.reload();
        await record.waitFor({timeout:6000});
        assert.equal(await record.inputValue(), 'tablespoon');
        await tab.close();
        assert.equal(await dialog.locator('[name=notes]').inputValue(), 'Keep the draft');
        await render('Done', dialog);
        assert.match(await powder.innerText(), /4 tablespoons?/);
        assert.equal(saves, 0);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(), draft);
        await render('Quick Edit');
        await click('Edit ingredient', powder);
        assert.equal(await unit.inputValue(), 'teaspoon');
        await unit.fill('tbsp');
        await options.getByRole('option', {name:/tablespoon/}).click();
        await render('Done', dialog);
        page.setDefaultTimeout(30000); // The save and subsequent full projection can exceed a single control timeout.
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        await page.reload();
        await ready();
        await render('Quick Edit');
        await click('Edit ingredient', powder);
        assert.equal(await unit.inputValue(), 'tablespoon');
        assert.equal(await quantity.inputValue(), '2');
        assert.equal(saves, 1);
    """, master_ingredients=['baking powder'])
    assert saved['ingredients'][3]['unit'] == 'tablespoon'
    assert saved['ingredients'][3]['quantity'] == '2'


def test_quick_unit_picker_floats_and_supports_keyboard_navigation(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        await click('Edit ingredient', row('ingredient',3));
        const unit = dialog.locator('[name=unit]');
        const menu = dialog.locator('.quick-unit-menu');
        const layout = () => dialog.evaluate(box => [
            ...[box, ...box.querySelectorAll('header,[name=quantity],[name=unit],[name=preparation],footer button')]
                .map(el => el.getBoundingClientRect().toJSON()),
            box.querySelector('.quick-fields').scrollTop,
            document.querySelector('#appContent').scrollTop,
        ]);
        for (const [width,height] of [[1440,950],[390,844],[320,568]]) {
            await page.setViewportSize({width,height});
            await dialog.locator('[name=quantity]').focus();
            await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
            // Make the measurement row visible before measuring popup movement.
            // At 320px it can start below the independently scrolling form.
            await unit.scrollIntoViewIfNeeded();
            const before = await layout();
            await unit.click();
            assert.equal(await unit.getAttribute('aria-expanded'), 'true');
            assert.deepEqual(await layout(), before);
            const m = await menu.boundingBox(), d = await dialog.boundingBox(), f = await unit.boundingBox();
            assert(m.x >= d.x && m.x + m.width <= d.x + d.width + 1);
            assert(m.y >= 0 && m.y + m.height <= (await dialog.locator('[type=submit]').boundingBox()).y + 1);
            assert(m.y + m.height < f.y || m.y > f.y + f.height);
            await unit.press('ArrowDown');
            await unit.press('ArrowDown');
            assert.equal(await menu.locator('.is-active strong').innerText(), 'tablespoon');
            await unit.press('ArrowUp');
            assert.equal(await menu.locator('.is-active strong').innerText(), 'teaspoon');
            await unit.press('Escape');
            assert.equal(await unit.getAttribute('aria-expanded'), 'false');
            assert.equal(await unit.getAttribute('aria-activedescendant'), null);
            await unit.click();
            await unit.pressSequentially('tsp');
            assert.equal(await unit.inputValue(),'tsp');
            await unit.press('Enter');
            assert.equal(await unit.inputValue(),'teaspoon');
            assert.deepEqual(await layout(), before);
            await unit.click();
            await dialog.locator('[name=quantity]').click();
            assert(!await menu.isVisible());
        }
        await unit.fill('no match');
        await unit.press('ArrowDown');
        const manage = menu.getByRole('link', {name:'Manage units'});
        assert(await manage.evaluate(a => a === document.activeElement));
        const [tab] = await Promise.all([page.waitForEvent('popup'), manage.press('Enter')]);
        await tab.waitForURL('**/admin/master-data/units*');
        await tab.close();
        assert.equal(await unit.inputValue(), 'no match');
        await click('Cancel',dialog);
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """)


def test_quick_unit_picker_custom_blank_and_choice_drafts(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        const unit = dialog.locator('[name=unit]');
        const menu = dialog.locator('.quick-unit-menu');
        await click('Add ingredient');
        await dialog.locator('[name=ingredient]').fill('nutmeg');
        await dialog.locator('[name=ingredient]').press('Escape');
        await unit.click();
        assert.match(await menu.locator('[aria-selected=true]').innerText(), /No unit/);
        await unit.fill('pinchful');
        assert.match(await menu.innerText(), /No matching units/);
        assert(await dialog.getByRole('button',{name:'Open master unit'}).isDisabled());
        await unit.press('Tab');
        assert(!await menu.isVisible());
        await click('Cancel',dialog);
        await click('Add choice group');
        const first = dialog.locator('[data-choice-option]').first();
        await click('Add ingredient', first);
        const added = first.locator('[data-choice-field=unit]').last();
        await added.fill('lb');
        await added.press('Enter');
        assert.equal(await added.inputValue(), 'pound');
        await click('Cancel',dialog);
        assert.equal(await snapshot(),draft);

        await click('Edit ingredient',row('ingredient',9));
        await dialog.locator('.bundle-summary').first().click();
        const choice = dialog.locator('[data-choice-field=unit]').first();
        await choice.fill('fl oz');
        await choice.press('Enter');
        assert.equal(await choice.inputValue(), 'fluid ounce');
        await render('Done',dialog);
        await click('Combined');
        const corn = preview.locator('[data-quick-kind=component]').filter({hasText:'fresh'});
        await click('Edit bundle ingredient',corn);
        assert.equal(await unit.inputValue(), 'fluid ounce');
        await unit.fill('kg');
        await unit.press('Enter');
        await click('Cancel',dialog);
        await click('Detailed');
        await click('Edit ingredient',row('ingredient',0));
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '3/4');
        await unit.fill('pinchful');
        await unit.press('Enter');
        assert(await dialog.isVisible() && !await menu.isVisible());
        await render('Done',dialog);
        await click('Edit ingredient',row('ingredient',1));
        await unit.fill('');
        await menu.getByRole('option',{name:'No unit'}).click();
        await render('Done',dialog);
        page.setDefaultTimeout(30000); // The save and subsequent full projection can exceed a single control timeout.
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
    """)
    assert saved['ingredients'][0]['quantity'] == '3/4'
    assert saved['ingredients'][0]['unit'] == 'pinchful'
    assert not saved['ingredients'][1].get('unit')
    assert not saved['ingredients'][1].get('unit_id')
    assert not saved['ingredients'][1].get('base_unit')
    assert saved['ingredients'][1]['original_text'] == '3/4 cup all-purpose flour'
    assert saved['ingredients'][9]['substitutions'][0]['unit'] == 'fluid ounce'


def test_phone_ingredient_picker_and_advanced_cancel(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(6000);
        await page.setViewportSize({width:375, height:812});
        await click('Edit ingredient', row('ingredient'));
        const name = dialog.locator('[name=ingredient]');
        const picker = dialog.locator('#recipeIngredientMasterMenu');
        const open = dialog.getByRole('button', {name:'Open master ingredient'});
        await name.fill('cornmeal');
        const choice = picker.getByRole('option', {name:/white cornmeal/i});
        await choice.waitFor();
        const box = await picker.boundingBox();
        assert(box.x >= 0 && box.x + box.width <= 375);
        await choice.click();
        assert(await open.isEnabled());
        const photo = dialog.locator('.quick-ingredient-photo');
        await photo.locator('img').waitFor();
        assert.match(await photo.innerText(), /Master ingredient/);
        await photo.locator('button').click();
        await page.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        assert(await dialog.isVisible());
        await click('Advanced Edit', dialog);
        const advanced = page.locator('.quick-ingredient-stage [data-recipe-ingredient-edit-panel][open]');
        await advanced.locator('[data-field=notes]').first().fill('Discard me');
        await click('Cancel', advanced);
        await click('Discard Changes', advanced);
        await advanced.waitFor({state:'hidden'});
        assert.equal(await name.inputValue(), 'white cornmeal');
        assert.equal(await dialog.locator('[name=notes]').inputValue(), '');
        await name.fill('unlisted ingredient');
        assert(await open.isDisabled());
        assert(await photo.isHidden());
        await name.press('Escape');
        assert(await dialog.isVisible());
        await click('Cancel', dialog);
        assert.match(await row('ingredient').innerText(), /yellow cornmeal/);
        assert.deepEqual(await snapshot(), draft);
        assert.equal(saves, 0);
    """, master_ingredients=['yellow cornmeal', {"ingredient": "white cornmeal", "ingredient_image_url": "/static/test-white.png"}])


def test_legacy_desktop_bundle_flag_is_not_an_account_opt_out(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        await click('Back to Editor');
        await preview.waitFor({state:'detached'});
        const pattern = base + '/api/account/recipe-pdf-preferences?*';
        const bundle = preview.locator('[data-preview-option=print_bundle_info]');
        const notice = preview.locator('[data-pdf-sync-status]');
        await page.evaluate(() => localStorage.setItem('recipe-preview-options:' + document.body.dataset.viewerUserId,
            JSON.stringify({show_image:true, show_nutrition:true, print_bundle_info:false, print_notes:false})));
        // Older Python processes can serve the new JS while the settings route still returns 404.
        await page.route(pattern, route => route.fulfill({status:404, body:'Not Found'}));
        await render('Preview Recipe', page);
        await notice.waitFor();
        assert(await bundle.isChecked());
        const exports = [];
        await page.route(base + '/api/recipe_preview/pdf', route => {
            exports.push(route.request().postDataJSON());
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await openPdf();
        await preview.locator('details[data-preview-choice] summary').first().click();
        await openPdf();
        assert.equal(exports[0].options.print_bundle_info, true);
        assert.deepEqual(exports[0], exports[1]);
        assert(Object.keys(exports[0].ingredient_option_selections).length);
        await page.unroute(pattern);
        await page.evaluate(() => window.dispatchEvent(new Event('online')));
        await notice.waitFor({state:'hidden'});
        assert(await bundle.isChecked());
        if (!await bundle.isVisible()) await click('Preview Options',preview.locator('.recipe-preview-heading'));
        const saved = page.waitForResponse(r => r.url().includes('/recipe-pdf-preferences?')
            && r.request().method() === 'PATCH' && r.ok());
        await bundle.uncheck();
        await saved;
        await openPdf();
        assert.equal(exports[2].options.print_bundle_info, false);
        assert.match(await preview.locator('.recipe-pdf-status').textContent(), /without bundle details/);
        assert.equal(saves, 0);
    """)


def test_preview_pdf_options_sync_before_open_and_after_reconnection(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        const endpoint = base + '/api/account/recipe-pdf-preferences';
        const pattern = endpoint + '?*';
        const option = (tab, key) => tab.locator('[data-preview-option="' + key + '"]');
        const saved = tab => tab.waitForResponse(r => r.url().startsWith(endpoint)
            && r.request().method() === 'PATCH' && r.ok());
        const phone = await browser.newPage({viewport:{width:390, height:844}, isMobile:true, hasTouch:true});
        phone.on('pageerror', error => errors.push(error.message));
        await phone.route('**/*', route => {
            const {origin, pathname} = new URL(route.request().url());
            if (origin !== base) return route.abort();
            if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await phone.addInitScript(() => localStorage.setItem('recipe-preview-options:recipe-save-test-user',
            JSON.stringify({print_bundle_info:false})));
        await phone.goto(base + '/test-quick-edit#recipe-preview');
        await phone.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
        assert(await option(phone, 'print_bundle_info').isChecked());
        assert(await option(phone, 'show_favorites_rating').isChecked());
        await click('Preview Options');
        await Promise.all([saved(page), option(page, 'show_favorites_rating').uncheck()]);
        await Promise.all([saved(page), option(page, 'print_bundle_info').uncheck()]);
        await click('Collapse preview options');
        await Promise.all([saved(page), click('Combined')]);

        // The open phone tab must re-read the account before building the export payload.
        let exportRequest;
        await phone.route(base + '/api/recipe_preview/pdf', route => {
            exportRequest = route.request().postDataJSON();
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await openPdf(phone);
        assert.equal(exportRequest.options.print_bundle_info, false);
        assert.equal(exportRequest.options.show_favorites_rating, false);
        assert.equal(exportRequest.options.combine_ingredients, true);
        assert.equal(await phone.locator('[data-ingredient-view=combined]').getAttribute('aria-pressed'), 'true');
        assert.equal(exportRequest.options.scale, 1);
        assert.equal(await option(phone, 'print_bundle_info').isChecked(), false);
        assert.equal(await option(phone, 'show_favorites_rating').isChecked(), false);

        const options = phone.locator('[data-preview-action=options]');
        if (await options.getAttribute('aria-expanded') === 'false') await options.click();
        await phone.route(pattern, route => route.abort());
        await option(phone, 'print_notes').check();
        await phone.locator('[data-pdf-sync-status]').filter({hasText:'sync will retry'}).waitFor({state:'attached'});
        assert(await option(phone, 'print_notes').isChecked());
        await phone.unroute(pattern);
        await Promise.all([saved(phone), phone.evaluate(() => window.dispatchEvent(new Event('online')))]);
        await phone.locator('[data-pdf-sync-status]').waitFor({state:'hidden'});
        await page.evaluate(() => window.dispatchEvent(new Event('online')));
        await page.waitForFunction(() => document.querySelector('[data-preview-option=print_notes]').checked);
        assert.equal(await option(page, 'print_bundle_info').isChecked(), false);
        assert.equal(await option(page, 'show_favorites_rating').isChecked(), false);
        assert.equal(await page.locator('#recipePreviewServings').inputValue(), '24');
        assert.equal(saves, 0);
        assert.deepEqual(await snapshot(), draft);
    """)


def test_print_favorite_and_rating_follow_preview_without_saving_the_draft(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        const option = preview.getByLabel('Favorites & Rating', {exact:true});
        const heart = preview.locator('.recipe-preview-print-heart');
        const rating = preview.locator('.recipe-preview-print-rating');
        const favorite = preview.locator('[data-recipe-favorite]');
        const stars = preview.locator('[data-preview-rating="3"]');
        const photo = preview.locator('[data-preview-image] img');
        const changeOption = async (control, checked) => {
            // Switching from print to screen closes the options panel on a media-query change.
            await preview.locator('#recipePreviewOptions[hidden]').waitFor({state:'attached'});
            await click('Preview Options');
            await control.setChecked(checked);
            await page.keyboard.press('Escape');
        };
        const checkPrint = async (isFavorite, score, overPhoto = true, enabled = true) => {
            assert(await heart.isHidden() && await rating.isHidden());
            await page.emulateMedia({media:'print'});
            assert.equal(await heart.isVisible(), enabled);
            assert.equal(await rating.isVisible(), enabled);
            if (enabled) {
                assert.equal(await heart.getAttribute('aria-label'), isFavorite ? 'Favorite' : 'Not a favorite');
                const fill = await heart.locator('svg').evaluate(svg => getComputedStyle(svg).fill);
                assert.equal(fill, isFavorite ? 'rgb(215, 55, 82)' : 'none');
                assert.equal(await rating.locator('svg:visible').count(), 5);
                assert.equal(await rating.locator('svg:not([fill="none"])').count(), score);
                assert.equal((await rating.innerText()).trim(), score ? score + '/5' : '');
                const badge = await heart.boundingBox();
                if (overPhoto) {
                    const image = await photo.boundingBox();
                    assert(badge.x > image.x + image.width / 2 && badge.x + badge.width <= image.x + image.width);
                    assert(badge.y >= image.y && badge.y + badge.height < image.y + image.height / 2);
                } else {
                    const title = await preview.locator('h1').boundingBox();
                    assert(badge.x < title.x + title.width / 2 && Math.abs(badge.y - title.y) < 2);
                }
            }
            assert(await favorite.isHidden() && await stars.isHidden());
            await page.emulateMedia({media:'screen'});
        };
        await checkPrint(false, 0);
        await page.route(base + '/api/recipe_preview/rating',route => route.continue());
        await stars.click();
        await page.waitForFunction(() => !integratedRecipePreview.historyBusy);
        await checkPrint(false, 3);

        // Opening a PDF immediately after favoriting must wait for the saved state.
        let release, payload;
        const pending = new Promise(resolve => { release = resolve; });
        await page.route(base + '/api/recipe_favorite', async route => {
            await pending;
            await route.fulfill({json:{ok:true, favorite:route.request().postDataJSON().favorite}});
        });
        await page.route(base + '/api/recipe_preview/pdf', route => {
            payload = route.request().postDataJSON();
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await favorite.click();
        const synced = page.waitForResponse(r => r.url().includes('/api/account/recipe-pdf-preferences'));
        const opening = openPdf();
        await synced;
        assert.equal(payload, undefined);
        release();
        await opening;
        assert.equal(payload.recipe.rating, 3);
        assert.equal(payload.options.show_favorites_rating, true);
        await checkPrint(true, 3);
        await changeOption(option, false);
        await checkPrint(true, 3, true, false);
        assert.equal(await favorite.getAttribute('aria-pressed'), 'true');
        assert.equal(await stars.getAttribute('aria-checked'), 'true');
        await changeOption(option, true);
        await preview.locator('[data-preview-rating="0"]').click();
        await page.waitForFunction(() => !integratedRecipePreview.historyBusy);
        await checkPrint(true, 0);
        await favorite.click();
        await page.waitForFunction(() => !integratedRecipePreview.historyBusy);
        await checkPrint(false, 0);
        await photo.evaluate(el => { el.src = 'data:image/png;base64,bm90YW5pbWFnZQ=='; });
        await photo.waitFor({state:'hidden'});
        await checkPrint(false, 0, false);
        await changeOption(preview.getByLabel('Recipe image', {exact:true}), false);
        await page.setViewportSize({width:390, height:844});
        await checkPrint(false, 0, false);
        assert.equal(saves, 0);
    """, cover_image={"url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="})


def test_pdf_popup_keeps_quick_edit_and_releases_the_viewer(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        const requests = [], downloads = [], tabs = [];
        page.on('download', d => downloads.push(d));
        page.on('popup', tab => tabs.push(tab));
        const button = preview.getByRole('button', {name:'Preview PDF', exact:true});
        const status = preview.locator('.recipe-pdf-status');
        const content = page.locator('#appContent');
        const blocked = Promise.withResolvers();
        const started = Promise.withResolvers();
        await page.route(base + '/api/recipe_preview/pdf', async route => {
            requests.push(route.request().postDataJSON());
            assert.equal(route.request().headers()['x-recipe-pdf-disposition'], 'inline');
            started.resolve();
            await blocked.promise;
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await click('Edit ingredient', row('ingredient'));
        await dialog.locator('[name=quantity]').fill('3');
        await render('Done', dialog);
        await row('ingredient').locator('.recipe-task-check').check();
        await row('equipment').locator('.recipe-task-check').check();
        await preview.locator('details[data-preview-choice] summary').first().click();
        await page.evaluate(() => {
            window.revoked = [];
            const revoke = URL.revokeObjectURL;
            URL.revokeObjectURL = url => { revoked.push(url); revoke(url); };
        });
        await content.evaluate(el => {el.scrollTop = 250;});
        const position = () => page.evaluate(() => ({
            url:location.href, history:history.length, top:document.getElementById('appContent').scrollTop,
            open:[...document.querySelectorAll('#recipePreviewPage details')].map(d=>d.open),
            checked:[...document.querySelectorAll('#recipePreviewPage input:checked')].map(el=>el.outerHTML)
        }));
        const before = await position();
        assert(before.top > 0);
        // Only section navigation sticks. Activate the offscreen toolbar button
        // without Playwright scrolling it into view before the PDF code runs.
        const [pdf] = await Promise.all([page.waitForEvent('popup'),button.evaluate(el => el.click())]);
        await started.promise;
        assert.equal(await pdf.evaluate(()=>window.opener), null);
        assert.match(await pdf.locator('body').innerText(), /Preparing PDF/);
        assert(await button.isDisabled());
        await button.evaluate(el=>el.click());
        blocked.resolve();
        await pdf.waitForURL(/^blob:/, {waitUntil:'commit'});
        await status.filter({hasText:'PDF opened in a new tab.'}).waitFor();
        assert.equal(tabs.length, 1);
        assert.equal(requests.length, 1);
        assert.equal(requests[0].recipe.ingredients[0].quantity, '3');
        assert.equal(requests[0].options.scale, 2, 'Quick Edit retains the selected PDF scale');
        assert.equal(await preview.locator('#recipePreviewScale').inputValue(), '2');
        assert(Object.keys(requests[0].ingredient_option_selections).length);
        const url = pdf.url();
        assert(!await page.evaluate(url => revoked.includes(url), url));
        await pdf.close();
        await page.waitForFunction(url => revoked.includes(url), url);
        assert.deepEqual(await position(), before);
        assert(await preview.getByRole('button', {name:'Save Changes', exact:true}).isVisible());
        assert.match(await row('ingredient').innerText(), /6 cup/);
        assert(await button.isEnabled());
        assert.equal(downloads.length, 0);
        assert.equal(saves, 0);
    """)


def test_pdf_popup_blocked_download_and_retry(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        await page.setViewportSize({width:375,height:812});
        const downloads = [], tabs = [];
        page.on('download', d => downloads.push(d));
        page.on('popup', tab => tabs.push(tab));
        const sheet = page.getByRole('dialog', {name:'Recipe PDF'});
        const button = preview.getByRole('button', {name:'Preview PDF', exact:true});
        const notice = preview.locator('.recipe-pdf-status');
        let requests = 0;
        await page.route(base + '/api/recipe_preview/pdf', route => {
            requests++;
            if (requests === 2) return route.fulfill({status:503,json:{error:'Rendering failed'}});
            if (requests === 3) return route.fulfill({contentType:'application/pdf',body:'invalid'});
            return route.fulfill({contentType:'application/pdf',body:'%PDF-test'});
        });
        await page.evaluate(()=>{window.realOpen = window.open; window.open = () => null;});
        await button.click();
        await sheet.getByText(/Your browser blocked/).waitFor();
        const link = sheet.getByRole('link', {name:'Open PDF', exact:true});
        assert.equal(await link.getAttribute('target'), '_blank');
        assert.equal(await link.getAttribute('rel'), 'noopener');
        assert.match(await link.getAttribute('href'), /^blob:/);
        assert.equal(await notice.textContent(), '');
        assert.equal(tabs.length, 0);
        assert.equal(downloads.length, 0);
        const [download] = await Promise.all([
            page.waitForEvent('download'), sheet.getByRole('link', {name:'Download PDF'}).click()
        ]);
        assert.equal(download.suggestedFilename(), 'Corn Spoon Bread - AI Pantry.pdf');
        assert.equal(requests, 1);
        await click('Cancel',sheet);
        await page.evaluate(()=>{window.open = window.realOpen;});
        await button.click();
        await sheet.getByText('Rendering failed').waitFor();
        assert.equal(await notice.textContent(), '');
        assert(await link.isHidden());
        await click('Retry',sheet);
        await sheet.getByText(/No printable PDF/).waitFor();
        await click('Retry',sheet);
        await notice.filter({hasText:'PDF opened in a new tab.'}).waitFor();
        assert.equal(requests,4);
        assert.equal(tabs.length,3);
        assert(tabs[0].isClosed() && tabs[1].isClosed());
        await tabs[2].close();
        assert.equal(downloads.length,1);
        assert.equal(saves,0);
        assert.deepEqual(await snapshot(),draft);
    """)


def test_pdf_popup_cancellation_and_viewer_unavailable(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        const button = preview.getByRole('button', {name:'Preview PDF', exact:true});
        const tabs = [], downloads = [];
        page.on('popup', p => tabs.push(p));
        page.on('download', d => downloads.push(d));
        const pending = Promise.withResolvers(), release = Promise.withResolvers();
        let requests = 0;
        await page.route(base + '/api/recipe_preview/pdf', async route => {
            if (++requests === 2) {
                pending.resolve();
                await release.promise;
            }
            await route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await page.evaluate(()=>Object.defineProperty(navigator,'pdfViewerEnabled',{configurable:true, value:false}));
        await button.click();
        const sheet = page.getByRole('dialog', {name:'Recipe PDF'});
        await sheet.getByText(/supported viewer/).waitFor();
        assert(await sheet.getByRole('link',{name:'Download PDF'}).isVisible());
        assert.equal(tabs.length,0);
        assert.equal(downloads.length,0);
        await click('Cancel',sheet);
        await page.evaluate(()=>{delete navigator.pdfViewerEnabled;});
        const [tab] = await Promise.all([page.waitForEvent('popup'),button.click()]);
        await pending.promise;
        const closed = tab.waitForEvent('close');
        await click('Back to Editor');
        await closed;
        release.resolve();
        await preview.waitFor({state:'detached'});
        assert.equal(requests,2);
        assert.equal(tabs.length,1);
        assert.equal(saves,0);
    """)


def test_preview_native_print_and_mobile_pdf_handoff(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        const help = preview.getByRole('button', {name:'Print via PDF'});
        const sheet = page.getByRole('dialog', {name:'Print via PDF'});
        const share = sheet.getByRole('button', {name:'Share PDF'});
        const viewer = sheet.getByRole('link', {name:'Open Printable PDF'});
        const requests = [], downloads = [];
        page.on('download', download => downloads.push(download));
        await page.route(base + '/api/recipe_preview/pdf', route => {
            requests.push(route.request().postDataJSON());
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await page.evaluate(() => {
            window.printCalls = [];
            window.print = () => {
                printCalls.push(navigator.userActivation.isActive);
                dispatchEvent(new Event('beforeprint'));
                dispatchEvent(new Event('afterprint'));
            };
        });
        await click('Print');
        assert(await help.isHidden(), 'Normal desktop printing stays unchanged');
        await page.setViewportSize({width:768, height:1024});
        await click('Print');
        assert(await help.isVisible(), 'Keep an alternative available on tablets');
        await click('Dismiss print options');
        assert(await help.isHidden());
        await page.evaluate(()=>{window.print = () => {throw new DOMException('Canceled','AbortError')}});
        await click('Print');
        assert(await help.isHidden());
        assert(await sheet.isHidden());
        assert.equal(requests.length, 0);

        await click('Combined');
        await click('Preview Options', preview.locator('.recipe-preview-heading'));
        await preview.getByLabel('Print Notes').check();
        await preview.getByLabel('Favorites & Rating').uncheck();
        await preview.getByRole('checkbox', {name:'Recipe image', exact:true}).uncheck();
        await page.keyboard.press('Escape');
        await click('Larger text');
        await page.setViewportSize({width:390, height:844});
        await page.evaluate(() => {
            // A web view can silently ignore print without reporting any events.
            window.print = () => printCalls.push(navigator.userActivation.isActive);
            window.shares = [];
            Object.defineProperties(navigator, {
                canShare: {value: ({files}) => files.length === 1 && files[0].type === 'application/pdf'},
                share: {value: async ({files:[file]}) => {
                    shares.push([navigator.userActivation.isActive, file.name, file.type, await file.text()]);
                    if (shares.length === 1) throw new DOMException('Canceled','AbortError');
                    if (shares.length === 2) throw new DOMException('Unavailable','NotAllowedError');
                }},
            });
        });
        await click('Print');
        assert.deepEqual(await page.evaluate(()=>printCalls), [true,true,true]);
        assert(await help.isVisible());
        assert.equal(requests.length, 0, 'A silent return must not auto-generate or share anything');
        await page.emulateMedia({media:'print'});
        assert(await help.isHidden());
        await page.emulateMedia({media:'screen'});
        await help.click();
        await share.waitFor();
        assert.match(await viewer.getAttribute('href'), /^blob:/);
        assert.equal(await viewer.getAttribute('target'), '_blank');
        assert.equal(await viewer.getAttribute('download'), null);
        assert.deepEqual(await page.evaluate(()=>shares), []);
        assert.equal(requests.length, 1);
        assert(requests[0].options.combine_ingredients);
        assert(requests[0].options.print_notes);
        assert.equal(requests[0].options.show_favorites_rating, false);
        assert(!requests[0].options.show_image);
        assert.equal(requests[0].options.text_size, 'larger');
        assert.equal(requests[0].options.scale, 2);
        assert(Object.keys(requests[0].ingredient_option_selections).length);
        await share.click();
        await page.waitForFunction(()=>shares.length === 1);
        assert.deepEqual(await page.evaluate(()=>shares[0]), [true,'Corn Spoon Bread - AI Pantry.pdf','application/pdf','%PDF-test']);
        assert.match(await sheet.innerText(), /AirPrint/);
        await share.click();
        await sheet.getByText(/Sharing is unavailable/).waitFor();
        assert(await viewer.isVisible());
        assert.equal(requests.length, 1);
        assert.equal(downloads.length, 0);
        await page.keyboard.press('Escape');
        await sheet.waitFor({state:'hidden'});
        await openPdf();
        assert.equal(downloads.length, 0);
        assert.deepEqual(requests[1], requests[0], 'Printing and viewing use the same recipe projection');
        assert.equal(saves, 0);
    """)


def test_preview_print_without_native_support_retries_and_cancels(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        await page.setViewportSize({width:320, height:568});
        const sheet = page.getByRole('dialog', {name:'Print via PDF'});
        const viewer = sheet.getByRole('link', {name:'Open Printable PDF'});
        let requests = 0, release, notifyStarted;
        const blocked = new Promise(resolve => {release = resolve});
        const started = new Promise(resolve => {notifyStarted = resolve});
        await page.route(base + '/api/recipe_preview/pdf', async route => {
            requests++;
            assert(!route.request().postDataJSON().options.combine_ingredients);
            if (requests === 1) return route.fulfill({status:503, json:{error:'PDF unavailable'}});
            if (requests === 3) {
                // Wait for interception, not just the earlier browser request event.
                notifyStarted();
                await blocked;
            }
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await page.evaluate(() => {
            window.print = undefined;
            Object.defineProperties(navigator, {
                share:{configurable:true, value:()=>{throw new Error('unexpected share')}},
                canShare:{value:()=>false},
            });
            window.revoked = [];
            const revoke = URL.revokeObjectURL;
            URL.revokeObjectURL = url => { revoked.push(url); revoke(url); };
        });
        await click('Preview Options');
        await click('Print');
        await sheet.getByText('PDF unavailable').waitFor();
        assert(await viewer.isHidden());
        await click('Try again',sheet);
        await viewer.waitFor();
        const url = await viewer.getAttribute('href');
        assert.equal(requests, 2);
        assert(await sheet.getByText('Share PDF').isHidden());
        await click('Cancel',sheet);
        assert.deepEqual(await page.evaluate(()=>revoked), [url]);
        assert(await preview.locator('[data-preview-action=print]').isEnabled());
        await page.evaluate(() => {
            window.print = () => { throw new Error('Printing disabled'); };
            Object.defineProperty(navigator, 'share', {value:undefined});
            const trigger = document.querySelector('[data-preview-action=print]');
            trigger.click();
            trigger.click();
        });
        await sheet.getByText('Preparing recipe for printing…').waitFor();
        await started;
        assert.equal(requests, 3);
        assert.equal(await sheet.count(), 1);
        await click('Cancel',sheet);
        release();
        await click('Preview Options');
        await click('Print');
        await viewer.waitFor();
        assert(await sheet.getByText('Share PDF').isHidden());
        assert.equal(requests, 4);
        await click('Cancel',sheet);
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """)


def test_preview_sticky_toolbar_and_options_in_both_modes(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        const content = page.locator('#appContent');
        const heading = preview.locator('.recipe-preview-heading');
        const options = preview.locator('.recipe-preview-options');
        const scrollTo = y => content.evaluate(async (el, y) => {
            el.scrollTop = y;
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }, y);
        await page.emulateMedia({reducedMotion: 'reduce'});
        for (const width of [1920, 1440, 1200, 1151, 1024, 820, 768, 701, 700, 600, 501, 500, 441, 430, 414, 390, 375, 360, 320]) {
            await page.setViewportSize({width, height: 720});
            await scrollTo(0);
            const top = (await content.boundingBox()).y;
            const mobile = width < 768;
            const nav = preview.locator('.reading-nav');
            const checkHeader = async editing => {
                await scrollTo(0);
                assert.equal(await heading.locator('nav').isVisible(), !mobile);
                assert(await options.isHidden());
                assert(await heading.locator('[data-preview-action=options]').isVisible());
                assert(await preview.locator('.reading-adjustments').getByRole('spinbutton', {name:'Servings',exact:true}).isVisible());
                assert(await preview.locator('#recipePreviewScale').isVisible());
                assert(await preview.locator('#recipePreviewScale').isEnabled());
                assert.equal(await preview.locator('[data-preview-scale]:enabled').count(), 3);
                assert.equal(await preview.locator('.reading-scale-label svg').count(), 0);
                assert(await preview.locator('[data-preview-size=normal]').isVisible());
                assert(await heading.evaluate(el => el.scrollWidth <= el.clientWidth+1),'Toolbar overflow at '+width);
                assert(await page.locator('[data-history-toggle]').isVisible());
                const actions = ['AI Tools', 'Back to Editor',
                    ...(editing ? ['Cancel', 'Save Changes'] : ['Quick Edit']),
                    'Preview Options', 'Preview PDF', 'PDF actions', 'Print'];
                for (const name of actions) {
                    const button = heading.getByRole('button',{name,exact:true});
                    assert(await button.isVisible(),name+' at '+width);
                    const box = await button.boundingBox();
                    assert(box.x >= 0 && box.x+box.width <= width+1, name+' at '+width);
                    if (mobile) assert(box.height >= 40 && box.width >= 32, name+' tap target at '+width);
                }
                assert.equal(await page.locator('[data-history-step=undo]').getAttribute('title'),
                    editing ? 'Nothing to undo' : 'Undo Change to 24 servings');
                assert.equal(await page.locator('[data-history-step=redo]').getAttribute('title'),'Nothing to redo');
                assert(await heading.locator('[data-pdf-state=missing]').isVisible());
                await click('Preview Options',heading);
                assert(await options.locator('[data-preview-option=show_image]').isVisible());
                await click('Collapse preview options',options);
                // The section bar, rather than the full toolbar, follows the reader.
                await scrollTo(100000);
                const pinned = await nav.boundingBox();
                assert(pinned.y >= top-1 && pinned.y <= top+18, 'Sticky sections at '+width);
                assert((await heading.boundingBox()).y < top);
                await scrollTo(0);
            };
            await checkHeader(true);
            await render('Cancel', heading);
            await checkHeader(false);
            await render('Quick Edit', heading);
        }
        await page.emulateMedia({media:'print'});
        assert(await heading.isHidden());
        assert(await options.isHidden());
    """)


def test_ai_tool_help_is_independent_of_recipe_actions(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(6000);
        const trigger = page.locator('#recipeEditAiToolsButton');
        const menu = page.locator('#recipeEditAiToolsMenu');
        const panel = page.locator('#recipeAiToolHelp');
        const help = key => menu.locator('[data-ai-help="' + key + '"]');
        const action = key => menu.locator('[data-ai-tool="' + key + '"]');
        const impact = page.locator('[data-ai-impact]');
        const focused = el => el.evaluate(node => node === document.activeElement);
        const press = key => page.keyboard.press(key);
        const before = await snapshot();
        // Reading the full save payload would quietly normalize bundle order.
        const order = page.locator('#recipeEditForm [data-field="alternative_order"]').first();
        const originalOrder = await order.inputValue();
        await order.evaluate(node => node.value = '87');
        const requests = [];
        page.on('request', request => {
            if (request.url().startsWith(base + '/api/recipe/')) requests.push(request.url());
        });

        // Both columns must preserve the same group boundaries, even when a label wraps.
        await trigger.click();
        const layout = await menu.boundingBox();
        const orderByGroup = ['infer','recipe','ingredients','description','steps','|','food_assessment','|','report','settings'];
        assert.deepEqual(await menu.locator('[role=menu] > *').evaluateAll(nodes =>
            nodes.map(n => n.dataset.aiTool || n.getAttribute('role') === 'separator' && '|')), orderByGroup);
        assert.deepEqual(await menu.locator('[role=group] > *').evaluateAll(nodes =>
            nodes.map(n => n.dataset.aiHelp || n.classList.contains('recipe-ai-divider') && '|')), orderByGroup);
        assert.equal(await menu.getByRole('menuitem',{name:'Food Rule Assessment',exact:true}).count(),1);
        assert.equal(await action('food_assessment').locator('small').innerText(),'Check ingredients against your rules');
        await help('infer').hover();
        await panel.waitFor();
        assert.equal(await panel.getAttribute('role'), 'tooltip');
        assert.equal(await preview.locator('[data-preview-metric="level"]').getAttribute('data-ai-impact'), 'fill');
        assert.equal(await preview.locator('[data-preview-metric="cook_time"]').getAttribute('data-ai-impact'), null);
        assert.equal(await preview.locator('[data-preview-notes] > summary').getAttribute('data-ai-impact'), 'fill');
        assert.equal(await preview.locator('[data-preview-notes]').getAttribute('open'), null);
        await panel.hover();
        await page.waitForTimeout(350);
        assert(await panel.isVisible());
        await page.mouse.move(1, 1);
        await panel.waitFor({state:'hidden'});
        assert.equal(await impact.count(), 0);
        await press('ArrowRight');
        assert(await focused(help('infer')));
        assert.equal(await help('infer').getAttribute('aria-describedby'), 'recipeAiToolHelp');
        assert.match(await panel.innerText(), /Save Changes/);
        await press('ArrowDown');
        assert(await focused(help('recipe')));
        await press('Space');
        assert.equal(await panel.getAttribute('role'), 'dialog');
        assert.equal(await help('recipe').getAttribute('aria-expanded'), 'true');
        await press('Escape');
        assert(await focused(help('recipe')) && await panel.isHidden());
        await press('ArrowLeft');
        assert(await focused(action('recipe')));
        assert(await impact.count());
        await press('Tab');
        await press('Enter');
        assert(await panel.isVisible());

        for (const [id, effect] of Object.entries({
            infer:'Updates draft', recipe:'Updates draft', ingredients:'Updates draft',
            description:'Review first', steps:'Review first', food_assessment:'Read only', report:'Read only', settings:'Settings only',
        })) {
            await help(id).click();
            assert.equal(await panel.locator('#recipeAiHelpTitle').innerText(),
                await action(id).locator('span:not([aria-hidden])').innerText());
            assert.equal(await panel.locator('.ai-help-impact').innerText(), effect);
            const kinds = await impact.evaluateAll(nodes => [...new Set(nodes.map(n => n.dataset.aiImpact))]);
            if (['settings','report','food_assessment'].includes(id)) {
                assert.deepEqual(kinds, []);
                assert(await panel.locator('.ai-help-targets').isHidden());
            } else {
                assert(await panel.locator('.ai-help-targets').isVisible());
                assert.deepEqual(kinds, id === 'ingredients' ? ['replace', 'protected']
                    : [effect === 'Review first' ? 'review' : 'fill']);
            }
            if (id === 'ingredients') {
                const choices = preview.locator('.recipe-preview-choice-group');
                assert.equal(await choices.locator('[data-ai-impact=replace]').count(), 0);
                assert.equal(await choices.locator('summary[data-ai-impact=protected]').count(), 2);
                assert.equal(await choices.locator('li:not([data-ai-impact=protected])').count(), 0);
                assert.equal(await choices.locator('details[open]').count(), 0);
                assert.equal(await preview.locator('[data-ai-ingredient-scope=replace]').count(), 1);
                assert.match(await panel.innerText(), /8 standard ingredients may change/);
                assert.match(await panel.innerText(), /2 choice groups will be preserved/);
                assert.doesNotMatch(await panel.innerText(), /partially affected/);
            }
            if (id === 'steps') {
                assert(await preview.locator('[data-step-field="temperature"][data-ai-impact]').count());
                assert.equal(await row('step').locator('[data-step-field="time"][data-ai-impact]').count(), 0);
                assert.equal(await preview.locator('.recipe-preview-instructions li[data-ai-impact]').count(), 0);
            }
            assert.equal(await menu.locator('[data-ai-help][aria-expanded=true]').count(), 1);
            assert.deepEqual(await menu.boundingBox(), layout);
        }
        await help('settings').click();
        assert(await panel.isHidden() && await menu.isVisible());
        await action('description').hover();
        assert.equal(await preview.locator('.recipe-preview-description').getAttribute('data-ai-impact'), 'review');
        await help('steps').click();
        await page.mouse.click(2, 550);
        assert(await panel.isHidden() && await focused(help('steps')));
        await press('Escape');
        assert(await menu.isHidden() && await focused(trigger));
        assert.equal(await order.inputValue(), '87');
        await order.evaluate((node, value) => node.value = value, originalOrder);
        assert.equal(await snapshot(), before);
        assert.equal(saves, 0);
        assert.deepEqual(requests, []);

        // A floating explanation must remain reachable even in a short viewport.
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        await page.setViewportSize({width:320, height:568});
        const content = page.locator('#appContent');
        await trigger.click();
        await help('ingredients').click();
        const inspect = panel.getByRole('button', {name:'View highlights'});
        await inspect.click();
        assert(await menu.isHidden() && await impact.count() > 0);
        // The toolbar scrolls with the recipe. Scroll while inspecting the highlights.
        await content.evaluate(node => node.scrollTop = 320);
        await page.waitForFunction(() => document.querySelector('#appContent').scrollTop === 320);
        await panel.getByRole('button', {name:'Back to help'}).click();
        assert(await menu.isVisible());
        assert.equal(await content.evaluate(node => node.scrollTop), 320);
        await panel.getByRole('button', {name:'Close help'}).click();
        assert(await focused(help('ingredients')));
        await press('Escape');

        // A responsive refresh replaces the highlighted elements, so open help on the new layout.
        await page.setViewportSize({width:768, height:390});
        await trigger.click();
        await help('ingredients').click();
        await page.waitForFunction(() => {
            const box = document.querySelector('#recipeAiToolHelp').getBoundingClientRect();
            return box.width > 0 && box.height > 0 && box.left >= 0 && box.right <= innerWidth &&
                box.top >= 0 && box.bottom <= innerHeight;
        });
        await panel.getByRole('button', {name:'Close help'}).click();
        assert(await focused(help('ingredients')));
        await press('Escape');
        assert.equal(await impact.count(), 0);
        assert.equal(saves, 0);
    """)


def test_preview_ai_tools_share_draft_and_restore_on_cancel(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        const heading = preview.locator('.recipe-preview-heading');
        const trigger = heading.locator('#recipeEditAiToolsButton');
        const menu = page.locator('#recipeEditAiToolsMenu');
        const item = key => menu.locator('[data-ai-tool="' + key + '"]');
        const run = async key => { await trigger.click(); await item(key).click(); };
        const idle = async () => {
            await preview.locator('#recipeEditAiToolsButton[aria-busy=false]').waitFor();
            await ready();
        };
        const calls = [];
        let release;
        const pending = new Promise(resolve => release = resolve);
        await page.route(base + '/api/recipe/*', async route => {
            const request = route.request();
            if (request.method() === 'GET') return route.fallback();
            const data = request.postDataJSON();
            const action = new URL(request.url()).pathname.split('/').pop();
            calls.push({action, data});
            if (calls.length === 1) return route.fulfill({json:{ok:false, error:'Unable to infer details.'}});
            if (calls.length === 2) await pending;
            const result = {
                infer_missing_details: {recipe: {level:'hard', description:'Unrelated', recipe_notes:[{heading:'AI',items:['Serve warm.']}]},
                    would_update_fields: data.force_recipe_notes ? ['recipe_notes'] : ['level']},
                regenerate_description: {description:'Proposed description'},
                regenerate_ingredients: {ingredients:[{ingredient:'herbs', quantity:'1', unit:'cup'}]},
            }[action];
            await route.fulfill({json:{ok:true, preview_only:data.preview_only, ...result}});
        });
        await render('Cancel', heading);
        await page.setViewportSize({width:390, height:844});
        const editing = () => preview.evaluate(el => el.classList.contains('is-quick-editing'));
        await trigger.press('ArrowDown');
        assert.equal(await menu.getByRole('menuitem').count(), 8);
        assert.equal(await item('steps').innerText(), 'Auto-Fill Step Details');
        await page.keyboard.press('End');
        assert(await item('settings').evaluate(el => el === document.activeElement));
        await page.keyboard.press('Escape');
        assert(await trigger.evaluate(el => el === document.activeElement));
        await trigger.click();
        await page.mouse.click(2, 550);
        assert(await menu.isHidden());
        await run('settings');
        const overwrite = dialog.getByLabel('Overwrite existing AI-inferred fields');
        await overwrite.check();
        await click('Done', dialog);
        assert(await page.locator('#recipeEditInferOverwriteAiFields').isChecked());
        await run('settings');
        await overwrite.uncheck();
        await click('Done', dialog);
        await run('report');
        const report = page.locator('#recipeEditAiAnalysisPanel');
        await report.locator('[data-ai-report-field=title]').waitFor();
        await page.keyboard.press('Escape');
        assert(await trigger.evaluate(el => el === document.activeElement));
        assert(!await editing());
        assert.equal(await snapshot(), draft);
        for (const key of ['ingredients','recipe']) {
            page.once('dialog', d => d.dismiss());
            await run(key);
        }
        assert.equal(calls.length, 0);
        await run('infer');
        await idle();
        assert.match(await preview.locator('#recipePreviewStatus').innerText(), /Unable to infer details/);
        assert(!await editing());
        assert.equal(await snapshot(), draft);
        await run('infer');
        await preview.locator('#recipeEditAiToolsButton[aria-busy=true]').waitFor();
        assert(await item('recipe').isDisabled());
        release();
        await idle();
        assert(await editing());
        assert.match(await preview.locator('.recipe-preview-metrics').innerText(), /hard/i);
        assert.equal(await preview.locator('.recipe-preview-description').innerText(), 'Earlier editor draft');
        page.once('dialog', d => d.accept());
        await run('recipe');
        await idle();
        assert(calls[2].data.force_recipe_notes && calls[2].data.overwrite_ai_fields);
        assert.equal(await preview.locator('[data-preview-note-field=items]').first().inputValue(), 'Serve warm.');
        page.once('dialog', d => d.accept());
        await run('ingredients');
        await idle();
        assert(calls.every(call => call.data.preview_only === true));
        assert.equal(await preview.locator('.recipe-preview-choice-group').count(), 2);
        assert.match(await row('ingredient').innerText(), /herbs/);
        await render('Cancel', heading);
        assert.equal(await snapshot(), draft);
        await run('description');
        const review = page.locator('[data-recipe-description-review]');
        await review.waitFor();
        await click('Cancel', review);
        assert(!await editing());
        assert.equal(await snapshot(), draft);
        await run('description');
        await render('Replace Description', review);
        assert(await editing());
        assert.equal(await preview.locator('.recipe-preview-description').innerText(), 'Proposed description');
        await render('Cancel', heading);
        assert.equal(await snapshot(), draft);
        await page.setViewportSize({width:1440,height:920});
        assert.equal(await preview.locator('[data-preview-scale="2"]').getAttribute('aria-pressed'), 'true');
        await click('Back to Editor', heading);
        assert(await page.locator('.recipe-edit-header-actions #recipeEditAiToolsButton').isVisible());
        assert.equal(saves, 0);
    """)


def test_preview_ai_report_and_generation_share_explicit_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(9000);
        const heading = preview.locator('.recipe-preview-heading');
        const tools = async key => {
            await click('AI Tools', heading);
            await page.locator('#recipeEditAiToolsMenu [data-ai-tool="' + key + '"]').click();
        };
        const report = page.locator('#recipeEditAiAnalysisPanel');
        const apply = () => render('Apply changes to recipe draft', report);
        await render('Cancel', heading);
        await tools('report');
        await click('Review Title', report);
        assert(await report.getByRole('button', {name:'Edit Recipe title'}).evaluate(el => el === document.activeElement));
        await click('Edit Recipe title', report);
        await report.locator('[name=title]').fill('Corn Bake');
        await apply();
        await report.locator('[data-ai-report-field="ingredients"] summary').click();
        await click('Edit ingredient 1', report);
        await report.locator('input[name=quantity]').fill('7');
        await apply();
        // The saved report can predate a local edit or a replacement row.
        await page.route(base + '/api/recipe/ai-quality-report?*', async route => {
            const response = await route.fetch();
            const data = await response.json();
            data.report.ingredient_analysis[1].name = 'rice';
            data.report.safe_updates = [
                {scope:'ingredient', index:0, field:'quantity', before:'3/4', after:'1'},
                {scope:'ingredient', index:0, field:'unit', before:'cup', after:'tablespoon'},
                {scope:'ingredient', index:1, field:'unit', before:'cup', after:'teaspoon'},
            ];
            return route.fulfill({json:data});
        });
        await report.locator('[data-ai-report-reanalyze]').last().click();
        await report.locator('#recipeEditAiAnalysisActionStatus').filter({hasText:'Report recalculated'}).waitFor();
        await report.locator('[data-ai-report-safe-fixes]').click();
        await report.locator('#recipeEditAiAnalysisActionStatus').filter({hasText:'applied to your draft'}).waitFor();
        await click('Close', report);
        assert.match(await preview.locator('h1').innerText(), /Corn Bake/);
        assert.match(await row('ingredient').innerText(), /^14 tablespoon/);
        assert.match(await row('ingredient', 1).innerText(), /^1 1\/2 cup/);
        await render('Cancel', heading);
        assert.equal(await snapshot(), draft);

        const choice = preview.locator('[data-preview-choice]').first();
        await choice.locator('summary').click();
        const other = choice.locator('[data-preview-swap]').first();
        const selected = await other.getAttribute('value');
        const changed = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
        await other.click();
        await changed;
        await ready();
        const selectedIds = () => preview.locator('.recipe-preview-bundle .recipe-task-row:first-child')
            .evaluateAll(nodes => nodes.map(n => n.dataset.previewOptionId));
        const ids = await selectedIds();
        assert(ids.includes(selected));
        await page.route(base + '/api/recipe/infer_missing_details', route => {
            const data = route.request().postDataJSON();
            assert.equal(data.preview_only, true);
            return route.fulfill({json:{ok:true, preview_only:true, would_update_fields:['level','equipment','instructions'],
                recipe:{level:'hard', equipment:[{equipment:'spatula'}], instructions:[{instruction:'Stir the batter.'}]}}});
        });
        const content = page.locator('#appContent');
        await click('Larger text');
        // Keep the non-sticky toolbar on screen. Clicking by coordinates avoids
        // Playwright scrolling the toolbar into view before the app handles the click.
        await content.evaluate(el => el.scrollTop = 16);
        const top = await content.evaluate(el => el.scrollTop);
        assert.equal(top, 16);
        const button = await heading.locator('#recipeEditAiToolsButton').boundingBox();
        await page.mouse.click(button.x + button.width / 2, button.y + button.height / 2);
        const infer = page.locator('#recipeEditAiToolsMenu [data-ai-tool=infer]');
        await infer.waitFor();
        const item = await infer.boundingBox();
        await page.mouse.click(item.x + item.width / 2, item.y + item.height / 2);
        await row('equipment').filter({hasText:'spatula'}).waitFor();
        await heading.locator('#recipeEditAiToolsButton[aria-busy=false]').waitFor();
        assert.equal(await content.evaluate(el => el.scrollTop), top);
        assert.equal(await preview.locator('[data-preview-size=larger]').getAttribute('aria-pressed'), 'true');
        assert.deepEqual(await selectedIds(), ids);
        assert.match(await row('equipment').innerText(), /spatula/);
        assert.match(await row('step').innerText(), /Stir the batter/);
        assert.equal(saves, 0);
        await click('Save Changes', heading);
        await click('Save Without PDF', page);
        await heading.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert.deepEqual(await selectedIds(), ids);
        assert.equal(await preview.locator('[data-preview-scale="2"]').getAttribute('aria-pressed'), 'true');
    """)
    assert saved["description"] == "Earlier editor draft"
    assert saved["equipment"][0]["equipment"] == "spatula"
    assert saved["instructions"][0]["instruction"] == "Stir the batter."


def test_mobile_preview_options_keep_reading_position_and_draft(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.setViewportSize({width: 390, height: 844});
        const heading = preview.locator('.recipe-preview-heading');
        const toggle = heading.getByRole('button', {name:'Preview Options', exact:true});
        const panel = preview.locator('#recipePreviewOptions');
        const close = panel.getByRole('button', {name:'Collapse preview options'});
        const card = preview.locator('.recipe-preview-card');
        const scrollTop = () => page.locator('#appContent').evaluate(el => el.scrollTop);
        const checkClosed = async () => {
            await panel.waitFor({state:'hidden'});
            assert.equal(await toggle.getAttribute('aria-expanded'), 'false');
            assert(await panel.evaluate(el => el.inert));
        };
        await click('Preview Options', heading);
        assert(await panel.locator('#recipePreviewServings').isHidden());
        assert(await panel.locator('[data-preview-scale]').first().isHidden());
        assert(await preview.getByRole('button',{name:'Larger text'}).isVisible());
        await close.click();
        await checkClosed();
        await render('Cancel', heading);
        await click('Back to Editor', heading);
        await page.waitForURL(u => u.hash === '#recipe-editor');
        await render('Preview Recipe', page);
        await checkClosed();
        assert.equal(await toggle.getAttribute('aria-controls'), 'recipePreviewOptions');
        const header = await heading.boundingBox();
        assert.equal(await scrollTop(), 0);
        const gap = (await card.boundingBox()).y - header.y - header.height;
        assert(gap >= 0 && gap <= 16);

        await page.locator('#appContent').evaluate(el => el.scrollTop = 68);
        const before = await scrollTop();
        assert(before > 0);
        await toggle.press('Enter');
        await close.waitFor();
        assert(await close.evaluate(el => document.activeElement === el));
        assert.equal(await toggle.getAttribute('aria-expanded'), 'true');
        assert.equal(await scrollTop(), before);
        await page.keyboard.press('Escape');
        await checkClosed();
        assert(await toggle.evaluate(el => document.activeElement === el));
        assert.equal(await scrollTop(), before);
        // Rapid reversals should settle closed, with no leftover overlay.
        await toggle.evaluate(el => { el.click(); el.click(); el.click(); });
        await close.waitFor();
        await page.mouse.click(3, 450);
        await checkClosed();
        assert.equal(await scrollTop(), before);

        await page.emulateMedia({reducedMotion: 'reduce'});
        await page.setViewportSize({width:320, height:568});
        const position = await scrollTop();
        await toggle.click();
        assert(await panel.evaluate(el => {
            const box = el.getBoundingClientRect();
            const nav = document.querySelector('.app-mobile-bottom-nav');
            return box.bottom <= nav.getBoundingClientRect().top && el.scrollWidth <= el.clientWidth &&
                el.clientHeight > 0 && !el.getAnimations().length;
        }));
        assert.equal(await scrollTop(), position);
        await close.click();
        await checkClosed();
        await click('Larger text');
        assert.equal(await preview.getByRole('button', {name:'Larger text'}).getAttribute('aria-pressed'), 'true');
        await toggle.click();
        for (const label of ['Recipe image', 'Nutrition', 'Print Bundle Info', 'Print Notes', 'Favorites & Rating']) {
            const input = panel.getByLabel(label, {exact:true});
            const initial = await input.isChecked();
            await input.click();
            assert.equal(await input.isChecked(), !initial);
        }
        await close.click();
        await render('2x');
        assert.equal(await preview.locator('#recipePreviewServings').inputValue(), '24');
        await render('Increase servings');
        assert.equal(await preview.locator('#recipePreviewServings').inputValue(), '25');
        await page.setViewportSize({width: 1920, height: 1080});
        // Desktop also uses Display for visibility and print options. Serving
        // controls stay in the summary independently of the options popover.
        await toggle.waitFor();
        await checkClosed();
        assert(await preview.locator('.recipe-preview-summary #recipePreviewServings').isVisible());
        assert.equal(await preview.locator('#recipePreviewServings').inputValue(), '25');
        await toggle.click();
        assert(await panel.isVisible());
        assert(await panel.getByLabel('Print Notes').isChecked());
        await close.click();
        await page.setViewportSize({width: 390, height: 844});
        await checkClosed();
        await click('Back to Editor', heading);
        await page.waitForURL(u => u.hash === '#recipe-editor');
        assert.deepEqual(await snapshot(), draft);
        assert.equal(saves, 0);
    """)


def test_step_picker_equipment_photos_and_master_links(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(8000);
        await page.route('**/static/test-broken.png', route => route.fulfill({contentType:'image/png',body:'invalid'}));
        const open = () => click('Edit step equipment',row('step',1));
        const bowl = dialog.locator('.step-choice').filter({hasText:'mixing bowl'});
        const photo = bowl.locator('.step-thumbnail');
        const selected = () => dialog.locator('input:checked').evaluateAll(xs => xs.map(x => x.value));
        await open();
        await dialog.locator('.step-thumbnail:enabled').nth(2).waitFor();
        assert.deepEqual(await dialog.locator('.step-thumbnail img').evaluateAll(xs => xs.map(x => x.dataset.fullSrc)),
            ['/static/test-bowl.png','/static/test-local.png','/static/test-whisk.png']);
        assert.deepEqual(await selected(),['mixing bowl','whisk']);
        await photo.click();
        await dialog.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        assert(await photo.evaluate(el => el === document.activeElement));
        const [tab] = await Promise.all([page.waitForEvent('popup'),bowl.locator('.step-master').click()]);
        const record = tab.locator('[data-equipment-master-row]');
        await record.waitFor();
        assert.equal(await record.getAttribute('data-master-record-id'),new URL(tab.url()).searchParams.get('edit_equipment_id'));
        assert.equal(await record.locator('[data-equipment-row-name]').inputValue(),'mixing bowl');
        await tab.close();
        assert.deepEqual(await selected(),['mixing bowl','whisk']);
        await bowl.locator('label').click();
        assert.deepEqual(await selected(),['whisk']);
        await click('Cancel',dialog);
        assert.equal(await snapshot(),draft);

        await click('Edit equipment image',row('equipment'));
        await dialog.locator('select[name=mode]').selectOption('upload');
        await dialog.locator('input[type=file]').setInputFiles({name:'bowl.png',mimeType:'image/png',buffer:png});
        await dialog.locator('[data-replacement] img').waitFor();
        await render('Done',dialog);
        await open();
        await bowl.locator('.step-thumbnail:enabled').waitFor();
        assert.match(await photo.locator('img').getAttribute('src'), /^blob:/);
        assert.deepEqual(await selected(),['mixing bowl','whisk']);
        await click('Close',dialog);
        assert.equal(saves,0);
    """, equipment=[
        {"equipment": "mixing bowl"}, {"equipment": "oven", "equipment_image_url": "/static/test-local.png"},
        {"equipment": "whisk", "equipment_image_url": "/static/test-broken.png"},
    ], master_equipment=[
        {"equipment": "mixing bowl", "equipment_image_url": "/static/test-bowl.png"},
        {"equipment": "oven", "equipment_image_url": "/static/test-oven.png"},
        {"equipment": "whisk", "equipment_image_url": "/static/test-whisk.png"},
    ], instructions=[{"instruction": "Preheat.", "equipment_used": ["oven"]},
                     {"instruction": "Mix.", "equipment_used": ["mixing bowl", "whisk"]}])


def test_step_picker_ingredient_filter_and_pending_add(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(8000);
        const step = page.locator('dialog.step-picker[open]');
        const open = () => click('Edit step ingredients',row('step',1));
        const search = step.getByRole('searchbox');
        const check = name => step.getByRole('checkbox',{name,exact:true});
        const corn = step.locator('.step-choice').filter({hasText:'yellow cornmeal'});
        await page.setViewportSize({width:390,height:844});
        await open();
        assert.equal(await step.locator('.step-thumbnail:disabled[aria-label="No image for sugar"]').count(),1);
        assert.equal(await step.locator('.step-choice').filter({hasText:'sugar'}).locator('.step-master').count(),0);
        await corn.locator('.step-thumbnail:enabled').click();
        await step.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        const [tab] = await Promise.all([page.waitForEvent('popup'),corn.locator('.step-master').click()]);
        const record = tab.locator('[data-ingredient-master-row]');
        await record.waitFor();
        assert.equal(await record.getAttribute('data-master-record-id'),new URL(tab.url()).searchParams.get('edit_ingredient_id'));
        assert.equal(await record.locator('[data-ingredient-row-name]').inputValue(),'yellow cornmeal');
        await tab.close();
        assert(!await check('yellow cornmeal').isChecked());
        const before = await search.boundingBox();
        await search.fill('CORN');
        await click('Select All',step);
        assert(await check('yellow cornmeal').isChecked());
        await search.fill('no such match');
        assert.match(await step.innerText(),/match your search/);
        assert.deepEqual(await search.boundingBox(),before);
        await click('Clear search',step);
        assert(await check('egg').isChecked());
        await search.fill('corn');
        await click('Clear All',step);
        await click('Clear search',step);
        assert(!await check('yellow cornmeal').isChecked());
        assert(await check('egg').isChecked());
        const add = async () => {
            await click('Add Ingredient',step);
            const nested = page.locator('dialog.quick-ingredient[open]');
            await nested.locator('[name=ingredient]').fill('papri');
            await nested.getByRole('option',{name:/paprika/i}).click();
            await click('Done',nested);
            assert(await check('paprika').isChecked());
            const added = step.locator('.step-choice').filter({hasText:'paprika'});
            await added.locator('.step-thumbnail:enabled').waitFor();
            assert(await added.locator('.step-master').isVisible());
        };
        await add();
        await click('Cancel',step);
        assert.equal(await snapshot(),draft);
        await open();
        assert.equal(await check('paprika').count(),0);
        await add();
        await render('Done',step);
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
    """, master_ingredients=[
        {"ingredient": "yellow cornmeal", "ingredient_image_url": "/static/test-cornmeal.png"},
        {"ingredient": "paprika", "ingredient_image_url": "/static/test-paprika.png"},
    ], instructions=[{"instruction": "Preheat."}, {"instruction": "Mix.", "ingredients_used": ["egg"]}])
    assert saved["instructions"][1]["ingredients_used"] == ["egg", "paprika"]
    assert len(saved["ingredients"]) == 11
    assert len(ingredient_requirement(saved["ingredients"][7], 7)["options"]) == 2


def test_standard_preview_history_round_trip(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(5000);
        await page.route(/\/api\/recipe(?:_favorite|_preview\/(?:rating|shopping-list(?:\/history)?))$/,r=>r.continue());
        const heading = preview.locator('.recipe-preview-heading');
        const undo = page.locator('[data-history-step=undo]');
        const redo = page.locator('[data-history-step=redo]');
        const idle = () => page.waitForFunction(()=> !integratedRecipePreview.historyBusy && !recipeEditHistory.busy &&
            !integratedRecipePreview.page.querySelector('.recipe-preview-card[aria-busy=true]'));
        const act = async selector => { await selector.click(); await idle(); };
        await render('Cancel',heading);
        await idle();
        const check = preview.locator('.recipe-task-check').first();
        const favorite = preview.locator('[data-preview-action=favorite]');
        const rating = preview.locator('[data-preview-rating="4"]');
        const shopping = preview.locator('[data-preview-action=shopping]');
        const status = preview.locator('#recipePreviewStatus');

        const value = () => preview.locator('#recipePreviewServings').inputValue();
        assert.equal(await value(),'24');
        await act(check);
        await act(favorite);
        await act(rating);
        assert.equal(await rating.getAttribute('aria-checked'),'true');
        await act(shopping);
        assert.match(await status.innerText(),/12 items/);
        // Adding to a list must leave rating at the top of the recipe history.
        assert.match(await undo.getAttribute('title'),/Rate 4/i);
        await page.route(base + '/api/edit-history?area=shopping', route => route.continue());
        await page.route(base + '/api/edit-history?area=shopping', route =>
            route.fulfill({status:503,json:{ok:false,error:'Please retry.'}}), {times:1});
        await page.locator('.eh-notice button').click();
        await page.locator('.eh-notice').filter({hasText:'Please retry'}).waitFor();
        await page.locator('.eh-notice button').click();
        await status.filter({hasText:/\b0 items/}).waitFor();
        await page.locator('.eh-notice button').click();
        await status.filter({hasText:/12 items/}).waitFor();
        assert.match(await undo.getAttribute('title'),/Rate 4/i);
        assert(await redo.isDisabled());
        await act(undo);
        assert.equal(await rating.getAttribute('aria-checked'),'false');
        await act(undo);
        assert.equal(await favorite.getAttribute('aria-pressed'),'false');
        await act(undo);
        assert(!await check.isChecked());
        await act(undo);
        assert.equal(await value(),'12');
        assert.equal(await snapshot(),draft);
        await act(undo);
        assert(await undo.isDisabled());
        assert.equal(await page.locator('#recipeEditDescription').inputValue(),'Original');
        for (let i = 0; i < 5; i++) await act(redo);
        assert(await redo.isDisabled());
        assert.equal(await value(),'24');
        assert(await check.isChecked());
        assert.equal(await favorite.getAttribute('aria-pressed'),'true');
        assert.equal(await rating.getAttribute('aria-checked'),'true');
        assert.equal(await page.locator('#recipeEditDescription').inputValue(),'Earlier editor draft');
        assert.equal(saves,0);

        await click('Back to Editor',heading);
        const editor = page.locator('.recipe-edit-header');
        assert.equal(await page.locator('[data-history-step=undo]').getAttribute('title'),'Undo Edit Description');
        await click('Undo',editor);
        assert.equal(await page.locator('#recipeEditForm').getAttribute('data-recipe-edit-dirty'),'false');
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        assert.equal(await favorite.getAttribute('aria-pressed'),'true');
        assert.equal(await rating.getAttribute('aria-checked'),'true');
        assert(await undo.isDisabled() && await redo.isDisabled());
        assert(await check.isChecked());
    """)


def test_standard_preview_history_checklists_and_choices(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(5000);
        await page.route(/\/api\/recipe(?:_favorite|_preview\/(?:rating|shopping-list(?:\/history)?))$/,r=>r.continue());
        const heading = preview.locator('.recipe-preview-heading');
        const undo = page.locator('[data-history-step=undo]');
        const redo = page.locator('[data-history-step=redo]');
        const idle = () => page.waitForFunction(()=> !integratedRecipePreview.historyBusy && !recipeEditHistory.busy &&
            !integratedRecipePreview.page.querySelector('.recipe-preview-card[aria-busy=true]'));
        const act = async selector => { await selector.click(); await idle(); };
        await render('Cancel',heading);
        await idle();

        const group = preview.locator('.recipe-preview-choice-group').last();
        assert.equal(await group.locator('[data-preview-choice-check]').count(),0);
        const children = group.locator('.recipe-task-check');
        const checked = () => children.evaluateAll(nodes=>nodes.map(el=>el.checked));
        await group.locator('summary').click();
        await act(children.first());
        assert.deepEqual(await checked(),[true,false,false]);
        await act(children.nth(1));
        assert.deepEqual(await checked(),[true,true,false]);
        await page.keyboard.press('Control+z');
        assert.deepEqual(await checked(),[true,false,false]);
        await page.keyboard.press('Control+Shift+z');
        assert.deepEqual(await checked(),[true,true,false]);
        await act(undo);
        const tool = preview.locator('.recipe-task-check[data-task-key^="equipment|"]').first();
        await act(tool);
        assert(await redo.isDisabled());
        await act(undo);
        assert(!await tool.isChecked());
        const choice = group.locator('details[data-preview-choice]');
        const option = () => group.locator(':scope > ul > li').first().getAttribute('data-preview-option-id');
        const first = await option();
        if (!await choice.evaluate(el => el.open)) await choice.locator('summary').click();
        await act(choice.locator('[data-preview-swap]').first());
        const other = await option();
        assert.notEqual(first,other);
        assert.equal(await undo.getAttribute('title'),'Undo Swap ingredient');
        await act(undo);
        assert.equal(await option(),first);
        assert.deepEqual(await checked(),[true,false,false]);
        await act(redo);
        assert.equal(await option(),other);
        await render('Quick Edit',heading);
        assert(await undo.isDisabled());
        await render('Cancel',heading);
        await act(undo);
        assert.equal(await option(),first);
        assert.equal(saves,0);
    """)


def test_recipe_history_manual_and_ai_draft_round_trip(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        const heading = preview.locator('.recipe-preview-heading');
        const undo = page.locator('[data-history-step=undo]');
        const redo = page.locator('[data-history-step=redo]');
        const snapshots = [draft];
        assert(await undo.isDisabled() && await redo.isDisabled());
        await click('Edit Description');
        const description = preview.locator('.quick-inline');
        await description.fill('A new description');
        await description.press('Control+Enter');
        assert.equal(await undo.getAttribute('title'),'Undo Edit Description');
        snapshots.push(await snapshot());

        await click('Edit ingredient',row('ingredient'));
        await dialog.locator('[name=quantity]').fill('2');
        await render('Done',dialog);
        snapshots.push(await snapshot());

        await click('Add equipment');
        await dialog.locator('[name=value]').fill('baking dish');
        await render('Done',dialog);
        snapshots.push(await snapshot());

        let calls = 0;
        await page.route('**/api/recipe/analyze_steps',route => {
            calls++;
            return route.fulfill({json:{ok:true,status:'complete',steps:[]}});
        });
        await click('AI Tools',page);
        await page.locator('[data-ai-tool=steps]').click();
        const review = page.locator('dialog.step-analysis[open]');
        await click('Analyze',review);
        await review.locator('.analysis-card').first().waitFor();
        await click('Apply Selected Changes',review);
        await review.waitFor({state:'hidden'});
        await ready();
        assert.match(await undo.getAttribute('title'),/Auto-Fill Step Details/);
        snapshots.push(await snapshot());
        page.once('dialog',d=>d.accept());
        await render('Delete ingredient',row('ingredient',2));
        snapshots.push(await snapshot());

        assert.equal(new Set(snapshots).size,6);
        for (let i=4;i>=0;--i) {
            await render('Undo',heading);
            assert.equal(await snapshot(),snapshots[i]);
        }
        assert(await undo.isDisabled());
        for (let i=1;i<=5;++i) {
            await render('Redo',heading);
            assert.equal(await snapshot(),snapshots[i]);
        }
        assert(await redo.isDisabled());
        assert.equal(calls,1);
        assert.equal(saves,0);
        const shortcut = async key => {
            const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
            await page.keyboard.press(key);
            await response;
            await ready();
        };
        await shortcut('Control+z');
        assert.equal(await snapshot(),snapshots[4]);
        await shortcut('Control+y');
        assert.equal(await snapshot(),snapshots[5]);
        await shortcut('Meta+z');
        assert.equal(await snapshot(),snapshots[4]);
        await shortcut('Meta+Shift+z');
        assert.equal(await snapshot(),snapshots[5]);
        await render('Undo',heading);
        await click('Edit Description');
        await description.fill('Another draft');
        await description.press('Control+z');
        assert.equal(await snapshot(),snapshots[4]);
        await description.press('Escape');
        assert(await redo.isEnabled());
        await click('Edit Recipe title');
        const title = preview.locator('.quick-inline');
        await title.fill('New title');
        await title.press('Enter');
        assert(await redo.isDisabled());
        await render('Cancel',heading);
        assert.equal(await snapshot(),draft);
        assert.equal(await page.locator('[data-history-step]').count(),2);
        await click('Back to Editor',heading);
        const editor = page.locator('.recipe-edit-header');
        await click('Undo',editor);
        const form = page.locator('#recipeEditForm');
        assert.equal(await form.getAttribute('data-recipe-edit-dirty'),'false');
        assert.equal(await page.locator('#recipeEditDescription').inputValue(),'Original');
        await click('Redo',editor);
        assert.equal(await snapshot(),draft);
        assert.equal(calls,1);
        assert.equal(saves,0);
    """, instructions=[
        {"instruction": "Preheat oven to 350°F. Grease a baking dish. Mix cornmeal, flour, sugar, baking powder and salt."},
        {"instruction": "Whisk eggs and sour cream."},
        {"instruction": "Bake for 36–40 minutes."},
    ])


def test_recipe_history_mobile_recovery_and_cancelled_save(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.setViewportSize({width:390,height:844});
        const heading = preview.locator('.recipe-preview-heading');
        const toast = page.locator('#recipeQuantityUpdateOverlay.is-history.visible');
        const content = page.locator('#appContent');
        const undo = page.locator('[data-history-step=undo]');
        const redo = page.locator('[data-history-step=redo]');
        await click('Add equipment');
        await dialog.locator('[name=value]').fill('baking dish');
        await render('Done',dialog);
        const edited = await snapshot();
        await content.evaluate(el => el.scrollTop = 400);
        const before = await content.evaluate(el => el.scrollTop);
        await render('Undo',toast);
        assert.equal(await snapshot(),draft);
        assert.equal(await content.evaluate(el => el.scrollTop),before);
        await render('Redo',toast);
        assert.equal(await snapshot(),edited);
        await click('Save Changes',heading);
        await page.getByRole('button',{name:'Save Without PDF'}).waitFor();
        await page.keyboard.press('Escape');
        await page.waitForFunction(() => !document.querySelector('#recipePreviewPage').inert);
        assert(await undo.isEnabled());
        assert.equal(saves,0);
        // A failed projection must leave the original draft and allow a retry.
        await page.route(base + '/api/recipe_preview',route =>
            route.fulfill({json:{ok:false,error:'Temporary failure'}}),{times:1});
        await click('Undo',heading);
        await toast.filter({hasText:'Added baking dish'}).waitFor({state:'hidden'});
        await page.locator('#recipeQuantityUpdateOverlay').filter({hasText:'Could not restore'}).waitFor();
        assert.equal(await snapshot(),edited);
        assert(await undo.isEnabled() && await redo.isDisabled());
        await render('Undo',heading);
        assert.equal(await snapshot(),draft);
        assert.equal(saves,0);
    """)


def test_recipe_history_choices_images_and_save(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        const heading = preview.locator('.recipe-preview-heading');
        const banner = preview.locator('.quick-banner');
        await click('Edit ingredient',row('ingredient',7));
        await dialog.locator('.bundle-summary').first().click();
        await dialog.locator('[data-choice-field=ingredient]').first().fill('alternate butter');
        await render('Done',dialog);
        const edited = await snapshot();
        await render('Undo',heading);
        assert.equal(await snapshot(),draft);
        await render('Redo',heading);
        assert.equal(await snapshot(),edited);
        await click('Edit equipment image',row('equipment'));
        await dialog.locator('[name=mode]').selectOption('generate');
        await generatePreview(dialog);
        await render('Done',dialog);
        assert.match(await banner.innerText(),/1 pending image/);
        await render('Move equipment down',row('equipment'));
        const pending = () => preview.locator('[data-quick-kind=equipment] .has-change')
            .evaluateAll(els=>els.map(el=>el.closest('[data-quick-index]').dataset.quickIndex));
        assert.deepEqual(await pending(),['1']);
        await render('Undo',heading);
        assert.deepEqual(await pending(),['0']);
        await render('Undo',heading);
        assert.deepEqual(await pending(),[]);
        await render('Redo',heading);
        assert.deepEqual(await pending(),['0']);
        await render('Undo',heading);
        assert.equal(await snapshot(),edited);
        await click('Save Changes',heading);
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        await render('Quick Edit',heading);
        assert.equal(await page.locator('[data-history-step]:disabled').count(),2);
        await render('Cancel',heading);
        await click('Back to Editor',heading);
        assert.equal(await page.locator('.recipe-edit-header [data-recipe-history]').count(),0);
        assert.equal(await page.locator('[data-history-step]').count(),2);
    """)


def test_ai_step_analysis_review_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(9000);
        const heading = preview.locator('.recipe-preview-heading');
        const analysis = page.locator('dialog.step-analysis[open]');
        const run = async () => {
            await click('AI Tools',page);
            await page.locator('[data-ai-tool=steps]').click();
            await analysis.waitFor();
        };
        const analyze = async () => {
            await click('Analyze',analysis);
            await analysis.locator('.analysis-card').first().waitFor();
        };
        const calls = [];
        await page.route('**/api/recipe/analyze_steps',async route => {
            const data = route.request().postDataJSON();
            calls.push(data);
            await route.fulfill({json:{ok:true,status:'complete',steps:[
                {step:2,section:'Mixing Wet Ingredients'},
                {step:3,ingredient:[{item:1,evidence:'dry ingredients'}]}],
                hints:{equipment:[{name:'baking dish',master:'baking dish'}]}}});
        });
        await render('Cancel',heading);
        assert.equal(calls.length,0);
        await run();
        assert(await analysis.locator('[value=fill]').isChecked());
        await analyze();
        assert.deepEqual(calls[0].targets,[1,2,3]);
        assert.equal(calls[0].description,'Earlier editor draft');
        assert.equal(calls[0].ingredient.length,10);
        assert.equal(calls[0].ingredient[9].selected.length,1);
        assert.match(await analysis.locator('.analysis-summary').innerText(),/2 missing items/);
        const card = n => analysis.locator('.analysis-card').nth(n-1);
        const check = (n,name) => card(n).getByRole('checkbox',{name,exact:true});
        assert(await check(1,'Ingredient · yellow cornmeal').isChecked());
        assert(await check(2,'Ingredient · canned cream-style corn').isChecked());
        assert(await check(2,'Ingredient · corn').isChecked());
        assert(!await check(2,'Section · Mixing Wet Ingredients').isChecked());
        assert(!await check(3,'Temperature · 350°F').isChecked());
        assert(await check(3,'Time · 36–40 min').isChecked());
        await click('Collapse All',analysis);
        assert.equal(await analysis.locator('details[open]').count(),0);
        await click('Expand All',analysis);
        await click('Clear All',analysis);
        assert(await analysis.locator('button[type=submit]').isDisabled());
        await click('Select All',analysis);
        assert(await check(2,'Section · Mixing Wet Ingredients').isChecked());
        await click('Clear All',analysis);
        await click('Accept all clear matches',analysis);
        assert(!await check(3,'Temperature · 350°F').isChecked());
        await click('Cancel',analysis);
        assert.equal(await snapshot(),draft);
        assert(!await preview.evaluate(el=>el.classList.contains('is-quick-editing')));
        await run();
        await analyze();
        await check(2,'Section · Mixing Wet Ingredients').check();
        await check(2,'Ingredient · egg').uncheck();
        assert(await check(1,'Equipment · baking dish').isDisabled());
        assert.equal(await card(1).getByRole('combobox').count(),0);
        await click('Add new equipment',card(1));
        const nested = page.locator('dialog.quick-equipment[open]');
        assert.equal(await nested.locator('[name=value]').inputValue(),'baking dish');
        await click('Done',nested);
        assert(await check(1,'Equipment · baking dish').isChecked());
        assert(!await check(3,'Equipment · baking dish').isChecked());
        assert(await check(3,'Equipment · baking dish').isDisabled());
        await click('Use staged equipment',card(3));
        await click('Ignore suggestion',card(3).locator('.analysis-change').filter({hasText:'toothpick'}));
        assert.match(await analysis.locator('.analysis-summary').innerText(),/1 new equipment item/);
        await click('Apply Selected Changes',analysis);
        await analysis.waitFor({state:'hidden'});
        await ready();
        assert(await preview.evaluate(el=>el.classList.contains('is-quick-editing')));
        assert.match(await row('step',0).innerText(),/350°F/);
        assert.match(await row('step',1).innerText(),/Mixing Wet Ingredients/);
        assert.match(await row('equipment',3).innerText(),/baking dish/);
        assert(!JSON.parse(await snapshot()).payload.recipe.instructions[1].ingredients_used.includes('egg'));
        assert.equal(saves,0);
        await render('Cancel',heading);
        assert.equal(await snapshot(),draft);
        await render('Quick Edit',heading);
        await run();
        await analyze();
        await check(3,'Temperature · 350°F').check();
        await click('Match existing equipment',card(1));
        await analysis.getByRole('option',{name:/oven/}).click();
        assert(await check(1,'Equipment · baking dish').isDisabled());
        assert.match(await card(1).innerText(),/Already assigned/);
        await click('Apply Selected Changes',analysis);
        await analysis.waitFor({state:'hidden'});
        await ready();
        const applied = await snapshot();
        await run();
        await analyze();
        assert.equal(await check(1,'Ingredient · yellow cornmeal').count(),0);
        await click('Cancel',analysis);
        assert.equal(await snapshot(),applied);
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        await page.reload();
await ready();
await click('Back to Editor');
await page.locator('[data-recipe-edit-tab=ingredients]').click();
await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor();
        const steps = JSON.parse(await snapshot()).payload.recipe.instructions;
        assert.equal(steps[2].temperature,'350°F');
        assert.equal(steps[2].time,'36–40 min');
    """, equipment=[{"equipment":name} for name in ["mixing bowl","oven","whisk"]],
        instructions=[
            {"instruction": "Preheat oven to 350°F. Grease a baking dish with butter. Combine the cornmeal, "
                            "flour, sugar, baking powder and salt in a mixing bowl and whisk.",
             "instruction_id": "prep", "equipment_used": ["mixing bowl", "oven", "whisk"]},
            {"instruction": "Whisk eggs, sour cream, melted butter, cream-style corn and fresh or frozen corn."},
            {"instruction": "Mix dry ingredients with wet ingredients. Bake for 36–40 minutes. Test with a toothpick."},
        ])
    first, second, last = saved["instructions"]
    assert first["instruction_id"] == "prep"
    assert first["section"] == "Preparation"
    assert first["equipment_used"].count("oven") == 1
    assert last["temperature"] == "350°F" and last["time"] == "36–40 min"
    assert len(second["ingredients_used"]) == 5
    assert len(saved["ingredients"]) == 10
    assert len(ingredient_requirement(saved["ingredients"][9], 9)["options"]) == 2


def test_ai_review_explicit_resolutions_and_staged_reuse(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        await page.setViewportSize({width:375,height:720});
        let calls = 0;
        await page.route('**/api/recipe/analyze_steps', async route => {
            calls++;
            await route.fulfill({json:{ok:true,status:'complete',steps:[]}});
        });
        const review = page.locator('dialog.step-analysis[open]');
        const open = async () => {
            await click('AI Tools',page);
            await page.locator('[data-ai-tool=steps]').click();
            await click('Analyze',review);
            await click('Clear All',review);
        };
        const suggestion = (step,name) => review.locator('.analysis-card').nth(step-1)
            .locator('.analysis-change').filter({has:page.getByRole('checkbox',{name,exact:true})});
        const dish = suggestion(1,'Equipment · baking dish');
        const shared = suggestion(2,'Equipment · baking dish');
        const bowl = suggestion(1,'Equipment · bowl');
        const honey = suggestion(1,'Ingredient · honey');
        const milk = suggestion(1,'Ingredient · milk');
        const equipment = page.locator('dialog.quick-equipment[open]');
        const ingredient = page.locator('dialog.quick-ingredient[open]');
        const footer = review.locator('footer');
        const apply = footer.locator('[type=submit]');
        await open();
        await click('Add new ingredient',honey);
        await click('Done',ingredient);
        await click('Cancel',review);
        assert.equal(await snapshot(),draft);

        await open();
        assert(await apply.isDisabled());
        assert.equal(await bowl.locator('[data-mode=add]').count(),0);
        await click('Match existing equipment',bowl);
        const search = bowl.getByRole('combobox');
        assert.equal(await search.inputValue(),'');
        assert.match(await review.getByRole('option').first().innerText(),/mixing bowl/);
        await search.fill('unlisted');
        assert.equal(await review.getByRole('option').count(),0);
        await search.press('Escape');
        assert(await review.isVisible());
        assert(await apply.isDisabled());
        await search.fill('small');
        await search.press('Enter');
        assert.match(await bowl.innerText(),/Will link small mixing bowl to Step 1/);
        assert.match(await footer.innerText(),/1 selected/);
        await click('Match existing ingredient',milk);
        await review.getByRole('option',{name:/sugar/}).click();
        assert.match(await milk.innerText(),/No new ingredient will be added/);
        await click('Add new ingredient',milk);
        await click('Cancel',ingredient);
        assert.equal(await milk.getByRole('combobox').inputValue(),'sugar');
        await click('Add new ingredient',honey);
        await ingredient.locator('[name=quantity]').fill('1');
        await click('Done',ingredient);
        await click('Edit staged ingredient',honey);
        assert.equal(await ingredient.locator('[name=quantity]').inputValue(),'1');
        await ingredient.locator('[name=ingredient]').fill('clover honey');
        await click('Done',ingredient);
        assert.match(await honey.innerText(),/Will add clover honey/);
        await click('Ignore suggestion',honey);
        await click('Select All',review);
        assert.match(await honey.innerText(),/Ignored/);
        assert(!await honey.getByRole('checkbox').isChecked());
        assert(await dish.getByRole('checkbox').isDisabled());
        await click('Undo ignore',honey);
        assert(await honey.getByRole('checkbox').isDisabled());
        await click('Clear All',review);
        await bowl.getByRole('checkbox').check();
        await milk.getByRole('checkbox').check();
        await click('Match existing ingredient',honey);
        await review.getByRole('option',{name:/sugar/}).click();
        assert.match(await honey.innerText(),/Duplicate link/);
        assert(await honey.getByRole('checkbox').isDisabled());
        assert.match(await footer.innerText(),/2 selected/);
        await click('Ignore suggestion',honey);
        await click('Undo ignore',honey);

        await click('Add new equipment',dish);
        const field = equipment.getByRole('combobox');
        await field.fill('oven');
        await click('Done',equipment);
        assert.match(await equipment.locator('[role=alert]').innerText(),/Already in this recipe/);
        await field.fill('baking');
        await equipment.getByRole('option',{name:/baking dish/i}).click();
        await click('Done',equipment);
        assert(await dish.locator('.step-master').isVisible());
        await click('Edit staged equipment',dish);
        assert(await equipment.getByRole('button',{name:'Open master equipment'}).isEnabled());
        await click('Done',equipment);
        assert(await shared.getByRole('checkbox').isDisabled());
        await click('Match existing equipment',shared);
        await review.getByRole('option',{name:/Staged/}).click();
        assert.match(await footer.innerText(),/4 selected · 1 new item/);
        await dish.getByRole('checkbox').uncheck();
        assert.match(await footer.innerText(),/3 selected · 1 new item · 1 unresolved/);
        assert.equal(await snapshot(),draft);
        assert.equal(calls,2);
        await apply.click();
        await review.waitFor({state:'hidden'});
        await ready();
        const edited = JSON.parse(await snapshot()).payload.recipe;
        assert.equal(edited.ingredients.length,10);
        assert.equal(edited.equipment.length,4);
        assert.deepEqual(edited.instructions[0].equipment_used,['small mixing bowl']);
        assert.deepEqual(edited.instructions[0].ingredients_used,['sugar']);
        assert.equal(edited.instructions[1].equipment_used[0].toLowerCase(),'baking dish');
        assert.equal(edited.description,'Earlier editor draft');
        assert.equal(saves,0);
        await render('Cancel',preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(),draft);
    """, equipment=[{"equipment":name} for name in ["oven","large mixing bowl","small mixing bowl"]],
        master_equipment=[{"equipment":"baking dish"}],
        instructions=[{"instruction":"Stir honey and milk in a bowl. Grease a baking dish."},
                      {"instruction":"Use a baking dish."}])


def test_ai_step_analysis_single_step_and_editor(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        const modal = page.locator('dialog.step-dialog[open]');
        const analysis = page.locator('dialog.step-analysis[open]');
        const calls = [];
        await page.route('**/api/recipe/analyze_steps', async route => {
            calls.push(route.request().postDataJSON());
            await route.fulfill({json:{ok:true,status:'unavailable',steps:[]}});
        });
        await page.setViewportSize({width:390,height:844});
        await click('Edit step',row('step',1));
        await modal.locator('textarea').fill('Bake at 180°C for 10 minutes. Cool for 5 minutes. Add honey.');
        await click('Analyze This Step',modal);
        await click('Analyze',analysis);
        await analysis.locator('.analysis-card').waitFor();
        assert.deepEqual(calls[0].targets,[2]);
        assert.match(calls[0].steps[1].text,/180°C/);
        assert.match(await analysis.innerText(),/local detections only/);
        await analysis.getByRole('combobox',{name:'Choose time'}).selectOption('10 min');
        await click('Add new ingredient',analysis);
        await click('Done',page.locator('dialog.quick-ingredient[open]'));
        await click('Apply Selected Changes',analysis);
        assert.equal(await modal.locator('[name=time]').inputValue(),'10');
        assert.equal(await modal.locator('[name=temperature]').inputValue(),'180');
        assert(await modal.getByRole('checkbox',{name:'honey'}).isChecked());
        await click('Cancel',modal);
        assert.equal(await snapshot(),draft);

        await render('Cancel',preview.locator('.recipe-preview-heading'));
        await click('Back to Editor');
        await page.locator('[data-recipe-edit-tab=instructions]').click();
        await page.locator('#recipeEditInstructions [aria-label="Step actions"]').nth(1).click();
        await page.locator('[data-analyze-step]:visible').click();
        assert.equal(await analysis.locator('select[name=step]').inputValue(),'2');
        await click('Cancel',analysis);
        assert.equal(calls.length,1);
        const run = async () => {
            await page.locator('#recipeEditAiToolsButton').click();
            await page.locator('[data-ai-tool=steps]').click();
        };
        await run();
        await analysis.locator('[value=review]').check();
        await click('Analyze',analysis);
        const replacement = analysis.getByRole('checkbox',{name:'Temperature · 350°F'});
        assert(!await replacement.isChecked());
        assert(await analysis.getByRole('checkbox',{name:'Temperature · medium-high heat'}).isChecked());
        await click('Select All',analysis);
        assert(!await replacement.isChecked());
        await analysis.getByRole('checkbox',{name:'Time · 30 sec'}).uncheck();
        await replacement.check();
        await click('Apply Selected Changes',analysis);
        await analysis.waitFor({state:'hidden'});
        assert.equal(JSON.parse(await snapshot()).payload.recipe.instructions[0].temperature,'350°F');
        await run();
        await analysis.locator('[value=single]').check();
        await analysis.locator('select[name=step]').selectOption('2');
        await analysis.locator('input[name=fields]:not([value=time])').evaluateAll(list=>list.forEach(box=>box.click()));
        await click('Analyze',analysis);
        await analysis.locator('.analysis-card').waitFor();
        assert.equal(calls.length,2);
        assert.equal(await analysis.locator('.analysis-card').count(),1);
        await page.locator('#recipeEditDescription').evaluate(el=>{el.value='Newer edit';});
        await click('Apply Selected Changes',analysis);
        assert.match(await analysis.innerText(),/recipe changed/);
        await click('Cancel',analysis);
        assert.equal(saves,0);
    """, instructions=[{"instruction": "Preheat oven to 350°F.", "temperature": "325°F"},
                        {"instruction": "Cook over medium-high heat for 30 seconds."}])


def test_preview_step_details(monkeypatch, tmp_path):
    text = ("Preheat the oven to 350°F. Grease a 2 quart or 9-inch baking dish with butter. "
            "Combine the cornmeal, flour, sugar, baking powder, and salt in a small mixing bowl and whisk to combine.")
    saved = run_quick_edit(monkeypatch, tmp_path, STEP_DETAILS, equipment=[
        {"equipment": "mixing bowl"}, {"equipment": "oven", "equipment_id": "oven-1"}, {"equipment": "whisk"},
    ], instructions=[
        {"instruction": text, "instruction_id": "prep-1", "equipment_used": ["oven"], "source_note": "retain"},
        {"instruction": "Bake for 36–40 minutes.", "section": "Finish", "temperature": "medium heat"},
    ])
    bake, prep = saved["instructions"]
    assert prep["instruction"] == text
    assert prep["instruction_id"] == "prep-1"
    assert prep["source_note"] == "retain"
    assert prep["section"] == "Prep the pan"
    assert prep["temperature"] == "350°F"
    assert not prep.get("time")
    assert set(prep["ingredients_used"]) == {"butter", "yellow cornmeal", "all-purpose flour", "sugar",
                                             "baking powder", "kosher salt"}
    assert set(prep["equipment_used"]) == {"oven", "mixing bowl", "whisk", "baking dish"}
    assert prep["equipment_used_manual"]
    assert bake["time"] == "36–40 min"
    assert bake["temperature"] == "medium heat"
    assert bake["section"] == "Finish"
    assert len(saved["ingredients"]) == 10
    assert any(item.get("equipment_id") == "oven-1" for item in saved["equipment"])
    assert len(ingredient_requirement(saved["ingredients"][7], 7)["options"]) == 2


def test_step_detection_draft_and_ambiguous_matches(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, STEP_DRAFT,
                           equipment=[{"equipment": "oven", "equipment_image_url": "/static/images/menu-order-icon.svg"},
                                      {"equipment": "whisk"}])
    assert len(saved["ingredients"]) == 10
    assert len(saved["instructions"]) == 2


def test_mobile_quick_edit_ingredient_actions_stay_inline(monkeypatch, tmp_path):
    from PushShoppingList.services import food_rules_service

    # This case checks the four editing controls without profile reminders.
    # The food review browser tests cover rows with a fifth action.
    monkeypatch.setattr(food_rules_service, "DEFAULT_FOOD_RULES", {})
    run_quick_edit(monkeypatch, tmp_path, r"""
        const ingredients = preview.locator('.recipe-preview-ingredients');
        const butter = ingredients.locator('.recipe-preview-choice-group').first();
        const first = row('ingredient');
        await page.setViewportSize({width:390, height:844});
        await click('Edit ingredient', first);
        await dialog.locator('[name=ingredient]').fill('Stone-ground whole grain yellow cornmeal for baking cornbread and muffins');
        await render('Done', dialog);
        await butter.locator('summary').click();
        assert(await butter.locator('.recipe-task-text').isVisible());
        assert(await butter.locator('.recipe-preview-option-text').isVisible());

        for (const width of [320, 375, 390, 393, 430, 700]) {
            await page.setViewportSize({width, height:844});
            assert(await ingredients.evaluate(el => el.scrollWidth <= el.clientWidth));
            const rows = await ingredients.locator('li[data-quick-kind]:visible').evaluateAll(items => items.map(li => {
                const rect = el => el.getBoundingClientRect();
                const center = box => box.y + box.height / 2;
                // A bundle title can wrap above its controls. Swap stays beside the pencil.
                const label = rect(li.querySelector(':scope > .recipe-task-text, :scope > .recipe-preview-option-text, :scope > details > summary .recipe-swap'));
                const check = li.querySelector(':scope > input');
                const buttons = [...li.querySelectorAll(':scope > .quick-row-tools button')].map(rect);
                return {
                    name: li.dataset.quickKind + ' ' + li.innerText.slice(0, 30),
                    aligned: (!check || (rect(check).right <= label.left && Math.abs(center(rect(check)) - center(label)) < 1))
                        && buttons.every(b => Math.abs(center(b) - center(label)) < 1),
                    fits: buttons.length === 4 && Math.abs(buttons[3].right - rect(li).right) < 1
                        && buttons.every((b,i) => b.width >= 36 && b.height >= 44
                            && b.left >= (i ? buttons[i-1].right : label.right)),
                    height: label.height
                };
            }));
            assert(rows[0].height > 40, 'Long ingredient should wrap');
            for (const item of rows) {
                assert(item.aligned && item.fits, width + 'px ' + JSON.stringify(item));
            }
        }
        await page.setViewportSize({width:390, height:844});
        await render('Move ingredient down', first);
        assert.match(await row('ingredient', 1).innerText(), /Stone-ground/);
        await render('Move ingredient up', row('ingredient', 1));
        assert.match(await first.innerText(), /Stone-ground/);
        page.once('dialog', d => d.accept());
        await render('Delete ingredient', first);
        assert.match(await first.innerText(), /all-purpose flour/);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """)


def test_mobile_quick_edit_equipment_actions_stay_inline(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        const equipment = preview.locator('.recipe-preview-equipment');
        const items = equipment.locator('li[data-quick-kind="equipment"]');
        assert.equal(await items.count(), 4);
        for (const width of [320, 360, 375, 390, 414, 430, 700]) {
            await page.setViewportSize({width, height:844});
            assert(await equipment.evaluate(el => el.scrollWidth <= el.clientWidth));
            const rows = await items.evaluateAll(items => items.map(li => {
                const rect = el => el.getBoundingClientRect();
                const center = box => box.y + box.height / 2;
                const check = rect(li.querySelector('.recipe-task-check'));
                const name = rect(li.querySelector('.recipe-task-text > span'));
                const buttons = [...li.querySelectorAll('button')].map(rect);
                return {
                    name: li.innerText,
                    aligned: [check, ...buttons].every(b => Math.abs(center(b) - center(name)) < 1),
                    fits: check.right <= name.left && buttons.length === 5
                        && buttons.every((b,i) => b.width >= 32 && b.height >= 44
                            && b.left >= (i ? buttons[i-1].right : name.right))
                        && Math.abs(buttons[4].right - rect(li).right) < 1,
                    textHeight: name.height
                };
            }));
            for (const item of rows) {
                assert(item.aligned && item.fits, width + 'px ' + JSON.stringify(item));
            }
            if (width <= 430) assert(rows[3].textHeight > rows[1].textHeight, 'Long name should wrap');
        }

        await page.setViewportSize({width:390, height:844});
        const first = items.first();
        assert(await first.getByRole('button', {name:'Move equipment up'}).isDisabled());
        assert(await items.last().getByRole('button', {name:'Move equipment down'}).isDisabled());
        await click('Edit Equipment', first);
        const input = dialog.getByRole('combobox',{name:'Equipment',exact:true});
        await input.fill('Large mixing bowl');
        await render('Done',dialog);
        await render('Move equipment down', first);
        assert.match(await items.nth(1).innerText(), /Large mixing bowl/);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """, equipment=[{"equipment": name} for name in (
        "mixing bowl", "oven", "whisk", "Electric stand mixer with paddle attachment",
    )])


def test_ingredient_impact_tracks_sources_across_views(monkeypatch, tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    # Two standard eggs rows, including an optional one, and two components
    # of one selected bundle that combine into a single protected corn total.
    ingredients[2] = {**ingredients[5], "optional": True, "recipe_ingredient_id": "extra-eggs"}
    components = ingredients[9]["substitutions"]
    components[1] = {**components[0], "alternative_component_order": 1, "quantity": "2"}
    run_quick_edit(monkeypatch, tmp_path, r"""
        const area = preview.locator('.recipe-preview-ingredients');
        const trigger = page.locator('#recipeEditAiToolsButton');
        const help = page.locator('[data-ai-help=ingredients]');
        const panel = page.locator('#recipeAiToolHelp');
        const open = async () => {
            await trigger.click();
            await help.click();
            assert.match(await panel.innerText(), /8 standard ingredients may change/);
            assert.match(await panel.innerText(), /2 choice groups will be preserved/);
            assert.doesNotMatch(await panel.innerText(), /partially affected/);
        };
        const close = async () => {
            await page.keyboard.press('Escape');
            await page.keyboard.press('Escape');
            assert.equal(await page.locator('[data-ai-impact], [data-ai-ingredient-scope]').count(), 0);
        };
        const choices = area.locator('details[data-preview-choice]');
        await choices.last().locator('summary').click();
        const selected = () => area.locator('[data-preview-choice-option]:checked').evaluateAll(nodes => nodes.map(n => n.value));
        const original = await selected();
        await open();
        assert.equal(await choices.last().locator('li:not([data-ai-impact=protected])').count(), 0);
        assert.equal(await choices.last().getAttribute('open'), '');
        await close();
        assert.deepEqual(await selected(), original);
        await click('Combined', area);
        const totals = area.locator('[data-preview-total]');
        await totals.first().waitFor();
        await open();
        assert.equal(await totals.count(), 2);
        for (const [ingredient, state] of [['eggs','replace'], ['corn','protected']]) {
            const total = totals.filter({has: page.locator('summary').filter({hasText:ingredient})});
            assert.equal(await total.getAttribute('open'), null);
            assert.equal(await total.locator('summary').getAttribute('data-ai-impact'), state);
            assert.equal(await total.locator('li[data-ai-impact="'+state+'"]').count(), 2);
        }
        await close();
        await click('Detailed', area);
        assert.deepEqual(await selected(), original);
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """, ingredients=ingredients)


def test_combined_checklist_and_print_hide_bundle_titles_but_keep_notes(monkeypatch, tmp_path):
    from test_rules_editor import data_dir

    folder = data_dir(tmp_path, RECIPE_SAVE_TEST_USER_ID)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "food_rules.json").write_text(json.dumps({
        "avoid": [{"label": "No crema", "terms": ["crema"]}], "prefer": [], "require": [], "review": [],
    }), encoding="utf-8")
    ingredients = [
        dict(ingredient="potatoes", quantity="8", unit="each", size="medium",
             notes="Waxy potatoes are recommended for creaminess."),
        dict(ingredient="crema", quantity="2", unit="cup"),
        dict(ingredient="chicken broth", recipe_ingredient_id="broth", default_option_id="stock", substitutions=[
            dict(ingredient=name, quantity=amount, unit="cup", alternative_id="stock",
                 alternative_label="chicken broth + Bouillon cubes", option_type="original",
                 alternative_component_order=i)
            for i, (name, amount) in enumerate([("chicken broth", "4"), ("Bouillon cubes", "2")])
        ] + [dict(ingredient="vegetable broth", quantity="4", unit="cup",
                  alternative_id="veg", option_type="recipe_choice")]),
        dict(ingredient="yellow onions", quantity="2", unit="each", size="medium", preparation="chopped"),
        dict(ingredient="Inca pepper", preparation="to taste", notes="Adjust according to heat preference."),
        dict(ingredient="olive oil", quantity="4", unit="tablespoon", purchasable_item="extra virgin olive oil"),
    ]
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        await page.emulateMedia({reducedMotion:'reduce'});
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        page.on('console', msg => {
            if (['warning','error'].includes(msg.type())) errors.push(msg.text());
        });
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(), /Papas a la Huanca/);
        assert.equal(new URL(page.url()).pathname, '/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        const section = preview.locator('.recipe-preview-ingredients');
        const list = section.locator(':scope > ul');
        const title = 'chicken broth + Bouillon cubes';
        const origins = list.locator('.recipe-total-source');
        const selected = list.locator('.recipe-preview-selection');
        const broth = list.getByRole('checkbox', {name:'Mark chicken broth as prepared'});
        const warning = list.locator('[data-food-status=conflict] .fra-row-action').first();
        await warning.waitFor();
        assert.equal(await selected.innerText(), title);
        await click('Combined', section);
        const folder = process.env.AI_PANTRY_BUNDLE_SCREENSHOTS;
        const checkScreen = async (width, height, mode) => {
            await page.setViewportSize({width,height});
            await page.evaluate(theme => window.aiPantryTheme.setPreference(theme), width===430?'light':'dark');
            const jump = preview.locator('.reading-nav button[aria-controls=reading-links]');
            if (await jump.isVisible() && await jump.getAttribute('aria-expanded')==='false') await jump.click();
            await preview.locator('a[data-jump=ingredients]').click();
            if (folder && [390,430,1440].includes(width)) {
                await page.mouse.move(0,0);
                await page.screenshot({path:folder+'/bundle-'+mode+'-'+width+'.png', animations:'disabled'});
            }
            assert.equal(await origins.count(), 2);
            assert.equal(await list.locator('.recipe-total-source:visible').count(), 0);
            const text = await list.innerText();
            assert(!text.includes(title) && !text.includes('vegetable broth'), text);
            assert.match(text, /4 cups\s+chicken broth/i);
            assert.match(text, /2 cups\s+Bouillon cubes/i);
            assert.match(text, /Waxy potatoes are recommended/);
            assert.match(text, /chopped/);
            assert.match(text, /Adjust according to heat preference/);
            assert.match(text, /Buy as: extra virgin olive oil/);
            assert(await warning.isVisible());
            assert(await list.evaluate(el => el.scrollWidth <= el.clientWidth+1), 'Overflow at '+width);
        };
        for (const [width,height] of [[390,844],[320,568],[375,812],[430,932],[768,1024],[1024,768],[1440,950],[1920,1080]]) {
            await checkScreen(width, height, 'combined');
        }
        await broth.check();
        await click('Detailed', section);
        assert.equal(await selected.innerText(), title);
        assert(await broth.isChecked());
        await click('Combined', section);
        await render('Quick Edit');
        await checkScreen(1440,950,'edit');
        await checkScreen(390,844,'edit');
        assert(await broth.isChecked());
        const checked = list.locator('.recipe-task-text.checked-item-text');
        assert.equal(await checked.evaluate(el => getComputedStyle(el).textDecorationLine), 'none');
        assert.equal(await checked.locator('.recipe-preview-amount').evaluate(el =>
            getComputedStyle(el).textDecorationLine), 'line-through');
        assert.deepEqual(await list.locator('.quick-bundle-link').allInnerTexts(), ['Edit choices','Edit choices']);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        const bundle = preview.locator('[data-preview-option=print_bundle_info]');
        const help = preview.locator('#recipePreviewBundleHelp');
        const display = preview.locator('[data-preview-action=options]');
        const options = async () => {
            await page.locator('#appContent').evaluate(el => el.scrollTop = 0);
            if (!await bundle.isVisible()) await display.click();
            await bundle.waitFor();
        };
        const closeOptions = async () => {
            if (await display.isVisible()) await click('Collapse preview options');
        };
        for (const [width,height,enabled] of [[390,844,true],[1920,1080,false]]) {
            await page.setViewportSize({width,height});
            await click('Detailed', section);
            await options();
            assert(await bundle.isEnabled());
            await bundle.setChecked(enabled);
            await closeOptions();
            await click('Combined', section);
            await options();
            assert(await bundle.isDisabled());
            assert(!await bundle.isChecked());
            assert.equal(await bundle.getAttribute('aria-describedby'),'recipePreviewBundleHelp');
            assert.equal(await help.innerText(),'Bundle details are available in Detailed view.');
            assert(await help.isVisible());
            assert(await preview.locator('[data-preview-option=print_notes]').isEnabled());
            assert(await preview.locator('#recipePreviewOptions [data-preview-option=print_substitutes]').isEnabled());
            if (folder) await page.screenshot({path:folder+'/combined-options-'+width+'.png',animations:'disabled'});
            await closeOptions();
            await page.emulateMedia({media:'print'});
            assert.equal(await list.locator('.recipe-total-source:visible').count(), 0);
            assert.equal(await origins.first().evaluate(el => getComputedStyle(el.parentElement).display), 'block');
            assert.match(await list.innerText(), /Waxy potatoes/);
            assert(!(await list.innerText()).includes(title));
            await page.emulateMedia({media:'screen'});
            await click('Detailed', section);
            await options();
            assert(await bundle.isEnabled());
            assert.equal(await bundle.isChecked(),enabled);
            assert(await help.isHidden());
            await closeOptions();
            await page.emulateMedia({media:'print'});
            assert.equal(await selected.isVisible(),enabled);
            await page.emulateMedia({media:'screen'});
            await click('Combined', section);
        }
        assert.equal(saves, 0);
    """, ingredients=ingredients, direct_preview=True, recipe_title="Papas a la Huancaína", servings="4 servings",
        equipment=[{"equipment": "large pot"}, {"equipment": "blender"}],
        instructions=[{"instruction": "Boil the potatoes until tender."}, {"instruction": "Blend the sauce."}])


def test_combined_ingredients_reuse_checks_and_restore_after_quick_edit(monkeypatch, tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    butter = ingredients[7]
    choice = butter["substitutions"][0]
    choice["optional"] = False
    butter["default_option_id"] = choice["alternative_id"]
    butter["substitutions"].append({**choice, "ingredient": "egg", "original_text": "4 eggs",
                                     "quantity": "4", "optional": True, "alternative_component_order": 1})
    run_quick_edit(monkeypatch, tmp_path, r"""
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        await render('1x');
        const ingredients = preview.locator('.recipe-preview-ingredients');
        const total = ingredients.locator('.recipe-preview-total');
        const check = total.locator('[data-preview-choice-check]');
        const sources = total.locator('.recipe-task-check');
        const summary = total.locator('summary');
        const butter = ingredients.locator('details[data-preview-choice]').first().locator('..');
        const detailCheck = butter.locator('.recipe-task-check').last();
        const mode = async name => {
            const saved = page.waitForResponse(r => r.url().includes('/recipe-pdf-preferences?')
                && r.request().method() === 'PATCH' && r.ok());
            await click(name, ingredients);
            await saved;
        };
        assert.equal(await ingredients.locator('[data-ingredient-view=detailed]').getAttribute('aria-pressed'), 'true');
        await butter.locator('summary').click();
        await detailCheck.check();
        await mode('Combined');
        assert.match(await summary.innerText(), /6 eggs\s*2 required \+ 4 optional/);
        assert.equal(await summary.locator('.recipe-preview-amount').innerText(),'6');
        assert.equal(await total.locator('[data-im-name],.im-link,a').count(),0);
        assert(await check.evaluate(el => el.indeterminate));
        await summary.press('Enter');
        assert.equal(await sources.count(), 2);
        assert(await sources.last().isChecked());
        assert.match(await total.innerText(), /Standard ingredient/);
        assert.match(await total.innerText(), /unsalted butter bundle/i);
        // A mixed total includes a protected choice. Only the standard source can change.
        await page.locator('#recipeEditAiToolsButton').click();
        await page.locator('[data-ai-help="ingredients"]').click();
        const marked = total.locator('[data-preview-source-index][data-ai-impact="replace"]');
        assert.equal(await marked.count(), 1);
        assert.match(await marked.innerText(), /Standard ingredient/);
        const protectedEggs = total.locator('[data-preview-source-index][data-ai-impact="protected"]');
        assert.match(await protectedEggs.innerText(), /unsalted butter bundle/i);
        assert.match(await protectedEggs.locator('input').getAttribute('aria-description'), /Protected/);
        assert.equal(await summary.getAttribute('data-ai-impact'), 'partial');
        assert.match(await page.locator('#recipeAiToolHelp').innerText(),
            /8 standard ingredients may change\s+2 choice groups will be preserved\s+1 combined ingredient is partially affected/);
        assert.equal(await ingredients.locator('[data-preview-source-index][data-ai-impact="protected"]').count(), 5);
        assert.equal(await ingredients.locator('[data-preview-source-index][data-ai-impact="replace"]').count(), 8);
        assert.equal(await total.locator('details[open]').count(), 1);
        assert(await check.evaluate(el => el.indeterminate));
        await page.emulateMedia({media:'print'});
        assert(await page.locator('#recipeAiToolHelp').isHidden());
        assert.equal(await marked.evaluate(el => getComputedStyle(el).boxShadow), 'none');
        assert.equal(await protectedEggs.evaluate(el => getComputedStyle(el,'::before').content), 'none');
        assert(await total.locator('details > ul').isHidden());
        assert.match(await total.innerText(), /6 eggs\s*2 required \+ 4 optional/);
        assert.doesNotMatch(await total.innerText(), /Standard ingredient|unsalted butter bundle/i);
        await page.emulateMedia({media:'screen'});
        assert(await total.locator('details > ul').isVisible());
        await page.keyboard.press('Escape');
        await page.keyboard.press('Escape');
        assert.equal(await marked.count(), 0);
        assert.equal(await ingredients.locator('[aria-description], [data-ai-impact-label], [data-ai-impact]').count(), 0);
        assert.equal(await ingredients.getAttribute('data-ai-ingredient-scope'), null);
        await check.check();
        assert.equal(await total.locator('.recipe-task-check:checked').count(), 2);
        await mode('Detailed');
        assert(await detailCheck.isChecked());
        assert(await ingredients.locator(':scope > ul > li').nth(5).locator('input').isChecked());
        await mode('Combined');
        await check.uncheck();
        assert.equal(await total.locator('.recipe-task-check:checked').count(), 0);
        assert.equal(await snapshot(), draft);
        await render('2x');
        assert.match(await summary.innerText(), /12 eggs\s*4 required \+ 8 optional/);
        await render('Quick Edit');
        assert.equal(await ingredients.locator('[data-ingredient-view=combined]').getAttribute('aria-pressed'), 'true');
        assert.match(await summary.innerText(), /12 eggs\s*4 required \+ 8 optional/);
        assert.equal(await total.locator(':scope > .quick-row-tools').count(), 0);
        assert(await total.locator('details').evaluate(el => el.open));
        for (const width of [320, 390, 1440]) {
            await page.setViewportSize({width, height:844});
            assert(await ingredients.evaluate(el => el.scrollWidth <= el.clientWidth));
        }
        const standard = total.locator('[data-quick-kind=ingredient]');
        const component = total.locator('[data-quick-kind=component]');
        assert.match(await standard.innerText(), /Standard ingredient/);
        assert.match(await component.innerText(), /unsalted butter bundle/i);
        await component.locator('.recipe-task-check').check();
        await click('Edit bundle ingredient', component);
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '4');
        await dialog.locator('[name=quantity]').fill('5');
        await render('Done', dialog);
        assert.match(await summary.innerText(), /14 eggs\s*4 required \+ 10 optional/);
        assert(await component.isVisible());
        assert(await check.evaluate(el => el.indeterminate));
        const edited = await snapshot();
        await mode('Detailed');
        assert(await detailCheck.isChecked());
        assert.match(await butter.innerText(), /10\s*egg/);
        await mode('Combined');
        assert.equal(await snapshot(), edited);
        assert(await component.locator('.recipe-task-check').isChecked());
        await click('Edit ingredient', standard);
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '2');
        await dialog.locator('[name=quantity]').fill('3');
        await render('Done', dialog);
        assert.match(await summary.innerText(), /16 eggs\s*6 required \+ 10 optional/);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(), draft);
        assert.match(await summary.innerText(), /12 eggs/);
        assert.equal(saves, 0);
        await render('Quick Edit');
        await click('Edit ingredient', standard);
        await dialog.locator('[name=quantity]').fill('3');
        await render('Done', dialog);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.match(await summary.innerText(), /14 eggs/);
        assert.equal(saves, 1);
        await page.setViewportSize({width:390, height:844});
        await page.reload();
        await ready();
        assert.match(await summary.innerText(), /7 eggs\s*3 required \+ 4 optional/);
        await mode('Detailed');
        await butter.locator('summary').click();
        const changed = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
        await butter.locator('[data-preview-swap]').first().click();
        assert((await changed).ok());
        await ready();
        await mode('Combined');
        assert.equal(await total.count(), 0);
        assert.match(await ingredients.innerText(), /3\s*eggs/);
        assert.doesNotMatch(await ingredients.innerText(), /unsalted butter/);
    """, ingredients=ingredients)


def test_quick_combined_view_keeps_mobile_draft_and_edits_selected_bundle(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.setViewportSize({width:390, height:844});
        const ingredients = preview.locator('.recipe-preview-ingredients');
        const toggle = ingredients.getByRole('group', {name:'Ingredient view'});
        const changeView = async name => {
            const button = toggle.getByRole('button', {name});
            await button.focus();
            const top = await toggle.evaluate(el => el.getBoundingClientRect().top);
            await button.press('Enter');
            assert.equal(await button.getAttribute('aria-pressed'), 'true');
            assert(await button.evaluate(el => el === document.activeElement));
            assert(Math.abs(await toggle.evaluate(el => el.getBoundingClientRect().top) - top) < 2);
            assert.equal(await ingredients.locator('.quick-ingredient-actions').count(), 1);
        };
        await row('equipment').locator('.recipe-task-check').check();
        await click('Edit ingredient', row('ingredient', 2));
        await dialog.locator('[name=quantity]').fill('2/3');
        await render('Done', dialog);
        const edited = await snapshot();
        await toggle.evaluate(el => el.scrollIntoView({block:'center'}));
        await changeView('Combined');
        await changeView('Detailed');
        await changeView('Combined');
        assert.equal(await snapshot(), edited);
        assert(await row('equipment').locator('.recipe-task-check').isChecked());
        assert.equal(await ingredients.locator('.recipe-task-row').filter({hasText:'sugar'})
            .locator('.recipe-preview-amount').innerText(), '1 1/3 cups');
        await click('Add ingredient', ingredients);
        await click('Cancel', dialog);
        await click('Add choice group', ingredients);
        await click('Cancel', dialog);
        assert.equal(await snapshot(), edited);

        // The corn row also mentions cumin in its hidden print substitutions.
        const cumin = ingredients.locator('[data-quick-kind=component]').filter({
            has: page.getByRole('checkbox', {name:'Mark cumin as prepared',exact:true})
        });
        await cumin.locator('.recipe-task-check').check();
        await render('Move bundle ingredient up', cumin);
        assert(await cumin.locator('.recipe-task-check').isChecked());
        await changeView('Detailed');
        const corn = ingredients.locator('details[data-preview-choice]').last().locator('..');
        assert.equal(await corn.locator('.recipe-preview-selection').innerText(), 'corn');
        assert.match(await corn.locator(':scope > ul li').first().textContent(), /cumin/);
        assert(await cumin.locator('.recipe-task-check').isChecked());
        await changeView('Combined');
        await cumin.locator('.quick-bundle-link').click();
        await dialog.locator('[data-choice-default]').last().check();
        await render('Done', dialog);
        assert.equal(await cumin.count(), 0);
        assert.doesNotMatch(await ingredients.innerText(), /frozen corn bundle/);
        const frozen = ingredients.getByRole('button', {name:/Edit choices for frozen corn bundle/}).first();
        assert.equal(await frozen.innerText(), 'Edit choices');
        let pdf;
        await page.route(base + '/api/recipe_preview/pdf', route => {
            pdf = route.request().postDataJSON();
            return route.fulfill({contentType:'application/pdf', body:'%PDF-test'});
        });
        await click('Preview Options',preview.locator('.recipe-preview-heading'));
        await openPdf();
        assert.equal(pdf.options.combine_ingredients, true);
        assert.equal(pdf.recipe.ingredients[2].quantity, '2/3');
        assert.equal(pdf.recipe.ingredients[9].default_option_id, 'inline-form-frozen-corn');
        assert.equal(saves, 0);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(), draft);
        assert.equal(await toggle.locator('[data-ingredient-view=combined]').getAttribute('aria-pressed'), 'true');
        assert.match(await ingredients.innerText(), /cumin/);
    """)


def test_print_substitutes_footer_shares_preview_preference(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(9000);
        const ingredients = preview.locator('.recipe-preview-ingredients');
        const footer = ingredients.locator(':scope > ul + .recipe-preview-ingredient-footer');
        const toggle = footer.getByRole('checkbox', {name:'Print substitutes'});
        const controls = preview.locator('[data-preview-option=print_substitutes]');
        const expectBoth = async value => {
            assert.deepEqual(await controls.evaluateAll(nodes => nodes.map(el => el.checked)), [value,value]);
        };
        const patches = [];
        const preference = request => request.method() === 'PATCH'
            && new URL(request.url()).pathname === '/api/account/recipe-pdf-preferences';
        page.on('request', request => {
            if (preference(request)) patches.push(request.postDataJSON().changes);
        });
        const saved = () => page.waitForResponse(r => preference(r.request()) && r.ok());
        const tasks = () => ingredients.locator('.recipe-task-check').evaluateAll(nodes => nodes.map(el => el.checked));
        const initialTasks = await tasks();
        await expectBoth(false);
        assert.equal(await footer.locator('label').getAttribute('title'),
            'Include alternative ingredients and combinations in the printed recipe and PDF.');
        await toggle.focus();
        await Promise.all([saved(), toggle.press('Space')]);
        await expectBoth(true);
        assert(await toggle.evaluate(el => document.activeElement === el));
        assert.deepEqual(await tasks(), initialTasks);
        assert.equal(await snapshot(), draft);
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        await expectBoth(true);
        await render('3x');
        await expectBoth(true);
        for (const view of ['Combined','Detailed']) {
            await Promise.all([saved(), click(view)]);
            await expectBoth(true);
        }
        await page.emulateMedia({media:'print'});
        assert(await footer.isHidden());
        await page.emulateMedia({media:'screen'});
        await page.setViewportSize({width:390, height:844});
        assert(await toggle.isVisible());
        const x = async locator => (await locator.boundingBox()).x;
        assert.equal(await x(toggle), await x(ingredients.locator('.recipe-task-check').first()));
        await Promise.all([saved(), footer.locator('label').click()]);
        await expectBoth(false);
        assert.deepEqual(patches.filter(p => 'print_substitutes' in p),
            [{print_substitutes:true}, {print_substitutes:false}]);
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """)


def test_print_substitutes_footer_follows_first_choice_and_undo(monkeypatch, tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    for item in ingredients:
        for key in ("substitutions", "selection_required", "default_option_id"):
            item.pop(key, None)
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(9000);
        const footer = preview.locator('.recipe-preview-ingredient-footer');
        const toolbar = preview.locator('#recipePreviewOptions [data-preview-option=print_substitutes]');
        assert.equal(await footer.count(), 0);
        const options = preview.locator('[data-preview-action=options]');
        if (!await toolbar.isVisible()) await options.click();
        await toolbar.check();
        if (await options.isVisible()) await click('Collapse preview options');
        await click('Add choice group');
        await dialog.locator('[data-choice-label]').fill('Soup base');
        const fields = dialog.locator('[data-choice-field=ingredient]');
        await fields.nth(0).fill('chicken broth');
        await fields.nth(1).fill('vegetable broth');
        await render('Done', dialog);
        assert(await footer.getByRole('checkbox').isChecked());
        await render('Undo');
        assert.equal(await footer.count(), 0);
        assert(await toolbar.isChecked());
        await render('Redo');
        assert(await footer.getByRole('checkbox').isChecked());
        assert.equal(saves, 0);
    """, ingredients=ingredients)


def test_preview_swaps_only_show_alternatives_and_keep_stable_ids(monkeypatch, tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    ingredients[-1] = {
        "ingredient":"chicken broth", "requirement_label":"chicken broth", "recipe_ingredient_id":"liquid",
        "default_option_id":"stock", "substitutions":[
            dict(ingredient=name, quantity=amount, unit="cup", alternative_id=key, alternative_label=label, optional=key == "veg",
                 option_type="original" if key == "stock" else "recipe_choice", alternative_component_order=i)
            for key, label, items in [
                ("stock", "chicken broth + Bouillon cubes", [("chicken broth","2"), ("Bouillon cubes","1")]),
                ("veg", "vegetable broth", [("vegetable broth","2")]),
                ("mix", "Homemade Vegetable Stock with Roasted Onions and Garden Herbs",
                 [("vegetable broth","1"), ("water","1")]),
                ("small", "vegetable broth", [("vegetable broth","1")]),
            ] for i, (name, amount) in enumerate(items)
        ],
    }
    run_quick_edit(monkeypatch, tmp_path, r"""
        const editGroup = preview.locator('.recipe-preview-choice-group').last();
        const summary = editGroup.locator('summary');
        const mixTitle = 'Homemade Vegetable Stock with Roasted Onions and Garden Herbs';
        const expectHeading = async name => {
            assert.equal((await summary.innerText()).replace(/\s+/g, ' '), name + ' Swap');
            assert.equal(await summary.getAttribute('aria-label'), 'Swap ' + name);
            assert.equal(await editGroup.locator('[data-selected=true] .recipe-choice-label').textContent(), name);
        };
        await expectHeading('chicken broth + Bouillon cubes');
        await summary.click();
        await expectHeading('chicken broth + Bouillon cubes');
        for (const [id, name] of [['veg','vegetable broth'], ['mix',mixTitle],
                                  ['stock','chicken broth + Bouillon cubes']]) {
            const next = page.waitForResponse(base + '/api/recipe_preview');
            await editGroup.locator('input[type=radio][value="'+id+'"]').check();
            assert((await next).ok());
            await ready();
            assert.equal(await editGroup.locator('details[open]').count(),1);
            await expectHeading(name);
        }
        await summary.click();
        await expectHeading('chicken broth + Bouillon cubes');
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        page.setDefaultTimeout(10000);
        const group = preview.locator('.recipe-swap-group').last();
        const trigger = group.locator('summary');
        const active = group.locator(':scope > ul');
        const ids = () => group.locator('[data-preview-swap]').evaluateAll(buttons => buttons.map(b => b.value));
        const other = preview.locator('.recipe-swap-group').first();
        const unrelated = preview.locator('.recipe-preview-ingredients > ul > .recipe-task-row input').first();
        await unrelated.check();
        await active.locator('input').first().check();
        await other.locator('summary').click();
        await trigger.press('ArrowDown');
        assert.equal(await preview.locator('.recipe-swap-group details[open]').count(),1);
        assert.equal((await trigger.innerText()).replace(/\s+/g, ' '), 'chicken broth + Bouillon cubes Swap');
        assert.equal(await group.locator('input[type=radio], .recipe-preview-choice-title').count(),0);
        assert.deepEqual(await ids(),['veg','mix','small']);
        assert.equal(await group.locator('[data-preview-swap][value=veg]').innerText(), 'Use vegetable broth');
        assert.match(await active.innerText(),/4 cups chicken broth.*2 cups Bouillon cubes/s);
        assert.equal(await group.locator('details input[type=checkbox]').count(),0);
        assert.equal(await group.locator('[data-preview-swap]:focus').getAttribute('value'),'veg');
        await page.keyboard.press('ArrowDown');
        assert.equal(await group.locator('[data-preview-swap]:focus').getAttribute('value'),'mix');
        await page.keyboard.press('Escape');
        assert(await trigger.evaluate(el => document.activeElement === el));
        const change = async (id, method='click') => {
            await trigger.click();
            const button = group.locator('[data-preview-swap][value="'+id+'"]');
            const next = page.waitForResponse(base + '/api/recipe_preview');
            if (method === 'row') await button.locator('..').locator('li').first().click();
            else if (method === 'keyboard') await button.press('Enter');
            else await button.click();
            assert((await next).ok());
            await ready();
            assert.equal(await group.locator('details[open]').count(),0);
            assert.equal(await active.locator('li').first().getAttribute('data-preview-option-id'),id);
            assert(await trigger.evaluate(el => document.activeElement === el));
            assert.equal(await active.locator('input:checked').count(),0);
            assert(await unrelated.isChecked());
        };
        await change('veg', 'row');
        assert.deepEqual(await ids(),['stock','mix','small']);
        const selectedIngredient = active.locator('.recipe-task-text');
        assert.match(await selectedIngredient.innerText(),/^4 cups vegetable broth\s*Optional$/);
        assert.equal(await active.locator('.recipe-preview-ingredient-type').innerText(),'Optional');
        await page.setViewportSize({width:390,height:940});
        await trigger.press('ArrowDown');
        const stock = group.locator('button[data-preview-swap][value=stock]');
        assert.equal(await stock.innerText(), 'Use chicken broth + Bouillon cubes');
        assert.equal(await stock.getAttribute('aria-label'),
            'Use chicken broth + Bouillon cubes, 4 cups chicken broth + 2 cups Bouillon cubes');
        const mix = group.locator('button[data-preview-swap][value=mix]');
        assert.equal(await mix.innerText(), 'Use ' + mixTitle);
        assert(await mix.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        assert(await group.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        await page.keyboard.press('Escape');
        await change('small');
        assert.equal(await selectedIngredient.innerText(),'2 cups vegetable broth');
        await change('mix');
        const printedHeading = async () => {
            await page.emulateMedia({media:'print'});
            const title = await trigger.innerText();
            await page.emulateMedia({media:'screen'});
            return title.trim();
        };
        assert.equal(await printedHeading(), mixTitle);
        await change('stock', 'keyboard');
        assert.equal(await group.locator('.recipe-preview-selection').innerText(), 'chicken broth + Bouillon cubes');
        assert.equal(await printedHeading(), 'chicken broth + Bouillon cubes');
        assert.equal(await active.locator('.recipe-task-check').count(),2);
        assert.deepEqual(await ids(),['veg','mix','small']);
        assert(await group.evaluate(el => el.scrollWidth <= el.clientWidth+1));
        assert.equal(saves,0);
    """, ingredients=ingredients)


def test_preview_selected_bundle_checklist_when_collapsed(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        const corn = preview.locator('.recipe-preview-choice-group').last();
        const summary = corn.locator('summary');
        const selection = corn.locator('.recipe-preview-selection');
        const checks = corn.locator('.recipe-task-check');
        const collapsed = corn.locator(':scope > ul');
        const expanded = corn.locator('details [data-selected=true] > ul');
        const checked = () => checks.evaluateAll(nodes => nodes.map(node => node.checked));
        assert.equal(await corn.locator('[data-preview-choice-check]').count(), 0);
        assert.equal(await selection.innerText(), 'corn');
        assert.equal(await summary.getAttribute('aria-expanded'), 'false');
        assert.equal(await collapsed.locator('li:visible').count(), 3);
        assert.equal(await checks.count(), 3);
        assert.match(await collapsed.innerText(), /2\s*cups\s*corn.*fresh.*cumin.*onion/is);
        assert.doesNotMatch(await corn.innerText(), /frozen/);
        await checks.first().check();
        assert.deepEqual(await checked(), [true,false,false]);
        await click('Edit bundle ingredient', collapsed.locator('li').nth(1));
        await dialog.locator('[name=ingredient]').fill('ground cumin');
        await render('Done', dialog);
        assert.match(await collapsed.innerText(), /ground cumin/);
        assert(await collapsed.locator('li').nth(1).locator('button:focus').count());
        assert.deepEqual(await checked(), [true,false,false]);
        await summary.press('Enter');
        await expanded.waitFor();
        assert.equal(await summary.getAttribute('aria-expanded'), 'true');
        assert.equal(await collapsed.count(), 0);
        assert.equal(await checks.count(), 3);
        assert.match(await expanded.innerText(), /ground cumin/);
        assert(await selection.isVisible());
        assert.equal(await selection.innerText(), 'corn');
        await checks.first().uncheck();
        await summary.press('Space');
        await collapsed.waitFor();
        assert.equal(await selection.innerText(), 'corn');
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(), draft);
        assert.doesNotMatch(await corn.innerText(), /ground cumin|frozen/);
        assert.match(await collapsed.innerText(), /2\s*cups\s*corn.*fresh/is);
        await collapsed.locator('.recipe-task-text').nth(1).press('Space');
        assert.deepEqual(await checked(), [false,true,false]);
        await render('3x');
        assert.match(await collapsed.innerText(), /3\s*cups\s*corn/);
        assert.deepEqual(await checked(), [false,true,false]);

        const switchToOther = async () => {
            await summary.click();
            assert(await selection.isVisible());
            assert(await collapsed.isVisible());
            assert.equal(await corn.locator('input[type=radio], .recipe-preview-choice-title, .recipe-preview-option-selected').count(),0);
            const swap = corn.locator('[data-preview-swap]');
            assert.equal(await swap.count(), 1);
            assert.equal(await corn.locator('details .recipe-task-check').count(), 0);
            const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
            await swap.click();
            assert((await response).ok());
            await ready();
            assert.equal(await summary.getAttribute('aria-expanded'), 'false');
            assert(await summary.evaluate(node => node === document.activeElement));
            await collapsed.waitFor();
        };
        await switchToOther();
        assert.equal(await selection.innerText(), 'frozen corn');
        assert.doesNotMatch(await corn.innerText(), /fresh|cumin/);
        assert.deepEqual(await checked(), [false,false]);
        await checks.first().check();
        await switchToOther();
        assert.deepEqual(await checked(), [false,false,false]);
        await switchToOther();
        assert.deepEqual(await checked(), [false,false]);
        await checks.first().check();

        await page.evaluate(() => window.dispatchEvent(new Event('beforeprint')));
        assert.equal(await collapsed.locator('.recipe-task-check').count(), 2);
        await page.evaluate(() => window.dispatchEvent(new Event('afterprint')));
        assert.equal(await collapsed.locator('.recipe-task-check').count(), 2);
        assert.deepEqual(await checked(), [true,false]);
        await click('Preview Options', preview.locator('.recipe-preview-heading'));
        await preview.locator('[data-preview-option=print_bundle_info]').uncheck();
        await click('Collapse preview options');
        assert(await selection.isVisible());
        await page.emulateMedia({media:'print'});
        assert.equal(await selection.isVisible(), false);
        await page.emulateMedia({media:'screen'});
        assert(await selection.isVisible());
        assert.equal(saves, 0);
    """)


def test_quick_add_choice_group_saves_and_reopens_in_both_editors(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(8000);
        const add = preview.getByRole('button',{name:'Add choice group'});
        const option = i => dialog.locator('[data-choice-option]').nth(i);
        const field = (key, i) => dialog.locator('[data-choice-field=' + key + ']').nth(i);
        const list = preview.locator('.recipe-preview-choice-group').last();
        const selected = list.locator('.recipe-preview-selection');
        const scroll = () => page.locator('#appContent').evaluate(el => el.scrollTop);
        await add.scrollIntoViewIfNeeded();
        const before = await scroll();
        await add.click();
        assert.equal(await dialog.locator('[data-choice-option]').count(),2);
        assert.equal(await dialog.locator('.bundle-fields:visible').count(),2);
        await click('Done',dialog);
        assert.match(await dialog.getByRole('alert').innerText(), /choice group name/i);
        await dialog.locator('[data-choice-label]').fill('Cornmeal blend');
        await click('Done',dialog);
        assert.match(await dialog.getByRole('alert').innerText(), /ingredient a name/);
        await option(0).locator('[data-choice-option-label]').fill('Plain');
        await field('ingredient',0).fill('white corn');
        const match = dialog.getByRole('option',{name:/white cornmeal/i});
        await match.waitFor();
        const id = await match.getAttribute('data-master-ingredient-id');
        await match.click();
        assert.equal(await field('ingredient',0).inputValue(),'white cornmeal');
        const thumbnail = option(0).locator('.bundle-line .recipe-choice-image img');
        await thumbnail.waitFor();
        await thumbnail.evaluate(image => image.decode());
        await thumbnail.press('Enter');
        const enlarged = dialog.locator('#recipeImageLightbox.open');
        assert.equal(await enlarged.locator('h2 span').innerText(), 'white cornmeal');
        await enlarged.locator('[data-in]').click();
        assert.equal(await enlarged.locator('output').innerText(), '150%');
        await page.keyboard.press('Escape');
        assert(await thumbnail.evaluate(el => el === document.activeElement));
        assert.equal(await field('ingredient',0).inputValue(),'white cornmeal');
        assert(await option(0).getByRole('button',{name:'Open master ingredient'}).isVisible());
        await field('quantity',0).fill('1/2');
        await field('unit',0).fill('cup');
        await option(1).locator('[data-choice-option-label]').fill('Sweetened');
        await field('ingredient',1).fill('yellow cornmeal');
        await field('quantity',1).fill('1');
        await field('unit',1).fill('cup');
        await click('Add ingredient',option(1));
        assert(await field('ingredient',2).evaluate(el => el === document.activeElement));
        await field('ingredient',2).fill('honey');
        await field('quantity',2).fill('2');
        await field('unit',2).fill('teaspoon');
        await field('preparation',2).fill('warmed');
        await field('optional',2).check();
        await option(1).locator('[data-choice-default]').check();
        await click('Add bundle',dialog);
        assert(await option(2).locator('[data-choice-option-label]').evaluate(el => el === document.activeElement));
        assert(await field('ingredient',3).isVisible());
        await click('Remove bundle',option(2));
        assert(await thumbnail.isVisible());
        assert.equal(await snapshot(),draft);
        await render('Done',dialog);
        assert.equal(saves,0);
        assert.match(await list.locator('summary').innerText(),/^Sweetened\s+Swap$/);
        assert.equal(await list.locator('[role=radiogroup]').getAttribute('aria-label'),'Choose one bundle for Cornmeal blend');
        assert.equal(await list.locator('details[open] .recipe-preview-choice-option:visible').count(),2);
        assert.match(await page.locator('#recipeQuantityUpdateOverlay').innerText(),
            /Created 2 ingredient bundles\. Sweetened selected as default\./);
        const active = list.locator('[data-selected=true]');
        assert.match(await active.innerText(),/yellow cornmeal.*honey.*Optional.*warmed/s);
        assert.doesNotMatch(await active.innerText(),/white cornmeal/);
        const visible = await list.evaluate(el => {
            const bounds = el.getBoundingClientRect();
            const top = document.querySelector('.recipe-preview-heading').getBoundingClientRect().bottom;
            return {top:bounds.top, bottom:bounds.bottom, edge:top, height:innerHeight};
        });
        assert(visible.top >= visible.edge - 1 && visible.bottom <= visible.height + 1);
        assert((await scroll()) >= before - 1);
        const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
        await list.locator('[data-preview-choice-option]').first().check();
        assert((await response).ok());
        await ready();
        assert.equal(await list.locator('details[open]').count(),1);
        assert.match(await list.locator('summary').innerText(),/^Plain\s+Swap$/);
        await list.locator('summary').click();
        assert(await selected.isHidden());
        assert.match(await list.locator(':scope > ul').innerText(),/1\s*cup\s*white cornmeal/);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        assert.equal(await add.count(),0);
        await page.reload();
        await ready();
        assert.equal(await list.locator('summary').getAttribute('aria-label'),'Swap Plain');
        assert.equal(await selected.count(),0);
        assert.match(await list.locator(':scope > ul').innerText(),/white cornmeal/);
        await click('Back to Editor');
        await page.locator('[data-recipe-edit-tab=ingredients]').click();
        const choice = await page.evaluate(() => collectRecipeIngredientRows().at(-1));
        assert.equal(choice.substitutions[0].ingredient_id,id);
        await page.evaluate(() => setRecipeEditIngredientView('choices',{persist:false}));
        const article = page.locator('#recipeEditIngredientViewChoices .recipe-choice-group').last();
        assert.match(await article.innerText(),/Cornmeal blend.*Plain.*white cornmeal.*Sweetened.*honey/s);
    """, master_ingredients=[
        {'ingredient':'white cornmeal', 'ingredient_image_url':'/static/test-white.png', 'store_section':'Produce'},
        'yellow cornmeal',
    ])
    assert len(saved['ingredients']) == 11
    choice = ingredient_requirement(saved['ingredients'][-1], 10)
    assert choice['default_option_id'] == choice['options'][0]['id']
    assert choice['options'][1]['items'][1]['optional']
    assert choice['options'][1]['items'][1]['preparation'] == 'warmed'
    assert saved['description'] == 'Earlier editor draft'


def test_quick_new_choice_reveals_details_without_changing_combined_preference(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(8000);
        const groups = preview.locator('details[data-preview-choice]');
        const combined = preview.locator('[data-ingredient-view=combined]');
        const preference = () => page.evaluate(() => integratedRecipePreview.options.combine_ingredients);
        const expanded = () => groups.evaluateAll(items => items.map(el => el.open));
        await groups.first().locator('summary').click();
        assert.deepEqual(await expanded(), [true,false]);
        await click('Combined');
        await click('Add choice group');
        await dialog.locator('[data-choice-label]').fill('Soup base');
        await click('Add option',dialog);
        const field = dialog.locator('[data-choice-field=ingredient]');
        await field.nth(0).fill('fish broth');
        await field.nth(1).fill('water');
        await field.nth(2).fill('vegetable broth');
        await render('Done',dialog);
        assert.equal(await preference(), true);
        assert.equal(await combined.getAttribute('aria-pressed'), 'false');
        assert.deepEqual(await expanded(), [true,false,true]);
        assert.equal(await groups.last().locator('.recipe-preview-choice-option:visible').count(), 3);
        assert.match(await page.locator('#recipeQuantityUpdateOverlay').innerText(),
            /Created 3 ingredient choices\. Fish broth selected as default/);
        await render('Undo');
        assert.equal(await combined.getAttribute('aria-pressed'), 'true');
        assert.equal(await snapshot(), draft);
        await render('Redo');
        assert.deepEqual(await expanded(), [true,false,true]);
        await groups.last().locator('summary').click();
        await click('Edit ingredient', groups.last().locator('..'));
        await render('Done',dialog);
        assert.deepEqual(await expanded(), [true,false,false]);
        await click('Combined');
        assert.equal(await combined.getAttribute('aria-pressed'), 'true');
        assert.equal(await preference(), true);
        assert.equal(saves,0);
    """)


def test_quick_add_choice_group_cancel_preserves_draft_and_phone_position(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(7000);
        const add = preview.getByRole('button',{name:'Add choice group'});
        const standard = preview.getByRole('button',{name:'Add ingredient',exact:true});
        await click('Edit ingredient',row('ingredient'));
        await dialog.locator('[name=quantity]').fill('5');
        await render('Done',dialog);
        const earlier = await snapshot();
        for (const width of [320,390]) {
            await page.setViewportSize({width,height:844});
            await add.evaluate(el => el.scrollIntoView({block:'center',behavior:'instant'}));
            const a = await standard.boundingBox(), b = await add.boundingBox();
            assert(a.height >= 44 && b.height >= 44 && b.x+b.width <= width);
            if (width === 390) assert(a.y === b.y && b.x >= a.x+a.width+8);
            const scroll = () => page.locator('#appContent').evaluate(el => el.scrollTop);
            const before = await scroll();
            await add.click();
            assert(await dialog.locator('.quick-fields').evaluate(el => el.scrollWidth <= el.clientWidth));
            await dialog.locator('[data-choice-label]').fill('Temporary group');
            await click(width === 320 ? 'Cancel' : 'Close',dialog);
            await dialog.waitFor({state:'hidden'});
            assert(await add.evaluate(el => document.activeElement === el));
            assert.equal(await scroll(),before);
            assert.deepEqual(await snapshot(),earlier);
        }
        await add.click();
        await dialog.locator('[data-choice-label]').fill('Sweetener');
        await dialog.locator('[data-choice-field=ingredient]').first().fill('honey');
        await dialog.locator('[data-choice-field=ingredient]').last().fill('sugar');
        await dialog.locator('h2').click();
        await render('Done',dialog);
        const added = row('ingredient',10);
        assert.equal(await added.locator('summary').getAttribute('aria-label'), 'Swap honey');
        await click('Edit ingredient',added);
        assert.equal(await dialog.locator('[data-choice-label]').inputValue(),'Sweetener');
        await click('Cancel',dialog);
        await render('Cancel',preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(),draft);
        assert.equal(await add.count(),0);
        assert.equal(saves,0);
    """)


def test_compact_choice_edit_reorder_validate_and_discard(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        page.setDefaultTimeout(10000);
        const card = i => dialog.locator('[data-choice-option]').nth(i);
        const item = (i,j) => card(i).locator('[data-choice-component]').nth(j);
        const toggle = (i,j) => item(i,j).locator('.bundle-summary');
        const field = (i,j,key) => item(i,j).locator('[data-choice-field='+key+']');
        const edit = () => click('Edit ingredient',row('ingredient',9));
        await edit();
        assert.equal(await dialog.locator('.bundle-summary[aria-expanded=false]').count(),5);
        assert.equal(await dialog.locator('.bundle-fields:visible').count(),0);
        assert.match(await toggle(0,0).innerText(), /1 cup corn\s*fresh/);
        await card(0).locator('.bundle-name').click();
        const name = card(0).locator('[data-choice-option-label]');
        await name.fill('Fresh mix');
        await name.press('Enter');
        assert.equal(await card(0).locator('.bundle-name').innerText(),'Fresh mix');
        await toggle(0,1).press('Enter');
        const qty = field(0,1,'quantity');
        await qty.fill('1//2');
        await toggle(0,1).click();
        await click('Done',dialog);
        assert(await qty.evaluate(el => document.activeElement === el));
        assert.match(await dialog.getByRole('alert').innerText(),/valid quantity/);
        await qty.fill('1/2');
        await field(0,1,'unit').fill('teaspoon');
        await field(0,1,'preparation').fill('ground');
        await field(0,1,'notes').fill('toast first');
        await field(0,1,'optional').check();
        await toggle(0,1).click();
        assert.match(await toggle(0,1).innerText(), /1\/2 teaspoon cumin\s*ground\s*Optional/);
        await toggle(0,0).click();
        await click('Move ingredient up',item(0,1));
        assert.equal(await toggle(0,0).getAttribute('aria-expanded'),'false');
        assert.equal(await toggle(0,1).getAttribute('aria-expanded'),'true');
        await card(1).locator('[data-choice-default]').check();
        await click('Move bundle down',card(0));
        assert(await card(0).locator('[data-choice-default]').isChecked());
        assert.equal(await toggle(1,1).getAttribute('aria-expanded'),'true');
        await toggle(1,0).click();
        assert.equal(await field(1,0,'notes').inputValue(),'toast first');
        assert(await field(1,0,'optional').isChecked());
        await click('Remove ingredient',item(1,2));
        assert.equal(await card(1).locator('.bundle-summary').count(),2);
        assert.equal(await snapshot(), draft);
        await render('Done',dialog);
        assert.equal(saves,0);
        await edit();
        assert(await card(0).locator('[data-choice-default]').isChecked());
        assert.equal(await card(1).locator('.bundle-name').innerText(),'Fresh mix');
        assert.match(await toggle(1,0).innerText(), /1\/2 teaspoon cumin\s*ground\s*Optional/);
        await click('Cancel',dialog);
        await dialog.waitFor({state:'hidden'});
        const before = await snapshot();
        for (const action of ['Cancel','Close','Escape']) {
            await edit();
            await toggle(1,0).click();
            await field(1,0,'quantity').fill('8');
            await card(1).locator('[data-choice-default]').check();
            if (action === 'Escape') await page.keyboard.press('Escape');
            else await click(action,dialog);
            await dialog.waitFor({state:'hidden'});
            assert.equal(await snapshot(),before);
        }
        await render('Cancel',preview.locator('.recipe-preview-heading'));
        assert.equal(await snapshot(),draft);
        assert.equal(saves,0);
    """)


def test_preview_quick_edit_bundles(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, BUNDLES)
    butter, corn = (ingredient_requirement(saved["ingredients"][i], i) for i in (7, 9))
    assert butter["options"][0]["label"] == "Baking blend"
    assert butter["default_option_id"] == butter["options"][0]["id"]
    assert butter["options"][1]["id"] == "original:requirement-e919369467e87fe1"
    assert butter["options"][1]["items"][0]["quantity"] == "1/4"
    selected = resolve_ingredient_requirements([saved["ingredients"][7]], require_all=True)["items"]
    assert [item["ingredient"] for item in selected] == ["egg", "unsalted butter"]
    assert selected[0]["quantity"] == "4"
    assert selected[0]["optional"]
    assert selected[0]["preparation"] == "beaten"
    assert selected[0]["notes"] == "room temperature"
    assert butter["options"][2]["label"] == "Oil"
    assert butter["options"][2]["items"][0]["ingredient"] == "olive oil"
    assert butter["options"][2]["items"][0]["quantity"] == "3"
    assert butter["options"][2]["items"][0]["unit"] == "tablespoon"
    assert not butter["options"][2]["items"][0]["optional"]
    assert [item["ingredient"] for item in corn["options"][0]["items"]] == ["onion", "corn"]


def test_nutrition_toggle_keeps_reading_position(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, NUTRITION_CONTROLS + r"""
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        await render('1x');
        await click('Larger text');
        const check = preview.locator('.recipe-preview-equipment .recipe-task-check').first();
        const choice = preview.locator('details[data-preview-choice]').first();
        await check.check();
        await choice.locator('summary').click();
        const frames = () => page.evaluate(() => new Promise(resolve =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
        for (const width of [390, 1440]) {
            await page.setViewportSize({width, height: 844});
            await section.evaluate(el => {
                el.closest('#appContent').scrollTop += el.getBoundingClientRect().top - 260;
            });
            await frames();
            // Sample during the update too. A jump followed by scroll restoration is visible.
            const reading = await section.evaluateHandle(el => {
                const panel = el.closest('#appContent');
                const heading = el.querySelector('h2');
                const top = panel.scrollTop, y = heading.getBoundingClientRect().top;
                let movement = 0, frame;
                function sample() {
                    movement = Math.max(movement, Math.abs(panel.scrollTop - top),
                        Math.abs(heading.getBoundingClientRect().top - y));
                    frame = requestAnimationFrame(sample);
                }
                sample();
                return () => {
                    cancelAnimationFrame(frame);
                    return {top, movement, mounted: heading.isConnected};
                };
            });
            for (let i = 0; i < 6; ++i) {
                const mode = i % 2 ? 'Per serving' : 'Whole recipe';
                const button = section.getByRole('button', {name:mode, exact:true});
                const bounds = await button.boundingBox();
                const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
                // Activate at the current position without Playwright scrolling the button into view.
                await page.mouse.click(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
                assert((await response).ok());
                await ready();
                await frames();
                assert.equal(await button.getAttribute('aria-pressed'), 'true');
                assert(await button.evaluate(el => document.activeElement === el));
                assert.equal(await value('Calories'), i % 2 ? '240 kcal' : '2880 kcal');
            }
            const result = await reading.evaluate(stop => stop());
            assert(result.top > 0 && result.mounted && result.movement <= 1, JSON.stringify(result));
            assert(await check.isChecked());
            assert(await choice.evaluate(el => el.open));
        }
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """, nutrition={
        "serving_basis": "per serving", "calories": "240 kcal", "protein": "4 g", "sodium": "330 mg",
    })


def test_delayed_nutrition_toggle_respects_newer_actions(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, NUTRITION_CONTROLS + r"""
        await page.setViewportSize({width: 393, height: 852});
        const panel = page.locator('#appContent');
        const holdToggle = async () => {
            let intercept;
            const pending = new Promise(resolve => { intercept = resolve; });
            await page.route('**/api/recipe_preview', intercept, {times:1});
            await click('Whole recipe', section);
            return pending;
        };

        // A later tap supersedes the first request, even if it selects the original mode.
        const stale = await holdToggle();
        await render('Per serving', section);
        await stale.abort().catch(() => {}); // The browser may already have aborted it.
        assert.equal(await value('Protein'), '4 g');
        assert.equal(await section.locator('[aria-pressed=true]').innerText(), 'Per serving');

        // Opening a new input during a slow request must not discard the draft.
        const editing = await holdToggle();
        await click('Edit Protein');
        await amount.fill('4.75');
        await editing.continue();
        await ready();
        assert.equal(await amount.inputValue(), '4.75');
        assert(await amount.evaluate(el => document.activeElement === el));

        // Finish the draft with the toggle, then continue reading while totals load.
        const reading = await holdToggle();
        const top = await panel.evaluate(el => {
            el.scrollTop += 125;
            return el.scrollTop;
        });
        await reading.continue();
        await ready();
        // START doubles the 12-serving recipe. Both output modes use the scaled yield.
        assert.equal(await value('Protein'), '114 g');
        assert.match(await section.locator('.recipe-preview-print-nutrition').textContent(), /Protein: 114 g/);
        assert.equal(await panel.evaluate(el => el.scrollTop), top);
        assert.equal(await section.getByRole('button', {name:'Edit Protein'}).count(), 1);
        assert.equal(await section.getByRole('button', {name:'Add nutrient', exact:true}).count(), 1);
        assert.equal(saves, 0);
    """, nutrition={"serving_basis": "per serving", "protein": "4 g", "sodium": "330 mg"})


def test_stacked_nutrition_cards_share_value_column(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, NUTRITION_CONTROLS + r"""
        const groups = section.locator('.recipe-preview-nutrient-group');
        const valueEdge = async () => {
            // Measure the text itself, excluding Quick Edit's action buttons.
            const edges = await groups.locator('dd:not(:has(form))').evaluateAll(cells => cells.map(cell => {
                const range = document.createRange();
                range.selectNodeContents(cell.querySelector('span') || cell);
                return range.getBoundingClientRect().right;
            }));
            assert(edges.length >= 3);
            assert(Math.max(...edges) - Math.min(...edges) <= 1, 'Amount positions: ' + edges);
            assert(await groups.evaluateAll(cards => cards.every(card => card.scrollWidth <= card.clientWidth)));
            return edges[0];
        };
        const phoneWidths = [320, 375, 390, 393, 430];
        for (const width of phoneWidths) {
            await page.setViewportSize({width, height: 844});
            const edge = await valueEdge();
            for (const label of ['Saturated fat', 'Sodium']) {
                await click('Edit ' + label);
                assert(await amount.isVisible());
                assert(Math.abs(await valueEdge() - edge) <= 1);
                await amount.press('Escape');
            }
        }
        await render('Cancel', preview.locator('.recipe-preview-heading'));
        // Without the edit tools, leave 10–15% of the card to the right of the amounts.
        for (const mode of ['Per serving', 'Whole recipe']) {
            if (mode === 'Whole recipe') await render(mode);
            for (const width of phoneWidths) {
                await page.setViewportSize({width, height: 844});
                const edge = await valueEdge();
                const card = await groups.first().boundingBox();
                const position = (edge - card.x) / card.width;
                assert(position >= 0.85 && position <= 0.90, mode + ' at ' + width + 'px: ' + position);
            }
        }
    """, nutrition={
        "serving_basis": "per serving", "saturated_fat": "7 g", "sugar": "10 g",
        "sodium": "330 mg", "trans_fat": "0.3 g",
    })


def test_quick_nutrition_round_trip(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, NUTRITION, {
        "serving_basis": "per serving", "calories": "240 kcal", "carbohydrates": "32 g", "protein": "4 g",
        "fat": "12 g", "sodium": "330 mg", "saturated_fat": "7 g", "sugar": 0,
        "_row_metadata": {"calories": {"nutrition_id": "energy-row", "origin": "imported"}},
        "other": [{"label": "My custom amount", "value": "0.123456789123456 mg", "id": "other-1"}],
    })["nutrition"]
    assert saved["serving_basis"] == "per serving"
    assert saved["calories"] == "260 kcal"
    assert saved["protein"] == "6.25 g"
    assert saved["carbohydrates"] == "30 g"
    assert saved["fat"] == "11.5 g"
    assert saved["sugar"] == "0"
    assert saved["sodium"] == "0.31 g"
    assert "saturated_fat" not in saved
    assert saved["_row_metadata"]["calories"]["nutrition_id"] == "energy-row"
    assert saved["_row_metadata"]["calories"]["origin"] == "imported"
    extra = {item["label"]: item for item in saved["other"]}
    assert extra["My custom amount"]["id"] == "other-1"
    assert extra["My custom amount"]["value"] == "0.123456789123456 mg"
    assert extra["Custom mineral"]["value"] == "5 mg"
    assert extra["Custom mineral"]["nutrition_group"] == "Vitamins & minerals"


def test_quick_nutrition_empty_and_whole_recipe_basis(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, EMPTY_NUTRITION)["nutrition"]
    assert saved["serving_basis"] == "whole recipe"
    assert saved["calories"] == "3000 kcal"
    assert saved["fiber"] == "0.6 g"


def test_quick_nutrition_manual_recipe(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, MANUAL_NUTRITION, url="manual://quick-edit")["nutrition"]
    assert saved["calories"] == "240 kcal"
    assert saved["protein"] == "0 g"
    assert "fat" not in saved


BROWSER_SETUP = r"""
const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const {hasTouch} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
        const page = await browser.newPage({viewport: {width: 1440, height: 950}, hasTouch});
        const base = process.argv[2], errors = [];
        let saves = 0;
        page.on('pageerror', error => errors.push(error.message));
        await page.route('**/*', route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            if (origin !== base) return route.abort();
            if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
            if (pathname === '/api/account/recipe-pdf-preferences' && request.method() === 'PATCH') return route.continue();
            // Allow only read-only operations. Link confirmation and creation must never fire on preview.
            if (request.method() === 'POST' && (pathname === '/api/recipe_preview/related' ||
                pathname === '/api/recipe_preview/related/membership' ||
                (pathname === '/api/master-data/ingredients/links' && request.postDataJSON().action === 'resolve') ||
                (pathname === '/api/recipe_preview/food-review' && request.postDataJSON().ai !== true))) {
                return route.continue();
            }
            if (request.method() !== 'GET' && !['/api/recipe_preview','/api/food_rules/ingredients','/pdfs/publication/link'].includes(pathname)) {
                if (pathname === '/api/recipe') saves++;
                else {
                    errors.push('Unexpected write: ' + pathname);
                    return route.abort();
                }
            }
            return route.continue();
        });
        const preview = page.locator('#recipePreviewPage');
        const dialog = page.locator('dialog.preview-edit-dialog[open]');
        const row = (kind, n = 0) => preview.locator('[data-quick-kind="' + kind + '"]').nth(n);
        const click = async (name, root = preview) => {
            if (['Undo','Redo'].includes(name) && !await root.getByRole('button',{name,exact:true}).count()) {
                const step = page.locator('[data-history-step='+name.toLowerCase()+']');
                if (await step.isVisible()) return step.click();
                await page.locator('[data-history-toggle]').click();
                return page.locator('.eh-list > div').filter({hasText:name+' ·'}).locator('button').first().click();
            }
            return root.getByRole('button', {name, exact: true}).click();
        };
        const coverOptions = preview.getByRole('button',{name:'Recipe image options'});
        const coverMenu = preview.locator('#recipePhotoMenu');
        const coverAction = async name => {
            await coverOptions.click();
            await coverMenu.getByRole('menuitem',{name,exact:true}).click();
        };
        const generatePreview = async root => {
            await page.route(base+'/api/recipe_preview/generate-image', route => route.fulfill({json:{
                ok:true, proof:'test', image:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
            }}), {times:1});
            await click('Generate Image',root);
            await click('Use Image',root);
        };
        // A full reload waits for the Flask session, recipe, PDF preferences and projection.
        const ready = () => preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor({timeout:30000});
        const render = async (name, root) => {
            const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
            await click(name, root);
            assert((await response).ok());
            await ready();
        };
        const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
        const openPdf = async (source = page) => {
            const button = source.getByRole('button', {name:'Preview PDF', exact:true});
            if (!await button.isVisible()) await source.locator('[data-preview-action=options]').click();
            const [tab] = await Promise.all([source.waitForEvent('popup', {timeout:6000}), button.click()]);
            await tab.waitForURL(/^blob:/, {waitUntil:'commit', timeout:8000});
            await source.locator('.recipe-pdf-status').filter({hasText:'PDF opened in a new tab'}).waitFor({timeout:6000});
            assert(await button.isEnabled());
            await tab.close();
        };
"""

START = BROWSER_SETUP + r"""
        await page.goto(base + '/test-quick-edit#recipe-editor');
        await page.locator('#recipeEditIngredientCount').filter({hasText: /\(10\)/}).waitFor();
        await page.locator('[data-recipe-edit-tab="recipeinformation"]').click();
        await page.locator('#recipeEditDescription').fill('Earlier editor draft');
        const draft = await snapshot();
        await render('Preview Recipe', page);
        await render('2x');
        await render('Quick Edit');
        assert.equal(await preview.locator('#recipePreviewScale').inputValue(), '2');
"""

SCENARIO = r"""
        const equipment = row('equipment');
        await equipment.locator('.recipe-task-text > span').click();
        await dialog.getByRole('combobox',{name:'Equipment',exact:true}).fill('Test oven');
        await render('Done',dialog);
        assert.equal(await equipment.locator('.recipe-task-check').isChecked(), false);
        await row('ingredient').locator('.recipe-task-text').click();
        await click('Cancel', dialog);
        assert.equal(await row('ingredient').locator('.recipe-task-check').isChecked(), false);
        await click('Edit ingredient', row('ingredient', 7));
        await dialog.locator('.bundle-summary').first().click();
        await dialog.locator('[data-choice-field=ingredient]').first().fill('alternate butter');
        await render('Done', dialog);
        await coverAction('Generate image with AI');
        assert.equal(await dialog.locator('[name=mode]').inputValue(),'generate');
        await generatePreview(dialog);
        await render('Done', dialog);
        await click('Edit Prep Time');
        await preview.locator('[data-summary-input="recipeEditPrepTime"]').fill('8');
        await render('Done');
        await page.setViewportSize({width: 390, height: 844});
        assert(await preview.evaluate(el => el.scrollWidth <= el.clientWidth));
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
        assert.equal(await preview.locator('[data-preview-scale="2"]').getAttribute('aria-pressed'), 'true');

        await page.setViewportSize({width: 1912, height: 914});
        await page.locator('#notificationBell').click();
        await page.locator('#notificationPopover').waitFor();
        await render('Quick Edit');
        await click('Edit Recipe title');
        const title = preview.getByLabel('Recipe title', {exact: true});
        await title.fill('Updated spoon bread');
        await title.press('Enter');
        await click('Edit ingredient', row('ingredient'));
        await dialog.locator('[name=quantity]').fill('1/2');
        await render('Done', dialog);
        await click('Edit step', row('step'));
        await dialog.getByLabel('whisk', {exact:true}).check();
        await dialog.getByLabel('yellow cornmeal', {exact:true}).check();
        await render('Done', dialog);
        await render('Move step down', row('step'));
        await preview.locator('[data-preview-notes] summary').click();
        await click('Add note section');
        await preview.locator('[data-preview-note-field=items]').last().fill('Serve warm.');
        await page.emulateMedia({media: 'print'});
        assert.equal(await preview.locator('.quick-action:visible').count(), 0);
        await page.emulateMedia({media: 'screen'});
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert.equal(new URL(page.url()).hash, '#recipe-preview');
        assert.match(await preview.locator('.recipe-preview-ingredients li').first().innerText(), /^1\s+cup/);
        await page.reload();
        await ready();
        assert.equal(await preview.locator('h1').innerText(), 'Updated spoon bread');
        assert.match(await preview.locator('.recipe-preview-ingredients li').first().innerText(), /^1\/2/);
        await render('Quick Edit');
        await click('Edit Recipe title');
        await title.fill('Back test');
        await title.press('Enter');
        await click('Back to Editor');
        await click('Continue Editing', page.locator('.recipe-guard-dialog[open]'));
        assert(await preview.isVisible());
        await click('Back to Editor');
        await click('Discard Changes', page.locator('.recipe-guard-dialog[open]'));
        await preview.waitFor({state:'detached'});
        assert.equal(await page.locator('#recipeEditDisplayName').inputValue(), 'Updated spoon bread');
"""

STEP_DRAFT = r"""
        page.setDefaultTimeout(8000);
        await click('Add step');
        const step = page.locator('.step-dialog[open]');
        const nested = page.locator('dialog.preview-edit-dialog[open]:not(.step-dialog)');
        const check = name => step.getByRole('checkbox',{name,exact:true});
        const field = name => step.locator('[name="'+name+'"]');
        assert.equal(await step.locator('h2').innerText(),'Step 3 Details');
        await step.locator('.step-thumbnail img').first().waitFor();
        assert(await step.locator('.step-thumbnail img').first().evaluate(img=>img.naturalWidth>0));
        await field('instruction').fill('Whisk eggs, flour and milk. Bake at 350 degrees Fahrenheit for 10 minutes.');
        await click('Add Ingredient',step);
        await nested.locator('[name=ingredient]').fill('rice flour');
        await click('Done',nested);
        await check('rice flour').uncheck();
        await click('Detect Step Details',step);
        await click('Accept All',step);
        assert(await check('egg').isChecked());
        assert.equal(await check('all-purpose flour').isChecked(),false);
        assert.equal(await check('rice flour').isChecked(),false);
        assert.equal(await field('temperature').inputValue(),'350');
        assert.equal(await field('time').inputValue(),'10');
        await field('timeUnit').selectOption('sec');
        assert.equal(await field('time').inputValue(),'600');
        await click('Detect Step Details',step);
        await click('Use rice flour',step);
        await click('Add milk',step);
        assert.equal(await nested.locator('[name=quantity]').inputValue(),'');
        await click('Done',nested);
        await render('Done',step);
        const added = row('step',2);
        assert.match(await added.innerText(), /egg, rice flour, milk/);
        await render('Move ingredient down',row('ingredient',0));
        assert.match(await added.innerText(), /egg, rice flour, milk/);
        await click('Edit step temperature',added);
        const inline = added.locator('.step-inline-editor');
        await inline.locator('[name=temperature]').fill('400');
        await click('Confirm step temperature',added);
        assert.match(await added.innerText(),/400°F/);
        page.once('dialog',d=>d.accept());
        await render('Delete equipment',row('equipment',1));
        assert.match(await added.innerText(),/Add equipment/);
        await render('Cancel');
        assert.equal(await snapshot(),draft);
        assert.equal(saves,0);
"""

STEP_DETAILS = r"""
        page.setDefaultTimeout(8000);
        const modal = page.locator('dialog.step-dialog[open]');
        const nested = page.locator('dialog.preview-edit-dialog[open]:not(.step-dialog)');
        const check = name => modal.getByRole('checkbox',{name,exact:true});
        const measure = key => modal.locator('[name="'+key+'"]');
        const edit = (n=0) => click('Edit step',row('step',n));
        const detect = () => click('Detect Step Details',modal);
        await edit();
        assert.equal(await modal.locator('h2').innerText(),'Step 1 Details');
        const text = await measure('instruction').inputValue();
        assert(await check('oven').isChecked());
        assert.equal(await modal.locator('[name=ingredients_used]').count(),10);
        assert.match(await modal.innerText(),/3\/4 cup/);
        assert.match(await modal.innerText(),/Ingredient choice/);
        for (const width of [1920,820,390,320,1440]) {
            await page.setViewportSize({width,height:900});
            assert(await modal.evaluate(el=>el.scrollWidth <= el.clientWidth && el.querySelector('footer').getBoundingClientRect().bottom <= innerHeight));
        }
        await measure('temperature').fill('375');
        await detect();
        await click('Accept All',modal);
        assert.equal(await measure('temperature').inputValue(),'375');
        await click('Replace Temperature',modal);
        assert.equal(await measure('temperature').inputValue(),'350');
        await measure('temperatureUnit').selectOption('°C');
        assert(Math.abs(Number(await measure('temperature').inputValue())-176.67)<0.01);
        await measure('temperatureUnit').selectOption('°F');
        assert.equal(await measure('temperature').inputValue(),'350');
        await click('Add Ingredient',modal);
        await nested.locator('[name=ingredient]').fill('vanilla');
        await click('Done',nested);
        assert(await check('vanilla').isChecked());
        await click('Cancel',modal);
        assert.equal(await snapshot(),draft);
        await edit();
        await measure('instruction').fill('Discard with Escape');
        await measure('instruction').press('Escape');
        await modal.waitFor({state:'hidden'});
        await edit();
        assert.equal(await measure('instruction').inputValue(),text);
        await click('Close',modal);
        assert.equal(await snapshot(),draft);
        await edit();
        await detect();
        await click('Accept butter',modal);
        assert(await check('butter').isChecked());
        await click('Accept All',modal);
        assert.equal(await measure('time').inputValue(),'');
        assert.equal(await measure('section').inputValue(),'Preparation');
        assert.equal(await modal.locator('[name=ingredients_used]:checked').count(),6);
        assert.equal(await modal.locator('[name=equipment_used]:checked').count(),3);
        assert.equal(await check('baking dish').count(),0);
        await click('Add baking dish',modal);
        assert.equal(await nested.getByRole('combobox',{name:'Equipment',exact:true}).inputValue(),'baking dish');
        await click('Done',nested);
        assert(await check('baking dish').isChecked());
        await render('Done',modal);
        assert.match(await row('step').innerText(),/350°F/);
        await click('Edit step section',row('step'));
        await row('step').locator('[name=section]').fill('Prep the pan');
        await row('step').locator('[name=section]').press('Enter');
        await click('Edit step time',row('step'));
        await row('step').locator('[name=time]').fill('5');
        await row('step').locator('[name=time]').press('Escape');
        await click('Edit step ingredients',row('step'));
        await dialog.getByRole('searchbox').fill('egg');
        await click('Select All',dialog);
        assert.equal(await dialog.locator('[name=ingredients_used]:checked').count(),7);
        await click('Clear All',dialog);
        await render('Done',dialog);
        await edit(1);
        await detect();
        await click('Accept All',modal);
        assert.equal(await measure('section').inputValue(),'Finish');
        assert.equal(await measure('time').inputValue(),'36–40');
        await click('Dismiss All',modal);
        await render('Done',modal);
        await render('Move step down',row('step'));
        await page.emulateMedia({media:'print'});
        assert.equal(await preview.locator('.step-quick-details:visible').count(),0);
        assert.match(await row('step',1).innerText(), /350°F/);
        await page.emulateMedia({media:'screen'});
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        await page.reload();
        await ready();
        assert.match(await preview.locator('.recipe-preview-instructions').innerText(),/Prep the pan/);
        assert.equal(await preview.locator('.step-quick-details').count(),0);
        await render('Quick Edit');
        await edit(1);
        assert(await check('baking dish').isChecked());
        assert(await check('yellow cornmeal').isChecked());
        await click('Cancel',modal);
        await render('Cancel');
"""


NUTRITION_CONTROLS = r"""
        page.setDefaultTimeout(10000);
        const section = preview.locator('.recipe-preview-nutrition');
        const form = section.locator('.quick-nutrient-editor');
        const amount = form.locator('[name=amount]');
        const tile = label => section.locator('.recipe-preview-nutrient-grid > div').filter({hasText:label});
        const value = label => tile(label).locator('strong').innerText();
        const setAmount = async (label, number, unit) => {
            await click('Edit ' + label);
            await amount.fill(number);
            if (unit) await form.locator('select').selectOption(unit);
            await Promise.all([page.waitForResponse(r => r.url() === base + '/api/recipe_preview'), amount.press('Enter')]);
            await ready();
        };
        const commit = async () => {
            await click('Save Changes');
            await click('Save Without PDF', page);
            await preview.locator('[data-preview-action="edit"]:visible').waitFor();
            await ready();
            assert.equal(saves, 1);
            assert.equal(await section.locator('.quick-action').count(), 0);
        };
"""

NUTRITION = NUTRITION_CONTROLS + r"""
        assert.equal(await value('Calories'), '240 kcal');
        await tile('Calories').locator('strong').click();
        for (const invalid of ['-8','1..3','NaN','']) {
            await amount.fill(invalid);
            await amount.press('Enter');
            assert(await form.locator('[role=alert]').isVisible());
        }
        await amount.press('Escape');
        assert.equal(await snapshot(), draft);
        await setAmount('Protein','4.75');
        await render('Whole recipe');
        assert.equal(await value('Protein'), '114 g');
        await render('1x');
        assert.equal(await value('Protein'), '57 g');
        const servings = preview.locator('.reading-adjustments').getByRole('spinbutton', {name:'Servings',exact:true});
        await servings.fill('6');
        await Promise.all([page.waitForResponse('**/api/recipe_preview'),servings.press('Enter')]);
        await ready();
        assert.equal(await value('Protein'), '28.5 g');
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);

        await render('Quick Edit');
        await render('Whole recipe');
        assert.equal(await value('Calories'), '2880 kcal');
        await render('2x');
        await setAmount('Calories','6240');
        await click('Edit My custom amount');
        await amount.press('Enter');
        await render('Per serving');
        assert.equal(await value('Calories'), '260 kcal');
        await setAmount('Carbohydrates','30');
        await setAmount('Total fat','11.5');
        await setAmount('Sodium','0.31','g');
        await click('Edit nutrition');
        const bulk = dialog.locator('.quick-grid');
        const entry = key => bulk.filter({has:page.locator('input[name=name][value="' + key + '"]')}).locator('[name=value]');
        assert.equal(await entry('calories').inputValue(), '260 kcal');
        await entry('protein').fill('6.25 g');
        await render('Done',dialog);
        assert.equal(await value('Protein'), '6.25 g');
        await click('Add nutrient to Vitamins & minerals');
        await dialog.locator('[name=nutrient]').fill('TOTAL-fat');
        await dialog.locator('[name=amount]').fill('5');
        await click('Done',dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(),/already exists/);
        await dialog.locator('[name=category]').selectOption('Vitamins & minerals');
        await dialog.locator('[name=nutrient]').fill('Custom mineral');
        await dialog.locator('[name=unit]').selectOption('mg');
        await render('Done',dialog);
        const minerals = section.locator('.recipe-preview-nutrient-group').filter({hasText:'Vitamins & minerals'});
        assert.match(await minerals.innerText(), /Custom mineral/);
        page.once('dialog', d => d.dismiss());
        await click('Delete Saturated fat');
        assert.match(await section.innerText(), /Saturated fat/);
        page.once('dialog', d => d.accept());
        await render('Delete Saturated fat');
        assert.doesNotMatch(await section.innerText(), /Saturated fat/);
        for (const width of [320,390,820,1440,1920]) {
            await page.setViewportSize({width,height:940});
            await click('Edit Sodium');
            assert(await section.evaluate(el => el.scrollWidth <= el.clientWidth));
            await amount.press('Escape');
        }
        await page.emulateMedia({media:'print'});
        assert.equal(await section.locator('.quick-action:visible').count(),0);
        assert.match(await section.locator('.recipe-preview-print-nutrition').innerText(), /260 kcal/);
        await page.emulateMedia({media:'screen'});
        assert.equal(saves,0);
        await commit();
        assert.equal(await value('Calories'), '260 kcal');
        await render('Whole recipe');
        assert.equal(await value('Calories'), '6240 kcal');
        await page.reload();
        await ready();
        assert.equal(await value('Calories'), '260 kcal');
        assert.match(await minerals.innerText(), /Custom mineral/);
        assert.doesNotMatch(await section.innerText(), /Saturated fat/);
"""

MANUAL_NUTRITION = NUTRITION_CONTROLS + r"""
        assert.equal(await value('Protein'), 'Not provided');
        await setAmount('Calories','240');
        await click('Edit nutrition');
        await render('Done',dialog);
        await click('Edit Protein');
        await amount.fill('0');
        await page.evaluate(() => {
            window.print = () => {
                window.printedNutrition = document.querySelector('.recipe-preview-print-nutrition').textContent;
            };
        });
        await click('Print');
        await page.waitForFunction(() => window.printedNutrition?.includes('Protein: 0 g'));
        await commit();
"""

EMPTY_NUTRITION = NUTRITION_CONTROLS + r"""
        assert.equal(await value('Calories'), 'Not provided');
        assert(await section.getByRole('button',{name:'Whole recipe'}).isDisabled());
        await setAmount('Calories','2880');
        await click('Edit nutrition');
        await click('Add serving basis',dialog);
        await dialog.locator('[name=value]').last().fill('whole recipe');
        await render('Done',dialog);
        await render('Per serving');
        assert.equal(await value('Calories'), '240 kcal');
        await click('Add nutrient');
        await dialog.locator('[name=nutrient]').fill('Fiber');
        await dialog.locator('[name=amount]').fill('.05');
        await render('Done',dialog);
        await render('Whole recipe');
        assert.match(await section.innerText(),/1.2 g/);
        await render('1x');
        assert.match(await section.innerText(),/0.6 g/);
        await render('2x');
        await setAmount('Calories','6000');
        await render('Per serving');
        assert.equal(await value('Calories'),'250 kcal');
        await click('Edit Calories');
        await amount.fill('250');
        await commit();
"""

BUNDLES = r"""
        page.setDefaultTimeout(8000);
        const butter = preview.locator('.recipe-preview-choice-group').first();
        const corn = preview.locator('.recipe-preview-choice-group').last();
        const bundle = (n, root = butter) => root.locator('.recipe-preview-choice-option').nth(n);
        const component = (b, i) => b.locator('li').nth(i);
        const select = async b => {
            const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
            await b.locator('input[type=radio]').check();
            assert((await response).ok());
            await ready();
        };
        const fill = (name, text) => dialog.locator('[name=' + name + ']').fill(text);
        const done = () => render('Done', dialog);
        const checked = b => b.locator('input[type=radio]').isChecked();
        const remove = async (name, root) => {
            page.once('dialog', d => d.accept());
            await render(name, root);
        };
        await butter.locator('summary').click();
        const first = bundle(0), second = bundle(1);
        const original = await first.locator('input[type=radio]').inputValue();
        assert(await first.getByRole('button', {name:'Delete option', exact:true}).isDisabled());
        assert(await first.getByRole('button', {name:'Delete option ingredient'}).isDisabled());
        await first.locator('.recipe-task-text').click();
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '1/2');
        await fill('quantity', '3/4');
        await click('Cancel', dialog);
        assert.equal(await snapshot(), draft);
        assert.equal(await first.locator('.recipe-task-check').isChecked(), false);
        await first.locator('.recipe-task-check').check();
        await render('Move option down', first);
        assert(await checked(second));
        assert(await second.locator('.recipe-task-check').isChecked());
        assert.equal(await second.locator('input[type=radio]').inputValue(), original);
        await click('Add option', butter);
        await fill('bundle', 'Trial');
        await fill('ingredient', '   ');
        await click('Done', dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(), /name/);
        await fill('ingredient', 'yogurt');
        await done();
        assert(await checked(second));
        assert.match(await bundle(2).innerText(), /Trial/);
        await select(bundle(2));
        page.once('dialog', d => d.dismiss());
        await click('Delete option', bundle(2));
        assert(await checked(bundle(2)));
        await remove('Delete option', bundle(2));
        assert(await checked(first));
        assert.equal(await butter.locator('.recipe-preview-option-selected').count(), 1);
        assert(await butter.locator('details[open]').isVisible());
        assert.equal(saves, 0);
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(await preview.locator('[data-preview-scale="2"]').getAttribute('aria-pressed'), 'true');
        // Food question buttons also exist in reading mode, independently of editing.
        assert.equal(await butter.locator('.quick-action:not(.fq-trigger)').count(), 0);
        assert(await butter.locator(':scope > ul .recipe-task-check').isChecked());

        await render('Quick Edit');
        await click('Edit option ingredient', first);
        await fill('quantity','1/4');
        await done();
        await click('Rename option', second);
        await fill('bundle', 'Baking blend');
        await done();
        await click('Add ingredient to option', second);
        await fill('ingredient', 'egg');
        await fill('quantity', '4');
        await fill('preparation', 'beaten');
        await fill('notes', 'room temperature');
        await dialog.locator('[name=optional]').check();
        await done();
        assert(await checked(first));
        await render('Move bundle ingredient up', component(second,1));
        assert.match(await component(second,0).innerText(), /8\s*egg/);
        assert.equal(await second.locator('.recipe-task-check').count(), 0);
        await select(second);
        await render('Move bundle up', second);
        assert(await checked(first));
        assert.match(await first.innerText(), /Baking blend/);
        await click('Add bundle', butter);
        await fill('bundle', 'Oil');
        await fill('ingredient', 'vegetable oil');
        await dialog.locator('[name=optional]').check();
        await done();
        await click('Edit bundle ingredient', bundle(2));
        await fill('ingredient', 'olive oil');
        await fill('quantity', '3');
        await fill('unit', 'tablespoon');
        await dialog.locator('[name=optional]').uncheck();
        await done();
        assert(await checked(first));
        await corn.locator('summary').click();
        await component(bundle(0,corn),2).locator('.recipe-task-check').check();
        await remove('Delete bundle ingredient', component(bundle(0,corn),1));
        assert(await component(bundle(0,corn),1).locator('.recipe-task-check').isChecked());
        await render('Move bundle ingredient down', component(bundle(0,corn),0));
        assert.match(await component(bundle(0,corn),0).innerText(), /onion/);
        assert(await component(bundle(0,corn),0).locator('.recipe-task-check').isChecked());
        for (const width of [320, 390, 1440, 1920]) {
            await page.setViewportSize({width, height: 940});
            assert(await butter.evaluate(el => el.scrollWidth <= el.clientWidth));
        }
        await page.emulateMedia({media: 'print'});
        assert.equal(await preview.locator('.quick-action:visible').count(), 0);
        await page.emulateMedia({media: 'screen'});
        assert.equal(saves, 0);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert.match(await butter.locator(':scope > ul li').first().innerText(), /8\s*egg/);
        await page.reload();
        await ready();
        const selected = butter.locator('.recipe-preview-selection');
        assert.equal(await selected.innerText(), 'Baking blend');
        const selectedRows = butter.locator(':scope > ul');
        assert.match(await selectedRows.innerText(), /4\s*egg.*optional/is);
        assert.match(await selectedRows.innerText(), /unsalted butter/);
        assert.doesNotMatch(await selectedRows.innerText(), /olive oil/);
        assert(await corn.locator(':scope > ul .recipe-task-check').first().isChecked());
        await butter.locator('summary').click();
        assert.equal(await butter.locator('[data-preview-swap]').count(), 2);
        assert.doesNotMatch(await butter.locator('.recipe-preview-choice-options').innerText(), /Baking blend/);
        assert.match(await selectedRows.innerText(), /4\s*egg/);
        await corn.locator('summary').click();
        assert.equal(await butter.locator('details[open]').count(), 0);
        const cornChecks = corn.locator(':scope > ul .recipe-task-check');
        assert(await cornChecks.first().isChecked());
        assert.equal(await cornChecks.nth(1).isChecked(), false);
        await render('Quick Edit');
        await click('Edit ingredient', butter);
        assert.equal(await dialog.locator('[data-choice-option-label]').first().inputValue(), 'Baking blend');
        assert.equal(await dialog.locator('[data-choice-field=ingredient]').first().inputValue(), 'egg');
        // A dismissed choice draft never touches the recipe or needs a preview request.
        await click('Cancel', dialog);
        await dialog.waitFor({state:'hidden'});
        await render('Cancel');
"""

END = r"""
        console.log(JSON.stringify(errors));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });
"""
