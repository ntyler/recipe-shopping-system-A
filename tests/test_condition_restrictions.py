"""Admin-only restrictions with isolated storage, HTTPS, model and browser fixtures."""
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PushShoppingList.services import condition_ingredients as matches, recipe_master_data_service as master
from PushShoppingList.services import condition_dietary_evidence as dietary

from PushShoppingList.services import condition_restrictions as food, condition_restriction_review as review
from test_health_reference_reviews import (admin, ai, API, HTML, library, POST, reviews, rules_app,
                                           run_browser, sign_in, source, wait_for)

URL = API + "/restrictions"
CID = "hc005"
SENTENCE = "Avoid sample grain."
ARTICLE = HTML.replace(b"</main>", b"<p>Avoid sample grain.</p><p>Limit sample spice.</p>"
                                  b"<p>Sample sugar occurs in this article.</p></main>")


def get(client):
    result = client.get(URL)
    assert result.status_code == 200 and result.cache_control.no_store
    return result.json


def act(client, action, status=200, **params):
    result = client.post(URL, json=dict({"revision": get(client)["revision"], "action":action}, **params))
    assert result.status_code == status, result.data
    return result.json


def save(client, cid, items, status=200):
    rows = library.records()
    r = client.post(API, json=dict(record=rows[cid], revision=library.revision(rows),
                                   food_edit=dict(revision=get(client)["revision"], links=items)))
    assert r.status_code == status, r.data


def public(client):
    return next(r for r in client.get(API).json["records"] if r["id"] == CID).get("restrictions", [])


def test_access_and_independent_links(admin, rules_app):
    user = rules_app.test_client()
    sign_in(user, "user-b")
    assert user.get(URL).status_code == user.post(URL, json={"action":"definition"}).status_code == 403
    rows = library.records()
    d, = act(admin, "definition", name="Example seed", terms=["sample seed"])["definitions"].values()
    act(admin, "definition", name="  EXAMPLE-seed", status=400)
    act(admin, "definition", name="Duplicate", terms=["Test", "test"], status=400)
    entry = dict(id=d["id"], type="Review", approved=True, status="Verified", proof={"pid":"fake"})
    save(admin, CID, [entry, entry], 400)
    save(admin, CID, [dict(entry, id="no definition")], 400)
    save(admin, CID, [entry])
    save(admin, "hc001", [dict(entry, type="Avoid")])
    assert library.records() == rows
    assert get(admin)["links"][CID][0]["status"] == food.UNREVIEWED
    assert not public(user)
    save(admin, CID, [])
    updated = act(admin, "definition", name="Example grain", id=d["id"], archived=True)
    assert updated["links"]["hc001"][0]["id"] == d["id"]
    assert not updated["links"][CID]
    save(admin, CID, [entry], 400)
    act(admin, "definition", name="Example grain", id=d["id"], archived=False)
    save(admin, CID, [entry])
    act(admin, "definition", revision=updated["revision"], status=409, name="Outdated")
    library.change_category(dict(action="add", name="Example group", **library.admin_catalog()[1]))
    assert get(admin)["links"][CID][0]["id"] == d["id"]


def finding(name="sample grain", kind="Avoid", text=SENTENCE, pid="P004", verdict="supported"):
    return dict(name=name, type=kind, explanation=text, pid=pid, verdict=verdict)


@pytest.fixture
def article(admin, monkeypatch):
    row = library.records()[CID]
    url = row["references"][0]
    library.update(dict(row, reference_details={url:dict(reviewed_at="2025-01-01", notes="private notes")}),
                   library.revision(library.records()))
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, ARTICLE))
    monkeypatch.setattr(ai, "estimate", lambda model, inputs=6500, outputs=1100: 0.1)
    items = [finding(), finding("sample spice", "Limit", "Limit sample spice.", "P005")]

    def fake(client, payload, **kwargs):
        assert "private notes" not in str(payload)
        assert payload["response_format"]["json_schema"]["strict"]
        assert payload["model"] == "mock-model"
        msg = SimpleNamespace(content=json.dumps({"restrictions":items}))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(ai, "throttled_chat_completion", fake)
    return items


def run(client, scope="all", **options):
    params = dict(mode="restrictions", scope=scope, **options)
    preview = client.post(POST, json=dict(params, action="preview")).json
    assert preview["conditions"] == preview["max_calls"] == 1 and preview["cost"] == 0.1, preview
    start = dict(params, action="start", token=preview["token"])
    assert client.post(POST, json=start).status_code == 400
    result = client.post(POST, json=dict(start, confirmed=True))
    assert result.status_code == 200, result.data
    return wait_for(result.json["batch"]["id"])


def test_preview_without_administrator_reviews(admin):
    params = dict(mode="restrictions", scope="selected", selected=[CID])
    preview = admin.post(POST, json=dict(params, action="preview")).json
    assert preview["total"] == preview["max_calls"] == 0
    assert preview["unreviewed"] == {CID: len(library.records()[CID]["references"])}
    assert preview["skipped"] == preview["unreviewed"][CID]
    start = dict(params, action="start", token=preview["token"], confirmed=True)
    assert admin.post(POST, json=start).status_code == 400


@pytest.mark.parametrize("action,closed", [("kept", "saved"), ("unsupported", "dismissed"), ("duplicate", "dismissed")])
def test_ai_decisions_survive_identical_source_review(admin, article, action, closed):
    assert run(admin, "food_missing")["suggestions"] == 2
    _, overrides, categories, kinds, data = library._read(with_food=True)
    item = next(iter(data["proposals"].values()))
    decision = dict(action=action, reason="Reviewed the source and the existing links.")
    item.update(closed=closed, closed_by="user-a", closed_at=food.now(), ai_resolution=decision)
    library._write(overrides, categories, kinds, data)
    assert run(admin, "food_missing", skip_recent=False)["suggestions"] == 1
    view = get(admin)
    assert len(view["queue"]) == 1 and view["queue"][0]["name"] != item["name"]
    assert next(p for p in view["history"] if p["id"] == item["id"])["ai_resolution"] == decision
    assert not public(admin)


@pytest.mark.parametrize("change", [
    {"condition": "hc002"}, {"source_hash": "v2"}, {"type": "Limit"}, {"verdict": food.WAITING},
    {"passage": "New evidence"}, {"guidance": {"passage": "New guidance"}},
    {"conflict_evidence": {"passage": "New conflicting evidence"}}, {"target": "Nutrient"},
])
def test_ai_decision_does_not_hide_revised_evidence(change):
    proposal = dict(name="sample grain", condition=CID, type="Avoid", target="Ingredient",
                    verdict=food.MISSING, passage=SENTENCE, source_hash="v1", topic="current", url="article")
    prior = dict(proposal, closed="saved", ai_resolution=dict(action="kept"))
    assert food.already_reviewed(prior, dict(proposal, name="Sample grains"))
    assert not food.already_reviewed(prior, dict(proposal, **change))


