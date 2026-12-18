"""Rules & Automation uses one persistent editor and per-account storage."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import food_rules_service as food
from PushShoppingList.services import user_account_service as accounts
from test_guest_demo_access import configure_guest_demo_paths
from test_ingredient_image_lightbox import run_browser
from test_recipe_save_backend import configure_recipe_save_storage
from test_store_permissions import create_user, sign_in


def data_dir(tmp_path, user="user-a"):
    return tmp_path / "user-data" / user / "recipe-extractor" / "data"


@pytest.fixture
def rules_app(tmp_path, monkeypatch):
    configure_guest_demo_paths(monkeypatch, tmp_path)
    configure_recipe_save_storage(monkeypatch, tmp_path)
    accounts.save_users({"users": [create_user(user, user + "@example.com") for user in ("user-a", "user-b")]})
    for user in ("user-a", "user-b"):
        folder = data_dir(tmp_path, user)
        folder.mkdir(parents=True, exist_ok=True)
        for name, payload in {
            "home_address": {"label": "Home", "street": "42 Market Street", "apartment": "Unit 2",
                             "city": "Indianapolis", "state": "IN", "zip": "46204", "country": "United States"},
            "store_settings": {
                "stores": {key: {"label": label, "url": f"https://{key}.example.com"}
                           for key, label in [("aldi", "ALDI"), ("meijer", "Meijer"), ("target", "Target")]},
                "enabled_stores": ["aldi", "meijer"],
            },
            "food_rules": {
                "require": [{"label": "Certified organic", "terms": ["organic"]}],
                "avoid": [{"label": "No citric acid", "terms": ["citric acid"]},
                          {"label": "No nitrates", "terms": ["nitrate", "nitrates", "sodium nitrate"]},
                          {"label": "No nitrites", "terms": ["nitrite", "nitrites", "sodium nitrite"]}],
            },
        }.items():
            (folder / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")

    def suggest(*args, **kwargs):
        request = json.loads(args[1]["messages"][-1]["content"])
        message = SimpleNamespace(content=json.dumps({"suggestions": [
            {"index": row["index"], "category": "require", "label": "Gluten-free", "terms": ["gluten-free"]}
            if row["instruction"] == "Gluten-free" else
            {"index": row["index"], "category": "avoid", "label": "No dyes", "terms": ["red 40"]}
            for row in request
        ]}))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setenv("OPENAI_API_KEY", "mock-for-rules-tests")
    monkeypatch.setattr(food, "get_openai_client", lambda: None)
    monkeypatch.setattr(food, "record_openai_usage", lambda *args, **kwargs: None)
    monkeypatch.setattr(food, "throttled_chat_completion", suggest)
    app = create_app({"TESTING": True})

    @app.get("/test-rules")
    def start():
        session["user_id"] = "user-a"
        return redirect("/#settingsWorkspaceSection")

    return app


def test_rules_permissions_and_account_isolation(rules_app, tmp_path):
    client = rules_app.test_client()
    headers = {"X-Requested-With": "fetch"}
    for path in ("food_rules", "rules_display/home_stores", "rules_display/best_product_ranking",
                 "rules_display/saved_product_choices", "food_rules/suggest"):
        assert client.post("/api/" + path, headers=headers, json={}).status_code == 401
    sign_in(client, "user-a")
    assert client.post("/api/rules_display/home_stores", json={}).status_code == 400
    assert client.post("/api/rules_display/other", json={"rows": []}).status_code == 400
    assert client.post("/api/rules_display/best_product_ranking", json={
        "rows": [{"label": "Test", "value": "Only for user-a"}],
    }).status_code == 200
    assert b"Only for user-a" in client.get("/sections/rules").data
    sign_in(client, "user-b")
    assert b"Only for user-a" not in client.get("/sections/rules").data
    assert not (data_dir(tmp_path, "user-b") / "rules_display.json").exists()


def test_suggestions_require_consent_and_explicit_save(rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    original = client.get("/api/food_rules").json["food_rules"]
    payload = {"requests": [{"text": "Avoid dyes", "target": "avoid"}]}
    assert client.post("/api/food_rules/suggest", json=payload).status_code == 400
    preview = client.post("/api/food_rules/suggest", json={**payload, "consent": True, "preview_only": False})
    assert preview.json["suggestions"][0]["label"] == "No dyes"
    assert client.get("/api/food_rules").json["food_rules"] == original


def test_rules_editor(rules_app, tmp_path):
    other = data_dir(tmp_path, "user-b")
    before = {path: path.read_bytes() for path in other.glob("*.json")}
    scenario = Path(__file__).with_name("browser") / "rules_editor.cjs"
    report = run_browser(rules_app, scenario.read_text(encoding="utf-8"), {"screens": os.getenv("RULES_QA")})
    assert report["errors"] == []
    assert {path: path.read_bytes() for path in other.glob("*.json")} == before
    address = json.loads((data_dir(tmp_path) / "home_address.json").read_text(encoding="utf-8"))
    assert address["label"] == "Home"
