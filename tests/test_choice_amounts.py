"""An option heading is never an amount for every ingredient in its bundle."""
from copy import deepcopy

import pytest
from flask import session

from PushShoppingList.routes import main_routes
from PushShoppingList.services import recipe_edit_service as editor, recipe_ingredient_service as store
from PushShoppingList.services import shopping_list_service as shopping
from test_ingredient_choice_shopping_scaling import choice_recipe
from test_recipe_library_cart import CART, URL, library, recipe_client, reviewed, rules_app
from test_recipe_save_backend import configure_recipe_save_storage, editable_payload, seed_recipe
from test_recipe_shopping_sync import cart


def test_reordered_option_preserves_only_unambiguous_omitted_amounts():
    def row(group, position, name, **fields):
        return dict(alternative_id=group, alternative_component_order=position, ingredient=name, **fields)

    previous = [row("fresh", 0, "onion", quantity="1", unit="cup"),
                row("fresh", 1, "corn", quantity="2", unit="cup"),
                row("frozen", 0, "onion", quantity="3", unit="piece")]
    incoming = [row("fresh", 0, "corn"), row("fresh", 1, "onion"),
                row("frozen", 0, "onion", quantity=""), row("frozen", 1, "cumin")]
    result = editor.normalize_ingredient_substitutions(incoming, previous)
    assert [(i["ingredient"], i["quantity"]) for i in result] == [
        ("corn", "2"), ("onion", "1"), ("onion", ""), ("cumin", "")]
    assert result[1]["unit"] == "cup"
    assert not result[-1].get("unit")


def test_replacing_ingredient_does_not_reuse_the_old_foods_measure_or_purchase_name():
    previous = dict(id="component", alternative_id="corn", ingredient="onion", buy_as="onion",
                    quantity="1", base_quantity="1", unit="cup", base_unit="cup")
    incoming = dict(id="component", alternative_id="corn", ingredient="cumin")
    replacement, = editor.normalize_ingredient_substitutions([incoming], [previous])
    assert replacement["ingredient"] == "cumin"
    assert not replacement.get("quantity") and not replacement.get("base_quantity")
    assert not replacement.get("unit") and replacement.get("buy_as") != "onion"


@pytest.mark.parametrize("partial", [False, True])
def test_carted_choice_cannot_lose_amount_on_save(tmp_path, monkeypatch, partial):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    item = choice_recipe()["ingredients"][1]
    item["substitutions"][1]["quantity"] = "4"
    seed_recipe(URL, ingredients=[deepcopy(item)])
    before = editor.load_recipe_output(URL)
    monkeypatch.setattr(editor, "load_recipe_ingredients", lambda: {URL: dict(shopping_active=True)})
    monkeypatch.setattr(editor, "load_recipe_option_selections", lambda _: {})
    item["substitutions"][0]["quantity"] = ""
    if partial:
        result = editor.save_editable_recipe_ingredient(URL, item)
    else:
        result = editor.save_editable_recipe(URL, editable_payload(URL, ingredients=[item]))
    assert result["status_code"] == 422 and "unsalted butter" in result["message"], result
    assert editor.load_recipe_output(URL) == before


def test_reimport_with_missing_amount_keeps_cart_and_manual_items(cart):
    before = shopping.load_items(), store.load_recipe_ingredients()
    with pytest.raises(ValueError, match="egg, cumin"):
        store.save_ingredients_for_recipe(cart["source_url"], ["corn", "cumin"], {"raw": choice_recipe()})
    assert (shopping.load_items(), store.load_recipe_ingredients()) == before


def test_cookbook_stops_before_any_list_write(monkeypatch):
    monkeypatch.setattr(main_routes, "cookbook_recipes_for_urls", lambda urls: [{"url": URL}])
    monkeypatch.setattr(main_routes, "load_recipe_output", lambda url: choice_recipe())
    monkeypatch.setattr(main_routes, "add_items", lambda items: pytest.fail("No partial writes"))
    with pytest.raises(ValueError, match="egg, cumin"):
        main_routes.restore_cookbook_recipes_to_log([URL])


def test_cart_review_checks_selected_components_before_writing(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(URL, {**choice_recipe(), "source_url": URL})
        shopping.save_items(["soap"])
    body = dict(recipes=[dict(url=URL, action="add")])
    result = library.post(CART + "/review", json=body)
    assert result.status_code == 422 and "egg, cumin" in result.json["error"], result.json
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["soap"]
        shopping.save_recipe_option_selections(URL, {"requirement-butter": "butter-only", "requirement-corn": "corn-only"})
    assert library.post(CART + "/review", json=body).status_code == 200
