"""Offline end-to-end coverage of the administrator's gap workflow."""
import json
import os
import threading
import time
from pathlib import Path

import pytest

from PushShoppingList.services import health_reference_discovery as discovery, health_reference_jobs as jobs
from test_health_reference_reviews import HTML, POST, admin, ai, library, reviews, rules_app, run_browser, source, wait_for
from test_reference_verification import crohn, URL, DETAIL, DEFINITION


def batch(post, **kwargs):
    values = dict(mode="resolve", scope="selected", selected=["hc012"])
    values.update(kwargs)
    preview = post("preview", **values)
    job = post("start", confirmed=True, token=preview["token"], **values)["batch"]
    return wait_for(job["id"])


def test_gap_resolution_keeps_candidates_separate_and_requires_approval(crohn):
    row, log, post = crohn
    original = library.revision(library.records())
    result = batch(post)
    assert result["state"] == "complete" and result["failed"] == 0, result
    assert result["calls"] == len(log["models"]) == 2
    assert result["candidates"] == result["awaiting"] == 1
    assert result["results"][0]["after"] == "partial"
    assert post()["assessment"]["overall"] == "partial"
    item, = post("queue")["items"]
    ref, = [p for p in item["proposals"] if p["kind"] == "reference"]
    assert ref["projected"] == "Verified" and ref["ready"]
    assert batch(post)["calls"] == 0
    assert post("stage", condition=row["id"], entries=[dict(id=ref["id"])])["staged"]
    stored, = post("queue")["items"]
    assert stored["changes"]["references"] == [URL, DETAIL]
    assert library.revision(library.records()) == original
    assert post()["assessment"]["overall"] == "partial"
    assert post(record=dict(row, **stored["changes"]))["assessment"]["overall"] == "verified"


def test_recover_expired_candidate_after_new_review(crohn, monkeypatch):
    row, log, post = crohn
    batch(post)
    proposal, = post()["proposals"]
    with reviews.database() as db:
        db.execute("UPDATE reviews SET finished=? WHERE id=?", (time.time()-4000, proposal["id"]))
    post("review", fresh=True)
    assert not post()["proposals"]
    item, = post("queue")["items"]
    old = next(p for p in item["proposals"] if p["kind"] == "reference")
    assert old["expired"] and not old["ready"]
    post("stage", code=400, condition=row["id"], entries=[dict(id=old["id"])])
    before = len(log["models"])
    post("refresh_candidate", condition=row["id"], id=old["id"])
    restored, = post()["proposals"]
    assert restored["id"] != old["id"] and len(log["models"]) == before
    post("dismiss_proposal", reference=True, id=restored["id"], condition=row["id"])
    assert not post()["proposals"]
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, b"<main><h1>Directory</h1></main>"))
    assert batch(post)["calls"] == 0


def test_preview_confirmation_and_limits(crohn, monkeypatch):
    row, log, post = crohn
    values = dict(mode="resolve", scope="selected", selected=[row["id"]], searches=3, attempts=1)
    p = post("preview", **values)
    assert p["total"] == 1 and p["unresolved"] == 5
    assert p["max_calls"] == p["references"] == 4
    post("start", code=400, token=p["token"], **values)
    post("start", code=400, confirmed=True, token=p["token"], **dict(values, attempts=2))
    for change in [dict(searches=4), dict(attempts=True), dict(usd=-1), dict(reuse="no")]:
        post("preview", code=400, **dict(values, **change))
    monkeypatch.setattr(ai, "estimate", lambda *args: None)
    result = batch(post, usd=1)
    assert result["state"] == "limited" and result["calls"] == 0 and not log["models"]
    monkeypatch.setattr(ai, "estimate", lambda *args: 0.8)
    result = batch(post, usd=1)
    assert result["calls"] == 1 and result["reserved"] == 0.8
    assert result["state"] == "limited" and post()["assessment"]["overall"] == "partial"


