"""Pantry and shopping integration uses only local fixture storage."""
import json
from pathlib import Path
from uuid import uuid4

from flask import session
import pytest

from test_shopping_purchases import (shop, packages, kitchen, studio, wheat_recipe, rules_app,
    reviewed, recipe_client, URL, CART, post, recipe_list, NAME, EXTRA, plans, shopping, run_browser)
from PushShoppingList.services import pantry_balance as balance, pantry_service as pantry
from PushShoppingList.services import recipe_edit_service as editor, meal_plan_service as meals

API = "/api/shopping/pantry"
CTX = {"list": "current"}
HEAD = {"X-Viewer-User-Id":"user-a", "X-CSRF-Token":"test"}
HISTORY = "/api/edit-history?area=pantry"


def lot(name, n, unit, **data):
    return pantry.normalize_pantry_item(dict(ingredient_name=name, quantity=n, unit=unit, **data))


def group(name, amt):
    return dict(name=name, **balance.totals.summarize(name, [dict(ingredient=name, quantity=amt)]))


@pytest.fixture
def stocked(shop):
    post(shop.client, recipe_list(shop), freehand=True, additions=[EXTRA])
    with shop.client.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    with shop.app.test_request_context("/"):
        session["user_id"]="user-a"
        recipe=editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, dict(recipe, recipe_title="Garden salad", servings="4",
            description="A simple garden salad with a red wine vinaigrette.",
            instructions=["Whisk the dressing.", "Toss with greens and serve."],
            ingredients=[dict(ingredient=NAME, quantity="6", unit="tbsp")]))
        meals.save_meal_plan(dict(meals=[]))
        pantry.save_pantry_inventory(dict(items=[lot(NAME, 4, "tbsp")]))
    return shop


def request(shop, body, status=200):
    r = shop.client.post(API, json=body, headers=HEAD)
    assert r.status_code==status, (r.status_code,r.get_data(as_text=True)[:400])
    return r.json


def review(shop, context=CTX):
    return request(shop, dict(action="review", context=context))


def operation(view, kind, context=CTX, **fields):
    return dict(context=context, action=kind, operation=uuid4().hex, revision=view["revision"],
                entries=[dict(key=view["lines"][0]["key"], **fields)])


def history(shop,direction):
    h = shop.client.get(HISTORY, headers=HEAD).json
    r = shop.client.post(HISTORY, headers=HEAD, json=dict(record="", id=h[direction][0]["id"],direction=direction))
    assert r.status_code==200, r.json


def test_balance_filters_and_conversions(shop):
    with shop.app.test_request_context("/"):
        session["user_id"]="user-a"
        stock = [lot(NAME,4,"tbsp"),lot("olive oil", "0.5","cup"),lot("garlic",1,"bulb"),
                 lot("tomato",4,"each",status="used"),lot("sunflower oil",5,"oz"),
                 lot("rice",1,"kg"),lot("lemon",5,"each"),lot("flour",1,"lb")]
        rows = [group(NAME,"12 tbsp"), group("olive oil","4 tbsp"),group("tomatoes","3 each"),
                group("garlic","2 cloves"),group("sunflower oil","3 tbsp"),group("rice","1100 g"),
                group("lemon juice","2 tbsp"),group("flour","17 oz")]
        balance.reconcile(rows,"current",inventory=dict(items=stock),sources=[])
        result = [r["pantry"] for r in rows]
        assert result[0]["buy"]=="8 tbsp" and "in" in result[0]["filters"]
        assert "enough" in result[1]["filters"] and result[1]["remaining"]=="4 tbsp"
        assert result[2]["filters"]==["all","buy","missing"]
        assert all("check" in result[i]["filters"] for i in (3,4))
        assert result[5]["buy"]=="100 g"
        assert result[6]["filters"]==["all","buy","missing"]
        assert result[7]["buy"]=="1 oz"


def test_purchase_cook_history_and_retry(stocked):
    s=stocked
    first=review(s)
    vinegar=first["lines"][0]
    assert vinegar["have"]=="4 tbsp" and vinegar["need"]=="12 tbsp" and vinegar["buy"]=="8 tbsp", vinegar
    body=operation(first,"purchase",amount="16",unit="tbsp",packages=1)
    request(s,body)
    assert request(s,body)["replay"]
    request(s,operation(first,"purchase",amount="16",unit="tbsp"),409)
    bought=review(s)
    assert bought["lines"][0]["have"]=="20 tbsp" and bought["lines"][0]["amount"]=="0"
    ctx=dict(recipe=URL)
    meal=review(s,ctx)
    assert meal["lines"][0]["required"]=="6"
    cook=operation(meal,"cook",ctx,amount="6",unit="tbsp")
    request(s,cook)
    assert request(s,cook)["replay"]
    assert review(s)["lines"][0]["have"]=="14 tbsp"
    for direction,n in [("undo",20),("undo",4),("redo",20),("redo",14)]:
        history(s,direction)
        assert review(s)["lines"][0]["have"]==f"{n} tbsp"