def test_approval_and_invalidation(admin, article, monkeypatch):
    before = library.records()
    assert run(admin, "food_missing")["suggestions"] == 2
    view = get(admin)
    assert not view["definitions"] and not view["links"][CID]
    assert all(p["eligible"] for p in view["queue"]), view
    p = view["queue"][0]
    act(admin, "edit", id=p["id"], name=p["name"], type=p["type"], explanation="Invented.", status=400)
    act(admin, "edit", id=p["id"], name=p["name"], type=p["type"], explanation=p["explanation"])
    act(admin, "stage_all", status=400)
    act(admin, "stage_all", confirmed=True)
    assert all(p["draft"] for p in get(admin)["queue"])
    assert not public(admin)
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, HTML))
    act(admin, "publish_all", confirmed=True, status=400)
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, ARTICLE))
    published = act(admin, "publish_all", confirmed=True)
    assert not published["queue"] and len(public(admin)) == 2
    assert {rec["food_id"] for rec in public(admin)} == {link["id"] for link in published["links"][CID]}
    assert library.records() == before
    assert all(l["status"] == food.VERIFIED for l in published["links"][CID])
    assert "private notes" not in str(public(admin))
    first, second = published["links"][CID]
    save(admin, CID, [dict(first, type="Review"), second])
    assert len(public(admin)) == 1
    act(admin, "definition", name="New restriction", id=second["id"])
    assert not public(admin)
    assert get(admin)["links"][CID][1]["status"] == food.STALE
    assert run(admin, "food_stale")["calls"] == 1


def test_budget_citations_and_conflicts(admin, article):
    result = run(admin, usd=0.01)
    assert result["state"] == "limited" and not result["calls"] and not get(admin)["queue"]
    article[0]["pid"] = "P444"
    mixed = run(admin)
    assert mixed["partial"] == 1 and mixed["failed"] == 0
    assert mixed["results"][0]["rejected"][0]["name"] == "sample grain"
    assert [p["name"] for p in get(admin)["queue"]] == ["sample spice"]
    article[:] = [finding(), finding(), finding("sample sugar", "Avoid", "Sample sugar occurs in this article.", "P006")]
    assert run(admin)["suggestions"] == 3
    assert sum(item["eligible"] for item in get(admin)["queue"]) == 1
    article.append(finding(verdict="conflict"))
    assert run(admin)["suggestions"] == 4
    view = get(admin)
    assert {p["status"] for p in view["queue"]} == {food.CONFLICT, food.MISSING}
    act(admin, "stage_all", confirmed=True, status=400)
    act(admin, "dismiss", id=view["queue"][0]["id"])
    assert len(get(admin)["queue"]) == 3


@pytest.mark.parametrize("field", ["passage", "explanation"])
def test_manual_citation_uses_saved_source_and_no_ai(admin, article, monkeypatch, field):
    monkeypatch.setattr(ai, "_request", lambda *args, **kwargs: pytest.fail("Unexpected AI charge"))
    d, = act(admin, "definition", name="Sample grain")["definitions"].values()
    row = library.records()[CID]
    link = dict(id=d["id"], type="Avoid", url=row["references"][0], explanation="Invented sentence.")
    save(admin, CID, [link])
    act(admin, "check_saved", condition=CID, id=d["id"], status=400)
    save(admin, CID, [dict(link, **{field:SENTENCE})])
    if field == "passage":
        assert get(admin)["links"][CID][0]["explanation"] == link["explanation"]
    suggestion, = act(admin, "check_saved", condition=CID, id=d["id"])["queue"]
    assert suggestion["eligible"] and suggestion["current"]["id"] == d["id"]
    assert not public(admin)
    act(admin, "stage", id=suggestion["id"])
    act(admin, "publish", id=suggestion["id"])
    assert len(public(admin)) == 1
    act(admin, "definition", name=d["name"], id=d["id"], archived=True)
    assert not public(admin)
    assert get(admin)["links"][CID][0]["status"] == food.STALE


def test_two_sources_and_duplicate_drafts(admin, article):
    row = library.records()[CID]
    url = "https://medlineplus.gov/example"
    row["references"].append(url)
    row["reference_details"][url] = dict(reviewed_at="2025-01-01")
    library.update(row, library.revision(library.records()))
    d, = act(admin, "definition", name="Sample grain")["definitions"].values()
    save(admin, CID, [dict(id=d["id"], type="Avoid")])
    params = dict(mode="restrictions", scope="food_validate")
    preview = admin.post(POST, json=dict(params, action="preview")).json
    assert preview["max_calls"] == 2
    result = admin.post(POST, json=dict(params, action="start", token=preview["token"], confirmed=True))
    batch = wait_for(result.json["batch"]["id"])
    assert batch["suggestions"] == 2 and not batch["errors"]
    queued = act(admin, "stage_all", confirmed=True)["queue"]
    assert sum(item["draft"] for item in queued) == 1
    act(admin, "publish_all", confirmed=True)
    assert len(public(admin)) == 1


def test_shared_suggestion_published_in_separate_drafts(admin, article, monkeypatch):
    second = library.records()["hc001"]
    url = second["references"][0]
    library.update(dict(second, reference_details={url:dict(reviewed_at="2025-05-01")}),
                   library.revision(library.records()))
    monkeypatch.setattr(source, "_request", lambda u, deadline: (
        u, ARTICLE.replace(b"Celiac Disease", second["name"].encode()) if u == url else ARTICLE))
    article[:] = [finding()]
    for cid in (CID, second["id"]):
        assert run(admin, "selected", selected=[cid])["suggestions"] == 1
    first, other = act(admin, "stage_all", confirmed=True)["queue"]
    remaining, = act(admin, "publish", id=first["id"])["queue"]
    assert remaining["id"] == other["id"] and remaining["eligible"]
    result = act(admin, "publish", id=other["id"])
    assert len(result["definitions"]) == 1
    assert result["links"][CID][0]["id"] == result["links"][second["id"]][0]["id"]


@pytest.mark.parametrize("sentence,expected", [
    ("Avoid sample grain.", food.WAITING), ("Do not avoid sample grain.", food.CONFLICT),
    ("Some people may avoid sample grain.", food.MISSING), ("Avoid sample grain oil.", food.MISSING),
    ("Limit sample grain.", food.MISSING), ("Avoid salt and eat sample grain.", food.MISSING),
    ("It is a myth that you should avoid sample grain.", food.MISSING),
    ("Should you avoid sample grain?", food.MISSING),
    ("Children should avoid sample grain.", food.MISSING)])
def test_grounding(sentence, expected):
    row = library.records()[CID]
    assert review.evidence(row, "sample grain", "Avoid", sentence, sentence, row["name"]) == expected


def test_browser_expand_condition_lists(admin, rules_app):
    for name in ("Sample grain", "Sample fruit", "Sample spice", "Sample seed"):
        catalog = act(admin, "definition", name=name)
    links = [dict(id=key, type="Review") for key in catalog["definitions"]]
    save(admin, CID, links)
    save(admin, "hc012", links[:3])
    save(admin, "hc024", links[:3])
    before = get(admin)["revision"]
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "expansion":True})
    assert result["errors"] == []
    assert get(admin)["revision"] == before


def test_browser_restrictions(admin, article, rules_app, inventory):
    article.append(finding("sample sugar", "Avoid", "Sample sugar occurs in this article.", "P006"))
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens":os.getenv("RULES_QA")})
    assert result["errors"] == []


