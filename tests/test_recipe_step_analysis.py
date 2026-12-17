"""Analysis is advisory, request-scoped, and never writes a recipe."""
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from PushShoppingList.services import recipe_step_analysis_service as service
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage, recipe_route_client


URL = "/api/recipe/analyze_steps"


@pytest.fixture
def draft(monkeypatch, tmp_path):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    return recipe_route_client(), {
        "title": "Corn Spoon Bread", "fields": ["section", "ingredient", "missingEquipment"],
        "targets": [2], "steps": [{"text": "Preheat to 350°F."}, {"text": "Whisk eggs in a baking dish."}],
        "ingredient": [{"name": "egg", "ingredient_id": 45}], "user_id": "untrusted",
    }


def test_scoped_analysis_usage_and_exact_master_hints(draft, monkeypatch):
    client, data = draft
    md = service.masters
    md.sync_recipe_master_records("https://test/other", user_id=RECIPE_SAVE_TEST_USER_ID,
                                  recipe_data={"equipment": [{"equipment": "baking dish"}]})
    md.sync_recipe_master_records("https://test/other", user_id="another",
                                  recipe_data={"equipment": [{"equipment": "whisk"}]})
    data["missing"] = {"equipment": ["whisk"]}
    ai = service.ai
    usage = []
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr(ai, "get_openai_client", lambda: SimpleNamespace(with_options=lambda **kw: object()))
    monkeypatch.setattr(ai, "record_openai_usage", lambda _, action, **kw: usage.append((action, kw["user_id"])))
    monkeypatch.setattr(ai, "resolve_cookbook_item_model", lambda: ("test", "mock"))

    def completion(_, payload, **kwargs):
        prompt = json.loads(payload["messages"][1]["content"])
        assert "user_id" not in prompt and "ingredient_id" not in prompt["ingredient"][0]
        assert prompt["targets"] == [2] and len(prompt["steps"]) == 2
        text = json.dumps({"steps": [
            {"step": 1, "section": "Invalid target"},
            {"step": 2, "section": "Mixing", "time": "25 hours", "equipment": [{"item": 1}],
             "ingredient": [{"item": 1, "evidence": "eggs"}, {"item": 5, "evidence": "eggs"},
                            {"item": 1, "evidence": "fake"}],
             "missingEquipment": [{"name": "baking dish", "evidence": "in a baking dish"},
                                  {"name": "oven", "evidence": "eggs"}]},
        ]})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    monkeypatch.setattr(ai, "throttled_chat_completion", completion)
    response = client.post(URL, json=data).get_json()
    assert response["status"] == "complete"
    assert usage == [(service.ACTION, RECIPE_SAVE_TEST_USER_ID)]
    assert response["steps"] == [{"step": 2, "section": "Mixing", "ingredient": [{"item": 1, "evidence": "eggs"}],
                                  "missingEquipment": [{"name": "baking dish", "evidence": "in a baking dish"}]}]
    assert response["hints"]["equipment"] == [{"name": "baking dish", "master": "baking dish"}]


@pytest.mark.parametrize("invalid", [{"steps": []}, {"targets": [0]}, {"targets": [True]}, {"fields": ["delete"]}])
def test_invalid_request_does_not_call_ai(draft, invalid, monkeypatch):
    client, data = draft
    monkeypatch.setattr(service, "request_analysis", lambda *_: pytest.fail("unexpected AI request"))
    assert client.post(URL, json={**data, **invalid}).status_code == 400
    assert client.post(URL, json={**data, "fields": ["time"]}).get_json()["status"] == "local"
    with client.session_transaction() as session:
        session.clear()
    assert client.post(URL, json=data).status_code == 403


@pytest.mark.parametrize("failure", [True, False])
def test_provider_fallback(draft, failure, monkeypatch):
    client, data = draft

    def unavailable(*_):
        if failure:
            raise TimeoutError()
        return {"steps": "invalid"}

    monkeypatch.setattr(service, "request_analysis", unavailable)
    response = client.post(URL, json=data).get_json()
    assert response["status"] == "unavailable" and response["steps"] == []


def test_suggestion_rules_for_ambiguous_optional_and_existing_links(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for step suggestion tests")
    scripts = Path(__file__).resolve().parents[1] / "PushShoppingList/static/js"
    (tmp_path / "package.json").write_text('{"type":"module"}')
    for name in ("recipe-step-suggestions.js", "recipe-preview-step-detection.js"):
        shutil.copyfile(scripts / name, tmp_path / name)
    script = r"""
        import assert from 'node:assert/strict';
        import {fields, suggestions, selectedChanges, applyChanges} from './recipe-step-suggestions.js';
        const recipe = {
            fields:Object.keys(fields), mode:'fill', targets:[1],
            ingredient:[{name:'caster sugar',aliases:[]},{name:'brown sugar',aliases:[]},
                {name:'cilantro',aliases:['coriander leaves'],optional:true}],
            equipment:[{name:'skillet',aliases:[]},{name:'oven',aliases:[]}],
            steps:[{text:'Cook the sugar and coriander leaves in a frying pan over low heat for 2 to 4 minutes.',
                time:'5 min',ingredient:[],equipment:['oven']}]
        };
        const ai = {steps:[{step:1,ingredient:[{item:1,evidence:'sugar'}],
            missingIngredient:[{name:'dry ingredients',evidence:'dry ingredients'}]}]};
        const cards = suggestions(recipe,ai);
        const changes = cards[0].changes;
        assert.deepEqual(selectedChanges(cards).map(c=>c.value),['Cooking','low heat']);
        assert.deepEqual(changes.find(c=>c.status==='Ambiguous').candidates,['caster sugar','brown sugar']);
        assert.equal(changes.find(c=>c.status==='Optional').value,'cilantro');
        assert.equal(changes.find(c=>c.status==='Add link').value,'skillet');
        assert(!changes.some(c=>c.status==='Missing' || c.key==='time' || c.value==='caster sugar'));
        recipe.mode = 'review';
        ai.steps[0].equipment = [{item:2,remove:true,evidence:'frying pan'}];
        const [review] = suggestions(recipe,ai);
        const replace = review.changes.find(c=>c.status==='Replace');
        assert.equal(replace.value,'2 to 4 min');
        assert.equal(replace.checked,false);
        const remove = review.changes.find(c=>c.remove);
        assert.equal(remove.checked,false);
        const start = {equipment_used:['oven'],image:'kept'};
        const edits = [remove,...review.changes.filter(c=>c.value==='skillet')];
        const after = applyChanges(start,edits);
        assert.deepEqual(after.equipment_used,['skillet']);
        assert.deepEqual(applyChanges(after,edits),after);
        assert.equal(after.image,'kept');
        assert.deepEqual(start.equipment_used,['oven']);
    """
    subprocess.run([node, "--input-type=module", "-e", script], check=True, cwd=tmp_path, timeout=15)
