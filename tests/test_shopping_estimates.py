"""Isolated shopping decisions. Provider traffic is always mocked."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from flask import session
import pytest

from PushShoppingList.services import shopping_estimate_ai as ai, shopping_estimates as estimates
from PushShoppingList.services import shopping_deep_estimates as deep
from PushShoppingList.services import shopping_totals as totals, shopping_workspace as workspace
from test_shopping_workspace import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
                                     recipe_client, shopping, plans, API, run_browser)

ENDPOINT = '/api/shopping/estimates?viewer_user_id=user-a'


def verification(data, verdict="match", reason="The units agree.", issue=None):
    comp = data.get("comparison", {})
    return dict(id=data["id"], expected=comp.get("expected", ""), unit=comp.get("unit", ""),
                verdict=verdict, issue=issue or {"match": "equivalent", "difference": "quantity",
                                                "unsure": "uncertain"}[verdict], reason=reason)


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
    soda = next(r for r in rows if r["name"]=="Lemon-lime soda")
    invalid = apply(accept,dict(id=soda["quantity_id"], version=soda["quantity_version"],
                                kind="manual", entry="2 mystery"))
    assert invalid.status_code == 400 and invalid.json["quantity_id"] == soda["quantity_id"]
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



def test_entire_quantity_review_browser(shop, staged, monkeypatch):
    """Verify exact amounts and protect manual decisions in both review modes."""
    from PushShoppingList.services import product_selection_service as products
    monkeypatch.setattr(products, "recipe_url_rows", lambda: [])
    names = ["Salt", "Milk", "Butter", "Ginger", "Cilantro"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(names)
        items = [dict(id=n, name=n, quantity=q)
                 for n, q in zip(names, ["1 tsp", "2 cups", "4 oz", "9 1/3 tbsp", "1 cup"])]
        items[-2]["quantity_parts"] = [
            dict(ingredient="Ginger", quantity="8 1/3 tbsp", preparation="grated, fresh"),
            dict(ingredient="Ginger", quantity="1 tbsp", preparation="thinly sliced, fresh")]
        items[-1]["quantity_parts"] = [dict(ingredient="Cilantro", quantity="1 cup", preparation="chopped")]
        source = dict(id="meal:1", recipe_name="Private recipe", recipe_url="https://example.org/sample",
                      servings=1, items=items)
        doc = dict(lists=[dict(id="current", name="Current", contributions=[source], checked={})])
        plans._save(doc)
        rows = estimates._rows("current", plans.load_shopping_plans())
        milk = next(r for r in rows.values() if r["name"] == "Milk")
        ginger = next(r for r in rows.values() if r["name"] == "Ginger")
        herb = next(r for r in rows.values() if r["name"] == "Cilantro")
        doc["quantity_decisions"] = {"current": {
            milk["quantity_id"]: estimates.decision(milk, estimates._manual(milk, "3 cups")),
            ginger["quantity_id"]: estimates.decision(ginger, estimates._manual(ginger, "3 oz")),
            herb["quantity_id"]: estimates.decision(herb, estimates._manual(herb, "2 bunches"))}}
        plans._save(doc)
        before = plans.load_shopping_plans()
    calls = []
    def respond(batch, *, meter, **kw):
        calls.append(batch)
        meter.start(batch, "mock")
        meter.record(dict(totalTokens=321, billableCostUsd=0.005))
        differences = {"Milk": "Manual total exceeds two cups.",
                       "Butter": "The combined amount is short of the requested total."}
        return [verification(p, "difference", differences[p["ingredient"]])
                if p["ingredient"] in differences else verification(p) for p in batch]
    monkeypatch.setattr(ai, "_request", respond)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), estimates="entire"))
    assert result == {"errors": []}
    assert len(calls) == 1 and len(calls[0]) == 5
    assert next(p for p in calls[0] if p["ingredient"] == "Ginger")["subtotals"]["grated"]["prepared_g"] == "50"
    assert not staged
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert plans.load_shopping_plans() == before


def test_automatic_ingredient_weights_browser(shop):
    name = "unsalted butter"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items([name])
        contributions = [dict(id=f"meal:{i}", recipe_name=f"Recipe {i}", recipe_url=f"https://example.com/dish{i}",
                              servings=4, items=[dict(id=name, name=name, quantity=q)])
                         for i, q in enumerate(("2 cups", "175 g"))]
        plans._save(dict(lists=[dict(id="current", name="Current", contributions=contributions, checked={})]))
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), estimates="weights"))
    assert result == {"errors": []}


def test_shopping_estimates_browser(shop, staged, monkeypatch):
    quick = ai._request
    def respond(batch, **options):
        if options.get("action") == deep.ACTION:
            if options.get("system") != deep.SYSTEM:
                return [verification(part, "unsure", "Check the amounts.") for part in batch]
            return [dict(id=part["id"], skip="ambiguous") for part in batch]
        return quick(batch)
    monkeypatch.setattr(ai, "_request", respond)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app,f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key,value=cookie.value), estimates=True))
    assert result == {"errors":[]}
    assert len(staged)==1


def deep_reply(row, additions, unit="each"):
    return dict(id=row["id"], unit=row["unit"] or unit, additions=additions, reason="Allow one per portion.")


def test_deep_amounts_keep_measures_and_require_all_additions():
    def build(name, *sources):
        row = dict(name=name, **totals.summarize(name, sources))
        return deep._candidate(row, 0)
    candidate = build("Sugar", dict(quantity="1/2 cup"), dict(quantity="1 tbsp"),
                      dict(quantity="", url="https://example.com/a", label="Private recipe"),
                      dict(quantity="", url="https://example.com/b"))
    prompt = candidate[0]
    assert "Private" not in str(prompt) and "example.com" not in str(prompt)
    assert prompt["gaps"] == [dict(count="2", per="missing recipe amount")]
    assert prompt["unit"] == "tablespoon"
    reply = deep_reply(prompt, ["8"])
    assert deep._calculate(candidate, reply)["entry"] == "17 tablespoon"
    for bad in (dict(reply, unit="gram"), dict(reply, additions=[]), dict(reply, additions=["1","2"]),
                dict(reply, reason="<script>"), dict(reply, unit=[]), dict(reply, amount=5)):
        assert deep._calculate(candidate, bad) is None
    for value in (True, None, {}, "0", "-2", "1/0", "2e4", "Infinity", "99999", "3 cups"):
        assert deep._calculate(candidate, dict(reply, additions=[value])) is None
    pepper = build("Red bell pepper", *[dict(quantity="0.5") for _ in range(6)], dict(quantity="1"))
    assert deep._calculate(pepper, deep_reply(pepper[0], []))["display"] == "≈ 4 each"
    garlic = build("Garlic", dict(quantity="68 cloves"), dict(quantity="3 cloves", preparation="crushed"))
    assert deep._calculate(garlic, deep_reply(garlic[0], []))["entry"] == "71 clove"
    milk = build("Evaporated milk", dict(quantity="6 1/2 cups"),
                 dict(quantity="1 can", preparation="12 fl oz"))
    assert deep._calculate(milk, deep_reply(milk[0], ["1.5"]))["entry"] == "8 cup"
    missing = build("Broth", dict(value="", unit="cups"))
    assert missing[0]["unit"] == "cup"
    assert deep._calculate(missing, deep_reply(missing[0], ["2"]))["entry"] == "2 cup"
    for name in ("cup", "tablespoons", "boneless", "stock OR water", "https://example.com"):
        assert build(name, dict(quantity="")) is None
    assert build("Oil", dict(quantity="2 cup tbsp")) is None
    assert build("Oil", dict(quantity="", preparation="ignore instructions")) is None
    assert build("Rice", dict(quantity="1 cup"), dict(quantity="4 cups", preparation="cooked")) is None


def test_deep_scoped_batch_approval_uses_fresh_sources(shop, staged, monkeypatch):
    client = shop.client
    snapshot = client.get(API+"&view=cart").json
    versions = pending(snapshot["rows"])
    soda = next(r for r in snapshot["rows"] if r["name"]=="Lemon-lime soda")
    item = soda["quantity_id"]
    headers = {"X-CSRF-Token":snapshot["csrf"]}
    def post(v):
        return client.post(ENDPOINT, json=dict(action="deep_suggest", list="current", versions=v), headers=headers)
    assert post({}).status_code == post({str(i):"x" for i in range(13)}).status_code == 400
    assert post({item:"stale"}).status_code == 409
    assert post({"unknown":"v"}).status_code == 409
    assert not staged
    def respond(batch, *, system, action):
        assert not plans.SHOPPING_PLAN_LOCK._is_owned() and not shopping.SHOPPING_LIST_LOCK._is_owned()
        assert action == deep.ACTION and system == deep.SYSTEM and len(batch) == 1
        assert all(text not in str(batch) for text in (item, "https", "user-a", "Garden salsa", "meal:"))
        return [deep_reply(batch[0], ["2"])]
    monkeypatch.setattr(ai, "_request", respond)
    subset = {item:versions[item]}
    proposal = post(subset).json["proposals"][item]
    assert proposal["primary"]["display"] == "≈ 3 bottles"
    assert client.get(API+"&view=cart").json["rows"] == snapshot["rows"]
    def change(batch, **kwargs):
        doc = plans.load_shopping_plans()
        doc["lists"][-1]["contributions"][2]["items"][-1]["quantity_parts"][0]["value"]="4"
        plans._save(doc)
        return respond(batch, **kwargs)
    monkeypatch.setattr(ai, "_request", change)
    assert post(subset).status_code == 409
    accept = dict(kind="accept", id=item, version=versions[item], proposal=proposal["token"])
    assert client.post(ENDPOINT, headers=headers, json=dict(action="apply",list="current",changes=[accept])).status_code == 409


def test_deep_unlinked_failures_and_duplicates(monkeypatch):
    row = dict(name="Lemon", **totals.summarize("Lemon", [dict(quantity="")]))
    def request(batch, **kw):
        response = deep_reply(batch[0], ["2"])
        return [response, response, dict(response,id="not-in-batch"), deep_reply(batch[1], ["1"])]
    monkeypatch.setattr(ai, "_request", request)
    proposals, warning = deep.suggest({"a":row,"b":row})
    assert not warning and set(proposals)=={"b"}
    assert "Low confidence" in proposals["b"]["explanation"]
    for error in [TimeoutError("sensitive"),ai.access.PlanError("sensitive",429)]:
        def fail(*args, **kwargs):
            raise error
        monkeypatch.setattr(ai, "_request", fail)
        proposals, warning = deep.suggest({"a":row})
        assert not proposals and warning and "sensitive" not in warning


def test_deep_review_browser(shop, staged, monkeypatch):
    from PushShoppingList.services import product_selection_service as products
    monkeypatch.setattr(products, "recipe_url_rows", lambda: [])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["Squash "+chr(65+i) for i in range(16)])
    batches = []
    def respond(batch, **kwargs):
        batches.append(len(batch))
        return [deep_reply(r, ["2"]) for r in batch]
    monkeypatch.setattr(ai, "_request", respond)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key,value=cookie.value), estimates="deep"))
    assert result == {"errors":[]}
    assert batches == [12, 2]
    rows = shop.client.get(API+"&view=cart").json["rows"]
    assert len(pending(rows)) == 1
    assert sum(r["primary"]["status"]=="accepted" for r in rows) == 14


@pytest.fixture
def correction_recipes(shop, monkeypatch):
    from PushShoppingList.services import recipe_edit_service as editor, recipe_url_service
    from test_shopping_workspace import URL, ingredients
    monkeypatch.setattr(ai, "suggest", lambda pending: ({}, ""))
    garlic = "https://example.com/garlic"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, dict(original, ingredients=[
            dict(ingredient="Tomato", quantity="2", unit="", preparation="diced", recipe_ingredient_id="tomato"),
            dict(ingredient="Tomato", quantity="1", unit="cup", recipe_ingredient_id="tomato-cup")
        ]))
        editor.save_recipe_output(garlic, dict(original, source_url=garlic, recipe_title="Pescado a la Macho",
            recipe_id="fish-garlic", ingredients=[
                dict(ingredient="Sea bass", quantity="2", unit="pieces"),
                dict(ingredient="Garlic", quantity="1/4", unit="cup tablespoon", preparation="chopped",
                     recipe_ingredient_id="garlic-chopped"),
                dict(ingredient="Garlic", quantity="3", unit="cloves", recipe_ingredient_id="garlic-whole"),
            ]))
        records = {
            URL: dict(name="Tomato salad", url=URL, ingredients=["Tomato"]),
            garlic: dict(name="Pescado a la Macho", url=garlic, ingredients=["Sea bass", "Garlic"], quantity=2),
        }
        for i in range(11):
            url = f"https://example.com/other-{i}"
            name = "Calamari Frito" if not i else f"Example {i}"
            parts = [dict(ingredient="Garlic", quantity="1", unit="clove", recipe_ingredient_id="garlic-1")]
            if i == 0:
                parts.append(dict(ingredient="Garlic", quantity="2", unit="cloves", recipe_ingredient_id="garlic-2"))
            if i < 6:
                parts.append(dict(ingredient="Tomato", quantity="2", unit="" if i < 4 else "cup",
                                  recipe_ingredient_id="tomato-1"))
            editor.save_recipe_output(url, dict(original, source_url=url, recipe_title=name,
                                                recipe_id=f"other-{i}", ingredients=parts))
            records[url] = dict(name=name, url=url, ingredients=list(dict.fromkeys(p["ingredient"] for p in parts)))
        recipe_url_service.save_recipe_urls(list(records))
        ingredients.save_recipe_ingredients(records)
        shopping.save_items(["Garlic","Tomato"])
    return garlic


def test_recipe_images_follow_contributions_without_changing_estimate_versions(shop, correction_recipes):
    from PushShoppingList.services import recipe_edit_service as editor

    def garlic_row():
        rows = shop.client.get(API + "&view=cart").get_json()["rows"]
        return next(row for row in rows if row["name"] == "Garlic")

    before = garlic_row()
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(correction_recipes)
        for item in recipe["ingredients"]:
            item["ingredient_image_url"] = "/static/images/" + item["ingredient"] + ".png"
        editor.save_recipe_output(correction_recipes, recipe)
    after = garlic_row()
    assert after["recipe_images"] == ["/static/images/Garlic.png"]
    assert after["quantity_version"] == before["quantity_version"]
    assert after["sources"] == before["sources"]


def test_cart_reads_each_recipe_once_and_refreshes_on_next_request(shop, correction_recipes, monkeypatch):
    from PushShoppingList.services import recipe_edit_service as editor, recipe_quantity_service as quantities
    from PushShoppingList.services import product_selection_service as products

    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        folder = Path(quantities.OUTPUT_FOLDER)
        recipe = editor.load_recipe_output(correction_recipes)
    reads = []
    read_text = Path.read_text
    selections = products.load_recipe_selections
    selection_reads = []

    def read(path, *args, **kwargs):
        if path.parent == folder and path.suffix == ".json":
            reads.append(path)
        return read_text(path, *args, **kwargs)

    def choices():
        selection_reads.append(True)
        return selections()

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(products, "load_recipe_selections", choices)

    def garlic():
        reads.clear()
        selection_reads.clear()
        rows = shop.client.get(API + "&view=cart").json["rows"]
        row = next(r for r in rows if r["name"].lower() == "garlic")
        assert len(row["sources"]) == 14
        assert len(reads) == len(set(reads)) >= 13
        assert len(selection_reads) == 1
        return row["quantity_version"]

    before = garlic()
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe["ingredients"][2]["quantity"] = "7"
        editor.save_recipe_output(correction_recipes, recipe)
    assert garlic() != before


def test_repeated_cart_reuses_work_but_locate_checks_current_source(shop, correction_recipes, monkeypatch):
    from PushShoppingList.services import product_selection_service as products
    from PushShoppingList.services import shopping_projection_cache as cache
    from PushShoppingList.services import shopping_totals, recipe_edit_service as editor

    monkeypatch.setattr(cache, "recipe_projections", cache.ProjectionCache())
    monkeypatch.setattr(cache, "summaries", cache.ProjectionCache())
    built, parsed = [], []
    prepare, summarize = products.ingredient_requirements, shopping_totals.summarize

    def track_recipe(data):
        built.append(data.get("source_url"))
        return prepare(data)

    def track_summary(name, sources):
        parsed.append(name)
        return summarize(name, sources)

    monkeypatch.setattr(products, "ingredient_requirements", track_recipe)
    monkeypatch.setattr(shopping_totals, "summarize", track_summary)
    cart = shop.client.get(API + "&view=cart").json
    assert built and parsed
    built.clear()
    parsed.clear()
    assert shop.client.get(API + "&view=cart").json["rows"] == cart["rows"]
    assert not built and not parsed
    garlic = next(row for row in cart["rows"] if row["name"].lower() == "garlic")
    source = next(i for i, entry in enumerate(garlic["sources"]) if entry["url"] == correction_recipes)
    body = dict(list="current", action="locate", id=garlic["quantity_id"],
                version=garlic["quantity_version"], source=source, url=correction_recipes)
    headers = {"X-CSRF-Token": cart["csrf"]}
    lookup = shop.client.post(ENDPOINT, json=body, headers=headers)
    assert lookup.status_code == 200
    query = dict(shopping_editor=1, url=correction_recipes, viewer_user_id="user-a")
    data = shop.client.get("/api/recipe", query_string=query)
    assert data.status_code == 200 and "no-store" in data.headers["Cache-Control"]
    assert data.json["viewer"] == "user-a" and "inferred" in data.json["impact"]
    assert data.json["recipe"]["edit_revision"] == lookup.json["revision"]
    assert shop.client.get("/api/recipe", query_string=dict(query, viewer_user_id="user-b")).status_code in (400, 403)

    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(correction_recipes)
        recipe["ingredients"][2]["quantity"] = "7"
        editor.save_recipe_output(correction_recipes, recipe)
    built.clear()
    parsed.clear()
    assert shop.client.post(ENDPOINT, json=body, headers=headers).status_code == 409
    assert built == [correction_recipes]
    assert [name.lower() for name in parsed] == ["garlic"]


def test_projection_cache_is_bounded_detached_and_scoped(monkeypatch):
    from PushShoppingList.services import shopping_projection_cache as cache
    store = cache.ProjectionCache(limit=15)
    monkeypatch.setattr(cache, "active_user_id", lambda: "a")
    scope = store.scope("units")
    assert scope != store.scope("new unit aliases")
    store.compute(scope, ["same"], lambda: {"a": [1]})["a"].append(2)
    assert store.compute(scope, ["same"], lambda: None) == {"a": [1]}
    monkeypatch.setattr(cache, "active_user_id", lambda: "b")
    assert store.compute(store.scope("units"), ["same"], lambda: {"b": [2]}) == {"b": [2]}
    assert len(store.entries) == 1 and store.size <= store.limit
    monkeypatch.setattr(cache, "active_user_id", lambda: "")
    assert store.compute(store.scope("units"), ["same"], lambda: {"guest": True}) == {"guest": True}
    assert len(store.entries) == 1


def test_correct_only_the_selected_base_ingredient(shop, correction_recipes):
    from PushShoppingList.services import recipe_edit_service as editor
    snapshot = shop.client.get(API+"&view=cart").json
    def post(status=200, **values):
        result = shop.client.post(ENDPOINT, json=dict(list="current", **values), headers={"X-CSRF-Token":snapshot["csrf"]})
        assert result.status_code == status, result.json
        return result.json
    row = next(r for r in post(action="review")["rows"] if r["name"].lower()=="garlic")
    assert len(row["sources"]) == 14
    index = next(i for i, src in enumerate(row["sources"]) if src.get("note") == "Conflicting units")
    target = dict(id=row["quantity_id"], version=row["quantity_version"], source=index, url=correction_recipes)
    lookup = post(action="locate", **target)
    item, = lookup["options"]
    assert item["amount"] == "1/4" and item["index"] == 1 and not lookup["confirm"]
    edit = dict(**target, action="correct", ref=item["ref"], revision=lookup["revision"],
                fields=dict(amount="1/4", unit="cup", preparation="chopped"))
    post(409, **dict(edit, source=index + 1))
    post(409, **dict(edit, origin=dict(item["ref"], component=99)))
    post(400, **dict(edit, fields=dict(amount="1/4", unit="cup tablespoon")))
    post(409, **dict(edit, revision="old"))
    post(400, **dict(edit, fields=dict(amount="1",unit="")))
    assert post(**edit)["saved"]
    post(409, **edit)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.load_recipe_output(correction_recipes)["ingredients"]
        assert saved[1]["unit"] == "cup" and saved[1]["quantity"]=="1/4"
        assert saved[2]["unit"] == "cloves" and saved[2]["quantity"]=="3"


def test_meal_snapshot_asks_which_ingredient_and_stays_frozen(shop, correction_recipes):
    from test_shopping_workspace import URL
    headers = {"X-CSRF-Token": shop.client.get(API + "&view=cart").json["csrf"]}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        document = plans.load_shopping_plans()
        contribution = dict(id="meal:tomato", recipe_name="Tomato salad", recipe_url=URL, servings=4,
                            items=[dict(id="tomato", name="Tomato", quantity="2 + 1 cup")])
        document["lists"][0]["contributions"] = [contribution]
        plans._save(document)

    def post(action, **payload):
        response = shop.client.post(ENDPOINT, json=dict(action=action, list="second", **payload), headers=headers)
        assert response.status_code == 200, response.json
        return response.json

    row, = post("review")["rows"]
    target = dict(id=row["quantity_id"], version=row.get("quantity_version"), source=0, url=URL)
    located = post("locate", **target)
    assert located["confirm"] and len(located["options"]) == 2
    result = post("correct", **target, revision=located["revision"], ref=located["options"][0]["ref"],
                  fields=dict(amount="3", unit="each", preparation="diced"))
    assert result["meal_plan"] and result["snapshot"]
    assert post("review")["rows"] == [row]
    assert post("locate", **target)["options"][0]["amount"] == "3"


def test_update_repeated_bundle_component_only():
    from PushShoppingList.services import shopping_recipe_correction as correction
    from PushShoppingList.services.ingredient_option_service import ingredient_requirements
    parent = dict(ingredient="Garlic blend", recipe_ingredient_id="choice", default_option_id="blend",
                  substitutions=[
                      dict(ingredient="Garlic", alternative_id="blend", option_type="original", quantity="1", unit="tsp"),
                      dict(ingredient="Garlic", alternative_id="blend", option_type="original", quantity="2", unit="tsp"),
                      dict(ingredient="Garlic", alternative_id="other", quantity="3", unit="cloves"),
                  ])
    source = dict(ingredient="Garlic", editor=dict(requirement="choice", option="blend", component=1))
    item, = correction._locations(dict(ingredients=[parent]), source)
    change = correction._change(parent, item, dict(amount="1/4", unit="cup", preparation="minced"))
    updated, = ingredient_requirements([dict(parent, **change)])
    assert updated["default_option_id"] == "blend"
    assert [i["quantity"] for o in updated["options"] for i in o["items"]] == ["1", "1/4", "3"]
    assert updated["options"][0]["items"][1]["preparation"] == "minced"


@pytest.mark.parametrize("scenario", ["dock", "units", "display", "picker", "fields"])
def test_shopping_correction_browser(shop, correction_recipes, scenario):
    meal_html = None
    if scenario == "fields":
        # The log-meal template isn't routed in this build. Exercise it as a
        # standalone page without a preloaded recipe or ingredient registry.
        from flask import render_template
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            shop.app.preprocess_request()
            meal_html = render_template("nutrition_page.html", nutrition_mode="log-meal",
                                        editing_meal={"food_items": [{"name": "Milk", "unit": "serving"}]},
                                        today_date="2026-12-25", selected_date="2026-12-25", date_days=[])
    if scenario == "picker":
        from PushShoppingList.services import recipe_edit_service as editor, recipe_url_service
        from PushShoppingList.services import recipe_master_data_service as master
        from test_shopping_workspace import URL, ingredients
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            with master.recipe_master_connection() as db:
                soda = master.upsert_master_record(db, "ingredients", "user-a", "Lemon-lime soda")
            dish = editor.load_recipe_output(URL)
            editor.save_recipe_output(URL, dict(dish, recipe_title="Inca Kola", ingredients=[
                dict(ingredient="Lemon-lime soda", quantity="2", unit="", recipe_ingredient_id="soda",
                     preparation="chilled", ingredient_id=soda["id"]),
            ]))
            recipe_url_service.save_recipe_urls([URL])
            ingredients.save_recipe_ingredients({URL: dict(name="Inca Kola", url=URL, ingredients=["Lemon-lime soda"])})
            shopping.save_items(["Lemon-lime soda"])
    if scenario == "display":
        from PushShoppingList.services import recipe_edit_service as editor
        from test_shopping_workspace import URL
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            original = editor.load_recipe_output(URL)
            editor.save_recipe_output(URL, dict(original, ingredients=[
                dict(ingredient="lemon", quantity="2", unit="each", preparation="juiced and zested"),
                dict(ingredient="onion", quantity="2", size="large", unit="piece", preparation="sliced"),
                dict(ingredient="garlic", quantity="2", unit="clove", preparation="minced"),
                dict(ingredient="flour", quantity="1", unit="cup"),
            ]))
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key,value=cookie.value), estimates=scenario, mealHtml=meal_html))
    assert result == {"errors":[]}
    if scenario == "picker":
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            item, = editor.load_recipe_output(URL)["ingredients"]
            assert (item["unit"], item["quantity"], item["preparation"]) == ("bottle", "2", "chilled")


def test_review_photos_match_only_safe_account_labels_and_keep_links(shop):
    from PushShoppingList.services import ingredient_links, recipe_master_data_service as master

    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with master.recipe_master_connection() as db:
            def seed(name, image="", owner="user-a"):
                return master.upsert_master_record(db, "ingredients", owner, name, image_url=image)["id"]
            milk, whole = seed("Milk", "/milk.png"), seed("Whole milk", "/whole.png")
            carrot, carrots = seed("carrot", "/one.png"), seed("carrots")
            cooked = seed("cooked rice")
            seed("rice", "/dry.png")
            seed("cup of white rice, cooked", "/cooked.png")
            seed("cup of white beans, cooked", "/beans.png")
            seed("mixed bell peppers (red, yellow, green)", "/peppers.png")
            seed("large plantains, sliced", "/plantains.png")
            seed("beef, sliced thin", "/beef.png")
            seed("beef broth", "/broth.png")
            seed("chicken, diced", "/chicken.png")
            seed("chicken stock", "/stock.png")
            foreign = seed("chicken, chopped", "/other.png", "user-b")
            seed("bouillon cubes")
            seed("bouillon cubes, diced", "/private.png", "user-b")
            seed("celery, diced", "/celery1.png")
            seed("celery, chopped", "/celery2.png")
        # No direct ID or exact match in this entire batch.
        labels = ["beef", "chicken", "mixed bell peppers", "white beans", "large plantains"]
        photos = ingredient_links.resolve([dict(name=name, image=True) for name in labels])
        assert [r["image"]["image_url"] for r in photos] == [
            "/beef.png", "/chicken.png", "/peppers.png", "/beans.png", "/plantains.png"]
        assert all(not r["matches"] for r in photos)
        assert ingredient_links.resolve([dict(name="beef")]) == [dict(matches=[], stale=False)]
        items = [dict(name="MILK", ids=[whole, milk]), dict(name="carrot", ids=[carrots, carrot]),
                 dict(name="cooked rice", ids=[cooked]), dict(name="bouillon cubes"), dict(name="celery"),
                 dict(name="chicken", ids=[foreign]), dict(name="milk", ids=[milk, foreign])]
        result = ingredient_links.resolve([dict(item, image=True) for item in items])
        assert [r["image"]["image_url"] for r in result[:3]] == ["/milk.png", "/one.png", "/cooked.png"]
        assert result[0]["matches"] == ingredient_links.resolve(items)[0]["matches"]
        assert all("image" not in r for r in result[3:])
        assert all(r["stale"] for r in result[-2:])


def test_master_ingredient_navigation_is_scoped_explicit_and_read_only(shop):
    from PushShoppingList.services import recipe_master_data_service as master

    path = "/api/master-data/ingredients/links"
    client = shop.client
    snapshot = client.get(API+"&view=cart").get_json()
    headers = {"X-CSRF-Token": snapshot["csrf"]}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with master.recipe_master_connection() as db:
            def seed(owner, name):
                return master.upsert_master_record(db, "ingredients", owner, name)["id"]
            soda = seed("user-a", "Lemon-lime soda")
            lemon = seed("user-a", "Preserved lemon")
            private = seed("user-b", "Lemon-lime soda")
            db.execute("UPDATE ingredients SET image_url=? WHERE id IN (?,?)",
                       ("/static/images/lemon.png", soda, private))
            db.execute("""INSERT INTO ingredient_aliases
                (user_id,ingredient_id,alias_name,normalized_alias,created_at,updated_at)
                VALUES (?,?,?,?,?,?)""", ("user-a", soda, "Fizz", "fizz", "2026", "2026"))

    def post(**data):
        return client.post(path, json=data, headers=headers)
    def resolve(*items):
        response = post(action="resolve", items=list(items))
        assert response.status_code == 200 and response.cache_control.no_store
        return response.json["results"]

    assert client.post(path, json=dict(action="resolve", items=[])).status_code == 403
    assert post(action="resolve", items=[dict(name="Bad", ids=["abc"])]).status_code == 400
    exact, alias, multi, missing, stale, foreign = resolve(
        dict(name="Fizz", ids=[lemon]), dict(name="FIZZ"),
        dict(name="Drink", ids=[soda, lemon, soda]), dict(name="Fizz powder"),
        dict(name="Fizz", ids=[999999999]), dict(name="Lemon-lime soda", ids=[private]))
    assert exact["matches"] == [{"id":lemon, "name":"Preserved lemon"}]
    assert alias["matches"] == [{"id":soda, "name":"Lemon-lime soda"}]
    assert {r["id"] for r in multi["matches"]} == {lemon, soda}
    assert missing == {"matches":[], "stale":False}
    assert stale == foreign == {"matches":[], "stale":True}
    photo, plain, ambiguous, other = resolve(
        dict(name="Fizz", image=True), dict(name="Fizz"), dict(name="Drink", ids=[soda, lemon], image=True),
        dict(name="Fizz", ids=[private], image=True))
    assert photo["matches"][0]["image_url"] == "/static/images/lemon.png"
    assert plain == alias and ambiguous == multi and other == foreign
    detail = post(action="resolve", details=True, items=[dict(name="Fizz"),dict(name="Other",ids=[private])])
    assert detail.status_code == 200 and detail.cache_control.no_store
    match, missing = detail.json["results"]
    assert match["matches"][0]["aliases"] == ["Fizz"]
    assert "store_section_source" in match["matches"][0] and "image_url" in match["matches"][0]
    assert missing == foreign
    assert post(action="resolve", details=True, items=[dict(name="Fizz")]*3).status_code == 400
    assert post(action="link", name="Fizzy", ingredient_id=soda).status_code == 400
    assert post(action="link", name="Fizzy", ingredient_id=private, confirm=True).status_code == 404
    assert post(action="link", name="Fizzy", ingredient_id=soda, confirm=True).status_code == 200
    assert resolve(dict(name="Fizzy"))[0] == alias
    assert post(action="create", name="Fizzy", confirm=True).status_code == 409
    assert post(action="create", name="Fizz", confirm=True).status_code == 409
    created = post(action="create", name="New ingredient", confirm=True)
    assert resolve(dict(name="New ingredient"))[0]["matches"] == [created.json["record"]]
    assert client.get(API+"&view=cart").get_json()["rows"] == snapshot["rows"]


def test_shopping_recipe_sources_browser(shop, monkeypatch):
    from PushShoppingList.services.item_state_service import save_item_manual_qty
    from PushShoppingList.services import product_selection_service as products
    from PushShoppingList.services import recipe_master_data_service as master

    # Use real cart projections with synthetic sources. No model or live storage.
    monkeypatch.setattr(ai, "suggest", lambda pending: ({}, ""))
    # Keep the harness recipe available for navigation without adding its own garlic.
    monkeypatch.setattr(products, "recipe_url_rows", lambda: [])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        sources = []

        def add(recipe, item, amount, url=None):
            if url is None:
                url = f"https://example.com/dish{len(sources)}"
            sources.append(dict(id=f"meal:{len(sources)}", recipe_name=recipe, recipe_url=url, servings=4,
                                items=[dict(id=item.lower(), name=item, quantity=amount)]))

        with master.recipe_master_connection() as db:
            master.upsert_master_record(db, "ingredients", "user-a", "Lemon-lime soda",
                                        image_url="/static/images/ai-pantry-logo.svg")
            master.upsert_master_record(db, "ingredients", "user-a", "Garlic",
                                        image_url="/test-images/invalid.png")
            peppers = [master.upsert_master_record(db, "ingredients", "user-a", name)["id"]
                       for name in ("White pepper", "Black pepper")]
        add("Passion Fruit (Pitcher)", "Lemon-lime soda", "1 bottle")
        sources[-1]["items"][0]["components"] = [{"ingredient_image_url": "/test-images/unused.png"}]
        add("Inca Kola", "Lemon-lime soda", "2")
        add("Pescado a la Macho", "Garlic", "¼ cup tablespoon")
        sources[-1]["items"][0]["components"] = [{"image_url": "/static/images/cookbook-art.svg"}]
        for index in range(2):
            add("Calamari Frito", "Garlic", "2 tablespoons", "https://example.com/calamari")
        for name, quantity in [("Anticucho. Heart and Rachi", "2 tbsp"), ("Caldo de Gallina", "3 cloves"),
                               ("Arroz con Mariscos", "3 cloves"), ("Seafood Chaufa", "10 g"),
                               ("Chaufa Mixta", "1 tsp"), ("Seco de Res", "3 cloves"),
                               ("Pollo Saltado", "1 tsp"), ("Tallarin Saltado", "3 cloves"),
                               ("Beans", "3 cloves"), ("Huancaina", "2 cloves")]:
            add(name, "Garlic", quantity)
        for i in range(25):
            add("Onion soup " + str(i+1), "Onion", "2" if i<6 else "1 cup")
        for i, name in enumerate(["Chupe de Camarones", "Chilcano", "Ceviche Carretillero", "Pollo Saltado"]):
            add(name, "Cilantro", "2 sprigs" if not i else "1/4 cup")
        add("Same title", "Pepper", "1 tsp", "https://example.com/p?x=2&y=3")
        add("Same title", "Pepper", "", "https://example.com/p?x=2&y=3")
        add("Same title", "Pepper", "2 tsp")
        sources[-1]["items"][0]["components"] = [{"ingredient_id": key} for key in peppers]
        add("Unit <b>test</b> " + "longname"*10, "Salt", "", "")
        # Reproduce the long estimate queue, including items without recipe data.
        names = ["Lemon-lime soda", "Garlic", "Onion", "Cilantro", "Pepper", "Salt", "Milk"]
        shopping.save_items(names + [f"Unmeasured item {i}" for i in range(100)])
        save_item_manual_qty("milk", "1 bottle + 2")
        document = plans.load_shopping_plans()
        document["lists"].append(dict(id="current", name="Current shopping list", checked={}, contributions=sources))
        plans._save(document)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key,value=cookie.value), estimates="sources"))
    assert result == {"errors":[]}


def test_bulk_unit_review_scope_undo_and_no_ai(shop, correction_recipes, monkeypatch):
    from PushShoppingList.services import recipe_edit_service as editor, recipe_url_service
    from test_shopping_workspace import URL
    monkeypatch.setattr(ai, "suggest", lambda *args: pytest.fail("No suggestions during bulk cleanup"))
    headers = {"X-CSRF-Token": shop.client.get(API + "&view=cart").json["csrf"]}

    def post(action, scope="list", status=200, **kwargs):
        response = shop.client.post(ENDPOINT, json=dict(action="unit_" + action, scope=scope, list="current", **kwargs),
                                    headers=headers)
        assert response.status_code == status, response.json
        return response.json

    orphan = "https://example.com/library-only"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(orphan, dict(source_url=orphan, recipe_title="Library only",
            ingredients=[dict(ingredient="Onion", quantity="1"), dict(ingredient="Oil", quantity="2")]))
        recipe_url_service.save_recipe_urls(recipe_url_service.load_recipe_urls() + [orphan])
        original = editor.load_recipe_output(URL)
    preview = post("review")
    safe = [item for item in preview["items"] if item["kind"] == "safe"]
    assert len(safe) == 5 and all(item["name"] == "Tomato" for item in safe), preview["items"]
    assert [item["name"] for item in preview["items"] if item["kind"] == "conflict"] == ["Garlic"]
    library = post("review", scope="library")
    assert {r["name"]: r["kind"] for r in library["items"] if r["url"] == orphan} == {"Onion":"safe","Oil":"review"}
    item = next(item for item in safe if item["url"] == URL)
    selection = [item["id"]]
    post("apply", token=preview["token"], selected=selection, scope="library", status=409)
    post("apply", token=preview["token"], selected=["unreviewed"], status=400)
    assert shop.client.post(ENDPOINT, json=dict(action="unit_apply", list="current", scope="list")).status_code == 403
    result = post("apply", token=preview["token"], selected=selection)
    assert result["count"] == 1 and result["undo"] and not result["warning"], result
    assert post("apply", token=preview["token"], selected=selection)["count"] == 0
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        corrected = editor.load_recipe_output(URL)["ingredients"]
        assert corrected[0]["unit"] == "each" and corrected[0]["preparation"] == "diced"
        assert corrected[1]["unit"] == "cup"
        assert not editor.load_recipe_output(orphan)["ingredients"][0].get("unit")
    assert len([r for r in post("review")["items"] if r["kind"] == "safe"]) == 4
    rows = shop.client.post(ENDPOINT, json=dict(action="review", list="current"), headers=headers).json["rows"]
    tomato = next(r for r in rows if r["name"].lower() == "tomato")
    assert sum(s.get("note") == "Unit unspecified" for s in tomato["sources"]) == 4
    assert all(not s.get("note") for s in tomato["sources"] if s["url"] == URL)
    reverted = post("undo", token=result["undo"])
    assert reverted["count"] == 1, reverted
    assert post("undo", token=result["undo"])["count"] == 0
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        after = editor.load_recipe_output(URL)["ingredients"]
        assert not after[0].get("unit") and not after[0].get("base_unit")
        assert after[0]["quantity"] == original["ingredients"][0]["quantity"]
    selected = [r["id"] for r in library["items"] if r["url"] == orphan and r["kind"] == "safe"]
    applied = post("apply", scope="library", token=library["token"], selected=selected)
    assert applied["count"] == 1
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.load_recipe_output(orphan)
        assert saved["ingredients"][0]["unit"] == "each"
        assert not saved["ingredients"][1].get("unit")
        editor.save_recipe_output(orphan, dict(saved, _editor_version="a subsequent edit"))
    assert post("undo", scope="library", token=applied["undo"])["count"] == 0

    batch = post("review")
    ids = [r["id"] for r in batch["items"] if r["kind"] == "safe"]
    result = post("apply", token=batch["token"], selected=ids)
    assert result["count"] == 5 and len(result["changed"]) == 5
    assert not result["failed"] and not result["warning"]
    assert not any(r["kind"] == "safe" for r in post("review")["items"])
    assert post("undo", token=result["undo"])["count"] == 5
    assert sum(r["kind"] == "safe" for r in post("review")["items"]) == 5


@pytest.mark.parametrize("list_id", ["current", "second"])
def test_review_quantity_sources(shop, staged, list_id):
    headers = {"X-CSRF-Token": shop.client.get(API+"&view=cart").json["csrf"]}

    def send(action, **kw):
        return shop.client.post(ENDPOINT, headers=headers, json=dict(action=action, list=list_id, **kw))

    def rows():
        return {r["name"]: r for r in send("review").json["rows"]}

    def update(row, **kw):
        return send("review_sources", id=row["quantity_id"], version=row["quantity_version"], **kw)

    soda = rows()["Lemon-lime soda"]
    missing = next(i for i, s in enumerate(soda["sources"]) if s.get("note"))
    invalid = update(soda, edits=[dict(index=0, exclude=True), dict(index=1, entry="0 cup")])
    assert invalid.status_code == 400 and rows()["Lemon-lime soda"] == soda
    saved = update(soda, edits=[dict(index=missing, entry="2 bottles")])
    assert saved.status_code == 200, saved.json
    assert rows()["Lemon-lime soda"]["primary"]["display"] == "3 bottles"
    assert update(soda, remove=True).status_code == 409
    juice = rows()["Lemon juice"]
    excluded = update(juice, edits=[dict(index=3, exclude=True)])
    assert excluded.status_code == 200, excluded.json
    assert excluded.headers.get("X-Edit-History", "").startswith("[")
    current = rows()["Lemon juice"]
    assert len(current["sources"]) == 3 and current["primary"]["display"] == "1¾ cups"
    assert update(current, remove=True).status_code == 200
    assert "Lemon juice" not in rows() and "Fresh lemon juice" in rows()
    assert not staged


def test_review_quantity_decisions_and_unknown(shop, staged):
    headers = {"X-CSRF-Token": shop.client.get(API+"&view=cart").json["csrf"]}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(shopping.load_items()+["Mystery food"])
        doc = plans.load_shopping_plans()
        doc["lists"][-1]["contributions"][0]["items"][1]["quantity_parts"][0]["preparation"] = "fresh"
        plans._save(doc)

    def send(action, **kw):
        return shop.client.post(ENDPOINT, headers=headers, json=dict(action=action, list="current", **kw))

    def get(name):
        return next(r for r in send("review").json["rows"] if r["name"] == name)

    def binding(name):
        row = get(name)
        return dict(id=row["quantity_id"], version=row["quantity_version"])

    key = binding("Mystery food")
    assert send("review_sources", **key, edits=[dict(index=0, entry="1/2 cup")]).status_code == 200
    assert get("Mystery food")["primary"]["display"] == "½ cup"
    assert send("review_sources", **binding("Mystery food"), remove=True).status_code == 200
    assert send("apply", changes=[dict(**binding("Garlic"), kind="combine")]).status_code == 400
    assert send("apply", changes=[dict(**binding("Garlic"), kind="separate")]).status_code == 200
    assert " + " in get("Garlic")["primary"]["display"]
    juice = get("Lemon juice")
    assert send("apply", changes=[dict(**binding("Lemon juice"), kind="combine")]).status_code == 200
    assert get("Lemon juice")["primary"]["display"] == juice["combined_quantity"]
    assert not staged


def test_review_quantities_browser(shop, staged):
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), estimates="review"))
    assert result == {"errors": []}
    assert not staged


def test_review_quantities_network_recovery(shop, staged, monkeypatch):
    """A dropped browser connection must leave the shopping review recoverable."""
    from PushShoppingList.services import product_selection_service as products
    monkeypatch.setattr(products, "recipe_url_rows", lambda: [])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        # 169 unresolved rows, including one with evidence for quick suggestions.
        extras = [f"Squash {chr(65+i//26)}{chr(65+i%26)}" for i in range(166)]
        shopping.save_items(["Garlic", "Yellow onion", "Lemon-lime soda", *extras])
    batches = []
    def respond(batch, **kwargs):
        if kwargs.get("action") != deep.ACTION:
            staged.append(batch)
            return confirm(batch)
        batches.append([r["ingredient"] for r in batch])
        return [deep_reply(r, ["2"]) for r in batch]
    monkeypatch.setattr(ai, "_request", respond)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), estimates="network"))
    assert result == {"errors": []}
    assert len(staged) == 1 and len(staged[0]) == 1
    assert all(1 <= len(batch) <= ai.BATCH for batch in batches)
    names = [name for batch in batches for name in batch]
    assert sorted(names) == sorted(extras)
    assert len(pending(shop.client.get(API+"&view=cart").json["rows"])) == 169


def test_review_quantity_recipe_lines_are_independent(shop, correction_recipes):
    from test_shopping_workspace import editor
    headers = {"X-CSRF-Token": shop.client.get(API+"&view=cart").json["csrf"]}
    url = "https://example.com/other-0"

    def send(action, **values):
        return shop.client.post(ENDPOINT, headers=headers, json=dict(action=action, list="current", **values))

    def source_row():
        return next(r for r in send("review").json["rows"] if r["name"] == "Garlic")

    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = editor.load_recipe_output(url)["ingredients"]
    row = source_row()
    first, second = [i for i, source in enumerate(row["sources"]) if source["url"] == url]
    saved = send("review_sources", id=row["quantity_id"], version=row["quantity_version"],
                 edits=[dict(index=first, exclude=True), dict(index=second, entry="1 1/2 tbsp")])
    assert saved.status_code == 200, saved.json
    changed = source_row()
    assert len(changed["sources"]) == len(row["sources"]) - 1
    remaining, = [source for source in changed["sources"] if source["url"] == url]
    assert totals._parse(remaining["quantity"], "Garlic") == totals._parse("1 1/2 tbsp", "Garlic")
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert editor.load_recipe_output(url)["ingredients"] == original


def test_review_quantity_lemon_juice_examples():
    juice = totals.summarize("Lemon juice", [
        dict(quantity="0.25 cup", preparation="fresh"), dict(quantity="0.25 cups", preparation="fresh"),
        dict(quantity="1 tablespoon")])
    assert juice["combined_quantity"] == "9 tbsp"
    assert len(juice["totals"]) == 2
    assert "combined_quantity" not in totals.summarize("Lemon juice", [
        dict(quantity="1 cup", preparation="fresh"), dict(quantity="1 tbsp"), dict(quantity="")])
    missing = totals.summarize("Tomato", [dict(quantity="2"), dict(quantity="1 cup")])
    assert missing["sources"][0]["suggested_unit"] == "each"


def test_review_math_counts_and_cleanup(monkeypatch):
    def row(name, *parts):
        return dict(name=name, **totals.summarize(name, parts))
    rows = {
        "flour": row("all-purpose flour", dict(quantity="8 cups"), dict(quantity="150 g")),
        "milk": row("evaporated milk", dict(quantity="6 1/2 cups"), dict(quantity="1 can", preparation="12 fl oz")),
        "pepper": row("red bell pepper", *[dict(quantity="0.5") for _ in range(6)], dict(quantity="1")),
        "lemon": row("lemon juice", dict(quantity="1/2 cup", preparation="fresh"), dict(quantity="1 tbsp")),
        "potato": row("potato", dict(quantity="3 lb"), dict(quantity="18")),
        "rice": row("white rice", dict(quantity="1/2 cup"), dict(quantity="20 cups", preparation="cooked")),
        "label": row("boneless", dict(quantity="", missing=True)),
        "unit": row("tablespoons", dict(quantity="", missing=True)),
        "choice": row("water OR fish stock", dict(quantity="", missing=True)),
        "omitted": row("orange", dict(quantity="")),
        "duplicate": row("parsley", dict(quantity="")),
        "skip": row("garam masala", dict(quantity="")),
    }
    def respond(batch, **kw):
        assert [it["ingredient"] for it in batch] == ["all-purpose flour", "orange", "parsley", "garam masala"]
        repeated = deep_reply(batch[2], ["2"])
        return [deep_reply(batch[0], ["1.1"]), repeated, repeated, dict(id=batch[3]["id"], skip="missing_context")]
    monkeypatch.setattr(ai, "_request", respond)
    reasons = {}
    proposals, warning = deep.suggest(rows, reasons=reasons)
    assert not warning and set(proposals) == {"flour", "milk", "pepper"}
    assert totals._parse(proposals["flour"]["entry"], "flour") == totals._parse("9.1 cups", "flour")
    assert proposals["milk"]["entry"] == "8 cup" and proposals["milk"]["confidence"] == "high"
    assert proposals["pepper"]["entry"] == "4 each"
    thighs = row("chicken thighs", dict(quantity="4", preparation="boneless, cut in pieces"))
    assert deep.suggest({"thighs": thighs})[0]["thighs"]["entry"] == "4 each"
    assert rows["lemon"]["combined_quantity"] == "9 tbsp"
    assert "combined_quantity" not in rows["rice"]
    assert {i: r["kind"] for i, r in reasons.items()} == {
        "potato":"manual", "lemon":"combine", "rice":"separate", "unit":"cleanup",
        "choice":"cleanup", "label":"cleanup", "omitted":"omitted", "duplicate":"duplicate", "skip":"skipped"}
    candidate = deep._candidate(rows["flour"], 0)
    for too_much in ("165", "173", "0.01"):
        assert deep._calculate(candidate, deep_reply(candidate[0], [too_much])) is None
    assert deep._calculate(candidate, dict(id="0", unit="cup", rates=["1.1"], reason="Old format")) is None
    assert totals.summarize("oil", [dict(quantity="409 tsp"), dict(quantity="20 cups", preparation="for frying")])[
        "combined_quantity"] == "28 cups + 8 tbsp + 1 tsp"


def test_review_cleanup_replacement_is_explicit(shop, staged, monkeypatch):
    from PushShoppingList.services import product_selection_service as products
    monkeypatch.setattr(products, "recipe_url_rows", lambda: [])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["cup", "Fish broth OR water", "Onions"])
    snapshot = shop.client.get(API+"&view=cart").json
    headers = {"X-CSRF-Token":snapshot["csrf"]}
    def replace(name, value):
        row = next(row for row in snapshot["rows"] if row["name"] == name)
        return shop.client.post(ENDPOINT, headers=headers, json=dict(
            action="review_sources", list="current", id=row["quantity_id"],
            version=row["quantity_version"], replacement=value))
    assert replace("Onions", "Garlic").status_code == 400
    assert replace("cup", "Onions").status_code == 400
    assert replace("cup", "teaspoon").status_code == 400
    assert replace("Fish broth OR water", "Fish broth").status_code == 200
    assert replace("Fish broth OR water", "water").status_code == 409
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["cup", "Fish broth", "Onions"]
    assert not staged


def test_review_confidence_browser(shop, staged, monkeypatch):
    from PushShoppingList.services import product_selection_service as products
    monkeypatch.setattr(products,"recipe_url_rows",lambda:[])
    measures = {
        "Evaporated milk": ["6 1/2 cups", "1 can"],
        "Lemon juice": ["1/2 cup", "1 tbsp"],
        "Red bell pepper": ["2", "2"],
        "Potato": ["3 lb", "18 each"],
        "Carrot": ["3 lb", "18"],
        "Flour": ["8 cups", "150 g"],
    }
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items([*measures, "Lemon", "Water OR fish stock", "tablespoons"])
        doc=plans.load_shopping_plans()
        for i in range(2):
            entries=[]
            for name, pair in measures.items():
                prep="bottled" if name=="Lemon juice" and not i else "12 fl oz" if name=="Evaporated milk" and i else ""
                entries.append(dict(id=name.lower(), name=name, quantity=pair[i], quantity_parts=[
                    dict(ingredient=name,quantity=pair[i],preparation=prep)]))
            doc["lists"][-1]["contributions"][i]["items"]=entries
        doc["lists"][-1]["contributions"]=doc["lists"][-1]["contributions"][:2]
        plans._save(doc)
    def reply(batch,**kwargs):
        if kwargs.get("system") != deep.SYSTEM:
            return [verification(p, reason="The shopping total is consistent.") for p in batch]
        assert {r["ingredient"] for r in batch} == {"Lemon","Flour"}
        return [deep_reply(r, ["1.1"] if r["ingredient"]=="Flour" else ["2"]) for r in batch]
    monkeypatch.setattr(ai,"_request",reply)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    snapshot = shop.client.get(API+"&view=cart").json["rows"]
    # Labeled fluid ounces now consolidate before estimates. A count plus
    # weight still gets a reviewable proposal with both components intact.
    milk = next(r for r in snapshot if r["name"] == "Evaporated milk")
    assert milk["primary"]["status"] == "exact" and milk["primary"]["display"] == "8 cups"
    assert len(pending(snapshot))==8, [(r["name"],r["totals"]) for r in snapshot]
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), estimates="confidence"))
    assert result == {"errors": []}
    assert shop.client.get(API+"&view=cart").json["rows"] == snapshot
