"""Test both matching passes without using provider calls or live accounts."""
import os
from pathlib import Path
from uuid import uuid4

import pytest

from PushShoppingList.services import condition_auto_links as links
from test_condition_choices import recommendations
from test_food_profiles import client, draft, rules_app, save
from test_ingredient_image_lightbox import run_browser
from test_store_permissions import sign_in

API = "/api/food_rules/condition-links"


def rule(term, key="avoid", *others):
    return dict(id=uuid4().hex, label="Private rule", terms=[term, *others], key=key)


def first_rule(body):
    return dict(body["food_rules"]["avoid"][0], id=body["dietary"]["rows"]["avoid"][0]["id"], key="avoid")


def test_lookup_is_account_scoped_read_only_and_conservative(client, recommendations):
    before = draft(client)
    values = [rule("citric acid"), rule("Oat", "review"), rule("iodine", "review"),
              rule("GLUTEN-FREE"), rule("gluten", "require"), rule("organic", "prefer"),
              rule("low sodium"), rule("wheat milk"), rule("gluten", "avoid", "milk"),
              rule("gluten", "avoid", "sodium"), rule("avoid food"), rule("cough syrups")]
    response = client.post(API, json=dict(action="scan", rules=values))
    assert response.status_code == 200 and response.cache_control.no_store
    results = response.json["results"]
    assert results[0]["matches"][0]["cid"] == "hc009"
    assert results[1]["matches"][0]["library"]["name"] == "Oats"
    assert len(results[2]["matches"]) == 3
    assert sum(m["conflict"] for m in results[2]["matches"]) == 1
    assert results[3]["block"] == "qualified" and results[6]["block"] == "qualified"
    assert results[4]["matches"][0]["conflict"] and "ticket" not in results[4]["matches"][0]
    assert results[5]["block"] == "preference"
    assert not results[7]["matches"] and not results[8]["matches"][0]["complete"]
    assert len(results[9]["matches"]) == 2
    assert not results[10]["matches"] and results[11]["block"] == "unsuitable"
    assert draft(client) == before
    for bad in ([], values*2, [rule("a", "other")], [dict(values[0], terms=1)]):
        assert client.post(API, json=dict(action="scan", rules=bad)).status_code == 400


def test_auto_link_requires_consent_signed_match_and_fresh_rule(client, recommendations):
    body = draft(client)
    r = first_rule(body)
    candidate, = client.post(API, json=dict(action="scan", rules=[r])).json["results"][0]["matches"]
    item = dict(rule_id=r["id"], confirmed=True, source="library", library=candidate["library"],
                match=candidate["evidence"], ticket=candidate["ticket"])
    row = next(row for row in links.choices.records() if row["id"] == candidate["cid"])
    private = dict(id=uuid4().hex, name=row["name"], master_id=row["id"], kind=row["kind"], links=[item], archived=False)
    body["dietary"]["conditions"] = [private]
    assert save(client, body).status_code == 400
    body["approvals"] = dict(conditions=[private["id"]])
    body["food_rules"]["avoid"][0]["terms"] = ["milk"]
    assert save(client, body).status_code == 400
    body["food_rules"]["avoid"][0]["terms"] = r["terms"]
    item["match"]["term"] = "forged"
    assert save(client, body).status_code == 400
    item["match"]["term"] = "citric acid"
    original = recommendations["hc009"].pop()
    assert save(client, body).status_code == 400
    recommendations["hc009"].append(original)
    assert save(client, body).status_code == 200
    stored = draft(client)
    saved = stored["dietary"]["conditions"][0]["links"][0]
    assert saved["reviewed_at"] and "ticket" not in saved and saved["match"] == item["match"]
    recommendations.clear()
    assert save(client, stored).status_code == 200
    assert "match" not in client.get("/api/food_rules").get_data(as_text=True)
    sign_in(client, "user-b")
    assert not draft(client)["dietary"].get("conditions")


@pytest.fixture
def provider(monkeypatch):
    calls = []

    # Isolated vocabulary so a synthetic alias can exercise the provider path.
    monkeypatch.setitem(links.allergen_mapping.KEYS, "sample", "fixture")
    monkeypatch.setitem(links.allergen_mapping.KEYS, "nitrate", "fixture")
    monkeypatch.setitem(links.allergen_mapping.KEYS, "gluten", "fixture")

    def mock(data, schema, model, actor, reserve, **kwargs):
        reserve(data)
        calls.append(data)
        assert "Private" not in str(data) and "user-a" not in str(data)
        assert set(data) == {"terms", "options"}
        value = dict(term=next(iter(data["terms"])), option=next(iter(data["options"])))
        return dict(matches=[value, value, dict(term="bogus", option="invented"), None])
    monkeypatch.setattr(links.ai, "_request", mock)
    monkeypatch.setattr(links.ai, "estimate", lambda *args: .001)
    monkeypatch.setattr(links.choices, "_topics", lambda *a, **kw: ({}, {}))
    return calls


