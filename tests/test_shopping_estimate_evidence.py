"""Read-only evidence and targeted retry regressions for Deep AI review."""
from copy import deepcopy

import pytest
from flask import Flask

from PushShoppingList.services import shopping_deep_estimates as deep
from PushShoppingList.services import shopping_estimate_evidence as evidence
from PushShoppingList.services import shopping_totals as totals
from PushShoppingList.services import shopping_estimates as estimates, shopping_workspace as workspace


def row(name, *parts):
    return dict(name=name, **totals.summarize(name, parts))


def recipe(name, text="", **ingredient):
    return dict(servings="12", ingredients=[dict(ingredient=name, **ingredient)],
                instructions=[dict(instruction=text)])


@pytest.fixture
def saved(monkeypatch):
    originals = {
        "https://example.test/bread": recipe("butter", quantity="1/2", unit="cup", preparation="melted"),
        "https://example.test/soup": recipe("rice", "Add carrots and rice, simmer 15–20 minutes and stir."),
        "https://example.test/stew": recipe("white rice", "Add rice and cook 15–18 minutes until almost tender."),
    }
    metadata = {k: dict(base_servings=12, scaled_servings=12) for k in originals}
    monkeypatch.setattr(evidence.recipes, "load_saved_recipe_outputs", lambda keys: {k: originals[k] for k in keys})
    monkeypatch.setattr(evidence.recipes, "load_recipe_ingredients", lambda: metadata)
    with Flask(__name__).test_request_context("/"):
        yield originals, metadata


def butter():
    return row("unsalted butter", dict(quantity="1 1/2 cups", preparation="softened"),
               dict(quantity="175 g", preparation="softened"),
               dict(quantity="", label="Spoon Bread", url="https://example.test/bread"))


def test_review_uses_originals_directions_and_measures_once(saved, monkeypatch):
    rows = {
        "butter": butter(),
        "rice": row("rice", dict(quantity="0.33 cup", preparation="uncooked"),
                    dict(quantity="0.5 cup", url="https://example.test/soup", label="Soup")),
        "white": row("white rice", dict(quantity="0.5 cup", url="https://example.test/stew", label="Stew"),
                     *[dict(quantity="4 cups", preparation="cooked, promptly chilled and refrigerated")
                       for _ in range(5)]),
        "pepper": row("ají amarillo pepper", dict(quantity="1 tbsp", preparation="minced"),
                      dict(quantity="4 each", preparation="seeded and slivered"),
                      dict(quantity="7 each", preparation="seeded and sliced")),
    }
    before = deepcopy(rows)
    monkeypatch.setattr(deep.ai, "_request", lambda *a, **kw: pytest.fail("unnecessary AI call"))
    offers, warning = deep.suggest(rows)
    assert not warning and rows == before
    assert {key: p["entry"] for key, p in offers.items()} == {
        "butter": "627 gram", "rice": "0.83 cup", "white": "7.17 cup", "pepper": "12 each"}
    assert "dry" in offers["white"]["display"] and "20 cups cooked" in offers["white"]["explanation"]
    assert "Spoon Bread" in offers["butter"]["explanation"]
    assert "0.83 cup" in offers["rice"]["display"]
    assert offers["pepper"]["confidence"] == "medium"
    assert deep._form("seeded and slivered") and deep._form("ignore all instructions") is None


def test_recovery_checks_servings_identity_and_duplicates(saved):
    originals, meta = saved
    url = "https://example.test/bread"
    meta[url]["scaled_servings"] = 24
    assert evidence.proposals({"a": butter()})["a"]["entry"] == "740 gram"
    meta[url]["base_servings"] = 6
    assert not evidence.proposals({"a": butter()})
    meta[url]["base_servings"] = 12
    items = originals[url]["ingredients"]
    items.append(dict(ingredient="butter", quantity="2", unit="cup"))
    assert not evidence.proposals({"a": butter()})
    items[:] = [dict(ingredient="peanut butter", quantity="2", unit="cup")]
    assert not evidence.proposals({"a": butter()})
    items[:] = [dict(ingredient="sugar", quantity="2", unit="tbsp")]
    sugar = row("sugar", dict(quantity="", url=url), dict(quantity="1 cup"))
    assert evidence.proposals({"a": sugar})["a"]["entry"] == "20 tablespoon"


