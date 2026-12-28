"""Ingredient roles must never be mistaken for a store aisle or a purchase name."""
from copy import deepcopy

from flask import session
import pytest

from PushShoppingList.services import (
    ingredient_role, ingredient_type_service as types, recipe_edit_service as editor,
    recipe_url_service, recipe_preview_service as preview, recipe_pdf_settings as pdf,
    cookbook_service,
)
from test_ingredient_type_registry_management import sign_in
from test_rules_editor import rules_app

API = "/api/master-data/types/review"
URL = "https://example.test/soup"


@pytest.mark.parametrize("ingredient,size,buy,shown", [
    ("carrots", "large", "  LARGE   carrots ", ""),
    ("onion", "medium", "medium onions", ""),
    ("tomato", "", "tomatoes", ""),
    ("garlic cloves", "", "garlic bulbs", "garlic bulbs"),
    ("fresh lemon juice", "", "lemons", "lemons"),
    ("carrot", "small", "large carrots", "large carrots"),
])
def test_buy_as(ingredient, size, buy, shown):
    assert preview.preview_buy_as_name(dict(ingredient=ingredient, size=size, purchasable_item=buy)) == shown


def test_import_roles():
    from PushShoppingList.services.recipe_extract_service import _normalize_predicted_ingredients
    items = [{"ingredient":"rice"}, {"ingredient":"egg","optional":True},
             {"ingredient":"salt","section":"House blend"}, {"ingredient":"mint","ingredient_type":"garnish"}]
    for rows in (deepcopy(items), _normalize_predicted_ingredients(items)):
        ingredient_role.normalize_import_types({"ingredients":rows})
        assert [row["section"] for row in rows] == ["main","optional","House blend","garnish"]


def test_review_excludes_alternative_bundles_from_safe_selection():
    from PushShoppingList.services.ingredient_option_service import SUBSTITUTION_FIELDS
    lookup = ingredient_role.definitions(types.default_ingredient_type_registry_payload())
    for field in SUBSTITUTION_FIELDS:
        row = {"ingredient":"milk", "section":"misc", field:[{"ingredient":"coconut milk"}]}
        assert ingredient_role.classify(row, lookup)[0] == "review"


def test_legacy_custom_misc_is_preserved(rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    assert client.patch("/api/master-data/types/main",json={"show_in_recipe":True}).status_code == 200
    with types.master_data.recipe_master_connection(user_id="user-a") as db:
        db.execute("""UPDATE workspace_ingredient_types
                      SET id='existing-custom', is_seeded=0, show_in_recipe=NULL, show_in_pdf=NULL
                      WHERE id='misc' AND user_id='user-a'""")
        db.execute("""UPDATE workspace_ingredient_type_registry_seeds
                      SET seed_version='ingredient_types_v1' WHERE user_id='user-a'""")
    result = client.patch("/api/master-data/types/existing-custom",json={"show_in_pdf":True})
    assert result.status_code == 200
    entries = [t for t in result.json["registry"]["types"] if t["name"] == "Misc"]
    assert len(entries) == 1
    assert entries[0]["id"] == "existing-custom" and not entries[0]["seeded"]
    assert entries[0]["show_in_pdf"] and not entries[0]["show_in_recipe"]


def test_visibility_and_pdf_invalidation(rules_app):
    def read():
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            return [pdf.print_fields(dict(ingredients=[dict(ingredient="rice",section=t)]))
                    for t in ("main","misc","garnish")]
    client = rules_app.test_client()
    sign_in(client, "user-a")
    before = read()
    def change(**values):
        return client.patch("/api/master-data/types/misc",json=values)
    assert change(show_in_recipe="yes").status_code == 422
    assert change(show_in_recipe=True).status_code == 200
    assert read() == before
    assert change(show_in_pdf=True).status_code == 200
    current = read()
    assert current[1] != before[1] and current[::2] == before[::2]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert not next(t for t in types.ingredient_type_registry_payload()["types"] if t["id"] == "misc")["show_in_pdf"]


def test_review_and_undo(rules_app, monkeypatch):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    client.get("/admin/master-data/types")
    with client.session_transaction() as s:
        headers = {"X-CSRF-Token":s["admin_csrf"]}

    def post(action, status=200, scope="book:soup", **values):
        response = client.post(API, json=dict(action=action, scope=scope, **values), headers=headers)
        assert response.status_code == status, response.json
        return response.json

    monkeypatch.setattr(cookbook_service, "load_cookbooks_raw_payload", lambda: {
        "cookbooks":[dict(name="Soup", id="soup", recipes=[{"url":URL}])]})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        data = dict(source_url=URL, recipe_title="Soup", ingredients=[
            dict(ingredient="carrots", quantity="2", unit="each", section="misc", preparation="sliced",
                 size="large", purchasable_item="large carrots", store_section="Produce"),
            dict(ingredient="basil", section="garnish"),
            dict(ingredient="spice", section="Unknown role"),
            dict(ingredient="egg", optional=True, section="misc")])
        editor.save_recipe_output(URL, data)
        recipe_url_service.save_recipe_urls([URL])
    assert client.post(API, json={"action":"scan","scope":"library"}).status_code == 403
    assert post("books")["books"][0]["id"] == "book:soup"
    group = post("scan")["groups"][0]
    assert [i["kind"] for i in group["items"]] == ["safe","review","conflict"]
    assert post("scan", scope="library")["groups"]
    args = dict(token=group["token"], choices={group["items"][0]["id"]:"main"})
    post("apply", status=422, **args)
    post("apply", status=409, scope="library", confirmed=True, **args)
    post("apply", status=422, token=group["token"], choices={"unknown":"main"}, confirmed=True)
    update = post("apply", confirmed=True, **args)
    post("apply", status=409, confirmed=True, **args)
    def load():
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            return editor.load_recipe_output(URL)["ingredients"]
    current = load()
    assert current[0]["section"] == "main"
    for k in ("purchasable_item", "preparation", "unit", "size", "store_section"):
        assert current[0][k] == data["ingredients"][0][k]
    assert current[1]["section"] == "garnish"
    assert post("undo", token=update["undo"], confirmed=True)["count"] == 1
    assert load()[0]["section"] == "misc"
    post("undo", status=409, token=update["undo"], confirmed=True)
    latest = post("scan")["groups"][0]
    result = post("apply", token=latest["token"], choices={latest["items"][0]["id"]:"main"}, confirmed=True)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edited = editor.load_recipe_output(URL)
        edited["ingredients"][0]["preparation"] = "diced"
        editor.save_recipe_output_with_requirements(URL, edited, force_store_sections_from_recipe=False)
    post("undo", status=409, token=result["undo"], confirmed=True)
    assert load()[0]["preparation"] == "diced"
