"""Regression coverage for the single-action shopping estimate workflow."""
from copy import deepcopy
import json

from flask import Flask
import pytest

from PushShoppingList.services import (
    shopping_estimates as estimates, shopping_recipe_analysis as analysis,
    shopping_totals as totals, shopping_deep_estimates as deep,
)

URL = "https://example.test/secret-recipe"


def row(name, *parts):
    sources = [dict(url=URL, label="Private family recipe", **part) for part in parts]
    result = dict(name=name, **totals.summarize(name, sources))
    estimates.project([result], "current", {}, editing=True)
    return result


@pytest.fixture
def recipes(monkeypatch):
    original = {URL: dict(ingredients=[dict(ingredient=name) for name in (
        "cilantro", "ginger", "potatoes", "all-purpose flour", "sweetened condensed milk", "parsley")],
        instructions=["Chop the cilantro leaves.", "Garnish with parsley. Secret text."], servings="4")}
    metadata = {URL: dict(base_servings=4, scaled_servings="8 servings")}
    monkeypatch.setattr(analysis.evidence.recipes, "load_saved_recipe_outputs", lambda keys: original)
    monkeypatch.setattr(analysis.evidence.recipes, "load_recipe_ingredients", lambda: metadata)
    app = Flask(__name__)
    app.secret_key = "test"
    with app.test_request_context("/"):
        yield original, metadata


def test_recipe_conversions_use_scaled_cart_amounts_once(recipes, monkeypatch):
    rows = {
        "cilantro": row("Cilantro", dict(quantity="4 cups", preparation="chopped"), dict(quantity="2.5 cups")),
        "ginger": row("Ginger", dict(quantity="8 1/3 tbsp", preparation="grated, fresh"),
                      dict(quantity="1 tbsp", preparation="thinly sliced, fresh")),
        "potato": row("potato", dict(quantity="8 each", preparation="medium, waxy"),
                      dict(quantity="10 each"), dict(quantity="3 lb", preparation="starchy")),
        "flour": row("All-purpose flour", dict(quantity="8 cups"), dict(quantity="150 g")),
        "milk": row("Sweetened condensed milk", dict(quantity="3/4 cup"),
                    dict(quantity="1 can", preparation="14 oz")),
        "cubes": dict(name="Bouillon cubes", **totals.summarize("Bouillon cubes", [
            dict(quantity="", addition=dict(standalone=True))])),
    }
    before = deepcopy(rows)
    monkeypatch.setattr(deep.ai, "_request", lambda *a, **k: pytest.fail("unnecessary provider call"))
    offers, warning = deep.suggest(rows)
    assert rows == before and not warning
    assert {k: v["entry"] for k, v in offers.items()} == dict(
        cilantro="7 bunch", ginger="3 ounce", potato="", flour="1110 gram", milk="2 can", cubes="1 package")
    assert offers["ginger"]["confidence"] == "medium"
    assert "2.58–2.95 oz" in offers["ginger"]["explanation"]
    assert "8⅓ tbsp grated" in offers["ginger"]["explanation"] and "1 tbsp sliced" in offers["ginger"]["explanation"]
    assert offers["potato"]["display"] == "18 potatoes + 3 lb"
    assert offers["cubes"]["confidence"] == "low" and offers["cubes"]["unlinked"]
    recipes[0][URL]["instructions"] = ["Reserve cilantro stems."]
    assert not analysis.Review({"c": rows["cilantro"]}).offers


def test_optional_or_unknown_measures_are_not_silently_replaced(recipes):
    doubtful = {
        "milk": row("Sweetened condensed milk", dict(quantity="3/4 cup"), dict(quantity="1 can")),
        "flour": row("All-purpose flour", dict(quantity="1 cup"), dict(quantity="150 g", variant="whole grain")),
        "potato": row("potato", dict(quantity="3 lb"), dict(quantity="8 each", preparation="dehydrated")),
        "ginger": row("Ginger", dict(quantity="1 tbsp", preparation="grated"), dict(quantity="1 tbsp", preparation="ground")),
        "spice": row("Cumin", dict(quantity="")),
    }
    assert not analysis.Review(doubtful).offers