def test_override_and_correction(stocked):
    s=stocked
    view=review(s)
    line=view["lines"][0]
    uid=line["lots"][0]
    for action,fields,have,buy in [
        ("policy",dict(value="full"),4,12),("policy",dict(value="stock"),4,8),
        ("correct",dict(id=uid,amount="10",unit="tbsp"),10,6),
        ("policy",dict(source=next(iter(line["intentions"])), value="stock"),10,2),
        ("waste",dict(id=uid,amount="2"),8,4),("used",dict(id=uid,amount="8"),0,12)]:
        request(s,operation(view,action,**fields))
        view=review(s)
        assert view["lines"][0]["have"]==f"{have} tbsp" and view["lines"][0]["buy"]==f"{buy} tbsp"
    history(s,"undo")
    assert review(s)["lines"][0]["have"]=="8 tbsp"


def test_partial_and_invalid(stocked):
    s=stocked
    view=review(s)
    for amount in ("-1","NaN",None,"1/0",0):
        request(s,operation(view,"purchase",amount=amount,unit="tbsp"),400)
    request(s,operation(view,"purchase",amount="3",unit="tbsp"))
    assert review(s)["lines"][0]["buy"]=="5 tbsp"
    ctx=dict(recipe=URL,servings=8)
    meal=review(s,ctx)
    assert meal["lines"][0]["required"]=="12"
    request(s,operation(meal,"cook",ctx,amount="12",unit="tbsp"),400)
    assert review(s)["lines"][0]["have"]=="7 tbsp"


def test_reservations_and_servings(stocked):
    s=stocked
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        dates=["2099-01-01","2099-01-02","2099-01-03"]
        data=dict(meals=[dict(id=str(i),recipe_url=URL,recipe_name="Breakfast",date=date,
             meal_type="breakfast",planned_servings=4,ingredient_base_servings=4,
             ingredients=[dict(ingredient="eggs",quantity="4",unit="each")]) for i,date in enumerate(dates)])
        meals.save_meal_plan(data)
        pantry.save_pantry_inventory(dict(items=[lot("egg",10,"each")]))
        src=list(balance.plan_sources(meals.load_meal_plan(),{}))
        rows=[next(balance.planned_rows(source)) for source in src]
        assert len(rows)==3
        for i,row in enumerate(rows):
            balance.reconcile([row],"current")
            assert row["pantry"]["amount"]==("2" if i==2 else "0"),row
        data["meals"][0]["planned_servings"]=2
        meals.save_meal_plan(data)
        balance.reconcile([rows[2]],"current")
        assert rows[2]["pantry"]["amount"]=="0"
        data["meals"].pop(1)
        meals.save_meal_plan(data)
        balance.reconcile([rows[2]],"current")
        assert rows[2]["pantry"]["reserved"]=="2"
    ctx=dict(ref="meal:2")
    view=review(s,ctx)
    request(s,operation(view,"cook",ctx,amount="4",unit="each"))
    request(s,operation(view,"cook",ctx,amount="4",unit="each"),409)
    assert review(s,dict(ref="meal:0"))["lines"][0]["have"]=="6"


def test_reconciliation_browser(stocked):
    s=stocked
    c=s.client
    post(c,c.get(CART).json,freehand=True,additions=[dict(name="olive oil",amount="4",unit="tbsp"),
          dict(name="tomatoes",amount="3",unit="each"),dict(name="garlic",amount="2",unit="clove")])
    saved=post(c,c.get(CART).json,action="preferences",list="second")
    saved=post(c,saved,additions=[dict(name="olive oil",amount="2",unit="tbsp"),dict(name="oranges",amount="3",unit="each")])
    post(c,saved,action="preferences",list="current")
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        meals.save_meal_plan(dict(meals=[dict(id="lunch",recipe_url=URL,recipe_name="Salad with oil",
            date="2099-01-01",meal_type="lunch",planned_servings=4,ingredient_base_servings=4,
            ingredients=[dict(ingredient="olive oil",quantity="2",unit="tbsp")])]))
        pantry.save_pantry_inventory(dict(items=[
            lot(NAME,4,'tbsp',source="receipt",source_receipt_id="prior-receipt"),
            lot('olive oil',8,'tbsp'),lot('garlic',1,'bulb')]))
    cookie=c.get_cookie(s.app.config["SESSION_COOKIE_NAME"])
    script=Path(__file__).parent / 'browser' / 'pantry_reconciliation.cjs'
    result=run_browser(s.app, f"require({json.dumps(str(script.resolve()))})",dict(cookie=dict(name=cookie.key,value=cookie.value),url=URL))
    assert result=={"ok":True}