def test_disabled_search_and_stale_drafts(crohn):
    row, log, post = crohn
    result = batch(post, discover=False)
    assert result["calls"] == 1 and result["candidates"] == 0 and log["urls"] == [URL]
    payload = dict(condition=row["id"], entries=[dict(id=1, indices=[0])])
    post("stage", code=409, **payload, revision="old")
    post("stage", code=400, **dict(payload, entries=[dict(id=1, indices=[100])]))
    item, = post("queue")["items"]
    proposal, = item["proposals"]
    post("stage", condition=row["id"], entries=[dict(id=proposal["id"], indices=[s["index"] for s in proposal["fields"]])])
    approved, = post("queue")["items"]
    assert approved["changes"]["reference_details"][URL]["publisher"] == "NIDDK"
    assert not library.records()[row["id"]].get("reference_details")
    post("discard_stage", condition=row["id"])
    assert not post("queue")["items"]


def test_replay_unchanged_evidence_before_paid_calls(crohn, monkeypatch):
    row, log, post = crohn
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, DEFINITION.encode()))
    monkeypatch.setattr(ai, "VALIDATOR_REVISION", 5)
    old = post("review")["result"]
    assert post()["assessment"]["overall"] == "verified"
    monkeypatch.setattr(ai, "VALIDATOR_REVISION", 6)
    done = batch(post, evidence_only=True)
    assert done["calls"] == 0 and len(log["models"]) == 1
    with reviews.database() as db:
        replay = reviews.latest(db, row, URL)[2]
    assert replay["previous_review"] == old["id"]
    assert set(replay["rechecked_fields"]) == set(ai.CHECKS)
    assert post()["assessment"]["overall"] == "verified"
    assert batch(post, preserve=False)["calls"] == 1


def test_free_pass_never_calls_provider_for_remaining_gaps(crohn, monkeypatch):
    row, log, post = crohn
    monkeypatch.setattr(ai, "VALIDATOR_REVISION", 5)
    post("review")
    monkeypatch.setattr(ai, "VALIDATOR_REVISION", 6)
    log["models"].clear()
    log["urls"].clear()
    preview = post("preview", mode="resolve", scope="selected", selected=[row["id"]], evidence_only=True)
    assert preview["cost"] == preview["max_calls"] == preview["candidates"] == 0
    done = batch(post, evidence_only=True, discover=True, preserve=False)
    assert done["calls"] == done["failed"] == 0 and done["state"] == "complete"
    assert not log["models"] and log["urls"] == [URL]
    assert post()["assessment"]["overall"] == "partial"


def test_cancel_between_source_and_candidate(crohn, monkeypatch):
    row, log, post = crohn
    incoming, resume = threading.Event(), threading.Event()
    request = source._request

    def pause(url, deadline):
        if url == DETAIL:
            incoming.set()
            assert resume.wait(10)
        return request(url, deadline)

    monkeypatch.setattr(source, "_request", pause)
    values = dict(mode="resolve", scope="selected", selected=[row["id"]])
    p = post("preview", **values)
    job = post("start", confirmed=True, token=p["token"], **values)["batch"]
    try:
        assert incoming.wait(10)
        post("cancel", job=job["id"])
    finally:
        resume.set()
    assert wait_for(job["id"])["state"] == "cancelled"
    assert post()["assessment"]["overall"] == "partial" and len(log["models"]) == 1
    assert not post()["proposals"]


@pytest.fixture
def with_description(crohn, monkeypatch):
    original = ai.throttled_chat_completion
    proposed = "A chronic disease that causes inflammation in the digestive tract."
    request = source._request

    def article(url, deadline):
        destination, html = request(url, deadline)
        if url == URL:
            html = html.replace(b"causes inflammation", b"is a chronic disease that causes inflammation")
            html = html.replace(b"</main>", """<p>Experts aren't sure what causes Crohn’s disease.</p>
                <p>Doctors typically do not use a single test to diagnose Crohn’s disease.</p></main>""".encode())
        return destination, html

    def suggest(client, payload, **kwargs):
        response = original(client, payload, **kwargs)
        message = response.choices[0].message
        output = json.loads(message.content)
        output["suggestions"] = [dict(field="description", value=proposed, passage_ids=["P002"], relation="update")]
        message.content = json.dumps(output)
        return response

    monkeypatch.setattr(source, "_request", article)
    monkeypatch.setattr(ai, "throttled_chat_completion", suggest)
    return (*crohn, proposed)


