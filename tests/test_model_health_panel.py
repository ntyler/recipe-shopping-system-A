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
             "gpt-image-2.5-flare-2026-09-08", "gpt-transcribe", "whisper-1", "gpt-6-luna",
             "gpt-6.3-astra", "gpt-image-2.6-sunburst"]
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

    client = app.test_client()
    path = "/admin/chatgpt-models"
    assert client.post(path, data={"action": "refresh_recommendations"}).status_code == 302
    with client.session_transaction() as current:
        current["user_id"] = RECIPE_SAVE_TEST_USER_ID
    with monkeypatch.context() as other:
        other.setattr(user_account_service, "ADMIN_EMAIL", "someone-else@example.com")
        assert client.post(path, data={"action": "refresh_recommendations"}).status_code == 403
    assert client.post(path, data={"action": "refresh_recommendations", "strategy": "typo"}).status_code == 400
    assert not checks
    report = run_browser(app, SCENARIO, {"screens": os.getenv("MODEL_QA"), "count": len(models.unique_model_settings())})
    print(report)
    assert report["errors"] == []
    assert report["warnings"] == []
    assert checks == [1]
    assert models.load_openai_model_overrides() == {
        "OPENAI_STEP_IMAGE_MODEL": "gpt-image-2.6-flare", "OPENAI_MENU_MODEL": "gpt-5.4-mini",
    }
    assert models.model_configuration()[1] == {}


