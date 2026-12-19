"""Offline v8 tests use the production parser, evidence checks and administrator endpoints."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_health_reference_reviews import admin, ai, finding, library, POST, reviews, rules_app, run_browser, source
from test_reference_semantics import CKD

CLINICAL = "https://www.niddk.nih.gov/health-information/professionals/clinical-tools-patient-management/kidney-disease/identify-manage-patients/evaluate-ckd"
INDEX = "https://www.niddk.nih.gov/health-information/professionals/clinical-tools-patient-management/kidney-disease/identify-manage-patients"
CRITERIA = """<main><h1>Identify and Evaluate Patients with Chronic Kidney Disease</h1>
<h2>Identify Patients with CKD</h2>
<p>CKD is generally diagnosed when there is evidence, for more than 3 months, of</p>
<ul><li>kidney damage (usually a laboratory finding)</li>
<li>decreased kidney function</li></ul>
<p>Last Reviewed October 2016</p></main>"""


def duration(text, claim="Lasting kidney damage.", ids=None):
    row = dict(name="Example disorder", description=claim, category="Kidney", aliases=[], abbreviations=[])
    page = source.extract(CLINICAL, ("<main><h1>Example disorder</h1>" + text + "</main>").encode())
    pids = ids or list(page["passages"])[1:]
    verdict = finding(ai.evidence.targets(row, "description"), pids)
    return ai.validate({"description": verdict}, row, page, ["description"])["checks"]["description"]


@pytest.mark.parametrize("period,op", [("at least three months", ">="), ("more than 3 months", ">"),
                                       ("≥3 months", ">="), ("> 3 months", ">"), ("three months or longer", ">=")])
def test_duration_precision(period, op):
    result = duration(f"<p>Kidney damage persists for {period}.</p>")
    assert result["status"] == "supported"
    value = result["supported_claims"][0]["duration_evidence"][0]
    assert value == dict(original=period, operator=op, number=3, unit="month", subject="Example disorder",
                         finding="kidney damage", passage_ids=["P002"])


def test_duration_preserves_specific_thresholds():
    paragraph = "<p>Kidney damage persists for at least three months.</p>"
    assert duration(paragraph, "Kidney damage for at least 3 months.")["status"] == "supported"
    for goal in ("more than 3 months", "at least 4 months", "at least 90 days", "at least 3 years"):
        assert duration(paragraph, f"Kidney damage for {goal}.")["status"] != "supported"


@pytest.mark.parametrize("text", [
    "Medication for kidney damage lasts for 3 months.", "Follow-up for kidney damage is scheduled for 3 months.",
    "The study assessed kidney damage for 3 months.", "Another condition causes kidney damage for 6 months.",
    "Kidney damage may persist for 3 months.", "Kidney damage is treated for 3 months.",
    "Kidney damage for less than 3 months.", "Kidney damage for 3 days.",
    "Kidney damage. Symptoms persist for more than 3 months.",
    "Kidney damage. Repeat tests after 3 months.", "No kidney damage persists for more than 3 months.",
    "Risk of kidney damage persists for 3 months.", "Kidney damage in infants aged 3 months.",
    "Kidney damage is common and pain persists for 3 months.",
    "Kidney damage is monitored for 3 months.", "Kidney damage lasts up to 3 months.",
    "Kidney damage lasts 1–3 months.", "Kidney damage lasts under 3 months.",
])
def test_unrelated_duration_rejected(text):
    assert duration("<p>" + text + "</p>")["status"] != "supported"


def test_duration_does_not_migrate_to_a_different_finding():
    result = duration("<p>Headaches occur. Kidney damage persists for three months.</p>",
                      "Persistent headaches and kidney damage.")
    assert result["unsupported_claims"] == ["Persistent"]


def test_structured_duration_requires_both_blocks_in_same_group():
    intro = "<p>Example disorder requires evidence for at least three months of</p>"
    for block in ("<ul><li>kidney damage</li></ul>", "<table><tr><td>kidney damage</td></tr></table>"):
        assert duration(intro + block)["status"] == "supported"
        for pid in ("P002", "P003"):
            assert duration(intro + block, ids=[pid])["status"] != "supported"
        assert duration(intro + "<h2>Other conditions</h2>" + block)["status"] != "supported"
        assert duration(intro + "<ul><li>pain</li></ul>" + block)["status"] != "supported"


@pytest.fixture
def clinical(admin, monkeypatch):
    row = library.records()["hc011"]
    first = row["references"][0]
    state = dict(calls=[], fetched=[], pages={first: CKD, CLINICAL: CRITERIA,
        INDEX: f'<main><h1>Published articles</h1><a href="{CLINICAL}">CKD</a>'
               '<a href="https://malicious.example/ckd">Kidney</a><a href="http://127.0.0.1/ckd">CKD</a></main>'})
    monkeypatch.setenv("HEALTH_REFERENCE_DISCOVERY_INDEXES", INDEX)
    monkeypatch.delenv("HEALTH_REFERENCE_DISCOVERY_URLS", raising=False)

    def article(url, deadline):
        state["fetched"].append(url)
        if url not in state["pages"]:
            raise source.ReviewError("Missing article")
        return url, state["pages"][url].encode()

    def model(client, payload, **kwargs):
        request = json.loads(payload["messages"][1]["content"])
        targets = request["claim_targets"]
        state["calls"].append(request)
        assert "private" not in str(request)
        clinical_page = "Identify and Evaluate" in request["passages"][0]["text"]
        out = dict(relevance=finding(targets["relevance"], ["P001"]), name=finding(targets["name"], ["P001"]),
                   suggestions=[])
        if clinical_page:
            out["category"] = finding(targets["category"], [], "unknown", "insufficient_evidence")
            desc = finding(targets["description"], ["P003", "P004", "P005"], kind="semantic_equivalence")
            if state.get("miss_duration"):
                # The observed model supplied both findings but missed the shared time criterion.
                desc.update(status="indirect", evidence_type="partial_support", unsupported_claims=["C01"],
                            supported_claims=desc["supported_claims"][1:])
                for claim, pid in zip(desc["supported_claims"], ["P004", "P005"]):
                    claim["passage_ids"] = ["P003", pid]
            if state.get("limited"):
                desc.update(status="indirect", evidence_type="partial_support",
                            unsupported_claims=["C02", "C03"], supported_claims=desc["supported_claims"][:1])
            out["description"] = desc
        else:
            out["category"] = finding(targets["category"], ["P004"], kind="classification_relationship")
            out["description"] = finding(targets["description"], ["P004"], kind="semantic_equivalence")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(out)))])

    monkeypatch.setattr(source, "_request", article)
    monkeypatch.setattr(ai, "throttled_chat_completion", model)
    payload = dict(record=row, revision=library.revision(library.records()), url=first)

    def post(action="combined", code=200, **kwargs):
        r = admin.post(POST, json={**payload, "action": action, **kwargs})
        assert r.status_code == code, r.text[:250]
        return r.json
    return row, state, post


def test_combination_scope_conflicts_and_invalidation(clinical):
    row, state, post = clinical
    state["limited"] = True
    post("review")
    a = post()["assessment"]
    assert a["overall"] == "partial" and a["supported"] == 3 and a["claims_supported"] == 5
    assert a["unresolved"] == [dict(field="description", claim_id="C01", claim="Lasting")]
    assert a["sources"][0]["coverage"] == dict(status="partial", fields={})
    row["references"].append(CLINICAL)
    article = post("review", url=CLINICAL)["result"]
    assert article["overall"] == "partial"
    assert len(state["calls"][-1]["duration_candidates"]) == 2
    result = post()
    a = result["assessment"]
    assert a["overall"] == "verified" and a["contributing"] == 2 and a["claims_supported"] == 6
    original, additional = (s["coverage"] for s in a["sources"])
    assert original == dict(status="contributing", fields={"description": dict(complete=True, elsewhere={"C01": [2]})})
    assert additional["status"] == "contributing"
    assert additional["fields"]["description"] == dict(complete=True, elsewhere={"C02": [1], "C03": [1]})
    assert additional["fields"]["category"] == dict(complete=True, elsewhere={"C01": [1]})
    first, second, third = a["checks"]["description"]["claims"]
    assert first["support"][0]["passage_ids"] == ["P003", "P004", "P005"]
    assert second["support"][0]["reference_id"] != first["support"][0]["reference_id"]
    assert third["support"][0]["passage_ids"] == ["P004"]
    assert post("details")["result"]["overall"] == "partial"
    assert post("details")["result"]["checks"]["description"]["unsupported_claims"] == ["Lasting"]
    calls = len(state["calls"])
    no_change = post("revalidate", token=result["previews"]["revalidate"]["token"])
    assert no_change == dict(reused=2, failures=0, attempts=0) and len(state["calls"]) == calls
    assert post(record=dict(row, name="Edited condition"))["assessment"]["overall"] == "stale"
    assert post(record=dict(row, category="Other"))["assessment"]["overall"] == "stale"
    assert post(record=dict(row, references=row["references"][:1]))["assessment"]["overall"] == "partial"
    state["pages"][CLINICAL] = CRITERIA.replace("Identify Patients with CKD", "CKD in children")
    reviews.run(row, CLINICAL, "user-a", mode="link")
    assert post()["assessment"]["overall"] == "stale"
    assert post()["assessment"]["sources"][1]["coverage"] == dict(status="stale", fields={})
    refresh = post("revalidate", token=post()["previews"]["revalidate"]["token"])
    # A narrower population disqualifies the duration before a second opinion is requested.
    assert refresh["attempts"] == 1 and refresh["reused"] == 1
    assert "duration_candidates" not in state["calls"][-1]
    assert "Lasting" in post("details", url=CLINICAL)["result"]["checks"]["description"]["unsupported_claims"]
    assert post()["assessment"]["overall"] == "partial"
    state["limited"] = False
    state["pages"][CLINICAL] = CRITERIA.replace("kidney damage (usually a laboratory finding)", "no kidney damage")
    post("review", url=CLINICAL)
    a = post()["assessment"]
    assert a["overall"] == "conflict"
    assert a["sources"][1]["coverage"] == dict(status="conflict", fields={})
    assert not a["sources"][0]["coverage"]["fields"]
    damage = a["checks"]["description"]["claims"][1]
    assert damage["conflicts"] and damage["support"]
    assert post("statuses")["combined"][row["id"]] == "partial"


def test_single_article_and_unreviewed_reference(clinical):
    row, state, post = clinical
    row["description"] = "Kidney damage or reduced kidney function."
    post("review")
    a = post()["assessment"]
    assert a["overall"] == "verified" and a["contributing"] == 1
    assert a["sources"][0]["coverage"] == dict(status="full", fields={})
    row["references"].append(CLINICAL)
    assert post()["assessment"]["sources"][1]["coverage"] == dict(status="none", fields={})
    assert len(state["calls"]) == 1


def test_links_follow_unique_current_references_and_draft_order(clinical):
    row, state, post = clinical
    other = CLINICAL + "-other"
    state["pages"][other] = CRITERIA
    first = row["references"][0]
    row["references"].extend([CLINICAL, other])
    for url in row["references"]:
        post("review", url=url)
    a = post()["assessment"]
    assert a["sources"][0]["coverage"]["fields"]["description"]["elsewhere"] == {"C01": [2, 3]}
    row["references"] = [other, first, CLINICAL]
    a = post()["assessment"]
    assert a["sources"][1]["coverage"]["fields"]["description"]["elsewhere"] == {"C01": [1, 3]}
    row["references"] = [first]
    assert post()["assessment"]["sources"][0]["coverage"] == dict(status="partial", fields={})
    assert len(state["calls"]) == 3


def test_incomplete_reference_cannot_resolve_a_gap_in_another_card(clinical):
    row, _, post = clinical
    post("review")
    row["references"].append(CLINICAL)
    rid = post("review", url=CLINICAL)["result"]["id"]
    with reviews.database() as db:
        db.execute("UPDATE reviews SET outcome=json_set(outcome,'$.problems.category','Invalid passage') WHERE id=?", (rid,))
    a = post()["assessment"]
    assert a["overall"] == "technical"
    assert a["sources"][1]["coverage"] == dict(status="incomplete", fields={})
    assert not a["sources"][0]["coverage"]["fields"]


def test_search_and_approval_are_separate_from_publication(clinical):
    row, state, post = clinical
    post("review")
    start = post()
    token = start["previews"]["discover"]["token"]
    assert start["configured"] and not start["proposals"]
    post("discover", 400, token="old")
    assert post("discover", token=token)["attempts"] == 1
    proposal, = post()["proposals"]
    assert proposal["url"] == CLINICAL and proposal["publisher"] == "NIDDK" and proposal["source_date"] == "2016-10"
    assert set(state["fetched"]) == {row["references"][0], INDEX, CLINICAL}
    assert post()["assessment"]["overall"] == "partial"
    assert post()["assessment"]["sources"][0]["coverage"] == dict(status="partial", fields={})
    assert post("discover", token=token)["attempts"] == 0
    post("add_candidate", 409, id=proposal["id"], record=dict(row, description="Edited"))
    post("add_candidate", 409, id=123456)
    state["pages"][CLINICAL] = state["pages"][CLINICAL].replace("3 months", "4 months")
    post("add_candidate", 400, id=proposal["id"])
    state["pages"][CLINICAL] = CRITERIA
    assert post("add_candidate", id=proposal["id"]) == dict(added=True, url=CLINICAL)
    assert len(state["calls"]) == 2 and not post()["proposals"]
    post("add_candidate", 409, id=proposal["id"])
    assert library.records()[row["id"]]["references"] == row["references"]
    row["references"].append(CLINICAL)
    assert post()["assessment"]["overall"] == "verified"
    assert post("details", url=CLINICAL)["result"]["mode"] == "approved"


def test_missing_config_dismissal_and_errors(clinical, monkeypatch):
    row, state, post = clinical
    post("review")
    monkeypatch.delenv("HEALTH_REFERENCE_DISCOVERY_INDEXES")
    a = post()
    assert not a["configured"]
    post("discover", 400, token=a["previews"]["discover"]["token"])
    monkeypatch.setenv("HEALTH_REFERENCE_DISCOVERY_URLS", CLINICAL)
    post("discover", token=post()["previews"]["discover"]["token"])
    proposal = post()["proposals"][0]
    post("dismiss_candidate", id=proposal["id"])
    assert post()["proposals"] == []
    assert post("discover", token=post()["previews"]["discover"]["token"])["attempts"] == 0
    assert not post()["proposals"]
    del state["pages"][row["references"][0]]
    post("review")
    assert post()["assessment"]["overall"] == "technical"


def test_foreign_citation_cannot_complete_a_combined_review(clinical):
    row, _, post = clinical
    post("review")
    row["references"].append(CLINICAL)
    rid = post("review", url=CLINICAL)["result"]["id"]
    with reviews.database() as db:
        event = db.execute("SELECT outcome FROM reviews WHERE id=?", (rid,)).fetchone()
        report = json.loads(event["outcome"])
        report["citations"]["P003"]["source_hash"] = "obsolete"
        db.execute("UPDATE reviews SET outcome=? WHERE id=?", (json.dumps(report), rid))
    check = post()["assessment"]
    assert check["overall"] == "partial"
    assert check["sources"][1]["excluded"] and check["unresolved"][0]["claim"] == "Lasting"
    assert check["sources"][1]["coverage"]["status"] == "excluded"
    assert not check["sources"][0]["coverage"]["fields"]


def test_search_scope_privacy_and_rejection(clinical):
    row, state, post = clinical
    row["reference_details"] = {row["references"][0]: {"notes": "private note"}}
    post("review")
    token = post()["previews"]["discover"]["token"]
    assert post("discover", token=token)["attempts"] == 1
    assert post()["proposals"]
    changed = dict(row, kind=next(r["kind"] for r in library.records().values() if r["kind"] != row["kind"]))
    assert not post(record=changed)["proposals"]
    with reviews.database() as db:
        db.execute("UPDATE reviews SET finished=finished-3600 WHERE mode='discovery'")
    assert not post()["proposals"]


def test_browser_combined_review(clinical, rules_app):
    row, state, _ = clinical
    state["miss_duration"] = True
    script = Path(__file__).with_name("browser") / "reference_combined.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == [] and len(state["calls"]) == 2
    assert library.records()[row["id"]]["references"] == [row["references"][0], CLINICAL]
