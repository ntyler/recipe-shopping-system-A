"""Personal library projection, citation integrity and opt-in reviews."""
import os
from pathlib import Path
from uuid import uuid4

import pytest

from PushShoppingList.services import condition_choices as choices
from test_food_profiles import client, draft, rules_app, save
from test_ingredient_image_lightbox import run_browser
from test_store_permissions import sign_in

API = "/api/master-data/health-conditions"
AI = "/api/food_rules/condition-suggestions"


@pytest.fixture
def recommendations(monkeypatch):
    def rec(name, kind, terms=None):
        return dict(food_id=uuid4().hex, name=name, type=kind, terms=terms or [name], explanation="Reviewed explanation.",
                    qualification="Example qualifier.", url="https://medlineplus.gov/example.html")

    current = {"hc001": [rec("Iodine", "Review")], "hc002": [rec("Iodine", "Limit")],
               "hc003": [rec("Iodine", "Avoid")], "hc005": [rec("Gluten", "Avoid"), rec("Oats", "Review")],
               "hc009": [rec("Sodium", "Limit"), rec("Citric acid", "Avoid")]}
    for cid in ("hc002", "hc003"):
        current[cid][0]["food_id"] = current["hc001"][0]["food_id"]
    monkeypatch.setattr(choices.foods, "recommendations", lambda *args, **kwargs: current)
    return current


def test_reject_stale_version_and_forged_evidence_but_keep_saved_context(client, recommendations):
    rows = client.get(API).json["records"]
    assert not any("review_counts" in row for row in rows)
    row = next(row for row in rows if row["id"] == "hc009")
    source = row["restrictions"][1]
    body = draft(client)
    rid = body["dietary"]["rows"]["avoid"][0]["id"]
    link = dict(rule_id=rid, source="guidance", confirmed=True, library=dict(source, url="https://example.com/"))
    c = dict(id=uuid4().hex, master_id=row["id"], library_version=row["library_version"],
             name="Private name", kind=row["kind"], archived=False, links=[link])
    body["dietary"]["conditions"] = [c]
    body["approvals"] = dict(conditions=[c["id"]])
    assert save(client, body).status_code == 400
    link["library"] = dict(source, food_id=uuid4().hex)
    assert save(client, body).status_code == 400
    link["library"] = source
    recommendations["hc009"][0]["explanation"] = "Updated explanation."
    assert save(client, body).status_code == 400
    assert not draft(client)["dietary"].get("conditions")
    c["library_version"] = choices.library.revision(recommendations["hc009"])
    assert save(client, body).status_code == 200
    recommendations.clear()
    body = draft(client)
    saved = body["dietary"]["conditions"][0]
    assert saved["links"][0]["library"] == source
    assert save(client, body).status_code == 200
    assert b"Private name" not in client.get("/api/food_rules").data
    sign_in(client, "user-b")
    assert not draft(client)["dietary"].get("conditions")


def test_preview_bound_to_user_and_sources(client, monkeypatch, recommendations):
    passage = "Avoid wheat products such as semolina."
    monkeypatch.setattr(choices, "_topics", lambda *a: (
        {"hc005": {"passages": {"P1": passage}}},
        {("hc005", "P1"): dict(text=passage, passage="P009", url="https://medlineplus.gov/example.html")}))
    monkeypatch.setattr(choices.ai, "estimate", lambda *a: .01)
    calls = []

    def mock(data, schema, model, actor, reserve, **kwargs):
        reserve(data)
        calls.append(data)
        assert "nickname" not in str(data)
        item = dict(topic="hc005", passage="P1", food="wheat", terms=["semolina", "invented"])
        return dict(findings=[item, item, dict(item, topic="hc001"), dict(item, food="milk"),
                              dict(item, passage="P2")])

    monkeypatch.setattr(choices.ai, "_request", mock)
    before = draft(client)
    body = dict(action="preview", ids=["hc005"], nickname="private nickname")
    quote = client.post(AI, json=body)
    assert quote.status_code == 200 and quote.cache_control.no_store and quote.json["price"] == .01
    body.update(action="review", token=quote.json["token"])
    assert client.post(AI, json=body).status_code == 400
    body["confirmed"] = True
    assert client.post(AI, json=dict(body, ids=["hc002"])).status_code == 400
    sign_in(client, "user-b")
    assert client.post(AI, json=body).status_code == 400
    assert not calls
    sign_in(client, "user-a")
    result, = client.post(AI, json=body).json["findings"]
    assert result["terms"] == ["semolina"] and result["passage"] == "P009"
    assert len(calls) == 1 and draft(client) == before


def test_multi_condition_browser(rules_app, client, recommendations):
    script = Path(__file__).with_name("browser") / "condition_choices.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
    saved = draft(client)
    personal = {c["master_id"]: c for c in saved["dietary"]["conditions"]}
    a, b = [personal[key]["links"][0] for key in ("hc001", "hc002")]
    assert a["rule_id"] == b["rule_id"]
    assert a["library"]["food_id"] == b["library"]["food_id"] == recommendations["hc001"][0]["food_id"]
    assert a["library"]["type"] == "Review" and b["library"]["type"] == "Limit"
    assert len(saved["food_rules"]["review"]) == 2
    assert len(saved["food_rules"]["avoid"]) == 3
    assert len(personal["hc009"]["links"]) == 2
