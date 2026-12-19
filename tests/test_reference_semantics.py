"""Offline contract, claim validation, secondary assessment and UI regression tests."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_health_reference_reviews import admin, ai, finding, library, POST, reviews, rules_app, run_browser, source


CKD = """<main><h1>Chronic Kidney Disease (CKD)</h1><h2>Definition and facts</h2>
<h3>What Is Chronic Kidney Disease?</h3>
<p>Chronic kidney disease (CKD) means your kidneys are damaged or have a problem with their structure
and can't filter blood the way they should. Key risk factors are diabetes, high blood pressure,
heart disease, and a family history of kidney disease.</p></main>"""
FULL = CKD.replace("</main>", "<p>Kidney damage persists over time.</p></main>")


@pytest.fixture
def kidney(admin, monkeypatch):
    row = library.records()["hc011"]
    state = dict(html=CKD, requests=[], second="supported", proposed=[], downloads=0)

    def fetch(url, deadline):
        state["downloads"] += 1
        if state.get("extend") and state["downloads"] > 1:
            return url, FULL.encode()
        return url, state["html"].encode()

    def provider(client, payload, **kwargs):
        request = json.loads(payload["messages"][1]["content"])
        schema = payload["response_format"]["json_schema"]["schema"]
        keys = schema["required"]
        expected = state.get("secondary", "mock-model") if "independent_review" in request else "mock-model"
        assert payload["model"] == expected and not payload["store"]
        state["requests"].append((keys, request))
        targets = request["claim_targets"]
        assert targets["description"] == [dict(claim_id="C01", claim="Lasting"),
                                          dict(claim_id="C02", claim="kidney damage"),
                                          dict(claim_id="C03", claim="reduced kidney function")]
        output = {}
        if "independent_review" in request:
            assert keys == request["independent_review"] == ["category"]
            assert "retry_feedback" not in request
            if state["second"] == "error":
                raise RuntimeError("fixture failure")
        for key in keys:
            if key == "suggestions":
                output[key] = state["proposed"]
            elif key == "category":
                supported = state["second"] == "supported" and "independent_review" in request
                output[key] = finding(targets[key], ["P001", "P004"],
                                      "supported" if supported else "indirect",
                                      "classification_relationship" if supported else "contextual_support")
            elif key == "description":
                # Deliberately overclaim duration on the short source. The server must catch it.
                ids = ["P004", "P005"] if len(request["passages"]) > 4 else ["P004"]
                result = finding(targets[key], ids, kind="semantic_equivalence")
                result["explanation"] = "<script>unsupported</script> Everyone recovers in 10 days."
                result["supported_claims"][0]["passage_ids"] = [ids[-1]]
                result["supported_claims"][1]["passage_ids"] = ["P004"]
                output[key] = result
            else:
                output[key] = finding(targets[key], ["P001"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(output)))])

    monkeypatch.setattr(source, "_request", fetch)
    monkeypatch.setattr(ai, "throttled_chat_completion", provider)
    return row, state


def test_impaired_function_and_targeted_classification(admin, kidney):
    row, state = kidney
    url = row["references"][0]
    revision = library.revision(library.records())
    reservations = []
    result = reviews.run(row, url, "user-a", reserve=lambda *args: reservations.append(args))
    assert result["version"] == "8" and result["attempts"] == len(reservations) == 2
    assert result["overall"] == "partial" and not result["problems"] and not result.get("error")
    assert result["summary"]["technical"] == 0 and result["summary"]["core"]["supported"] == 3
    checks = result["checks"]
    assert checks["category"]["evidence_type"] == "classification_relationship"
    assert checks["category"]["status"] == checks["name"]["status"] == checks["relevance"]["status"] == "supported"
    desc = checks["description"]
    assert desc["status"] == "indirect" and desc["requires_human_review"]
    assert desc["unsupported_claims"] == ["Lasting"]
    assert [c["claim"] for c in desc["supported_claims"]] == ["kidney damage", "reduced kidney function"]
    assert "duration" in desc["recommended_action"] and "can't filter" in result["citations"]["P004"]["text"]
    assert "Everyone recovers" not in json.dumps(reviews.inspect(row, url))
    assert [s["field"] for s in result["suggestions"]] == ["title", "publisher"]
    assert library.revision(library.records()) == revision


@pytest.mark.parametrize("second", ["indirect", "error"])
def test_inconclusive_second_assessment_preserves_evidence(kidney, second):
    row, state = kidney
    state["second"] = second
    result = reviews.run(row, row["references"][0], "user-a")
    assert result["attempts"] == len(state["requests"]) == 2
    assert result["checks"]["category"]["status"] == "indirect"
    assert result["checks"]["description"]["unsupported_claims"] == ["Lasting"]
    assert not result["problems"] and result["metadata"]["title"]["value"]


def test_multiple_passages_complete_description_without_rewording(kidney):
    row, state = kidney
    state.update(html=FULL, proposed=[dict(field="description", value="Reduced kidney function.",
                                           relation="update", passage_ids=["P004"])])
    result = reviews.run(row, row["references"][0], "user-a")
    check = result["checks"]["description"]
    assert result["content_status"] == "supported" and result["summary"]["core"]["supported"] == 4
    assert check["status"] == "supported" and not check["requires_human_review"]
    assert check["evidence_type"] == "semantic_equivalence" and not check["unsupported_claims"]
    assert check["supported_claims"][0]["passage_ids"] == ["P005"]
    assert check["supported_claims"][1]["passage_ids"] == ["P004"]
    assert not any(s["field"] == "description" for s in result["suggestions"])


def assess(text, value, field="description", name="Example condition"):
    row = dict(name=name, category=value, description=value, aliases=[], abbreviations=[])
    page = source.extract("https://www.nih.gov/example",
                          f"<main><h1>{name}</h1><p>{text}</p></main>".encode())
    data = finding(ai.evidence.targets(row, field), ["P002"], kind="semantic_equivalence")
    result = ai.validate({field: data}, row, page, [field])
    assert not result["problems"]
    return result["checks"][field]


@pytest.mark.parametrize("text,claim,status", [
    ("The kidneys can't filter blood properly.", "Reduced kidney function.", "supported"),
    ("The kidneys cannot filter blood effectively.", "Reduced kidney function.", "supported"),
    ("The kidneys are unable to filter blood normally.", "Reduced kidney function.", "supported"),
    ("The kidneys are not able to filter blood properly.", "Reduced kidney function.", "supported"),
    ("Kidney damage can occur without pain.", "Kidney damage.", "indirect"),
    ("Kidney damage occurs without pain.", "Kidney damage.", "supported"),
    ("Patients with kidney disease can't sleep well.", "Reduced kidney function.", "indirect"),
    ("Inflammation causes swelling.", "Swelling causes inflammation.", "indirect"),
    ("Kidney damage. Treatment may last a long time.", "Lasting kidney damage.", "indirect"),
    ("Kidney damage. A separate treatment persists over time.", "Lasting kidney damage.", "indirect"),
    ("This condition does not affect kidney function.", "Reduced kidney function.", "conflict"),
    ("This disorder does not cause kidney damage.", "Kidney damage.", "conflict"),
    ("This condition causes kidney damage and does not affect the liver.", "Kidney damage.", "supported"),
    ("Some patients may experience reduced kidney function.", "Reduced kidney function.", "indirect"),
    ("Some patients experience reduced kidney function.", "All patients experience reduced kidney function.", "indirect"),
    ("Reduced kidney function.", "Severe reduction in kidney function.", "indirect"),
    ("Blood pressure is elevated.", "High blood pressure.", "supported"),
    ("An immune response to gluten.", "An immune reaction to gluten.", "supported"),
    ("A food intolerance.", "Food allergy.", "indirect"),
    ("A treatment for symptoms.", "Prevention of symptoms.", "indirect"),
    ("The risk of kidney damage increases.", "Kidney damage.", "unknown"),
    ("Reduced kidney function.", "Reduced kidney function and loss of vision.", "indirect"),
])
def test_claim_scope(text, claim, status):
    assert assess(text, claim)["status"] == status


@pytest.mark.parametrize("text,status", [
    ("Experts aren't sure what causes Example disease.", "unknown"),
    ("Doctors diagnose Example disease with a blood test.", "unknown"),
    ("Example disease is a symptom of another disease.", "unknown"),
    ("Example disease is a chronic disease that does not affect the liver.", "supported"),
    ("Example disease is not a disease.", "conflict"),
    ("This condition isn't a disease.", "conflict"),
])
def test_disease_in_the_subject_is_not_a_classification(text, status):
    assert assess(text, "A disease.", name="Example disease")["status"] == status


@pytest.mark.parametrize("name,category,body,status", [
    ("Celiac Disease", "Digestive", "Celiac disease is a chronic digestive and immune disorder.", "supported"),
    ("Hashimoto’s Disease", "Thyroid", "Hashimoto's disease affects the thyroid gland.", "supported"),
    ("Example", "Cardiovascular", "This disorder affects the heart and blood vessels.", "supported"),
    ("Example", "Kidney", "Kidney disease is a risk factor.", "unknown"),
    ("Example", "Kidney", "Complications may include kidney disease.", "unknown"),
    ("Example", "Kidney", "Related topics include kidney damage.", "unknown"),
    ("Example", "Kidney", "This condition does not affect the kidneys.", "conflict"),
    ("Example", "Kidney", "A kidney is mentioned in the bibliography.", "indirect"),
])
def test_category_roles(name, category, body, status):
    assert assess(body, category, "category", name)["status"] == status


@pytest.mark.parametrize("fault", ["invented", "duplicate", "missing", "wrong_passage", "foreign", "inconsistent"])
def test_claim_contract_rejects_invalid_fragments(kidney, fault):
    row, _ = kidney
    page = source.extract(row["references"][0], FULL.encode())
    data = finding(ai.evidence.targets(row, "description"), ["P004", "P005"])
    claims = data["supported_claims"]
    if fault == "invented":
        claims[0]["claim"] = "Injected wording"
    elif fault == "duplicate":
        claims[0] = claims[1]
    elif fault == "missing":
        claims.pop()
    elif fault == "wrong_passage":
        claims[1]["passage_ids"] = ["P001"]
    elif fault == "foreign":
        claims[1]["passage_ids"] = ["P999"]
    else:
        data["unsupported_claims"] = [claims.pop()["claim_id"]]
    report = ai.validate({"description": data}, row, page, ["description"])
    assert not report["checks"] and "description" in report["problems"]
    assert "Injected wording" not in json.dumps(report)


def test_browser_semantic_review(kidney, rules_app):
    row, state = kidney
    state["extend"] = True
    revision = library.revision(library.records())
    script = Path(__file__).with_name("browser") / "reference_semantics.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == [] and len(state["requests"]) == 4
    assert library.revision(library.records()) == revision