def batch(admin, **kwargs):
    body = dict(dict(mode="restrictions", scope="selected", selected=[CID]), **kwargs)
    preview = admin.post(POST, json=dict(body, action="preview")).json
    result = admin.post(POST, json=dict(body, action="start", confirmed=True, token=preview["token"]))
    assert result.status_code == 200, result.data
    return wait_for(result.json["batch"]["id"])


@pytest.fixture
def general_ideas(admin, article, monkeypatch):
    monkeypatch.setattr(source, "fetch", lambda *a, **k:pytest.fail("General AI must not fetch references"))
    article[:] = [dict(name="Sample grain", type="Avoid", target="Allergen", explanation="Possible allergen."),
                  dict(name="Sample spice", type="Review", target="Ingredient", explanation="Tolerance varies.")]
    return article


def test_general_ai_no_reference_needed_and_no_publication(admin, general_ideas, monkeypatch):
    calls = []
    complete = ai.throttled_chat_completion
    def capture(client, payload, **kwargs):
        calls.append(json.loads(payload["messages"][1]["content"]))
        return complete(client, payload, **kwargs)
    monkeypatch.setattr(ai, "throttled_chat_completion", capture)
    selected = ["hc022","hc025"]
    result = batch(admin, general=True, selected=selected)
    assert result["calls"] == 2 and result["suggestions"] == 4 and result["general"]
    assert calls == [dict(condition=library.records()[cid]["name"], type=library.records()[cid]["kind"]) for cid in selected]
    view = get(admin)
    assert all(p["general"] and not p["eligible"] and p["can_save_ai"] for p in view["queue"])
    ids = [p["id"] for p in view["queue"]]
    for action in ("accept_all","publish_all","review_flag_all","revalidate_all"):
        act(admin, action, ids=ids, confirmed=True, status=400)
    act(admin,"edit",id=ids[0],status=400)
    act(admin,"save_ai_all",confirmed=True,status=400)
    act(admin,"save_ai",id=ids[0],status=400)
    result = act(admin,"save_ai_all",ids=ids[:2],confirmed=True,approved=True,proof={"pid":"fake"})
    assert result["summary"]["saved"] == 2 and len(result["queue"]) == 2
    assert all(not link["approved"] and not link["url"] and not link["passage"]
               and "proof" not in link and "Unverified" in link["status"] for link in result["links"]["hc022"])
    rows, *_, stored = library._read(with_food=True)
    assert not food.recommendations(rows, stored)
    assert not food.catalog(rows, stored, "different-admin")["queue"]
    dismissed = act(admin, "dismiss_ai", id=ids[2], confirmed=True)
    assert len(dismissed["queue"]) == 1
    assert batch(admin, general=True, selected=selected)["suggestions"] == 0
    assert len(get(admin)["queue"]) == 1


def test_general_ai_rejects_invalid_or_invented_evidence_and_preserves_existing(admin, general_ideas):
    act(admin, "definition", name="Sample grain", terms=["Sample grain"])
    rid = next(iter(get(admin)["definitions"]))
    save(admin, CID, [dict(id=rid, type="Limit")])
    before = get(admin)["links"][CID]
    spice = general_ideas[1]
    general_ideas.extend([spice, dict(spice, name="Medicine", type="Invalid"),
                          dict(spice, name="Other", url="https://fake.test"),dict(spice, name="30 mg sodium"),
                          dict(spice, name="Prescription drugs")])
    result = batch(admin, general=True)
    assert result["suggestions"] == 1 and result["partial"] == 1
    p, = get(admin)["queue"]
    assert p["name"] == "Sample spice" and get(admin)["links"][CID] == before
    definitions = act(admin, "definition", name=p["name"])["definitions"]
    other = next(d["id"] for d in definitions.values() if d["name"] == p["name"])
    save(admin, CID, [*before, dict(id=other, type="Limit")])
    act(admin, "save_ai", id=p["id"], confirmed=True, status=400)
    view = get(admin)
    assert view["links"][CID][-1]["type"] == "Limit"
    assert not view["queue"]
    linked, = view["history"]
    assert linked["closed"] == "linked" and linked["linked_id"] == other
    assert linked["id"] == p["id"] and not linked.get("ai_approved")
    assert not public(admin)


def test_general_ai_missing_scope_and_budget(admin, general_ideas):
    def preview(**kw):
        return admin.post(POST, json=dict(action="preview", mode="restrictions", general=True, **kw))
    first = preview(scope="food_missing").json
    assert first["total"] == first["max_calls"] == len([r for r in library.records().values() if r["active"]])
    assert first["attached"] == first["discovery"] == 0
    assert preview(scope="food_insufficient").status_code == 400
    assert batch(admin, general=True, usd=0.01)["calls"] == 0
    assert not get(admin)["queue"]
    batch(admin, general=True)
    assert preview(scope="food_missing").json["max_calls"] == first["total"]-1
    act(admin, "save_ai", id=get(admin)["queue"][0]["id"], confirmed=True)
    assert preview(scope="food_missing").json["max_calls"] == first["total"]-1
    assert not public(admin)
    general_ideas.clear()
    assert batch(admin, general=True, selected=["hc022"])["suggestions"] == 0


def test_browser_general_ai(admin, general_ideas, rules_app, inventory):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "general":True})
    assert result["errors"] == []
    assert not public(admin)


@pytest.mark.parametrize("food_name,action", [
    ("sample grain", "Remove sample grain from your diet."),
    ("sample grain", "If you have celiac disease, you will need to remove foods and drinks that contain sample grain from your diet."),
    ("sample grain", "Do not consume sample grain."),
    ("sample grain", "Follow a diet free of sample grain."),
    ("sample grain", "Follow a sample grain-free diet.")])
def test_equivalent_exclusions(food_name, action):
    assert review.evidence(library.records()[CID], food_name, "Avoid", action, action, "Celiac disease") == food.WAITING


def test_selected_three_conditions_four_sources(admin, article, monkeypatch):
    """Replicate the reported scope with isolated articles and model responses."""
    pages, selected = {}, []
    for row in library.records().values():
        if not row["name"].startswith(("Chronic Kidney", "Crohn", "Celiac")):
            continue
        selected.append(row["id"])
        if row["name"].startswith("Chronic Kidney"):
            row["references"].append("https://medlineplus.gov/fixture")
            text = b"Depending on disease stage, you may need to limit sample grain."
        elif row["name"].startswith("Crohn"):
            text = b"Sample grain is a topic of this article."
        else:
            text = b"If you have celiac disease, remove sample grain from your diet."
        for url in row["references"]:
            row.setdefault("reference_details", {})[url] = dict(reviewed_at="2025-05-01")
            pages[url] = ARTICLE.replace(b"Celiac Disease", row["name"].encode()).replace(SENTENCE.encode(), text)
        library.update(row, library.revision(library.records()))

    def response(client, payload, **kwargs):
        query = json.loads(payload["messages"][1]["content"])
        if query["condition"].startswith("Crohn"):
            findings = []
        elif query["condition"].startswith("Celiac"):
            findings = [finding(), finding(pid="P888")]
        else:
            findings = [finding(kind="Review")]
        msg = SimpleNamespace(content=json.dumps({"restrictions":findings}))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(source, "_request", lambda url, deadline:(url,pages[url]))
    monkeypatch.setattr(ai, "throttled_chat_completion", response)
    result = batch(admin, selected=selected)
    assert len(selected) == 3 and result["calls"] == 4
    assert (result["completed"],result["partial"],result["failed"]) == (3,1,0), result
    assert sum(p["eligible"] for p in get(admin)["queue"]) == 2
    assert not public(admin)


