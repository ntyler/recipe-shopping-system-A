"""Exercise Home with the actual app shell, navigation and lazy sections."""
import json
from datetime import timedelta
from pathlib import Path

from flask import request

from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app

from PushShoppingList.routes import main_routes
from PushShoppingList.services import recipe_edit_service


def test_mobile_home_layout_and_navigation(rules_app, tmp_path, monkeypatch):
    original = main_routes.shell_context
    recipes = [
        dict(name=name, url=f"https://example.com/dish{i}", cover_image={})
        for i, name in enumerate(("Green Chile Enchiladas", "Milk Bread", "Chocolate Cake"))
    ]
    output = tmp_path / "output"
    output.mkdir(exist_ok=True)
    monkeypatch.setattr(recipe_edit_service, "OUTPUT_FOLDER", output)
    for recipe in recipes:
        recipe_edit_service.save_recipe_output(recipe["url"], {
            "source_url": recipe["url"], "recipe_title": recipe["name"], "favorite": False,
        })

    def home_context(user=None):
        data = original(user)
        today = main_routes.request_local_calendar_date()
        meals = [
            dict(date=(today + timedelta(days=i)).isoformat(), meal_type="dinner",
                 recipe_name=row["name"], recipe_url=row["url"], planned_servings=2)
            for i, row in enumerate(recipes[:2])
        ]
        # Simulate removing today's only meal before a planner refresh.
        if "meal_week" in request.args:
            meals = meals[1:]
        data.update(recipe_preview_rows=recipes, current_recipe_count=len(recipes),
                    home_meal_plan=main_routes.meal_plan_home_preview(
                        {"meals": meals}, reference_date=today))
        return data

    monkeypatch.setattr(main_routes, "shell_context", home_context)
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "mobile_home.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
