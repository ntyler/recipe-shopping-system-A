"""Full shopping lists must stay complete and editable while painting in batches."""
import json
from pathlib import Path

from flask import session

from test_shopping_workspace import (
    shop, packages, matrix, label, kitchen, studio, wheat_recipe, rules_app,
    reviewed, recipe_client, run_browser, shopping, editor, URL as RECIPE_URL,
)
from PushShoppingList.services import shopping_workspace
from PushShoppingList.services.item_state_service import save_item_manual_qty

URL = "/sections/recipe-view?view="


def seed(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["=== PRODUCE ===", "Large onion", "Large onions"] +
                            [f"Entry {i:03d}" for i in range(110)])
        save_item_manual_qty("entry 109", "5 each")


def test_projection_does_not_load_prices_or_amounts_for_index(shop, monkeypatch):
    seed(shop)
    with monkeypatch.context() as patch:
        def forbidden(*args, **kwargs):
            raise AssertionError("index requested detail data")
        patch.setattr(shopping_workspace, "include_current_amounts", forbidden)
        patch.setattr("PushShoppingList.services.product_selection_service.shopping_price_choices", forbidden)
        response = shop.client.get(URL + "index")
        page = shop.client.get("/shopping-lists")
    assert page.cache_control.no_store
    inline = page.get_data(as_text=True).split('id="initialShoppingIndex" type="application/json">')[1].split("</script>")[0]
    assert json.loads(inline)["groups"] == response.get_json()["groups"]
    assert response.cache_control.no_store
    data = response.get_json()
    assert len(data["members"]) == 112
    assert len(data["groups"]) == 111
    assert data["groups"][-1]["name"] == "Entry 109"
    groups = shop.client.get(URL + "amounts").get_json()["groups"]
    assert [r["members"] for r in groups] == [r["members"] for r in data["groups"]]
    for view in ("index", "amounts", "edit", "prices", "food-rules", "review-lines"):
        anonymous = shop.app.test_client().get(URL + view + "&viewer_user_id=user-a")
        assert b"Entry 109" not in anonymous.data
        assert anonymous.status_code in (302, 401, 403)


def test_streamed_warnings_match_full_profile_review(shop):
    seed(shop)
    expected = shop.client.get(URL + "food-rules").get_json()["markers"]
    stream = shop.client.get(URL + "review-lines")
    assert stream.cache_control.no_store
    chunks = [json.loads(line) for line in stream.get_data().splitlines()]
    assert len(chunks) >= 3 and chunks.pop() is None
    assert {k: v for part in chunks for k, v in part.items()} == expected


def test_stream_list_browser(shop):
    seed(shop)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output_metadata(RECIPE_URL)
        editor.save_recipe_output(RECIPE_URL, dict(recipe, ai_inferred=True))
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "shopping_stream.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(name=cookie.key, value=cookie.value))
    assert result["errors"] == []