def test_shopping_does_not_offer_duplicate_pending_receipts(stocked):
    s = stocked
    receipt = dict(status="pending", candidate_count=1, pasted_text="Meijer\nWHOLE MILK 5.29",
                   pending_candidates=[dict(product_name=NAME, raw_line=NAME)])
    with s.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_receipt_history({"receipts": [dict(receipt, receipt_id=rid) for rid in ("r1", "r2")]})
    view = review(s)
    assert [row["id"] for row in view["receipts"]] == ["r1"]
    request(s, operation(view, "purchase", receipt=view["receipts"][0]["key"], amount="2", unit="tbsp"))
    assert not review(s)["receipts"]


def test_receipt_link_in_either_order(stocked):
    s=stocked
    receipt=dict(receipt_id="r1",status="pending",pending_candidates=[dict(product_name=NAME,raw_line=NAME)])
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        pantry.save_receipt_history({"receipts":[receipt]})
    view=review(s)
    key=view["receipts"][0]["key"]
    request(s,operation(view,"purchase",receipt=key,amount="2",unit="tbsp"))
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        item=dict(ingredient_name=NAME,source="receipt",quantity=2,unit="tbsp",
                  source_receipt_id="r1",receipt_line_key=key)
        assert pantry.add_or_increment_pantry_item(item, merge_existing=False)["already_recorded"]
        imported=pantry.add_or_increment_pantry_item(dict(item,source_receipt_id="r2",receipt_line_key="r2-0"),
                                                       merge_existing=False)["item"]
    view=review(s)
    assert not view["receipts"] and view["lines"][0]["have"]=="8 tbsp"
    request(s,operation(view,"purchase",receipt=imported["id"],amount="2",unit="tbsp"))
    view=review(s)
    assert view["lines"][0]["have"]=="8 tbsp"
    request(s,operation(view,"purchase",receipt=imported["id"],amount="2",unit="tbsp"),409)


def test_imported_purchase_covers_recipe_before_manual_extra(stocked):
    s=stocked
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        imported=pantry.add_or_increment_pantry_item(
            dict(ingredient_name=NAME, source="receipt", quantity=3, unit="tbsp",
                 source_receipt_id="r3", receipt_line_key="r3-0"), merge_existing=False)["item"]
    view=review(s)
    request(s,operation(view,"purchase",receipt=imported["id"],amount="3",unit="tbsp"))
    line=review(s)["lines"][0]
    assert (line["have"],line["paid"],line["buy"])==("7 tbsp","1 tbsp","5 tbsp")


def test_mixed_fraction_and_package_usage(stocked):
    s=stocked
    first=review(s)
    request(s,operation(first,"correct",id=first["lines"][0]["lots"][0],amount="4 1/2",unit="tbsp"))
    request(s,operation(review(s),"purchase",amount="2 1/2",unit="tbsp"))
    assert review(s)["lines"][0]["buy"]=="5 tbsp"
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        pantry.save_pantry_inventory(dict(items=[lot(NAME,1,"bottle",package_size=12,package_unit="tbsp")]))
    ctx=dict(recipe=URL)
    view=review(s,ctx)
    row=view["lines"][0]
    assert row["have"]=="12 tbsp"
    request(s,operation(view,"cook",ctx,id=row["lots"][0],amount="1/2",unit="bottle"))
    assert review(s,ctx)["lines"][0]["have"]=="6 tbsp"


def test_packages_and_saved_lists(stocked):
    from test_shopping_workspace import API as workspace
    from PushShoppingList.services.shopping_workspace import full_list_rows
    s=stocked
    ws=s.client.get(workspace).json
    offer=next(r for r in ws["offers"] if r["size"]=="48 fl oz" and not r["disabled"])
    for list_id in ("current","second"):
        add=dict(action="quantity",list=list_id,revision=ws["revision"],quantity=2,offer=offer["id"])
        if list_id!="current":
            ws=s.client.post(workspace,json=dict(revision=ws["revision"],action="preferences",
                             list=list_id,method="pickup"),headers=HEAD).json
            add["revision"]=ws["revision"]
        ws=s.client.post(workspace,json=add,headers=HEAD).json
        context=dict(list=list_id)
        view=review(s,context)
        row=view["lines"][0]
        assert row["per_package"]=="48" and row["packages"]==(2 if list_id=="current" else 1),row
        with s.app.test_request_context("/"):
            session["user_id"]="user-a"
            rows=(full_list_rows(shopping.load_items(),{}) if list_id=="current" else
                  plans.shopping_plan_detail(list_id,include_groups=True)["items"])
            assert rows[0]["pantry"]["key"]==row["key"]
        request(s,operation(view,"purchase",context,amount="48",unit="fl oz"))
        assert review(s,context)["lines"][0]["packages"]==row["packages"]-1