SCENARIO = r"""
const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const options = JSON.parse(require('fs').readFileSync(0, 'utf8'));
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const base = process.argv[2], errors = [], warnings = [];
        const page = await browser.newPage({hasTouch: true, colorScheme: 'dark', viewport: {width: 1600, height: 1000}});
        page.setDefaultTimeout(7000);
        page.on('pageerror', error => errors.push(error.message));
        page.on('console', m => { if (['warning','error'].includes(m.type())) warnings.push(m.text().slice(0,120)); });
        let writes = 0, failNext = false;
        await page.route('**/*', route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            // The fixture uses a local session. Keep third-party auth and analytics offline.
            if (pathname === '/static/js/firebase-auth.js') return route.fulfill({contentType:'text/javascript',body:''});
            if (origin !== base) return route.fulfill({status:200,body:''});
            if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
            if (request.method() === 'POST' && pathname === '/admin/chatgpt-models') {
                if (failNext) {
                    failNext = false;
                    return route.fulfill({json:{ok:false, error:'Test offline'}});
                }
                writes++;
            }
            else if (pathname === '/api/master-data/health-conditions/reviews') return route.continue();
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
        assert.equal(await page.title(), 'Shopping List');
        assert(page.url().endsWith('/?account_panel=chatgpt_models#chatGptModelsSection'));
        assert.equal(await panel.locator('h3').first().innerText(), 'AI Model Management');
        assert.equal(await panel.locator('select[data-key]').count(), options.count);
        const policy = panel.locator('[data-reference-policy]');
        await policy.locator('summary').click();
        await policy.locator('[data-policy-fields]').waitFor();
        assert.equal(await policy.locator('[data-policy-primary]').innerText(), 'gpt-5.4-mini');
        assert.equal(await policy.locator('[data-automatic]').isChecked(), false);
        assert.equal(await policy.locator('[data-escalate]').isDisabled(), true);
        await policy.locator('[data-secondary]').selectOption('gpt-5.5');
        await policy.locator('[data-escalate]').check();
        await policy.locator('[data-automatic]').check();
        await policy.locator('[data-searches]').selectOption('1');
        assert.match(await policy.locator('[data-policy-price]').innerText(), /4 AI calls/);
        await policy.locator('[data-save-policy]').click();
        await policy.getByText('Verification settings saved.').waitFor();
        await page.reload();
        await policy.locator('summary').click();
        await policy.locator('[data-policy-fields]').waitFor();
        assert.equal(await policy.locator('[data-escalate]').isChecked(), true);
        assert.equal(await policy.locator('[data-automatic]').isChecked(), true);
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal,#webpack-dev-server-client-overlay').count(),0);
        for(const width of [1600,390]) {
            await page.setViewportSize({width,height:width===390?844:1000});
            const anchor = width===390 ? policy.locator('[data-automatic]') : policy;
            await anchor.evaluate(e=>e.scrollIntoView({block:'center'}));
            await policy.locator('[data-save-policy]').click({trial:true,timeout:3000});
            assert(await policy.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
            if(options.screens) await page.screenshot({path:options.screens+'/verification-settings-'+width+'.png'});
        }
        await page.setViewportSize({width:1600,height:1000});
        await policy.locator('summary').click();
        assert.match(await row('DIETARY_PROFILE_MODEL').innerText(), /Organize Rules with AI/);
        const strategy = panel.locator('#modelStrategy');
        const suggestion = key => row(key).locator('.chatgpt-model-proposed > code').textContent();
        const total = async key => Number(await panel.locator('[data-total='+key+']').textContent());
        assert.equal(await strategy.inputValue(), 'recommended');
        assert.equal(await total('evaluated'), options.count);
        assert.equal(await total('missing'), 0);
        assert.equal(await total('changes')+await total('matches'), options.count);
        const info = panel.locator('[data-strategy-info]');
        await info.hover();
        assert(await panel.locator('#modelStrategyHelp').isVisible());
        await panel.locator('[data-filter=All]').hover();
        assert(await panel.locator('#modelStrategyHelp').isHidden());
        await info.focus();
        assert(await panel.locator('#modelStrategyHelp').isVisible());
        await page.keyboard.press('Escape');
        assert(await panel.locator('#modelStrategyHelp').isHidden());
        await strategy.selectOption('lowest_viable');
        assert.equal(await suggestion('RECIPE_MODEL'), 'gpt-6-luna');
        assert.equal(await suggestion('MENU_MODEL'), 'gpt-5.4-mini');
        await strategy.selectOption('highest_viable');
        assert.equal(await suggestion('RECIPE_MODEL'), 'gpt-6.3-astra');
        assert.equal(await suggestion('STEP_IMAGE_MODEL'), 'gpt-image-2.6-sunburst');
        assert.equal(await panel.locator('[data-strategy-badge=highest_viable]').count(),options.count);
        assert((await panel.locator('[data-cost]').innerText()).includes('increase'));
        assert(await panel.locator('[value=save]').first().isDisabled());
        assert.equal(await step.inputValue(),'gpt-image-1-mini');
        await strategy.selectOption('recommended');
        assert.equal(await row('STEP_IMAGE_MODEL').locator('[data-health]').innerText(), 'Retired');
        assert.equal(await row('PANTRY_IMAGE_MODEL').locator('.chatgpt-model-proposed > code').innerText(), 'gpt-image-2.6-flare');
        assert.equal(await pantry.locator('option[value="gpt-4o-mini"]').count(), 0);
        assert.equal(await pantry.locator('option[value$="09-08"]').count(), 0);
        await click('[name=show_advanced_models]');
        assert.equal(await pantry.locator('option[value$="09-08"]').count(), 1);
        await click('[name=show_advanced_models]');
        await click('[data-filter=Retired]');
        assert.equal(await panel.locator('tbody tr:visible').count(),3);
        async function verifyLayout(name) {
            const anchor = name === 'mobile-adaptive' ? row('MENU_MODEL') :
                name.startsWith('mobile') ? panel.locator('.model-strategy') : panel;
            await anchor.evaluate(e=>e.scrollIntoView({block:'start'}));
            await page.waitForTimeout(400);
            assert(await panel.evaluate(e=>e.scrollWidth <= e.clientWidth+1), 'panel overflow ' + name);
            assert(await panel.locator('.chatgpt-model-table-wrap').evaluate(e=>e.scrollWidth <= e.clientWidth+1));
            assert.equal(await page.locator('dialog[open]:visible').count(),0);
            if (options.screens) await page.screenshot({path:options.screens+'/model-routing-'+name+'.png'});
        }
        await click('[data-filter=All]');
        const menu = row('MENU_MODEL');
        const primary = menu.locator('select[data-key]');
        const fallback = menu.locator('[data-fallback-for]');
        const use = menu.locator('.chatgpt-model-use-proposed-btn');
        assert.equal(await strategy.locator('option').count(),4);
        await strategy.selectOption('smart_adaptive');
        assert.equal(await suggestion('MENU_MODEL'), 'gpt-5.4-mini');
        assert.equal(await menu.locator('[data-proposed-fallback] code').innerText(),'gpt-5.5');
        assert.equal(await total('adaptive'), 1);
        assert.equal(await total('standard'), options.count - 1);
        assert.equal(await total('unpaired'), 0);
        assert.equal(await fallback.inputValue(), '');
        await verifyLayout('adaptive');
        await click('[data-bulk]');
        assert((await panel.locator('[data-choices]').innerText()).includes('gpt-5.4-mini → gpt-5.5 (Smart Adaptive)'));
        await click('[data-clear-all]');
        await panel.locator('[data-choices] input[value=OPENAI_MENU_MODEL]').check();
        await click('[data-apply]');
        assert.equal(await fallback.inputValue(),'gpt-5.5');
        assert(await use.isDisabled());
        await strategy.selectOption('recommended');
        assert.equal(await fallback.inputValue(),'gpt-5.5');
        await click('[data-undo]');
        assert.equal(await fallback.inputValue(),'');
        await click('[data-filter=Retired]');
        await verifyLayout('desktop');
        assert.equal(await page.locator('html').getAttribute('data-app-resolved-theme'), 'dark');
        await page.setViewportSize({width:390,height:844});
        await page.emulateMedia({colorScheme:'light'});
        await click('[data-filter=All]');
        await strategy.selectOption('smart_adaptive');
        await use.click();
        await verifyLayout('mobile-adaptive');
        await click('[data-undo]');
        await strategy.selectOption('recommended');
        await click('[data-filter=Retired]');
        await verifyLayout('mobile');
        assert.equal(await page.locator('html').getAttribute('data-app-resolved-theme'), 'light');
        await info.tap();
        assert(await panel.locator('#modelStrategyHelp').isVisible());
        await info.tap();
        assert(await panel.locator('#modelStrategyHelp').isHidden());
        await strategy.selectOption('highest_viable');
        await click('[data-bulk]');
        assert.equal(await panel.locator('[data-review-strategy]').innerText(), 'Highest Viable');
        assert((await panel.locator('[data-choices]').innerText()).includes('gpt-image-2.6-sunburst'));
        assert(await panel.locator('dialog').evaluate(e=>e.scrollWidth <= e.clientWidth+1));
        assert(await panel.locator('dialog label').first().evaluate(e =>
            getComputedStyle(e).color === getComputedStyle(e.closest('dialog')).color));
        if (options.screens) await page.screenshot({path:options.screens+'/model-routing-review.png'});
        await click('[data-cancel]');
        await strategy.selectOption('recommended');
        await page.setViewportSize({width:1600,height:1000});
        await verifyLayout('desktop-light');
        await page.emulateMedia({colorScheme:'dark'});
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
        await click('[data-filter=Retired]');
        await strategy.selectOption('highest_viable');
        assert.equal(await pantry.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await suggestion('PANTRY_IMAGE_MODEL'), 'gpt-image-2.6-sunburst');
        failNext = true;
        await click('[value=refresh_recommendations]');
        await panel.locator('[data-model-error]').waitFor();
        assert.deepEqual(await page.locator('[data-model-badge]').allTextContents(), ['?', '?']);
        assert(await panel.locator('[data-bulk]').isDisabled());
        assert.equal(await pantry.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await suggestion('PANTRY_IMAGE_MODEL'), 'gpt-image-2.6-sunburst');
        await post('[data-retry]');
        assert.equal(await strategy.inputValue(),'highest_viable');
        assert.equal(await panel.locator('tbody tr:visible').count(),2);
        await strategy.selectOption('recommended');
        await click('[data-filter=All]');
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
        assert.equal(await panel.locator('[data-choices] input:checked').count(), await total('changes'));
        await click('[data-clear-all]');
        assert(await panel.locator('[data-apply]').isDisabled());
        await panel.locator('[data-choices] input[value=OPENAI_STEP_IMAGE_MODEL]').check();
        assert(await panel.locator('[data-choices] input[value=OPENAI_PANTRY_IMAGE_MODEL]').isDisabled());
        await click('[data-apply]');
        assert.equal(await step.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await textModel.inputValue(),'gpt-4o-mini');
        assert.equal(writes,2);
        await post('[value=save]');
        assert.equal(await step.getAttribute('data-saved'),'gpt-image-2.6-flare');
        const savedIssues = await panel.locator('[data-filter=Issues] b').textContent();
        assert.deepEqual(await page.locator('[data-model-badge]').allTextContents(), [savedIssues, savedIssues]);
        await strategy.selectOption('highest_viable');
        await page.reload();
        await panel.waitFor();
        assert.equal(await pantry.inputValue(),'gpt-image-2.6-flare');
        assert.equal(await panel.locator('[data-filter=Retired] b').innerText(), '0');
        assert.equal(await strategy.inputValue(),'highest_viable');
        assert.equal(await suggestion('PANTRY_IMAGE_MODEL'), 'gpt-image-2.6-sunburst');
        assert.equal(writes,3);
        await strategy.selectOption('smart_adaptive');
        await primary.selectOption('gpt-5.4-mini');
        assert(await use.isEnabled());
        await use.click();
        assert.equal(await fallback.inputValue(), 'gpt-5.5');
        await post('[value=save]');
        await page.reload();
        await panel.waitFor();
        assert.equal(await strategy.inputValue(), 'smart_adaptive');
        assert.equal(await fallback.inputValue(), 'gpt-5.5');
        assert(await use.isDisabled());
        assert(await panel.locator('[value=save]').first().isDisabled());
        await primary.selectOption('gpt-5.5');
        assert.equal(await fallback.inputValue(), '');
        await click('[data-undo]');
        assert.equal(await fallback.inputValue(), 'gpt-5.5');
        await fallback.selectOption('gpt-6.3-astra');
        assert(await use.isEnabled());
        await fallback.selectOption('');
        await post('[value=save]');
        assert.equal(await fallback.inputValue(),'');
        assert.equal(await primary.inputValue(), 'gpt-5.4-mini');
        assert(await use.isEnabled());
        await click('.adaptive-performance summary');
        assert((await panel.locator('.adaptive-performance').innerText()).includes('No adaptive imports'));
        console.log(JSON.stringify({errors, warnings, title:await page.title(), url:page.url()}));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