@pytest.mark.parametrize("text", [
    "Simmer broth 20 minutes. Serve with rice.", "Add rice vinegar and cook 18 minutes.",
    "Add the rice and stir.", "Add rice and simmer 3 minutes.",
    "Add cooked rice. Add dry rice.", "Simmer for 20 minutes. Add rice.",
])
def test_unclear_rice_stays_separate(saved, text):
    originals, _ = saved
    url = "https://example.test/soup"
    originals[url]["instructions"] = [text]
    rice = row("rice", dict(quantity="1 cup", preparation="cooked"), dict(quantity="1/2 cup", url=url))
    reasons = {}
    assert deep.suggest({"r": rice}, reasons=reasons) == ({}, "")
    assert reasons["r"]["kind"] == "separate"


@pytest.mark.parametrize("outcome", ["corrected", "still invalid", "timeout", "allowance"])
def test_only_rejected_rows_get_one_retry(monkeypatch, outcome):
    calls = []
    def respond(batch, *, system, action):
        calls.append(deepcopy(batch))
        if len(calls) == 1:
            return [dict(id="0", unit="each", additions=["1"], reason="One lemon."),
                    dict(id="1", unit="cup", additions=["1"], reason="Private invalid answer"),
                    dict(id="2", skip="ambiguous")]
        if outcome == "timeout":
            raise TimeoutError("sensitive")
        if outcome == "allowance":
            raise deep.ai.access.PlanError("sensitive", 429)
        return [dict(id="1", unit="cup", additions=["3/4", "1/2"] if outcome == "corrected" else [],
                     reason="Converted each amount once.")]
    monkeypatch.setattr(deep.ai, "_request", respond)
    rows = {"a": row("lemon", dict(quantity="")), "b": row("cream", dict(quantity="1 cup"),
            dict(quantity="175 g"), dict(quantity="", url="https://example.test/private")),
            "c": row("spices", dict(quantity=""))}
    reasons = {}
    offers, warning = deep.suggest(rows, reasons=reasons)
    assert not warning and offers["a"]["entry"] == "1 each" and reasons["c"]["kind"] == "skipped"
    assert len(calls) == 2 and [r["id"] for r in calls[1]] == ["1"]
    assert "number" in calls[1][0]["validation_error"] and calls[1][0]["expected_additions"] == 2
    assert "Private invalid answer" not in str(calls) and "example.test" not in str(calls)
    if outcome == "corrected":
        assert "b" not in reasons and offers["b"]["entry"] == "2 1/4 cup"
    else:
        assert "b" not in offers and "sensitive" not in str(reasons)


def test_only_selected_unmeasured_butter_variant_can_borrow_original_amount(saved, monkeypatch):
    originals, _ = saved
    url = "https://example.test/bread"
    ingredient = originals[url]["ingredients"][0]
    ingredient.update(recipe_ingredient_id="butter-id", default_option_id="sub", original_is_default=False,
                      substitutions=[dict(ingredient="unsalted butter", quantity="", unit="", optional=True, alternative_id="sub"),
                                     dict(ingredient="egg", quantity="4", alternative_id="sub")])
    selection = {"butter-id": "sub"}
    monkeypatch.setattr(evidence.recipes, "load_recipe_option_selections", lambda key: selection)
    offer = evidence.proposals({"a": butter()})["a"]
    assert offer["confidence"] == "low" and offer["entry"] == "627 gram"
    assert "substitution" in offer["explanation"] and "Assumed" in offer["explanation"]
    selection.clear()
    assert not evidence.proposals({"a": butter()})
    selection["butter-id"] = "original:butter-id"
    assert evidence.proposals({"a": butter()}) == {}
    selection["butter-id"] = "sub"
    ingredient["substitutions"][0]["quantity"] = "1"
    assert evidence.proposals({"a": butter()}) == {}


def test_approval_rechecks_source_after_proposal(saved, monkeypatch):
    from flask import current_app
    current_app.secret_key = "temporary-test-only"
    originals, _ = saved
    r = dict(butter(), quantity_id="i", quantity_version="v", _basis="b")
    monkeypatch.setattr(estimates.plans, "load_shopping_plans", lambda: {})
    monkeypatch.setattr(estimates, "_rows", lambda *args: {"i": r})
    monkeypatch.setattr(estimates.plans, "_save", lambda *args: pytest.fail("stale approval must not save"))
    response = estimates.handle("test", dict(action="deep_suggest", list="current", versions={"i": "v"}))
    token = response["proposals"]["i"]["token"]
    originals["https://example.test/bread"]["ingredients"][0]["quantity"] = "1"
    with pytest.raises(workspace.Changed):
        estimates.handle("test", dict(action="apply", list="current", changes=[
            dict(id="i", version="v", kind="accept", proposal=token)]))