@pytest.mark.parametrize("phrase,expected", [
    ("Avoid sample starch, sample flour, and sample grain.", food.WAITING),
    ("Avoid sample starch and choose sample grain.", food.MISSING),
    ("Avoid sample grain-free bread.", food.MISSING),
    ("If you have another condition, avoid sample grain.", food.MISSING)])
def test_scoped_lists_and_context(phrase, expected):
    row = library.records()[CID]
    assert review.evidence(row, "sample grain", "Avoid", phrase, row["name"]+". "+phrase, "Nutrition") == expected


def test_restrictions_in_a_treatment_goal_keep_their_scope():
    row = library.records()[CID]
    sentence = ("Prevent future flares, for example by: Making lifestyle changes such as "
                "losing weight, limiting sample grain, and avoiding sample spice.")
    assert dietary._instruction(sentence, "sample grain") == "Limit"
    assert dietary._instruction(sentence, "sample spice") == "Avoid"
    assert dietary._instruction(sentence, "weight") is None
    assert dietary._instruction("A study of limiting sample grain.", "sample grain") is None
    assert dietary._instruction("Limit sample grain and increase sample spice.", "sample spice") is None
    assert dietary.evidence(row, "sample grain", "Limit", sentence, sentence, row["name"]) == food.MISSING
    assert dietary.evidence(row, "sample grain", "Review", sentence, sentence, row["name"]) == food.WAITING
    assert dietary.evidence(row, "sample grain", "Review", sentence, "Do not "+sentence, row["name"]) == food.CONFLICT


def test_browser_evidence_blocks_ai_idea(admin, article, monkeypatch, rules_app):
    article[:] = [dict(name="Sample grain", type="Limit", target="Ingredient group", explanation="Initial idea.")]
    batch(admin, general=True)
    sentence = "Prevent future flares, for example by: Making lifestyle changes such as limiting sample grain."
    body = ARTICLE.replace(SENTENCE.encode(), sentence.encode())
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, body))
    article[:] = [finding(kind="Limit", text=sentence), finding("sample spice", "Limit", "Limit sample spice.", "P005")]
    batch(admin)
    evidence = next(p for p in get(admin)["queue"] if not p.get("general") and p["name"] == "sample grain")
    act(admin, "save_draft", id=evidence["id"])
    _, overrides, categories, kinds, stored = library._read(with_food=True)
    idea, = stored["general_suggestions"].values()
    idea.update(ai_check=dict(decision="Revise", reason="Check category.", revision=dict(
        type="Limit", target="Food category", explanation="Proposed revision.")),
        revision_check=dict(decision="Revise", reason="Check classification.", revision=dict(
        type="Review", target="Ingredient group", explanation="Different revision.")))
    library._write(overrides, categories, kinds, stored)
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "related":True})
    assert result["errors"] == []
    view = get(admin)
    assert not view["links"][CID] and not public(admin)
    updated = next(p for p in view["queue"] if p["id"] == evidence["id"])
    assert updated["eligible"] and updated["type"] == "Review" and not updated["approved_draft"]
    assert any(p.get("general") and not p["can_save_ai"] for p in view["queue"])
    accepted = act(admin, "accept", id=evidence["id"], confirmed=True)
    assert [p["name"] for p in accepted["queue"]] == ["sample spice"]
    assert any(p["id"] == idea["id"] and p["closed"] == "linked" for p in accepted["history"])
    assert accepted["links"][CID][0]["type"] == "Review"


def test_multi_passage_independent_failures(admin, article, monkeypatch):
    quote = "If you have celiac disease, remove foods and drinks that contain sample grain from your diet."
    body = ARTICLE.replace(SENTENCE.encode(), quote.encode())
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, body))
    article[:] = [dict(name="foods and drinks that contain sample grain", type="Avoid", target="Allergen",
                      explanation="Skip this ingredient.", passage_ids=["P004","P005"], verdict="supported"),
                  finding("diet"), finding(pid="P999")]
    result = batch(admin)
    assert len(result["results"][0]["rejected"]) == 2 and result["partial"] == 1
    suggestion, = get(admin)["queue"]
    assert suggestion["eligible"] and suggestion["explanation"] == quote
    assert suggestion["name"] == "sample grain" and len(suggestion["citations"]) == 2
    assert suggestion["target"] == "Allergen"
    article[:] = [finding()]
    assert batch(admin, scope="food_retry", job=result["id"])["completed"] == 1


def test_non_dietary_results_are_not_failed_restrictions(admin, article, monkeypatch):
    body = ARTICLE.replace(b"</main>", b"<p>Try a healthy, well-balanced diet.</p>"
                           b"<p>Talk about nonsteroidal anti-inflammatory drugs (NSAIDs).</p>"
                           b"<p>Your doctor may recommend eating more fruits and vegetables.</p></main>")
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, body))
    article[:] = [finding("healthy, well-balanced diet", pid="P007"),
                  finding("nonsteroidal anti-inflammatory drugs", pid="P008"), finding("NSAIDs", pid="P008"),
                  finding("fruits and vegetables", pid="P009")]
    result = batch(admin)
    assert result["completed"] == 1 and not result["failed"] and not result["partial"], result
    assert not result["results"][0]["rejected"] and not get(admin)["queue"]
    article.append(finding())
    result = batch(admin)
    assert result["completed"] == 1 and result["suggestions"] == 1
    assert get(admin)["queue"][0]["name"] == "sample grain"


def test_quantity_conditions_and_diet_plans(admin, article, monkeypatch):
    assert dietary.clean_name("sample spice to 50 mg per day") == "sample spice"
    body = ARTICLE.replace(SENTENCE.encode(), b"Depending on your disease stage, you may need to limit sample grain.")
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, body))
    article[:] = [finding(kind="Limit")]
    batch(admin)
    assert not get(admin)["queue"][0]["eligible"]
    article[:] = [finding(kind="Review")]
    batch(admin)
    proposal, = get(admin)["queue"]
    assert proposal["eligible"] and "Depending" in proposal["qualification"]


def test_discovery_and_partial_publish(admin, article, monkeypatch):
    root = library.records()[CID]["references"][0]
    extra = root+"/eating-diet-nutrition"
    original = ARTICLE.replace(b"</main>", f'<a href="{extra}">Foods to avoid</a></main>'.encode())
    extra_body = ARTICLE.replace(b"sample grain", b"sample flour").replace(b"</main>", b"<p>Diet advice</p></main>")
    def request(url, deadline):
        return url, extra_body if url == extra else original
    monkeypatch.setattr(source, "_request", request)
    def answer(data, *args, **kwargs):
        return dict(restrictions=[finding("sample flour" if "sample flour" in str(data) else "sample grain")])
    monkeypatch.setattr(ai, "_request", answer)
    result = batch(admin, discover=True)
    assert sum(r["discovered"] for r in result["results"]) == 1, result
    assert not public(admin)
    assert len(act(admin, "stage_all", confirmed=True)["queue"]) == 2
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, extra_body if url==extra else HTML))
    saved = act(admin, "publish_all", confirmed=True)
    assert len(saved["skipped"]) == 1
    assert public(admin)[0]["url"] == extra
    assert extra not in library.records()[CID]["references"]


