"""Admin-only restrictions with isolated storage, HTTPS, model and browser fixtures."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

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
    assert run(admin)["failed"] and not get(admin)["queue"]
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


def test_manual_citation_uses_saved_source_and_no_ai(admin, article, monkeypatch):
    monkeypatch.setattr(ai, "_request", lambda *args, **kwargs: pytest.fail("Unexpected AI charge"))
    d, = act(admin, "definition", name="Sample grain")["definitions"].values()
    row = library.records()[CID]
    link = dict(id=d["id"], type="Avoid", url=row["references"][0], explanation="Invented sentence.")
    save(admin, CID, [link])
    act(admin, "check_saved", condition=CID, id=d["id"], status=400)
    save(admin, CID, [dict(link, explanation=SENTENCE)])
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


def test_browser_restrictions(admin, article, rules_app):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens":os.getenv("RULES_QA")})
    assert result["errors"] == []
