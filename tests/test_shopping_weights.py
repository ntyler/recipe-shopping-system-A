"""Shopping estimates retain the raw ingredients and never assume a universal density."""
from copy import deepcopy
from fractions import Fraction

import pytest

from PushShoppingList.services import pantry_balance as balance, shopping_estimates as estimates
from PushShoppingList.services import shopping_weights as weights, shopping_totals as totals


def row(name, *parts):
    sources = [dict(quantity=p) if isinstance(p, str) else p for p in parts]
    return dict(name=name, **totals.summarize(name, sources))


def test_measured_butter_keeps_all_originals_and_approval_until_requirements_change():
    parts = [dict(quantity="1/2 cup", preparation="softened", url="https://example.com/one"),
             dict(quantity="1 cup", preparation="softened", url="https://example.com/two"),
             dict(quantity="175 g", preparation="softened", url="https://example.com/three"),
             dict(quantity="½ cup", url="https://example.com/bread")]
    original = deepcopy(parts)
    name = "Unsalted butter"
    result = row(name, *parts)
    assert parts == original
    assert result["amount"] == "≈ 627 g"
    assert result["totals"] == ["1 1/2 cups · softened", "175 g · softened", "1/2 cup"]
    assert [p["quantity"] for p in result["sources"]] == [p["quantity"] for p in parts]
    assert "2 US cups × 226 g per cup + 175 g" in result["primary"]["explanation"]
    assert balance.reading(result) == (627, "gram")
    estimates.project([result], "current", {}, editing=True)
    for choice in (dict(status="manual", display="650 g"),
                   dict(status="accepted", entry="627 gram", display="≈ 627 g"),
                   estimates._decision({"kind": "separate"}, result, "user", "current")):
        saved = estimates.decision(result, choice)
        doc = {"quantity_decisions": {"current": {result["quantity_id"]: saved}}}
        fresh = row(name, *parts)
        estimates.project([fresh], "current", doc)
        assert fresh["primary"] == choice and fresh["calculated"] == result["primary"]
        if "mode" not in choice:
            assert balance.reading(fresh) == (650 if choice["status"] == "manual" else 627, "gram")
        changed = row(name, *parts[:-1], dict(parts[-1], quantity="1 cup"))
        estimates.project([changed], "current", doc)
        assert changed["primary"]["display"] == "≈ 740 g"
        assert "calculated" not in changed


@pytest.mark.parametrize("name,volume,measured,grams", [
    ("All-purpose flour", "8 cups", "150 g", 1110),
    ("Almond flour", "1 cup", "10 g", 106),
    ("Bread flour", "½ cup", "0.1 kg", 160),
    ("Granulated sugar", "1 cup", "10 g", 208),
    ("Honey", "1 tbsp", "10 g", 31),
    ("Maple syrup", "½ cup", "10 g", 166),
    ("Whole milk", "1 cup", "10 g", 254),
    ("Olive oil", "1 cup", "10 g", 226),
    ("Sesame oil", "1 tbsp", "10 g", Fraction("23.6")),
    ("Ricotta cheese", "1 cup", "10 g", 237),
    ("Grated Parmesan", "1/2 cup", "10 g", 60),
    ("Baking powder", "1 tsp", "0.5 g", Fraction("4.5")),
    ("Chocolate chips", "1 cup", "10 g", 180),
    ("Water", "0.25 L", "10 g", 260),
    ("Unsalted butter", "4 fl oz", "1 oz", 113 + Fraction("28.349523125")),
    ("Salted butter", "8 tbsp", "1 lb", 113 + Fraction("453.59237")),
    ("Butter", "100 ml", "1 g", 1 + 22600 / Fraction("236.5882365")),
    ("Brown sugar", dict(quantity="1 cup", preparation="packed"), "10 g", 223),
])
def test_specific_weights(name, volume, measured, grams):
    result = row(name, volume, measured)
    primary = result["primary"]
    assert primary["status"] == "estimated" and primary["method"] == "ingredient_weight"
    assert primary["references"][0]["url"].startswith("https://")
    assert primary["display"].startswith("≈ ")
    assert balance.reading(result) == (grams, "gram")
    assert row(name, measured, volume)["primary"] == primary


def test_calculations_use_unrounded_source_fractions_and_deduplicate_refs():
    part = dict(quantity="0.33 cup", value="1/3", unit="cup", ref="cake")
    result = row("butter", part, part, "1 tbsp", "1/2 oz", "100 ml", "2 g")
    exact = 226 * (Fraction(1, 3) + Fraction(1, 16) + 100 / weights.CUP_ML) + Fraction("28.349523125") / 2 + 2
    assert balance.reading(result) == (exact, "gram")
    balance.reconcile([result], "current", inventory={"items": []}, sources=[])
    projected = result["pantry"]
    assert balance.number(projected["amount"]) == balance.number(projected["required"]) == exact
    assert projected["entry_amount"] == "201.16"
    assert len(result["sources"]) == 5
    assert result["sources"][0]["requirement"] == "1/3 cup"
    assert row("butter", "1/3 cup + 2/3 cup + 1 g")["amount"] == "≈ 227 g"


