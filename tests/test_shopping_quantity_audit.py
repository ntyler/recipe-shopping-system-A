"""The shopping audit is opt-in and cannot silently change shopping demand."""
from copy import deepcopy
from types import SimpleNamespace
import json

from flask import Flask
import pytest

from PushShoppingList.services import shopping_quantity_audit as audit
from PushShoppingList.services import shopping_estimates as est, shopping_estimate_ai as ai
from PushShoppingList.services import shopping_totals as totals


@pytest.fixture
def cart(monkeypatch):
    def row(name, quantity):
        item = dict(name=name, **totals.summarize(name, [dict(quantity=quantity, label="Hidden title",
                                                              url="https://private.invalid/secret")]))
        est.project([item], "current", {}, editing=True)
        return item
    exact, manual, gap = row("salt", "1 tsp"), row("sugar", "3 cups"), row("lemon", "")
    manual.update(calculated=manual["primary"], primary=dict(status="manual", display="7 cups"))
    rows = {r["quantity_id"]: r for r in (exact, manual, gap)}
    monkeypatch.setattr(audit, "grouped_rows", lambda k: (deepcopy(rows), {}))
    monkeypatch.setattr(est, "_rows", lambda *a, **k: deepcopy(rows))
    monkeypatch.setattr(est.plans, "load_shopping_plans", lambda: {})
    monkeypatch.setattr(est.plans, "_save", lambda *a: pytest.fail("review saved shopping data"))
    monkeypatch.setattr(audit.analysis.evidence.recipes, "load_saved_recipe_outputs", lambda keys: {})
    monkeypatch.setattr(audit.analysis.evidence.recipes, "load_recipe_ingredients", lambda: {})
    monkeypatch.setattr(ai, "_request", lambda *a, **kw: pytest.fail("unexpected AI request"))
    app = Flask(__name__)
    app.secret_key = "test-only"
    with app.test_request_context("/"):
        yield rows, dict(action="deep_suggest", verify=True, list="current", entire=True,
                         groups={i: [i] for i in rows}, versions={i: r["quantity_version"] for i, r in rows.items()})


def test_free_review_and_scope(cart):
    rows, body = cart
    result = est.handle("guest", dict(body, action="quick_review"))
    assert not result["proposals"] and result["usage"]["requests"] == 0
    assert [c["kind"] for c in result["checks"].values()] == ["calculated", "manual", "local_review"]
    for bad in (dict(entire=False), dict(groups={}), dict(versions={next(iter(rows)): "stale"})):
        with pytest.raises(est.workspace.Changed):
            est.handle("guest", dict(body, **bad))


def test_full_review_and_meter(cart, monkeypatch):
    rows, body = cart
    before = deepcopy(rows)
    def answer(batch, *, meter, **kw):
        assert not any(w in str(batch) for w in ("Hidden title", "https", "private.invalid", *rows))
        meter.start(batch, "mock")
        meter.record(dict(totalTokens=88, billableCostUsd=0.003))
        if kw["system"] == audit.VERIFY:
            assert [r["target"] for r in batch] == ["1 tsp", "7 cups"]
            return [dict(id="v0", verdict="match", reason="One teaspoon."),
                    dict(id="v1", verdict="difference", reason="Recipe calls for 3 cups.")]
        return [dict(id=batch[0]["id"], unit="each", additions=["2"], reason="Two lemons.")]
    monkeypatch.setattr(ai, "_request", answer)
    result = est.handle("guest", body)
    assert [r["kind"] for r in result["checks"].values()] == ["verified", "difference", "estimated"]
    assert result["usage"] == dict(sent=3, requests=2, tokens=176, cost=0.006, models=["mock"], records=2)
    assert list(result["proposals"]) == [list(rows)[-1]]
    assert rows == before


