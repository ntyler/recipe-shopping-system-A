"""Compare accepted shopping estimates without changing any saved amounts."""
from copy import deepcopy

from flask import Flask
import pytest

from PushShoppingList.services import (
    shopping_estimates as estimates, shopping_deep_estimates as deep,
    shopping_recipe_analysis as analysis, shopping_estimate_sources as sources,
    shopping_estimate_evidence as evidence, shopping_totals as totals,
    shopping_workspace as workspace,
)


URL = "https://example.test/recipe"


def component(ingredient, quantity, unit, option, **extra):
    return dict(ingredient=ingredient, quantity=quantity, unit=unit, alternative_id=option, **extra)


def contribution(ingredient, ref, amount, *, option=None, position=0, prep=""):
    return dict(url=URL, ingredient=ingredient, label="Bread", quantity=amount, preparation=prep,
                editor=dict(requirement=ref, option=option or "original:" + ref, component=position))


def row(name, *parts):
    result = dict(name=name, **totals.summarize(name, parts))
    estimates.project([result], "current", {}, editing=True)
    return result


@pytest.fixture
def kitchen8(monkeypatch):
    choices = {"corn": "fresh", "butter": "unsalted"}
    ingredients = [
        dict(recipe_ingredient_id="corn", ingredient="corn", quantity="1", unit="cup",
             substitutions=[component("corn", "1", "cup", "fresh", option_type="original"),
                            component("onion", "1", "cup", "fresh", option_type="original",
                                      optional=True, preparation="chopped"),
                            component("corn", "1", "cup", "frozen", option_type="recipe_choice")]),
        dict(recipe_ingredient_id="bulbs", ingredient="onion", quantity="4.5", unit="", inferred=True),
        dict(recipe_ingredient_id="butter", ingredient="butter", quantity="1/2", unit="cup",
             substitutions=[component("unsalted butter", "1/2", "cup", "unsalted", optional=True),
                            component("egg", "4", "", "unsalted")]),
        dict(recipe_ingredient_id="cups", ingredient="unsalted butter", quantity="1.5", unit="cup", inferred=True),
        dict(recipe_ingredient_id="grams", ingredient="unsalted butter", quantity="175", unit="gram")]
    recipe = dict(ingredients=ingredients, servings="12", instructions=["Mix corn with melted butter."])
    record = dict(base_servings=12, scaled_servings=12)
    monkeypatch.setattr(sources.shopping, "load_recipe_selections", lambda: {"recipes": {URL: choices}})
    monkeypatch.setattr(evidence.recipes, "load_saved_recipe_outputs", lambda keys: {URL: recipe})
    monkeypatch.setattr(evidence.recipes, "load_recipe_ingredients", lambda: {URL: record})
    monkeypatch.setattr(deep.ai, "_request", lambda *a, **k: pytest.fail("unnecessary AI call"))
    onion = row("onion", contribution("onion", "bulbs", "4.5 each"),
                contribution("onion", "corn", "1 cup", option="fresh", position=1, prep="chopped"))
    butter = row("unsalted butter", contribution("unsalted butter", "butter", "1/2 cup", option="unsalted"),
                 contribution("unsalted butter", "cups", "1.5 cups"),
                 contribution("unsalted butter", "grams", "175 g"))
    app = Flask(__name__)
    app.secret_key = "test"
    with app.test_request_context("/"):
        yield dict(onion=onion, butter=butter), choices, record


def test_uses_only_active_component_and_rounds_once(kitchen8):
    rows, _, _ = kitchen8
    before = deepcopy(rows)
    offers, warning = deep.suggest(rows)
    assert not warning and rows == before
    onion, butter = offers["onion"], offers["butter"]
    assert (onion["entry"], onion["confidence"]) == ("6 each", "medium")
    assert onion["requirement"] == "4½ onions + 1 cup chopped"
    assert "yield" in onion["confidence_reason"] and "5½" in onion["explanation"]
    assert (butter["entry"], butter["confidence"]) == ("627 gram", "high")
    assert butter["requirement"] == "2 cups + 175 g"
    assert butter["purchase"] == "6 × 4 oz sticks (24 oz)"
    assert "inferred" in butter["confidence_reason"]


@pytest.mark.parametrize("change", ["switch", "optional", "index"])
def test_never_includes_inactive_or_ambiguous_component(kitchen8, change):
    rows, choices, _ = kitchen8
    if change == "switch":
        choices["corn"] = "frozen"
    elif change == "optional":
        choices.pop("corn")
    else:
        rows["onion"]["sources"][1]["editor"]["component"] = 0
    reasons = {}
    assert deep.suggest({"onion": rows["onion"]}, reasons=reasons) == ({}, "")
    assert reasons["onion"]["kind"] == "manual"


def test_uses_scaled_amounts_only_once_and_flags_override(kitchen8):
    rows, _, record = kitchen8
    record["scaled_servings"] = 24
    assert analysis.Review(rows).offers["butter"]["confidence"] == "medium"
    for s, qty in zip(rows["butter"]["sources"], ("1 cup", "3 cups", "350 g")):
        s.update(quantity=qty, requirement=qty)
    butter = analysis.Review(rows).offers["butter"]
    assert butter["entry"] == "1254 gram" and butter["confidence"] == "high"


@pytest.mark.parametrize("name, qty, result", [
    ("granulated sugar", "1 cup", "208 gram"), ("honey", "1 tablespoon", "31 gram")])
def test_specific_weight_conversions(name, qty, result):
    parts = [dict(quantity=qty), dict(quantity="10 g")]
    assert evidence.proposals({"r": row(name, *parts)})["r"]["entry"] == result
    assert not evidence.proposals({"r": row("sugar substitute", *parts)})
    parts[0]["preparation"] = "whipped"
    assert not evidence.proposals({"r": row(name, *parts)})


def test_recheck_is_explicit_versioned_and_preserves_saved_totals(kitchen8, monkeypatch):
    rows, choices, _ = kitchen8
    for r in rows.values():
        r.update(calculated=r["primary"], primary=dict(status="accepted", display="Old estimate"))
    manual = row("sugar", dict(quantity=""))
    manual.update(calculated=manual["primary"], primary=dict(status="manual", display="1 cup"))
    cart = {r["quantity_id"]: r for r in [*rows.values(), manual]}
    before = deepcopy(cart)
    monkeypatch.setattr(estimates, "_rows", lambda *a: deepcopy(cart))
    monkeypatch.setattr(estimates.plans, "load_shopping_plans", lambda: {})
    monkeypatch.setattr(estimates.plans, "_save", lambda *a: pytest.fail("must never save"))
    versions = {r["quantity_id"]: r["quantity_version"] for r in rows.values()}
    request = dict(action="deep_suggest", list="current", versions=versions)
    for invalid in [request, dict(request, recheck=True, versions={**versions, manual["quantity_id"]: manual["quantity_version"]}),
                    dict(request, recheck=True, versions={next(iter(versions)): "stale"})]:
        with pytest.raises(workspace.Changed):
            estimates.handle("viewer", invalid)
    result = estimates.handle("viewer", dict(request, recheck=True))
    assert set(result["proposals"]) == versions.keys() and cart == before
    choices["corn"] = "frozen"
    i = rows["onion"]["quantity_id"]
    with pytest.raises(workspace.Changed):
        estimates.handle("viewer", dict(action="apply", list="current", changes=[
            dict(id=i, kind="accept", version=versions[i], proposal=result["proposals"][i]["token"])]))
