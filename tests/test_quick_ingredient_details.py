"""Quick Edit ingredient identity, purchasing details and classification."""

from PushShoppingList.services import recipe_master_data_service as master
from test_recipe_preview_quick_edit import run_quick_edit
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID as OWNER


def run_details(monkeypatch, tmp_path, script):
    def prepare():
        row = master.master_record_for_name("ingredients", OWNER, "lemon juice")
        assert master.update_ingredient_master_record(
            row["id"], "lemon juice", "lemon juice", "PRODUCE", user_id=OWNER, aliases=["juice of lemon"],
        )["ok"]
        assert master.update_ingredient_store_section(row["id"], "PRODUCE", user_id=OWNER)["ok"]

    return run_quick_edit(monkeypatch, tmp_path, SETUP + script, direct_preview=True,
        ingredients=[dict(ingredient="lemon juice", purchasable_item="lemon juice", quantity="2",
                          unit="tablespoon", section="main", preparation="freshly squeezed")],
        master_ingredients=[{"ingredient":name,"ingredient_image_url":"/static/test-"+image+".svg"}
                            for name,image in (("lemon juice","juice"),("lemon","lemon"),("orange","orange"))]
                            + ["tea leaves"], setup_masters=prepare)


SETUP = r"""
    const fs = require('node:fs');
    const folder = process.env.INGREDIENT_SCREENSHOTS;
    const warnings = [];
    page.on('console', msg=>{if(['error','warning'].includes(msg.type())) warnings.push(msg.text().slice(0,140));});
    await page.route('**/static/test-*.svg', route=>{
        const url=route.request().url();
        const icon=url.endsWith('juice.svg')?'🍹':url.endsWith('lemon.svg')?'🍋':'🍊';
        return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144">'
            +'<rect width="144" height="144" fill="#fff6de"/><text x="72" y="107" text-anchor="middle" font-size="100">'+icon+'</text></svg>'});
    });
    await page.goto(base+'/test-quick-edit#recipe-editor');
    await page.locator('#recipeEditIngredientCount').filter({hasText:/\(1\)/}).waitFor();
    await page.evaluate(()=>openIntegratedRecipePreview({quick:true}));
    await ready();
    page.setDefaultTimeout(6800);
    const openIngredient = async () => {
        await click('Edit ingredient',row('ingredient'));
        await dialog.locator('[name=ingredient]').waitFor();
    };
    const buy=dialog.locator('[name=purchasable_item]');
    const ingredient=dialog.locator('[name=ingredient]');
    const photo=dialog.locator('.quick-ingredient-photo');
    const purchase=dialog.locator('.quick-buy-photo');
    const hint=dialog.locator('#quick-section-source');
    const reset=dialog.locator('[data-reset-section]');
    const store=dialog.locator('[name=store_section]');
    const selectMaster = async (field,name) => {
        await field.fill(name);
        await dialog.locator('#recipeIngredientMasterMenu [role=option] strong').filter({hasText:new RegExp('^'+name+'$','i')}).first().click();
    };
    const pic = async (holder,filename) => {
        const img = holder.locator('img');
        await img.waitFor();
        await img.evaluate(image=>image.decode());
        assert((await img.getAttribute('src')).endsWith(filename+'.svg'));
    };
"""


