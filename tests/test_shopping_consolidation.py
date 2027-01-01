"""Shopping quantities can share a total while preserving every source line."""
from copy import deepcopy
from fractions import Fraction

import pytest

from PushShoppingList.services import pantry_balance, shopping_estimates, shopping_totals


def combine(name, *sources):
    before = deepcopy(sources)
    row = dict(name=name, **shopping_totals.summarize(name, sources))
    assert sources == before
    return row


@pytest.mark.parametrize("name,first,second,expected", [
    ("Garlic", dict(quantity="71 cloves"), dict(quantity="3 cloves", preparation="crushed"), "74 cloves"),
    ("Red onion", dict(quantity="1/2"), dict(quantity="2", preparation="thick wedges"), "2½"),
    ("Beef chuck", dict(quantity="1 lb", preparation="small cubes"),
     dict(quantity="2 lb", preparation="cut in 1.5-inch chunks"), "3 lb"),
    ("Queso fresco", dict(quantity="3 oz", preparation="pasteurized, cubed"),
     dict(quantity="1 lb", preparation="pasteurized, crumbled"), "1 lb + 3 oz"),
    ("Vegetable oil", dict(quantity="1 cup"), dict(quantity="1 tbsp", preparation="for frying"), "17 tbsp"),
    ("Lime juice", dict(quantity="1/2 cup", preparation="fresh"), dict(quantity="1 tbsp"), "9 tbsp"),
    ("Egg", dict(quantity="3", preparation="large"), dict(quantity="4", preparation="hard-boiled"), "7"),
    ("Cooked rice", dict(quantity="1 cup", preparation="refrigerated"), dict(quantity="4 cups"), "5 cups"),
    ("Evaporated milk", dict(quantity="6 1/2 cups"), dict(quantity="1 can", preparation="12 fl oz"), "8 cups"),
    ("Stock", dict(quantity="500 ml"), dict(quantity="2 jars", package_size="250 ml"), "1000 ml"),
])
def test_shopping_consolidation_preserves_details(name, first, second, expected):
    row = combine(name, first, second)
    assert row["primary"]["status"] == "exact"
    assert row["primary"]["display"] == row["amount"] == expected
    assert len(row["totals"]) == len(row["sources"]) == 2
    for detail, original in zip(row["sources"], (first, second)):
        assert original.items() <= detail.items()
    reversed_row = combine(name, second, first)
    assert row["primary"] == reversed_row["primary"]


@pytest.mark.parametrize("name,first,second", [
    ("Onion", dict(quantity="1 cup"), dict(quantity="1 cup", preparation="thin strips")),
    ("Cilantro", dict(quantity="1 cup"), dict(quantity="1 cup", preparation="chopped")),
    ("White rice", dict(quantity="1 cup"), dict(quantity="1 cup", preparation="cooked and chilled")),
    ("Egg", dict(quantity="1", size="small"), dict(quantity="1", size="large")),
    ("Cheese", dict(quantity="2 oz", preparation="raw, cubed"),
     dict(quantity="3 oz", preparation="pasteurized, crumbled")),
    ("Lime juice", dict(quantity="1 cup", preparation="fresh"), dict(quantity="1 cup", preparation="bottled")),
    ("Garlic", dict(quantity="2 cloves", variant="roasted"), dict(quantity="1 clove", preparation="crushed")),
    ("Milk", dict(quantity="1 cup"), dict(quantity="1 can", package_size="14 oz")),
    ("Milk", dict(quantity="1 cup"), dict(quantity="1 can", preparation="about 12 fl oz")),
    ("Milk", dict(quantity="1 cup"), dict(quantity="1 can", preparation="12 fl oz", package_size="8 fl oz")),
    ("Milk", dict(quantity="1 bottle", package_size="1 L"), dict(quantity="1 bottle", package_size="500 ml")),
    ("Flour", dict(quantity="8 cups"), dict(quantity="150 g")),
    ("Onion", dict(quantity="3 each"), dict(quantity="1 cup", preparation="minced")),
])
def test_ambiguous_forms_and_conversions_remain_visible(name, first, second):
    row = combine(name, first, second)
    assert row["primary"]["status"] == "review"
    assert pantry_balance.reading(row) is None


@pytest.mark.parametrize("extra", [dict(quantity=""), dict(quantity="1 clove", amount_unspecified=True),
                                    dict(quantity="to taste"), dict(quantity="1 clove", missing=True)])
def test_unknown_remainder_cannot_disappear(extra):
    row = combine("Garlic", dict(quantity="2 cloves"), dict(quantity="1 clove", preparation="crushed"), extra)
    assert row["primary"]["status"] == "review"
    assert "amount" not in row


def test_bare_number_next_to_volume_keeps_missing_unit_warning():
    row = combine("Onion", dict(quantity="3"), dict(quantity="1 cup", preparation="minced"))
    assert row["primary"]["status"] == "partial"
    assert row["sources"][0]["note"] == "Unit unspecified"


def test_exact_measurements_survive_compound_and_rounded_shopping_labels():
    water = combine("Water", dict(quantity="277 fl oz"), dict(quantity="250 ml"))
    assert water["primary"]["display"].startswith("≈") and water["primary"]["display"].endswith(" L")
    assert pantry_balance.reading(water) == (277 * pantry_balance.measure("fluid ounce")[1] + 250, "milliliter")
    beef = combine("Beef", dict(quantity="1 lb"), dict(quantity="3 oz", preparation="thin strips"))
    assert pantry_balance.reading(beef) == (19, "ounce")
    mixed = combine("Sugar", dict(quantity="1 lb"), dict(quantity="500 g"))
    assert pantry_balance.reading(mixed) == (Fraction("953.59237"), "gram")


def test_previous_decision_survives_until_the_source_changes():
    first = dict(quantity="2 cloves", ref="a")
    second = dict(quantity="3 cloves", preparation="crushed", ref="b")
    row = combine("Garlic", first, second, second)
    assert row["amount"] == "5 cloves" and len(row["sources"]) == 2
    item = shopping_estimates.quantity_key(row, "current")
    approval = dict(status="manual", display="8 cloves")
    document = dict(quantity_decisions={"current": {item: dict(basis=row["quantity_basis"], primary=approval)}})
    shopping_estimates.project([row], "current", document)
    assert row["primary"] == approval and pantry_balance.reading(row) == (8, "clove")
    updated = combine("Garlic", first, dict(second, quantity="4 cloves"))
    shopping_estimates.project([updated], "current", document)
    assert updated["primary"]["display"] == "6 cloves"
