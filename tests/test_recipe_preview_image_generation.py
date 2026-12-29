import base64
from io import BytesIO

import pytest
from PIL import Image

from PushShoppingList.routes import recipe_routes
from PushShoppingList.services import recipe_edit_service as editor, recipe_extract_service, storage_service
from test_recipe_save_backend import configure_recipe_save_storage, editable_payload, recipe_route_client, seed_recipe

URL = "https://example.test/preview-image"
ENDPOINT = "/api/recipe_preview/generate-image"


def png():
    buf = BytesIO()
    Image.new("RGB", (16, 16), "teal").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def setup(monkeypatch, tmp_path):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    seed_recipe(URL, equipment=[{"equipment": "pot", "equipment_image_url": "/static/old.png"}])
    monkeypatch.setattr(editor, "STEP_IMAGE_FOLDER", tmp_path / "images")
    monkeypatch.setattr(recipe_extract_service, "EXTRACTOR_FOLDER", tmp_path)
    monkeypatch.setattr(editor, "COVER_IMAGE_UPLOAD_FOLDER", tmp_path / "uploads" / "recipe_covers")
    monkeypatch.setattr(recipe_routes, "openai_usage_dashboard_for_user", lambda user: {})
    calls = []

    def generate(recipe, title, prompt, purpose, provider=None):
        calls.append((prompt, purpose))
        return png(), "openai", False, prompt

    monkeypatch.setattr(editor, "generate_recipe_detail_image_bytes", generate)
    monkeypatch.setattr(editor, "generate_recipe_cover_image_bytes_for_provider",
                        lambda *args: (png(), "openai", "ai_generated_image", False, "Soup photo"))
    return recipe_route_client(), calls


def candidate(client, kind="equipment", item=None, index=0):
    response = client.post(ENDPOINT, json={"url": URL, "kind": kind, "item": item or {"equipment": "toothpick"}})
    assert response.status_code == 200, response.json
    assert "no-store" in response.headers["Cache-Control"]
    data = response.json
    assert base64.b64decode(data["image"].split(",")[1]) == png()
    return {"image": data["image"], "proof": data["proof"], "index": index}


def save(client, images, **fields):
    return client.post("/api/recipe", json={"original_url": URL, "recipe": editable_payload(URL, **fields),
                                            "preview_images": images})


def test_unsaved_candidates_do_not_write_and_apply_once(setup, tmp_path):
    client, calls = setup
    before = editor.load_recipe_output(URL)
    tool = candidate(client, index=1)
    step = candidate(client, "step", {"instruction": "Simmer."})
    ingredient = candidate(client, "ingredient", {"ingredient": "broth"})
    assert "toothpick" in calls[0][0]
    assert not (tmp_path / "images").exists()
    assert before == editor.load_recipe_output(URL)
    response = save(client, [tool, step, ingredient], equipment=[{"equipment": "pot"}, {"equipment": "toothpick"}])
    assert response.status_code == 200, response.json
    saved = editor.load_recipe_output(URL)
    assert len(calls) == 3
    assert saved["equipment"][0]["equipment_image_url"] == "/static/old.png"
    for row, kind in [(saved["equipment"][1], "equipment"), (saved["instructions"][0], "step"),
                      (saved["ingredients"][0], "ingredient")]:
        assert row[kind + "_image_source"] == "ai_generated_image"
        assert (tmp_path / "images" / row[kind + "_image_url"].split("/")[-1]).read_bytes() == png()


def test_cover_candidate_is_staged_until_save(setup, tmp_path):
    client, _ = setup
    cover = candidate(client, "cover")
    assert not (tmp_path / "uploads" / "recipe_covers").exists()
    result = save(client, [cover])
    assert result.status_code == 200, result.json
    assert editor.load_recipe_output(URL)["cover_image"]["source"] == "ai_generated_image"


def test_candidate_ownership_and_target(setup, monkeypatch):
    client, calls = setup
    before = editor.load_recipe_output(URL)
    tool = candidate(client)
    assert save(client, [tool]).status_code == 409
    assert save(client, [{**tool, "proof": "invalid"}]).status_code == 422
    assert save(client, [{**tool, "image": "data:image/png;base64,AQID"}]).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(storage_service, "active_user_id", lambda: "another-user")
        assert save(client, [tool]).status_code == 403
    assert before == editor.load_recipe_output(URL)
    assert len(calls) == 1


