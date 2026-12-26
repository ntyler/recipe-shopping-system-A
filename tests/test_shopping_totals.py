"""Shopping totals must be lossless and must not alter ingredient data."""
from fractions import Fraction

import pytest

from PushShoppingList.services import shopping_totals as totals
from PushShoppingList.services import shopping_yields


def summary(name, *amounts):
    return totals.summarize(name, [dict(quantity=q, label=f"Recipe {i}") for i, q in enumerate(amounts)])


@pytest.mark.parametrize("name,parts,expected", [
    ("Lemon", [("2", "juiced and zested"), ("1", "sliced"), ("2", "juiced and strained")], "5"),
    ("Large onions", [("2", "chopped"), ("3", "sliced into thin rings"), ("2", "sliced")], "7"),
    ("Green onions", [("2", "chopped")], "2"),
    ("Lemon juice", [("1 cup", ""), ("½ cup", ""), ("¼ cup", ""), ("1 tbsp", "")], "14½ fl oz"),
    ("Fresh lemon juice", [("1 cup", "")], "1 cup"),
    ("Lemon slice", [("1", "")], "1 slice"),
    ("Lemon slices", [("2", ""), ("1 slice", "")], "3 slices"),
    ("Garlic cloves", [("2 each", "minced"), ("1 clove", "chopped")], "3 cloves"),
])
@pytest.mark.parametrize("field", ["preparation", "variant"])
def test_one_exact_shopping_value_keeps_preparation(name, parts, expected, field):
    sources = [dict(quantity=q, **{field: prep}) for q, prep in parts]
    result = totals.summarize(name, sources)
    assert result["primary"] == {"status": "exact", "display": expected}
    assert [(s["quantity"], s.get(field, "")) for s in result["sources"]] == parts


def test_missing_unit_and_missing_amount_are_visible():
    soda = totals.summarize("Lemon-lime soda", [dict(quantity="1 bottle", preparation="chilled"), dict(quantity="2")])
    assert soda["primary"]["display"] == "1 bottle"
    assert soda["primary"]["status"] == "partial"
    assert "Incomplete quantity" in soda["primary"]["explanation"]
    assert soda["sources"][1]["note"] == "Unit unspecified"
    assert summary("Salt", "to taste")["primary"]["status"] == "review"
    assert summary("Flour", "1 cup", "to taste")["primary"]["status"] == "partial"
    assert summary("Garlic", "10 g", "3 cloves", "")["primary"]["status"] == "review"


def test_recipe_source_reasons_preserve_requirements_and_valid_counts():
    result = totals.summarize("Garlic", [
        dict(label="Pescado a la Macho", quantity="¼ cup tablespoon"),
        dict(label="Calamari Frito", quantity="1 tbsp", value="2", unit="tbsp", meal_plan_source_id="private"),
        dict(quantity="2 tablespoons", manual=True),
        dict(quantity=""),
        dict(quantity="to taste"),
    ])
    conflict, plan, manual, missing, vague = result["sources"]
    assert conflict["note"] == "Conflicting units" and conflict["quantity"] == "¼ cup tablespoon"
    assert plan["kind"] == "meal_plan" and plan["requirement"] == "2 tbsp"
    assert "meal_plan_source_id" not in plan and plan["quantity"] == "1 tbsp"
    assert manual["kind"] == "manual" and result["totals"] == ["4 tbsp"]
    assert missing["note"] == "Amount unspecified" and vague["note"] == "Check amount or unit"
    assert "note" not in summary("Lemon", "2")["sources"][0]


def test_known_mixed_units_and_forms_do_not_mark_recipes_missing():
    counts = summary("Tortilla", "2 each", "1 cup")
    assert counts["combination"] == "Mixed units · each and cups"
    assert counts["totals"] == ["2", "1 cup"]
    cilantro = summary("Cilantro", "2 sprigs", "¼ cup", "¼ cup", "¼ cup")
    assert cilantro["combination"] == "Mixed units · sprigs and cups"
    assert cilantro["totals"] == ["2 sprigs", "3/4 cup"]
    assert len(cilantro["sources"]) == 4 and not any(s.get("note") for s in cilantro["sources"])
    milk = totals.summarize("Milk", [dict(quantity="1 bottle", package_size=s) for s in ("1 L","2 L")])
    assert milk["combination"] == "Different product forms or sizes"


def test_documented_raw_yield_preserves_exact_subtotals_and_originals():
    result = totals.summarize("Garlic", [
        dict(quantity="3 cloves", variant="minced"), dict(quantity="2 tsp", preparation="finely minced"),
        dict(quantity="10 g", preparation="Minced."),
    ])
    assert result["primary"]["display"] == "≈ 2 bulbs"
    assert result["primary"]["status"] == "estimated"
    assert "10 1/3 cloves" in result["primary"]["explanation"]
    assert "rounded up" in result["primary"]["explanation"]
    assert result["totals"] == ["3 cloves", "2 tsp · minced", "10 g"]
    assert result["sources"][1]["preparation"] == "finely minced"
    assert "amount" not in result


