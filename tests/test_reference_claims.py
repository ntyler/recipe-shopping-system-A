"""Offline regressions for compound descriptions, subject changes and evidence attribution."""
import json
import os
from pathlib import Path

import pytest

from test_health_reference_reviews import (POST, admin, ai, example, finding, library,
                                           rules_app, run_browser, source)

DESCRIPTION = "An immune disorder triggered by gluten that damages the small intestine."
CLAIMS = ["immune disorder", "triggered by gluten", "damages the small intestine"]
DEFINITION = "Celiac disease is a chronic digestive and immune disorder that damages the small intestine."
TRIGGER = "The disease is triggered by eating foods containing gluten."
TEXT = (f"{DEFINITION} {TRIGGER} The disease can cause long-lasting digestive problems and keep "
        "your body from getting all the nutrients it needs.")
URL = "https://www.niddk.nih.gov/health-information/digestive-diseases/celiac-disease"


def article(text):
    return (f"<main><h1>Celiac Disease</h1><h2>Overview</h2><h3>Definition &amp; Facts</h3>"
            f"<p>{text}</p><p>Last Reviewed October 2020</p></main>").encode()


@pytest.fixture
def celiac(admin, monkeypatch):
    payload = example()
    row = payload["record"]
    row["description"] = DESCRIPTION
    row["reference_details"][payload["url"]].update(title="Celiac Disease", publisher="NIDDK", source_date="2020-10")
    state = dict(requests=[], text=TEXT)
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, article(state["text"])))
    stub = ai.throttled_chat_completion

    def provider(client, body, **kwargs):
        request = json.loads(body["messages"][1]["content"])
        state["requests"].append(request)
        response = stub(client, body, **kwargs)
        message = response.choices[0].message
        output = json.loads(message.content)
        assert request["condition"]["description"] == DESCRIPTION
        targets = request["claim_targets"]["description"]
        assert [c["claim"] for c in targets] == CLAIMS
        assert [c["claim_id"] for c in targets] == ["C01", "C02", "C03"]
        assert request["passages"][3]["id"] == "P004"
        if "suggestions" in output:
            output["suggestions"] = []
            output["category"] = finding(request["claim_targets"]["category"], ["P004"])
        desc = finding(targets, ["P004"], kind="semantic_equivalence")
        if state.get("uncertain") and len(state["requests"]) == 1:
            desc.update(status="indirect", evidence_type="partial_support", unsupported_claims=["C02"])
            desc["supported_claims"].pop(1)
        if state.get("switch"):
            # A deliberately contradictory second document for the local UI test only.
            state["text"] = f"{DEFINITION} The disease is not triggered by gluten."
        output["description"] = desc
        message.content = json.dumps(output)
        return response

    monkeypatch.setattr(ai, "throttled_chat_completion", provider)
    return payload, state


@pytest.mark.parametrize("uncertain", [False, True])
def test_original_description_against_p004(admin, celiac, uncertain):
    payload, state = celiac
    state["uncertain"] = uncertain
    result = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert result["version"] == "8" and result["overall"] == "verified"
    assert result["attempts"] == len(state["requests"]) == 1 + int(uncertain)
    if uncertain:
        second = state["requests"][1]
        assert second["independent_review"] == ["description"]
        assert second["focus_claims"] == {"description": [{"claim_id": "C02", "claim": CLAIMS[1]}]}
        assert "retry_feedback" not in second
    assert result["summary"]["core"]["supported"] == 4
    assert result["content_status"] == "supported" and not result["suggestions"]
    assert result["citations"]["P004"]["text"] == TEXT
    check = result["checks"]["description"]
    assert check["evidence_type"] == "semantic_equivalence" and not check["requires_human_review"]
    assert check["supported_claims"] == [
        dict(claim_id=f"C0{i}", claim=claim, passage_ids=["P004"]) for i, claim in enumerate(CLAIMS, 1)]
    assert not check["unsupported_claims"] and not check["conflicting_claims"]
    assert library.revision(library.records()) == payload["revision"]


