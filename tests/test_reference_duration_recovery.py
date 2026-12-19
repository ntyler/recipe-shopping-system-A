"""Regression cases for independent verification when a provider omits the duration claim."""
import json

import pytest

from PushShoppingList.services import health_reference_discovery as discovery
from test_health_reference_reviews import admin, ai, finding, reviews, rules_app, source
from test_reference_combined import CLINICAL, CRITERIA, clinical


def omitted(body, description="Lasting tissue damage.", *, status="indirect", modify=None):
    row = dict(name="Example syndrome", aliases=[], abbreviations=[], category="Example", description=description)
    page = source.extract(CLINICAL, f"<main><h1>Example syndrome</h1>{body}</main>".encode())
    claims = ai.evidence.claim_targets(row, "description")
    ids = list(page["passages"])[1:4]
    desc = finding(claims, [], "unknown", "insufficient_evidence")
    if status == "indirect":
        indices = [i for i, c in enumerate(claims) if c["claim"].lower() == "tissue damage"]
        desc.update(status="indirect", evidence_type="partial_support", passage_ids=ids,
                    supported_claims=[dict(claims[i], passage_ids=ids) for i in indices],
                    unsupported_claims=[c["claim_id"] for i, c in enumerate(claims) if i not in indices])
    payload = {"description": desc, "relevance": finding([row["name"]], ["P001"])}
    if modify:
        modify(page, payload)
    return ai.validate(payload, row, page, fields=list(payload))


INTRO = "<p>Example syndrome requires evidence for more than three months of</p>"
ITEM = "<ul><li>tissue damage</li></ul>"


@pytest.mark.parametrize("block", [
    ITEM, "<p>tissue damage.</p>", "<table><tr><td>Tissue damage</td></tr></table>"
])
def test_indirect_verdict_recovers_only_with_a_linked_criterion(block):
    result = omitted(INTRO + block)
    assert not result["problems"]
    desc = result["checks"]["description"]
    assert desc["status"] == "supported" and not desc["unsupported_claims"]
    claim = desc["supported_claims"][0]
    assert claim["claim_id"] == "C01" and claim["verified_by"] == "backend"
    assert claim["passage_ids"] == ["P002", "P003"]
    proof, = claim["duration_evidence"]
    assert (proof["number"], proof["operator"], proof["unit"]) == (3, ">", "month")
    diagnostic, = result["issues"]
    assert diagnostic["verdict"] == "indirect" and diagnostic["stage"] == "verification"


def test_unknown_verdict_recovers_only_what_the_server_can_prove():
    result = omitted(INTRO + ITEM, "Persistent tissue damage and pain.", status="unknown")
    desc = result["checks"]["description"]
    assert desc["status"] == "indirect" and desc["requires_human_review"]
    assert desc["unsupported_claims"] == ["tissue damage", "pain"]
    assert desc["supported_claims"][0]["claim"] == "Persistent"
    assert result["issues"][0]["verdict"] == "unknown"


@pytest.mark.parametrize("phrase", ["Persistent tissue damage", "Chronic tissue damage", "Ongoing tissue damage",
                                    "Long-term tissue damage", "Tissue damage persists over time",
                                    "Tissue damage persists for two years"])
def test_equivalent_language(phrase):
    assert omitted(f"<p>{phrase}.</p>")["checks"]["description"]["status"] == "supported"


@pytest.mark.parametrize("paragraph", [
    "The treatment for tissue damage lasts for three months.",
    "Follow-up for tissue damage lasts for three months.",
    "The study of tissue damage lasts for three months.",
    "Tissue damage may persist for three months.",
    "Tissue damage in children persists for three months.",
    "Tissue damage in adults persists for three months.",
    "Tissue damage occurs in patients aged three months.",
    "Another condition causes persistent tissue damage.",
    "Tissue damage. Pain persists for three months.",
    "Tissue damage is monitored for three months.",
    "Tissue damage lasts up to three months.",
    "Tissue damage for one month.",
    "Tissue damage lasts for three days.",
    "Tissue damage is not persistent.",
    "Tissue damage persists over time. Tissue damage is temporary.",
    "Tissue damage persists over time. Tissue damage lasts less than three months.",
    "The diagnosis requires testing for tissue damage for more than three months.",
    "The diagnosis requires tissue damage and pain that persists for three months.",
    "A drug for long-term tissue damage is available.",
    "Tissue damage does not persist. Tissue damage persists for three months.",
])
def test_unrelated_or_ambiguous_duration_stays_unverified(paragraph):
    result = omitted(f"<p>{paragraph}</p>")
    assert not any(c.get("verified_by") for c in result["checks"]["description"]["supported_claims"])
    assert not result["issues"]


@pytest.mark.parametrize("block", [
    "<ul><li>another condition causes tissue damage</li></ul>",
    "<p>different finding</p><p>tissue damage</p>",
    "<h2>Other conditions</h2>" + ITEM,
    "<p>tissue damage in children</p>",
])
def test_unrelated_criteria_do_not_fill_a_duration_gap(block):
    result = omitted(INTRO + block, status="unknown")
    assert result["checks"]["description"]["status"] == "unknown"
    assert not result["issues"]


def test_threshold_comparison_preserves_precision():
    for goal in ("at least three months", "more than four months", "more than three years"):
        desc = omitted(INTRO + ITEM, f"Tissue damage for {goal}.")["checks"]["description"]
        assert desc["status"] != "supported"
    desc = omitted(INTRO + ITEM, "Tissue damage for more than three months.")["checks"]["description"]
    assert desc["status"] == "supported"


@pytest.mark.parametrize("field,value", [("source_hash", "stale"), ("position", 99),
                                        ("url", "https://www.cdc.gov/different")])
