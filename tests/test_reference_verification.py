"""Offline verification regressions. All pages, model completions and storage are isolated."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from PushShoppingList.services import health_reference_policy as policy
from test_health_reference_reviews import POST, admin, ai, finding, library, reviews, rules_app, run_browser, source
from test_reference_semantics import kidney


URL = "https://www.niddk.nih.gov/health-information/digestive-diseases/crohns-disease"
DETAIL = URL + "/definition-facts"
OVERVIEW = """<main><h1>Crohn’s Disease</h1>
<p>Crohn’s disease causes inflammation in the digestive tract. See the definition for more information.</p>
<a href="/health-information/digestive-diseases/crohns-disease/definition-facts">Definition &amp; Facts</a>
<a href="https://unapproved.example/definition">Facts</a><a href="http://127.0.0.1/">Symptoms</a></main>"""
DEFINITION = """<main><h1>Definition and Facts for Crohn’s Disease</h1>
<p>Crohn’s disease causes inflammation in your digestive tract. However, the disease may affect any
part of your digestive tract, from your mouth to your anus.</p>
<p>Crohn’s disease is an inflammatory bowel disease.</p></main>"""


@pytest.fixture
def crohn(admin, monkeypatch):
    row = library.records()["hc012"]
    log = dict(urls=[], models=[])
    monkeypatch.delenv("HEALTH_REFERENCE_DISCOVERY_INDEXES", raising=False)
    monkeypatch.delenv("HEALTH_REFERENCE_DISCOVERY_URLS", raising=False)

    def article(url, deadline):
        log["urls"].append(url)
        return url, {URL: OVERVIEW, DETAIL: DEFINITION}[url].encode()

    def provider(client, payload, **kwargs):
        log["models"].append(payload["model"])
        request = json.loads(payload["messages"][1]["content"])
        fields = request["claim_targets"]
        ids = ["P002", "P003"] if len(request["passages"]) == 3 else ["P002"]
        result = {k: finding(fields[k], ["P001"] if k in ("name", "relevance") else ids) for k in ai.CHECKS}
        if log.get("miscite"):
            if "independent_review" in request:
                assert request["independent_review"] == ["description"]
                assert "retry_feedback" not in request
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                    content=json.dumps({"description": result["description"]})))])
            result["description"] = finding(fields["description"], ["P002"])
        result["suggestions"] = []
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])

    def post(action="combined", code=200, **kwargs):
        payload = dict(action=action, record=row, revision=library.revision(library.records()), url=URL)
        resp = admin.post(POST, json={**payload, **kwargs})
        assert resp.status_code == code, resp.text[:200]
        return resp.json

    monkeypatch.setattr(source, "_request", article)
    monkeypatch.setattr(ai, "throttled_chat_completion", provider)
    return row, log, post


@pytest.mark.parametrize("wording", ["can affect different parts", "may affect any part", "can affect any part"])
def test_linked_definition_requires_approval(crohn, wording):
    row, log, post = crohn
    row["description"] = row["description"].replace("can affect different parts", wording)
    original = library.revision(library.records())
    result = post("review")["result"]
    assert result["checks"]["description"]["provider_status"] == "supported"
    assert result["related_links"] == [DETAIL] and result["attempts"] == 1
    assert result["claim_schema"] == 3
    assert all(c["missing_detail"] for c in result["checks"]["description"]["claims"])
    info = post()
    assert info["assessment"]["overall"] == "partial" and info["configured"]
    assert not info["automatic"] and log["urls"] == [URL]
    assert post("discover", token=info["previews"]["discover"]["token"])["attempts"] == 1
    assert log["urls"] == [URL, DETAIL]
    proposal, = post()["proposals"]
    assert len(proposal["resolves"]) == 2 and post()["assessment"]["overall"] == "partial"
    post("add_candidate", id=proposal["id"])
    row["references"].append(DETAIL)
    assessment = post()["assessment"]
    assert assessment["overall"] == "verified" and assessment["supported"] == 4
    assert len(log["models"]) == 2 and library.revision(library.records()) == original
    row["references"].pop()
    assert post()["assessment"]["overall"] == "partial"


@pytest.mark.parametrize("text", [
    "This condition can affect different parts of the digestive tract.",
    "Another disease may affect any part of your digestive tract.",
    "This condition may affect any part of the digestive tract in children.",
    "Treatment for this condition may affect any part of the digestive tract.",
    "This condition may affect any part of the digestive tract only after surgery.",
    "This condition does not affect any part of the digestive tract.",
    "This condition may affect any part of the liver, rather than the digestive tract.",
    "This condition may affect any part of the liver, including any part of the digestive tract.",
])
def test_range_is_directional_and_scoped(text):
    row = dict(name="Example disease", description="Can affect any part of the digestive tract.",
               aliases=[], abbreviations=[])
    page = source.extract(URL, f"<main><h1>Example disease</h1><p>{text}</p></main>".encode())
    result = ai.evidence.assess("description", "supported", row, page["passages"], page)
    assert result["status"] != "supported"


def test_incorrect_citations_get_one_independent_check(crohn):
    row, log, post = crohn
    row["references"].append(DETAIL)
    log["miscite"] = True
    result = post("review", url=DETAIL)["result"]
    assert result["attempts"] == 2
    assert result["checks"]["description"]["status"] == "supported"
    checks = [x for x in result["assessments"] if x["field"] == "description"]
    assert checks[0]["classification"] == "citation_mismatch"
    assert checks[1]["independent"] and checks[1]["passage_ids"] == ["P002", "P003"]


@pytest.mark.parametrize("actor,expected", [
    ("Example disease", "supported"),
    ("A concurrent infection in people with Example disease", "indirect"),
])
def test_effect_needs_the_right_subject(actor, expected):
    row = dict(name="Example disease", description="Affects the thyroid gland.", aliases=[], abbreviations=[])
    text = f"<main><h1>Example disease</h1><p>{actor} causes inflammation in the thyroid gland.</p></main>"
    page = source.extract(URL, text.encode())
    result = ai.evidence.assess("description", "supported", row, page["passages"], page)
    assert result["status"] == expected


def test_limits_and_model_routing(kidney, admin, monkeypatch):
    row, state = kidney
    state["secondary"] = "secondary-model"
    url = row["references"][0]
    monkeypatch.setattr(policy, "choices", lambda primary: ["secondary-model"])
    def settings(**data):
        return admin.post(POST, json=dict(action="review_settings", **data))
    default = settings().json
    assert default["settings"] == policy.DEFAULTS
    values = dict(default["settings"], secondary="secondary-model", escalate=True, automatic=True)
    for change in [dict(secondary="invalid"), dict(attempts=1), dict(attempts=True), dict(searches=4)]:
        assert settings(settings=dict(values, **change), revision=default["revision"]).status_code == 400
    saved = settings(settings=values, revision=default["revision"]).json
    assert settings(settings=values, revision=default["revision"]).status_code == 409
    reservations = []
    report = reviews.run(row, url, "user-a", reserve=lambda *args: reservations.append(args))
    assert [r[1] for r in reservations] == ["mock-model", "secondary-model"]
    assert report["checks"]["category"]["status"] == "supported"
    assert [d["model"] for d in report["assessments"] if d["field"] == "category"] == [
        "mock-model", "secondary-model"]
    assert report["checks"]["description"]["status"] == "indirect"
    assert settings(settings=dict(values, attempts=1, escalate=False), revision=saved["revision"]).status_code == 200
    one = reviews.run(row, url, "user-a", mode="fresh")
    assert one["attempts"] == 1 and one["checks"]["category"]["status"] == "indirect"
    assert one["opinion_fields"] == ["category"]
    state["secondary"] = "mock-model"
    body = dict(action="opinion", record=row, revision=library.revision(library.records()),
                url=url, model="mock-model", id=one["id"])
    second = admin.post(POST, json=body).json["result"]
    assert second["checks"]["category"]["status"] == "supported"
    assert second["attempts"] == 1 and not second["opinion_fields"]
    assert second["previous_review"] == one["id"]
    assert admin.post(POST, json=body).status_code == 409


def test_failed_secondary_preserves_first_result(kidney, admin, monkeypatch):
    row, state = kidney
    monkeypatch.setattr(policy, "choices", lambda primary: ["stronger"])
    revision = admin.post(POST, json=dict(action="review_settings")).json["revision"]
    values = dict(policy.DEFAULTS, secondary="stronger", escalate=True)
    admin.post(POST, json=dict(action="review_settings", revision=revision, settings=values))
    state.update(second="error", secondary="stronger")
    report = reviews.run(row, row["references"][0], "user-a")
    assert report["attempts"] == 2 and report["diagnostics"][-1]["model"] == "stronger"
    assert report["checks"]["name"]["status"] == "supported"
    assert report["checks"]["category"]["status"] == "indirect"


def test_browser_automatic_discovery(crohn, rules_app):
    row, log, post = crohn
    settings = post("review_settings")
    post("review_settings", settings=dict(settings["settings"], automatic=True), revision=settings["revision"])
    script = Path(__file__).with_name("browser") / "reference_discovery.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == [] and len(log["models"]) == 2
    assert library.records()[row["id"]]["references"] == [URL]
