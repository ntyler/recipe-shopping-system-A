"""Confidence follows measured demand, shopping evidence and whole-count rounding."""
from copy import deepcopy
from fractions import Fraction as F

from flask import session
import pytest

from PushShoppingList.services import (
    product_selection_service as products, shopping_estimates as estimates,
    shopping_onion_yields as onions, shopping_recipe_analysis as analysis,
    shopping_workspace as workspace,
)
from test_shopping_review_recheck import kitchen8


@pytest.fixture
def selection(kitchen8, monkeypatch):
    product = dict(id="onion-1", store_key="a", product_name="Fresh Yellow Onion",
                   size="7–8 oz each", viable=True, in_stock=True)
    pick = dict(selected_product_id="onion-1", selected_product=product, manual_override=True)
    monkeypatch.setattr(products, "shopping_price_choices", lambda keys: {"onion": pick})
    monkeypatch.setattr(products, "load_item_state", lambda: {"onion": {"store": "a"}})
    session["user_id"] = "test"
    return pick


def proposal(kitchen8, current=True):
    return analysis.Review(kitchen8[0], current=current).offers.get("onion")


def test_default_shows_both_confidences_and_compares_sizes(kitchen8):
    offer = proposal(kitchen8)
    assert offer["recipe_confidence"] == "high" and offer["confidence"] == "medium"
    assert "inferred" in offer["recipe_reason"] and "selected option" in offer["recipe_reason"]
    assert offer["count_range"] == [6, 7]
    assert "7–8 oz each" in offer["weight_tip"]
    assert {row["size"]: row["count"] for row in offer["sizes"]} == {
        "Small": "7–9", "Medium": "6–7", "Large": "6", "Jumbo": "5–6"}


@pytest.mark.parametrize("size,entry,level", [
    ("small", "7 each", "medium"), ("medium", "6 each", "medium"),
    ("large", "6 each", "high"), ("jumbo", "5 each", "medium")])
def test_recipe_size_changes_conversion(kitchen8, size, entry, level):
    kitchen8[0]["onion"]["sources"][0]["size"] = size
    offer = proposal(kitchen8)
    assert (offer["entry"], offer["confidence"]) == (entry, level)
    assert size in offer["display"] and "sizes" not in offer


def test_rounded_boundary_does_not_use_display_decimals():
    profile = onions.SIZES["medium"]
    assert profile.quantities(F(9, 2), F(1, 4)) == (5, 5, 5)
    assert profile.quantities(F(9, 2), F(2501, 10000)) == (5, 5, 6)


@pytest.mark.parametrize("weight,level,limits", [
    ("7–8 oz each", "high", [6, 6]), ("200 g each", "high", [6, 6]),
    ("0.5 lb each", "high", [6, 6]), ("0.2 kg each", "high", [6, 6]),
    ("4-5 oz", "medium", [6, 7])])
def test_selected_weight_only_applies_to_current_list(kitchen8, selection, weight, level, limits):
    selection["selected_product"]["size"] = weight
    offer = proposal(kitchen8)
    assert offer["confidence"] == level and offer["count_range"] == limits
    assert "Selected product" in offer["explanation"] and "onion-1" not in repr(offer)
    assert proposal(kitchen8, current=False)["count_range"] == [6, 7]


@pytest.mark.parametrize("changes", [
    dict(store_key="b"), dict(id="different"), dict(in_stock=False), dict(rejected=True),
    dict(product_name="Onion powder"), dict(product_name="Green Onion"),
    dict(product_name="Chopped onions"), dict(product_name="Yellow Onions", size="1 lb"),
    dict(size="3 lb bag"), dict(size="8–7 oz"), dict(size="0 oz"), dict(size="8 fl oz"),
    dict(size="1 lb"), dict(variant="dried")])
def test_ambiguous_or_stale_product_cannot_raise_confidence(kitchen8, selection, changes):
    selection["selected_product"].update(changes)
    assert proposal(kitchen8) == proposal(kitchen8, current=False)


def test_package_average_is_not_an_individual_guarantee(kitchen8, selection):
    selection["selected_product"].update(product_name="Yellow Onions", package_count="4", size="2 lb")
    offer = proposal(kitchen8)
    assert "8.0 oz average" in offer["explanation"]
    assert offer["confidence"] == "medium"
    selection["manual_override"] = False
    assert proposal(kitchen8) == proposal(kitchen8, current=False)


def test_unsupported_and_conflicting_sizes_and_preparations(kitchen8):
    first, second = kitchen8[0]["onion"]["sources"]
    first["size"] = "large"
    for size in ("small", "giant"):
        second["size"] = size
        assert proposal(kitchen8) is None
    second.update(size="large", preparation="cooked")
    assert proposal(kitchen8) is None


def test_unverified_demand_cannot_earn_high_even_if_weight_is_known(kitchen8, selection):
    kitchen8[2]["scaled_servings"] = 24
    offer = proposal(kitchen8)
    assert offer["confidence"] == offer["recipe_confidence"] == "low"


def test_product_change_invalidates_approval(kitchen8, selection, monkeypatch):
    row = kitchen8[0]["onion"]
    item, version = row["quantity_id"], row["quantity_version"]
    monkeypatch.setattr(estimates, "_rows", lambda *a: {item: deepcopy(row)})
    monkeypatch.setattr(estimates.plans, "load_shopping_plans", lambda: {})
    monkeypatch.setattr(estimates.plans, "_save", lambda *a: pytest.fail("must never save"))
    result = estimates.handle("viewer", dict(action="deep_suggest", list="current", versions={item: version}))
    draft = result["proposals"][item]
    assert draft["primary"]["confidence"] == "high"
    selection["selected_product"]["size"] = "4 oz each"
    with pytest.raises(workspace.Changed):
        estimates.handle("viewer", dict(action="apply", list="current", changes=[
            dict(id=item, kind="accept", version=version, proposal=draft["token"])]))


def test_recheck_verified_counts_after_chopped_component_removed(kitchen8, monkeypatch):
    from test_shopping_review_recheck import contribution, row
    onion = row("onion", contribution("onion", "bulbs", "4.5 each"))
    assert onion["primary"]["status"] == "exact"
    item = onion["quantity_id"]
    old = dict(status="accepted", method="purchase", display="≈ 5 each", confidence="low")
    doc = {"quantity_decisions": {"current": {item: estimates.decision(onion, old)}}}
    onion["quantity_requirements"] = onion["_requirements"]
    estimates.project([onion], "current", doc, editing=True)
    assert onion["calculated"]["recheck_purchase"] and onion["primary"] == old
    monkeypatch.setattr(estimates, "_rows", lambda *a: {item: deepcopy(onion)})
    monkeypatch.setattr(estimates.plans, "load_shopping_plans", lambda: deepcopy(doc))
    monkeypatch.setattr(estimates.plans, "_save", lambda *a: pytest.fail("must never save"))
    result = estimates.handle("viewer", dict(action="deep_suggest", list="current", recheck=True,
                                             versions={item: onion["quantity_version"]}))
    offer = result["proposals"][item]["primary"]
    assert offer["requirement"] == "4½ onions" and offer["display"] == "5 onions"
    assert offer["recipe_confidence"] == offer["confidence"] == "high"
    assert "sizes" not in offer and "yield_range" not in offer
    assert onion["primary"] == old


def test_unverified_whole_count_is_not_promoted(kitchen8):
    rows, _, record = kitchen8
    rows["onion"]["sources"] = rows["onion"]["sources"][:1]
    record["scaled_servings"] = 24
    assert proposal(kitchen8) is None