def test_recipe_conflict_requires_individual_review(recipes):
    recipes[0][URL]["ingredients"].append(dict(ingredient="cumin"))
    bread = "https://example.test/bread"
    recipes[0][bread] = dict(ingredients=[dict(ingredient=i) for i in ("corn", "sugar", "butter")],
                             instructions=["Mix and bake."])
    recipes[1][bread] = dict(scaled_servings="4")
    spice = row("Cumin", dict(quantity="1 1/2 tsp"), dict(quantity=""))
    spice["sources"][-1]["url"] = bread
    offer = analysis.Review({"a": spice}).offers["a"]
    assert offer["confidence"] == "low" and offer["entry"] == "1 1/2 teaspoon"
    recipes[0][bread]["instructions"].append("Stir in cumin.")
    assert not analysis.Review({"a": spice}).offers


def test_recover_labeled_servings_but_not_ambiguous_ranges(recipes):
    recipes[0][URL]["ingredients"].append(dict(ingredient="sugar", quantity="1/4", unit="cup"))
    recipes[0][URL]["servings"] = "Serves 4"
    sugar = row("Sugar", dict(quantity=""))
    assert analysis.Review({"s": sugar}).offers["s"]["entry"] == "1/2 cup"
    recipes[1][URL]["scaled_servings"] = "8–10 servings"
    assert not analysis.Review({"s": sugar}).offers


def mock_cart(monkeypatch, *rows):
    cart = {r["quantity_id"]: r for r in rows}
    doc = {}
    monkeypatch.setattr(estimates, "_rows", lambda *args: deepcopy(cart))
    monkeypatch.setattr(estimates.plans, "load_shopping_plans", lambda: deepcopy(doc))
    monkeypatch.setattr(estimates.plans, "_save", lambda result: doc.update(result))
    return {k: r["quantity_version"] for k, r in cart.items()}, doc


def test_automatic_review_context_is_private_and_rechecked_on_apply(recipes, monkeypatch):
    herb = row("Parsley", dict(quantity=""))
    baking = row("All-purpose flour", dict(quantity="2 cups"), dict(quantity="120 g"))
    cans = row("Sweetened condensed milk", dict(quantity="3/4 cup"), dict(quantity="1 can", preparation="14 oz"))
    versions, doc = mock_cart(monkeypatch, herb, baking, cans)
    assert baking["primary"]["status"] == "estimated" and baking["primary"]["entry"] == "360 gram"
    versions.pop(baking["quantity_id"])  # Already calculated, so the UI leaves it out of the review.
    calls = []

    def provider(batch, **options):
        calls.append(batch)
        return [dict(id=batch[0]["id"], unit="tablespoon", additions=["2"], reason="Garnish for eight portions.")]

    monkeypatch.setattr(deep.ai, "_request", provider)
    def send(action, **args):
        return estimates.handle("user", dict(action=action, list="current", **args))

    first = send("suggest", versions=versions)
    key = herb["quantity_id"]
    assert first["followup"] == [key] and calls == [] and not doc
    assert baking["quantity_id"] not in first["proposals"]
    assert first["proposals"][cans["quantity_id"]]["primary"]["entry"] == "2 can"
    second = send("deep_suggest", versions={key: versions[key]})
    assert len(calls) == 1 and not doc
    result = second["proposals"][key]
    assert result["primary"]["entry"] == "2 tablespoon"
    assert calls[0][0]["recipe_use"] == [
        dict(uses=["finishing"], servings=8, mentioned=True, missing=True)]
    assert not any(word in json.dumps(calls) for word in ("Private", "Secret", "https:", "family", key))
    change = dict(id=key, version=versions[key], kind="accept", proposal=result["token"])
    recipes[1][URL]["scaled_servings"] = "6"
    with pytest.raises(estimates.workspace.Changed):
        send("apply", changes=[change])
    assert not doc and len(calls) == 1
    recipes[1][URL]["scaled_servings"] = "8 servings"
    send("apply", changes=[change])
    assert doc["quantity_decisions"]["current"][key]["primary"] == result["primary"]
    assert len(doc["quantity_decisions"]["current"]) == 1
