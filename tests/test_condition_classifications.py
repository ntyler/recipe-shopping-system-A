"""Reclassification runs only against a temporary library, fake provider and mock articles."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_condition_restrictions import (CID, POST, URL, act, admin, ai, article, batch, food, get, library,
                                         public, rules_app, run, run_browser, save, sign_in)
from PushShoppingList.services import condition_classifications as classes
from PushShoppingList.services import health_reference_jobs as jobs


def preview(client, scope="selected", **options):
    payload = dict(action="preview", mode="restrictions", selected=[CID], scope=scope, classify=True)
    return client.post(POST, json=dict(payload, **options))


@pytest.fixture
def classifier(admin, article, monkeypatch):
    state = SimpleNamespace(calls=[], change=lambda data: None)
    original = ai.throttled_chat_completion

    def fake(client, payload, **kwargs):
        schema = payload["response_format"]["json_schema"]
        if schema["name"] != "food_classifications":
            return original(client, payload, **kwargs)
        assert schema["strict"] and schema["schema"] == classes.SCHEMA
        data = json.loads(payload["messages"][1]["content"])
        assert "private notes" not in str(data) and "user-a" not in str(data) and "https:" not in str(data)
        state.calls.append(data)
        items = []
        for item in data["restrictions"]:
            items.append(dict(restrictionId=item["restrictionId"], recommendedRestrictionType="Limit",
                              recommendedTargetType="Nutrient", associationAppropriate=True,
                              recommendation="Reclassify", confidence="Medium", conditional=False,
                              educationalExplanation="The amount matters for this condition.",
                              classificationReason="Moderation better describes the proposed guidance.",
                              requiresAdditionalEvidence=True))
        result = dict(conditionId=data["conditionId"], conditionName=data["conditionName"], restrictions=items)
        state.change(result)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])

    monkeypatch.setattr(ai, "throttled_chat_completion", fake)
    return state


@pytest.fixture
def saved(admin):
    for name in ("Sample grain", "Sample spice"):
        view = act(admin, "definition", name=name)
    entries = [dict(id=d["id"], type="Review", explanation="Tolerance varies by person.")
               for d in view["definitions"].values()]
    save(admin, CID, entries)
    save(admin, "hc001", entries[:1])
    return entries


def test_classification_batch_and_approval(admin, classifier, saved, rules_app):
    user = rules_app.test_client()
    sign_in(user, "user-b")
    assert preview(user).status_code == user.post(URL, json={"action":"class_bulk"}).status_code == 403
    assert preview(admin, "class_existing").json["associations"] == 3
    assert preview(admin, "class_ai").json["total"] == 0
    assert preview(admin, "class_missing").json["total"] == 0
    assert preview(admin, "class_individual").json["conditions"] == 2
    assert preview(admin, "class_unverified").json["max_calls"] == 2
    assert preview(admin, "class_suspect").json["total"] == 0
    assert preview(admin, "food_missing").status_code == 400
    assert preview(admin, general=True).status_code == preview(admin, removals="true").status_code == 400
    info = preview(admin).json
    assert info["associations"] == 2 and info["max_calls"] == 1 and info["cost"] == 0.1
    assert not classifier.calls
    assert batch(admin, classify=True, usd=0.01)["state"] == "limited" and not classifier.calls
    before = get(admin)
    result = batch(admin, classify=True)
    assert result["classify"] and result["suggestions"] == 2 and result["calls"] == 1
    assert jobs.progress(result["id"], actor="other") is None
    view = get(admin)
    assert before["links"] == view["links"] and not public(user)
    rows, *_, stored = library._read(with_food=True)
    assert not food.catalog(rows, stored, "other")["classifications"]
    ids = [p["id"] for p in view["classifications"]]
    act(admin, "class_bulk", ids=ids, status=400)
    act(admin, "class_bulk", ids=ids*2, confirmed=True, status=400)
    act(admin, "class_bulk", ids=ids, confirmed=True, revision=before["revision"], status=409)
    saved_view = act(admin, "class_bulk", ids=ids, confirmed=True, approved=True, proof={"pid":"fake"})
    assert not saved_view["classifications"] and saved_view["summary"]["saved"] == 2
    assert get(admin)["links"]["hc001"] == before["links"]["hc001"]
    assert get(admin)["definitions"] == before["definitions"]
    assert all(l["type"] == "Limit" and l["target"] == "Nutrient" and not l["approved"]
               and not l.get("proof") and "Unverified" in l["status"] for l in get(admin)["links"][CID])
    assert not public(user) and preview(admin, "class_ai").json["associations"] == 2
    act(admin, "class_bulk", ids=ids, confirmed=True, status=409)
    assert batch(admin, classify=True)["results"][0]["kept"] == 2
    assert not get(admin)["classifications"] and len(get(admin)["classification_history"]) == 4


@pytest.mark.parametrize("mutate", [
    lambda r:r.update(conditionId="invalid"), lambda r:r.update(reference="fake"),
    lambda r:r["restrictions"].pop(), lambda r:r["restrictions"].append(r["restrictions"][0]),
    lambda r:r["restrictions"][1].update(restrictionId="unrelated"),
    lambda r:r["restrictions"][1].update(recommendedRestrictionType="Maybe"),
    lambda r:r["restrictions"][1].update(conditional=1),
    lambda r:r["restrictions"][1].update(recommendedTargetType="Unknown"),
    lambda r:r["restrictions"][1].update(classificationReason="https://invalid.test/"),
    lambda r:r["restrictions"][1].pop("confidence"),
    lambda r:r["restrictions"][1].update(recommendation="Recommend removal"),
])
def test_classification_rejects_malformed_group(admin, classifier, saved, mutate):
    before = get(admin)
    classifier.change = mutate
    assert batch(admin, classify=True)["failed"] == 1
    assert get(admin)["revision"] == before["revision"]


def test_classification_removal_and_manual_review(admin, classifier, saved):
    def modify(result):
        first, second = result["restrictions"]
        first.update(recommendation="Recommend removal", recommendedRestrictionType=classes.NONE,
                     associationAppropriate=False)
        second.update(conditional=True)
    classifier.change = modify
    assert batch(admin, classify=True, removals=False)["failed"] == 1
    batch(admin, classify=True)
    first, second = get(admin)["classifications"]
    assert first["action"] == "Recommend removal" and second["action"] == "Review association"
    assert len(act(admin, "class_bulk", ids=[first["id"], second["id"]], confirmed=True)["skipped"]) == 2
    act(admin, "class_accept", id=first["id"], confirmed=True, status=400)
    act(admin, "class_remove", id=first["id"], confirmed=True, status=400)
    result = act(admin, "class_remove", id=first["id"], confirmed=True, confirm_removal=True)
    assert len(result["links"][CID]) == len(result["links"]["hc001"]) == 1 and len(result["definitions"]) == 2
    edit = dict(id=second["id"], confirmed=True, target="Ingredient", explanation="Consider individual tolerance.")
    act(admin, "class_edit", type="Avoid", status=400, **edit)
    changed = act(admin, "class_edit", type="Review", **edit)
    assert changed["classifications"][0]["action"] == "Update explanation"
    assert act(admin, "class_accept", id=second["id"], confirmed=True)["links"][CID][0]["type"] == "Review"


def test_classification_stale_and_scope_controls(admin, classifier, saved):
    params = dict(classify=True, restriction_id=saved[0]["id"], explanations=False, review_targets=False)
    batch(admin, **params)
    batch(admin, **params)
    p, = get(admin)["classifications"]
    assert p["proposed"]["target"] == "Ingredient" and p["proposed"]["explanation"] == saved[0]["explanation"]
    save(admin, CID, [dict(saved[0], type="Avoid"), saved[1]])
    assert get(admin)["classifications"][0]["blocked"]
    act(admin, "class_accept", id=p["id"], confirmed=True, status=400)
    assert not act(admin, "class_dismiss", id=p["id"], confirmed=True)["classifications"]
    batch(admin, **params)
    p, = get(admin)["classifications"]
    assert not act(admin, "class_keep", id=p["id"], confirmed=True)["classifications"]
    assert get(admin)["links"][CID][0]["type"] == "Avoid"


def test_classification_preserves_approved_and_invalidates_old_proof(admin, classifier):
    run(admin)
    result = act(admin, "accept_all", confirmed=True)
    assert len(public(admin)) == 2
    assert preview(admin).json["preserved"] == 2
    assert preview(admin, preserve_approved=False).json["total"] == 0
    assert preview(admin, preserve_verified=False).json["total"] == 0
    batch(admin, classify=True, preserve_approved=False, preserve_verified=False)
    p = get(admin)["classifications"][0]
    assert p["protected"] and not p["eligible"]
    assert act(admin, "class_bulk", ids=[p["id"]], confirmed=True)["links"] == result["links"]
    act(admin, "class_accept", id=p["id"], confirmed=True, status=400)
    view = act(admin, "class_accept", id=p["id"], confirmed=True, replace_protected=True)
    link = view["links"][CID][0]
    assert not link["approved"] and "proof" not in link and link["url"] and link["passage"]
    assert len(public(admin)) == 1


def test_missing_type_and_multi_call_budget(admin, classifier, saved):
    for n in range(classes.CHUNK):
        act(admin, "definition", name=f"Sample addition {n}")
    save(admin, CID, [dict(id=rid, type="Avoid") for rid in get(admin)["definitions"]])
    _, overrides, categories, kinds, stored = library._read(with_food=True)
    first = stored["links"][CID][0]
    del first["type"]
    first["target"] = "Obsolete"
    library._write(overrides, categories, kinds, stored)
    assert preview(admin, "class_missing").json["associations"] == 1
    assert preview(admin).json["max_calls"] == 2
    limited = batch(admin, classify=True, usd=0.15)
    assert limited["calls"] == 1 and limited["state"] == "limited"
    full = batch(admin, classify=True)
    assert full["calls"] == 2 and full["suggestions"] == classes.CHUNK+2
    changes = get(admin)["classifications"]
    assert len(changes) == classes.CHUNK+2
    act(admin, "class_bulk", ids=[p["id"] for p in changes], confirmed=True)
    assert preview(admin, "class_missing").json["total"] == 0
    assert all(l["type"]=="Limit" and l["target"]=="Nutrient" for l in get(admin)["links"][CID])


def test_classification_conflicting_evidence_and_isolated_search(admin, classifier, saved, article):
    run(admin)
    batch(admin, classify=True)
    view = get(admin)
    p = next(p for p in view["classifications"] if p["name"] == "Sample grain")
    assert p["blocked"] and not p["eligible"]
    act(admin, "class_accept", id=p["id"], confirmed=True, status=400)
    result = act(admin, "class_bulk", ids=[p["id"]], confirmed=True)
    assert result["skipped"] and result["links"] == view["links"]
    _, tasks = jobs.plan(dict(mode="restrictions", scope="selected", selected=[CID],
                              restriction_id=p["restriction"]), "user-a")
    assert all(t["targets"] == ["Sample grain"] for t in tasks)
    assert {t["origin"] for t in tasks} == {"admin", "search"}


def test_classification_baseline_changed_during_request(admin, classifier, saved):
    def edit(result):
        rows, overrides, categories, kinds, stored = library._read(with_food=True)
        stored["links"][CID][0]["type"] = "Avoid"
        library._write(overrides, categories, kinds, stored)
    classifier.change = edit
    assert batch(admin, classify=True)["failed"] == 1
    assert not get(admin)["classifications"] and get(admin)["links"][CID][0]["type"] == "Avoid"


def test_browser_classifications(admin, classifier, saved, rules_app):
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "classify":True})
    assert result["errors"] == []
    assert not public(admin)
