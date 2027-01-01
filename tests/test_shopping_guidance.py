"""Shopping guidance must never change recipe demand or silently drop a serving."""
from copy import deepcopy

import pytest

from PushShoppingList.services import pantry_balance as pantry
from PushShoppingList.services import shopping_guidance as guidance
from PushShoppingList.services import shopping_totals as totals


def source(label, quantity, **kw):
    return dict(label=label, url="recipe:" + label, quantity=quantity, **kw)


def row(name, *sources):
    parts = [dict({"ingredient": name}, **s) for s in sources]
    return dict(name=name, **totals.summarize(name, parts))


def combine(a, b, state=None):
    rows = [a, b]
    before = deepcopy(rows)
    result = totals.purchase_rows(rows, {id(r): r["sources"] for r in rows}, state)
    assert rows == before
    return result


@pytest.mark.parametrize("generic,amount,prep,product,other,expected", [
    ("egg", "54", "hard-boiled and quartered", "large egg", "2", "56"),
    ("sugar", "2 1/3 cups", "", "granulated sugar", "1 1/2 cups", "3⅚ cups"),
    ("milk", "1 cup", "", "whole milk", "16 tbsp", "2 cups"),
    ("corn", "1 cup", "fresh", "corn kernels", "5 1/2 cups", "6½ cups"),
    ("cumin", "1 1/2 tsp", "", "ground cumin", "1 1/2 tsp", "1 tbsp"),
    ("Olives", "8 each", "pitted and halved", "black olives", "16 each", "24"),
])
def test_compatible_product_keeps_both_edit_targets(generic, amount, prep, product, other, expected):
    a = dict(row(generic, source("A", amount, preparation=prep)), quantity_id="a", quantity_version="1")
    b = dict(row(product, source("B", other)), quantity_id="b", quantity_version="2")
    for first, second in ((a, b), (b, a)):
        merged, = combine(first, second)
        assert merged["name"] == product and merged["primary"]["display"] == expected
        assert {s["native_target"]["id"] for s in merged["sources"]} == {"a", "b"}
        assert "quantity_id" not in merged
    assert len(combine(a, b, {generic.lower(): {"store": "another"}})) == 2
    assert len(combine(a, dict(b, calculated=b["primary"]))) == 2


@pytest.mark.parametrize("generic,product,qty,conflict", [
    ("cumin", "ground cumin", "1 tsp", dict(preparation="whole seeds")),
    ("milk", "whole milk", "1 cup", dict(preparation="skim")),
    ("corn", "corn kernels", "1 cup", dict(preparation="cream-style")),
    ("sugar", "granulated sugar", "1 cup", dict(preparation="powdered")),
    ("egg", "large egg", "1", dict(preparation="whites only")),
    ("olives", "black olives", "2 each", dict(preparation="green")),
    ("olives", "black olives", "2 each", dict(quantity="2")),
    ("egg", "large egg", "2", dict(optional=True)),
    ("corn", "corn kernels", "1 cup", dict(quantity="1 can")),
])
def test_incompatible_forms_stay_visible(generic, product, qty, conflict):
    a = row(generic, dict(source("A", qty), **conflict))
    assert len(combine(a, row(product, source("B", qty)))) == 2


def project(rows):
    pantry.reconcile(rows, "current", inventory={"items": []}, sources=[])
    return next((r["shopping_guidance"] for r in rows if r.get("shopping_guidance")), {})


def test_mixed_approval_counts_only_once_and_uses_remaining_stock():
    mixed = row("white rice", source("Wok", "20 cups", preparation="cooked"), source("Soup", "1/2 cup"))
    mixed["primary"] = dict(status="manual", entry="7 1/6 cups", display="7⅙ cups")
    cooked = row("cooked rice", source("Salmon", "6 cups"))
    raw = row("long-grain rice", source("Side", "1 cup"))
    rows = [mixed, cooked, raw, row("rice vinegar", source("Glaze", "1 cup"))]
    guide = project(rows)
    assert guide["rice"]["dry_cups"] == "61/6"
    cooked["pantry"]["amount"] = "3"
    guidance.annotate(rows)
    assert rows[0]["shopping_guidance"]["rice"]["dry_cups"] == "55/6"
    cooked["pantry"]["amount"] = ""
    guidance.annotate(rows)
    assert not rows[0].get("shopping_guidance")
    mixed["primary"].update(entry="12 cups", display="12 cups")
    assert "rice" not in project(rows)


@pytest.mark.parametrize("prep", ["frozen", "partially cooked", "instant", "cooked or dry"])
def test_ambiguous_rice_suppresses_all_in_total(prep):
    rows = [row("cooked rice", source("Soup", "6 cups", preparation=prep)),
            row("rice", source("Other", "1 cup"))]
    assert "rice" not in project(rows)


def test_side_overlap_is_evidence_only_and_recomputes():
    rows = [row(food, source("Salsa", "1 tbsp"), source("Plate", "2 tbsp"))
            for food in ("cilantro", "lime juice", "onion")]
    rows += [row("fish", source("Plate", "1 lb")),
             row("cooked white rice", source("Plate", "3 cups")),
             row("rice", source("Rice", "1 cup")),
             row("rice vinegar", source("Dressing", "1 tbsp"))]
    before = deepcopy(rows)
    results = guidance.side_overlaps(rows)
    assert [(v["recipe"], v["dishes"]) for v in results] == [("Rice", ["Plate"]), ("Salsa", ["Plate"])]
    assert before == rows
    rows[0]["sources"][0].update(quantity="3 tbsp", requirement="3 tbsp")
    assert [v["recipe"] for v in guidance.side_overlaps(rows)] == ["Rice"]


def test_serving_sizes_require_same_ingredients_and_a_main_is_not_a_sauce():
    rows = [row("clove", source("Tea (Glass)", "1"), source("Tea (Pitcher)", "4", ingredient="cloves"))]
    assert guidance.side_overlaps(rows)[0]["recipe"] == "Tea (Glass)"
    rows.append(row("sugar", source("Tea (Glass)", "1 tbsp")))
    assert not guidance.side_overlaps(rows)
    rows = [row(food, source("Plate", "1 cup"), source("Deluxe", "1 cup"))
            for food in ("beef", "fries", "cooked rice")]
    assert not guidance.side_overlaps(rows + [row("egg", source("Deluxe", "1"))])


def test_approved_whole_count_and_mixed_measures_do_not_require_new_quantity():
    onion = dict(name="onion", primary=dict(status="accepted", display="≈ 5 each", entry="5 each"))
    potato = dict(name="potato", totals=["3 lb · starchy", "4 · small"],
                  primary=dict(status="manual", mode="separate", display="3 lb · starchy + 4 · small"))
    project([onion, potato])
    assert onion["pantry"]["buy"] == "5"
    assert potato["pantry"]["buy"] == potato["primary"]["display"]
    assert potato["pantry"]["amount"] == "" and "check" not in potato["pantry"]["filters"]