def test_invalid_verdict_retries_only_missing(cart, monkeypatch):
    rows, body = cart
    calls = []
    def answer(batch, *, meter, **kw):
        calls.append([r["id"] for r in batch])
        meter.start(batch, "mock")
        meter.record(dict(totalTokens=41))
        return [dict(id=p["id"], verdict="match", reason="Good math." if p["id"] == "v0" else "<bad>")
                for p in batch]
    monkeypatch.setattr(ai, "_request", answer)
    result = est.handle("guest", body)
    assert calls == [["v0","v1"], ["v1"]]
    assert result["warning"] and list(result["checks"]) == [next(iter(rows))]
    assert result["usage"]["sent"] == 2 and result["usage"]["tokens"] == 82
    assert result["usage"]["cost"] is None and not result["proposals"]


def test_combined_purchase_once(cart, monkeypatch):
    rows, body = cart
    left, right, missing = rows
    del rows[missing]
    del body["versions"][missing]
    body["groups"] = {left: [left, right]}
    for r in rows.values():
        r["quantity_group"] = [left, right]
    whole = dict(name="salt", **totals.summarize("salt", [dict(quantity="1 tsp"), dict(quantity="2 tsp")]))
    monkeypatch.setattr(audit, "grouped_rows", lambda k: (rows, {left: whole}))
    def answer(batch, **kwargs):
        assert len(batch) == 1 and batch[0]["parts"] == ["1 tsp", "2 tsp"]
        return [dict(id="v0", verdict="match", reason="Three tsp.")]
    monkeypatch.setattr(ai, "_request", answer)
    result = est.handle("guest", body)
    assert list(result["checks"]) == [left]
    assert result["checks"][left]["members"] == [left, right]
    assert not result["proposals"]
    with pytest.raises(est.workspace.Changed):
        est.handle("guest", dict(body, versions={left: body["versions"][left]}))


def test_transport_records_model_usage(monkeypatch):
    monkeypatch.setattr(ai.access, "enforce", lambda *a, **k: None)
    monkeypatch.setattr(ai.access, "current_policy", lambda: None)
    monkeypatch.setattr(ai.access, "ai_exhausted", lambda d: False)
    monkeypatch.setattr(ai, "openai_usage_dashboard_for_user", lambda u: {})
    monkeypatch.setattr(ai, "active_user_id", lambda: "viewer")
    monkeypatch.setattr(ai, "model_value_for_env", lambda name: ("mock", "test"))
    monkeypatch.setattr(ai, "build_openai_chat_payload", lambda *a, **kw: ({}, None, "mock"))
    monkeypatch.setattr(ai, "get_openai_client", lambda: SimpleNamespace(with_options=lambda **k: object()))
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"rows": []})))])
    monkeypatch.setattr(ai, "throttled_chat_completion", lambda *a, **k: response)
    def record(res, feature, model, metadata):
        assert metadata == dict(row_count=1, review_id="unique", scope="entire", operation="verify")
        return dict(totalTokens=113, billableCostUsd=None)
    monkeypatch.setattr(ai, "record_openai_usage", record)
    meter = audit.Meter("unique", True)
    assert ai._request([dict(id="v0")], system=audit.VERIFY, action=audit.deep.ACTION, meter=meter) == []
    assert meter.summary() == dict(sent=1, requests=1, records=1, tokens=113, models=["mock"], cost=None)

def check(name, display, *parts):
    sources = [dict(quantity=p[0], preparation=p[1] if len(p) > 1 else "") for p in parts]
    return audit.math_checks.calculate(dict(name=name, sources=sources), dict(display=display))