def test_accept_all_checks_definitions_even_when_other_sections_mention_the_name(with_description):
    row, log, post, proposed = with_description
    batch(post)
    item, = post("queue")["items"]
    ref, = [p for p in item["proposals"] if p["kind"] == "reference"]
    edit, = [p for p in item["proposals"] if p["kind"] == "edit"]
    field, = [s for s in edit["fields"] if s["field"] == "description"]
    entries = [dict(id=ref["id"]), dict(id=edit["id"], indices=[field["index"]], defer_others=True)]
    result = post("stage", condition=row["id"], entries=entries, bulk=True)
    assert result["staged"] and not result.get("skipped")
    draft, = post("queue")["items"]
    assert draft["changes"] == dict(description=proposed, references=[URL, DETAIL])
    assert library.records()[row["id"]] == row


def contradict_definition(monkeypatch):
    request = source._request

    def article(url, deadline):
        destination, html = request(url, deadline)
        if url == URL:
            html = html.replace(b"</main>", b"<p>This condition is not a disease.</p></main>")
        return destination, html

    monkeypatch.setattr(source, "_request", article)


def test_accept_all_skips_only_conflicting_fields(with_description, monkeypatch):
    row, log, post, proposed = with_description
    contradict_definition(monkeypatch)
    batch(post)
    item, = post("queue")["items"]
    ref, = [p for p in item["proposals"] if p["kind"] == "reference"]
    edit, = [p for p in item["proposals"] if p["kind"] == "edit"]
    field, = [s for s in edit["fields"] if s["field"] == "description"]
    selection = dict(id=edit["id"], indices=[field["index"]])
    entries = [dict(id=ref["id"]), selection]
    post("stage", condition=row["id"], entries=entries, code=400)
    result = post("stage", condition=row["id"], entries=[selection], bulk=True)
    assert not result["staged"] and result["skipped"]
    assert not post("queue")["items"][0]["changes"]
    result = post("stage", condition=row["id"], entries=entries, bulk=True)
    assert result["staged"] and "P006" in result["skipped"][0]
    assert post("queue")["items"][0]["changes"] == dict(references=[URL, DETAIL])
    assert library.records()[row["id"]] == row


def test_suggest_description_on_request_and_stage_without_publishing(with_description):
    row, log, post, proposed = with_description
    assert batch(post, discover=False, descriptions=False)["descriptions"] == 0
    done = batch(post, discover=False, descriptions=True)
    assert done["calls"] == done["descriptions"] == 1, done
    assert batch(post, discover=False)["calls"] == 0
    edit, = post("queue")["items"][0]["proposals"]
    item, = [s for s in edit["fields"] if s["field"] == "description"]
    assert item["current"] == row["description"] and item["value"] == proposed and item["changed"]
    post("stage", condition=row["id"], entries=[dict(id=edit["id"], indices=[item["index"]])])
    approved, = post("queue")["items"]
    assert approved["changes"]["description"] == proposed
    assert library.records()[row["id"]]["description"] != proposed


def test_accept_filtered_metadata_defers_other_fields(with_description):
    row, log, post, proposed = with_description
    batch(post, discover=False)
    edit, = post("queue")["items"][0]["proposals"]
    indices = [field["index"] for field in edit["fields"] if field["field"] in source.FIELDS]
    selected = dict(id=edit["id"], indices=indices, defer_others=True)
    post("stage", condition=row["id"], entries=[selected])
    draft, = post("queue")["items"]
    assert set(draft["changes"]) == {"reference_details"}
    saved, _ = library.update(dict(row, **draft["changes"]), library.revision(library.records()))
    remaining, = post("queue")["items"][0]["proposals"]
    field, = remaining["fields"]
    assert field["field"] == "description" and field["value"] == proposed
    post("stage", condition=row["id"], entries=[selected], code=400)
    post("stage", condition=row["id"], entries=[dict(id=edit["id"], indices=[field["index"]])])
    assert post("queue")["items"][0]["changes"] == {"description": proposed}
    with reviews.database() as db:
        decision = reviews._actionable(db, saved, URL)["decision"]
    assert decision["accepted"] == indices + [field["index"]] and not decision["rejected"]
    assert library.records()[row["id"]]["description"] == row["description"]


