"""Shopping totals must be lossless and must not alter ingredient data."""
import pytest

from PushShoppingList.services import shopping_totals as totals


def summary(name, *amounts):
    return totals.summarize(name, [dict(quantity=q, label=f"Recipe {i}") for i, q in enumerate(amounts)])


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