def test_failed_write_can_retry_without_new_generation(setup, monkeypatch):
    client, calls = setup
    tool = candidate(client, item={"equipment": "pot"})
    before = editor.load_recipe_output(URL)
    removed = []
    from PushShoppingList.services import recipe_preview_image_service as previews
    with monkeypatch.context() as patch:
        patch.setattr(previews, "remove_new_local_artifact_family", removed.append)
        def fail(*args, **kwargs):
            raise OSError("save failed")
        patch.setattr(editor, "save_recipe_output_with_requirements", fail)
        assert save(client, [tool]).status_code == 500
    assert removed and editor.load_recipe_output(URL) == before
    assert save(client, [tool]).status_code == 200
    assert len(calls) == 1


def test_invalid_name_limits_and_timeout(setup, monkeypatch):
    client, calls = setup
    data = {"url": URL, "kind": "equipment", "image_provider": "openai", "item": {"equipment": "pot"}}
    assert client.post(ENDPOINT, json={**data, "item": {}}).status_code == 422
    with monkeypatch.context() as patch:
        patch.setattr(recipe_routes, "openai_usage_dashboard_for_user", lambda user: {"monthly_tokens_remaining": 0})
        assert client.post(ENDPOINT, json=data).status_code == 429
    assert not calls
    def fail(*args, **kwargs):
        raise TimeoutError()
    monkeypatch.setattr(editor, "generate_recipe_detail_image_bytes", fail)
    assert client.post(ENDPOINT, json=data).status_code == 504


def test_exhausted_allowance_permits_only_local_generation(setup, monkeypatch):
    client, paid_calls = setup
    monkeypatch.setattr(recipe_routes, "openai_usage_dashboard_for_user", lambda user: {"monthly_budget_remaining": 0})
    monkeypatch.setattr(editor, "title_image_fallback_provider", lambda: editor.TITLE_IMAGE_PROVIDER_OPENAI)
    monkeypatch.setattr(editor, "generate_recipe_detail_image_bytes_for_provider",
                        lambda provider, *args: (png(), provider, False, "Bowl"))
    data = {"url": URL, "kind": "equipment", "item": {"equipment": "bowl"},
            "image_provider": editor.TITLE_IMAGE_PROVIDER_COMFYUI}
    assert client.post(ENDPOINT, json=data).status_code == 200
    assert not paid_calls

    def unavailable(*args):
        raise editor.TitleImageGenerationError("unavailable", "Local provider unavailable.")

    monkeypatch.setattr(editor, "generate_recipe_cover_image_bytes_for_provider", unavailable)
    monkeypatch.setattr(editor, "generate_recipe_cover_image_with_openai", lambda *args: pytest.fail("paid fallback"))
    assert client.post(ENDPOINT, json={**data, "kind": "cover"}).status_code == 503