def test_invalid_server_passages_never_recover(field, value):
    def alter(page, payload):
        page["passages"]["P003"][field] = value
    for verdict in ("unknown", "indirect"):
        result = omitted(INTRO + ITEM, status=verdict, modify=alter)
        assert not any(d.get("stage") == "verification" for d in result["issues"])


def test_invalid_claim_map_and_conflicts_cannot_be_overridden():
    def invalid(page, payload):
        payload["description"]["supported_claims"][0]["passage_ids"] = ["P999"]
    assert "description" in omitted(INTRO + ITEM, modify=invalid)["problems"]

    def dispute(page, payload):
        desc = payload["description"]
        desc.update(status="conflict", evidence_type="contradiction",
                    conflicting_claims=[desc["supported_claims"].pop()])
    assert not omitted(INTRO + ITEM, modify=dispute)["issues"]


def test_search_and_approval_when_ai_omits_duration(clinical):
    row, state, post = clinical
    state["miss_duration"] = True
    post("review")
    token = post()["previews"]["discover"]["token"]
    assert post("discover", token=token)["attempts"] == 1
    proposal, = post()["proposals"]
    proof, = proposal["duration_evidence"]
    assert proof["original"] == "more than 3 months" and proof["finding"] == "kidney damage"
    assert set(proposal["passages"]) == {"P003", "P004"}
    assert post("discover", token=token)["attempts"] == 0
    assert post()["assessment"]["overall"] == "partial"
    post("add_candidate", id=proposal["id"])
    row["references"].append(CLINICAL)
    assert post()["assessment"]["overall"] == "verified"
    assert post()["assessment"]["claims_supported"] == 6
    assert post("details")["result"]["content_status"] == "partial"
    approved = post("details", url=CLINICAL)["result"]
    assert approved["content_status"] == "partial"
    assert approved["summary"]["technical"] == 0
    assert approved["diagnostics"][0]["verdict"] == "indirect"
    assert len(state["calls"]) == 2


def old_report(db, rid):
    report = json.loads(db.execute("SELECT outcome FROM reviews WHERE id=?", (rid,)).fetchone()[0])
    desc = report["checks"]["description"]
    desc.update(status="indirect", evidence_type="partial_support", unsupported_claims=["Lasting"],
                unsupported_claim_ids=["C01"], supported_claims=desc["supported_claims"][1:])
    report.update(validator_revision=2, diagnostics=[], content_status="partial", overall="partial")
    db.execute("UPDATE reviews SET outcome=? WHERE id=?", (json.dumps(report), rid))
    return report


def test_recover_earlier_undecided_candidate_after_later_search(clinical):
    row, state, post = clinical
    post("review")
    token = post()["previews"]["discover"]["token"]
    post("discover", token=token)
    rid = post()["proposals"][0]["id"]
    with reviews.database() as db:
        original = old_report(db, rid)
        for number in range(discovery.MAX_CANDIDATES):
            db.execute("""INSERT INTO reviews(condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome)
                SELECT condition_id,?,condition_hash,snapshot,actor,mode,started,finished,?
                FROM reviews WHERE id=?""", (CLINICAL + str(number), json.dumps({"error": "unavailable"}), rid))
    assert post("discover", token=token)["attempts"] == 0
    assert post()["proposals"][0]["id"] == rid
    state["pages"][CLINICAL] = CRITERIA.replace("3 months", "4 months")
    post("add_candidate", 400, id=rid)
    state["pages"][CLINICAL] = CRITERIA
    post("add_candidate", id=rid)
    row["references"].append(CLINICAL)
    assert post()["assessment"]["overall"] == "verified"
    with reviews.database() as db:
        assert json.loads(db.execute("SELECT outcome FROM reviews WHERE id=?", (rid,)).fetchone()[0]) == original
    assert len(state["calls"]) == 2


def test_attached_revalidation_uses_unchanged_source_without_ai(clinical):
    row, state, post = clinical
    post("review")
    row["references"].append(CLINICAL)
    rid = post("review", url=CLINICAL)["result"]["id"]
    with reviews.database() as db:
        old_report(db, rid)
    assert post()["assessment"]["overall"] == "partial"
    result = post("revalidate", token=post()["previews"]["revalidate"]["token"])
    assert result["attempts"] == 0 and not result["failures"]
    assert post()["assessment"]["overall"] == "verified"
    assert len(state["calls"]) == 2


def test_discovery_distinguishes_inconclusive_missing_and_unavailable_sources(clinical):
    _, state, post = clinical
    post("review")
    token = post()["previews"]["discover"]["token"]
    state["pages"][CLINICAL] = CRITERIA.replace("Identify Patients with CKD", "CKD in children")
    for calls in (1, 0):
        result = post("discover", token=token)
        assert result["attempts"] == calls and result["inconclusive"]
        assert not result["failures"] and not result["conflict"] and not post()["proposals"]
    state["pages"][CLINICAL] = "<main><h1>Unrelated article</h1><p>Other findings.</p></main>"
    result = post("discover", token=token)
    assert not result["inconclusive"] and not result["failures"] and not result["attempts"]
    del state["pages"][CLINICAL]
    result = post("discover", token=token)
    assert result["failures"] and not result["attempts"] and not post()["proposals"]


def test_newer_decision_for_same_url_supersedes_old_suggestion(clinical):
    _, _, post = clinical
    post("review")
    post("discover", token=post()["previews"]["discover"]["token"])
    rid = post()["proposals"][0]["id"]
    with reviews.database() as db:
        old_report(db, rid)
        db.execute("""INSERT INTO reviews(condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome,decision)
            SELECT condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome,?
            FROM reviews WHERE id=?""", (json.dumps({"proposal": "dismissed"}), rid))
    assert not post()["proposals"]
    post("add_candidate", 409, id=rid)