def test_ai_private_preview_consent_binding_and_replay(client, recommendations, provider):
    empty = client.post(API, json=dict(action="preview", rules=[rule("red dye")])).json
    assert not empty["options"] and not provider
    values = [rule("sample"), rule("gluten-free"), rule("organic"), rule("gluten")]
    quote = client.post(API, json=dict(action="preview", rules=values)).json
    assert quote["price"] == .001 and quote["terms"] == [dict(term="sample", rule_type="avoid")]
    data = dict(action="review", rules=values, token=quote["token"])
    assert client.post(API, json=data).status_code == 400
    data["confirmed"] = True
    assert client.post(API, json=dict(data, rules=[rule("different")])).status_code == 400
    sign_in(client, "user-b")
    assert client.post(API, json=data).status_code == 400
    sign_in(client, "user-a")
    assert not provider
    response = client.post(API, json=data)
    assert response.status_code == 200
    result, = response.json["results"][0]["matches"]
    assert result["ticket"] and result["evidence"]["method"] == "ai"
    assert result["library"]["name"] == "Gluten"
    assert client.post(API, json=data).status_code == 400
    assert len(provider) == 1


def test_passage_search_requires_direct_food_guidance(client, recommendations, monkeypatch):
    def excerpt(text):
        return dict(passage="P5", url="https://medlineplus.gov/example.html", text=text)
    refs = {("hc005", "P1"): excerpt("For celiac disease, avoid semolina."),
            ("hc005", "P2"): excerpt("There is no need to avoid apples."),
            ("hc005", "P3"): excerpt("Some foods contain sugar."),
            ("hc005", "P4"): excerpt("Avoid carrots.")}
    monkeypatch.setattr(links.choices, "_topics", lambda *args, **kw: ({}, refs))
    items = client.post(API, json=dict(action="evidence", rules=[
        rule("semolina"), rule("apples"), rule("sugar"), rule("carrots")]))
    one, two, three, four = items.json["results"]
    assert one["matches"][0]["evidence"]["citations"] == [refs["hc005", "P1"]]
    assert not two["matches"] and not three["matches"] and not four["matches"]


def test_multiple_terms_per_condition_are_grouped_and_ai_cannot_cross_pairs(client, recommendations, monkeypatch):
    item = rule("iodine", "review", "oats")
    recommendations["hc001"].append(recommendations["hc005"][1])
    data = dict(rules=[item], action="scan")
    result, = client.post(API, json=data).json["results"]
    assert len(result["matches"]) == 4
    first = next(m for m in result["matches"] if m["cid"] == "hc001")
    assert first["evidence"]["related"][0]["term"] == "oats"
    assert not first["complete"]
    quote = client.post(API, json=dict(data, action="preview")).json
    assert len(quote["terms"]) == 2 and quote["options"] == 4

    def cross_term(data, *args, **kwargs):
        key, option = next(iter(data["options"].items()))
        # Valid IDs taken from two different options are not valid together.
        token = next(k for k in data["terms"] if k not in option["allowed"])
        return dict(matches=[dict(term=token, option=key)])

    monkeypatch.setattr(links.ai, "_request", cross_term)
    result = client.post(API, json=dict(data, action="review", token=quote["token"], confirmed=True))
    assert result.json["results"][0]["matches"] == []


def test_suggestion_preference_consent_recheck_and_private_storage(client, recommendations):
    doc = draft(client)
    r = first_rule(doc)
    lookup = dict(action="scan", rules=[r])
    version = client.post(API, json=lookup).json["results"][0]["version"]
    doc["dietary"]["link_decisions"] = {r["id"]: dict(version=version, action="preference")}
    assert save(client, doc).status_code == 400
    doc["approvals"] = dict(link_decisions=True)
    assert save(client, doc).status_code == 200
    assert draft(client)["dietary"]["link_decisions"] == doc["dietary"]["link_decisions"]
    recommendations["hc009"][1]["explanation"] = "Revised"
    assert client.post(API, json=lookup).json["results"][0]["version"] != version
    sign_in(client, "user-b")
    assert "link_decisions" not in draft(client)["dietary"]


def test_auto_link_browser(client, rules_app, recommendations, provider):
    before = draft(client)
    script = Path(__file__).with_name("browser") / "condition_links.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == [] and len(provider) == 1
    saved = draft(client)
    assert before["food_rules"] == saved["food_rules"]
    for key in ("profiles", "rows"):
        assert before["dietary"][key] == saved["dietary"][key]
    assert len(saved["dietary"]["conditions"]) == 1 and len(saved["dietary"]["link_decisions"]) == 1