@pytest.mark.parametrize("name,saved,parts,kind,term", [
    ("cilantro", "7 bunches", [("5.875 cups", "chopped"), ("10 tbsp", "chopped")], "purchase", "19½ oz"),
    ("ginger", "3 oz", [("10 tsp", "grated"), ("5 tbsp", "grated"), ("1 tbsp", "sliced")],
     "purchase", "8⅓ tbsp grated"),
    ("ají amarillo pepper", "12", [("11 each", "seeded and sliced"), ("1 tbsp", "minced")],
     "purchase", "one extra"),
    ("ají amarillo pepper", "11", [("11 each", "seeded and sliced"), ("1 tbsp", "minced")],
     "conversion", "one extra"),
    ("sweetened condensed milk", "2 cans", [("1 can", "14 oz"), ("3/4 cup",)], "purchase", "630 g"),
    ("evaporated milk", "8 cups", [("1 can", "12 fl oz"), ("6.5 cups",)], "exact", "8 cups"),
    ("rice", "⅚ cup", [("0.33 cup", "dry"), ("1/2 cup", "uncooked")], "rounding", "0.83 cup"),
    ("rice", "⅚ cup", [("0.30 cup", "dry"), ("1/2 cup", "dry")], "difference", "differs"),
    ("white rice", "7⅙ cups", [("1/2 cup", "dry"), ("4 cups", "cooked, promptly chilled and refrigerated"),
                                ("16 cups", "cooked")], "purchase", "20 cups cooked ÷ 3"),
    ("white rice", "7⅙ cups", [("1/2 cup",), ("20 cups", "cooked")], "conversion", "Confirm"),
    ("unsalted butter", "≈ 627 g", [("2 cups", "softened"), ("175 g",)], "exact", "226 g/cup"),
    ("lime juice", "6 cups + 8 tbsp + 2 tsp", [("6 cups",), ("26 tsp",)], "exact", "314 tsp"),
    ("beef", "1 lb + 1 oz", [("17 oz",)], "exact", "17 oz"),
])
def test_preparation_arithmetic(name, saved, parts, kind, term):
    result = check(name, saved, *parts)
    assert result["kind"] == kind and term in result["reason"]


@pytest.mark.parametrize("saved,kind", [
    ("2 oz", "conversion"), ("2.5 oz", "conversion"), ("75 g", "purchase"),
    ("3 oz", "purchase"), ("85 g", "purchase"), ("¼ lb", "purchase"),
    ("5 oz", "conversion"), ("11 oz", "conversion"),
])
def test_ginger_shopping_range(saved, kind):
    result = check("fresh ginger", saved, ("10 tsp", "grated, fresh"), ("5 tbsp", "finely grated"),
                   ("1 tbsp", "thinly sliced, fresh"))
    assert result["kind"] == kind
    assert result["confidence"] == ("medium" if kind == "purchase" else "low")
    totals = result["subtotals"]
    assert totals["grated"] == dict(tbsp="8 1/3", prepared_g="50")
    assert totals["sliced"] == dict(tbsp="1", prepared_g="14.25")
    assert totals["root_oz"] == ["2.58", "2.95"] and totals["shopping_limit_oz"] == 4


def test_ginger_losses_are_preparation_specific():
    sliced = check("ginger", "2 oz", ("¼ cup", "sliced"))
    assert sliced["subtotals"]["root_oz"] == ["2.16", "2.16"]
    assert "grated" not in sliced["subtotals"] and "grater" not in sliced["reason"]
    grated = check("Ginger", "1 oz", ("3 tbsp", "fresh, grated"))
    assert grated["kind"] == "purchase" and grated["subtotals"]["root_oz"] == ["0.74", "0.87"]
    assert check("ginger", "3 oz", ("3 oz", "fresh"))["kind"] == "exact"
    assert check("Ginger", "3 oz", ("1 cup", "minced"))["kind"] == "conversion"
    assert check("ginger", "3 oz", ("1 tbsp", "grated"), ("2 tsp", "ground"))["kind"] == "conversion"
    assert check("ginger", "3 fl oz", ("6 tbsp", "grated"))["kind"] == "exact"


def test_ginger_audit_preserves_manual_choice_and_raw_answer(cart, monkeypatch):
    rows, body = cart
    item, row = next(iter(rows.items()))
    row.update(name="Ginger", primary=dict(status="manual", display="3 oz"), sources=[
        dict(quantity="10 tsp", preparation="grated, fresh", label="Private title"),
        dict(quantity="5 tbsp", preparation="grated"), dict(quantity="1 tbsp", preparation="thinly sliced")])
    body.update(groups={item: [item]}, versions={item: row["quantity_version"]})
    before = deepcopy(rows)

    def answer(batch, *, meter, **kwargs):
        meter.start(batch, "mock")
        data, = batch
        assert data["subtotals"]["root_oz"] == ["2.58", "2.95"]
        assert "Private title" not in str(data) and "multiplicity" not in data
        return [dict(id=data["id"], verdict="difference", reason="Incorrectly counted 16 tbsp.")]

    monkeypatch.setattr(ai, "_request", answer)
    for action in ("quick_review", "deep_suggest"):
        result = est.handle("guest", dict(body, action=action))
        checked = result["checks"][item]
        assert checked["kind"] == "purchase" and checked["confidence"] == "medium"
        assert checked["target"] == "3 oz" and "8⅓ tbsp grated" in checked["reason"]
        assert not result["proposals"] and rows == before
    assert checked["model"]["kind"] == "difference"


