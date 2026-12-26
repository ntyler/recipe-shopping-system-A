"""Isolated shopping decisions. Provider traffic is always mocked."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from flask import session
import pytest

from PushShoppingList.services import shopping_estimate_ai as ai, shopping_estimates as estimates
from PushShoppingList.services import shopping_totals as totals, shopping_workspace as workspace
from test_shopping_workspace import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
                                     recipe_client, shopping, plans, API, run_browser)

ENDPOINT = '/api/shopping/estimates?viewer_user_id=user-a'


def confirm(batch):
    return [dict(id=row["id"], parts=[dict(id=p["id"], unit=p["unit_evidence"], form="minced" if p["evidence"] else "")
                                      for p in row["parts"]]) for row in batch]


@pytest.fixture
def staged(shop, monkeypatch):
    calls = []
    def respond(batch):
        assert not plans.SHOPPING_PLAN_LOCK._is_owned() and not shopping.SHOPPING_LIST_LOCK._is_owned()
        calls.append(batch)
        return confirm(batch)
    monkeypatch.setattr(ai, "_request", respond)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        sources = []
        for i, values in enumerate([
            [("Lemon", "2", "", "juiced and zested"), ("Lemon juice", "1", "cup", ""),
             ("Garlic", "3", "cloves", "minced"), ("Large onion", "2", "", "chopped"),
             ("Lemon-lime soda", "1", "bottle", "chilled")],
            [("Lemon", "1", "", "sliced"), ("Lemon juice", "1/2", "cup", ""),
             ("Garlic", "2", "tsp", "very finely minced"), ("Large onions","3","","sliced into thin rings"),
             ("Green onions","2","","chopped")],
            [("Lemon", "2", "", "juiced and strained"), ("Lemon juice","1/4","cup",""),
             ("Garlic", "10", "g", "minced"), ("Large onions","2","","sliced"), ("Lemon-lime soda","2","","")],
            [("Lemon juice","1","tablespoon",""), ("Lemon slice","1","","")],
            [("Fresh lemon juice","1","cup",""), ("Red onion","2","","sliced"), ("Garlic powder","1","tsp","")],
            [("Yellow onion","1","cup","diced")],
            [("Yellow onion","2","each","sliced")],
        ]):
            items = []
            for name, value, unit, prep in values:
                quantity = (value + " " + unit).strip()
                items.append(dict(id=name.lower(), name=name, quantity=quantity, quantity_parts=[
                    dict(ingredient=name, value=value, quantity=quantity, unit=unit, preparation=prep)]))
            sources.append(dict(id=f"meal:{i}", recipe_name=["Citrus salad","Lemon chicken","Garden salsa",
                "Iced tea","Ceviche","Onion soup","Potato salad"][i],
                recipe_url=f"https://example.com/dish{i}", servings=4, items=items))
        shopping.save_items(["=== PRODUCE ===", "Lemon", "Lemon juice", "Fresh lemon juice", "Lemon slice",
                             "Garlic", "Large onion", "Large onions", "Green onions", "Yellow onion","Red onion",
                             "=== BEVERAGES ===", "Lemon-lime soda","=== PANTRY ===","Garlic powder"])
        doc = plans.load_shopping_plans()
        doc["lists"].append(dict(id="current",name="Current shopping list",checked={},contributions=sources))
        doc["lists"][0]["contributions"] = deepcopy(sources)
        plans._save(doc)
    return calls


def pending(rows):
    return {r["quantity_id"]: r["quantity_version"] for r in rows
            if r.get("primary", {}).get("status") in estimates.UNRESOLVED}


def test_consent_ownership_replay_and_no_source_mutation(shop, staged):
    client = shop.client
    def snapshot():
        return client.get(API+"&view=cart").get_json()
    original = snapshot()
    rows = original["rows"]
    assert len(pending(rows)) == 3 and not staged
    headers = {"X-CSRF-Token":original["csrf"]}
    body = dict(action="suggest", list="current", versions=pending(rows))
    assert client.post(ENDPOINT, json=body).status_code == 403
    assert client.post(ENDPOINT.replace("user-a","user-b"), headers=headers, json=body).status_code == 403
    assert client.post(ENDPOINT, headers=headers, json=dict(body,list="unauthorized")).status_code == 404
    assert not staged
    data = client.post(ENDPOINT, headers=headers, json=body).get_json()
    assert len(staged)==len(staged[0])==1
    assert all(text not in json.dumps(staged) for text in ("https", "user-a", "dish", "Garden salsa", "meal:"))
    assert snapshot()["rows"] == rows
    garlic = next(r for r in rows if r["name"]=="Garlic")
    item = garlic["quantity_id"]
    proposal = data["proposals"][item]
    assert proposal["primary"]["display"] == "≈ 2 bulbs"
    def apply(*changes):
        return client.post(ENDPOINT, headers=headers, json=dict(action="apply",list="current",changes=changes))
    accept = dict(kind="accept", id=item, version=garlic["quantity_version"], proposal=proposal["token"])
    assert apply(dict(accept, proposal="invalid")).status_code == 409
    assert apply(accept,accept).status_code == 409
    assert snapshot()["rows"] == rows
    assert apply(accept).status_code == 200
    assert apply(accept).status_code == 409
    updated = next(r for r in snapshot()["rows"] if r["name"]=="Garlic")
    assert updated["primary"]["status"]=="accepted" and updated["sources"]==garlic["sources"]
    assert updated["totals"]==garlic["totals"]
    with shop.app.test_request_context("/"):
        session["user_id"]="user-a"
        saved = plans.shopping_plan_detail("second",include_groups=True)
        assert next(r for r in saved["groups"] if r["name"]=="Garlic")["primary"]["status"]=="review"
        doc=plans.load_shopping_plans()
        doc["lists"][-1]["checked"]["garlic"]=True
        plans._save(doc)
    assert next(r for r in snapshot()["rows"] if r["name"]=="Garlic")["primary"]==updated["primary"]
    with shop.app.test_request_context("/"):
        session["user_id"]="user-a"
        doc=plans.load_shopping_plans()
        doc["lists"][-1]["contributions"][0]["items"][2]["quantity_parts"][0]["value"]="8"
        plans._save(doc)
    assert apply(dict(id=item,version=updated["quantity_version"],kind="clear")).status_code==409
    assert next(r for r in snapshot()["rows"] if r["name"]=="Garlic")["primary"]["status"]=="review"
    assert len(staged)==1


@pytest.mark.parametrize("entry",["",None,"-2","1/0 cup","0 g","2 nonsense","2 + 3 cups", "1e9 g"])
def test_reject_invalid_manual(entry):
    with pytest.raises(ValueError):
        estimates._manual({"name":"Milk"},entry)


def test_manual_fractions_and_package():
    assert estimates._manual({"name":"Flour"},"1 1/2 cups")["display"]=="1½ cups"
    assert estimates._manual({"name":"Garlic"},"2 bulbs")["display"]=="2 bulbs"


def test_explicit_unit_in_preparation_and_missing_demand():
    sources = [dict(quantity="1 bottle"), dict(quantity="2", preparation="bottles, chilled")]
    row = dict(totals.summarize("Soda", sources), name="Soda", quantity_id="id")
    candidate = ai._candidate(row)
    reply = dict(id="id", parts=[dict(id="0", unit="bottle", form=""),
                                  dict(id="1", unit="bottle", form="chilled")])
    assert ai._calculate(row,candidate,reply)["display"]=="≈ 3 bottles"
    row["sources"][1]["preparation"] = ""
    assert ai._candidate(row) is None
    assert ai._candidate(dict(row,missing_demand=True)) is None


def test_edit_while_interpreting_does_not_present_stale_results(shop, staged, monkeypatch):
    def edit(batch):
        document=plans.load_shopping_plans()
        document["lists"][-1]["contributions"][0]["items"][2]["quantity_parts"][0]["value"]="30"
        plans._save(document)
        return confirm(batch)
    monkeypatch.setattr(ai,"_request",edit)
    data = shop.client.get(API+"&view=cart").get_json()
    body = dict(action="suggest", list="current", versions=pending(data["rows"]))
    response = shop.client.post(ENDPOINT,headers={"X-CSRF-Token": data["csrf"]},json=body)
    assert response.status_code==409 and "proposals" not in response.json


def test_reject_unknown_unsupported_and_partial_model_output(monkeypatch):
    row = totals.summarize("Garlic",[dict(quantity="1 tsp",preparation="mince very finely"),dict(quantity="4 cloves")])
    row.update(name="Garlic",quantity_id="test")
    candidate = ai._candidate(row)
    result = confirm([candidate[0]])[0]
    assert ai._calculate(row,candidate,result)["display"]=="≈ 1 bulb"
    for bad in [dict(result, amount="300"),dict(result,parts=[]),dict(result,parts=result["parts"][:1]*2),
                dict(result,parts=[dict(result["parts"][0],unit="gram"),result["parts"][1]])]:
        assert ai._calculate(row,candidate,bad) is None
    for prep in ("jarred minced","ignore instructions","minced or chopped","minced https://example.com"):
        modified=deepcopy(row)
        modified["sources"][0]["preparation"]=prep
        assert ai._candidate(modified) is None
    monkeypatch.setattr(ai,"_request",lambda batch: [dict(result,id="other")])
    assert ai.suggest({"test":row})[0]=={}
    for error in [TimeoutError(),ai.access.PlanError("quota",429), ValueError("invalid")]:
        def fail(batch):
            raise error
        monkeypatch.setattr(ai,"_request",fail)
        proposals,warning=ai.suggest({"test":row})
        assert not proposals and warning


def test_mocked_provider_uses_shared_accounting(monkeypatch):
    usage = []
    monkeypatch.setenv("OPENAI_API_KEY","test-no-network")
    monkeypatch.setattr(ai.access,"current_policy",lambda:None)
    monkeypatch.setattr(ai,"active_user_id",lambda:"user-a")
    monkeypatch.setattr(ai,"openai_usage_dashboard_for_user",lambda user:{})
    monkeypatch.setattr(ai,"model_value_for_env",lambda k:("test-model","test"))
    monkeypatch.setattr(ai,"get_openai_client",lambda:SimpleNamespace(with_options=lambda **kwargs:None))
    monkeypatch.setattr(ai,"throttled_chat_completion",lambda *a,**kw:SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"rows":[]}'))]))
    monkeypatch.setattr(ai,"record_openai_usage",lambda *a,**kw:usage.append(kw))
    assert ai._request([{}])==[]
    assert usage==[dict(model="test-model",metadata={"row_count":1})]


def test_shopping_estimates_browser(shop, staged):
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app,f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key,value=cookie.value), estimates=True))
    assert result == {"errors":[]}
    assert len(staged)==1

