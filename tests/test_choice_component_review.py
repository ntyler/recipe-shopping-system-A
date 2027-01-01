"""An ingredient option must not silently add another food under a single name."""
from copy import deepcopy

import pytest

from PushShoppingList.services import ingredient_option_service as options
from PushShoppingList.services import recipe_edit_service as editor, recipe_ingredient_service as store
from PushShoppingList.services import shopping_list_service as shopping
from test_recipe_save_backend import configure_recipe_save_storage, editable_payload, seed_recipe
from test_recipe_shopping_sync import cart


def choice(name="unsalted butter", extra="egg", label=None, *, kind="custom"):
    group = dict(alternative_id="first", alternative_label=name if label is None else label,
                 option_type=kind, is_default=True)
    return dict(ingredient="butter" if kind == "custom" else name, quantity="1/2", unit="cup",
                recipe_ingredient_id="source", default_option_id="first",
                substitutions=[
                    dict(group, ingredient=name, quantity="1/2", unit="cup",
                         alternative_component_order=0, optional=kind == "custom"),
                    dict(group, ingredient=extra, quantity="4", alternative_component_order=1,
                         optional=True, recipe_authored=False),
                    dict(ingredient=name, quantity="1", unit="cup", alternative_id="second",
                         alternative_label="Plain", option_type="recipe_choice")])


@pytest.mark.parametrize("kind", ["original", "recipe_choice", "custom"])
def test_shopping_blocks_unlisted_ingredients_only_when_selected(kind):
    row = choice("corn", "onion", kind=kind)
    row["substitutions"][1].update(quantity="1", unit="cup", preparation="chopped")
    before = deepcopy(row)
    with pytest.raises(ValueError, match="corn.*onion.*1 cup, chopped"):
        options.resolve_ingredient_requirements([row], for_shopping=True)
    result = options.resolve_ingredient_requirements([row], {"source": "second"}, for_shopping=True)
    assert [i["ingredient"] for i in result["items"]] == ["corn"]
    assert row == before


def test_labels_follow_the_actual_components_and_the_included_subset():
    row = choice("peas", "carrot", label=" FROZEN  peas ")
    row["substitutions"][0]["preparation"] = "frozen"
    row["substitutions"][1]["alternative_component_order"] = -1
    groups = options.ingredient_requirements([row])
    assert "carrot" in options.choice_amount_warning(groups, {})
    assert not options.choice_amount_warning(groups, {}, include=lambda i: i["ingredient"] == "peas")


@pytest.mark.parametrize("label", ["", "Milk + lemon juice", "Buttermilk substitute"])
def test_intentional_multi_ingredient_options_survive_round_trip(label):
    row = choice("milk", "lemon juice", label=label)
    row["substitutions"][1].update(quantity="1", unit="tbsp")
    migrated = options.migrate_ingredient_requirement(row)
    items = options.resolve_ingredient_requirements([migrated], for_shopping=True)["items"]
    assert [i["ingredient"] for i in items] == ["milk", "lemon juice"]


@pytest.mark.parametrize("partial", [False, True])
def test_a_live_cart_cannot_acquire_hidden_eggs_from_an_edit(tmp_path, monkeypatch, partial):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    url = "https://example.com/test-bread"
    item = choice()
    saved = deepcopy(item)
    saved["substitutions"].pop(1)
    seed_recipe(url, ingredients=[saved])
    before = editor.load_recipe_output(url)
    monkeypatch.setattr(editor, "load_recipe_ingredients", lambda: {url: dict(shopping_active=True)})
    monkeypatch.setattr(editor, "load_recipe_option_selections", lambda _: {"source": "first"})
    if partial:
        result = editor.save_editable_recipe_ingredient(url, item)
    else:
        result = editor.save_editable_recipe(url, editable_payload(url, ingredients=[item]))
    assert result.get("status_code") == 422 and "egg (4)" in result["message"], result.get("message")
    assert editor.load_recipe_output(url) == before


def test_reimport_preserves_the_original_cart_when_a_bundle_hides_a_food(cart):
    before = shopping.load_items(), store.load_recipe_ingredients()
    cart["ingredients"] = [choice()]
    with pytest.raises(ValueError, match="unsalted butter.*egg"):
        store.save_ingredients_for_recipe(cart["source_url"], ["butter"], {"raw": cart})
    assert (shopping.load_items(), store.load_recipe_ingredients()) == before


def test_direct_sync_checks_both_choices_before_publishing_and_allows_correction(cart):
    url = cart["source_url"]
    added = choice("corn", "onion", kind="original")
    added["recipe_ingredient_id"] = "corn"
    cart["ingredients"] = [dict(ingredient="egg", quantity="2"), choice(), added]
    before = shopping.load_items(), store.load_recipe_ingredients(), shopping.load_recipe_selections()
    with pytest.raises(ValueError, match="egg.*onion"):
        editor.update_recipe_ingredient_record(url, 2, cart, sync_master=False)
    assert (shopping.load_items(), store.load_recipe_ingredients(), shopping.load_recipe_selections()) == before
    for item in cart["ingredients"][1:]:
        item["substitutions"].pop(1)
    editor.update_recipe_ingredient_record(url, 2, cart, sync_master=False)
    record = store.load_recipe_ingredients()[url]
    assert record["ingredients"] == ["egg", "unsalted butter", "corn"]
    assert record["scaled_ingredients"]["egg"]["quantity"] == "4"