def test_estimate_sums_before_rounding_with_controlled_factors(monkeypatch):
    # Five pieces per pack. Each piece yields 1/3 tsp chopped or 2 g.
    monkeypatch.setattr(shopping_yields, "YIELDS", {
        "sample": shopping_yields.PurchaseYield("pack", "piece", 5, {
            ("teaspoon", "chopped"): (Fraction(1, 3), "tsp chopped"), ("gram", ""): (2, "g"),
        })
    })
    rows = [dict(quantity="1 tsp", preparation="chopped"), dict(quantity="4 g")]
    assert totals.summarize("Sample", rows)["primary"]["display"] == "≈ 1 pack"
    assert totals.summarize("Sample", rows + [dict(quantity="1/10 g")])["primary"]["display"] == "≈ 2 packs"
    assert totals.summarize("Sample", rows[:1])["primary"]["display"] == "1 tsp"


def test_missing_yield_does_not_guess_or_discard_quantities(monkeypatch):
    monkeypatch.setattr(shopping_yields, "YIELDS", {})
    result = summary("Garlic", "3 cloves", "10 g")
    assert result["primary"]["status"] == "review"
    assert result["totals"] == ["3 cloves", "10 g"]
    assert "amount" not in result


def test_explicit_purchase_form_and_legacy_missing_demand():
    sources = [dict(ingredient="Garlic cloves", purchasable_item="Garlic", quantity="3"),
               dict(ingredient="Garlic", quantity="2 tsp", preparation="minced")]
    assert totals.summarize("Garlic", sources)["primary"]["display"] == "≈ 1 bulb"
    sources[0]["amount_unspecified"] = True
    assert totals.summarize("Garlic", sources)["primary"]["status"] == "review"
    legacy = dict(quantity="2", parts=[dict(value="2")], amount_unspecified=True)
    assert totals.summarize("Onion", [legacy])["primary"]["status"] == "partial"


@pytest.mark.parametrize("name,first,second", [
    ("Garlic", dict(quantity="1 tsp"), dict(quantity="2 cloves")),
    ("Garlic", dict(quantity="10 g", preparation="jarred"), dict(quantity="1 clove")),
    ("Garlic", dict(quantity="10 g", purchasable_item="Garlic powder"), dict(quantity="1 clove")),
    ("Garlic", dict(quantity="10 g", purchasable_item="Jarred minced garlic"), dict(quantity="5 g")),
    ("Garlic powder", dict(quantity="1 tbsp", preparation="minced"), dict(quantity="1 clove")),
    ("Onion", dict(quantity="1 cup", preparation="diced"), dict(quantity="1 each")),
    ("Onion", dict(quantity="1 cup", preparation="diced"), dict(quantity="1 cup", preparation="sliced")),
    ("Onion", dict(quantity="1", size="large"), dict(quantity="1", size="medium")),
    ("Onion", dict(quantity="1", variant="large, sliced"), dict(quantity="1", variant="sliced")),
    ("Milk", dict(quantity="1 bottle", package_size="1 L"), dict(quantity="1 bottle", package_size="2 L")),
    ("Lemon", dict(quantity="1 slice"), dict(quantity="1 whole lemon")),
])
def test_incompatible_products_or_measures_require_review(name, first, second):
    result = totals.summarize(name, [first, second])
    assert result["primary"]["display"] == "Set quantity"
    assert len(result["totals"]) == len(result["sources"]) == 2


def test_independent_parts_without_ids_and_legacy_saved_quantities():
    record = dict(parts=[dict(value="2", unit="", variant="sliced")])
    assert totals.summarize("Lemon", [record, record])["primary"]["display"] == "4"
    record["ref"] = "same"
    assert totals.summarize("Lemon", [record, record])["primary"]["display"] == "2"
    items = [dict(id="l", name="Lemon", sources=[
        dict(id="meal", quantity="3 + 2 lemons", recipe_name="Lemonade", recipe_url="")])]
    saved = totals.saved_groups(items, [])
    assert saved[0]["primary"]["display"] == "5"
    assert saved[0]["sources"][0]["quantity"] == "3 + 2 lemons"


