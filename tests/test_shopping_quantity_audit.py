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