@pytest.mark.parametrize("status", ["verified", "enhanced"])
def test_ai_verified_without_setting_review_date(admin, article, status):
    row = library.records()[CID]
    library.update(dict(row,reference_details={}),library.revision(library.records()))
    row = library.records()[CID]
    url = row["references"][0]
    now = time.time()
    page = source.fetch(url)
    result = dict(accessible=True, overall=status, content_status="supported",
                  checks={k:dict(status="supported") for k in ai.CHECKS},
                  version=ai.VERSION, validator_revision=ai.VALIDATOR_REVISION, destination=url, status="ai",
                  reference_id=library.revision(url), source_hash=page["source_hash"])
    with reviews.database() as db:
        db.execute("""INSERT INTO reviews(condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome)
                      VALUES (?,?,?,?,?,?,?,?,?)""",(CID,url,reviews.condition_hash(row),reviews.snapshot(row,url),
                                                    "user-a","manual",now,now,json.dumps(result)))
    assert batch(admin, admin_sources=False)["suggestions"] == 2
    assert library.records()[CID] == row and not public(admin)
    act(admin, "stage_all", confirmed=True)
    act(admin, "publish_all", confirmed=True)
    assert len(public(admin)) == 2
    assert library.records()[CID] == row


@pytest.fixture
def inventory(admin):
    with master.recipe_master_connection(user_id="user-a") as db:
        master.ensure_ingredient_store_sections_for_user(db,"user-a")
        for name in ("Sample grain","Sample grain oil","Test spice","Sample grains","Private item"):
            iid = db.execute("""INSERT INTO ingredients(user_id,name,normalized_name,created_at,updated_at)
                              VALUES (?,?,?,?,?)""",("user-b" if name=="Private item" else "user-a",name,
                                                      name.lower(),"2025-01-01","2025-01-01")).lastrowid
            if name == "Test spice":
                db.execute("""INSERT INTO ingredient_aliases
                    (user_id,ingredient_id,alias_name,normalized_alias,created_at,updated_at) VALUES (?,?,?,?,?,?)""",
                    ("user-a",iid,"sample spice","sample spice","2025-01-01","2025-01-01"))


@pytest.mark.parametrize("match,derivatives,expected", [
    (False, False, set()),
    (True, False, {"Sample grain", "Sample grains", "Test spice"}),
    (True, True, {"Sample grain", "Sample grains", "Test spice", "Sample grain oil"}),
])
def test_general_ai_save_keeps_requested_local_matches(admin, general_ideas, inventory, match, derivatives, expected):
    batch(admin, general=True, match=match, derivatives=derivatives)
    ids = [p["id"] for p in get(admin)["queue"]]
    view = act(admin, "save_ai_all", ids=ids, confirmed=True, match=not match, derivatives=not derivatives)
    assert {m["name"] for m in view["matches"]} == expected
    assert get(admin)["matches"] == view["matches"]
    assert not any(m["bulk"] or m["eligible"] for m in view["matches"])
    assert not food.handle({"action":"list"}, "user-b")["matches"] and not public(admin)
    if expected:
        m = view["matches"][0]
        act(admin, "match_approve", condition=CID, restriction=m["restriction"], ingredient=m["ingredient"],
            ingredient_revision=view["ingredient_revision"], status=400)


@pytest.mark.parametrize("name", ["Sample grain", "Test spice", "Sample grain oil"])
def test_private_match_survives_rescan_without_approval(admin, general_ideas, inventory, name):
    batch(admin, general=True, match=True, derivatives=True)
    ids = [p["id"] for p in get(admin)["queue"]]
    view = act(admin, "save_ai_all", ids=ids, confirmed=True)
    target = next(m for m in view["matches"] if m["name"] == name)
    params = dict(condition=CID, restriction=target["restriction"], ingredient=target["ingredient"],
                  ingredient_revision=view["ingredient_revision"])
    assert target["pending"] and target["can_keep"]
    kept = act(admin, "match_keep", ai_reason="untrusted", approved=True, **params)
    private, = [m for m in kept["matches"] if not m["pending"]]
    assert private["status"] == matches.ADMIN_ONLY and not private["ai_reason"]
    assert not private["eligible"] and not private["bulk"]
    assert kept["links"] == view["links"] and not public(admin)
    assert not food.handle({"action":"list"}, "user-b")["matches"]
    rows, _, _, _, stored = library._read(with_food=True)
    assert not matches.reverse(rows, stored, "user-a")
    assert not any("name" in m for g in stored["matches"]["user-a"].values() for m in g.values())
    assert act(admin, "match_scan", **params)["matches"] == kept["matches"]
    act(admin, "match_approve", status=400, **params)
    act(admin, "match_all", status=400, confirmed=True, ingredient_revision=view["ingredient_revision"])
    reopened = act(admin, "match_reopen", **params)
    assert reopened["matches"] == view["matches"]
    act(admin, "match_reopen", status=400, **params)


def test_recheck_only_current_stale_match_before_approval(admin, article, inventory):
    batch(admin, derivatives=True)
    view = act(admin, "accept_all", confirmed=True)
    target = next(m for m in view["matches"] if m["name"] == "Sample grain")
    params = dict(condition=CID, restriction=target["restriction"], ingredient=target["ingredient"],
                  ingredient_revision=view["ingredient_revision"])
    act(admin, "match_keep", status=400, **params)
    act(admin, "match_refresh", status=400, **params)
    with master.recipe_master_connection(user_id="user-a") as db:
        db.execute("UPDATE ingredients SET form='whole' WHERE user_id='user-a'")
    act(admin, "match_refresh", status=409, **params)
    stale = get(admin)
    assert all(m["pending"] and m["can_refresh"] for m in stale["matches"])
    params["ingredient_revision"] = stale["ingredient_revision"]
    act(admin, "match_keep", status=400, **params)
    act(admin, "match_approve", status=400, **params)
    refreshed = act(admin, "match_refresh", **params)
    assert len(refreshed["matches"]) == len(view["matches"])
    assert all(m["pending"] for m in refreshed["matches"])
    assert [m["name"] for m in refreshed["matches"] if m["eligible"]] == ["Sample grain"]
    result = act(admin, "match_approve", **params)
    assert [m["name"] for m in result["matches"] if not m["pending"]] == ["Sample grain"]
    assert result["links"] == view["links"]
    with master.recipe_master_connection(user_id="user-a") as db:
        db.execute("UPDATE ingredients SET name='Different target' WHERE name='Sample grain'")
    params["ingredient_revision"] = get(admin)["ingredient_revision"]
    act(admin, "match_refresh", status=400, **params)


