"""Regression cases for citation limits, retained evidence and scoped language."""
import json

import pytest

from PushShoppingList.services import health_reference_discovery as discovery
from test_health_reference_reviews import admin, ai, finding, reviews, rules_app, source
from test_reference_combined import clinical, CLINICAL, CRITERIA
from test_reference_semantics import assess


def test_response_limits_and_source_validation():
    schema = ai._schema([*ai.CHECKS, "suggestions"], targets={k: [{"claim_id":"C01"}] for k in ai.CHECKS})
    for field in ai.CHECKS:
        props = schema[field]["properties"]
        assert set(props) == {"claims"} and ai.FIELD_LIMIT == 8
        cited, absent = props["claims"]["properties"]["C01"]["anyOf"]
        ids = cited["properties"]["passage_ids"]
        assert ids["maxItems"] == 3 and ids["minItems"] == 1
        assert absent["properties"]["passage_ids"]["maxItems"] == 0
    assert schema["suggestions"]["maxItems"] == 8
    assert schema["suggestions"]["items"]["properties"]["passage_ids"]["maxItems"] == 3
    assert "maxItems" not in str(ai._schema(ai.CHECKS, bounded=False))

    row = dict(name="Chronic Kidney Disease", category="Kidney", aliases=[], abbreviations=["CKD"])
    page = source.extract(CLINICAL, CRITERIA.encode())
    ids = ["P001", "P002", "P003", "P004"]
    check = finding([row["name"]], ids[:1])
    check["passage_ids"] = ids
    output = dict(relevance=check)
    assert ai.validate(output, row, page, ["relevance"])["checks"]["relevance"]["status"] == "supported"
    for extra in ("P999", "P002"):
        check["passage_ids"] = ids + [extra]
        assert "relevance" in ai.validate(output, row, page, ["relevance"])["problems"]
    check["passage_ids"] = ids
    check["supported_claims"][0]["passage_ids"] = ids
    assert "at most 3" in ai.validate(output, row, page, ["relevance"])["problems"]["relevance"]
    check["passage_ids"] = ids * 3
    assert "at most 8" in ai.validate(output, row, page, ["relevance"])["problems"]["relevance"]
    check["passage_ids"] = ["P002"]
    check["supported_claims"][0]["passage_ids"] = ["P001"]
    repaired = ai.validate(output, row, page, ["relevance"])
    assert not repaired["problems"]
    assert repaired["checks"]["relevance"]["claim_citations"] == {"C01":["P001"]}
    assert repaired["issues"][0]["stage"] == "reconciliation"
    assert repaired["issues"][0]["passage_ids"] == ["P002","P001"]


def legacy_candidate(post):
    post("review")
    post("discover", token=post()["previews"]["discover"]["token"])
    rid = post()["proposals"][0]["id"]
    with reviews.database() as db:
        report = json.loads(db.execute("SELECT outcome FROM reviews WHERE id=?", (rid,)).fetchone()[0])
        report.pop("validator_revision")
        report.update(error="Some checks could not be processed. Retry the incomplete checks.",
                      content_status="partial", overall="partial", status="partial")
        for field in ("category", "relevance"):
            report["checks"].pop(field)
            report["problems"][field] = "Too many cited passages."
            report["diagnostics"].extend(
                dict(field=field, stage="validation", attempt=n, reason=report["problems"][field],
                     verdict="supported", passage_ids=["P001", "P002", "P003", "P004"]) for n in (1, 2))
        db.execute("UPDATE reviews SET outcome=? WHERE id=?", (json.dumps(report), rid))
    return rid, report