def test_generate_review_and_save_custom_equipment(monkeypatch, tmp_path):
    from test_recipe_preview_quick_edit import IMAGE_FIXTURE, run_quick_edit

    calls = []
    monkeypatch.setattr(recipe_routes, "openai_usage_dashboard_for_user", lambda user: {})
    monkeypatch.setattr(editor, "STEP_IMAGE_FOLDER", tmp_path / "images")

    def generate(recipe, title, prompt, purpose, provider=None):
        calls.append(prompt)
        return png(), "openai", False, prompt

    monkeypatch.setattr(editor, "generate_recipe_detail_image_bytes", generate)
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(6500);
        const heading = preview.locator('.recipe-preview-heading');
        const endpoint = base+'/api/recipe_preview/generate-image';
        let requests = 0;
        await page.route('**/static/generated/recipe_steps/**', r => r.fulfill({contentType:'image/png',body:png}));
        await page.route(endpoint, async r => {
            requests++;
            assert.equal(r.request().postDataJSON().item.equipment,'toothpick');
            if (requests === 1) {
                await new Promise(resolve=>setTimeout(resolve,400));
                return r.fulfill({status:429,json:{ok:false,error:'AI allowance exhausted.'}});
            }
            return r.continue();
        });
        await click('Add equipment');
        const field = dialog.locator('input[name=value]');
        await field.fill('toothpick');
        await field.press('Tab');
        await dialog.getByRole('button',{name:/Image management/}).click();
        const mode = dialog.locator('[name=mode]');
        await mode.selectOption('generate');
        assert.equal(requests,0);
        await click('Generate Image',dialog);
        assert(await dialog.locator('[data-generate][aria-busy=true]').isDisabled());
        assert(await dialog.locator('button[type=submit]').isDisabled());
        await dialog.getByText('AI allowance exhausted.').waitFor();
        await click('Retry',dialog);
        const photo = dialog.locator('[data-candidate] img');
        await photo.waitFor();
        await photo.click();
        await dialog.locator('#recipeImageLightbox.open').waitFor();
        await page.keyboard.press('Escape');
        await click('Done',dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(),/Use Image/);
        await click('Discard',dialog);
        assert.equal(await mode.inputValue(),'keep');
        await mode.selectOption('generate');
        await click('Generate Image',dialog);
        await click('Use Image',dialog);
        await field.fill('spoon');
        assert.equal(await photo.count(),0);
        await field.fill('toothpick');
        await field.press('Tab');
        await click('Generate Image',dialog);
        await click('Regenerate',dialog);
        await click('Use Image',dialog);
        assert.equal(saves,0);
        await render('Done',dialog);
        const pending = preview.locator('[data-quick-kind=equipment] .quick-candidate-view img');
        await pending.waitFor();
        await pending.click();
        const viewer = page.locator('#recipeImageLightbox.open');
        assert.equal(await viewer.locator('h2 small').textContent(), 'AI-generated preview');
        await viewer.locator('[data-in]').click();
        assert.equal(await viewer.locator('output').innerText(), '150%');
        await page.keyboard.press('Escape');
        assert(await pending.evaluate(img => document.activeElement === img.closest('button')));
        assert.equal(saves,0);
        await render('Undo',heading);
        assert.equal(await pending.count(),0);
        await render('Redo',heading);
        await pending.waitFor();
        await render('Move equipment up',row('equipment',2));
        await click('Edit equipment image',row('equipment',1));
        await photo.waitFor();
        await click('Discard',dialog);
        await click('Cancel',dialog);
        await pending.waitFor();
        await click('Save Changes',heading);
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        assert.equal(requests,5);
        await render('Quick Edit',heading);
        await click('Edit equipment image',row('equipment',1));
        assert.equal(await field.inputValue(),'toothpick');
        await dialog.locator('[data-current] img').waitFor();
        assert.equal(await mode.inputValue(),'keep');
        await click('Cancel',dialog);
    """)
    assert len(calls) == 4
    assert saved["equipment"][1]["equipment"] == "toothpick"
    assert saved["equipment"][1]["equipment_image_source"] == "ai_generated_image"
    assert not saved["equipment"][0].get("equipment_image_url")


def test_generation_stays_local_to_recipe_and_supports_shared_dialogs(monkeypatch, tmp_path):
    from PushShoppingList.services import recipe_master_data_service
    from test_recipe_preview_quick_edit import IMAGE_FIXTURE, run_quick_edit
    from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID

    monkeypatch.setattr(recipe_routes, "openai_usage_dashboard_for_user", lambda user: {})
    monkeypatch.setattr(editor, "STEP_IMAGE_FOLDER", tmp_path / "images")
    monkeypatch.setattr(recipe_extract_service, "EXTRACTOR_FOLDER", tmp_path)
    monkeypatch.setattr(editor, "COVER_IMAGE_UPLOAD_FOLDER", tmp_path / "uploads" / "recipe_covers")
    monkeypatch.setattr(editor, "generate_recipe_detail_image_bytes",
                        lambda recipe, title, prompt, purpose, provider=None: (png(), "openai", False, prompt))
    monkeypatch.setattr(editor, "generate_recipe_cover_image_bytes_for_provider",
                        lambda *args: (png(), "openai", "ai_generated_image", False, "Soup photo"))
    saved = run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(8000);
        const requests = [];
        await page.route('**/static/generated/recipe_steps/**', r => r.fulfill({contentType:'image/png',body:png}));
        await page.route(base+'/api/recipe_preview/generate-image', r => {
            requests.push(r.request().postDataJSON().kind);
            return r.continue();
        });
        const accept = async () => {
            await dialog.locator('select[name=mode]').selectOption('generate');
            await click('Generate Image',dialog);
            await click('Use Image',dialog);
            await render('Done',dialog);
        };
        await click('Edit equipment image',row('equipment'));
        const original = dialog.locator('[data-current] img');
        await original.waitFor();
        assert.equal(await original.getAttribute('src'),'/static/test-master.png');
        await accept();
        await click('Edit ingredient',row('ingredient'));
        await dialog.locator('summary').filter({hasText:'Ingredient image'}).click();
        await accept();
        await click('Edit step image',row('step'));
        await accept();
        await coverAction('Generate image with AI');
        assert.equal(await dialog.locator('select[name=mode]').inputValue(),'generate');
        await accept();
        assert.match(await preview.locator('[data-preview-image] img').getAttribute('src'),/^data:image/);
        await click('Add equipment');
        assert.equal(await dialog.locator('select[name=mode]').inputValue(),'keep');
        await click('Cancel',dialog);
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action=edit]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        assert.deepEqual(requests,['equipment','ingredient','step','cover']);
    """, master_equipment=[{"equipment":"oven","equipment_image_url":"/static/test-master.png"}])
    assert saved["equipment"][0]["equipment_image_source"] == "ai_generated_image"
    assert saved["ingredients"][0]["ingredient_image_source"] == "ai_generated_image"
    assert saved["instructions"][0]["step_image_source"] == "ai_generated_image"
    assert saved["cover_image"]["source"] == "ai_generated_image"
    master = recipe_master_data_service.master_record_for_name("equipment", RECIPE_SAVE_TEST_USER_ID, "oven")
    assert master["image_url"] == "/static/test-master.png"


