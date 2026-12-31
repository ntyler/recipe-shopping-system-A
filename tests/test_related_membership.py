"""Recipe Preview's related actions use the selected library record, never the draft."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as editor, recipe_library_cart, recipe_library_plan
from PushShoppingList.services import recipe_quantity_service as quantities
from PushShoppingList.services.recipe_url_service import save_recipe_url_name
from test_ingredient_image_lightbox import run_browser
from test_recipe_library_servings import scale
from test_recipe_library_status import library, reviewed, recipe_client, rules_app, scheduled_library
from test_recipe_relationships import BASE, VIEW, read, send


URLS = [f"https://example.com/dish{i}" for i in range(5)]
ENDPOINT = BASE + "/membership"
PARENT, TARGET = URLS[4], URLS[3]


def test_related_membership_batch(scheduled_library, rules_app, monkeypatch):
    client = scheduled_library
    body = dict(urls=URLS[:4] + [TARGET, "https://example.com/unknown"])
    assert client.post(ENDPOINT + "?viewer_user_id=user-b", json=body).status_code == 403
    assert client.post(ENDPOINT + VIEW, json={"urls": [TARGET] * 13}).status_code == 400
    assert client.post(ENDPOINT + VIEW, json={"urls": [{}]}).status_code == 400
    other = rules_app.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert other.post(ENDPOINT + "?viewer_user_id=user-b", json=body).json == {"recipes": {}}
    assert scale(client, 1.5, TARGET).status_code == 200
    cart = Mock(wraps=recipe_library_cart.status)
    plan = Mock(wraps=recipe_library_plan.membership)
    monkeypatch.setattr(recipe_library_cart, "status", cart)
    monkeypatch.setattr(recipe_library_plan, "membership", plan)
    response = client.post(ENDPOINT + VIEW, json=body)
    assert response.cache_control.no_store and response.cache_control.private
    values = response.json["recipes"]
    assert set(values) == set(URLS[:4])
    cart.assert_called_once()
    plan.assert_called_once()
    assert len(cart.call_args.args[0]) == 4
    for i, url in enumerate(URLS[:4]):
        row = values[url]
        assert set(row) == {"cart", "meal_plan", "base_serving_count", "has_ingredients"}
        assert row["has_ingredients"]
        assert row["cart"]["direct"] == (i == 2)
        assert row["cart"]["planned"] == (i == 1)
        assert bool(row["meal_plan"]) == (i < 2)
    assert values[TARGET]["cart"]["quantity"] == 1.5
    assert values[URLS[0]]["base_serving_count"] == 4


@pytest.mark.parametrize("scenario", ["related_membership", "related_selection"])
def test_related_membership_browser(rules_app, scheduled_library, scenario):
    client = scheduled_library
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for i, url in enumerate(URLS):
            recipe = quantities.load_saved_recipe_output(url)
            name = ["Papas a la Huancaína", "Potato salad", "Potato salad", "Garden salad", "Potato soup"][i]
            save_recipe_url_name(url, name)
            editor.save_recipe_output(url, dict(recipe, recipe_title=name, display_name=name, rating=4, cover_image={},
                restaurant_id="related-test", restaurant_name="Pisco Mar", cuisine="Peruvian",
                meal_type="Soup" if url == PARENT else "Salad", menu_section="Starters",
                main_ingredient="Potatoes", cooking_method="Boiled", servings=str([4,6,3,4,5][i])))
    assert scale(client, 1.5, TARGET).status_code == 200
    cards = read(client, PARENT)
    for group in [cards["related"], cards["pairings"], cards["restaurant"]["recipes"]]:
        assert TARGET in [r["url"] for r in group]
    send(client, cards["links"]["csrf"], source=PARENT, target=TARGET, type="variation",
         note="Serve the salad alongside the soup. " * 4)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / (scenario + ".cjs")
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
