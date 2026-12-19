"""Claim-level wire format, validated legacy repair and classification regressions."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_health_reference_reviews import admin, ai, finding, library, reviews, rules_app, run_browser, source


MECHANISM = ("If you have too much cholesterol in your blood, it can combine with other substances "
             "in the blood to form plaque. Plaque sticks to the walls of your arteries.")
TOPICS = {
    2: "Also called: Hypercholesterolemia",
    3: "High cholesterol means cholesterol levels in the blood are elevated.",
    28: MECHANISM,
    60: "Other arteries can have plaque.",
}


def article(heading, sections, count):
    parts = [f"<p>{sections.get(i, 'Reference section ' + str(i))}</p>" for i in range(2, count + 1)]
    return ("<main><h1>" + heading + "</h1>" + "".join(parts) + "</main>").encode()


def claim(basis, *ids):
    return dict(evidence_type=basis, passage_ids=list(ids))


@pytest.fixture
def cholesterol(admin, monkeypatch):
    row = library.records()["hc010"]
    url = row["references"][0]
    body = article("Cholesterol", TOPICS, 60)
    page = source.extract(url, body)
    assert page["passages"]["P028"]["text"] == MECHANISM
    log = dict(calls=[], legacy=False)
    monkeypatch.setattr(source, "_request", lambda address, deadline: (address, body))

    def provider(client, payload, **kwargs):
        schema = payload["response_format"]["json_schema"]["schema"]
        log["calls"].append(schema["required"])
        request = json.loads(payload["messages"][1]["content"])
        assert "P028" in request["category_candidates"]
        fields = dict(
            name=dict(claims=dict(C01=claim("exact_match", "P003"))),
            relevance=dict(claims=dict(C01=claim("exact_match", "P003"))),
            description=dict(claims=dict(C01=claim("semantic_equivalence", "P003"))),
            category=dict(claims=dict(C01=claim("classification_relationship", "P028", "P060"))),
            suggestions=[], article_title="")
        if log["legacy"]:
            fields["category"] = dict(finding(["Cardiovascular"], ["P028", "P060"]), passage_ids=["P002"])
        if log.get("unknown") and len(log["calls"]) == 1:
            fields["category"] = dict(finding(["Cardiovascular"], [], "unknown", "insufficient_evidence"),
                                      passage_ids=["P027", "P028"])
        if log.get("uncertain") and len(log["calls"]) == 1:
            fields["category"] = dict(claims=dict(C01=claim("insufficient_evidence")))
        if log.get("invalid"):
            fields["category"] = dict(claims=dict(C01=claim("classification_relationship", "P999")))
        result = {k: fields[k] for k in schema["required"]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])

    monkeypatch.setattr(ai, "throttled_chat_completion", provider)
    return row, url, page, log


@pytest.mark.parametrize("legacy", [True, False])
def test_cholesterol_review_reconciles_without_retry(cholesterol, legacy):
    row, url, _, log = cholesterol
    log["legacy"] = legacy
    report = reviews.run(row, url, "user-a")
    assert len(log["calls"]) == report["attempts"] == 1
    assert report["content_status"] == "supported" and not report["problems"]
    assert report["metadata_status"] == "partial" and not report["source_date"]
    check = report["checks"]["category"]
    assert check["supported_claims"][0]["passage_ids"] == ["P028"]
    assert check["claim_citations"] == {"C01": ["P028", "P060"]}
    assert report["calls"][0]["model"] == "mock-model"
    if legacy:
        event, = report["diagnostics"]
        assert event["stage"] == "reconciliation" and event["original_ids"] == ["P002"]
        assert event["passage_ids"] == ["P002", "P028", "P060"]
    else:
        assert check["passage_ids"] == ["P028", "P060"]
    with reviews.database() as db:
        from PushShoppingList.services import health_reference_combined as combined
        assert combined.assess(db, row)["overall"] == "verified"


def test_unknown_with_context_is_not_proof(cholesterol):
    row, url, _, log = cholesterol
    log.update(unknown=True, legacy=True)
    report = reviews.run(row, url, "user-a")
    assert log["calls"][1:] == [["category"]]
    assert report["diagnostics"][0]["passage_ids"] == []
    assert report["assessments"][-1]["independent"]
    assert report["checks"]["category"]["status"] == "supported"


def test_local_candidate_only_prompts_independent_verification(cholesterol):
    row, url, _, log = cholesterol
    log["uncertain"] = True
    report = reviews.run(row, url, "user-a")
    assert log["calls"][1:] == [["category"]]
    assert report["assessments"][-1]["independent"]
    assert report["checks"]["category"]["status"] == "supported"


def test_retry_revision_four_keeps_validated_fields(cholesterol):
    row, url, _, log = cholesterol
    log["invalid"] = True
    old = reviews.run(row, url, "user-a")
    assert set(old["problems"]) == {"category"}
    with reviews.database() as db:
        db.execute("UPDATE reviews SET outcome=json_set(outcome,'$.validator_revision',4,'$.claim_schema',2) WHERE id=?",
                   (old["id"],))
    log.update(invalid=False, calls=[])
    result = reviews.run(row, url, "user-a", mode="retry_content")
    assert log["calls"] == [["category"]]
    assert result["content_status"] == "supported" and result["previous_review"] == old["id"]
    for field in ("name", "description", "relevance"):
        assert result["checks"][field] == old["checks"][field]


def test_multi_claim_wire_contract_and_missing_evidence(cholesterol):
    row, url, _, _ = cholesterol
    row = dict(row, description="A disorder that causes pain.")
    page = source.extract(url, article(row["name"], {2: "High cholesterol is a disorder."}, 2))
    desc = dict(claims=dict(C01=claim("semantic_equivalence","P002"), C02=claim("insufficient_evidence")))
    result = ai.validate({"description":desc}, row, page, ["description"])
    check = result["checks"]["description"]
    assert check["status"] == "indirect" and check["unsupported_claim_ids"] == ["C02"]
    assert check["supported_claims"][0]["claim_id"] == "C01"


def test_shellfish_repairs_citations_without_approving_an_unsupported_claim(admin):
    row = library.records()["hc026"]
    body = article("Food Allergies", {
        7: "Guidance for FDA Staff on other food allergens.",
        8: "A food allergy is a reaction of the immune system to certain proteins.",
        12: "Major food allergens include eggs, fish, crustacean shellfish, peanuts and wheat.",
        19: "People with food allergies should read labels."}, 19)
    page = source.extract(row["references"][0], body)
    desc = finding(ai.evidence.claim_targets(row, "description"), ["P008", "P012", "P019"])
    desc["supported_claims"][1]["passage_ids"] = ["P007", "P019"]
    report = ai.validate(dict(description=desc), row, page, ["description"])
    assert not report["problems"]
    check = report["checks"]["description"]
    assert check["passage_ids"] == ["P008", "P012", "P019", "P007"]
    assert check["status"] != "supported" and check["unsupported_claims"]
    assert ai.evidence.assess("relevance", "supported", row, page["passages"], page)["status"] != "supported"


@pytest.mark.parametrize("fault", ["missing", "duplicate", "wrong_url", "stale", "wrong_position", "extra",
                                    "invented", "unknown_with_ids", "unsupported_basis", "wrong_label"])
def test_new_contract_rejects_bad_citations(cholesterol, fault):
    row, _, page, _ = cholesterol
    value = claim("classification_relationship", "P028")
    field = dict(claims={"C01": value})
    passage = page["passages"]["P028"]
    if fault == "missing":
        field["claims"].clear()
    elif fault == "duplicate":
        value["passage_ids"] *= 2
    elif fault == "wrong_url":
        passage["url"] = "https://www.fda.gov/other"
    elif fault == "stale":
        passage["source_hash"] = "outdated"
    elif fault == "wrong_position":
        passage["position"] = 5
    elif fault == "extra":
        field["claims"]["C02"] = value
    elif fault == "invented":
        value["passage_ids"] = ["P999"]
    elif fault == "unknown_with_ids":
        value["evidence_type"] = "insufficient_evidence"
    elif fault == "wrong_label":
        value["claim"] = "injected label"
    else:
        value["evidence_type"] = "made up"
    result = ai.validate({"category": field}, row, page, ["category"])
    assert "category" in result["problems"] and not result["checks"]


def test_duplicate_json_keys_rejected():
    with pytest.raises(ai.EvidenceError):
        json.loads('{"C01": {}, "C01": {}}', object_pairs_hook=ai._unique_keys)


def test_shared_citations_deduplicate_and_limits_hold(cholesterol):
    row, _, page, _ = cholesterol
    check = finding(["Cardiovascular"], ["P028", "P060"])
    for parent in [None, [], ["P028"], ["P002", "P060"]]:
        if parent is None:
            check.pop("passage_ids")
        else:
            check["passage_ids"] = parent
        result = ai.validate({"category": check}, row, page, ["category"])
        assert result["checks"]["category"]["status"] == "supported"
        ids = result["checks"]["category"]["passage_ids"]
        assert set(ids) == set(parent or []) | {"P028", "P060"} and len(ids) == len(set(ids))
    check["passage_ids"] = [f"P{i:03d}" for i in range(1, 9)]
    assert "at most 8" in ai.validate({"category": check}, row, page, ["category"])["problems"]["category"]


@pytest.mark.parametrize("text", [
    "High cholesterol is a risk factor for heart disease.",
    "Heart disease is a complication of high cholesterol.",
    "Patients with high cholesterol also have heart problems.",
    "A treatment for high cholesterol affects the blood vessels.",
    "Another disorder affects the arteries.",
    "High cholesterol may cause coronary artery disease.",
    "High cholesterol is mentioned in related topics. Plaque sticks to the walls of your arteries.",
    MECHANISM.replace("cholesterol", "calcium"),
    MECHANISM.replace("can combine", "cannot combine"),
    MECHANISM.replace("your arteries", "your teeth"),
    MECHANISM + " In children only.",
])
def test_risk_complication_or_different_subject_does_not_establish_category(cholesterol, text):
    row, url, _, _ = cholesterol
    page = source.extract(url, article(row["name"], {2: text}, 2))
    result = ai.evidence.assess("category", "supported", row, page["passages"], page)
    assert result["status"] != "supported"


@pytest.mark.parametrize("category,phrase", [
    ("Cardiovascular", "affects blood vessels"),
    ("Kidney", "impairs renal function"),
    ("Metabolic", "affects insulin production"),
    ("Metabolic", "develops when the body's immune system destroys the cells in the pancreas that make insulin"),
    ("Thyroid", "attacks the thyroid gland"),
    ("Nutritional", "is a mineral deficiency"),
    ("Joint health", "is a type of arthritis"),
    ("Digestive", "involves the small intestine"),
])
def test_controlled_category_relationships(category, phrase):
    row = dict(name="Example", category=category, aliases=[], abbreviations=[])
    page = source.extract("https://medlineplus.gov/example.html", article("Example", {2:f"Example {phrase}."}, 2))
    assert ai.evidence.assess("category", "supported", row, page["passages"], page)["status"] == "supported"


@pytest.mark.parametrize("description,text,expected", [
    ("Elevated blood sugar.", "Blood glucose is higher than normal.", True),
    ("Elevated blood sugar.", "Blood glucose is lower than normal.", False),
    ("Insufficient insulin production.", "Your body doesn't make enough insulin.", True),
    ("Insufficient insulin production.", "Your body makes enough insulin.", False),
    ("Insufficient insulin production.", "Your body doesn't make enough thyroid hormones.", False),
    ("An autoimmune condition that can cause an overactive thyroid.",
     "Example is an autoimmune disorder that can cause hyperthyroidism, or overactive thyroid.", True),
    ("An autoimmune condition that causes an overactive thyroid.",
     "Example is an autoimmune disorder that can cause hyperthyroidism, or overactive thyroid.", False),
])
def test_quantity_direction_and_effect(description,text,expected):
    row = dict(name="Example", description=description, aliases=[], abbreviations=[])
    page = source.extract("https://medlineplus.gov/example.html", article("Example", {2:text}, 2))
    status = ai.evidence.assess("description", "supported", row, page["passages"], page)["status"]
    assert (status == "supported") is expected


def test_browser_citation_review(cholesterol, rules_app):
    row, url, _, log = cholesterol
    log["legacy"] = True
    script = Path(__file__).with_name("browser") / "reference_citations.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == [] and len(log["calls"]) == 1
    assert library.records()[row["id"]]["references"] == [url]