@pytest.mark.parametrize("trigger", ["Egg", "Peanut", "Tree Nut", "Milk", "Soy", "Sesame", "Wheat", "Fish", "Shellfish"])
def test_food_list_does_not_name_a_condition(trigger):
    row = dict(name=trigger+" Allergy", aliases=[], abbreviations=[], description="An immune reaction to "+trigger+" proteins.")
    html = f"<main><h1>Food Allergies</h1><p>Major food allergens include {trigger}, fruit and grains.</p></main>"
    page = source.extract(URL, html.encode())
    for field in ("name", "description"):
        assert ai.evidence.assess(field, "supported", row, page["passages"], page)["status"] != "supported"


@pytest.mark.parametrize("heading", ["Checking your browser - reCAPTCHA", "Verify you are human", "Just a moment"])
def test_blocked_pages_are_not_articles(heading):
    with pytest.raises(source.ReviewError):
        source.extract(URL, f"<main><h1>{heading}</h1></main>".encode())


def test_directory_fallback_uses_article_only_and_reuses_links(crohn, monkeypatch):
    row, log, post = crohn
    directory = "https://medlineplus.gov/all_healthtopics.html"
    links = f'<main><h1>Topics</h1><a href="{DETAIL}">Crohn’s Disease</a></main>'

    def request(url, deadline):
        log["urls"].append(url)
        return url, {directory: links, DETAIL: DEFINITION}[url].encode()

    monkeypatch.setattr(source, "_request", request)
    context = dict(refresh=[], linked=[], urls=[], indexes=[], index_links={}, assessment=post()["assessment"])
    for _ in range(2):
        pages, failures = discovery._search(row, context)
        assert failures == 0 and [p["url"] for p in pages] == [DETAIL]
    assert log["urls"] == [directory, DETAIL, DETAIL]
    nav = source.extract(URL, links.replace("Crohn’s Disease", "Crohn’s Disease " * 15).encode())
    assert ai.review(row, nav, "admin", "test")["attempts"] == 0 and not log["models"]


@pytest.mark.parametrize("subject,phrase,ok", [
    ("Example", "repeated pain in your abdomen and changes in your bowel movements, which may be mild", True),
    ("Example", "abdominal pain and changes in bowel habits", True),
    ("Example", "abdominal pain or changes in bowel habits", False),
    ("Example", "abdominal pain and no changes in bowel habits", False),
    ("Example", "abdominal pain and changes in bowel habits in children", False),
    ("Another illness", "abdominal pain and changes in bowel habits", False),
])
def test_symptom_equivalence(subject, phrase, ok):
    row = dict(name="Example", description="Involving abdominal pain and changes in bowel habits.", aliases=[], abbreviations=[])
    page = source.extract(URL, f"<main><h1>Example</h1><p>{subject} is a group of symptoms that occur together, including {phrase}.</p></main>".encode())
    finding = ai.evidence.assess("description", "supported", row, page["passages"], page)
    assert (finding["status"] == "supported") == ok


def test_browser_gap_approval(crohn, rules_app):
    script = Path(__file__).with_name("browser") / "reference_gaps.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
    assert library.records()["hc012"]["references"] == [URL, DETAIL]


@pytest.fixture
def draft_queue(admin, monkeypatch):
    rows, catalog = library.admin_catalog()
    urls = {rows[k]["references"][0]: rows[k]["name"] for k in ("hc005", "hc013", "hc014")}
    monkeypatch.setattr(source, "_request", lambda url, t: (url, HTML.replace(b"Celiac Disease", urls[url].encode())))
    for rid in ("hc005", "hc013", "hc014"):
        reviews.run(rows[rid], rows[rid]["references"][0], "user-a", mode="metadata")
    for item in jobs.handle("queue", {}, "user-a")["items"]:
        if item["id"] == "hc005":
            continue
        edit, = item["proposals"]
        entry = dict(id=edit["id"], indices=[s["index"] for s in edit["fields"]])
        jobs.handle("stage", dict(revision=catalog["revision"], condition=item["id"], entries=[entry]), "user-a")
    info = jobs.handle("queue", {}, "user-a")
    assert sum(bool(i["changes"]) for i in info["items"]) == 2
    return dict(action="save_drafts", confirmed=True, draft_revision=info["draft_revision"],
                **{k: catalog[k] for k in ("revision", "category_revision", "kind_revision")})


