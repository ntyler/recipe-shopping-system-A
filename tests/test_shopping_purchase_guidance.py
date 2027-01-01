"""Shopping-only conversions and exclusions keep the native recipe lines editable."""
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import ingredient_option_service as options, pantry_balance
from PushShoppingList.services import recipe_shopping_sync as sync, shopping_provenance as provenance
from PushShoppingList.services import shopping_totals as totals, shopping_selection as selection
from test_shopping_estimates import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
                                     recipe_client, shopping, plans, ENDPOINT)


def row(name, *parts):
    return dict(name=name, **totals.summarize(name, parts))


@pytest.mark.parametrize("name,prep,raw,dry", [
    ("long-grain rice", "measured after cooking, promptly chilled and refrigerated", "4 cups", "1⅓ cups"),
    ("Cooked white rice", "hot", "42 cups", "14 cups"),
    ("rice", "cooked, chilled", "3 cups", "1 cup"),
])
def test_cooked_equivalent_is_an_alternative_not_another_demand(name, prep, raw, dry):
    demand = row(name, dict(url="x", ingredient=name, quantity=raw, preparation=prep))
    assert demand["primary"]["display"] == raw
    assert demand["primary"]["rice_purchase"]["dry"] == dry
    assert pantry_balance.reading(demand) == (Fraction(raw.split()[0]), "cup")
    assert demand["sources"][0]["quantity"] == raw


@pytest.mark.parametrize("name,prep,raw", [
    ("rice", "uncooked", "4 cups"), ("rice", "to be cooked", "4 cups"),
    ("rice", "cooked", "4 lb"), ("rice", "cooked", ""), ("rice flour", "cooked", "4 cups"),
    ("rice", "cooked or dry", "4 cups"), ("cooked rice", "frozen", "1 cup"),
    ("rice vinegar", "measured after cooking", "4 cups"), ("instant rice", "cooked", "2 cups"),
])
def test_no_conversion_without_a_clear_cooked_volume(name, prep, raw):
    assert "rice_purchase" not in row(name, dict(url="x", quantity=raw, preparation=prep))["primary"]


@pytest.mark.parametrize("other", ["uncooked", "dry", ""])
def test_mixed_rice_stays_separate_without_consent(other):
    demand = row("rice", dict(url="a", quantity="1 cup", preparation=other),
                 dict(url="b", quantity="3 cups", preparation="measured after cooking"))
    assert demand["primary"]["status"] == "review"
    assert "rice_purchase" not in demand["primary"] and "combined_quantity" not in demand


def summary(names, parts, *, state=None):
    rows = [row(name, source) for name, source in zip(names, parts)]
    inputs = {id(r): [s] for r, s in zip(rows, parts)}
    before = deepcopy(rows)
    result = totals.purchase_rows(rows, inputs, state)
    assert rows == before
    return result


def test_produce_aliases_count_stalks_and_preserve_sources():
    a = dict(url="a", quantity="24 stalks", preparation="sliced", ingredient="Green onions")
    b = dict(url="b", quantity="6", value="6", unit="each", ingredient="Scallions")
    merged, = summary(["Green onions", "Scallions"], [a, b])
    assert merged["members"] == ["Green onions", "Scallions"]
    assert merged["primary"]["display"] == "30 stalks"
    assert pantry_balance.reading(merged) == (30, "stalk")
    assert [s["quantity"] for s in merged["sources"]] == ["24 stalks", "6"]
    assert "quantity_id" not in merged and not merged.get("manual_added")
    kept = summary(["Green onions", "Scallions"], [a, b], state={"scallions": {"store": "different"}})
    assert len(kept) == 2


@pytest.mark.parametrize("extra", [dict(quantity="1 cup"), dict(quantity="2 bunches"), dict(size="large"),
                                   dict(variant="dried"), dict(optional=True), dict(quantity=""),
                                   dict(preparation="pickled")])
def test_produce_conflicts_are_not_hidden(extra):
    result = summary(["scallions", "green onions"], [dict(quantity="2 each"), dict({"quantity":"1 stalk"}, **extra)])
    assert len(result) == 2


def test_plantain_ripeness_is_preserved():
    ripe, green = summary(["ripe plantains", "ripe plantain", "green plantains"],
                          [dict(quantity="4 each", preparation="yellow with many black patches, ripe"),
                           dict(quantity="2 each", preparation="ripe"), dict(quantity="4 each")])
    assert ripe["primary"]["display"] == "6"
    assert green["name"] == "green plantains"


