"""Decisions and source-backed previews, using the isolated admin and fake provider."""
import json
import os
from pathlib import Path

import pytest

from test_health_reference_reviews import (admin, ai, API, example, finding, HTML, library, POST,
                                          reviews, rules_app, run_browser, source)

FIRST = "The article describes how a registered dietitian can help with meal planning."
SECOND = "The nutrition section also covers ingredient labels and dining away from home."


@pytest.fixture
def audit(admin, monkeypatch):
    fake = ai.throttled_chat_completion
    body = HTML.replace(b"</main>", f"<p>{FIRST}</p><p>{SECOND}</p></main>".encode())
    state = dict(body=body, calls=[], checks={}, suggestions=[
        dict(field="dietary", passage_ids=["P005"], value="", relation="complementary"),
        dict(field="aliases", passage_ids=["P001"], value="Uncited name", relation="new")])
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, state["body"]))

    def provider(client, payload, **kwargs):
        data = json.loads(payload["messages"][1]["content"])
        assert "private notes" not in json.dumps(data)
        state["calls"].append(data)
        result = fake(client, payload, **kwargs)
        message = result.choices[0].message
        output = json.loads(message.content)
        if "suggestions" in output:
            output["suggestions"] = state["suggestions"]
        output.update(state["checks"])
        message.content = json.dumps(output)
        return result

    monkeypatch.setattr(ai, "throttled_chat_completion", provider)
    payload = example()
    payload["record"]["reference_details"][payload["url"]].update(
        title="Celiac Disease", publisher="NIDDK", source_date="2020-10", dietary=FIRST)
    return payload, state


def review(client, payload, **kwargs):
    response = client.post(POST, json=dict(payload, action="review", **kwargs))
    assert response.status_code == 200, response.text
    return response.json["result"]


def decide(client, payload, report, action="keep", value=None):
    accepted = [] if action == "keep" else [0]
    return client.post(POST, json=dict(payload, action="decision", id=report["id"], accepted=accepted,
                                      choices={"0": dict(action=action, value=value)} if accepted else {}))


def test_equivalent_description_no_replacement(admin, audit):
    payload, state = audit
    state["suggestions"] = [dict(field="description", value="Equivalent wording for this overview.",
                                 relation="equivalent", passage_ids=["P002"])]
    result = review(admin, payload)
    assert not result["suggestions"] and result["overall"] == "verified"
    assert state["calls"][0]["current_passages"] == {"dietary": ["P004"]}


def test_merge_preview_and_decision_do_not_publish(admin, audit):
    payload, state = audit
    result = review(admin, payload)
    assert len(state["calls"]) == 1
    assert result["overall"] == "enhanced" and not result["problems"] and len(result["excluded"]) == 1
    item, = result["suggestions"]
    merged = FIRST + " " + SECOND
    assert item["recommendation"] == "enhancement"
    assert item["merge"] == dict(value=merged, passage_ids=["P004", "P005"])
    assert decide(admin, payload, result, "merge", "Unrelated claim").status_code == 400
    assert decide(admin, payload, result, "replace", "Changed claim").status_code == 400
    assert decide(admin, payload, result, "manual", "a"*401).status_code == 400
    decision = decide(admin, payload, result, "merge", merged).json["result"]["decision"]
    change, = decision["changes"]
    assert decision["stage"] == "draft" and change["previous"] == FIRST
    assert change["validation"] == "combined" and change["final"] == merged and change["proposed"] == SECOND
    assert change["passage_ids"] == ["P004", "P005"]
    assert library.revision(library.records()) == payload["revision"]
    payload["record"]["reference_details"][payload["url"]]["dietary"] = merged
    repeated = review(admin, payload)
    assert not repeated["suggestions"] and repeated["overall"] == "verified"
    assert state["calls"][-1]["current_passages"]["dietary"] == ["P004", "P005"]


@pytest.mark.parametrize("action", ["keep", "replace", "manual"])
def test_respect_decisions_allow_fresh_and_reassess_changes(admin, audit, action):
    payload, state = audit
    result = review(admin, payload)
    text = "Local draft only" if action == "manual" else SECOND
    decided = decide(admin, payload, result, action, text).json["result"]
    if action == "manual":
        assert decided["decision"]["changes"][0]["validation"] == "recheck"
    repeated = review(admin, payload)
    assert repeated["reused"] and repeated["id"] == result["id"] and len(state["calls"]) == 1
    new = review(admin, payload, fresh=True)
    assert len(state["calls"]) == 2 and new["suggestions"][0]["value"] == SECOND
    decided = decide(admin, payload, new).json["result"]
    state["body"] = state["body"].replace(b"ingredient labels", b"product labels")
    assert review(admin, payload)["changed"] and len(state["calls"]) == 3
    assert review(admin, payload)["suggestions"][0]["value"] != SECOND
    assert "Local draft only" not in str(state["calls"])