def test_expired_and_shared_stock(stocked):
    with stocked.app.test_request_context("/"):
        session["user_id"]="user-a"
        lots=[lot("egg",12,"each"),lot("oil",2,"cup",expiration_date="2000-01-01")]
        sources=[dict(id="meal:"+str(i),recipe_name="Eggs",recipe_url=URL,date_from="2099-01-01",
                        items=[dict(name="egg",quantity="5 each")]) for i in range(2)]
        rows=[next(balance.planned_rows(s)) for s in sources]+[group("egg","4 each"),group("oil","1 cup")]
        balance.reconcile(rows,"current",inventory=dict(items=lots),sources=sources)
        assert [r["pantry"]["amount"] for r in rows]==["0","0","2","1"]
        assert rows[-1]["pantry"]["filters"]==["all","in","buy","missing"]
        assert rows[-1]["pantry"]["buy"]=="1 cup"
        assert not rows[-1]["pantry"]["usable"]
        assert "Past-date" in rows[-1]["pantry"]["excluded"]


def test_confirm_before_using_reserved_stock(stocked):
    s=stocked
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        meals.save_meal_plan(dict(meals=[dict(id="later",recipe_url=URL,recipe_name="Garden salad",
            date="2099-01-01",meal_type="dinner",planned_servings=4,ingredient_base_servings=4,
            ingredients=[dict(ingredient=NAME,quantity="6",unit="tbsp")])]))
    ctx=dict(recipe=URL)
    view=review(s,ctx)
    assert view["lines"][0]["reserved"]=="4 tbsp"
    request(s,operation(view,"cook",ctx,amount="2",unit="tbsp"),400)
    request(s,operation(view,"cook",ctx,amount="2",unit="tbsp",allow_reserved="yes"))
    assert review(s,ctx)["lines"][0]["have"]=="2 tbsp"


def test_account_guard_and_stale_review(stocked):
    s=stocked
    body=operation(review(s),"purchase",amount="4",unit="tbsp")
    for headers in [{},dict(HEAD,**{"X-Viewer-User-Id":"user-b"}),dict(HEAD,**{"X-CSRF-Token":"invalid"})]:
        assert s.client.post(API,json=body,headers=headers).status_code==403
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        pantry.save_pantry_inventory(dict(items=[lot(NAME,5,"tbsp")]))
    request(s,body,409)
    assert review(s)["lines"][0]["have"]=="5 tbsp"


def test_prep_batch_counted_once_and_restored(stocked):
    s=stocked
    with s.app.test_request_context("/"):
        session["user_id"]="user-a"
        lot_a=lot(NAME,8,"tbsp",expiration_date="2099-02-02")
        lot_b=lot(NAME,10,"tbsp",expiration_date="2099-02-01")
        pantry.save_pantry_inventory(dict(items=[lot_a,lot_b]))
        batch, _ = meals.add_meal_prep_batch(dict(recipe_url=URL,recipe_name="Salad",batch_servings=8),
            [dict(date="2099-01-01",meal_type="lunch",planned_servings=4),
             dict(date="2099-01-02",meal_type="lunch",planned_servings=4)],
             dict(ingredient_base_servings=4,ingredients=[dict(ingredient=NAME,quantity="6",unit="tbsp")]))
        ctx=dict(ref="batch:"+batch["id"])
        assert len(list(balance.plan_sources(meals.load_meal_plan(),{})))==1
    view=review(s,ctx)
    assert view["lines"][0]["required"]=="12"
    event=request(s,operation(view,"cook",ctx,amount="12",unit="tbsp"))["event"]
    assert [(item["id"],item["used"]) for item in event["lines"][0]["batches"]]==[(lot_b["id"],"10"),(lot_a["id"],"2")]
    request(s,dict(action="review",context=ctx),409)
    history(s,"undo")
    assert review(s,ctx)["lines"][0]["have"]=="18 tbsp"


def test_big_list_is_read_only(stocked):
    with stocked.app.test_request_context("/"):
        session["user_id"]="user-a"
        inventory=dict(items=[lot(f"vegetable {i}",2,"lb") for i in range(250)])
        rows=[group(f"vegetable {i}","48 oz") for i in range(500)]
        before=json.dumps(inventory)
        balance.reconcile(rows,"current",inventory=inventory,sources=[])
        assert json.dumps(inventory)==before
        assert [r["pantry"]["buy"] for r in rows]==["16 oz"]*250+["48 oz"]*250