def test_already_linked_ideas_are_scoped_and_preserved(admin, general_ideas):
    general_ideas[0]["name"] = "Sample grains"
    batch(admin, general=True, selected=[CID, "hc001"])
    d, = act(admin, "definition", name="sample grain")["definitions"].values()
    save(admin, CID, [dict(id=d["id"], type="Review")])
    view = get(admin)
    linked, = view["history"]
    assert linked["closed"] == "linked" and linked["linked_id"] == d["id"]
    assert linked["condition"] == CID and linked["name"] == "Sample grains"
    assert len(view["queue"]) == 3 and not food.handle({"action":"list"}, "user-b")["history"]
    assert view["links"][CID][0]["type"] == "Review"
    act(admin, "dismiss_ai", id=linked["id"], confirmed=True, status=400)
    save(admin, CID, [])
    assert len(get(admin)["queue"]) == 4 and not get(admin)["history"]


def test_scoped_matches_and_invalidation(admin, article, inventory):
    result = batch(admin, derivatives=True)
    assert result["results"][0]["matches"] == 4
    act(admin,"stage_all",confirmed=True)
    view = act(admin,"publish_all",confirmed=True)
    assert {m["status"] for m in view["matches"]} == {matches.EXACT,matches.ALIAS,matches.SUGGESTED}
    assert "Private item" not in str(view)
    approved = act(admin,"match_all",ingredient_revision=view["ingredient_revision"],confirmed=True)
    assert sum(m["status"] == matches.VERIFIED for m in approved["matches"]) == 2
    m = next(m for m in approved["matches"] if m["name"] == "Sample grain oil")
    act(admin,"match_approve",condition=CID, restriction=m["restriction"], ingredient=m["ingredient"],
        ingredient_revision=approved["ingredient_revision"],status=400)
    assert not food.handle({"action":"list"},"user-b")["matches"]
    assert b"ingredient-health" in admin.get("/admin/master-data/ingredients?search=Sample+grain",follow_redirects=True).data
    with master.recipe_master_connection(user_id="user-a") as db:
        db.execute("UPDATE ingredients SET name='Different target' WHERE name='Sample grain'")
    updated = get(admin)
    assert sum(m["status"] == food.STALE for m in updated["matches"]) == 1
    assert len(public(admin)) == 2
    act(admin,"match_all",ingredient_revision=approved["ingredient_revision"], confirmed=True,status=409)
    assert batch(admin,scope="food_matches")["calls"] == 0


def test_named_derivative_needs_separate_confirmation(admin, article, inventory, monkeypatch):
    exact = b"Avoid sample grain and sample grain oil."
    body = ARTICLE.replace(SENTENCE.encode(), exact)
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, body))
    article[:] = [finding()]
    batch(admin, derivatives=True)
    act(admin, "stage_all", confirmed=True)
    saved = act(admin, "publish_all", confirmed=True)
    query = dict(ingredient_revision=saved["ingredient_revision"], confirmed=True)
    result = act(admin, "match_all", **query)
    oil = next(m for m in result["matches"] if m["name"] == "Sample grain oil")
    assert oil["eligible"] and not oil["bulk"] and oil["evidence"] == exact.decode()
    view = act(admin, "match_approve", condition=CID, restriction=oil["restriction"],
               ingredient=oil["ingredient"], **query)
    assert sum(m["status"] == matches.VERIFIED for m in view["matches"]) == 2
    assert "Sample grain oil" not in public(admin)[0]["terms"]
    assert admin.post(POST, json=dict(action="preview", mode="restrictions",
                                     scope="food_validate", skip_verified=True)).json["max_calls"] == 0


def test_ambiguous_alias_never_bulk_approved(admin, inventory):
    items = matches.index("user-a")
    found = matches.suggest(dict(name="Sample grain",terms=["sample spice"]), items)
    assert sum(m["kind"] == matches.AMBIGUOUS for m in found) == 2


@pytest.mark.parametrize("label,name", [
    ("Limit sodium intake", "sodium"), ("Foods containing peanuts", "peanuts"),
    ("foods and drinks that contain gluten", "gluten"), ("Avoid sample grain", "sample grain")
])
def test_normalized_food_names(label, name):
    assert dietary.clean_name(label) == name


def test_revalidate_legacy_without_network_or_ai(admin, article, monkeypatch):
    trigger = "The disease is triggered by eating foods containing gluten."
    instruction = "If you have celiac disease, you will need to remove foods and drinks that contain gluten from your diet."
    filler = "".join(f"<p>Background {n}.</p>" for n in range(7))
    body = ARTICLE.replace(SENTENCE.encode(), (trigger+"</p>"+filler+"<p>"+instruction).encode())
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url,body))
    article[:] = [finding("gluten", text=trigger), finding("gluten", text=instruction, pid="P012")]
    batch(admin)
    first, second = get(admin)["queue"]
    assert first["eligible"] and first["pid"] == "P012" and first["original"]["pid"] == "P004"
    assert first["explanation"] == instruction and second["duplicate"]
    rows, changes, categories, kinds, saved = library._read(with_food=True)
    url = first["url"]
    # Simulate the legacy storage format, which saved only a single passage per proposal.
    saved["sources"][CID][url].pop("blocks")
    for i, proposal in enumerate(saved["proposals"].values()):
        proposal.pop("citations")
        proposal.pop("target")
        proposal.update(verdict=food.MISSING, explanation=instruction if i else trigger,
                        passage=instruction if i else trigger, pid="P012" if i else "P004",
                        name="foods and drinks that contain gluten" if i else "gluten")
    library._write(changes, categories, kinds, saved)
    with monkeypatch.context() as patch:
        patch.setattr(source, "fetch", lambda *a, **k:pytest.fail("No external request during revalidation"))
        patch.setattr(ai, "_request", lambda *a, **k:pytest.fail("No AI calls during revalidation"))
        view = act(admin, "revalidate_all", confirmed=True)
        assert view["summary"]["changed"] == 2
        assert not public(admin) and not view["definitions"]
        ready, duplicate = view["queue"]
        assert ready["id"] == first["id"] and ready["eligible"] and ready["pid"] == "P012"
        assert duplicate["duplicate"] and not duplicate["eligible"]
        assert act(admin, "revalidate_all", confirmed=True)["summary"]["changed"] == 0
    result = act(admin,"accept_all",confirmed=True)
    assert len(result["history"]) == len(public(admin)) == 1
    assert public(admin)[0]["explanation"] == instruction


def test_private_drafts_and_scoped_accept(admin, article):
    article.append(finding("sample sugar", "Avoid", "Sample sugar occurs in this article.", "P006"))
    batch(admin)
    before = get(admin)
    a,b,weak = [p["id"] for p in before["queue"]]
    act(admin,"accept",id=a,status=400)
    act(admin,"accept",id=weak,confirmed=True,status=400)
    act(admin,"save_all",ids=[a,weak],confirmed=True,status=200)
    act(admin,"accept_all",revision=before["revision"],confirmed=True,status=409)
    assert not public(admin)
    other = food.catalog(library.records(),library._read(with_food=True)[-1],"another-admin")
    assert [p["id"] for p in other["queue"]] == [b]
    act(admin,"publish",id=a,status=400)
    act(admin,"publish_all",confirmed=True,status=400)
    act(admin,"stage",id=weak,status=400)
    act(admin,"stage",id=a)
    result = act(admin,"publish_all",confirmed=True)
    assert result["summary"]["saved"] == 1
    act(admin,"accept_all",ids=[b,b],confirmed=True,status=400)
    result = act(admin,"accept_all",ids=[b,weak],confirmed=True)
    assert result["summary"]["saved"] == 1 and len(public(admin)) == 2
    left, = result["queue"]
    assert left["draft"] and not left["approved_draft"] and left["blocked_reason"]
    result = act(admin,"dismiss",id=weak)
    assert not result["queue"] and len(result["history"]) == 3
    assert "draft_by" not in str(result["history"])
    batch(admin)
    assert not any(p["id"] == weak or p["name"] == "sample sugar" for p in get(admin)["queue"])