def evaluate(text, desc=DESCRIPTION, ids=("P004",), edit=None):
    row = dict(name="Celiac Disease", description=desc, aliases=[], abbreviations=[])
    page = source.extract(URL, article(text))
    targets = ai.evidence.claim_targets(row, "description")
    data = finding(targets, list(ids), kind="semantic_equivalence")
    if edit:
        edit(data)
    result = ai.validate({"description": data}, row, page, ["description"])
    assert not result["problems"], result
    return result["checks"]["description"]


@pytest.mark.parametrize("subject", ["It", "The disease", "This condition", "The disorder"])
def test_adjacent_passages_resolve_subject_and_retain_ids(subject):
    def distribute(data):
        for i, entry in enumerate(data["supported_claims"]):
            entry["passage_ids"] = ["P005" if i == 1 else "P004"]
    result = evaluate(f"{DEFINITION}</p><p>{subject} is triggered by gluten.",
                      ids=("P004", "P005"), edit=distribute)
    assert result["status"] == "supported"
    assert [c["passage_ids"] for c in result["supported_claims"]] == [["P004"], ["P005"], ["P004"]]


@pytest.mark.parametrize("sentence", [
    "The condition is sometimes triggered by gluten.",
    "Gluten is triggered by the disease.",
    "The disease triggers gluten.",
    "A different condition is triggered by gluten.",
    "Another disease affects the liver. It is triggered by gluten.",
    "Crohn's disease is triggered by gluten.",
    "Its complications are triggered by gluten.",
    "Risk factors include a disorder triggered by gluten.",
    "The disease is triggered by stress. Gluten is a protein.",
    "The disease is associated with gluten.",
    "Medication is triggered by gluten.",
    "An unrelated disorder can cause pain. It is triggered by gluten.",
    "This disorder is triggered by milk and gluten is safe.",
])
def test_missing_trigger_never_verified_from_related_words(sentence):
    result = evaluate(f"{DEFINITION} {sentence}")
    assert result["status"] == "indirect"
    assert result["unsupported_claims"] == ["triggered by gluten"]
    assert [c["claim"] for c in result["supported_claims"]] == [CLAIMS[0], CLAIMS[2]]


def test_different_section_cannot_supply_trigger():
    result = evaluate(f"{DEFINITION}</p><h3>Other disease</h3><p>{TRIGGER}", ids=("P004", "P006"))
    assert result["unsupported_claims"] == [CLAIMS[1]]


def test_uncited_intervening_paragraph_does_not_establish_antecedent():
    result = evaluate(f"{DEFINITION}</p><p>Another illness affects the liver.</p><p>{TRIGGER}",
                      ids=("P004", "P006"))
    assert result["unsupported_claims"] == [CLAIMS[1]]


@pytest.mark.parametrize("body", [
    "This condition causes kidney damage.",
    "The kidneys are damaged.",
    "The kidneys are damaged by this condition.",
])
def test_alternate_anatomical_wording(body):
    assert evaluate(body, "Damages the kidneys.")["status"] == "supported"


def test_passive_damage_with_a_different_actor():
    result = evaluate("The kidneys are damaged by treatment.", "Damages the kidneys.")
    assert result["status"] != "supported"


@pytest.mark.parametrize("sentence", [
    "The drug damages the small intestine.",
    "It only damages the colon and spares the small intestine.",
    "This condition may damage the small intestine.",
    "Its complications include damage to the small intestine.",
])
def test_object_and_actor_must_match(sentence):
    result = evaluate(f"Celiac disease is an immune disorder triggered by gluten. {sentence}")
    assert result["unsupported_claims"] == [CLAIMS[2]]


@pytest.mark.parametrize("sentence", [
    "Gluten triggers the condition.",
    "Gluten triggers celiac disease.",
    "People with this condition report that it is triggered by eating foods containing gluten.",
])
def test_active_and_passive_trigger(sentence):
    assert evaluate(f"{DEFINITION} {sentence}")["status"] == "supported"


def test_missing_claim_citation_requests_independent_check():
    def misattribute(data):
        data["supported_claims"][1]["passage_ids"] = ["P004"]
    result = evaluate(f"{DEFINITION}</p><p>{TRIGGER}", ids=("P004", "P005"), edit=misattribute)
    assert result["status"] == "indirect" and result["_reassess"]
    assert result["unsupported_claim_ids"] == ["C02"]