def test_save_drafts_uses_confirmed_actor_snapshot_and_keeps_pending_proposals(draft_queue, admin):
    before = library.records()
    assert admin.post(POST, json=dict(draft_queue, confirmed=False)).status_code == 400
    for field in ("revision", "category_revision", "kind_revision", "draft_revision"):
        assert admin.post(POST, json=dict(draft_queue, **{field: "old"})).status_code == 409
    with pytest.raises(library.StaleLibrary):
        jobs.handle("save_drafts", draft_queue, "another-admin")
    assert library.records() == before
    response = admin.post(POST, json=draft_queue)
    assert response.status_code == 200
    after = library.records()
    assert response.json["revision"] == library.revision(after)
    assert {r["id"] for r in response.json["records"]} == {"hc013", "hc014"}
    for rid in ("hc013", "hc014"):
        row = after[rid]
        details = row["reference_details"][row["references"][0]]
        assert details["title"] == row["name"] and details["publisher"] == "NIDDK"
        assert details["source_date"] == "2020-10"
    assert after["hc005"] == before["hc005"]
    item, = jobs.handle("queue", {}, "user-a")["items"]
    assert item["id"] == "hc005" and item["proposals"] and not item["changes"]
    assert admin.post(POST, json=draft_queue).status_code == 409
    with reviews.database() as db:
        assert not db.execute("SELECT 1 FROM review_drafts").fetchone()


def test_discard_since_preview_invalidates_draft_save(draft_queue, admin):
    before = library.records()
    jobs.handle("discard_stage", dict(condition="hc013", revision=draft_queue["revision"]), "user-a")
    assert admin.post(POST, json=draft_queue).status_code == 409
    assert library.records() == before
    assert [i["id"] for i in jobs.handle("queue", {}, "user-a")["items"] if i["changes"]] == ["hc014"]


def test_conflicting_drafts_roll_back_together(draft_queue, admin):
    before = library.records()
    with reviews.database() as db:
        db.execute("UPDATE review_drafts SET changes=?", (json.dumps({"aliases": ["Same alias"]}),))
    info = jobs.handle("queue", {}, "user-a")
    response = admin.post(POST, json=dict(draft_queue, draft_revision=info["draft_revision"]))
    assert response.status_code == 400 and "Already used" in response.json["error"]
    assert library.records() == before
    assert jobs.handle("queue", {}, "user-a")["draft_revision"] == info["draft_revision"]


def test_browser_save_approved_drafts(draft_queue, rules_app):
    script = Path(__file__).with_name("browser") / "reference_gaps.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens": os.getenv("RULES_QA"), "saveDrafts": True})
    assert result["errors"] == []
    rows = library.records()
    assert rows["hc013"]["reference_details"] and rows["hc014"]["reference_details"]
    assert not rows["hc005"].get("reference_details")


@pytest.mark.parametrize("conflict", [False, True])
def test_browser_accept_all(with_description, rules_app, monkeypatch, conflict):
    row, log, post, _ = with_description
    if conflict:
        contradict_definition(monkeypatch)
    batch(post)
    records = library.records()
    celiac = next(r for r in records.values() if r["name"] == "Celiac Disease")
    url = celiac["references"][0]
    request = source._request
    monkeypatch.setattr(source, "_request", lambda u, t: (u, HTML) if u == url else request(u, t))
    reviews.run(celiac, url, "user-a", mode="metadata")
    script = Path(__file__).with_name("browser") / "reference_gaps.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens": os.getenv("RULES_QA"), "bulk": True, "conflict": conflict})
    assert result["errors"] == []
    drafts = {item["id"]: item["changes"] for item in post("queue")["items"]}
    assert drafts[celiac["id"]]["reference_details"][url]["publisher"] == "NIDDK"
    if conflict:
        assert "description" not in drafts[row["id"]]
        assert drafts[row["id"]]["reference_details"][URL]["publisher"] == "NIDDK"
    else:
        assert drafts[row["id"]]["description"] == "Administrator edit for review."
    assert drafts[row["id"]]["references"] == [URL, DETAIL]
    assert library.records() == records