def test_selected_alternative_flag_is_not_a_skippable_original():
    ingredient = dict(ingredient="butter", recipe_ingredient_id="fat", quantity="1/2", unit="cup",
                      substitutions=[dict(ingredient="unsalted butter", optional=True, alternative_id="unsalted",
                                          quantity="1/2", unit="cup")])
    req = options.ingredient_requirement(ingredient)
    assert not any(options.optional_shopping_line(req, option) for option in req["options"])
    snap = provenance.capture(dict(ingredients=[ingredient]), req["options"][-1]["items"])
    assert not snap["ingredients"][0].get("optional")


def test_optional_skip_is_specific_to_a_requirement_and_reversible_on_recipe_change():
    key = "https://example.test/soup"
    part = dict(url=key, ingredient="parsley", item_key="parsley", optional=True, editor={"requirement":"herb"})
    skip = selection.optional_key(key, "parsley", "herb")
    edits = {skip: dict(recipe=key, member="parsley", optional_requirement="herb", removed=True)}
    required = dict(part, optional=False, editor={"requirement":"base"})
    assert selection.apply_source_edits({}, [part, required], edits) == [required]
    ingredients = [dict(ingredient="salt"), dict(ingredient="parsley", optional=True, recipe_ingredient_id="herb")]
    snap = provenance.capture(dict(ingredients=ingredients), ingredients)
    records = {key: dict(ingredients=["salt", "parsley"], shopping_source=snap)}
    current = dict(shopping_source_edits=edits)
    assert sync.reconcile(["salt"], records, records, current, {}) == ["salt"]
    after = deepcopy(records)
    after[key]["shopping_source"]["ingredients"][1].pop("optional")
    assert set(sync.reconcile(["salt"], after, records, current, {})) == {"salt", "parsley"}


def seed_recipe(shop, *, with_dry_rice=False):
    from test_shopping_workspace import URL, editor, ingredients
    from PushShoppingList.services import recipe_url_service
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        parts = [
            dict(ingredient="parsley", unit="tablespoon", quantity="2", optional=True, recipe_ingredient_id="herb"),
            dict(ingredient="long-grain rice", unit="cup", quantity="4", recipe_ingredient_id="grain",
                 preparation="measured after cooking"),
            dict(ingredient="green onions", unit="stalk", quantity="24", recipe_ingredient_id="green"),
            dict(ingredient="scallions", unit="each", quantity="6", recipe_ingredient_id="green2"),
        ]
        if with_dry_rice:
            parts.append(dict(ingredient="white rice", unit="cup", quantity="1",
                              preparation="uncooked", recipe_ingredient_id="dry-grain"))
        names = [part["ingredient"] for part in parts]
        editor.save_recipe_output(URL, dict(recipe, ingredients=parts))
        recipe_url_service.save_recipe_urls([URL])
        ingredients.save_recipe_ingredients({URL:dict(name="Rice", url=URL, quantity=1, ingredients=names)})
        shopping.save_items(names)


def test_skip_uses_versioned_shopping_history_and_never_edits_recipe(shop):
    from test_shopping_workspace import API, URL, editor
    seed_recipe(shop)
    c = shop.client
    cart = c.get(API + "&view=cart").json
    headers = {"X-CSRF-Token": cart["csrf"]}
    parsley, rice = (next(r for r in cart["rows"] if r["name"] == n) for n in ("parsley", "long-grain rice"))
    assert parsley["sources"][0]["optional"]
    assert rice["primary"]["rice_purchase"]["dry"] == "1⅓ cups"
    assert cart["purchases"][0]["primary"]["display"] == "30 stalks"

    def skip(r):
        return c.post(ENDPOINT, headers=headers, json=dict(action="review_sources", list="current",
                      id=r["quantity_id"], version=r["quantity_version"], skip_optional=0))

    assert skip(rice).status_code == 409
    result = skip(parsley)
    assert result.status_code == 200, result.json
    assert skip(parsley).status_code == 409
    assert {r["name"] for r in c.get(API + "&view=cart").json["rows"]} == {"long-grain rice", "scallions", "green onions"}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert editor.load_recipe_output(URL)["ingredients"][0]["ingredient"] == "parsley"
        current = next(r for r in plans.load_shopping_plans()["lists"] if r["id"] == "current")
        assert any(e.get("optional_requirement") == "herb" for e in current["shopping_source_edits"].values())


def test_purchase_guidance_browser(shop):
    from test_shopping_workspace import URL, run_browser
    seed_recipe(shop, with_dry_rice=True)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_purchase_guidance.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), url=URL))
    assert result == {"ok": True}