def test_provider_conflict_needs_actual_opposing_text():
    def dispute(data):
        data.update(status="conflict", evidence_type="contradiction")
        data["conflicting_claims"] = [data["supported_claims"].pop(1)]
    result = evaluate(f"{DEFINITION} It is not triggered by gluten.", edit=dispute)
    assert result["conflicting_claims"] == [dict(claim_id="C02", claim=CLAIMS[1], passage_ids=["P004"])]
    assert evaluate(TEXT, edit=dispute)["status"] == "unknown"


def test_shared_subject_participles_and_qualifiers():
    row = {"description": "An immune disorder triggered by gluten and damaging the small intestine."}
    assert ai.evidence.targets(row, "description") == [*CLAIMS[:2], "damaging the small intestine"]
    assert evaluate(TEXT, row["description"])["status"] == "supported"
    assert evaluate(TEXT, "An immune disorder which damages the small intestine.")["status"] == "supported"
    assert evaluate(TEXT, "An immune disorder that always damages the small intestine.")["status"] == "indirect"
    assert evaluate(TEXT, "A severe immune disorder triggered by gluten.")["status"] == "indirect"
    assert evaluate(TEXT, "A temporary immune disorder triggered by gluten.")["status"] == "indirect"
    assert evaluate("High blood pressure.", "Hypertension.")["status"] == "supported"
    assert evaluate("Hypertension.", "High blood pressure.")["status"] == "supported"


def test_negative_trigger_overrides_positive_even_in_another_field_citation():
    def omit_contradiction(data):
        for entry in data["supported_claims"]:
            entry["passage_ids"] = ["P004"]
    result = evaluate(f"{TEXT}</p><p>This condition is not triggered by gluten.",
                      ids=("P004", "P005"), edit=omit_contradiction)
    assert result["status"] == "conflict"
    assert result["conflicting_claims"] == [dict(claim_id="C02", claim=CLAIMS[1], passage_ids=["P005"])]
    assert not result["unsupported_claims"]


@pytest.mark.parametrize("fault", ["id", "swap", "duplicate", "missing", "invent", "uncited", "fake_id", "conflict"])
def test_validate_exact_claim_partition(fault):
    row = dict(name="Celiac Disease", description=DESCRIPTION, aliases=[], abbreviations=[])
    page = source.extract(URL, article(TEXT))
    data = finding(ai.evidence.claim_targets(row, "description"), ["P004"])
    claims = data["supported_claims"]
    if fault == "id":
        claims[0]["claim_id"] = "C09"
    elif fault == "swap":
        claims[0]["claim_id"], claims[1]["claim_id"] = "C02", "C01"
    elif fault == "duplicate":
        claims[1] = claims[0]
    elif fault == "missing":
        claims.pop()
    elif fault == "invent":
        claims[1]["claim"] = "Invented detail"
    elif fault == "uncited":
        claims[1]["passage_ids"] = ["P001"]
    elif fault == "fake_id":
        claims[2]["passage_ids"] = ["P099"]
    else:
        data["conflicting_claims"] = [claims.pop()]
    result = ai.validate({"description": data}, row, page, ["description"])
    assert not result["checks"] and "description" in result["problems"]


def test_no_second_opinion_for_absent_trigger(admin, celiac):
    payload, state = celiac
    state.update(text=DEFINITION, uncertain=True)
    result = admin.post(POST, json=dict(payload, action="review")).json["result"]
    assert result["attempts"] == 1 and result["summary"]["technical"] == 0
    assert result["checks"]["description"]["unsupported_claims"] == [CLAIMS[1]]


def test_browser_celiac_claims(celiac, rules_app):
    payload, state = celiac
    state["switch"] = True
    script = Path(__file__).with_name("browser") / "reference_semantics.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens": os.getenv("RULES_QA"), "description": DESCRIPTION})
    assert result["errors"] == [] and len(state["requests"]) == 2
    assert library.revision(library.records()) == payload["revision"]
