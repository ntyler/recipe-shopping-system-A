"""Saved shopping totals follow recipe requirements, not ingredient positions."""
from copy import deepcopy

import pytest

from PushShoppingList.services import shopping_estimates as estimates, shopping_totals as totals


def source(recipe, position, value, unit, **extra):
    url = f"https://example.test/{recipe}"
    return dict(label=recipe, url=url, ref=(url, position), value=value, unit=unit,
                quantity=f"{value} {unit}".strip(), **extra)


def project(name, sources, document=None, *, editing=True):
    row = dict(name=name, **totals.summarize(name, sources))
    estimates.project([row], "current", document or {}, editing=editing)
    return row


def approve(row, display="5 medium", status="manual"):
    saved = estimates.decision(row, dict(status=status, display=display))
    return {"quantity_decisions": {"current": {row["quantity_id"]: saved}}}


def onions():
    return [source("bread", 12, "1", "cup", preparation="chopped", choice=("o", "req", "original", None)),
            source("soup", 2, "4", "each")]


@pytest.mark.parametrize("status", ["manual", "accepted"])
def test_reordering_and_relabeling_keep_approval_but_expire_open_edit(status):
    before = project("onion", onions())
    doc = approve(before, status=status)
    original = project("onion", onions(), doc)
    sources = onions()
    sources[0].update(label="Corn Spoon Bread", ref=(sources[0]["url"], 11),
                      value="1.00", quantity="1.0 cup", editor={"index": 11})
    updated = project("onion", list(reversed(sources)), doc, editing=False)
    assert updated["primary"] == original["primary"] == dict(status=status, display="5 medium")
    assert updated["quantity_version"] != original["quantity_version"]
    assert "quantity_requirements" not in updated and "_requirements" not in updated
    assert updated["sources"][1]["label"] == "Corn Spoon Bread"


@pytest.mark.parametrize("change", [
    dict(value="2", quantity="2 cups"), dict(unit="tsp"), dict(size="large"),
    dict(choice=("o", "req", "substitute", None)), dict(recipe_quantity=2),
    dict(url="https://example.test/other"), dict(preparation="minced"),
    dict(purchasable_item="frozen onion"), dict(amount_unspecified=True),
])
def test_changed_requirements_invalidate_the_old_total(change):
    sources = onions()
    doc = approve(project("onion", sources))
    sources[0].update(change)
    updated = project("onion", sources, doc)
    assert "calculated" not in updated and updated["primary"]["status"] != "manual"


def test_legacy_approval_needs_the_original_snapshot_and_stays_on_its_list():
    sources = onions()
    before = project("onion", sources)
    doc = approve(before)
    del doc["quantity_decisions"]["current"][before["quantity_id"]]["requirements"]
    assert project("onion", sources, doc)["primary"]["status"] == "manual"
    archived = dict(name="onion", **totals.summarize("onion", sources))
    estimates.project([archived], "archive", doc, editing=True)
    assert "calculated" not in archived and not archived.get("_requirements")
    sources[0].update(value="2", quantity="2 cups")
    assert "calculated" not in project("onion", sources, doc)


def test_changed_choice_with_same_exact_display_still_invalidates():
    sources = [source("bread", 1, "1", "cup", choice=("a", "b", "original", None))]
    before = project("onion", sources)
    doc = approve(before)
    sources[0]["choice"] = ("a", "b", "substitution", None)
    updated = project("onion", sources, doc)
    assert updated["primary"] == before["primary"]
    assert "calculated" not in updated
    assert updated["quantity_version"] != before["quantity_version"]


def test_two_distinct_equal_requirements_are_not_one():
    sources = onions()
    doc = approve(project("onion", sources))
    extra = dict(sources[0], ref=(sources[0]["url"], 13))
    assert "calculated" not in project("onion", sources + [extra], doc)
    assert "calculated" in project("onion", sources + [deepcopy(sources[0])], doc)


def test_measured_butter_replaces_stale_approval_without_guessing():
    name = "unsalted butter"
    sources = [source("cakes", 2, "1 1/2", "cup", preparation="softened"),
               source("cookies", 4, "175", "g", preparation="softened"),
               source("bread", 1, "", "")]
    doc = approve(project(name, sources), display="24 oz")
    frozen = deepcopy(doc)
    for amount, grams in (("1/2", 627), ("1", 740)):
        sources[-1] = source("bread", 1, amount, "cup")
        row = project(name, sources, doc)
        assert row["primary"]["status"] == "estimated"
        assert row["primary"]["entry"] == f"{grams} gram"
        assert "calculated" not in row
        assert row["_original"] == row["primary"]
        assert row["primary"] == project(name, sources, doc, editing=False)["primary"]
    assert doc == frozen
    # New lists calculate the same weight without needing a prior approval.
    assert project(name, sources)["primary"] == row["primary"]
    for ambiguous in (source("bread", 1, "1", "cup", preparation="whipped"),
                      source("bread", 1, "1", "cup", package_size="8 oz"),
                      source("bread", 1, "", "", amount_unspecified=True),
                      source("bread", 1, "1", "cup", manual=True)):
        sources[-1] = ambiguous
        assert project(name, sources, doc)["primary"]["status"] in estimates.UNRESOLVED
