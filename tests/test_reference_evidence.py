"""Exercise broad sources, direct naming, and failure recovery without network access."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_health_reference_reviews import finding as response_field, admin, ai, library, POST, reviews, rules_app, run_browser, source


ARTICLE = b"""<main><h1>Food Allergies</h1>
<p>The major food allergens include milk, eggs, fish and peanuts.</p>
<p>An immune reaction to egg proteins.</p>
<p>Content current as of March 2024.</p></main>"""


def finding(kind, *ids, status="supported", value="Egg Allergy"):
    return response_field([value], list(ids), status, kind)


@pytest.fixture
def broad(admin, monkeypatch):
    state = dict(calls=[], html=ARTICLE, output=dict(
        relevance=finding("explicit_relationship", "P002"),
        name=finding("contextual_support", "P002", status="indirect"),
        description=finding("exact_match", "P002", "P003", value="immune reaction to egg proteins"),
        category=finding("classification_relationship", "P002", value="Food allergens"), suggestions=[]))
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, state["html"]))

    def provider(client, payload, **kwargs):
        contract = payload["response_format"]["json_schema"]
        assert contract["strict"] and not contract["schema"]["additionalProperties"]
        request = json.loads(payload["messages"][1]["content"])
        assert set(request["condition"]) == set(ai.PUBLIC)
        assert "Egg Allergy" in payload["messages"][0]["content"]
        keys = contract["schema"]["required"]
        for key in set(keys).intersection(ai.CHECKS):
            check = contract["schema"]["properties"][key]
            assert set(check["required"]) == {"status", "evidence_type", "passage_ids", "explanation",
                                              "supported_claims", "unsupported_claims", "conflicting_claims"}
            assert not check["additionalProperties"]
        state["calls"].append(keys)
        output = {k: state["output"][k] for k in keys}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(output)))])

    monkeypatch.setattr(ai, "throttled_chat_completion", provider)
    row = library.records()["hc022"]
    return dict(record=row, url=row["references"][0], revision=library.revision(library.records())), state


def test_broad_reference_and_recheck(admin, broad):
    payload, state = broad
    report = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert report["version"] == "8" and report["overall"] == "partial"
    assert report["attempts"] == 1 and not report["problems"] and not report["diagnostics"]
    assert report["summary"]["technical"] == 0
    assert report["summary"]["metadata_available"] == 2
    assert report["summary"]["core"]["supported"] == 3
    assert report["summary"]["core"]["indirect"] == 1
    assert "explicitly names" in report["summary"]["action"]
    assert [s["value"] for s in report["suggestions"]] == ["Food Allergies", "FDA"]
    assert report["metadata"]["source_date"]["state"] == "missing"
    assert all(c["explanation"] for c in report["checks"].values())
    assert report["checks"]["name"]["requires_human_review"]
    assert report["checks"]["relevance"]["evidence_type"] == "explicit_relationship"
    assert report["checks"]["name"]["status"] == "indirect"
    assert set(report["citations"]) == {"P002", "P003"}
    assert all(s["status"] == "not_applicable" for s in report["supplementary"])
    repeat = admin.post(POST, json=dict(payload, action="review", retry_content=True)).json["result"]
    assert repeat["reused"] and len(state["calls"]) == 1
    state["html"] = ARTICLE.replace(b"Food Allergies", b"Egg Allergy")
    state["output"]["name"] = finding("exact_match", "P001")
    fresh = admin.post(POST, json=dict(payload, action="review", fresh=True)).json["result"]
    assert fresh["content_status"] == "supported" and len(state["calls"]) == 2
    assert library.revision(library.records()) == payload["revision"]


@pytest.mark.parametrize("text,outcome", [
    ("<p>Eggs are a major food allergen.</p>", "supported"),
    ("<p>People with an allergy to eggs.</p>", "supported"),
    ("<p>These are identified as major food allergens: milk, eggs, tree nuts, and wheat.</p>", "supported"),
    ("<h2>Major food allergens</h2><ul><li>Milk</li><li>Eggs</li></ul>", "supported"),
    ("<p>Major food allergens include:</p><ul><li>Milk</li><li>Eggs</li></ul>", "supported"),
    ("<p>Allergens include eggplant, soy and wheat.</p>", "unknown"),
    ("<p>Food allergies are common. Some recipes use eggs.</p>", "unknown"),
    ("<p>Eggs are not a food allergen.</p>", "unknown"),
    ("<p>Food allergens include milk and fish. Cook eggs well.</p>", "unknown"),
    ("<p>This document does not discuss Egg Allergy.</p>", "unknown"),
    ("<p>Food allergens include milk but exclude eggs.</p>", "unknown"),
    ("<p>Egg intolerance and milk allergy.</p>", "unknown"),
])
def test_name_and_relevance_are_distinct_even_if_model_overclaims(broad, text, outcome):
    payload, _ = broad
    page = source.extract(payload["url"], ("<main>" + text + "</main>").encode())
    item = finding("exact_match", *page["passages"])
    report = ai.validate(dict(relevance=item, name=item), payload["record"], page, ["relevance", "name"])
    assert not report["problems"]
    assert report["checks"]["relevance"]["status"] == outcome
    assert report["checks"]["name"]["status"] == ("indirect" if outcome == "supported" else "unknown")


def test_known_name_and_abbreviation_match_whole_terms(broad):
    payload, _ = broad
    row = dict(payload["record"], aliases=["Alternate Name"], abbreviations=["ON"])
    page = source.extract(payload["url"], b"<p>Alternate-name</p><p>ON</p><p>on the table</p><p>Alternate namesake</p>")
    for pid, expected in zip(page["passages"], ("supported", "supported", "unknown", "unknown")):
        check = ai.validate({"name": finding("known_alias", pid)}, row, page, ["name"])["checks"]["name"]
        assert check["status"] == expected


def test_list_relationship_needs_the_cited_introduction(broad):
    payload, _ = broad
    html = b"<p>Food allergens include:</p><ul><li>Milk</li><li>Eggs</li></ul>"
    for body, expected in [(html, "supported"), (html.replace(b"<ul>", b"<p>Ingredients:</p><ul>"), "unknown")]:
        page = source.extract(payload["url"], body)
        last = list(page["passages"])[-1]
        for ids, outcome in [(["P001", last], expected), ([last], "unknown")]:
            data = {"relevance": finding("explicit_relationship", *ids)}
            check = ai.validate(data, payload["record"], page, ["relevance"])["checks"]["relevance"]
            assert check["status"] == outcome


def test_valid_citation_does_not_certify_invented_edits(admin, broad):
    payload, state = broad
    state["output"]["suggestions"] = [
        dict(field="description", value="A completely different claim.", passage_ids=["P003"], relation="update"),
        dict(field="category", value="Unrelated", passage_ids=["P002"], relation="new"),
        dict(field="abbreviations", value="fish", passage_ids=["P002"], relation="new"),
    ]
    result = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert len(result["excluded"]) == 3 and not result["problems"]
    assert [s["field"] for s in result["suggestions"]] == ["title", "publisher"]
    assert len(state["calls"]) == 1


def test_indirect_evidence_keeps_its_lower_strength(admin, broad):
    payload, state = broad
    state["output"]["relevance"] = finding("contextual_support", "P002", status="indirect")
    state["output"]["suggestions"] = [dict(field="dietary", value="", passage_ids=["P002"], relation="new")]
    result = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert result["checks"]["relevance"]["status"] == "indirect"
    assert [s["field"] for s in result["suggestions"]] == ["title", "publisher"]
    assert not result["problems"] and result["attempts"] == 1


def test_unsupported_claims_and_optional_names(admin, broad):
    payload, state = broad
    state["output"].update(description=finding("exact_match", "P002", value="immune reaction to egg proteins"),
                           category=finding("contradiction", "P002", status="conflict", value="Food allergens"),
                           suggestions=[dict(field="aliases", value="Eggs", passage_ids=["P002"], relation="new")])
    result = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert result["checks"]["description"]["status"] != "supported"
    assert result["checks"]["category"]["status"] == "unknown"
    assert result["excluded"] and result["summary"]["technical"] == 0
    assert not any(s["field"] == "aliases" for s in result["suggestions"])
    assert len(state["calls"]) == 1


def test_invalid_basis_retries_only_the_malformed_check(admin, broad):
    payload, state = broad
    state["output"]["name"]["evidence_type"] = "<script>untrusted</script>"
    result = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert state["calls"][1:] == [["name"]]
    assert "untrusted" not in json.dumps(result)
    assert result["summary"]["technical"] == 1 and result["summary"]["core"]["supported"] == 3
    state["output"]["name"]["evidence_type"] = "contextual_support"
    result = admin.post(POST, json=dict(payload, action="review", retry_content=True)).json["result"]
    assert state["calls"][2:] == [["name"]]
    assert result["summary"]["technical"] == 0 and result["checks"]["name"]["status"] == "indirect"


def test_browser_broad_source(admin, broad, rules_app):
    payload, state = broad
    script = Path(__file__).with_name("browser") / "reference_evidence.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == [] and len(state["calls"]) == 1
    assert library.revision(library.records()) == payload["revision"]