def test_dropdowns_and_responsive_dialog(monkeypatch,tmp_path):
    run_details(monkeypatch,tmp_path,r"""
        assert.match(page.url(),/\/recipe\/edit/);
        assert.match(await page.title(),/Recipe|Corn Spoon Bread/);
        const checks = [];
        const times = [];
        await page.evaluate(()=>{
            document.addEventListener('click',e=>{
                if(!e.target.closest('[aria-label="Edit ingredient"]')) return;
                window.openedAt=performance.now();
                requestAnimationFrame(()=>requestAnimationFrame(()=>{
                    if (document.querySelector('dialog.quick-ingredient[open] [name=ingredient]')) window.editMs=performance.now()-window.openedAt;
                }));
            },true);
        });
        for (const [width,height] of [[1440,1000],[390,844],[360,740],[430,932],[768,1024],[1024,768],[1920,1080]]) {
            await page.setViewportSize({width,height});
            await page.evaluate(()=>window.editMs=null);
            await openIngredient();
            await page.waitForFunction(()=>window.editMs!=null);
            times.push(await page.evaluate(()=>window.editMs));
            await pic(photo,'juice');
            assert(await purchase.isHidden());
            // Image decoding can finish before the master-data lookup.
            await hint.filter({hasText:/^Inherited from master$/}).waitFor();
            if (folder && width===1440) await dialog.screenshot({path:folder+'/ingredient-same.png'});
            await selectMaster(buy,'lemon');
            await pic(purchase,'lemon');
            await dialog.locator('.quick-fields').evaluate(el=>el.scrollTop=0);
            const geometry = await dialog.evaluate(box=>{
                const footer=box.querySelector('footer').getBoundingClientRect();
                const scroller=box.querySelector('.quick-fields');
                return {overflow:scroller.scrollWidth-scroller.clientWidth, footer:footer.bottom,
                    blank:!box.innerText.includes('Purchasing'),overlay:!!document.querySelector('vite-error-overlay,nextjs-portal')};
            });
            assert(geometry.overflow<=1 && geometry.footer<=height && !geometry.blank && !geometry.overlay,JSON.stringify(geometry));
            if (folder && [1440,390].includes(width)) await dialog.screenshot({path:folder+'/ingredient-'+width+'.png'});
            for (const [field,search,expected,manage] of [
                ['section','opt','Optional','types'],['store_section','prod','Produce','store-sections'],['size','lar','large','']
            ]) {
                const control=dialog.locator('[name='+field+']');
                const menu=dialog.locator('.quick-'+field+'-menu');
                const before=await control.inputValue();
                await control.click();
                await menu.waitFor();
                assert.equal(await control.getAttribute('aria-expanded'),'true');
                if(before) assert.equal(await menu.locator('[aria-selected=true].is-selected .recipe-edit-ingredient-master-check').count(),1);
                if(manage) assert((await menu.getByRole('link').getAttribute('href')).includes('/admin/master-data/'+manage));
                else assert.equal(await menu.getByRole('link').count(),0);
                const m=await menu.boundingBox(), c=await control.boundingBox();
                assert(m.x>=0 && m.y>=0 && m.x+m.width<=width+1 && m.y+m.height<=height+1 && m.height>38 &&
                    (m.y+m.height<c.y || m.y>c.y+c.height),JSON.stringify({width,field,m,c}));
                if (folder && width===1440 && field==='store_section') await dialog.screenshot({path:folder+'/ingredient-picker.png'});
                await control.fill('unlisted');
                assert.equal(await menu.getByRole('option').count(),0);
                await control.press('Escape');
                assert.equal(await control.inputValue(),before);
                await control.click();
                await control.press('ArrowDown');
                assert(await control.getAttribute('aria-activedescendant'));
                await control.fill(search);
                await control.press('Enter');
                assert.equal((await control.inputValue()).toLowerCase(),expected.toLowerCase());
                assert(await menu.isHidden());
                await control.click();
                await dialog.locator('header h2').click();
                assert(await menu.isHidden());
            }
            await dialog.locator('[name=size]').fill('extra thin');
            await dialog.locator('[name=size]').press('Enter');
            assert.equal(await dialog.locator('[name=size]').inputValue(),'extra thin');
            checks.push({width,height,...geometry});
            await click('Cancel',dialog);
        }
        if (folder) fs.writeFileSync(folder+'/ingredient-qa.json',JSON.stringify({base,route:new URL(page.url()).pathname,
            title:await page.title(),checks,times,warnings,errors},null,2));
        assert.equal(saves,0);
    """)


