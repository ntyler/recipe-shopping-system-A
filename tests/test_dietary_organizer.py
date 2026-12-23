"""Organizer previews never write settings or send profile identities to a provider."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from PushShoppingList.services import dietary_organizer as org
from PushShoppingList.services import food_rules_service as food
from PushShoppingList.services import openai_model_service as models
from PushShoppingList.services import openai_usage_service as usage
from test_food_profiles import client, draft, save
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app, data_dir
from test_store_permissions import sign_in

URL = "/api/food_rules/organize"


def payload(client):
    doc = draft(client)
    return dict(consent=True, revision=doc["dietary"]["revision"], rules=[
        dict(id=entry["id"], category=key, terms=rule["terms"])
        for key, items in doc["food_rules"].items()
        for entry, rule in zip(doc["dietary"]["rows"][key], items)
    ])


@pytest.fixture
def calls(monkeypatch):
    calls = []
    monkeypatch.setattr(models, "model_value_for_env", lambda key: ("gpt-5.4-mini", "default"))
    monkeypatch.setattr(models, "load_openai_model_cache", lambda: {"models": ["gpt-5.4-mini"]})

    def complete(client, body, **kwargs):
        calls.append((body, kwargs))
        rows = json.loads(body["messages"][1]["content"])["rules"]
        groups = {}
        for r in rows:
            name = "Organic Shopping" if "organic" in r["terms"] else "Food Additives"
            group = groups.setdefault(name, dict(words=name.lower().split(), purpose="source",
                                                 kind="Dietary preference", members=[]))
            group["members"].append(dict(id=r["id"], category=r["category"], term=r["terms"][0]))
        return SimpleNamespace(usage={"prompt_tokens":100,"completion_tokens":50},
                               choices=[SimpleNamespace(message=SimpleNamespace(
            content=json.dumps({"profiles": list(groups.values())})))])

    monkeypatch.setattr(food, "throttled_chat_completion", complete)
    monkeypatch.setattr(food, "record_openai_usage", lambda response, action, model: calls.append((action, model)))
    return calls


def test_organize_from_shopping_profile_editor(client, calls):
    data = payload(client)
    page = client.get("/sections/rules?viewer_user_id=user-a&edit_person=me")
    scoped = json.loads(page.get_data(as_text=True).split('id="rulesEditorData">')[1].split("</script>")[0])
    data.update(edit_person="me", revision=scoped["dietary"]["revision"])
    result = client.post(URL, json=data)
    assert result.status_code == 200, result.data
    assert result.get_json()["revision"] == data["revision"]
    assert payload(client)["revision"] != data["revision"]


def test_scoped_preview_17_rules_usage_and_revision(client, tmp_path, calls):
    doc = draft(client)
    for term in ["bha", "bht", "red dye", "msg", "corn syrup", "sweeteners", "hydrogenated oil",
                 "potassium bromate", "propyl paraben", "titanium dioxide", "chocolate liquor", "kelp", "gluten-free"]:
        key = "review" if term in ("kelp","gluten-free") else "avoid"
        doc["food_rules"][key].append(dict(label="Label for "+term, terms=[term]))
        doc["dietary"]["rows"][key].append(dict(id=uuid4().hex, independent=True, origin="manual"))
    assert save(client,doc).status_code == 200
    path = data_dir(tmp_path) / "food_rules.json"
    original = path.read_bytes()
    data = payload(client)
    result = client.post(URL,json=data)
    assert result.status_code == 200 and "no-store" in result.headers["Cache-Control"]
    assert sorted(m["id"] for p in result.json["profiles"] for m in p["members"]) == sorted(
        r["id"] for r in data["rules"])
    assert len(data["rules"]) == 17
    assert path.read_bytes() == original
    (body, kwargs), usage = calls
    assert usage == (org.ACTION, "gpt-5.4-mini")
    assert kwargs["action_name"] == org.ACTION and not body["store"]
    assert "openai_usage_dashboard" in result.json
    assert all(v not in str(body) for v in (data["revision"], data["rules"][0]["id"], "user-a", "Label for"))
    assert save(client,draft(client)).status_code == 200
    assert client.post(URL,json=data).status_code == 409
    sign_in(client,"user-b")
    assert client.post(URL,json=data).status_code == 409
    data["revision"] = draft(client)["dietary"]["revision"]
    assert client.post(URL,json=data).status_code == 400
    assert len(calls) == 2


def test_usage_ledger_has_cost_but_no_terms(client, calls, monkeypatch):
    monkeypatch.setattr(food, "record_openai_usage", usage.record_openai_usage)
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MODEL_RATES_JSON", json.dumps({
        "gpt-5.4-mini": {"inputCostPer1MTokens": 1, "outputCostPer1MTokens": 2}}))
    monkeypatch.setenv("SHOPPING_APP_OPENAI_FEATURE_COSTS_JSON", "{}")
    assert client.post(URL,json=payload(client)).status_code == 200
    record = usage.load_openai_usage_payload(usage.openai_usage_file_for_user("user-a"), user_id="user-a")["records"][-1]
    assert record["feature"] == org.ACTION and record["totalTokens"] == 150
    assert record["estimatedCostUsd"] == pytest.approx(0.0002)
    assert "organic" not in str(record)


def test_unauthorized_or_unsafe_request(rules_app, client, calls):
    assert rules_app.test_client().post(URL,json={},headers={"X-Requested-With":"fetch"}).status_code == 401
    data = payload(client)
    for invalid in [dict(consent=False),dict(rules=[]),dict(rules=data["rules"]*2),dict(new_ids=["oops"])]:
        assert client.post(URL,json={**data,**invalid}).status_code == 400
    for change in (dict(terms=["Hashimoto's"]),dict(terms=["a@b.com"]),dict(terms=[]),
                   dict(id=uuid4().hex),dict(category="bad")):
        assert client.post(URL,json={**data,"rules":[{**data["rules"][0],**change}]}).status_code == 400
    assert not calls


@pytest.mark.parametrize("failure",["invalid","unknown","incomplete","duplicate","medical","type","html","term"])
def test_invalid_provider_suggestions(client, calls, monkeypatch, failure):
    data = payload(client)
    before = draft(client)
    item = dict(id=0,category="avoid",term="organic")
    group = dict(words=["organic"],purpose="source",kind="Dietary preference",members=[item])
    data["rules"] = data["rules"][:1]
    if failure == "unknown":
        item["id"] = 9
    if failure == "incomplete":
        group["members"] = []
    if failure == "duplicate":
        group["members"].append(item)
    if failure == "medical":
        group["words"] = ["hashimoto"]
    if failure == "type":
        group["kind"] = "Food allergy"
    if failure == "html":
        group["words"] = ["<script>"]
    if failure == "term":
        item["term"] = "unknown"
    raw = "[]" if failure == "invalid" else json.dumps({"profiles":[group]})
    monkeypatch.setattr(org,"_request", lambda *args: SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=raw))]))
    assert client.post(URL,json=data).status_code == 422
    assert draft(client) == before


def test_runtime_model_selection_and_fallback(monkeypatch):
    monkeypatch.setattr(models,"sync_openai_model_environment_from_overrides",lambda:None)
    monkeypatch.setattr(models,"load_openai_model_overrides",lambda:{})
    for name in (org.MODEL_KEY,"OPENAI_FOOD_RULES_MODEL","OPENAI_RECIPE_MODEL"):
        monkeypatch.delenv(name,raising=False)
    assert models.model_value_for_env(org.MODEL_KEY)[0] == "gpt-5.4-mini"
    for key,value in (("OPENAI_RECIPE_MODEL","gpt-5.4"),("OPENAI_FOOD_RULES_MODEL","gpt-5.5"),
                      (org.MODEL_KEY,"gpt-6-luna")):
        monkeypatch.setenv(key,value)
        assert models.model_value_for_env(org.MODEL_KEY)[0] == value


@pytest.mark.parametrize("model",["retired","missing","gpt-image-1"])
def test_failed_health_blocks_request(client, calls, monkeypatch,model):
    monkeypatch.setattr(models,"model_value_for_env",lambda key:(model,"admin override"))
    monkeypatch.setattr(models,"load_openai_model_cache",lambda:{
        "models":["gpt-5.4-mini","retired"],"shutdown_dates":{"retired":"2000-01-01"}})
    assert client.post(URL,json=payload(client)).status_code == 422
    assert not calls


def test_browser_organizer(rules_app, calls):
    script = Path(__file__).with_name("browser") / "dietary_organizer.cjs"
    result = run_browser(rules_app,script.read_text(encoding="utf-8"),{"screens":os.getenv("RULES_QA")})
    assert result["errors"] == []