def test_recover_pending_overflow_with_verified_evidence_only(clinical):
    row, state, post = clinical
    rid, original = legacy_candidate(post)
    current = post()
    assert current["assessment"]["overall"] == "partial"
    suggestion, = current["proposals"]
    assert suggestion["id"] == rid and suggestion["resolves"][0]["claim"] == "Lasting"
    assert set(suggestion["passages"]) == {"P003", "P004", "P005"}
    assert post("add_candidate", id=rid)["url"] == CLINICAL
    row["references"].append(CLINICAL)
    assert post()["assessment"]["overall"] == "verified"
    approved = post("details", url=CLINICAL)["result"]
    assert approved["checks"]["relevance"]["supported_claims"][0]["passage_ids"] == ["P001"]
    assert approved["checks"]["category"]["supported_claims"][0]["passage_ids"] == ["P005"]
    assert approved["summary"]["technical"] == 0 and not approved.get("error")
    assert approved["rechecked_fields"] == ["category", "relevance"]
    assert any(c.get("term") == "CKD" and c["status"] == "supported" for c in approved["supplementary"])
    assert len(state["calls"]) == 2
    with reviews.database() as db:
        assert json.loads(db.execute("SELECT outcome FROM reviews WHERE id=?", (rid,)).fetchone()[0]) == original


@pytest.mark.parametrize("fault", ["title", "conflict", "unsupported", "foreign", "uncertain", "description", "truncated"])
def test_rejected_candidate_stays_rejected(clinical, fault):
    row, _, post = clinical
    _, report = legacy_candidate(post)
    if fault == "title":
        report["article_title"] = "Different article"
    elif fault == "conflict":
        report["checks"]["name"]["status"] = "conflict"
    elif fault == "unsupported":
        row["category"] = "Unrelated"
    elif fault == "foreign":
        report["citations"]["P003"]["source_hash"] = "foreign"
    elif fault == "uncertain":
        report["diagnostics"][-1]["verdict"] = "indirect"
    elif fault == "description":
        report["problems"]["description"] = "Too many cited passages."
    else:
        report["truncated"] = True
    assert discovery._recheck_overflow(row, report) is report


def test_revalidate_once_after_validator_change(clinical):
    _, state, post = clinical
    original = post("review")["result"]
    with reviews.database() as db:
        db.execute("UPDATE reviews SET outcome=json_remove(outcome,'$.validator_revision') WHERE id=?", (original["id"],))
    assert post("revalidate", token=post()["previews"]["revalidate"]["token"])["attempts"] == 1
    assert post("revalidate", token=post()["previews"]["revalidate"]["token"])["reused"] == 1
    assert len(state["calls"]) == 2


def test_shared_negation_stays_with_both_verbs():
    value = "Blood sugar rises when the body cannot use insulin effectively or make enough."
    assert ai.evidence.targets(dict(description=value), "description") == [value[:-1]]
    assert assess("The body doesn't make enough insulin or doesn't use insulin well.", value)["status"] != "conflict"


@pytest.mark.parametrize("body,claim", [
    ("The thyroid gland doesn't make enough thyroid hormones.", "The thyroid produces too little thyroid hormone."),
    ("The thyroid gland makes more thyroid hormones than your body needs.", "The thyroid produces too much thyroid hormone."),
    ("This is an autoimmune disorder that can cause hyperthyroidism, or overactive thyroid.",
     "An autoimmune condition that can cause an overactive thyroid."),
])
def test_equivalent_clauses(body, claim):
    assert assess(body, claim)["status"] == "supported"


def test_negation_and_modals_apply_only_to_the_right_relationship():
    line = "The thyroid gland doesn't make enough thyroid hormones."
    assert assess(line, "Thyroid", "category")["status"] == "supported"
    assert assess(line, "The thyroid produces too much thyroid hormone.")["status"] != "supported"
    assert assess("This condition does not affect the thyroid.", "Thyroid", "category")["status"] == "conflict"
    assert assess("This may be an autoimmune disorder that can cause pain.", "An autoimmune condition.")["status"] != "supported"
    assert assess("An autoimmune disorder that can cause pain.", "An autoimmune condition that causes pain.")["status"] != "supported"


def test_family_requires_a_direct_classification():
    claim = "A form of inflammatory bowel disease."
    assert assess("This condition is a chronic inflammatory bowel disease.", claim)["status"] == "supported"
    assert assess("Tests also look for inflammatory bowel disease.", claim)["status"] != "supported"