def test_cancel_during_generation_does_not_update_another_row(monkeypatch, tmp_path):
    from test_recipe_preview_quick_edit import IMAGE_FIXTURE, run_quick_edit

    run_quick_edit(monkeypatch, tmp_path, IMAGE_FIXTURE + r"""
        page.setDefaultTimeout(7000);
        const endpoint = base+'/api/recipe_preview/generate-image';
        let finish;
        const gate = new Promise(resolve => { finish = resolve; });
        let count = 0;
        await page.route(endpoint, async route => {
            count++;
            await gate;
            await route.fulfill({json:{ok:true,image:'data:image/png;base64,'+png.toString('base64'),proof:'late'}})
                .catch(() => {}); // The dialog can abort before fulfillment.
        });
        const pending = page.waitForRequest(endpoint);
        await click('Edit equipment image',row('equipment'));
        await dialog.locator('[name=mode]').selectOption('generate');
        await click('Generate Image',dialog);
        await pending;
        await dialog.locator('[data-generate]').evaluate(el=>el.click());
        await click('Cancel',dialog);
        await click('Edit equipment image',row('equipment',1));
        finish();
        await dialog.locator('[name=mode]').selectOption('generate');
        await dialog.getByRole('button',{name:'Generate Image',exact:true}).waitFor();
        assert.equal(await dialog.locator('[data-candidate] img').count(),0);
        await click('Cancel',dialog);
        assert.equal(count,1);
        assert.equal(saves,0);
        assert.equal(await preview.locator('.has-change').count(),0);
        assert.deepEqual(await snapshot(),draft);
    """)


def test_retired_equipment_model_reports_admin_remedy_without_provider_call(setup, monkeypatch):
    from PushShoppingList.services.openai_model_health import RetiredModelError

    client, calls = setup

    def retired(*args, **kwargs):
        raise RetiredModelError("The configured model has retired. Choose a replacement in AI Model Management.")

    monkeypatch.setattr(editor, "generate_recipe_detail_image_bytes", retired)
    for admin in (False, True):
        monkeypatch.setattr(recipe_routes, "is_admin_user", lambda user: admin)
        response = client.post(ENDPOINT, json={"url": URL, "kind": "equipment", "item": {"equipment": "toothpick"}})
        assert response.status_code == 422
        assert response.json["model_settings"] is admin
        assert "retired" in response.json["error"]
        assert not calls
