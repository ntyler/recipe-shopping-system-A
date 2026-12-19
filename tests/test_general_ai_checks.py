"""Second opinions on pending AI ideas, isolated from source verification."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_condition_restrictions import (CID, POST, act, admin, ai, article, batch, food, general_ideas,
                                         get, library, public, rules_app, run_browser, sign_in)
from PushShoppingList.services import condition_general_ai as general


def _ideas(view):
    return [p for p in view["queue"] if p.get("general")]


def test_browser_ai_check(admin, checker, rules_app):
    act(admin, "definition", name="sample grain")
    script = Path(__file__).with_name("browser") / "condition_restrictions.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"screens":os.getenv("RULES_QA"), "checking":True})
    assert result["errors"] == []
    assert len(checker.calls) == 1 and not public(admin)
    view = get(admin)
    assert len(view["links"][CID]) == 1 and len(_ideas(view)) == 3
    assert not view["links"]["hc001"]


def test_cross_condition_capitalization_reuses_same_definition(admin, general_ideas):
    batch(admin, general=True, selected=[CID, "hc001", "hc002"])
    for name in ("sample grain", "SAMPLE SPICE"):
        view = act(admin, "definition", name=name)
    ideas = _ideas(view)
    assert len(ideas) == 6 and all(p["can_save_ai"] and p["can_check_ai"] for p in ideas)
    saved = act(admin, "save_ai_all", ids=[p["id"] for p in ideas], confirmed=True)
    assert saved["definitions"] == view["definitions"] and saved["summary"]["saved"] == 6
    for cid in (CID, "hc001", "hc002"):
        assert {link["id"] for link in saved["links"][cid]} == set(view["definitions"])
    assert not public(admin) and not _ideas(saved)


def test_real_term_changes_are_protected(admin, general_ideas):
    batch(admin, general=True)
    act(admin, "definition", name="sample grain", terms=["sample-grain"])
    view = act(admin, "definition", name="sample spice", archived=True)
    first, second = _ideas(view)
    assert "terms changed" in first["blocked_reason"] and "archived" in second["blocked_reason"]
    assert not any(p["can_save_ai"] or p["can_check_ai"] for p in (first,second))
    act(admin, "save_ai_all", ids=[first["id"],second["id"]], confirmed=True, status=400)


@pytest.fixture
def checker(admin, general_ideas, monkeypatch):
    batch(admin, general=True, selected=[CID,"hc001"])
    ids = [p["id"] for p in _ideas(get(admin)) if p["condition"] == CID]
    state = SimpleNamespace(ids=ids, params=dict(general=True, scope="food_ai_check", idea_ids=ids),
                            calls=[], mutate=lambda checks:None)

    def fake(client, payload, **kwargs):
        spec = payload["response_format"]["json_schema"]
        assert spec["strict"] and spec["schema"] == general.CHECK_SCHEMA
        data = json.loads(payload["messages"][1]["content"])
        assert set(data) == {"condition","type","suggestions"} and len(data["suggestions"]) == 2
        assert all(set(i) == {"name","index","type","target","explanation"} for i in data["suggestions"])
        assert "private notes" not in str(data) and "user-a" not in str(data)
        state.calls.append(data)
        output = [dict(index=1, decision="Revise", reason="The target is a food group.",
                       type="Review", target="Ingredient group", explanation="Tolerance varies."),
                  dict(index=0, decision="Endorse", reason="Appropriate as written.", type="", target="", explanation="")]
        state.mutate(output)
        message = SimpleNamespace(content=json.dumps(dict(checks=output)))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(ai,"throttled_chat_completion",fake)
    return state


def test_ai_check_then_approve_only_unchanged(admin, checker, rules_app):
    user = rules_app.test_client()
    sign_in(user, "user-b")
    params = dict(mode="restrictions", action="preview", **checker.params)
    assert user.post(POST,json=params).status_code == 403
    assert admin.post(POST,json=dict(params,idea_ids=[])).status_code == 400
    assert admin.post(POST,json=dict(params,idea_ids=checker.ids*2)).status_code == 400
    plan = admin.post(POST,json=params).json
    assert plan["max_calls"] == 1 and plan["associations"] == 2 and plan["conditions"] == 1
    assert admin.post(POST,json=dict(params,action="start",token=plan["token"])).status_code == 400
    assert batch(admin, usd=0.01, **checker.params)["state"] == "limited" and not checker.calls
    act(admin, "approve_ai_all", ids=checker.ids, confirmed=True, status=400)
    before = get(admin)
    reviewed = batch(admin, **checker.params)
    assert reviewed["checking"] and reviewed["calls"] == len(checker.calls) == 1
    view = get(admin)
    assert view["links"] == before["links"] and view["definitions"] == before["definitions"]
    assert admin.post(POST,json=params).status_code == 400
    ideas = {p["id"]:p for p in _ideas(view)}
    endorsed, revision = [ideas[i] for i in checker.ids]
    assert endorsed["can_approve_ai"] and not endorsed["eligible"]
    assert revision["can_revise_ai"] and not revision["can_save_ai"]
    act(admin, "save_ai", id=revision["id"], confirmed=True, status=400)
    act(admin, "approve_ai_all", ids=checker.ids, status=400)
    saved = act(admin, "approve_ai_all", ids=list(ideas), confirmed=True, proof={"pid":"fake"}, approved=True)
    assert saved["summary"]["saved"] == 1 and len(_ideas(saved)) == 3
    link, = saved["links"][CID]
    assert all(link[k]==endorsed[k] for k in ("type","target","explanation"))
    assert link["ai_check"]["decision"] == "Endorse" and link["status"] == general.LABEL
    assert not link["approved"] and not link.get("proof") and not public(user)
    act(admin, "approve_ai_all", ids=checker.ids, confirmed=True, status=409)
    revised = act(admin, "save_ai_revision", id=revision["id"], confirmed=True)
    assert revised["links"][CID][1]["target"] == "Ingredient group" and not public(admin)
    assert not revised["links"]["hc001"]


@pytest.mark.parametrize("mutate", [
    lambda items:items.pop(), lambda items:items[1].update(index=1),
    lambda items:items[1].update(index=True), lambda items:items[1].update(decision="Verified"),
    lambda items:items[1].update(type="Limit"), lambda items:items[1].update(url="fake"),
    lambda items:items[1].update(reason="https://example.test"), lambda items:items[0].update(type="Maybe"),
])
def test_check_rejects_malformed_results_without_partial_approval(admin, checker, mutate):
    checker.mutate = mutate
    previous = get(admin)
    assert batch(admin, **checker.params)["failed"] == 1
    assert get(admin)["revision"] == previous["revision"]


def test_check_revalidates_during_work_and_at_save(admin, checker):
    def change(_):
        _, overrides, categories, kinds, stored = library._read(with_food=True)
        food._definition(stored,dict(name="Sample grain",terms=["A different grain"]))
        library._write(overrides,categories,kinds,stored)
    checker.mutate = change
    assert batch(admin, **checker.params)["failed"] == 1
    assert not any(p.get("ai_check") for p in _ideas(get(admin)))
    act(admin, "approve_ai_all", ids=checker.ids, confirmed=True, status=400)


def test_check_uncertain_is_not_eligible(admin, checker):
    checker.mutate = lambda items:items[1].update(decision="Uncertain")
    batch(admin, **checker.params)
    act(admin, "approve_ai_all", ids=checker.ids, confirmed=True, status=400)
    act(admin, "save_ai_all", ids=checker.ids, confirmed=True, status=400)
    assert not get(admin)["links"][CID]