def test_resolve_selected_draft_with_direct_discovered_guidance(admin, article, monkeypatch):
    article[:] = [finding("sample sugar",text="Sample sugar occurs in this article.",pid="P006"),
                  finding("sample grain",kind="Limit")]
    root = library.records()[CID]["references"][0]
    extra = root + "/eating-diet-nutrition"
    original = ARTICLE.replace(b"</main>", f'<a href="{extra}">Diet</a></main>'.encode())
    stronger = ARTICLE.replace(b"Sample sugar occurs in this article.", b"Avoid sample sugar.")
    monkeypatch.setattr(source,"_request",lambda url, deadline:(url,stronger if url == extra else original))
    batch(admin)
    p,q = get(admin)["queue"]
    assert not p["eligible"] and not q["eligible"]
    act(admin,"save_draft",id=p["id"])
    body = dict(scope="food_insufficient", proposal_ids=[p["id"]], admin_sources=False)
    preview = admin.post(POST,json=dict(mode="restrictions",action="preview",**body)).json
    assert preview["targeted"] == 1 and preview["discovery"] and preview["conditions"] == 1
    monkeypatch.setattr(ai,"_request",lambda *a, **k:pytest.fail("Direct guidance can be checked locally"))
    result = batch(admin, **body)
    assert result["suggestions"] == 1 and result["calls"] == 0, result
    ready, other = get(admin)["queue"]
    assert ready["id"] == p["id"] and ready["eligible"] and ready["draft"]
    assert not ready["approved_draft"] and ready["url"] == extra and ready["pid"] == "P006"
    assert other == q and not public(admin)
    assert extra not in library.records()[CID]["references"]
    assert act(admin,"accept",id=p["id"],confirmed=True)["summary"]["saved"] == 1


def test_adjacent_exception_and_conflict_survive_recheck(admin, article, monkeypatch):
    body = ARTICLE.replace(SENTENCE.encode(), b"Avoid sample grain.</p><p>Except during stage two.")
    monkeypatch.setattr(source,"_request",lambda url, deadline:(url,body))
    article[:] = [finding()]
    batch(admin)
    checked = act(admin,"revalidate_all",confirmed=True)
    first, = checked["queue"]
    assert not first["eligible"] and "Except during stage" in first["qualification"]
    assert first["can_draft"] and first["can_resolve"]
    act(admin,"accept_all",confirmed=True,status=400)
    article[:] = [finding(verdict="conflict")]
    batch(admin)
    conflict, = get(admin)["queue"]
    assert not conflict["can_recheck"] and not conflict["can_draft"]
    act(admin,"save_draft",id=conflict["id"],status=400)
    assert not public(admin)


def test_targeted_approval_skips_changed_evidence_and_stale_drafts(admin, article, monkeypatch):
    batch(admin)
    first, second = get(admin)["queue"]
    # Simulate a legacy accepted draft with a mismatched passage, but the same page hash.
    rows, changes, categories, kinds, saved = library._read(with_food=True)
    proposal = saved["proposals"][second["id"]]
    proposal["passage"] = "A different passage."
    library._write(changes, categories, kinds, saved)
    view = act(admin, "accept_all", confirmed=True)
    assert view["summary"]["saved"] == 1 and len(view["skipped"]) == 1
    assert view["links"][CID][0]["type"] == first["type"]
    assert len(view["queue"]) == 1
    row = rows[CID]
    library.update(dict(row, aliases=["Different name"]), library.revision(rows))
    stale, = get(admin)["queue"]
    assert stale["status"] == food.STALE and not stale["eligible"]
    for action in ("save_draft", "accept", "revalidate"):
        act(admin, action, id=stale["id"], confirmed=True, status=400)


def test_resolver_keeps_target_scope_and_uses_adjacent_article_context(admin, article, monkeypatch):
    article[:] = [finding("sample sugar", text="Sample sugar occurs in this article.", pid="P006")]
    root = library.records()[CID]["references"][0]
    extra = "https://medlineplus.gov/example"
    row = library.records()[CID]
    row["references"].append(extra)
    row["reference_details"][extra] = dict(reviewed_at="2025-01-01")
    library.update(row, library.revision(library.records()))
    batch(admin)
    p = get(admin)["queue"][0]
    stronger = ARTICLE.replace(b"Celiac Disease", b"Nutrition").replace(
        b"Sample sugar occurs in this article.", b"Nutrition for celiac disease.</p><p>Avoid sample sugar.")
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url, stronger if url == extra else ARTICLE))
    calls = []

    def answer(data, *args, **kwargs):
        assert data["targets"] == ["sample sugar"]
        calls.append(data["title"])
        if "Nutrition" in data["title"]:
            return dict(restrictions=[dict(name="sample sugar", type="Avoid", target="Ingredient",
                        explanation="Avoid sample sugar.", passage_ids=["P006","P007"], verdict="supported")])
        return dict(restrictions=[])

    monkeypatch.setattr(ai, "_request", answer)
    result = batch(admin, scope="food_insufficient", proposal_ids=[p["id"]])
    assert result["suggestions"] == 1 and calls, result
    ready = next(i for i in get(admin)["queue"] if i["id"] == p["id"])
    assert ready["eligible"] and ready["url"] == extra and len(ready["citations"]) == 2
    assert not public(admin)


@pytest.fixture
def discussion_queue(admin, article, monkeypatch):
    warning = "Eating foods such as sample grain, sample spice or sample sugar may worsen celiac disease."
    intro = "Talk with your health care team about"
    body = ARTICLE.replace(SENTENCE.encode(), (warning + " " + intro + "</p><ul>"
        "<li>what foods to limit or avoid</li><li>any supplements you take</li></ul><p>Other topics.").encode())
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, body))
    article[:] = [dict(finding(text=warning), passage_ids=["P004","P005"])]
    batch(admin)
    draft, = act(admin, "save_all", confirmed=True)["queue"]
    return draft


def test_discussion_flag_requires_consent_and_save(admin, discussion_queue):
    p = discussion_queue
    assert p["review_option"] and not p["eligible"] and p["draft"]
    checked, = act(admin, "revalidate_all", confirmed=True)["queue"]
    assert checked["type"] == "Avoid" and checked["rechecked"] and not checked["eligible"]
    act(admin, "accept_all", confirmed=True, status=400)
    act(admin, "review_flag", id=p["id"], status=400)
    draft, = act(admin, "review_flag", id=p["id"], confirmed=True)["queue"]
    assert draft["type"] == "Review" and draft["eligible"] and draft["draft"]
    assert not draft["approved_draft"] and not public(admin)
    assert draft["original"]["type"] == "Avoid"
    act(admin, "publish_all", confirmed=True, status=400)
    act(admin, "accept", id=p["id"], confirmed=True)
    item, = public(admin)
    assert item["type"] == "Review" and "health care team" in item["qualification"]


