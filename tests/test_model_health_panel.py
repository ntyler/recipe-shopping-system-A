"""Exercise the admin panel without changing live model assignments or calling OpenAI."""
import os

from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import openai_model_service as models, user_account_service
from test_ingredient_image_lightbox import run_browser
from test_openai_model_service import configure_model_files
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage


def test_model_health_panel(monkeypatch, tmp_path):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    names = ["gpt-5.5", "gpt-5.4-mini", "gpt-4o-mini", "gpt-image-2.6-flare", "gpt-image-2.5-flare",
             "gpt-image-2.5-flare-2026-09-08", "gpt-transcribe", "whisper-1"]
    configure_model_files(monkeypatch, tmp_path, names)
    monkeypatch.setenv("OPENAI_STEP_IMAGE_MODEL", "gpt-image-1-mini")
    monkeypatch.setattr(user_account_service, "ADMIN_EMAIL", "recipe-save@example.com")
    checks = []

    def fetch():
        checks.append(1)
        return names, dict.fromkeys(names)

    monkeypatch.setattr(models, "fetch_openai_models_from_api", fetch)
    app = create_app({"TESTING": True})

    @app.get("/start-model-test")
    def start():
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/?account_panel=chatgpt_models#chatGptModelsSection")

    report = run_browser(app, SCENARIO, {"screens": os.getenv("MODEL_QA")})
    print(report)
    assert report["errors"] == []
    assert report["warnings"] == []
    assert checks == [1]
    assert models.load_openai_model_overrides() == {"OPENAI_STEP_IMAGE_MODEL": "gpt-image-2.6-flare"}


SCENARIO = r"""
const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const options = JSON.parse(require('fs').readFileSync(0, 'utf8'));
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const base = process.argv[2], errors = [], warnings = [];
        const page = await browser.newPage({colorScheme: 'dark', viewport: {width: 1600, height: 1000}});
        page.setDefaultTimeout(7000);
        page.on('pageerror', error => errors.push(error.message));
        page.on('console', m => { if (['warning','error'].includes(m.type())) warnings.push(m.text().slice(0,120)); });
        let writes = 0;
        await page.route('**/*', route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            // The fixture uses a local session. Keep third-party auth and analytics offline.
            if (pathname === '/static/js/firebase-auth.js') return route.fulfill({contentType:'text/javascript',body:''});
            if (origin !== base) return route.fulfill({status:200,body:''});
            if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
            if (request.method() === 'POST' && pathname === '/admin/chatgpt-models') writes++;
            else if (request.method() !== 'GET') return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        const panel = page.locator('#chatGptModelsSection');
        const step = panel.locator('[data-key="OPENAI_STEP_IMAGE_MODEL"]');
        const pantry = panel.locator('[data-key="OPENAI_PANTRY_IMAGE_MODEL"]');
        const row = key => panel.locator('tr').filter({has:page.locator('[data-key="OPENAI_' + key + '"]')});
        const click = s => panel.locator(s).first().click();
        const post = async s => {
            const response = page.waitForResponse(r=>r.url().endsWith('/admin/chatgpt-models'));
            await click(s);
            const res = await response;
            assert.equal(res.status(),200);
            await panel.locator('form:not([aria-busy])').waitFor();
            assert.equal(await panel.locator('[data-model-error]').isVisible(), false);
        };
        await page.goto(base + '/start-model-test');
        await panel.waitFor();
        assert.equal(await panel.locator('select[data-key]').count(), 22);
        assert.equal(await row('STEP_IMAGE_MODEL').locator('[data-health]').innerText(), 'Retired');
        assert.equal(await row('PANTRY_IMAGE_MODEL').locator('.chatgpt-model-proposed code').innerText(), 'gpt-image-2.6-flare');
        assert.equal(await pantry.locator('option[value="gpt-4o-mini"]').count(), 0);
        assert.equal(await pantry.locator('option[value$="09-08"]').count(), 0);
        await click('[name=show_advanced_models]');
        assert.equal(await pantry.locator('option[value$="09-08"]').count(), 1);
        await click('[name=show_advanced_models]');
        await click('[data-filter=Retired]');
        assert.equal(await panel.locator('tbody tr:visible').count(),3);
        async function verifyLayout(name) {
            const anchor = name === 'mobile' ? row('STEP_IMAGE_MODEL') : panel;
            await anchor.evaluate(e=>e.scrollIntoView({block:'start'}));
            await page.waitForTimeout(400);
            assert(await panel.evaluate(e=>e.scrollWidth <= e.clientWidth+1), 'panel overflow ' + name);
            assert(await panel.locator('.chatgpt-model-table-wrap').evaluate(e=>e.scrollWidth <= e.clientWidth+1));
            assert.equal(await page.locator('dialog[open]:visible').count(),0);
            if (options.screens) await page.screenshot({path:options.screens+'/model-health-'+name+'.png'});
        }
        await verifyLayout('desktop');
        await page.setViewportSize({width:390,height:844});
        await verifyLayout('mobile');
        await page.setViewportSize({width:1600,height:1000});
        await click('[data-filter=All]');
        const textModel = panel.locator('[data-key="OPENAI_RECIPE_MODEL"]');
        const textBadge = row('RECIPE_MODEL').locator('[data-health]');
        assert.equal(await textBadge.innerText(),'Deprecated');
        await textModel.selectOption('gpt-5.4-mini');
        assert.equal(await textBadge.innerText(),'Supported');
        await textModel.selectOption('gpt-4o-mini');
        assert.equal(await textBadge.innerText(),'Deprecated');
        await pantry.selectOption('gpt-image-2.6-flare');
        assert.equal(await row('PANTRY_IMAGE_MODEL').locator('[data-health]').innerText(),'Supported');
        assert.equal(await row('PANTRY_IMAGE_MODEL').locator('[data-reason]').innerText(),'Available with no announced shutdown.');
        assert.equal(await step.inputValue(),'gpt-image-1-mini');
        assert.equal(writes,0);
        await post('[value=check_health]');
        await post('[value=refresh_mappings]');
        assert.equal(await pantry.inputValue(),'gpt-image-2.6-flare');
        await click('[data-undo]');
        assert.equal(await pantry.inputValue(),'gpt-image-1-mini');
        await row('STEP_IMAGE_MODEL').locator('.chatgpt-model-use-proposed-btn').click();
        assert.equal(await pantry.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await row('PANTRY_IMAGE_MODEL').locator('[data-health]').innerText(),'Supported');
        await click('[data-undo]');
        await click('[data-bulk]');
        assert(await panel.locator('dialog').isVisible());
        await click('[data-cancel]');
        assert.equal(await step.inputValue(),'gpt-image-1-mini');
        await click('[data-bulk]');
        const selectAll = panel.locator('[data-select-all]');
        await selectAll.check();
        await selectAll.uncheck();
        assert(await panel.locator('[data-apply]').isDisabled());
        await panel.locator('[data-choices] input[value=OPENAI_STEP_IMAGE_MODEL]').check();
        assert(await panel.locator('[data-choices] input[value=OPENAI_PANTRY_IMAGE_MODEL]').isDisabled());
        await click('[data-apply]');
        assert.equal(await step.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await textModel.inputValue(),'gpt-4o-mini');
        assert.equal(writes,2);
        await post('[value=save]');
        assert.equal(await step.getAttribute('data-saved'),'gpt-image-2.6-flare');
        await page.reload();
        await panel.waitFor();
        assert.equal(await pantry.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await panel.locator('[data-filter=Retired] b').innerText(), '0');
        console.log(JSON.stringify({errors, warnings, title:await page.title(), url:page.url()}));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
