"""The direct Recipes page and the dashboard share one private collection."""
import json
from collections import OrderedDict
from pathlib import Path
from unittest.mock import Mock

from flask import session

from PushShoppingList.routes import main_routes as main
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_library_index as index, storage_service
from test_mobile_recipes import recipe_client
from test_recipe_food_review import URL, reviewed
from test_rules_editor import data_dir, rules_app


def cards(response):
    assert response.status_code == 200
    assert response.cache_control.private and response.cache_control.no_store
    return json.loads(response.get_data(as_text=True).split("data-library-index>", 1)[1].split("</script>", 1)[0])


def test_editor_category_changes_reach_cached_library_home_and_mobile_cards(recipe_client, monkeypatch):
    build = Mock(wraps=main.recipe_library_card)
    monkeypatch.setattr(main, "recipe_library_card", build)
    with recipe_client.application.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, {
            "source_url": URL, "recipe_title": "Papas a la Huancaína",
            "meal_type": "Dinner", "recipe_category": "MISC", "menu_section": "APPETIZERS",
        })

    assert cards(recipe_client.get("/recipes"))[0]["category"] == "APPETIZERS"
    initial_builds = build.call_count
    for meal_type, section, expected in (
        ("🥣 Soup", "Starters", "Soup"),
        ("", "Starters", "Starters"),
        ("", "", "APPETIZERS"),
    ):
        response = recipe_client.post("/api/cookbooks/test/recipe_categories", data={
            "recipe_url": URL, "meal_type": meal_type, "menu_section": section, "confirm_overwrite": "1",
        })
        assert response.status_code == 200
        assert cards(recipe_client.get("/sections/current-recipes"))[0]["category"] == expected
        assert build.call_count == initial_builds
        mobile = recipe_client.get("/sections/current-recipes?view=cards").get_json()["cards"]
        assert mobile[0]["category"] == expected
        home = recipe_client.get("/").get_data(as_text=True)
        recent = json.loads(home.split("data-recent-index>", 1)[1].split("</script>", 1)[0])
        assert recent[0]["category"] == expected
        initial_builds = build.call_count


def test_prepared_collection_is_shared_between_routes_and_scoped_to_user(reviewed, monkeypatch):
    review = Mock(wraps=main.recipe_food_rule_status)
    monkeypatch.setattr(main, "recipe_food_rule_status", review)
    assert reviewed.get("/sections/current-recipes?view=prepare").status_code == 204
    library = cards(reviewed.get("/recipes"))
    assert len(library) == 14 and library[0]["conflicts"] == 1
    assert cards(reviewed.get("/sections/current-recipes")) == library
    home = reviewed.get("/").get_data(as_text=True)
    recent = json.loads(home.split("data-recent-index>", 1)[1].split("</script>", 1)[0])
    assert len(recent) == 4
    for card, row in zip(recent, library):
        assert "ingredients" not in card and "search_terms" not in card
        assert card["has_ingredients"] == bool(row["ingredients"])
        assert card["cart"] == row["cart"]
        assert card["meal_plan"] == row["meal_plan"]
        for field in ("name", "url", "favorite", "rating", "time", "category", "ai_inferred",
                      "kcal_per_serving", "kcal_at_base", "review", "conflicts", "cookbook_name"):
            assert card.get(field) == row.get(field)
    assert review.call_count == 14
    other = reviewed.application.test_client()
    assert other.get("/recipes").status_code in (302, 401, 403)
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert cards(other.get("/recipes")) == []


def test_restart_reuses_only_valid_review_counts(reviewed, monkeypatch):
    review = Mock(wraps=main.recipe_food_rule_status)
    monkeypatch.setattr(main, "recipe_food_rule_status", review)
    library = cards(reviewed.get("/recipes"))
    with reviewed.application.test_request_context("/"):
        session["user_id"] = "user-a"
        cache = storage_service.user_data_root() / ".cache" / "recipe-reviews.json"
    assert URL not in cache.read_text(encoding="utf-8")
    monkeypatch.setattr(index, "_collections", OrderedDict())
    assert cards(reviewed.get("/recipes")) == library
    assert review.call_count == 14
    cache.write_text('"invalid"', encoding="utf-8")
    index._collections.clear()
    assert cards(reviewed.get("/recipes")) == library
    assert review.call_count == 28


def test_changes_only_rebuild_affected_cards_and_reviews(reviewed, monkeypatch):
    review = Mock(wraps=main.recipe_food_rule_status)
    card = Mock(wraps=main.recipe_library_card)
    monkeypatch.setattr(main, "recipe_food_rule_status", review)
    monkeypatch.setattr(main, "recipe_library_card", card)
    cards(reviewed.get("/recipes"))
    with reviewed.application.test_request_context("/"):
        session["user_id"] = "user-a"
        path = Path(edit.recipe_output_json_path(URL, output_folder=edit.OUTPUT_FOLDER))
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
        path.write_text(json.dumps(dict(saved, rating=4)), encoding="utf-8")
    assert cards(reviewed.get("/recipes"))[0]["rating"] == 4
    assert (card.call_count, review.call_count) == (15, 14)
    path.write_text(json.dumps(dict(saved, ingredients=["water"])), encoding="utf-8")
    assert cards(reviewed.get("/recipes"))[0]["conflicts"] == 0
    assert (card.call_count, review.call_count) == (16, 15)
    monkeypatch.setattr(main, "load_food_rules", lambda: {"avoid": [{"label": "Test", "terms": ["water"]}]})
    assert cards(reviewed.get("/recipes"))[0]["conflicts"] == 1
    assert review.call_count == 29
