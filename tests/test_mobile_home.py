"""Exercise Home with the actual app shell, navigation and lazy sections."""
import json
from datetime import timedelta
from pathlib import Path

from flask import request, session as flask_session

from test_ingredient_image_lightbox import run_browser
from test_rules_editor import data_dir, rules_app

from PushShoppingList.routes import main_routes
from PushShoppingList.services import cookbook_service, recipe_edit_service, recipe_url_service


def test_mobile_home_layout_and_navigation(rules_app, tmp_path, monkeypatch):
    original = main_routes.meal_plan_home_preview
    recipes = [
        dict(name=name, url=f"https://example.com/dish{i}", cover_image={}, meal_type="Appetizer")
        for i, name in enumerate(("Papas a la Huancaína", "Milk Bread", "Chocolate Cake", "Tacos", "Soup"))
    ]
    output = data_dir(tmp_path) / "output"
    output.mkdir(exist_ok=True)
    monkeypatch.setattr(recipe_edit_service, "OUTPUT_FOLDER", output)
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        for recipe in recipes:
            recipe_url_service.save_recipe_url_name(recipe["url"], recipe["name"])
            recipe_edit_service.save_recipe_output(recipe["url"], {
                "source_url": recipe["url"], "recipe_title": recipe["name"], "favorite": False,
                "rating": 2, "servings": "8", "cook_time": "30 min", "meal_type": "Appetizer",
                "ai_inferred": True, "nutrition": {"calories": "659 kcal", "serving_basis": "per serving"},
            })
        recipe_url_service.save_recipe_urls([recipe["url"] for recipe in recipes])
        cookbook_service.save_cookbooks({"cookbooks": [{"id": "test", "name": "pisco-mar", "recipes": recipes}]})

    def home_preview(meal_plan=None, *, reference_date):
        today = main_routes.request_local_calendar_date()
        meals = [
            dict(date=(today + timedelta(days=i)).isoformat(), meal_type="dinner",
                 recipe_name=row["name"], recipe_url=row["url"], planned_servings=2)
            for i, row in enumerate(recipes[:2])
        ]
        # Simulate removing today's only meal before a dashboard refresh.
        if "preview" in request.args:
            meals = meals[1:]
        return original({"meals": meals}, reference_date=reference_date)

    monkeypatch.setattr(main_routes, "meal_plan_home_preview", home_preview)
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "mobile_home.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