def test_store_section_and_buy_as_history_save_and_reset(monkeypatch,tmp_path):
    saved = run_details(monkeypatch,tmp_path,r"""
        async function saveAndReopen() {
            await click('Save Changes');
            await click('Save Without PDF',page);
            await preview.locator('[data-preview-action="edit"]:visible').waitFor({timeout:30000});
            await ready();
            await page.reload();
            await ready();
            await render('Quick Edit');
            await openIngredient();
        }
        await openIngredient();
        await pic(photo,'juice');
        const viewer = dialog.locator('#recipeImageLightbox.open');
        await photo.getByRole('button').press('Space');
        assert.equal(await viewer.locator('h2 span').innerText(), 'lemon juice');
        assert.equal(await viewer.locator('h2 small').textContent(), 'Ingredient');
        await viewer.locator('[data-in]').click();
        assert.equal(await viewer.locator('output').innerText(), '150%');
        await page.keyboard.press('Escape');
        assert(await photo.getByRole('button').evaluate(el => el === document.activeElement));
        await hint.getByText('Inherited from master').waitFor();
        await selectMaster(buy,'lemon');
        await pic(purchase,'lemon');
        const desktop = page.viewportSize();
        await page.setViewportSize({width:390,height:844});
        await purchase.getByRole('button').click();
        assert.equal(await viewer.locator('h2 span').innerText(), 'lemon');
        assert.equal(await viewer.locator('h2 small').textContent(), 'Buy As');
        assert.equal(await viewer.locator('output').innerText(), '100%');
        await viewer.locator('[data-in]').click();
        if (process.env.VIEWER_SHOTS) await page.screenshot({path:process.env.VIEWER_SHOTS+'/buy-as-mobile.png'});
        await page.keyboard.press('Escape');
        assert(await purchase.getByRole('button').evaluate(el => el === document.activeElement));
        await page.setViewportSize(desktop);
        assert(await dialog.isVisible());
        assert.notEqual(await buy.getAttribute('data-master-id'),'');
        await store.fill('froz');
        await store.press('Enter');
        assert.equal(await hint.innerText(),'Recipe override');
        assert.equal(await store.inputValue(),'Frozen');
        await dialog.locator('[name=size]').fill('extra thin');
        await dialog.locator('[name=preparation]').fill('strained');
        await render('Done',dialog);
        await render('Undo');
        await openIngredient();
        assert.equal(await buy.inputValue(),'lemon juice');
        assert(await purchase.isHidden());
        await click('Cancel',dialog);
        await page.locator('[data-history-step=redo]:enabled').waitFor();
        await render('Redo');
        await openIngredient();
        await pic(purchase,'lemon');
        assert.equal(await hint.innerText(),'Recipe override');
        await click('Cancel',dialog);
        await saveAndReopen();
        await pic(purchase,'lemon');
        assert.equal(await buy.inputValue(),'lemon');
        assert.equal(await ingredient.inputValue(),'lemon juice');
        assert.equal(await store.inputValue(),'Frozen');
        assert.equal(await hint.innerText(),'Recipe override');
        assert.equal(await dialog.locator('[name=size]').inputValue(),'extra thin');
        assert.equal(await dialog.locator('[name=preparation]').inputValue(),'strained');
        await reset.click();
        assert.equal(await store.inputValue(),'Produce');
        assert.equal(await hint.innerText(),'Inherited from master');
        await click('Cancel',dialog);
        await openIngredient();
        assert.equal(await store.inputValue(),'Frozen');
        await reset.click();
        await render('Done',dialog);
        await render('Undo');
        await openIngredient();
        assert.equal(await store.inputValue(),'Frozen');
        await click('Cancel',dialog);
        await render('Redo');
        await saveAndReopen();
        await hint.getByText('Inherited from master').waitFor();
        assert.equal(await store.inputValue(),'Produce');
        assert(await reset.isHidden());
        assert.equal(saves,2);
    """)
    row = saved["ingredients"][0]
    assert row["store_section_source"] != "recipe_override"
    assert not row["store_section_save_to_master"]
    assert master.master_record_for_name("ingredients",OWNER,"lemon juice")["store_section"].upper()=="PRODUCE"


def test_buy_as_identity_and_stale_results(monkeypatch,tmp_path):
    run_details(monkeypatch,tmp_path,r"""
        let release;
        const gate = new Promise(resolve=>release=resolve);
        await page.route('**/api/master-data/ingredients/links',async route=>{
            const body=route.request().postDataJSON();
            if(!body.details || body.items[0].name!=='orange') return route.fallback();
            await gate;
            await route.continue();
        });
        await openIngredient();
        await pic(photo,'juice');
        await buy.fill('   LEMON   JUICE ');
        assert(await purchase.isHidden());
        await buy.fill('juice of lemon');
        await page.waitForFunction(()=>document.querySelector('dialog.quick-ingredient [name=purchasable_item]').dataset.masterId);
        assert(await purchase.isHidden());
        const sent = page.waitForRequest(r=>r.url().endsWith('/ingredients/links')
            && r.postDataJSON().details && r.postDataJSON().items[0].name==='orange');
        await buy.fill('orange');
        await sent;
        await selectMaster(buy,'lemon');
        await pic(purchase,'lemon');
        const late=page.waitForResponse(r=>r.url().endsWith('/ingredients/links') && r.request().postDataJSON().items[0].name==='orange');
        release();
        await late;
        await pic(purchase,'lemon');
        await selectMaster(ingredient,'orange');
        await pic(photo,'orange');
        assert.equal(await buy.inputValue(),'lemon');
        await pic(purchase,'lemon');
        await selectMaster(buy,'tea leaves');
        assert(await purchase.isHidden());
        await buy.fill('');
        assert(await purchase.isHidden());
        await selectMaster(ingredient,'lemon juice');
        assert.equal(await buy.inputValue(),'lemon juice');
        assert(await purchase.isHidden());
        await pic(photo,'juice');
        await click('Cancel',dialog);
        assert.equal(saves,0);
    """)