@pytest.mark.parametrize("version", ["5", "6"])
def test_old_decision_retained_without_reusing_its_checks(admin, audit, version):
    payload, state = audit
    result = review(admin, payload)
    assert decide(admin, payload, result).status_code == 200
    with reviews.database() as db:
        raw = db.execute("SELECT outcome FROM reviews WHERE id=?", (result["id"],)).fetchone()[0]
        previous = dict(json.loads(raw), version=version)
        previous["checks"]["description"] = {"status": "unknown", "passage_ids": []}
        db.execute("UPDATE reviews SET outcome=? WHERE id=?", (json.dumps(previous), result["id"]))
    current = review(admin, payload)
    assert len(state["calls"]) == 2 and current["version"] == "8"
    assert current["checks"]["description"]["status"] == "supported"
    assert current["handled"] == ["dietary"] and not current["suggestions"]
    assert review(admin, payload, fresh=True)["suggestions"][0]["value"] == SECOND


def test_review_follows_exact_accepted_values_only(admin, audit):
    payload, state = audit
    row, url = payload["record"], payload["url"]
    info = row["reference_details"][url]
    info.pop("publisher")
    result = review(admin, payload)
    assert decide(admin, payload, result, "replace", "NIDDK").status_code == 200
    info["publisher"] = "NIDDK"
    assert not reviews.inspect(row, url)["result"].get("stale")
    info["publisher"] = "Edited publisher"
    assert reviews.inspect(row, url)["result"]["stale"]
    assert reviews.summaries({row["id"]: row})[row["id"]][url]["overall"] == "attention"
    result = review(admin, payload)
    assert decide(admin, payload, result, "manual", "Local draft only").status_code == 200
    info["publisher"] = "Local draft only"
    assert reviews.inspect(row, url)["result"]["stale"]
    assert "Local draft only" not in str(state["calls"])


def test_changed_current_field_and_manual_audit(admin, audit):
    payload, state = audit
    result = review(admin, payload)
    assert decide(admin, payload, result).status_code == 200
    record = payload["record"]["reference_details"][payload["url"]]
    record["dietary"] = "Unsaved private wording"
    changed = review(admin, payload)
    assert "Unsaved private wording" not in str(state["calls"])
    assert changed["suggestions"][0]["recommendation"] == "compare"
    assert "merge" not in changed["suggestions"][0]
    assert decide(admin, payload, changed, "merge", SECOND).status_code == 400
    record["dietary"] = "A later edit"
    assert decide(admin, payload, changed, "replace", SECOND).status_code == 409


def test_overlong_merge_and_changed_source(admin, audit):
    payload, state = audit
    state["body"] = state["body"].replace(SECOND.encode(), b"Long " * 70 + b"excerpt.")
    result = review(admin, payload)
    item = result["suggestions"][0]
    assert "merge" not in item and "400" in item["merge_error"]
    assert decide(admin, payload, result, "merge", FIRST).status_code == 400
    state["body"] = HTML
    assert decide(admin, payload, result, "replace", item["value"]).status_code == 400


def test_conflict_overrides_optional_findings(admin, audit):
    payload, state = audit
    state["body"] = state["body"].replace(b"An immune reaction", b"Revised overview. Not an immune reaction")
    state["checks"]["description"] = finding(ai.evidence.targets(payload["record"], "description"),
                                             ["P002"], "conflict", "contradiction")
    state["suggestions"].append(dict(field="description", passage_ids=["P002"],
                                     value="Revised overview.", relation="equivalent"))
    result = review(admin, payload)
    assert result["overall"] == "conflict" and result["status"] == "attention"
    assert result["suggestions"][-1]["recommendation"] == "correction"
    assert not result["suggestions"][-1].get("merge")
    assert len(result["excluded"]) == 1 and result["attempts"] == 1
    assert reviews.summaries(library.records())["hc005"][payload["url"]]["overall"] == "conflict"


def test_updates_and_structured_fields(admin, audit):
    payload, state = audit
    state["suggestions"][0]["relation"] = "update"
    result = review(admin, payload)
    assert result["overall"] == "update"
    assert not result["suggestions"][0].get("merge")
    payload["record"]["reference_details"] = {}
    result = review(admin, payload)
    assert [s["value"] for s in result["suggestions"][:3]] == ["Celiac Disease", "NIDDK", "2020-10"]
    assert all(item["recommendation"] == "missing" and "merge" not in item for item in result["suggestions"])
    assert decide(admin, payload, result, "merge", "invalid").status_code == 400


def test_browser_reconciliation(admin, audit, rules_app):
    payload, state = audit
    response = admin.post(API, json=payload)
    assert response.status_code == 200
    script = Path(__file__).with_name("browser") / "reference_reconciliation.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens": os.getenv("RULES_QA"), "first": FIRST, "second": SECOND})
    assert result["errors"] == []
    assert library.records()["hc005"]["reference_details"][payload["url"]]["dietary"] == FIRST + " " + SECOND