def test_resolver_distinguishes_review_option_from_conflict(admin, discussion_queue, article):
    p = discussion_queue
    rows, _, _, _, saved = library._read(with_food=True)
    task = dict(url=p["url"], targets=[p["name"]],
                baseline=library.revision([food.definitions(saved), food.links(saved, CID)]),
                resolve_ids={p["id"]:library.revision(saved["proposals"][p["id"]])})
    proposal = saved["proposals"][p["id"]]
    page = source.fetch(p["url"])
    for verdict in ("supported", "conflict"):
        output = {"restrictions":[dict(article[0], type="Review", verdict=verdict)]}
        result = review.store_results(task, rows[CID], page, output, "mock", proposal["draft_by"])
        assert not result["rejected"]
        item, = get(admin)["queue"]
        if verdict == "supported":
            assert item["status"] == food.MISSING and item["review_option"]
            assert item["type"] == "Avoid" and not item["eligible"]
        else:
            assert item["status"] == food.CONFLICT and not item["review_option"]
            assert "Edit Suggestion" not in item["blocked_reason"]
            act(admin, "review_flag_all", ids=[p["id"]], confirmed=True, status=400)


def test_old_overlapping_conflict_requires_individual_edit(admin, discussion_queue):
    _, changes, categories, kinds, saved = library._read(with_food=True)
    p = saved["proposals"][discussion_queue["id"]]
    overlap = {k:p[k] for k in ("url", "pid", "passage")}
    p.update(verdict=food.CONFLICT, conflict_evidence=overlap)
    library._write(changes, categories, kinds, saved)
    item, = get(admin)["queue"]
    assert "Edit Suggestion" in item["blocked_reason"] and not item["review_option"]
    act(admin, "review_flag_all", ids=[item["id"]], confirmed=True, status=400)
    edited, = act(admin, "edit", id=item["id"], name=item["name"], type="Review",
                  explanation=item["explanation"])["queue"]
    assert edited["eligible"] and "conflict_evidence" not in edited
    assert edited["original"]["conflict_evidence"] == overlap and not public(admin)


@pytest.fixture
def bulk_discussions(admin, article, monkeypatch):
    warning = "Eating foods such as sample grain, sample spice or sample sugar may worsen celiac disease."
    body = HTML.replace(b"</main>", (f"<p>{warning} Talk with your doctor about what foods to limit or avoid.</p>"
                                    "<p>Sample seed is mentioned.</p></main>").encode())
    monkeypatch.setattr(source, "_request", lambda url, deadline: (url, body))
    article[:] = [finding(name, text=warning) for name in ("sample grain", "sample spice", "sample sugar")]
    article.append(finding("sample seed", text="Sample seed is mentioned.", pid="P005", verdict="conflict"))
    batch(admin)
    return act(admin, "save_all", confirmed=True)["queue"]


def test_bulk_review_flags_are_scoped_private_and_confirmed(admin, bulk_discussions):
    first, second, untouched, conflict = bulk_discussions
    ids = [i["id"] for i in (first, second, conflict)]
    act(admin, "review_flag_all", ids=ids, status=400)
    act(admin, "review_flag_all", confirmed=True, status=400)
    act(admin, "review_flag_all", ids=ids, confirmed=True, revision="old", status=409)
    assert get(admin)["queue"] == bulk_discussions
    result = act(admin, "review_flag_all", ids=ids, confirmed=True, type="Avoid", approved=True)
    assert result["summary"]["changed"] == 2 and result["summary"]["saved"] == 0
    a, b, c, d = result["queue"]
    assert c == untouched and d == conflict
    assert all(p["type"] == "Review" and p["draft"] and p["eligible"] and
               not p["approved_draft"] and p["original"]["type"] == "Avoid" for p in (a,b))
    assert not public(admin)
    act(admin, "publish_all", confirmed=True, status=400)
    assert act(admin, "accept_all", ids=ids, confirmed=True)["summary"]["saved"] == 2
    assert [p["type"] for p in public(admin)] == ["Review", "Review"]


def test_browser_bulk_review_drafts(admin, bulk_discussions, rules_app):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "bulk":True})
    assert result["errors"] == []


def test_browser_discussion_draft(admin, discussion_queue, rules_app):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "discussion":True})
    assert result["errors"] == []


@pytest.mark.parametrize("sentence,followup", [
    ("Eating foods such as sample grain may worsen celiac disease.", ""),
    ("Eating foods such as sample grain may worsen a different illness.", "Talk with your doctor about what foods to limit or avoid"),
    ("Eating foods such as sample grain oil may worsen celiac disease.", "Talk with your doctor about what foods to limit or avoid"),
    ("Eating foods such as sample grain may worsen celiac disease.", "Talk with your doctor about your medicines."),
    ("Your doctor may recommend sample grain.", ""),
    ("This article mentions sample grain.", "Talk with your doctor about what foods to limit or avoid"),
])
def test_no_review_flag_for_unrelated_discussion(admin, sentence, followup):
    row = library.records()[CID]
    assert dietary.evidence(row, "sample grain", "Review", sentence, sentence+" "+followup, row["name"]) == food.MISSING


def test_review_list_uses_governing_text_not_sibling_bullets(admin, article, monkeypatch):
    body = ARTICLE.replace(SENTENCE.encode(), b"Talk with your health care team about</p>"
        b"<ul><li>what other foods to limit or avoid</li><li>any supplements you take</li>"
        b"<li>any sample grain you consume</li></ul><p>Other topics.")
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url,body))
    article[:] = [dict(finding(kind="Review"), passage_ids=["P004","P005","P007"])]
    batch(admin)
    current, = get(admin)["queue"]
    assert current["eligible"] and current["type"] == "Review"
    assert current["explanation"] == "Talk with your health care team about any sample grain you consume"
    act(admin, "accept_all", confirmed=True)
    assert public(admin)[0]["type"] == "Review"


def test_heading_recovery_requires_real_body_and_valid_ids(admin, article, monkeypatch):
    body = ARTICLE.replace(SENTENCE.encode(), b"Article intro.</p><h2>Dietary guidance</h2><p>Avoid sample grain.")
    monkeypatch.setattr(source, "_request", lambda url, deadline:(url,body))
    article[:] = [dict(finding(), passage_ids=ids) for ids in (
        ["P005","P006"], ["P005"], ["P001","P006"], ["P999","P006"])]
    results = batch(admin)
    assert len(results["results"][0]["rejected"]) == 3
    proposal, = get(admin)["queue"]
    assert proposal["eligible"] and proposal["pid"] == "P006"
    act(admin, "accept_all", confirmed=True)
    assert public(admin)[0]["type"] == "Avoid"


def test_professional_monitoring_cannot_become_avoidance(admin):
    row = library.records()[CID]
    sentence = "Advise patients on regulating fluid intake."
    for kind in food.TYPES:
        status = dietary.evidence(row, "fluid", kind, sentence, sentence, row["name"])
        assert status == (food.WAITING if kind == "Review" else food.MISSING)
    with pytest.raises(ValueError, match="medicine"):
        dietary.clean_name("cough syrups")