def test_incompatible_measures_have_no_automatic_equivalence():
    assert check("sweetened condensed milk", "2 cans", ("1 can", "14 fl oz"), ("3/4 cup",)) is None
    assert check("evaporated milk", "8 cups", ("1 can", "12 oz"), ("6.5 cups",)) is None
    assert check("ground ginger", "3 oz", ("9 tbsp", "grated")) is None
    assert check("ají amarillo paste", "12", ("11 each",), ("1 tbsp", "minced")) is None
    assert check("cilantro", "7 bunches", ("6.5 cups", "leaves")) is None


def test_ai_arithmetic_conflicts_do_not_hide_real_discrepancies(cart, monkeypatch):
    rows, body = cart
    forgotten = list(rows)[-1]
    for group in (body["groups"], body["versions"]):
        del group[forgotten]
    def respond(batch, *, meter, **kw):
        meter.start(batch, "mock")
        return [dict(id="v0", verdict="difference", reason="Mistaken arithmetic."),
                dict(id="v1", verdict="match", reason="Mistaken agreement.")]
    monkeypatch.setattr(ai, "_request", respond)
    reply = est.handle("guest", body)
    correct, wrong = reply["checks"].values()
    assert correct["kind"] == "calculated" and correct["model"]["kind"] == "difference"
    assert wrong["kind"] == "difference" and wrong["model"]["kind"] == "verified"
    assert "3 cups" in wrong["reason"] and not reply["proposals"]


def test_only_safe_forms_and_shared_requirements(monkeypatch):
    def row(name, amount, form=""):
        return dict(name=name, primary=dict(display=amount, status="exact"), sources=[
            dict(quantity=amount, url="https://example.org/hidden", preparation=form, label="Private title")])
    rows = [row("cilantro", "6.5 cups", "chopped"), row("Cilantro leaves", "3 cups"),
            row("rice", "1 cup", "dry"), row("cooked rice", "6 cups"), row("white rice", "2 cups", "dry")]
    before = deepcopy(rows)
    audit.math_checks.annotate(rows, [], {}, False)
    assert rows[0]["_shared"] == rows[1]["_shared"]
    assert "6½ cups chopped plus 3 cups leaves" in rows[1]["_shared"]
    assert "3 cups dry in total" in rows[2]["_shared"] == rows[3]["_shared"]
    assert "_shared" not in rows[4]
    assert [r["sources"] for r in before] == [r["sources"] for r in rows]
    audit.math_checks.annotate(before, [], {"cilantro": {"brand": "private"}}, False)
    assert "_shared" not in before[1]
    item = row("white rice", "4 cups", "cooked, promptly chilled and refrigerated")
    item["sources"].append(dict(quantity="1 cup", preparation="sliced https://private.invalid"))
    payload = audit._payload(0, item, None)
    assert payload["parts"] == ["4 cups · cooked, promptly chilled and refrigerated", "1 cup"]
    assert "private" not in str(payload).lower() and "https" not in str(payload)


def test_standalone_is_a_choice_even_when_provider_claims_difference():
    row = dict(name="Bouillon cubes", sources=[dict(quantity="", addition=dict(standalone=True))])
    local = audit.math_checks.calculate(row, dict(display="1 package"))
    answer = dict(kind="difference", reason="Guess.")
    assert audit.math_checks.reconcile(answer, local)["kind"] == "standalone"
    row["sources"].append(dict(quantity="", url="https://example.org/stock"))
    assert audit.math_checks.calculate(row, dict(display="1 package")) is None