@pytest.mark.parametrize("name,extra", [
    ("Flour", {}), ("Sugar substitute", {}), ("Kosher salt", {}), ("Brown sugar", {}),
    ("Rice", {"preparation": "cooked"}), ("Unsalted butter", {"ingredient": "salted butter"}),
    ("Butter", {"preparation": "whipped"}), ("Butter", {"form": "clarified"}),
    ("All-purpose flour", {"preparation": "sifted"}), ("Butter", {"missing": True}),
    ("Butter", {"amount_unspecified": True}), ("Butter", {"variant": "spreadable"}),
    ("Butter", {"size": "small"}), ("Butter", {"package_size": "8 oz"}),
    ("Butter", {"purchasable_item": "margarine"}), ("Butter", {"purchase_group": "ghee"}),
    ("Butter", {"unit_review_required": True}), ("Butter", {"quantity": "1-2 cups"}),
    ("Butter", {"quantity": "1 package"}), ("Butter", {"quantity": "to taste"}),
    ("Butter", {"quantity": "1 cup", "unit": "gram", "value": "1 cup"}),
])
def test_ambiguous_requirements_do_not_hide_in_a_weight(name, extra):
    result = row(name, "1 cup", "100 g", {"quantity": "1/2 cup", **extra})
    assert result["primary"]["status"] in estimates.UNRESOLVED
    assert len(result["sources"]) == 3 and not balance.reading(result)


def test_exact_totals_and_count_yields_keep_their_own_rules():
    assert row("Butter", "1 cup", "1 tbsp")["primary"]["status"] == "exact"
    assert row("Butter", "1 cup", "10 ml")["primary"]["status"] == "exact"
    assert balance.reading(row("Butter", "1 lb", "100 g")) == (Fraction("553.59237"), "gram")
    assert balance.reading(row("Garlic", "3 cloves", "10 g")) is None


def test_pantry_credits_only_compatible_stock_and_protects_manual_additions(monkeypatch):
    monkeypatch.setattr(balance, "_index", lambda names: {})
    inventory = dict(items=[dict(id="lot", ingredient_name="butter", quantity=150, unit="g")])
    before = deepcopy(inventory)
    recipe = row("butter", "1 cup", "100 g")
    extra = row("butter", "100 g", dict(quantity="1/2 cup", addition=dict(source="extra", quantity="1/2 cup",
                                                                         buy_extra=True)))
    balance.reconcile([recipe, extra], "current", inventory=inventory, sources=[])
    assert recipe["pantry"]["need"] == "≈ 326 g" and recipe["pantry"]["buy"] == "≈ 176 g"
    assert extra["pantry"]["protected"] == "113" and extra["pantry"]["buy"] == "≈ 213 g"
    assert inventory == before
    balance.reconcile([extra], "current", inventory=inventory, sources=[])
    assert extra["pantry"]["buy"] == "≈ 113 g"
    inventory["items"][0].update(quantity=1, unit="cup")
    balance.reconcile([recipe], "current", inventory=inventory, sources=[])
    assert "check" in recipe["pantry"]["filters"] and not recipe["pantry"]["buy"]


def test_small_volume_explanation_and_metric_conversion_do_not_multiply_rounded_cups():
    assert "1/16 US cup × 336" in row("Honey", "1 tbsp", "10 g")["primary"]["explanation"]
    assert "95.52 g" in row("butter", "100 ml", "1 g")["primary"]["explanation"]
    for name, grams in weights.GRAMS_PER_CUP.items():
        prep = "packed" if name in weights.BROWN else ""
        expected = row(name, dict(quantity="1 cup", preparation=prep), "12 g")
        same = row(name, dict(quantity="48 tsp", preparation=prep), "12 g")
        assert balance.reading(expected) == balance.reading(same) == (grams + 12, "gram"), name
        assert expected["primary"]["references"] == same["primary"]["references"]


def test_plan_rechecks_the_current_volume_and_form():
    name = "unsalted butter"
    part = dict(quantity="1/2 cup", meal_plan_source_id="meal:weekend")
    plan = dict(id=part["meal_plan_source_id"], date_from="2027-01-01", recipe_url="https://example.com/bread",
                recipe_name="Bread", items=[dict(name=name, quantity="1 cup")])
    result = row(name, "175 g", part)
    balance.reconcile([result], "current", inventory={"items": []}, sources=[plan])
    assert result["primary"]["display"] == "≈ 288 g"
    assert result["pantry"]["buy"] == "≈ 401 g"
    plan["items"][0]["quantity_parts"] = [dict(quantity="1 cup", preparation="whipped")]
    balance.reconcile([result], "current", inventory={"items": []}, sources=[plan])
    assert "check" in result["pantry"]["filters"] and not result["pantry"]["buy"]