@pytest.mark.parametrize("name,values,expected", [
    ("Lemons", ["3", "2 lemons"], ["5"]),
    ("Lemons", ["3 whole lemons", "2 whole lemons"], ["5"]),
    ("Lemon juice", ["1¾ US cups", "1 US tbsp"], ["14 1/2 fl oz"]),
    ("Garlic", ["3 garlic cloves", "2 cloves", "10g"], ["5 cloves", "10 g"]),
    ("Lemon", ["3 + 2 lemons"], ["5"]),
    ("Large onions", ["2", "5"], ["7"]),
    ("Crema", ["2 cups", "½ cup"], ["2 1/2 cups"]),
    ("Oil", ["1 tbsp", "3 teaspoons"], ["2 tbsp"]),
    ("Juice", ["1¾ cups", "1 tablespoon"], ["14 1/2 fl oz"]),
    ("Flour", ["100 grams", "0.5 kg"], ["600 g"]),
    ("Milk", ["0.5 L", "50 ml"], ["550 ml"]),
    ("Garlic", ["3 cloves", "2 cloves", "10 g"], ["5 cloves", "10 g"]),
    ("Garlic", ["10g gram", "4 g"], ["14 g"]),
    ("Flour", ["1/3 cup", "2/3 cups"], ["1 cup"]),
    ("Sugar", ["0.1 kg", "200 g", "1 cup cup"], ["300 g", "1 cup"]),
])
def test_exact_totals(name, values, expected):
    result = summary(name, *values)
    assert result["totals"] == expected
    assert "qualification" not in result
    assert [s["quantity"] for s in result["sources"]] == values


@pytest.mark.parametrize("bad", ["", "to taste", "1/0 cup", "1/4 cup tablespoon", "1-3 cups", "2", "1/2/3 cup"])
def test_partial_preserves_all_originals(bad):
    result = summary("Milk", "2 cups", "2 cups", bad)
    assert result["totals"] == ["4 cups"]
    assert result["qualification"] == "Plus an unspecified amount"
    assert [s["quantity"] for s in result["sources"]] == ["2 cups", "2 cups", bad]
    assert result["sources"][-1]["note"]


def test_no_assumed_package_size_or_unlabelled_count():
    result = summary("Soda", "1 bottle", "2")
    assert result["totals"] == ["1 bottle"]
    assert result["sources"][1]["note"] == "Unit unspecified"
    assert summary("Soda", "2")["qualification"] == "Amount unspecified"
    assert summary("Flour", "1/4 cup tablespoon")["totals"] == []


def test_identity_uses_modifiers_and_mappings_and_keeps_original_keys():
    items = ["Tea", "=== PRODUCE ===", "Large onion", "Red onion", "large  ONIONS", "Medium onion",
             "Yellow onions", "Lemon", "Lemon juice", "Fresh lemon juice", "Bottled lemon juice",
             "Garlic cloves", "Garlic powder", "Glass", "Glas"]
    groups = totals.current_groups(items, {})
    assert len(groups) == len(items)-2
    assert groups[1]["members"] == ["Large onion", "large  ONIONS"]
    assert "section" not in groups[0]
    assert groups[1]["section"] == "PRODUCE"
    assert len(totals.current_groups(items, {"large onion":{"buy_as":"Diced onion"}})) == len(items)-1
    repeated = totals.current_groups(["Tea", "=== PANTRY ===", "TEA", "Lemon", "=== OTHER ===", "Lemons"], {})
    assert len(repeated) == 2 and repeated[0]["members"] == ["Tea"]
    assert repeated[1]["section"] == "PANTRY"


def test_deduplicate_references_and_respect_structured_amounts():
    row = dict(ref=("a", 0), label="A", quantity="0.33 cups", value="1/3", unit="cup")
    sources = [row, row.copy(), dict(row, ref=("b", 0)), dict(row, ref=("a", 1))]
    result = totals.summarize("Cream", sources)
    assert result["totals"] == ["1 cup"]
    assert len(result["sources"]) == 3
    assert result["sources"][0]["quantity"] == "0.33 cups"
    assert totals.summarize("Cream", [row, dict(row, ref=("b", 0), variant="frozen")])["totals"] == [
        "1/3 cup", "1/3 cup · frozen"]


def test_plan_replaces_original_quantity_for_mapped_item_only():
    from PushShoppingList.services.meal_plan_shopping_service import merge_plan_quantity_sources
    base = {"lemons": [
        dict(item_key="lemon juice", purchase_group_key="lemons", url="recipe://drink", quantity="1 cup"),
        dict(item_key="lemon", purchase_group_key="lemons", url="recipe://drink", quantity="1"),
    ]}
    planned = {"lemon juice": [dict(item_key="lemon juice", url="recipe://drink", quantity="3 cups")]}
    merged = merge_plan_quantity_sources(base, planned, match_original=True)
    assert [s["quantity"] for s in merged["lemons"]] == ["1"]
    assert merged["lemon juice"] == planned["lemon juice"]

