"""Exercise cookbook actions in isolated, signed-in workspaces."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import session

from PushShoppingList.services import cookbook_service as books, recipe_library_cart, recipe_library_plan
from PushShoppingList.services import recipe_edit_service as editor, recipe_url_service as urls
from test_ingredient_image_lightbox import run_browser
from test_recipe_library_servings import scale
from test_recipe_library_status import library, reviewed, recipe_client, rules_app, scheduled_library


URLS = [f"https://example.com/dish{i}" for i in range(6)]
API = "/api/cookbooks/membership?viewer_user_id="


@pytest.fixture
def collection(scheduled_library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        entries = []
        for i, name in enumerate(["Papas a la Huancaína", "Potato salad", "Potato salad",
                                  "Garden salad", "Potato soup", "Lemon tart"]):
            url = URLS[i]
            urls.save_recipe_url_name(url, name)
            saved = editor.load_recipe_output_metadata(url)
            editor.save_recipe_output(url, dict(saved, recipe_title=name, display_name=name, cover_image={},
                                                servings=str([4, 6, 3, 4, 5, 2][i]), rating=4))
            entries.append(dict(url=url, name=name))
        for i, row in enumerate(entries[:4]):
            row.update(menu_section="Starters", menu_price=f"${10+i}.50",
                       menu_order_url=f"https://example.com/order{i}")
        stub = dict(url="https://example.com/stub", name="Menu only", menu_section="Desserts",
                    source_type="menu_item_stub", needs_ai_recipe=True)
        books.save_cookbooks({"cookbooks": [
            {"id": "supper", "name": "Supper Club", "recipes": entries[:4] + [stub]},
            {"id": "soups", "name": "Soups", "recipes": entries[4:5]},
            {"id": "unclassified", "name": "Unclassified", "recipes": entries[5:]},
        ]})
    assert scale(scheduled_library, 1.5, URLS[3]).status_code == 200
    return scheduled_library


def test_cookbook_batch(collection, rules_app, monkeypatch):
    data = dict(urls=URLS + [URLS[1], URLS[2] + "/", "https://example.com/stub"])
    assert collection.post(API + "user-b", json=data).status_code == 403
    assert collection.post(API + "user-a", json={"urls": [URLS[0]] * 25}).status_code == 400
    assert collection.post(API + "user-a", json={"urls": [{}]}).status_code == 400
    other = rules_app.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert not any(other.post(API + "user-b", json=data).json["recipes"].values())
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        # A valid older cookbook-only recipe must be available even outside the URL log.
        urls.save_recipe_urls(URLS[:4])
    cart = Mock(wraps=recipe_library_cart.status)
    plan = Mock(wraps=recipe_library_plan.membership)
    monkeypatch.setattr(recipe_library_cart, "status", cart)
    monkeypatch.setattr(recipe_library_plan, "membership", plan)
    response = collection.post(API + "user-a", json=data)
    assert response.cache_control.private and response.cache_control.no_store
    values = response.json["recipes"]
    assert values["https://example.com/stub"] is None
    assert values[URLS[2] + "/"] == values[URLS[2]]
    assert values[URLS[3]]["cart"]["quantity"] == 1.5
    for i, link in enumerate(URLS):
        value = values[link]
        assert value["url"] == link and value["has_ingredients"]
        assert value["cart"]["direct"] == (i == 2)
        assert value["cart"]["planned"] == (i == 1)
        assert bool(value["meal_plan"]) == (i < 2)
        assert set(value) == {"url", "base_serving_count", "cart", "meal_plan", "has_choices", "has_ingredients"}
    cart.assert_called_once()
    plan.assert_called_once()
    assert len(cart.call_args.args[0]) == len(URLS)


def test_cookbook_actions(collection, rules_app):
    cookie = collection.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "cookbook_membership.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
